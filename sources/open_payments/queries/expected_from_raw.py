"""Expected first-row values for the gating competency queries, computed straight from the raw CMS CSVs
with the stdlib csv module (no records.py / transform.py, no graph). Writes expected_from_raw.json;
expected.json's first_row_equals must equal it (tests/open_payments/test_op_hardening.py checks that).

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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path(__file__).with_name("expected_from_raw.json"))
    a = ap.parse_args()
    csv.field_size_limit(sys.maxsize)
    info = json.loads((a.raw_dir / "fetch_info.json").read_text())
    by_year: dict[str, list] = defaultdict(lambda: [0, Decimal(0)])
    by_mfr: dict[str, Decimal] = defaultdict(Decimal)
    by_ccn: dict[str, Decimal] = defaultdict(Decimal)
    devices: Counter = Counter()
    nct = [0, Decimal(0)]
    profile_name: dict[str, str] = {}
    for e in info:
        path = a.raw_dir / e["file"]
        if e["key"] == "reporting-entity-profile":
            for r in csv.DictReader(open(path, encoding="utf-8-sig", newline="")):
                profile_name[r["AMGPO_Making_Payment_ID"].strip()] = " ".join(
                    r["AMGPO_Making_Payment_Name"].split()
                )
        if not e["key"].startswith("research-"):
            continue
        with open(path, encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                n = sum(
                    (r.get(f"Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_{i}") or "")
                    .strip()
                    .lower()
                    in DEVICE
                    for i in range(1, 6)
                )
                if not n:
                    continue
                usd = Decimal(r["Total_Amount_of_Payment_USDollars"].strip())
                y = r["Program_Year"].strip()
                by_year[y][0] += 1
                by_year[y][1] += usd
                by_mfr[r["Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID"].strip()] += usd
                if r["Teaching_Hospital_CCN"].strip():
                    by_ccn[r["Teaching_Hospital_CCN"].strip()] += usd
                devices[n] += 1
                if re.sub(r"\s+", "", r["ClinicalTrials_Gov_Identifier"]).upper() == NCT:
                    nct[0] += 1
                    nct[1] += usd
    y0 = min(by_year)
    top_mfr = max(by_mfr, key=lambda k: by_mfr[k])
    top_ccn = max(by_ccn, key=lambda k: by_ccn[k])
    out = {
        "_comment": "Computed by expected_from_raw.py from the raw CMS CSVs (stdlib csv), not from the graph.",
        "_raw_dir": a.raw_dir.name,
        "q01_payments_by_year": {
            "year": y0,
            "payments": str(by_year[y0][0]),
            "total_usd": str(by_year[y0][1]),
        },
        "q06_top_manufacturers": {
            "name": profile_name.get(top_mfr, top_mfr),
            "total_usd": str(by_mfr[top_mfr]),
        },
        "q07_top_teaching_hospitals": {"total_usd": str(by_ccn[top_ccn])},
        "q14_study_by_nct": {"payments": str(nct[0]), "total_usd": str(nct[1])},
        "q16_multi_device_payments": {"devices": str(min(devices)), "payments": str(devices[min(devices)])},
    }
    a.out.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
