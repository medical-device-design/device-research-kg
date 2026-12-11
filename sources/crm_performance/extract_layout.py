"""Extraction method B: ``pdftotext -layout`` text + regular expressions, reading each table row as an
ordered SEQUENCE of tokens.

Written independently of method A (``extract_plumber.py``, which assigns values to columns by their x
position). This module must never import extract_plumber; ``tests/crm_performance`` checks that. Both emit
the same cell vocabulary (README "Cell vocabulary"), so ``agreement.py`` can compare them cell by cell.

Cell = dict(edition, page, table, row, dagger, field, raw)
  page    1-based PDF page index (the printed page number is kept separately per page)
  table   detail | gen_malf_us_with | gen_malf_us_without | gen_malf_us | gen_malf_ww_with | gen_malf_ww_without |
          gen_malf_ww | lead_malf_us | lead_malf_ww | lead_acute | lead_chronic | surv_incl | surv_excl | surv |
          longevity
  row     model label as printed, footnote marks (* † ‡) removed, e.g. "CD3365-40Q", "7170Q & 7171Q"
  dagger  True when the row carries the † (premature battery depletion advisory population) mark; on detail
          pages: the population named in the MODEL line ("battery" / "non-battery" / "")
  field   e.g. registered_us_implants, pct_returned, electrical_component.qty, y5, surv_incl.m110.sample_size
  raw     the printed text, whitespace removed (e.g. "<0.01%", "53,224", "July 2020")
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

METHOD = "B:pdftotext-layout+regex"

# --- vocabulary (kept separate from method A on purpose) --------------------------------------
GEN_CATS = [
    ("electrical_component", r"ELECTRICAL\s+COMPONENT"),
    ("electrical_interconnect", r"ELECTRICAL\s+INTERCONNECT"),
    ("battery", r"(?<!EARLY )BATTERY(?!\s+DEPLETION)"),
    ("high_voltage_capacitor", r"HIGH\s+VOLTAGE"),
    ("software_firmware", r"SOFTWARE/"),
    ("mechanical", r"MECHANICAL"),
    ("possible_early_battery_depletion", r"POSSIBLE\s+EARLY"),
    ("other", r"OTHER"),
    ("extrinsic_factors", r"EXTRINSIC"),
    ("total", r"TOTAL"),
]
GEN_OPTIONAL = {"high_voltage_capacitor", "extrinsic_factors"}
OBS_CATS = [
    "cardiac_perforation", "conductor_fracture", "lead_dislodgement", "failure_to_capture", "oversensing",
    "failure_to_sense", "insulation_breach", "abnormal_pacing_impedance", "abnormal_defibrillation_impedance",
    "extracardiac_stimulation", "other", "total",
]  # fmt: skip
LEAD_MALF_CATS = [
    "conductor_fracture",
    "insulation_breach",
    "crimps_welds_bonds",
    "other",
    "extrinsic_factors",
    "total",
]

DETAIL_LEFT = {
    "US Regulatory Approval": "us_regulatory_approval",
    "Registered US Implants": "registered_us_implants",
    "Estimated Active US Implants": "estimated_active_us_implants",
    "Estimated Longevity": "estimated_longevity",
    "Normal Battery Depletion": "normal_battery_depletion",
    "Max. Delivered Energy": "max_delivered_energy",
    "Number of US Advisories": "number_of_us_advisories",
    "Insulation": "insulation",
    "Type and/or Fixation": "type_and_or_fixation",
    "Polarity": "polarity",
    "Steroid": "steroid",
}
DETAIL_GEN = {
    "Electrical Component": "electrical_component", "Electrical Interconnect": "electrical_interconnect",
    "Battery": "battery", "High Voltage Capacitor": "high_voltage_capacitor",
    "Software/Firmware": "software_firmware", "Mechanical": "mechanical",
    "Possible Early Battery Depletion": "possible_early_battery_depletion", "Other": "other",
    "Extrinsic Factors": "extrinsic_factors", "Total": "total",
}  # fmt: skip
DETAIL_OBS = {
    "Cardiac Perforation": "cardiac_perforation", "Conductor Fracture": "conductor_fracture",
    "Lead Dislodgement": "lead_dislodgement", "Failure to Capture": "failure_to_capture",
    "Oversensing": "oversensing", "Failure to Sense": "failure_to_sense", "Insulation Breach": "insulation_breach",
    "Abnormal Pacing Impedance": "abnormal_pacing_impedance",
    "Abnormal Defibrillation Impedance": "abnormal_defibrillation_impedance",
    "Extracardiac Stimulation": "extracardiac_stimulation", "Other": "other", "Total": "total",
}  # fmt: skip
DETAIL_MALF_TOP = {
    "Conductor Fracture": "conductor_fracture", "Insulation Breach": "insulation_breach",
    "Crimps, Welds & Bonds": "crimps_welds_bonds", "Other": "other", "Extrinsic Factors": "extrinsic_factors",
    "Total": "total",
}  # fmt: skip
DETAIL_MALF_SUB = {
    "Clavicular Crush": "clavicular_crush", "In the Pocket": "in_the_pocket", "Intravascular": "intravascular",
    "Lead-to-Can Contact": "lead_to_can_contact", "Lead-to-Lead Contact": "lead_to_lead_contact",
    "Externalized Conductors": "externalized_conductors", "Other": "other",
}  # fmt: skip

SUMMARY_TITLES = {
    "US Malfunction Summary": "malf_us",
    "U.S. Malfunction Summary": "malf_us",
    "Worldwide Malfunction Summary": "malf_ww",
    "Survival Probability Summary": "surv",
    "Acute Observation Summary": "lead_acute",
    "Battery Longevity (years)": "longevity",
}
LEAD_SECTIONS = ("Leads",)

NUM = re.compile(r"^<?\d[\d,]*(?:\.\d+)?%?$")
PCT = re.compile(r"^<?\d+(?:\.\d+)?%$")
MODEL_TOKEN = re.compile(r"^[A-Z0-9][A-Z0-9\-/]*[A-Z0-9][*†‡]*$")
FOOTER = re.compile(r"/\s*PAGE\s*(\d+)\s*$")
HEADER_WORDS = {"MODELS", "MODEL", "FAMILY", "QTY", "RATE", "YEAR", "TOTAL", "US", "SALES"}
MARKS = "*†‡"


def render(pdf: str | Path) -> str:
    """``pdftotext -layout -q`` of the whole PDF (pages separated by form feeds)."""
    r = subprocess.run(
        ["pdftotext", "-layout", "-q", "-enc", "UTF-8", str(pdf), "-"], capture_output=True, check=True
    )
    return r.stdout.decode("utf-8")


def _raw(tok: str) -> str:
    return re.sub(r"\s+", "", tok)


def _cells(line: str) -> list[tuple[int, str]]:
    """Cells separated by 2+ spaces, with their start column."""
    return [(m.start(), m.group(0)) for m in re.finditer(r"\S+(?: \S+)*", line)]


def _strip_marks(s: str) -> tuple[str, bool]:
    dagger = "†" in s
    return s.strip().rstrip(MARKS).strip().replace("†", "").replace("*", ""), dagger


def printed_page(page_text: str) -> int | None:
    for line in reversed([x for x in page_text.split("\n") if x.strip()][-4:]):
        m = FOOTER.search(line)
        if m:
            return int(m.group(1))
    return None


# --- summary tables ----------------------------------------------------------------------------
def _schema(kind: str, context: str, header: str, section: str) -> tuple[str, list[str]] | None:
    """(table id, ordered field list after the row label) for one summary table header."""
    h = " ".join(header.split())
    if kind in ("malf_us", "malf_ww"):
        scope = "us" if kind == "malf_us" else "ww"
        # the denominator column is read from the header: some tables do not print it (2024-2 p177 leadless)
        denom = ["registered_us_implants"] if re.search(r"REGISTERED", h) else []
        if scope == "ww" and re.search(r"SALES", h):
            denom = ["worldwide_sales"]
        # (2017-2 p74/p235: a Worldwide table whose header says REGISTERED US IMPLANTS is read as printed)
        if re.search(r"CRIMPS", h):  # lead malfunction table
            cats = [c for c in LEAD_MALF_CATS]
            return f"lead_malf_{scope}", denom + ["pct_returned"] + [
                f"{c}.{q}" for c in cats for q in ("qty", "rate")
            ]
        cats = [name for name, rx in GEN_CATS if name not in GEN_OPTIONAL or re.search(rx, h)]
        suffix = {"with": "_with", "without": "_without"}.get(context, "")
        return f"gen_malf_{scope}{suffix}", ["family"] + denom + ["pct_returned"] + [
            f"{c}.{q}" for c in cats for q in ("qty", "rate")
        ]
    if kind == "lead_obs":
        cats = [c for c in OBS_CATS if c != "abnormal_defibrillation_impedance" or "DEFIBRILLATION" in h]
        table = "lead_acute" if context == "acute" else "lead_chronic"
        return table, ["us_regulatory_approval", "registered_us_implants", "estimated_active_us_implants"] + [
            f"{c}.{q}" for c in cats for q in ("qty", "rate")
        ] + ["total_returned_for_analysis"]
    if kind == "surv":
        table = {"incl": "surv_incl", "excl": "surv_excl"}.get(context, "surv")
        years = [int(y) for y in re.findall(r"(\d+) YEAR", h)]
        return table, ["family"] + [f"y{y}" for y in years]
    if kind == "longevity":
        return "longevity", ["family", "no_pacing", "pacing_25", "pacing_50", "pacing_100"]
    return None


def _row_start(line: str) -> bool:
    toks = line.split()
    if not toks or toks[0] in HEADER_WORDS or not MODEL_TOKEN.match(toks[0].rstrip(",")):
        return False
    t = toks[0].rstrip(",").rstrip(MARKS)
    # pacemaker models can be all digits ("5820"); numbers in wrapped continuation lines carry %, "," or "."
    return not any(ch in t for ch in "%,.<") and (not t.isdigit() or len(t) == 4)


def _join_pct(toks: list[str]) -> list[str]:
    """ "96.94 %" (a percent sign the layout put after a space) -> "96.94%"."""
    out: list[str] = []
    for t in toks:
        if t == "%" and out and re.match(r"^<?\d[\d.]*$", out[-1]):
            out[-1] += "%"
        else:
            out.append(t)
    return out


def _is_text(tok: str) -> bool:
    return not NUM.match(tok)


def _parse_summary_row(block: dict, table: str, fields: list[str]) -> tuple[str, bool, dict] | str:
    """Map one row block (its own line + orphan text lines above/below it) onto the schema.

    Returns an error string when the counts do not fit (method B never guesses a column)."""
    toks = _join_pct(block["own"])
    label = toks.pop(0)
    while toks:  # "7170Q & 7171Q", "1336T, 1342T, 1346T"
        if toks[0] == "&" and len(toks) > 1:
            label = f"{label} & {toks[1]}"
            toks = toks[2:]
        elif label.endswith(",") and MODEL_TOKEN.match(toks[0].rstrip(",")):
            label = f"{label} {toks.pop(0)}"
        else:
            break
    row, dagger = _strip_marks(label)
    row = row.rstrip(",")
    out: dict[str, str] = {}
    rest = list(fields)
    if rest and rest[0] == "us_regulatory_approval":
        if not toks:
            return f"row {row}: no approval date"
        out["us_regulatory_approval"] = toks.pop(0)
        rest = rest[1:]
    has_family = bool(rest) and rest[0] == "family"
    if has_family:
        rest = rest[1:]
    extra = _join_pct(block["suffix"])
    text = block["prefix"] + [t for t in toks if _is_text(t)] + [t for t in extra if _is_text(t)]
    nums = [t for t in toks if not _is_text(t)] + [t for t in extra if not _is_text(t)]
    # text tokens must all come before the numbers on the row's own line
    own_text_after_num = any(
        _is_text(t) for i, t in enumerate(toks) if any(not _is_text(x) for x in toks[:i])
    )
    if own_text_after_num:
        return f"row {row}: text after numbers in {toks}"
    y1_in_family = False
    if has_family and not text and nums and table.startswith("surv") and PCT.match(nums[0]):
        # some survival tables (2024-1 p156 EXCLUDING, 2025-1 p165) print the 1-year value in the FAMILY column
        # and the 2-year value under "1 YEAR", ..., with one value more than there are year headers. Checked
        # against the neighbouring editions (2025-1 5620: 99.97 / 99.94 / 99.92 = y1 / y2 / y3 in 2024-2 and
        # 2025-2): the FAMILY-column value is y1 and every header column holds the next interval (DECISIONS D19).
        # The column under the LAST year header is not the next interval: where the row fills it, it reprints
        # the previous edition's value for that year (18 of 18 rows, e.g. 2025-1 5610 66.77% = 2024-2 y10), so
        # it is kept out of the curve and listed (layout.stale_last_year_column, D19).
        rest = ["y1"] + [f"y{int(y[1:]) + 1}" for y in rest[:-1]]
        if len(nums) == len(rest) + 1 and all(PCT.match(t) for t in nums):
            out["layout.stale_last_year_column"] = _raw(nums.pop())
        y1_in_family = True
    elif has_family and not text and nums:
        # a FAMILY cell without text in another table: the left-most value is reported as the family cell (the
        # transform records non-text family values as an anomaly)
        text = [nums.pop(0)]
    if table.startswith("surv"):
        if any(not PCT.match(t) for t in nums) or len(nums) > len(rest):
            return f"row {row}: {len(nums)} survival values for {len(rest)} year columns: {nums}"
        vals = dict(zip(rest[: len(nums)], nums, strict=True))  # blank years are trailing (not reached yet)
    else:
        if len(nums) != len(rest):
            return f"row {row}: expected {len(rest)} numbers, got {len(nums)}: {nums}"
        vals = dict(zip(rest, nums, strict=True))
    if y1_in_family:
        out["layout.y1_in_family_column"] = "yes"
    elif has_family:
        fam = " ".join(text)
        dagger = dagger or "†" in fam
        out["family"] = " ".join(fam.replace("†", "").replace("*", "").split())
        if not out["family"]:
            return f"row {row}: empty family"
    elif text:
        return f"row {row}: unexpected text {text}"
    out.update({k: _raw(v) for k, v in vals.items()})
    return row, dagger, out


def parse_summary_page(text: str, kind: str, section: str) -> tuple[list[dict], list[str]]:
    """All tables on one summary page -> (cells without edition/page, errors)."""
    lines = text.split("\n")
    cells, errors = [], []
    context = ""
    if kind == "lead_acute":
        kind, context = "lead_obs", "acute"
    header: list[str] = []
    schema = None
    blocks: list[dict] = []
    orphans: list[list[str]] = []

    def own_has_text(b: dict) -> bool:
        t = b["own"][1:]
        if t and t[0] == "&":
            t = t[2:]
        if schema and schema[1] and schema[1][0] == "us_regulatory_approval":
            t = t[1:]
        return any(_is_text(x) for x in t)

    def place_orphans(nxt: dict | None):
        # an orphan line between rows A and B goes to B when B's own line has no family text and A's has;
        # otherwise to A (wrapped family lines are centred on the row; numbers never precede the row)
        nonlocal orphans
        prev = blocks[-1] if blocks else None
        for o in orphans:
            to_next = (
                nxt is not None
                and all(_is_text(t) for t in o)
                and not own_has_text(nxt)
                and (prev is None or own_has_text(prev) or prev["suffix"])
            )
            if to_next:
                nxt["prefix"].extend(o)
            elif prev is not None:
                prev["suffix"].extend(o)
            # else: a note printed between the header and the first row ("Please refer to ...") - ignored
        orphans = []

    def flush():
        nonlocal blocks
        place_orphans(None)
        if schema is not None:
            table, fields = schema
            for b in blocks:
                res = _parse_summary_row(b, table, fields)
                if isinstance(res, str):
                    errors.append(f"{table}: {res}")
                    continue
                row, dagger, vals = res
                for f, v in vals.items():
                    cells.append({"table": table, "row": row, "dagger": dagger, "field": f, "raw": v})
        blocks = []

    markers = {
        "WITH COMPROMISED THERAPY": "with",
        "WITHOUT COMPROMISED THERAPY": "without",
        "INCLUDING NORMAL BATTERY DEPLETION": "incl",
        "EXCLUDING NORMAL BATTERY DEPLETION": "excl",
        "Chronic Complication Summary": "chronic",
    }
    for line in lines:
        s = line.strip()
        u = " ".join(s.split())
        if u in markers:
            flush()
            context, header, schema = markers[u], [], None
            continue
        if re.match(r"^MODELS\b", u):
            flush()
            header.append(u)
            schema = _schema(kind, context, " ".join(header), section)
            if schema and kind in ("malf_us", "malf_ww"):
                declared = u.split().count("QTY")
                ncat = sum(1 for f in schema[1] if f.endswith(".qty"))
                if declared != ncat:
                    errors.append(f"{schema[0]}: header has {declared} QTY columns, schema {ncat}")
            header = []
            continue
        if schema is None:
            if s:
                header.append(s)
            continue
        if not s:
            continue
        if (
            u.startswith("Definitions of")
            or FOOTER.search(u)
            or u.startswith("Pacing parameters")
            or u[0] in MARKS
        ):
            flush()
            if FOOTER.search(u):
                schema = None
            continue
        if _row_start(s):
            b = {"own": s.split(), "prefix": [], "suffix": []}
            place_orphans(b)
            blocks.append(b)
        elif blocks or orphans is not None:
            orphans.append(s.split())
    flush()
    return cells, errors


# --- detail (one model) pages ----------------------------------------------------------------
_YEARS_LINE = re.compile(r"^YEAR\s+(.*)$")


def _year_labels(rest: str) -> list[str] | None:
    """ "1 2 3 AT 56 MONTHS" -> ["y1", "y2", "y3", "m56"]; None if the line is not a survival header."""
    labels, toks = [], rest.split()
    i = 0
    while i < len(toks):
        if (
            toks[i].upper() == "AT"
            and i + 2 < len(toks)
            and toks[i + 1].isdigit()
            and toks[i + 2].upper() in ("MONTHS", "MONTH")
        ):
            labels.append(f"m{int(toks[i + 1])}")
            i += 3
        elif toks[i].isdigit():
            labels.append(f"y{int(toks[i])}")
            i += 1
        else:
            return None
    return labels or None


def parse_detail_page(text: str, section: str) -> tuple[list[dict], list[str]]:
    lines = text.split("\n")
    errors: list[str] = []
    model_i = next((i for i, x in enumerate(lines) if re.match(r"^MODELS?\s+\S", x)), None)
    if model_i is None:
        return [], ["no MODEL line"]
    mline = lines[model_i]
    m = re.match(r"^MODELS?\s+(.+?)(?:\s{2,}|$)", mline)
    label = m.group(1).strip()
    pop = ""
    pm = re.search(r"\((NON-BATTERY|BATTERY) ADVISORY POPULATION\)", label)
    if pm:
        pop = pm.group(1).lower()
        label = label[: pm.start()].strip()
    row, _ = _strip_marks(label)
    family = None
    for x in lines[1:model_i]:
        c = _cells(x)
        if c and c[0][0] < 10 and x.strip():
            family = c[0][1]
    out: dict[str, str] = {}
    if family:
        out["family"] = family.replace("*", "").strip()
    # a lead page may print only the malfunction table (no acute/chronic observations: 2017-2 p190 Riata)
    is_lead = section.rstrip().endswith("Leads") or any(
        "ACUTE OBSERVATIONS" in x for x in lines[model_i : model_i + 3]
    )
    split_compromise = any("COMPROMISED" in x for x in lines[max(0, model_i - 4) : model_i + 6])
    malf_col = None
    for x in lines[model_i : model_i + 6]:
        j = x.find("LEAD MALFUNCTIONS")
        if j < 0:
            j = x.find("MALFUNCTIONS")
        if is_lead and j >= 0 and malf_col is None:
            malf_col = j
    surv_block = "surv"
    years: list[str] = []
    malf_rows: list[tuple[int, str, list[str]]] = []
    surv_headers = 0
    dup_years: set[str] = set()
    for x in lines[model_i + 1 :]:
        u = " ".join(x.split())
        if u.startswith("INCLUDING NORMAL BATTERY DEPLETION"):
            surv_block = "surv_incl"
            continue
        if u.startswith("EXCLUDING NORMAL BATTERY DEPLETION"):
            surv_block = "surv_excl"
            continue
        ym = _YEARS_LINE.match(u)
        if ym:
            surv_headers += 1
        if ym and _year_labels(ym.group(1)) is not None:
            years = _year_labels(ym.group(1))
            dup_years = {y for y in years if years.count(y) > 1}
            if dup_years:  # e.g. "... 8 8" (2018-1 p117): the columns cannot be told apart, so none is read
                errors.append(
                    f"{surv_block}: interval label(s) {sorted(dup_years)} printed twice; not extracted"
                )
            continue
        for lab, key in (("SURVIVAL PROBABILITY", "survival_probability"), ("± 1 STANDARD ERROR", "standard_error"),
                         ("SAMPLE SIZE", "sample_size")):  # fmt: skip
            if u.startswith(lab + " ") and years:
                vals = u[len(lab) :].split()
                if len(vals) != len(years):
                    errors.append(f"{surv_block}.{key}: {len(vals)} values for {len(years)} intervals")
                else:
                    for y, v in zip(years, vals, strict=True):
                        if y not in dup_years:
                            out[f"{surv_block}.{y}.{key}"] = _raw(v)
                break
        else:
            cells = _cells(x)
            k = 0
            while k < len(cells):
                col, txt = cells[k]
                lab = re.sub(r"\s*\(see pg\.\s*\d+\)", "", txt).strip()
                nums = []
                j = k + 1
                while j < len(cells) and NUM.match(cells[j][1].replace(" ", "")):
                    nums.append(_raw(cells[j][1]))
                    j += 1
                if lab in DETAIL_LEFT and col < 12:
                    nxt = cells[k + 1][1] if k + 1 < len(cells) else None
                    if (
                        nxt is not None
                        and nxt not in DETAIL_GEN
                        and nxt not in DETAIL_OBS
                        and nxt not in DETAIL_MALF_TOP
                    ):
                        out[DETAIL_LEFT[lab]] = _raw(nxt) if NUM.match(_raw(nxt)) else " ".join(nxt.split())
                        k += 2
                        continue
                    k += 1
                    continue
                in_malf = malf_col is not None and col >= malf_col - 3
                if not is_lead and not split_compromise and lab in DETAIL_GEN and len(nums) >= 2:
                    # ICMs: one malfunction table, not split by compromised therapy
                    c = DETAIL_GEN[lab]
                    out[f"all.{c}.qty"], out[f"all.{c}.rate"] = nums[:2]
                    k = j
                    continue
                if not is_lead and lab in DETAIL_GEN and len(nums) >= 4:
                    c = DETAIL_GEN[lab]
                    (
                        out[f"with.{c}.qty"],
                        out[f"with.{c}.rate"],
                        out[f"without.{c}.qty"],
                        out[f"without.{c}.rate"],
                    ) = nums[:4]
                    k = j
                    continue
                if is_lead and not in_malf and lab == "Total Returned for Analysis" and len(nums) >= 2:
                    out["acute.total_returned_for_analysis"], out["chronic.total_returned_for_analysis"] = (
                        nums[:2]
                    )
                    k = j
                    continue
                if is_lead and not in_malf and lab in DETAIL_OBS and len(nums) >= 4:
                    c = DETAIL_OBS[lab]
                    (
                        out[f"acute.{c}.qty"],
                        out[f"acute.{c}.rate"],
                        out[f"chronic.{c}.qty"],
                        out[f"chronic.{c}.rate"],
                    ) = nums[:4]
                    k = j
                    continue
                if (
                    is_lead
                    and in_malf
                    and len(nums) >= 2
                    and (lab in DETAIL_MALF_TOP or lab in DETAIL_MALF_SUB)
                ):
                    malf_rows.append((col, lab, nums[:2]))
                    k = j
                    continue
                k += 1
    # lead malfunctions: method B relies on Abbott's fixed ORDER (a sub-category belongs to the last top-level
    # category above it; "Other" is a sub-category only directly inside Insulation Breach's list). The
    # indentation is used only as a cross-check (it is 1-5 characters in the layout text).
    if malf_rows:
        top_col = min(c for c, _, _ in malf_rows)
        parent = None
        subs_seen: list[str] = []
        for col, lab, nums in malf_rows:
            is_sub = (
                lab in DETAIL_MALF_SUB
                and parent in ("conductor_fracture", "insulation_breach")
                and not (
                    lab == "Other"
                    and (parent != "insulation_breach" or "Externalized Conductors" not in subs_seen)
                )
            )
            if is_sub:
                key = f"malf.{parent}.{DETAIL_MALF_SUB[lab]}"
                subs_seen.append(lab)
                if col <= top_col:
                    errors.append(f"sub-category {lab!r} under {parent} is not indented (col {col})")
            elif lab in DETAIL_MALF_TOP:
                parent = DETAIL_MALF_TOP[lab]
                subs_seen = []
                key = f"malf.{parent}"
            else:
                errors.append(f"malfunction label {lab!r} at col {col} not placed")
                continue
            if f"{key}.qty" in out:
                errors.append(f"duplicate {key}")
            out[f"{key}.qty"], out[f"{key}.rate"] = nums
    n_surv_blocks = len({f.split(".")[0] for f in out if f.startswith("surv")})
    if surv_headers > n_surv_blocks:
        errors.append(f"{surv_headers} survival header line(s) but {n_surv_blocks} survival table(s) parsed")
    cells = [{"table": "detail", "row": row, "dagger": pop, "field": f, "raw": v} for f, v in out.items()]
    return cells, errors


# --- whole document --------------------------------------------------------------------------
def classify(page: str) -> tuple[str | None, str, str]:
    """(kind, section, title) for one page; kind None = not a data page."""
    nz = [x.strip() for x in page.split("\n") if x.strip()]
    if len(nz) < 3:
        return None, "", ""
    section, title = nz[0], nz[1]
    if any("ACTIVELY MONITORED STUDY DATA" in x.upper() for x in nz[:8]):
        return "study", section, title  # a different metric set (enrolled devices); not extracted, see D3
    if title in SUMMARY_TITLES:
        return SUMMARY_TITLES[title], section, title
    if any(re.match(r"^MODELS?\s+[A-Z0-9]", x) for x in nz[:8]) and "US Regulatory Approval" in page:
        return "detail", section, title
    return None, section, title


def extract_text(text: str, edition: str) -> tuple[list[dict], list[dict], list[str]]:
    """(cells, pages, errors) for one edition's layout text."""
    cells, pages, errors = [], [], []
    for pno, page in enumerate(text.split("\f"), start=1):
        kind, section, title = classify(page)
        if kind is None:
            continue
        pp = printed_page(page)
        pages.append({"edition": edition, "page": pno, "printed_page": pp, "kind": kind, "section": section})
        if kind == "study":
            continue
        if kind == "detail":
            cs, errs = parse_detail_page(page, section)
        else:
            cs, errs = parse_summary_page(page, kind, section)
        for c in cs:
            c.update(edition=edition, page=pno)
        cells.extend(cs)
        errors.extend(f"{edition} p{pno}: {e}" for e in errs)
    return cells, pages, errors
