"""Part C9: hub consistency. Every hub product code x year row's per-source columns must equal

1. an independent recount from the raw files + that source's accepted links (``oracle``),
2. the source's own ``category_year.csv`` export (pass-through), and
3. the hub's RDF (``hub:ProductCodeYear`` measure triples).

Semantics checked on the way: ``cov_<src>`` True => every measure of that source is filled (0 = observed
none); ``cov_<src>`` False => every measure is blank (absent = not covered).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd

from eval.integration.checks_c import norm
from eval.integration.decisions import FAULT_LABELS
from eval.integration.results import FAIL, PASS, WARN, Check

# hub column -> oracle / source-export column
RECOUNT = {
    "ca": {
        "ca_incidents": "incidents",
        "ca_deaths": "deaths",
        "ca_injuries": "injuries",
        "ca_potential_death_injury": "potential_death_injury",
        "ca_recall_linked": "recall_linked",
        # one column per hc_incidents device-fault label (fault.PRECEDENCE, D25)
        **{f"ca_fault_{lab}": f"fault_{lab}" for lab in FAULT_LABELS},
    },
    "op": {
        "op_payments": "payments",
        "op_amount_usd": "amount_usd",
        "op_studies": "studies",
        "op_manufacturers": "manufacturers",
    },
    "cyber": {
        "cyber_advisories": "advisories",
        "cyber_cves": "cves",
        "cyber_cves_with_vendor_fix": "cves_with_vendor_fix",
        "cyber_share_cves_vendor_fix": "share_cves_vendor_fix",
        "cyber_max_cvss": "max_cvss",
        "cyber_critical_or_high_cves": "critical_or_high_cves",
        "cyber_known_exploited_cves": "known_exploited_cves",
        "cyber_linked_products": "linked_products",
        "cyber_link_confidence_max": "link_confidence_max",
        "cyber_link_confidence_min": "link_confidence_min",
    },
}
SOURCE_OF = {"ca": "hc_incidents", "op": "open_payments", "cyber": "device_cyber"}
NOT_MEASURES = {"product_code", "year", "partial_year"}


def read_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def measure_cols(hub: pd.DataFrame, prefix: str) -> list[str]:
    return [c for c in hub.columns if c.startswith(prefix + "_") and c not in NOT_MEASURES]


def cnorm(v) -> str:
    """Hub contract: booleans True/False are stored as 1/0; otherwise values must be equal (norm)."""
    v = norm(v)
    return {"True": "1", "False": "0"}.get(v, v)


def _key(df: pd.DataFrame) -> pd.Series:
    return df["product_code"].str.upper() + "|" + df["year"].astype(str)


def _mismatches(a: dict, b: dict, cols: list[tuple[str, str]], limit: int = 15) -> tuple[dict, list]:
    per_col, ex = {}, []
    for k in sorted(set(a) & set(b)):
        ra, rb = a[k], b[k]
        for ca, cb in cols:
            va, vb = cnorm(ra.get(ca)), cnorm(rb.get(cb))
            if va != vb:
                per_col[ca] = per_col.get(ca, 0) + 1
                if len(ex) < limit:
                    ex.append({"key": k, "column": ca, "hub": va, "other": vb})
    return per_col, ex


def coverage_semantics(hub: pd.DataFrame) -> Check:
    c = Check(
        id="C9.coverage_semantics",
        title="cov_<src> True => measures filled (0 = none); False => blank",
        status=PASS,
    )
    probs = {}
    for prefix in ("mdr", "k510", "pma", "recall", "papers", "ca", "op", "cyber"):
        cov = f"cov_{prefix}"
        if cov not in hub.columns:
            continue
        # measure columns of this block = columns after cov_x up to the next cov_ column
        cols = list(hub.columns)
        i = cols.index(cov) + 1
        block = []
        while i < len(cols) and not cols[i].startswith("cov_") and cols[i] != "partial_year":
            block.append(cols[i])
            i += 1
        # text-valued columns (top problems, link methods, share/max when nothing to score) may be blank
        numeric = [
            b
            for b in block
            if not any(
                t in b
                for t in (
                    "top_problem",
                    "link_methods",
                    "review_status",
                    "share_",
                    "max_cvss",
                    "link_confidence",
                    "partial_year",
                    "regime_break",
                )
            )
        ]
        t = hub[cov] == "True"
        f = hub[cov] == "False"
        blank_when_true = {b: int((t & (hub[b] == "")).sum()) for b in numeric}
        filled_when_false = {b: int((f & (hub[b] != "")).sum()) for b in block}
        bad = {
            k: v
            for k, v in {
                **{"blank_when_covered:" + k: v for k, v in blank_when_true.items()},
                **{"filled_when_not_covered:" + k: v for k, v in filled_when_false.items()},
            }.items()
            if v
        }
        other = int((~(t | f)).sum())
        if other:
            bad["cov_not_boolean"] = other
        if bad:
            probs[prefix] = bad
    c.counts = {"rows": len(hub), "problems": probs}
    c.status = FAIL if probs else PASS
    c.tells_us = "Zero and absent are kept apart in the hub table, as the hub contract says."
    c.does_not_tell_us = (
        "That the coverage flag itself is set for the right code x year cells - see C9.hub_vs_raw.*."
    )
    return c


def hub_vs_raw(hub: pd.DataFrame, prefix: str, recount: pd.DataFrame) -> Check:
    src = SOURCE_OF[prefix]
    c = Check(
        id=f"C9.hub_vs_raw.{src}",
        title=f"hub {prefix}_* columns == independent recount from {src} raw files",
        status=PASS,
    )
    cov = f"cov_{prefix}"
    hk = hub.assign(_k=_key(hub)).set_index("_k")
    rc = recount.assign(year=recount["year"].astype(str))
    rk = rc.assign(_k=_key(rc)).set_index("_k")
    hub_cov = set(hk.index[hk[cov] == "True"])
    rec_keys = set(rk.index)
    not_in_hub = sorted(rec_keys - set(hk.index))
    hub_not_cov = sorted(rec_keys & set(hk.index) - hub_cov)
    hub_extra_cov = sorted(hub_cov - rec_keys)
    cols = [(h, o) for h, o in RECOUNT[prefix].items() if o in rk.columns and h in hk.columns]
    a = {k: hk.loc[k].to_dict() for k in sorted(rec_keys & hub_cov)}
    b = {k: rk.loc[k].to_dict() for k in a}
    per_col, ex = _mismatches(a, b, cols)
    c.counts = {
        "recount_cells": len(rec_keys),
        "hub_covered_cells": len(hub_cov),
        "compared_cells": len(a),
        "columns": [h for h, _ in cols],
        "mismatching_cells_per_column": per_col,
        "recount_cells_missing_from_hub": len(not_in_hub),
        "recount_cells_hub_marks_not_covered": len(hub_not_cov),
        "hub_covered_cells_without_recount": len(hub_extra_cov),
        "recount_codes": int(rk["product_code"].nunique()),
        "nonzero_cells_recount": int((rk[[o for _, o in cols][0]].map(norm) != "0").sum()) if cols else 0,
    }
    c.evidence = {
        "mismatch_examples": ex,
        "missing_from_hub": not_in_hub[:15],
        "hub_not_covered": hub_not_cov[:15],
        "hub_covered_without_recount": hub_extra_cov[:15],
    }
    failed = per_col or not_in_hub or hub_not_cov or hub_extra_cov
    c.status = FAIL if failed else PASS
    if failed:
        c.defects.append(
            {
                "source": f"{src} / hub",
                "summary": f"hub {prefix}_* disagrees with raw recount",
                "evidence": c.evidence,
            }
        )
    c.tells_us = (
        f"Every covered {prefix}_* hub cell (code x year) equals a count recomputed from the raw {src} "
        "files plus its accepted links, without using the source's transform code; zero vs absent agree."
    )
    c.does_not_tell_us = (
        "That the accepted links are right (both sides use them) or that the columns not "
        "recounted here (IMDRF-derived HC columns, link-method text) are right."
    )
    return c


def hub_vs_export(hub: pd.DataFrame, prefix: str, export: pd.DataFrame) -> Check:
    src = SOURCE_OF[prefix]
    c = Check(
        id=f"C9.hub_vs_export.{src}", title=f"hub {prefix}_* columns == {src} category_year.csv", status=PASS
    )
    cov = f"cov_{prefix}"
    hk = hub.assign(_k=_key(hub)).set_index("_k")
    ek = export.assign(_k=_key(export)).set_index("_k")
    hub_cov = set(hk.index[hk[cov] == "True"])
    cols = [
        (h, h[len(prefix) + 1 :]) for h in measure_cols(hub, prefix) if h[len(prefix) + 1 :] in ek.columns
    ]
    a = {k: hk.loc[k].to_dict() for k in sorted(set(ek.index) & hub_cov)}
    b = {k: ek.loc[k].to_dict() for k in a}
    per_col, ex = _mismatches(a, b, cols)
    missing = sorted(set(ek.index) - hub_cov)
    extra = sorted(hub_cov - set(ek.index))
    totals = {}
    for h, e in cols:
        th = _total(hk.loc[sorted(set(ek.index) & set(hk.index)), h]) if len(ek) else Decimal(0)
        te = _total(ek[e])
        if th is not None and te is not None:
            totals[h] = {"hub": str(th), "export": str(te), "equal": th == te}
    no_hub_col = sorted(
        col
        for col in export.columns
        if col not in ("product_code", "year", "coverage") and f"{prefix}_{col}" not in hub.columns
    )
    c.counts = {
        "export_rows": len(ek),
        "compared": len(a),
        "columns": len(cols),
        "column_totals": totals,
        "export_columns_missing_from_hub": no_hub_col,
        "mismatching_cells_per_column": per_col,
        "export_rows_not_covered_in_hub": len(missing),
        "hub_covered_rows_not_in_export": len(extra),
    }
    c.evidence = {"examples": ex, "not_covered": missing[:15], "extra": extra[:15]}
    bad_totals = {h: t for h, t in totals.items() if not t["equal"]}
    c.status = FAIL if (per_col or missing or extra or bad_totals or no_hub_col) else PASS
    if no_hub_col:
        c.defects.append(
            {"source": "hub", "summary": f"{src} export columns not in the hub table", "evidence": no_hub_col}
        )
    c.tells_us = (
        f"The hub copies {src}'s own export cell for cell (all {len(cols)} shared columns), every export "
        "column is in the hub, and each column's total over the export's rows is the same in both."
    )
    c.does_not_tell_us = "That the export is right - see C9.hub_vs_raw."
    return c


def _total(values) -> Decimal | None:
    """Sum of a column (blank = 0); None for a non-numeric (text / boolean) column."""
    tot = Decimal(0)
    for v in values:
        v = cnorm(v)  # hub contract: True/False -> 1/0 on both sides
        if v == "":
            continue
        try:
            tot += Decimal(v)
        except InvalidOperation:
            return None
    return tot


def hub_includes_sources(hub_json: Path, sources: list[str]) -> Check:
    """Every tested source feeds the hub table (the hub build records each export it read)."""
    import json

    meta = json.loads(Path(hub_json).read_text())
    read = {s["key"]: s for s in meta.get("sources", [])}
    missing = [k for k in sources if k not in read]
    c = Check(
        id="C9.hub_includes_sources",
        title="Every source's category_year.csv is in the hub build",
        status=FAIL if missing else PASS,
        counts={k: {"read": k in read, "rows_in": read.get(k, {}).get("rows_in")} for k in sources},
        tells_us="The hub's product code x year table covers every graph the suite tests.",
        does_not_tell_us="That the copied values are right (C9.hub_vs_export / C9.hub_vs_raw).",
    )
    for k in missing:
        c.defects.append(
            {
                "source": "hub",
                "summary": f"the hub build does not read {k}/out/<run>/category_year.csv "
                "(hub/config.py SOURCE_PREFIX has no entry for it)",
                "evidence": [f"hub build read only {sorted(read)}"],
            }
        )
    return c


FAULT_COLS = tuple(f"ca_fault_{lab}" for lab in FAULT_LABELS)  # hc_incidents fault.PRECEDENCE


def fault_columns_add_up(hub: pd.DataFrame) -> Check:
    """hc_incidents D25: every incident has exactly one device-fault label, so the ca_fault_* columns (one per
    label in hc_incidents' fault.PRECEDENCE) add up to ca_incidents in every covered code x year cell. A hub
    with a different label set (a label added or dropped on one side only) fails here."""
    have = [c for c in FAULT_COLS if c in hub.columns]
    extra = sorted(c for c in hub.columns if c.startswith("ca_fault_") and c not in FAULT_COLS)
    c = Check(
        id="C9.fault_columns_add_up",
        title="hub ca_fault_* columns sum to ca_incidents in every covered cell",
        status=PASS,
        tells_us="The device-fault label reached the hub complete: one label per incident, no incident lost or "
        "counted twice under a code x year.",
        does_not_tell_us="That the labels are right (C9.hub_vs_raw.hc_incidents recounts them from the raw "
        "conclusion codes; the mapping itself is under human review).",
    )
    if len(have) < len(FAULT_COLS) or extra:
        c.status = FAIL
        c.counts = {"fault_columns_in_hub": have, "expected": list(FAULT_COLS), "unexpected_in_hub": extra}
        c.defects.append(
            {
                "source": "hub",
                "summary": "hub ca_fault_* columns differ from hc_incidents' label set (fault.PRECEDENCE)",
                "evidence": {"missing": sorted(set(FAULT_COLS) - set(have)), "unexpected": extra},
            }
        )
        return c
    cov = hub[hub["cov_ca"] == "True"]
    tot = sum(cov[col].map(lambda v: int(Decimal(norm(v) or 0))) for col in FAULT_COLS)
    inc = cov["ca_incidents"].map(lambda v: int(Decimal(norm(v) or 0)))
    bad = cov[tot != inc]
    c.counts = {
        "covered_cells": len(cov),
        "cells_not_adding_up": len(bad),
        "incidents_total": int(inc.sum()),
        "fault_totals": {
            col: int(cov[col].map(lambda v: int(Decimal(norm(v) or 0))).sum()) for col in FAULT_COLS
        },
    }
    if len(bad):
        c.status = FAIL
        c.evidence = {"examples": (bad["product_code"] + "|" + bad["year"]).head(15).tolist()}
        c.defects.append(
            {"source": "hc_incidents / hub", "summary": "fault columns do not add up", "evidence": c.evidence}
        )
    return c


def camel(col: str) -> str:
    parts = col.split("_")
    return parts[0] + "".join(p[:1].upper() + p[1:] for p in parts[1:])


HUB_NS = "https://bmedesign.org/device-hub/ns/"


def hub_rdf_vs_csv(hub: pd.DataFrame, run) -> Check:
    """Hub RDF measure triples == hub CSV, for every measure predicate the hub ontology uses."""
    c = Check(
        id="C9.hub_rdf_vs_csv",
        title="hub:ProductCodeYear measure triples == hub category_year.csv",
        status=PASS,
    )
    hk = hub.assign(_k=_key(hub)).set_index("_k")
    preds = {
        r["p"]
        for r in run(f"""SELECT DISTINCT ?p WHERE {{ ?n a <{HUB_NS}ProductCodeYear> ; ?p ?o
        FILTER(STRSTARTS(STR(?p), "{HUB_NS}")) }}""")
    }
    nodes = run(f"""SELECT (COUNT(*) AS ?c) WHERE {{ ?n a <{HUB_NS}ProductCodeYear> }}""")[0]["c"]
    per, ex, compared, unmapped = {}, [], 0, []
    for col in [x for x in hub.columns if x not in NOT_MEASURES and not x.startswith("cov_")]:
        p = HUB_NS + camel(col)
        if p not in preds:
            unmapped.append(col)
            continue
        rows = run(f"""SELECT ?n ?v WHERE {{ ?n <{p}> ?v }}""")
        for r in rows:
            code, year = r["n"].rstrip("/").split("/")[-2:]
            k = f"{code.upper()}|{year}"
            compared += 1
            hv = norm(hk.loc[k, col]) if k in hk.index else "<no csv row>"
            if hv != norm(r["v"]):
                per[col] = per.get(col, 0) + 1
                if len(ex) < 15:
                    ex.append({"key": k, "column": col, "csv": hv, "rdf": norm(r["v"])})
    c.counts = {
        "nodes": int(nodes),
        "triples_compared": compared,
        "mismatches_per_column": per,
        "csv_columns_without_predicate": unmapped,
    }
    c.evidence = ex
    c.status = FAIL if per else (WARN if unmapped else PASS)
    c.tells_us = (
        "What a SPARQL user reads from the hub is what the CSV/SQLite says (no drift between exports)."
    )
    c.does_not_tell_us = (
        "That cells with no RDF node (all-zero rows) are right - they are checked in the CSV."
    )
    return c


def run_hub_checks(
    hub_csv: Path, exports: dict[str, Path], oracle, run=None, sources: list[str] | None = None
) -> list[Check]:
    hub = read_csv(hub_csv)
    out = [coverage_semantics(hub)]
    hub_json = Path(hub_csv).with_suffix(".json")
    if sources and hub_json.exists():
        out.append(hub_includes_sources(hub_json, sources))
    if "cov_ca" in hub.columns:
        out.append(fault_columns_add_up(hub))
    recounts = {"ca": oracle.hc_code_year, "op": oracle.op_code_year, "cyber": oracle.cyber_code_year}
    for prefix, fn in recounts.items():
        try:
            out.append(hub_vs_raw(hub, prefix, fn()))
        except Exception as e:  # noqa: BLE001 - reported, not fatal
            out.append(
                Check(
                    id=f"C9.hub_vs_raw.{SOURCE_OF[prefix]}",
                    title="recount",
                    status=FAIL,
                    evidence={"error": f"{type(e).__name__}: {e}"},
                )
            )
        ex = exports.get(SOURCE_OF[prefix])
        if ex and Path(ex).exists():
            out.append(hub_vs_export(hub, prefix, read_csv(ex)))
    if run is not None:
        out.append(hub_rdf_vs_csv(hub, run))
    return out
