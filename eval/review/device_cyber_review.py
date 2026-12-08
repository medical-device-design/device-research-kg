"""Human review of device_cyber name-based links (ladder step 5).

  device_cyber.csv       EVERY product -> FDA product-code candidate (one row each). Reviewers fill
                         `verdict` = correct | wrong | unsure (+ reviewer initials, notes). The matcher's
                         method and confidence are NOT in this sheet (blind review).
  device_cyber_key.csv   the blind key: item_id -> method, confidence, evidence (do not open while reviewing)

Commands
  merge  --candidates <run>/review_candidates.csv --key <run>/review_key.csv
         add new candidates to the sheets, keep existing verdicts, drop candidates the matcher no longer makes
  score  precision of the reviewed candidates with Wilson 95% CI: overall, per method, per confidence band,
         and what share of each band a threshold would keep (writes device_cyber_score.json)

A filled sheet feeds back into the graph: transform.py sets cyber:reviewStatus accepted/rejected/unsure
for reviewed item_ids, and category_year.csv drops rejected links.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHEET = HERE / "device_cyber.csv"
KEY = HERE / "device_cyber_key.csv"
SCORE = HERE / "device_cyber_score.json"
FIELDS = ["item_id", "vendor", "product", "advisories", "candidate_product_code", "product_code_label",
          "matched_gudid_brands", "verdict", "reviewer", "notes"]  # fmt: skip
VERDICTS = {"correct", "wrong", "unsure", ""}
BANDS = [(0.0, 0.25), (0.25, 0.5), (0.5, 0.75), (0.75, 1.01)]


def wilson(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(max(0.0, c - h), 4), round(min(1.0, c + h), 4))


def read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def write(path: Path, rows: list[dict], fields: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def merge(candidates: Path, key: Path) -> dict:
    old = {r["item_id"]: r for r in read(SHEET)}
    new = read(candidates)
    kept = 0
    rows = []
    for r in new:
        prev = old.get(r["item_id"])
        if prev:
            for f in ("verdict", "reviewer", "notes"):
                r[f] = prev.get(f, "")
            kept += bool(prev.get("verdict"))
        rows.append(r)
    rows.sort(key=lambda r: (r["vendor"].lower(), r["product"].lower(), r["candidate_product_code"]))
    write(SHEET, rows, FIELDS)
    write(KEY, sorted(read(key), key=lambda r: r["item_id"]), ["item_id", "method", "confidence", "evidence"])
    dropped = [i for i in old if i not in {r["item_id"] for r in rows}]
    return {"rows": len(rows), "verdicts_kept": kept, "dropped": len(dropped)}


def summarize(pairs: list[tuple[str, float, str]]) -> dict:
    """pairs: (method, confidence, verdict) for decided rows (correct/wrong)."""

    def block(xs):
        k = sum(1 for _, _, v in xs if v == "correct")
        lo, hi = wilson(k, len(xs))
        return {"n": len(xs), "correct": k, "precision": round(k / len(xs), 4) if xs else None,
                "wilson95": [lo, hi]}  # fmt: skip

    by_method = defaultdict(list)
    by_band = defaultdict(list)
    for m, c, v in pairs:
        by_method[m].append((m, c, v))
        for lo, hi in BANDS:
            if lo <= c < hi:
                by_band[f"{lo:.2f}-{min(hi, 1):.2f}"].append((m, c, v))
    thresholds = {}
    for t in (0.25, 0.5, 0.75):
        xs = [p for p in pairs if p[1] >= t]
        thresholds[f">={t}"] = {**block(xs), "recall_of_correct": round(
            sum(1 for p in xs if p[2] == "correct") / max(1, sum(1 for p in pairs if p[2] == "correct")), 4)}  # fmt: skip
    return {
        "overall": block(pairs),
        "by_method": {m: block(x) for m, x in sorted(by_method.items())},
        "by_confidence_band": {b: block(x) for b, x in sorted(by_band.items())},
        "if_threshold": thresholds,
    }


def score() -> dict:
    sheet = read(SHEET)
    key = {r["item_id"]: r for r in read(KEY)}
    bad = [r["item_id"] for r in sheet if (r.get("verdict") or "").strip().lower() not in VERDICTS]
    decided = [
        (key[r["item_id"]]["method"], float(key[r["item_id"]]["confidence"]), r["verdict"].strip().lower())
        for r in sheet
        if (r.get("verdict") or "").strip().lower() in ("correct", "wrong") and r["item_id"] in key
    ]
    out = {
        "candidates": len(sheet),
        "reviewed": sum(1 for r in sheet if (r.get("verdict") or "").strip()),
        "unsure": sum(1 for r in sheet if (r.get("verdict") or "").strip().lower() == "unsure"),
        "invalid_verdicts": bad,
        **summarize(decided),
    }
    SCORE.write_text(json.dumps(out, indent=1))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("merge")
    m.add_argument("--candidates", type=Path, required=True)
    m.add_argument("--key", type=Path, required=True)
    sub.add_parser("score")
    a = ap.parse_args()
    res = merge(a.candidates, a.key) if a.cmd == "merge" else score()
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
