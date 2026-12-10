"""Second, independent implementation of the device-fault label (DECISIONS D25), in SQL.

Written separately from ``fault.py`` (the pipeline's pandas version) and sharing no code with it or with
``extract.py`` / ``transform.py``: the raw rows come from ``checks.rawread`` (csv module), the mapping is
read with ``csv``, and the precedence rule is stated again below as a SQL ``CASE``. Validation requires
the two implementations to agree on every incident, so a bug in either shows up as a disagreement.

The rule, restated: conclusion codes (code type "Manufacturer Investigation Conclusion") are mapped by
their IMDRF code, or by their Health Canada code id when they have none; a mapping row with a
``requires_finding`` C-code is used instead of the code's plain row when the incident also has that finding
code (code type "Manufacturer Investigation Findings"); device_caused beats falsified_device beats known_inherent_risk beats
not_device_caused beats unknown; the basis is every code with the winning label; the reason is their distinct reasons, sorted and
joined with ';'; an incident without a conclusion code is unknown / no_conclusion with no basis.

    python -m sources.hc_incidents.checks.fault_sql --extract <raw>/extract [--mapping <csv>] [--out x.json]
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sources.hc_incidents.checks import rawread  # noqa: E402

DEFAULT_MAPPING = Path(__file__).resolve().parents[1] / "mappings" / "device_fault_label.csv"
LABELS = ("device_caused", "falsified_device", "known_inherent_risk", "not_device_caused", "unknown")

SAME_CODE = (
    "((a.imdrf <> '' AND {m}.imdrf = a.imdrf) OR (a.imdrf = '' AND {m}.imdrf = '' AND {m}.hcid = a.code))"
)
FINDING_MET = "EXISTS (SELECT 1 FROM f WHERE f.iid = a.iid AND f.imdrf = {m}.cond)"
RANKED = f"""
SELECT a.iid, a.code, m.label, m.reason,
       CASE m.label WHEN 'device_caused' THEN 1 WHEN 'falsified_device' THEN 2
                    WHEN 'known_inherent_risk' THEN 3 WHEN 'not_device_caused' THEN 4
                    WHEN 'unknown' THEN 5 END AS rk
FROM (SELECT DISTINCT iid, code, imdrf FROM a) AS a
JOIN m ON {SAME_CODE.format(m="m")}
      AND ((m.cond <> '' AND {FINDING_MET.format(m="m")})
           OR (m.cond = '' AND NOT EXISTS (SELECT 1 FROM m AS m2 WHERE {SAME_CODE.format(m="m2")}
                                           AND m2.cond <> '' AND {FINDING_MET.format(m="m2")})))
"""
DECIDING = f"""
WITH r AS ({RANKED}), best AS (SELECT iid, MIN(rk) AS rk FROM r GROUP BY iid)
SELECT r.iid, r.code, r.label, r.reason FROM r JOIN best ON best.iid = r.iid AND best.rk = r.rk
"""


def read_mapping(path: Path = DEFAULT_MAPPING) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return [{k: (v or "").strip() for k, v in r.items()} for r in csv.DictReader(fh)]


def label(
    triples: Iterable[tuple[str, str, str]],
    incidents: Iterable[str],
    mapping: list[dict],
    findings: Iterable[tuple[str, str]] = (),
) -> dict:
    """{'labels': {iid: (label, reason, basis tuple)}, 'unmapped': sorted code ids without a mapping row}.

    ``triples``: (incident id, conclusion code id, IMDRF code or '') - only conclusion codes;
    ``findings``: (incident id, IMDRF code) of the incident's finding codes (C-codes)."""
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE m (imdrf TEXT, hcid TEXT, cond TEXT, label TEXT, reason TEXT)")
    db.execute("CREATE TABLE a (iid TEXT, code TEXT, imdrf TEXT)")
    db.execute("CREATE TABLE f (iid TEXT, imdrf TEXT)")
    db.execute("CREATE TABLE i (iid TEXT PRIMARY KEY)")
    db.executemany(
        "INSERT INTO m VALUES (?, ?, ?, ?, ?)",
        [
            (r["imdrf_code"], r["hc_code_id"], r.get("requires_finding", ""), r["label"], r["reason"])
            for r in mapping
        ],
    )
    db.executemany("INSERT INTO a VALUES (?, ?, ?)", triples)
    db.executemany("INSERT INTO f VALUES (?, ?)", findings)
    db.execute("CREATE INDEX f_ix ON f (iid, imdrf)")
    db.execute("CREATE INDEX a_ix ON a (iid)")
    db.executemany("INSERT OR IGNORE INTO i VALUES (?)", ((x,) for x in incidents))
    unmapped = [
        c
        for (c,) in db.execute(
            f"SELECT DISTINCT code FROM a WHERE NOT EXISTS (SELECT 1 FROM m WHERE m.cond = '' AND {SAME_CODE.format(m='m')})"
        )
    ]
    dec: dict[str, list] = {}
    for iid, code, lab, reason in db.execute(DECIDING):
        d = dec.setdefault(iid, [lab, set(), set()])
        d[1].add(reason)
        d[2].add(code)
    out = {}
    for (iid,) in db.execute("SELECT iid FROM i"):
        if iid in dec:
            lab, reasons, basis = dec[iid]
            out[iid] = (lab, ";".join(sorted(reasons)), tuple(sorted(basis, key=_key)))
        else:
            out[iid] = ("unknown", "no_conclusion", ())
    db.close()
    return {"labels": out, "unmapped": sorted(unmapped, key=_key)}


def _key(x: str) -> tuple:
    return (0, int(x), "") if x.isdigit() else (1, 0, x)


def conclusion_codes(extract_dir: Path) -> dict[str, str]:
    """Conclusion code id -> IMDRF code ('' for a legacy term without one), from the csv-module reader."""
    return {
        cid: c["imdrf"] or ""
        for cid, c in rawread.code_table(extract_dir).items()
        if c["type"] == "Manufacturer Investigation Conclusion"
    }


def raw_pairs(extract_dir: Path, only: set[str] | None = None) -> list[tuple[str, str, str]]:
    conc = conclusion_codes(extract_dir)
    return [
        (r["INCIDENT_ID"], r["PATIENT_DEV_CD"], conc[r["PATIENT_DEV_CD"]])
        for r in rawread.rows(extract_dir, "INCIDENT_PATIENT_DEVICE_CODE")
        if r["PATIENT_DEV_CD"] in conc and (only is None or r["INCIDENT_ID"] in only)
    ]


def raw_findings(extract_dir: Path, only: set[str] | None = None) -> list[tuple[str, str]]:
    """(incident id, IMDRF code) for every assigned finding code that has an IMDRF code."""
    fnd = {
        cid: c["imdrf"]
        for cid, c in rawread.code_table(extract_dir).items()
        if c["type"] == "Manufacturer Investigation Findings" and c["imdrf"]
    }
    return [
        (r["INCIDENT_ID"], fnd[r["PATIENT_DEV_CD"]])
        for r in rawread.rows(extract_dir, "INCIDENT_PATIENT_DEVICE_CODE")
        if r["PATIENT_DEV_CD"] in fnd and (only is None or r["INCIDENT_ID"] in only)
    ]


def raw_labels(extract_dir: Path, mapping_path: Path = DEFAULT_MAPPING, only: set[str] | None = None) -> dict:
    """Labels for every incident of the raw extract (or only the given ids)."""
    extract_dir = Path(extract_dir)
    ids = [r["INCIDENT_ID"] for r in rawread.rows(extract_dir, "INCIDENT")]
    if only is not None:
        ids = [i for i in ids if i in only]
    res = label(
        raw_pairs(extract_dir, only), ids, read_mapping(mapping_path), raw_findings(extract_dir, only)
    )
    res["counts"] = dict(Counter(v[0] for v in res["labels"].values()))
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--extract", required=True, type=Path)
    ap.add_argument("--mapping", type=Path, default=DEFAULT_MAPPING)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    res = raw_labels(a.extract, a.mapping)
    summary = {"incidents": len(res["labels"]), "counts": res["counts"], "unmapped": res["unmapped"]}
    if a.out:
        a.out.write_text(json.dumps({**summary, "labels": res["labels"]}, default=list))
    print(json.dumps(summary, indent=1))
    return 0 if not res["unmapped"] else 1


if __name__ == "__main__":
    sys.exit(main())
