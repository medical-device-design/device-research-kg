"""Update-path drills on the real VM pipeline (scripts/run.sh open_payments update), one scenario per call.

  nothing_new : real CMS metastore, nothing changed -> fetch exits 3, run.sh reports "nothing new";
                latest, cursor and the :3040 graph are unchanged.
  one_year    : the committed cursor's `modified` date of ONE program year is rolled back, so that year
                looks changed upstream -> only that year is downloaded again (the others are hard-linked),
                then rebuild, validate, load into :3040, commit cursor. The re-downloaded file is the same
                CMS file, so the loaded graph must have exactly the same triple count as before.
  raw_changed : a local copy of the CMS metastore points ONE year (default the earliest, PY2021: the first
                row of q01) at a copy of its CSV without every 100th device row, as a CMS refresh would
                change it. The gate's exact competency values are computed from that run's own raw CSVs,
                so validation must PASS with the new numbers. Run with --no-load: :3040, latest and the
                cursor are restored to what they were (the changed data is never served).
  corrupt     : a local copy of the CMS metastore points ONE year at a truncated copy of its CSV (first
                half of the records) -> transform runs, validation fails (truncation guard), nothing is
                loaded; latest, cursor and :3040 keep serving the previous good load.

Every scenario writes <scratch>/<scenario>.json with before/after evidence. Run the heavy ones under
``flock $DRKG_ROOT/heavy.lock``. The cursor is backed up first and restored if a scenario fails midway.
    python update_drill.py --scenario one_year --year 2025 --scratch <dir>
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests

HERE = Path(__file__).parent
REPO = HERE.parents[1]
ROOT = Path(os.environ.get("DRKG_ROOT", "/srv/medical-device-kg/work/device-research-kg"))
SRC = ROOT / "open_payments"
ENDPOINT = os.environ.get("OP_DRILL_ENDPOINT", "http://localhost:3040/open_payments/sparql")
METASTORE = "https://openpaymentsdata.cms.gov/api/1/metastore/schemas/dataset/items"


def state() -> dict:
    q = "SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o }"
    r = requests.post(
        ENDPOINT, data={"query": q}, headers={"Accept": "application/sparql-results+json"}, timeout=600
    )
    r.raise_for_status()
    q01 = (HERE / "queries" / "q01_payments_by_year.rq").read_text()
    r2 = requests.post(
        ENDPOINT, data={"query": q01}, headers={"Accept": "application/sparql-results+json"}, timeout=600
    )
    r2.raise_for_status()
    cur = SRC / "cursor.json"
    return {
        "latest": Path(os.readlink(SRC / "latest")).name,
        "cursor_sha256": hashlib.sha256(cur.read_bytes()).hexdigest(),
        "triples_3040": int(r.json()["results"]["bindings"][0]["n"]["value"]),
        "q01_3040": [{k: v["value"] for k, v in b.items()} for b in r2.json()["results"]["bindings"]],
        "runs": sorted(p.name for p in (SRC / "runs").iterdir()),
    }


def run_sh(env: dict | None = None) -> tuple[int, str, str]:
    before = set((SRC / "runs").iterdir())
    time.sleep(1.1)
    r = subprocess.run(
        ["bash", str(REPO / "scripts" / "run.sh"), "open_payments", "update"],
        capture_output=True,
        text=True,
        env={**os.environ, **(env or {})},
        cwd=REPO,
    )
    new = sorted(set((SRC / "runs").iterdir()) - before)
    return r.returncode, (new[0].name if new else ""), r.stdout[-6000:] + r.stderr[-3000:]


def run_facts(run_id: str) -> dict:
    d = SRC / "runs" / run_id
    out = {"run_id": run_id}
    if (d / "manifest.json").exists():
        m = json.loads((d / "manifest.json").read_text())
        out["steps"] = {k: s["status"] for k, s in m.get("steps", {}).items()}
        out["changed_datasets"] = m.get("notes", {}).get("changed_datasets")
    if (d / "validation.json").exists():
        v = json.loads((d / "validation.json").read_text())
        out["validation_passed"] = v.get("passed")
        out["failed_checks"] = [
            {"name": c["name"], **{k: c[k] for k in ("relative_change", "rows") if k in c}}
            for s in v["steps"].values()
            for c in s["checks"]
            if c["status"] == "fail"
        ]
    raw = SRC / "raw" / run_id
    if (raw / "fetch_info.json").exists():
        info = json.loads((raw / "fetch_info.json").read_text())
        out["fetched"] = [e["key"] for e in info if not e.get("reused_from")]
        out["reused"] = [e["key"] for e in info if e.get("reused_from")]
    out["raw_files_left"] = sorted(p.name for p in raw.iterdir()) if raw.exists() else []
    od = SRC / "out" / run_id
    out["out_files"] = sorted(p.name for p in od.iterdir()) if od.exists() else []
    return out


def truncated_copy(src: Path, dest: Path) -> dict:
    csv.field_size_limit(sys.maxsize)
    with open(src, newline="", encoding="utf-8") as fh:
        n = sum(1 for _ in csv.reader(fh)) - 1
    keep = n // 2
    with open(src, newline="", encoding="utf-8") as fh, open(dest, "w", newline="", encoding="utf-8") as w:
        rd, wr = csv.reader(fh), csv.writer(w)
        wr.writerow(next(rd))
        for i, rec in enumerate(rd):
            if i >= keep:
                break
            wr.writerow(rec)
    return {"records_original": n, "records_kept": keep}


def changed_copy(src: Path, dest: Path, every: int = 100) -> dict:
    """Copy a research CSV without every <every>-th device row (a plausible upstream revision)."""
    csv.field_size_limit(sys.maxsize)
    kept = dropped = dev = 0
    with open(src, newline="", encoding="utf-8") as fh, open(dest, "w", newline="", encoding="utf-8") as w:
        rd, wr = csv.reader(fh), csv.writer(w)
        h = next(rd)
        wr.writerow(h)
        t_ix = [
            i
            for i, c in enumerate(h)
            if c.startswith("Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_")
        ]
        for rec in rd:
            if any(rec[i].strip().lower() in ("device", "medical supply") for i in t_ix):
                dev += 1
                if dev % every == 0:
                    dropped += 1
                    continue
            kept += 1
            wr.writerow(rec)
    return {"device_rows_original": dev, "device_rows_dropped": dropped, "records_kept": kept}


def fake_upstream(a, before: dict, evidence: dict, make) -> dict:
    """Local metastore copy whose research-<year> entry points at <scratch>/upstream/<file> made by make()."""
    items = requests.get(METASTORE, timeout=120).json()
    info = json.loads((SRC / "raw" / before["latest"] / "fetch_info.json").read_text())
    entry = next(e for e in info if e["key"] == f"research-{a.year}")
    bad = a.scratch / "upstream" / entry["file"]
    bad.parent.mkdir(exist_ok=True)
    evidence[a.scenario] = make(SRC / "raw" / before["latest"] / entry["file"], bad)
    for it in items:
        if it.get("identifier") == entry["cms_id"]:
            it["modified"] = "2099-01-01"
            it["distribution"][0]["downloadURL"] = f"file://{bad}"
    (a.scratch / "metastore.json").write_text(json.dumps(items))
    return {"OP_METASTORE": str(a.scratch / "metastore.json")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--scenario", choices=("nothing_new", "one_year", "raw_changed", "corrupt"), required=True
    )
    ap.add_argument("--year", default=None, help="default 2025 (one_year, corrupt) / 2021 (raw_changed)")
    ap.add_argument("--scratch", type=Path, required=True)
    a = ap.parse_args()
    a.year = a.year or ("2021" if a.scenario == "raw_changed" else "2025")
    a.scratch.mkdir(parents=True, exist_ok=True)
    backup = a.scratch / f"cursor.before-{a.scenario}.json"
    shutil.copyfile(SRC / "cursor.json", backup)
    before = state()
    evidence: dict = {"scenario": a.scenario, "before": before}
    env = None
    try:
        if a.scenario == "one_year":
            cur = json.loads((SRC / "cursor.json").read_text())
            key = f"research-{a.year}"
            evidence["rolled_back"] = {key: {"modified_was": cur["datasets"][key]["modified"]}}
            cur["datasets"][key]["modified"] = "2000-01-01"
            (SRC / "cursor.json").write_text(json.dumps(cur, indent=2, sort_keys=True))
        elif a.scenario == "corrupt":
            env = fake_upstream(a, before, evidence, truncated_copy)
        elif a.scenario == "raw_changed":
            env = {**fake_upstream(a, before, evidence, changed_copy), "DRKG_NO_LOAD": "1"}
            ch = evidence["raw_changed"]  # the last run validated these raw rows == the live CMS count
            env["OP_CMS_LIVE_OVERRIDE"] = json.dumps(
                {a.year: ch["device_rows_original"] - ch["device_rows_dropped"]}
            )
        t0 = time.monotonic()
        rc, run_id, tail = run_sh(env)
        evidence.update(
            {"exit_code": rc, "seconds": round(time.monotonic() - t0, 1), "log_tail": tail[-2500:]}
        )
        evidence["run"] = run_facts(run_id) if run_id else None
    finally:
        if a.scenario == "raw_changed" and Path(os.readlink(SRC / "latest")).name != before["latest"]:
            (SRC / "latest.tmp").unlink(missing_ok=True)
            os.symlink(f"runs/{before['latest']}", SRC / "latest.tmp")
            os.replace(
                SRC / "latest.tmp", SRC / "latest"
            )  # validated but never served: back to the last load
            evidence["latest_restored"] = before["latest"]
        cur_sha = hashlib.sha256((SRC / "cursor.json").read_bytes()).hexdigest()
        evidence["cursor_changed_by_run"] = cur_sha != before["cursor_sha256"]
        if a.scenario != "one_year" or evidence.get("exit_code") != 0:
            if evidence["cursor_changed_by_run"]:
                shutil.copyfile(backup, SRC / "cursor.json")
                evidence["cursor_restored_from_backup"] = True
        after = state()  # after any restore: what the next update will see
        evidence["after"] = after
    b, af = evidence["before"], evidence["after"]
    same_graph = af["triples_3040"] == b["triples_3040"] and af["q01_3040"] == b["q01_3040"]
    run = evidence.get("run") or {}
    if a.scenario == "nothing_new":
        ok = (
            evidence["exit_code"] == 0
            and run.get("steps", {}).get("fetch") == "nothing_new"
            and af["latest"] == b["latest"]
            and af["cursor_sha256"] == b["cursor_sha256"]
            and same_graph
            and not run.get("raw_files_left")
            and not run.get("out_files")
        )
    elif a.scenario == "one_year":
        ok = (
            evidence["exit_code"] == 0
            and run.get("changed_datasets") == [f"research-{a.year}"]
            and run.get("validation_passed") is True
            and run.get("steps", {}).get("load") == "ok"
            and af["latest"] == run.get("run_id")
            and same_graph
        )
    elif a.scenario == "raw_changed":
        vf = SRC / "runs" / run.get("run_id", "-") / "validation.json"
        val = json.loads(vf.read_text()) if vf.exists() else {}
        exp_q01 = val.get("competency_expected_from_raw", {}).get("q01_payments_by_year", {})
        q01 = next(
            (
                c
                for c in val.get("steps", {}).get("competency_queries", {}).get("checks", [])
                if c["name"].startswith("q01")
            ),
            {},
        )
        served = (b["q01_3040"] or [{}])[0]
        evidence["q01"] = {
            "expected_from_this_runs_raw": exp_q01,
            "check_status": q01.get("status"),
            "first_row_of_this_build": q01.get("first_row"),
            "served_on_3040_before": served,
        }
        ok = (
            evidence["exit_code"] == 0
            and run.get("changed_datasets") == [f"research-{a.year}"]
            and run.get("validation_passed") is True
            and run.get("steps", {}).get("load") == "skipped"
            and q01.get("status") == "pass"
            and exp_q01.get("payments") != served.get("payments")  # a fixed expectation would have failed
            and af["latest"] == b["latest"]
            and af["cursor_sha256"] == b["cursor_sha256"]
            and same_graph
        )
    else:
        ok = (
            evidence["exit_code"] == 1
            and run.get("validation_passed") is False
            and "load" not in run.get("steps", {})
            and not evidence["cursor_changed_by_run"]
            and af["latest"] == b["latest"]
            and af["cursor_sha256"] == b["cursor_sha256"]
            and same_graph
        )
    evidence["graph_unchanged_on_3040"] = same_graph
    evidence["ok"] = ok
    (a.scratch / f"{a.scenario}.json").write_text(json.dumps(evidence, indent=1))
    print(json.dumps({k: v for k, v in evidence.items() if k not in ("log_tail",)}, indent=1)[:6000])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
