"""Competency questions (ladder step 6) with independently computed expected answers.

Each question is a SPARQL file ``queries/qNN_<name>.rq`` (first line ``# <question>``) run against the built
graph, and a function here that computes the expected answer **from method B's cells** (``pdftotext -layout``
+ extract_layout.py, written to extraction/cells_b.csv.gz) or from editions.json / links.csv, never from the
graph, the merged cells or assemble.py (q04 uses method A's cells, see e04). A question passes when the query rows equal the expected rows (as
sets of normalised tuples). ``q12`` joins our model -> product code links with FDA MDR (MAUDE) statistics on
FRINK; it needs the network and is skipped offline.

Shared code between the two sides, stated plainly: models.expand (label -> model numbers) and vocab
(category -> harmonised class); a bug there would be on both sides.

CLI: python sources/crm_performance/cq.py --out-dir <out> --raw-dir <raw> [--endpoint URL]
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path

HERE = Path(__file__).resolve().parent
QDIR = HERE / "queries"
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sources.crm_performance import models, vocab  # noqa: E402

PFX = """PREFIX rel: <https://bmedesign.org/device-reliability-kg/ns/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX core: <https://bmedesign.org/core/ns/>
PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
"""


# ------------------------------------------------------------------------------------------------ normalise
def norm(v) -> str:
    s = "" if v is None else str(v).strip()
    t = s.replace(",", "").rstrip("%")
    try:
        d = Decimal(t)
        if d == d.to_integral_value():
            return str(int(d))
        return format(d.normalize(), "f")
    except (InvalidOperation, ValueError):
        return s


def rowset(rows: list[dict], cols: list[str]) -> set[tuple]:
    return {tuple(norm(r.get(c)) for c in cols) for r in rows}


# ------------------------------------------------------------------------------------------------ raw side
class Raw:
    """Method-B cells + editions + links, the only inputs of the expected answers."""

    def __init__(self, out_dir: Path, raw_dir: Path):
        with gzip.open(out_dir / "extraction" / "cells_b.csv.gz", "rt", encoding="utf-8", newline="") as fh:
            self.cells = list(csv.DictReader(fh))
        with gzip.open(out_dir / "extraction" / "cells_a.csv.gz", "rt", encoding="utf-8", newline="") as fh:
            self.cells_a = list(csv.DictReader(fh))
        # committed label corrections (source misprints, each with its evidence) apply to both sides
        corr = HERE / "label_corrections.csv"
        if corr.exists():
            with open(corr, encoding="utf-8", newline="") as fh:
                fix = {
                    (r["edition"], r["page"], r["table"], r["printed_label"]): r["corrected_label"]
                    for r in csv.DictReader(fh)
                }
            for c in self.cells:
                k = (c["edition"], c["page"], c["table"], c["row"])
                if k in fix:
                    c["row"] = fix[k]
        self.pages = {}
        pp = out_dir / "extraction" / "pages.csv"
        if pp.exists():
            with open(pp, encoding="utf-8", newline="") as fh:
                self.pages = {(r["edition"], int(r["page"])): r for r in csv.DictReader(fh)}
        eds = json.loads((raw_dir / "editions.json").read_text())["editions"]
        self.editions = sorted((e for e in eds if e.get("in_scope") and e.get("status") != "refused"),
                               key=lambda e: (e["year"], e["number"]))  # fmt: skip
        # "the latest edition" in the questions = the newest edition in this build ({{latest}} in the .rq files)
        self.latest = self.editions[-1]["key"]
        with open(out_dir / "links.csv", encoding="utf-8", newline="") as fh:
            self.links = list(csv.DictReader(fh))
        self.by = defaultdict(list)
        for c in self.cells:
            self.by[(c["edition"], c["table"])].append(c)

    def detail(self, ed: str, label: str, dagger: str | None = None) -> dict[str, str]:
        return {c["field"]: c["value"] for c in self.by[(ed, "detail")]
                if c["row"] == label and (dagger is None or c["dagger"] == dagger)}  # fmt: skip

    def section(self, ed: str, page: int) -> str:
        return vocab.normalise_section(self.pages.get((ed, page), {}).get("section", ""))


def pct(v: str) -> str:
    return norm(v.replace("<", ""))


# ------------------------------------------------------------------------------------------------ expected
def e01(R: Raw):
    last = {}
    for e in R.editions:
        last[e["year"]] = e["key"]
    return [
        {"key": e["key"], "year": str(e["year"]), "last": "true" if last[e["year"]] == e["key"] else "false"}
        for e in R.editions
    ]


def e02(R: Raw):
    out = []
    for e in R.editions:
        d = R.detail(e["key"], "7122Q")
        out.append(
            {
                "key": e["key"],
                "registered": d["registered_us_implants"],
                "active": d["estimated_active_us_implants"],
            }
        )
    return out


def e03(R: Raw):
    d = R.detail(R.latest, "CD1411-36C")
    out = []
    for f, v in d.items():
        p = f.split(".")
        if p[0] in ("with", "without") and p[-1] == "qty":
            out.append({"therapy": f"{p[0]}_compromised_therapy", "mode": ".".join(p[1:-1]), "qty": v})
    return out


def e04(R: Raw):
    """Count cells printed blank: a field the other rows of the same summary table carry. Computed from
    method A's cells: the one blank in scope (2025-2 p184, LPA1231 OTHER QTY) is on a page where B misreads
    the row (adjudicated use_a after checking the rendered page), so B cannot answer this question."""
    out = []
    tabs = defaultdict(lambda: defaultdict(set))
    for c in R.cells_a:
        if c["table"].startswith(("gen_malf_", "lead_malf_")) and c["field"].endswith(".qty"):
            tabs[(c["edition"], c["page"], c["table"])][c["row"]].add(c["field"])
    for (ed, page, _table), rows in tabs.items():
        union = set().union(*rows.values())
        for row, fs in rows.items():
            for f in union - fs:
                for m in models.expand(row):
                    out.append({"edition": ed, "model": m, "mode": f[: -len(".qty")], "page": page})
    return out


def e05(R: Raw):
    d = R.detail(R.latest, "7122Q")
    pts = defaultdict(dict)
    for f, v in d.items():
        p = f.split(".")
        if p[0] == "surv":
            pts[p[1]][p[2]] = v
    out = []
    for iv, m in pts.items():
        months = int(iv[1:]) * (12 if iv[0] == "y" else 1)
        out.append({"months": str(months), "survival": pct(m["survival_probability"]),
                    "se": pct(m.get("standard_error", "")) if m.get("standard_error") else "", "n": m.get("sample_size", "")})  # fmt: skip
    return out


def e06(R: Raw):
    out = []
    for c in R.by[("2025-2", "detail")]:
        if c["row"].startswith("CD3365-40Q") and c["field"] == "registered_us_implants":
            pop = {"battery": "advisory", "non-battery": "non_advisory"}.get(c["dagger"])
            if pop is None:
                pop = (
                    "advisory"
                    if "(ADVISORY" in c["row"]
                    else "non_advisory"
                    if "NON-ADVISORY" in c["row"]
                    else "all"
                )
            out.append({"population": pop, "registered": c["value"], "page": c["page"]})
    return out


def e07(R: Raw):
    out = []
    for c in R.by[(R.latest, "detail")]:
        if c["field"] == "surv_excl.y10.survival_probability" and Decimal(pct(c["value"])) < 95:
            for m in models.expand(c["row"]):
                out.append({"model": m, "survival": pct(c["value"])})
    return out


def e08(R: Raw):
    harm = {k: v[1] for k, v in vocab.FAILURE_MODES.items()}
    tot = 0
    for c in R.by[(R.latest, "detail")]:
        p = c["field"].split(".")
        if p[0] in ("with", "without") and p[-1] == "qty" and harm.get(".".join(p[1:-1])) == "battery":
            if (
                vocab.section_type(R.section(R.latest, int(c["page"])))
                and vocab.section_type(R.section(R.latest, int(c["page"])))[0] == "crt-d"
            ):
                tot += int(c["value"].replace(",", ""))
    return [{"total": str(tot)}]


def e09(R: Raw):
    """Leads with a chronic-complication total rate >= 5% in the latest edition (detail page first, else the
    chronic summary table), one row per model."""
    best: dict[str, str] = {}
    for c in R.by[(R.latest, "lead_chronic")]:
        if c["field"] == "total.rate":
            best[c["row"]] = c["value"]
    for c in R.by[(R.latest, "detail")]:
        if c["field"] == "chronic.total.rate":
            best[c["row"]] = c["value"]
    out = []
    for row, v in best.items():
        if not v.startswith("<") and Decimal(pct(v)) >= 5:
            for m in models.expand(row):
                out.append({"model": m, "rate": pct(v)})
    return out


def e10(R: Raw):
    by = defaultdict(set)
    n = defaultdict(int)
    for r in R.links:
        by[r["method"]].add(r["model"])
        n[r["method"]] += 1
    return [{"method": k, "models": str(len(v)), "links": str(n[k])} for k, v in by.items()]


def e11(R: Raw):
    by = defaultdict(set)
    for r in R.links:
        for pc in r["product_codes"].split():
            by[pc].add(r["model"])
    return [{"code": k, "models": str(len(v))} for k, v in by.items()]


def e13(R: Raw):
    out = []
    for c in R.by[("2025-2", "detail")]:
        if (
            c["row"].startswith("CD3365-40Q")
            and c["field"] == "registered_us_implants"
            and c["dagger"] == "battery"
        ):
            out.append({"page": c["page"]})
    return out


def _models_by_edition(R: Raw) -> dict[str, set[str]]:
    by = defaultdict(set)
    for c in R.cells:
        try:
            ms = models.expand(c["row"])
        except ValueError:
            continue
        by[c["edition"]].update(ms)
    return by


def e14(R: Raw):
    order = [e["key"] for e in R.editions]
    by = _models_by_edition(R)
    first = {}
    for k in order:
        for m in by[k]:
            first.setdefault(m, k)
    return [{"model": m, "first": k} for m, k in first.items() if k != order[0]]


def e15(R: Raw):
    order = [e["key"] for e in R.editions]
    by = _models_by_edition(R)
    last = {}
    for k in order:
        for m in by[k]:
            last[m] = k
    return [{"model": m, "last": k} for m, k in last.items() if k != order[-1]]


def e16(R: Raw):
    return [{"pacing": c["field"], "years": c["value"]} for c in R.by[(R.latest, "longevity")]
            if c["row"] == "CD3231-40Q" and c["field"] != "family"]  # fmt: skip


def e17(R: Raw):
    d = R.detail(R.latest, "CD2411-36Q")
    out = []
    for f, v in d.items():
        p = f.split(".")
        if p[0] in ("with", "without") and p[-1] == "rate" and v.replace(" ", "").startswith("<"):
            out.append(
                {
                    "therapy": f"{p[0]}_compromised_therapy",
                    "mode": ".".join(p[1:-1]),
                    "printed": v.replace(" ", ""),
                }
            )
    return out


def e18(R: Raw):
    out = []
    for t, therapy in (
        ("gen_malf_ww_with", "with_compromised_therapy"),
        ("gen_malf_ww_without", "without_compromised_therapy"),
    ):
        d = {c["field"]: c["value"] for c in R.by[(R.latest, t)] if c["row"] == "CDHFA500Q"}
        if "worldwide_sales" in d and "total.qty" in d:
            out.append({"therapy": therapy, "sales": d["worldwide_sales"], "total": d["total.qty"]})
    return out


def e19(R: Raw):
    return [{"record": r["record_key"]} for r in R.links if r["model"] == "2088TC"]


EXPECTED: dict[str, tuple[Callable[[Raw], list[dict]], list[str]]] = {
    "q01_editions": (e01, ["key", "year", "last"]),
    "q02_lead_implants_over_time": (e02, ["key", "registered", "active"]),
    "q03_malfunctions_by_mode": (e03, ["therapy", "mode", "qty"]),
    "q04_not_reported_vs_zero": (e04, ["edition", "model", "mode", "page"]),
    "q05_lead_survival_curve": (e05, ["months", "survival", "se", "n"]),
    "q06_advisory_populations": (e06, ["population", "registered"]),
    "q07_low_ten_year_survival": (e07, ["model", "survival"]),
    "q08_crtd_battery_malfunctions": (e08, ["total"]),
    "q09_leads_high_chronic_rate": (e09, ["model", "rate"]),
    "q10_links_by_method": (e10, ["method", "models", "links"]),
    "q11_product_codes": (e11, ["code", "models"]),
    "q13_page_citation": (e13, ["page"]),
    "q14_models_new_since_first_edition": (e14, ["model", "first"]),
    "q15_models_no_longer_reported": (e15, ["model", "last"]),
    "q16_longevity_by_pacing": (e16, ["pacing", "years"]),
    "q17_rates_below_threshold": (e17, ["therapy", "mode", "printed"]),
    "q18_worldwide_sales_and_malfunctions": (e18, ["therapy", "sales", "total"]),
    "q19_lead_gudid_records": (e19, ["record"]),
}
NETWORK = {"q12_maude_malfunction_reports_for_our_codes"}


def load_queries() -> list[tuple[str, str, str]]:
    out = []
    for f in sorted(QDIR.glob("q*.rq")):
        text = f.read_text(encoding="utf-8")
        out.append((f.stem, text.splitlines()[0].lstrip("# ").strip(), text))
    return out


# ------------------------------------------------------------------------------------------------ engines
def rdflib_select(graph) -> Callable[[str], list[dict]]:
    def sel(q: str) -> list[dict]:
        res = graph.query(q)
        cols = [str(v) for v in res.vars]
        return [{c: (None if r[i] is None else str(r[i])) for i, c in enumerate(cols)} for r in res]

    return sel


def tdb_select(loc: Path, tool: str) -> Callable[[str], list[dict]]:
    """Queries a TDB2 database with ``tdb2.tdbquery`` (JSON results)."""

    def sel(q: str) -> list[dict]:
        r = subprocess.run(
            [tool, "--loc", str(loc), "--results=json", q], capture_output=True, text=True, timeout=1800
        )
        if r.returncode != 0:
            raise RuntimeError(r.stderr[-2000:])
        data = json.loads(r.stdout)
        return [{k: v.get("value") for k, v in b.items()} for b in data["results"]["bindings"]]

    return sel


def frink_mdr(codes: list[str], year: int) -> dict[str, str]:
    """Independent path to FRINK MDR statistics: TPLC record -> ex:relatedTPLC (the hub's Q_MDR direction)."""
    from common.sparql import SparqlClient, endpoint

    sc = SparqlClient(endpoint("frink"))
    vals = " ".join(f'"{c}"' for c in codes)
    q = (
        PFX
        + f"""SELECT ?code ?m WHERE {{ VALUES ?code {{ {vals} }}
      ?s a ex:MDRStatistic ; ex:relatedTPLC ?t ; ex:year ?y ; ex:malfunctionReportCount ?m .
      ?t ex:productCode ?code . FILTER(STR(?y) = "{year}") }}"""
    )
    return {r["code"]: r["m"] for r in sc.select(q)}


def run_q12(sel: Callable[[str], list[dict]], text: str) -> dict:
    """Our side: product codes of linked ICD / CRT-D models. FRINK side: MDR malfunction reports in 2024 via
    ex:hasMDRStatistic (query file); expected via ex:relatedTPLC (frink_mdr)."""
    from common.sparql import SparqlClient, endpoint

    codes = sorted(
        {
            r["code"]
            for r in sel(
                PFX
                + """SELECT DISTINCT ?code WHERE {
      ?l rel:linkType "model-productcode" ; rel:linkSubject ?m ; rel:targetLabel ?code .
      ?m rel:deviceType ?t . ?t skos:notation ?tn FILTER(?tn IN ("icd-single", "icd-dual", "crt-d")) }"""
            )
        }
    )
    if not codes:
        return {"status": "fail", "errors": ["no product codes linked to ICD/CRT-D models"]}
    q = text.replace("{{codes}}", " ".join(f'"{c}"' for c in codes))
    got = SparqlClient(endpoint("frink")).select(q)
    want = frink_mdr(codes, 2024)
    g = {r["code"]: norm(r["malfunctions"]) for r in got}
    w = {k: norm(v) for k, v in want.items()}
    errs = [] if g == w and g else [f"FRINK hasMDRStatistic {g} != relatedTPLC {w}"]
    return {"status": "pass" if not errs else "fail", "rows": len(got), "errors": errs, "codes": codes,
            "result": got}  # fmt: skip


def run_all(sel: Callable[[str], list[dict]], R: Raw, network: bool = False) -> list[dict]:
    results = []
    for name, desc, text in load_queries():
        t0 = time.time()
        if name in NETWORK:
            if not network:
                results.append(
                    {"query": name, "description": desc, "status": "skip", "reason": "needs FRINK"}
                )
                continue
            try:
                r = run_q12(sel, text)
            except Exception as e:  # noqa: BLE001
                r = {"status": "fail", "errors": [repr(e)]}
            results.append({"query": name, "description": desc, **r, "seconds": round(time.time() - t0, 2)})
            continue
        fn, cols = EXPECTED[name]
        try:
            rows = sel(text.replace("{{latest}}", R.latest))
            want = rowset(fn(R), cols)
            got = rowset(rows, cols)
            errs = []
            if not want:
                errs.append("expected answer is empty (question no longer meaningful on this data)")
            if got != want:
                errs.append(f"missing {sorted(want - got)[:10]} extra {sorted(got - want)[:10]}")
            results.append({"query": name, "description": desc, "status": "pass" if not errs else "fail",
                            "rows": len(rows), "expected_rows": len(want), "errors": errs,
                            "seconds": round(time.time() - t0, 2)})  # fmt: skip
        except Exception as e:  # noqa: BLE001
            results.append({"query": name, "description": desc, "status": "fail", "errors": [repr(e)]})
    missing = set(EXPECTED) - {n for n, _d, _t in load_queries()}
    for name in sorted(missing):
        results.append({"query": name, "description": "", "status": "fail", "errors": ["query file missing"]})
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--raw-dir", type=Path, required=True)
    ap.add_argument("--endpoint", help="SPARQL endpoint of the loaded graph (else rdflib over out-dir/*.nt)")
    ap.add_argument("--network", action="store_true")
    a = ap.parse_args()
    R = Raw(a.out_dir, a.raw_dir)
    if a.endpoint:
        from common.sparql import SparqlClient

        sel = SparqlClient(a.endpoint).select
    else:
        from rdflib import Graph

        g = Graph()
        for f in sorted(a.out_dir.glob("*.nt")):
            g.parse(f, format="nt")
        sel = rdflib_select(g)
    res = run_all(sel, R, a.network)
    for r in res:
        print(f"{r['status']:5} {r['query']}: {r.get('errors') or ''}")
    return 0 if all(r["status"] in ("pass", "skip") for r in res) else 1


if __name__ == "__main__":
    sys.exit(main())
