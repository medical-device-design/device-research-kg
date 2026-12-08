"""Medical Device Hub MCP server (stdio) — Door 2: ask in plain English from Claude Desktop.

    python -m hub.mcp.server            (env: HUB_DATA, HUB_FRINK, HUB_LEGACY, HUB_LOCAL; see README)

Tools
  find_entity(text, type?)               search box: product codes, devices, companies, papers, CVEs, ...
  category_summary(product_code)         the category page as JSON (precomputed, < 0.1 s)
  list_templates(audience?)              verified SPARQL templates
  run_verified_query(template_id, params)
  run_sparql(query, endpoint)            read-only, LIMIT <= 1000, timeout 60 s
  describe_schema(source?)               classes and properties with plain-English labels
"""

from __future__ import annotations

import json
import os
import re
import time
from functools import lru_cache
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from common.sparql import ReadOnlyViolation, SparqlClient, assert_read_only, ensure_limit
from hub import config
from hub.queries import catalog

MAX_ROWS = 1000
SHOW_ROWS = int(os.environ.get("HUB_MCP_SHOW_ROWS", "200"))
TIMEOUT = float(os.environ.get("HUB_MCP_TIMEOUT", "60"))
REPO = Path(__file__).resolve().parents[2]

INSTRUCTIONS = """Medical Device Hub: FDA device categories (product codes) with adverse-event reports, recalls,
clearances, marketed devices, candidate research papers, Canadian incidents, cybersecurity advisories and
research payments, organised by product code x year.
How to answer: (1) find_entity to resolve names to IDs (a product code is 3 letters, e.g. DZE);
(2) category_summary for an overview, or list_templates + run_verified_query for a specific question;
(3) run_sparql only when no template fits (read-only, LIMIT <= 1000). Always cite the source and the
query/template used. Caveats to state: adverse-event and incident counts are passive reports, not failure
rates, and do not prove causation; paper links are CANDIDATE text matches (strong/weak), not verified; cyber advisory -> product code links
are CANDIDATE name matches nobody has reviewed yet (say "candidate (unreviewed)"), and an advisory is a
disclosure, not an incident; Open Payments research payments are funding, not evidence about a device;
empty means not covered, 0 means covered and none recorded; 2026 is a partial year."""

mcp = FastMCP("medical-device-hub", instructions=INSTRUCTIONS)


@lru_cache(maxsize=1)
def _data():
    from hub.web.data import HubData

    return HubData(config.hub_data_dir())


def _rows_out(rows: list[dict], seconds: float, **extra) -> dict:
    return {
        "row_count": len(rows),
        "rows": config.redact_rows(rows[:SHOW_ROWS]),
        "truncated": len(rows) > SHOW_ROWS,
        "seconds": round(seconds, 2),
        **extra,
    }


@mcp.tool()
def find_entity(text: str, type: str | None = None, limit: int = 10) -> dict:
    """Find device categories (FDA product codes), devices (brands), companies, papers, 510(k)/PMA numbers,
    clinical studies, CVEs/CWEs or IMDRF problem codes by name or ID. Typo-tolerant. ``type`` filters by
    kind: product_code, device, company, paper, clearance, study, institution, imdrf, cve, cwe, advisory.
    Returns ranked hits with the hub page URL path (prefix http://localhost:8090 when tunnelled)."""
    t0 = time.monotonic()
    res = _data().search.search(text, kind=type, limit=max(1, min(int(limit), 50)))
    hits = [
        {k: h[k] for k in ("kind", "kind_label", "key", "title", "context", "code", "url")}
        for h in res["hits"]
    ]
    return {
        "query": text,
        "corrected": res["corrected"],
        "hits": hits,
        "seconds": round(time.monotonic() - t0, 3),
    }


@mcp.tool()
def category_summary(product_code: str) -> dict:
    """Overview of one FDA product code (device category) from the precomputed hub table: what it is,
    yearly FDA adverse-event reports, recalls (+latest reasons), clearances/approvals, devices and companies,
    Canadian incidents and top failure modes, cyber advisories, research payments, candidate papers, coverage."""
    code = (product_code or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", code):
        return {"error": "a product code is 3 letters, e.g. DZE; use find_entity to look one up"}
    c = _data().category(code)
    if c is None:
        return {"error": f"{code} is not an FDA product code in the hub"}

    def yearly(series):
        return {str(p["year"]): p["value"] for p in series if p["value"] is not None and p["year"] >= 1992}

    out = {
        "code": code,
        "name": c["name"],
        "facts": c["facts"],
        "page": f"/code/{code}",
        "fda_links": c["links"],
        "fda_adverse_event_reports": {k: c["mdr"][k] for k in ("total", "deaths", "injuries", "malfunctions")}
        | {
            "by_year": yearly(c["mdr"]["series"]),
            "top_device_problems": c["mdr"]["problems"][:8],
            "top_patient_outcomes": c["mdr"]["outcomes"][:6],
        },
        "recalls": {
            "total": c["recalls"]["total"],
            "class1": c["recalls"]["class1"],
            "by_year": yearly(c["recalls"]["series"]),
            "latest": c["recalls"]["items"][:5],
        },
        "clearances": {k: c["clearances"][k] for k in ("total", "denovo", "pma", "pma_supplements")}
        | {
            "latest": [
                {k: r[k] for k in ("number", "date", "device", "applicant")}
                for r in c["clearances"]["items"][:5]
            ]
        },
        "devices": {k: c["devices"][k] for k in ("brands", "dis", "companies")}
        | {
            "top_companies": [
                {"company": r["company"], "device_identifiers": r["n"]}
                for r in c["devices"]["top_companies"][:8]
            ]
        },
        "canada_incidents": {k: v for k, v in c["canada"].items() if k != "series"}
        | ({"by_year": yearly(c["canada"]["series"])} if c["canada"].get("covered") else {}),
        "cybersecurity_candidate_links": {k: v for k, v in c["cyber"].items() if k not in ("series", "items")}
        | {
            "advisories": [
                {
                    k: a.get(k)
                    for k in (
                        "advisory_id",
                        "advisory_title",
                        "year",
                        "products",
                        "confidence",
                        "cves",
                        "max_cvss",
                        "kev",
                        "vendor_fix",
                    )
                }
                for a in c["cyber"].get("items", [])[:15]
            ],
            "note": "candidate (unreviewed) product -> product code name matches; use /cve/<id> or cve_fixes for fixes",
        },
        "research_payments": {k: v for k, v in c["payments"].items() if k not in ("series", "lists")}
        | {
            "top_studies": [
                {k: r.get(k) for k in ("name", "nct", "payments", "usd")}
                for r in c["payments"].get("lists", {}).get("studies", [])[:8]
            ],
            "top_paying_companies": [
                {k: r.get(k) for k in ("name", "payments", "usd")}
                for r in c["payments"].get("lists", {}).get("companies", [])[:8]
            ],
            "note": "CMS Open Payments research payments 2021-2025 via exact device identifier; funding, not evidence",
        },
        "papers_candidate_links": {
            "strong": c["papers"]["strong"],
            "weak": c["papers"]["weak"],
            "examples": [
                {k: p[k] for k in ("pmid", "title", "year", "level")} for p in c["papers"]["items"][:5]
            ],
            "note": "candidate text matches in the in-vitro PubMed slice; not verified",
        },
        "coverage": c["coverage"],
        "caveats": "Reports/incidents are passive surveillance (not rates, no causation). Empty = not covered; 0 = none recorded. 2026 partial.",
        "hub_build": c["run_id"],
    }
    return json.loads(json.dumps(out, default=str))


@mcp.tool()
def list_templates(audience: str | None = None) -> list[dict]:
    """List verified SPARQL templates (id, question, params with examples, endpoint, returned columns).
    ``audience``: research, troubleshooting, design or student."""
    ts = catalog.load_all().values()
    return [
        t.as_dict() | {"example_params": t.example_params()}
        for t in ts
        if not audience or audience in t.audience
    ]


@mcp.tool()
def run_verified_query(template_id: str, params: dict | None = None) -> dict:
    """Run a verified template with parameters (validated; see list_templates). Returns rows, the exact
    SPARQL that ran, the endpoint and timing."""
    try:
        t = catalog.get(template_id)
        q = t.fill(params or {})
    except (KeyError, catalog.ParamError) as e:
        return {"error": str(e)}
    t0 = time.monotonic()
    try:
        rows = SparqlClient(config.endpoint_url(t.endpoint), timeout=TIMEOUT).select(q)
    except Exception as e:
        return {"error": f"query failed: {type(e).__name__}: {e}"[:400], "sparql": q, "endpoint": t.endpoint}
    return _rows_out(
        rows,
        time.monotonic() - t0,
        template=t.id,
        title=t.title,
        endpoint=t.endpoint,
        sparql=q,
        description=t.description,
    )


_SELECT_ASK = re.compile(
    r"^\s*(PREFIX\s+\S*\s*<[^>]*>\s*|BASE\s*<[^>]*>\s*|#[^\n]*\n\s*)*(SELECT|ASK)\b", re.I
)


def guard_sparql(query: str, max_limit: int = MAX_ROWS) -> str:
    """Read-only guard used by run_sparql: no update keywords, SELECT/ASK only, LIMIT <= max_limit."""
    assert_read_only(query)
    if not _SELECT_ASK.match(query):
        raise ReadOnlyViolation("only SELECT or ASK queries are allowed")
    return ensure_limit(query, max_limit)


@mcp.tool()
def run_sparql(query: str, endpoint: str = "frink") -> dict:
    """Run a read-only SPARQL SELECT/ASK. ``endpoint``: frink (FDA medical-device-kg, public QLever),
    legacy (:3031 in-vitro PubMed + FDA test copy), local:hub, local:hc_incidents, local:open_payments,
    local:device_cyber. Update keywords (INSERT/DELETE/LOAD/CLEAR/DROP/CREATE/ADD/MOVE/COPY) are rejected;
    LIMIT is capped at 1000; timeout 60 s. Prefer run_verified_query when a template fits."""
    try:
        url = config.endpoint_url(endpoint)
        q = guard_sparql(query)
    except (ValueError, ReadOnlyViolation) as e:
        return {"error": str(e)}
    t0 = time.monotonic()
    try:
        rows = SparqlClient(url, timeout=TIMEOUT).select(q)
    except Exception as e:
        return {"error": f"query failed: {type(e).__name__}: {e}"[:400], "sparql": q}
    return _rows_out(rows, time.monotonic() - t0, endpoint=endpoint, sparql=q)


# ---- schema ---------------------------------------------------------------------------------
FDA_CORE = {
    "ProductCode": "FDA product code (device category); ex:productCode is the 3-letter code",
    "ProductClassificationRecord": "classification: deviceName, deviceClass, reviewPanel, medicalSpecialtyDescription, hasRegulationNumber, implantFlag",
    "TPLCRecord": "FDA total-product-life-cycle aggregate per product code: reportCount, deathReportCount, hasMDRStatistic, hasDeviceProblem, hasPatientOutcome",
    "MDRStatistic": "adverse-event reports for one product code in one year: year, reportCount, death/injury/malfunctionReportCount",
    "DeviceProblem": "reported device problem term with reportCount (via TPLC)",
    "K510Record": "510(k)/De Novo: kNumber, productCode, decisionDate, deviceName, applicant, decisionDescription",
    "PMARecord": "PMA approval or supplement: pmaNumber, supplementNumber, supplementReason, tradeName, applicant, decisionDate, hasProductCode",
    "RecallRecord": "recall: recallNumber, recallInitiationDate, recallClassification, recallingFirm, reasonForRecall, rootCauseDescription, recallAction, hasProductCode",
    "UDIDeviceRecord": "GUDID device: brandName, companyName, versionModelNumber, hasProductCode, mriSafetyStatus, isSterile, isSingleUse (5.2 M)",
    "MAUDEReport": "individual adverse-event report (sample only on :3031; 25 M on FRINK) - use TPLC/MDRStatistic for counts",
}
SOURCE_DIRS = {
    "hc_incidents": "hc_incidents",
    "open_payments": "open_payments",
    "device_cyber": "device_cyber",
}


def _ontology_terms(path: Path) -> list[dict]:
    from rdflib import Graph
    from rdflib.namespace import OWL, RDF, RDFS

    g = Graph()
    g.parse(path, format="turtle")
    out = []
    for kind, cls in (
        ("class", OWL.Class),
        ("property", OWL.ObjectProperty),
        ("property", OWL.DatatypeProperty),
    ):
        for s in g.subjects(RDF.type, cls):
            out.append(
                {
                    "kind": kind,
                    "iri": str(s),
                    "label": str(g.value(s, RDFS.label) or ""),
                    "comment": str(g.value(s, RDFS.comment) or "")[:200],
                }
            )
    return sorted(out, key=lambda d: (d["kind"], d["iri"]))


def _find_ontology(key: str) -> Path | None:
    cands = [REPO / "sources" / key / "ontology.ttl"]
    root = config.DRKG_ROOT / key
    if (root / "latest").exists():
        cands.append(root / "out" / (root / "latest").resolve().name / "ontology.ttl")
    cands += sorted((root / "out").glob("*/ontology.ttl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return next((p for p in cands if p.exists()), None)


@mcp.tool()
def describe_schema(source: str | None = None) -> dict:
    """Classes and properties with plain-English labels. ``source``: fda (FRINK medical-device-kg),
    papers (legacy :3031 PubMed), hub (product code x year summary), hc_incidents, open_payments,
    device_cyber. Omit to get the list of sources, their endpoints and prefixes."""
    sources = {
        "fda": {"endpoint": "frink", "prefix": "ex: <https://bmedesign.org/medical-device-kg/ns/>"},
        "papers": {"endpoint": "legacy", "prefix": "pmx: <http://medicaldevice.com/ontology/pubmed/>"},
        "hub": {"endpoint": "local:hub", "prefix": "hub: <https://bmedesign.org/device-hub/ns/>"},
        "hc_incidents": {
            "endpoint": "local:hc_incidents",
            "prefix": "hci: <https://bmedesign.org/hc-device-incidents-kg/ns/>",
        },
        "open_payments": {
            "endpoint": "local:open_payments",
            "prefix": "op: <https://bmedesign.org/open-payments-kg/ns/>",
        },
        "device_cyber": {
            "endpoint": "local:device_cyber",
            "prefix": "cyber: <https://bmedesign.org/device-cyber-kg/ns/>",
        },
    }
    if not source:
        return {
            "sources": sources,
            "join_key": "FDA product code IRI https://bmedesign.org/medical-device-kg/id/product-code/<lowercase>",
        }
    if source == "fda":
        return {
            **sources["fda"],
            "classes": FDA_CORE,
            "hint": "For counts and trends use TPLCRecord/MDRStatistic, not MAUDEReport rows.",
        }
    if source == "papers":
        return {
            **sources["papers"],
            "classes": {
                "Publication": "paper (subject https://pubmed.ncbi.nlm.nih.gov/<pmid>/): bibo:pmid, dct:title, dct:issued",
                "ProductCodeCandidate": "candidate paper->product code link: pmx:publication, pmx:candidateProductCode, pmx:candidateLevel (strong|weak), pmx:matchedName",
            },
        }
    if source == "hub":
        p = config.hub_data_dir() / "ontology.ttl"
        return {
            **sources["hub"],
            "terms": _ontology_terms(p) if p.exists() else [],
            "note": "one hub:ProductCodeYear node per (code, year) with activity; absent property = not covered",
        }
    if source in SOURCE_DIRS:
        p = _find_ontology(SOURCE_DIRS[source])
        if p is None:
            return {**sources[source], "error": "ontology not found yet (source not built)"}
        return {**sources[source], "terms": _ontology_terms(p)}
    return {"error": f"unknown source {source!r}", "sources": list(sources)}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
