"""Independent raw-side numbers for validate.py: ONE pass over the CMS research CSVs with the stdlib
``csv`` module. Nothing is imported from records.py / transform.py (column names are found in each
file's own header, device rows by the literal types below, PDI / NCT rules from record_trace.py which
re-states DECISIONS.md separately).

Returns per-year rows / mentions / dollars, every PDI status, entity sets (manufacturer ids, CCNs,
(CCN, CMS hospital id) pairs, NCTs, usable lookup ids), the value counts of the device-type columns,
and - in memory only, never written - personal values for the privacy scan (NPIs, full names, street
addresses) and each record's own people (for the own-row name check).
"""

from __future__ import annotations

import csv
import re
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

import record_trace as T  # noqa: N812  (independent restatement of the rules)

# Every value CMS uses in Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_N (EDA §4). A new value
# fails validation until someone decides whether it is a device.
KNOWN_TYPES = {"device", "medical supply", "drug", "biological"}
DEVICE = {"device", "medical supply"}
TYPE_RE = re.compile(r"^Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_(\d)$")
PEOPLE_RE = re.compile(r"^(Covered_Recipient|Principal_Investigator_\d)_(First|Middle|Last)_Name$")
NPI_RE = re.compile(r"(^Covered_Recipient_NPI$|^Principal_Investigator_\d_NPI$)")
STREET_RE = re.compile(r"Street_Address_Line\d$")


def _col(header: list[str], name: str) -> int | None:
    try:
        return header.index(name)
    except ValueError:
        return None


def scan(raw_files: dict[str, Path], keep_people: bool = True) -> dict:
    csv.field_size_limit(sys.maxsize)
    per_year: dict[str, dict] = {}
    types: Counter = Counter()
    status: Counter = Counter()
    multi = no_product = 0
    mfrs: set[str] = set()
    mfr_names: set[str] = set()
    ccns: set[str] = set()
    hospital_ids: set[tuple[str, str]] = set()
    ncts: set[str] = set()
    usable: set[str] = set()
    npis: set[str] = set()
    full_names: set[str] = set()
    streets: set[str] = set()
    people_by_record: dict[str, list[tuple[str, str, str]]] = {}
    payer_by_record: dict[str, str] = {}  # rows with people: the paying company (sixth check)
    text_last: dict[str, set[str]] = {}  # study text -> surnames listed on its device rows
    nct_last: dict[str, set[str]] = {}
    text_ncts: dict[str, set[str]] = {}
    last_names: set[str] = set()  # D24 (c): every listed surname (memory only)
    hospital_names: set[str] = set()
    original_by_record: dict[str, str] = {}  # D28: Record_ID -> original study name (no NCT), normalised
    bad_amounts = 0
    for year, path in sorted(raw_files.items()):
        rows = mentions = pre = 0
        usd = Decimal(0)
        with open(path, newline="", encoding="utf-8") as fh:
            rd = csv.reader(fh)
            h = next(rd)
            slots = sorted(
                (int(m.group(1)), i) for i, c in enumerate(h) if (m := TYPE_RE.match(c))
            )  # (slot, column)
            pdi_i = {s: _col(h, f"Associated_Device_or_Medical_Supply_PDI_{s}") for s, _ in slots}
            name_i = {
                s: _col(h, f"Name_of_Drug_or_Biological_or_Device_or_Medical_Supply_{s}") for s, _ in slots
            }
            c_amt, c_pre = (
                _col(h, "Total_Amount_of_Payment_USDollars"),
                _col(h, "Preclinical_Research_Indicator"),
            )
            c_mfr = _col(h, "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID")
            c_mfr_name = _col(h, T.MFR_NAME)
            c_ccn, c_hid = _col(h, "Teaching_Hospital_CCN"), _col(h, "Teaching_Hospital_ID")
            c_hname = _col(h, "Teaching_Hospital_Name")
            c_nct, c_rid, c_study = (
                _col(h, "ClinicalTrials_Gov_Identifier"),
                _col(h, "Record_ID"),
                _col(h, "Name_of_Study"),
            )
            npi_cols = [i for i, c in enumerate(h) if NPI_RE.match(c)]
            street_cols = [i for i, c in enumerate(h) if STREET_RE.search(c)]
            people_cols: dict[str, dict[str, int]] = {}
            for i, c in enumerate(h):
                if m := PEOPLE_RE.match(c):
                    people_cols.setdefault(m.group(1), {})[m.group(2)] = i
            for r in rd:
                dev_slots = []
                for s, i in slots:
                    t = T.clean(r[i]).lower()
                    if t:
                        types[t] += 1
                    if t in DEVICE:
                        dev_slots.append(s)
                if not dev_slots:
                    continue
                rows += 1
                mentions += len(dev_slots)
                multi += len(dev_slots) >= 2
                try:
                    usd += Decimal(r[c_amt].strip())
                except InvalidOperation:
                    bad_amounts += 1
                pre += T.yn(r[c_pre]) is True
                mfrs.add(r[c_mfr].strip())
                if c_mfr_name is not None:
                    mfr_names.add(T.clean(r[c_mfr_name]))
                ccn = r[c_ccn].strip()
                if c_hname is not None:
                    hospital_names.add(T.clean(r[c_hname]))
                if ccn:
                    ccns.add(ccn)
                    if r[c_hid].strip():
                        hospital_ids.add((ccn, r[c_hid].strip()))
                nct = T.nct_of(r[c_nct])
                if nct:
                    ncts.add(nct)
                elif norm := T.original_study_norm(r[c_study]):
                    original_by_record[r[c_rid].strip()] = norm
                names_here = bool(T.clean(r[c_study]))
                for s in dev_slots:
                    st, di = T.pdi_status(r[pdi_i[s]])
                    status[st] += 1
                    if di:
                        usable.add(di)
                    nm = T.clean(r[name_i[s]])
                    names_here |= bool(nm)
                    if di is None and (not nm or T.PLACEHOLDERS.match(nm) or T.npi_shaped(nm)):
                        no_product += 1
                for i in npi_cols:
                    v = r[i].strip()
                    if re.fullmatch(r"\d{10}", v):
                        npis.add(v)
                for i in street_cols:
                    v = T.clean(r[i])
                    if len(v) >= 8 and re.search(r"\d", v):
                        streets.add(v.casefold())
                people = []
                for cols in people_cols.values():
                    first, mid, last = (
                        T.clean(r[cols[k]]) if k in cols else "" for k in ("First", "Middle", "Last")
                    )
                    if len(first) >= 2 and len(last) >= 2:
                        last_names.add(last)
                        people.append((first, mid, last))
                        full_names.add(f"{first} {last}".casefold())
                        full_names.add(f"{last}, {first}".casefold())
                if keep_people and people and names_here:
                    people_by_record[r[c_rid].strip()] = people
                    if c_mfr_name is not None:
                        payer_by_record[r[c_rid].strip()] = r[c_mfr_name]
                if keep_people and (key := T.study_text_key(r[c_study])):
                    text_last.setdefault(key, set()).update(p[2] for p in people)
                    if nct:
                        text_ncts.setdefault(key, set()).add(nct)
                if keep_people and nct and people:
                    nct_last.setdefault(nct, set()).update(p[2] for p in people)
        per_year[year] = {"rows": rows, "mentions": mentions, "usd": str(usd), "preclinical": pre}
    return {
        "per_year": per_year,
        "type_values": dict(types),
        "unknown_type_values": sorted(set(types) - KNOWN_TYPES),
        "unparseable_amounts": bad_amounts,
        "pdi_status": dict(status),
        "multi_device_rows": multi,
        "mentions_without_product": no_product,
        "manufacturers": mfrs,
        "manufacturer_names": mfr_names,
        "ccns": ccns,
        "hospital_ids": hospital_ids,
        "ncts": ncts,
        "usable_lookup_ids": usable,
        # personal values: memory only
        "npis": npis,
        "full_names": full_names,
        "streets": streets,
        "people_by_record": people_by_record,
        "payer_by_record": payer_by_record,
        "surname_words": T.surname_words(last_names) if keep_people else frozenset(),
        "first_name_words": frozenset(
            w
            for ps in people_by_record.values()
            for p in ps
            for w in T.LETTER_RUN.findall(p[0].casefold())
            if len(w) >= 2
        )
        if keep_people
        else frozenset(),
        "hospital_names": hospital_names,
        "study_original_by_record": original_by_record,
        # every device-row study text (normalised) -> surnames listed on rows with that text or its NCT
        "study_text_surnames": {
            k: v.union(*(nct_last.get(n, set()) for n in text_ncts.get(k, ()))) for k, v in text_last.items()
        },
    }
