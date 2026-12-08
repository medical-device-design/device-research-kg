"""Score the filled hc_incidents review sheet against the blind key (ladder step 5).

  python eval/review/hc_incidents_score.py [--sheet eval/review/hc_incidents.csv] [--key ...] [--out score.json]

Reports, each with a Wilson 95% interval:
  link_precision      accepted links judged "yes" / accepted links judged yes or no
  rejection_accuracy  rejected candidates judged "no" / rejected judged yes or no
  incident_agreement  incidents judged "yes" / incidents judged yes or no ("not found" reported apart)
"unsure" and blank verdicts are excluded and counted.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from common.validate import precision_summary  # noqa: E402

HERE = Path(__file__).resolve().parent


def _norm(v: str) -> str:
    v = (v or "").strip().lower()
    return {"y": "yes", "n": "no", "nf": "not found"}.get(v, v)


def score(sheet: pd.DataFrame, key: pd.DataFrame) -> dict:
    df = sheet.merge(key, on="item_id", how="left")
    df["v"] = df["verdict"].fillna("").map(_norm)
    out = {}

    def block(name: str, rows: pd.DataFrame, good: str):
        judged = rows[rows["v"].isin(["yes", "no"])]
        out[name] = {
            **precision_summary(int((judged["v"] == good).sum()), len(judged)),
            "unsure": int((rows["v"] == "unsure").sum()),
            "blank": int((rows["v"] == "").sum()),
            "not_found": int((rows["v"] == "not found").sum()),
        }

    block("link_precision", df[df["system_status"] == "accepted"], "yes")
    block("rejection_accuracy", df[df["system_status"] == "rejected"], "no")
    block("incident_agreement", df[df["system_status"] == "incident"], "yes")
    out["errors"] = (
        df[
            ((df["system_status"] == "accepted") & (df["v"] == "no"))
            | ((df["system_status"] == "rejected") & (df["v"] == "yes"))
            | ((df["system_status"] == "incident") & (df["v"] == "no"))
        ][["item_id", "hc_code", "fda_code", "incident_id", "notes"]]
        .fillna("")
        .to_dict("records")
    )
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sheet", type=Path, default=HERE / "hc_incidents.csv")
    ap.add_argument("--key", type=Path, default=HERE / "hc_incidents_key.csv")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    res = score(
        pd.read_csv(a.sheet, dtype=str, keep_default_na=False),
        pd.read_csv(a.key, dtype=str, keep_default_na=False),
    )
    text = json.dumps(res, indent=2)
    if a.out:
        a.out.write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
