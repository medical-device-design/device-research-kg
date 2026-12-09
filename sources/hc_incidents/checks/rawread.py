"""An independent reader for the raw Health Canada MDI extract (hardening checks only).

The hardening checks (record trace, category_year recount) must not share code with the pipeline they
check, otherwise a parsing bug would be reproduced on both sides and stay invisible. This module therefore
uses only the standard ``csv`` module (no pandas, nothing from ``extract.py`` or ``transform.py``) and
re-states the parsing rules from the Health Canada data dictionary and ``DECISIONS.md``:

* files are pipe-delimited, every text value quoted, UTF-8 with a byte-order mark (D1);
* values are compared after stripping surrounding white space (the pipeline does the same);
* code descriptions look like ``"A0401 - Break"``, ``"Broken part (Retired - use 11)"``,
  ``"Old (Retired)"`` or ``"D1401 - ... (Retired - use 8400 and 7691)"`` (D11, D13).

Rows are streamed so the full extract (2.3 M code assignments) never needs a DataFrame.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path

HEADERS = {
    "INCIDENT": [
        "INCIDENT_ID",
        "INCIDENT_TYPE_E",
        "INCIDENT_TYPE_F",
        "RECEIPT_DT",
        "SOURCE_OF_RECALL_E",
        "SOURCE_OF_RECALL_F",
        "HAZARD_SEVERITY_CODE_E",
        "HAZARD_SEVERITY_CODE_F",
        "INC_AWARE_DT",
        "MANDATORY_RPT",
        "INCIDENT_DT",
    ],
    "INCIDENT_DEVICE": [
        "INCIDENT_ID",
        "DEVICE_ID",
        "TRADE_NAME",
        "PREF_NAME_CODE",
        "RISK_CLASSIFICATION",
        "USAGE_CODE_TERM_E",
        "USAGE_CODE_TERM_F",
    ],
    "INCIDENT_COMPANY": [
        "INCIDENT_ID",
        "COMPANY_ID",
        "COMPANY_NAME",
        "ROLE_E",
        "ROLE_F",
        "SUBMITTER_FLAG_E",
        "SUBMITTER_FLAG_F",
    ],
    "INCIDENT_PATIENT_DEVICE_CODE": ["INCIDENT_ID", "PATIENT_DEV_CD"],
    "PATIENT_DEVICE_CODE_TABLE": ["PATIENT_DEV_CD", "DESC_E", "DESC_F", "CODE_TYPE_E", "CODE_TYPE_F"],
    "PREF_NAME_CODE_TABLE": ["PREF_NAME_CODE", "PREF_DESC_E", "PREF_DESC_F"],
}

# Columns the graph deliberately does not carry (French duplicates, D19; per-row company names are
# folded into one label per company, D10). Used to prove that dropped values stay out of the graph.
DROPPED = {
    "INCIDENT": ["INCIDENT_TYPE_F", "SOURCE_OF_RECALL_F", "HAZARD_SEVERITY_CODE_F"],
    "INCIDENT_DEVICE": ["USAGE_CODE_TERM_F"],
    "INCIDENT_COMPANY": ["ROLE_F", "SUBMITTER_FLAG_F"],
}


def rows(extract_dir: str | Path, name: str) -> Iterator[dict[str, str]]:
    """Stream one file as dicts of stripped strings; checks the header against the data dictionary."""
    path = Path(extract_dir) / f"{name}.dsv"
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rd = csv.reader(fh, delimiter="|", quotechar='"')
        header = next(rd)
        if header != HEADERS[name]:
            raise ValueError(f"{path.name}: unexpected header {header}")
        n = len(header)
        for i, rec in enumerate(rd, start=2):
            if len(rec) != n:
                raise ValueError(f"{path.name} line {i}: {len(rec)} fields, expected {n}")
            yield {k: v.strip() for k, v in zip(header, rec, strict=True)}


def iso_date(s: str) -> date | None:
    """A valid calendar date in YYYY-MM-DD form from 1900 on, else None. D3 drops impossible dates;
    the extract's are the years 0005, 0202 and 0222, which Python's date() would accept."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s or ""):
        return None
    y, m, d = (int(x) for x in s.split("-"))
    if y < 1900:
        return None
    try:
        return date(y, m, d)
    except ValueError:
        return None


_IMDRF = re.compile(r"^([A-G][0-9]{2}(?:[0-9]{2})*) - ")


def parse_code(desc: str) -> dict:
    """Split one DESC_E value: IMDRF code (or None), retired flag, listed replacement ids, term."""
    d = desc.strip()
    retired, repl = False, []
    low = d.lower()
    k = low.rfind("(retired")
    if k >= 0 and low.endswith(")"):
        inner = low[k + 1 : -1]  # "retired", "retired - use 11", "retired - use 8400 and 7691"
        rest = inner[len("retired") :].strip()
        if rest == "":
            retired = True
        elif rest.startswith("-") and rest[1:].strip().startswith("use"):
            ids = rest[1:].strip()[3:].replace(" and ", ",").split(",")
            ids = [x.strip() for x in ids]
            if ids and all(x.isdigit() for x in ids):
                retired, repl = True, ids
    m = _IMDRF.match(d)
    body = d[:k].strip() if retired else d  # the description without its "(Retired ...)" suffix
    mt = _IMDRF.match(body)
    term = body[mt.end() :].strip() if mt else body
    return {"imdrf": m.group(1) if m else None, "retired": retired, "replacements": repl, "term": term}


def code_table(extract_dir: str | Path) -> dict[str, dict]:
    """id -> {imdrf, retired, replacements, type, final: every resolved active replacement (replacedBy),
    resolved: the ones of the same code type (resolvedTo)}."""
    table: dict[str, dict] = {}
    for r in rows(extract_dir, "PATIENT_DEVICE_CODE_TABLE"):
        table[r["PATIENT_DEV_CD"]] = {**parse_code(r["DESC_E"]), "type": r["CODE_TYPE_E"]}

    def walk(start: str) -> str | None:
        cur, seen = start, set()
        while cur in table and cur not in seen:
            seen.add(cur)
            if not table[cur]["retired"]:
                return cur
            nxt = table[cur]["replacements"]
            if not nxt:
                return None
            cur = nxt[0]
        return None

    for cid, c in table.items():
        if c["retired"]:
            out: list[str] = []
            for r_ in c["replacements"]:
                f = walk(r_)
                if f and f not in out:
                    out.append(f)
            c["final"] = tuple(out)
        else:
            c["final"] = (cid,)
    for c in table.values():  # resolvedTo: only replacements of the same code type (D13)
        c["resolved"] = tuple(f for f in c["final"] if table[f]["type"] == c["type"])
    return table
