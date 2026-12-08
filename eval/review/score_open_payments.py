"""Score the filled open_payments spot-check sheet: precision per claim type with Wilson 95% CI.

Y = correct, N = wrong, U / blank = not judged (excluded), n/a = claim not made for this item.
Usage: python eval/review/score_open_payments.py [eval/review/open_payments.csv]
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from common.validate import precision_summary  # noqa: E402

CLAIMS = {
    "payment_ok": "payment fields match the CMS record",
    "device_ok": "device DI and GUDID product code are right",
    "trial_ok": "NCT link points to the named study",
}


def score(path: Path) -> dict:
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    out = {}
    for col, desc in CLAIMS.items():
        vals = [r[col].strip().upper() for r in rows if r.get(col, "").strip().upper() in ("Y", "N")]
        res = precision_summary(sum(v == "Y" for v in vals), len(vals))
        res["description"] = desc
        res["not_judged"] = sum(1 for r in rows if r.get(col, "").strip().upper() in ("", "U"))
        res["wrong_items"] = [r["item"] for r in rows if r.get(col, "").strip().upper() == "N"]
        out[col] = res
    return out


if __name__ == "__main__":
    p = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "eval" / "review" / "open_payments.csv"
    print(json.dumps(score(p), indent=1))
