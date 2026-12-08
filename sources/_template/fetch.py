"""TEMPLATE fetch: download (full) or the delta since the committed cursor (update).
Writes raw files to --raw-dir, records inputs in manifest.json, writes a PENDING cursor
(run.sh commits it only after validation passes). Exit 3 = nothing new upstream."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from common_args import EXIT_NOTHING_NEW, EXIT_OK, parse_args

from common.manifest import Manifest, read_cursor, sha256_file, write_pending_cursor

# The template "downloads" a local fixture so it runs offline in tests. A real source uses
# common.http.make_session() + common.http.download().
FIXTURE = Path(os.environ.get("TEMPLATE_FIXTURE", Path(__file__).parent / "fixture.csv"))


def main() -> int:
    a = parse_args(__doc__)
    m = Manifest(a.run_dir, source="_template", mode=a.mode)
    before = read_cursor(a.source_dir) if a.mode == "update" else None
    digest = sha256_file(FIXTURE)
    if before and before.get("sha256") == digest:
        m.set_cursor(before=before, after=before)
        m.save()
        return EXIT_NOTHING_NEW
    dest = a.raw_dir / FIXTURE.name
    shutil.copyfile(FIXTURE, dest)
    m.add_input(dest, url=f"file://{FIXTURE}")
    after = {"sha256": digest}
    m.set_cursor(before=before or {}, after=after)
    write_pending_cursor(a.source_dir, after)
    m.save()
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
