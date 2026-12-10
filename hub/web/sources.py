"""Entity pages for the new sources (device_cyber, open_payments): plain-English facts and tables read live
from the :3040 test datasets (a few small read-only queries per page, run in parallel; each section shows
its SPARQL), plus the hub's precomputed per-product-code lists from ``hub.sqlite``.

Cyber product -> product code links are name-matching CANDIDATES that nobody has reviewed yet: every place
that shows one says "candidate (unreviewed)" with the matcher's confidence and method.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from urllib.parse import quote

from common.sparql import SparqlClient
from hub import config
from hub.details import CYBER_MIN_CONFIDENCE

CYBER = "https://bmedesign.org/device-cyber-kg/"
OP = "https://bmedesign.org/open-payments-kg/"
PC = "https://bmedesign.org/medical-device-kg/id/product-code/"
PFX = """PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX core: <https://bmedesign.org/core/ns/>
PREFIX cyber: <https://bmedesign.org/device-cyber-kg/ns/>
PREFIX op: <https://bmedesign.org/open-payments-kg/ns/>
"""
CANDIDATE = "candidate (unreviewed)"
CANDIDATE_NOTE = (
    "Matched by product / brand name to an FDA product code by the device_cyber source; nobody has "
    "reviewed these links yet. Confidence is the matcher's score, not a measured precision."
)
OP_NOTE = (
    "CMS Open Payments research payments that name a device (program years 2021-2025). A payment reaches "
    "a product code only through an exact device identifier (GUDID DI) match; amounts are distinct payments "
    "and do not add up across codes. A payment is funding for research, not evidence about the device."
)


@dataclass
class Section:
    title: str
    columns: list[tuple[str, str]]
    rows: list[dict]
    note: str = ""
    badge: str = ""
    sparql: str = ""
    dataset: str = ""
    error: str = ""


@dataclass
class View:
    eyebrow: str
    title: str
    dataset: str
    facts: list[tuple[str, object]] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    source_url: str | None = None
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------------------------- links
def entity_href(iri: str) -> str:
    return "/entity?iri=" + quote(iri, safe="")


def link(text, href) -> dict:
    return {"text": text, "href": href}


def code_link(iri_or_code: str) -> dict:
    code = iri_or_code.rsplit("/", 1)[-1].upper()
    return link(code, f"/code/{code}")


def cve_link(cve: str) -> dict:
    return link(cve, f"/cve/{cve}")


def money(v) -> str:
    try:
        return f"${float(v):,.0f}"
    except (TypeError, ValueError):
        return ""


def valid_iri(iri: str) -> bool:
    return iri.startswith("https://bmedesign.org/") and not any(c in iri for c in '<>" {}|\\^`')


class SourceViews:
    def __init__(self, data):
        self.data = data  # HubData (sqlite lists, paper lookup)

    # ------------------------------------------------------------------------------------- plumbing
    def _select(self, dataset: str, q: str) -> list[dict]:
        return SparqlClient(config.endpoint_url(f"local:{dataset}"), timeout=20).select(q)

    def _sections(self, dataset: str, specs: list[tuple]) -> list[Section]:
        """specs: (title, columns, query, row_fn, note, badge); queries run in parallel."""

        def run(spec):
            title, cols, q, fn, note, badge = spec
            s = Section(title, cols, [], note, badge, PFX + q, dataset)
            try:
                s.rows = [fn(r) for r in self._select(dataset, PFX + q)]
            except Exception as e:  # one failed query must not break the page
                s.error = f"live query failed: {type(e).__name__}"
            return s

        with ThreadPoolExecutor(max_workers=6) as ex:
            return list(ex.map(run, specs))

    def _props(self, dataset: str, iri: str) -> dict[str, list[str]]:
        rows = self._select(dataset, f"SELECT ?p ?o WHERE {{ <{iri}> ?p ?o }} LIMIT 500")
        out: dict[str, list[str]] = {}
        for r in rows:
            key = r["p"].rsplit("/", 1)[-1].rsplit("#", 1)[-1]
            out.setdefault(key, []).append(r["o"])
        return out

    def _label(self, dataset: str, iri: str) -> str | None:
        rows = self._select(dataset, f"{PFX}SELECT ?l WHERE {{ <{iri}> rdfs:label ?l }} LIMIT 1")
        return rows[0]["l"] if rows else None

    def kind_of(self, iri: str) -> tuple[str, str] | None:
        """(dataset, class local name) for an IRI of a new source; None if unknown."""
        if not valid_iri(iri):
            return None
        for base, ds in ((CYBER, "device_cyber"), (OP, "open_payments")):
            if iri.startswith(base):
                rows = self._select(ds, f"SELECT ?t WHERE {{ <{iri}> a ?t }} LIMIT 1")
                return (ds, rows[0]["t"].rsplit("/", 1)[-1]) if rows else None
        return None

    def view(self, iri: str) -> View | None:
        k = self.kind_of(iri)
        if not k:
            return None
        ds, cls = k
        fn = {
            "Vulnerability": self.vulnerability,
            "Advisory": self.advisory,
            "Weakness": self.weakness,
            "Product": self.cyber_product if ds == "device_cyber" else self.op_product,
            "Vendor": self.vendor,
            "Study": self.study,
            "ResearchPayment": self.payment,
            "Manufacturer": self.manufacturer,
            "TeachingHospital": self.hospital,
        }.get(cls)
        return fn(iri) if fn else None

    # ------------------------------------------------------------------------------------- cyber
    def _candidate_codes_sql(self, where: str, args: tuple) -> Section:
        rows = self.data.q(
            "SELECT product_code, MAX(confidence) AS confidence, GROUP_CONCAT(DISTINCT method) AS method, "
            "GROUP_CONCAT(DISTINCT product_name) AS products FROM cyber_links WHERE "
            f"{where} GROUP BY product_code ORDER BY confidence DESC, product_code",
            args,
        )
        names = {
            r["product_code"]: r.get("name")
            for r in self.data.q("SELECT product_code, name FROM product_codes")
        }
        return Section(
            "FDA product codes (candidate links)",
            [
                ("code", "Product code"),
                ("name", "Category"),
                ("products", "Matched product"),
                ("conf", "Confidence"),
                ("method", "Method"),
            ],
            [
                {
                    "code": code_link(r["product_code"]),
                    "name": names.get(r["product_code"]) or "",
                    "products": (r["products"] or "")[:160],
                    "conf": f"{r['confidence']:.2f}" if r["confidence"] is not None else "",
                    "method": (r["method"] or "").replace(",", " "),
                }
                for r in rows
            ],
            CANDIDATE_NOTE,
            CANDIDATE,
            dataset=f"hub.sqlite (from device_cyber, confidence ≥ {CYBER_MIN_CONFIDENCE:.2f} or accepted, not rejected)",
        )

    def vulnerability(self, iri: str) -> View:
        p = self._props("device_cyber", iri)
        cve = (p.get("cveId") or [iri.rsplit("/", 1)[-1]])[0]
        v = View("Vulnerability (CVE) · CISA medical advisories + NVD", cve, "device_cyber")
        title = (p.get("title") or p.get("label") or [""])[0]
        v.facts = [
            ("Title", title),
            ("Severity (max CVSS v3)", (p.get("severity") or ["not scored"])[0]),
            (
                "Known exploited (CISA KEV)",
                "yes" if (p.get("knownExploited") or ["false"])[0] == "true" else "no",
            ),
            ("NVD published", (p.get("nvdPublished") or [""])[0][:10]),
            ("NVD status", (p.get("nvdStatus") or [""])[0]),
            ("Description (NVD)", (p.get("nvdDescription") or p.get("summary") or [""])[0]),
            ("Records", link("NVD record", f"https://nvd.nist.gov/vuln/detail/{cve}")),
        ]
        v.source_url = f"https://nvd.nist.gov/vuln/detail/{cve}"
        v.sections = self._sections(
            "device_cyber",
            [
                (
                    "CVSS scores",
                    [
                        ("version", "CVSS version"),
                        ("score", "Base score"),
                        ("sev", "Severity"),
                        ("vector", "Vector"),
                    ],
                    f"SELECT ?version ?score ?sev ?vector WHERE {{ <{iri}> cyber:hasScore ?s . ?s cyber:baseScore ?score . "
                    "OPTIONAL { ?s cyber:cvssVersion ?version } OPTIONAL { ?s cyber:baseSeverity ?sev } "
                    "OPTIONAL { ?s cyber:vector ?vector } } ORDER BY DESC(?version)",
                    lambda r: r,
                    "",
                    "",
                ),
                (
                    "Weaknesses (CWE)",
                    [("cwe", "CWE"), ("name", "Weakness"), ("by", "Named by")],
                    f'SELECT ?id ?name ?by WHERE {{ {{ <{iri}> cyber:hasWeakness ?w BIND("CISA advisory" AS ?by) }} '
                    f'UNION {{ <{iri}> cyber:nvdWeakness ?w BIND("NVD" AS ?by) }} ?w cyber:cweId ?id . '
                    "OPTIONAL { ?w rdfs:label ?name } }",
                    lambda r: {
                        "cwe": link(r["id"], f"/cwe/{r['id']}"),
                        "name": r.get("name", ""),
                        "by": r["by"],
                    },
                    "CISA and NVD sometimes name different weaknesses; both are shown.",
                    "",
                ),
                (
                    "Advisories",
                    [("id", "Advisory"), ("title", "Title"), ("date", "First released")],
                    f"SELECT ?id ?t ?d WHERE {{ ?a cyber:hasVulnerability <{iri}> ; cyber:advisoryId ?id . "
                    "OPTIONAL { ?a cyber:title ?t } OPTIONAL { ?a cyber:initialReleaseDate ?d } } ORDER BY ?d",
                    lambda r: {
                        "id": link(r["id"], f"/advisory/{r['id']}"),
                        "title": r.get("t", ""),
                        "date": r.get("d", ""),
                    },
                    "",
                    "",
                ),
                (
                    "Fixes and mitigations",
                    [
                        ("cat", "Kind"),
                        ("fix", "Vendor fix"),
                        ("details", "What to do"),
                        ("url", "Link"),
                        ("adv", "Advisory"),
                    ],
                    f"SELECT DISTINCT ?cat ?vf ?details ?url ?aid WHERE {{ ?r cyber:remediates <{iri}> ; cyber:category ?cat . "
                    "OPTIONAL { ?r cyber:isVendorFix ?vf } OPTIONAL { ?r cyber:details ?details } "
                    "OPTIONAL { ?r cyber:url ?url } OPTIONAL { ?r cyber:inAdvisory/cyber:advisoryId ?aid } } "
                    "ORDER BY DESC(?vf) ?cat LIMIT 60",
                    lambda r: {
                        "cat": r["cat"].replace("_", " "),
                        "fix": "yes" if r.get("vf") == "true" else "",
                        "details": config.redact((r.get("details") or "")[:600]),
                        "url": link("link", r["url"]) if r.get("url") else "",
                        "adv": r.get("aid", ""),
                    },
                    "From the CSAF advisories (vendor fixes, mitigations, workarounds).",
                    "",
                ),
                (
                    "Affected products",
                    [("product", "Product"), ("version", "Version")],
                    f"SELECT DISTINCT ?p ?name ?ver WHERE {{ <{iri}> cyber:affects ?ap . ?ap cyber:ofProduct ?p . "
                    "?p rdfs:label ?name . OPTIONAL { ?ap cyber:versionSpec ?ver } } ORDER BY ?name LIMIT 100",
                    lambda r: {"product": link(r["name"], entity_href(r["p"])), "version": r.get("ver", "")},
                    "",
                    "",
                ),
            ],
        )
        advisories = [r["id"]["text"] for r in v.sections[2].rows]
        if advisories:
            marks = ",".join("?" * len(advisories))
            v.sections.append(self._candidate_codes_sql(f"advisory_id IN ({marks})", tuple(advisories)))
        v.notes.append(
            "An advisory is a disclosure, not an incident count; devices without advisories are not shown to be secure."
        )
        return v

    def advisory(self, iri: str) -> View:
        p = self._props("device_cyber", iri)
        aid = (p.get("advisoryId") or [iri.rsplit("/", 1)[-1]])[0]
        v = View("CISA ICS medical advisory", f"{aid}: {(p.get('title') or [''])[0]}", "device_cyber")
        v.source_url = (p.get("sourceUrl") or [None])[0]
        v.facts = [
            ("First released", (p.get("initialReleaseDate") or [""])[0]),
            ("Last updated", (p.get("currentReleaseDate") or [""])[0]),
            ("Revisions", (p.get("revisionCount") or [""])[0]),
            ("Risk summary", config.redact((p.get("riskSummary") or [""])[0])),
            ("Deployed", (p.get("countriesDeployed") or [""])[0]),
        ]
        if p.get("csafPath"):
            v.facts.append(("CSAF file (cisagov/CSAF)", p["csafPath"][0]))
        cves = self.data.q(
            "SELECT cve, severity, max_cvss, kev, vendor_fix FROM cyber_cves WHERE advisory = ? ORDER BY max_cvss DESC",
            (iri,),
        )
        v.sections = [
            Section(
                "Vulnerabilities",
                [
                    ("cve", "CVE"),
                    ("sev", "Severity"),
                    ("cvss", "Max CVSS"),
                    ("kev", "Known exploited"),
                    ("fix", "Vendor fix"),
                ],
                [
                    {
                        "cve": cve_link(r["cve"]),
                        "sev": r["severity"] or "",
                        "cvss": r["max_cvss"] if r["max_cvss"] is not None else "",
                        "kev": "yes" if r["kev"] else "",
                        "fix": "yes" if r["vendor_fix"] else "no",
                    }
                    for r in cves
                ],
                dataset="hub.sqlite (from device_cyber)",
            ),
            *self._sections(
                "device_cyber",
                [
                    (
                        "Vendor and affected products",
                        [("vendor", "Vendor"), ("product", "Product"), ("version", "Version")],
                        f"SELECT DISTINCT ?vn ?p ?name ?ver WHERE {{ ?ap cyber:inAdvisory <{iri}> ; cyber:ofProduct ?p . "
                        "?p rdfs:label ?name . OPTIONAL { ?ap cyber:versionSpec ?ver } "
                        "OPTIONAL { ?p cyber:madeBy/rdfs:label ?vn } } ORDER BY ?name LIMIT 200",
                        lambda r: {
                            "vendor": r.get("vn", ""),
                            "product": link(r["name"], entity_href(r["p"])),
                            "version": r.get("ver", ""),
                        },
                        "",
                        "",
                    )
                ],
            ),
            self._candidate_codes_sql("advisory = ?", (iri,)),
        ]
        return v

    def weakness(self, iri: str) -> View:
        p = self._props("device_cyber", iri)
        cwe = (p.get("cweId") or [iri.rsplit("/", 1)[-1]])[0]
        v = View(
            "Weakness (CWE) · MITRE CWE via device_cyber",
            f"{cwe}: {(p.get('label') or [''])[0]}",
            "device_cyber",
        )
        num = cwe.split("-")[-1]
        v.source_url = f"https://cwe.mitre.org/data/definitions/{num}.html"
        v.facts = [
            ("Description", (p.get("description") or [""])[0]),
            ("Abstraction", (p.get("abstraction") or [""])[0]),
            ("How to prevent it (design phase)", " · ".join(m for m in p.get("potentialMitigation", [])[:6])),
        ]
        v.sections = self._sections(
            "device_cyber",
            [
                (
                    "Medical-device CVEs with this weakness",
                    [("cve", "CVE"), ("sev", "Severity"), ("title", "Title")],
                    f"SELECT DISTINCT ?cve ?sev ?t WHERE {{ ?v cyber:hasWeakness|cyber:nvdWeakness <{iri}> ; cyber:cveId ?cve . "
                    "OPTIONAL { ?v cyber:severity ?sev } OPTIONAL { ?v cyber:title ?t } } ORDER BY DESC(?cve) LIMIT 200",
                    lambda r: {"cve": cve_link(r["cve"]), "sev": r.get("sev", ""), "title": r.get("t", "")},
                    "",
                    "",
                )
            ],
        )
        return v

    def cyber_product(self, iri: str) -> View:
        label = self._label("device_cyber", iri) or iri.rsplit("/", 1)[-1]
        v = View("Product named in CISA medical advisories", label, "device_cyber")
        v.sections = self._sections(
            "device_cyber",
            [
                (
                    "Advisories",
                    [("id", "Advisory"), ("title", "Title"), ("version", "Affected version")],
                    f"SELECT DISTINCT ?id ?t ?ver WHERE {{ ?ap cyber:ofProduct <{iri}> ; cyber:inAdvisory ?a . "
                    "?a cyber:advisoryId ?id . OPTIONAL { ?a cyber:title ?t } OPTIONAL { ?ap cyber:versionSpec ?ver } } "
                    "ORDER BY DESC(?id)",
                    lambda r: {
                        "id": link(r["id"], f"/advisory/{r['id']}"),
                        "title": r.get("t", ""),
                        "version": r.get("ver", ""),
                    },
                    "",
                    "",
                )
            ],
        )
        v.sections.append(self._candidate_codes_sql("product = ?", (iri,)))
        return v

    def vendor(self, iri: str) -> View:
        label = self._label("device_cyber", iri) or iri.rsplit("/", 1)[-1]
        v = View("Vendor in CISA medical advisories", label, "device_cyber")
        v.sections = self._sections(
            "device_cyber",
            [
                (
                    "Advisories",
                    [("id", "Advisory"), ("title", "Title"), ("date", "First released")],
                    f"SELECT DISTINCT ?id ?t ?d WHERE {{ ?a cyber:concernsVendor <{iri}> ; cyber:advisoryId ?id . "
                    "OPTIONAL { ?a cyber:title ?t } OPTIONAL { ?a cyber:initialReleaseDate ?d } } ORDER BY DESC(?d)",
                    lambda r: {
                        "id": link(r["id"], f"/advisory/{r['id']}"),
                        "title": r.get("t", ""),
                        "date": r.get("d", ""),
                    },
                    "",
                    "",
                ),
                (
                    "Products",
                    [("product", "Product")],
                    f"SELECT DISTINCT ?p ?name WHERE {{ ?p cyber:madeBy <{iri}> ; rdfs:label ?name }} ORDER BY ?name",
                    lambda r: {"product": link(r["name"], entity_href(r["p"]))},
                    "",
                    "",
                ),
            ],
        )
        return v

    # ------------------------------------------------------------------------------------- open payments
    def _pub(self, pmid: str) -> dict:
        href = f"/paper/{pmid}" if self.data.paper(pmid) else f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
        return link(f"PMID {pmid}", href)

    def _payments_by_year(self, where: str) -> tuple:
        return (
            "Research payments by program year",
            [("year", "Program year"), ("payments", "Payments"), ("usd", "US dollars")],
            f"SELECT ?year (COUNT(DISTINCT ?p) AS ?payments) (SUM(?amt) AS ?usd) WHERE {{ "
            f"{{ SELECT DISTINCT ?p ?year ?amt WHERE {{ {where} ?p op:programYear ?year ; op:amountUSD ?amt }} }} }} "
            "GROUP BY ?year ORDER BY ?year",
            lambda r: {"year": r["year"], "payments": r["payments"], "usd": money(r["usd"])},
            "Open Payments starts with program year 2021 in this graph (empty before 2021 = not covered).",
            "",
        )

    def study(self, iri: str) -> View:
        p = self._props("open_payments", iri)
        name = (p.get("studyName") or p.get("label") or [""])[0]
        v = View("Research study · CMS Open Payments", name, "open_payments", notes=[OP_NOTE])
        nct = (p.get("nctId") or [None])[0]
        v.facts = [
            (
                "ClinicalTrials.gov",
                link(nct, f"https://clinicaltrials.gov/study/{nct}") if nct else "no valid NCT reported",
            ),
        ]
        codes = self.data.q(
            "SELECT product_code, payments, usd FROM op_studies WHERE study = ? ORDER BY usd DESC", (iri,)
        )
        names = {
            r["product_code"]: r.get("name")
            for r in self.data.q("SELECT product_code, name FROM product_codes")
        }
        v.sections = self._sections(
            "open_payments",
            [
                self._payments_by_year(f"?p op:forStudy <{iri}> ."),
                (
                    "Paid by",
                    [("company", "Company"), ("payments", "Payments"), ("usd", "US dollars")],
                    f"SELECT ?m ?name (COUNT(DISTINCT ?p) AS ?payments) (SUM(?amt) AS ?usd) WHERE {{ "
                    f"{{ SELECT DISTINCT ?m ?p ?amt WHERE {{ ?p op:forStudy <{iri}> ; op:paidBy ?m ; op:amountUSD ?amt }} }} "
                    "?m rdfs:label ?name } GROUP BY ?m ?name ORDER BY DESC(?usd)",
                    lambda r: {
                        "company": link(r["name"], entity_href(r["m"])),
                        "payments": r["payments"],
                        "usd": money(r["usd"]),
                    },
                    "",
                    "",
                ),
                (
                    "Devices named in the payments",
                    [("device", "Device (as reported)"), ("payments", "Payments")],
                    f"SELECT ?prod ?name (COUNT(DISTINCT ?p) AS ?payments) WHERE {{ ?p op:forStudy <{iri}> ; "
                    "op:mentionsDevice/op:ofProduct ?prod . ?prod rdfs:label ?name } GROUP BY ?prod ?name "
                    "ORDER BY DESC(?payments) LIMIT 50",
                    lambda r: {"device": link(r["name"], entity_href(r["prod"])), "payments": r["payments"]},
                    "",
                    "",
                ),
                (
                    "Teaching hospitals paid",
                    [("hospital", "Teaching hospital"), ("payments", "Payments")],
                    f"SELECT ?h ?name (COUNT(DISTINCT ?p) AS ?payments) WHERE {{ ?p op:forStudy <{iri}> ; "
                    "op:teachingHospital ?h . ?h rdfs:label ?name } GROUP BY ?h ?name ORDER BY DESC(?payments) LIMIT 25",
                    lambda r: {"hospital": link(r["name"], entity_href(r["h"])), "payments": r["payments"]},
                    "Payments to individual physicians are not shown (no personal data in the hub).",
                    "",
                ),
                (
                    "Publications registered for the trial",
                    [("pmid", "Paper"), ("type", "Reference type")],
                    f"SELECT ?pmid ?type WHERE {{ ?l a op:PublicationLink ; op:linkSubject <{iri}> ; op:pmid ?pmid . "
                    "OPTIONAL { ?l op:referenceType ?type } } ORDER BY ?type",
                    lambda r: {"pmid": self._pub(r["pmid"]), "type": (r.get("type") or "").lower()},
                    "From the trial's ClinicalTrials.gov record (exact NCT match).",
                    "",
                ),
                (
                    "Recent payments",
                    [("payment", "Payment"), ("date", "Date"), ("usd", "US dollars")],
                    f"SELECT ?p ?d ?amt WHERE {{ ?p op:forStudy <{iri}> ; op:amountUSD ?amt . OPTIONAL {{ ?p op:paymentDate ?d }} }} "
                    "ORDER BY DESC(?d) LIMIT 15",
                    lambda r: {
                        "payment": link(r["p"].rsplit("/", 1)[-1], entity_href(r["p"])),
                        "date": r.get("d", ""),
                        "usd": money(r["amt"]),
                    },
                    "",
                    "",
                ),
            ],
        )
        v.sections.insert(
            1,
            Section(
                "FDA product codes of the devices",
                [
                    ("code", "Product code"),
                    ("name", "Category"),
                    ("payments", "Payments"),
                    ("usd", "US dollars"),
                ],
                [
                    {
                        "code": code_link(r["product_code"]),
                        "name": names.get(r["product_code"]) or "",
                        "payments": int(r["payments"] or 0),
                        "usd": money(r["usd"]),
                    }
                    for r in codes
                ],
                "Exact GUDID device identifier matches only.",
                dataset="hub.sqlite (from open_payments)",
            ),
        )
        return v

    def payment(self, iri: str) -> View:
        p = self._props("open_payments", iri)
        pid = iri.rsplit("/", 1)[-1]
        v = View("Research payment · CMS Open Payments", f"Payment {pid}", "open_payments", notes=[OP_NOTE])
        v.source_url = (p.get("sourceUrl") or [None])[0]
        v.facts = [
            ("Amount", money((p.get("amountUSD") or [None])[0])),
            ("Date", (p.get("paymentDate") or [""])[0]),
            ("Program year", (p.get("programYear") or [""])[0]),
            ("Form", (p.get("formOfPayment") or [""])[0]),
            ("Recipient category", (p.get("recipientCategory") or [""])[0]),
            (
                "Preclinical research",
                "yes" if (p.get("preclinicalResearch") or ["false"])[0] == "true" else "no",
            ),
        ]
        v.sections = self._sections(
            "open_payments",
            [
                (
                    "Study, company and hospital",
                    [("role", "Role"), ("name", "Name")],
                    f'SELECT ?role ?x ?name WHERE {{ VALUES (?pred ?role) {{ (op:forStudy "Study") (op:paidBy "Paid by") '
                    f'(op:teachingHospital "Teaching hospital") }} <{iri}> ?pred ?x . ?x rdfs:label ?name }}',
                    lambda r: {"role": r["role"], "name": link(r["name"], entity_href(r["x"]))},
                    "",
                    "",
                ),
                (
                    "Devices named",
                    [
                        ("device", "Device (as reported)"),
                        ("category", "Category (as reported)"),
                        ("di", "Device identifier"),
                        ("code", "FDA product code"),
                    ],
                    f"SELECT ?m ?prod ?name ?cat ?di ?code WHERE {{ <{iri}> op:mentionsDevice ?m . "
                    "OPTIONAL { ?m op:productName ?name } OPTIONAL { ?m op:productCategory ?cat } "
                    "OPTIONAL { ?m op:normalizedDI ?di } OPTIONAL { ?m op:ofProduct ?prod . "
                    "OPTIONAL { ?l a op:ProductCodeLink ; op:linkSubject ?prod ; op:productCode ?code } } } ORDER BY ?m",
                    lambda r: {
                        "device": link(r.get("name") or "device", entity_href(r["prod"]))
                        if r.get("prod")
                        else r.get("name", ""),
                        "category": r.get("cat", ""),
                        "di": r.get("di", ""),
                        "code": code_link(r["code"]) if r.get("code") else "no exact DI match",
                    },
                    "",
                    "",
                ),
            ],
        )
        return v

    def manufacturer(self, iri: str) -> View:
        label = self._label("open_payments", iri) or iri.rsplit("/", 1)[-1]
        v = View("Company paying for research · CMS Open Payments", label, "open_payments", notes=[OP_NOTE])
        codes = self.data.q(
            "SELECT product_code, payments, usd FROM op_manufacturers WHERE mfr = ? ORDER BY usd DESC LIMIT 50",
            (iri,),
        )
        v.sections = self._sections(
            "open_payments",
            [
                self._payments_by_year(f"?p op:paidBy <{iri}> ."),
                (
                    "Top studies",
                    [("study", "Study"), ("payments", "Payments"), ("usd", "US dollars")],
                    f"SELECT ?s ?name (COUNT(DISTINCT ?p) AS ?payments) (SUM(?amt) AS ?usd) WHERE {{ "
                    f"{{ SELECT DISTINCT ?s ?p ?amt WHERE {{ ?p op:paidBy <{iri}> ; op:forStudy ?s ; op:amountUSD ?amt }} }} "
                    "?s rdfs:label ?name } GROUP BY ?s ?name ORDER BY DESC(?usd) LIMIT 25",
                    lambda r: {
                        "study": link(r["name"], entity_href(r["s"])),
                        "payments": r["payments"],
                        "usd": money(r["usd"]),
                    },
                    "",
                    "",
                ),
            ],
        )
        v.sections.insert(
            1,
            Section(
                "FDA product codes of the devices it paid research on",
                [("code", "Product code"), ("payments", "Payments"), ("usd", "US dollars")],
                [
                    {
                        "code": code_link(r["product_code"]),
                        "payments": int(r["payments"] or 0),
                        "usd": money(r["usd"]),
                    }
                    for r in codes
                ],
                dataset="hub.sqlite (from open_payments)",
            ),
        )
        return v

    def op_product(self, iri: str) -> View:
        p = self._props("open_payments", iri)
        v = View(
            "Device named in research payments · CMS Open Payments",
            (p.get("label") or [""])[0],
            "open_payments",
            notes=[OP_NOTE],
        )
        di = (p.get("normalizedDI") or [""])[0]
        v.facts = [
            (
                "Device identifier (DI)",
                link(di, f"https://accessgudid.nlm.nih.gov/devices/{di}") if di else "",
            )
        ]
        v.sections = self._sections(
            "open_payments",
            [
                (
                    "FDA product code",
                    [("code", "Product code"), ("method", "How linked")],
                    f"SELECT ?code ?method WHERE {{ ?l a op:ProductCodeLink ; op:linkSubject <{iri}> ; op:productCode ?code . "
                    "OPTIONAL { ?l op:method ?method } }",
                    lambda r: {"code": code_link(r["code"]), "method": r.get("method", "")},
                    "",
                    "",
                ),
                self._payments_by_year(f"?m op:ofProduct <{iri}> ; op:inPayment ?p ."),
                (
                    "Studies",
                    [("study", "Study"), ("payments", "Payments")],
                    f"SELECT ?s ?name (COUNT(DISTINCT ?p) AS ?payments) WHERE {{ ?m op:ofProduct <{iri}> ; op:inPayment ?p . "
                    "?p op:forStudy ?s . ?s rdfs:label ?name } GROUP BY ?s ?name ORDER BY DESC(?payments) LIMIT 25",
                    lambda r: {"study": link(r["name"], entity_href(r["s"])), "payments": r["payments"]},
                    "",
                    "",
                ),
            ],
        )
        return v

    def hospital(self, iri: str) -> View:
        p = self._props("open_payments", iri)
        v = View(
            "Teaching hospital · CMS Open Payments",
            (p.get("label") or [""])[0],
            "open_payments",
            notes=[OP_NOTE],
        )
        v.facts = [
            ("Location", ", ".join(x for x in ((p.get("city") or [""])[0], (p.get("state") or [""])[0]) if x))
        ]
        v.sections = self._sections(
            "open_payments",
            [
                self._payments_by_year(f"?p op:teachingHospital <{iri}> ."),
                (
                    "Top studies",
                    [("study", "Study"), ("payments", "Payments")],
                    f"SELECT ?s ?name (COUNT(DISTINCT ?p) AS ?payments) WHERE {{ ?p op:teachingHospital <{iri}> ; "
                    "op:forStudy ?s . ?s rdfs:label ?name } GROUP BY ?s ?name ORDER BY DESC(?payments) LIMIT 25",
                    lambda r: {"study": link(r["name"], entity_href(r["s"])), "payments": r["payments"]},
                    "",
                    "",
                ),
            ],
        )
        return v
