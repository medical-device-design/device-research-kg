"""Load a directory of .nt files into a TDB2 dataset served by the test Fuseki on :3040 (spec §6).

TDB2 cannot be written while Fuseki has it open, so a load:
  1. takes an exclusive ``flock`` on ``<fuseki-root>/load.lock`` (one load at a time across all sessions);
  2. bulk-loads into a NEW directory ``<fuseki-root>/databases/<name>.<run-id>`` with
     ``tdb2.tdbloader`` (JVM_ARGS=-Xmx4g);
  3. atomically repoints the symlink ``<fuseki-root>/databases/<name>`` (which the Fuseki config uses);
  4. restarts Fuseki via ``scripts/fuseki_3040.sh restart`` so it opens the new database;
  5. keeps the previous database for rollback and deletes older ones of the same dataset.

CLI: ``python -m common.fuseki load --name open_payments --nt-dir <run>/out --run-id <id>``
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

WORK_ROOT = Path(os.environ.get("DRKG_ROOT", "/srv/medical-device-kg/work/device-research-kg"))
FUSEKI_ROOT = Path(os.environ.get("DRKG_FUSEKI_ROOT", str(WORK_ROOT / "fuseki")))
JENA_HOME = Path(os.environ.get("JENA_HOME", "/srv/medical-device-kg/tools/apache-jena-5.2.0"))
REPO_ROOT = Path(__file__).resolve().parent.parent
JVM_ARGS = os.environ.get("DRKG_JVM_ARGS", "-Xmx4g")
_NAME = re.compile(r"^[a-z][a-z0-9_]{1,40}$")


def check_name(name: str) -> str:
    if not _NAME.match(name or ""):
        raise ValueError(f"dataset name must match {_NAME.pattern}: {name!r}")
    return name


@contextmanager
def load_lock(fuseki_root: Path = FUSEKI_ROOT, timeout: float = 3600):
    """Exclusive lock shared with ``flock <fuseki-root>/load.lock`` used by the shell scripts."""
    fuseki_root.mkdir(parents=True, exist_ok=True)
    with open(fuseki_root / "load.lock", "w") as fh:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise TimeoutError("another load holds the :3040 load lock") from None
                time.sleep(5)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def tdbloader_cmd(loc: Path, files: list[Path], jena_home: Path = JENA_HOME) -> list[str]:
    return [str(jena_home / "bin" / "tdb2.tdbloader"), "--loc", str(loc), *map(str, files)]


def nt_files(nt_dir: Path) -> list[Path]:
    files = sorted(
        p
        for p in Path(nt_dir).rglob("*")
        if (p.suffix in (".nt", ".ttl") or p.name.endswith(".nt.gz")) and not p.name.startswith("shapes")
    )
    if not files:
        raise FileNotFoundError(f"no .nt/.ttl files under {nt_dir}")
    return files


def swap_symlink(link: Path, target: Path) -> Path | None:
    """Atomically point ``link`` at ``target``; return the previous target (or None)."""
    previous = link.resolve() if link.is_symlink() else None
    tmp = link.with_name(link.name + ".swap")
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(target.name)  # relative: databases/<name> -> <name>.<run-id>
    os.replace(tmp, link)
    return previous


def prune_old(db_dir: Path, name: str, keep: set[Path]) -> list[Path]:
    removed = []
    for p in db_dir.glob(f"{name}.*"):
        if p.is_dir() and not p.is_symlink() and p.resolve() not in {k.resolve() for k in keep}:
            shutil.rmtree(p)
            removed.append(p)
    return removed


def load(
    name: str,
    nt_dir: Path,
    run_id: str,
    fuseki_root: Path = FUSEKI_ROOT,
    restart: bool = True,
    dry_run: bool = False,
) -> dict:
    check_name(name)
    files = nt_files(nt_dir)
    db_dir = fuseki_root / "databases"
    new_loc = db_dir / f"{name}.{run_id}"
    cmd = tdbloader_cmd(new_loc, files)
    result = {"dataset": name, "loc": str(new_loc), "files": len(files), "cmd": cmd[:3] + ["..."]}
    if dry_run:
        return result
    with load_lock(fuseki_root):
        db_dir.mkdir(parents=True, exist_ok=True)
        if new_loc.exists():
            raise FileExistsError(f"{new_loc} already exists (run id reused?)")
        env = {**os.environ, "JVM_ARGS": JVM_ARGS}
        t0 = time.monotonic()
        subprocess.run(cmd, check=True, env=env)
        result["load_seconds"] = round(time.monotonic() - t0, 1)
        previous = swap_symlink(db_dir / name, new_loc)
        result["previous"] = str(previous) if previous else None
        if restart:
            subprocess.run([str(REPO_ROOT / "scripts" / "fuseki_3040.sh"), "restart"], check=True)
        keep = {new_loc} | ({previous} if previous else set())
        result["pruned"] = [str(p) for p in prune_old(db_dir, name, keep)]
    return result


def _cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m common.fuseki")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ld = sub.add_parser("load", help="bulk-load .nt files into a :3040 dataset")
    ld.add_argument("--name", required=True)
    ld.add_argument("--nt-dir", required=True, type=Path)
    ld.add_argument("--run-id", required=True)
    ld.add_argument("--no-restart", action="store_true")
    ld.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    res = load(a.name, a.nt_dir, a.run_id, restart=not a.no_restart, dry_run=a.dry_run)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
