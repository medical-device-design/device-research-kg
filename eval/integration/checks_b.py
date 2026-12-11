"""Part B: reference integrity with the EXISTING graphs, and product-code spelling across sources.

B5  every IRI a new graph points at outside its own namespace (from ``ntscan``'s ``refs.tsv``) must exist
    in its target graph: FRINK medical-device-kg (product codes, UDI identifiers, UDI device records,
    labelers, K510/PMA), clinical-trials-kg (:3032) for NCT studies, and for publications the PMID must be
    known to an existing PubMed-bearing graph (legacy :3031 subject ``https://pubmed.ncbi.nlm.nih.gov/<pmid>/``
    or a clinical-trials-kg publication node) - the ``pubmed-kg/id/publication/<pmid>`` target form itself is
    not published anywhere yet (FRINK only serves medical-device-kg; checked 2026-12-08).
B6  product-code IRIs are spelled ``.../product-code/<3 lowercase letters>`` everywhere, literal codes are
    3 uppercase letters and agree with the IRI on the same link node, and no code appears under two spellings
    across the sources, their hub exports and the hub table.
"""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

from eval.integration.results import Check, status_of

MDKG_ID = "https://bmedesign.org/medical-device-kg/id/"
PC_PREFIX = MDKG_ID + "product-code/"
PC_IRI = re.compile(r"^https://bmedesign\.org/medical-device-kg/id/product-code/[a-z]{3}$")
PC_LIT = re.compile(r"^[A-Z]{3}$")
TRIALS_PUB = "https://bmedesign.org/clinical-trials-kg/id/publication/"
PUBMED_URL = "https://pubmed.ncbi.nlm.nih.gov/"
SAMPLE = 25
OWN_NAMESPACES = tuple(
    f"https://bmedesign.org/{n}/"
    for n in (
        "open-payments-kg",
        "hc-device-incidents-kg",
        "device-cyber-kg",
        "device-reliability-kg",
        "device-hub",
    )
)


def read_refs(work: Path, key: str) -> dict[str, tuple[str, int]]:
    out = {}
    f = Path(work) / key / "refs.tsv"
    for line in f.read_text(encoding="utf-8").splitlines():
        iri, typ, n = line.split("\t")
        out[iri] = (typ, int(n))
    return out


def target_of(ref_type: str) -> str | None:
    if ref_type.startswith("mdkg:"):
        return "frink"
    if ref_type == "ctkg:study":
        return "trials"
    if ref_type == "pubmed-kg:publication":
        return "pubmed"
    return None


def check_references(
    work: Path, keys: list[str], remote, documented: dict | None = None
) -> tuple[list[Check], list[dict]]:
    """Returns (checks, dangling rows). ``documented`` maps IRI -> reason for accepted dangling refs."""
    documented = documented or {}
    refs = {k: read_refs(work, k) for k in keys}
    by_target: dict[str, set[str]] = defaultdict(set)
    for _k, r in refs.items():
        for iri, (typ, _n) in r.items():
            t = target_of(typ)
            if t:
                by_target[t].add(iri)
    found: set[str] = set()
    if by_target.get("frink"):
        found |= remote.existing("frink", sorted(by_target["frink"]), "frink_mdkg")
    if by_target.get("trials"):
        found |= remote.existing("trials", sorted(by_target["trials"]), "trials_study")
    pub_found_legacy, pub_found_trials = set(), set()
    if by_target.get("pubmed"):
        pmid = {iri: iri.rsplit("/", 1)[1] for iri in by_target["pubmed"]}
        legacy = remote.existing("legacy", [f"{PUBMED_URL}{p}/" for p in pmid.values()], "legacy_pubmed_url")
        trials = remote.existing("trials", [f"{TRIALS_PUB}{p}" for p in pmid.values()], "trials_publication")
        for iri, p in pmid.items():
            if f"{PUBMED_URL}{p}/" in legacy:
                pub_found_legacy.add(iri)
            if f"{TRIALS_PUB}{p}" in trials:
                pub_found_trials.add(iri)
        target_form = remote.existing("frink", sorted(by_target["pubmed"]), "frink_pubmed_target_form")
        found |= pub_found_legacy | pub_found_trials
    else:
        target_form = set()

    table, dangling_rows = [], []
    for k, r in refs.items():
        per_type: dict[str, Counter] = defaultdict(Counter)
        for iri, (typ, n) in r.items():
            t = target_of(typ)
            if not t:
                per_type[typ]["not_checked"] += 1
                continue
            ok = iri in found
            per_type[typ]["referenced"] += 1
            per_type[typ]["triples"] += n
            if ok:
                per_type[typ]["found"] += 1
            else:
                per_type[typ]["dangling"] += 1
                per_type[typ]["dangling_triples"] += n
                reason = documented.get(iri, "")
                if reason:
                    per_type[typ]["dangling_documented"] += 1
                dangling_rows.append(
                    {"source": k, "type": typ, "iri": iri, "triples": n, "documented_reason": reason}
                )
            if t == "pubmed":
                per_type[typ]["pmid_in_legacy_3031"] += iri in pub_found_legacy
                per_type[typ]["pmid_in_trials_3032"] += iri in pub_found_trials
                per_type[typ]["target_iri_published"] += iri in target_form
        for typ, c in sorted(per_type.items()):
            if "referenced" in c:
                c["dangling_rate"] = round(c["dangling"] / c["referenced"], 6) if c["referenced"] else 0
            table.append({"source": k, "type": typ, **dict(c)})
    undocumented = [d for d in dangling_rows if not d["documented_reason"]]
    by_source = Counter(d["source"] for d in undocumented)
    chk = Check(
        "B5.reference_integrity",
        "Every referenced FDA / trials / PubMed IRI exists in its target graph",
        status_of(bool(undocumented)),
        counts={
            "per_source_and_type": table,
            "referenced_total": sum(len([1 for v in r.values() if target_of(v[0])]) for r in refs.values()),
            "dangling_total": len(dangling_rows),
            "dangling_undocumented": len(undocumented),
            "dangling_undocumented_by_source": dict(by_source),
            "remote": remote.stats(),
        },
        evidence=undocumented[:SAMPLE],
        defects=[
            {
                "source": s,
                "summary": f"{n} referenced IRIs do not exist in their target graph (see dangling list)",
                "evidence": [d["iri"] for d in undocumented if d["source"] == s][:10],
            }
            for s, n in by_source.items()
        ],
        tells_us="Every pointer from the new graphs into the FDA, trials and PubMed graphs lands on a node that exists, "
        "so federated joins lose no rows to typos, case or stale identifiers.",
        does_not_tell_us="That the pointer is the RIGHT node (exact-id links are right by construction; name-based "
        "candidate links need the human review), or that the target graph's own facts are correct.",
    )
    pub_rows = [r for r in table if r["type"] == "pubmed-kg:publication"]
    if pub_rows:
        chk.notes.append(
            "pubmed-kg publication IRIs use the PI target form, which is not published on FRINK or :3031 yet; they "
            "count as found when the PMID exists in the legacy :3031 store or as a clinical-trials-kg publication."
        )
    return [chk], dangling_rows


# ------------------------------------------------------------------------------------------- B6
def read_tsv_col(path: Path, col: int = 0) -> list[str]:
    if not Path(path).exists():
        return []
    return [line.split("\t")[col] for line in Path(path).read_text(encoding="utf-8").splitlines() if line]


def csv_codes(path: Path, col: str = "product_code") -> list[str]:
    if not path or not Path(path).exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return [r[col] for r in csv.DictReader(fh)]


def check_product_code_spelling(
    work: Path,
    keys: list[str],
    exports: dict[str, Path],
    hub_table: Path | None,
    link_pairs: list[dict] | None = None,
) -> Check:
    """``exports``: source key -> its category_year.csv; ``link_pairs``: rows {source, node, literal, iri} for
    nodes that carry both a literal code and a product-code IRI (from SPARQL over the union)."""
    bad_iris, bad_literals, mismatched = [], [], []
    spellings: dict[str, Counter] = defaultdict(Counter)  # code (upper) -> spelling@where counts
    graph_codes: dict[str, set[str]] = {}
    for k in keys:
        codes = set()
        for iri in read_tsv_col(Path(work) / k / "product_code_iris.tsv"):
            if any(
                iri.startswith(ns) for ns in OWN_NAMESPACES
            ):  # a source's own node (e.g. hub product-code-year)
                continue
            if not PC_IRI.match(iri):
                bad_iris.append({"source": k, "iri": iri})
                continue
            c = iri[len(PC_PREFIX) :]
            codes.add(c.upper())
            spellings[c.upper()][f"{c}@{k}:iri"] += 1
        graph_codes[k] = codes
        for line in (Path(work) / k / "product_code_literals.tsv").read_text(encoding="utf-8").splitlines():
            s, p, v = line.split("\t")
            if not PC_LIT.match(v):
                bad_literals.append({"source": k, "node": s, "predicate": p, "value": v})
            spellings[v.upper()][f"{v}@{k}:literal"] += 1
    export_codes = {}
    for k, path in exports.items():
        vals = csv_codes(path)
        export_codes[k] = set(vals)
        for v in set(vals):
            if not PC_LIT.match(v):
                bad_literals.append({"source": k, "file": str(path), "value": v})
            spellings[v.upper()][f"{v}@{k}:category_year.csv"] += 1
    hub_codes = set(csv_codes(hub_table)) if hub_table else set()
    for v in hub_codes:
        if not PC_LIT.match(v):
            bad_literals.append({"source": "hub", "file": str(hub_table), "value": v})
    for r in link_pairs or []:
        if r["literal"].lower() != r["iri"].rsplit("/", 1)[-1]:
            mismatched.append(r)
    variants = {
        c: dict(v)
        for c, v in spellings.items()
        if len({s.split("@")[0] for s in v}) > 2 or any(s.split("@")[0] not in (c, c.lower()) for s in v)
    }
    # every code a source exports must be one the source's graph links, and every code anywhere must be in
    # the hub's FDA code list
    export_vs_graph = {
        k: {
            "in_export_not_graph": sorted(export_codes[k] - graph_codes.get(k, set()))[:SAMPLE],
            "n_in_export_not_graph": len(export_codes[k] - graph_codes.get(k, set())),
        }
        for k in export_codes
    }
    unknown = {
        k: sorted(v - hub_codes)[:SAMPLE] for k, v in graph_codes.items() if hub_codes and v - hub_codes
    }
    failed = bool(bad_iris or bad_literals or mismatched or variants or unknown) or any(
        v["n_in_export_not_graph"] for v in export_vs_graph.values()
    )
    return Check(
        "B6.product_code_spelling",
        "Product codes are spelled identically (lowercase IRI rule, uppercase literals) across sources and hub",
        status_of(failed),
        counts={
            "codes_per_source_graph": {k: len(v) for k, v in graph_codes.items()},
            "codes_per_export": {k: len(v) for k, v in export_codes.items()},
            "hub_table_codes": len(hub_codes),
            "bad_iris": len(bad_iris),
            "bad_literals": len(bad_literals),
            "literal_iri_mismatch_on_link_nodes": len(mismatched),
            "link_nodes_checked": len(link_pairs or []),
            "codes_with_variant_spellings": len(variants),
            "export_vs_graph": export_vs_graph,
            "graph_codes_not_in_hub_code_list": unknown,
        },
        evidence=(bad_iris + bad_literals + mismatched)[:SAMPLE]
        + [{"code": c, "spellings": v} for c, v in list(variants.items())[:SAMPLE]],
        defects=[
            {"source": d.get("source", "?"), "summary": "product-code spelling", "evidence": [d]}
            for d in (bad_iris + bad_literals + mismatched)[:SAMPLE]
        ],
        tells_us="A product code joins across Open Payments, Health Canada, device_cyber, the hub and FRINK by exact "
        "string match; no rows are lost to case or format differences.",
        does_not_tell_us="That the code is the right one for the device (that is link precision, reviewed by humans).",
    )


LINK_PAIRS_QUERY = """SELECT ?node ?p ?literal ?iri WHERE {
  ?node ?p ?literal ; ?q ?iri .
  FILTER(isLiteral(?literal) && STRENDS(LCASE(STR(?p)), "productcode"))
  FILTER(isIRI(?iri) && STRSTARTS(STR(?iri), "https://bmedesign.org/medical-device-kg/id/product-code/"))
}"""
