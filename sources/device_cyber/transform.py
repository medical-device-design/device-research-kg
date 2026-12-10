"""device_cyber transform: raw CSAF + NVD + CWE + KEV + FRINK snapshots -> N-Triples in --out-dir.

Also writes (outside the RDF):
  <out-dir>/category_year.csv          product code x advisory year table for the hub (spec §9)
  <run-dir>/review_candidates.csv      every product -> product-code candidate (for eval/review)
  <run-dir>/review_key.csv             method + confidence per candidate (the blind key)
  <run-dir>/transform_counts.json      raw-side counts used by validate.py (reconciliation)
The whole graph is rebuilt on every run (it is small), so `update` and `full` produce the same layout.
"""

from __future__ import annotations

import csv
import json
import os
import shutil
import sys
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from rdflib import Literal, URIRef
from rdflib.namespace import RDF, RDFS, SKOS, XSD

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import csaf as C  # noqa: E402
import cwe as W  # noqa: E402
import frink as F  # noqa: E402
import iri as I  # noqa: E402
import linking as L  # noqa: E402
from common_args import EXIT_OK, parse_args  # noqa: E402

from common.iri import CORE, DEVICE_CYBER, LINK_SCORE, ref_product_code  # noqa: E402
from common.manifest import Manifest  # noqa: E402
from common.provenance import provenance_triples  # noqa: E402
from common.rdfio import EMAIL_RE, NTriplesWriter, gyear, term_nt  # noqa: E402
from common.void import void_ttl  # noqa: E402


class DistinctNTriplesWriter(NTriplesWriter):
    """Writes each triple once. NVD lists one CWE under several sources (nvd@nist.gov and the CNA), which
    wrote 132 duplicate lines in the 2026-12-08 build; line counts must equal distinct-triple counts."""

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self._seen: set[tuple[str, str, str]] = set()

    def add(self, s, p, o) -> bool:
        if o is None:
            return False
        k = (str(s), str(p), term_nt(o))
        if k in self._seen:
            return False
        self._seen.add(k)
        return super().add(s, p, o)


T = I.term
REVIEW_FILE = Path(os.environ.get("DC_REVIEW_FILE", HERE.parents[1] / "eval" / "review" / "device_cyber.csv"))
SAMPLE_REVIEW_FILE = Path(
    os.environ.get("DC_SAMPLE_REVIEW_FILE", HERE.parents[1] / "eval" / "review" / "device_cyber_sample.csv")
)
# Cut-off for counting a product -> product-code candidate in category_year.csv (D16, D28). 0.50: the blind AI
# review of the 200-row sample gave 69% population precision at >= 0.25 and about 86% at >= 0.50. Links below
# the cut-off stay in the graph with their matchScore; only the derived counts use it. The hub, the competency
# queries (q01, q04, q18) and validate use the same value.
CATEGORY_YEAR_MIN_CONFIDENCE = Decimal("0.50")
FIRST_YEAR = 2016
VERDICT_STATUS = {"correct": "accepted", "wrong": "rejected", "unsure": "unsure"}


def any_uri(u: str | None) -> Literal | None:
    if not u:
        return None
    u = u.strip()
    if not u.lower().startswith(("http://", "https://")) or any(c in u for c in ' <>"{}|^`\\'):
        return None
    return Literal(u, datatype=XSD.anyURI)


def scrub(text: str | None, counts: dict | None = None) -> str | None:
    """Replace e-mail addresses in free text (vendor support contacts) - spec §4: no e-mail in any literal."""
    if not text:
        return text
    new, n = EMAIL_RE.subn("[e-mail removed]", text)
    if n and counts is not None:
        counts["emails_scrubbed"] += n
    return new


def dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")[:19]).replace(tzinfo=timezone.utc)


def severity(score: Decimal) -> str:
    s = float(score)
    return "CRITICAL" if s >= 9 else "HIGH" if s >= 7 else "MEDIUM" if s >= 4 else "LOW" if s > 0 else "NONE"


def fix_class(v: C.Vulnerability) -> str:
    cats = {r.category for r in v.remediations}
    if "vendor_fix" in cats:
        return "vendor_fix"
    if cats & {"mitigation", "workaround"}:
        return "mitigation_or_workaround_only"
    if cats & {"none_available", "no_fix_planned"}:
        return "none_available"
    return "no_remediation_listed"


def item_id(subject: str, target: str) -> str:
    from common.iri import short_hash

    return short_hash(subject, target, n=12)


def resolve_verdict(r: dict) -> str:
    """Final verdict of one review-sheet row: `adjudicated` if filled; else the single verdict; else the two
    verdicts (verdict, verdict_2) when they agree; an unsettled disagreement counts as "unsure".
    Mirrors eval/review/device_cyber_review.py:resolve_verdict (a test checks they agree)."""
    a = (r.get("verdict") or "").strip().lower()
    b = (r.get("verdict_2") or "").strip().lower()
    adj = (r.get("adjudicated") or "").strip().lower()
    if adj:
        return adj
    if a and b and a != b:
        return "unsure"
    return a or b


def load_verdicts(paths: tuple[Path, ...] | None = None) -> dict[str, str]:
    """item_id -> correct / wrong / unsure from the full sheet, then the sample sheet (a verdict in the
    later sheet wins). Rows nobody reviewed are absent, so their links stay "unreviewed"."""
    out: dict[str, str] = {}
    for path in paths if paths is not None else (REVIEW_FILE, SAMPLE_REVIEW_FILE):
        if not path.exists():
            continue
        with open(path, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                v = resolve_verdict(r)
                if v in VERDICT_STATUS:
                    out[r["item_id"]] = v
    return out


def load_reviews(paths: tuple[Path, ...] | None = None) -> dict[str, str]:
    """item_id -> reviewStatus (accepted / rejected / unsure) for reviewed candidates."""
    return {i: VERDICT_STATUS[v] for i, v in load_verdicts(paths).items()}


def nvd_records(raw: Path) -> dict[str, dict]:
    out = {}
    for f in sorted((raw / "nvd").glob("*.json")) if (raw / "nvd").exists() else []:
        wrapped = json.loads(f.read_text())
        out[f.stem] = {**wrapped["cve"], "_fetched_at": wrapped.get("fetched_at")}
    return out


def build(raw: Path, out_dir: Path, run_dir: Path, reviews: dict[str, str] | None = None) -> dict:
    """Write the graph; return the raw-side counts (for the manifest and validate.py)."""
    reviews = load_reviews() if reviews is None else reviews
    advs = C.load_dir(raw / "csaf")
    idx = json.loads((raw / "csaf_index.json").read_text())
    csaf_at = idx["retrieved_at"]
    nvd = nvd_records(raw)
    catalog, cwe_version = W.parse_catalog(raw / "cwe" / "cwec_latest.xml.zip")
    kev_path = raw / "kev" / "known_exploited_vulnerabilities.json"
    kev = {}
    if kev_path.exists():
        kev = {v["cveID"]: v for v in json.loads(kev_path.read_text())["vulnerabilities"]}
    fr = raw / "frink"
    code_labels = {r["code"]: r["label"] for r in F.read_tsv(fr / "product_codes.tsv")}
    companies = F.read_tsv(fr / "companies.tsv")
    brands = F.read_tsv(fr / "brands.tsv")
    devices = F.read_tsv(fr / "devices.tsv")
    datetime.now(timezone.utc)
    ds = {p: I.dataset(p) for p in ("cisa-csaf", "nvd", "cwe", "kev", "fda-name-links")}
    counts: dict = defaultdict(int)
    emitted_cpe: set = set()

    with DistinctNTriplesWriter(out_dir, "device_cyber") as w:

        def add(s_, p_, o_):  # every plain string goes through the e-mail scrubber
            return w.add(s_, p_, scrub(o_, counts) if type(o_) is str else o_)

        def prov(s, part, rid, url=None, at=csaf_at):
            w.add_all(provenance_triples(s, ds[part], at, rid, url))

        # ---- vendors / products (canonical) ----
        vendor_raw: dict[str, set] = defaultdict(set)
        for a in advs:
            for p in a.products:
                if p.vendor:
                    for cv in L.canonical_vendors(p.vendor):
                        vendor_raw[cv].add(p.vendor)
        for cv, raws in sorted(vendor_raw.items()):
            s = I.vendor(cv)
            add(s, RDF.type, T("Vendor"))
            add(s, RDF.type, CORE.Organization)
            add(s, RDFS.label, cv)
            for r in sorted(raws):
                add(s, T("nameAsPublished"), r)
            prov(s, "cisa-csaf", cv)
            counts["vendors"] += 1
        products = F.canonical_products(advs)
        for cv, pname in products:
            s = I.product(cv, pname)
            add(s, RDF.type, T("Product"))
            add(s, RDFS.label, f"{cv} {pname}" if not L.norm(pname).startswith(L.norm(cv)) else pname)
            add(s, T("productName"), pname)
            add(s, T("madeBy"), I.vendor(cv))
            prov(s, "cisa-csaf", f"{cv} | {pname}")
            counts["products"] += 1

        # ---- weaknesses (used + ancestors) ----
        used_cwe = set(C.all_cwes(advs))
        nvd_cwe = set()
        for r in nvd.values():
            for wk in r.get("weaknesses", []):
                for d in wk.get("description", []):
                    if d["value"].startswith("CWE-") and d["value"][4:].isdigit():
                        nvd_cwe.add(d["value"])
        keep, missing = W.closure(catalog, used_cwe | nvd_cwe)
        counts["cwe_missing_from_catalog"] = len(missing)
        for cid in sorted(keep):
            c = catalog[cid]
            s = I.weakness(cid)
            add(s, RDF.type, T("Weakness"))
            add(s, RDFS.label, c.name)
            add(s, T("cweId"), cid)
            add(s, T("abstraction"), c.abstraction)
            add(s, T("cweStatus"), c.status)
            add(s, T("cweKind"), c.kind)
            add(s, T("description"), scrub(c.description, counts))
            add(s, T("usedInAdvisory"), cid in used_cwe)
            for ph, text in c.mitigations:
                add(s, T("potentialMitigation"), scrub(f"{ph}: {text}" if ph else text, counts))
            for par in c.parents:
                if par in keep:
                    add(s, SKOS.broader, I.weakness(par))
            prov(s, "cwe", cid, f"https://cwe.mitre.org/data/definitions/{cid[4:]}.html")
            counts["weaknesses"] += 1
        for cid in sorted(missing):  # used but absent from the catalog: keep a minimal node
            s = I.weakness(cid)
            add(s, RDF.type, T("Weakness"))
            add(s, RDFS.label, cid)
            add(s, T("cweId"), cid)
            add(s, T("usedInAdvisory"), cid in used_cwe)
            prov(s, "cwe", cid)
            counts["weaknesses"] += 1

        # ---- advisories ----
        cve_first: dict[str, C.Vulnerability] = {}
        cve_scores: dict[str, list[Decimal]] = defaultdict(list)
        cve_cwe: dict[str, set] = defaultdict(set)
        for a in advs:
            s = I.advisory(a.id)
            add(s, RDF.type, T("Advisory"))
            add(s, RDFS.label, f"{a.id}: {a.title}")
            add(s, T("advisoryId"), a.id)
            add(s, T("title"), a.title)
            add(s, T("initialReleaseDate"), a.initial_release)
            add(s, T("currentReleaseDate"), a.current_release)
            if a.year:
                add(s, T("advisoryYear"), gyear(a.year))
            add(s, T("documentVersion"), a.version)
            add(s, T("revisionCount"), len(a.revisions))
            add(s, T("riskSummary"), scrub(a.risk_summary, counts))
            add(s, T("sectors"), a.sectors)
            add(s, T("countriesDeployed"), a.countries)
            add(s, T("headquarters"), a.hq)
            add(s, T("csafPath"), a.path)
            prov(s, "cisa-csaf", a.id, a.url)
            counts["advisories"] += 1
            for cv in sorted({cv for p in a.products if p.vendor for cv in L.canonical_vendors(p.vendor)}):
                add(s, T("concernsVendor"), I.vendor(cv))
            for i, r in enumerate(a.revisions):
                rs = I.revision(a.id, f"{i}_{r['number']}")
                add(s, T("hasRevision"), rs)
                add(rs, RDF.type, T("Revision"))
                add(rs, RDFS.label, f"{a.id} revision {r['number']}")
                add(rs, T("revisionNumber"), r["number"])
                d = C._date(r["date"])
                add(rs, T("revisionDate"), d)
                add(rs, T("revisionSummary"), scrub(r["summary"], counts))
                prov(rs, "cisa-csaf", f"{a.id}#rev{i}")
                counts["revisions"] += 1
            for p in a.products:
                ap = I.affected_product(a.id, p.product_id)
                add(s, T("hasAffectedProduct"), ap)
                add(ap, RDF.type, T("AffectedProduct"))
                add(ap, RDFS.label, p.full_name or f"{p.vendor} {p.product} {p.version or ''}".strip())
                add(ap, T("csafProductId"), p.product_id)
                add(ap, T("versionSpec"), p.version)
                add(ap, T("versionKind"), p.version_kind)
                add(ap, T("inAdvisory"), s)
                if p.vendor and p.product:
                    for cv in L.product_vendors(p.vendor, p.product):
                        add(ap, T("ofProduct"), I.product(cv, p.product))
                prov(ap, "cisa-csaf", f"{a.id}#{p.product_id}")
                counts["affected_products"] += 1
            for v in a.vulnerabilities:
                vs = I.vulnerability(v.cve)
                add(s, T("hasVulnerability"), vs)
                counts["advisory_vulnerability_pairs"] += 1
                cve_first.setdefault(v.cve, v)
                if v.cwe_id:
                    cve_cwe[v.cve].add((v.cwe_id, v.cwe_name))
                for pid in v.known_affected:
                    if a.product(pid):
                        add(vs, T("affects"), I.affected_product(a.id, pid))
                for sc in v.scores:
                    ss = I.score(a.id, v.cve, sc.version, sc.n)
                    add(vs, T("hasScore"), ss)
                    add(ss, RDF.type, T("CvssScore"))
                    add(ss, RDFS.label, f"CVSS {sc.version} {sc.base_score} for {v.cve} in {a.id}")
                    add(ss, T("cvssVersion"), sc.version)
                    add(ss, T("baseScore"), sc.base_score)
                    add(ss, T("baseSeverity"), sc.severity)
                    add(ss, T("vector"), sc.vector)
                    add(ss, T("inAdvisory"), s)
                    prov(ss, "cisa-csaf", f"{a.id}#{v.cve}#score{sc.n}")
                    counts["scores"] += 1
                    if sc.version.startswith("3"):
                        cve_scores[v.cve].append(sc.base_score)
                for r in v.remediations:
                    rs = I.remediation(a.id, v.cve, r.n)
                    add(rs, RDF.type, T("Remediation"))
                    add(rs, RDFS.label, f"{r.category} #{r.n + 1} for {v.cve} ({a.id})")
                    add(rs, T("category"), r.category)
                    add(rs, T("isVendorFix"), r.category == "vendor_fix")
                    add(rs, T("details"), scrub(r.details, counts))
                    add(rs, T("url"), any_uri(r.url))
                    add(rs, T("remediates"), vs)
                    add(rs, T("inAdvisory"), s)
                    for pid in r.product_ids:
                        if a.product(pid):
                            add(rs, T("appliesTo"), I.affected_product(a.id, pid))
                    prov(rs, "cisa-csaf", f"{a.id}#{v.cve}#rem{r.n}")
                    counts["remediations"] += 1
                    counts["remediations_" + r.category] += 1

        # ---- vulnerabilities (one node per CVE) ----
        for cve, v in sorted(cve_first.items()):
            s = I.vulnerability(cve)
            n = nvd.get(cve) or {}
            found = bool(n) and not n.get("_not_found")
            add(s, RDF.type, T("Vulnerability"))
            add(s, RDFS.label, f"{cve}: {v.title or v.cwe_name or 'vulnerability'}")
            add(s, T("cveId"), cve)
            add(s, T("title"), scrub(v.title, counts))
            add(s, T("summary"), scrub(v.summary, counts))
            for cid, cname in sorted(cve_cwe[cve]):
                add(s, T("hasWeakness"), I.weakness(cid))
                add(s, T("cweNameAsPublished"), cname)
            if cve_scores[cve]:
                mx = max(cve_scores[cve])
                add(s, T("maxCvssV3"), mx)
                add(s, T("severity"), severity(mx))
            add(s, T("inNvd"), found)
            k = kev.get(cve)
            add(s, T("knownExploited"), bool(k))
            if k:
                add(s, T("kevDateAdded"), C._date(k.get("dateAdded")))
                counts["kev_cves"] += 1
            prov(s, "cisa-csaf", cve, f"https://nvd.nist.gov/vuln/detail/{cve}")
            if found:
                counts["cves_in_nvd"] += 1
                add(s, CORE.sourceDataset, ds["nvd"])
                desc = next((d["value"] for d in n.get("descriptions", []) if d.get("lang") == "en"), None)
                add(s, T("nvdDescription"), scrub(desc, counts))
                add(s, T("nvdPublished"), dt(n.get("published")))
                add(s, T("nvdLastModified"), dt(n.get("lastModified")))
                add(s, T("nvdStatus"), n.get("vulnStatus"))
                for wk in n.get("weaknesses", []):
                    for d in wk.get("description", []):
                        if d["value"] in keep:
                            add(s, T("nvdWeakness"), I.weakness(d["value"]))
                m = n.get("metrics", {})
                ns = [
                    Decimal(str(x["cvssData"]["baseScore"]))
                    for key in ("cvssMetricV31", "cvssMetricV30")
                    for x in m.get(key, [])
                ]
                if ns:
                    add(s, T("nvdCvssV3"), max(ns))
                seen_ref = set()
                for ref in n.get("references", []):
                    u = any_uri(ref.get("url"))
                    if u is not None and str(u) not in seen_ref:
                        seen_ref.add(str(u))
                        add(s, T("nvdReference"), u)
                seen_cpe = set()
                for conf in n.get("configurations", []):
                    for node in conf.get("nodes", []):
                        for cm in node.get("cpeMatch", []):
                            crit = cm["criteria"]
                            key = (crit, cm.get("versionStartIncluding"), cm.get("versionStartExcluding"),
                                   cm.get("versionEndIncluding"), cm.get("versionEndExcluding"))  # fmt: skip
                            cs = I.cpe("|".join(x or "" for x in key))
                            add(s, T("hasCpeMatch"), cs)
                            if cs in seen_cpe:
                                continue
                            seen_cpe.add(cs)
                            if cs in emitted_cpe:
                                continue
                            emitted_cpe.add(cs)
                            parts = crit.split(":")
                            add(cs, RDF.type, T("CpeMatch"))
                            add(cs, RDFS.label, crit + _range_text(key))
                            add(cs, T("criteria"), crit)
                            add(cs, T("cpePart"), parts[2] if len(parts) > 2 else None)
                            add(cs, T("cpeVendor"), parts[3] if len(parts) > 3 else None)
                            add(cs, T("cpeProduct"), parts[4] if len(parts) > 4 else None)
                            add(cs, T("vulnerable"), bool(cm.get("vulnerable")))
                            for prop, val in zip(
                                ("versionStartIncluding", "versionStartExcluding", "versionEndIncluding",
                                 "versionEndExcluding"), key[1:], strict=True):  # fmt: skip
                                add(cs, T(prop), val)
                            prov(
                                cs,
                                "nvd",
                                cm.get("matchCriteriaId") or crit,
                                at=n.get("_fetched_at") or csaf_at,
                            )
                            counts["cpe_matches"] += 1
            counts["cves"] += 1

        # ---- candidate links to the FDA graph ----
        vendors_raw = sorted({p.vendor for a in advs for p in a.products if p.vendor})
        vc = L.match_vendors(vendors_raw, companies) if companies else []
        vcm = F.vendor_company_map(vc)
        pc = (
            L.match_products(products, vcm, brands, code_labels, F.brand_totals(fr / "brand_totals.tsv"))
            if code_labels
            else []
        )
        dc = L.device_candidates(products, vcm, devices)
        review_rows, key_rows = [], []
        meta = fr / "meta.json"
        frink_at = json.loads(meta.read_text())["retrieved_at"] if meta.exists() else csaf_at
        for c in vc + pc + dc:
            if c.kind == "vendor-company":
                subj, obj, ltype = I.vendor(c.source_key[0]), URIRef(c.target), "vendor-labeler"
                tlabel = "; ".join(c.extra["companies"])
            elif c.kind == "product-code":
                subj, obj, ltype = I.product(*c.source_key), ref_product_code(c.target), "product-productcode"
                tlabel = f"{c.target} {code_labels.get(c.target, '')}".strip()
            else:
                subj, obj, ltype = I.product(*c.source_key), URIRef(c.target), "product-udidevice"
                tlabel = f"{c.extra['brand']} ({c.extra['company']})"
            iid = item_id(subj, obj)
            status = reviews.get(iid, "unreviewed")
            ln = I.link(subj, obj, c.method)
            add(ln, RDF.type, T("LinkAssertion"))
            add(ln, RDFS.label, f"candidate {ltype}: {c.source_key[-1]} -> {tlabel}"[:300])
            add(ln, T("linkType"), ltype)
            add(ln, T("linkSubject"), subj)
            add(ln, T("linkObject"), obj)
            add(ln, T("method"), c.method)
            add(ln, T(LINK_SCORE), c.confidence)  # 0-1 score; not core:confidence (common/README.md)
            add(ln, T("evidence"), scrub(c.evidence, counts))
            add(ln, T("reviewStatus"), status)
            add(ln, T("targetLabel"), tlabel)
            if "devices" in c.extra:
                add(ln, T("deviceRecords"), int(c.extra["devices"]))
            prov(ln, "fda-name-links", iid, None, at=frink_at)
            counts["links_" + ltype] += 1
            counts["links_status_" + status] += 1
            if c.kind == "product-code":
                advs_of = sorted(
                    {a.id for a in advs for p in a.products for cv in L.product_vendors(p.vendor, p.product)
                     if p.product and I.product(cv, p.product) == subj}
                )  # fmt: skip
                review_rows.append(
                    {
                        "item_id": iid,
                        "vendor": c.source_key[0],
                        "product": c.source_key[1],
                        "advisories": " ".join(advs_of),
                        "candidate_product_code": c.target,
                        "product_code_label": code_labels.get(c.target, ""),
                        "matched_gudid_brands": "; ".join(c.extra.get("brands", [])[:8]),
                        "verdict": "",
                        "reviewer": "",
                        "notes": "",
                    }
                )
                key_rows.append(
                    {
                        "item_id": iid,
                        "method": c.method,
                        "confidence": str(c.confidence),
                        "evidence": c.evidence,
                    }
                )
    shutil.copyfile(HERE / "ontology.ttl", out_dir / "ontology.ttl")
    _write_csv(run_dir / "review_candidates.csv", review_rows)
    _write_csv(run_dir / "review_key.csv", key_rows)
    cy = category_year(advs, pc, reviews, kev)
    _write_csv(out_dir / "category_year.csv", cy)
    counts["category_year_rows"] = len(cy)
    counts["cwe_catalog_version"] = cwe_version
    counts["csaf_commit"] = idx["commit"]
    counts["triples"] = w.triples
    # void.ttl in the family form (common/void.py); the hand-written descriptions and subsets are merged in
    (out_dir / "void.ttl").write_text(
        void_ttl(
            DEVICE_CYBER,
            "Device cybersecurity KG (device_cyber)",
            csaf_at,
            triples=w.triples,
            extra=(HERE / "void.ttl").read_text(encoding="utf-8"),
        ),
        encoding="utf-8",
    )
    counts["files"] = [str(f) for f in w.files]
    counts["file_triples"] = list(w.file_triples)
    return dict(counts)


def _range_text(key) -> str:
    _, si, se, ei, ee = key
    parts = []
    if si:
        parts.append(f">={si}")
    if se:
        parts.append(f">{se}")
    if ei:
        parts.append(f"<={ei}")
    if ee:
        parts.append(f"<{ee}")
    return (" (" + ", ".join(parts) + ")") if parts else ""


def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        if not rows:
            fh.write("")
            return
        w = csv.DictWriter(fh, list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def category_year(advs, product_code_candidates, reviews, kev) -> list[dict]:
    """Product code x advisory year. A code is covered when it has a non-rejected product-code candidate
    with confidence >= CATEGORY_YEAR_MIN_CONFIDENCE (or an accepted review). Covered codes get a row for
    every year FIRST_YEAR..last advisory year (0 = observed zero); uncovered codes are absent (= unknown)."""
    code_products: dict[str, dict] = defaultdict(dict)  # code -> {(vendor, product): (conf, method, status)}
    for c in product_code_candidates:
        iid = item_id(I.product(*c.source_key), ref_product_code(c.target))
        st = reviews.get(iid, "unreviewed")
        if st == "rejected":
            continue
        if st != "accepted" and c.confidence < CATEGORY_YEAR_MIN_CONFIDENCE:
            continue
        prev = code_products[c.target].get(c.source_key)
        if prev is None or c.confidence > prev[0]:
            code_products[c.target][c.source_key] = (c.confidence, c.method, st)
    last_year = max(a.year for a in advs if a.year)
    rows = []
    for code in sorted(code_products):
        prods = code_products[code]
        prod_iris = {I.product(*k) for k in prods}
        per_year: dict[int, dict] = {y: {"adv": set(), "cve": {}} for y in range(FIRST_YEAR, last_year + 1)}
        for a in advs:
            if not a.year:
                continue
            pids = {
                p.product_id
                for p in a.products
                if p.product
                and any(
                    I.product(cv, p.product) in prod_iris for cv in L.product_vendors(p.vendor, p.product)
                )
            }
            if not pids:
                continue
            per_year[a.year]["adv"].add(a.id)
            for v in a.vulnerabilities:
                if v.known_affected and not pids & set(v.known_affected):
                    continue  # this CVE affects other products of the advisory
                prev = per_year[a.year]["cve"].get(v.cve)
                fix = fix_class(v) == "vendor_fix" or (prev or {}).get("fix", False)
                score = max([s.base_score for s in v.scores if s.version.startswith("3")] or [Decimal(-1)])
                per_year[a.year]["cve"][v.cve] = {
                    "fix": fix,
                    "score": max(score, (prev or {}).get("score", Decimal(-1))),
                }
        confs = [x[0] for x in prods.values()]
        statuses = sorted({x[2] for x in prods.values()})
        for y, d in sorted(per_year.items()):
            cves = d["cve"]
            n = len(cves)
            fixed = sum(1 for x in cves.values() if x["fix"])
            mx = max([x["score"] for x in cves.values()] or [Decimal(-1)])
            rows.append(
                {
                    "product_code": code,
                    "year": y,
                    "advisories": len(d["adv"]),
                    "cves": n,
                    "cves_with_vendor_fix": fixed,
                    "share_cves_vendor_fix": f"{fixed / n:.3f}" if n else "",
                    "max_cvss": str(mx) if mx >= 0 else "",
                    "critical_or_high_cves": sum(1 for x in cves.values() if x["score"] >= 7),
                    "known_exploited_cves": sum(1 for c in cves if c in kev),
                    "linked_products": len(prods),
                    "link_confidence_max": str(max(confs)),
                    "link_confidence_min": str(min(confs)),
                    "link_methods": " ".join(sorted({x[1] for x in prods.values()})),
                    "link_review_status": " ".join(statuses),
                    "coverage": "covered",
                }
            )
    return rows


def main() -> int:
    a = parse_args(__doc__)
    m = Manifest(a.run_dir)
    for f in a.out_dir.glob("*.nt"):
        f.unlink()
    counts = build(a.raw_dir, a.out_dir, a.run_dir)
    (a.run_dir / "transform_counts.json").write_text(
        json.dumps(counts, indent=1, sort_keys=True, default=str)
    )
    for k, v in counts.items():
        if isinstance(v, int | str):
            m.set_count(k, v)
    for f, n in zip(counts["files"], counts["file_triples"], strict=True):
        m.add_output(f, triples=n)
    m.add_output(a.out_dir / "category_year.csv")
    m.save()
    print(f"[device_cyber transform] {counts['triples']} triples, {counts['advisories']} advisories, "
          f"{counts['cves']} CVEs, {counts['remediations']} remediations")  # fmt: skip
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
