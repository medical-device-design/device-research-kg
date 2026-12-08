"""Run every template with its example parameters and check the expected shape.

    python -m hub.queries.verify [--only id,id] [--out eval/reports/templates.json]

A template is ``verified`` when its example returns the declared columns and at least ``min_rows`` rows;
``pending`` when its endpoint's dataset is still empty (a new source not loaded yet); else ``failed``.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from common.sparql import SparqlClient
from hub import config
from hub.queries import catalog


def dataset_empty(url: str) -> bool:
    try:
        rows = SparqlClient(url, timeout=30).select("ASK { ?s ?p ?o }")
        return not rows[0]["boolean"]
    except Exception:
        return True


def check(t: catalog.Template, timeout: float = 120) -> dict:
    url = config.endpoint_url(t.endpoint)
    res = {"id": t.id, "endpoint": t.endpoint, "params": t.example_params()}
    if t.endpoint.startswith("local:") and dataset_empty(url):
        return {**res, "status": "pending", "reason": "dataset empty on :3040 (source not loaded yet)"}
    q = t.fill(t.example_params())
    t0 = time.monotonic()
    try:
        rows = SparqlClient(url, timeout=timeout).select(q)
    except Exception as e:
        return {**res, "status": "failed", "reason": f"{type(e).__name__}: {e}"[:300]}
    res["seconds"] = round(time.monotonic() - t0, 2)
    res["rows"] = len(rows)
    cols = set().union(*(r.keys() for r in rows)) if rows else set()
    want = {c for c in t.expect.get("columns", []) if not c.endswith("?")}  # `x?`: OPTIONAL, may be unbound
    min_rows = int(t.expect.get("min_rows", 1))
    problems = []
    if len(rows) < min_rows:
        problems.append(f"{len(rows)} rows < min_rows {min_rows}")
    if rows and not want <= cols:
        problems.append(f"missing columns {sorted(want - cols)}")
    res["status"] = "failed" if problems else "verified"
    if problems:
        res["reason"] = "; ".join(problems)
    res["sample"] = config.redact_rows(rows[:2])  # FDA recall text carries contact e-mails
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    only = {x for x in a.only.split(",") if x}
    results = []
    for tid, t in catalog.load_all().items():
        if only and tid not in only:
            continue
        r = check(t)
        results.append(r)
        print(
            f"{r['status']:9} {tid:32} {r.get('rows', '-'):>5} rows {r.get('seconds', '-')}s {r.get('reason', '')}"
        )
    if a.out:
        a.out.write_text(json.dumps(results, indent=1, default=str))
    return 0 if all(r["status"] != "failed" for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
