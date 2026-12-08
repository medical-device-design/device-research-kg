"""EDA refresh hook for scripts/run.sh (non-fatal step between fetch and transform).

Re-runs eda.py on the just-fetched extract and writes eda.json, figures and pref_code_match.csv to
<source-dir>/eda/<run-id>/. EDA.md is written by hand and is not regenerated; compare the new eda.json
with the numbers quoted in EDA.md when the extract changes.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common_args import EXIT_FAILED, EXIT_OK, parse_args  # noqa: E402

from sources.hc_incidents.eda import eda  # noqa: E402


def main() -> int:
    args = parse_args("Refresh the hc_incidents EDA for this run")
    extract = args.raw_dir / "extract"
    fda = args.raw_dir / "frink" / "product_codes.tsv"
    if not extract.is_dir() or not fda.is_file():
        print(f"EDA skipped: missing {extract} or {fda}", file=sys.stderr)
        return EXIT_FAILED
    out = args.source_dir / "eda" / args.run_dir.name
    eda.main(["--extract", str(extract), "--fda-codes", str(fda), "--out", str(out)])
    print(f"EDA written to {out}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
