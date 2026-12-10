"""The hub reads each source's ``out/<run>/category_year.csv``. None of the three validators compares
that file with the graph. Here every row is recomputed with SPARQL (queries written for the audit, from
the definitions in each source's README / DECISIONS) and compared exactly."""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from auditlib import DRKG_ROOT, Sparql, Tallies

OP = """PREFIX op: <https://bmedesign.org/open-payments-kg/ns/>
SELECT ?code ?y (COUNT(?p) AS ?payments) (SUM(?a) AS ?usd) WHERE {
  { SELECT DISTINCT ?code ?p ?y ?a WHERE {
      ?p a op:ResearchPayment ; op:programYear ?y ; op:amountUSD ?a ; op:mentionsDevice/op:ofProduct ?prod .
      ?l a op:ProductCodeLink ; op:linkSubject ?prod ; op:productCode ?code } } } GROUP BY ?code ?y"""
OP_DISTINCT = """PREFIX op: <https://bmedesign.org/open-payments-kg/ns/>
SELECT ?code ?y (COUNT(DISTINCT ?s) AS ?studies) (COUNT(DISTINCT ?m) AS ?mfrs) WHERE {
  ?p a op:ResearchPayment ; op:programYear ?y ; op:mentionsDevice/op:ofProduct ?prod .
  ?l a op:ProductCodeLink ; op:linkSubject ?prod ; op:productCode ?code .
  OPTIONAL { ?p op:forStudy ?s } OPTIONAL { ?p op:paidBy ?m } } GROUP BY ?code ?y"""
HC = """PREFIX hci: <https://bmedesign.org/hc-device-incidents-kg/ns/>
SELECT ?code ?y (COUNT(?i) AS ?incidents) (SUM(?death) AS ?deaths) (SUM(?inj) AS ?injuries)
       (SUM(?pot) AS ?potential) (SUM(?rec) AS ?recall) WHERE {
  { SELECT DISTINCT ?code ?i WHERE {
      ?l hci:linkStatus hci:LinkAccepted ; hci:fromPrefCode ?pc ; hci:toProductCode ?c .
      ?d hci:prefNameCode ?pc ; hci:incident ?i .
      BIND(UCASE(REPLACE(STR(?c), "^.*/", "")) AS ?code) } }
  ?i hci:receiptYear ?y .
  OPTIONAL { ?i hci:hazardSeverity ?sev } OPTIONAL { ?i hci:recallLinked ?rl }
  BIND(IF(BOUND(?sev) && ?sev = hci:SeverityDeath, 1, 0) AS ?death)
  BIND(IF(BOUND(?sev) && ?sev = hci:SeverityInjury, 1, 0) AS ?inj)
  BIND(IF(BOUND(?sev) && ?sev = hci:SeverityPotentialDeathInjury, 1, 0) AS ?pot)
  BIND(IF(BOUND(?rl) && ?rl = true, 1, 0) AS ?rec)
} GROUP BY ?code ?y"""
# link score: cyber:matchScore, or cyber:confidence in builds before the rename (common/README.md)
CY = """PREFIX cyber: <https://bmedesign.org/device-cyber-kg/ns/>
SELECT ?code ?y (COUNT(DISTINCT ?adv) AS ?advisories) (COUNT(DISTINCT ?cve) AS ?cves)
       (COUNT(DISTINCT ?kev) AS ?kevs) WHERE {
  ?l a cyber:LinkAssertion ; cyber:linkType "product-productcode" ; cyber:linkSubject ?product ;
     cyber:linkObject ?c ; (cyber:matchScore|cyber:confidence) ?conf ; cyber:reviewStatus ?st .
  FILTER((?conf >= MIN_CONF || ?st = "accepted") && ?st != "rejected")
  BIND(UCASE(REPLACE(STR(?c), "^.*/", "")) AS ?code)
  ?ap cyber:ofProduct ?product ; cyber:inAdvisory ?adv . ?adv cyber:advisoryYear ?y .
  OPTIONAL { ?v cyber:affects ?ap ; cyber:cveId ?cve .
             OPTIONAL { ?v cyber:knownExploited true . BIND(?v AS ?kev) } }
} GROUP BY ?code ?y"""


TRANSFORM = Path(__file__).resolve().parents[2] / "sources" / "device_cyber" / "transform.py"


def cyber_min_confidence(transform: Path = TRANSFORM) -> Decimal:
    """device_cyber's category_year cut-off (D28), read from the transform's source text rather than copied as a
    literal: the audit does not import pipeline modules, but must count the same links as the CSV it checks."""
    m = re.search(r'^CATEGORY_YEAR_MIN_CONFIDENCE = Decimal\("([0-9.]+)"\)', transform.read_text(), re.M)
    if not m:
        raise RuntimeError(f"{transform}: CATEGORY_YEAR_MIN_CONFIDENCE = Decimal(...) not found")
    return Decimal(m.group(1))


def cyber_query(transform: Path = TRANSFORM) -> str:
    return CY.replace("MIN_CONF", str(cyber_min_confidence(transform)))


def _csv(source: str) -> tuple[str, list[dict]]:
    run = (DRKG_ROOT / source / "latest").resolve().name
    p = DRKG_ROOT / source / "out" / run / "category_year.csv"
    with open(p, newline="") as fh:
        return str(p), list(csv.DictReader(fh))


def _cmp(t: Tallies, name: str, rows: list[dict], graph: dict, cols: dict) -> int:
    """cols: csv column -> graph key. Absent graph (code, year) = observed zero."""
    n_rows = 0
    for r in rows:
        key = (r["product_code"], str(int(r["year"])))
        g = graph.get(key, {})
        n_rows += 1
        bad = {}
        for c, gk in cols.items():
            want = Decimal(r[c] or "0")
            got = Decimal(str(g.get(gk, "0") or "0"))
            if want != got:
                bad[c] = {"csv": r[c], "graph": str(got)}
        t.add(name, not bad, code=key[0], year=key[1], differences=bad)
    extra = [k for k in graph if k not in {(r["product_code"], str(int(r["year"]))) for r in rows}]
    t.add(
        f"{name}:graph_code_years_missing_from_csv",
        not extra,
        missing=[list(k) for k in extra[:50]],
        count=len(extra),
    )
    return n_rows


def run(base: str) -> dict:
    t = Tallies()
    out = {}
    # open_payments
    path, rows = _csv("open_payments")
    sp = Sparql(f"{base}/open_payments/sparql")
    g = defaultdict(dict)
    for r in sp.select(OP):
        g[(r["code"], r["y"][:4])].update(payments=r["payments"], usd=r["usd"])
    for r in sp.select(OP_DISTINCT):
        g[(r["code"], r["y"][:4])].update(studies=r["studies"], mfrs=r["mfrs"])
    n = _cmp(
        t,
        "open_payments",
        rows,
        g,
        {"payments": "payments", "amount_usd": "usd", "studies": "studies", "manufacturers": "mfrs"},
    )
    out["open_payments"] = {"csv": path, "rows": n}
    # hc_incidents
    path, rows = _csv("hc_incidents")
    sp = Sparql(f"{base}/hc_incidents/sparql")
    g = {(r["code"], r["y"][:4]): r for r in sp.select(HC)}
    n = _cmp(
        t,
        "hc_incidents",
        rows,
        g,
        {
            "incidents": "incidents",
            "deaths": "deaths",
            "injuries": "injuries",
            "potential_death_injury": "potential",
            "recall_linked": "recall",
        },
    )
    out["hc_incidents"] = {"csv": path, "rows": n}
    # device_cyber
    path, rows = _csv("device_cyber")
    sp = Sparql(f"{base}/device_cyber/sparql")
    g = {(r["code"], r["y"][:4]): r for r in sp.select(cyber_query())}
    n = _cmp(
        t,
        "device_cyber",
        rows,
        g,
        {"advisories": "advisories", "cves": "cves", "known_exploited_cves": "kevs"},
    )
    out["device_cyber"] = {"csv": path, "rows": n}
    out["fields"] = t.summary()
    return out
