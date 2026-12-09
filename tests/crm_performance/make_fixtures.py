"""Rebuild tests/crm_performance/fixtures/edition_2026_1 (a raw folder) from a full raw folder (run by hand, not by pytest).

The fixture is a raw folder as fetch.py writes it, cut down to one edition (2026-1) and six pages; every
other page is kept but emptied so page numbers stay the PDF's. No PDF is included (tests never need one):
only the two text renderings of those pages, which are tables of facts (model numbers, counts, rates), and
the FRINK / AccessGUDID lookups of the models on them.

  p19, p20  CD3365-40Q advisory / non-advisory population detail pages (p20 prints '5,5517', a listed
            unparsable value)
  p40       generator US malfunction summary, with compromised therapy (dagger rows)
  p122      7122Q lead detail page (malfunction hierarchy, acute / chronic observations, survival)
  p131      lead US malfunction summary
  p135      PM2160 detail page with a stray printed column (adjudicated page)

  python -I tests/crm_performance/make_fixtures.py <full raw dir>
"""

from __future__ import annotations

import csv
import gzip
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "fixtures" / "edition_2026_1"
EDITION = "2026-1"
PAGES = (19, 20, 40, 122, 131, 135)


def main(src: Path) -> int:
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "text").mkdir(parents=True)
    pages = (src / "text" / f"{EDITION}.layout.txt").read_text(encoding="utf-8").rstrip("\f").split("\f")
    kept = [p if i in PAGES else "" for i, p in enumerate(pages, 1)]
    (OUT / "text" / f"{EDITION}.layout.txt").write_text("\f".join(kept) + "\f", encoding="utf-8")
    words = json.loads(gzip.open(src / "text" / f"{EDITION}.words.json.gz", "rt", encoding="utf-8").read())
    for p in words["pages"]:
        if p["page"] not in PAGES:
            p["words"] = []
    with gzip.GzipFile(OUT / "text" / f"{EDITION}.words.json.gz", "wb", mtime=0) as fh:
        fh.write(json.dumps(words, separators=(",", ":"), sort_keys=True).encode())
    shutil.copyfile(src / "text" / f"{EDITION}.render.json", OUT / "text" / f"{EDITION}.render.json")
    eds = json.loads((src / "editions.json").read_text())
    eds["editions"] = [e for e in eds["editions"] if e["key"] == EDITION]
    (OUT / "editions.json").write_text(json.dumps(eds, indent=1, sort_keys=True), encoding="utf-8")

    sys.path.insert(0, str(HERE.parents[1]))
    from sources.crm_performance import extract_layout, models

    cells, _, _ = extract_layout.extract_text("\f".join(kept), EDITION)
    ms = set()
    for c in cells:
        try:
            ms.update(models.expand(c["row"]))
        except ValueError:
            pass
    (OUT / "frink").mkdir()
    for name, keycol in (("matches.tsv", "model"),):
        with open(src / "frink" / name, encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh, delimiter="\t"))
        rows = [r for r in rows if r[keycol] in ms]
        devs = {r["device"] for r in rows}
        _write(OUT / "frink" / name, rows)
    with open(src / "frink" / "devices.tsv", encoding="utf-8", newline="") as fh:
        _write(
            OUT / "frink" / "devices.tsv",
            [r for r in csv.DictReader(fh, delimiter="\t") if r["device"] in devs],
        )
    (OUT / "gudid").mkdir()
    for m in sorted(ms):
        f = src / "gudid" / f"{m}.json"
        if f.exists():
            shutil.copyfile(f, OUT / "gudid" / f.name)
    shutil.copyfile(src / "lookups.json", OUT / "lookups.json")
    print(f"fixture: {len(PAGES)} pages, {len(cells)} cells (B), {len(ms)} models, {len(devs)} FRINK devices")
    return 0


def _write(p: Path, rows: list[dict]) -> None:
    with open(p, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
