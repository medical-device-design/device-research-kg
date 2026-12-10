"""Extraction method A: pdfplumber words with coordinates; every value is assigned to the table column
whose header it sits under (x position), and to the row whose label it is level with (y position).

Written independently of method B (``extract_layout.py``, which reads rows as token sequences); this
module never imports it. Both emit the same cell vocabulary (see extract_layout's docstring / README), so
``agreement.py`` can compare them cell by cell. Method A is the primary extractor: its cells become the
graph once they agree with method B (or a disagreement is adjudicated in ``adjudications.csv``).

``render(pdf)`` turns a PDF into plain data (per page: width, height, words as
[text, x0, x1, top, bottom]) that is stored gzipped in the raw folder, so parsing and tests never need the
PDF or pdfplumber.
"""

from __future__ import annotations

import gzip
import json
import re
from pathlib import Path

METHOD = "A:pdfplumber-words+geometry"

NUMBER = re.compile(r"^<?\d[\d,]*(?:\.\d+)?%?$")
PERCENT = re.compile(r"^<?\d+(?:\.\d+)?%$")
MARKS = "*†‡"
TITLES = {
    "US Malfunction Summary": "malf_us",
    "U.S. Malfunction Summary": "malf_us",
    "Worldwide Malfunction Summary": "malf_ww",
    "Survival Probability Summary": "surv",
    "Acute Observation Summary": "obs",
    "Battery Longevity (years)": "longevity",
}


# --- rendering (needs pdfplumber; only fetch.py calls it) -------------------------------------
def render(pdf: str | Path) -> dict:
    import pdfplumber  # imported here so parsing/tests do not need it

    pages = []
    with pdfplumber.open(str(pdf)) as doc:
        for i, page in enumerate(doc.pages, start=1):
            p = page.dedupe_chars(tolerance=1)
            words = p.extract_words(
                x_tolerance=1.5, y_tolerance=2.5, keep_blank_chars=False, use_text_flow=False
            )
            pages.append({
                "page": i,
                "width": round(float(page.width), 2),
                "height": round(float(page.height), 2),
                "words": [[w["text"], round(float(w["x0"]), 2), round(float(w["x1"]), 2), round(float(w["top"]), 2),
                           round(float(w["bottom"]), 2)] for w in words if w.get("upright", True)],
            })  # fmt: skip
    return {"method": METHOD, "pages": pages}


def save_words(doc: dict, path: str | Path) -> None:
    # mtime=0 keeps the gzip bytes deterministic
    with gzip.GzipFile(str(path), "wb", mtime=0) as fh:
        fh.write(json.dumps(doc, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8"))


def load_words(path: str | Path) -> dict:
    with gzip.open(str(path), "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


# --- geometry helpers ---------------------------------------------------------------------------
class W:
    __slots__ = ("t", "x0", "x1", "top", "bottom")

    def __init__(self, t, x0, x1, top, bottom):
        self.t, self.x0, self.x1, self.top, self.bottom = t, x0, x1, top, bottom

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def yc(self) -> float:
        return (self.top + self.bottom) / 2


def lines_of(words: list[W], tol: float = 2.0) -> list[list[W]]:
    """Words grouped into lines by their top coordinate (each line sorted left to right)."""
    out: list[list[W]] = []
    for w in sorted(words, key=lambda w: (w.top, w.x0)):
        if out and abs(out[-1][0].top - w.top) <= tol:
            out[-1].append(w)
        else:
            out.append([w])
    return [sorted(line, key=lambda w: w.x0) for line in out]


def text_of(ws: list[W]) -> str:
    return " ".join(w.t for w in ws)


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def clean_label(s: str) -> tuple[str, bool]:
    dagger = "†" in s
    s = s.replace("†", "").replace("*", "").replace("‡", "")
    return " ".join(s.split()).rstrip(","), dagger


# --- column naming from header text (method A's own vocabulary) --------------------------------
def category_slug(header_text: str) -> str:
    """Header words stacked over a QTY/RATE pair -> category field name."""
    h = " ".join(header_text.upper().replace("/", "/ ").split())
    rules = [
        ("POSSIBLE EARLY", "possible_early_battery_depletion"),
        ("HIGH VOLTAGE", "high_voltage_capacitor"),
        ("ELECTRICAL COMPONENT", "electrical_component"),
        ("ELECTRICAL INTERCONNECT", "electrical_interconnect"),
        ("SOFTWARE", "software_firmware"),
        ("MECHANICAL", "mechanical"),
        ("EXTRINSIC", "extrinsic_factors"),
        ("CRIMPS", "crimps_welds_bonds"),
        ("CARDIAC PERFORATION", "cardiac_perforation"),
        ("CONDUCTOR FRACTURE", "conductor_fracture"),
        ("LEAD DISLODGEMENT", "lead_dislodgement"),
        ("FAILURE TO CAPTURE", "failure_to_capture"),
        ("OVERSENSING", "oversensing"),
        ("FAILURE TO SENSE", "failure_to_sense"),
        ("INSULATION BREACH", "insulation_breach"),
        ("DEFIBRILLATION IMPEDANCE", "abnormal_defibrillation_impedance"),
        ("PACING IMPEDANCE", "abnormal_pacing_impedance"),
        ("EXTRACARDIAC", "extracardiac_stimulation"),
        ("BATTERY", "battery"),
        ("OTHER", "other"),
        ("TOTAL", "total"),
    ]
    for key, name in rules:
        if key in h:
            return name
    return "unknown_" + slug(h)


def plain_column_slug(header_text: str) -> str:
    h = " ".join(header_text.upper().split())
    if "REGISTERED" in h:
        return "registered_us_implants"
    if "WORLDWIDE" in h or "WORLWIDE" in h or h.endswith("SALES"):
        return "worldwide_sales"
    if "PERCENT" in h or ("RETURNED" in h and "TOTAL" not in h):
        return "pct_returned"
    if "TOTAL" in h and "RETURNED" in h:
        return "total_returned_for_analysis"
    if "REGULATORY" in h or "APPROVAL" in h:
        return "us_regulatory_approval"
    if "ACTIVE" in h:
        return "estimated_active_us_implants"
    if h == "FAMILY":
        return "family"
    m = re.match(r"^(\d+) YEAR$", h)
    if m:
        return f"y{int(m.group(1))}"
    if h.startswith("NO") and "PACING" in h:
        return "no_pacing"
    m = re.match(r"^(\d+)% PACING$", h)
    if m:
        return f"pacing_{m.group(1)}"
    if h in ("US IMPLANTS", "IMPLANTS"):
        return "registered_us_implants"
    return "unknown_" + slug(h)


# --- summary tables ----------------------------------------------------------------------------
class Column:
    def __init__(self, x0: float, x1: float, name: str):
        self.x0, self.x1, self.name = x0, x1, name

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


def _header_columns(models_line: list[W], above: list[W]) -> tuple[list[Column], list[str]]:
    """Columns of one summary table from its bottom header line (the one starting with MODELS) and the
    header words stacked above it."""
    errors: list[str] = []
    groups: list[list[W]] = []
    for w in models_line:
        if (
            groups
            and w.x0 - groups[-1][-1].x1 < 5
            and w.t not in ("QTY", "RATE")
            and groups[-1][-1].t not in ("QTY", "RATE")
        ):
            groups[-1].append(w)
        else:
            groups.append([w])
    cols: list[Column] = []
    i = 0
    while i < len(groups):
        g = groups[i]
        x0, x1 = g[0].x0, g[-1].x1
        t = text_of(g)
        if t == "QTY" and i + 1 < len(groups) and text_of(groups[i + 1]) == "RATE":
            r = groups[i + 1]
            lo, hi = x0 - 12, r[0].x1 + 12
            stack = [w for w in above if lo <= w.xc <= hi]
            name = category_slug(text_of(sorted(stack, key=lambda w: (round(w.top), w.x0))))
            cols.append(Column(x0, x1, f"{name}.qty"))
            cols.append(Column(r[0].x0, r[0].x1, f"{name}.rate"))
            i += 2
            continue
        if t in ("MODELS", "MODEL"):
            cols.append(Column(x0, x1, "_model"))
            i += 1
            continue
        stack = [w for w in above if x0 - 8 <= w.xc <= x1 + 8]
        full = text_of(sorted(stack, key=lambda w: (round(w.top), w.x0)) + g)
        cols.append(Column(x0, x1, plain_column_slug(full if t not in ("FAMILY",) else t)))
        i += 1
    names = [c.name for c in cols]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        errors.append(f"duplicate column names {sorted(dup)}")
    return cols, errors


def _is_model_word(w: W) -> bool:
    t = w.t.rstrip(",").rstrip(MARKS)
    return (
        bool(re.match(r"^[A-Z0-9][A-Z0-9\-/]*[A-Z0-9]$", t))
        and not any(ch in t for ch in "%.<")
        and any(ch.isdigit() for ch in t)
    )  # "SJM" (a family word) is not a model


# numbers that can never be (part of) a row label; a plain 4-digit token can be a model ("5820")
_NOT_LABEL = re.compile(r"^(<?[\d.]+\s?%|\d{1,3}(,\d{3})+|\d{1,3}|\d{5,}|\d+\.\d+)$")


def _parse_table(rows_words: list[W], cols: list[Column], table: str) -> tuple[list[dict], list[str]]:
    """Assign the words below one header to rows (by the model words in the MODELS column) and columns."""
    errors: list[str] = []
    model_col = next(c for c in cols if c.name == "_model")
    data_cols = [c for c in cols if c.name != "_model"]
    first_data_x = min(c.x0 for c in data_cols if c.name not in ("family",)) if data_cols else 1e9
    fam_col = next((c for c in data_cols if c.name == "family"), None)
    anchors_ws = [
        w for w in rows_words if w.x0 < model_col.x1 + 4 and w.x0 >= model_col.x0 - 6 and _is_model_word(w)
    ]
    # a row label can be "7170Q & 7171Q" or "1336T, 1342T, 1346T": collect words on the anchor's line left of
    # the next column
    anchors: list[tuple[W, str]] = []
    label_ids: set[int] = set()
    for a in sorted(anchors_ws, key=lambda w: w.top):
        if anchors and abs(anchors[-1][0].top - a.top) < 2:
            continue
        nxt_x = min([c.x0 for c in data_cols], default=1e9)
        if fam_col:
            nxt_x = fam_col.x0
        # a right-aligned wide number ("620,341") can start left of its column: it is never part of a label
        same = sorted(
            [
                w
                for w in rows_words
                if abs(w.top - a.top) < 2 and a.x0 <= w.x0 < nxt_x - 2 and not _NOT_LABEL.match(w.t) or w is a
            ],
            key=lambda w: w.x0,
        )
        # the label is the leading run of model words and "&"; a family name that starts left of the FAMILY
        # header ("AVEIR™ DR" in a table without a REGISTERED column) is not part of it
        run = []
        for w in same:
            if w is a or _is_model_word(w) or w.t == "&":
                run.append(w)
            else:
                break
        label_ids.update(id(w) for w in run)
        anchors.append((a, " ".join(w.t for w in run)))
    if not anchors:
        return [], errors
    rows: dict[int, dict[str, list[W]]] = {i: {} for i in range(len(anchors))}
    for w in rows_words:
        if id(w) in label_ids:
            continue
        # nearest anchor by vertical centre
        i = min(range(len(anchors)), key=lambda k: abs(anchors[k][0].yc - w.yc))
        if abs(anchors[i][0].yc - w.yc) > 16:
            continue
        a = anchors[i][0]
        if (
            fam_col
            and w.x0 >= a.x1
            and w.x1 <= first_data_x - 4
            and not (NUMBER.match(w.t) and w.x0 < fam_col.x0 - 4)
        ):
            rows[i].setdefault("family", []).append(w)
            continue
        if not NUMBER.match(w.t) and not re.match(r"^[A-Z][a-z]{2}-\d{2}$", w.t):
            if w.t in ("%",):
                continue
            errors.append(f"{table}: unexpected word {w.t!r} near row {anchors[i][1]}")
            continue
        c = min(data_cols, key=lambda c: abs(c.xc - w.xc))
        if abs(c.xc - w.xc) > 30:
            errors.append(f"{table}: value {w.t!r} at x={w.xc:.0f} matches no column (row {anchors[i][1]})")
            continue
        if c.name in rows[i]:
            errors.append(f"{table}: two values for {c.name} in row {anchors[i][1]}")
            continue
        rows[i][c.name] = [w]
    cells = []
    for i, (_a, label) in enumerate(anchors):
        row, dagger = clean_label(label)
        vals = rows[i]
        fam_ws = vals.pop("family", [])
        if table.startswith("surv") and len(fam_ws) == 1 and re.fullmatch(r"\d{1,3}\.\d{2}%", fam_ws[0].t):
            # a percentage in the FAMILY column of a survival table is the 1-year value; the column headed
            # "1 YEAR" then holds 2 years, and so on (2024-1 p156 EXCLUDING, 2025-1 p165; DECISIONS D19). The
            # column under the last year header reprints the previous edition's value for that year: not a
            # survival value, listed as layout.stale_last_year_column
            last_year = max((int(c.name[1:]) for c in data_cols if re.fullmatch(r"y\d+", c.name)), default=0)
            stale = vals.pop(f"y{last_year}", None)
            vals = {f"y{int(k[1:]) + 1}": v for k, v in vals.items() if re.fullmatch(r"y\d+", k)} | {
                k: v for k, v in vals.items() if not re.fullmatch(r"y\d+", k)
            }
            vals = {"y1": fam_ws} | vals
            cells.append(
                {
                    "table": table,
                    "row": row,
                    "dagger": dagger,
                    "field": "layout.y1_in_family_column",
                    "raw": "yes",
                }
            )
            if stale:
                cells.append(
                    {
                        "table": table,
                        "row": row,
                        "dagger": dagger,
                        "field": "layout.stale_last_year_column",
                        "raw": stale[0].t.replace(" ", ""),
                    }
                )
            fam_ws = []
            for name, ws in vals.items():
                cells.append(
                    {
                        "table": table,
                        "row": row,
                        "dagger": dagger,
                        "field": name,
                        "raw": ws[0].t.replace(" ", ""),
                    }
                )
            continue
        if fam_col is not None:
            ftxt = " ".join(text_of(ln) for ln in lines_of(fam_ws, tol=3.0))
            dagger = dagger or "†" in ftxt
            ftxt = " ".join(ftxt.replace("†", "").replace("*", "").split())
            # "Quadra Assura CRT-D" + a raised "™" printed on its own baseline: glue ™ to the preceding word
            ftxt = re.sub(r"\s+™", "™", ftxt)
            if ftxt:
                cells.append({"table": table, "row": row, "dagger": dagger, "field": "family", "raw": ftxt})
        for name, ws in vals.items():
            cells.append(
                {"table": table, "row": row, "dagger": dagger, "field": name, "raw": ws[0].t.replace(" ", "")}
            )
    return cells, errors


def _summary_tables(lines: list[list[W]], kind: str) -> list[tuple[str, int, int]]:
    """Split a summary page into tables: (table id, first line index of its header block, MODELS line index)."""
    out = []
    context = ""
    start = 0
    for i, ln in enumerate(lines):
        t = text_of(ln)
        if t in ("WITH COMPROMISED THERAPY", "WITHOUT COMPROMISED THERAPY", "INCLUDING NORMAL BATTERY DEPLETION",
                 "EXCLUDING NORMAL BATTERY DEPLETION", "Chronic Complication Summary", "Acute Observation Summary"):  # fmt: skip
            context = {"WITH COMPROMISED THERAPY": "with", "WITHOUT COMPROMISED THERAPY": "without",
                       "INCLUDING NORMAL BATTERY DEPLETION": "incl", "EXCLUDING NORMAL BATTERY DEPLETION": "excl",
                       "Chronic Complication Summary": "chronic", "Acute Observation Summary": "acute"}[t]  # fmt: skip
            start = i + 1
            continue
        if ln[0].t == "MODELS" and ln[0].x0 < 120:
            out.append((context, start, i))
            start = i + 1
    return out


def _table_id(kind: str, context: str, colnames: list[str]) -> str:
    if kind in ("malf_us", "malf_ww"):
        scope = kind[-2:]
        if any(n.startswith("crimps_welds_bonds") for n in colnames):
            return f"lead_malf_{scope}"
        return f"gen_malf_{scope}" + {"with": "_with", "without": "_without"}.get(context, "")
    if kind == "obs":
        return "lead_chronic" if context == "chronic" else "lead_acute"
    if kind == "surv":
        return {"incl": "surv_incl", "excl": "surv_excl"}.get(context, "surv")
    return "longevity"


def parse_summary(words: list[W], kind: str) -> tuple[list[dict], list[str]]:
    lines = lines_of(words)
    tables = _summary_tables(lines, kind)
    cells, errors = [], []
    for k, (context, hstart, mi) in enumerate(tables):
        end = tables[k + 1][1] if k + 1 < len(tables) else len(lines)
        # the next table's context line also ends this table
        # the header block: words stacked over the MODELS line (at most ~60 pt above it)
        above = [w for ln in lines[hstart:mi] for w in ln if lines[mi][0].top - w.top < 60]
        cols, errs = _header_columns(lines[mi], above)
        errors += errs
        table = _table_id(kind, context, [c.name for c in cols])
        body: list[W] = []
        for ln in lines[mi + 1 : end]:
            t = text_of(ln)
            if t.startswith("Definitions of") or "PRODUCT PERFORMANCE REPORT" in t.upper() or t[:1] in MARKS:
                break
            if t in ("WITH COMPROMISED THERAPY", "WITHOUT COMPROMISED THERAPY", "INCLUDING NORMAL BATTERY DEPLETION",
                     "EXCLUDING NORMAL BATTERY DEPLETION", "Chronic Complication Summary") or t.startswith("Pacing parameters"):  # fmt: skip
                break
            if t.startswith("Please refer"):
                continue
            body.extend(ln)
        body = [w for w in body if not (w.t in ("one", "year.") and w.x0 < 200)]
        cs, errs = _parse_table(body, cols, table)
        cells += cs
        errors += errs
    return cells, errors


# --- detail pages ------------------------------------------------------------------------------
LEFT_LABELS = {
    "us regulatory approval": "us_regulatory_approval",
    "registered us implants": "registered_us_implants",
    "estimated active us implants": "estimated_active_us_implants",
    "estimated longevity": "estimated_longevity",
    "normal battery depletion": "normal_battery_depletion",
    "max. delivered energy": "max_delivered_energy",
    "number of us advisories": "number_of_us_advisories",
    "insulation": "insulation",
    "type and/or fixation": "type_and_or_fixation",
    "polarity": "polarity",
    "steroid": "steroid",
}
SUB_LABELS = {"clavicular crush", "in the pocket", "intravascular", "lead-to-can contact", "lead-to-lead contact",
              "externalized conductors", "other"}  # fmt: skip


def _label_slug(text: str) -> str:
    t = (
        text.lower()
        .replace("crimps, welds & bonds", "crimps welds bonds")
        .replace("software/firmware", "software firmware")
    )
    return slug(t)


def parse_detail(words: list[W], section: str = "") -> tuple[list[dict], list[str]]:
    errors: list[str] = []
    lines = lines_of(words)
    mi = next((i for i, ln in enumerate(lines) if ln[0].t in ("MODEL", "MODELS") and ln[0].x0 < 80), None)
    if mi is None:
        return [], ["no MODEL line"]
    mline = lines[mi]
    hdr_x = min([w.x0 for w in mline[1:] if w.t in ("ACUTE", "THERAPY", "MALFUNCTIONS")] + [1e9])
    label_ws = [w for w in mline[1:] if w.x1 < hdr_x - 5]
    ltxt = text_of(label_ws)
    pop = ""
    m = re.search(r"\((NON-BATTERY|BATTERY) ADVISORY POPULATION\)", ltxt)
    if m:
        pop = m.group(1).lower()
        ltxt = ltxt[: m.start()]
    row, _ = clean_label(ltxt)
    out: dict[str, str] = {}
    fam_line = next((ln for ln in reversed(lines[:mi]) if ln[0].x0 < 80 and ln[0].top > 60), None)
    if fam_line:
        fw = [w for w in fam_line if w.x1 < hdr_x - 5]
        if fw:
            out["family"] = re.sub(r"\s+™", "™", text_of(fw).replace("*", "")).strip()
    body = [w for ln in lines[mi + 1 :] for w in ln]
    has_obs = any(w.t == "ACUTE" for w in mline + (lines[mi + 1] if mi + 1 < len(lines) else []))
    # a lead page may print only the malfunction table (no acute/chronic observations: 2017-2 p190 Riata)
    is_lead = has_obs or section.rstrip().endswith("Leads")
    # header words of the right-hand tables
    hdr = [w for ln in lines[max(0, mi - 3) : mi + 4] for w in ln]
    qtys = sorted([w for w in hdr if w.t == "QTY"], key=lambda w: w.x0)
    rates = sorted([w for w in hdr if w.t == "RATE"], key=lambda w: w.x0)
    # some lead pages print only the header facts and survival (no observation/malfunction tables)
    no_tables = not qtys and not any(w.t == "QTY" for w in words)
    if not qtys and not no_tables:
        return [], ["no QTY header"]
    surv_top = min([w.top for w in body if w.t in ("INCLUDING", "EXCLUDING", "YEAR") and w.x0 < 80] + [1e9])
    # the survival chart (y axis "100%" ... "0%", x axis 0..10 / 0..20) sits between the tables and the survival rows
    chart_top = min([w.top for w in body if w.t == "100%" and w.x0 < 110] + [surv_top])
    table_ws = [w for w in body if w.top < chart_top - 1]
    # zone boundaries
    first_tab_label_x = None
    lead_mid_x = lead_right_x = None
    if no_tables:
        first_tab_label_x = 1e9
    elif is_lead:
        malf_hdr = [w for w in hdr if w.t == "MALFUNCTIONS"]
        right_hdr_x = malf_hdr[0].x0 if malf_hdr else 1e9
        # 2017-2..: the header reads "LEAD MALFUNCTIONS"; the labels align with its first word
        lead_w = [w for w in hdr if malf_hdr and w.t == "LEAD" and abs(w.top - malf_hdr[0].top) < 2
                  and 0 < malf_hdr[0].x0 - w.x1 < 10]  # fmt: skip
        if lead_w:
            right_hdr_x = lead_w[0].x0
        lead_right_x = right_hdr_x - 3
        if has_obs:
            acute_x = min(w.x0 for w in hdr if w.t == "ACUTE")
            starts = (
                "Cardiac",
                "Conductor",
                "Lead",
                "Failure",
                "Oversensing",
                "Insulation",
                "Abnormal",
                "Extracardiac",
            )
            mids = [w for w in table_ws if 200 < w.x0 < acute_x - 20 and w.t in starts]
            lead_mid_x = min((w.x0 for w in mids), default=None)
            first_tab_label_x = lead_mid_x
        else:
            first_tab_label_x = lead_right_x
    else:
        cands = [w for w in table_ws if not NUMBER.match(w.t) and qtys[0].x0 - 200 < w.x0 < qtys[0].x0 - 40]
        first_tab_label_x = min((w.x0 for w in cands if w.t in ("Electrical", "Battery", "Mechanical", "Other", "Total")),
                                default=None)  # fmt: skip
    if first_tab_label_x is None:
        return [], ["cannot locate the malfunction table"]
    # left zone: label | value split at the first big gap
    left = [w for w in table_ws if w.x1 < first_tab_label_x - 4]
    for ln in lines_of(left):
        gaps = [(ln[k + 1].x0 - ln[k].x1, k) for k in range(len(ln) - 1)]
        big = [k for g, k in gaps if g > 12]
        if not big:
            continue
        k = big[0]
        lab = re.sub(r"\s*\(see pg\.\s*\d+\)", "", text_of(ln[: k + 1])).strip().lower()
        val = text_of(ln[k + 1 :])
        if lab in LEFT_LABELS:
            v = val.replace(" ", "") if NUMBER.match(val.replace(" ", "")) else val
            out[LEFT_LABELS[lab]] = v

    # right tables
    def assign(ws: list[W], colset: list[tuple[W, str]]) -> dict[str, str]:
        got: dict[str, str] = {}
        for w in ws:
            if not NUMBER.match(w.t):
                continue
            hw, name = min(colset, key=lambda c: abs(c[0].xc - w.xc))
            if abs(hw.xc - w.xc) > 22:
                errors.append(f"value {w.t} at x={w.xc:.0f} matches no column")
                continue
            if name in got:
                errors.append(f"two values for {name}")
            got[name] = w.t
        return got

    if no_tables:
        pass
    elif not is_lead:
        # which QTY column is "with" vs "without": the header word above it (W/ vs W/O)
        cols = []
        for q, r in zip(qtys, rates, strict=False):
            above = [w.t for w in hdr if q.x0 - 15 <= w.xc <= r.x1 + 15 and w.t in ("W/", "W/O")]
            # ICMs print one table, not split by compromised therapy
            ctx = (
                ("without" if "W/O" in above else "with") if any(w.t in ("W/", "W/O") for w in hdr) else "all"
            )
            cols += [(q, f"{ctx}.qty"), (r, f"{ctx}.rate")]
        tab = [w for w in table_ws if w.x0 >= first_tab_label_x - 2]
        for ln in lines_of(tab):
            labs = [w for w in ln if w.x1 < qtys[0].x0 - 5]
            if not labs:
                continue
            cat = _label_slug(text_of(labs))
            for k, v in assign([w for w in ln if w.x0 >= qtys[0].x0 - 20], cols).items():
                ctx, q = k.split(".")
                out[f"{ctx}.{cat}.{q}"] = v
    else:
        if has_obs:  # the acute/chronic observation zone
            acute_x = min(w.x0 for w in hdr if w.t == "ACUTE")
            chronic_x = min(w.x0 for w in hdr if w.t == "CHRONIC")
            mid_q = [q for q in qtys if q.x0 < lead_right_x]
            mid_r = [r for r in rates if r.x0 < lead_right_x]
            cols = []
            for q, r in zip(mid_q, mid_r, strict=False):
                ctx = "acute" if abs(q.xc - acute_x) < abs(q.xc - chronic_x) else "chronic"
                cols += [(q, f"{ctx}.qty"), (r, f"{ctx}.rate")]
            mid = [w for w in table_ws if lead_mid_x - 2 <= w.x0 < lead_right_x - 2]
            for ln in lines_of(mid):
                labs = [w for w in ln if w.x1 < mid_q[0].x0 - 5]
                if not labs:
                    continue
                cat = _label_slug(text_of(labs))
                vals = assign([w for w in ln if w.x0 >= mid_q[0].x0 - 25], cols)
                if cat == "total_returned_for_analysis":
                    for k, v in vals.items():
                        out[f"{k.split('.')[0]}.total_returned_for_analysis"] = v
                    continue
                for k, v in vals.items():
                    ctx, q = k.split(".")
                    out[f"{ctx}.{cat}.{q}"] = v
        rq = [q for q in qtys if q.x0 >= lead_right_x]
        rr = [r for r in rates if r.x0 >= lead_right_x]
        if rq and rr:
            rcols = [(rq[0], "qty"), (rr[0], "rate")]
            right = [w for w in table_ws if w.x0 >= lead_right_x - 2]
            rlines = [ln for ln in lines_of(right) if any(w.x1 < rq[0].x0 - 5 for w in ln)]
            top_x = min((ln[0].x0 for ln in rlines), default=0)
            parent = None
            for ln in rlines:
                labs = [w for w in ln if w.x1 < rq[0].x0 - 5]
                name = text_of(labs)
                vals = assign([w for w in ln if w.x0 >= rq[0].x0 - 25], rcols)
                if not vals:
                    continue
                if labs[0].x0 > top_x + 2.5:  # indented: a sub-category of the last top-level category
                    if parent is None:
                        errors.append(f"sub-category {name!r} without a parent")
                        continue
                    key = f"malf.{parent}.{_label_slug(name)}"
                else:
                    parent = _label_slug(name)
                    key = f"malf.{parent}"
                for k, v in vals.items():
                    if f"{key}.{k}" in out:
                        errors.append(f"duplicate {key}.{k}")
                    out[f"{key}.{k}"] = v
    # survival tables
    surv_ws = [w for w in body if w.top >= surv_top - 1]
    block = "surv"
    years: list[tuple[float, str]] = []
    ambiguous: set[str] = set()
    for ln in lines_of(surv_ws):
        t = text_of(ln)
        if t.startswith("INCLUDING NORMAL BATTERY DEPLETION"):
            block = "surv_incl"
            continue
        if t.startswith("EXCLUDING NORMAL BATTERY DEPLETION"):
            block = "surv_excl"
            continue
        if ln[0].t == "YEAR" and ln[0].x0 < 80:
            years = []
            ambiguous = set()
            k = 1
            while k < len(ln):
                if ln[k].t.upper() == "AT" and k + 2 < len(ln) and ln[k + 2].t.upper() in ("MONTHS", "MONTH"):
                    years.append(((ln[k].x0 + ln[k + 2].x1) / 2, f"m{int(ln[k + 1].t)}"))
                    k += 3
                elif ln[k].t.isdigit():
                    years.append((ln[k].xc, f"y{int(ln[k].t)}"))
                    k += 1
                else:
                    errors.append(f"unexpected survival header word {ln[k].t!r}")
                    k += 1
            labs = [lab for _x, lab in years]
            dup = {lab for lab in labs if labs.count(lab) > 1}
            if dup:  # e.g. "... 8 8" (2018-1 p117): the columns cannot be told apart, so none is read
                errors.append(f"{block}: interval label(s) {sorted(dup)} printed twice; not extracted")
                ambiguous |= dup
            continue
        key = None
        if t.startswith("SURVIVAL PROBABILITY"):
            key = "survival_probability"
        elif t.startswith("± 1 STANDARD ERROR"):
            key = "standard_error"
        elif t.startswith("SAMPLE SIZE"):
            key = "sample_size"
        if key and years:
            for w in ln:
                if not NUMBER.match(w.t) or w.x0 < 140:
                    continue
                xc, lab = min(years, key=lambda y: abs(y[0] - w.xc))
                if abs(xc - w.xc) > 25:
                    errors.append(f"{block}.{key}: value {w.t} matches no interval")
                    continue
                if lab in ambiguous:
                    continue
                f = f"{block}.{lab}.{key}"
                if f in out:
                    errors.append(f"two values for {f}")
                out[f] = w.t
    cells = [{"table": "detail", "row": row, "dagger": pop, "field": f, "raw": v} for f, v in out.items()]
    return cells, errors


# --- whole document --------------------------------------------------------------------------
def page_printed_number(words: list[W]) -> int | None:
    foot = [w for w in words if w.top > 540]
    t = text_of(sorted(foot, key=lambda w: w.x0))
    m = re.search(r"/\s*PAGE\s*(\d+)\s*$", t)
    return int(m.group(1)) if m else None


def classify(words: list[W]) -> tuple[str | None, str]:
    lines = lines_of([w for w in words if w.top < 120])
    if len(lines) < 2:
        return None, ""
    section, title = text_of(lines[0]), text_of(lines[1])
    if any("ACTIVELY MONITORED STUDY DATA" in text_of(ln).upper() for ln in lines_of(words)[:8]):
        return "study", section  # not extracted (a different metric set), see DECISIONS D3
    if title in TITLES:
        return TITLES[title], section
    allw = lines_of(words)
    has_model = any(ln[0].t in ("MODEL", "MODELS") and ln[0].x0 < 80 for ln in allw[:12])
    has_appr = any("Regulatory Approval" in text_of(ln) for ln in allw)
    if has_model and has_appr:
        return "detail", section
    return None, section


def extract_words_doc(doc: dict, edition: str) -> tuple[list[dict], list[dict], list[str]]:
    """(cells, pages, errors) from a rendered words document (see ``render``)."""
    cells, pages, errors = [], [], []
    for p in doc["pages"]:
        ws = [W(*w) for w in p["words"]]
        kind, section = classify(ws)
        if kind is None:
            continue
        pages.append({"edition": edition, "page": p["page"], "printed_page": page_printed_number(ws), "kind": kind,
                      "section": section})  # fmt: skip
        if kind == "study":
            continue
        if kind == "detail":
            cs, errs = parse_detail(ws, section)
        else:
            cs, errs = parse_summary(ws, kind)
        for c in cs:
            c.update(edition=edition, page=p["page"])
        cells += cs
        errors += [f"{edition} p{p['page']}: {e}" for e in errs]
    return cells, pages, errors
