"""Part A: the new graphs together (union counts, collisions, provenance), computed from ``ntscan`` outputs.

Every function takes the scan work directory (``<work>/<key>/...`` written by ``ntscan.scan_source``) and
returns ``results.Check`` objects. Pure file logic: runs on fixtures in CI and on the 40 M-triple union on
the VM.
"""

from __future__ import annotations

import heapq
import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from pathlib import Path

from eval.integration.ntscan import CORE, RDFS_LABEL, SHARED_PROPS, _gnu_sort, all_namespaces
from eval.integration.results import FAIL, PASS, WARN, Check, status_of

SHARED_VOCABS = {
    "core": CORE,
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "owl": "http://www.w3.org/2002/07/owl#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "prov": "http://www.w3.org/ns/prov#",
    "void": "http://rdfs.org/ns/void#",
    "dcterms": "http://purl.org/dc/terms/",
}
EXTERNAL_KG_VOCABS = {"ex (medical-device-kg)": "https://bmedesign.org/medical-device-kg/ns/"}
VOID_DATASET = "http://rdfs.org/ns/void#Dataset"
SAMPLE = 25


# --------------------------------------------------------------------------------- sorted-file helpers
def lines(path: Path) -> Iterator[str]:
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            yield line.rstrip("\n")


def first_col_unique(path: Path) -> Iterator[str]:
    prev = None
    for line in lines(path):
        v = line.split("\t", 1)[0]
        if v != prev:
            yield v
            prev = v


def in_several(streams: dict[str, Iterable[str]]) -> Iterator[tuple[str, list[str]]]:
    """Values (each stream sorted + unique) present in >= 2 streams, with the stream keys."""

    def tag(k, it):  # a function, so each generator keeps its own k (a bare genexp would see the last k)
        return ((v, k) for v in it)

    tagged = [tag(k, it) for k, it in streams.items()]
    cur, keys = None, []
    for v, k in heapq.merge(*tagged):
        if v != cur:
            if len(keys) > 1:
                yield cur, keys
            cur, keys = v, [k]
        else:
            keys.append(k)
    if len(keys) > 1:
        yield cur, keys


def sorted_minus(a: Iterable[str], b: Iterable[str]) -> Iterator[str]:
    """Values of sorted stream a that are not in sorted stream b (both unique, C-locale order)."""
    bi = iter(b)
    bv = next(bi, None)
    for v in a:
        while bv is not None and bv < v:
            bv = next(bi, None)
        if bv != v:
            yield v


def load_scans(work: Path, keys: list[str]) -> dict[str, dict]:
    return {k: json.loads((Path(work) / k / "scan.json").read_text()) for k in keys}


def _iri_ns_key(iri: str) -> str | None:
    for k, ns in all_namespaces().items():
        if iri.startswith(ns):
            return k
    return None


# ------------------------------------------------------------------------------------- A2 union counts
def shared_triples(work: Path, keys: list[str]) -> list[tuple[str, list[str]]]:
    files = {k: Path(work) / k / "triples.nt" for k in keys}
    if _gnu_sort() and sum(f.stat().st_size for f in files.values()) > 50_000_000:
        env = {**os.environ, "LC_ALL": "C"}
        p1 = subprocess.Popen(["sort", "-m", *map(str, files.values())], stdout=subprocess.PIPE, env=env)
        out = subprocess.run(
            ["uniq", "-d"], stdin=p1.stdout, capture_output=True, text=True, env=env, check=True
        )
        p1.wait()
        dup = sorted(set(out.stdout.splitlines()))
        res = []
        for line in dup:  # attribute (the shared set is small)
            res.append((line, [k for k in keys if _file_has(files[k], line)]))
        return res
    return list(in_several({k: lines(f) for k, f in files.items()}))


def _file_has(path: Path, line: str) -> bool:
    env = {**os.environ, "LC_ALL": "C"}
    r = subprocess.run(["look", line, str(path)], capture_output=True, text=True, env=env)
    if r.returncode in (0, 1) and r.stdout:
        return any(x == line for x in r.stdout.splitlines())
    if r.returncode == 1:
        return False
    return any(x == line for x in lines(path))


def explain_shared(line: str, keys: list[str]) -> tuple[bool, str]:
    s = line.split(" ", 1)[0].strip("<>")
    owner = _iri_ns_key(s)
    for name, ns in SHARED_VOCABS.items():
        if s.startswith(ns):
            return True, f"statement about shared vocabulary term ({name})"
    if owner is None:
        return True, "identical statement about an external resource (reference label / type)"
    if owner in keys and len(keys) > 1:
        return False, f"statement about a {owner} node also emitted by {sorted(set(keys) - {owner})}"
    return False, "statement about a source node emitted by sources that do not own it"


def check_union_count(
    work: Path,
    keys: list[str],
    union_sparql: int | None,
    parts_sparql: dict[str, int] | None = None,
    loader_parsed: int | None = None,
) -> list[Check]:
    scans = load_scans(work, keys)
    shared = shared_triples(work, keys)
    overcount = sum(len(ks) - 1 for _, ks in shared)
    distinct = {k: scans[k]["distinct_nonblank_triples"] + scans[k]["blank_node_triples"] for k in keys}
    file_lines = {k: scans[k]["file_triples"] for k in keys}
    expected_union = sum(distinct.values()) - overcount
    explained = [(line, ks, *explain_shared(line, ks)) for line, ks in shared]
    unexplained = [e for e in explained if not e[2]]
    checks = []
    failed = union_sparql is not None and union_sparql != expected_union
    c = Check(
        "A2.union_count",
        "Union triple count = sum of the parts - shared triples",
        status_of(failed or bool(unexplained)),
        counts={
            "file_lines_per_source": file_lines,
            "distinct_per_source": distinct,
            "sum_distinct_parts": sum(distinct.values()),
            "shared_triples": len(shared),
            "shared_overcount": overcount,
            "expected_union": expected_union,
            "union_sparql": union_sparql,
            "loader_parsed": loader_parsed,
            "within_source_duplicate_lines": {k: file_lines[k] - distinct[k] for k in keys},
        },
        evidence=[
            {"triple": line, "sources": ks, "explained": ok, "why": why}
            for line, ks, ok, why in explained[:SAMPLE]
        ],
        tells_us="The combined store holds exactly the triples of the four validated outputs: nothing was lost, "
        "nothing was merged by accident, and every triple shared by two sources is a deliberate identical statement.",
        does_not_tell_us="Whether the triples are correct (that is checked per source and in part C) or whether two "
        "different IRIs denote the same real-world thing (no cross-source identity is asserted).",
    )
    for k, n in c.counts["within_source_duplicate_lines"].items():
        if n:
            c.notes.append(f"{k}: {n} duplicate N-Triples lines in its output (the loader keeps one copy)")
            c.defects.append(
                {
                    "source": k,
                    "severity": "minor",
                    "summary": f"{n} duplicate triple lines in the N-Triples output; manifest triple counts overstate "
                    f"distinct triples by {n}",
                }
            )
    for line, ks, _ok, why in unexplained:
        c.defects.append(
            {"source": ",".join(ks), "summary": f"unexplained shared triple: {why}", "evidence": [line]}
        )
    checks.append(c)
    if parts_sparql:
        # only datasets :3040 serves for the tested run (run.py notes the others, e.g. a private hub build)
        mism = {
            k: (parts_sparql[k], distinct[k])
            for k in keys
            if k in parts_sparql and parts_sparql[k] != distinct[k]
        }
        checks.append(
            Check(
                "A2.parts_match_3040",
                "Each per-source :3040 dataset holds exactly its validated output files",
                status_of(bool(mism)),
                counts={"parts_sparql": parts_sparql, "distinct_from_files": distinct, "mismatch": mism},
                tells_us="The per-source endpoints the hub and benchmark query are the same data as the combined store.",
                does_not_tell_us="Anything about correctness of the data itself.",
            )
        )
    return checks


# ------------------------------------------------------------------------------------- A3 collisions
def check_typed_collisions(work: Path, keys: list[str]) -> Check:
    streams = {k: first_col_unique(Path(work) / k / "typed.tsv") for k in keys}
    hits = list(in_several(streams))
    per_pair = Counter(tuple(sorted(ks)) for _, ks in hits)
    return Check(
        "A3.minted_twice",
        "No IRI gets an rdf:type from two sources",
        status_of(bool(hits)),
        counts={"collisions": len(hits), "by_source_pair": {"+".join(k): v for k, v in per_pair.items()}},
        evidence=[{"iri": v, "sources": ks} for v, ks in hits[:SAMPLE]],
        defects=[
            {"source": "+".join(ks), "summary": "IRI typed by two sources", "evidence": [v]}
            for v, ks in hits[:SAMPLE]
        ],
        tells_us="No node is 'owned' (typed) by two graphs, so a union query never mixes two sources' facts on one node.",
        does_not_tell_us="Whether two sources describe the same real-world entity under different IRIs (expected: "
        "they do, e.g. a company appears in all three; links between them are not asserted).",
    )


def _declared_by(scans: dict[str, dict]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)
    for k, s in scans.items():
        for term in s.get("declared_terms", {}):
            out[term].append(k)
    return out


def _vocab_of(term: str) -> str | None:
    for name, ns in SHARED_VOCABS.items():
        if term.startswith(ns):
            return name
    return None


def check_vocabulary(work: Path, keys: list[str]) -> Check:
    scans = load_scans(work, keys)
    declared = _declared_by(scans)
    problems, warnings, used_by = [], [], defaultdict(set)
    for k, s in scans.items():
        for t in s["predicates"]:
            used_by[t].add(k)
        for t in s["classes"]:
            used_by[t].add(k)
    for term, users in sorted(used_by.items()):
        vocab = _vocab_of(term)
        decl = declared.get(term, [])
        if vocab:
            if decl:
                warnings.append({"term": term, "issue": f"shared {vocab} term re-declared by {decl}"})
            continue
        if any(term.startswith(ns) for ns in EXTERNAL_KG_VOCABS.values()):
            warnings.append({"term": term, "issue": f"FDA graph vocabulary used directly by {sorted(users)}"})
            continue
        if len(decl) == 1:
            owner = _iri_ns_key(term)
            if owner and owner != decl[0]:
                problems.append({"term": term, "issue": f"declared by {decl[0]} but in {owner}'s namespace"})
            continue
        if not decl:
            problems.append(
                {"term": term, "issue": f"used by {sorted(users)} but declared in no source ontology"}
            )
        else:
            problems.append({"term": term, "issue": f"declared by several source ontologies: {decl}"})
    for term, decl in declared.items():
        if len(decl) > 1 and term not in used_by:
            problems.append({"term": term, "issue": f"declared (unused) by several ontologies: {decl}"})
    return Check(
        "A3.vocabulary",
        "Every class/property used is declared in exactly one source ontology or a shared vocabulary",
        status_of(bool(problems), bool(warnings)),
        counts={"terms_used": len(used_by), "problems": len(problems), "warnings": len(warnings)},
        evidence=problems[:SAMPLE] + warnings[:SAMPLE],
        defects=[
            {
                "source": ",".join(sorted(used_by.get(p["term"], []))) or "?",
                "summary": p["issue"],
                "evidence": [p["term"]],
            }
            for p in problems
        ],
        tells_us="A query writer can look every term up in exactly one place; no two sources silently share a term "
        "with possibly different meanings.",
        does_not_tell_us="That the declared domains/ranges are respected (SHACL per source) or that labels/comments "
        "describe the data correctly.",
    )


def check_namespaces(work: Path, keys: list[str]) -> Check:
    scans = load_scans(work, keys)
    ns = all_namespaces()
    overlaps = [(a, b) for a in ns for b in ns if a != b and (ns[a].startswith(ns[b]))]
    found = {k: s.get("foreign_namespace", {}) for k, s in scans.items()}
    bad = {k: v for k, v in found.items() if v}
    return Check(
        "A3.namespaces",
        "No source uses IRIs in another source's own namespace; namespaces do not overlap",
        status_of(bool(overlaps) or bool(bad)),
        counts={"namespace_overlaps": overlaps, "foreign_iri_uses": bad},
        evidence=[{"source": k, "samples": scans[k].get("foreign_samples", {})} for k in bad],
        defects=[
            {
                "source": k,
                "summary": f"uses IRIs of {list(v)}",
                "evidence": scans[k].get("foreign_samples", {}),
            }
            for k, v in bad.items()
        ],
        tells_us="Each source only describes nodes it mints, so ownership of every IRI is unambiguous.",
        does_not_tell_us="Whether IRIs follow the PI's final shortnames (still provisional).",
    )


def check_blank_nodes(work: Path, keys: list[str]) -> Check:
    scans = load_scans(work, keys)
    per = {k: s["blank_node_triples"] for k, s in scans.items()}
    files = {k: s["blank_node_files"] for k, s in scans.items() if s["blank_node_files"]}
    in_data = {k: {f: n for f, n in v.items() if not f.endswith(".ttl")} for k, v in files.items()}
    in_data = {k: v for k, v in in_data.items() if v}
    return Check(
        "A3.blank_nodes",
        "No blank nodes (or, if any, none that can clash)",
        status_of(bool(in_data), bool(files)),
        counts={"blank_node_triples": per, "files": files},
        notes=[
            "Blank nodes only in Turtle ontology/void files cannot clash: the loader scopes labels per file."
        ]
        if files and not in_data
        else [],
        tells_us="Every node is addressable by IRI, so the union cannot merge two sources' anonymous nodes.",
        does_not_tell_us="-",
    )


def check_shared_datatypes(work: Path, keys: list[str]) -> Check:
    scans = load_scans(work, keys)
    table: dict[str, dict[str, dict]] = defaultdict(dict)
    for k, s in scans.items():
        for p, kinds in s["shared_property_kinds"].items():
            table[p][k] = kinds
    problems, notes = [], []
    for p in SHARED_PROPS:
        kinds = {kind for per in table.get(p, {}).values() for kind in per}
        if len(kinds) > 1:
            problems.append({"property": p, "kinds_by_source": table[p]})
    lex = table.get(CORE + "retrievedAt#lexical", {})
    fmts = {f for v in lex.values() for f in v}
    if len(fmts) > 1:
        notes.append(f"core:retrievedAt lexical forms differ (same xsd:dateTime value space): {dict(lex)}")
    missing = {p: [k for k in keys if k not in table.get(p, {})] for p in SHARED_PROPS}
    return Check(
        "A3.shared_property_datatypes",
        "Shared properties use one datatype/term kind in every source",
        status_of(bool(problems), bool(notes)),
        counts={
            "by_property": {p: table.get(p, {}) for p in [*SHARED_PROPS, CORE + "retrievedAt#lexical"]},
            "sources_not_using": {p: v for p, v in missing.items() if v},
        },
        evidence=problems,
        notes=notes,
        defects=[
            {
                "source": ",".join(pr["kinds_by_source"]),
                "summary": f"{pr['property']} has several datatypes",
                "evidence": [pr["kinds_by_source"]],
            }
            for pr in problems
        ],
        tells_us="A FILTER or ORDER BY on provenance or labels behaves the same over the union as over one source.",
        does_not_tell_us="That the values are right (e.g. retrievedAt equals the real download time).",
    )


NUMERIC = {
    "http://www.w3.org/2001/XMLSchema#" + t for t in ("integer", "decimal", "double", "float", "int", "long")
}


def check_predicate_datatypes(work: Path, keys: list[str]) -> Check:
    """Every predicate uses ONE object kind / datatype across the whole union (a SUM or FILTER over a
    property must not depend on which source or row a value came from)."""
    scans = load_scans(work, keys)
    per: dict[str, dict[str, dict]] = defaultdict(dict)
    for k, s in scans.items():
        for p, kinds in s.get("predicate_kinds", {}).items():
            per[p][k] = kinds
    mixed_numeric, mixed = [], []
    for p, by_src in sorted(per.items()):
        kinds = {kd for v in by_src.values() for kd in v}
        if len(kinds) <= 1:
            continue
        rec = {"predicate": p, "kinds_by_source": by_src}
        dts = {kd.split(":", 1)[1] for kd in kinds if kd.startswith("literal:")}
        if all(kd.startswith("literal:") for kd in kinds) and dts <= NUMERIC:
            mixed_numeric.append(rec)
        else:
            mixed.append(rec)
    return Check(
        "A3.predicate_datatypes",
        "Every predicate uses one datatype (or term kind) across the union",
        status_of(bool(mixed), bool(mixed_numeric)),
        counts={
            "predicates": len(per),
            "mixed_kinds": len(mixed),
            "mixed_numeric_datatypes": len(mixed_numeric),
        },
        evidence=(mixed + mixed_numeric)[:SAMPLE],
        defects=[
            {
                "source": ",".join(r["kinds_by_source"]),
                "severity": "minor" if r in mixed_numeric else "major",
                "summary": f"{r['predicate']} mixes datatypes {sorted({kd for v in r['kinds_by_source'].values() for kd in v})}",
                "evidence": [r["kinds_by_source"]],
            }
            for r in (mixed + mixed_numeric)
        ],
        tells_us="Typed comparisons, sums and sorting over a property give the same result for every node.",
        does_not_tell_us="That the unit/scale is the same (e.g. dollars vs cents) - only that the datatype is.",
    )


def check_labels(work: Path, keys: list[str]) -> Check:
    def rows(k):
        for line in lines(Path(work) / k / "labels.tsv"):
            s, lang, lex = line.split("\t", 2)
            yield s, lang, lex, k

    conflicts, same_source, checked = [], [], 0
    cur, bucket = None, []

    def flush(bucket):
        by_lang = defaultdict(set)
        for _s, lang, lex, k in bucket:
            by_lang[lang].add((lex, k))
        for lang, vals in by_lang.items():
            lexes = {v for v, _ in vals}
            if len(lexes) > 1:
                srcs = {k for _, k in vals}
                rec = {"iri": bucket[0][0], "lang": lang or "(none)", "labels": sorted(vals)}
                (conflicts if len(srcs) > 1 else same_source).append(rec)

    for row in heapq.merge(*(rows(k) for k in keys)):
        if row[0] != cur:
            if bucket:
                flush(bucket)
                checked += 1
            cur, bucket = row[0], [row]
        else:
            bucket.append(row)
    if bucket:
        flush(bucket)
        checked += 1
    return Check(
        "A3.label_conflicts",
        "No resource has two different labels in the same language",
        status_of(bool(conflicts) or bool(same_source)),
        counts={
            "labelled_resources": checked,
            "cross_source_conflicts": len(conflicts),
            "within_source_conflicts": len(same_source),
        },
        evidence=(conflicts + same_source)[:SAMPLE],
        defects=[
            {
                "source": ",".join(sorted({k for _, k in c["labels"]})),
                "summary": "conflicting labels",
                "evidence": [c],
            }
            for c in (conflicts + same_source)[:SAMPLE]
        ],
        tells_us="Search and pages show one name per node and language.",
        does_not_tell_us="That the chosen label is the best name (e.g. canonical company spelling).",
    )


def check_sameas(work: Path, keys: list[str]) -> Check:
    scans = load_scans(work, keys)
    n = {k: s["owl_sameas_count"] for k, s in scans.items()}
    return Check(
        "A3.no_owl_sameas",
        "No owl:sameAs anywhere",
        status_of(any(n.values())),
        counts=n,
        evidence=[x for s in scans.values() for x in s["owl_sameas"]][:SAMPLE],
        tells_us="No reasoner or union query can silently merge entities; every identity claim is a reviewable link node.",
        does_not_tell_us="-",
    )


# ------------------------------------------------------------------------------------- A4 provenance
def check_provenance(work: Path, keys: list[str]) -> list[Check]:
    checks = []
    for k in keys:
        d = Path(work) / k
        own_id = all_namespaces()[k] + "id/"
        typed = defaultdict(set)
        dataset_nodes = set()
        for line in lines(d / "typed.tsv"):
            s, c = line.split("\t", 1)
            if s.startswith(own_id):
                if c == VOID_DATASET:
                    dataset_nodes.add(s)
        # nodes that ARE a dataset description: typed void:Dataset, or used as some node's core:sourceDataset
        targets = Counter(line.split("\t", 1)[1] for line in lines(d / "prov.tsv"))
        described_types = {}
        for line in lines(d / "typed.tsv"):
            s, c = line.split("\t", 1)
            if s in targets:
                described_types.setdefault(s, set()).add(c)
        dataset_nodes |= {t for t in targets if t in described_types}
        prov_subjects = (line.split("\t", 1)[0] for line in lines(d / "prov.tsv"))
        own_subjects = (s for s in lines(d / "subjects.txt") if s.startswith(own_id))
        missing = [s for s in sorted_minus(own_subjects, _unique(prov_subjects)) if s not in dataset_nodes]
        # class of the nodes without provenance
        miss_set = set(missing[:200000])
        for line in lines(d / "typed.tsv"):
            s, c = line.split("\t", 1)
            if s in miss_set:
                typed[c].add(s)
        by_class = {c: len(v) for c, v in typed.items()}
        bad_targets = {t: n for t, n in targets.items() if not t.startswith(own_id)}
        undescribed = {t: n for t, n in targets.items() if t.startswith(own_id) and t not in described_types}
        not_void = {
            t: sorted(c.rsplit("/", 1)[-1] for c in described_types[t])
            for t in targets
            if t in described_types and VOID_DATASET not in described_types[t]
        }
        multi = _multi_valued(d / "prov.tsv")
        dangling = list(sorted_minus(lines(d / "own_objects.txt"), lines(d / "subjects.txt")))
        failed = bool(missing) or bool(bad_targets) or bool(dangling)
        c = Check(
            f"A4.provenance.{k}",
            f"{k}: every node has core:sourceDataset pointing to its own source",
            status_of(failed or bool(undescribed), bool(not_void) or bool(multi["count"])),
            counts={
                "own_subjects_without_provenance": len(missing),
                "missing_by_class": by_class,
                "dataset_description_nodes": sorted(dataset_nodes),
                "sourceDataset_targets": dict(targets),
                "targets_outside_own_namespace": bad_targets,
                "targets_without_any_description": undescribed,
                "targets_described_but_not_void_Dataset": not_void,
                "nodes_with_several_sourceDatasets": multi["count"],
                "several_sourceDataset_combinations": multi["combos"],
                "dangling_internal_objects": len(dangling),
            },
            evidence=missing[:SAMPLE] + [f"dangling: {x}" for x in dangling[:SAMPLE]],
            tells_us="Every node in the union can be traced to the download it came from, and no node claims to come "
            "from another source's dataset.",
            does_not_tell_us="That the dataset description itself is accurate (dates, URLs) - that is the per-source manifest's job.",
        )
        if missing:
            c.defects.append(
                {
                    "source": k,
                    "summary": f"{len(missing)} own nodes without core:sourceDataset",
                    "evidence": missing[:10],
                    "by_class": by_class,
                }
            )
        if bad_targets:
            c.defects.append(
                {
                    "source": k,
                    "summary": "core:sourceDataset points outside the source",
                    "evidence": list(bad_targets),
                }
            )
        if dangling:
            c.defects.append(
                {
                    "source": k,
                    "summary": f"{len(dangling)} object IRIs in own namespace never described (no triples, no provenance)",
                    "evidence": dangling[:10],
                }
            )
        if undescribed:
            c.defects.append(
                {
                    "source": k,
                    "summary": "core:sourceDataset targets that are not described in the graph",
                    "evidence": list(undescribed),
                }
            )
        if not_void:
            c.notes.append(
                f"dataset description nodes not typed void:Dataset (they are described, so provenance "
                f"resolves): {not_void}"
            )
        if multi["count"]:
            c.notes.append(
                f"{multi['count']} nodes carry more than one core:sourceDataset (all own): {multi['combos']}"
            )
        checks.append(c)
    return checks


def _unique(it: Iterable[str]) -> Iterator[str]:
    prev = None
    for v in it:
        if v != prev:
            yield v
            prev = v


def _multi_valued(prov: Path) -> dict:
    combos: Counter = Counter()
    n = 0
    cur, vals = None, []
    for line in lines(prov):
        s, t = line.split("\t", 1)
        if s != cur:
            if len(vals) > 1:
                n += 1
                combos[" + ".join(v.rsplit("/", 1)[-1] for v in vals)] += 1
            cur, vals = s, [t]
        else:
            vals.append(t)
    if len(vals) > 1:
        n += 1
        combos[" + ".join(v.rsplit("/", 1)[-1] for v in vals)] += 1
    return {"count": n, "combos": dict(combos)}


def check_external_subjects(work: Path, keys: list[str]) -> Check:
    """Statements whose subject is another graph's node (e.g. a label on an FDA product-code IRI)."""
    scans = load_scans(work, keys)
    per = {
        k: {"subjects": s["external_subjects"], "predicates": s["external_subject_predicates"]}
        for k, s in scans.items()
    }
    bad = {k: v for k, v in per.items() if v["subjects"]}
    return Check(
        "A3.statements_about_other_graphs",
        "No source makes statements about nodes it does not own (only points at them)",
        status_of(False, bool(bad)),
        counts=per,
        evidence=[{"source": k, "samples": scans[k]["external_subject_samples"][:10]} for k in bad],
        tells_us="References into FDA/trials/PubMed graphs are pure pointers; our graphs never re-describe those nodes.",
        does_not_tell_us="-",
    )


ALL_A3 = (
    check_typed_collisions,
    check_vocabulary,
    check_namespaces,
    check_blank_nodes,
    check_shared_datatypes,
    check_predicate_datatypes,
    check_labels,
    check_sameas,
    check_external_subjects,
)


def run_part_a(
    work: Path, keys: list[str], union_sparql=None, parts_sparql=None, loader_parsed=None
) -> list[Check]:
    import time

    out = []
    t0 = time.monotonic()
    out += check_union_count(work, keys, union_sparql, parts_sparql, loader_parsed)
    out[-1].seconds = round(time.monotonic() - t0, 1)
    for fn in ALL_A3:
        t0 = time.monotonic()
        c = fn(work, keys)
        c.seconds = round(time.monotonic() - t0, 1)
        out.append(c)
    t0 = time.monotonic()
    for c in check_provenance(work, keys):
        c.seconds = round(time.monotonic() - t0, 1)
        out.append(c)
    return out


__all__ = ["run_part_a", "PASS", "FAIL", "WARN", "RDFS_LABEL"]


# ------------------------------------------------------------------------------------- prefixes (A3)
PREFIX_DECL = re.compile(r"^\s*@prefix\s+([A-Za-z][\w.-]*)?:\s*<([^>]+)>\s*\.", re.MULTILINE)
SPARQL_PREFIX = re.compile(r"^\s*PREFIX\s+([A-Za-z][\w.-]*)?:\s*<([^>]+)>", re.MULTILINE | re.IGNORECASE)


def declared_prefixes(files_by_source: dict[str, list[str]]) -> dict[str, dict[str, set[str]]]:
    """source -> prefix -> namespaces, from the Turtle files each source ships (ontology.ttl, void.ttl, ...)."""
    out: dict[str, dict[str, set[str]]] = {}
    for key, files in files_by_source.items():
        decl: dict[str, set[str]] = defaultdict(set)
        for f in files:
            if not str(f).endswith(".ttl"):
                continue
            for pfx, ns in PREFIX_DECL.findall(Path(f).read_text(encoding="utf-8", errors="replace")):
                decl[pfx].add(ns)
        out[key] = decl
    return out


def check_prefixes(
    files_by_source: dict[str, list[str]], registry: dict[str, str], own_ns: dict[str, str]
) -> Check:
    """One prefix -> one namespace across all graphs and the shared registry (common.iri.PREFIXES), one
    prefix per namespace, and every graph's own vocabulary registered."""
    decl = declared_prefixes(files_by_source)
    by_prefix: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    by_ns: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for key, d in decl.items():
        for pfx, nss in d.items():
            for ns in nss:
                by_prefix[pfx][ns].add(key)
                by_ns[ns][pfx].add(key)
    for pfx, ns in registry.items():
        by_prefix[pfx][ns].add("common.iri.PREFIXES")
        by_ns[ns][pfx].add("common.iri.PREFIXES")
    clash = {p: {ns: sorted(w) for ns, w in v.items()} for p, v in by_prefix.items() if p and len(v) > 1}
    multi = {
        ns: {p: sorted(w) for p, w in v.items()} for ns, v in by_ns.items() if len([p for p in v if p]) > 1
    }
    unregistered = {
        k: ns + "ns/" for k, ns in own_ns.items() if k in decl and ns + "ns/" not in set(registry.values())
    }
    defects = []
    for p, v in clash.items():
        defects.append(
            {"source": "common", "summary": f"prefix {p}: bound to several namespaces", "evidence": [v]}
        )
    for k, ns in unregistered.items():
        defects.append(
            {
                "source": k,
                "summary": f"vocabulary {ns} has no prefix in common.iri.PREFIXES (shared registry)",
                "evidence": [{p: sorted(n) for p, n in decl[k].items() if ns in n}],
            }
        )
    return Check(
        "A3.prefixes",
        "Prefixes are consistent across all graphs and the shared registry",
        status_of(bool(clash), bool(multi or unregistered)),
        counts={
            "prefixes_declared": {k: len(v) for k, v in decl.items()},
            "prefix_bound_to_several_namespaces": len(clash),
            "namespace_with_several_prefixes": len(multi),
            "own_vocabulary_not_in_registry": len(unregistered),
        },
        evidence=[{"clash": clash}] if clash else [],
        defects=defects,
        notes=[f"namespace with several prefixes (allowed, but confusing in queries): {multi}"]
        if multi
        else [],
        tells_us="A prefixed name (rel:, hci:, cyber:, op:, hub:, core:, ex:) means the same IRI in every graph, "
        "in the hub's query templates and in combined queries.",
        does_not_tell_us="That queries use the prefixes correctly; prefixes are not part of the RDF data itself.",
    )
