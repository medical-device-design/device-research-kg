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
# "(Retired)", "(Retired - use 1234)" and, for two codes, "(Retired - use 8400 and 7691)" (hardening report)
_RX_RET = re.compile(r"\(Retired(?:\s*-\s*use\s*(\d+(?:\s*(?:and|,)\s*\d+)*))?\)\s*$", re.I)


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
        repls = tuple(re.findall(r"\d+", m_ret.group(1))) if m_ret and m_ret.group(1) else ()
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
                "replacement_id": repls[0] if repls else None,
                "replacement_ids": repls,
                "placeholder": (imdrf is None and not retired and term in PLACEHOLDER_TERMS)
                or (imdrf in NON_INFORMATIVE_IMDRF),
            }
        )
    t = pd.DataFrame(rows)
    t["letter"] = t["imdrf"].str[0]
    t["level"] = t["imdrf"].map(lambda c: (len(c) - 1) // 2 if isinstance(c, str) else None)
    return t


def resolve_retired(t: pd.DataFrame) -> dict:
    """Follow 'Retired - use N [and M]' chains.

    Returns {'final': id -> first final active id | None, 'final_all': id -> tuple of every final active
    id (one per listed replacement that resolves; empty when none does), 'resolved_all': the subset of
    'final_all' with the same code type as the retired code, 'stats': {...}}. Two codes say "use N and M"
    (a conclusion and a finding); both replacements are kept in 'final_all' (``hci:replacedBy``), but only
    the same-type one in 'resolved_all' (``hci:resolvedTo``), so a conclusion never resolves to a finding
    (DECISIONS D13).
    """
    repl = dict(zip(t["id"], t["replacement_ids"], strict=True))
    retired = dict(zip(t["id"], t["retired"], strict=True))
    stats: Counter[str] = Counter()

    def follow(cid: str, first: str) -> str | None:
        seen, cur, hops = {cid}, first, 0
        while True:
            if cur not in repl:
                stats["replacement_id_missing_from_table"] += 1
                return None
            hops += 1
            if cur in seen:
                stats["cycle"] += 1
                return None
            seen.add(cur)
            if not retired[cur]:
                stats[f"resolved_in_{hops}_hop"] += 1
                return cur
            nxt = repl[cur]
            if not nxt:
                stats["chain_dead_end"] += 1
                return None
            if len(nxt) > 1:
                stats["chain_branches"] += 1
            cur = nxt[0]

    final_all: dict[str, tuple[str, ...]] = {}
    for cid in t["id"]:
        if not retired[cid]:
            continue
        firsts = repl[cid]
        if not firsts:
            stats["no_replacement_given"] += 1
            final_all[cid] = ()
            continue
        if len(firsts) > 1:
            stats["multiple_replacements_given"] += 1
        got = [follow(cid, f) for f in firsts]
        final_all[cid] = tuple(dict.fromkeys(g for g in got if g))
    final = {cid: (v[0] if v else None) for cid, v in final_all.items()}
    ctype = dict(zip(t["id"], t["type"], strict=True))
    resolved_all: dict[str, tuple[str, ...]] = {}
    for cid, v in final_all.items():
        resolved_all[cid] = tuple(f for f in v if ctype[f] == ctype[cid])
        if len(resolved_all[cid]) < len(v):
            stats["replacement_of_other_code_type"] += len(v) - len(resolved_all[cid])
    return {"final": final, "final_all": final_all, "resolved_all": resolved_all, "stats": dict(stats)}


def resolved_id(t: pd.DataFrame) -> dict[str, str | None]:
    """id -> the id to use for analysis: itself when active, first final replacement when retired (or None)."""
    fin = resolve_retired(t)["final"]
    return {cid: (fin.get(cid) if ret else cid) for cid, ret in zip(t["id"], t["retired"], strict=True)}


def resolved_ids(t: pd.DataFrame) -> dict[str, tuple[str, ...]]:
    """id -> every id to use for analysis: (itself,) when active, all final replacements when retired."""
    fin = resolve_retired(t)["final_all"]
    return {
        cid: (fin.get(cid, ()) if ret else (cid,)) for cid, ret in zip(t["id"], t["retired"], strict=True)
    }


def imdrf_parent(code: str) -> str | None:
    return code[:-2] if code and len(code) > 3 else None


def imdrf_level1(code: str) -> str:
    return code[:3]
