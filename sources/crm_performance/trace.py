"""Positional trace: a graph fact must be printed on the page it cites, in the place its meaning says.

Third reader of the report, written apart from both extractors (it imports neither): it reads the pdftotext
``-layout`` rendering of the cited page and checks where the value sits, not only that it is somewhere on the
page.

  survival estimate     detail page: under the curve heading of its basis (INCLUDING / EXCLUDING normal battery
                        depletion, or none = overall), in the column of its interval on the YEAR header line;
                        summary table: in the section of its basis, the k-th percentage of the model's row is the
                        k-year value (this also holds for the rows that print the 1-year value in the FAMILY
                        column, D19), and k is at most the table's last "N YEAR" header
  malfunction / clinical count
                        detail page: on the line of its category label, the (quantity, printed rate) pair at the
                        position of its therapy column (with / without compromised therapy; acute / chronic);
                        summary table: on the model's row, the quantity directly followed by its printed rate; a
                        Total must be the row's last pair
  observation attribute detail page: the first number after its label ("Registered US Implants  7,981");
                        summary table: its ordinal place on the model's row (registered US implants / worldwide
                        sales = first count, estimated active = second count, percent returned = first
                        percentage); other attributes: on the model's row
"""

from __future__ import annotations

import re
from decimal import Decimal

NUM = re.compile(r"^<?\d[\d,.]*%?$")
COUNT = re.compile(r"^\d{1,3}(,\d{3})+$|^\d+$|^\d{1,3}(\.\d{3})+$")
PCTT = re.compile(r"^<?\d+(\.\d+)?%$")
ATTR_LABEL = {
    "registeredUsImplants": "registered_us_implants",
    "estimatedActiveUsImplants": "estimated_active_us_implants",
    "normalBatteryDepletion": "normal_battery_depletion",
    "estimatedLongevityYears": "estimated_longevity",
    "acuteReturnedForAnalysis": "total_returned_for_analysis",
    "chronicReturnedForAnalysis": "total_returned_for_analysis",
}


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower().replace("™", "")).strip("_")


def tokens(line: str) -> list[str]:
    """whitespace tokens; '< 0.01%' and '96.94 %' are one token, and a count printed with a stray trailing hyphen
    ('1,780-', 2021-1 p252, recorded as a misprint by the transform) is read as the count"""
    line = re.sub(r"(\d) %", r"\1%", line.replace("< ", "<"))
    return [re.sub(r"^(\d[\d,.]*)-$", r"\1", t) for t in line.split()]


def segments(line: str) -> list[tuple[str, list[str]]]:
    """'Electrical Component  0  0.00%  1  0.01%  Battery 0 0.00%' -> [('Electrical Component', [...]), ...]"""
    out: list[tuple[str, list[str]]] = []
    label: list[str] = []
    nums: list[str] = []
    for t in tokens(line):
        if NUM.match(t):
            nums.append(t)
        else:
            if nums:
                out.append((" ".join(label), nums))
                label, nums = [], []
            label.append(t)
    if label or nums:
        out.append((" ".join(label), nums))
    return out


def _model_re(models: set[str]) -> re.Pattern:
    alts = "|".join(re.escape(m) for m in sorted(models, key=len, reverse=True))
    return re.compile(r"^\s*(?:\S+\s*[&,/]\s*)*(?<![A-Z0-9-])(?:" + alts + r")(?![0-9])")


def model_rows(lines: list[str], models: set[str]) -> list[list[str]]:
    """Numeric tokens of each summary row labelled with one of the models (a row's values may continue on the
    following lines that hold numbers only)."""
    mre = _model_re(models)
    rows = []
    for i, ln in enumerate(lines):
        m = mre.match(ln)
        if not m:
            continue
        # the label itself may be all digits ("5380", "7122"): only what follows it is the row's values
        rest = ln[m.end() :]
        if rest[:1] not in (" ", ""):
            rest = re.sub(r"^\S*", "", rest)  # the rest of a label token ("1782T" + "/TC")
        nums = [t for t in tokens(rest) if NUM.match(t)]
        label_end = m.end()
        for nxt in lines[i + 1 :]:
            tk = tokens(nxt)
            if not tk or all(
                t in ("™", "®", "†", "*") for t in tk
            ):  # a raised ™ on its own baseline (2020-1 p59)
                continue
            # a continuation holds numbers only and starts right of the row label (the next row's label,
            # e.g. "7122", starts in the MODELS column)
            if len(nxt) - len(nxt.lstrip()) <= label_end or not all(NUM.match(t) for t in tk):
                break
            nums += tk
        rows.append(nums)
    return rows


def sections(page: str) -> dict[str, list[str]]:
    """lines per survival section: incl / excl (after their headings) and all (the whole page)"""
    out: dict[str, list[str]] = {"all": [], "incl": [], "excl": [], "none": []}
    cur = "none"
    for ln in page.split("\n"):
        u = " ".join(ln.split())
        if u.startswith("INCLUDING NORMAL BATTERY DEPLETION"):
            cur = "incl"
        elif u.startswith("EXCLUDING NORMAL BATTERY DEPLETION"):
            cur = "excl"
        out[cur].append(ln)
        out["all"].append(ln)
    return out


BASIS_SECTION = {"including_normal_battery_depletion": "incl", "excluding_normal_battery_depletion": "excl",
                 "overall": "none"}  # fmt: skip


def _year_labels(rest: list[str]) -> list[int] | None:
    """header tokens after YEAR -> months ('1 2 3 AT 56 MONTHS' -> [12, 24, 36, 56])"""
    out, i = [], 0
    while i < len(rest):
        if rest[i].upper() == "AT" and i + 2 < len(rest) and rest[i + 1].isdigit():
            out.append(int(rest[i + 1]))
            i += 3
        elif rest[i].isdigit():
            out.append(12 * int(rest[i]))
            i += 1
        else:
            return None
    return out


def last_year_header(lines: list[str]) -> int | None:
    """the last 'N YEAR' column of a summary table header ('MODELS  FAMILY  1 YEAR … 10 YEAR' -> 10)"""
    ys = [int(m.group(1)) for ln in lines if "MODELS" in ln for m in re.finditer(r"\b(\d+) YEAR\b", ln)]
    return max(ys) if ys else None


def detail_survival(page: str, basis: str, months: int, metric_label: str) -> list[str]:
    """values printed for one interval under the basis' heading on a detail page (all candidates)"""
    want = BASIS_SECTION[basis]
    cur, years, found = "none", None, []
    for ln in page.split("\n"):
        u = " ".join(ln.split())
        if u.startswith("INCLUDING NORMAL BATTERY DEPLETION"):
            cur, years = "incl", None
        elif u.startswith("EXCLUDING NORMAL BATTERY DEPLETION"):
            cur, years = "excl", None
        elif u.startswith("YEAR "):
            years = _year_labels(u.split()[1:])
        elif years and u.startswith(metric_label + " ") and cur == want:
            vals = u[len(metric_label) :].split()
            if len(vals) == len(years) and months in years:
                found.append(vals[years.index(months)])
    return found


def check(fact: dict, page: str, forms: list[str]) -> tuple[bool, str]:
    """(position ok, what was checked). fact: kind, models, table, and per kind basis / months / therapy / phase /
    mode / rate / prop."""
    kind, table, models = fact["kind"], fact.get("table") or "", set(fact["models"])
    lines = page.split("\n")
    if kind in ("survival_percent", "sample_size"):
        basis, months = fact["basis"], int(fact["months"])
        if table == "detail":
            label = "SURVIVAL PROBABILITY" if kind == "survival_percent" else "SAMPLE SIZE"
            got = detail_survival(page, basis, months, label)
            ok = any(g.replace(",", "") in [f.replace(",", "") for f in forms] for g in got)
            return ok, f"detail {BASIS_SECTION[basis]} {label} at {months} months: {got}"
        sec = sections(page)[BASIS_SECTION[basis] if basis != "overall" else "all"]
        k = months // 12
        last = last_year_header(sec) or last_year_header(lines)
        if last and k > last:
            # no summary value lies beyond the table's last year column (the stale column of D19 read as y11)
            return (
                False,
                f"summary {BASIS_SECTION[basis]} year {k} beyond the table's last year column ({last} YEAR)",
            )
        got = [r[k - 1] for r in model_rows(sec, models) if len(r) >= k and all(PCTT.match(t) for t in r)]
        return any(g in forms for g in got), f"summary {BASIS_SECTION[basis]} row, value #{k}: {got}"
    if kind in ("malfunction_quantity", "malfunction_quantity_other_printing", "clinical_quantity"):
        rate = (fact.get("rate") or "").replace(" ", "")
        if table == "detail":
            target = slug(fact["mode"].split(".")[-1])
            # first column (with compromised therapy / acute / not split): the first (qty, rate) pair after the
            # label; second column (without / chronic): an adjacent (qty, rate) pair after the first pair (a stray
            # column printed beside it, 2025-2 / 2026-1 PM2160, is skipped)
            second = (fact.get("phase") == "chronic") or fact.get("therapy") == "without_compromised_therapy"
            got = []
            for ln in lines:
                for lab, nums in segments(ln):
                    if not slug(lab).endswith(target):
                        continue
                    if not second:
                        got.append(tuple(nums[0:2]))
                    elif len(nums) >= 4:
                        got += [(nums[i], nums[i + 1]) for i in range(2, len(nums) - 1)]
            ok = any(p and p[0] in forms and (not rate or (len(p) > 1 and p[1] == rate)) for p in got)
            return (
                ok,
                f"detail line '{target}' {'second' if second else 'first'} column (qty, rate): {got[:6]}",
            )
        rows = model_rows(lines, models)
        ok = False
        for r in rows:
            pairs = [(r[i], r[i + 1] if i + 1 < len(r) else "") for i in range(len(r))]
            if fact.get("mode") == "total" and len(r) >= 2:
                pairs = [(r[-2], r[-1])]
            if any(q in forms and (not rate or rt == rate) for q, rt in pairs):
                ok = True
        return (
            ok,
            f"summary row (qty, rate={rate or '-'}){' last pair' if fact.get('mode') == 'total' else ''}: {rows[:2]}",
        )
    # observation attributes
    prop = fact["prop"]
    if table == "detail":
        target = ATTR_LABEL.get(prop)
        if target is None:
            return False, f"no detail label known for {prop}"
        pos = 1 if prop == "chronicReturnedForAnalysis" else 0
        got = [
            nums[pos]
            for ln in lines
            for lab, nums in segments(ln)
            if slug(lab).endswith(target) and len(nums) > pos
        ]
        if prop == "estimatedLongevityYears":
            got = [str(Decimal(g)) for g in got if re.fullmatch(r"\d+(\.\d+)?", g)] + got
        return any(g in forms for g in got), f"detail label '{target}' value #{pos + 1}: {got}"
    rows = model_rows(lines, models)
    got = []
    for r in rows:
        counts = [t for t in r if COUNT.match(t)]
        pcts = [t for t in r if PCTT.match(t)]
        if prop in ("registeredUsImplants", "worldwideSales") and counts:
            got.append(counts[0])
        elif prop == "estimatedActiveUsImplants" and len(counts) > 1:
            got.append(counts[1])
        elif prop in ("percentReturnedUs", "percentReturnedWorldwide") and pcts:
            got.append(pcts[0])
        elif prop not in ("registeredUsImplants", "worldwideSales", "estimatedActiveUsImplants", "percentReturnedUs",
                          "percentReturnedWorldwide"):  # fmt: skip
            got += r
    return any(g in forms for g in got), f"summary row ordinal for {prop}: {got[:6]}"
