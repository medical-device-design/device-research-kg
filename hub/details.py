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
  cyber_links                       :3040 device_cyber product -> product code CANDIDATE links (score >= 0.50
                                    or accepted, not rejected; all unreviewed today) with the advisories naming the product
  cyber_cves                        :3040 device_cyber advisory -> CVE (severity, max CVSS, KEV, vendor fix)
  op_studies / op_manufacturers /   :3040 open_payments research payments per product code (exact GUDID DI
  op_products                       links): distinct payments and dollars per study / paying company / device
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


# identifier worth finding exactly (NCT, CVE, CWE, advisory id) -> stored as the search alias
SOURCE_IDS = {"open_payments": "op:nctId", "device_cyber": "cyber:cveId|cyber:cweId|cyber:advisoryId"}


def q_source_entities(classes: list[str], dataset: str | None = None) -> str:
    vals = " ".join(classes)
    path = SOURCE_IDS.get(dataset or "")
    alias = f"OPTIONAL {{ ?s {path} ?a }} " if path else ""
    return (
        SRC_PFX + f"SELECT ?s ?type ?label (SAMPLE(?a) AS ?alias) WHERE {{ VALUES ?type {{ {vals} }} "
        f"?s a ?type ; rdfs:label ?label . {alias}}} GROUP BY ?s ?type ?label"
    )


# The source's own cut-off for its category_year export: sources/device_cyber/transform.py
# CATEGORY_YEAR_MIN_CONFIDENCE (D28; tests/hub/test_cyber_cutoff.py keeps the two equal). Accepted links count
# whatever their score and rejected links never do, as in category_year.
CYBER_MIN_CONFIDENCE = 0.5
# The link score is read as cyber:matchScore or, from builds before the rename, cyber:confidence (the local
# name collided with core:confidence, which is high|medium|low; see common/README.md "Renamed properties").

Q_CYBER_LINKS = (
    SRC_PFX
    + """SELECT ?pc ?product ?product_name ?vendor ?confidence ?method ?status ?advisory ?advisory_id
       ?advisory_title ?year WHERE {
  ?l cyber:linkType "product-productcode" ; cyber:linkSubject ?product ; cyber:linkObject ?pc ;
     (cyber:matchScore|cyber:confidence) ?confidence ; cyber:reviewStatus ?status .
  FILTER((?confidence >= MIN_CONF || ?status = "accepted") && ?status != "rejected")
  OPTIONAL { ?l cyber:method ?method }
  OPTIONAL { ?product rdfs:label ?product_name }
  OPTIONAL { ?product cyber:madeBy/rdfs:label ?vendor }
  ?ap cyber:ofProduct ?product ; cyber:inAdvisory ?advisory .
  ?advisory cyber:advisoryId ?advisory_id .
  OPTIONAL { ?advisory rdfs:label ?advisory_title }
  OPTIONAL { ?advisory cyber:advisoryYear ?year }
}"""
).replace("MIN_CONF", str(CYBER_MIN_CONFIDENCE))
Q_CYBER_CVES = (
    SRC_PFX
    + """SELECT ?advisory ?cve ?vuln (SAMPLE(?sev) AS ?severity) (MAX(?score) AS ?max_cvss)
       (MAX(?k) AS ?kev) (MAX(?vf) AS ?vendor_fix) WHERE {
  ?advisory a cyber:Advisory ; cyber:hasVulnerability ?vuln . ?vuln cyber:cveId ?cve .
  OPTIONAL { ?vuln cyber:severity ?sev }
  OPTIONAL { ?vuln cyber:knownExploited ?kev0 . BIND(IF(?kev0, 1, 0) AS ?k) }
  OPTIONAL { ?vuln cyber:hasScore/cyber:baseScore ?score }
  OPTIONAL { ?r cyber:remediates ?vuln ; cyber:inAdvisory ?advisory ; cyber:isVendorFix ?vf0 .
             BIND(IF(?vf0, 1, 0) AS ?vf) }
} GROUP BY ?advisory ?cve ?vuln"""
)
Q_OP_STUDIES = (
    SRC_PFX
    + """SELECT ?code ?study ?name ?nct (COUNT(DISTINCT ?p) AS ?payments) (SUM(?amt) AS ?usd)
       (MIN(?y) AS ?first) (MAX(?y) AS ?last) WHERE {
  { SELECT DISTINCT ?code ?study ?p ?amt ?y WHERE {
      ?l a op:ProductCodeLink ; op:linkSubject ?prod ; op:productCode ?code .
      ?m op:ofProduct ?prod ; op:inPayment ?p . ?p op:forStudy ?study ; op:amountUSD ?amt ; op:programYear ?y } }
  ?study rdfs:label ?name . OPTIONAL { ?study op:nctId ?nct }
} GROUP BY ?code ?study ?name ?nct"""
)
Q_OP_MANUFACTURERS = (
    SRC_PFX
    + """SELECT ?code ?mfr ?name (COUNT(DISTINCT ?p) AS ?payments) (SUM(?amt) AS ?usd) WHERE {
  { SELECT DISTINCT ?code ?mfr ?p ?amt WHERE {
      ?l a op:ProductCodeLink ; op:linkSubject ?prod ; op:productCode ?code .
      ?m op:ofProduct ?prod ; op:inPayment ?p . ?p op:paidBy ?mfr ; op:amountUSD ?amt } }
  ?mfr rdfs:label ?name
} GROUP BY ?code ?mfr ?name"""
)
Q_OP_PRODUCTS = (
    SRC_PFX
    + """SELECT ?code ?product ?name (COUNT(DISTINCT ?p) AS ?payments) (SUM(?amt) AS ?usd) WHERE {
  { SELECT DISTINCT ?code ?product ?p ?amt WHERE {
      ?l a op:ProductCodeLink ; op:linkSubject ?product ; op:productCode ?code .
      ?m op:ofProduct ?product ; op:inPayment ?p . ?p op:amountUSD ?amt } }
  ?product rdfs:label ?name
} GROUP BY ?code ?product ?name"""
)
# name -> (dataset, query, columns); each optional: an empty / missing dataset gives an empty table
SOURCE_LISTS = {
    "cyber_links": (
        "device_cyber",
        Q_CYBER_LINKS,
        [
            "pc",
            "product",
            "product_name",
            "vendor",
            "confidence",
            "method",
            "status",
            "advisory",
            "advisory_id",
            "advisory_title",
            "year",
        ],
    ),
    "cyber_cves": (
        "device_cyber",
        Q_CYBER_CVES,
        ["advisory", "cve", "vuln", "severity", "max_cvss", "kev", "vendor_fix"],
    ),
    "op_studies": (
        "open_payments",
        Q_OP_STUDIES,
        ["code", "study", "name", "nct", "payments", "usd", "first", "last"],
    ),
    "op_manufacturers": ("open_payments", Q_OP_MANUFACTURERS, ["code", "mfr", "name", "payments", "usd"]),
    "op_products": ("open_payments", Q_OP_PRODUCTS, ["code", "product", "name", "payments", "usd"]),
}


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
                q_source_entities(list(classes), ds)
            )
        except Exception as e:  # a source not loaded yet must not break the hub
            print(f"warn: {ds}: {e}")
            rows = []
        f = _df(rows, ["s", "type", "label", "alias"])
        f["dataset"] = ds
        frames.append(f)
    out["source_entities"] = pd.concat(frames, ignore_index=True)
    for name, (ds, query, cols) in SOURCE_LISTS.items():
        try:
            rows = SparqlClient(local_url.format(dataset=ds), timeout=600).select(query)
        except Exception as e:  # a source not loaded yet must not break the hub
            print(f"warn: {name}: {e}")
            rows = []
        out[name] = _df(rows, cols)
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
    out = {
        n: pd.read_csv(raw_dir / f"details_{n}.csv", dtype=str, keep_default_na=False, na_values=[""])
        for n in names
    }
    for n, (_ds, _q, cols) in SOURCE_LISTS.items():  # older raw runs predate these lists
        f = raw_dir / f"details_{n}.csv"
        out[n] = (
            pd.read_csv(f, dtype=str, keep_default_na=False, na_values=[""])
            if f.exists()
            else pd.DataFrame(columns=cols)
        )
    if "alias" not in out["source_entities"].columns:
        out["source_entities"]["alias"] = None
    return out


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
    f.update(tidy_sources(f))
    for df in f.values():  # FDA free text (recall actions, firms) can carry contact e-mails
        for c in df.columns:
            if df[c].dtype == object or str(df[c].dtype) == "string":
                df[c] = df[c].map(config.redact, na_action="ignore")
    return f


def tidy_sources(f: dict) -> dict:
    out = {}
    num = lambda df, cols: df.assign(**{c: pd.to_numeric(df[c], errors="coerce") for c in cols})  # noqa: E731
    cl = f.get("cyber_links", pd.DataFrame(columns=SOURCE_LISTS["cyber_links"][2])).copy()
    cl.insert(0, "product_code", cl.pop("pc").astype(str).map(_code))
    cl = num(cl, ["confidence", "year"])
    # several matching methods per link give several rows: keep one, methods joined
    if len(cl):
        meth = cl.groupby(["product_code", "product"])["method"].agg(
            lambda m: " ".join(sorted({x for x in m.dropna().astype(str)}))
        )
        cl = cl.drop_duplicates(["product_code", "product", "advisory"]).copy()
        cl["method"] = [meth.get((a, b), "") for a, b in zip(cl["product_code"], cl["product"], strict=True)]
    out["cyber_links"] = cl
    out["cyber_cves"] = num(
        f.get("cyber_cves", pd.DataFrame(columns=SOURCE_LISTS["cyber_cves"][2])),
        ["max_cvss", "kev", "vendor_fix"],
    )
    for name in ("op_studies", "op_manufacturers", "op_products"):
        d = f.get(name, pd.DataFrame(columns=SOURCE_LISTS[name][2])).rename(columns={"code": "product_code"})
        out[name] = num(d, [c for c in ("payments", "usd", "first", "last") if c in d.columns])
    return out


INDEXES = {
    "category_year": ["product_code", "year"],
    "product_codes": ["product_code"],
    "recalls": ["product_code"],
    "clearances": ["product_code"],
    "pmas": ["product_code"],
    "devices": ["product_code"],
    "problems": ["product_code"],
    "papers": ["product_code"],
    "cyber_links": ["product_code"],
    "cyber_cves": ["advisory"],
    "op_studies": ["product_code"],
    "op_manufacturers": ["product_code"],
    "op_products": ["product_code"],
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
    con.execute("CREATE INDEX idx_source_entities_s ON source_entities (s)")
    con.execute("CREATE INDEX idx_cyber_links_advisory ON cyber_links (advisory)")
    con.execute("CREATE INDEX idx_cyber_cves_vuln ON cyber_cves (vuln)")
    con.execute("CREATE INDEX idx_op_studies_study ON op_studies (study)")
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
