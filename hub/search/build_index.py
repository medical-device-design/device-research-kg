"""Build the SQLite FTS5 entity index inside ``hub.sqlite`` (run after ``hub.details``).

Entity kinds: product_code, device (GUDID brand x company, ~450k, not all 5M DIs), company, paper,
clearance (510(k)/De Novo/PMA numbers), and whatever the new sources have loaded into :3040 (studies,
teaching hospitals, Canadian companies/devices, IMDRF problem codes, CVEs, CWEs, advisories, vendors).

Table ``entities`` (FTS5, prefix indexes 2-4, diacritics folded):
  title    what the user sees      aliases  other names / IDs    context  where it belongs (code, company)
  kind, key, code, popularity, url are UNINDEXED payload columns.
Table ``entity_terms``: every indexed token with its document frequency (for typo correction).
"""

from __future__ import annotations

import math
import re
import sqlite3
from pathlib import Path
from urllib.parse import quote

import pandas as pd

from common.iri import slug

FTS_DDL = """CREATE VIRTUAL TABLE entities USING fts5(
  title, aliases, context,
  kind UNINDEXED, key UNINDEXED, code UNINDEXED, popularity UNINDEXED, url UNINDEXED,
  tokenize = "unicode61 remove_diacritics 2", prefix = '2 3 4'
)"""

KIND_LABEL = {
    "product_code": "Device category (FDA product code)",
    "device": "Device (GUDID brand)",
    "company": "Company",
    "paper": "Research paper",
    "clearance": "FDA clearance / approval",
    "study": "Clinical study",
    "institution": "Teaching hospital",
    "imdrf": "IMDRF problem code",
    "cve": "Vulnerability (CVE)",
    "cwe": "Weakness type (CWE)",
    "advisory": "Cybersecurity advisory",
}


def company_key(name: str) -> str:
    try:
        return slug(
            re.sub(
                r"\b(inc|llc|ltd|corp|corporation|co|gmbh|ag|sa|plc|incorporated|limited|ab|bv|nv|spa|srl|sas|kk|pty|sl|oy)\b\.?",
                " ",
                str(name).lower(),
            )
        )
    except ValueError:
        return slug(name)


def uninvert(name: str) -> str:
    """FDA names are inverted ("Syringe, Piston"; "Implant, Endosseous, Root-Form"): read them forwards."""
    parts = [p.strip() for p in str(name or "").split(",") if p.strip()]
    if len(parts) < 2 or "(" in name:
        return ""
    return " ".join(reversed(parts))


def _rows_product_codes(con) -> pd.DataFrame:
    pc = pd.read_sql("SELECT * FROM product_codes", con)
    pop = pd.read_sql(
        "SELECT product_code, COALESCE(SUM(fda_mdr_reports),0) + 20*COALESCE(SUM(fda_510k_decisions),0) "
        "+ 50*COALESCE(SUM(fda_recalls),0) AS pop FROM category_year GROUP BY product_code",
        con,
    )
    pc = pc.merge(pop, on="product_code", how="left")
    name = pc["name"].fillna("")
    # everyday names: FDA's inverted name read forwards, plus the 510(k) device names applicants use most
    common = pd.read_sql(
        "SELECT product_code, upper(device) AS device, COUNT(*) AS n FROM clearances "
        "WHERE device IS NOT NULL AND length(device) <= 60 GROUP BY 1, 2 HAVING n >= 3",
        con,
    )
    common = (
        common.sort_values(["product_code", "n"], ascending=[True, False]).groupby("product_code").head(3)
    )
    common = common.groupby("product_code")["device"].agg(" | ".join)
    aliases = (
        pc["product_code"]
        + " | "
        + name.map(uninvert)
        + " | "
        + pc["product_code"].map(common).fillna("")
        + " | "
        + pc["regulation"].fillna("")
        + " "
        + pc["regulation_title"].fillna("")
    )
    return pd.DataFrame(
        {
            "title": pc["product_code"] + " — " + name,
            "aliases": aliases,
            "context": pc["specialty"].fillna("") + " " + pc["review_panel"].fillna(""),
            "kind": "product_code",
            "key": pc["product_code"],
            "code": pc["product_code"],
            "popularity": pc["pop"].fillna(0),
            "url": "/code/" + pc["product_code"],
        }
    )


def _rows_devices(con) -> pd.DataFrame:
    d = pd.read_sql("SELECT product_code, brand, company, n FROM devices", con)
    names = pd.read_sql("SELECT product_code, name FROM product_codes", con)
    d = d.merge(names, on="product_code", how="left")
    d = d[d["brand"].fillna("").str.strip().str.len() > 1]
    return pd.DataFrame(
        {
            "title": d["brand"],
            "aliases": "",
            "context": d["company"].fillna("") + " · " + d["product_code"] + " " + d["name"].fillna(""),
            "kind": "device",
            "key": d["product_code"] + "|" + d["brand"] + "|" + d["company"].fillna(""),
            "code": d["product_code"],
            "popularity": d["n"],
            "url": "",
        }
    )


def _rows_companies(con, source_companies: pd.DataFrame) -> pd.DataFrame:
    d = pd.read_sql(
        "SELECT company AS name, SUM(n) AS n, COUNT(DISTINCT product_code) AS codes FROM devices "
        "GROUP BY company",
        con,
    )
    r = pd.read_sql(
        "SELECT firm AS name, COUNT(*) AS n, COUNT(DISTINCT product_code) AS codes FROM recalls "
        "WHERE firm IS NOT NULL GROUP BY firm",
        con,
    )
    a = pd.read_sql(
        "SELECT applicant AS name, COUNT(*) AS n, COUNT(DISTINCT product_code) AS codes FROM clearances "
        "WHERE applicant IS NOT NULL GROUP BY applicant",
        con,
    )
    s = source_companies.rename(columns={"label": "name"}).assign(n=1, codes=0)[["name", "n", "codes"]]
    allc = pd.concat([d, r, a, s], ignore_index=True).dropna(subset=["name"])
    allc["key"] = allc["name"].map(company_key)
    allc = allc[allc["key"].str.len() > 0]
    # one entity per normalised name: most common spelling as title, others as aliases
    allc = allc.sort_values("n", ascending=False)
    names = (
        allc.groupby(["key", "name"], as_index=False)["n"]
        .sum()
        .sort_values(["key", "n"], ascending=[True, False])
    )
    con.execute("DROP TABLE IF EXISTS company_names")
    names.to_sql("company_names", con, index=False)
    con.execute("CREATE INDEX idx_company_names ON company_names (key)")
    g = allc.groupby("key")
    out = pd.DataFrame(
        {
            "title": g["name"].first(),
            "aliases": g["name"].apply(lambda s: " | ".join(sorted(set(s))[:6])),
            "context": "",
            "kind": "company",
            "popularity": g["n"].sum(),
            "code": "",
        }
    ).reset_index()
    out["url"] = "/company/" + out["key"]
    return out


def _rows_papers(con) -> pd.DataFrame:
    t = pd.read_sql("SELECT pmid, title, year FROM paper_titles WHERE title IS NOT NULL", con)
    links = pd.read_sql(
        "SELECT pmid, COUNT(*) AS n, MIN(product_code) AS code FROM papers GROUP BY pmid", con
    )
    t = t.merge(links, on="pmid", how="left")
    return pd.DataFrame(
        {
            "title": t["title"],
            "aliases": "PMID " + t["pmid"].astype(str),
            "context": t["year"].fillna(0).astype(int).astype(str).replace("0", ""),
            "kind": "paper",
            "key": t["pmid"].astype(str),
            "code": t["code"].fillna(""),
            "popularity": 1 + t["n"].fillna(0),
            "url": "/paper/" + t["pmid"].astype(str),
        }
    )


def _rows_clearances(con) -> pd.DataFrame:
    k = pd.read_sql("SELECT product_code, number, device, applicant, year FROM clearances", con)
    p = pd.read_sql(
        "SELECT product_code, number, COALESCE(trade, generic) AS device, applicant, year FROM pmas", con
    )
    c = pd.concat([k, p], ignore_index=True)
    return pd.DataFrame(
        {
            "title": c["number"] + " — " + c["device"].fillna(""),
            "aliases": c["number"] + " " + c["applicant"].fillna(""),
            "context": c["product_code"].fillna("")
            + " "
            + pd.to_numeric(c["year"], errors="coerce").fillna(0).astype(int).astype(str),
            "kind": "clearance",
            "key": c["number"],
            "code": c["product_code"].fillna(""),
            "popularity": 1,
            "url": "/code/" + c["product_code"].fillna(""),
        }
    )


def _rows_sources(src: pd.DataFrame, popularity: dict | None = None) -> pd.DataFrame:
    from hub.details import SOURCE_CLASSES

    kinds = {cls.split(":")[1]: kind for classes in SOURCE_CLASSES.values() for cls, kind in classes.items()}
    s = src.copy()
    if "alias" not in s.columns:
        s["alias"] = None
    s["local"] = s["type"].astype(str).str.rsplit("/", n=1).str[-1]
    s["kind"] = s["local"].map(kinds).fillna("entity")
    s = s[s["kind"] != "company"]  # companies are merged into the company entities
    ident = s["alias"].fillna("").astype(str)
    short = {"cve": "/cve/", "cwe": "/cwe/", "advisory": "/advisory/"}
    url = [
        f"{short[k]}{i}" if k in short and i else "/entity?iri=" + str(iri)
        for k, i, iri in zip(s["kind"], ident, s["s"], strict=True)
    ]
    return pd.DataFrame(
        {
            "title": s["label"],
            "aliases": (ident + " | " + s["s"].astype(str).str.rsplit("/", n=1).str[-1]).str.strip(" |"),
            "context": s["dataset"].str.replace("_", " ") + " " + s["local"],
            "kind": s["kind"],
            "key": s["s"],
            "code": "",
            "popularity": s["s"].map(popularity or {}).fillna(1),
            "url": url,
        }
    )


def _source_popularity(con) -> dict:
    """Studies: research payments; CVEs: advisories naming them; advisories: CVEs listed."""
    pop: dict = {}
    for sql in (
        "SELECT study AS s, SUM(payments) AS n FROM op_studies GROUP BY study",
        "SELECT vuln AS s, COUNT(*) AS n FROM cyber_cves GROUP BY vuln",
        "SELECT advisory AS s, COUNT(*) AS n FROM cyber_cves GROUP BY advisory",
    ):
        try:
            pop.update(dict(con.execute(sql).fetchall()))
        except sqlite3.Error:  # an older hub.sqlite without the source lists
            pass
    return pop


def build(db: Path) -> dict:
    con = sqlite3.connect(db)
    con.execute("DROP TABLE IF EXISTS entities")
    con.execute("DROP TABLE IF EXISTS entity_terms")
    con.execute("DROP TABLE IF EXISTS entities_vocab")
    con.execute(FTS_DDL)
    src = pd.read_sql("SELECT * FROM source_entities", con)
    src_companies = src[src["type"].astype(str).str.endswith(("/Company", "/Manufacturer", "/Vendor"))]
    parts = {
        "product_code": _rows_product_codes(con),
        "company": _rows_companies(con, src_companies),
        "device": _rows_devices(con),
        "clearance": _rows_clearances(con),
        "paper": _rows_papers(con),
        "sources": _rows_sources(src, _source_popularity(con)),
    }
    counts = {}
    for name, df in parts.items():
        df = df.copy()
        df["popularity"] = (
            pd.to_numeric(df["popularity"], errors="coerce").fillna(0).map(lambda v: math.log1p(v))
        )
        dev = df["url"].astype(str) == ""
        df.loc[dev, "url"] = "/device?key=" + df.loc[dev, "key"].astype(str).map(lambda k: quote(k, safe=""))
        iri = df["url"].astype(str).str.startswith("/entity?iri=")
        df.loc[iri, "url"] = "/entity?iri=" + df.loc[iri, "key"].astype(str).map(lambda k: quote(k, safe=""))
        cols = ["title", "aliases", "context", "kind", "key", "code", "popularity", "url"]
        con.executemany(
            "INSERT INTO entities (title, aliases, context, kind, key, code, popularity, url) VALUES (?,?,?,?,?,?,?,?)",
            df[cols].astype(object).where(df[cols].notna(), "").itertuples(index=False, name=None),
        )
        counts[name] = int(len(df))
    con.execute("DROP TABLE IF EXISTS entity_ids")
    con.execute("CREATE TABLE entity_ids AS SELECT rowid AS id, kind, upper(key) AS key FROM entities")
    con.execute("CREATE INDEX idx_entity_ids ON entity_ids (key, kind)")
    con.execute("CREATE VIRTUAL TABLE entities_vocab USING fts5vocab(entities, 'row')")
    con.execute("CREATE TABLE entity_terms AS SELECT term, doc FROM entities_vocab WHERE length(term) >= 3")
    con.execute("CREATE INDEX idx_entity_terms ON entity_terms (substr(term, 1, 2))")
    con.execute("INSERT INTO entities(entities) VALUES ('optimize')")
    con.commit()
    con.close()
    return counts


def run(out_dir: Path, **_):
    return {"entities": build(Path(out_dir) / "hub.sqlite")}
