"""Build the human-review sheet for the derived device-fault label (hc_incidents DECISIONS D25).

Question per item: given the investigation conclusion code(s) recorded for the incident, is the derived label
(device_caused / known_inherent_risk / not_device_caused / unknown) right?

Writes
  eval/review/hc_device_fault.csv      what reviewers fill in: incident, every conclusion code with its English
                                       term, the derived label and reason, question, verdict / reviewer / notes
  eval/review/hc_device_fault_key.csv  per item: stratum, number of conclusion codes, the deciding codes (basis),
                                       stratum size in the build (for weighting) - not shown to reviewers

Sample (seed 20261209): 60 incidents stratified by label x (one conclusion code / several). Eight strata:
the four "single" strata get 7 items and the four "multi" strata 8 (precedence is only exercised when an
incident has several codes). Within "multi", incidents whose codes map to more than one label are sampled
first, so the precedence rule is what reviewers judge. Incidents without any conclusion code (label unknown,
reason no_conclusion) are left out: nothing to judge.

Unlike the other hc_incidents sheet, the system's answer (the label) is shown: it is the thing being judged.

Usage: python eval/review/hc_device_fault_sheet.py --extract <raw>/extract --out-dir <hc out/<run>>
"""

from __future__ import annotations

import argparse
import csv
import random
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from sources.hc_incidents.checks import fault_sql, rawread  # noqa: E402

SEED = 20261209
LABELS = ("device_caused", "known_inherent_risk", "not_device_caused", "unknown")
PER_STRATUM = {"single": 7, "multi": 8}
QUESTION = (
    "Given the conclusion code(s), is the label right? device_caused = cause traced to the device (design, "
    "component, manufacturing, labelling, software); not_device_caused = cause traced elsewhere or no problem "
    "found; known_inherent_risk = IMDRF D12; unknown = cause not established / pending / no fitting code. "
    "With several codes, device_caused > known_inherent_risk > not_device_caused > unknown. (yes / no / unsure)"
)
SHEET_COLS = [
    "item_id",
    "check_type",
    "incident_id",
    "receipt_date",
    "conclusion_codes",
    "device_fault_label",
    "device_fault_reason",
    "question",
    "verdict",
    "reviewer",
    "notes",
]
KEY_COLS = ["item_id", "stratum", "n_conclusion_codes", "labels_among_codes", "basis", "stratum_size"]


def build(extract: Path, out_dir: Path, dest: Path, seed: int = SEED) -> dict:
    with open(out_dir / "incidents.csv", encoding="utf-8", newline="") as fh:
        inc = {r["incident_id"]: r for r in csv.DictReader(fh)}
    table = rawread.code_table(extract)
    conc = fault_sql.conclusion_codes(extract)
    mapping = fault_sql.read_mapping(out_dir / "device_fault_label_mapping.csv")
    label_of = {(r["imdrf_code"] or "id:" + r["hc_code_id"]): r["label"] for r in mapping}
    codes: dict[str, set] = defaultdict(set)
    for iid, cid, _ in fault_sql.raw_pairs(extract):
        codes[iid].add(cid)
    strata: dict[tuple[str, str], list[str]] = defaultdict(list)
    for iid in sorted(codes, key=int):
        size = "single" if len(codes[iid]) == 1 else "multi"
        strata[(inc[iid]["device_fault_label"], size)].append(iid)
    rng = random.Random(seed)
    sheet, key, n = [], [], 0
    for lab in LABELS:
        for size in ("single", "multi"):
            pool = strata[(lab, size)]
            if size == "multi":  # several labels among the codes first: precedence decided these
                mixed = [i for i in pool if len({label_of[conc[c] or "id:" + c] for c in codes[i]}) > 1]
                rest = [i for i in pool if i not in set(mixed)]
                k = min(PER_STRATUM[size], len(mixed))
                pick = rng.sample(mixed, k) + rng.sample(rest, min(PER_STRATUM[size] - k, len(rest)))
            else:
                pick = rng.sample(pool, min(PER_STRATUM[size], len(pool)))
            for iid in pick:
                n += 1
                r = inc[iid]
                cs = sorted(codes[iid], key=lambda c: (conc[c] or "~", c))
                sheet.append(
                    {
                        "item_id": f"F{n:03d}",
                        "check_type": "device_fault",
                        "incident_id": iid,
                        "receipt_date": r["receipt_date"],
                        "conclusion_codes": "; ".join(
                            f"{conc[c] or 'HC ' + c} {table[c]['term']}".strip() for c in cs
                        ),
                        "device_fault_label": r["device_fault_label"],
                        "device_fault_reason": r["device_fault_reason"],
                        "question": QUESTION,
                        "verdict": "",
                        "reviewer": "",
                        "notes": "",
                    }
                )
                key.append(
                    {
                        "item_id": f"F{n:03d}",
                        "stratum": f"{lab}/{size}",
                        "n_conclusion_codes": len(cs),
                        "labels_among_codes": ";".join(sorted({label_of[conc[c] or "id:" + c] for c in cs})),
                        "basis": r["device_fault_basis_imdrf"],
                        "stratum_size": len(pool),
                    }
                )
    dest.mkdir(parents=True, exist_ok=True)
    for name, cols, rows in (
        ("hc_device_fault.csv", SHEET_COLS, sheet),
        ("hc_device_fault_key.csv", KEY_COLS, key),
    ):
        with open(dest / name, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    return {"items": len(sheet), "strata": {f"{a}/{b}": len(v) for (a, b), v in sorted(strata.items())}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--extract", required=True, type=Path)
    ap.add_argument("--out-dir", required=True, type=Path, help="hc_incidents build output (incidents.csv)")
    ap.add_argument("--dest", type=Path, default=ROOT / "eval" / "review")
    a = ap.parse_args(argv)
    print(build(a.extract, a.out_dir, a.dest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
