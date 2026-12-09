"""Abbott CRM Product Performance Report (PPR) editions: discovery from the public index page and
sanity checks on the downloaded PDFs.

The index page lists every edition as a link whose text is "<First|Second> Edition <year>" (the current
one is prefixed "Current Performance Report — "). Edition key = ``<year>-<1|2>`` (e.g. ``2025-2``).
PDFs are untrusted input: we only read bytes, never execute anything from them.
"""

from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urljoin

INDEX_URL = "https://www.cardiovascular.abbott/us/en/hcp/products/performance-report.html"
_ANCHOR = re.compile(r"<a\b[^>]*?href=\"([^\"]+?\.pdf)\"[^>]*>(.*?)</a>", re.S | re.I)
_LABEL = re.compile(r"\b(First|Second)\s+Edition\s+((?:19|20)\d\d)\b", re.I)
_TAGS = re.compile(r"<[^>]+>")


@dataclass(frozen=True)
class Edition:
    key: str  # 2025-2
    year: int
    number: int  # 1 = First Edition, 2 = Second Edition
    label: str  # "Second Edition 2025"
    url: str

    def as_dict(self) -> dict:
        return asdict(self)

    @property
    def filename(self) -> str:
        return f"abbott-ppr-{self.key}.pdf"


def discover(index_html: str, base_url: str = INDEX_URL) -> list[Edition]:
    """Every "<First|Second> Edition <year>" PDF link on the index page, sorted by (year, number).
    Raises ValueError if two links claim the same edition with different URLs."""
    found: dict[str, Edition] = {}
    for href, inner in _ANCHOR.findall(index_html):
        text = html.unescape(re.sub(r"\s+", " ", _TAGS.sub(" ", inner))).strip()
        m = _LABEL.search(text)
        if not m:
            continue
        number = 1 if m.group(1).lower() == "first" else 2
        year = int(m.group(2))
        key = f"{year}-{number}"
        ed = Edition(
            key, year, number, f"{m.group(1).title()} Edition {year}", urljoin(base_url, html.unescape(href))
        )
        if key in found and found[key].url != ed.url:
            raise ValueError(f"edition {key} listed with two URLs: {found[key].url} / {ed.url}")
        found[key] = ed
    return sorted(found.values(), key=lambda e: (e.year, e.number))


def pdf_problem(path: str | Path, min_bytes: int = 50_000) -> str | None:
    """None if the file looks like a complete PDF, else the reason it is refused (truncated download,
    HTML error page, wrong type). Structural only: page parsing errors are caught later by the parsers."""
    p = Path(path)
    size = p.stat().st_size
    if size < min_bytes:
        return f"too small ({size} bytes)"
    with open(p, "rb") as fh:
        head = fh.read(1024)
        fh.seek(max(0, size - 2048))
        tail = fh.read()
    if not head.startswith(b"%PDF-"):
        return "does not start with %PDF- (not a PDF)"
    if b"%%EOF" not in tail:
        return "no %%EOF marker in the last 2 KB (truncated or corrupted)"
    return None
