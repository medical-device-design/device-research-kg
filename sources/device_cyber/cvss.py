"""CVSS v3.0 / v3.1 base score from a vector string (FIRST specification, section 7 and Appendix A).

Used by validate.py to check that every published base score agrees with its vector, and that the
severity label agrees with the score. Independent of the CSAF parser: it only reads the vector text.
"""

from __future__ import annotations

import math
import re
from decimal import Decimal

VECTOR_RE = re.compile(r"^CVSS:3\.[01](/[A-Z]{1,2}:[A-Z])+$")
AV = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}
AC = {"L": 0.77, "H": 0.44}
PR_U = {"N": 0.85, "L": 0.62, "H": 0.27}
PR_C = {"N": 0.85, "L": 0.68, "H": 0.5}
UI = {"N": 0.85, "R": 0.62}
CIA = {"H": 0.56, "L": 0.22, "N": 0.0}
BASE = ("AV", "AC", "PR", "UI", "S", "C", "I", "A")


def parse(vector: str) -> tuple[str, dict[str, str]]:
    if not VECTOR_RE.match(vector or ""):
        raise ValueError(f"not a CVSS 3.x vector: {vector!r}")
    head, *parts = vector.split("/")
    m = dict(p.split(":", 1) for p in parts)
    missing = [k for k in BASE if k not in m]
    if missing:
        raise ValueError(f"vector lacks base metrics {missing}: {vector}")
    return head.split(":")[1], m


def _roundup_31(x: float) -> float:
    i = round(x * 100000)
    return i / 100000.0 if i % 10000 == 0 else (math.floor(i / 10000) + 1) / 10.0


def _roundup_30(x: float) -> float:
    return math.ceil(x * 10) / 10.0


def base_score(vector: str) -> Decimal:
    version, m = parse(vector)
    changed = m["S"] == "C"
    iss = 1 - (1 - CIA[m["C"]]) * (1 - CIA[m["I"]]) * (1 - CIA[m["A"]])
    impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15 if changed else 6.42 * iss
    pr = (PR_C if changed else PR_U)[m["PR"]]
    expl = 8.22 * AV[m["AV"]] * AC[m["AC"]] * pr * UI[m["UI"]]
    roundup = _roundup_31 if version == "3.1" else _roundup_30
    if impact <= 0:
        s = 0.0
    elif changed:
        s = roundup(min(1.08 * (impact + expl), 10))
    else:
        s = roundup(min(impact + expl, 10))
    return Decimal(str(s))


def severity(score: Decimal) -> str:
    """Qualitative rating (CVSS v3 specification, table 14)."""
    if score == 0:
        return "NONE"
    if score < 4:
        return "LOW"
    if score < 7:
        return "MEDIUM"
    if score < 9:
        return "HIGH"
    return "CRITICAL"
