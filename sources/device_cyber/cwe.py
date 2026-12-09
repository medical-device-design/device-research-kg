"""Parse the MITRE CWE catalog (cwec_vX.Y.xml inside cwec_latest.xml.zip) and keep only the CWEs we
use plus all their ancestors (ChildOf in the Research view 1000; categories/views are kept when used
directly by an advisory, flagged by kind).

CWE content: (c) The MITRE Corporation, used under the CWE Terms of Use (attribution required).
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

RESEARCH_VIEW = "1000"
_WS = re.compile(r"\s+")


@dataclass
class CWE:
    id: str  # CWE-79
    name: str
    kind: str  # Weakness | Category | View
    abstraction: str | None = None  # Pillar | Class | Base | Variant | Compound
    status: str | None = None  # Stable | Draft | Incomplete | Deprecated | Obsolete
    description: str | None = None
    parents: list[str] = field(
        default_factory=list
    )  # ChildOf in view 1000 (Weakness) / Has_Member (Category)
    mitigations: list[tuple[str | None, str]] = field(default_factory=list)  # (phase(s), text)


def _text(el) -> str | None:
    if el is None:
        return None
    t = _WS.sub(" ", "".join(el.itertext())).strip()
    return t or None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_catalog(path: str | Path) -> tuple[dict[str, CWE], str | None]:
    """Return ({'CWE-79': CWE, ...}, catalog version). Accepts the .zip or the .xml."""
    p = Path(path)
    if p.suffix == ".zip":
        with zipfile.ZipFile(p) as z:
            name = next(n for n in z.namelist() if n.endswith(".xml"))
            with z.open(name) as fh:
                return _parse(fh)
    with open(p, "rb") as fh:
        return _parse(fh)


def _parse(fh) -> tuple[dict[str, CWE], str | None]:
    out: dict[str, CWE] = {}
    version = None
    for ev, el in ET.iterparse(fh, events=("start", "end")):
        tag = _local(el.tag)
        if ev == "start":
            if tag == "Weakness_Catalog":
                version = el.get("Version")
            continue
        if tag == "Weakness":
            c = CWE(
                id="CWE-" + el.get("ID"),
                name=el.get("Name"),
                kind="Weakness",
                abstraction=el.get("Abstraction"),
                status=el.get("Status"),
            )
            for ch in el:
                t = _local(ch.tag)
                if t == "Description":
                    c.description = _text(ch)
                elif t == "Related_Weaknesses":
                    for rw in ch:
                        if rw.get("Nature") == "ChildOf" and rw.get("View_ID") == RESEARCH_VIEW:
                            c.parents.append("CWE-" + rw.get("CWE_ID"))
                elif t == "Potential_Mitigations":
                    for mi in ch:
                        phases = [_text(x) for x in mi if _local(x.tag) == "Phase"]
                        desc = next((_text(x) for x in mi if _local(x.tag) == "Description"), None)
                        if desc:
                            c.mitigations.append(("; ".join(p for p in phases if p) or None, desc))
            out[c.id] = c
            el.clear()
        elif tag in ("Category", "Grouping"):  # CWE schema v8 (catalog 5.0) renamed Category -> Grouping
            c = CWE(id="CWE-" + el.get("ID"), name=el.get("Name"), kind="Category", status=el.get("Status"))
            for ch in el:
                if _local(ch.tag) == "Summary":
                    c.description = _text(ch)
            out[c.id] = c
            el.clear()
        elif tag == "View":
            out["CWE-" + el.get("ID")] = CWE(
                id="CWE-" + el.get("ID"), name=el.get("Name"), kind="View", status=el.get("Status")
            )
            el.clear()
    return out, version


def closure(catalog: dict[str, CWE], used: set[str]) -> tuple[set[str], set[str]]:
    """(kept ids = used + ancestors in view 1000, used ids missing from the catalog)."""
    keep: set[str] = set()
    missing = set()
    stack = list(used)
    while stack:
        c = stack.pop()
        if c in keep:
            continue
        if c not in catalog:
            missing.add(c)
            continue
        keep.add(c)
        stack.extend(catalog[c].parents)
    return keep, missing
