"""Row labels -> model numbers and reporting populations.

A PPR row is labelled with one model ("CDHFA500Q"), a group reported together ("1699T/TC", "7170Q & 7171Q",
"1336T, 1342T, 1346T", "5356/5357/5256") or a detail page's population ("CD3357-40C (ADVISORY POPULATION)").
The same group is spelled differently across tables and editions, so a group is identified by its sorted set
of expanded model numbers, never by its label.

Expansion of an abbreviated member: letters only ("TC" after "1699T") replace the trailing letters of the
first member; anything else is a full model number. The result is checked: every member must look like a
model number (letters/digits, optional "-NN" suffix), otherwise ``expand`` raises.
"""

from __future__ import annotations

import re

MODEL_RE = re.compile(r"^(?:[A-Z]{1,5}-?)?\d{2,5}[A-Z]{0,4}(?:-\d{2}[A-Z]{0,2})?$|^SP0\d$")
POP_RE = re.compile(r"\s*\((NON-)?(?:BATTERY\s+)?ADVISORY POPULATION\)\s*$", re.IGNORECASE)


def split_population(label: str, dagger: bool | str = False) -> tuple[str, str]:
    """("CD3357-40C (ADVISORY POPULATION)", False) -> ("CD3357-40C", "advisory").

    population: "advisory" (detail page of the advisory population, or a summary row marked †; extractor
    dagger value True or 'battery'), "non_advisory" (detail page of the rest; dagger 'non-battery'), "all" (an
    ordinary row). A plain summary row of a model that also has a † row is the non-advisory population (checked
    on 2025-2 CD3365-40Q: plain row 16,839 = the non-battery detail page); assemble.py applies that rule."""
    m = POP_RE.search(label)
    if m:
        return label[: m.start()].strip(), "non_advisory" if m.group(1) else "advisory"
    d = str(dagger)
    if d in ("True", "true", "1", "battery"):
        return label.strip(), "advisory"
    if d == "non-battery":
        return label.strip(), "non_advisory"
    return label.strip(), "all"


def expand(label: str) -> list[str]:
    """ "1699T/TC" -> ["1699T", "1699TC"]; "1336T, 1342T & 1346T" -> 3 models. Order as printed."""
    base, _pop = split_population(label)
    parts = [p.strip() for p in re.split(r"\s*(?:/|&|,)\s*", base) if p.strip()]
    if not parts:
        raise ValueError(f"empty model label {label!r}")
    first = parts[0]
    out = [first]
    for p in parts[1:]:
        if p.isalpha() and len(p) < len(first):
            stem = re.sub(r"[A-Z]+$", "", first)
            out.append(stem + p)
        else:
            out.append(p)
    for m in out:
        if not MODEL_RE.match(m):
            raise ValueError(f"model label {label!r} expands to {m!r}, which is not a model number")
    if len(set(out)) != len(out):
        raise ValueError(f"model label {label!r} repeats a model: {out}")
    return out


def group_key(label: str) -> str:
    """Canonical identity of a reporting group: sorted expanded models joined by '+'."""
    return "+".join(sorted(expand(label)))
