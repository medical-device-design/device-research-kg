"""Cross-dataset integration suite, end to end (parts A-C of the integration plan; part D is this runner).

    python -m eval.integration.run [--parts A,B,C,H] [--questions X01,X02] [--refresh] [--work DIR]

Expects the combined store to be loaded already (``scripts/integration_load.sh``; ``scripts/integration_check.sh``
does both). Writes ``<work>/results.json`` and the report ``eval/reports/integration.{md,json}``.

Parts: A = union / collisions / provenance (file scans + one COUNT on the combined store), B = reference
integrity (FRINK, clinical-trials-kg, legacy store) and product-code spelling, C = cross-dataset questions vs
independent answers, H = hub consistency (C9 in the plan).
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from eval.integration.inputs import DEFAULT_ROOT, newer_than_snapshot, resolve_snapshot
from eval.integration.results import FAIL, PASS, SKIP, WARN, Check

REPO = Path(__file__).resolve().parents[2]
REPORT_DIR = REPO / "eval" / "reports"


@contextlib.contextmanager
def heavy_lock(path: str | None):
    """Same lock file the shell scripts use with ``flock`` (shared by every session's heavy jobs)."""
    if not path:
        yield
        return
    with open(path, "a") as fh:
        t0 = time.monotonic()
        fcntl.flock(fh, fcntl.LOCK_EX)
        waited = time.monotonic() - t0
        if waited > 1:
            print(f"  (waited {waited:.0f}s for {path})", flush=True)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc):%H:%M:%S}] {msg}", flush=True)


def client(url: str, timeout: float = 1800):
    from common.sparql import SparqlClient

    return SparqlClient(url, timeout=timeout)


# ------------------------------------------------------------------------------------------- inputs
def check_inputs(inputs: dict, signature_file: Path) -> list[Check]:
    probs = {k: v.problems for k, v in inputs.items() if v.problems or not v.validated}
    sig = "+".join(f"{k}={v.run_id}" for k, v in inputs.items())
    cur = signature_file.read_text().strip() if signature_file.exists() else ""
    a = Check(
        "D.inputs_validated",
        "Every input is the latest validated run of its source",
        PASS if not probs else FAIL,
        counts={k: v.run_id for k, v in inputs.items()},
        evidence=[probs] if probs else [],
        tells_us="The suite tests what the per-source endpoints serve, not stale or failed runs.",
        does_not_tell_us="That the per-source validation itself is complete.",
    )
    b = Check(
        "D.combined_store_current",
        "The combined store holds exactly these runs",
        PASS if sig == cur else FAIL,
        counts={"expected": sig, "loaded": cur},
        tells_us="SPARQL answers in parts A-C come from the same files the scans read.",
        does_not_tell_us="-",
    )
    if sig != cur:
        b.notes.append("re-run scripts/integration_load.sh (it reloads only when the signature changed)")
    return [a, b]


def hub_deployed_check(inputs: dict, root: Path) -> Check:
    from eval.integration.inputs import SOURCES, hub_source_runs, resolve, served_run_id

    hub = inputs["hub"]
    want = {k: inputs[k].run_id for k in SOURCES if k in inputs}
    deployed = resolve("hub", root, served_run_id("hub", root))
    used = hub_source_runs(deployed)
    stale = {k: {"deployed_hub_read": v, "served": want.get(k)} for k, v in used.items() if want.get(k) != v}
    c = Check(
        "D.hub_deployed_current",
        "The deployed hub (:3040 /hub) was built from the source runs :3040 serves",
        PASS if not stale else WARN,
        counts={"deployed_hub": deployed.run_id, "tested_hub": hub.run_id, "tested_hub_origin": hub.origin},
        evidence=[stale] if stale else [],
        tells_us="The hub that users see agrees with the source graphs they can query.",
        does_not_tell_us="Whether the hub code includes every source (C9.hub_includes_sources).",
    )
    if stale:
        c.defects.append(
            {
                "source": "hub",
                "summary": f"deployed hub {deployed.run_id} predates the served source runs; rebuild "
                "(`python hub/build.py --mode full`)",
                "evidence": [stale],
            }
        )
        c.notes.append(
            f"parts A-C and C9 test hub build {hub.run_id} ({hub.origin}) instead, built by "
            "eval.integration.hubbuild from the hub code of this checkout over exactly the served runs"
        )
    return c


def scan_all(inputs: dict, scan_dir: Path, lock: str | None, force: bool = False) -> dict[str, float]:
    """ntscan every input (in parallel, under the heavy lock), re-using scans of the same run id."""
    todo = []
    for k, v in inputs.items():
        stamp = scan_dir / k / "run_id.txt"
        if (
            not force
            and stamp.exists()
            and stamp.read_text().strip() == v.run_id
            and (scan_dir / k / "scan.json").exists()
        ):
            continue
        todo.append(k)
    secs = {}
    if not todo:
        return secs
    with heavy_lock(lock):
        procs = {}
        for k in todo:
            logf = open(scan_dir / f"{k}.log", "w")  # noqa: SIM115 - closed below
            cmd = [
                sys.executable,
                "-m",
                "eval.integration.ntscan",
                "--key",
                k,
                "--work",
                str(scan_dir),
                *inputs[k].files,
            ]
            procs[k] = (
                subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, cwd=REPO),
                logf,
                time.monotonic(),
            )
        for k, (p, fh, t0) in procs.items():
            rc = p.wait()
            fh.close()
            secs[k] = round(time.monotonic() - t0, 1)
            if rc:
                raise RuntimeError(f"ntscan {k} failed (rc {rc}); see {scan_dir / (k + '.log')}")
            (scan_dir / k / "run_id.txt").write_text(inputs[k].run_id)
    return secs


def served_3040_run(root: Path, key: str) -> str | None:
    link = root / "fuseki" / "databases" / key
    try:
        return os.readlink(link).rsplit(".", 1)[-1]
    except OSError:
        return None


def loader_parsed(int_root: Path) -> int | None:
    log_file = int_root / "runs" / "latest-load" / "tdbloader.log"
    if not log_file.exists():
        return None
    m = re.findall(r"Triples = ([\d,]+)", log_file.read_text(errors="replace"))
    return int(m[-1].replace(",", "")) if m else None


COUNT = "SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o }"


# ------------------------------------------------------------------------------------------- parts
def part_a(inputs, scan_dir, endpoint, root, int_root) -> list[Check]:
    from eval.integration.checks_a import run_part_a

    keys = list(inputs)
    union = int(client(endpoint).select(COUNT)[0]["n"])
    parts, skipped = {}, {}
    for k, v in inputs.items():
        served = served_3040_run(root, k)
        if served != v.run_id:
            skipped[k] = served
            continue
        try:
            parts[k] = int(client(f"http://localhost:3040/{k}/sparql").select(COUNT)[0]["n"])
        except Exception as e:  # noqa: BLE001
            skipped[k] = f"error: {e}"
    checks = run_part_a(scan_dir, keys, union, parts or None, loader_parsed(int_root))
    from common.iri import PREFIXES
    from eval.integration.checks_a import check_prefixes
    from eval.integration.ntscan import all_namespaces

    checks.append(
        check_prefixes(
            {k: v.files for k, v in inputs.items()}, PREFIXES, {k: all_namespaces()[k] for k in keys}
        )
    )
    for c in checks:
        if c.id == "A2.parts_match_3040" and skipped:
            c.notes.append(f":3040 serves a different run (or failed) for {skipped}; not compared")
    return checks


def link_pairs(scan_dir: Path, keys: list[str], run) -> list[dict]:
    preds = set()
    for k in keys:
        f = scan_dir / k / "product_code_literals.tsv"
        if f.exists():
            preds |= {line.split("\t")[1] for line in f.read_text(encoding="utf-8").splitlines() if line}
    if not preds:
        return []
    vals = " ".join(p if p.startswith("<") else f"<{p}>" for p in sorted(preds))
    rows = run(f"""SELECT ?node ?p ?literal ?iri WHERE {{ VALUES ?p {{ {vals} }} ?node ?p ?literal ; ?q ?iri .
      FILTER(isIRI(?iri) && STRSTARTS(STR(?iri), "https://bmedesign.org/medical-device-kg/id/product-code/")) }}""")
    for r in rows:
        r["source"] = next((k for k in keys if f"/{_short(k)}/" in r["node"]), "?")
    return rows


def _short(key: str) -> str:
    from eval.integration.ntscan import own_namespace

    return own_namespace(key).split("bmedesign.org/")[1].split("/")[0]


def exports_of(inputs) -> dict[str, Path]:
    return {k: Path(v.out_dir) / "category_year.csv" for k, v in inputs.items() if k != "hub"}


def part_b(inputs, scan_dir, endpoint, remote) -> tuple[list[Check], list[dict]]:
    from eval.integration.checks_b import check_product_code_spelling, check_references

    keys = list(inputs)
    checks, dangling = check_references(scan_dir, keys, remote)
    run = client(endpoint).select
    hub_table = Path(inputs["hub"].out_dir) / "category_year.csv" if "hub" in inputs else None
    t0 = time.monotonic()
    c = check_product_code_spelling(
        scan_dir, keys, exports_of(inputs), hub_table, link_pairs(scan_dir, keys, run)
    )
    c.seconds = round(time.monotonic() - t0, 1)
    return [*checks, c], dangling


RAW_PARTS = {"op": "open_payments", "hc": "hc_incidents", "cyber": "device_cyber", "crm": "crm_performance"}


def refresh_raw(inputs, work: Path, root: Path, lock: str | None, force: bool = False) -> None:
    """(Re)build the raw indexes of every source whose validated run changed since the last build."""
    from eval.integration.rawindex import build_all

    stamp = work / "raw" / "runs.json"
    have = json.loads(stamp.read_text()) if stamp.exists() else {}
    want = {part: inputs[key].run_id for part, key in RAW_PARTS.items()}
    todo = [p for p in RAW_PARTS if force or have.get(p) != want[p]]
    if not todo:
        return
    with heavy_lock(lock):
        for part in todo:
            log(f"building raw index {part} ({want[part]})")
            build_all(work, root, only=part, runs=inputs)
            if part == "op":
                build_all(work, root, only="opprof", runs=inputs)
            have[part] = want[part]
            stamp.write_text(json.dumps(have, indent=1))


def make_oracle(work: Path, endpoint: str, remote):
    from eval.integration.oracle import CYBER_LINK_QUERIES, Oracle

    run = client(endpoint).select
    links = {k: run(q) for k, q in CYBER_LINK_QUERIES.items()}
    return Oracle(work, remote, links)


def part_c(endpoint, oracle, only) -> list[Check]:
    from eval.integration.checks_c import run_part_c

    out = run_part_c(client(endpoint).select, oracle, only)
    if not only:
        out.append(frink_udi_inverse(oracle))
    return out


def frink_udi_inverse(oracle) -> Check:
    """FRINK states the GUDID identifier <-> device record link in both directions
    (``?u ex:belongsToDevice ?d`` and ``?d ex:hasIdentifier ?u``) for every identifier open_payments looks up."""
    c = Check(
        "B6.frink_udi_inverse",
        "FRINK: every GUDID identifier <-> device record link is stated in both directions",
        PASS,
        tells_us="A lookup PDI -> device record -> product code gives the same answer whichever direction a query "
        "follows (open_payments follows hasIdentifier; others may follow belongsToDevice).",
        does_not_tell_us="Anything about identifiers open_payments does not report.",
    )
    try:
        gaps = oracle.gudid_inverse_gaps()
        g = oracle.gudid
    except Exception as e:  # noqa: BLE001
        c.status, c.evidence = FAIL, {"error": f"{type(e).__name__}: {e}"}
        return c
    pc = g.dropna(subset=["code"]).groupby(["u", "d"])["code"].agg(lambda s: sorted(set(s)))
    c.counts = {
        "identifiers_looked_up": int(g["id"].nunique()),
        "identifier_device_pairs": int(g.dropna(subset=["d"])[["u", "d"]].drop_duplicates().shape[0]),
        "pairs_in_one_direction_only": len(gaps),
        "by_present_direction": gaps["via"].value_counts().to_dict() if len(gaps) else {},
    }
    if len(gaps):
        c.status = WARN
        c.evidence = [
            {"identifier": u, "device": d, "only": via, "product_codes": pc.get((u, d), [])}
            for u, d, via in gaps.head(20).itertuples(index=False)
        ]
        c.notes.append(
            "the suite's open_payments recount follows both directions, so these pairs do not cause mismatches; "
            "a query that follows only one direction gets a different product code for these identifiers"
        )
        c.defects.append(
            {
                "source": "FRINK medical-device-kg (existing KG)",
                "severity": "minor",
                "summary": f"{len(gaps)} GUDID identifier <-> device record links stated in one direction only",
                "evidence": c.evidence[:5],
            }
        )
    return c


def part_h(inputs, endpoint, oracle) -> list[Check]:
    from eval.integration.checks_hub import run_hub_checks

    hub_csv = Path(inputs["hub"].out_dir) / "category_year.csv"
    sources = [k for k in inputs if k != "hub"]
    return run_hub_checks(hub_csv, exports_of(inputs), oracle, client(endpoint).select, sources)


# ------------------------------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.integration.run", description=__doc__.split("\n")[0])
    env_int = Path(os.environ.get("DRKG_INTEGRATION_ROOT", DEFAULT_ROOT / "integration"))
    ap.add_argument("--root", type=Path, default=Path(os.environ.get("DRKG_ROOT", DEFAULT_ROOT)))
    ap.add_argument("--work", type=Path, default=env_int / "work")
    ap.add_argument(
        "--endpoint",
        default=os.environ.get("INTEGRATION_ENDPOINT", "http://localhost:3041/integration_all/sparql"),
    )
    ap.add_argument("--parts", default="A,B,C,H")
    ap.add_argument(
        "--inputs",
        choices=["served", "hub", "latest"],
        default=os.environ.get("INTEGRATION_INPUTS", "served"),
        help="served = the runs :3040 serves + a hub built from them (default); hub = the deployed hub + the "
        "source runs it was built from; latest = newest validated run of each",
    )
    ap.add_argument("--questions", default="", help="comma list of question ids (default: all)")
    ap.add_argument(
        "--refresh", action="store_true", help="re-ask FRINK / trials / legacy instead of the cache"
    )
    ap.add_argument(
        "--rescan", action="store_true", help="re-scan the N-Triples even if the run ids did not change"
    )
    ap.add_argument("--lock", default=os.environ.get("DRKG_HEAVY_LOCK"))
    ap.add_argument("--report-dir", type=Path, default=REPORT_DIR)
    a = ap.parse_args(argv)

    from eval.integration.remote import Remote
    from eval.integration.report import write_report

    parts = {p.strip().upper() for p in a.parts.split(",") if p.strip()}
    work, scan_dir = a.work, a.work / "scan"
    scan_dir.mkdir(parents=True, exist_ok=True)
    int_root = a.work.parent
    started = datetime.now(timezone.utc)
    timings: dict[str, float] = {}
    checks: list[Check] = []

    log("resolving inputs")
    inputs = resolve_snapshot(a.root, a.inputs)
    (scan_dir / "inputs.json").write_text(
        json.dumps({k: v.__dict__ for k, v in inputs.items()}, indent=1, default=str)
    )
    checks += check_inputs(inputs, int_root / "fuseki" / "databases" / "integration_all.signature")
    newer = newer_than_snapshot(inputs, a.root)
    checks.append(
        Check(
            "D.snapshot_is_latest",
            "No validated source run is newer than the tested snapshot",
            WARN if newer else PASS,
            counts={"mode": a.inputs, "newer": newer},
            tells_us="The report covers the newest validated data of every source.",
            does_not_tell_us="Anything about the newer runs themselves (rebuild the hub, then re-run).",
        )
    )
    if newer:
        checks[-1].notes.append(
            f"newer validated source runs exist {newer}: the hub must be rebuilt from them "
            "before this suite can test them together"
        )

    checks.append(hub_deployed_check(inputs, a.root))

    remote = Remote(work / "cache", refresh=a.refresh)
    dangling: list[dict] = []

    def timed(name, fn):
        log(f"part {name} ...")
        t0 = time.monotonic()
        try:
            res = fn()
        except Exception as e:  # noqa: BLE001 - a crashed part is a FAIL in the report, not a silent stop
            import traceback

            res = [
                Check(
                    f"{name}.crashed",
                    f"part {name} crashed",
                    FAIL,
                    evidence=[f"{type(e).__name__}: {e}", traceback.format_exc()[-3000:]],
                )
            ]
        timings[name] = round(time.monotonic() - t0, 1)
        log(f"part {name} done in {timings[name]}s")
        return res

    if parts & {"A", "B"}:
        secs = timed("scan", lambda: scan_all(inputs, scan_dir, a.lock, a.rescan))
        if isinstance(secs, dict):
            timings.update({f"scan.{k}": v for k, v in secs.items()})
        else:  # crashed: a list with the FAIL check
            checks += secs
    if "A" in parts:
        checks += timed("A", lambda: part_a(inputs, scan_dir, a.endpoint, a.root, int_root))
    if "B" in parts:
        res = timed("B", lambda: part_b(inputs, scan_dir, a.endpoint, remote))
        if isinstance(res, tuple):
            checks += res[0]
            dangling = res[1]
        else:
            checks += res
    oracle = None
    if parts & {"C", "H"}:
        refresh_raw(inputs, work, a.root, a.lock, force=a.rescan)
        oracle = make_oracle(work, a.endpoint, remote)
    if "C" in parts:
        only = [q.strip() for q in a.questions.split(",") if q.strip()] or None
        checks += timed("C", lambda: part_c(a.endpoint, oracle, only))
    if "H" in parts:
        checks += timed("H", lambda: part_h(inputs, a.endpoint, oracle))

    for p in ("A", "B", "C", "H"):
        if p not in parts:
            checks.append(Check(f"{p}.skipped", f"part {p} not run (--parts)", SKIP))
    result = {
        "started": started.isoformat(timespec="seconds"),
        "finished": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "endpoint": a.endpoint,
        "inputs": {
            k: {
                "run_id": v.run_id,
                "out_dir": v.out_dir,
                "bytes": v.bytes,
                "manifest_triples": v.manifest_triples,
            }
            for k, v in inputs.items()
        },
        "timings_seconds": timings,
        "remote": remote.stats(),
        "dangling": dangling,
        "checks": [c.to_dict() for c in checks],
        "summary": {s: sum(1 for c in checks if c.status == s) for s in (PASS, WARN, FAIL, SKIP)},
    }
    (work / "results.json").write_text(json.dumps(result, indent=1, default=str))
    md, js = write_report(result, a.report_dir)
    log(f"report: {md} ({result['summary']})")
    return 1 if result["summary"][FAIL] else 0


if __name__ == "__main__":
    sys.exit(main())
