"""Competency queries (ladder step 6): load queries/*.rq + queries/expected.json, run them through any
``select(query) -> list[dict]`` function (rdflib graph offline, or :3040 / SparqlClient on the VM), check
the expectations and time each query.

expected.json: {"q03_...": {"min_rows": 1, "max_rows": 100, "equals_raw": {"rows": "<metric>"},
                 "contains": [{"col": "value", ...}], "first": {"col": "value"}, "endpoint_only": true}}
``equals_raw`` names a metric computed from the raw files by validate.py, so expectations survive data
updates; ``contains`` / ``first`` pin facts that should stay true (e.g. CWE-287 is the top weakness).

CLI (on the VM, after load):  python sources/device_cyber/cq.py --endpoint http://localhost:3040/device_cyber/sparql
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
QDIR = HERE / "queries"


def load_queries() -> list[tuple[str, str, str]]:
    """[(name, description, text)] sorted by name."""
    out = []
    for f in sorted(QDIR.glob("q*.rq")):
        text = f.read_text()
        desc = text.splitlines()[0].lstrip("# ").strip()
        out.append((f.stem, desc, text))
    return out


def load_expected() -> dict:
    p = Path(os.environ.get("DC_QUERIES_EXPECTED", QDIR / "expected.json"))
    return json.loads(p.read_text()) if p.exists() else {}


def _norm(v) -> str:
    s = str(v)
    try:
        f = float(s)
        if f == int(f) and "." in s:
            return str(int(f))
    except ValueError:
        pass
    return s


def check(rows: list[dict], exp: dict, raw_metrics: dict) -> list[str]:
    errs = []
    n = len(rows)
    if "min_rows" in exp and n < exp["min_rows"]:
        errs.append(f"{n} rows < min_rows {exp['min_rows']}")
    if "max_rows" in exp and n > exp["max_rows"]:
        errs.append(f"{n} rows > max_rows {exp['max_rows']}")
    for what, metric in (exp.get("equals_raw") or {}).items():
        want = raw_metrics.get(metric)
        got = n if what == "rows" else sum(int(float(r.get(what, 0) or 0)) for r in rows)
        if want is None or int(want) != got:
            errs.append(f"{what}={got} but raw {metric}={want}")
    for need in exp.get("contains", []):
        if not any(all(_norm(r.get(k)) == _norm(v) for k, v in need.items()) for r in rows):
            errs.append(f"missing row {need}")
    if exp.get("first") and (
        not rows or any(_norm(rows[0].get(k)) != _norm(v) for k, v in exp["first"].items())
    ):
        errs.append(f"first row {rows[0] if rows else None} != {exp['first']}")
    return errs


def run_all(select, raw_metrics: dict, include_endpoint_only: bool = False) -> list[dict]:
    expected = load_expected()
    results = []
    for name, desc, text in load_queries():
        exp = expected.get(name, {})
        if exp.get("endpoint_only") and not include_endpoint_only:
            results.append({"query": name, "description": desc, "status": "skip", "reason": "endpoint only"})
            continue
        t0 = time.monotonic()
        try:
            rows = select(text)
            errs = check(rows, exp, raw_metrics) if exp else ["no expectation in expected.json"]
        except Exception as e:  # noqa: BLE001
            rows, errs = [], [f"error: {e!r}"[:500]]
        results.append(
            {
                "query": name,
                "description": desc,
                "status": "pass" if not errs else "fail",
                "rows": len(rows),
                "seconds": round(time.monotonic() - t0, 3),
                "errors": errs,
                "sample": rows[:3],
            }
        )
    return results


def rdflib_select(graph):
    def select(q: str) -> list[dict]:
        res = graph.query(q)
        return [{str(k): (str(v) if v is not None else None) for k, v in r.asdict().items()} for r in res]

    return select


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", required=True)
    ap.add_argument("--raw-metrics", type=Path, help="raw_metrics.json written by validate.py")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    sys.path.insert(0, str(HERE.parents[1]))
    from common.sparql import SparqlClient

    sc = SparqlClient(a.endpoint, timeout=300)
    metrics = json.loads(a.raw_metrics.read_text()) if a.raw_metrics else {}
    res = run_all(sc.select, metrics, include_endpoint_only=True)
    out = {"endpoint": a.endpoint, "results": res, "passed": sum(r["status"] == "pass" for r in res)}
    text = json.dumps(out, indent=1, default=str)
    if a.out:
        a.out.write_text(text)
    for r in res:
        print(
            f"{r['status']:4} {r['query']:42} rows={r.get('rows', '-'):>4} {r.get('seconds', '-')}s {r.get('errors', '')}"
        )
    return 0 if all(r["status"] != "fail" for r in res) else 1


if __name__ == "__main__":
    sys.exit(main())
