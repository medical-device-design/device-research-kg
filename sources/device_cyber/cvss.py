"""CVSS base scores from vector strings (FIRST specifications), for validate.py.

* v3.0 / v3.1: base score recomputed (v3.1 spec section 7 and Appendix A).
* v2.0: base score recomputed (v2 guide, section 3.2.1).
* v4.0: the vector is checked (prefix, every base metric present with an allowed value) but the score is
  not recomputed: CVSS 4.0 scores come from a lookup table of 270 MacroVectors plus interpolation, which
  we do not reimplement. The score must still be in 0-10 and agree with its severity band.

Used to check that every published base score agrees with its vector, and that the severity label agrees
with the score. Independent of the CSAF parser: it only reads the vector text.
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


V2_RE = re.compile(r"^\(?AV:[LAN]/AC:[HML]/Au:[MSN]/C:[NPC]/I:[NPC]/A:[NPC](/[A-Za-z]{1,3}:[A-Z]{1,3})*\)?$")
V2_AV = {"L": 0.395, "A": 0.646, "N": 1.0}
V2_AC = {"H": 0.35, "M": 0.61, "L": 0.71}
V2_AU = {"M": 0.45, "S": 0.56, "N": 0.704}
V2_CIA = {"N": 0.0, "P": 0.275, "C": 0.660}
V4_RE = re.compile(r"^CVSS:4\.0(/[A-Z]{1,3}:[A-Z])+$")
V4_BASE = {"AV": "NALP", "AC": "LH", "AT": "NP", "PR": "NLH", "UI": "NPA",
           "VC": "HLN", "VI": "HLN", "VA": "HLN", "SC": "HLN", "SI": "HLN", "SA": "HLN"}  # fmt: skip


def vector_version(vector: str | None) -> str | None:
    """'2.0', '3.0', '3.1' or '4.0' from the vector text alone; None if it is none of these."""
    v = vector or ""
    if VECTOR_RE.match(v):
        return v[5:8]
    if V4_RE.match(v):
        return "4.0"
    if V2_RE.match(v):
        return "2.0"
    return None


def base_score_v2(vector: str) -> Decimal:
    if not V2_RE.match(vector or ""):
        raise ValueError(f"not a CVSS 2.0 vector: {vector!r}")
    m = dict(p.split(":", 1) for p in vector.strip("()").split("/"))
    impact = 10.41 * (1 - (1 - V2_CIA[m["C"]]) * (1 - V2_CIA[m["I"]]) * (1 - V2_CIA[m["A"]]))
    expl = 20 * V2_AV[m["AV"]] * V2_AC[m["AC"]] * V2_AU[m["Au"]]
    f = 0 if impact == 0 else 1.176
    raw = ((0.6 * impact) + (0.4 * expl) - 1.5) * f
    return Decimal(repr(round(raw, 6))).quantize(Decimal("0.1"), rounding="ROUND_HALF_UP")


def check_v4(vector: str) -> None:
    """Raise ValueError unless the vector is CVSS 4.0 with every base metric present and allowed."""
    if not V4_RE.match(vector or ""):
        raise ValueError(f"not a CVSS 4.0 vector: {vector!r}")
    m = dict(p.split(":", 1) for p in vector.split("/")[1:])
    bad = [k for k, ok in V4_BASE.items() if m.get(k) is None or m[k] not in ok]
    if bad:
        raise ValueError(f"CVSS 4.0 vector lacks or misstates base metrics {bad}: {vector}")


def check(vector: str, version: str, score: Decimal) -> str | None:
    """None if the published (version, score) agree with the vector; else the reason they do not."""
    vv = vector_version(vector)
    if vv is None:
        return f"unrecognised CVSS vector {vector!r}"
    if vv != version:
        return f"cvssVersion {version} but vector is CVSS {vv}"
    try:
        if vv == "4.0":
            check_v4(vector)
            return None if Decimal(0) <= score <= Decimal(10) else f"score {score} outside 0-10"
        calc = base_score_v2(vector) if vv == "2.0" else base_score(vector)
    except ValueError as e:
        return str(e)
    return None if calc == score else f"published {score}, computed {calc}"


def severity_for(version: str, score: Decimal) -> str:
    """v3.x and v4.0 share the qualitative scale; v2.0 has LOW 0-3.9, MEDIUM 4-6.9, HIGH 7-10 (NVD)."""
    if version == "2.0":
        return "LOW" if score < 4 else "MEDIUM" if score < 7 else "HIGH"
    return severity(score)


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
