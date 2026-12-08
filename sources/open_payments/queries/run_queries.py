"""Run every competency query against the loaded :3040 dataset and time it (ladder step 6).

Writes <out>.json (rows, seconds, first rows, pass/fail vs expected.json) and prints a Markdown table.
Usage (VM): python sources/open_payments/queries/run_queries.py --out <run-dir>/competency_3040
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from common.sparql import SparqlClient  # noqa: E402


def same(got: object, want: object) -> bool:
    try:
        return Decimal(str(got)) == Decimal(str(want))
    except Exception:  # noqa: BLE001
        return str(got) == str(want)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default="http://localhost:3040/open_payments/sparql")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    expected = json.loads((HERE / "expected.json").read_text())
    client = SparqlClient(a.endpoint, timeout=600, min_interval=0)
    results = []
    for rq in sorted(HERE.glob("*.rq")):
        exp = expected.get(rq.stem, {})
        title = rq.read_text().splitlines()[0].lstrip("# ").strip()
        try:
            rows = client.select(rq.read_text())
            secs, err = round(client.last_seconds, 2), None
        except Exception as e:  # noqa: BLE001
            rows, secs, err = [], None, str(e)[:300]
        ok = err is None and len(rows) >= exp.get("min_rows", 1)
        for col, want in (exp.get("first_row_equals") or {}).items():
            if not rows or not same(rows[0].get(col), want):
                ok = False
        results.append(
            {
                "query": rq.stem,
                "title": title,
                "rows": len(rows),
                "seconds": secs,
                "ok": ok,
                "error": err,
                "first_rows": rows[:3],
            }
        )
    Path(a.out + ".json").write_text(json.dumps(results, indent=1))
    lines = ["| Query | Question | Rows | Seconds | Expected |", "|---|---|---:|---:|---|"]
    for r in results:
        lines.append(
            f"| {r['query']} | {r['title']} | {r['rows']} | {r['seconds']} | {'pass' if r['ok'] else 'FAIL'} |"
        )
    Path(a.out + ".md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
