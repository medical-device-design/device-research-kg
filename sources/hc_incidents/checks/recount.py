"""Independent recount of ``category_year.csv`` from the raw extract plus the accepted links.

Re-derives, with the standard-library reader in ``checks.rawread`` (no pandas, nothing from
transform.py), for every (FDA product code, receipt year): incidents (distinct), deaths, injuries,
potential death/injury and recall-linked incidents, and requires an **exact** match with the CSV.

Also checks the table's shape rules (DECISIONS D18):

* zero versus absent: a code is present iff at least one incident has a device whose preferred-name code
  has an accepted link to it; every present code has every year from 1998 to the last receipt year
  (0 = observed none) and no other year; codes without an accepted link are absent;
* no linked incident falls outside the year grid (it would silently vanish);
* ``partial_year`` is true exactly for the last receipt year, and that year really is incomplete;
* ``regime_break`` is true exactly for years that contain months from May 2025 on (EDA §3).

    python -m sources.hc_incidents.checks.recount --extract <raw>/extract --out-dir <out>
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sources.hc_incidents.checks import rawread  # noqa: E402

FIRST_YEAR = 1998  # D18: coverage starts with the first receipts in the extract
REGIME_BREAK_MONTH = "2025-05"  # EDA §3: monthly receipts fall about threefold from May 2025
COUNTED = ("incidents", "deaths", "injuries", "potential_death_injury", "recall_linked")


def accepted_links(links_csv: Path) -> dict[str, str]:
    """pref code -> FDA code for accepted links (pref_code_links.csv written by transform)."""
    with open(links_csv, encoding="utf-8", newline="") as fh:
        return {r["pref_code"]: r["fda_code"] for r in csv.DictReader(fh) if r["linked"] == "True"}


def expected_counts(extract_dir: Path, accepted: dict[str, str]) -> dict:
    inc: dict[str, tuple] = {}
    years: Counter = Counter()
    max_date = ""
    for r in rawread.rows(extract_dir, "INCIDENT"):
        y = int(r["RECEIPT_DT"][:4])
        inc[r["INCIDENT_ID"]] = (y, r["HAZARD_SEVERITY_CODE_E"], "recall" in r["INCIDENT_TYPE_E"])
        years[y] += 1
        max_date = max(max_date, r["RECEIPT_DT"])
    pairs: set[tuple[str, str]] = set()
    for r in rawread.rows(extract_dir, "INCIDENT_DEVICE"):
        code = accepted.get(r["PREF_NAME_CODE"])
        if code:
            pairs.add((r["INCIDENT_ID"], code))
    cells: dict[tuple[str, int], Counter] = defaultdict(Counter)
    for iid, code in pairs:
        y, sev, recall = inc[iid]
        c = cells[(code, y)]
        c["incidents"] += 1
        c["deaths"] += sev == "DEATH"
        c["injuries"] += sev == "INJURY"
        c["potential_death_injury"] += sev == "POTENTIAL FOR DEATH/INJURY"
        c["recall_linked"] += recall
    return {
        "cells": cells,
        "pairs": len(pairs),
        "last_year": max(years),
        "first_raw_year": min(years),
        "max_receipt_date": max_date,
    }


def recount(extract_dir: Path, links_csv: Path, cy_csv: Path) -> dict:
    exp = expected_counts(Path(extract_dir), accepted_links(Path(links_csv)))
    last = exp["last_year"]
    with open(cy_csv, encoding="utf-8", newline="") as fh:
        table = list(csv.DictReader(fh))
    got: dict[tuple[str, int], dict] = {}
    dup = 0
    for r in table:
        k = (r["product_code"], int(r["year"]))
        dup += k in got
        got[k] = r
    codes_exp = sorted({c for (c, _), v in exp["cells"].items() if v["incidents"]})
    codes_got = sorted({c for c, _ in got})
    years = list(range(FIRST_YEAR, last + 1))
    grid = {(c, y) for c in codes_exp for y in years}
    count_bad = []
    for k in sorted(grid | set(got)):
        want = exp["cells"].get(k, Counter())
        have = got.get(k)
        if have is None:
            continue
        for col in COUNTED:
            if int(have[col]) != int(want[col]):
                count_bad.append({"cell": k, "column": col, "csv": int(have[col]), "raw": int(want[col])})
    flag_bad = []
    for (c, y), r in got.items():
        partial = r["partial_year"] == "True"
        regime = r["regime_break"] == "True"
        if partial != (y == last):
            flag_bad.append({"cell": (c, y), "flag": "partial_year", "csv": partial})
        if regime != (f"{y}-12" >= REGIME_BREAK_MONTH):
            flag_bad.append({"cell": (c, y), "flag": "regime_break", "csv": regime})
    outside = sum(v["incidents"] for (c, y), v in exp["cells"].items() if y < FIRST_YEAR or y > last)
    checks = {
        "counts_exact": not count_bad,
        "codes_present_iff_linked_incidents": codes_exp == codes_got,
        "every_year_present_once_for_present_codes": set(got) == grid and dup == 0,
        "no_linked_incident_outside_year_grid": outside == 0 and exp["first_raw_year"] >= FIRST_YEAR,
        "flags_match_rules": not flag_bad,
        "last_year_really_partial": exp["max_receipt_date"] < f"{last}-12-31",
    }
    return {
        "ok": all(checks.values()),
        "checks": checks,
        "rows": len(table),
        "codes": len(codes_got),
        "years": [years[0], years[-1]] if years else [],
        "incident_code_pairs": exp["pairs"],
        "csv_incidents_total": sum(int(r["incidents"]) for r in table),
        "count_mismatches": len(count_bad),
        "count_mismatch_examples": count_bad[:10],
        "flag_mismatches": flag_bad[:10],
        "codes_missing": sorted(set(codes_exp) - set(codes_got))[:20],
        "codes_unexpected": sorted(set(codes_got) - set(codes_exp))[:20],
        "missing_cells": len(grid - set(got)),
        "extra_cells": len(set(got) - grid),
        "duplicate_cells": dup,
        "linked_incidents_outside_grid": outside,
        "max_receipt_date": exp["max_receipt_date"],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--extract", required=True, type=Path)
    ap.add_argument(
        "--out-dir", required=True, type=Path, help="holds category_year.csv, pref_code_links.csv"
    )
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    res = recount(a.extract, a.out_dir / "pref_code_links.csv", a.out_dir / "category_year.csv")
    text = json.dumps(res, indent=1, default=str)
    if a.out:
        a.out.write_text(text)
    print(text)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
