"""Raw side of the reconciliation, counted at validation time without the pipeline's code.

Until the hardening pass the raw numbers came from ``transform_stats.json``, i.e. from the transform's own
pandas dataframes and code-type mapping, so a parsing or mapping error would have been identical on both
sides (independent audit, validation weakness 6). This module recounts every number with the standard-library
reader in ``checks.rawread`` and the mapping tables restated in ``checks.trace``; it imports nothing from
``extract.py`` or ``transform.py``.

The keys equal those of ``validate.graph_counts`` (SPARQL on the built graph). Link counts come from
``pref_code_links.csv``, the matcher's declared output; that the graph holds exactly those links is
checked separately (validate step 3d).
"""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path

from sources.hc_incidents.checks import fault_sql, rawread
from sources.hc_incidents.checks.trace import CODE_PROPERTY

KEYS = (
    "incidents",
    "incident_device_pairs",
    "devices",
    "companies",
    "incident_company_pairs",
    "codes",
    "pref_codes",
    "deaths",
    "injuries",
    "links_accepted",
    "links_rejected",
    "assignments_total",
    "trade_name_values",
    "incident_devices_with_several_trade_names",
    "receipt_dates",
    "awareness_dates",
    "incident_dates",
    *(f"assign::{p}" for p, _ in CODE_PROPERTY.values()),
    *(f"fault::{lab}" for lab in fault_sql.LABELS),  # device-fault labels (D25), by the SQL re-implementation
    "fault_basis_links",
)


def raw_counts(
    extract_dir: str | Path, links_csv: str | Path, fault_mapping: str | Path = fault_sql.DEFAULT_MAPPING
) -> dict:
    """Every reconciled number, from the raw .dsv files (and the links table for the two link counts).

    Also returns, outside the compared keys, ``several_trade_names``: {(incident, device): sorted names} for
    every pair with more than one distinct trade name, so the graph's values can be compared one by one."""
    ex = Path(extract_dir)
    out: Counter = Counter()
    by_year: dict[str, Counter] = {
        "incidents_by_year": Counter(),
        "deaths_by_year": Counter(),
        "injuries_by_year": Counter(),
    }
    latest = max(d for d in (rawread.iso_date(r["RECEIPT_DT"]) for r in rawread.rows(ex, "INCIDENT")) if d)
    dropped: Counter = Counter()
    for r in rawread.rows(ex, "INCIDENT"):
        rd = rawread.iso_date(r["RECEIPT_DT"])
        y = r["RECEIPT_DT"][:4]
        out["incidents"] += 1
        by_year["incidents_by_year"][y] += 1
        out["receipt_dates"] += rd is not None
        sev = r["HAZARD_SEVERITY_CODE_E"]
        if sev == "DEATH":
            out["deaths"] += 1
            by_year["deaths_by_year"][y] += 1
        elif sev == "INJURY":
            out["injuries"] += 1
            by_year["injuries_by_year"][y] += 1
        for col, key in (("INC_AWARE_DT", "awareness_dates"), ("INCIDENT_DT", "incident_dates")):
            if not r[col]:
                continue
            d = rawread.iso_date(r[col])
            if d is None:
                dropped[f"{col}_invalid"] += 1
            elif d > latest:
                dropped[f"{col}_after_extract"] += 1
            else:
                out[key] += 1

    names: dict[tuple[str, str], list[str]] = defaultdict(list)
    devices = set()
    for r in rawread.rows(ex, "INCIDENT_DEVICE"):
        k = (r["INCIDENT_ID"], r["DEVICE_ID"])
        devices.add(r["DEVICE_ID"])
        lst = names[k]
        if r["TRADE_NAME"] and r["TRADE_NAME"] not in lst:
            lst.append(r["TRADE_NAME"])
    out["incident_device_pairs"] = len(names)
    out["devices"] = len(devices)
    out["trade_name_values"] = sum(len(v) for v in names.values())
    several = {k: sorted(v) for k, v in names.items() if len(v) > 1}
    out["incident_devices_with_several_trade_names"] = len(several)

    comp_pairs, companies = set(), set()
    for r in rawread.rows(ex, "INCIDENT_COMPANY"):
        comp_pairs.add((r["INCIDENT_ID"], r["COMPANY_ID"]))
        companies.add(r["COMPANY_ID"])
    out["incident_company_pairs"] = len(comp_pairs)
    out["companies"] = len(companies)

    ctype = {r["PATIENT_DEV_CD"]: r["CODE_TYPE_E"] for r in rawread.rows(ex, "PATIENT_DEVICE_CODE_TABLE")}
    out["codes"] = len(ctype)
    out["pref_codes"] = len({r["PREF_NAME_CODE"] for r in rawread.rows(ex, "PREF_NAME_CODE_TABLE")})
    assigned: set[str] = set()  # the graph is a set: a repeated (incident, code) row is one triple
    for r in rawread.rows(ex, "INCIDENT_PATIENT_DEVICE_CODE"):
        k = f"{r['INCIDENT_ID']}|{r['PATIENT_DEV_CD']}"
        if k in assigned:
            continue
        assigned.add(k)
        out[f"assign::{CODE_PROPERTY[ctype[r['PATIENT_DEV_CD']]][0]}"] += 1
    out["assignments_total"] = len(assigned)

    with open(links_csv, encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            if r["linked"] == "True":
                out["links_accepted"] += 1
            elif r["fda_code"]:
                out["links_rejected"] += 1

    fl = fault_sql.raw_labels(ex, Path(fault_mapping))
    for lab, _, basis in fl["labels"].values():
        out[f"fault::{lab}"] += 1
        out["fault_basis_links"] += len(basis)

    res = {k: int(out[k]) for k in KEYS}
    res.update({k: dict(sorted(v.items())) for k, v in by_year.items()})
    return {
        "counts": res,
        "several_trade_names": several,
        "dates_dropped": dict(dropped),
        "latest_receipt_date": latest.isoformat(),
        "fault_labels": fl["labels"],
        "fault_unmapped": fl["unmapped"],
    }
