"""Render MEMO.md to MEMO.html and MEMO.pdf.

Usage: python docs/memo/build_pdf.py   (needs `pip install markdown` and Google Chrome or Chromium)
"""

import pathlib
import shutil
import subprocess
import sys

import markdown

HERE = pathlib.Path(__file__).resolve().parent
CSS = """
@page { size: Letter; margin: 0.6in 0.7in; }
body { font-family: "Helvetica Neue", Arial, sans-serif; font-size: 9.5pt; line-height: 1.3; color: #111; }
h1 { font-size: 15pt; margin: 0 0 6pt; }
h2 { font-size: 11pt; margin: 10pt 0 3pt; border-bottom: 1px solid #bbb; padding-bottom: 1pt; }
p, li { margin: 3pt 0; }
ul, ol { margin: 2pt 0 2pt 0; padding-left: 16pt; }
table { border-collapse: collapse; width: 100%; font-size: 8.5pt; margin: 4pt 0; }
th, td { border: 1px solid #bbb; padding: 2pt 4pt; text-align: left; vertical-align: top; }
code { font-size: 9pt; }
a { color: #0b4f9c; text-decoration: none; }
"""

CHROMES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "chromium",
    "chromium-browser",
    "google-chrome",
]


def main():
    md = (HERE / "MEMO.md").read_text(encoding="utf-8")
    body = markdown.markdown(md, extensions=["tables", "sane_lists"])
    html = f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Memo</title><style>{CSS}</style></head><body>{body}</body></html>"
    (HERE / "MEMO.html").write_text(html, encoding="utf-8")
    chrome = next((c for c in CHROMES if shutil.which(c) or pathlib.Path(c).exists()), None)
    if not chrome:
        sys.exit("No Chrome/Chromium found; MEMO.html written, PDF skipped.")
    subprocess.run(
        [
            chrome,
            "--headless",
            "--disable-gpu",
            "--no-pdf-header-footer",
            f"--print-to-pdf={HERE / 'MEMO.pdf'}",
            (HERE / "MEMO.html").as_uri(),
        ],
        check=True,
        capture_output=True,
    )
    print("wrote", HERE / "MEMO.pdf")


if __name__ == "__main__":
    main()
