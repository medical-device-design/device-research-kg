"""crm_performance fetch: Abbott CRM Product Performance Reports (PPRs) -> --raw-dir.

Stages (env CRM_STAGES, default ``pdf,render,lookups``):

  pdf      read the public index page, discover every "<First|Second> Edition <year>" PDF, download the
           new or changed ones (sha256), refuse anything that is not a complete PDF
  render   two independent text renderings of each in-scope edition, used by the two extractors:
             text/<key>.words.json.gz   pdfplumber words with coordinates, per page   (method A)
             text/<key>.layout.txt      ``pdftotext -layout`` output, pages split by \\f (method B)
  lookups  AccessGUDID search results per model number (gudid/) and FRINK device records for those
           model numbers (frink/), used by transform to build the GUDID links

raw layout
  index.html, editions.json        the index page and what was discovered (url, sha256, status, page count)
  pdf/abbott-ppr-<year>-<n>.pdf    the PDFs (never committed or redistributed: "All Rights Reserved")
  text/, gudid/, frink/            see above

Cursor = {"index_url", "editions": {key: {url, sha256, bytes, etag, last_modified, retrieved_at, path}}}.
``update``: an edition whose URL, ETag/Last-Modified/size are unchanged is hard-linked from the previous raw
folder (sha256 re-checked); otherwise it is downloaded and compared by sha256. Nothing new or changed ->
exit 3. Unchanged editions keep their rendered text and lookups (hard-linked), so the out dir can still be
rebuilt complete.

Env: CRM_OFFLINE_DIR (read index.html + PDFs from a folder instead of the network; tests and drills),
CRM_MAX_EDITION (ignore editions after this key, e.g. 2025-2; used for the update drill),
CRM_STAGES, CRM_MIN_INTERVAL (seconds between requests, default 2).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from common.http import download, make_session  # noqa: E402
from common.manifest import (  # noqa: E402
    Manifest,
    read_cursor,
    sha256_file,
    write_json_atomic,
    write_pending_cursor,
)
from sources.crm_performance import editions as E  # noqa: E402
from sources.crm_performance import scope  # noqa: E402
from sources.crm_performance.common_args import (  # noqa: E402
    EXIT_FAILED,
    EXIT_NOTHING_NEW,
    EXIT_OK,
    parse_args,
)

STAGES = tuple(s.strip() for s in os.environ.get("CRM_STAGES", "pdf,render,lookups").split(",") if s.strip())
# A browser-like Accept header; the User-Agent stays the project's (it identifies us and works).
HEADERS = {"Accept": "text/html,application/pdf;q=0.9,*/*;q=0.8"}


def log(msg: str) -> None:
    print(f"[crm_performance fetch] {msg}", flush=True)


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


class Upstream:
    """Network (polite session) or an offline folder holding index.html and the PDFs by file name."""

    def __init__(self, offline: str | None):
        self.offline = Path(offline) if offline else None
        self.session = None
        if not self.offline:
            self.session = make_session(
                min_interval=float(os.environ.get("CRM_MIN_INTERVAL", "2")), headers=HEADERS
            )

    def index_html(self) -> str:
        if self.offline:
            return (self.offline / "index.html").read_text(encoding="utf-8")
        r = self.session.get(E.INDEX_URL)
        r.raise_for_status()
        return r.text

    def head(self, url: str) -> dict:
        if self.offline:
            p = self.offline / Path(url).name
            return {"etag": None, "last_modified": None, "bytes": p.stat().st_size if p.exists() else None}
        r = self.session.head(url, allow_redirects=True)
        if r.status_code >= 400:
            return {}
        cl = r.headers.get("Content-Length")
        return {"etag": r.headers.get("ETag"), "last_modified": r.headers.get("Last-Modified"),
                "bytes": int(cl) if cl and cl.isdigit() else None}  # fmt: skip

    def get(self, url: str, dest: Path) -> dict:
        if self.offline:
            src = self.offline / Path(url).name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
            return {
                "etag": None,
                "last_modified": None,
                "bytes": dest.stat().st_size,
                "sha256": sha256_file(dest),
            }
        return download(self.session, url, dest)


def fetch_pdfs(a, m: Manifest, before: dict | None) -> tuple[list[dict], bool]:
    """Returns (edition records, anything new or changed?)."""
    up = Upstream(os.environ.get("CRM_OFFLINE_DIR"))
    index_html = up.index_html()
    (a.raw_dir / "index.html").write_text(index_html, encoding="utf-8")
    eds = E.discover(index_html)
    if not eds:
        raise RuntimeError("no editions found on the index page (layout changed?)")
    max_ed = os.environ.get("CRM_MAX_EDITION")
    if max_ed:
        y, n = (int(x) for x in max_ed.split("-"))
        eds = [e for e in eds if (e.year, e.number) <= (y, n)]
    log(f"index lists {len(eds)} editions: {eds[0].key} .. {eds[-1].key}")
    prev = (before or {}).get("editions", {})
    records, changed = [], False
    pdf_dir = a.raw_dir / "pdf"
    for ed in eds:
        dest = pdf_dir / ed.filename
        old = prev.get(ed.key)
        status = "new"
        meta: dict = {}
        if old and old.get("url") == ed.url and old.get("path") and Path(old["path"]).exists():
            h = up.head(ed.url)
            same_headers = (
                bool(h)
                and all(
                    h.get(k) is None or h.get(k) == old.get(k) for k in ("etag", "last_modified", "bytes")
                )
                and any(h.get(k) is not None for k in ("etag", "last_modified", "bytes"))
            )
            if same_headers:
                _link_or_copy(Path(old["path"]), dest)
                if sha256_file(dest) == old["sha256"]:
                    status = "unchanged"
                    meta = {
                        k: old.get(k) for k in ("etag", "last_modified", "bytes", "sha256", "retrieved_at")
                    }
        if status != "unchanged":
            got = up.get(ed.url, dest)
            meta = {"etag": got.get("etag"), "last_modified": got.get("last_modified"), "bytes": got["bytes"],
                    "sha256": got["sha256"], "retrieved_at": utcnow()}  # fmt: skip
            if old and old.get("sha256") == meta["sha256"]:
                status, meta["retrieved_at"] = "unchanged", old.get("retrieved_at", meta["retrieved_at"])
            elif old:
                status = "changed"
        problem = E.pdf_problem(dest)
        if problem:
            raise RuntimeError(f"edition {ed.key} refused: {problem} ({ed.url})")
        changed |= status != "unchanged"
        rec = {**ed.as_dict(), **meta, "status": status, "path": f"pdf/{ed.filename}",
               "in_scope": scope.in_scope(ed.year, ed.number)}  # fmt: skip
        records.append(rec)
        m.add_input(dest, url=ed.url, edition=ed.key, status=status)
        log(f"{ed.key:7} {status:9} {meta['bytes']:>10} bytes  sha256 {meta['sha256'][:12]}")
    delisted = sorted(set(prev) - {e.key for e in eds})
    if delisted:
        log(f"WARNING: editions no longer on the index page (kept from earlier runs): {delisted}")
        for key in delisted:
            old = prev[key]
            if Path(old["path"]).exists():
                fn = Path(old["path"]).name
                _link_or_copy(Path(old["path"]), pdf_dir / fn)
                y, n = (int(x) for x in key.split("-"))
                records.append({"key": key, "year": y, "number": n, "label": old.get("label", key), "url": old["url"],
                                **{k: old.get(k) for k in ("etag", "last_modified", "bytes", "sha256", "retrieved_at")},
                                "status": "delisted", "path": f"pdf/{fn}", "in_scope": scope.in_scope(y, n)})  # fmt: skip
    records.sort(key=lambda r: (r["year"], r["number"]))
    return records, changed


def main() -> int:
    a = parse_args(__doc__)
    m = Manifest(a.run_dir, source="crm_performance", mode=a.mode)
    before = read_cursor(a.source_dir) if a.mode == "update" else None
    prev_raw = a.source_dir / "raw" / a.prev_run_id if a.prev_run_id else None
    try:
        if "pdf" in STAGES:
            records, changed = fetch_pdfs(a, m, before)
        else:
            records = json.loads((a.raw_dir / "editions.json").read_text())["editions"]
            for r in records:  # the scope is code, not data: never trust a stored flag
                r["in_scope"] = scope.in_scope(r["year"], r["number"])
            changed = True
        write_json_atomic(
            a.raw_dir / "editions.json",
            {"index_url": E.INDEX_URL, "fetched_at": utcnow(), "editions": records},
        )
        if a.mode == "update" and before and not changed:
            log("nothing new or changed upstream")
            m.set_cursor(before=before, after=before)
            m.step("fetch", "nothing_new")
            m.save()
            return EXIT_NOTHING_NEW
        if "render" in STAGES:
            from sources.crm_performance import render

            render.render_all(a.raw_dir, records, prev_raw, log)
        if "lookups" in STAGES:
            from sources.crm_performance import linking

            linking.fetch_lookups(a.raw_dir, prev_raw, log)
    except Exception as e:  # noqa: BLE001
        log(f"FAILED: {e!r}")
        m.step("fetch", "failed", error=repr(e)[:500])
        m.save()
        return EXIT_FAILED
    after = {
        "index_url": E.INDEX_URL,
        "editions": {
            r["key"]: {
                **{
                    k: r.get(k)
                    for k in ("url", "label", "sha256", "bytes", "etag", "last_modified", "retrieved_at")
                },
                "path": str((a.raw_dir / r["path"]).resolve()),
            }  # fmt: skip
            for r in records
        },
    }
    m.set_cursor(before=before or {}, after=after)
    m.set_count("editions_listed", len(records))
    m.set_count("editions_in_scope", sum(1 for r in records if r["in_scope"]))
    m.set_count("editions_new_or_changed", sum(1 for r in records if r["status"] in ("new", "changed")))
    write_pending_cursor(a.source_dir, after)
    m.step("fetch", "ok")
    m.save()
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
