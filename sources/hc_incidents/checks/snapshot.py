"""Refresh the competency snapshot (``queries/expected.json``) from a validated run.

validate.py compares every competency answer with this snapshot: on the snapshot's own extract any
difference fails; on a new extract the differences are listed for review. After reviewing them, refresh:

    python -m sources.hc_incidents.checks.snapshot --run-dir <runs/ID> --extract <raw/ID/extract>
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sources.hc_incidents.validate import QUERIES, extract_digest  # noqa: E402


def snapshot(results: dict, digest: str, run_id: str) -> dict:
    out = {
        "_note": f"Competency answers of run {run_id}; validate.py requires them to match exactly on this "
        "extract and lists differences for review on a new one. Refresh with checks/snapshot.py.",
        "_extract_sha256": digest,
    }
    for name, r in sorted(results.items()):
        if r.get("status") == "skip":
            continue
        out[name] = {k: r[k] for k in ("rows", "first_row", "rows_sha256")}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", required=True, type=Path, help="holds competency_results.json")
    ap.add_argument("--extract", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=QUERIES / "expected.json")
    a = ap.parse_args(argv)
    results = json.loads((a.run_dir / "competency_results.json").read_text())
    if any(r.get("status") == "fail" for r in results.values()):
        print("refusing: some competency queries failed in this run", file=sys.stderr)
        return 1
    snap = snapshot(results, extract_digest(a.extract), a.run_dir.name)
    a.out.write_text(json.dumps(snap, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {a.out} ({len(snap) - 2} queries)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
