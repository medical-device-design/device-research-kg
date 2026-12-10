"""Exploratory analysis of the downloaded PPR editions (ladder step 0). Runs after fetch, before transform.

Writes <run-dir>/eda_summary.json and prints a short report. Reads only the raw dir: editions.json and the
``pdftotext -layout`` renderings (parsed with method B, extract_layout.py). The narrative and the decisions
these numbers drove are in ../EDA.md and ../DECISIONS.md. Non-fatal in run.sh.

Per edition: pages, page kinds (detail / summary / study / other), report sections, detail pages, row labels,
model numbers, table types with row counts, blank (not printed) count cells, footnote markers (dagger rows,
'*' connector notes), header vocabulary (layout changes: header spellings, 'LEAD MALFUNCTIONS', denominators
'REGISTERED' vs 'SALES', interval labels).
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from sources.crm_performance import extract_layout as B  # noqa: E402
from sources.crm_performance import models  # noqa: E402
from sources.crm_performance.common_args import EXIT_OK, parse_args  # noqa: E402


def summarise_edition(key: str, text: str) -> dict:
    cells, pages, errors = B.extract_text(text, key)
    raw_pages = text.rstrip("\f").split("\f")
    kinds = Counter(p["kind"] or "other" for p in pages)
    sections = Counter(p["section"] for p in pages if p["kind"])
    tables = Counter()
    rows_per_table: dict[str, set] = defaultdict(set)
    labels, model_nums, bad_labels = set(), set(), []
    daggers = Counter()
    for c in cells:
        rows_per_table[c["table"]].add((c["page"], c["row"], str(c["dagger"])))
        tables[c["table"]] += 1
        labels.add(c["row"])
        if c["dagger"] not in ("", False, "False"):
            daggers[str(c["dagger"])] += 1
    for lab in labels:
        try:
            model_nums.update(models.expand(lab))
        except ValueError:
            bad_labels.append(lab)
    # blanks: a count field other rows of the same summary table print but this row does not
    blanks = 0
    tabs = defaultdict(lambda: defaultdict(set))
    for c in cells:
        if c["field"].endswith(".qty") and c["table"] != "detail":
            tabs[(c["page"], c["table"])][c["row"]].add(c["field"])
    for rows in tabs.values():
        u = set().union(*rows.values())
        blanks += sum(len(u - fs) for fs in rows.values())
    head = Counter()
    for t in raw_pages:
        for pat, name in ((r"LEAD MALFUNCTIONS", "header 'LEAD MALFUNCTIONS'"), (r"WORLDWIDE\s*\n.*SALES|SALES", "denominator SALES"),
                          (r"REGISTERED", "denominator REGISTERED"), (r"AT \d+ MONTHS?", "interval 'AT n MONTHS'"),
                          (r"ACTIVELY MONITORED STUDY", "study pages"), (r"^\*[A-Z]", "'*' footnote"),
                          (r"†", "dagger footnote"), (r"ADVISORY POPULATION", "advisory population page")):  # fmt: skip
            if re.search(pat, t, re.M):
                head[name] += 1
    return {
        "pages": len(raw_pages),
        "page_kinds": dict(kinds),
        "sections": dict(sorted(sections.items())),
        "detail_pages": kinds.get("detail", 0),
        "row_labels": len(labels),
        "model_numbers": len(model_nums),
        "unexpandable_labels": sorted(bad_labels),
        "cells": len(cells),
        "cells_per_table": dict(sorted(tables.items())),
        "rows_per_table": {t: len(v) for t, v in sorted(rows_per_table.items())},
        "blank_count_cells_in_summary_tables": blanks,
        "dagger_rows": dict(daggers),
        "layout_markers_pages": dict(sorted(head.items())),
        "parser_b_errors": len(errors),
        "models": sorted(model_nums),
    }


def main() -> int:
    a = parse_args("crm_performance EDA")
    eds = json.loads((a.raw_dir / "editions.json").read_text())["editions"]
    out = {"editions_listed": len(eds), "editions_in_scope": [], "per_edition": {}, "out_of_scope": []}
    for e in sorted(eds, key=lambda e: (e["year"], e["number"])):
        if not e.get("in_scope"):
            out["out_of_scope"].append({"key": e["key"], "pages": e.get("pages"), "status": e.get("status")})
            continue
        p = a.raw_dir / "text" / f"{e['key']}.layout.txt"
        if not p.exists():
            continue
        s = summarise_edition(e["key"], p.read_text(encoding="utf-8"))
        out["editions_in_scope"].append(e["key"])
        out["per_edition"][e["key"]] = s
    keys = out["editions_in_scope"]
    allm = [set(out["per_edition"][k]["models"]) for k in keys]
    out["models_total"] = len(set().union(*allm)) if allm else 0
    out["models_added"] = {k: sorted(allm[i] - allm[i - 1]) for i, k in enumerate(keys) if i}
    out["models_dropped"] = {k: sorted(allm[i - 1] - allm[i]) for i, k in enumerate(keys) if i}
    for k in keys:
        out["per_edition"][k].pop("models")
    (a.run_dir / "eda_summary.json").write_text(json.dumps(out, indent=1, sort_keys=True), encoding="utf-8")
    print(f"[crm_performance eda] {len(keys)} editions in scope, {out['models_total']} model numbers")
    for k in keys:
        s = out["per_edition"][k]
        print(f"  {k}: {s['pages']} pages, {s['detail_pages']} detail, {s['model_numbers']} models, {s['cells']} cells, "
              f"{s['blank_count_cells_in_summary_tables']} blank counts")  # fmt: skip
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
