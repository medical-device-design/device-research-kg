"""End-to-end check of the source contract using sources/_template (offline)."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "sources" / "_template"


def _run(script, run_dir, mode="full", env=None):
    args = [sys.executable, str(TEMPLATE / script), "--run-dir", str(run_dir), "--mode", mode]
    env = {**os.environ, "PYTHONPATH": str(ROOT), **(env or {})}
    return subprocess.run(args, capture_output=True, text=True, env=env, cwd=ROOT)


def test_contract_steps(tmp_path):
    src = tmp_path / "_template"
    run1 = src / "runs" / "20261208T000000Z"
    for script in ("fetch.py", "transform.py", "validate.py"):
        r = _run(script, run1)
        assert r.returncode == 0, r.stderr
    val = json.loads((run1 / "validation.json").read_text())
    assert val["passed"] is True
    man = json.loads((run1 / "manifest.json").read_text())
    assert man["counts"]["raw_rows"] == 2 and man["inputs"][0]["sha256"]
    assert (src / "out" / run1.name / "template-00001.nt").exists()
    # pending cursor -> commit -> update run finds nothing new (exit 3)
    from common.manifest import commit_cursor

    commit_cursor(src)
    r = _run("fetch.py", src / "runs" / "20261208T010000Z", mode="update")
    assert r.returncode == 3, r.stderr


@pytest.mark.skipif(shutil.which("flock") is None, reason="run.sh needs flock (Linux)")
def test_run_sh(tmp_path):
    env = {**os.environ, "DRKG_ROOT": str(tmp_path), "DRKG_PYTHON": sys.executable}
    r = subprocess.run(
        [str(ROOT / "scripts" / "run.sh"), "_template", "full", "--no-load"],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    latest = tmp_path / "_template" / "latest"
    assert latest.is_symlink() and (tmp_path / "_template" / "cursor.json").exists()
    man = json.loads((latest / "manifest.json").read_text())
    assert man["steps"]["load"]["status"] == "skipped" and man["steps"]["done"]["status"] == "ok"
    r2 = subprocess.run(
        [str(ROOT / "scripts" / "run.sh"), "_template", "update", "--no-load"],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
    )
    assert r2.returncode == 0 and "nothing new" in r2.stdout
