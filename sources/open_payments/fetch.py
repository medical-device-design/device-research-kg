"""Fetch CMS Open Payments research-payment CSVs (PY2021+) and two CMS profile tables.

full   : download every research dataset (program year >= 2021) + profiles.
update : compare each dataset's metastore ``modified`` date and download URL with the committed cursor;
         only new / changed program years are downloaded, unchanged files are hard-linked from the
         previous run's raw folder. Exit 3 when nothing changed.

The dataset list comes from the CMS metastore (``/api/1/metastore/schemas/dataset/items``), so a new
program year (e.g. PY2026 in mid-2027) is picked up automatically. Writes ``fetch_info.json`` in the raw
dir (read by transform.py) and a pending cursor (committed by run.sh only after validation passes).

Offline testing: ``OP_METASTORE`` may point to a local JSON file and download URLs may be ``file://``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import urlparse

from common_args import EXIT_FAILED, EXIT_NOTHING_NEW, EXIT_OK, parse_args

from common.http import download, make_session
from common.manifest import Manifest, read_cursor, sha256_file, utc_now_iso, write_pending_cursor

METASTORE = os.environ.get(
    "OP_METASTORE", "https://openpaymentsdata.cms.gov/api/1/metastore/schemas/dataset/items"
)
RESEARCH_TITLE = re.compile(r"^(\d{4}) Research Payment Data$")
MIN_YEAR = 2021
PROFILES = {
    "reporting-entity-profile": "Reporting entity profile information",
    "teaching-hospital-profile": "Teaching Hospital profile information",
}


def load_metastore(session) -> list[dict]:
    if not METASTORE.startswith("http"):
        return json.loads(Path(METASTORE).read_text())
    r = session.get(METASTORE)
    r.raise_for_status()
    return r.json()


def select_datasets(items: list[dict]) -> list[dict]:
    """Research datasets for PY>=2021 plus the two profile tables, as
    [{key, year, cms_id, title, modified, url}] sorted by key."""
    out = []
    for it in items:
        title = (it.get("title") or "").strip()
        urls = [d.get("downloadURL") for d in it.get("distribution", []) if d.get("downloadURL")]
        if not urls:
            continue
        m = RESEARCH_TITLE.match(title)
        if m and int(m.group(1)) >= MIN_YEAR:
            key, year = f"research-{m.group(1)}", int(m.group(1))
        elif title in PROFILES.values():
            key, year = next(k for k, v in PROFILES.items() if v == title), None
        else:
            continue
        out.append(
            {
                "key": key,
                "year": year,
                "cms_id": it.get("identifier"),
                "title": title,
                "modified": it.get("modified"),
                "url": urls[0],
            }
        )
    return sorted(out, key=lambda d: d["key"])


def fetch_one(session, url: str, dest: Path) -> dict:
    if url.startswith("file://"):
        src = Path(urlparse(url).path)
        shutil.copyfile(src, dest)
        return {"path": str(dest), "url": url, "bytes": dest.stat().st_size, "sha256": sha256_file(dest)}
    return download(session, url, dest)


def main() -> int:
    a = parse_args(__doc__)
    m = Manifest(a.run_dir, source="open_payments", mode=a.mode)
    session = make_session(min_interval=1.0, timeout=600)
    datasets = select_datasets(load_metastore(session))
    if not any(d["key"].startswith("research-") for d in datasets):
        print("no research datasets found in the CMS metastore", file=sys.stderr)
        return EXIT_FAILED
    before = read_cursor(a.source_dir) if a.mode == "update" else None
    prev_raw = a.source_dir / "raw" / a.prev_run_id if a.prev_run_id else None
    changed, info = [], []
    for d in datasets:
        fname = Path(urlparse(d["url"]).path).name
        dest = a.raw_dir / fname
        old = (before or {}).get("datasets", {}).get(d["key"])
        reuse = (
            old
            and old.get("modified") == d["modified"]
            and old.get("url") == d["url"]
            and prev_raw is not None
            and (prev_raw / fname).exists()
        )
        if reuse:
            if not dest.exists():
                os.link(prev_raw / fname, dest)
            entry = {**old, "path": str(dest), "reused_from": a.prev_run_id}
        else:
            got = fetch_one(session, d["url"], dest)
            entry = {
                **d,
                "file": fname,
                "path": str(dest),
                "bytes": got["bytes"],
                "sha256": got["sha256"],
                "retrieved_at": utc_now_iso(),
            }
            changed.append(d["key"])
            print(f"downloaded {d['key']} {got['bytes']:,} bytes", flush=True)
        entry.update({k: d[k] for k in ("key", "year", "cms_id", "title", "modified", "url")})
        entry["file"] = fname
        info.append(entry)
        m.add_input(dest, url=d["url"], dataset=d["key"], cms_modified=d["modified"])
    cursor = {
        "datasets": {
            e["key"]: {k: e.get(k) for k in ("modified", "url", "sha256", "file", "retrieved_at", "year")}
            for e in info
        },
        "program_years": sorted(e["year"] for e in info if e["year"]),
    }
    (a.raw_dir / "fetch_info.json").write_text(json.dumps(info, indent=2))
    m.set_cursor(before=before or {}, after=cursor)
    m.set_count("datasets_changed", len(changed))
    m.data.setdefault("notes", {})["changed_datasets"] = changed
    m.save()
    if a.mode == "update" and before and not changed:
        # leave no trace in raw/: drop the hard links made above (the manifest keeps the record)
        for e in info:
            Path(e["path"]).unlink(missing_ok=True)
        (a.raw_dir / "fetch_info.json").unlink(missing_ok=True)
        print("nothing new upstream (all CMS modified dates unchanged)")
        return EXIT_NOTHING_NEW
    write_pending_cursor(a.source_dir, cursor)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
