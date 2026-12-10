"""device_cyber validate: ladder steps 0-6 (spec §8) -> <run-dir>/validation.json. Exit 0 only if passed.

Raw-side numbers are recomputed here from the raw files (NOT read back from transform), so step 3 compares
two independent paths: raw JSON/XML -> python counts  vs  raw -> transform -> N-Triples -> SPARQL counts.
"""

from __future__ import annotations

import csv
import json
import os
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from rdflib import Graph

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cq  # noqa: E402
import csaf as C  # noqa: E402
import cvss  # noqa: E402
import frink as F  # noqa: E402
import iri as I  # noqa: E402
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
        why = cvss.check(r.get("vec") or "", r.get("ver") or "", Decimal(r["b"]))
        if why:
            wrong.append(
                {
                    "score": r["s"],
                    "version": r.get("ver"),
                    "published": r["b"],
                    "vector": r.get("vec"),
                    "why": why,
                }
            )
            continue
        if r.get("sev") and r.get("sev") != cvss.severity_for(r.get("ver"), Decimal(r["b"])):
            sev_wrong.append(
                {"score": r["s"], "version": r.get("ver"), "base": r["b"], "severity": r.get("sev")}
            )
    by_ver = dict(sorted(Counter(r.get("ver") for r in rows).items()))
    out.append((2, "CVSS base score agrees with its vector (v2.0, v3.x recomputed; v4.0 vector well-formed, "
                   "score 0-10); cvssVersion = vector version", not wrong,
                {"checked": len(rows), "by_version": by_ver, "mismatched": wrong[:20]}))  # fmt: skip
    out.append((2, "CVSS severity label = band of base score (v2.0 bands for v2)", not sev_wrong,
                {"checked": len(rows), "mismatched": sev_wrong[:20]}))  # fmt: skip
    rows = sel(
        PFX
        + """SELECT ?v ?m ?sev (MAX(?b) AS ?mx) WHERE { ?v a cyber:Vulnerability .
        OPTIONAL { ?v cyber:hasScore ?s . ?s cyber:baseScore ?b ; cyber:cvssVersion ?ver FILTER(STRSTARTS(?ver, "3.")) }
        OPTIONAL { ?v cyber:maxCvssV3 ?m } OPTIONAL { ?v cyber:severity ?sev } }
        GROUP BY ?v ?m ?sev"""
    )
    bad = [r for r in rows if (r.get("mx") is None) != (r.get("m") is None) or (r.get("mx") is not None and (
           Decimal(r.get("m")) != Decimal(r.get("mx")) or (r.get("sev") or "") != cvss.severity(Decimal(r.get("mx")))))]  # fmt: skip
    out.append((2, "vulnerability maxCvssV3 / severity = max over its CVSS 3.x scores (none if it has none)", not bad,
                {"checked": len(rows), "mismatched": bad[:20]}))  # fmt: skip
    return out


CY_Q = {
    "links": """SELECT ?p ?code ?conf ?m ?st WHERE { ?l cyber:linkType "product-productcode" ; cyber:linkSubject ?p ;
                cyber:linkObject ?code ; cyber:matchScore ?conf ; cyber:method ?m ; cyber:reviewStatus ?st }""",
    "ap": """SELECT ?a ?y ?ap ?p WHERE { ?a cyber:advisoryYear ?y ; cyber:hasAffectedProduct ?ap .
             ?ap cyber:ofProduct ?p }""",
    "years": "SELECT ?y WHERE { ?a a cyber:Advisory ; cyber:advisoryYear ?y }",
    "vuln": "SELECT ?a ?v WHERE { ?a cyber:hasVulnerability ?v }",
    "aff": "SELECT ?a ?v ?ap WHERE { ?v cyber:affects ?ap . ?ap cyber:inAdvisory ?a }",
    "fix": """SELECT DISTINCT ?a ?v WHERE { ?r cyber:remediates ?v ; cyber:inAdvisory ?a ;
              cyber:category "vendor_fix" }""",
    "score": """SELECT ?a ?v ?b WHERE { ?v cyber:hasScore ?s . ?s cyber:inAdvisory ?a ; cyber:baseScore ?b ;
                cyber:cvssVersion ?ver FILTER(STRSTARTS(?ver, "3")) }""",
    "kev": "SELECT ?v WHERE { ?v cyber:knownExploited true }",
}


def category_year_from_graph(sel, min_conf: Decimal, first_year: int) -> dict[tuple[str, int], dict]:
    """The hub table recomputed from the graph alone (links, affected products, scores, remediations, KEV)."""
    g = {k: sel(PFX + q) for k, q in CY_Q.items()}
    best: dict[str, dict[str, tuple]] = defaultdict(dict)  # code -> product -> (conf, {methods}, {statuses})
    for r in g["links"]:
        conf, code = Decimal(r["conf"]), r["code"].rsplit("/", 1)[-1].upper()
        if r["st"] == "rejected" or (r["st"] != "accepted" and conf < min_conf):
            continue
        prev = best[code].get(r["p"])
        if prev is None or conf > prev[0]:
            best[code][r["p"]] = (conf, {r["m"]}, {r["st"]})
        elif conf == prev[0]:
            prev[1].add(r["m"])
            prev[2].add(r["st"])
    year = {r["a"]: int(str(r["y"])[:4]) for r in g["ap"]}
    aps_of: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))  # product -> advisory -> aps
    for r in g["ap"]:
        aps_of[r["p"]][r["a"]].add(r["ap"])
    vulns, aff, fix, kev = defaultdict(set), defaultdict(set), {(r["a"], r["v"]) for r in g["fix"]}, set()
    for r in g["vuln"]:
        vulns[r["a"]].add(r["v"])
    for r in g["aff"]:
        aff[(r["a"], r["v"])].add(r["ap"])
    kev = {r["v"] for r in g["kev"]}
    score: dict[tuple, Decimal] = {}
    for r in g["score"]:
        k = (r["a"], r["v"])
        score[k] = max(score.get(k, Decimal(-1)), Decimal(r["b"]))
    last = max(int(str(r["y"])[:4]) for r in g["years"])
    out = {}
    for code, prods in best.items():
        per = {y: {"adv": set(), "cve": {}} for y in range(first_year, last + 1)}
        advs: dict[str, set] = defaultdict(set)
        for p in prods:
            for a, aps in aps_of[p].items():
                advs[a] |= aps
        for a, aps in advs.items():
            y = year[a]
            if y not in per:
                continue
            per[y]["adv"].add(a)
            for vu in vulns[a]:
                if aff.get((a, vu)) and not aff[(a, vu)] & aps:
                    continue
                d = per[y]["cve"].setdefault(vu, {"fix": False, "score": Decimal(-1)})
                d["fix"] |= (a, vu) in fix
                d["score"] = max(d["score"], score.get((a, vu), Decimal(-1)))
        confs = [x[0] for x in prods.values()]
        for y, d in per.items():
            cv = d["cve"]
            mx = max([x["score"] for x in cv.values()] or [Decimal(-1)])
            out[(code, y)] = {
                "advisories": len(d["adv"]), "cves": len(cv),
                "cves_with_vendor_fix": sum(1 for x in cv.values() if x["fix"]),
                "max_cvss": mx if mx >= 0 else None,
                "critical_or_high_cves": sum(1 for x in cv.values() if x["score"] >= 7),
                "known_exploited_cves": sum(1 for vu in cv if vu in kev),
                "linked_products": len(prods), "link_confidence_max": max(confs), "link_confidence_min": min(confs),
                "methods": [x[1] for x in prods.values()], "statuses": [x[2] for x in prods.values()],
            }  # fmt: skip
    return out


def category_year_diff(csv_path: Path, sel, min_conf: Decimal, first_year: int) -> dict:
    exp = category_year_from_graph(sel, min_conf, first_year)
    rows = list(csv.DictReader(open(csv_path, encoding="utf-8"))) if csv_path.exists() else []
    got = {(r["product_code"], int(r["year"])): r for r in rows}
    diffs = [f"row {k} missing from CSV" for k in sorted(set(exp) - set(got))]
    diffs += [f"row {k} in CSV but not derivable from the graph" for k in sorted(set(got) - set(exp))]
    num = ("advisories", "cves", "cves_with_vendor_fix", "critical_or_high_cves", "known_exploited_cves",
           "linked_products")  # fmt: skip
    for k in sorted(set(exp) & set(got)):
        e, r = exp[k], got[k]
        bad = [c for c in num if int(r[c]) != e[c]]
        if (Decimal(r["max_cvss"]) if r["max_cvss"] else None) != e["max_cvss"]:
            bad.append("max_cvss")
        if (Decimal(r["link_confidence_max"]), Decimal(r["link_confidence_min"])) != (
            e["link_confidence_max"], e["link_confidence_min"]):  # fmt: skip
            bad.append("link_confidence")
        n, f = int(r["cves"]), int(r["cves_with_vendor_fix"])
        if r["share_cves_vendor_fix"] != (f"{f / n:.3f}" if n else ""):
            bad.append("share_cves_vendor_fix")
        # per product, the method/status of its best candidate (ties: any of the tied ones)
        if not set(r["link_methods"].split()) <= set().union(*e["methods"]) or not all(
            set(r["link_methods"].split()) & m for m in e["methods"]
        ):
            bad.append("link_methods")
        if not set(r["link_review_status"].split()) <= set().union(*e["statuses"]):
            bad.append("link_review_status")
        if bad:
            diffs.append(f"{k}: {', '.join(bad)}")
    return {"rows_csv": len(got), "rows_graph": len(exp), "differences": len(diffs), "examples": diffs[:20]}


def raw_metrics(raw: Path) -> dict:
    """Step-3 raw side, read with the trace's own readers (plain json / ElementTree), not csaf.py, cwe.py or
    transform.py. Only the vendor and product counts go through linking/frink: canonical vendors and product
    families are a matching policy (D5, D6), not a parse, and the trace checks the names as published."""
    files = sorted((raw / "csaf").rglob("icsma-*.json"))
    advs = [RT.read_csaf(f) for f in files]
    vulns = [(a_, x) for a_ in advs for x in a_["vulns"]]
    cves = sorted({x["cve"] for _, x in vulns})
    rems = [r for _, x in vulns for r in x["remediations"]]
    m: dict = {
        "advisories": len(advs),
        "distinct_cves": len(cves),
        "advisory_vulnerability_pairs": len(vulns),
        "remediations": len(rems),
        "affected_products": sum(len(a_["products"]) for a_ in advs),
        "scores": sum(len(x["scores"]) for _, x in vulns),
        "revisions": sum(len(a_["revisions"]) for a_ in advs),
        "cwes_used": len({x["cwe"] for _, x in vulns if x["cwe"]}),
        "sum_csaf_base_scores": str(sum((sc[2] for _, x in vulns for sc in x["scores"]), Decimal(0))),
        "remediation_urls": sum(1 for r in rems if r[4]),
        "advisories_without_vendor_fix": sum(
            1 for a_ in advs if not any(r[1] == "vendor_fix" for x in a_["vulns"] for r in x["remediations"])
        ),
    }
    csaf_advs = C.load_dir(raw / "csaf")  # policy counts only (see docstring)
    m["vendors"] = len({cv for a_ in csaf_advs for p in a_.products if p.vendor
                        for cv in L.canonical_vendors(p.vendor)})  # fmt: skip
    m["products"] = len(F.canonical_products(csaf_advs))
    for cat, n in Counter(r[1] for r in rems).items():
        m["remediations_" + cat] = n
    best: dict[str, Decimal] = {}
    for _, x in vulns:
        v3 = [sc[2] for sc in x["scores"] if (sc[1] or "").startswith("CVSS:3.")]
        if v3:
            best[x["cve"]] = max(best.get(x["cve"], max(v3)), max(v3))
    for sev, n in Counter(cvss.severity(sc) for sc in best.values()).items():
        m["cves_severity_" + sev] = n
    m["cves_with_cvss_v3"] = len(best)
    kev_p = raw / "kev" / "known_exploited_vulnerabilities.json"
    if kev_p.exists():
        kev = {x["cveID"] for x in json.loads(kev_p.read_text())["vulnerabilities"]}
        m["kev_cves"] = len(kev & set(cves))
    nvd = {}
    for c in cves:
        f = raw / "nvd" / f"{c}.json"
        if f.exists():
            nvd[c] = json.loads(f.read_text())["cve"]
    m["cves_in_nvd"] = sum(1 for c in cves if c in nvd and not nvd[c].get("_not_found"))
    m["cves_missing_nvd_file"] = sum(1 for c in cves if c not in nvd)
    cat = RT.read_cwe_catalog(raw / "cwe" / "cwec_latest.xml.zip")
    nvd_cwe = {d["value"] for r in nvd.values() for wk in r.get("weaknesses", [])
               for d in wk.get("description", []) if CWE_RE.match(d["value"])}  # fmt: skip
    csaf_cwe = {x["cwe"] for _, x in vulns if x["cwe"]}
    keep, missing, stack = set(), set(), list(csaf_cwe | nvd_cwe)
    while stack:
        c = stack.pop()
        if c in keep or c in missing:
            continue
        if c not in cat:
            missing.add(c)
            continue
        keep.add(c)
        stack.extend(cat[c][1])
    m["weaknesses"] = len(keep) + len(missing)
    m["cwes_missing_from_catalog"] = len(missing)
    m["cwes_csaf_missing_from_catalog"] = len(missing & csaf_cwe)
    m["cwes_nvd_only_missing_from_catalog"] = len(missing - csaf_cwe)
    m["cwes_nvd_named_categories"] = sorted(c for c in nvd_cwe if c in cat and cat[c][0] != "Weakness")
    m["cwes_csaf_named_categories"] = sorted(c for c in csaf_cwe if c in cat and cat[c][0] != "Weakness")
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


# Required checks that may be skipped, and only in explicit offline mode (DC_OFFLINE=1: CI and local builds
# without network or Jena). In production every required check must run: a skip fails the build.
OFFLINE_SKIPPABLE = {"riot --validate", "linked product-code IRIs exist on FRINK (live)"}
PRECISION_TARGET = Decimal(os.environ.get("DC_PRECISION_TARGET", "0.80"))
FLOOR_SHARE = 0.9  # a count may not fall below 90% of the previous successful run without a look


def previous_checks(a) -> dict[str, dict]:
    """name -> check of the previous successful run's validation.json ({} on the first run)."""
    if not a.prev_run_id:
        return {}
    f = a.source_dir / "runs" / a.prev_run_id / "validation.json"
    if not f.exists():
        return {}
    d = json.loads(f.read_text())
    return {c["name"]: c for st in d["steps"].values() for c in st["checks"]}


def floor(prev: dict, name: str, key: str) -> int:
    """At least 1, and at least 90% of the same count in the previous run."""
    old = (prev.get(name) or {}).get(key)
    return max(1, int(FLOOR_SHARE * old)) if isinstance(old, int | float) else 1


CATEGORY_YEAR_CHECK = "category_year.csv = every row recomputed from the graph by SPARQL"


def category_year_floor(prev: dict, cut: Decimal) -> int:
    """Row floor for category_year.csv: 90% of the previous run's rows when it used the same cut-off, else 1.
    A deliberate change of cut-off (D28: 0.25 -> 0.50) drops rows by design, so it starts a new floor history;
    runs before D28 did not record their cut-off and count as a different one."""
    same = (prev.get(CATEGORY_YEAR_CHECK) or {}).get("min_confidence") == f"{cut:.2f}"
    return floor(prev, CATEGORY_YEAR_CHECK, "rows_csv") if same else 1


class DcReport(v.ValidationReport):
    """common.ValidationReport plus a 'pending' check status: work that cannot happen inside validate (the
    team's review, step 5; q04, which federates to :3031 and runs on :3040 after the load, step 6). A pending
    check is neither a pass nor a skip: the summary reports it as pending, and any other skip in steps 1-6
    fails the gate (unexpected_skips)."""

    def pending(self, step: int, name: str, **details) -> None:
        key = v.STEPS[step]
        self.data["steps"][key]["checks"].append(
            {"name": name, "status": "pending", "required": False, **details}
        )
        self._rollup(key)

    def _rollup(self, key: str) -> None:
        super()._rollup(key)
        st = self.data["steps"][key]
        sts = [c["status"] for c in st["checks"]]
        if "pending" in sts and st["status"] not in ("fail", "warn"):
            st["status"] = "pending" if all(x == "pending" for x in sts) else "pass"

    def tally(self) -> dict[str, int]:
        return dict(Counter(c["status"] for st in self.data["steps"].values() for c in st["checks"]))

    def pending_names(self) -> list[str]:
        return [
            c["name"] for st in self.data["steps"].values() for c in st["checks"] if c["status"] == "pending"
        ]


def unexpected_skips(rep_: v.ValidationReport, offline: bool) -> list[str]:
    """Every skipped check in steps 1-6, except riot / live FRINK with DC_OFFLINE=1. Work that is pending
    by design (review, q04) is recorded as 'pending', not 'skip', so it is not counted here."""
    out = []
    for key, st in rep_.data["steps"].items():
        if st["step"] not in (1, 2, 3, 4, 5, 6):
            continue
        for c in st["checks"]:
            if c["status"] == "skip" and not (offline and c["name"] in OFFLINE_SKIPPABLE):
                out.append(f"{key}: {c['name']}")
    return out


def review_precision() -> dict | None:
    """Precision over every decided verdict in the full and the sample review sheet."""
    verdicts = [x for x in TR.load_verdicts().values() if x in ("correct", "wrong")]
    if not verdicts:
        return None
    return v.precision_summary(verdicts.count("correct"), len(verdicts))


def main() -> int:
    a = parse_args(__doc__)
    rep = DcReport("device_cyber", a.run_id)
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
    offline = os.environ.get("DC_OFFLINE") == "1"
    prev = previous_checks(a)
    advs = [RT.read_csaf(f) for f in sorted((raw / "csaf").rglob("icsma-*.json"))]
    rep.check(
        2,
        "advisory ids ICSMA-YY-DDD-NN",
        (x := v.id_validity([a_["id"] for a_ in advs], lambda s_: bool(ICSMA_RE.match(s_))))["valid_rate"]
        == 1.0
        and x["checked"] >= floor(prev, "advisory ids ICSMA-YY-DDD-NN", "checked"),
        **x,
    )
    cves = [x_["cve"] for a_ in advs for x_ in a_["vulns"]]
    rep.check(
        2,
        "CVE ids",
        (x := v.id_validity(cves, lambda s_: bool(CVE_RE.match(s_))))["valid_rate"] == 1.0
        and x["empty"] == 0,
        **x,
    )
    cwes = [x_["cwe"] for a_ in advs for x_ in a_["vulns"]]
    rep.check(
        2,
        "CWE ids (CSAF)",
        (x := v.id_validity(cwes, lambda s_: bool(CWE_RE.match(s_))))["valid_rate"] == 1.0,
        **x,
    )
    rep.check(2, "advisory initial release dates parse", all(a_["initial"] for a_ in advs),
              missing=[a_["id"] for a_ in advs if not a_["initial"]])  # fmt: skip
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
        (x := v.id_validity(codes, is_product_code))["valid_rate"] == 1.0
        and x["checked"] >= floor(prev, "linked product codes ^[A-Z]{3}$", "checked"),
        **x,
    )
    dev = F.read_tsv(raw / "frink" / "devices.tsv")
    dis = [d["di"].rsplit("/", 1)[-1] for d in dev if "/gs1/" in d.get("di", "")]
    x = v.id_validity(dis, lambda s_: normalize_gtin14(s_) is not None)
    rep.check(2, "GS1 DIs of linked UDI records (check digit)", x["valid_rate"] == 1.0
              and x["checked"] >= floor(prev, "GS1 DIs of linked UDI records (check digit)", "checked"), **x)  # fmt: skip
    cpes = [r_["c"] for r_ in sel(PFX + "SELECT ?c WHERE { ?m cyber:criteria ?c }")]
    rep.check(
        2,
        "CPE 2.3 match strings",
        (x := v.id_validity(cpes, lambda s_: s_.startswith("cpe:2.3:") and s_.count(":") == 12))["valid_rate"]
        == 1.0
        and x["checked"] >= floor(prev, "CPE 2.3 match strings", "checked"),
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
    tr = RT.run_trace(raw, sel, "all", nvd_sample=None)
    write_json_atomic(a.run_dir / "record_trace.json", tr)
    rep.check(3, "record-level trace: every advisory field by field vs raw CSAF (independent reader)",
              tr["advisories_with_differences"] == 0, traced=tr["traced"],
              differences=tr["advisory_differences"], raw_data_notes=tr["raw_data_notes_total"])  # fmt: skip
    rep.check(3, "record-level trace: NVD and KEV fields of every CVE vs cached NVD JSON / KEV catalog",
              tr["nvd_differences_total"] == 0, cves=tr["nvd_cves_traced"], seed=tr["seed"],
              differences=tr["nvd_differences"])  # fmt: skip
    cy = category_year_diff(
        a.out_dir / "category_year.csv", sel, TR.CATEGORY_YEAR_MIN_CONFIDENCE, TR.FIRST_YEAR
    )
    cy_floor = category_year_floor(prev, TR.CATEGORY_YEAR_MIN_CONFIDENCE)
    rep.check(3, CATEGORY_YEAR_CHECK, cy["differences"] == 0 and cy["rows_csv"] >= cy_floor,
              min_confidence=f"{TR.CATEGORY_YEAR_MIN_CONFIDENCE:.2f}", rows_floor=cy_floor, **cy)  # fmt: skip
    rep.check(3, "every product node reached from an affected product; none merges raw product names that differ in letters or digits ('+' = 'plus')",
              not tr["product_merges"] and not tr["product_nodes_not_reached"]
              and tr["product_nodes_traced"] == tr["product_nodes_in_graph"],
              merges=tr["product_merges"][:20], product_nodes_traced=tr["product_nodes_traced"],
              product_nodes_in_graph=tr["product_nodes_in_graph"],
              not_reached=tr["product_nodes_not_reached"])  # fmt: skip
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
        rep.check(4, "linked product-code IRIs exist on FRINK (live)", None,
                  reason="DC_OFFLINE=1" if offline else "FRINK unreachable")  # fmt: skip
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
    unknown = rm["distinct_cves"] - rm["cves_in_nvd"] - rm["cves_missing_nvd_file"]
    rep.check(
        4,
        "every CVE answered by NVD; at most 5% (min 1) unknown to NVD",
        rm["cves_missing_nvd_file"] == 0 and unknown <= max(1, int(0.05 * rm["distinct_cves"])),
        rate=round(nv, 4),
        unknown_to_nvd=unknown,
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
        missing=rm["cwes_nvd_only_missing_from_catalog"],
        categories_named=rm["cwes_nvd_named_categories"],
    )
    vend = sel(
        PFX
        + 'SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { ?l cyber:linkType "vendor-labeler" ; cyber:linkSubject ?s }'
    )[0]["n"]
    cut = f"{TR.CATEGORY_YEAR_MIN_CONFIDENCE:.2f}"  # the category_year cut-off (D28); the name carries it, so a change
    # of cut-off starts a new floor history instead of failing against the old cut-off's count
    prod = sel(
        PFX
        + 'SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { ?l cyber:linkType "product-productcode" ; cyber:linkSubject ?s ; '
        + f"cyber:matchScore ?c FILTER(?c >= {cut}) }}"
    )[0]["n"]
    n_v = "vendors with >= 1 FDA labeler candidate (>= 90% of previous run)"
    rep.check(4, n_v, int(vend) >= floor(prev, n_v, "vendors_linked"),
              vendors_linked=int(vend), vendors=rm["vendors"], rate=round(int(vend) / rm["vendors"], 3))  # fmt: skip
    n_p = f"products with >= 1 product-code candidate, confidence >= {cut} (>= 90% of previous run)"
    rep.check(4, n_p, int(prod) >= floor(prev, n_p, "products_linked"),
              products_linked=int(prod), products=rm["products"], rate=round(int(prod) / rm["products"], 3))  # fmt: skip
    multi = " ".join(f"<{I.product(vn, pn)}>" for vn, pn in sorted(L.MULTI_DEVICE_PRODUCTS))
    guards_q = {**GUARDS, "fda_link_on_multi_device_product": PFX + "SELECT (COUNT(*) AS ?n) WHERE { "
                f"VALUES ?p {{ {multi} }} ?l cyber:linkSubject ?p }}"}  # fmt: skip
    guards = v.run_guard_queries(guards_q, lambda q: int(next(iter(g.query(q)))[0]))
    rep.check(4, "guard queries (must all be 0)", guards["ok"], **guards)
    sus = L.unreviewed_multi_device_suspects(C.load_dir(raw / "csaf"))
    rep.check(4, "product nodes whose CSAF leaves name several models are reviewed (linking.MULTI_DEVICE_PRODUCTS "
                 "/ REVIEWED_SINGLE_DEVICE)", not sus, required=False,
              unreviewed={f"{k[0]} | {k[1]}": v_[:5] for k, v_ in sus.items()})  # fmt: skip

    # 5 human spot-check
    pr = review_precision()
    if pr is None:
        rc = a.run_dir / "review_candidates.csv"
        rep.pending(5, "product -> product-code candidates reviewed (eval/review/device_cyber[_sample].csv)",
                    reason="team review not done yet: no verdicts in the sheets",
                    candidates=sum(1 for _ in open(rc)) - 1 if rc.exists() else None)  # fmt: skip
    else:
        # warn, not fail, below target: the target is not agreed yet, and rejected candidates are dropped from
        # category_year whatever the precision (D15). Never a literal pass.
        rep.check(5, f"product -> product-code precision, Wilson 95% low >= {PRECISION_TARGET}",
                  Decimal(str(pr["wilson95_low"])) >= PRECISION_TARGET, required=False, **pr)  # fmt: skip

    # 6 competency queries (offline on the built graph; SERVICE queries run on :3040 via cq.py)
    for res in cq.run_all(sel, rm):
        if res["status"] == "skip" and res.get("reason") == "endpoint only":
            rep.pending(6, res["query"], reason="federated SERVICE query: runs on :3040 after the load (cq.py)",
                        description=res["description"])  # fmt: skip
            continue
        rep.check(6, res["query"], None if res["status"] == "skip" else res["status"] == "pass",
                  rows=res.get("rows"), seconds=res.get("seconds"), errors=res.get("errors"), description=res["description"])  # fmt: skip

    skips = unexpected_skips(rep, offline)
    rep.check(4, "no check skipped in steps 1-6 (skips allowed only with DC_OFFLINE=1: riot, live FRINK; "
                 "review and q04 are reported as pending)", not skips, skipped=skips, offline=offline)  # fmt: skip
    rep.data["pending"] = rep.pending_names()

    rep.interpret(
        [
            "the graph is well-formed RDF, conforms to the SHACL shapes and uses only declared vocabulary",
            "every advisory, CVE, remediation, score, affected product and revision in the raw CSAF files is in the graph exactly once (counts and CVSS sums reconcile), and field by field (record-level trace, independent reader)",
            "every CVE's NVD and KEV fields equal the cached NVD JSON and KEV catalog",
            "identifiers (ICSMA, CVE, CWE, product codes, CPE) are well-formed and every link target exists in the FRINK snapshot",
            "the competency questions return the expected facts on this snapshot (17 on the built graph; q04 federates to :3031 and runs on :3040 via cq.py)",
            "category_year.csv equals the same table recomputed from the graph, row by row",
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
        {"validation_passed": rep.passed, "checks": rep.tally(), "pending": rep.pending_names(),
         "steps": {k: s_["status"] for k, s_ in rep.data["steps"].items()}}
    )  # fmt: skip
    m.save()
    t = rep.tally()
    rep_line = f"{t.get('pass', 0)} passed, {t.get('pending', 0)} pending" + "".join(
        f", {t[k]} {k}" for k in ("warn", "skip", "fail") if t.get(k)
    )
    print(
        f"[device_cyber validate] passed={rep.passed} ({rep_line}) "
        + " ".join(f"{k}={s_['status']}" for k, s_ in rep.data["steps"].items())
    )
    for n in rep.pending_names():
        print(f"  pending: {n}")
    return EXIT_OK if rep.passed else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
