"""Rebuild the hub (called by ``scripts/run_all.sh`` after the sources, or by hand on the VM).

    python hub/build.py --mode full|update [--no-load] [--from-raw <run-id>] [--skip search,details]

One run = ``$DRKG_ROOT/hub/{raw,out,runs}/<run-id>/``:
  1. category_year  FDA (FRINK) + paper candidates (:3031) + new-source exports -> table + RDF summary
  2. details        per-product-code lists for the web pages (recalls, clearances, devices, papers, ...)
  3. search         SQLite FTS5 index (hub.sqlite)
  4. checks         table invariants (unique keys, zero vs missing) -> validation.json
  5. load           RDF summary -> :3040 dataset ``hub`` (only if checks passed; ``--no-load`` skips)
  6. latest         ``hub/latest`` -> ``out/<run-id>`` (what the web app and MCP server read)
``update`` and ``full`` do the same work: the whole hub rebuilds in a few minutes from read-only queries.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.manifest import Manifest, new_run_id, write_json_atomic  # noqa: E402
from common.sparql import SparqlClient  # noqa: E402
from hub import config  # noqa: E402
from hub.category_year import build as cy  # noqa: E402

OPTIONAL_STEPS = {"details": "hub.details", "search": "hub.search.build_index"}


def check_table(df, groups) -> dict:
    """Invariants every build must satisfy (ladder steps 1-3 for a derived table)."""
    import pandas as pd

    res = {}
    res["unique_keys"] = not df.duplicated(["product_code", "year"]).any()
    res["codes_well_formed"] = bool(df["product_code"].str.fullmatch(r"[A-Z]{3}").all())
    bad = {}
    for g in groups:
        flag = df[f"cov_{g.name}"]
        for m in g.measures:
            c = df[m.column]
            uncovered_with_value = int((~flag & c.notna()).sum())
            # blank_ok measures may be blank where covered (undefined, not 0); counts may not
            covered_missing = (
                int((flag & c.isna()).sum()) if pd.api.types.is_numeric_dtype(c) and not m.blank_ok else 0
            )
            if uncovered_with_value or covered_missing:
                bad[m.column] = {
                    "uncovered_with_value": uncovered_with_value,
                    "covered_but_missing": covered_missing,
                }
    res["zero_vs_missing_consistent"] = not bad
    res["zero_vs_missing_violations"] = bad
    nums = df[[m.column for g in groups for m in g.measures]].select_dtypes("number")
    res["no_negative_counts"] = bool((nums.fillna(0) >= 0).all().all())
    res["passed"] = all(v for v in res.values() if isinstance(v, bool))
    return res


def point_latest(hub_root: Path, run_id: str) -> None:
    link = hub_root / "latest"
    tmp = hub_root / "latest.swap"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(Path("out") / run_id)
    os.replace(tmp, link)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="hub/build.py")
    ap.add_argument("--mode", choices=["full", "update"], default="update")
    ap.add_argument("--no-load", action="store_true")
    ap.add_argument(
        "--from-raw", metavar="RUN_ID", help="reuse raw query results of an earlier run (offline)"
    )
    ap.add_argument("--skip", default="", help="comma list of optional steps to skip: details,search")
    ap.add_argument("--hub-root", type=Path, default=config.HUB_ROOT)
    a = ap.parse_args(argv)

    run_id = new_run_id()
    root = a.hub_root
    raw_dir, out_dir, run_dir = (root / d / run_id for d in ("raw", "out", "runs"))
    for d in (raw_dir, out_dir, run_dir):
        d.mkdir(parents=True, exist_ok=True)
    man = Manifest(run_dir, source="hub", mode=a.mode)
    skip = {s for s in a.skip.split(",") if s}
    timings = {}

    t0 = time.monotonic()
    if a.from_raw:
        frames = cy.load_raw(root / "raw" / a.from_raw)
        man.step("fetch", "skipped", reused_raw=a.from_raw)
    else:
        frames = cy.fetch_raw(
            raw_dir, SparqlClient(config.FRINK, timeout=300), SparqlClient(config.LEGACY, timeout=600)
        )
        for p in sorted(raw_dir.glob("*.csv")):
            man.add_input(p, url=config.FRINK if p.stem != "papers" else config.LEGACY)
        man.step("fetch", "ok")
    df, groups, info = cy.assemble(frames)
    dim = cy.product_dimension(frames["product_codes"], df, set(frames["tplc_codes"]["code"]))
    summary = cy.write_outputs(df, groups, info, dim, out_dir, run_id)
    timings["category_year"] = round(time.monotonic() - t0, 1)
    man.set_count("category_year_rows", summary["rows"])
    man.set_count("rdf_triples", summary["rdf"]["triples"])
    for s in info["sources"]:
        if s.get("path"):
            man.add_input(s["path"], validated=s["validated"])
    man.step("category_year", "ok", seconds=timings["category_year"])

    for step, module in OPTIONAL_STEPS.items():
        if step in skip:
            man.step(step, "skipped")
            continue
        try:
            mod = importlib.import_module(module)
        except ModuleNotFoundError:
            man.step(step, "skipped", reason="not implemented yet")
            continue
        t = time.monotonic()
        res = mod.run(
            out_dir=out_dir,
            raw_dir=raw_dir,
            frames=frames,
            table=df,
            dim=dim,
            reuse_raw=a.from_raw,
            hub_root=root,
        )
        timings[step] = round(time.monotonic() - t, 1)
        man.step(step, "ok", seconds=timings[step], **(res or {}))

    checks = check_table(df, groups)
    write_json_atomic(run_dir / "validation.json", checks)
    man.set_tests(checks)
    if not checks["passed"]:
        man.step("checks", "failed")
        man.save()
        print(json.dumps(checks, indent=1))
        return 1
    man.step("checks", "ok")

    if a.no_load:
        man.step("load", "skipped")
    else:
        from common import fuseki

        res = fuseki.load("hub", out_dir, run_id)
        man.step("load", "ok", **{k: v for k, v in res.items() if k != "cmd"})
    point_latest(root, run_id)
    man.step("latest", "ok", target=f"out/{run_id}")
    man.data["timings"] = timings
    man.save()
    print(json.dumps({"run_id": run_id, "rows": summary["rows"], "timings": timings}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
