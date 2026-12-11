"""Part C: cross-dataset questions. Each question joins >= 2 sources; ``sparql`` runs on the combined store
(:3041 ``integration_all``; SERVICE clauses reach FRINK, :3031 and :3032), ``expected(o)`` computes the
answer independently from the raw files (``oracle.Oracle``) plus direct FRINK / trials lookups.

Answers are lists of rows; ``compare`` says how they are matched: ``rows`` (exact multiset of rows after
value normalisation), ``set`` (exact set), or ``sample`` (an explicitly stated subset of keys must match
exactly; used only where the full answer is unbounded).
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

import pandas as pd

from eval.integration.decisions import CYBER_MIN_CONFIDENCE, FAULT_LABELS, camel
from eval.integration.oracle import Oracle

PFX = """PREFIX op: <https://bmedesign.org/open-payments-kg/ns/>
PREFIX hci: <https://bmedesign.org/hc-device-incidents-kg/ns/>
PREFIX cyber: <https://bmedesign.org/device-cyber-kg/ns/>
PREFIX hub: <https://bmedesign.org/device-hub/ns/>
PREFIX rel: <https://bmedesign.org/device-reliability-kg/ns/>
PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
PREFIX ct: <https://bmedesign.org/clinical-trials-kg/ns/>
PREFIX pmx: <http://medicaldevice.com/ontology/pubmed/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
"""
FRINK = "<https://apps.okn.us/medical-device-kg/sparql>"
TRIALS = "<http://localhost:3032/clinical-trials/sparql>"
LEGACY = "<http://localhost:3031/mdkg-integrated/sparql>"
PC = "https://bmedesign.org/medical-device-kg/id/product-code/"

# reusable graph patterns -------------------------------------------------------------------------
HC_INC = """?hl a hci:ProductCodeLink ; hci:linkStatus hci:LinkAccepted ; hci:fromPrefCode ?pref ; hci:toProductCode ?pc .
  ?idv hci:prefNameCode ?pref ; hci:incident ?inc ."""
OP_PAY = """?ol a op:ProductCodeLink ; op:linkSubject ?prod ; op:linkObject ?pc .
  ?m op:ofProduct ?prod ; op:inPayment ?pay ."""


def cy_prod(cutoff: Decimal = CYBER_MIN_CONFIDENCE) -> str:
    """device_cyber candidate product -> product-code links that count (D16, D28; ``decisions.cyber_link_counts``)."""
    return """?cl a cyber:LinkAssertion ; cyber:linkType "product-productcode" ; cyber:linkSubject ?cprod ; cyber:linkObject ?pc ;
      cyber:reviewStatus ?st ; (cyber:matchScore|cyber:confidence) ?conf .
  FILTER((?conf >= CUT || ?st = "accepted") && ?st != "rejected")""".replace("CUT", str(cutoff))


CY_PROD = cy_prod()
# device_cyber's category_year rule (D16, D28): cut-off = sources/device_cyber transform.CATEGORY_YEAR_MIN_CONFIDENCE
CY_ADV = (
    CY_PROD
    + """
  ?ap cyber:ofProduct ?cprod ; cyber:inAdvisory ?adv ."""
)
# CVE ?v counts for the product when CSAF known_affected lists one of the linked product's affected entries,
# or when the advisory gives no known_affected entry for that CVE (device_cyber DECISIONS D16)
CY_CVE = (
    CY_ADV
    + """
  ?adv cyber:hasVulnerability ?v .
  FILTER(EXISTS { ?v cyber:affects ?ap } || NOT EXISTS { ?v cyber:affects ?anyap . ?anyap cyber:inAdvisory ?adv })"""
)
CRIT = (
    CY_CVE
    + """
  ?v cyber:hasScore ?sc . ?sc cyber:inAdvisory ?adv ; cyber:cvssVersion ?ver ; cyber:baseScore ?bs .
  FILTER(STRSTARTS(?ver, "3") && ?bs >= 9.0)"""
)
KEV = CY_CVE + " ?v cyber:knownExploited true ; cyber:cveId ?cve ."


# Link scores are read as (<ns>matchScore|<ns>confidence), so the suite runs before and after the conformance
# rename (PR #21: <ns>confidence -> <ns>matchScore in device_cyber and crm_performance).
# crm_performance: Abbott model -> FDA product code (the source's model-productcode link nodes).
CRM = """?cml a rel:LinkAssertion ; rel:linkType "model-productcode" ; rel:linkSubject ?model ; rel:linkObject ?pc .
  ?model rel:modelNumber ?mnum ."""


def code_lit(c: str) -> str:
    return f"<{PC}{c.lower()}>"


def code_bind(var: str = "?pc", out: str = "?code") -> str:
    return f'BIND(UCASE(STRAFTER(STR({var}), "/product-code/")) AS {out})'


@dataclass
class Question:
    id: str
    persona: str
    question: str
    sources: list[str]
    sparql: str
    expected: object  # Callable[[Oracle], list[dict]]
    compare: str = "rows"
    federated: list[str] = field(default_factory=list)
    note: str = ""


# ----------------------------------------------------------------------------------- helpers (oracle)
def years(lo: int, hi: int) -> list[int]:
    return list(range(lo, hi + 1))


def op_code_payments(o: Oracle, codes: set[str] | None = None, yrs: list[int] | None = None) -> pd.DataFrame:
    x = o.op_pay_code
    if codes is not None:
        x = x[x["code"].isin(codes)]
    if yrs is not None:
        x = x[x["year"].isin(yrs)]
    return x.merge(
        o.op_pay[["record_id", "amount_d", "nct", "th_ccn", "th_id", "study_name", "mfr_id"]], on="record_id"
    )


def usd(series) -> Decimal:
    return sum(series, Decimal(0))


def hc_pairs(o: Oracle, codes: set[str] | None = None, yrs: list[int] | None = None) -> pd.DataFrame:
    x = o.hc_inc_code
    if codes is not None:
        x = x[x["code"].isin(codes)]
    if yrs is not None:
        x = x[x["year"].isin(yrs)]
    return x


def cyber_codes(o: Oracle) -> set[str]:
    return set(o.cyber_code_products)


def cyber_code_hits(o: Oracle) -> dict[str, list[dict]]:
    return {c: o.cyber_hits(set(p)) for c, p in o.cyber_code_products.items()}


_SUFFIX = set(
    "inc incorporated llc l l c ltd limited corp corporation co company plc gmbh ag sa s a nv bv lp the and "
    "subsidiaries subsidiary holdings usa us".split()
)


def norm_company(name: str) -> str:
    t = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return " ".join(w for w in t.split() if w not in _SUFFIX)


# =================================================================================== the questions
Q: list[Question] = []


def q(**kw):
    Q.append(Question(**kw))


# X01 ---------------------------------------------------------------------------------------------
def _x01(o, code="FRN"):
    rows = []
    hc = hc_pairs(o, {code}, years(2021, 2025))
    op = op_code_payments(o, {code}, years(2021, 2025)).drop_duplicates("record_id")
    hits = o.cyber_hits(set(o.cyber_code_products.get(code, {})))
    for y in years(2021, 2025):
        p = op[op["year"] == y]
        rows.append(
            {
                "year": y,
                "ca_incidents": hc[hc["year"] == y]["INCIDENT_ID"].nunique(),
                "op_payments": len(p),
                "op_usd": usd(p["amount_d"]),
                "cyber_advisories": len({h["adv"] for h in hits if h["year"] == y}),
            }
        )
    return rows


def _x01_sparql(code="FRN"):
    return (
        PFX
        + f"""SELECT ?year (COALESCE(?ca0, 0) AS ?ca_incidents) (COALESCE(?op0, 0) AS ?op_payments)
       (COALESCE(?usd0, 0) AS ?op_usd) (COALESCE(?adv0, 0) AS ?cyber_advisories) WHERE {{
  VALUES ?year {{ "2021" "2022" "2023" "2024" "2025" }}
  OPTIONAL {{ SELECT ?year (COUNT(DISTINCT ?inc) AS ?ca0) WHERE {{
      BIND({code_lit(code)} AS ?pc) {HC_INC} ?inc hci:receiptYear ?ry BIND(STR(?ry) AS ?year) }} GROUP BY ?year }}
  OPTIONAL {{ SELECT ?year (COUNT(?pay) AS ?op0) (SUM(?amt) AS ?usd0) WHERE {{
      SELECT DISTINCT ?year ?pay ?amt WHERE {{ BIND({code_lit(code)} AS ?pc) {OP_PAY}
        ?pay op:programYear ?py ; op:amountUSD ?amt BIND(STR(?py) AS ?year) }} }} GROUP BY ?year }}
  OPTIONAL {{ SELECT ?year (COUNT(DISTINCT ?adv) AS ?adv0) WHERE {{
      BIND({code_lit(code)} AS ?pc) {CY_ADV} ?adv cyber:advisoryYear ?ay BIND(STR(?ay) AS ?year) }} GROUP BY ?year }}
}} ORDER BY ?year"""
    )


q(
    id="X01",
    persona="researcher",
    sources=["hc_incidents", "open_payments", "device_cyber"],
    question="For infusion pumps (FRN), per year 2021-2025: how many Canadian incident reports, how many Open "
    "Payments research payments and dollars, and how many CISA advisories?",
    sparql=_x01_sparql("FRN"),
    expected=lambda o: _x01(o, "FRN"),
)


# X02 ---------------------------------------------------------------------------------------------
def _x02(o):
    code = "LZG"
    hc = hc_pairs(o, {code}, years(2021, 2025))
    op = op_code_payments(o, {code}, years(2021, 2025))
    p = o.op_pay.copy()
    p["study"] = p.apply(o.study_key, axis=1)
    st = op.merge(p[["record_id", "study"]], on="record_id")
    rows = []
    for y in years(2021, 2025):
        h = hc[hc["year"] == y]
        rows.append(
            {
                "year": y,
                "ca_deaths": int((h["sev"] == "DEATH").sum()),
                "ca_injuries": int((h["sev"] == "INJURY").sum()),
                "op_studies": st[st["year"] == y]["study"].dropna().nunique(),
            }
        )
    return rows


q(
    id="X02",
    persona="engineer",
    sources=["hc_incidents", "open_payments"],
    question="Insulin pumps (LZG), 2021-2025: Canadian deaths and injuries reported per year, next to the number of "
    "distinct research studies Open Payments money went to that year.",
    sparql=PFX
    + f"""SELECT ?year (COALESCE(?d0,0) AS ?ca_deaths) (COALESCE(?i0,0) AS ?ca_injuries) (COALESCE(?s0,0) AS ?op_studies) WHERE {{
  VALUES ?year {{ "2021" "2022" "2023" "2024" "2025" }}
  OPTIONAL {{ SELECT ?year (SUM(IF(BOUND(?sev) && ?sev = hci:SeverityDeath, 1, 0)) AS ?d0)
     (SUM(IF(BOUND(?sev) && ?sev = hci:SeverityInjury, 1, 0)) AS ?i0) WHERE {{
     SELECT DISTINCT ?inc ?year ?sev WHERE {{ BIND({code_lit("LZG")} AS ?pc) {HC_INC}
       ?inc hci:receiptYear ?ry BIND(STR(?ry) AS ?year) OPTIONAL {{ ?inc hci:hazardSeverity ?sev }} }} }} GROUP BY ?year }}
  OPTIONAL {{ SELECT ?year (COUNT(DISTINCT ?study) AS ?s0) WHERE {{ BIND({code_lit("LZG")} AS ?pc) {OP_PAY}
     ?pay op:programYear ?py ; op:forStudy ?study BIND(STR(?py) AS ?year) }} GROUP BY ?year }}
}} ORDER BY ?year""",
    expected=_x02,
    note="Study = op:Study node (NCT, else manufacturer + study-name slug, open_payments D12); the oracle rebuilds the "
    "key from the raw CSV.",
)


# X03 ---------------------------------------------------------------------------------------------
def _x03(o):
    hc = set(o.hc_inc_code["code"])
    op = set(o.op_pay_code["code"])
    return [{"code": c} for c in sorted(hc & op & cyber_codes(o))]


q(
    id="X03",
    persona="student",
    sources=["hc_incidents", "open_payments", "device_cyber"],
    question="Which FDA product codes appear in all three new sources (Canadian incidents through an accepted link, "
    "Open Payments research payments through GUDID, and a kept cyber candidate link)?",
    sparql=PFX
    + f"""SELECT DISTINCT ?code WHERE {{
  {{ SELECT DISTINCT ?pc WHERE {{ {HC_INC} }} }}
  {{ SELECT DISTINCT ?pc WHERE {{ {OP_PAY} }} }}
  {{ SELECT DISTINCT ?pc WHERE {{ {CY_PROD} }} }}
  {code_bind()} }} ORDER BY ?code""",
    expected=_x03,
    compare="set",
)


# X04 ---------------------------------------------------------------------------------------------
def _x04(o):
    rows = []
    hcn = o.hc_inc_code.groupby("code")["INCIDENT_ID"].nunique()
    for code, hits in cyber_code_hits(o).items():
        kev = {c for h in hits for c in h["cves"] if c in o.kev}
        if kev and code in hcn.index:
            rows.append({"code": code, "kev_cves": len(kev), "ca_incidents": int(hcn[code])})
    return rows


q(
    id="X04",
    persona="engineer",
    sources=["device_cyber", "hc_incidents"],
    question="Which device categories have a known-exploited vulnerability (CISA KEV) affecting a linked product AND "
    "Canadian incident reports? Give the number of KEV CVEs and all-time Canadian incidents.",
    sparql=PFX
    + f"""SELECT ?code ?kev_cves ?ca_incidents WHERE {{
  {{ SELECT ?pc (COUNT(DISTINCT ?v) AS ?kev_cves) WHERE {{ {KEV} }} GROUP BY ?pc }}
  {{ SELECT ?pc (COUNT(DISTINCT ?inc) AS ?ca_incidents) WHERE {{ {HC_INC} }} GROUP BY ?pc }}
  {code_bind()} }} ORDER BY ?code""",
    expected=_x04,
)


# X05 ---------------------------------------------------------------------------------------------
def _x05(o):
    crit = {
        c
        for c, hits in cyber_code_hits(o).items()
        if any(v["max_v3"] is not None and v["max_v3"] >= 9 for h in hits for v in h["cves"].values())
    }
    p = op_code_payments(o, crit, years(2021, 2025)).drop_duplicates("record_id")
    return [{"codes": len(crit), "payments": len(p), "usd": usd(p["amount_d"])}]


q(
    id="X05",
    persona="researcher",
    sources=["device_cyber", "open_payments"],
    question="How much Open Payments research money (distinct payments, PY2021-2025) went to device categories that "
    "have at least one critical (CVSS v3 >= 9.0) vulnerability in a CISA advisory?",
    sparql=PFX
    + f"""SELECT ?codes (COALESCE(?p0, 0) AS ?payments) (COALESCE(?u0, 0) AS ?usd) WHERE {{
  {{ SELECT (COUNT(DISTINCT ?pc) AS ?codes) WHERE {{ {CRIT} }} }}
  {{ SELECT (COUNT(?pay) AS ?p0) (SUM(?amt) AS ?u0) WHERE {{ SELECT DISTINCT ?pay ?amt WHERE {{
       {{ SELECT DISTINCT ?pc WHERE {{ {CRIT} }} }} {OP_PAY} ?pay op:amountUSD ?amt }} }} }}
}}""",
    expected=_x05,
    note="Codes counted even when they received no payments; a payment reaching several critical codes counts once.",
)


# X06 ---------------------------------------------------------------------------------------------
def _x06(o):
    """OP: raw payer spellings + CMS profile name and alternate names of every paying manufacturer id;
    HC: one name per company id (most frequent spelling over all its rows, D10) for companies with a
    manufacturer role; cyber: vendor names as published in the CSAF product trees."""
    ids = set(o.op_pay["mfr_id"])
    op_names = set(o.op_pay["mfr_name"])
    prof = o.op_profiles
    prof = prof[prof["mfr_id"].isin(ids)]
    for col in [c for c in prof.columns if c != "mfr_id"]:
        op_names |= set(prof[col])
    op_n = {norm_company(n) for n in op_names}
    c = o.hc_company
    label = {}
    for cid, g in c.groupby("COMPANY_ID", sort=False):
        label[cid] = Counter(g["COMPANY_NAME"]).most_common(1)[0][0]
    mf = set(c[c["ROLE_E"].str.upper().str.contains("MANUFACTURER")]["COMPANY_ID"])
    hc_n = {norm_company(label[i]) for i in mf}
    cy_n = {norm_company(p["vendor"]) for a in o.cyber_advs for p in a["products"] if p["vendor"]}
    return [{"name": n} for n in sorted((op_n & hc_n & cy_n) - {"", "name not given"})]


def _x06_graph(run):
    op = run(
        PFX
        + """SELECT DISTINCT ?n WHERE { ?m a op:Manufacturer . { ?m rdfs:label ?n } UNION { ?m op:alternateName ?n } }"""
    )
    hc = run(PFX + """SELECT DISTINCT ?n WHERE { ?inc hci:manufacturer ?c . ?c rdfs:label ?n }""")
    cy = run(PFX + """SELECT DISTINCT ?n WHERE { ?v a cyber:Vendor ; cyber:nameAsPublished ?n }""")
    sets = [{norm_company(r["n"]) for r in rows} for rows in (op, hc, cy)]
    return [{"name": n} for n in sorted((sets[0] & sets[1] & sets[2]) - {"", "name not given"})]


q(
    id="X06",
    persona="student",
    sources=["open_payments", "hc_incidents", "device_cyber"],
    question="Which manufacturers appear in all three new sources (paying for device research in Open Payments, named "
    "as manufacturer in a Canadian incident, and vendor in a CISA medical advisory)? Names compared after lowercase, "
    "punctuation and legal-suffix normalisation.",
    sparql=lambda run: _x06_graph(run),
    expected=_x06,
    compare="set",
    note="No shared company identifier exists across the three sources, so this is a NAME match (precision unknown). "
    "Graph side: op:Manufacturer rdfs:label + op:alternateName, hci:Company label of companies with a manufacturer "
    "role, cyber:Vendor label + cyber:nameAsPublished; normalisation applied in Python to both sides.",
)


# X07 ---------------------------------------------------------------------------------------------
def _x07(o):
    p = op_code_payments(o, None, None).dropna(subset=["nct"])
    codes = sorted(p["code"].unique())
    rec = o.frink_recalls(codes)
    rec_codes = set(rec[rec["n"] > 0]["code"])
    with_pubs = set(o.trial_pmids(sorted(p["nct"].unique()))["nct"])
    ncts = set(p[p["code"].isin(rec_codes)]["nct"]) & with_pubs
    return [{"nct": n} for n in sorted(ncts)]


q(
    id="X07",
    persona="researcher",
    sources=["open_payments", "clinical-trials-kg", "frink"],
    federated=["frink"],
    question="Which registered trials received Open Payments device research money, have PubMed papers registered on "
    "ClinicalTrials.gov, and test a device whose FDA product code has had at least one recall?",
    sparql=PFX
    + f"""SELECT DISTINCT ?nct WHERE {{
  SERVICE {FRINK} {{ SELECT ?pc (COUNT(DISTINCT ?r) AS ?recalls) WHERE {{ ?r a ex:RecallRecord ; ex:hasProductCode ?pc }} GROUP BY ?pc }}
  {OP_PAY}
  ?pay op:forStudy ?study . ?study op:nctId ?nct . ?pl a op:PublicationLink ; op:linkSubject ?study .
}} ORDER BY ?nct""",
    expected=_x07,
    compare="set",
)


# X08 ---------------------------------------------------------------------------------------------
def _x08(o):
    p = o.op_pay.dropna(subset=["nct"])
    tot = p.groupby("nct")["amount_d"].apply(lambda s: usd(s))
    big = sorted(n for n, v in tot.items() if v >= Decimal(1_000_000))
    t = o.trials(big, ["overallStatus", "phase"])
    rows = []
    for r in t.itertuples():
        rows.append(
            {"nct": r.nct, "usd": tot[r.nct], "status": r.overallStatus or "", "phase": r.phase or ""}
        )
    return rows


q(
    id="X08",
    persona="researcher",
    sources=["open_payments", "clinical-trials-kg"],
    federated=["trials"],
    question="Which device trials received at least $1M of Open Payments research payments (PY2021-2025), and what "
    "are their ClinicalTrials.gov status and phase?",
    sparql=PFX
    + f"""SELECT ?nct ?usd ?status ?phase WHERE {{
  {{ SELECT ?nct ?ctstudy (SUM(?amt) AS ?usd) WHERE {{
      SELECT DISTINCT ?pay ?amt ?nct ?ctstudy WHERE {{ ?pay a op:ResearchPayment ; op:forStudy ?s ; op:amountUSD ?amt .
        ?s op:nctId ?nct ; op:clinicalTrialsStudy ?ctstudy }} }}
     GROUP BY ?nct ?ctstudy HAVING (SUM(?amt) >= 1000000) }}
  SERVICE {TRIALS} {{ ?ctstudy ct:overallStatus ?status . OPTIONAL {{ ?ctstudy ct:phase ?phase }} }}
}} ORDER BY ?nct ?phase""",
    expected=_x08,
    compare="set",
    note="Trials not in clinical-trials-kg drop out of both sides (inner SERVICE join).",
)


# X09 ---------------------------------------------------------------------------------------------
def _x09(o):
    h = hc_pairs(o, None, [2024]).groupby("code")["INCIDENT_ID"].nunique().reset_index(name="n")
    h = h.sort_values(["n", "code"], ascending=[False, True]).head(10)
    mdr = o.frink_mdr(list(h["code"]))
    m = mdr[mdr["year"] == 2024].groupby("code")["reports"].sum()
    return [
        {"code": r.code, "ca_incidents": int(r.n), "fda_mdr_reports": int(m.get(r.code, 0))}
        for r in h.itertuples()
    ]


q(
    id="X09",
    persona="researcher",
    sources=["hc_incidents", "hub (FRINK MDR)"],
    question="Which 10 device categories had the most Canadian incident reports received in 2024, and how many FDA "
    "adverse-event (MDR) reports did each have in 2024?",
    sparql=PFX
    + f"""SELECT ?code ?ca_incidents (COALESCE(?mdr0, 0) AS ?fda_mdr_reports) WHERE {{
  {{ SELECT ?pc (COUNT(DISTINCT ?inc) AS ?ca_incidents) WHERE {{ {HC_INC} ?inc hci:receiptYear "2024"^^xsd:gYear }}
     GROUP BY ?pc ORDER BY DESC(?ca_incidents) (UCASE(STRAFTER(STR(?pc), "/product-code/"))) LIMIT 10 }}
  OPTIONAL {{ ?n a hub:ProductCodeYear ; hub:productCode ?pc ; hub:year "2024"^^xsd:gYear ; hub:fdaMdrReports ?mdr0 }}
  {code_bind()} }} ORDER BY DESC(?ca_incidents) ?code""",
    expected=_x09,
)


# X10 ---------------------------------------------------------------------------------------------
BDMAX = ["NJR", "NQX", "OOI", "OZN"]


def _x10(o):
    rec = o.frink_recalls(BDMAX).groupby("code")["n"].sum()
    hcn = o.hc_inc_code.groupby("code")["INCIDENT_ID"].nunique()
    rows = []
    for c in BDMAX:
        hits = o.cyber_hits(set(o.cyber_code_products.get(c, {})))
        rows.append(
            {
                "code": c,
                "fda_recalls": int(rec.get(c, 0)),
                "cyber_advisories": len({h["adv"] for h in hits}),
                "ca_incidents": int(hcn.get(c, 0)),
            }
        )
    return rows


q(
    id="X10",
    persona="engineer",
    sources=["device_cyber", "frink", "hc_incidents"],
    federated=["frink"],
    question="For the product codes linked to the BD MAX System advisory (NJR, NQX, OOI, OZN): FDA recalls (all "
    "years), CISA advisories and Canadian incident reports.",
    sparql=PFX
    + f"""SELECT ?code (COALESCE(?r0,0) AS ?fda_recalls) (COALESCE(?a0,0) AS ?cyber_advisories) (COALESCE(?c0,0) AS ?ca_incidents) WHERE {{
  VALUES ?pc {{ {" ".join(code_lit(c) for c in BDMAX)} }}
  OPTIONAL {{ SERVICE {FRINK} {{ SELECT ?fpc (COUNT(DISTINCT ?r) AS ?r0) WHERE {{
      VALUES ?fpc {{ {" ".join(code_lit(c) for c in BDMAX)} }} ?r a ex:RecallRecord ; ex:hasProductCode ?fpc }} GROUP BY ?fpc }}
    FILTER(?fpc = ?pc) }}
  OPTIONAL {{ SELECT ?pc (COUNT(DISTINCT ?adv) AS ?a0) WHERE {{ {CY_ADV} }} GROUP BY ?pc }}
  OPTIONAL {{ SELECT ?pc (COUNT(DISTINCT ?inc) AS ?c0) WHERE {{ {HC_INC} }} GROUP BY ?pc }}
  {code_bind()} }} ORDER BY ?code""",
    expected=_x10,
)


# X11 ---------------------------------------------------------------------------------------------
def _x11(o):
    codes = {
        c
        for c, hits in cyber_code_hits(o).items()
        if any(not v["vendor_fix"] for h in hits for v in h["cves"].values())
    }
    p = op_code_payments(o, codes, [2024])
    rows = []
    for c in sorted(codes):
        x = p[p["code"] == c].drop_duplicates("record_id")
        rows.append({"code": c, "op_usd_2024": usd(x["amount_d"])})
    return rows


q(
    id="X11",
    persona="engineer",
    sources=["device_cyber", "open_payments"],
    question="Which device categories have a CISA-listed vulnerability with no vendor fix (only mitigations), and "
    "how much Open Payments research money did each receive in program year 2024?",
    sparql=PFX
    + f"""SELECT ?code (COALESCE(?u0, 0) AS ?op_usd_2024) WHERE {{
  {{ SELECT DISTINCT ?pc WHERE {{ {CY_CVE}
       FILTER NOT EXISTS {{ ?rem cyber:remediates ?v ; cyber:inAdvisory ?adv ; cyber:isVendorFix true }} }} }}
  OPTIONAL {{ SELECT ?pc (SUM(?amt) AS ?u0) WHERE {{ SELECT DISTINCT ?pc ?pay ?amt WHERE {{ {OP_PAY}
       ?pay op:programYear "2024"^^xsd:gYear ; op:amountUSD ?amt }} }} GROUP BY ?pc }}
  {code_bind()} }} ORDER BY ?code""",
    expected=_x11,
)


# X13 ---------------------------------------------------------------------------------------------
def _x13(o):
    codes = cyber_codes(o)
    ct = o.hc_code_table()
    sw = set(ct[ct["imdrf"].str.startswith("A11")]["PATIENT_DEV_CD"])
    a = o.hc_assign
    inc_sw = set(a[a["PATIENT_DEV_CD"].isin(sw)]["INCIDENT_ID"])
    x = hc_pairs(o, codes)
    x = x[x["INCIDENT_ID"].isin(inc_sw)]
    g = x.groupby("code")["INCIDENT_ID"].nunique()
    return [{"code": c, "ca_software_incidents": int(n)} for c, n in g.items() if n > 0]


q(
    id="X13",
    persona="engineer",
    sources=["hc_incidents", "device_cyber"],
    question="For device categories with CISA cybersecurity advisories, how many Canadian incidents were coded with an "
    "IMDRF 'Computer Software Problem' (A11...) device problem?",
    sparql=PFX
    + f"""SELECT ?code (COUNT(DISTINCT ?inc) AS ?ca_software_incidents) WHERE {{
  {{ SELECT DISTINCT ?pc WHERE {{ {CY_PROD} }} }}
  {HC_INC}
  ?inc hci:deviceProblem ?dp . ?dp skos:notation ?nt FILTER(STRSTARTS(?nt, "A11"))
  {code_bind()} }} GROUP BY ?code ORDER BY ?code""",
    expected=_x13,
    note="Uses the code assigned on the incident (no retired-code resolution) on both sides.",
)


# X14 ---------------------------------------------------------------------------------------------
def _x14(o):
    ncts = sorted(o.op_pay[(o.op_pay["year"] == 2024)].dropna(subset=["nct"])["nct"].unique())
    t = o.trials(ncts, ["hasResults"])
    n = t[t["hasResults"].astype(str).str.lower() == "true"]["nct"].nunique()
    return [{"studies_with_results": int(n), "studies_in_ctkg": int(t["nct"].nunique())}]


q(
    id="X14",
    persona="student",
    sources=["open_payments", "clinical-trials-kg"],
    federated=["trials"],
    question="Of the registered device trials that received Open Payments research money in program year 2024, how "
    "many are in clinical-trials-kg and how many have results posted?",
    sparql=PFX
    + f"""SELECT (COUNT(DISTINCT IF(?res = true, ?ctstudy, ?none)) AS ?studies_with_results) (COUNT(DISTINCT ?ctstudy) AS ?studies_in_ctkg) WHERE {{
  {{ SELECT DISTINCT ?ctstudy WHERE {{ ?pay op:programYear "2024"^^xsd:gYear ; op:forStudy ?s . ?s op:clinicalTrialsStudy ?ctstudy }} }}
  SERVICE {TRIALS} {{ ?ctstudy a ct:ClinicalStudy . OPTIONAL {{ ?ctstudy ct:hasResults ?res }} }}
}}""",
    expected=_x14,
)


# X15 ---------------------------------------------------------------------------------------------
def _x15(o):
    deaths = hc_pairs(o, None, years(2021, 2025))
    deaths = set(
        map(tuple, deaths[deaths["sev"] == "DEATH"][["code", "year"]].drop_duplicates().values.tolist())
    )
    p = op_code_payments(o, None, years(2021, 2025))
    p = p[p["th_ccn"] != ""]
    p = p[[(c, y) in deaths for c, y in zip(p["code"], p["year"], strict=True)]]
    g = p.groupby("year")["th_ccn"].nunique()
    return [
        {"year": int(y), "teaching_hospitals": int(g.get(y, 0))} for y in years(2021, 2025) if g.get(y, 0)
    ]


q(
    id="X15",
    persona="researcher",
    sources=["open_payments", "hc_incidents"],
    question="Per program year 2021-2025: how many teaching hospitals received device research payments for a product "
    "code that had at least one Canadian death report received in that same year?",
    sparql=PFX
    + f"""SELECT ?year (COUNT(DISTINCT ?th) AS ?teaching_hospitals) WHERE {{
  {{ SELECT DISTINCT ?pc ?year WHERE {{ {HC_INC} ?inc hci:hazardSeverity hci:SeverityDeath ; hci:receiptYear ?ry
       BIND(STR(?ry) AS ?year) FILTER(?year >= "2021" && ?year <= "2025") }} }}
  {OP_PAY} ?pay op:programYear ?py ; op:teachingHospital ?th FILTER(STR(?py) = ?year)
}} GROUP BY ?year ORDER BY ?year""",
    expected=_x15,
    note="Teaching hospital identity = CCN (open_payments keys op:TeachingHospital on the CCN).",
)


# X16 ---------------------------------------------------------------------------------------------
def _x16(o):
    op = set(map(tuple, o.op_pay_code[["code", "year"]].drop_duplicates().values.tolist()))
    h = hc_pairs(o, None, years(2021, 2025))
    h = h[[(c, y) in op for c, y in zip(h["code"], h["year"], strict=True)]]
    g = h.groupby("year")["INCIDENT_ID"].nunique()
    return [{"year": int(y), "ca_incidents": int(g[y])} for y in years(2021, 2025) if g.get(y, 0)]


q(
    id="X16",
    persona="researcher",
    sources=["hc_incidents", "open_payments"],
    question="Per year 2021-2025: how many distinct Canadian incident reports concern a device category that received "
    "Open Payments research money in that same program year?",
    sparql=PFX
    + f"""SELECT ?year (COUNT(DISTINCT ?inc) AS ?ca_incidents) WHERE {{
  {{ SELECT DISTINCT ?pc ?year WHERE {{ {OP_PAY} ?pay op:programYear ?py BIND(STR(?py) AS ?year) }} }}
  {HC_INC} ?inc hci:receiptYear ?ry FILTER(STR(?ry) = ?year)
}} GROUP BY ?year ORDER BY ?year""",
    expected=_x16,
)


# X17 ---------------------------------------------------------------------------------------------
def _x17(o):
    by_cve = defaultdict(set)
    for code, hits in cyber_code_hits(o).items():
        for h in hits:
            for c in h["cves"]:
                if c in o.kev:
                    by_cve[c].add(code)
    rows = []
    for cve, codes in sorted(by_cve.items()):
        p = op_code_payments(o, codes, years(2021, 2025)).drop_duplicates("record_id")
        rows.append({"cve": cve, "codes": len(codes), "op_payments": len(p), "op_usd": usd(p["amount_d"])})
    return rows


q(
    id="X17",
    persona="engineer",
    sources=["device_cyber", "open_payments"],
    question="For each known-exploited CVE in a medical advisory: how many linked device categories, and how much "
    "Open Payments research money (distinct payments, PY2021-2025) went to those categories?",
    sparql=PFX
    + f"""SELECT ?cve ?codes (COALESCE(?p0, 0) AS ?op_payments) (COALESCE(?u0, 0) AS ?op_usd) WHERE {{
  {{ SELECT ?cve (COUNT(DISTINCT ?pc) AS ?codes) WHERE {{ {KEV} }} GROUP BY ?cve }}
  OPTIONAL {{ SELECT ?cve (COUNT(?pay) AS ?p0) (SUM(?amt) AS ?u0) WHERE {{ SELECT DISTINCT ?cve ?pay ?amt WHERE {{
      {{ SELECT DISTINCT ?cve ?pc WHERE {{ {KEV} }} }} {OP_PAY} ?pay op:amountUSD ?amt }} }} GROUP BY ?cve }}
}} ORDER BY ?cve""",
    expected=_x17,
    note="Each payment counts once per CVE even when it reaches several of that CVE's codes.",
)


# X18 ---------------------------------------------------------------------------------------------
def _x18(o):
    codes = {c for c, hits in cyber_code_hits(o).items() if hits}
    c = o.hc_company
    mf = c[c["ROLE_E"].str.upper().str.contains("MANUFACTURER")][
        ["INCIDENT_ID", "COMPANY_ID"]
    ].drop_duplicates()
    x = hc_pairs(o, codes).merge(mf, on="INCIDENT_ID")
    g = (
        x.groupby("code")["COMPANY_ID"]
        .nunique()
        .reset_index(name="n")
        .sort_values(["n", "code"], ascending=[False, True])
        .head(10)
    )
    return [{"code": r.code, "ca_manufacturers": int(r.n)} for r in g.itertuples()]


q(
    id="X18",
    persona="student",
    sources=["device_cyber", "hc_incidents"],
    question="Among device categories that appear in at least one CISA medical advisory, which 10 have the most "
    "distinct manufacturers named in Canadian incident reports (all years)?",
    sparql=PFX
    + f"""SELECT ?code ?ca_manufacturers WHERE {{
  {{ SELECT ?pc (COUNT(DISTINCT ?co) AS ?ca_manufacturers) WHERE {{
      {{ SELECT DISTINCT ?pc WHERE {{ {CY_ADV} }} }}
      {HC_INC} ?inc hci:manufacturer ?co }} GROUP BY ?pc }}
  {code_bind()} }} ORDER BY DESC(?ca_manufacturers) ?code LIMIT 10""",
    expected=_x18,
)


# X19 ---------------------------------------------------------------------------------------------
def _x19(o):
    g = o.gudid.dropna(subset=["d"])
    op_devices = set(g[g["id"].isin(set(o.op_ment["lookup_id"].dropna()))]["d"])
    cy = {r["obj"] for r in o.cyber_udi_links()}
    return [{"device": d} for d in sorted(op_devices & cy)]


q(
    id="X19",
    persona="engineer",
    sources=["open_payments", "device_cyber", "frink"],
    question="Which exact GUDID device records are both named (by UDI device identifier) in Open Payments research "
    "payments and linked to a product in a CISA medical advisory?",
    sparql=PFX
    + """SELECT DISTINCT ?device WHERE {
  ?ol a op:ProductCodeLink ; op:viaGudidDevice ?device .
  ?cl a cyber:LinkAssertion ; cyber:linkType "product-udidevice" ; cyber:linkObject ?device .
} ORDER BY ?device""",
    expected=_x19,
    compare="set",
    note="Open Payments side: every resolved DI's GUDID device record (FRINK lookup in the oracle); op records "
    "op:viaGudidDevice only on product-code links, so a DI whose device has no product code would be missed on the "
    "graph side (none expected).",
)


# X20 ---------------------------------------------------------------------------------------------
def _x20(o):
    h = hc_pairs(o, None, [2023])
    h = h[h["sev"] == "DEATH"].groupby("code")["INCIDENT_ID"].nunique()
    mdr = o.frink_mdr(list(h.index))
    m = mdr[mdr["year"] == 2023].groupby("code")["deaths"].sum()
    return [
        {"code": c, "fda_mdr_deaths": int(m[c]), "ca_deaths": int(n)}
        for c, n in sorted(h.items())
        if m.get(c, 0) > 0
    ]


q(
    id="X20",
    persona="researcher",
    sources=["hc_incidents", "hub (FRINK MDR)"],
    question="Which device categories had both FDA MDR death reports and Canadian death reports in 2023, and how many "
    "of each?",
    sparql=PFX
    + f"""SELECT ?code ?fda_mdr_deaths ?ca_deaths WHERE {{
  {{ SELECT ?pc (COUNT(DISTINCT ?inc) AS ?ca_deaths) WHERE {{ {HC_INC}
       ?inc hci:receiptYear "2023"^^xsd:gYear ; hci:hazardSeverity hci:SeverityDeath }} GROUP BY ?pc }}
  ?n a hub:ProductCodeYear ; hub:productCode ?pc ; hub:year "2023"^^xsd:gYear ; hub:fdaMdrDeaths ?fda_mdr_deaths FILTER(?fda_mdr_deaths > 0)
  {code_bind()} }} ORDER BY ?code""",
    expected=_x20,
)


# X21 ---------------------------------------------------------------------------------------------
def _x21(o):
    codes = sorted(o.cyber_code_products)
    rec = o.frink_recalls(codes)
    c1 = set(rec[(rec["class1"] > 0) & rec["year"].between(2016, 2025)]["code"])
    rows = []
    for c, hits in cyber_code_hits(o).items():
        sc = [v["max_v3"] for h in hits for v in h["cves"].values() if v["max_v3"] is not None]
        if c in c1 and sc:
            rows.append({"code": c, "max_cvss": max(sc)})
    return rows


q(
    id="X21",
    persona="engineer",
    sources=["device_cyber", "hub (FRINK recalls)"],
    question="For device categories that had a Class I recall initiated in 2016-2025, what is the highest CVSS v3 "
    "score among vulnerabilities affecting their linked products?",
    sparql=PFX
    + f"""SELECT ?code (MAX(?bs) AS ?max_cvss) WHERE {{
  {{ SELECT DISTINCT ?pc WHERE {{ ?n a hub:ProductCodeYear ; hub:productCode ?pc ; hub:year ?y ; hub:fdaRecallsClass1 ?c1
       FILTER(?c1 > 0 && STR(?y) >= "2016" && STR(?y) <= "2025") }} }}
  {CY_CVE} ?v cyber:hasScore ?sc . ?sc cyber:inAdvisory ?adv ; cyber:cvssVersion ?ver ; cyber:baseScore ?bs FILTER(STRSTARTS(?ver, "3"))
  {code_bind()} }} GROUP BY ?code ORDER BY ?code""",
    expected=_x21,
)


# X22 ---------------------------------------------------------------------------------------------
def _x22(o):
    ncts = sorted(o.op_pay.dropna(subset=["nct"])["nct"].unique())
    tp = o.trial_pmids(ncts)
    legacy = o.remote.existing(
        "legacy", [f"https://pubmed.ncbi.nlm.nih.gov/{p}/" for p in tp["pmid"].unique()], "legacy_pubmed_url"
    )
    hit = tp[tp["pmid"].map(lambda p: f"https://pubmed.ncbi.nlm.nih.gov/{p}/" in legacy)]
    return [{"nct": r.nct, "pmid": r.pmid} for r in hit[["nct", "pmid"]].drop_duplicates().itertuples()]


q(
    id="X22",
    persona="student",
    sources=["open_payments", "clinical-trials-kg", "legacy PubMed (:3031)"],
    federated=["legacy"],
    question="Which trials funded through Open Payments have a registered paper that is also in the team's in-vitro "
    "PubMed slice (legacy :3031 store)?",
    sparql=PFX
    + f"""SELECT DISTINCT ?nct ?pmid WHERE {{
  SERVICE {LEGACY} {{ ?lp a pmx:Publication }}
  BIND(STRBEFORE(STRAFTER(STR(?lp), "https://pubmed.ncbi.nlm.nih.gov/"), "/") AS ?pmid)
  ?pl a op:PublicationLink ; op:pmid ?pmid ; op:linkSubject ?s . ?s op:nctId ?nct .
}} ORDER BY ?nct ?pmid""",
    expected=_x22,
    compare="set",
)


# X23 ---------------------------------------------------------------------------------------------
def _x23(o):
    codes = sorted(o.op_pay_code[o.op_pay_code["year"] == 2023]["code"].unique())
    qk = (
        "PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>\nSELECT ?code (COUNT(DISTINCT ?k) AS ?n) WHERE { "
        "VALUES ?code { %s } ?k a ex:K510Record ; ex:productCode ?code ; ex:decisionDate ?d "
        "FILTER(YEAR(?d) >= 2021 && YEAR(?d) <= 2025) } GROUP BY ?code"
    )
    rows = o.remote.values_query("frink", qk, [f'"{c}"' for c in codes], "k510_2021_2025", batch=100)
    with_k = {r["code"] for r in rows if int(r["n"]) > 0}
    return [{"code": c} for c in codes if c not in with_k]


q(
    id="X23",
    persona="engineer",
    sources=["open_payments", "hub (FRINK 510(k))"],
    question="Which device categories received Open Payments research money in PY2023 but had no 510(k) or De Novo "
    "decision in 2021-2025 (research without a recent clearance)?",
    sparql=PFX
    + f"""SELECT DISTINCT ?code WHERE {{
  {OP_PAY} ?pay op:programYear "2023"^^xsd:gYear .
  FILTER NOT EXISTS {{ ?n hub:productCode ?pc ; hub:year ?y ; hub:fda510kDecisions ?k FILTER(?k > 0 && STR(?y) >= "2021" && STR(?y) <= "2025") }}
  {code_bind()} }} ORDER BY ?code""",
    expected=_x23,
    compare="set",
)


# X24 ---------------------------------------------------------------------------------------------
def _x24(o):
    allc = {r["code"] for r in _x03(o)}
    hc = hc_pairs(o, allc, years(2021, 2025)).groupby("code")["INCIDENT_ID"].nunique()
    op = op_code_payments(o, allc, years(2021, 2025))
    hits = cyber_code_hits(o)
    rows = []
    for c in sorted(allc):
        rows.append(
            {
                "code": c,
                "ca_incidents": int(hc.get(c, 0)),
                "op_payments": op[op["code"] == c]["record_id"].nunique(),
                "cyber_advisories": len({h["adv"] for h in hits.get(c, [])}),
            }
        )
    return rows


q(
    id="X24",
    persona="researcher",
    sources=["hc_incidents", "open_payments", "device_cyber"],
    question="For every device category present in all three new sources: Canadian incidents 2021-2025, Open "
    "Payments research payments PY2021-2025 and CISA advisories (all years).",
    sparql=PFX
    + f"""SELECT ?code (COALESCE(?c0,0) AS ?ca_incidents) (COALESCE(?p0,0) AS ?op_payments) (COALESCE(?a0,0) AS ?cyber_advisories) WHERE {{
  {{ SELECT DISTINCT ?pc WHERE {{ {{ SELECT DISTINCT ?pc WHERE {{ {HC_INC} }} }} {{ SELECT DISTINCT ?pc WHERE {{ {OP_PAY} }} }} {{ SELECT DISTINCT ?pc WHERE {{ {CY_PROD} }} }} }} }}
  OPTIONAL {{ SELECT ?pc (COUNT(DISTINCT ?inc) AS ?c0) WHERE {{ {HC_INC} ?inc hci:receiptYear ?ry FILTER(STR(?ry) >= "2021" && STR(?ry) <= "2025") }} GROUP BY ?pc }}
  OPTIONAL {{ SELECT ?pc (COUNT(DISTINCT ?pay) AS ?p0) WHERE {{ {OP_PAY} }} GROUP BY ?pc }}
  OPTIONAL {{ SELECT ?pc (COUNT(DISTINCT ?adv) AS ?a0) WHERE {{ {CY_ADV} }} GROUP BY ?pc }}
  {code_bind()} }} ORDER BY ?code""",
    expected=_x24,
)


# X25 ---------------------------------------------------------------------------------------------
def _x25(o):
    yrs = set(years(2021, 2025))
    op = o.op_pay_code.groupby("code")["year"].apply(set)
    hc = hc_pairs(o, None, list(yrs)).groupby("code")["year"].apply(set)
    return [{"code": c} for c in sorted(set(op.index) & set(hc.index)) if yrs <= op[c] and yrs <= hc[c]]


q(
    id="X25",
    persona="researcher",
    sources=["open_payments", "hc_incidents"],
    question="Which device categories had Open Payments research money in every program year 2021-2025 AND Canadian "
    "incident reports in every year 2021-2025?",
    sparql=PFX
    + f"""SELECT ?code WHERE {{
  {{ SELECT ?pc (COUNT(DISTINCT ?py) AS ?ny) WHERE {{ {OP_PAY} ?pay op:programYear ?py }} GROUP BY ?pc HAVING (COUNT(DISTINCT ?py) = 5) }}
  {{ SELECT ?pc (COUNT(DISTINCT ?ry) AS ?nh) WHERE {{ {HC_INC} ?inc hci:receiptYear ?ry FILTER(STR(?ry) >= "2021" && STR(?ry) <= "2025") }}
     GROUP BY ?pc HAVING (COUNT(DISTINCT ?ry) = 5) }}
  {code_bind()} }} ORDER BY ?code""",
    expected=_x25,
    compare="set",
)


# X26 ---------------------------------------------------------------------------------------------
def _x26(o):
    codes = sorted(c for c, hits in cyber_code_hits(o).items() if hits)
    qd = (
        "PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>\nSELECT ?pc (COUNT(DISTINCT ?d) AS ?n) WHERE { "
        "VALUES ?pc { %s } ?d ex:hasProductCode ?pc ; ex:hasLabeler ?lab } GROUP BY ?pc"
    )
    rows = o.remote.values_query(
        "frink", qd, [f"<{PC}{c.lower()}>" for c in codes], "gudid_devices_per_code", batch=20
    )
    n = {r["pc"].rsplit("/", 1)[1].upper(): int(r["n"]) for r in rows}
    return [{"code": c, "gudid_devices": n.get(c, 0)} for c in codes]


def _x26_graph(run):
    """Two-step federation through the combined endpoint: local codes first, then one SERVICE call to FRINK
    with those codes as VALUES (a per-row SERVICE would send ~100 requests to the public endpoint)."""
    codes = run(PFX + f"SELECT DISTINCT ?pc WHERE {{ {CY_ADV} }}")
    vals = " ".join(f"<{r['pc']}>" for r in codes)
    # UNION, not OPTIONAL: Jena evaluates the SERVICE branch once instead of once per local row (which drew
    # HTTP 429 from the public endpoint)
    rows = run(
        PFX
        + f"""SELECT ?pc (SUM(?x) AS ?gudid_devices) WHERE {{
  {{ VALUES ?pc {{ {vals} }} BIND(0 AS ?x) }}
  UNION
  {{ SERVICE {FRINK} {{ SELECT ?pc (COUNT(DISTINCT ?d) AS ?x) WHERE {{ VALUES ?pc {{ {vals} }}
      ?d ex:hasProductCode ?pc ; ex:hasLabeler ?lab }} GROUP BY ?pc }} }}
}} GROUP BY ?pc"""
    )
    return sorted(
        ({"code": r["pc"].rsplit("/", 1)[1].upper(), "gudid_devices": r["gudid_devices"]} for r in rows),
        key=lambda r: r["code"],
    )


q(
    id="X26",
    persona="student",
    sources=["device_cyber", "frink"],
    federated=["frink"],
    question="For device categories that appear in a CISA medical advisory, how many GUDID device records does FDA "
    "list under each product code?",
    sparql=lambda run: _x26_graph(run),
    expected=_x26,
    note="GUDID device record = node with ex:hasProductCode and ex:hasLabeler. Two-step federation (local codes, then "
    "one SERVICE call with VALUES) through the combined endpoint.",
)


# X27 ---------------------------------------------------------------------------------------------
def _x27(o):
    h = hc_pairs(o, None, years(2016, 2025))
    h = h[h["sev"] == "DEATH"].groupby("code")["INCIDENT_ID"].nunique().reset_index(name="n")
    h = h.sort_values(["n", "code"], ascending=[False, True]).head(10)
    info = o.frink_code_info(list(h["code"]))
    cls = info.groupby("code")["cls"].agg(lambda s: sorted(set(s))[0])
    return [{"code": r.code, "ca_deaths": int(r.n), "fda_class": cls.get(r.code, "")} for r in h.itertuples()]


q(
    id="X27",
    persona="student",
    sources=["hc_incidents", "frink"],
    federated=["frink"],
    question="Which 10 device categories had the most Canadian death reports received 2016-2025, and what FDA device "
    "class is each?",
    sparql=PFX
    + f"""SELECT ?code ?ca_deaths ?fda_class WHERE {{
  {{ SELECT ?pc (COUNT(DISTINCT ?inc) AS ?ca_deaths) WHERE {{ {HC_INC} ?inc hci:hazardSeverity hci:SeverityDeath ; hci:receiptYear ?ry
       FILTER(STR(?ry) >= "2016" && STR(?ry) <= "2025") }} GROUP BY ?pc ORDER BY DESC(?ca_deaths) (STR(?pc)) LIMIT 10 }}
  OPTIONAL {{ SERVICE {FRINK} {{ SELECT ?fpc (MIN(?c) AS ?fda_class) WHERE {{ ?r a ex:ProductClassificationRecord ; ex:hasProductCode ?fpc ; ex:deviceClass ?c }} GROUP BY ?fpc }}
    FILTER(?fpc = ?pc) }}
  {code_bind()} }} ORDER BY DESC(?ca_deaths) ?code""",
    expected=_x27,
)


# X28 ---------------------------------------------------------------------------------------------
def _x28(o):
    code = "DZE"
    hc = hc_pairs(o, {code}, years(2021, 2025))
    op = op_code_payments(o, {code}, years(2021, 2025)).drop_duplicates("record_id")
    mdr = o.frink_mdr([code])
    rows = []
    for y in years(2021, 2025):
        rows.append(
            {
                "year": y,
                "fda_mdr_reports": int(mdr[mdr["year"] == y]["reports"].sum()),
                "ca_incidents": hc[hc["year"] == y]["INCIDENT_ID"].nunique(),
                "op_usd": usd(op[op["year"] == y]["amount_d"]),
            }
        )
    return rows


q(
    id="X28",
    persona="student",
    sources=["hub (FRINK MDR)", "hc_incidents", "open_payments"],
    question="Dental implants (DZE), 2021-2025: FDA adverse-event reports, Canadian incident reports and Open Payments "
    "research dollars per year.",
    sparql=PFX
    + f"""SELECT ?year (COALESCE(?m0,0) AS ?fda_mdr_reports) (COALESCE(?c0,0) AS ?ca_incidents) (COALESCE(?u0,0) AS ?op_usd) WHERE {{
  VALUES ?year {{ "2021" "2022" "2023" "2024" "2025" }}
  OPTIONAL {{ ?n hub:productCode {code_lit("DZE")} ; hub:year ?hy ; hub:fdaMdrReports ?m0 FILTER(STR(?hy) = ?year) }}
  OPTIONAL {{ SELECT ?year (COUNT(DISTINCT ?inc) AS ?c0) WHERE {{ BIND({code_lit("DZE")} AS ?pc) {HC_INC} ?inc hci:receiptYear ?ry BIND(STR(?ry) AS ?year) }} GROUP BY ?year }}
  OPTIONAL {{ SELECT ?year (SUM(?amt) AS ?u0) WHERE {{ SELECT DISTINCT ?year ?pay ?amt WHERE {{ BIND({code_lit("DZE")} AS ?pc) {OP_PAY}
       ?pay op:programYear ?py ; op:amountUSD ?amt BIND(STR(?py) AS ?year) }} }} GROUP BY ?year }}
}} ORDER BY ?year""",
    expected=_x28,
)


# X29 ---------------------------------------------------------------------------------------------
def _x29(o):
    h = hc_pairs(o, None, [2024])
    codes = set(h[h["sev"] == "DEATH"]["code"])
    p = op_code_payments(o, codes, None).dropna(subset=["nct"])
    return [{"nct": n} for n in sorted(p["nct"].unique())]


q(
    id="X29",
    persona="researcher",
    sources=["open_payments", "hc_incidents"],
    question="Which registered trials (NCT) received Open Payments device research money for a device whose product "
    "code had a Canadian death report received in 2024?",
    sparql=PFX
    + f"""SELECT DISTINCT ?nct WHERE {{
  {{ SELECT DISTINCT ?pc WHERE {{ {HC_INC} ?inc hci:receiptYear "2024"^^xsd:gYear ; hci:hazardSeverity hci:SeverityDeath }} }}
  {OP_PAY} ?pay op:forStudy ?s . ?s op:nctId ?nct .
}} ORDER BY ?nct""",
    expected=_x29,
    compare="set",
)


# ============================================================================ crm_performance (Abbott CRM)
def crm_codes(o) -> pd.Series:
    """product code -> number of Abbott models whose linked GUDID device records list it on FRINK."""
    return o.crm_model_codes.groupby("code")["model"].nunique()


# X30 ---------------------------------------------------------------------------------------------
def _x30(o):
    models = crm_codes(o)
    h = hc_pairs(o, set(models.index)).copy()
    h["fault"] = h["INCIDENT_ID"].map(o.hc_fault)
    inc = h.groupby("code")["INCIDENT_ID"].nunique()
    dc = h[h["fault"] == "device_caused"].groupby("code")["INCIDENT_ID"].nunique()
    return [
        {
            "code": c,
            "abbott_models": int(models[c]),
            "ca_incidents": int(inc[c]),
            "ca_device_caused": int(dc.get(c, 0)),
        }
        for c in sorted(set(models.index) & set(inc.index))
    ]


q(
    id="X30",
    persona="engineer",
    sources=["crm_performance", "hc_incidents"],
    question="For the FDA product codes of Abbott CRM models (model -> GUDID DI -> product code), how many Abbott "
    "models fall under each code, and how many Canadian incidents (all years) were reported under the matching "
    "Canadian device code - in total and with device-fault label device_caused?",
    sparql=PFX
    + f"""SELECT ?code ?abbott_models ?ca_incidents ?ca_device_caused WHERE {{
  {{ SELECT ?pc (COUNT(DISTINCT ?model) AS ?abbott_models) WHERE {{ {CRM} }} GROUP BY ?pc }}
  {{ SELECT ?pc (COUNT(DISTINCT ?inc) AS ?ca_incidents) (COUNT(DISTINCT ?dinc) AS ?ca_device_caused) WHERE {{
      {{ SELECT DISTINCT ?pc WHERE {{ ?l2 a rel:LinkAssertion ; rel:linkType "model-productcode" ; rel:linkObject ?pc }} }}
      {HC_INC}
      OPTIONAL {{ ?inc hci:deviceFaultLabel hci:FaultDeviceCaused . BIND(?inc AS ?dinc) }} }} GROUP BY ?pc }}
  {code_bind()} }} ORDER BY ?code""",
    expected=_x30,
    note="Independent side: the model -> GUDID device record links (links.csv, read as data), product codes looked "
    "up again on FRINK, Health Canada's accepted code links, and the device-fault label recomputed from the raw "
    "investigation-conclusion codes with the run's D25 mapping and precedence.",
)


# X31 ---------------------------------------------------------------------------------------------
def _x31(o):
    m = o.crm_model_codes.merge(o.op_pay_code[["record_id", "code"]], on="code")
    g = m.groupby(["model", "code"])["record_id"].nunique().reset_index()
    return [
        {"model_number": r.model, "code": r.code, "op_payments": int(r.record_id)}
        for r in g.sort_values(["model", "code"]).itertuples()
    ]


q(
    id="X31",
    persona="researcher",
    sources=["crm_performance", "open_payments"],
    question="Which Abbott CRM models have a product code that also appears in Open Payments device research "
    "payments, and how many distinct payments (PY2021-2025) reached that code?",
    sparql=PFX
    + f"""SELECT ?model_number ?code (COUNT(DISTINCT ?pay) AS ?op_payments) WHERE {{
  {CRM} {OP_PAY} {code_bind()} BIND(?mnum AS ?model_number)
}} GROUP BY ?model_number ?code ORDER BY ?model_number ?code""",
    expected=_x31,
)


# X32 ---------------------------------------------------------------------------------------------
def _x32(o):
    models = crm_codes(o)
    hits = cyber_code_hits(o)
    return [
        {"code": c, "abbott_models": int(models[c]), "cyber_advisories": len({h["adv"] for h in hits[c]})}
        for c in sorted(models.index)
        if hits.get(c)
    ]


q(
    id="X32",
    persona="engineer",
    sources=["crm_performance", "device_cyber"],
    question="Which Abbott CRM product codes have a CISA medical cybersecurity advisory affecting a linked product "
    f"(candidate links, score >= {CYBER_MIN_CONFIDENCE} or accepted, not rejected), and how many Abbott models and advisories are there per code?",
    sparql=PFX
    + f"""SELECT ?code (COUNT(DISTINCT ?model) AS ?abbott_models) (COUNT(DISTINCT ?adv) AS ?cyber_advisories) WHERE {{
  {CRM} {CY_ADV} {code_bind()}
}} GROUP BY ?code ORDER BY ?code""",
    expected=_x32,
)


# X34 ---------------------------------------------------------------------------------------------
FAULTS = FAULT_LABELS  # hc_incidents fault.PRECEDENCE: a new label adds a column on both sides


def _x34(o):
    cy = o.hc_code_year()
    g = cy.groupby("year")[["incidents", *[f"fault_{f}" for f in FAULTS]]].sum()
    return [
        {"year": int(y), "incidents": int(r["incidents"]), **{f: int(r[f"fault_{f}"]) for f in FAULTS}}
        for y, r in g.iterrows()
    ]


_X34_SUMS = " ".join(f"(SUM(?f{i}) AS ?{f})" for i, f in enumerate(FAULTS))
_X34_PREDS = " ; ".join(f"hub:caFault{camel(f)} ?f{i}" for i, f in enumerate(FAULTS))

q(
    id="X34",
    persona="student",
    sources=["hub", "hc_incidents"],
    question="Per receipt year, summed over the hub's product code x year cells: Canadian incidents and each "
    f"device-fault label column ({', '.join(FAULTS)}).",
    sparql=PFX
    + f"""SELECT ?year (SUM(?i) AS ?incidents) {_X34_SUMS} WHERE {{
  ?n a hub:ProductCodeYear ; hub:caIncidents ?i ; {_X34_PREDS} .
  BIND(xsd:integer(REPLACE(STR(?n), "^.*/", "")) AS ?year)
}} GROUP BY ?year ORDER BY ?year""",
    expected=_x34,
    note="Sums over code x year cells count an incident once per linked code, on both sides. The label columns "
    "(one per label in hc_incidents fault.PRECEDENCE) must also add up to incidents in every cell "
    "(C9.fault_columns_add_up).",
)


# X35 ---------------------------------------------------------------------------------------------
MDR_YEAR = 2023


def _x35(o):
    models = crm_codes(o)
    codes = sorted(models.index)
    mdr = o.frink_mdr(codes)
    rep = mdr[mdr["year"] == MDR_YEAR].groupby("code")["reports"].sum()
    hcn = hc_pairs(o, set(codes), [MDR_YEAR]).groupby("code")["INCIDENT_ID"].nunique()
    return [
        {
            "code": c,
            "abbott_models": int(models[c]),
            "fda_mdr_reports": int(rep.get(c, 0)),
            "ca_incidents": int(hcn.get(c, 0)),
        }
        for c in codes
    ]


def _x35_graph(run):
    """Two-step federation: Abbott codes from the combined store, then ONE SERVICE call to FRINK (UNION, so Jena
    sends it once) for the FDA MAUDE report counts of those codes."""
    codes = run(PFX + f"SELECT DISTINCT ?code WHERE {{ {CRM} {code_bind()} }}")
    lits = " ".join(f'"{r["code"]}"' for r in codes)
    iris = " ".join(code_lit(r["code"]) for r in codes)
    rows = run(
        PFX
        + f"""SELECT ?code (SUM(?m) AS ?abbott_models) (SUM(?r) AS ?fda_mdr_reports) (SUM(?c) AS ?ca_incidents) WHERE {{
  {{ SELECT ?code (COUNT(DISTINCT ?model) AS ?m) (0 AS ?r) (0 AS ?c) WHERE {{ {CRM} {code_bind()} }} GROUP BY ?code }}
  UNION
  {{ SERVICE {FRINK} {{ SELECT ?code (SUM(?rc) AS ?r) WHERE {{ VALUES ?code {{ {lits} }}
      ?s a ex:MDRStatistic ; ex:relatedTPLC ?t ; ex:year ?y ; ex:reportCount ?rc . ?t ex:productCode ?code .
      FILTER(STR(?y) = "{MDR_YEAR}") }} GROUP BY ?code }} BIND(0 AS ?m) BIND(0 AS ?c) }}
  UNION
  {{ SELECT ?code (COUNT(DISTINCT ?inc) AS ?c) (0 AS ?m) (0 AS ?r) WHERE {{ VALUES ?pc {{ {iris} }}
      {HC_INC} ?inc hci:receiptYear "{MDR_YEAR}"^^xsd:gYear . {code_bind()} }} GROUP BY ?code }}
}} GROUP BY ?code ORDER BY ?code"""
    )
    return [
        {k: r[k] for k in ("code", "abbott_models", "fda_mdr_reports", "ca_incidents")}
        for r in rows
        if r["code"] in {c["code"] for c in codes}
    ]


q(
    id="X35",
    persona="researcher",
    sources=["crm_performance", "frink", "hc_incidents"],
    federated=["frink"],
    question=f"For each FDA product code of Abbott CRM models: Abbott models, FDA MAUDE reports in {MDR_YEAR} (FRINK "
    f"MDR statistics) and Canadian incidents received in {MDR_YEAR}.",
    sparql=lambda run: _x35_graph(run),
    expected=_x35,
    note="Two-step federation through the combined endpoint (local codes, then one SERVICE call with VALUES).",
)


QUESTIONS = {x.id: x for x in Q}
