"""Build the hub code of this checkout over exactly the source runs :3040 serves, when the deployed hub is stale.

The deployed hub (``$DRKG_ROOT/hub/latest``, :3040 ``/hub``) is rebuilt by the hub's owner. When it was built
from other source runs than the ones :3040 serves, the integration suite cannot test hub and sources as one
snapshot. This module then runs ``hub/build.py`` of this checkout into a PRIVATE root
(``$DRKG_ROOT/integration/work/hubroot``): ``--no-load`` (nothing on :3040 changes, ``hub/latest`` is not
touched), ``--skip details,search``, and ``--from-raw`` the deployed hub's FRINK / legacy query results (so the
FDA columns are the deployed ones and FRINK is not queried again). The source exports are read through a view
``work/hubsrc/<key>/latest -> <key>/runs/<served run>`` (``out`` symlinked), so the build reads exactly the
served runs. ``inputs.resolve_served`` then picks this build and labels it as such in the report.

    python -m eval.integration.hubbuild [--root $DRKG_ROOT] [--force]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from eval.integration import inputs

REPO = Path(__file__).resolve().parents[2]


def source_view(root: Path, runs: dict[str, str], view: Path) -> Path:
    for key, run in runs.items():
        d = view / key
        d.mkdir(parents=True, exist_ok=True)
        for name, target in (("out", root / key / "out"), ("runs", root / key / "runs")):
            link = d / name
            if link.is_symlink():
                link.unlink()
            link.symlink_to(target)
        latest = d / "latest"
        if latest.is_symlink():
            latest.unlink()
        latest.symlink_to(root / key / "runs" / run)
    return view


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.integration.hubbuild")
    ap.add_argument("--root", type=Path, default=inputs.DEFAULT_ROOT)
    ap.add_argument("--force", action="store_true", help="build even if the deployed hub is current")
    ap.add_argument("--python", default=os.environ.get("HUB_PYTHON") or sys.executable)
    a = ap.parse_args(argv)

    want = {k: inputs.served_run_id(k, a.root) or inputs.latest_run_id(k, a.root) for k in inputs.SOURCES}
    deployed = inputs.resolve("hub", a.root, inputs.served_run_id("hub", a.root))
    if inputs.built_from(deployed, want) and not a.force:
        print(json.dumps({"hub": "deployed", "run_id": deployed.run_id, "built_from": want}))
        return 0
    have = inputs.private_hub(a.root, want)
    if have is not None and not a.force:
        print(json.dumps({"hub": "integration build (existing)", "run_id": have.run_id, "built_from": want}))
        return 0

    hroot = inputs.private_hub_root(a.root)
    (hroot / "raw").mkdir(parents=True, exist_ok=True)
    raw_link = hroot / "raw" / deployed.run_id
    if not raw_link.exists():
        raw_link.symlink_to(a.root / "hub" / "raw" / deployed.run_id)
    view = source_view(a.root, want, hroot.parent / "hubsrc")
    env = dict(os.environ, DRKG_ROOT=str(view), PYTHONPATH=str(REPO))
    cmd = [
        a.python,
        str(REPO / "hub" / "build.py"),
        "--mode",
        "full",
        "--no-load",
        "--skip",
        "details,search",
        "--from-raw",
        deployed.run_id,
        "--hub-root",
        str(hroot),
    ]
    print("building:", " ".join(cmd), flush=True)
    rc = subprocess.run(cmd, env=env, cwd=REPO).returncode
    built = inputs.private_hub(a.root, want)
    print(
        json.dumps(
            {
                "hub": "integration build",
                "returncode": rc,
                "run_id": built.run_id if built else None,
                "built_from": want,
                "fda_columns_from_deployed_raw": deployed.run_id,
            }
        )
    )
    return 0 if rc == 0 and built is not None else 1


if __name__ == "__main__":
    sys.exit(main())
