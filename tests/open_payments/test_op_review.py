"""Spot-check scorer: Y/N counted, U/blank/n-a excluded, Wilson CI present."""

import csv
import importlib.util

from op_fixtures import ROOT


def test_score_sheet(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "op_score", ROOT / "eval" / "review" / "score_open_payments.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    p = tmp_path / "sheet.csv"
    rows = [
        {"item": "OP-01", "payment_ok": "Y", "device_ok": "Y", "trial_ok": "n/a"},
        {"item": "OP-02", "payment_ok": "y", "device_ok": "N", "trial_ok": "Y"},
        {"item": "OP-03", "payment_ok": "U", "device_ok": "n/a", "trial_ok": ""},
    ]
    with open(p, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["item", "payment_ok", "device_ok", "trial_ok"])
        w.writeheader()
        w.writerows(rows)
    s = mod.score(p)
    assert s["payment_ok"]["n"] == 2 and s["payment_ok"]["precision"] == 1.0
    assert s["device_ok"]["wrong_items"] == ["OP-02"] and s["device_ok"]["precision"] == 0.5
    assert s["trial_ok"]["n"] == 1 and s["trial_ok"]["not_judged"] == 1
    assert 0 <= s["device_ok"]["wilson95_low"] < 0.5 < s["device_ok"]["wilson95_high"] <= 1
