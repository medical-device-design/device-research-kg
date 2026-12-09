"""device_cyber validate: ladder steps 0-6 (spec §8) -> <run-dir>/validation.json. Exit 0 only if passed.

Raw-side numbers are recomputed here from the raw files (NOT read back from transform), so step 3 compares
two independent paths: raw JSON/XML -> python counts  vs  raw -> transform -> N-Triples -> SPARQL counts.
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

from rdflib import Graph

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cq  # noqa: E402
import csaf as C  # noqa: E402
import cvss  # noqa: E402
import cwe as W  # noqa: E402
import frink as F  # noqa: E402
import linking as L  # noqa: E402
import record_trace as RT  # noqa: E402
import transform as TR  # noqa: E402
from common_args import EXIT_FAILED, EXIT_OK, parse_args  # noqa: E402

from common import validate as v  # noqa: E402
from common.ids import CVE_RE, CWE_RE, ICSMA_RE, is_product_code, normalize_gtin14  # noqa: E402
from common.manifest import Manifest, write_json_atomic  # noqa: E402

PFX = """PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX cyber: <https://bmedesign.org/device-cyber-kg/ns/>
"""
ID_NS = "https://bmedesign.org/device-cyber-kg/id/"

GUARDS = {
    **v.STANDARD_GUARDS,
    "cve_without_advisory": PFX
    + "SELECT (COUNT(DISTINCT ?v) AS ?n) WHERE { ?v a cyber:Vulnerability FILTER NOT EXISTS { ?a cyber:hasVulnerability ?v } }",
    "remediation_without_vulnerability": PFX
    + "SELECT (COUNT(DISTINCT ?r) AS ?n) WHERE { ?r a cyber:Remediation FILTER NOT EXISTS { ?r cyber:remediates ?v . ?v a cyber:Vulnerability } }",
    "remediation_without_advisory": PFX
    + "SELECT (COUNT(DISTINCT ?r) AS ?n) WHERE { ?r a cyber:Remediation FILTER NOT EXISTS { ?r cyber:inAdvisory ?a . ?a a cyber:Advisory } }",
    "affected_product_without_advisory": PFX
    + "SELECT (COUNT(DISTINCT ?p) AS ?n) WHERE { ?p a cyber:AffectedProduct FILTER NOT EXISTS { ?a cyber:hasAffectedProduct ?p } }",
    "score_without_vulnerability": PFX
    + "SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { ?s a cyber:CvssScore FILTER NOT EXISTS { ?v cyber:hasScore ?s } }",
    "advisory_without_vulnerability": PFX
    + "SELECT (COUNT(DISTINCT ?a) AS ?n) WHERE { ?a a cyber:Advisory FILTER NOT EXISTS { ?a cyber:hasVulnerability ?v } }",
    "dangling_internal_iri": PFX
    + f"""SELECT (COUNT(DISTINCT ?o) AS ?n) WHERE {{ ?s ?p ?o FILTER(isIRI(?o) && STRSTARTS(STR(?o), "{ID_NS}")
      && ?p != rdf:type) FILTER NOT EXISTS {{ ?o a ?t }} FILTER(!STRSTARTS(STR(?o), "{ID_NS}dataset/")) }}""",
    "link_missing_endpoint": PFX
    + "SELECT (COUNT(DISTINCT ?l) AS ?n) WHERE { ?l a cyber:LinkAssertion FILTER NOT EXISTS { ?l cyber:linkSubject ?s ; cyber:linkObject ?o } }",
    "link_subject_not_ours": PFX
    + "SELECT (COUNT(DISTINCT ?l) AS ?n) WHERE { ?l cyber:linkSubject ?s FILTER NOT EXISTS { ?s a ?t } }",
    "sameas_used": "SELECT (COUNT(*) AS ?n) WHERE { ?s <http://www.w3.org/2002/07/owl#sameAs> ?o }",
    "remediation_target_in_other_advisory": PFX
    + """SELECT (COUNT(DISTINCT ?r) AS ?n) WHERE { ?r cyber:appliesTo ?ap ; cyber:inAdvisory ?a .
      FILTER NOT EXISTS { ?ap cyber:inAdvisory ?a } }""",
    "affected_product_in_other_advisory": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE { ?v cyber:affects ?ap . ?ap cyber:inAdvisory ?a .
      FILTER NOT EXISTS { ?a cyber:hasVulnerability ?v } }""",
    "score_in_advisory_not_listing_cve": PFX
    + """SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { ?v cyber:hasScore ?s . ?s cyber:inAdvisory ?a .
      FILTER NOT EXISTS { ?a cyber:hasVulnerability ?v } }""",
}

# local name of an entity IRI must equal its identifier literal (catches IRI/ID drift and hand edits)
ID_PATHS = {
    "advisory": ("cyber:Advisory", "cyber:advisoryId", lambda x: x.upper()),
    "vulnerability": ("cyber:Vulnerability", "cyber:cveId", lambda x: x.upper()),
    "weakness": ("cyber:Weakness", "cyber:cweId", lambda x: x.upper()),
}


def graph_integrity(sel) -> list[tuple[int, str, bool, dict]]:
    """Checks on the built graph itself (not the raw files): identifier uniqueness, IRI = identifier,
    CVSS score = score computed from the vector, severity = band of the score, Vulnerability max score =
    max of its scores. Each returns (ladder step, name, ok, details)."""
    out = []
    for kind, (cls, prop, norm) in ID_PATHS.items():
        rows = sel(PFX + f"SELECT ?s ?id WHERE {{ ?s a {cls} ; {prop} ?id }}")
        dup = sorted(i for i, n in Counter(r["id"] for r in rows).items() if n > 1)
        out.append(
            (
                2,
                f"{kind} identifiers unique across nodes",
                not dup,
                {"checked": len(rows), "duplicates": dup[:20]},
            )
        )
        bad = sorted(r["s"] for r in rows if norm(r["s"].rsplit("/", 1)[-1]) != norm(r["id"]))
        out.append(
            (
                2,
                f"{kind} IRI local name = identifier",
                not bad,
                {"checked": len(rows), "mismatched": bad[:20]},
            )
        )
    rows = sel(
        PFX
        + """SELECT ?s ?b ?vec ?ver ?sev WHERE { ?s a cyber:CvssScore ; cyber:baseScore ?b .
        OPTIONAL { ?s cyber:vector ?vec } OPTIONAL { ?s cyber:cvssVersion ?ver } OPTIONAL { ?s cyber:baseSeverity ?sev } }"""
    )
    wrong, sev_wrong = [], []
    for r in rows:
        try:
            ver, _ = cvss.parse(r["vec"] or "")
            calc = cvss.base_score(r["vec"])
            if calc != Decimal(r["b"]) or ver != r["ver"]:
                wrong.append(
                    {"score": r["s"], "published": r["b"], "computed": str(calc), "vector": r["vec"]}
                )
        except ValueError as e:
            wrong.append({"score": r["s"], "error": str(e)})
            continue
        if r["sev"] and r["sev"] != cvss.severity(Decimal(r["b"])):
            sev_wrong.append({"score": r["s"], "base": r["b"], "severity": r["sev"]})
    out.append((2, "CVSS base score = score computed from its vector (CVSS 3.x spec)", not wrong,
                {"checked": len(rows), "mismatched": wrong[:20]}))  # fmt: skip
    out.append((2, "CVSS severity label = band of base score", not sev_wrong,
                {"checked": len(rows), "mismatched": sev_wrong[:20]}))  # fmt: skip
    rows = sel(
        PFX
        + """SELECT ?v ?m ?sev (MAX(?b) AS ?mx) WHERE { ?v a cyber:Vulnerability ; cyber:hasScore ?s .
        ?s cyber:baseScore ?b . OPTIONAL { ?v cyber:maxCvssV3 ?m } OPTIONAL { ?v cyber:severity ?sev } }
        GROUP BY ?v ?m ?sev"""
    )
    bad = [r for r in rows if r["m"] is None or Decimal(r["m"]) != Decimal(r["mx"])
           or (r["sev"] or "") != cvss.severity(Decimal(r["mx"]))]  # fmt: skip
    out.append((2, "vulnerability maxCvssV3 / severity = max over its CVSS scores", not bad,
                {"checked": len(rows), "mismatched": bad[:20]}))  # fmt: skip
    return out


def raw_metrics(raw: Path) -> dict:
    advs = C.load_dir(raw / "csaf")
    vulns = [(a, x) for a in advs for x in a.vulnerabilities]
    cves = C.all_cves(advs)
    m: dict = {
        "advisories": len(advs),
        "distinct_cves": len(cves),
        "advisory_vulnerability_pairs": len(vulns),
        "remediations": sum(len(x.remediations) for _, x in vulns),
        "affected_products": sum(len(a.products) for a in advs),
        "scores": sum(len(x.scores) for _, x in vulns),
        "revisions": sum(len(a.revisions) for a in advs),
        "vendors": len(
            {cv for a in advs for p in a.products if p.vendor for cv in L.canonical_vendors(p.vendor)}
        ),
        "products": len(F.canonical_products(advs)),
        "cwes_used": len(C.all_cwes(advs)),
        "sum_csaf_base_scores": str(sum((s.base_score for _, x in vulns for s in x.scores), Decimal(0))),
        "remediation_urls": sum(1 for _, x in vulns for r in x.remediations if TR.any_uri(r.url) is not None),
        "advisories_without_vendor_fix": sum(
            1
            for a in advs
            if not any(r.category == "vendor_fix" for x in a.vulnerabilities for r in x.remediations)
        ),
    }
    for cat, n in Counter(r.category for _, x in vulns for r in x.remediations).items():
        m["remediations_" + cat] = n
    best: dict[str, Decimal] = {}
    for _, x in vulns:
        s = C.max_cvss(x, "3")
        if s is not None:
            best[x.cve] = max(best.get(x.cve, s), s)
    for sev, n in Counter(TR.severity(s) for s in best.values()).items():
        m["cves_severity_" + sev] = n
    m["cves_with_cvss_v3"] = len(best)
    kev_p = raw / "kev" / "known_exploited_vulnerabilities.json"
    if kev_p.exists():
        kev = {x["cveID"] for x in json.loads(kev_p.read_text())["vulnerabilities"]}
        m["kev_cves"] = len(kev & set(cves))
    nvd = TR.nvd_records(raw)
    m["cves_in_nvd"] = sum(1 for c in cves if c in nvd and not nvd[c].get("_not_found"))
    m["cves_missing_nvd_file"] = sum(1 for c in cves if c not in nvd)
    cat, _ = W.parse_catalog(raw / "cwe" / "cwec_latest.xml.zip")
    nvd_cwe = {
        d["value"]
        for r in nvd.values()
        for wk in r.get("weaknesses", [])
        for d in wk.get("description", [])
        if d["value"].startswith("CWE-") and d["value"][4:].isdigit()
    }
    csaf_cwe = set(C.all_cwes(advs))
    keep, missing = W.closure(cat, csaf_cwe | nvd_cwe)
    m["weaknesses"] = len(keep) + len(missing)
    m["cwes_missing_from_catalog"] = len(missing)
    m["cwes_csaf_missing_from_catalog"] = len(missing & csaf_cwe)
    m["cwes_nvd_only_missing_from_catalog"] = len(missing - csaf_cwe)
    m["cwes_nvd_named_categories"] = sorted(c for c in nvd_cwe if c in cat and cat[c].kind == "Category")
    m["cwes_csaf_named_categories"] = sorted(c for c in csaf_cwe if c in cat and cat[c].kind == "Category")
    return m


GRAPH_COUNTS = {
    "advisories": "SELECT (COUNT(DISTINCT ?a) AS ?n) WHERE { ?a a cyber:Advisory }",
    "distinct_cves": "SELECT (COUNT(DISTINCT ?v) AS ?n) WHERE { ?v a cyber:Vulnerability }",
    "advisory_vulnerability_pairs": "SELECT (COUNT(*) AS ?n) WHERE { ?a cyber:hasVulnerability ?v }",
    "remediations": "SELECT (COUNT(DISTINCT ?r) AS ?n) WHERE { ?r a cyber:Remediation }",
    "affected_products": "SELECT (COUNT(DISTINCT ?p) AS ?n) WHERE { ?p a cyber:AffectedProduct }",
    "scores": "SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { ?s a cyber:CvssScore }",
    "revisions": "SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { ?s a cyber:Revision }",
    "vendors": "SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { ?s a cyber:Vendor }",
    "products": "SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { ?s a cyber:Product }",
    "cwes_used": "SELECT (COUNT(DISTINCT ?w) AS ?n) WHERE { ?v cyber:hasWeakness ?w }",
    "weaknesses": "SELECT (COUNT(DISTINCT ?w) AS ?n) WHERE { ?w a cyber:Weakness }",
    "sum_csaf_base_scores": "SELECT (SUM(?b) AS ?n) WHERE { ?s a cyber:CvssScore ; cyber:baseScore ?b }",
    "remediation_urls": "SELECT (COUNT(?u) AS ?n) WHERE { ?r a cyber:Remediation ; cyber:url ?u }",
    "advisories_without_vendor_fix": """SELECT (COUNT(DISTINCT ?a) AS ?n) WHERE { ?a a cyber:Advisory
        FILTER NOT EXISTS { ?r cyber:inAdvisory ?a ; cyber:category "vendor_fix" } }""",
    "kev_cves": "SELECT (COUNT(DISTINCT ?v) AS ?n) WHERE { ?v cyber:knownExploited true }",
    "cves_in_nvd": "SELECT (COUNT(DISTINCT ?v) AS ?n) WHERE { ?v cyber:inNvd true }",
    "cves_with_cvss_v3": "SELECT (COUNT(DISTINCT ?v) AS ?n) WHERE { ?v cyber:maxCvssV3 ?s }",
}


def graph_metrics(g: Graph, raw: dict) -> dict:
    out = {}
    for k, q in GRAPH_COUNTS.items():
        val = next(iter(g.query(PFX + q)))[0]
        out[k] = str(Decimal(str(val))) if k == "sum_csaf_base_scores" else int(val or 0)
    for k in raw:
        if k.startswith("remediations_"):
            cat = k[len("remediations_") :]
            out[k] = int(
                next(iter(g.query(PFX + f'SELECT (COUNT(?r) AS ?n) WHERE {{ ?r cyber:category "{cat}" }}')))[
                    0
                ]
            )
        if k.startswith("cves_severity_"):
            sev = k[len("cves_severity_") :]
            out[k] = int(
                next(iter(g.query(PFX + f'SELECT (COUNT(?v) AS ?n) WHERE {{ ?v cyber:severity "{sev}" }}')))[
                    0
                ]
            )
    return out


def live_product_codes(codes: list[str]) -> set[str] | None:
    """Product-code IRIs that exist on FRINK (None if FRINK is unreachable)."""
    if os.environ.get("DC_OFFLINE") == "1":
        return None
    try:
        from common.sparql import SparqlClient, endpoint, values_batches

        sc = SparqlClient(endpoint("frink"), timeout=120)
        found = set()
        for batch in values_batches(sorted(codes), 200):
            vals = " ".join(f"<{c}>" for c in batch)
            rows = sc.select(
                f"SELECT ?pc WHERE {{ VALUES ?pc {{ {vals} }} ?pc a <https://bmedesign.org/medical-device-kg/ns/ProductCode> }}"
            )
            found |= {r["pc"] for r in rows}
        return found
    except Exception as e:  # noqa: BLE001
        print(f"[device_cyber validate] FRINK live check skipped: {e!r}")
        return None


def review_precision() -> dict | None:
    """Precision over every decided verdict in the full and the sample review sheet."""
    verdicts = [x for x in TR.load_verdicts().values() if x in ("correct", "wrong")]
    if not verdicts:
        return None
    return v.precision_summary(verdicts.count("correct"), len(verdicts))


def main() -> int:
    a = parse_args(__doc__)
    rep = v.ValidationReport("device_cyber", a.run_id)
    nts = sorted(a.out_dir.glob("*.nt"))
    ttl = [a.out_dir / "ontology.ttl", a.out_dir / "void.ttl"]
    raw = a.raw_dir

    # 0 EDA
    eda = a.run_dir / "eda_summary.json"
    rep.check(0, "eda_summary.json written this run", eda.exists(), required=False, path=str(eda))

    # 1 format
    r = v.riot_validate(nts + [t for t in ttl if t.exists()])
    rep.check(1, "riot --validate", r["ok"], files=r["files"], errors=r["errors"][:5])
    s = v.shacl_validate(nts, HERE / "shapes.ttl", HERE / "ontology.ttl")
    rep.check(1, "shacl", s["ok"], violations=s["violations"], results=s["results"][:20])
    voc = v.vocabulary_check(nts, [HERE / "ontology.ttl"])
    rep.check(1, "vocabulary", voc["ok"], undeclared=voc["undeclared"], triples=voc["triples"])

    # 2 identifiers
    advs = C.load_dir(raw / "csaf")
    rep.check(
        2,
        "advisory ids ICSMA-YY-DDD-NN",
        (x := v.id_validity([a_.id for a_ in advs], lambda s_: bool(ICSMA_RE.match(s_))))["valid_rate"]
        == 1.0,
        **x,
    )
    cves = [x_.cve for a_ in advs for x_ in a_.vulnerabilities]
    rep.check(
        2,
        "CVE ids",
        (x := v.id_validity(cves, lambda s_: bool(CVE_RE.match(s_))))["valid_rate"] == 1.0
        and x["empty"] == 0,
        **x,
    )
    cwes = [x_.cwe_id for a_ in advs for x_ in a_.vulnerabilities]
    rep.check(
        2,
        "CWE ids (CSAF)",
        (x := v.id_validity(cwes, lambda s_: bool(CWE_RE.match(s_))))["valid_rate"] == 1.0,
        **x,
    )
    rep.check(2, "advisory initial release dates parse", all(a_.initial_release for a_ in advs),
              missing=[a_.id for a_ in advs if not a_.initial_release])  # fmt: skip
    g = Graph()
    for f in nts:
        g.parse(f, format="nt")
    sel = cq.rdflib_select(g)
    pc_objs = [
        r_["o"]
        for r_ in sel(
            PFX + 'SELECT DISTINCT ?o WHERE { ?l cyber:linkType "product-productcode" ; cyber:linkObject ?o }'
        )
    ]
    codes = [o.rsplit("/", 1)[-1].upper() for o in pc_objs]
    rep.check(
        2,
        "linked product codes ^[A-Z]{3}$",
        (x := v.id_validity(codes, is_product_code))["valid_rate"] in (1.0, None),
        **x,
    )
    dev = F.read_tsv(raw / "frink" / "devices.tsv")
    dis = [d["di"].rsplit("/", 1)[-1] for d in dev if "/gs1/" in d.get("di", "")]
    x = v.id_validity(dis, lambda s_: normalize_gtin14(s_) is not None)
    rep.check(
        2, "GS1 DIs of linked UDI records (check digit)", x["valid_rate"] in (1.0, None), required=False, **x
    )
    cpes = [r_["c"] for r_ in sel(PFX + "SELECT ?c WHERE { ?m cyber:criteria ?c }")]
    rep.check(
        2,
        "CPE 2.3 match strings",
        (x := v.id_validity(cpes, lambda s_: s_.startswith("cpe:2.3:") and s_.count(":") == 12))["valid_rate"]
        in (1.0, None),
        **x,
    )

    for step, name, ok, details in graph_integrity(sel):
        rep.check(step, name, ok, **details)

    # 3 reconciliation
    rm = raw_metrics(raw)
    gm = graph_metrics(g, rm)
    exp = {k: (float(Decimal(rm[k])) if k == "sum_csaf_base_scores" else rm[k]) for k in gm if k in rm}
    act = {k: (float(Decimal(gm[k])) if k == "sum_csaf_base_scores" else gm[k]) for k in gm if k in rm}
    rec = v.reconcile(exp, act)
    rep.check(
        3,
        "raw vs SPARQL: advisories, CVEs, remediations, products, scores, CWEs, KEV, NVD",
        rec["ok"],
        rows=rec["rows"],
    )
    write_json_atomic(a.run_dir / "raw_metrics.json", rm)
    tr = RT.run_trace(raw, sel, "all", nvd_sample=100)
    write_json_atomic(a.run_dir / "record_trace.json", tr)
    rep.check(3, "record-level trace: every advisory field by field vs raw CSAF (independent reader)",
              tr["advisories_with_differences"] == 0, traced=tr["traced"],
              differences=tr["advisory_differences"], raw_data_notes=tr["raw_data_notes_total"])  # fmt: skip
    rep.check(3, "record-level trace: NVD fields of seeded CVEs vs cached NVD JSON",
              tr["nvd_differences_total"] == 0, cves=tr["nvd_cves_traced"], seed=tr["seed"],
              differences=tr["nvd_differences"])  # fmt: skip
    rep.check(3, "record-level trace: CWE parents vs MITRE XML (ChildOf, view 1000)",
              not tr["cwe_parent_differences"], weaknesses=tr["cwe_nodes_traced"],
              differences=tr["cwe_parent_differences"])  # fmt: skip

    # 4 connections + guards
    snap_codes = {r_["code"] for r_ in F.read_tsv(raw / "frink" / "product_codes.tsv")}
    dangling = sorted(c for c in set(codes) if c not in snap_codes)
    rep.check(
        4,
        "linked product codes exist in FRINK product-code snapshot",
        not dangling,
        dangling=dangling[:20],
        checked=len(set(codes)),
    )
    live = live_product_codes(sorted(set(pc_objs)))
    if live is None:
        rep.check(4, "linked product-code IRIs exist on FRINK (live)", None, reason="offline")
    else:
        miss = sorted(set(pc_objs) - live)
        rep.check(
            4,
            "linked product-code IRIs exist on FRINK (live)",
            not miss,
            missing=miss[:20],
            checked=len(set(pc_objs)),
        )
    labs = {r_["labeler"] for r_ in F.read_tsv(raw / "frink" / "companies.tsv")}
    lab_objs = {
        r_["o"]
        for r_ in sel(
            PFX + 'SELECT DISTINCT ?o WHERE { ?l cyber:linkType "vendor-labeler" ; cyber:linkObject ?o }'
        )
    }
    rep.check(
        4,
        "linked labeler IRIs exist in FRINK snapshot",
        lab_objs <= labs,
        dangling=sorted(lab_objs - labs)[:20],
        checked=len(lab_objs),
    )
    devs = {d["device"] for d in dev}
    dev_objs = {
        r_["o"]
        for r_ in sel(
            PFX + 'SELECT DISTINCT ?o WHERE { ?l cyber:linkType "product-udidevice" ; cyber:linkObject ?o }'
        )
    }
    rep.check(
        4,
        "linked UDI device IRIs exist in FRINK snapshot",
        dev_objs <= devs,
        dangling=sorted(dev_objs - devs)[:20],
        checked=len(dev_objs),
    )
    nv = rm["cves_in_nvd"] / rm["distinct_cves"] if rm["distinct_cves"] else 0
    rep.check(
        4,
        "CVEs resolved in NVD (>= 95%)",
        nv >= 0.95,
        required=False,
        rate=round(nv, 4),
        found=rm["cves_in_nvd"],
        total=rm["distinct_cves"],
        missing_files=rm["cves_missing_nvd_file"],
    )
    rep.check(
        4,
        "CWEs named by CISA resolved in MITRE catalog",
        rm["cwes_csaf_missing_from_catalog"] == 0,
        missing=rm["cwes_csaf_missing_from_catalog"],
        categories_named=rm["cwes_csaf_named_categories"],
    )
    rep.check(
        4,
        "CWEs named by NVD resolved in MITRE catalog",
        rm["cwes_nvd_only_missing_from_catalog"] == 0,
        required=False,
        missing=rm["cwes_nvd_only_missing_from_catalog"],
        categories_named=rm["cwes_nvd_named_categories"],
    )
    vend = sel(
        PFX
        + 'SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { ?l cyber:linkType "vendor-labeler" ; cyber:linkSubject ?s }'
    )[0]["n"]
    prod = sel(
        PFX
        + 'SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { ?l cyber:linkType "product-productcode" ; cyber:linkSubject ?s ; cyber:confidence ?c FILTER(?c >= 0.25) }'
    )[0]["n"]
    rep.check(4, "vendors with >= 1 FDA labeler candidate (informational)", True, required=False,
              vendors_linked=int(vend), vendors=rm["vendors"], rate=round(int(vend) / rm["vendors"], 3))  # fmt: skip
    rep.check(4, "products with >= 1 product-code candidate, confidence >= 0.25 (informational)", True, required=False,
              products_linked=int(prod), products=rm["products"], rate=round(int(prod) / rm["products"], 3))  # fmt: skip
    guards = v.run_guard_queries(GUARDS, lambda q: int(next(iter(g.query(q)))[0]))
    rep.check(4, "guard queries (must all be 0)", guards["ok"], **guards)

    # 5 human spot-check
    pr = review_precision()
    if pr is None:
        rep.check(5, "product -> product-code candidates reviewed (eval/review/device_cyber[_sample].csv)", None,
                  reason="no verdicts yet; every candidate is listed for review", candidates=sum(1 for _ in open(a.run_dir / "review_candidates.csv")) - 1 if (a.run_dir / "review_candidates.csv").exists() else None)  # fmt: skip
    else:
        rep.check(5, "product -> product-code precision (Wilson 95%)", True, required=False, **pr)

    # 6 competency queries (offline on the built graph; SERVICE queries run on :3040 via cq.py)
    for res in cq.run_all(sel, rm):
        rep.check(6, res["query"], None if res["status"] == "skip" else res["status"] == "pass",
                  rows=res.get("rows"), seconds=res.get("seconds"), errors=res.get("errors"), description=res["description"])  # fmt: skip

    rep.interpret(
        [
            "the graph is well-formed RDF, conforms to the SHACL shapes and uses only declared vocabulary",
            "every advisory, CVE, remediation, score, affected product and revision in the raw CSAF files is in the graph exactly once (counts and CVSS sums reconcile)",
            "identifiers (ICSMA, CVE, CWE, product codes, CPE) are well-formed and every link target exists in the FRINK snapshot",
            "the 18 competency questions return the expected facts on this snapshot",
        ],
        [
            "whether the name-based vendor/product -> FDA links are correct: they are candidates with matcher confidence, not measured precision, until eval/review/device_cyber.csv is filled",
            "whether CISA's CSAF content is complete: the CSAF files are retro-converted for 2016-2022 and carry no remediation dates, so time-to-fix cannot be measured",
            "how many devices in the field are vulnerable or were patched; advisories are disclosures, not incident or exploitation counts",
            "anything about devices that never received a CISA advisory (absence of an advisory is not evidence of security)",
        ],
    )
    rep.save(a.run_dir)
    m = Manifest(a.run_dir)
    m.set_tests(
        {"validation_passed": rep.passed, "steps": {k: s_["status"] for k, s_ in rep.data["steps"].items()}}
    )
    m.save()
    print(
        f"[device_cyber validate] passed={rep.passed} "
        + " ".join(f"{k}={s_['status']}" for k, s_ in rep.data["steps"].items())
    )
    return EXIT_OK if rep.passed else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
