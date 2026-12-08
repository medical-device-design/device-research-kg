"""Reading the Health Canada MDI extract and decoding its code table (shared by eda, transform, validate).

The extract is six pipe-delimited files, every value quoted, UTF-8 **with a BOM** (DECISIONS D1).
All values are read as strings so that "empty" stays distinguishable from "missing".
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pandas as pd

FILES = (
    "INCIDENT",
    "INCIDENT_DEVICE",
    "INCIDENT_COMPANY",
    "INCIDENT_PATIENT_DEVICE_CODE",
    "PATIENT_DEVICE_CODE_TABLE",
    "PREF_NAME_CODE_TABLE",
)

# Health Canada code type -> (property local name, IRI-safe concept name)
CODE_TYPES = {
    "Medical Device Problem": ("deviceProblem", "CodeTypeDeviceProblem"),
    "Health Effect": ("healthEffect", "CodeTypeHealthEffect"),
    "Manufacturer Investigation Method": ("investigationMethod", "CodeTypeInvestigationMethod"),
    "Manufacturer Investigation Findings": ("investigationFinding", "CodeTypeInvestigationFinding"),
    "Manufacturer Investigation Conclusion": ("investigationConclusion", "CodeTypeInvestigationConclusion"),
    "": ("unspecifiedCode", "CodeTypeUnspecified"),
}

SEVERITIES = {
    "DEATH": "SeverityDeath",
    "INJURY": "SeverityInjury",
    "POTENTIAL FOR DEATH/INJURY": "SeverityPotentialDeathInjury",
    "MINIMAL/NO ADVERSE HEALTH CONSEQUENCES": "SeverityMinimal",
    "UNASSIGNED": "SeverityUnassigned",
}

INCIDENT_TYPES = {
    "Mandatory problem report": "TypeMandatory",
    "Mandatory problem report linked to a recall": "TypeMandatoryRecall",
    "Voluntary problem report": "TypeVoluntary",
    "Voluntary problem report linked to a recall": "TypeVoluntaryRecall",
    "Voluntary and Mandatory problem reports": "TypeVoluntaryAndMandatory",
    "Voluntary and Mandatory problem reports linked to a recall": "TypeVoluntaryAndMandatoryRecall",
    "Batch Entries (compiled foreign mandatory reports)": "TypeBatchForeign",
    "Summary mandatory reports": "TypeSummaryMandatory",
    "No device licence": "TypeNoDeviceLicence",
    "others": "TypeOther",
}

ROLES = {
    "MANUFACTURER": "RoleManufacturer",
    "IMPORTER": "RoleImporter",
    "DISTRIBUTOR": "RoleDistributor",
    "HOSPITAL": "RoleHospital",
    "OTHER HEALTH CARE FACILITY": "RoleOtherHealthCareFacility",
    "COMMUNITY": "RoleCommunity",
    "CLINICAL STUDY": "RoleClinicalStudy",
    "MAH": "RoleMarketAuthorizationHolder",
    "OTHER": "RoleOther",
    "UNKNOWN": "RoleUnknown",
}

PLACEHOLDER_TERMS = {"Not Specified", "Pending Assessment"}
# IMDRF codes meaning "no information / no term" (excluded from 'top problem' roll-ups, D15)
NON_INFORMATIVE_IMDRF = {"A26", "A27", "E2401", "E2402", "F24", "C20", "C21", "D15", "D16"}

_RX_CODE = re.compile(r"^([A-G]\d{2}(?:\d{2})*)\s*-\s*(.+)$")
_RX_RET = re.compile(r"\(Retired(?:\s*-\s*use\s*(\d+))?\)\s*$", re.I)


def read_dsv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, sep="|", encoding="utf-8-sig", dtype=str, keep_default_na=False, quotechar='"')


def read_all(extract_dir: Path) -> dict[str, pd.DataFrame]:
    return {f: read_dsv(Path(extract_dir) / f"{f}.dsv") for f in FILES}


def split_roles(role: str) -> list[str]:
    """'(MANUFACTURER, IMPORTER)' -> ['MANUFACTURER', 'IMPORTER']."""
    inner = role.strip().strip("()")
    return [r.strip() for r in inner.split(",") if r.strip()]


def parse_code_table(codes: pd.DataFrame) -> pd.DataFrame:
    """One row per Health Canada code: id, imdrf code (or None), term, type, retired, replacement id."""
    rows = []
    for r in codes.itertuples(index=False):
        desc = r.DESC_E.strip()
        m_ret = _RX_RET.search(desc)
        retired = bool(m_ret)
        repl = m_ret.group(1) if m_ret and m_ret.group(1) else None
        term = _RX_RET.sub("", desc).strip() if retired else desc
        m = _RX_CODE.match(term)
        imdrf = m.group(1) if m else None
        if m:
            term = m.group(2).strip()
        rows.append(
            {
                "id": r.PATIENT_DEV_CD.strip(),
                "desc_e": desc,
                "desc_f": r.DESC_F.strip(),
                "imdrf": imdrf,
                "term": term,
                "type": r.CODE_TYPE_E.strip(),
                "retired": retired,
                "replacement_id": repl,
                "placeholder": (imdrf is None and not retired and term in PLACEHOLDER_TERMS)
                or (imdrf in NON_INFORMATIVE_IMDRF),
            }
        )
    t = pd.DataFrame(rows)
    t["letter"] = t["imdrf"].str[0]
    t["level"] = t["imdrf"].map(lambda c: (len(c) - 1) // 2 if isinstance(c, str) else None)
    return t


def resolve_retired(t: pd.DataFrame) -> dict:
    """Follow 'Retired - use N' chains. Returns {'final': id -> final active id | None, 'stats': {...}}."""
    repl = dict(zip(t["id"], t["replacement_id"], strict=True))
    retired = dict(zip(t["id"], t["retired"], strict=True))
    final: dict[str, str | None] = {}
    stats: Counter[str] = Counter()
    for cid in t["id"]:
        if not retired[cid]:
            continue
        seen, cur, hops = {cid}, cid, 0
        while True:
            nxt = repl.get(cur)
            if nxt is None:
                final[cid] = None
                stats["no_replacement_given" if hops == 0 else "chain_dead_end"] += 1
                break
            if nxt not in repl:
                final[cid] = None
                stats["replacement_id_missing_from_table"] += 1
                break
            hops += 1
            if nxt in seen:
                final[cid] = None
                stats["cycle"] += 1
                break
            seen.add(nxt)
            if not retired[nxt]:
                final[cid] = nxt
                stats[f"resolved_in_{hops}_hop"] += 1
                break
            cur = nxt
    return {"final": final, "stats": dict(stats)}


def resolved_id(t: pd.DataFrame) -> dict[str, str | None]:
    """id -> the id to use for analysis: itself when active, final replacement when retired (or None)."""
    fin = resolve_retired(t)["final"]
    return {cid: (fin.get(cid) if ret else cid) for cid, ret in zip(t["id"], t["retired"], strict=True)}


def imdrf_parent(code: str) -> str | None:
    return code[:-2] if code and len(code) > 3 else None


def imdrf_level1(code: str) -> str:
    return code[:3]
