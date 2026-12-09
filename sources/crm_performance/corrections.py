"""Row-label corrections for source misprints, applied to merged cells before assembly.

``label_corrections.csv``: edition,page,table,printed_label,corrected_label,reason. Each row must match at
least one merged cell, otherwise it is stale and validation fails (the file cannot rot). A correction never
changes a value, only which model a printed row belongs to, and only with evidence written in ``reason``.
"""

from __future__ import annotations

import csv
from pathlib import Path

from sources.crm_performance import rules

HERE = Path(__file__).resolve().parent
LABEL_CORRECTIONS = HERE / "label_corrections.csv"


def load(path: Path | None = None) -> list[dict]:
    path = path or rules.path("label_corrections.csv")
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        if not r.get("reason", "").strip():
            raise ValueError(f"label correction without a reason: {r}")
    return rows


def apply(cells: list[dict], corrections: list[dict] | None = None) -> tuple[list[dict], dict]:
    """Returns (cells with corrected row labels, {applied: n, per_correction: [...], stale: [...]})."""
    corr = load() if corrections is None else corrections
    idx = {(r["edition"], int(r["page"]), r["table"], r["printed_label"]): r for r in corr}
    used: dict[tuple, int] = {k: 0 for k in idx}
    out = []
    for c in cells:
        k = (c["edition"], int(c["page"]), c["table"], c["row"])
        r = idx.get(k)
        if r is not None:
            used[k] += 1
            c = {
                **c,
                "row": r["corrected_label"],
                "row_as_printed": c["row"],
                "label_correction": r["reason"],
            }
        out.append(c)
    seen = {(c["edition"], int(c["page"])) for c in cells}
    stale = [
        dict(zip(("edition", "page", "table", "printed_label"), k, strict=True))
        for k, n in used.items()
        if n == 0 and (k[0], k[1]) in seen
    ]
    return out, {"applied": sum(used.values()), "rows": len(corr), "stale": stale}
