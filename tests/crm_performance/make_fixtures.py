"""Build the SYNTHETIC test fixture tests/crm_performance/fixtures/edition_2026_1 (run by hand, not by pytest).

The report is "All Rights Reserved", so no report text is committed. The fixture is a raw folder in the shape
fetch.py writes (one edition, key 2026-1), whose six pages are synthetic: the page LAYOUT of six report pages
(where columns, headings and rows sit, so that both extractors meet the real layout problems) is kept, and every
fact is replaced:

  model numbers   a fixed digit permutation (7122Q -> 2077Q, CD3365-40Q -> CD4458-40Q): made-up numbers of
                  the same shape; lead-length catalogue numbers in the GUDID lookups follow (7122Q-52 -> 2077Q-52)
  family names    made-up words of the same length (generic device words such as CRT-D, DR, DF4 are kept)
  counts          per model and population, quantities x a and denominators (registered, active, sales,
                  sample sizes) x b + c, with random a, b, c (seeded): sums, sub-category limits, active <=
                  registered and count <= denominator still hold
  rates           recomputed from the new counts and denominators (printed as the report prints them)
  survival        100 - (100 - s) * f with a random f per model (curves stay non-increasing); standard errors x f
  approval dates  three years earlier; percent returned x 0.8; longevity x 1.2
  prose           footnotes replaced; the running footer reads "SYNTHC FIXTURE NOTREALDATA SAMPLE ... / PAGE n";
                  kept: section titles, row / column labels (category names) and the one-line table-end
                  pointers the parsers use as markers ("Definitions of malfunction categories can be found ...")

Every other page is kept empty so page numbers stay those of the layout. The pages (layout of 2026-1):

  p19, p20  a CRT-D detail page per population (non-advisory / battery advisory); p20 keeps the malformed
            denominator ('5,5517' -> a malformed synthetic value), a listed unparsable value
  p40       generator US malfunction summary with dagger (advisory) rows
  p122      lead detail page (malfunction hierarchy, acute / chronic observations, survival)
  p128      lead survival probability summary; one row is printed the way 2024-1 p156 printed its rows:
            1-year value in the FAMILY column, the rest shifted one column left (Y1_IN_FAMILY); a second
            such row fills every year column and prints a stale value under "10 YEAR" (STALE_LAST)
  p131      lead US malfunction summary
  p135      pacemaker detail page with a stray printed column (an adjudicated page)

The two renderings stay token-for-token aligned: each token is rewritten once in the pdftotext layout text, and
the pdfplumber word in the same reading position gets the same new text (right edge kept). The FRINK / AccessGUDID
lookups (public registry data) are kept for the renamed models, with model numbers and brand words renamed.
The fixture's own rule files (adjudications, source anomalies, label corrections) are in fixtures/.../rules and
are written by hand after looking at what the build reports (tests set CRM_RULES_DIR to that folder).

  python -I tests/crm_performance/make_fixtures.py <full raw dir with 2026-1>
"""

from __future__ import annotations

import csv
import difflib
import gzip
import hashlib
import json
import random
import re
import shutil
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "fixtures" / "edition_2026_1"
EDITION = "2026-1"
PAGES = (19, 20, 40, 122, 128, 131, 135)
# the 2024-1 / 2025-1 layout fault (D19): a survival summary row printed with its 1-year value in the FAMILY
# column and every later value one column to the left; reproduced on this row of p128 in both renderings
Y1_IN_FAMILY = (128, "LDA210")
# the same fault on a row that fills every year column (2024-1 / 2025-1, e.g. 2025-1 5610): the value left under
# the last year header ("10 YEAR") reprints the previous edition's 10-year value; here a made-up value 0.21 above
# the row's last one (so read as year 11 it would also make the curve rise)
STALE_LAST = (128, "7122Q")
SEED = 20261210
DIGITS = str.maketrans("0123456789", "3074185296")  # d -> (7d + 3) mod 10
GENERIC = {"CRT-D", "CRT-P", "ICD", "DR", "SR", "VR", "HF", "XL", "MRI", "RF", "ST", "SDX", "DF4", "DF-1", "IS-1",
           "+", "S", "P", "Q", "MP", "LLHH", "&", "-", "/"}  # fmt: skip
FOOTER = {"ABBOTT": "SYNTHC", "PRODUCT": "FIXTURE", "PERFORMANCE": "NOTREALDATA", "REPORT": "SAMPLE"}
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")  # fmt: skip
NUM = re.compile(r"^<?\d[\d,.]*%?$")
INT = re.compile(r"^\d{1,3}(,\d{3})+$|^\d+$")
PCT = re.compile(r"^(<)?(\d+\.\d+)%$")
MODEL_TOKEN = re.compile(r"^(?:[A-Z]{1,5}-?)?\d{2,5}[A-Z]{0,4}(?:-\d{2}[A-Z]{0,2})?$")


# ---- names -------------------------------------------------------------------------------------------------
def fake_model(m: str) -> str:
    """digits of the model part permuted; a '-NN' length/connector suffix is kept ('CD3365-40Q' -> 'CD4458-40Q')"""
    mm = re.match(r"^([A-Z]*-?)(\d+)(.*)$", m)
    if not mm:
        return m
    return mm.group(1) + mm.group(2).translate(DIGITS) + mm.group(3)


def fake_word(w: str, rng: random.Random) -> str:
    core = re.sub(r"[™®†*]+$", "", w)
    tail = w[len(core) :]
    cons, vow = "bcdfgklmnprstvz", "aeiou"
    out = "".join(
        (cons if i % 2 == 0 else vow)[rng.randrange(len(cons if i % 2 == 0 else vow))]
        for i in range(len(core))
    )
    if core.isupper() and len(core) > 1:
        out = out.upper()
    elif core[:1].isupper():
        out = out[:1].upper() + out[1:]
    return out + tail


# ---- numbers -----------------------------------------------------------------------------------------------
def fmt_int(n: int, like: str) -> str:
    """a quantity: thousands separator only where the report prints one"""
    return f"{n:,}" if "," in like else str(n)


def fmt_den(n: int) -> str:
    """a denominator (registered, active, sample size): always with a thousands separator, as printed"""
    return f"{n:,}"


def fmt_rate(q: int, d: int) -> str:
    if q == 0:
        return "0.00%"
    x = Decimal(q) * 100 / Decimal(d)
    if x < Decimal("0.01"):
        return "<0.01%"
    return f"{x.quantize(Decimal('0.01'), ROUND_HALF_UP)}%"


def fmt_pct(x: Decimal, like: str) -> str:
    places = len(like.rstrip("%").split(".")[1])
    return f"{x.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP)}%"


class Factors:
    def __init__(self, rng: random.Random):
        self.a = rng.randint(2, 5)  # quantities
        self.b = rng.randint(2, 5)  # denominators
        self.c_reg = rng.randint(1, 9)
        self.c_act = rng.randint(0, self.c_reg)
        self.f = Decimal(rng.randint(110, 150)) / 100  # survival: distance to 100 % x f

    def den(self, n: int, kind: str = "reg") -> int:
        return n * self.b + (self.c_reg if kind == "reg" else self.c_act if kind == "act" else 0)


def malformed(tok: str) -> str:
    return tok.translate(DIGITS)


# ---- one page ----------------------------------------------------------------------------------------------
def rewrite_page(text: str, mmap: dict, wmap: dict, factors) -> tuple[str, list[str], list[str]]:
    """-> (new page text, old tokens in reading order, new tokens in reading order)"""
    lines = text.split("\n")
    is_detail = any(re.match(r"^MODELS? ", ln) for ln in lines)
    pop_detail = (
        "adv" if re.search(r"\(BATTERY ADVISORY POPULATION\)|\(ADVISORY POPULATION\)", text) else "rest"
    )
    detail_group = None
    page_den = None
    if is_detail:
        mline = next(ln for ln in lines if re.match(r"^MODELS? ", ln))
        detail_group = "+".join(
            sorted(t.rstrip("*,") for t in mline.split()[1:] if MODEL_TOKEN.match(t.rstrip("*,")))
        )
        for ln in lines:
            m = re.search(r"Registered US Implants\s+(\S+)", ln)
            if m and INT.match(m.group(1)):
                page_den = int(m.group(1).replace(",", ""))
    dagger_groups = {_row_group(ln, mmap) for ln in lines if "†" in ln and _row_group(ln, mmap)}
    olds, news, out_lines = [], [], []
    for ln in lines:
        toks = [(m.start(), m.end(), m.group()) for m in re.finditer(r"\S+", ln)]
        new = [t for _, _, t in toks]
        u = " ".join(new)
        grp = _row_group(ln, mmap)
        if grp:  # ---- a summary row
            fac = factors(grp, "adv" if "†" in ln or grp in dagger_groups and "†" in ln else "rest")
            nums = [i for i, t in enumerate(new) if NUM.match(t) or re.match(r"^[A-Z][a-z]{2}-\d{2}$", t)]
            den, ints_seen = None, 0
            for k, i in enumerate(nums):
                t = new[i]
                if re.match(r"^[A-Z][a-z]{2}-\d{2}$", t):  # approval 'Oct-15'
                    new[i] = f"{t[:4]}{(int(t[4:]) - 3) % 100:02d}"
                    continue
                nxt = new[nums[k + 1]] if k + 1 < len(nums) else ""
                if INT.match(t) and den is None:
                    den = fac.den(int(t.replace(",", "")))
                    new[i] = fmt_den(den)
                    ints_seen = 1
                elif INT.match(t) and ints_seen == 1 and INT.match(nxt) and not PCT.match(new[nums[k - 1]]):
                    new[i] = fmt_den(fac.den(int(t.replace(",", "")), "act"))  # estimated active
                    ints_seen = 2
                elif INT.match(t) and PCT.match(nxt):
                    q = int(t) * fac.a
                    new[i] = fmt_int(q, t)
                    new[nums[k + 1]] = fmt_rate(q, den) if den else nxt
                elif PCT.match(t) and k > 0 and den and new[nums[k - 1]] == fmt_den(den):
                    new[i] = fmt_pct(Decimal(PCT.match(t).group(2)) * Decimal("0.8"), t)  # percent returned
                elif PCT.match(t) and all(PCT.match(new[j]) for j in nums):  # a survival summary row
                    new[i] = fmt_pct(100 - (100 - Decimal(PCT.match(t).group(2))) * fac.f, t)
        elif is_detail:  # ---- a detail page line: label segments followed by their numbers
            fac = factors(detail_group, pop_detail)
            if u.startswith("SURVIVAL PROBABILITY "):
                for i, t in enumerate(new):
                    if PCT.match(t):
                        new[i] = fmt_pct(100 - (100 - Decimal(PCT.match(t).group(2))) * fac.f, t)
            elif u.startswith("± 1 STANDARD ERROR"):
                for i, t in enumerate(new):
                    if PCT.match(t):
                        new[i] = fmt_pct(Decimal(PCT.match(t).group(2)) * fac.f, t)
            elif u.startswith("SAMPLE SIZE") or u.startswith("EFFECTIVE SAMPLE SIZE"):
                for i, t in enumerate(new):
                    if INT.match(t):
                        new[i] = fmt_den(int(t.replace(",", "")) * fac.b)
            elif not u.startswith("YEAR ") and not re.fullmatch(r"[\d% ]+", u):
                _detail_segments(new, fac, page_den)
        # ---- names: models (labels only), family / brand words, footer words, footnotes
        for i, t in enumerate(new):
            base = t.rstrip("*,†")
            if (grp or (is_detail and re.match(r"^MODELS? ", ln))) and "/" not in t and base in mmap:
                new[i] = mmap[base] + t[len(base) :]
            elif grp and i == 0:
                new[i] = re.sub(r"[A-Z0-9-]+", lambda m: mmap.get(m.group(), m.group()), t)
            elif t in wmap:
                new[i] = wmap[t]
            elif t in FOOTER and "PAGE" in u:
                new[i] = FOOTER[t]
        if u.startswith("*") and len(u) > 30:  # a prose footnote
            new = ["*Synthetic", "fixture", "footnote."]
            toks = toks[:3] if len(toks) >= 3 else toks
            ln = " ".join(new)
            olds += [t for _, _, t in toks]
            news += new[: len(toks)]
            out_lines.append(ln)
            continue
        olds += [t for _, _, t in toks]
        news += new
        out_lines.append(_respace(ln, toks, new))
    return "\n".join(out_lines), olds, news


def _row_group(ln: str, mmap: dict) -> str | None:
    t = ln.split()
    if not t:
        return None
    lab = t[0].rstrip("*,†")
    parts = re.split(r"[/&,]", lab)
    first = parts[0]
    if first not in mmap:
        return None
    ms = [first] + [(re.sub(r"[A-Z]+$", "", first) + p if p.isalpha() else p) for p in parts[1:] if p]
    if len(t) > 2 and t[1] == "&":
        ms.append(t[2].rstrip(","))
    return "+".join(sorted(ms))


def _detail_segments(new: list[str], fac: Factors, page_den: int | None) -> None:
    i = 0
    label: list[str] = []
    while i < len(new):
        if not NUM.match(new[i]):
            label.append(new[i])
            i += 1
            continue
        j = i
        while j < len(new) and NUM.match(new[j]):
            j += 1
        lab = " ".join(label)
        seg = list(range(i, j))
        if lab.endswith("Registered US Implants") and INT.match(new[i]):
            new[i] = fmt_den(fac.den(int(new[i].replace(",", ""))))
        elif lab.endswith("Estimated Active US Implants"):
            t = new[i]
            new[i] = fmt_den(fac.den(int(t.replace(",", "")), "act")) if INT.match(t) else malformed(t)
        elif lab.endswith("Normal Battery Depletion") and INT.match(new[i]):
            new[i] = fmt_int(int(new[i].replace(",", "")) * fac.b, new[i])
        elif lab.endswith(MONTHS) and re.fullmatch(r"\d{4}", new[i]):  # 'US Regulatory Approval June 2013'
            new[i] = str(int(new[i]) - 3)
        elif lab.endswith("Total Returned for Analysis"):
            for k in seg:
                if INT.match(new[k]):
                    new[k] = fmt_int(int(new[k].replace(",", "")) * fac.a, new[k])
        elif lab.endswith("Estimated Longevity") and re.fullmatch(r"\d+(\.\d+)?", new[i]):
            new[i] = str((Decimal(new[i]) * Decimal("1.2")).quantize(Decimal("0.1"), ROUND_HALF_UP))
        elif len(seg) >= 2 and INT.match(new[i]) and PCT.match(new[i + 1]) and page_den:
            k = i
            while k + 1 < j:  # (qty, rate) pairs; a stray extra value beside them is kept as printed
                if INT.match(new[k]) and PCT.match(new[k + 1]):
                    q = int(new[k]) * fac.a
                    new[k], new[k + 1] = fmt_int(q, new[k]), fmt_rate(q, fac.den(page_den))
                    k += 2
                else:  # a stray printed value beside the pairs: made up as well (x a, minus one)
                    if INT.match(new[k]) and int(new[k]):
                        new[k] = str(int(new[k]) * fac.a - 1)
                    k += 1
        label = []
        i = j


def _respace(line: str, toks: list[tuple[int, int, str]], new: list[str]) -> str:
    """put each new token where the old one was, right edge kept (pad on the left; a longer token takes spaces
    from its left, keeping at least one)"""
    chars = list(line)
    for (s, e, old), nw in sorted(zip(toks, new, strict=True), key=lambda x: -x[0][0]):
        if nw == old:
            continue
        start = e - len(nw)
        if start < s:
            lo = s
            while lo > 0 and chars[lo - 1] == " " and (lo - 2 < 0 or chars[lo - 2] == " "):
                lo -= 1
            if start < lo:  # no room on the left: extend to the right instead
                chars[s:e] = list(nw)
                continue
        chars[min(s, start) : e] = list(nw.rjust(e - min(s, start)))
    return "".join(chars)


# ---- words json: the same new tokens, by reading-order alignment -----------------------------------------------
def rewrite_words(words: list[list], olds: list[str], news: list[str], wmap: dict, mmap: dict) -> list[list]:
    ws = sorted(words, key=lambda x: (round(x[3]), x[1]))
    lines: list[list] = []
    for w in ws:
        if lines and abs(lines[-1][0][3] - w[3]) <= 3:
            lines[-1].append(w)
        else:
            lines.append([w])
    flat = [w for ln in lines for w in sorted(ln, key=lambda x: x[1])]
    sm = difflib.SequenceMatcher(a=[w[0] for w in flat], b=olds, autojunk=False)
    newtext = {}
    for tag, i1, i2, j1, _j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                newtext[id(flat[i1 + k])] = news[j1 + k]
    out = []
    for w in words:
        t = newtext.get(id(w))
        if t is None:  # not aligned (e.g. a heading printed in another order): names only
            t = wmap.get(w[0], FOOTER.get(w[0], mmap.get(w[0].rstrip("*,"), w[0])))
        x0, x1 = w[1], w[2]
        if len(t) != len(w[0]) and w[0]:
            x0 = round(x1 - (x1 - x0) * len(t) / len(w[0]), 2)
        out.append([t, x0, x1, *w[3:]])
    return out


def y1_into_family(text: str, words: list[list], label: str, stale: bool = False) -> tuple[str, list[list]]:
    """print the row's first percent where its family name was and each later percent one column left; with
    stale, a further value is printed under the last year header (0.21 above the row's last value)"""
    lines = text.split("\n")
    k = next(i for i, ln in enumerate(lines) if ln.split()[:1] == [label])
    ln = lines[k]
    toks = [(m.start(), m.end(), m.group()) for m in re.finditer(r"\S+", ln)]
    pct = [t for t in toks if PCT.match(t[2])]
    fam = [t for t in toks[1:] if not PCT.match(t[2])]
    chars = list(ln[: fam[0][0]].ljust(len(ln)))
    for (s, _e, _t), (_s2, _e2, t2) in zip([fam[0]] + pct[:-1], pct, strict=True):  # value j -> slot j-1
        e = s + len(t2) if s == fam[0][0] else _e
        chars[e - len(t2) : e] = list(t2)
    if stale:
        s0, e0, t0 = pct[-1]
        st = f"{Decimal(t0.rstrip('%')) + Decimal('0.21'):.2f}%"
        chars[e0 - len(st) : e0] = list(st)
    lines[k] = "".join(chars).rstrip()
    # words: the same row (top of the label word)
    lab = next(w for w in words if w[0] == label)
    row = sorted([w for w in words if abs(w[3] - lab[3]) <= 1 and w is not lab], key=lambda w: w[1])
    wf = [w for w in row if not PCT.match(w[0])]
    wp = [w for w in row if PCT.match(w[0])]
    slots = [(wf[0][1], wf[0][1] + (wp[0][2] - wp[0][1]))] + [(w[1], w[2]) for w in wp[:-1]]
    moved = [[w[0], x0, x1, *w[3:]] for w, (x0, x1) in zip(wp, slots, strict=True)]
    if stale:
        st = f"{Decimal(wp[-1][0].rstrip('%')) + Decimal('0.21'):.2f}%"
        moved.append([st, *wp[-1][1:]])
    gone = {id(w) for w in row}
    out = [w for w in words if id(w) not in gone] + moved
    return "\n".join(lines), out


# ---- main ----------------------------------------------------------------------------------------------------
def main(src: Path) -> int:
    sys.path.insert(0, str(HERE.parents[1]))
    from sources.crm_performance import extract_layout, models

    rng = random.Random(SEED)
    pages = (src / "text" / f"{EDITION}.layout.txt").read_text(encoding="utf-8").rstrip("\f").split("\f")
    kept = {i: p for i, p in enumerate(pages, 1) if i in PAGES}
    cells, _, _ = extract_layout.extract_text(
        "\f".join(p if i in PAGES else "" for i, p in enumerate(pages, 1)), EDITION
    )
    real_models: set[str] = set()
    fams: set[str] = set()
    for c in cells:
        try:
            real_models.update(models.expand(c["row"]))
        except ValueError:
            pass
        if c["field"] in ("family", "insulation"):
            fams.add(str(c["raw"]))
    for p in kept.values():  # the family heading above "MODEL ..." on detail pages
        ls = [ln.strip() for ln in p.split("\n") if ln.strip()]
        for k, ln in enumerate(ls):
            if re.match(r"^MODEL \S", ln) and k:  # a detail page
                fams.add(re.split(r"\s{2,}", ls[k - 1])[0])
    mmap = {m: fake_model(m) for m in sorted(real_models)}
    # brand words only: column headings that a family cell picked up are upper case ("W/ COMPROMISED"), kept
    words_ = sorted({w for f in fams for w in f.split()
                     if w not in GENERIC and re.search(r"[a-z]", w) and not re.search(r"\d", w)})  # fmt: skip
    wmap = {w: fake_word(w, rng) for w in words_}
    for w in list(wmap):  # the same word printed with a raised dagger / asterisk
        for suf in ("†", "*", "™†", "™*"):
            core = re.sub(r"[™®]+$", "", w)
            if w.endswith("™") and core + suf not in wmap:
                wmap[w + suf.lstrip("™")] = wmap[w] + suf.lstrip("™")
    seen_factors: dict[tuple, Factors] = {}

    def factors(group: str, pop: str) -> Factors:
        k = (group, pop)
        if k not in seen_factors:
            seen_factors[k] = Factors(random.Random(f"{SEED}|{group}|{pop}"))
        return seen_factors[k]

    if OUT.exists():  # everything but the hand-written rules/
        for p in OUT.iterdir():
            if p.name != "rules":
                shutil.rmtree(p) if p.is_dir() else p.unlink()
    (OUT / "text").mkdir(parents=True)
    words = json.loads(gzip.open(src / "text" / f"{EDITION}.words.json.gz", "rt", encoding="utf-8").read())
    new_pages = []
    for i in range(1, len(pages) + 1):
        if i not in PAGES:
            new_pages.append("")
            continue
        txt, olds, news = rewrite_page(kept[i], mmap, wmap, factors)
        new_pages.append(txt)
        wp = next(p for p in words["pages"] if p["page"] == i)
        wp["words"] = rewrite_words(wp["words"], olds, news, wmap, mmap)
        if i == Y1_IN_FAMILY[0]:
            txt, wp["words"] = y1_into_family(txt, wp["words"], mmap[Y1_IN_FAMILY[1]])
            new_pages[-1] = txt
        if i == STALE_LAST[0]:
            txt, wp["words"] = y1_into_family(txt, wp["words"], mmap[STALE_LAST[1]], stale=True)
            new_pages[-1] = txt
    for p in words["pages"]:
        if p["page"] not in PAGES:
            p["words"] = []
    words["source"] = "synthetic fixture (tests/crm_performance/make_fixtures.py), not report text"
    (OUT / "text" / f"{EDITION}.layout.txt").write_text("\f".join(new_pages) + "\f", encoding="utf-8")
    with gzip.GzipFile(OUT / "text" / f"{EDITION}.words.json.gz", "wb", mtime=0) as fh:
        fh.write(json.dumps(words, separators=(",", ":"), sort_keys=True).encode())
    fake_sha = hashlib.sha256(b"synthetic crm_performance fixture").hexdigest()
    render = json.loads((src / "text" / f"{EDITION}.render.json").read_text())
    render["pdf_sha256"] = fake_sha
    (OUT / "text" / f"{EDITION}.render.json").write_text(
        json.dumps(render, indent=2, sort_keys=True), encoding="utf-8"
    )
    eds = json.loads((src / "editions.json").read_text())
    eds["editions"] = [e for e in eds["editions"] if e["key"] == EDITION]
    for e in eds["editions"]:
        e.update(
            sha256=fake_sha, url="https://example.invalid/synthetic-crm-fixture-2026-1.pdf", etag="", bytes=0
        )
    eds["index_url"] = "https://example.invalid/synthetic-crm-fixture-index.html"
    (OUT / "editions.json").write_text(json.dumps(eds, indent=1, sort_keys=True), encoding="utf-8")

    # lookups of the renamed models (public registry data; model numbers and brand words renamed)
    def ren(s: str) -> str:
        for m in sorted(mmap, key=len, reverse=True):
            s = re.sub(r"(?<![A-Za-z0-9])" + re.escape(m) + r"(?![0-9])", mmap[m], s)
        return " ".join(wmap.get(w, w) for w in s.split(" "))

    (OUT / "frink").mkdir()
    with open(src / "frink" / "matches.tsv", encoding="utf-8", newline="") as fh:
        rows = [r for r in csv.DictReader(fh, delimiter="\t") if r["model"] in real_models]
    devs = {r["device"] for r in rows}
    _write(OUT / "frink" / "matches.tsv", [{**r, "model": mmap[r["model"]]} for r in rows])
    with open(src / "frink" / "devices.tsv", encoding="utf-8", newline="") as fh:
        drows = [r for r in csv.DictReader(fh, delimiter="\t") if r["device"] in devs]
    _write(OUT / "frink" / "devices.tsv", [{**r, **{k: ren(r[k]) for k in ("model_number", "catalog_number", "brand")}}
                                         for r in drows])  # fmt: skip
    (OUT / "gudid").mkdir()
    for m in sorted(real_models):
        f = src / "gudid" / f"{m}.json"
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            (OUT / "gudid" / f"{mmap[m]}.json").write_text(
                json.dumps(_ren_json(d, ren), indent=0), encoding="utf-8"
            )
    look = json.loads((src / "lookups.json").read_text())
    look.update(models=len(real_models), gudid_reused=len(real_models))
    (OUT / "lookups.json").write_text(json.dumps(look, indent=1, sort_keys=True), encoding="utf-8")
    print(
        f"synthetic fixture: {len(PAGES)} pages, {len(mmap)} models, {len(wmap)} family words, {len(devs)} FRINK devices"
    )
    print("models:", " ".join(f"{k}->{v}" for k, v in sorted(mmap.items())))
    return 0


def _ren_json(x, ren):
    if isinstance(x, dict):
        return {k: (_ren_json(v, ren) if k in ("modelNumber", "brandName", "catalogNumber", "versionModelNumber")
                    or not isinstance(v, str) else v) for k, v in x.items()}  # fmt: skip
    if isinstance(x, list):
        return [_ren_json(v, ren) for v in x]
    return ren(x) if isinstance(x, str) else x


def _write(p: Path, rows: list[dict]) -> None:
    with open(p, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
