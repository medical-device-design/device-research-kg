"""Expected first-row values for the gating competency queries, computed straight from a run's own raw
CMS CSVs with the stdlib csv module (no records.py / transform.py, no graph).

validate.py calls compute(<run raw dir>) on every run, so the gate follows each CMS refresh: nothing here
is a fixed number. queries/expected.json only holds min_rows floors. By hand, for one raw run:

    python sources/open_payments/queries/expected_from_raw.py --raw-dir <DRKG_ROOT>/open_payments/raw/<run>
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

DEVICE = {"device", "medical supply"}
NCT = "NCT03735667"  # the study q14 looks up
TYPES = [f"Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_{i}" for i in range(1, 6)]


def compute(raw_dir: Path) -> dict:
    """{query: {column: expected first-row value}} for q01, q06, q07, q14 and q16."""
    csv.field_size_limit(sys.maxsize)
    info = json.loads((raw_dir / "fetch_info.json").read_text())
    by_year: dict[str, list] = defaultdict(lambda: [0, Decimal(0)])
    by_mfr: dict[str, Decimal] = defaultdict(Decimal)
    by_ccn: dict[str, Decimal] = defaultdict(Decimal)
    devices: Counter = Counter()
    nct = [0, Decimal(0)]
    profile_name: dict[str, str] = {}
    for e in info:
        path = raw_dir / e["file"]
        if e["key"] == "reporting-entity-profile":
            with open(path, encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    profile_name[r["AMGPO_Making_Payment_ID"].strip()] = " ".join(
                        r["AMGPO_Making_Payment_Name"].split()
                    )
        if not e["key"].startswith("research-"):
            continue
        with open(path, encoding="utf-8", newline="") as fh:
            rd = csv.reader(fh)
            h = next(rd)
            ix = {c: h.index(c) for c in h}
            t_ix = [ix[c] for c in TYPES]
            usd_i, year_i = ix["Total_Amount_of_Payment_USDollars"], ix["Program_Year"]
            mfr_i = ix["Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID"]
            ccn_i, nct_i = ix["Teaching_Hospital_CCN"], ix["ClinicalTrials_Gov_Identifier"]
            for r in rd:
                n = sum(r[i].strip().lower() in DEVICE for i in t_ix)
                if not n:
                    continue
                usd = Decimal(r[usd_i].strip())
                y = r[year_i].strip()
                by_year[y][0] += 1
                by_year[y][1] += usd
                by_mfr[r[mfr_i].strip()] += usd
                if r[ccn_i].strip():
                    by_ccn[r[ccn_i].strip()] += usd
                devices[n] += 1
                if re.sub(r"\s+", "", r[nct_i]).upper() == NCT:
                    nct[0] += 1
                    nct[1] += usd
    y0 = min(by_year)
    top_mfr = max(by_mfr, key=lambda k: by_mfr[k])
    out = {
        "q01_payments_by_year": {
            "year": y0,
            "payments": str(by_year[y0][0]),
            "total_usd": str(by_year[y0][1]),
        },
        "q06_top_manufacturers": {
            "name": profile_name.get(top_mfr, top_mfr),
            "total_usd": str(by_mfr[top_mfr]),
        },
        "q14_study_by_nct": {"payments": str(nct[0])} | ({"total_usd": str(nct[1])} if nct[0] else {}),
        "q16_multi_device_payments": {"devices": str(min(devices)), "payments": str(devices[min(devices)])},
    }
    if by_ccn:
        out["q07_top_teaching_hospitals"] = {"total_usd": str(max(by_ccn.values()))}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", type=Path, required=True)
    a = ap.parse_args()
    print(json.dumps({"_raw_dir": a.raw_dir.name, **compute(a.raw_dir)}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
