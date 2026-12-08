"""Per-product-code detail lists for the web pages and the MCP server, precomputed into ``hub.sqlite`` so
a category page is a few indexed SQLite reads (target < 2 s) instead of live aggregate SPARQL (15-47 s on
Fuseki). Each list comes from one read-only query, saved as CSV in the run's raw dir.

Tables (all keyed by ``product_code``):
  product_codes, category_year      from hub.category_year
  recalls                           FRINK ex:RecallRecord (number, date, class, firm, reason, status, link)
  clearances                        FRINK ex:K510Record (510(k)/De Novo number, decision date, device, applicant)
  pmas                              FRINK ex:PMARecord originals (number, date, trade name, applicant)
  devices                           FRINK GUDID ex:UDIDeviceRecord grouped by brand x company (count of DIs)
  problems                          FRINK TPLC ex:DeviceProblem / ex:PatientOutcome (report counts)
  papers                            :3031 candidate paper links (pmid, title, year, level, matched name)
  paper_titles                      :3031 every pmx:Publication (pmid, title, year) -> search index
  source_entities                   :3040 new-source datasets: every labelled instance of key classes
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

from common.sparql import SparqlClient
from hub import config
from hub.category_year.fda import PFX

Q_RECALLS = (
    PFX
    + """SELECT ?pc ?number ?date ?cls ?firm ?reason ?status ?url WHERE {
  ?r a ex:RecallRecord ; ex:hasProductCode ?pc .
  OPTIONAL { ?r ex:recallNumber ?number } OPTIONAL { ?r ex:recallInitiationDate ?date }
  OPTIONAL { ?r ex:recallClassification ?cls } OPTIONAL { ?r ex:recallingFirm ?firm }
  OPTIONAL { ?r ex:reasonForRecall ?reason } OPTIONAL { ?r ex:recallStatus ?status }
  OPTIONAL { ?r ex:sourceUrl ?url }
}"""
)
Q_CLEARANCES = (
    PFX
    + """SELECT ?code ?number ?date ?device ?applicant ?decision ?type WHERE {
  ?k a ex:K510Record ; ex:productCode ?code ; ex:kNumber ?number .
  OPTIONAL { ?k ex:decisionDate ?date } OPTIONAL { ?k ex:deviceName ?device }
  OPTIONAL { ?k ex:applicant ?applicant } OPTIONAL { ?k ex:decisionDescription ?decision }
  OPTIONAL { ?k ex:clearanceType ?type }
}"""
)
Q_PMAS = (
    PFX
    + """SELECT ?code ?number ?date ?trade ?generic ?applicant WHERE {
  ?k a ex:PMARecord ; ex:productCode ?code ; ex:pmaNumber ?number .
  FILTER NOT EXISTS { ?k ex:supplementNumber ?s }
  OPTIONAL { ?k ex:decisionDate ?date } OPTIONAL { ?k ex:tradeName ?trade }
  OPTIONAL { ?k ex:genericName ?generic } OPTIONAL { ?k ex:applicant ?applicant }
}"""
)
Q_DEVICES = (
    PFX
    + """SELECT ?pc ?brand ?company (COUNT(?u) AS ?n) WHERE {
  ?u a ex:UDIDeviceRecord ; ex:hasProductCode ?pc ; ex:brandName ?brand ; ex:companyName ?company .
} GROUP BY ?pc ?brand ?company"""
)
Q_PROBLEMS = (
    PFX
    + """SELECT ?code ?kind ?label ?n WHERE {
  ?t a ex:TPLCRecord ; ex:productCode ?code .
  { ?t ex:hasDeviceProblem ?x . BIND("device problem" AS ?kind) }
  UNION { ?t ex:hasPatientOutcome ?x . BIND("patient outcome" AS ?kind) }
  ?x rdfs:label ?label ; ex:reportCount ?n .
}"""
)
Q_PAPERS = (
    PFX
    + """PREFIX bibo: <http://purl.org/ontology/bibo/>
SELECT ?pc ?pmid ?title ?issued ?level ?matched ?where WHERE {
  ?c pmx:candidateProductCode ?pc ; pmx:publication ?pub ; pmx:candidateLevel ?level .
  OPTIONAL { ?c pmx:matchedName ?matched } OPTIONAL { ?c pmx:evidenceLocation ?where }
  OPTIONAL { ?pub bibo:pmid ?pmid } OPTIONAL { ?pub dct:title ?title } OPTIONAL { ?pub dct:issued ?issued }
}"""
)
Q_PAPER_TITLES = (
    PFX
    + """PREFIX bibo: <http://purl.org/ontology/bibo/>
SELECT ?pmid ?title ?issued WHERE {
  ?pub a pmx:Publication ; bibo:pmid ?pmid ; dct:title ?title . OPTIONAL { ?pub dct:issued ?issued }
}"""
)

# :3040 new sources: entity classes worth finding by name (label = the record's single rdfs:label).
SOURCE_CLASSES = {
    "open_payments": {
        "op:Manufacturer": "company",
        "op:Study": "study",
        "op:TeachingHospital": "institution",
        "op:Product": "device",
    },
    "hc_incidents": {"hci:Company": "company", "hci:ImdrfCode": "imdrf", "hci:Device": "device"},
    "device_cyber": {
        "cyber:Vulnerability": "cve",
        "cyber:Weakness": "cwe",
        "cyber:Advisory": "advisory",
        "cyber:Vendor": "company",
        "cyber:Product": "device",
    },
}
SRC_PFX = """PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX op: <https://bmedesign.org/open-payments-kg/ns/>
PREFIX hci: <https://bmedesign.org/hc-device-incidents-kg/ns/>
PREFIX cyber: <https://bmedesign.org/device-cyber-kg/ns/>
"""


def q_source_entities(classes: list[str]) -> str:
    vals = " ".join(classes)
    return (
        SRC_PFX
        + f"SELECT ?s ?type ?label WHERE {{ VALUES ?type {{ {vals} }} ?s a ?type ; rdfs:label ?label }}"
    )


def _code(iri: str) -> str:
    return iri.rsplit("/", 1)[-1].upper()


def _df(rows: list[dict], cols: list[str]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)


def fetch(raw_dir: Path, frink: SparqlClient, legacy: SparqlClient, local_url: str = config.LOCAL) -> dict:
    out = {}
    r = _df(frink.select(Q_RECALLS), ["pc", "number", "date", "cls", "firm", "reason", "status", "url"])
    r.insert(0, "product_code", r.pop("pc").map(_code))
    out["recalls"] = r
    out["clearances"] = _df(
        frink.select(Q_CLEARANCES), ["code", "number", "date", "device", "applicant", "decision", "type"]
    ).rename(columns={"code": "product_code"})
    out["pmas"] = _df(
        frink.select(Q_PMAS), ["code", "number", "date", "trade", "generic", "applicant"]
    ).rename(columns={"code": "product_code"})
    d = _df(frink.select(Q_DEVICES), ["pc", "brand", "company", "n"])
    d.insert(0, "product_code", d.pop("pc").map(_code))
    out["devices"] = d
    out["problems"] = _df(frink.select(Q_PROBLEMS), ["code", "kind", "label", "n"]).rename(
        columns={"code": "product_code"}
    )
    p = _df(legacy.select(Q_PAPERS), ["pc", "pmid", "title", "issued", "level", "matched", "where"])
    p.insert(0, "product_code", p.pop("pc").map(_code))
    out["papers"] = p
    out["paper_titles"] = _df(legacy.select(Q_PAPER_TITLES), ["pmid", "title", "issued"])
    frames = []
    for ds, classes in SOURCE_CLASSES.items():
        try:
            rows = SparqlClient(local_url.format(dataset=ds), timeout=300).select(
                q_source_entities(list(classes))
            )
        except Exception as e:  # a source not loaded yet must not break the hub
            print(f"warn: {ds}: {e}")
            rows = []
        f = _df(rows, ["s", "type", "label"])
        f["dataset"] = ds
        frames.append(f)
    out["source_entities"] = pd.concat(frames, ignore_index=True)
    raw_dir.mkdir(parents=True, exist_ok=True)
    for name, df in out.items():
        df.to_csv(raw_dir / f"details_{name}.csv", index=False)
    return out


def load_raw(raw_dir: Path) -> dict:
    names = [
        "recalls",
        "clearances",
        "pmas",
        "devices",
        "problems",
        "papers",
        "paper_titles",
        "source_entities",
    ]
    return {
        n: pd.read_csv(raw_dir / f"details_{n}.csv", dtype=str, keep_default_na=False, na_values=[""])
        for n in names
    }


def tidy(frames: dict) -> dict:
    """Types, short text, ordering."""
    f = dict(frames)
    for name in ("recalls", "clearances", "pmas"):
        f[name] = f[name].assign(year=pd.to_numeric(f[name]["date"].astype(str).str[:4], errors="coerce"))
    # OPTIONAL fields with two values (e.g. two status strings) multiply rows: keep one per recall
    f["recalls"] = f["recalls"].drop_duplicates(["product_code", "number", "date", "firm"]).copy()
    f["recalls"]["reason"] = f["recalls"]["reason"].astype("string").str.slice(0, 400)
    f["clearances"] = f["clearances"].drop_duplicates(["product_code", "number"]).copy()
    f["pmas"] = f["pmas"].drop_duplicates(["product_code", "number"]).copy()
    for name in ("devices", "problems"):
        f[name]["n"] = pd.to_numeric(f[name]["n"], errors="coerce").fillna(0).astype(int)
    pa = f["papers"].copy()
    pa["year"] = pd.to_numeric(pa["issued"].astype(str).str[:4], errors="coerce")
    f["papers"] = pa
    pt = f["paper_titles"].copy()
    pt["year"] = pd.to_numeric(pt["issued"].astype(str).str[:4], errors="coerce")
    f["paper_titles"] = pt
    for df in f.values():  # FDA free text (recall actions, firms) can carry contact e-mails
        for c in df.columns:
            if df[c].dtype == object or str(df[c].dtype) == "string":
                df[c] = df[c].map(config.redact, na_action="ignore")
    return f


INDEXES = {
    "category_year": ["product_code", "year"],
    "product_codes": ["product_code"],
    "recalls": ["product_code"],
    "clearances": ["product_code"],
    "pmas": ["product_code"],
    "devices": ["product_code"],
    "problems": ["product_code"],
    "papers": ["product_code"],
}


def write_sqlite(db: Path, frames: dict, table: pd.DataFrame, dim: pd.DataFrame) -> dict:
    db.parent.mkdir(parents=True, exist_ok=True)
    tmp = db.with_suffix(".tmp")
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp)
    counts = {}
    all_frames = {"category_year": table, "product_codes": dim, **frames}
    for name, df in all_frames.items():
        d = df.copy()
        for c in d.columns:
            if str(d[c].dtype) in ("Int64", "boolean", "string"):
                d[c] = d[c].astype(object).where(d[c].notna(), None)
        d.to_sql(name, con, index=False)
        counts[name] = int(len(d))
        if name in INDEXES:
            con.execute(f"CREATE INDEX idx_{name} ON {name} ({', '.join(INDEXES[name])})")
    con.execute("CREATE INDEX idx_devices_company ON devices (company)")
    con.execute("CREATE INDEX idx_paper_titles_pmid ON paper_titles (pmid)")
    con.commit()
    con.close()
    tmp.replace(db)
    return counts


def run(
    out_dir: Path, raw_dir: Path, table: pd.DataFrame, dim: pd.DataFrame, reuse_raw=None, hub_root=None, **_
):
    if reuse_raw and (Path(hub_root) / "raw" / reuse_raw / "details_recalls.csv").exists():
        frames = load_raw(Path(hub_root) / "raw" / reuse_raw)
    else:
        frames = fetch(
            raw_dir, SparqlClient(config.FRINK, timeout=600), SparqlClient(config.LEGACY, timeout=900)
        )
    counts = write_sqlite(Path(out_dir) / "hub.sqlite", tidy(frames), table, dim)
    return {"tables": counts}
