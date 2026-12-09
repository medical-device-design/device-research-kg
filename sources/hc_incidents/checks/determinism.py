"""Determinism: two transforms of the same extract must give the same graph and tables.

Runs ``transform.build`` twice in separate Python processes with different ``PYTHONHASHSEED`` values (so
any dependence on set/dict iteration order or on randomness shows up), with the same run id and retrieval
time, then compares the SHA-256 of the **sorted** N-Triples lines (file split and line order may differ
without changing the graph) and the bytes of ``category_year.csv`` and ``pref_code_links.csv``.

    python -m sources.hc_incidents.checks.determinism --extract <raw>/extract \
        --fda <raw>/frink/product_codes.tsv --work <scratch-dir> --out determinism.json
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

ROOT = Path(__file__).resolve().parents[3]
TABLES = ("category_year.csv", "pref_code_links.csv", "incidents.csv")
RUN_ID = "19700101T000000Z"
RETRIEVED = "1970-01-01T00:00:00Z"


def nt_digest(out_dir: Path) -> dict:
    """SHA-256 over the sorted, de-duplicated N-Triples lines of every .nt file in out_dir."""
    lines: list[bytes] = []
    for f in sorted(Path(out_dir).glob("*.nt")):
        with open(f, "rb") as fh:
            lines.extend(ln.rstrip(b"\r\n") for ln in fh if ln.strip())
    uniq = sorted(set(lines))
    h = hashlib.sha256()
    for ln in uniq:
        h.update(ln + b"\n")
    return {"sha256": h.hexdigest(), "triples": len(uniq), "lines": len(lines)}


def file_digest(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def digests(out_dir: Path) -> dict:
    return {"nt": nt_digest(out_dir), **{t: file_digest(Path(out_dir) / t) for t in TABLES}}


def build_in_subprocess(extract: Path, fda: Path, out: Path, hashseed: str) -> float:
    code = (
        "import sys; from pathlib import Path; from sources.hc_incidents import transform; "
        f"transform.build(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), {RUN_ID!r}, {RETRIEVED!r}, "
        "{'extract_folder_date': '1970-01-01', 'sha256': '0' * 64})"
    )
    env = {**os.environ, "PYTHONHASHSEED": hashseed, "PYTHONPATH": str(ROOT)}
    t0 = time.monotonic()
    subprocess.run([sys.executable, "-c", code, str(extract), str(fda), str(out)], check=True, env=env)
    return time.monotonic() - t0


def compare(a: dict, b: dict) -> dict:
    same = {"nt": a["nt"] == b["nt"], **{t: a[t] == b[t] for t in TABLES}}
    return {"ok": all(same.values()), "same": same, "a": a, "b": b}


def check(
    extract: Path, fda: Path, work: Path, seeds: tuple[str, str] = ("1", "2"), keep: bool = False
) -> dict:
    work = Path(work)
    outs = [work / f"build_hashseed_{s}" for s in seeds]
    secs = []
    for s, o in zip(seeds, outs, strict=True):
        if o.exists():
            shutil.rmtree(o)
        secs.append(round(build_in_subprocess(extract, fda, o, s), 1))
    res = compare(digests(outs[0]), digests(outs[1]))
    res["seconds"] = secs
    res["hashseeds"] = list(seeds)
    if not keep:
        for o in outs:
            shutil.rmtree(o, ignore_errors=True)
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--extract", required=True, type=Path)
    ap.add_argument("--fda", required=True, type=Path)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    res = check(a.extract, a.fda, a.work, keep=a.keep)
    text = json.dumps(res, indent=1)
    if a.out:
        a.out.write_text(text)
    print(text)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
