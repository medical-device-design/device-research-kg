"""Find the runs the integration suite tests and the files their :3040 loads used.

Default (``--mode hub``): the latest validated hub run and EXACTLY the source runs it was built from (read
from the hub's ``category_year.json``), so parts A-C and the hub consistency check all see one consistent
snapshot. ``--mode latest``: the latest validated run of every source and the hub, even if the hub was built
from older source runs. ``newer_than_snapshot`` lists validated source runs newer than the snapshot (the
hub needs a rebuild before they are covered).

A source run counts only if ``<key>/latest`` points at it, its manifest says validation passed and the
``done`` step is ok (that is exactly what ``scripts/run.sh`` requires before it loads :3040). The hub's
``hub/latest`` points at ``out/<run-id>``; its run manifest + ``validation.json`` live in ``runs/<run-id>``.

    python -m eval.integration.inputs [--root $DRKG_ROOT]      # prints JSON
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

SOURCES = ("open_payments", "hc_incidents", "device_cyber")
ALL_KEYS = (*SOURCES, "hub")
DEFAULT_ROOT = Path(os.environ.get("DRKG_ROOT", "/srv/medical-device-kg/work/device-research-kg"))


@dataclass
class RunInput:
    key: str
    run_id: str
    out_dir: str
    run_dir: str
    validated: bool
    files: list[str] = field(default_factory=list)
    bytes: int = 0
    manifest_triples: int | None = None
    problems: list[str] = field(default_factory=list)


def load_files(out_dir: Path) -> list[Path]:
    """Same selection as ``common.fuseki.nt_files`` (what the per-source :3040 load used)."""
    return sorted(
        p
        for p in Path(out_dir).rglob("*")
        if (p.suffix in (".nt", ".ttl") or p.name.endswith(".nt.gz")) and not p.name.startswith("shapes")
    )


def latest_run_id(key: str, root: Path = DEFAULT_ROOT) -> str:
    latest = root / key / "latest"
    if not latest.exists():
        raise FileNotFoundError(f"{latest} does not exist: no validated run of {key}")
    return latest.resolve().name


def resolve(key: str, root: Path = DEFAULT_ROOT, run_id: str | None = None) -> RunInput:
    src = root / key
    run_id = run_id or latest_run_id(key, root)
    run_dir = src / "runs" / run_id
    out_dir = src / "out" / run_id
    ri = RunInput(key, run_id, str(out_dir), str(run_dir), validated=False)
    if key == "hub":
        v = run_dir / "validation.json"
        if v.exists():
            ri.validated = bool(json.loads(v.read_text()).get("passed"))
        else:
            ri.problems.append("hub validation.json missing")
    else:
        m = json.loads((run_dir / "manifest.json").read_text())
        ri.validated = bool(m.get("tests", {}).get("validation_passed")) and (
            m.get("steps", {}).get("done", {}).get("status") == "ok"
        )
        ri.manifest_triples = m.get("counts", {}).get("triples")
    if not ri.validated:
        ri.problems.append(f"{key} run {run_id} is not marked validated")
    files = load_files(out_dir)
    if not files:
        ri.problems.append(f"no .nt/.ttl files in {out_dir}")
    ri.files = [str(p) for p in files]
    ri.bytes = sum(p.stat().st_size for p in files)
    return ri


def resolve_all(root: Path = DEFAULT_ROOT, keys=ALL_KEYS) -> dict[str, RunInput]:
    return {k: resolve(k, root) for k in keys}


def hub_source_runs(hub: RunInput) -> dict[str, str]:
    """Source key -> run id the hub build read (``out/<run>/category_year.csv`` paths it records)."""
    meta = json.loads((Path(hub.out_dir) / "category_year.json").read_text())
    return {s["key"]: Path(s["path"]).parent.name for s in meta.get("sources", [])}


def resolve_snapshot(root: Path = DEFAULT_ROOT, mode: str = "hub") -> dict[str, RunInput]:
    if mode == "latest":
        return resolve_all(root)
    hub = resolve("hub", root)
    used = hub_source_runs(hub)
    out = {}
    for k in SOURCES:
        ri = resolve(k, root, used.get(k))
        if k not in used:
            ri.problems.append(f"hub run {hub.run_id} records no {k} input; using latest")
        out[k] = ri
    out["hub"] = hub
    return out


def newer_than_snapshot(snapshot: dict[str, RunInput], root: Path = DEFAULT_ROOT) -> dict[str, dict]:
    newer = {}
    for k in SOURCES:
        latest = latest_run_id(k, root)
        if latest != snapshot[k].run_id:
            newer[k] = {
                "snapshot": snapshot[k].run_id,
                "latest_validated": latest,
                "latest_is_validated": resolve(k, root, latest).validated,
            }
    return newer


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.integration.inputs")
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--files", action="store_true", help="print only the file list (one per line)")
    ap.add_argument("--mode", choices=["hub", "latest"], default=os.environ.get("INTEGRATION_INPUTS", "hub"))
    a = ap.parse_args(argv)
    runs = resolve_snapshot(a.root, a.mode)
    if a.files:
        for r in runs.values():
            print("\n".join(r.files))
    else:
        print(json.dumps({k: asdict(v) for k, v in runs.items()}, indent=2))
    return 1 if any(r.problems for r in runs.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
