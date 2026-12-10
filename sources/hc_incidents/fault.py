"""Derived device-fault label per incident from its investigation conclusion codes (DECISIONS D25).

"Did the device fail?" is answered from the manufacturer's / Health Canada's own investigation conclusion
(IMDRF Annex D codes, ``hci:investigationConclusion``). The raw codes stay untouched; the label is an
added layer:

* ``mappings/device_fault_label.csv`` maps every conclusion code used in the data to one of five labels
  and a short reason. The key is the assigned code's IMDRF code (so retired D1401/D1402 keep their own
  meaning instead of their replacement's); a code without an IMDRF code (a retired Health Canada legacy
  term) is keyed on its Health Canada code id. A row may name a ``requires_finding`` (an IMDRF finding code,
  C-code): it applies only when the same incident also has that finding, and otherwise the code's row without
  a condition applies. Used once: D14 "No Problem Detected" is ``not_device_caused`` only with C1902 "Device
  Problem Excluded"; without it D14 is ``unknown`` (its definition also covers "problem not confirmed");
* precedence for incidents with several conclusion codes: any ``device_caused`` code wins, else
  ``falsified_device`` (D13, a counterfeit: not a fault of the named device, not exonerating either), else
  ``known_inherent_risk``, else ``not_device_caused``, else ``unknown``. Every code of the winning label is
  kept as the basis, and the reason lists their distinct reasons;
* an incident without any conclusion code is ``unknown`` with reason ``no_conclusion`` and no basis.

This is the pipeline's implementation (pandas). ``checks/fault_sql.py`` re-implements the rule
separately in SQL over the raw files; validation requires both to agree on every incident.
"""

from __future__ import annotations

import csv
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
MAPPING = HERE / "mappings" / "device_fault_label.csv"
PRECEDENCE = ("device_caused", "falsified_device", "known_inherent_risk", "not_device_caused", "unknown")
CONCEPT = {  # label -> ontology concept (local name in hci:)
    "device_caused": "FaultDeviceCaused",
    "falsified_device": "FaultFalsifiedDevice",
    "known_inherent_risk": "FaultKnownInherentRisk",
    "not_device_caused": "FaultNotDeviceCaused",
    "unknown": "FaultUnknown",
}
NO_CONCLUSION = "no_conclusion"
CONCLUSION_TYPE = "Manufacturer Investigation Conclusion"
FINDING_TYPE = "Manufacturer Investigation Findings"
COLUMNS = (
    "imdrf_code",
    "hc_code_id",
    "term",
    "requires_finding",
    "label",
    "reason",
    "nci_concept",
    "fda_definition",
    "rationale",
)


class MappingError(ValueError):
    pass


def load_mapping(path: Path = MAPPING) -> pd.DataFrame:
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    m = pd.DataFrame(rows, columns=list(COLUMNS)).fillna("")
    for c in m.columns:
        m[c] = m[c].astype(str).str.strip()
    bad = sorted(set(m["label"]) - set(PRECEDENCE))
    if bad:
        raise MappingError(f"{path.name}: unknown label(s) {bad}")
    key = m["imdrf_code"].where(m["imdrf_code"] != "", "id:" + m["hc_code_id"])
    cond = m["requires_finding"] != ""
    dup = sorted(set(key[~cond][key[~cond].duplicated()]) | set(key[cond][key[cond].duplicated()]))
    if dup or (key == "id:").any():
        raise MappingError(f"{path.name}: code(s) mapped twice or without a key {dup}")
    if not key[cond].isin(set(key[~cond])).all():
        raise MappingError(f"{path.name}: a conditional row needs an unconditional row for the same code")
    if not m.loc[cond, "requires_finding"].str.fullmatch(r"C[0-9]{2}(?:[0-9]{2})*").all():
        raise MappingError(f"{path.name}: requires_finding must be an IMDRF finding code (C...)")
    if (m["reason"] == "").any() or (m["reason"] == NO_CONCLUSION).any():
        raise MappingError(f"{path.name}: every row needs a reason other than {NO_CONCLUSION!r}")
    return m


def label_incidents(
    incident_ids: pd.Series, asg: pd.DataFrame, codes: pd.DataFrame, mapping: pd.DataFrame
) -> pd.DataFrame:
    """One row per incident: incident_id, label, reason (';'-joined), basis (tuple of code ids).

    ``asg``: INCIDENT_PATIENT_DEVICE_CODE (INCIDENT_ID, PATIENT_DEV_CD); ``codes``: parsed code table
    (id, type, imdrf). Raises MappingError when a conclusion code in the data has no unconditional mapping
    row. A conditional row (``requires_finding``) replaces the unconditional one for an incident that also
    carries that finding code (the assigned finding code's IMDRF code)."""
    conc = codes[codes["type"] == CONCLUSION_TYPE]
    key_of = dict(
        zip(conc["id"], conc["imdrf"].where(conc["imdrf"].notna(), "id:" + conc["id"]), strict=True)
    )
    a = pd.DataFrame(
        {"incident_id": asg["INCIDENT_ID"].str.strip(), "hc_code_id": asg["PATIENT_DEV_CD"].str.strip()}
    )
    a = a[a["hc_code_id"].isin(key_of)].drop_duplicates()
    a["key"] = a["hc_code_id"].map(key_of)
    m = mapping.assign(
        key=mapping["imdrf_code"].where(mapping["imdrf_code"] != "", "id:" + mapping["hc_code_id"])
    )
    base, cond = m[m["requires_finding"] == ""], m[m["requires_finding"] != ""].set_index("key")
    unmapped = sorted(set(a["key"]) - set(base["key"]))
    if unmapped:
        raise MappingError(f"conclusion code(s) without a device-fault mapping: {unmapped}")
    a = a.merge(base[["key", "label", "reason"]], on="key")
    if len(cond):
        fid = codes.loc[codes["type"] == FINDING_TYPE].dropna(subset=["imdrf"]).set_index("id")["imdrf"]
        cd = asg["PATIENT_DEV_CD"].str.strip()
        findings = set(
            zip(
                asg["INCIDENT_ID"].str.strip()[cd.isin(fid.index)],
                cd[cd.isin(fid.index)].map(fid),
                strict=True,
            )
        )
        need = a["key"].map(cond["requires_finding"])
        hit = [n == n and (i, n) in findings for i, n in zip(a["incident_id"], need, strict=True)]
        hit = pd.Series(hit, index=a.index)
        a.loc[hit, "label"] = a.loc[hit, "key"].map(cond["label"])
        a.loc[hit, "reason"] = a.loc[hit, "key"].map(cond["reason"])
    a["rank"] = a["label"].map(PRECEDENCE.index)
    a = a[a["rank"] == a.groupby("incident_id")["rank"].transform("min")]
    a = a.sort_values(["incident_id", "hc_code_id"])
    g = a.groupby("incident_id", sort=False)
    dec = pd.DataFrame(
        {
            "label": g["label"].first(),
            "reason": g["reason"].agg(lambda s: ";".join(sorted(set(s)))),
            "basis": g["hc_code_id"].agg(lambda s: tuple(sorted(set(s), key=_num))),
        }
    )
    out = pd.DataFrame({"incident_id": incident_ids.str.strip()}).merge(
        dec, left_on="incident_id", right_index=True, how="left"
    )
    none = out["label"].isna()
    out.loc[none, "label"] = "unknown"
    out.loc[none, "reason"] = NO_CONCLUSION
    out["basis"] = out["basis"].map(lambda b: b if isinstance(b, tuple) else ())
    return out.reset_index(drop=True)


def _num(x: str) -> tuple:
    return (0, int(x), "") if x.isdigit() else (1, 0, x)
