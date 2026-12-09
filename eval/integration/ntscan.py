"""One streaming pass over a source's loaded files (N-Triples + the Turtle ontology/void) that writes the
small side files the cross-dataset checks need. No SPARQL: this reads exactly the files the loader read.

Per source ``<work>/<key>/``:
  ``triples.nt``     canonical N-Triples of every non-blank-node triple (sorted, unique) -> union/shared counts
  ``subjects.txt``   every subject IRI (sorted, unique)
  ``typed.tsv``      subject <TAB> class for every rdf:type triple (sorted, unique)
  ``prov.tsv``       subject <TAB> core:sourceDataset value (sorted, unique)
  ``labels.tsv``     subject <TAB> lang <TAB> lexical form of every rdfs:label (sorted, unique)
  ``own_objects.txt`` object IRIs inside the source's own /id/ namespace (sorted, unique)
  ``scan.json``      counters: predicates, classes, datatypes of shared properties, blank nodes, owl:sameAs,
                     IRIs in other sources' namespaces, external references by type, product-code spellings,
                     declared vocabulary (from ontology.ttl)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
OWL_SAMEAS = "http://www.w3.org/2002/07/owl#sameAs"
CORE = "https://bmedesign.org/core/ns/"
SOURCE_DATASET = CORE + "sourceDataset"
SHARED_PROPS = (
    CORE + "sourceDataset",
    CORE + "retrievedAt",
    CORE + "sourceRecordId",
    CORE + "sourceUrl",
    RDFS_LABEL,
)
XSD_STRING = "http://www.w3.org/2001/XMLSchema#string"
BMEDESIGN = "https://bmedesign.org/"
DECL_TYPES = {
    "http://www.w3.org/2002/07/owl#Class",
    "http://www.w3.org/2000/01/rdf-schema#Class",
    "http://www.w3.org/2002/07/owl#ObjectProperty",
    "http://www.w3.org/2002/07/owl#DatatypeProperty",
    "http://www.w3.org/2002/07/owl#AnnotationProperty",
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#Property",
    "http://www.w3.org/2002/07/owl#FunctionalProperty",
    "http://www.w3.org/2002/07/owl#TransitiveProperty",
}
PRODUCT_CODE_HINT = re.compile(r"product[-_]?code", re.IGNORECASE)
PC_PREFIX = "https://bmedesign.org/medical-device-kg/id/product-code/"
SAMPLE = 25


# Graph shortnames of every graph the suite tests. common.iri.SOURCES is the shared registry; a source that
# mints its IRIs with its own KG(...) (crm_performance: sources/crm_performance/iri.py) is listed here too, and
# A3.prefixes reports where the two disagree.
GRAPH_SHORTNAMES = {
    "open_payments": "open-payments-kg",
    "hc_incidents": "hc-device-incidents-kg",
    "device_cyber": "device-cyber-kg",
    "crm_performance": "device-reliability-kg",
    "hub": "device-hub",
}


def own_namespace(key: str) -> str:
    return all_namespaces()[key]


def all_namespaces() -> dict[str, str]:
    from common.iri import SOURCES

    ns = {k: BMEDESIGN + v + "/" for k, v in GRAPH_SHORTNAMES.items()}
    ns.update({k: kg.base for k, kg in SOURCES.items()})
    return ns


# ----------------------------------------------------------------------------------------- parsing
def parse_object(o: str) -> tuple[str, str, str]:
    """Return (kind, value, tag): kind iri|bnode|literal; tag = datatype IRI, '@lang' or '' (plain)."""
    if o.startswith("<"):
        return "iri", o[1:-1], ""
    if o.startswith("_:"):
        return "bnode", o, ""
    end = o.rfind('"')
    lex = o[1:end]
    rest = o[end + 1 :]
    if rest.startswith("^^<"):
        return "literal", lex, rest[3:-1]
    if rest.startswith("@"):
        return "literal", lex, rest
    return "literal", lex, ""


def split_line(line: str) -> tuple[str, str, str] | None:
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if not line.endswith("."):
        raise ValueError(f"not an N-Triples line: {line[:200]}")
    s, p, rest = line.split(" ", 2)
    return s, p, rest[:-1].rstrip()


def ttl_to_nt(src: Path, dst: Path) -> int:
    """Convert a Turtle file to N-Triples with rdflib (the loader parses it the same way)."""
    from rdflib import Graph

    g = Graph()
    g.parse(src, format="turtle")
    dst.write_text(g.serialize(format="nt"), encoding="utf-8")
    return len(g)


def classify_ref(iri: str) -> str:
    """Type of an IRI that lies outside the scanning source's own namespace."""
    mdkg = BMEDESIGN + "medical-device-kg/id/"
    if iri.startswith(mdkg):
        kind = iri[len(mdkg) :].split("/", 1)[0]
        return f"mdkg:{kind}"
    if iri.startswith(BMEDESIGN + "clinical-trials-kg/id/"):
        return "ctkg:" + iri[len(BMEDESIGN + "clinical-trials-kg/id/") :].split("/", 1)[0]
    if iri.startswith(BMEDESIGN + "pubmed-kg/id/"):
        return "pubmed-kg:" + iri[len(BMEDESIGN + "pubmed-kg/id/") :].split("/", 1)[0]
    if iri.startswith("https://identifiers.org/pubmed:"):
        return "identifiers.org:pubmed"
    if iri.startswith("https://pubmed.ncbi.nlm.nih.gov/"):
        return "pubmed-url"
    for k, base in all_namespaces().items():
        if iri.startswith(base):
            return f"source:{k}"
    if iri.startswith(BMEDESIGN):
        return "bmedesign:" + iri[len(BMEDESIGN) :].split("/", 1)[0]
    return "web"


VOCAB_PREFIXES = (
    "http://www.w3.org/",
    "http://purl.org/dc/",
    "http://rdfs.org/ns/void#",
    "http://xmlns.com/foaf/",
    "https://schema.org/",
    "http://schema.org/",
)


def is_vocab_iri(iri: str) -> bool:
    if iri.startswith(VOCAB_PREFIXES):
        return True
    return iri.startswith(BMEDESIGN) and "/ns/" in iri[len(BMEDESIGN) :]


# ----------------------------------------------------------------------------------------- scan
class _SortedWriter:
    """Writes lines to <path>.unsorted then sorts -u (C locale) into <path>."""

    def __init__(self, path: Path):
        self.path = path
        self.tmp = path.with_name(path.name + ".unsorted")
        self.fh = open(self.tmp, "w", encoding="utf-8", newline="\n")

    def write(self, line: str) -> None:
        self.fh.write(line + "\n")

    def close(self) -> None:
        self.fh.close()
        sort_unique(self.tmp, self.path)
        self.tmp.unlink()


def sort_unique(src: Path, dst: Path, mem: str | None = None) -> None:
    env = {**os.environ, "LC_ALL": "C"}
    cmd = ["sort", "-u", "-o", str(dst), "-T", str(dst.parent)]
    if shutil.which("sort") and _gnu_sort():
        cmd[1:1] = ["-S", mem or os.environ.get("INTEGRATION_SORT_MEM", "1G"), "--parallel=2"]
    cmd.append(str(src))
    subprocess.run(cmd, check=True, env=env)


_GNU = None


def _gnu_sort() -> bool:
    global _GNU
    if _GNU is None:
        try:
            out = subprocess.run(["sort", "--version"], capture_output=True, text=True).stdout
            _GNU = "GNU" in out
        except Exception:  # noqa: BLE001
            _GNU = False
    return _GNU


def count_lines(path: Path) -> int:
    n = 0
    with open(path, "rb") as fh:
        for _ in fh:
            n += 1
    return n


def scan_source(key: str, files: list[str | Path], work: Path) -> dict:
    """Scan every loaded file of one source; write side files into ``work/key``; return the summary."""
    out = Path(work) / key
    out.mkdir(parents=True, exist_ok=True)
    own = own_namespace(key)
    own_id = own + "id/"
    others = {k: ns for k, ns in all_namespaces().items() if k != key}

    w = {
        n: _SortedWriter(out / n)
        for n in ("triples.nt", "subjects.txt", "typed.tsv", "prov.tsv", "labels.tsv", "own_objects.txt")
    }
    preds: Counter = Counter()
    classes: Counter = Counter()
    shared_kinds: dict[str, Counter] = defaultdict(Counter)
    pred_kinds: dict[str, Counter] = defaultdict(Counter)  # every predicate -> object kind / datatype
    shared_lex_samples: dict[str, dict[str, str]] = defaultdict(dict)
    bnode_triples = 0
    bnode_files: Counter = Counter()
    sameas: list[str] = []
    foreign: dict[str, Counter] = defaultdict(Counter)  # other source -> position counter
    foreign_samples: dict[str, list] = defaultdict(list)
    refs: Counter = Counter()  # external IRI -> occurrences (object position)
    ref_type: dict[str, str] = {}
    ext_subjects: Counter = Counter()  # subjects outside own namespace (statements about others' nodes)
    ext_subject_preds: dict[str, Counter] = defaultdict(Counter)
    pc_spellings: Counter = Counter()  # IRIs that look like product-code references
    pc_literals: list[tuple[str, str, str]] = []  # (subject, predicate, lexical) for literal product codes
    declared: dict[str, list[str]] = defaultdict(list)  # term -> its declared types (from .ttl files)
    triples = 0
    per_file: dict[str, int] = {}
    prev_s = None

    for f in map(Path, files):
        src = f
        is_ttl = f.suffix == ".ttl"
        if is_ttl:
            src = out / f"ttl-{f.stem}.nt"
            ttl_to_nt(f, src)
        n_file = 0
        with open(src, encoding="utf-8") as fh:
            for line in fh:
                parts = split_line(line)
                if parts is None:
                    continue
                s, p, o = parts
                n_file += 1
                pi = p[1:-1]
                preds[pi] += 1
                okind, oval, otag = parse_object(o)
                if s.startswith("_:") or okind == "bnode":
                    bnode_triples += 1
                    bnode_files[f.name] += 1
                else:
                    w["triples.nt"].write(f"{s} {p} {o} .")
                si = s[1:-1] if s.startswith("<") else s
                if si != prev_s:
                    w["subjects.txt"].write(si)
                    prev_s = si
                if pi == RDF_TYPE and okind == "iri":
                    classes[oval] += 1
                    w["typed.tsv"].write(f"{si}\t{oval}")
                    if is_ttl and oval in DECL_TYPES:
                        declared[si].append(oval)
                if pi == SOURCE_DATASET:
                    w["prov.tsv"].write(f"{si}\t{oval}")
                if pi == RDFS_LABEL and okind == "literal":
                    w["labels.tsv"].write(f"{si}\t{otag if otag.startswith('@') else ''}\t{oval}")
                if pi == OWL_SAMEAS:
                    sameas.append(f"{s} {p} {o}")
                pred_kinds[pi][
                    okind
                    if okind != "literal"
                    else "literal:" + (otag if not otag.startswith("@") else "@lang")
                    if otag
                    else "literal:" + XSD_STRING
                ] += 1
                if pi in SHARED_PROPS:
                    kind = (
                        okind
                        if okind != "literal"
                        else (
                            "literal:" + (otag if otag else XSD_STRING)
                            if not otag.startswith("@")
                            else "literal:@lang"
                        )
                    )
                    shared_kinds[pi][kind] += 1
                    if kind not in shared_lex_samples[pi]:
                        shared_lex_samples[pi][kind] = oval
                    if pi == CORE + "retrievedAt" and okind == "literal":
                        fmt = (
                            "Z" if oval.endswith("Z") else ("+00:00" if oval.endswith("+00:00") else "other")
                        )
                        shared_kinds[pi + "#lexical"][fmt] += 1
                # namespace checks on every IRI position
                for pos, iri in (("s", si), ("p", pi), ("o", oval if okind == "iri" else None)):
                    if not iri or iri.startswith("_:"):
                        continue
                    for k2, ns in others.items():
                        if iri.startswith(ns):
                            foreign[k2][pos] += 1
                            if len(foreign_samples[k2]) < SAMPLE:
                                foreign_samples[k2].append(f"{pos}: {iri}")
                    if PRODUCT_CODE_HINT.search(iri) and not is_vocab_iri(iri):
                        pc_spellings[iri] += 1
                if okind == "iri":
                    if oval.startswith(own_id):
                        w["own_objects.txt"].write(oval)
                    elif not oval.startswith(own) and not is_vocab_iri(oval):
                        refs[oval] += 1
                if not si.startswith(own) and not si.startswith("_:") and not is_vocab_iri(si):
                    ext_subjects[si] += 1
                    ext_subject_preds[si][pi] += 1
                if (
                    okind == "literal"
                    and pi.lower().endswith("productcode")
                    and not pi.startswith(own + "id/")
                ):
                    pc_literals.append((si, pi, oval))
        per_file[f.name] = n_file
        triples += n_file

    for wr in w.values():
        wr.close()
    for iri in refs:
        ref_type[iri] = classify_ref(iri)
    ref_by_type: dict[str, int] = Counter(ref_type.values())

    summary = {
        "key": key,
        "own_namespace": own,
        "file_triples": triples,
        "per_file": per_file,
        "distinct_nonblank_triples": count_lines(out / "triples.nt"),
        "subjects": count_lines(out / "subjects.txt"),
        "typed_pairs": count_lines(out / "typed.tsv"),
        "predicates": dict(preds.most_common()),
        "classes": dict(classes.most_common()),
        "shared_property_kinds": {k: dict(v) for k, v in shared_kinds.items()},
        "shared_property_samples": {k: v for k, v in shared_lex_samples.items()},
        "predicate_kinds": {k: dict(v) for k, v in pred_kinds.items()},
        "blank_node_triples": bnode_triples,
        "blank_node_files": dict(bnode_files),
        "owl_sameas": sameas[:SAMPLE],
        "owl_sameas_count": len(sameas),
        "foreign_namespace": {k: dict(v) for k, v in foreign.items()},
        "foreign_samples": dict(foreign_samples),
        "external_refs_distinct": len(refs),
        "external_refs_by_type": dict(sorted(ref_by_type.items())),
        "external_subjects": len(ext_subjects),
        "external_subject_predicates": dict(
            Counter(p for s in ext_subject_preds for p in ext_subject_preds[s]).most_common()
        ),
        "external_subject_samples": list(ext_subjects)[:SAMPLE],
        "product_code_iris": len(pc_spellings),
        "declared_terms": {t: sorted(set(v)) for t, v in declared.items()},
    }
    (out / "refs.tsv").write_text(
        "".join(f"{iri}\t{ref_type[iri]}\t{n}\n" for iri, n in sorted(refs.items())), encoding="utf-8"
    )
    (out / "product_code_iris.tsv").write_text(
        "".join(f"{iri}\t{n}\n" for iri, n in sorted(pc_spellings.items())), encoding="utf-8"
    )
    (out / "product_code_literals.tsv").write_text(
        "".join(f"{s}\t{p}\t{v}\n" for s, p, v in sorted(set(pc_literals))), encoding="utf-8"
    )
    (out / "external_subjects.tsv").write_text(
        "".join(
            f"{s}\t{n}\t{','.join(sorted(ext_subject_preds[s]))}\n" for s, n in sorted(ext_subjects.items())
        ),
        encoding="utf-8",
    )
    (out / "scan.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m eval.integration.ntscan")
    ap.add_argument("--key", required=True)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("files", nargs="+")
    a = ap.parse_args(argv)
    s = scan_source(a.key, a.files, a.work)
    print(json.dumps({k: s[k] for k in ("key", "file_triples", "distinct_nonblank_triples", "subjects")}))
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
