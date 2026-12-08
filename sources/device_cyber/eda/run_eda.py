"""Exploratory analysis of the raw device_cyber inputs (ladder step 0). Run BEFORE the converter.

Writes <run-dir>/eda_summary.json (+ prints a short text report). The narrative and the decisions the
numbers drove are in ../EDA.md and ../DECISIONS.md. Accepts the standard flags; only --raw-dir/--run-dir
are used. Non-fatal in run.sh.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import csaf as C  # noqa: E402
from common_args import EXIT_OK, parse_args  # noqa: E402

from common.ids import CVE_RE, CWE_RE, ICSMA_RE  # noqa: E402


def pct(a: int, b: int) -> float | None:
    return round(100 * a / b, 1) if b else None


def quantiles(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0}
    s = sorted(xs)
    q = lambda p: s[min(len(s) - 1, int(p * (len(s) - 1) + 0.5))]  # noqa: E731
    return {"n": len(s), "min": s[0], "p25": q(0.25), "median": median(s), "p75": q(0.75), "max": s[-1]}


def vuln_fix_class(v: C.Vulnerability) -> str:
    cats = {r.category for r in v.remediations}
    if "vendor_fix" in cats:
        return "vendor_fix"
    if cats & {"mitigation", "workaround"}:
        return "mitigation_or_workaround_only"
    if cats & {"none_available", "no_fix_planned"}:
        return "none_available"
    return "no_remediation_listed"


def analyse(raw: Path) -> dict:
    advs = C.load_dir(raw / "csaf")
    out: dict = {"advisories": len(advs)}
    years = Counter(a.year for a in advs)
    out["advisories_per_year"] = dict(sorted(years.items()))
    out["invalid_advisory_ids"] = [a.id for a in advs if not ICSMA_RE.match(a.id)]
    out["advisories_with_updates"] = sum(1 for a in advs if len(a.revisions) > 1)
    out["revisions_per_advisory"] = quantiles([len(a.revisions) for a in advs])
    out["advisories_without_cisa_url"] = [a.id for a in advs if not a.url]
    out["advisory_has_risk_summary"] = sum(1 for a in advs if a.risk_summary)
    # vendors / products
    vend_adv = defaultdict(set)
    prod_adv = defaultdict(set)
    leaves = 0
    vkinds = Counter()
    cpe_in_tree = 0
    for a in advs:
        for p in a.products:
            leaves += 1
            vend_adv[p.vendor].add(a.id)
            prod_adv[(p.vendor, p.product)].add(a.id)
            vkinds[p.version_kind or "none"] += 1
            cpe_in_tree += bool(p.cpe)
    out["vendors"] = len(vend_adv)
    out["vendors_top"] = Counter({k: len(v) for k, v in vend_adv.items()}).most_common(25)
    out["vendors_single_advisory"] = sum(1 for v in vend_adv.values() if len(v) == 1)
    out["vendor_name_variants"] = _variants(vend_adv)
    out["product_families"] = len(prod_adv)
    out["product_families_multi_advisory"] = sum(1 for v in prod_adv.values() if len(v) > 1)
    out["product_leaves"] = leaves
    out["version_kinds"] = dict(vkinds)
    out["product_leaves_with_cpe"] = cpe_in_tree
    out["advisories_multi_vendor"] = [a.id for a in advs if len(a.vendors) > 1]
    # vulnerabilities
    vulns = [(a, v) for a in advs for v in a.vulnerabilities]
    out["vulnerability_entries"] = len(vulns)
    out["vulnerabilities_without_cve"] = [a.id for a, v in vulns if not v.cve]
    cve_adv = defaultdict(set)
    for a, v in vulns:
        if v.cve:
            cve_adv[v.cve].add(a.id)
    out["distinct_cves"] = len(cve_adv)
    out["cves_in_multiple_advisories"] = sum(1 for s in cve_adv.values() if len(s) > 1)
    out["cves_in_multiple_advisories_examples"] = sorted(
        ([c, sorted(s)] for c, s in cve_adv.items() if len(s) > 1), key=lambda x: -len(x[1])
    )[:10]
    out["invalid_cves"] = sorted({v.cve for _, v in vulns if v.cve and not CVE_RE.match(v.cve)})
    out["cves_per_advisory"] = quantiles([len(a.vulnerabilities) for a in advs])
    out["advisories_without_vulnerabilities"] = [a.id for a in advs if not a.vulnerabilities]
    # CWE
    cwe = Counter((v.cwe_id, v.cwe_name) for _, v in vulns if v.cwe_id)
    out["vulnerabilities_without_cwe"] = sum(1 for _, v in vulns if not v.cwe_id)
    out["invalid_cwes"] = sorted({v.cwe_id for _, v in vulns if v.cwe_id and not CWE_RE.match(v.cwe_id)})
    out["distinct_cwes"] = len({k[0] for k in cwe})
    out["cwe_top"] = [[k[0], k[1], n] for k, n in cwe.most_common(25)]
    names = defaultdict(set)
    for (cid, cname), _ in cwe.items():
        names[cid].add(cname)
    out["cwe_ids_with_several_names"] = {k: sorted(v) for k, v in names.items() if len(v) > 1}
    # severity
    sev = Counter()
    ver = Counter()
    nscore = Counter()
    v3 = []
    for _, v in vulns:
        nscore[len(v.scores)] += 1
        for s in v.scores:
            ver[s.version] += 1
        m3 = C.max_cvss(v, "3")
        if m3 is not None:
            v3.append(float(m3))
            sev[_sev(m3)] += 1
        else:
            sev["no_cvss_v3"] += 1
    out["cvss_versions"] = dict(ver)
    out["scores_per_vulnerability"] = dict(sorted(nscore.items()))
    out["severity_v3_max"] = dict(sev)
    out["cvss_v3_base"] = quantiles(v3)
    # remediation
    rc = Counter(r.category for _, v in vulns for r in v.remediations)
    out["remediation_entries"] = sum(rc.values())
    out["remediation_categories"] = dict(rc)
    out["remediation_with_url"] = sum(1 for _, v in vulns for r in v.remediations if r.url)
    out["remediation_with_date"] = sum(1 for _, v in vulns for r in v.remediations if r.date)
    out["remediation_empty_details"] = sum(1 for _, v in vulns for r in v.remediations if not r.details)
    fc = Counter(vuln_fix_class(v) for _, v in vulns)
    out["vulnerability_fix_class"] = dict(fc)
    out["vulnerability_fix_class_pct"] = {k: pct(n, len(vulns)) for k, n in fc.items()}
    adv_fix = Counter()
    for a in advs:
        cl = {vuln_fix_class(v) for v in a.vulnerabilities}
        adv_fix[
            "all_vulns_vendor_fix"
            if cl == {"vendor_fix"}
            else "some_vendor_fix"
            if "vendor_fix" in cl
            else "no_vendor_fix"
        ] += 1
    out["advisory_fix_class"] = dict(adv_fix)
    by_year = defaultdict(Counter)
    for a, v in vulns:
        by_year[a.year][vuln_fix_class(v)] += 1
    out["fix_class_by_year"] = {y: dict(c) for y, c in sorted(by_year.items())}
    out["vulns_with_fixed_status"] = sum(1 for _, v in vulns if v.fixed)
    # vendor_fix whose text looks like a non-fix (data-quality probe)
    nonfix = re.compile(
        r"\b(no (fix|patch)|not (be )?(fixed|patched)|will not|does not plan|end[- ]of[- ]life|no longer supported)\b",
        re.I,
    )
    out["vendor_fix_text_suggesting_no_fix"] = sum(
        1 for _, v in vulns for r in v.remediations if r.category == "vendor_fix" and nonfix.search(r.details)
    )
    # time from advisory to fix: remediation dates (rare) + revision with "fix|patch|update" in summary
    lags = []
    for a, v in vulns:
        for r in v.remediations:
            if r.category == "vendor_fix" and r.date and a.initial_release:
                try:
                    lags.append((date.fromisoformat(r.date[:10]) - a.initial_release).days)
                except ValueError:
                    pass
    out["days_advisory_to_vendor_fix_date"] = quantiles(lags)
    out["impacts_listed"] = sum(1 for _, v in vulns if v.impacts)
    # NVD
    nvd_dir = raw / "nvd"
    if nvd_dir.exists():
        out["nvd"] = _nvd(nvd_dir, vulns, advs)
    kev = raw / "kev" / "known_exploited_vulnerabilities.json"
    if kev.exists():
        k = json.loads(kev.read_text())
        ks = {v["cveID"] for v in k["vulnerabilities"]}
        out["kev_catalog_version"] = k.get("catalogVersion")
        out["kev_hits"] = sorted(ks & set(cve_adv))
    return out


def _sev(score) -> str:
    s = float(score)
    return "CRITICAL" if s >= 9 else "HIGH" if s >= 7 else "MEDIUM" if s >= 4 else "LOW" if s > 0 else "NONE"


def _norm_vendor(n: str) -> str:
    n = re.sub(r"\([^)]*\)", " ", n.lower())
    n = re.sub(r"\b(inc|llc|ltd|corp|corporation|co|company|gmbh|ag|sa|plc|limited|the|and)\b", " ", n)
    return re.sub(r"[^a-z0-9]+", "", n)


def _variants(vend_adv: dict) -> list:
    g = defaultdict(list)
    for v in vend_adv:
        g[_norm_vendor(v)].append(v)
    return sorted(vs for vs in g.values() if len(vs) > 1)


def _nvd(nvd_dir: Path, vulns: list, advs: list) -> dict:
    recs = {}
    for f in nvd_dir.glob("*.json"):
        recs[f.stem] = json.loads(f.read_text())["cve"]
    cves = {v.cve for _, v in vulns if v.cve}
    found = {c for c in cves if c in recs and not recs[c].get("_not_found")}
    res: dict = {"requested": len(cves), "found": len(found), "missing": sorted(cves - found)}
    status = Counter(recs[c].get("vulnStatus") for c in found)
    res["vuln_status"] = dict(status)
    cwe_match = cwe_mismatch = nvd_no_cwe = 0
    examples = []
    score_diff = []
    lag = []
    cpe_n = Counter()
    ref_tags = Counter()
    adv_date = {}
    for a, v in vulns:
        if v.cve and a.initial_release:
            adv_date[v.cve] = min(adv_date.get(v.cve, a.initial_release), a.initial_release)
    for _a, v in vulns:
        r = recs.get(v.cve or "")
        if not r or r.get("_not_found"):
            continue
        ncwes = {
            d["value"]
            for w in r.get("weaknesses", [])
            for d in w.get("description", [])
            if d["value"].startswith("CWE-")
        }
        if not ncwes:
            nvd_no_cwe += 1
        elif v.cwe_id in ncwes:
            cwe_match += 1
        else:
            cwe_mismatch += 1
            if len(examples) < 10:
                examples.append([v.cve, v.cwe_id, sorted(ncwes)])
        m = r.get("metrics", {})
        nscores = [
            x["cvssData"]["baseScore"] for k in ("cvssMetricV31", "cvssMetricV30") for x in m.get(k, [])
        ]
        c3 = C.max_cvss(v, "3")
        if nscores and c3 is not None:
            score_diff.append(round(max(nscores) - float(c3), 1))
        cpe_n[
            sum(len(n.get("cpeMatch", [])) for c in r.get("configurations", []) for n in c.get("nodes", []))
        ] += 1
        for ref in r.get("references", []):
            for t in ref.get("tags", []):
                ref_tags[t] += 1
    for c in found:
        p = recs[c].get("published")
        if p and c in adv_date:
            lag.append((date.fromisoformat(p[:10]) - adv_date[c]).days)
    res["cwe_vs_csaf"] = {
        "match": cwe_match,
        "mismatch": cwe_mismatch,
        "nvd_has_no_cwe": nvd_no_cwe,
        "mismatch_examples": examples,
    }
    res["cvss_v3_nvd_minus_csaf"] = {
        "n": len(score_diff),
        "equal": sum(1 for d in score_diff if d == 0),
        "nvd_higher": sum(1 for d in score_diff if d > 0),
        "nvd_lower": sum(1 for d in score_diff if d < 0),
        "abs_ge_2": sum(1 for d in score_diff if abs(d) >= 2),
    }
    res["days_advisory_to_nvd_published"] = quantiles(lag)
    res["cpe_match_count_per_cve"] = dict(sorted(cpe_n.items())[:15])
    res["cves_with_cpe"] = sum(n for k, n in cpe_n.items() if k > 0)
    res["reference_tags_top"] = ref_tags.most_common(12)
    vendors = Counter()
    for c in found:
        for conf in recs[c].get("configurations", []):
            for n in conf.get("nodes", []):
                for cm in n.get("cpeMatch", []):
                    parts = cm["criteria"].split(":")
                    if len(parts) > 4:
                        vendors[parts[3]] += 1
    res["cpe_vendors_top"] = vendors.most_common(25)
    return res


def main() -> int:
    a = parse_args(__doc__)
    s = analyse(a.raw_dir)
    (a.run_dir / "eda_summary.json").write_text(json.dumps(s, indent=1, default=str))
    print(json.dumps({k: s[k] for k in ("advisories", "distinct_cves", "vendors", "distinct_cwes")}))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
