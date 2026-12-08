"""Run bookkeeping (spec §6–7): UTC run ids, sha256 of inputs, row counts, cursors, git sha,
test results -> ``<run-dir>/manifest.json``.

Cursor file: ``<source-dir>/cursor.json`` (``<source-dir>`` = ``.../device-research-kg/<key>``). It is
written ONLY by ``scripts/run.sh`` after validation passed (via ``python -m common.manifest commit-cursor``),
so a failed run never advances the cursor.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RUN_ID_FORMAT = "%Y%m%dT%H%M%SZ"
CURSOR_FILE = "cursor.json"
PENDING_CURSOR_FILE = "cursor.pending.json"


def new_run_id(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc).strftime(RUN_ID_FORMAT)


def parse_run_id(run_id: str) -> datetime:
    return datetime.strptime(run_id, RUN_ID_FORMAT).replace(tzinfo=timezone.utc)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: str | os.PathLike, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(chunk):
            h.update(block)
    return h.hexdigest()


def git_sha(repo_dir: str | os.PathLike | None = None) -> str | None:
    """Current commit (``+dirty`` suffix if the work tree has changes); None outside git."""
    cwd = str(repo_dir or Path(__file__).resolve().parent.parent)
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=cwd, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        return sha + ("+dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return None


def write_json_atomic(path: str | os.PathLike, data: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True, default=str)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def read_json(path: str | os.PathLike) -> Any | None:
    p = Path(path)
    if not p.exists():
        return None
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


# --- cursors ---------------------------------------------------------------------------------
def read_cursor(source_dir: str | os.PathLike) -> dict | None:
    """The committed cursor of the last successful run, or None (-> a full run is needed)."""
    return read_json(Path(source_dir) / CURSOR_FILE)


def write_pending_cursor(source_dir: str | os.PathLike, cursor: dict) -> Path:
    """Fetch writes the cursor it reached here; run.sh commits it after validation passes."""
    return write_json_atomic(Path(source_dir) / PENDING_CURSOR_FILE, cursor)


def commit_cursor(source_dir: str | os.PathLike) -> dict | None:
    pending = Path(source_dir) / PENDING_CURSOR_FILE
    if not pending.exists():
        return None
    data = read_json(pending)
    os.replace(pending, Path(source_dir) / CURSOR_FILE)
    return data


# --- manifest --------------------------------------------------------------------------------
class Manifest:
    """Accumulates run facts; ``save()`` merges with any manifest.json already in the run dir, so
    fetch, transform and validate can each add their part."""

    def __init__(self, run_dir: str | os.PathLike, source: str | None = None, mode: str | None = None):
        self.run_dir = Path(run_dir)
        self.path = self.run_dir / "manifest.json"
        self.data: dict[str, Any] = read_json(self.path) or {
            "source": source,
            "run_id": self.run_dir.name,
            "mode": mode,
            "started_at": utc_now_iso(),
            "code_git_sha": git_sha(),
            "inputs": [],
            "outputs": [],
            "counts": {},
            "cursor_before": None,
            "cursor_after": None,
            "steps": {},
            "tests": {},
        }
        if source:
            self.data["source"] = source
        if mode:
            self.data["mode"] = mode

    def add_input(self, path: str | os.PathLike, url: str | None = None, **extra: Any) -> dict:
        p = Path(path)
        entry = {"path": str(p), "url": url, "bytes": p.stat().st_size, "sha256": sha256_file(p), **extra}
        self.data["inputs"] = [i for i in self.data["inputs"] if i["path"] != str(p)] + [entry]
        return entry

    def add_output(self, path: str | os.PathLike, triples: int | None = None) -> dict:
        p = Path(path)
        entry = {"path": str(p), "bytes": p.stat().st_size, "sha256": sha256_file(p), "triples": triples}
        self.data["outputs"] = [o for o in self.data["outputs"] if o["path"] != str(p)] + [entry]
        return entry

    def set_count(self, name: str, value: int | float | str) -> None:
        self.data["counts"][name] = value

    def set_cursor(self, before: dict | None = None, after: dict | None = None) -> None:
        if before is not None:
            self.data["cursor_before"] = before
        if after is not None:
            self.data["cursor_after"] = after

    def step(self, name: str, status: str, **details: Any) -> None:
        """Record a pipeline step (fetch/transform/validate/load) with status ok|failed|skipped."""
        self.data["steps"][name] = {"status": status, "at": utc_now_iso(), **details}

    def set_tests(self, results: dict) -> None:
        self.data["tests"] = results

    def save(self) -> Path:
        self.data["updated_at"] = utc_now_iso()
        return write_json_atomic(self.path, self.data)


def _cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m common.manifest")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run-id")
    c = sub.add_parser("commit-cursor")
    c.add_argument("--source-dir", required=True)
    s = sub.add_parser("step")
    s.add_argument("--run-dir", required=True)
    s.add_argument("--name", required=True)
    s.add_argument("--status", required=True)
    s.add_argument("--source")
    s.add_argument("--mode")
    s.add_argument("--note")
    a = ap.parse_args(argv)
    if a.cmd == "run-id":
        print(new_run_id())
    elif a.cmd == "commit-cursor":
        print(json.dumps(commit_cursor(a.source_dir)))
    elif a.cmd == "step":
        m = Manifest(a.run_dir, a.source, a.mode)
        m.step(a.name, a.status, **({"note": a.note} if a.note else {}))
        m.save()
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
