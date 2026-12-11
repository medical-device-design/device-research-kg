"""Full-scale determinism check: transform an existing run's raw input again, from scratch, and compare.

The raw CSVs of ``--run-id`` are transformed again into a scratch source dir with an EMPTY stage cache
(every program year is re-parsed from the CSVs) and a different PYTHONHASHSEED. The GUDID / CT
resolution cache is copied, so the same identifier resolution is applied and no network is used, and so is
the study-IRI salt (``secrets/``, D28), so the same study IRIs are minted.
Then both of these must equal the original ``out/<run-id>``:
  * sha256 of every output file (byte-identical files, same order), and
  * sha256 of all N-Triples lines sorted with ``LC_ALL=C sort`` (identical graph).

Heavy (full re-parse + sort of ~19M lines): run under ``flock $DRKG_ROOT/heavy.lock`` on the VM.
    python determinism_check.py --source-dir $DRKG_ROOT/open_payments --run-id <id> --scratch <dir>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sorted_digest(out: Path, tmp: Path) -> tuple[str, int]:
    files = sorted(str(f) for f in out.glob("*.nt"))
    tmp.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "LC_ALL": "C"}
    srt = subprocess.Popen(["sort", "-S", "1G", "-T", str(tmp), *files], stdout=subprocess.PIPE, env=env)
    h, n = hashlib.sha256(), 0
    for line in srt.stdout:
        h.update(line)
        n += 1
    if srt.wait() != 0:
        raise RuntimeError("sort failed")
    return h.hexdigest(), n


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source-dir", type=Path, required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--scratch", type=Path, required=True)
    ap.add_argument("--hash-seed", default="20261209")
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()
    orig = a.source_dir / "out" / a.run_id
    scratch = a.scratch
    if scratch.exists():
        shutil.rmtree(scratch)
    shutil.copytree(a.source_dir / "cache", scratch / "cache")
    # D28: name-keyed study IRIs are salted; the scratch source dir must use the run's salt (copied with its
    # 0600 mode), or the transform would mint a new one and every name-keyed study IRI would differ.
    if (a.source_dir / "secrets").is_dir():
        shutil.copytree(a.source_dir / "secrets", scratch / "secrets")
    t0 = time.monotonic()
    r = subprocess.run(
        [
            sys.executable,
            str(HERE / "transform.py"),
            "--run-dir",
            str(scratch / "runs" / a.run_id),
            "--mode",
            "full",
            "--source-dir",
            str(scratch),
            "--raw-dir",
            str(a.source_dir / "raw" / a.run_id),
            "--out-dir",
            str(scratch / "out" / a.run_id),
        ],
        env={**os.environ, "PYTHONHASHSEED": a.hash_seed, "PYTHONPATH": str(HERE.parents[1])},
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        print(r.stdout[-3000:], r.stderr[-3000:], file=sys.stderr)
        return 1
    secs = round(time.monotonic() - t0, 1)
    again = scratch / "out" / a.run_id
    names = sorted(
        {f.name for f in orig.iterdir() if f.is_file()} | {f.name for f in again.iterdir() if f.is_file()}
    )
    files = {}
    for n in names:
        x, y = orig / n, again / n
        files[n] = {
            "original": sha256_file(x) if x.exists() else None,
            "rebuilt": sha256_file(y) if y.exists() else None,
        }
        files[n]["identical"] = files[n]["original"] == files[n]["rebuilt"]
    d1, n1 = sorted_digest(orig, scratch / "sorttmp")
    d2, n2 = sorted_digest(again, scratch / "sorttmp")
    res = {
        "run_id": a.run_id,
        "transform_seconds": secs,
        "stage_cache": "empty (all years re-parsed)",
        "hash_seed": a.hash_seed,
        "files": files,
        "all_files_byte_identical": all(f["identical"] for f in files.values()),
        "sorted_ntriples": {"original": d1, "rebuilt": d2, "lines_original": n1, "lines_rebuilt": n2},
        "sorted_ntriples_identical": d1 == d2 and n1 == n2,
    }
    res["ok"] = res["all_files_byte_identical"] and res["sorted_ntriples_identical"]
    text = json.dumps(res, indent=1)
    if a.report:
        a.report.write_text(text)
    print(text)
    shutil.rmtree(scratch / "out", ignore_errors=True)
    shutil.rmtree(scratch / "stage", ignore_errors=True)
    shutil.rmtree(scratch / "sorttmp", ignore_errors=True)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
