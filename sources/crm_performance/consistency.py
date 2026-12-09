"""Consistency checks on the assembled report facts (independent of the RDF).

Hard checks: a violation fails validation unless it is listed in ``source_anomalies.csv`` (check, key, reason),
i.e. it was looked at and is how the source prints it. Soft checks are measured and reported only.

  hard  active_le_registered        estimated active US implants <= registered US implants
  hard  count_le_denominator        every malfunction / observation count <= its denominator (registered, or
                                    worldwide sales for worldwide tables)
  hard  rate_matches_count          printed rate == count / denominator * 100 rounded to 2 decimals (+-0.01
                                    for the report's own rounding); '<0.01%' needs 0 < count/denominator < 0.01%
  hard  survival_in_range           0 <= survival <= 100, standard error >= 0
  hard  survival_non_increasing     along each curve (detail page or summary row) ordered by months
  hard  categories_sum_to_total     the categories of one block sum to its Total row
  hard  subcategories_le_parent     lead sub-categories sum to at most their parent category
  hard  advisory_consistent         advisory and non-advisory observations of a model share its approval month
                                    and models; their registered implants are each <= the model's total when
                                    printed
  hard  detail_vs_summary           a number printed twice (detail page and summary table, or two summary tables)
                                    with different values: every such pair must be listed with its reason
  hard  survival_table_reprinted    a survival summary table that repeats another table of its page cell for cell
                                    (2025-2 p145): never loaded as the curve its heading names
  hard  model_in_one_group          within one edition, a model number belongs to one reporting group only
                                    (else its implants and malfunctions are counted twice)
  soft  family_name_differs         the family name printed on the detail page and in a summary table differs
  soft  registered_non_decreasing   registered US implants never fall from one edition to the next (they are
                                    cumulative since approval)
  soft  min_registered_500          the report's own inclusion rule: >= 500 registered US implants
  soft  survival_sample_ge_200      the report's own rule: survival intervals need an effective sample >= 200
"""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from sources.crm_performance import rules
from sources.crm_performance.assemble import PCT, Assembly

HERE = Path(__file__).resolve().parent
SOURCE_ANOMALIES = HERE / "source_anomalies.csv"
HARD = ("active_le_registered", "count_le_denominator", "rate_matches_count", "survival_in_range",
        "survival_non_increasing", "categories_sum_to_total", "subcategories_le_parent", "advisory_consistent",
        "detail_vs_summary", "survival_table_reprinted", "model_in_one_group")  # fmt: skip
SOFT = ("family_name_differs", "registered_non_decreasing", "min_registered_500", "survival_sample_ge_200",
        "pct_returned_with_vs_without")  # fmt: skip
RATE_TOL = Decimal("0.0101")
# printed values that cannot be read as numbers (malformed digit groups such as '13,,690'): kept out of the
# graph; each must be listed in source_anomalies.csv (key edition|page|table|row|field), see unparsable()
VALUE_CHECKS = ("unparsable_value",)


def _on_pages(exc: dict, pages: set | None) -> dict:
    """Exceptions whose (edition, page) was read in this run (None = all): only those can be stale."""
    if pages is None:
        return exc
    return {k: r for k, r in exc.items() if (k[1].split("|")[0], int(r["page"])) in pages}


def unparsable(anomalies: list[dict], exceptions: dict | None = None, pages: set | None = None) -> dict:
    exc = _on_pages(load_exceptions() if exceptions is None else exceptions, pages)
    keys = [f"{a['edition']}|{a['page']}|{a['table']}|{a['row']}|{a.get('field', '')}" for a in anomalies
            if a["kind"] == "unparsable"]  # fmt: skip
    listed = {k for (c, k) in exc if c == "unparsable_value"}
    return {"values": len(keys), "unlisted": sorted(set(keys) - listed), "stale": sorted(listed - set(keys))}


def _months(interval: str) -> int:
    return int(interval[1:]) * (12 if interval[0] == "y" else 1)


def _rate(raw: str) -> tuple[Decimal, bool] | None:
    m = PCT.match(str(raw).replace(" ", ""))
    return (Decimal(m.group(2)), bool(m.group(1))) if m else None


def run(asm: Assembly) -> dict[str, list[dict]]:
    v: dict[str, list[dict]] = {k: [] for k in HARD + SOFT}
    obs = asm.observations

    def denom(ed, g, pop, scope, page=None, table=None):
        """The denominator printed in the same table (worldwide tables of one edition may print different sales
        for the same model, 2023-2 p190), else the observation's."""
        d = asm.denoms.get((ed, g, pop, page, table))
        if d is not None:
            return d
        o = obs.get((ed, g, pop))
        if o is None:
            return None
        f = o.attrs.get(("registered_us_implants",) if scope == "us" else ("worldwide_sales",))
        return f.value if f else None

    # ---- implants
    for (ed, g, pop), o in obs.items():
        reg, act = o.attrs.get(("registered_us_implants",)), o.attrs.get(("estimated_active_us_implants",))
        if reg and act and act.value > reg.value:
            v["active_le_registered"].append({"key": f"{ed}|{g}|{pop}", "page": act.page,
                                              "detail": f"active {act.value} > registered {reg.value}"})  # fmt: skip
        if reg and pop == "all" and reg.value < 500:
            v["min_registered_500"].append(
                {"key": f"{ed}|{g}|{pop}", "page": reg.page, "detail": f"registered {reg.value}"}
            )
    # ---- counts: <= denominator, rate, sums
    blocks: dict[tuple, dict[str, tuple[int, int]]] = defaultdict(dict)
    for key, f in asm.counts.items():
        ed, g, pop, scope, therapy, mode, q = key
        if q != "qty":
            continue
        d = denom(ed, g, pop, scope, f.page, f.table)
        blocks[(ed, g, pop, scope, therapy, f.table == "detail")][mode] = (f.value, f.page)
        if d is not None and f.value > d:
            v["count_le_denominator"].append(
                {"key": "|".join(map(str, key)), "page": f.page, "detail": f"{f.value} > {d}"}
            )
        rf = asm.counts.get(key[:-1] + ("rate",))
        if rf is None or d in (None, 0):
            continue
        r = _rate(rf.value)
        if r is None:
            continue
        exact = Decimal(f.value) * 100 / Decimal(d)
        ok = (Decimal(0) < exact < r[0]) if r[1] else abs(exact - r[0]) <= RATE_TOL
        if not ok:
            v["rate_matches_count"].append({"key": "|".join(map(str, key)), "page": rf.page,
                                            "detail": f"printed {rf.value}, {f.value}/{d} = {exact:.4f}%"})  # fmt: skip
    for (ed, g, pop, phase, cat, q), f in asm.clinical.items():
        if q != "qty":
            continue
        d = denom(ed, g, pop, "us", f.page, f.table)
        if d is not None and f.value > d:
            v["count_le_denominator"].append(
                {"key": f"{ed}|{g}|{pop}|{phase}|{cat}", "page": f.page, "detail": f"{f.value} > {d}"}
            )
        rf = asm.clinical.get((ed, g, pop, phase, cat, "rate"))
        r = _rate(rf.value) if rf else None
        if r and d:
            exact = Decimal(f.value) * 100 / Decimal(d)
            ok = (Decimal(0) < exact < r[0]) if r[1] else abs(exact - r[0]) <= RATE_TOL
            if not ok:
                v["rate_matches_count"].append({"key": f"{ed}|{g}|{pop}|{phase}|{cat}", "page": rf.page,
                                                "detail": f"printed {rf.value}, {f.value}/{d} = {exact:.4f}%"})  # fmt: skip
    for bkey, modes in blocks.items():
        if "total" not in modes:
            continue
        tops = {m: q for m, q in modes.items() if m != "total" and "." not in m}
        if tops:
            s = sum(q for q, _p in tops.values())
            if s != modes["total"][0]:
                v["categories_sum_to_total"].append({"key": "|".join(map(str, bkey)), "page": modes["total"][1],
                                                     "detail": f"sum {s} != total {modes['total'][0]} ({sorted(tops)})"})  # fmt: skip
        for parent in {m.split(".")[0] for m in modes if "." in m}:
            subs = sum(q for m, (q, _p) in modes.items() if m.startswith(parent + "."))
            if parent in modes and subs > modes[parent][0]:
                v["subcategories_le_parent"].append({"key": "|".join(map(str, bkey)) + "|" + parent,
                                                     "page": modes[parent][1], "detail": f"subs {subs} > {modes[parent][0]}"})  # fmt: skip
    # ---- survival
    curves: dict[tuple, list[tuple[int, Decimal, int, str]]] = defaultdict(list)
    for (ed, g, pop, basis, src, interval, metric), f in asm.survival.items():
        if metric == "survival_probability":
            if not (0 <= f.value <= 100):
                v["survival_in_range"].append(
                    {"key": f"{ed}|{g}|{pop}|{basis}|{interval}", "page": f.page, "detail": str(f.value)}
                )
            curves[(ed, g, pop, basis, src)].append((_months(interval), f.value, f.page, interval))
        elif metric == "standard_error" and f.value < 0:
            v["survival_in_range"].append(
                {"key": f"{ed}|{g}|{pop}|{basis}|{interval}|se", "page": f.page, "detail": str(f.value)}
            )
        elif metric == "sample_size" and f.value < 200:
            v["survival_sample_ge_200"].append(
                {"key": f"{ed}|{g}|{pop}|{basis}|{interval}", "page": f.page, "detail": str(f.value)}
            )
    for ckey, pts in curves.items():
        pts = sorted(set(pts))
        for (_m1, s1, _p1, i1), (_m2, s2, p2, i2) in zip(pts, pts[1:], strict=False):
            if s2 > s1:
                v["survival_non_increasing"].append({"key": "|".join(map(str, ckey)) + f"|{i1}->{i2}", "page": p2,
                                                     "detail": f"{s1} -> {s2}"})  # fmt: skip
    # ---- advisory populations
    by_model: dict[tuple, dict[str, object]] = defaultdict(dict)
    for (ed, g, pop), o in obs.items():
        by_model[(ed, g)][pop] = o
    for (ed, g), pops in by_model.items():
        if "advisory" not in pops:
            continue
        if "non_advisory" not in pops and "all" not in pops:
            v["advisory_consistent"].append({"key": f"{ed}|{g}", "page": min(pops["advisory"].pages),
                                             "detail": "advisory population without the rest of the model"})  # fmt: skip
        appr = {p: o.attrs.get(("us_regulatory_approval",)) for p, o in pops.items()}
        vals = {f.value for f in appr.values() if f}
        if len(vals) > 1:
            v["advisory_consistent"].append({"key": f"{ed}|{g}", "page": min(pops["advisory"].pages),
                                             "detail": f"approval months differ: {sorted(vals)}"})  # fmt: skip
        if "all" in pops:
            tot = pops["all"].attrs.get(("registered_us_implants",))
            for p in ("advisory", "non_advisory"):
                f = pops[p].attrs.get(("registered_us_implants",)) if p in pops else None
                if tot and f and f.value > tot.value:
                    v["advisory_consistent"].append(
                        {"key": f"{ed}|{g}|{p}", "page": f.page, "detail": f"{f.value} > all {tot.value}"}
                    )
    # ---- printed twice with different values (hard; family names: soft)
    for c in asm.conflicts:
        chk = "family_name_differs" if c["key"].split("|")[3:4] == ["family"] else "detail_vs_summary"
        v[chk].append({"key": c["key"], "page": c["page"],
                       "detail": f"{c['value']} (p{c['page']} {c['table']}) vs {c['other_value']} (p{c['other_page']} {c['other_table']})"})  # fmt: skip
    v["survival_table_reprinted"] += asm.reprints
    # ---- one group per model and edition
    groups_of: dict[tuple, set] = defaultdict(set)
    pages_of: dict[tuple, set] = defaultdict(set)
    for (ed, g, _pop), o in obs.items():
        for m in o.models:
            groups_of[(ed, m)].add(g)
            pages_of[(ed, m)] |= o.pages
    for (ed, m), gs in sorted(groups_of.items()):
        if len(gs) > 1:
            v["model_in_one_group"].append({"key": f"{ed}|{m}", "page": min(pages_of[(ed, m)]),
                                            "detail": f"{m} is in {len(gs)} groups: {sorted(gs)}"})  # fmt: skip
    # ---- soft: cumulative registered implants across editions
    series: dict[tuple, list[tuple[str, int, int]]] = defaultdict(list)
    for (ed, g, pop), o in obs.items():
        f = o.attrs.get(("registered_us_implants",))
        if f:
            series[(g, pop)].append((ed, f.value, f.page))
    for (g, pop), s in series.items():
        s.sort()
        for (e1, r1, _p1), (e2, r2, p2) in zip(s, s[1:], strict=False):
            if r2 < r1:
                v["registered_non_decreasing"].append(
                    {"key": f"{g}|{pop}|{e1}->{e2}", "page": p2, "detail": f"{r1} -> {r2}"}
                )
    for (ed, g, pop), o in obs.items():
        for scope in ("us", "worldwide"):
            a, b = (
                o.attrs.get((f"pct_returned_{scope}_with",)),
                o.attrs.get((f"pct_returned_{scope}_without",)),
            )
            if a and b and a.value != b.value:
                v["pct_returned_with_vs_without"].append({"key": f"{ed}|{g}|{pop}|{scope}", "page": a.page,
                                                          "detail": f"with {a.value}% vs without {b.value}%"})  # fmt: skip
    return v


def load_exceptions(path: Path | None = None) -> dict[tuple[str, str], dict]:
    path = path or rules.path("source_anomalies.csv")
    if not path.exists():
        return {}
    out = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["check"] not in HARD + VALUE_CHECKS:
                raise ValueError(f"source anomaly for unknown/soft check {r['check']!r}")
            if not r.get("reason", "").strip():
                raise ValueError(f"source anomaly without a reason: {r}")
            out[(r["check"], r["key"])] = r
    return out


def evaluate(
    violations: dict[str, list[dict]], exceptions: dict | None = None, pages: set | None = None
) -> dict:
    """{check: {n, excepted, failing: [...]}, stale_exceptions: [...]} for hard checks; counts for soft.
    ``pages`` = the (edition, page) pairs read in this run; exceptions elsewhere are not judged."""
    exc = _on_pages(load_exceptions() if exceptions is None else exceptions, pages)
    used = set()
    out: dict = {"hard": {}, "soft": {}}
    for chk in HARD:
        failing = []
        for x in violations.get(chk, []):
            k = (chk, x["key"])
            if k in exc:
                used.add(k)
            else:
                failing.append(x)
        out["hard"][chk] = {"violations": len(violations.get(chk, [])), "excepted": len(violations.get(chk, [])) - len(failing),
                            "failing": failing}  # fmt: skip
    for chk in SOFT:
        out["soft"][chk] = {"n": len(violations.get(chk, [])), "examples": violations.get(chk, [])[:20]}
    out["stale_exceptions"] = [{"check": c, "key": k} for (c, k) in exc if (c, k) not in used and c in HARD]
    return out


def key_re(s: str) -> re.Pattern:  # noqa: D103 - for tests
    return re.compile(re.escape(s))
