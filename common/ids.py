"""Identifier validation and normalisation (validation ladder step 2)."""

from __future__ import annotations

import re
from datetime import date, datetime

NCT_RE = re.compile(r"^NCT\d{8}$")
CVE_RE = re.compile(r"^CVE-\d{4}-\d{4,}$")
CWE_RE = re.compile(r"^CWE-\d{1,5}$")
PRODUCT_CODE_RE = re.compile(r"^[A-Z]{3}$")
ICSMA_RE = re.compile(r"^ICSMA-\d{2}-\d{3}-\d{2}[A-Z]?$")
# Scientific notation produced when a spreadsheet re-saves a long number: 3.71E+11, 7.6E+13, 1E+12
EXCEL_MANGLED_RE = re.compile(r"^\s*[+-]?\d+(?:[.,]\d+)?[eE][+-]?\d+\s*$")


def gtin_check_digit(body: str) -> int:
    """GS1 mod-10 check digit for the digits *without* the check digit (any GTIN length)."""
    if not body or not body.isdigit():
        raise ValueError(f"GTIN body must be digits: {body!r}")
    total = 0
    for i, ch in enumerate(reversed(body)):
        total += int(ch) * (3 if i % 2 == 0 else 1)
    return (10 - total % 10) % 10


def is_valid_gtin(code: str) -> bool:
    """True for an 8/12/13/14-digit GTIN whose last digit is the correct GS1 check digit."""
    c = (code or "").strip()
    if not c.isdigit() or len(c) not in (8, 12, 13, 14):
        return False
    return gtin_check_digit(c[:-1]) == int(c[-1])


def normalize_gtin14(code: str, require_check_digit: bool = True) -> str | None:
    """Return the 14-digit GTIN (left-padded with zeros) or None if it is not a valid GTIN.

    Excel-mangled values (``3.71E+11``) return None: the digits are lost and must be quarantined.
    """
    c = (code or "").strip()
    if not c or is_excel_mangled(c) or not c.isdigit() or len(c) not in (8, 12, 13, 14):
        return None
    c14 = c.zfill(14)
    if require_check_digit and not is_valid_gtin(c14):
        return None
    return c14


def is_excel_mangled(value: object) -> bool:
    """True when a long numeric identifier was turned into scientific notation (e.g. ``3.71E+11``)."""
    return value is not None and bool(EXCEL_MANGLED_RE.match(str(value)))


def is_nct(value: str) -> bool:
    return bool(NCT_RE.match((value or "").strip()))


def normalize_nct(value: str) -> str | None:
    """Uppercase, strip spaces; return NCT######## or None."""
    v = re.sub(r"\s+", "", (value or "")).upper()
    return v if NCT_RE.match(v) else None


def is_cve(value: str) -> bool:
    return bool(CVE_RE.match((value or "").strip()))


def is_cwe(value: str) -> bool:
    return bool(CWE_RE.match((value or "").strip()))


def normalize_cwe(value: str | int) -> str | None:
    """``79``, ``cwe-79``, ``CWE-79`` -> ``CWE-79``; anything else -> None."""
    v = str(value or "").strip().upper()
    if v.isdigit():
        v = f"CWE-{int(v)}"
    return v if CWE_RE.match(v) else None


def is_product_code(value: str) -> bool:
    return bool(PRODUCT_CODE_RE.match((value or "").strip()))


def parse_date(
    value: str, formats: tuple[str, ...] = ("%Y-%m-%d", "%m/%d/%Y", "%Y%m%d", "%d-%b-%Y")
) -> date | None:
    """Parse a date in one of the given formats (ISO datetime prefixes accepted); None if unparseable."""
    v = (value or "").strip()
    if not v:
        return None
    if len(v) >= 10 and v[4] == "-" and v[7] == "-":
        v = v[:10]
    for fmt in formats:
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None
