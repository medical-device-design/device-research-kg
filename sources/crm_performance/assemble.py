"""Merged cells (one value per edition/page/table/row/field, see agreement.py) -> report facts.

Facts are keyed by (edition, group, population):

  group        sorted expanded model numbers of the row label ("1888T+1888TC"), see models.py
  population   advisory      a summary row marked with a dagger, or a detail page of the (battery) advisory
                             population
               non_advisory  the plain row / detail page of a model that has an advisory row in that edition
               all           every other row

One fact per key: a value printed on a model's detail page wins over the same value in a summary table; the
other printing is kept as ``also`` (page, table, value) so that consistency.py can compare them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from sources.crm_performance import models, vocab

NUM_WORDS = {"none": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10}  # fmt: skip
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], start=1)}  # fmt: skip
PCT = re.compile(r"^(<)?\s*(\d+(?:\.\d+)?)\s*%$")


# --- value parsing -------------------------------------------------------------------------------
def to_int(raw: str) -> int:
    """'12,345' -> 12345; malformed digit grouping such as '5,5517' is refused (ambiguous misprint)."""
    s = str(raw).replace(" ", "")
    if not re.fullmatch(r"\d+|\d{1,3}(,\d{3})+", s):
        raise ValueError(f"not a count: {raw!r}")
    return int(s.replace(",", ""))


def to_int_lenient(raw: str) -> tuple[int, str | None]:
    """A count with a known misprint: '130.059' (period as thousands separator) or '1,780-' (stray dash).
    Returns (value, misprint kind or None)."""
    s = str(raw).strip()
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        return int(s.replace(".", "")), "period_as_thousands_separator"
    if re.fullmatch(r"[\d,]+-", s):
        return to_int(s[:-1]), "trailing_dash"
    return to_int(s), None


def to_pct(raw: str) -> tuple[Decimal, bool]:
    """'0.35%' -> (0.35, False); '<0.01%' -> (0.01, True)."""
    m = PCT.match(str(raw).replace(" ", ""))
    if not m:
        raise ValueError(f"not a percentage: {raw!r}")
    return Decimal(m.group(2)), bool(m.group(1))


def to_year_month(raw: str) -> str | None:
    """'February 2014' or 'Feb-14' (lead summary tables) -> '2014-02'."""
    s = str(raw).strip()
    m = re.fullmatch(r"([A-Za-z]+)\.?\s+(\d{4})", s)
    if m and m.group(1).lower() in MONTHS:
        return f"{m.group(2)}-{MONTHS[m.group(1).lower()]:02d}"
    m = re.fullmatch(r"([A-Za-z]{3})-(\d{2})", s)
    if m:
        mon = next((v for k, v in MONTHS.items() if k[:3] == m.group(1).lower()), None)
        if mon:
            yy = int(m.group(2))
            return f"{2000 + yy if yy < 70 else 1900 + yy}-{mon:02d}"
    return None


def approval_per_member(raw: str) -> dict[str, str]:
    """'(1336T) August 1999; (1342T, 1346T) January 1998' -> {'1336T': '1999-08', '1342T': ..., '1346T': ...}."""
    out = {}
    for ms, when in re.findall(r"\(([^)]+)\)\s*([A-Za-z]+\.?\s+\d{4})", str(raw)):
        ym = to_year_month(when)
        if ym:
            for m in re.split(r"\s*[,&/]\s*", ms.strip()):
                if m:
                    out[m] = ym
    return out


def to_decimal_prefix(raw: str) -> Decimal | None:
    """'9.7 Years' -> 9.7, '40 joules' -> 40; None for text such as '(see table on page 53)'."""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\b", str(raw))
    return Decimal(m.group(1)) if m else None


def to_advisories(raw: str) -> int | None:
    s = str(raw).strip().lower()
    if s.isdigit():
        return int(s)
    if s.startswith("none"):  # "None for this population"
        return 0
    return NUM_WORDS.get(s)


def is_number_text(s: str) -> bool:
    return bool(re.fullmatch(r"[<\d][\d,.\s]*%?", str(s).strip()))


# --- structures ------------------------------------------------------------------------------------
@dataclass
class Fact:
    value: object
    raw: str
    page: int
    table: str
    agreement: str
    also: list[tuple[int, str, str]] = field(default_factory=list)  # (page, table, raw) of other printings


@dataclass
class Observation:
    edition: str
    group: str
    population: str
    models: list[str]
    labels: set[str] = field(default_factory=set)
    sections: list[str] = field(default_factory=list)
    detail_pages: set[int] = field(default_factory=set)
    pages: set[int] = field(default_factory=set)
    attrs: dict[str, Fact] = field(default_factory=dict)  # registered_us_implants, family, ...


@dataclass
class Assembly:
    observations: dict[tuple[str, str, str], Observation] = field(default_factory=dict)
    counts: dict[tuple, Fact] = field(
        default_factory=dict
    )  # (ed, group, pop, scope, therapy, mode, 'qty'|'rate')
    clinical: dict[tuple, Fact] = field(
        default_factory=dict
    )  # (ed, group, pop, phase, category, 'qty'|'rate')
    # (ed, group, pop, basis, source, interval, metric); source = detail_page | summary_table: the two printings of a
    # curve are kept apart (never merged into one curve), and compared in survival_conflicts()
    survival: dict[tuple, Fact] = field(default_factory=dict)
    longevity: dict[tuple, Fact] = field(default_factory=dict)  # (ed, group, pop, pacing)
    denoms: dict[tuple, int] = field(
        default_factory=dict
    )  # (ed, group, pop, page, table) -> denominator printed there
    anomalies: list[dict] = field(
        default_factory=list
    )  # source oddities seen while assembling (not failures)
    conflicts: list[dict] = field(default_factory=list)  # same fact printed twice with different values
    reprints: list[dict] = field(
        default_factory=list
    )  # summary tables that repeat another table (not loaded)


SURV_BASIS = {"surv": "overall", "surv_incl": "including_normal_battery_depletion",
              "surv_excl": "excluding_normal_battery_depletion"}  # fmt: skip
THERAPY = {"with": "with_compromised_therapy", "without": "without_compromised_therapy", "all": "not_split"}
OBS_ATTRS = {"registered_us_implants", "estimated_active_us_implants", "worldwide_sales", "estimated_longevity",
             "normal_battery_depletion", "max_delivered_energy", "number_of_us_advisories", "insulation",
             "type_and_or_fixation", "polarity", "steroid", "us_regulatory_approval", "family"}  # fmt: skip


def _marker(c: dict) -> str | None:
    """'advisory' | 'non_advisory' | None (unmarked) for one cell."""
    _base, pop = models.split_population(c["row"], c.get("dagger", False))
    return None if pop == "all" else pop


def _put(
    store: dict, key: tuple, fact: Fact, conflicts: list, detail_first: bool = True, ctx: tuple = ()
) -> None:
    old = store.get(key)
    if old is None:
        store[key] = fact
        return
    same = str(old.value) == str(fact.value)
    # keep the detail-page printing as the fact; the other is "also"
    if fact.table == "detail" and old.table != "detail" and detail_first:
        fact.also.append((old.page, old.table, old.raw))
        fact.also.extend(old.also)
        store[key] = fact
        keep, other = fact, old
    else:
        old.also.append((fact.page, fact.table, fact.raw))
        keep, other = old, fact
    if not same:
        conflicts.append({"key": "|".join(map(str, ctx + key)) + f"|vs|{other.table}", "value": keep.raw, "page": keep.page, "table": keep.table,
                          "other_value": other.raw, "other_page": other.page, "other_table": other.table})  # fmt: skip


def assemble(cells: list[dict], page_sections: dict[tuple[str, int], str]) -> Assembly:
    A = Assembly()
    adv_groups = set()
    for c in cells:
        if _marker(c) == "advisory":
            adv_groups.add((c["edition"], models.group_key(c["row"])))
    reprinted = reprinted_tables(cells)
    for (ed, page, table), other in sorted(reprinted.items()):
        A.reprints.append({"key": f"{ed}|{page}|{table}", "page": page,
                           "detail": f"{table} on {ed} p{page} repeats {other} cell for cell; not loaded"})  # fmt: skip
    for c in sorted(cells, key=lambda c: (c["edition"], int(c["page"]), c["table"], c["row"], c["field"])):
        ed, page, table, fld = c["edition"], int(c["page"]), c["table"], c["field"]
        raw = str(c["value"])
        label = c["row"]
        group = models.group_key(label)
        pop = _marker(c) or ("non_advisory" if (ed, group) in adv_groups else "all")
        okey = (ed, group, pop)
        ob = A.observations.get(okey)
        if ob is None:
            ob = A.observations[okey] = Observation(ed, group, pop, models.expand(label))
        ob.labels.add(models.split_population(label)[0])
        ob.pages.add(page)
        sec = page_sections.get((ed, page), "")
        if table == "detail":
            ob.detail_pages.add(page)
            ob.sections.append(sec)
        elif vocab.section_type(sec):
            ob.sections.append(sec)
        F = lambda v, raw=raw, page=page, table=table, c=c: Fact(v, raw, page, table, c.get("agreement", ""))  # noqa: E731
        parts = fld.split(".")
        if fld == "layout.y1_in_family_column":
            A.anomalies.append({"edition": ed, "page": page, "table": table, "row": label,
                                "kind": "survival_y1_in_family_column", "value": raw})  # fmt: skip
            continue
        if fld == "layout.stale_last_year_column":
            # D19: in a row with its 1-year value in the FAMILY column, the value under the last year header
            # reprints the previous edition's value for that year; it is not a survival estimate (not loaded)
            A.anomalies.append({"edition": ed, "page": page, "table": table, "row": label,
                                "kind": "survival_stale_last_year_column", "value": raw})  # fmt: skip
            continue
        try:
            # ---- observation attributes
            if fld in OBS_ATTRS or fld == "pct_returned":
                if fld == "family":
                    if is_number_text(raw):
                        A.anomalies.append({"edition": ed, "page": page, "table": table, "row": label,
                                            "kind": "family_cell_holds_number", "value": raw})  # fmt: skip
                        continue
                    _put(ob.attrs, ("family",), F(raw.replace("™", "™").strip()), A.conflicts, ctx=okey)
                    continue
                if fld == "pct_returned":
                    # kept per table: some editions print 0.00% in every row of the "with compromised therapy"
                    # worldwide table and the real share in the "without" table (2023-1 p63/p64)
                    scope = "worldwide" if "_ww" in table else "us"
                    therapy = (
                        "with"
                        if table.endswith("_with")
                        else "without"
                        if table.endswith("_without")
                        else "all"
                    )
                    _put(
                        ob.attrs,
                        (f"pct_returned_{scope}_{therapy}",),
                        F(to_pct(raw)[0]),
                        A.conflicts,
                        ctx=okey,
                    )
                    continue
                if fld == "registered_us_implants" and ("_ww" in table):
                    # 2017-2: a Worldwide table headed REGISTERED US IMPLANTS prints worldwide sales
                    A.anomalies.append({"edition": ed, "page": page, "table": table, "row": label,
                                        "kind": "worldwide_table_header_says_registered_us", "value": raw})  # fmt: skip
                    A.denoms[(ed, group, pop, page, table)] = to_int(raw)
                    _put(ob.attrs, ("worldwide_sales",), F(to_int(raw)), A.conflicts, ctx=okey)
                    continue
                if fld in ("registered_us_implants", "estimated_active_us_implants", "worldwide_sales",
                           "normal_battery_depletion"):  # fmt: skip
                    v, misprint = to_int_lenient(raw)
                    if misprint:
                        A.anomalies.append({"edition": ed, "page": page, "table": table, "row": label,
                                            "kind": misprint, "value": f"{fld}={raw}"})  # fmt: skip
                    if fld in ("registered_us_implants", "worldwide_sales"):
                        A.denoms[(ed, group, pop, page, table)] = v
                    _put(ob.attrs, (fld,), F(v), A.conflicts, ctx=okey)
                elif fld == "us_regulatory_approval":
                    ym = to_year_month(raw)
                    per = approval_per_member(raw)
                    if ym is None and per:
                        # "(1336T) August 1999; (1342T, 1346T) January 1998": one month per member model
                        for m, v in per.items():
                            _put(ob.attrs, ("us_regulatory_approval", m), F(v), A.conflicts, ctx=okey)
                        continue
                    if ym is None:
                        A.anomalies.append({"edition": ed, "page": page, "table": table, "row": label,
                                            "kind": "approval_not_a_month", "value": raw})  # fmt: skip
                        continue
                    _put(ob.attrs, (fld,), F(ym), A.conflicts, ctx=okey)
                elif fld in ("estimated_longevity", "max_delivered_energy"):
                    v = to_decimal_prefix(raw)
                    if v is not None:
                        _put(ob.attrs, (fld,), F(v), A.conflicts, ctx=okey)
                elif fld == "number_of_us_advisories":
                    v = to_advisories(raw)
                    if v is None:
                        A.anomalies.append({"edition": ed, "page": page, "table": table, "row": label,
                                            "kind": "advisories_not_a_number", "value": raw})  # fmt: skip
                        continue
                    _put(ob.attrs, (fld,), F(v), A.conflicts, ctx=okey)
                elif fld == "steroid":
                    _put(ob.attrs, (fld,), F(raw.strip().lower() == "yes"), A.conflicts, ctx=okey)
                else:
                    _put(ob.attrs, (fld,), F(" ".join(raw.split())), A.conflicts, ctx=okey)
                continue
            # ---- returned for analysis (lead observations)
            if fld.endswith("total_returned_for_analysis"):
                phase = (
                    parts[0]
                    if parts[0] in ("acute", "chronic")
                    else ("acute" if table == "lead_acute" else "chronic")
                )
                _put(ob.attrs, (f"{phase}_returned",), F(to_int(raw)), A.conflicts, ctx=okey)
                continue
            # ---- detail page tables
            if table == "detail":
                if parts[0] in ("with", "without", "all"):
                    therapy, mode, q = THERAPY[parts[0]], parts[1], parts[2]
                    _put(A.counts, (ed, group, pop, "us", therapy, mode, q), F(_qv(q, raw)), A.conflicts)
                elif parts[0] == "malf":
                    mode = ".".join(parts[1:-1])
                    _put(A.counts, (ed, group, pop, "us", "not_split", mode, parts[-1]), F(_qv(parts[-1], raw)),
                         A.conflicts)  # fmt: skip
                elif parts[0] in ("acute", "chronic"):
                    _put(
                        A.clinical,
                        (ed, group, pop, parts[0], parts[1], parts[2]),
                        F(_qv(parts[2], raw)),
                        A.conflicts,
                    )
                elif parts[0] in SURV_BASIS:
                    metric = parts[2]
                    v = to_int(raw) if metric == "sample_size" else to_pct(raw)[0]
                    _put(
                        A.survival,
                        (ed, group, pop, SURV_BASIS[parts[0]], "detail_page", parts[1], metric),
                        F(v),
                        A.conflicts,
                    )
                else:
                    A.anomalies.append({"edition": ed, "page": page, "table": table, "row": label,
                                        "kind": "unmapped_detail_field", "value": fld})  # fmt: skip
                continue
            # ---- summary tables
            if table.startswith("gen_malf_") or table.startswith("lead_malf_"):
                scope = "worldwide" if "_ww" in table else "us"
                therapy = ("with_compromised_therapy" if table.endswith("_with") else
                           "without_compromised_therapy" if table.endswith("_without") else "not_split")  # fmt: skip
                mode, q = ".".join(parts[:-1]), parts[-1]
                _put(A.counts, (ed, group, pop, scope, therapy, mode, q), F(_qv(q, raw)), A.conflicts)
            elif table in ("lead_acute", "lead_chronic"):
                phase = table.split("_")[1]
                _put(
                    A.clinical,
                    (ed, group, pop, phase, parts[0], parts[1]),
                    F(_qv(parts[1], raw)),
                    A.conflicts,
                )
            elif table in SURV_BASIS:
                if (ed, page, table) in reprinted:
                    continue  # recorded once per table below
                _put(A.survival, (ed, group, pop, SURV_BASIS[table], "summary_table", fld, "survival_probability"),
                     F(to_pct(raw)[0]), A.conflicts)  # fmt: skip
            elif table == "longevity":
                v = to_decimal_prefix(raw)
                if v is None:
                    A.anomalies.append({"edition": ed, "page": page, "table": table, "row": label,
                                        "kind": "longevity_not_a_number", "value": raw})  # fmt: skip
                    continue
                _put(A.longevity, (ed, group, pop, fld), F(v), A.conflicts)
            else:
                A.anomalies.append({"edition": ed, "page": page, "table": table, "row": label,
                                    "kind": "unmapped_table", "value": fld})  # fmt: skip
        except ValueError as e:
            A.anomalies.append({"edition": ed, "page": page, "table": table, "row": label, "kind": "unparsable",
                                "field": fld, "value": f"{fld}={raw!r}: {e}"})  # fmt: skip
    A.conflicts += survival_conflicts(A.survival)
    return A


def survival_conflicts(survival: dict) -> list[dict]:
    """A survival estimate printed on the detail page and in the summary table with different values (both kept)."""
    out = []
    for (ed, g, pop, basis, src, iv, met), f in sorted(survival.items()):
        if src != "detail_page":
            continue
        o = survival.get((ed, g, pop, basis, "summary_table", iv, met))
        if o is not None and str(o.value) != str(f.value):
            out.append({"key": f"{ed}|{g}|{pop}|{basis}|{iv}|{met}|vs|{o.table}", "value": f.raw, "page": f.page,
                        "table": f.table, "other_value": o.raw, "other_page": o.page, "other_table": o.table})  # fmt: skip
    return out


def reprinted_tables(cells: list[dict]) -> dict[tuple, str]:
    """{(edition, page, table): other table} for a survival summary table that repeats another table of the same page
    cell for cell (every row label and value), e.g. 2025-2 p145, where the EXCLUDING NORMAL BATTERY DEPLETION
    table reprints the INCLUDING table. Such a table is not loaded as the curve its heading names."""
    tabs: dict[tuple, dict] = {}
    for c in cells:
        if c["table"] in ("surv_incl", "surv_excl") and re.fullmatch(r"y\d+", c["field"]):
            tabs.setdefault((c["edition"], int(c["page"]), c["table"]), {})[(c["row"], c["field"])] = str(
                c["value"]
            )
    out = {}
    for (ed, page, table), cells_ in tabs.items():
        if table != "surv_excl":
            continue
        inc = tabs.get((ed, page, "surv_incl"))
        if inc and len(cells_) >= 10 and inc == cells_:
            out[(ed, page, table)] = "surv_incl"
    return out


def _qv(q: str, raw: str):
    if q == "qty":
        return to_int(raw)
    return raw.replace(" ", "")  # rates are kept as printed; the transform splits value / below-threshold


def device_type_of(ob: Observation) -> tuple[str, str, str | None] | None:
    """Device type from the detail page section if any, else the most common known summary section."""
    secs = [s for s in ob.sections if vocab.section_type(s)]
    if not secs:
        return None
    best = max(sorted(set(secs)), key=secs.count)
    return vocab.section_type(best)
