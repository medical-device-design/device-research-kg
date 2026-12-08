"""FDA inputs for the product code x year table, read from FRINK (medical-device-kg on QLever) and the
legacy local store (:3031) with read-only aggregate SPARQL. Every query is a module constant so the
README can cite it and anyone can re-run it ("copy the SPARQL").

Coverage windows (from the data, 2026-12-08 probes; see README):
* MDR statistics (TPLC, openFDA device/event): 1992-2026 (1991 has 13 rows, 1900 is a bad date)
* 510(k) / De Novo decisions: 1976-2026; PMA decisions: 1976-2026
* Recalls (cfRES/openFDA recall, by initiation date): 2002-2026 (earlier dates are typos)
* 2026 is a partial year everywhere.
"""

from __future__ import annotations

import pandas as pd

from common.sparql import SparqlClient

PFX = """PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX pmx: <http://medicaldevice.com/ontology/pubmed/>
PREFIX dct: <http://purl.org/dc/terms/>
"""
PC_PREFIX = "https://bmedesign.org/medical-device-kg/id/product-code/"

COVERAGE = {
    "mdr": (1992, 2026),
    "k510": (1976, 2026),
    "pma": (1976, 2026),
    "recall": (2002, 2026),
}
PARTIAL_YEAR = 2026
FDA_RETRIEVED = "2026-10-10"  # ex:retrievedAt on the FRINK FDA records

Q_PRODUCT_CODES = (
    PFX
    + """SELECT ?code ?name ?device_class ?review_panel ?specialty ?regulation ?regulation_title
       ?implant ?life_sustaining ?submission_type WHERE {
  ?pc a ex:ProductCode ; ex:productCode ?code .
  OPTIONAL { ?pc skos:altLabel ?alt }
  OPTIONAL {
    ?c a ex:ProductClassificationRecord ; ex:hasProductCode ?pc .
    OPTIONAL { ?c ex:deviceName ?cname }
    OPTIONAL { ?c ex:deviceClass ?device_class }
    OPTIONAL { ?c ex:reviewPanel ?review_panel }
    OPTIONAL { ?c ex:medicalSpecialtyDescription ?specialty }
    OPTIONAL { ?c ex:implantFlag ?implant }
    OPTIONAL { ?c ex:lifeSustainSupportFlag ?life_sustaining }
    OPTIONAL { ?c ex:submissionTypeId ?submission_type }
    OPTIONAL { ?c ex:hasRegulationNumber ?r .
               OPTIONAL { ?r skos:notation ?regulation }
               OPTIONAL { ?r rdfs:label ?regulation_title } }
  }
  BIND(COALESCE(?cname, ?alt) AS ?name)
}"""
)

Q_MDR = (
    PFX
    + """SELECT ?code ?year ?reports ?deaths ?injuries ?malfunctions ?other WHERE {
  ?s a ex:MDRStatistic ; ex:relatedTPLC ?t ; ex:year ?year ; ex:reportCount ?reports .
  ?t ex:productCode ?code .
  OPTIONAL { ?s ex:deathReportCount ?deaths }
  OPTIONAL { ?s ex:injuryReportCount ?injuries }
  OPTIONAL { ?s ex:malfunctionReportCount ?malfunctions }
  OPTIONAL { ?s ex:otherReportCount ?other }
}"""
)

Q_TPLC_CODES = PFX + "SELECT ?code WHERE { ?t a ex:TPLCRecord ; ex:productCode ?code }"

Q_K510 = (
    PFX
    + """SELECT ?code ?year (COUNT(DISTINCT ?k) AS ?n) (SUM(IF(STRSTARTS(?num, "DEN"), 1, 0)) AS ?denovo)
WHERE {
  ?k a ex:K510Record ; ex:productCode ?code ; ex:decisionDate ?d ; ex:kNumber ?num .
  BIND(YEAR(?d) AS ?year)
} GROUP BY ?code ?year"""
)

Q_PMA = (
    PFX
    + """SELECT ?code ?year (SUM(IF(BOUND(?sup), 0, 1)) AS ?originals) (SUM(IF(BOUND(?sup), 1, 0)) AS ?supplements)
WHERE {
  ?k a ex:PMARecord ; ex:productCode ?code ; ex:decisionDate ?d .
  OPTIONAL { ?k ex:supplementNumber ?sup }
  BIND(YEAR(?d) AS ?year)
} GROUP BY ?code ?year"""
)

Q_RECALL = (
    PFX
    + """SELECT ?pc ?year (COUNT(DISTINCT ?r) AS ?n) (COUNT(DISTINCT ?c1) AS ?class1) WHERE {
  ?r a ex:RecallRecord ; ex:hasProductCode ?pc ; ex:recallInitiationDate ?d .
  OPTIONAL { ?r ex:recallClassification "Class I" . BIND(?r AS ?c1) }
  BIND(YEAR(?d) AS ?year)
} GROUP BY ?pc ?year"""
)

# Legacy :3031 in-vitro PubMed slice: candidate (NOT verified) paper -> product code links.
Q_PAPER_CANDIDATES = (
    PFX
    + """SELECT ?pc ?year ?level (COUNT(DISTINCT ?pub) AS ?n) WHERE {
  ?c pmx:candidateProductCode ?pc ; pmx:publication ?pub ; pmx:candidateLevel ?level .
  OPTIONAL { ?pub dct:issued ?issued }
  BIND(YEAR(?issued) AS ?year)
} GROUP BY ?pc ?year ?level"""
)


def _code_from_iri(iri: str) -> str:
    return iri.rsplit("/", 1)[-1].upper()


def _num(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    for c in cols:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype("int64")
    return df


def _frame(rows: list[dict], cols: list[str]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)


def in_window(df: pd.DataFrame, key: str) -> tuple[pd.DataFrame, int]:
    """Keep rows whose year is inside the coverage window; return (kept, dropped_count)."""
    lo, hi = COVERAGE[key]
    y = pd.to_numeric(df["year"], errors="coerce")
    keep = y.between(lo, hi)
    out = df[keep].copy()
    out["year"] = y[keep].astype("int64")
    return out, int((~keep).sum())


def fetch_product_codes(client: SparqlClient) -> pd.DataFrame:
    cols = [
        "code",
        "name",
        "device_class",
        "review_panel",
        "specialty",
        "regulation",
        "regulation_title",
        "implant",
        "life_sustaining",
        "submission_type",
    ]
    df = _frame(client.select(Q_PRODUCT_CODES), cols)
    df["code"] = df["code"].str.strip().str.upper()
    # one row per code (a code with two classification rows keeps the first non-null values)
    return df.groupby("code", as_index=False).first().sort_values("code").reset_index(drop=True)


def fetch_mdr(client: SparqlClient) -> pd.DataFrame:
    cols = ["code", "year", "reports", "deaths", "injuries", "malfunctions", "other"]
    df = _num(_frame(client.select(Q_MDR), cols), cols[2:])
    return df


def fetch_tplc_codes(client: SparqlClient) -> set[str]:
    return {r["code"].strip().upper() for r in client.select(Q_TPLC_CODES)}


def fetch_k510(client: SparqlClient) -> pd.DataFrame:
    return _num(_frame(client.select(Q_K510), ["code", "year", "n", "denovo"]), ["n", "denovo"])


def fetch_pma(client: SparqlClient) -> pd.DataFrame:
    cols = ["code", "year", "originals", "supplements"]
    return _num(_frame(client.select(Q_PMA), cols), cols[2:])


def fetch_recalls(client: SparqlClient) -> pd.DataFrame:
    df = _num(_frame(client.select(Q_RECALL), ["pc", "year", "n", "class1"]), ["n", "class1"])
    df["code"] = df["pc"].map(_code_from_iri)
    return df.drop(columns="pc")


def fetch_paper_candidates(client: SparqlClient) -> pd.DataFrame:
    df = _num(_frame(client.select(Q_PAPER_CANDIDATES), ["pc", "year", "level", "n"]), ["n"])
    df["code"] = df["pc"].map(_code_from_iri)
    return df.drop(columns="pc")
