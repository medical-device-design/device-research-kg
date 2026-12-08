"""Parse CISA CSAF 2.0 advisories (ICSMA = ICS *medical* advisories) into plain Python records.

Shared by fetch (to know the CVEs and vendors), eda, transform and validate, so all four count the
same things. Pure functions, no network.

CSAF shape used (https://docs.oasis-open.org/csaf/csaf/v2.0/csaf-v2.0.html):
  document.tracking.{id, initial_release_date, current_release_date, revision_history[], version}
  product_tree.branches: vendor -> product_name -> product_version | product_version_range -> product
  vulnerabilities[]: cve, cwe{id,name}, scores[{cvss_v3|cvss_v4, products}], remediations[{category,
     details, url, product_ids, date}], threats[{category, details}], product_status{known_affected, fixed,...}
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

REMEDIATION_CATEGORIES = ("vendor_fix", "mitigation", "workaround", "none_available", "no_fix_planned")
_WS = re.compile(r"\s+")


@dataclass
class Product:
    product_id: str  # CSAFPID-0001 (unique only inside one advisory)
    vendor: str
    product: str  # product family name (branch category product_name / product_family)
    version: str | None  # version or vers: range string
    version_kind: str | None  # product_version | product_version_range
    full_name: str
    cpe: str | None = None


@dataclass
class Remediation:
    n: int
    category: str
    details: str
    url: str | None
    product_ids: list[str]
    date: str | None


@dataclass
class Score:
    n: int
    version: str  # "3.0", "3.1", "4.0"
    base_score: Decimal
    severity: str | None
    vector: str | None
    product_ids: list[str]


@dataclass
class Vulnerability:
    cve: str | None
    title: str | None
    cwe_id: str | None
    cwe_name: str | None
    summary: str | None
    scores: list[Score] = field(default_factory=list)
    remediations: list[Remediation] = field(default_factory=list)
    impacts: list[str] = field(default_factory=list)
    known_affected: list[str] = field(default_factory=list)
    fixed: list[str] = field(default_factory=list)
    known_not_affected: list[str] = field(default_factory=list)
    release_date: str | None = None


@dataclass
class Advisory:
    id: str
    title: str
    path: str
    initial_release: date | None
    current_release: date | None
    version: str | None
    revisions: list[dict]
    products: list[Product]
    vulnerabilities: list[Vulnerability]
    url: str | None
    risk_summary: str | None
    sectors: str | None
    countries: str | None
    hq: str | None

    @property
    def year(self) -> int | None:
        return self.initial_release.year if self.initial_release else None

    @property
    def vendors(self) -> list[str]:
        return sorted({p.vendor for p in self.products})

    def product(self, pid: str) -> Product | None:
        for p in self.products:
            if p.product_id == pid:
                return p
        return None


def clean(text: object) -> str | None:
    if text is None:
        return None
    t = _WS.sub(" ", str(text)).strip()
    return t or None


def _date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _walk(branches: list, path: dict, out: list[Product]) -> None:
    for b in branches or []:
        cat = b.get("category")
        here = dict(path)
        name = clean(b.get("name")) or ""
        if cat == "vendor":
            here["vendor"] = name
        elif cat in ("product_name", "product_family"):
            # nested families: keep the most specific family name
            here["product"] = name
        elif cat in ("product_version", "product_version_range"):
            here["version"] = name
            here["version_kind"] = cat
        prod = b.get("product")
        if prod:
            helper = prod.get("product_identification_helper") or {}
            out.append(
                Product(
                    product_id=prod["product_id"],
                    vendor=here.get("vendor") or "",
                    product=here.get("product") or clean(prod.get("name")) or "",
                    version=here.get("version"),
                    version_kind=here.get("version_kind"),
                    full_name=clean(prod.get("name")) or "",
                    cpe=helper.get("cpe"),
                )
            )
        _walk(b.get("branches"), here, out)


def _note(notes: list, *titles: str, category: str | None = None) -> str | None:
    for n in notes or []:
        if n.get("title") in titles and (category is None or n.get("category") == category):
            return clean(n.get("text"))
    return None


def parse_advisory(data: dict, path: str = "") -> Advisory:
    doc = data["document"]
    tr = doc["tracking"]
    products: list[Product] = []
    _walk((data.get("product_tree") or {}).get("branches"), {}, products)
    # product_tree.full_product_names (rare): products without branches
    for fp in (data.get("product_tree") or {}).get("full_product_names") or []:
        products.append(
            Product(
                fp["product_id"], "", clean(fp.get("name")) or "", None, None, clean(fp.get("name")) or ""
            )
        )
    vulns: list[Vulnerability] = []
    for v in data.get("vulnerabilities") or []:
        cwe = v.get("cwe") or {}
        ps = v.get("product_status") or {}
        scores = []
        for s in v.get("scores") or []:
            for key in ("cvss_v3", "cvss_v4", "cvss_v2"):
                c = s.get(key)
                if c and c.get("baseScore") is not None:
                    scores.append(
                        Score(
                            n=len(scores),
                            version=str(c.get("version") or key[-1]),
                            base_score=Decimal(str(c["baseScore"])),
                            severity=(c.get("baseSeverity") or None),
                            vector=c.get("vectorString"),
                            product_ids=list(s.get("products") or []),
                        )
                    )
        rems = [
            Remediation(
                n=i,
                category=r.get("category") or "",
                details=clean(r.get("details")) or "",
                url=clean(r.get("url")),
                product_ids=list(r.get("product_ids") or []),
                date=r.get("date"),
            )
            for i, r in enumerate(v.get("remediations") or [])
        ]
        impacts = [clean(t.get("details")) for t in v.get("threats") or [] if t.get("category") == "impact"]
        vulns.append(
            Vulnerability(
                cve=(v.get("cve") or "").strip().upper() or None,
                title=clean(v.get("title")),
                cwe_id=(cwe.get("id") or "").strip().upper() or None,
                cwe_name=clean(cwe.get("name")),
                summary=_note(v.get("notes"), "Vulnerability Summary", "Summary")
                or next(
                    (clean(n.get("text")) for n in v.get("notes") or [] if n.get("category") == "summary"),
                    None,
                ),
                scores=scores,
                remediations=rems,
                impacts=[i for i in impacts if i],
                known_affected=list(ps.get("known_affected") or []) + list(ps.get("first_affected") or []),
                fixed=list(ps.get("fixed") or []) + list(ps.get("first_fixed") or []),
                known_not_affected=list(ps.get("known_not_affected") or []),
                release_date=v.get("release_date"),
            )
        )
    url = None
    for r in doc.get("references") or []:
        u = r.get("url") or ""
        if r.get("category") == "self" and "cisa.gov" in u and "/ics-medical-advisories/" in u:
            url = u
    if url is None:
        for r in doc.get("references") or []:
            u = r.get("url") or ""
            if "cisa.gov" in u and tr["id"].lower() in u.lower() and not u.endswith(".json"):
                url = u
                break
    notes = doc.get("notes") or []
    return Advisory(
        id=tr["id"].strip().upper(),
        title=clean(doc.get("title")) or tr["id"],
        path=path,
        initial_release=_date(tr.get("initial_release_date")),
        current_release=_date(tr.get("current_release_date")),
        version=str(tr.get("version")) if tr.get("version") is not None else None,
        revisions=[
            {"date": r.get("date"), "number": str(r.get("number")), "summary": clean(r.get("summary"))}
            for r in tr.get("revision_history") or []
        ],
        products=products,
        vulnerabilities=vulns,
        url=url,
        risk_summary=_note(notes, "Risk evaluation"),
        sectors=_note(notes, "Critical infrastructure sectors"),
        countries=_note(notes, "Countries/areas deployed"),
        hq=_note(notes, "Company headquarters location"),
    )


def load_dir(csaf_dir: str | Path) -> list[Advisory]:
    """Every icsma-*.json below csaf_dir, sorted by advisory id."""
    out = []
    for p in sorted(Path(csaf_dir).rglob("icsma-*.json")):
        with open(p, encoding="utf-8") as fh:
            out.append(parse_advisory(json.load(fh), str(p.relative_to(csaf_dir))))
    return sorted(out, key=lambda a: a.id)


def all_cves(advisories: list[Advisory]) -> list[str]:
    return sorted({v.cve for a in advisories for v in a.vulnerabilities if v.cve})


def all_cwes(advisories: list[Advisory]) -> list[str]:
    return sorted({v.cwe_id for a in advisories for v in a.vulnerabilities if v.cwe_id})


def max_cvss(v: Vulnerability, version_prefix: str = "3") -> Decimal | None:
    xs = [s.base_score for s in v.scores if s.version.startswith(version_prefix)]
    return max(xs) if xs else None
