"""Read-only access to a hub build (``hub.sqlite`` + ``category_year.json``) for the web app and the MCP
server. Everything a category page needs comes from indexed SQLite reads (no SPARQL at page time)."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections import Counter
from pathlib import Path

from hub.search.search import Searcher

FDA_RETRIEVED = "2026-10-10"
_TOP = re.compile(r"^(?P<code>[A-Z]\d{2,}) (?P<term>.*) \((?P<n>\d+)\)$")

SOURCES = {
    "mdr": ("FDA MAUDE / TPLC (openFDA device/event)", "https://open.fda.gov/apis/device/event/"),
    "recall": (
        "FDA recall database (cfRES / openFDA device/recall)",
        "https://open.fda.gov/apis/device/recall/",
    ),
    "k510": ("FDA 510(k) and De Novo database", "https://open.fda.gov/apis/device/510k/"),
    "pma": ("FDA PMA database", "https://open.fda.gov/apis/device/pma/"),
    "classification": ("FDA product classification", "https://open.fda.gov/apis/device/classification/"),
    "udi": ("FDA GUDID (AccessGUDID)", "https://accessgudid.nlm.nih.gov/"),
    "papers": ("PubMed in-vitro slice (team's legacy graph, :3031)", "https://pubmed.ncbi.nlm.nih.gov/"),
    "ca": ("Health Canada Medical Device Incident database", "https://hpr-rps.hres.ca/mdi_landing.php"),
    "op": ("CMS Open Payments (research payments)", "https://openpaymentsdata.cms.gov/"),
    "cyber": (
        "CISA ICS medical advisories + NVD",
        "https://www.cisa.gov/news-events/cybersecurity-advisories",
    ),
}


def fda_links(code: str) -> dict:
    return {
        "classification": "https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfPCD/classification.cfm?"
        f"start_search=1&productcode={code}",
        "tplc": f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfTPLC/tplc.cfm?id={code}",
        "maude": f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfMAUDE/search.cfm?productcode={code}",
        "recalls": f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfRES/res.cfm?productcode={code}",
        "k510": f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfPMN/pmn.cfm?start_search=1&productcode={code}",
        "gudid": f"https://accessgudid.nlm.nih.gov/devices/search?query=product_code:{code}",
    }


def k510_link(number: str) -> str:
    if str(number).upper().startswith("DEN"):
        return f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfpmn/denovo.cfm?id={number}"
    return f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfpmn/pmn.cfm?ID={number}"


def pma_link(number: str) -> str:
    return f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfpma/pma.cfm?id={number}"


def regulation_link(reg: str | None) -> str | None:
    if not reg or not re.match(r"^\d{3}\.\d+$", str(reg)):
        return None
    return f"https://www.ecfr.gov/current/title-21/section-{reg}"


CLASS_TEXT = {
    "1": "Class I (low risk)",
    "2": "Class II (moderate risk)",
    "3": "Class III (high risk)",
    "U": "Unclassified",
    "N": "Not classified",
    "f": "HDE",
}


class HubData:
    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir)
        self.db = self.dir / "hub.sqlite"
        self.search = Searcher(self.db)
        self._local = threading.local()
        meta = self.dir / "category_year.json"
        self.meta = json.loads(meta.read_text()) if meta.exists() else {"columns": [], "sources": []}
        self.run_id = self.meta.get("run_id", self.dir.resolve().name)

    @property
    def con(self) -> sqlite3.Connection:
        c = getattr(self._local, "con", None)
        if c is None:
            c = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True, check_same_thread=False)
            c.row_factory = sqlite3.Row
            self._local.con = c
        return c

    def q(self, sql: str, args: tuple = ()) -> list[dict]:
        return [dict(r) for r in self.con.execute(sql, args).fetchall()]

    def columns(self) -> list[str]:
        return [r["name"] for r in self.q("PRAGMA table_info(category_year)")]

    # ---- product code (category) page --------------------------------------------------------
    def product_code(self, code: str) -> dict | None:
        rows = self.q("SELECT * FROM product_codes WHERE product_code = ?", (code.upper(),))
        return rows[0] if rows else None

    def years(self, code: str) -> list[dict]:
        return self.q("SELECT * FROM category_year WHERE product_code = ? ORDER BY year", (code.upper(),))

    def category(self, code: str) -> dict | None:
        code = code.upper()
        pc = self.product_code(code)
        if pc is None:
            return None
        ys = self.years(code)
        cols = set(ys[0]) if ys else set()

        def total(col, lo=None):
            return sum(
                int(r[col] or 0) for r in ys if r.get(col) is not None and (lo is None or r["year"] >= lo)
            )

        def covered(flag):
            return any(r.get(flag) for r in ys)

        def series(col, flag):
            return [{"year": r["year"], "value": r[col] if r.get(flag) else None} for r in ys]

        out = {
            "code": code,
            "name": pc.get("name") or "(no FDA name)",
            "facts": {
                "device_class": CLASS_TEXT.get(str(pc.get("device_class") or ""), pc.get("device_class")),
                "regulation": pc.get("regulation"),
                "regulation_title": pc.get("regulation_title"),
                "regulation_link": regulation_link(pc.get("regulation")),
                "review_panel": pc.get("review_panel"),
                "specialty": pc.get("specialty"),
                "implant": pc.get("implant"),
                "life_sustaining": pc.get("life_sustaining"),
                "in_fda": bool(pc.get("in_fda_product_codes")),
            },
            "links": fda_links(code),
            "run_id": self.run_id,
            "fda_retrieved": FDA_RETRIEVED,
        }
        out["mdr"] = {
            "total": total("fda_mdr_reports"),
            "deaths": total("fda_mdr_deaths"),
            "injuries": total("fda_mdr_injuries"),
            "malfunctions": total("fda_mdr_malfunctions"),
            "series": series("fda_mdr_reports", "cov_mdr"),
            "problems": self.q(
                "SELECT label, n FROM problems WHERE product_code=? AND kind='device problem' ORDER BY n DESC LIMIT 10",
                (code,),
            ),
            "outcomes": self.q(
                "SELECT label, n FROM problems WHERE product_code=? AND kind='patient outcome' ORDER BY n DESC LIMIT 8",
                (code,),
            ),
        }
        out["recalls"] = {
            "total": total("fda_recalls"),
            "class1": total("fda_recalls_class1"),
            "series": series("fda_recalls", "cov_recall"),
            "items": self.q(
                "SELECT number, date, cls, firm, reason, status, url FROM recalls WHERE product_code=? "
                "ORDER BY date DESC LIMIT 15",
                (code,),
            ),
        }
        out["clearances"] = {
            "total": total("fda_510k_decisions"),
            "denovo": total("fda_denovo_decisions"),
            "pma": total("fda_pma_originals"),
            "pma_supplements": total("fda_pma_supplements"),
            "series": series("fda_510k_decisions", "cov_k510"),
            "items": [
                {**r, "link": k510_link(r["number"])}
                for r in self.q(
                    "SELECT number, date, device, applicant, decision FROM clearances WHERE product_code=? "
                    "ORDER BY date DESC LIMIT 12",
                    (code,),
                )
            ],
            "pmas": [
                {**r, "link": pma_link(r["number"])}
                for r in self.q(
                    "SELECT number, date, trade, applicant FROM pmas WHERE product_code=? ORDER BY date DESC LIMIT 8",
                    (code,),
                )
            ],
        }
        devs = self.q(
            "SELECT brand, company, n FROM devices WHERE product_code=? ORDER BY n DESC LIMIT 25", (code,)
        )
        agg = self.q(
            "SELECT COUNT(*) AS brands, COALESCE(SUM(n),0) AS dis, COUNT(DISTINCT company) AS companies "
            "FROM devices WHERE product_code=?",
            (code,),
        )[0]
        comps = self.q(
            "SELECT company, SUM(n) AS n, COUNT(*) AS brands FROM devices WHERE product_code=? GROUP BY company "
            "ORDER BY n DESC LIMIT 12",
            (code,),
        )
        from hub.search.build_index import company_key

        for c in comps:
            c["key"] = company_key(c["company"])
        for d in devs:
            d["key"] = f"{code}|{d['brand']}|{d['company']}"
        out["devices"] = {**agg, "items": devs, "top_companies": comps}
        papers = self.q(
            'SELECT pmid, title, year, level, matched, "where" AS location FROM papers WHERE product_code=? '
            "ORDER BY (level='strong') DESC, year DESC LIMIT 15",
            (code,),
        )
        out["papers"] = {
            "strong": total("papers_candidate_strong"),
            "weak": total("papers_candidate_weak"),
            "items": papers,
            "series": series("papers_candidate_strong", "cov_papers"),
        }
        # Health Canada (Session 3 export)
        if "cov_ca" in cols and covered("cov_ca"):
            tops: Counter = Counter()
            for r in ys:
                for k in ("ca_top_problem_l1_1", "ca_top_problem_l1_2", "ca_top_problem_l1_3"):
                    m = _TOP.match(str(r.get(k) or ""))
                    if m:
                        tops[f"{m['code']} {m['term']}"] += int(m["n"])
            out["canada"] = {
                "covered": True,
                "total": total("ca_incidents"),
                "deaths": total("ca_deaths"),
                "injuries": total("ca_injuries"),
                "series": series("ca_incidents", "cov_ca"),
                "top_problems": tops.most_common(6),
                "regime_break": any(r.get("ca_regime_break") for r in ys),
                "conclusions": {
                    k.replace("ca_conclusion_", "").replace("_", " "): total(k)
                    for k in sorted(cols)
                    if k.startswith("ca_conclusion_")
                },
            }
        else:
            out["canada"] = {"covered": False}
        out["payments"] = self._source_block(ys, cols, "op")
        out["cyber"] = self._source_block(ys, cols, "cyber")
        out["coverage"] = self.coverage_notes()
        return out

    def _source_block(self, ys, cols, prefix) -> dict:
        flag = f"cov_{prefix}"
        if flag not in cols or not any(r.get(flag) for r in ys):
            key = {"op": "open_payments", "cyber": "device_cyber", "ca": "hc_incidents"}[prefix]
            loaded = any(
                s.get("key") == key and s.get("status") == "ok" for s in self.meta.get("sources", [])
            )
            return {"covered": False, "source_loaded": loaded}
        measures = [c for c in sorted(cols) if c.startswith(prefix + "_")]
        totals = {}
        for c in measures:
            vals = [r[c] for r in ys if r.get(flag) and isinstance(r.get(c), int | float)]
            if vals:
                totals[c.split("_", 1)[1]] = round(sum(vals), 2)
        first = measures[0] if measures else None
        return {
            "covered": True,
            "totals": totals,
            "series": [{"year": r["year"], "value": r.get(first) if r.get(flag) else None} for r in ys]
            if first
            else [],
            "series_label": first.split("_", 1)[1].replace("_", " ") if first else "",
        }

    def coverage_notes(self) -> list[dict]:
        seen, out = set(), []
        for c in self.meta.get("columns", []):
            g = c["group"]
            if g in seen:
                continue
            seen.add(g)
            out.append(
                {
                    "group": g,
                    "source": c.get("group_label", c["source"]),
                    "years": c["coverage_years"],
                    "codes": c["codes"],
                }
            )
        return out

    # ---- entity pages -------------------------------------------------------------------------
    def company(self, key: str) -> dict | None:
        names = [r["name"] for r in self.q("SELECT name FROM company_names WHERE key = ?", (key,))]
        if not names:
            return None
        ph = ",".join("?" * len(names))
        return {
            "key": key,
            "title": names[0],
            "names": names,
            "codes": self.q(
                f"SELECT d.product_code, p.name, SUM(d.n) AS n, COUNT(*) AS brands FROM devices d "
                f"LEFT JOIN product_codes p USING (product_code) WHERE d.company IN ({ph}) "
                f"GROUP BY d.product_code ORDER BY n DESC LIMIT 40",
                tuple(names),
            ),
            "recalls": self.q(
                f"SELECT product_code, number, date, cls, reason, url FROM recalls WHERE firm IN ({ph}) "
                f"ORDER BY date DESC LIMIT 25",
                tuple(names),
            ),
            "clearances": [
                {**r, "link": k510_link(r["number"])}
                for r in self.q(
                    f"SELECT product_code, number, date, device FROM clearances WHERE applicant IN ({ph}) "
                    f"ORDER BY date DESC LIMIT 25",
                    tuple(names),
                )
            ],
        }

    def device(self, key: str) -> dict | None:
        try:
            code, brand, company = key.split("|", 2)
        except ValueError:
            return None
        rows = self.q(
            "SELECT n FROM devices WHERE product_code=? AND brand=? AND company=?", (code, brand, company)
        )
        if not rows:
            return None
        from hub.search.build_index import company_key

        pc = self.product_code(code) or {}
        return {
            "code": code,
            "code_name": pc.get("name"),
            "brand": brand,
            "company": company,
            "company_key": company_key(company),
            "n": rows[0]["n"],
            "other_codes": self.q(
                "SELECT d.product_code, p.name, d.n FROM devices d LEFT JOIN product_codes p USING (product_code) "
                "WHERE d.brand=? AND d.company=? AND d.product_code<>? ORDER BY d.n DESC LIMIT 10",
                (brand, company, code),
            ),
        }

    def paper(self, pmid: str) -> dict | None:
        rows = self.q("SELECT pmid, title, year FROM paper_titles WHERE pmid = ?", (pmid,))
        if not rows:
            return None
        links = self.q(
            'SELECT pa.product_code, p.name, pa.level, pa.matched, pa."where" AS location FROM papers pa '
            "LEFT JOIN product_codes p USING (product_code) WHERE pa.pmid=? ORDER BY (pa.level='strong') DESC",
            (pmid,),
        )
        return {**rows[0], "links": links}

    def entity_by_iri(self, iri: str) -> dict | None:
        rows = self.q(
            "SELECT s AS iri, type, label, dataset FROM source_entities WHERE s = ? LIMIT 1", (iri,)
        )
        return rows[0] if rows else None
