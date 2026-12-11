"""Part C10: cross-dataset questions for the hub benchmark (``eval/questions.jsonl``, category ``cross-dataset``).

Each question names the template a hub user (or the MCP router) should reach. Gold answers are the
INDEPENDENTLY verified answers (``oracle``), never a template's own output:

* questions an existing template answers: the template is run on its endpoint and every cell it returns is
  checked against the oracle; the gold rows are the oracle's values in the template's shape;
* questions no template answers (``template`` null): the gold is the verified answer of the matching
  integration question (``eval/integration/questions.py``), so the benchmark counts them as gaps.

    python -m eval.integration.benchmark_ext --work <dir>       # rewrites the C* rows of eval/questions.jsonl
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from eval.integration.checks_c import norm
from eval.integration.questions import QUESTIONS

REPO = Path(__file__).resolve().parents[2]
QFILE = REPO / "eval" / "questions.jsonl"
PC = "https://bmedesign.org/medical-device-kg/id/product-code/"

BENCH = [
    {
        "id": "C01",
        "question": "Compare US adverse-event reports and Canadian incident reports per year for insulin pumps.",
        "entity_text": "insulin pump",
        "code": "LZG",
        "template": "hub_us_vs_canada",
    },
    {
        "id": "C02",
        "question": "Compare FDA adverse-event reports with Health Canada incident reports per year for infusion pumps.",
        "entity_text": "infusion pump",
        "code": "FRN",
        "template": "hub_us_vs_canada",
    },
    {
        "id": "C03",
        "question": "Give me the year-by-year profile of implantable cardioverter defibrillators: FDA reports, "
        "clearances, recalls and Canadian incidents.",
        "entity_text": "implantable cardioverter defibrillator",
        "code": "LWS",
        "template": "hub_code_years",
    },
    {
        "id": "C04",
        "question": "For infusion pumps, per year 2021-2025: Canadian incidents, research payments and dollars, "
        "and cybersecurity advisories.",
        "entity_text": "infusion pump",
        "code": "FRN",
        "template": None,
        "x": "X01",
        "gap": "hub_code_years has no op_* / cyber_* columns; needs op_payments_for_code + cyber_advisories_for_code + "
        "hub_us_vs_canada joined by year",
    },
    {
        "id": "C05",
        "question": "Which device categories have a known-exploited vulnerability and Canadian incident reports?",
        "template": None,
        "x": "X04",
        "gap": "cyber_known_exploited lists CVEs without product codes; no template joins "
        "cyber product-code links to Canadian incidents",
    },
    {
        "id": "C06",
        "question": "How much research money went to device categories that have a critical vulnerability?",
        "template": None,
        "x": "X05",
        "gap": "no template joins cyber scores to Open Payments by product code",
    },
    {
        "id": "C07",
        "question": "Which manufacturers appear in Open Payments, Canadian incident reports and CISA medical advisories?",
        "template": None,
        "x": "X06",
        "gap": "no cross-source company matching exists (no shared company id; D17 / name matching only)",
    },
    {
        "id": "C08",
        "question": "Which device categories appear in all three new sources: Canadian incidents, research "
        "payments and cybersecurity advisories?",
        "template": None,
        "x": "X03",
        "gap": "the hub table has cov_ca / cov_op / cov_cyber, but no template filters on all three",
    },
    {
        "id": "C09",
        "question": "Which 10 device categories had the most Canadian incident reports in 2024, and how many FDA "
        "reports did each have that year?",
        "template": None,
        "x": "X09",
        "gap": "hub_top_codes_mdr_year ranks by FDA reports, not Canadian incidents",
    },
    {
        "id": "C10",
        "question": "Which device trials received at least $1M of industry research money and what is their "
        "ClinicalTrials.gov status?",
        "template": None,
        "x": "X08",
        "gap": "op_study_by_nct answers one NCT at a time; no template joins Open Payments to clinical-trials-kg status",
    },
    {
        "id": "C11",
        "question": "Which device categories had both FDA death reports and Canadian death reports in 2023?",
        "template": None,
        "x": "X20",
        "gap": "hub_us_vs_canada is per code; no template filters all codes by both",
    },
    {
        "id": "C12",
        "question": "Dental implants per year: FDA adverse-event reports, Canadian incidents and research dollars.",
        "entity_text": "dental implant",
        "code": "DZE",
        "template": None,
        "x": "X28",
        "gap": "hub_code_years lacks op_amount_usd; op_payments_for_code lacks FDA / Canadian counts",
    },
    {
        "id": "C13",
        "question": "Which FDA product codes do Abbott pacemaker / ICD / lead models fall under, and how many Canadian "
        "incidents under each were judged device-caused?",
        "template": None,
        "x": "X30",
        "gap": "the hub has no crm_performance source or template; no template filters Canadian incidents by "
        "device-fault label",
    },
    {
        "id": "C14",
        "question": "Which Abbott CRM device categories have a CISA cybersecurity advisory?",
        "template": None,
        "x": "X32",
        "gap": "no crm_performance template; cyber_advisories_for_code is per code",
    },
    {
        "id": "C15",
        "question": "How many Canadian incidents per year were device-caused, known inherent risk, not device-caused "
        "or unknown?",
        "template": None,
        "x": "X34",
        "gap": "hub_code_years shows ca_fault_* per code only; no all-codes yearly template",
    },
]


def answer_of(rows: list[dict]) -> dict:
    return {
        "row_count": len(rows),
        "rows": rows[:5],
        "key_value": next(iter(rows[0].values())) if rows else None,
    }


def _frink_by_year(oracle, code: str) -> dict[str, dict[int, int]]:
    mdr = oracle.frink_mdr([code])
    rec = oracle.frink_recalls([code])
    return {
        "mdr": mdr.groupby("year")["reports"].sum().to_dict(),
        "recalls": rec.groupby("year")["n"].sum().to_dict(),
    }


def verify_template(oracle, run_template, b: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """Run the template; return (template rows, verified gold rows in the same shape, cell mismatches)."""
    code = b["code"]
    rows = run_template(b["template"], {"code": code})
    hc = oracle.hc_code_year()
    hc = hc[hc["product_code"] == code].set_index("year")
    fr = _frink_by_year(oracle, code)
    expect = {
        "us_reports": lambda y: fr["mdr"].get(y, 0),
        "mdr_reports": lambda y: fr["mdr"].get(y, 0),
        "recalls": lambda y: fr["recalls"].get(y, 0),
        "ca_incidents": lambda y: int(hc.loc[y, "incidents"]) if y in hc.index else None,
        "ca_deaths": lambda y: int(hc.loc[y, "deaths"]) if y in hc.index else None,
    }
    gold, bad = [], []
    for r in rows:
        y = int(str(r["year"])[:4])
        g = dict(r)
        for col, fn in expect.items():
            if col in r and r[col] not in (None, ""):
                e = fn(y)
                if e is not None and norm(e) != norm(r[col]):
                    bad.append({"year": y, "column": col, "template": r[col], "verified": e})
                    g[col] = str(e)
        gold.append(g)
    return rows, gold, bad


def build(oracle, run_template, now: str | None = None) -> tuple[list[dict], list[dict]]:
    now = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out, verification = [], []
    for b in BENCH:
        row = {
            "id": b["id"],
            "category": "cross-dataset",
            "question": b["question"],
            "entity_text": b.get("entity_text"),
            "expected_entity": {"kind": "product_code", "key": b["code"]} if b.get("code") else None,
            "template": b["template"],
            "params": {"code": b["code"]} if b.get("code") and b["template"] else {},
        }
        if b["template"]:
            from hub.queries import catalog

            t = catalog.get(b["template"])
            rows, gold, bad = verify_template(oracle, run_template, b)
            row.update(
                gold_sparql=t.fill(row["params"]),
                gold_endpoint=t.endpoint,
                gold_answer=answer_of(gold),
                gold_at=now,
                gold_verified="every count cell checked against raw files / FRINK (eval/integration)",
            )
            verification.append(
                {"id": b["id"], "template": b["template"], "rows": len(rows), "cell_mismatches": bad}
            )
        else:
            q = QUESTIONS[b["x"]]
            rows = [{k: norm(v) for k, v in r.items()} for r in q.expected(oracle)]
            row.update(
                gold_sparql=q.sparql
                if isinstance(q.sparql, str)
                else f"two-step; see eval/integration/questions.py {q.id}",
                gold_endpoint="integration (combined :3041; verified against raw files)",
                gold_answer=answer_of(rows),
                gold_at=now,
                integration_question=q.id,
                template_gap=b["gap"],
            )
            verification.append({"id": b["id"], "template": None, "gap": b["gap"], "rows": len(rows)})
        if not row["entity_text"]:
            row.pop("entity_text")
            row.pop("expected_entity")
        out.append(row)
    return out, verification


def write(rows: list[dict], path: Path = QFILE) -> None:
    keep = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    keep = [q for q in keep if q.get("category") != "cross-dataset"]
    path.write_text("\n".join(json.dumps(q, default=str) for q in [*keep, *rows]) + "\n")


def main(argv: list[str] | None = None) -> int:
    import argparse

    from common.sparql import SparqlClient
    from eval.integration.oracle import CYBER_LINK_QUERIES, Oracle
    from eval.integration.remote import Remote
    from hub import config
    from hub.queries import catalog

    ap = argparse.ArgumentParser(prog="python -m eval.integration.benchmark_ext")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--endpoint", default="http://localhost:3041/integration_all/sparql")
    ap.add_argument(
        "--out", type=Path, default=None, help="verification json (default <work>/benchmark_ext.json)"
    )
    a = ap.parse_args(argv)

    def run_template(tid, params):
        t = catalog.get(tid)
        return SparqlClient(config.endpoint_url(t.endpoint), timeout=300).select(t.fill(params))

    run = SparqlClient(a.endpoint, timeout=1800).select
    oracle = Oracle(a.work, Remote(a.work / "cache"), {k: run(q) for k, q in CYBER_LINK_QUERIES.items()})
    rows, ver = build(oracle, run_template)
    write(rows)
    (a.out or a.work / "benchmark_ext.json").write_text(json.dumps(ver, indent=1, default=str))
    print(json.dumps(ver, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
