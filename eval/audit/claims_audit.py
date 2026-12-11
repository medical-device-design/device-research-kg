"""Do the numbers the sources publish (README, EDA.md, DECISIONS.md, hub benchmark) match the graphs now?

Each claim is checked with a query written for the audit (not the sources' competency queries), and the
hub benchmark's gold queries for the three new datasets are re-run and compared with their stored answers.
"""

from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path

from auditlib import DRKG_ROOT, Sparql, Tallies, loaded_runs, log, utc_now, write_json

OP = (
    "PREFIX op: <https://bmedesign.org/open-payments-kg/ns/>\nPREFIX core: <https://bmedesign.org/core/ns/>\n"
)
HCI = "PREFIX hci: <https://bmedesign.org/hc-device-incidents-kg/ns/>\n"
CY = "PREFIX cyber: <https://bmedesign.org/device-cyber-kg/ns/>\n"

# (id, dataset, where the number is published, claim, query returning ?n, expected)
CLAIMS = [
    (
        "op-payments",
        "open_payments",
        "sources/open_payments/eda/EDA.md:40",
        "449,559 device payments",
        OP + "SELECT (COUNT(?p) AS ?n) WHERE { ?p a op:ResearchPayment }",
        "449559",
    ),
    (
        "op-mentions",
        "open_payments",
        "sources/open_payments/eda/EDA.md:44",
        "578,762 device mentions",
        OP + "SELECT (COUNT(?m) AS ?n) WHERE { ?m a op:DeviceMention }",
        "578762",
    ),
    (
        "op-medical-supply",
        "open_payments",
        "sources/open_payments/eda/EDA.md:44",
        "2,082 Medical Supply mentions",
        OP + 'SELECT (COUNT(?m) AS ?n) WHERE { ?m a op:DeviceMention ; op:productType "Medical Supply" }',
        "2082",
    ),
    (
        "op-usd",
        "open_payments",
        "session notes / memo",
        "$2,372,887,757.43 in device payments",
        OP + "SELECT (SUM(?a) AS ?n) WHERE { ?p a op:ResearchPayment ; op:amountUSD ?a }",
        "2372887757.43",
    ),
    (
        "op-codes",
        "open_payments",
        "sources/open_payments/eda/EDA.md:118",
        "838 FDA product codes reached (final build 20261210T223408Z)",
        OP + "SELECT (COUNT(DISTINCT ?c) AS ?n) WHERE { ?l a op:ProductCodeLink ; op:productCode ?c }",
        "838",
    ),
    (
        "op-payments-with-code",
        "open_payments",
        "sources/open_payments/eda/EDA.md:114",
        "321,057 payments reach a product code",
        OP
        + """SELECT (COUNT(DISTINCT ?p) AS ?n) WHERE { ?p op:mentionsDevice/op:ofProduct ?prod .
             ?l a op:ProductCodeLink ; op:linkSubject ?prod }""",
        "321057",
    ),
    (
        "op-resolved-dis",
        "open_payments",
        "sources/open_payments/eda/EDA.md:111",
        "2,173 usable distinct PDIs resolve",
        OP + "SELECT (COUNT(DISTINCT ?u) AS ?n) WHERE { ?m op:udiIdentifier ?u }",
        "2173",
    ),
    (
        "op-resolved-mentions",
        "open_payments",
        "sources/open_payments/eda/EDA.md:111",
        "442,531 mentions resolve to a GUDID DI",
        OP + "SELECT (COUNT(?m) AS ?n) WHERE { ?m a op:DeviceMention ; op:udiIdentifier ?u }",
        "442531",
    ),
    (
        "op-device-ncts",
        "open_payments",
        "sources/open_payments/eda/EDA.md:147",
        "731 NCTs on device payments",
        OP + "SELECT (COUNT(DISTINCT ?nct) AS ?n) WHERE { ?s a op:Study ; op:nctId ?nct }",
        "731",
    ),
    (
        "op-ncts-in-ctkg",
        "open_payments",
        "sources/open_payments/eda/EDA.md:151",
        "682 device NCTs in clinical-trials-kg",
        OP + "SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { ?s a op:Study ; op:clinicalTrialsStudy ?t }",
        "682",
    ),
    (
        "op-publication-links",
        "open_payments",
        "sources/open_payments/eda/EDA.md:154",
        "1,049 publication links",
        OP + "SELECT (COUNT(?l) AS ?n) WHERE { ?l a op:PublicationLink }",
        "1049",
    ),
    (
        "hc-incidents",
        "hc_incidents",
        "sources/hc_incidents/DECISIONS.md:9",
        "327,430 incidents",
        HCI + "SELECT (COUNT(?i) AS ?n) WHERE { ?i a hci:Incident }",
        "327430",
    ),
    (
        "hc-device-pairs",
        "hc_incidents",
        "sources/hc_incidents/DECISIONS.md:15",
        "350,240 distinct incident-device pairs",
        HCI + "SELECT (COUNT(?d) AS ?n) WHERE { ?d a hci:IncidentDevice }",
        "350240",
    ),
    (
        "hc-blank-severity",
        "hc_incidents",
        "sources/hc_incidents/DECISIONS.md:12",
        "170 blank severities get no triple",
        HCI
        + "SELECT (COUNT(?i) AS ?n) WHERE { ?i a hci:Incident FILTER NOT EXISTS { ?i hci:hazardSeverity ?s } }",
        "170",
    ),
    (
        "hc-class0",
        "hc_incidents",
        "sources/hc_incidents/DECISIONS.md:16",
        "7,186 class-0 incident-devices, no riskClass (7,211 raw rows; 25 repeated pairs)",
        HCI
        + "SELECT (COUNT(?d) AS ?n) WHERE { ?d hci:riskClassRecorded 0 FILTER NOT EXISTS { ?d hci:riskClass ?c } }",
        "7186",
    ),
    (
        "hc-pref-codes",
        "hc_incidents",
        "sources/hc_incidents/DECISIONS.md:23",
        "2,647 preferred-name codes",
        HCI + "SELECT (COUNT(?c) AS ?n) WHERE { ?c a hci:PreferredNameCode }",
        "2647",
    ),
    (
        "hc-linked-pref-codes",
        "hc_incidents",
        "sources/hc_incidents/eda/EDA.md:198",
        "1,547 pref codes linked (accepted)",
        HCI
        + "SELECT (COUNT(DISTINCT ?p) AS ?n) WHERE { ?l hci:fromPrefCode ?p ; hci:linkStatus hci:LinkAccepted }",
        "1547",
    ),
    (
        "hc-linked-fda-codes",
        "hc_incidents",
        "s5 hub note",
        "1,544 FDA codes covered",
        HCI
        + "SELECT (COUNT(DISTINCT ?c) AS ?n) WHERE { ?l hci:toProductCode ?c ; hci:linkStatus hci:LinkAccepted }",
        "1544",
    ),
    (
        "hc-companies",
        "hc_incidents",
        "sources/hc_incidents/eda/EDA.md:39",
        "4,275 distinct company IDs",
        HCI + "SELECT (COUNT(?c) AS ?n) WHERE { ?c a hci:Company }",
        "4275",
    ),
    (
        "hc-code-assignments",
        "hc_incidents",
        "sources/hc_incidents/eda/EDA.md:40",
        "2,266,549 code assignment rows",
        HCI
        + """SELECT (COUNT(*) AS ?n) WHERE { ?i a hci:Incident ; ?p ?c VALUES ?p { hci:deviceProblem hci:healthEffect
             hci:investigationMethod hci:investigationFinding hci:investigationConclusion hci:unspecifiedCode } }""",
        "2266549",
    ),
    (
        "cy-advisories",
        "device_cyber",
        "sources/device_cyber/EDA.md:9",
        "193 advisories",
        CY + "SELECT (COUNT(?a) AS ?n) WHERE { ?a a cyber:Advisory }",
        "193",
    ),
    (
        "cy-cves",
        "device_cyber",
        "sources/device_cyber/EDA.md:36",
        "532 distinct CVEs",
        CY + "SELECT (COUNT(?v) AS ?n) WHERE { ?v a cyber:Vulnerability }",
        "532",
    ),
    (
        "cy-pairs",
        "device_cyber",
        "sources/device_cyber/EDA.md:36",
        "539 advisory-CVE pairs",
        CY + "SELECT (COUNT(*) AS ?n) WHERE { ?a cyber:hasVulnerability ?v }",
        "539",
    ),
    (
        "cy-remediations",
        "device_cyber",
        "sources/device_cyber/EDA.md:53",
        "2,376 remediations",
        CY + "SELECT (COUNT(?r) AS ?n) WHERE { ?r a cyber:Remediation }",
        "2376",
    ),
    (
        "cy-vendor-fix",
        "device_cyber",
        "sources/device_cyber/EDA.md:53",
        "1,263 vendor_fix",
        CY + 'SELECT (COUNT(?r) AS ?n) WHERE { ?r a cyber:Remediation ; cyber:category "vendor_fix" }',
        "1263",
    ),
    (
        "cy-mitigation",
        "device_cyber",
        "sources/device_cyber/EDA.md:53",
        "1,113 mitigation",
        CY + 'SELECT (COUNT(?r) AS ?n) WHERE { ?r a cyber:Remediation ; cyber:category "mitigation" }',
        "1113",
    ),
    (
        "cy-cwes",
        "device_cyber",
        "sources/device_cyber/EDA.md:39",
        "148 distinct CWEs named by advisories",
        CY + "SELECT (COUNT(DISTINCT ?w) AS ?n) WHERE { ?v cyber:hasWeakness ?w }",
        "148",
    ),
    (
        "cy-kev",
        "device_cyber",
        "sources/device_cyber/EDA.md:48",
        "12 KEV CVEs",
        CY + "SELECT (COUNT(?v) AS ?n) WHERE { ?v cyber:knownExploited true }",
        "12",
    ),
    (
        "cy-vendors",
        "device_cyber",
        "sources/device_cyber/EDA.md:23",
        "83 canonical vendors",
        CY + "SELECT (COUNT(?v) AS ?n) WHERE { ?v a cyber:Vendor }",
        "83",
    ),
    (
        "cy-products",
        "device_cyber",
        "sources/device_cyber/EDA.md:28",
        "586 canonical products (final build)",
        CY + "SELECT (COUNT(?p) AS ?n) WHERE { ?p a cyber:Product }",
        "586",
    ),
    (
        "cy-candidates",
        "device_cyber",
        "sources/device_cyber/EDA.md:89",
        "843 product->code candidates",
        CY
        + 'SELECT (COUNT(?l) AS ?n) WHERE { ?l a cyber:LinkAssertion ; cyber:linkType "product-productcode" }',
        "843",
    ),
    (
        "cy-triples",
        "device_cyber",
        "docs/TEST_REPORT.md:101 (build 20261210T013428Z); graph minus ontology.ttl + void.ttl",
        "119,746 instance triples",
        "MINUS_TTL:SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o }",
        "119746",
    ),
]


def _eq(a: str, b: str) -> bool:
    try:
        return Decimal(a) == Decimal(b)
    except Exception:  # noqa: BLE001
        return a == b


def _norm_rows(rows: list[dict]) -> list[dict]:
    """Numbers normalised; unbound columns dropped (stored gold rows omit them)."""
    out = []
    for r in rows:
        nr = {}
        for k, v in r.items():
            if v is None:
                continue
            try:
                nr[k] = str(Decimal(v).normalize())
            except Exception:  # noqa: BLE001
                nr[k] = v
        out.append(nr)
    return out


def _row_matches(now: dict, gold: dict) -> bool:
    """Gold strings longer than 200 chars are stored cut, ending in an ellipsis: compare the prefix."""
    if set(now) != set(gold):
        return False
    for k, g in gold.items():
        n = now[k]
        if isinstance(g, str) and g.endswith("\u2026"):
            if not n.startswith(g[:-1]):
                return False
        elif n != g:
            return False
    return True


def gold_rows_equal(rows: list[dict], stored: list[dict]) -> tuple[bool, bool]:
    """(same rows in the same order, every stored row present somewhere in the result)."""
    now, gold = _norm_rows(rows), _norm_rows(stored)
    in_order = len(now) >= len(gold) and all(_row_matches(n, g) for n, g in zip(now, gold, strict=False))
    anywhere = all(any(_row_matches(n, g) for n in now) for g in gold)
    return in_order, anywhere


def _ttl_triples_in_graph(base: str, ds: str) -> int:
    """Triples that Fuseki holds only because it also loads the run's ontology.ttl and void.ttl (those not
    already in the N-Triples), so 'instance triples' = all triples minus these. Each is confirmed present
    by a batched VALUES query against the endpoint, so only triples actually loaded are subtracted."""
    import rdflib

    out = DRKG_ROOT / ds / "out" / loaded_runs().get(ds, "")
    nt = rdflib.Graph()
    for f in sorted(out.glob("*.nt")):
        nt.parse(f, format="nt")
    g = rdflib.Graph()
    for name in ("ontology.ttl", "void.ttl"):
        if (out / name).exists():
            g.parse(out / name, format="turtle")
    extra = [t for t in g if t not in nt]
    if any(isinstance(x, rdflib.BNode) for t in extra for x in t):
        raise ValueError("blank nodes in ontology/void: cannot confirm them by query")
    sp = Sparql(f"{base}/{ds}/sparql")
    present = 0
    for i in range(0, len(extra), 40):
        vals = " ".join(f"({s.n3()} {p.n3()} {o.n3()})" for s, p, o in extra[i : i + 40])
        rows = sp.select(f"SELECT (COUNT(*) AS ?n) WHERE {{ VALUES (?s ?p ?o) {{ {vals} }} ?s ?p ?o }}")
        present += int(rows[0]["n"]) if rows else 0
    return present


def run(args) -> dict:
    base = args.endpoint_base
    t = Tallies()
    claims = []
    for cid, ds, where, text, q, exp in CLAIMS:
        try:
            minus_ttl = q.startswith("MINUS_TTL:")
            rows = Sparql(f"{base}/{ds}/sparql").select(q.removeprefix("MINUS_TTL:"))
            got = rows[0]["n"] if rows else None
            if minus_ttl and got is not None:
                got = str(int(got) - _ttl_triples_in_graph(base, ds))
        except Exception as e:  # noqa: BLE001
            got = f"error: {e!r}"[:200]
        ok = got is not None and _eq(str(got), exp)
        claims.append(
            {
                "id": cid,
                "dataset": ds,
                "where": where,
                "claim": text,
                "expected": exp,
                "graph_now": got,
                "ok": ok,
            }
        )
        t.add(f"claims:{ds}", ok, id=cid, where=where, claim=text, published=exp, graph_now=got)
    # benchmark gold answers for the new datasets
    bench = []
    qfile = Path(args.repo) / "eval" / "questions.jsonl"
    for line in qfile.read_text().splitlines():
        q = json.loads(line)
        ep = q.get("gold_endpoint", "")
        if not ep.startswith("local:"):
            continue
        ds = ep.split(":", 1)[1]
        try:
            rows = Sparql(f"{base}/{ds}/sparql").select(q["gold_sparql"])
            gold = q["gold_answer"]
            stored = gold.get("rows", [])
            same_count = len(rows) == gold.get("row_count")
            same_rows, rows_present = gold_rows_equal(rows, stored)
            ok = same_count and rows_present
            ev = {
                "id": q["id"],
                "dataset": ds,
                "row_count_gold": gold.get("row_count"),
                "row_count_now": len(rows),
                "first_rows_equal": same_rows,
                "stored_rows_present": rows_present,
                "gold_at": q.get("gold_at"),
            }
        except Exception as e:  # noqa: BLE001
            ok, ev = False, {"id": q["id"], "dataset": ds, "error": repr(e)[:300]}
        bench.append({**ev, "ok": ok})
        t.add(f"benchmark_gold:{ds}", ok, **ev)
    import export_audit

    log("hub exports (category_year.csv) vs SPARQL ...")
    exports = export_audit.run(base)
    return {
        "started": utc_now(),
        "claims": claims,
        "benchmark_gold": bench,
        "fields": t.summary(),
        "hub_exports": exports,
    }


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--endpoint-base", default="http://localhost:3040")
    ap.add_argument("--repo", required=True)
    args = ap.parse_args(argv)
    log("claims ...")
    res = run(args)
    write_json(Path(args.work_dir) / "results" / "claims.json", res)
    return res


if __name__ == "__main__":
    main()
