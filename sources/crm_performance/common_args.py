"""Standard CLI flags (sources/README.md) for crm_performance. Same flags as ``_template/common_args.py``.

crm_performance modules import each other as ``sources.crm_performance.<module>`` (never by flat names such
as ``transform`` or ``iri``, which other sources also use), so this file only makes the repo root importable.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EXIT_OK, EXIT_FAILED, EXIT_NOTHING_NEW = 0, 1, 3


def parse_args(description: str, argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument("--run-dir", required=True, type=Path, help="<root>/<key>/runs/<run-id>: manifest, logs")
    ap.add_argument("--mode", required=True, choices=("full", "update"))
    ap.add_argument("--source-dir", type=Path, help="<root>/<key>: cursor.json lives here")
    ap.add_argument("--raw-dir", type=Path, help="<root>/<key>/raw/<run-id>: downloads of this run")
    ap.add_argument("--out-dir", type=Path, help="<root>/<key>/out/<run-id>: the COMPLETE graph of this run")
    ap.add_argument("--prev-run-id", help="run id of the last successful run (absent on the first run)")
    a = ap.parse_args(argv)
    a.run_id = a.run_dir.name
    a.source_dir = a.source_dir or a.run_dir.parent.parent
    a.raw_dir = a.raw_dir or a.source_dir / "raw" / a.run_id
    a.out_dir = a.out_dir or a.source_dir / "out" / a.run_id
    for d in (a.run_dir, a.raw_dir, a.out_dir):
        d.mkdir(parents=True, exist_ok=True)
    return a
