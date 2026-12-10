"""Build the human-review sheet for the derived device-fault label (hc_incidents DECISIONS D25).

Question per item: given the investigation conclusion code(s) (and finding codes) recorded for the incident,
is the derived label (device_caused / falsified_device / known_inherent_risk / not_device_caused / unknown) right?

Writes
  eval/review/hc_device_fault.csv      what reviewers fill in: incident, every conclusion code and finding code
                                       with its English term, the derived label and reason, question, verdict /
                                       reviewer / notes
  eval/review/hc_device_fault_key.csv  per item: stratum, number of conclusion codes, labels among the codes, the
                                       deciding codes (basis), stratum size in the build (for weighting)

Sample (seed 20261209), 60 incidents:
  * 20 targeted items on the contested mapping rows and D14 (D25; D1105 and D21, also changed, are not
    targeted), 4 each: D14 with finding C1902 (not_device_caused),
    D14 without C1902 (unknown), D1102 use error, D1108 reasonably foreseeable misuse, D13 falsified device;
  * 40 stratified items, label x (one conclusion code / several), 5 per stratum, drawn from the incidents not
    already picked (the committed sheet was drawn with four labels, before falsified_device, DECISIONS D27;
    rebuilt now, the falsified_device strata add at most a few items: only 8 incidents carry that label, and the
    targeted D13 items are drawn first). Within "several", incidents whose codes map to more than one label come first, so the
    precedence rule is what reviewers judge.
Incidents without any conclusion code (unknown / no_conclusion) are left out: nothing to judge.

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
LABELS = ("device_caused", "falsified_device", "known_inherent_risk", "not_device_caused", "unknown")
PER_STRATUM = 5
TARGETED = (  # (stratum name, IMDRF conclusion code, finding condition: True = needs C1902, False = without)
    ("D14+C1902", "D14", True),
    ("D14 without C1902", "D14", False),
    ("D1102 use error", "D1102", None),
    ("D1108 foreseeable misuse", "D1108", None),
    ("D13 falsified device", "D13", None),
)
PER_TARGET = 4
QUESTION = (
    "Given the conclusion code(s) and findings, is the label right? device_caused = cause traced to the device "
    "(design, component, manufacturing, labelling, software, end of life); not_device_caused = cause traced "
    "elsewhere, or no device problem confirmed (D14 with finding C1902); falsified_device = IMDRF D13, a "
    "counterfeit (not made by the manufacturer it names); known_inherent_risk = IMDRF D12; "
    "unknown = cause not established / pending / no fitting code, or D14 without C1902. With several codes, "
    "device_caused > falsified_device > known_inherent_risk > not_device_caused > unknown. (yes / no / unsure)"
)
SHEET_COLS = [
    "item_id",
    "check_type",
    "incident_id",
    "receipt_date",
    "conclusion_codes",
    "finding_codes",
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
    rows: dict[str, list[dict]] = defaultdict(list)
    for r in mapping:
        rows[r["imdrf_code"] or "id:" + r["hc_code_id"]].append(r)
    codes: dict[str, set] = defaultdict(set)
    for iid, cid, _ in fault_sql.raw_pairs(extract):
        codes[iid].add(cid)
    findings: dict[str, set] = defaultdict(set)
    finding_ids: dict[str, set] = defaultdict(set)
    fnd_code = {c: t["imdrf"] for c, t in table.items() if t["type"] == "Manufacturer Investigation Findings"}
    for r in rawread.rows(extract, "INCIDENT_PATIENT_DEVICE_CODE"):
        if r["PATIENT_DEV_CD"] in fnd_code:
            finding_ids[r["INCIDENT_ID"]].add(r["PATIENT_DEV_CD"])
            if fnd_code[r["PATIENT_DEV_CD"]]:
                findings[r["INCIDENT_ID"]].add(fnd_code[r["PATIENT_DEV_CD"]])

    def code_label(iid: str, c: str) -> str:
        cand = rows[conc[c] or "id:" + c]
        hit = [r for r in cand if r.get("requires_finding") and r["requires_finding"] in findings[iid]]
        return (hit or [r for r in cand if not r.get("requires_finding")])[0]["label"]

    def labels_among(iid: str) -> set[str]:
        return {code_label(iid, c) for c in codes[iid]}

    rng = random.Random(seed)
    picked: list[tuple[str, str, int]] = []  # (incident, stratum, stratum size)
    taken: set[str] = set()
    for name, code, c1902 in TARGETED:
        pool = [
            i
            for i in sorted(codes, key=int)
            if any(conc[c] == code for c in codes[i]) and (c1902 is None or ("C1902" in findings[i]) == c1902)
        ]
        for i in rng.sample(pool, min(PER_TARGET, len(pool))):
            picked.append((i, name, len(pool)))
            taken.add(i)
    strata: dict[tuple[str, str], list[str]] = defaultdict(list)
    for iid in sorted(codes, key=int):
        strata[(inc[iid]["device_fault_label"], "single" if len(codes[iid]) == 1 else "multi")].append(iid)
    for lab in LABELS:
        for size in ("single", "multi"):
            full = strata[(lab, size)]
            pool = [i for i in full if i not in taken]
            if size == "multi":  # several labels among the codes first: precedence decided these
                mixed = [i for i in pool if len(labels_among(i)) > 1]
                rest = [i for i in pool if len(labels_among(i)) <= 1]
                k = min(PER_STRATUM, len(mixed))
                pick = rng.sample(mixed, k) + rng.sample(rest, min(PER_STRATUM - k, len(rest)))
            else:
                pick = rng.sample(pool, min(PER_STRATUM, len(pool)))
            picked += [(i, f"{lab}/{size}", len(full)) for i in pick]

    def term(c: str) -> str:
        return f"{table[c]['imdrf'] or 'HC ' + c} {table[c]['term']}".strip()

    sheet, key = [], []
    for n, (iid, stratum, size) in enumerate(picked, 1):
        r = inc[iid]
        cs = sorted(codes[iid], key=lambda c: (conc[c] or "~", c))
        fs = sorted(finding_ids[iid], key=lambda c: (fnd_code[c] or "~", c))
        sheet.append(
            {
                "item_id": f"F{n:03d}",
                "check_type": "device_fault",
                "incident_id": iid,
                "receipt_date": r["receipt_date"],
                "conclusion_codes": "; ".join(term(c) for c in cs),
                "finding_codes": "; ".join(term(c) for c in fs),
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
                "stratum": stratum,
                "n_conclusion_codes": len(cs),
                "labels_among_codes": ";".join(sorted(labels_among(iid))),
                "basis": r["device_fault_basis_imdrf"],
                "stratum_size": size,
            }
        )
    dest.mkdir(parents=True, exist_ok=True)
    for name, cols, out in (
        ("hc_device_fault.csv", SHEET_COLS, sheet),
        ("hc_device_fault_key.csv", KEY_COLS, key),
    ):
        with open(dest / name, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows(out)
    sizes: dict[str, int] = {}
    for _, s, z in picked:
        sizes[s] = z
    return {"items": len(sheet), "strata": sizes}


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
