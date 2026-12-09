"""Render each in-scope edition twice, once per extraction method, into raw/text/.

  <key>.words.json.gz   method A: pdfplumber words with coordinates, per page (extract_plumber.render)
  <key>.layout.txt      method B: ``pdftotext -layout`` text, pages split by form feeds (extract_layout.render)
  <key>.render.json     sha256 of the PDF each rendering was made from, tool versions, sizes

An edition whose PDF sha256 equals the one recorded in the previous raw folder's render.json is hard-linked
from there instead of rendered again. The PDFs are untrusted input: both renderers only read them (pdfplumber
in a worker process, pdftotext as a subprocess); nothing in a PDF is executed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from common.manifest import sha256_file, write_json_atomic


def _versions() -> dict:
    import pdfplumber

    r = subprocess.run(["pdftotext", "-v"], capture_output=True, check=False)
    pv = (r.stderr or r.stdout).decode("utf-8", "replace").splitlines()
    return {"pdfplumber": pdfplumber.__version__, "pdftotext": pv[0].strip() if pv else "unknown"}


def _render_one(pdf: str, words_out: str, layout_out: str) -> dict:
    from sources.crm_performance import extract_layout, extract_plumber

    doc = extract_plumber.render(pdf)
    extract_plumber.save_words(doc, words_out)
    text = extract_layout.render(pdf)
    Path(layout_out).write_text(text, encoding="utf-8")
    # pdftotext ends every page with a form feed, the last one included
    return {"pages_words": len(doc["pages"]), "pages_layout": len(text.rstrip("\f").split("\f"))}


def _link(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def render_all(raw_dir: Path, records: list[dict], prev_raw: Path | None, log) -> dict:
    out_dir = raw_dir / "text"
    out_dir.mkdir(parents=True, exist_ok=True)
    versions = _versions()
    todo = []
    reused = 0
    for r in records:
        if not r.get("in_scope"):
            continue
        key = r["key"]
        pdf = raw_dir / r["path"]
        sha = sha256_file(pdf)
        if sha != r["sha256"]:
            raise RuntimeError(f"{key}: PDF sha256 changed since fetch")
        names = (f"{key}.words.json.gz", f"{key}.layout.txt", f"{key}.render.json")
        if prev_raw is not None and all((prev_raw / "text" / n).exists() for n in names):
            meta = json.loads((prev_raw / "text" / names[2]).read_text())
            if meta.get("pdf_sha256") == sha and meta.get("versions") == versions:
                for n in names:
                    _link(prev_raw / "text" / n, out_dir / n)
                reused += 1
                continue
        todo.append(
            (key, sha, str(pdf), str(out_dir / names[0]), str(out_dir / names[1]), out_dir / names[2])
        )
    workers = max(1, min(int(os.environ.get("CRM_RENDER_WORKERS", "3")), len(todo) or 1))
    log(
        f"render: {len(todo)} edition(s) to render with {workers} worker(s), {reused} reused from the previous run"
    )
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {key: (ex.submit(_render_one, pdf, w, lt), sha, meta) for key, sha, pdf, w, lt, meta in todo}
        for key, (fut, sha, meta_path) in sorted(futs.items()):
            info = fut.result()
            if info["pages_words"] != info["pages_layout"]:
                raise RuntimeError(f"{key}: renderings disagree on the page count {info}")
            write_json_atomic(meta_path, {"edition": key, "pdf_sha256": sha, "versions": versions, **info})
            log(f"render: {key} {info['pages_words']} pages")
    return {"rendered": len(todo), "reused": reused, "versions": versions}
