"""Exploratory data analysis of the Health Canada Medical Device Incident (MDI) extract.

Run BEFORE any converter decision (validation ladder step 0). Reads the raw .dsv files
exactly as published (pipe-delimited, UTF-8 with BOM, all values kept as strings so that
"empty" and "missing" can be told apart), and writes:

  <out>/eda.json          every number quoted in EDA.md
  <out>/*.png             charts referenced by EDA.md
  <out>/pref_code_match.csv   one row per Health Canada preferred-name code with the
                              product-code match class (input for DECISIONS.md and review)

Usage:
  python -m sources.hc_incidents.eda.eda --extract <dir with *.dsv> \
      --fda-codes <frink product_codes.tsv> --out <dir>
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from sources.hc_incidents import matching  # noqa: E402
from sources.hc_incidents.extract import FILES, parse_code_table, read_dsv, resolve_retired  # noqa: E402

# Neutral, colour-blind-safe palette (Okabe-Ito order)
PALETTE = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9", "#F0E442", "#999999"]


def completeness(df: pd.DataFrame) -> dict:
    out = {}
    for c in df.columns:
        s = df[c].str.strip()
        out[c] = {
            "non_empty": int((s != "").sum()),
            "pct_non_empty": round(100 * (s != "").mean(), 2),
            "distinct": int(s.nunique()),
        }
    return out


def _savefig(fig, out: Path, name: str):
    fig.tight_layout()
    fig.savefig(out / name, dpi=130)
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--extract", required=True, type=Path)
    ap.add_argument("--fda-codes", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    out = a.out
    out.mkdir(parents=True, exist_ok=True)
    R: dict = {"files": {}}

    D = {}
    for f in FILES:
        p = a.extract / f"{f}.dsv"
        raw = p.read_bytes()
        n_lines = raw.count(b"\n")
        df = read_dsv(p)
        D[f] = df
        R["files"][f] = {
            "bytes": len(raw),
            "utf8_bom": raw[:3] == b"\xef\xbb\xbf",
            "physical_lines_incl_header": n_lines,
            "rows": len(df),
            "columns": list(df.columns),
            "exact_duplicate_rows": int(df.duplicated().sum()),
            "completeness": completeness(df),
            "non_ascii_rows": int(
                df.apply(lambda col: col.str.contains(r"[^\x00-\x7f]", regex=True)).any(axis=1).sum()
            ),
            "replacement_char_rows": int(
                df.apply(lambda col: col.str.contains("�", regex=False)).any(axis=1).sum()
            ),
        }

    inc, dev, comp = D["INCIDENT"], D["INCIDENT_DEVICE"], D["INCIDENT_COMPANY"]
    asg, codes, pref = (
        D["INCIDENT_PATIENT_DEVICE_CODE"],
        D["PATIENT_DEVICE_CODE_TABLE"],
        D["PREF_NAME_CODE_TABLE"],
    )

    # ---------------- INCIDENT ----------------
    I: dict = {}  # noqa: E741  (I = incident section of the report)
    I["incident_id_unique"] = bool(inc["INCIDENT_ID"].is_unique)
    I["incident_id_numeric"] = int(inc["INCIDENT_ID"].str.fullmatch(r"\d+").sum())
    for col in ["RECEIPT_DT", "INC_AWARE_DT", "INCIDENT_DT"]:
        s = inc[col].str.strip()
        parsed = pd.to_datetime(s.where(s != ""), format="%Y-%m-%d", errors="coerce")
        I[f"{col}_empty"] = int((s == "").sum())
        I[f"{col}_unparseable"] = int(((s != "") & parsed.isna()).sum())
        I[f"{col}_min"] = str(parsed.min().date()) if parsed.notna().any() else None
        I[f"{col}_max"] = str(parsed.max().date()) if parsed.notna().any() else None
        inc[col + "_p"] = parsed
    inc["year"] = inc["RECEIPT_DT_p"].dt.year
    I["aware_after_receipt"] = int((inc["INC_AWARE_DT_p"] > inc["RECEIPT_DT_p"]).sum())
    I["incident_after_receipt"] = int((inc["INCIDENT_DT_p"] > inc["RECEIPT_DT_p"]).sum())
    lag = (inc["RECEIPT_DT_p"] - inc["INC_AWARE_DT_p"]).dt.days
    I["receipt_minus_aware_days"] = {
        "median": float(lag.median()),
        "p90": float(lag.quantile(0.9)),
        "negative": int((lag < 0).sum()),
    }
    I["incident_type"] = inc["INCIDENT_TYPE_E"].value_counts().to_dict()
    I["hazard_severity"] = inc["HAZARD_SEVERITY_CODE_E"].replace("", "(empty)").value_counts().to_dict()
    I["mandatory_rpt"] = inc["MANDATORY_RPT"].replace("", "(empty)").value_counts().to_dict()
    I["source_of_recall_top"] = (
        inc["SOURCE_OF_RECALL_E"].replace("", "(empty)").value_counts().head(15).to_dict()
    )
    I["source_of_recall_distinct"] = int(inc["SOURCE_OF_RECALL_E"].nunique())
    per_year = inc.groupby("year").size()
    I["per_receipt_year"] = {int(k): int(v) for k, v in per_year.items()}
    sev_year = inc.pivot_table(
        index="year", columns="HAZARD_SEVERITY_CODE_E", values="INCIDENT_ID", aggfunc="count", fill_value=0
    )
    I["severity_by_year"] = {int(y): {k: int(v) for k, v in row.items()} for y, row in sev_year.iterrows()}
    type_year = inc.pivot_table(
        index="year", columns="INCIDENT_TYPE_E", values="INCIDENT_ID", aggfunc="count", fill_value=0
    )
    I["type_by_year"] = {int(y): {k: int(v) for k, v in row.items() if v} for y, row in type_year.iterrows()}
    I["severity_by_type"] = {
        t: g["HAZARD_SEVERITY_CODE_E"].value_counts().to_dict() for t, g in inc.groupby("INCIDENT_TYPE_E")
    }
    R["incident"] = I

    # ---------------- INCIDENT_DEVICE ----------------
    V: dict = {}
    inc_ids = set(inc["INCIDENT_ID"])
    V["orphan_rows_incident_missing"] = int((~dev["INCIDENT_ID"].isin(inc_ids)).sum())
    V["incidents_without_device"] = int(len(inc_ids - set(dev["INCIDENT_ID"])))
    V["device_id_unique"] = bool(dev["DEVICE_ID"].is_unique)
    V["device_id_distinct"] = int(dev["DEVICE_ID"].nunique())
    V["dup_incident_device_pairs"] = int(dev.duplicated(["INCIDENT_ID", "DEVICE_ID"]).sum())
    dpi = dev.groupby("INCIDENT_ID").size()
    V["devices_per_incident"] = {
        "mean": round(float(dpi.mean()), 3),
        "max": int(dpi.max()),
        "dist": {str(k): int(v) for k, v in dpi.clip(upper=10).value_counts().sort_index().items()},
    }
    dev_type = dev.merge(inc[["INCIDENT_ID", "INCIDENT_TYPE_E"]], on="INCIDENT_ID", how="left")
    V["devices_per_incident_by_type"] = (
        dev_type.groupby(["INCIDENT_TYPE_E", "INCIDENT_ID"]).size().groupby(level=0).mean().round(2).to_dict()
    )
    V["risk_class"] = dev["RISK_CLASSIFICATION"].replace("", "(empty)").value_counts().to_dict()
    V["usage_code_term_top"] = (
        dev["USAGE_CODE_TERM_E"].replace("", "(empty)").value_counts().head(25).to_dict()
    )
    pc = dev["PREF_NAME_CODE"].str.strip()
    V["pref_code_empty"] = int((pc == "").sum())
    V["pref_code_pattern_ok"] = int(pc.str.fullmatch(r"\d{2}[A-Z]{3}").sum())
    V["pref_code_pattern_bad_examples"] = (
        pc[~pc.str.fullmatch(r"\d{2}[A-Z]{3}") & (pc != "")].value_counts().head(10).to_dict()
    )
    V["pref_code_in_table"] = int(pc.isin(set(pref["PREF_NAME_CODE"])).sum())
    V["pref_code_distinct_used"] = int(pc[pc != ""].nunique())
    V["trade_name_empty"] = int((dev["TRADE_NAME"].str.strip() == "").sum())
    V["trade_name_distinct"] = int(dev["TRADE_NAME"].str.strip().str.upper().nunique())
    # same DEVICE_ID with different attributes?
    g = dev.groupby("DEVICE_ID").agg(n=("INCIDENT_ID", "size"), pcs=("PREF_NAME_CODE", "nunique"))
    V["device_ids_in_multiple_incidents"] = int((g["n"] > 1).sum())
    V["device_ids_with_multiple_pref_codes"] = int((g["pcs"] > 1).sum())
    R["device"] = V

    # ---------------- INCIDENT_COMPANY ----------------
    C: dict = {}
    C["orphan_rows_incident_missing"] = int((~comp["INCIDENT_ID"].isin(inc_ids)).sum())
    C["incidents_without_company"] = int(len(inc_ids - set(comp["INCIDENT_ID"])))
    C["company_id_distinct"] = int(comp["COMPANY_ID"].nunique())
    C["company_id_empty"] = int((comp["COMPANY_ID"].str.strip() == "").sum())
    names = comp.groupby("COMPANY_ID")["COMPANY_NAME"].nunique()
    C["company_ids_with_multiple_names"] = int((names > 1).sum())
    C["dup_incident_company_role"] = int(comp.duplicated(["INCIDENT_ID", "COMPANY_ID", "ROLE_E"]).sum())
    C["dup_incident_company"] = int(comp.duplicated(["INCIDENT_ID", "COMPANY_ID"]).sum())
    C["role"] = comp["ROLE_E"].value_counts().to_dict()
    C["submitter_flag"] = comp["SUBMITTER_FLAG_E"].replace(" ", "(blank)").value_counts().to_dict()
    sub = comp[comp["SUBMITTER_FLAG_E"].str.strip() == "Yes"].groupby("INCIDENT_ID").size()
    C["incidents_with_submitter"] = int(len(sub))
    C["incidents_with_multiple_submitters"] = int((sub > 1).sum())
    cpi = comp.groupby("INCIDENT_ID").size()
    C["companies_per_incident"] = {"mean": round(float(cpi.mean()), 3), "max": int(cpi.max())}
    manu = comp[comp["ROLE_E"].str.contains("MANUFACTURER")]
    C["top_manufacturers"] = (
        manu.groupby("COMPANY_NAME")["INCIDENT_ID"].nunique().sort_values(ascending=False).head(20).to_dict()
    )
    email_rx = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
    C["names_with_email"] = int(comp["COMPANY_NAME"].str.contains(email_rx, regex=True).sum())
    # personal-looking names among non-company roles (heuristic: no corporate/institution keyword)
    corp_kw = (
        r"INC|LTD|LLC|CORP|CO\b|COMPANY|GMBH|S\.?A\.?|AG\b|HOSPITAL|HOPITAL|HÔPITAL|CENTRE|CENTER|"
        r"HEALTH|SANTE|SANTÉ|CLINIC|UNIVERSITY|UNIVERSIT|LIMITED|MEDICAL|PHARM|SERVICES|SYSTEMS|"
        r"LAB|INSTITUT|AUTHORITY|REGION|NETWORK|GROUP|INTERNATIONAL|CANADA|ULC|LP\b|SURGICAL|CARE"
    )
    nc = comp[comp["ROLE_E"].isin(["(COMMUNITY)", "(OTHER)", "(OTHER HEALTH CARE FACILITY)"])]
    no_kw = nc[~nc["COMPANY_NAME"].str.upper().str.contains(corp_kw, regex=True)]
    C["non_company_roles_without_org_keyword"] = {
        "rows": int(len(no_kw)),
        "distinct_names": int(no_kw["COMPANY_NAME"].nunique()),
    }
    R["company"] = C

    # ---------------- CODE TABLE ----------------
    t = parse_code_table(codes)
    T: dict = {}
    T["rows"] = len(t)
    T["id_unique"] = bool(t["id"].is_unique)
    T["code_type"] = t["type"].replace("", "(empty)").value_counts().to_dict()
    T["with_imdrf_code"] = int(t["imdrf"].notna().sum())
    T["retired"] = int(t["retired"].sum())
    T["retired_with_imdrf_code"] = int((t["retired"] & t["imdrf"].notna()).sum())
    T["active_without_imdrf_code"] = t[(~t["retired"]) & t["imdrf"].isna()][["id", "term", "type"]].to_dict(
        "records"
    )
    T["letter_by_type"] = {
        f"{k[0]}|{k[1]}": int(v) for k, v in t[t["imdrf"].notna()].groupby(["type", "letter"]).size().items()
    }
    T["level_by_letter"] = {
        f"{k[0]}|L{int(k[1])}": int(v)
        for k, v in t[t["imdrf"].notna()].groupby(["letter", "level"]).size().items()
    }
    act = t[t["imdrf"].notna()]
    T["imdrf_code_duplicates"] = (
        act[act.duplicated("imdrf", keep=False)]
        .sort_values("imdrf")[["id", "imdrf", "term", "retired"]]
        .to_dict("records")
    )
    codeset = set(act["imdrf"])
    parent_missing = [c for c in codeset if len(c) > 3 and c[:-2] not in codeset]
    T["parent_missing_count"] = len(parent_missing)
    T["parent_missing_examples"] = sorted(parent_missing)[:15]
    res = resolve_retired(t)
    T["retired_resolution"] = res["stats"]
    R["code_table"] = T

    # ---------------- ASSIGNMENTS ----------------
    A: dict = {}
    A["orphan_rows_incident_missing"] = int((~asg["INCIDENT_ID"].isin(inc_ids)).sum())
    A["orphan_rows_code_missing"] = int((~asg["PATIENT_DEV_CD"].isin(set(t["id"]))).sum())
    A["dup_rows"] = int(asg.duplicated().sum())
    a2 = asg.merge(t, left_on="PATIENT_DEV_CD", right_on="id", how="left")
    A["by_type"] = a2["type"].replace("", "(empty)").fillna("(code missing)").value_counts().to_dict()
    A["rows_using_retired_codes"] = int(a2["retired"].fillna(False).sum())
    final = res["final"]
    a2["resolved_id"] = a2.apply(lambda r: final.get(r["id"], None) if r["retired"] else r["id"], axis=1)
    A["retired_rows_resolved"] = int((a2["retired"].fillna(False) & a2["resolved_id"].notna()).sum())
    A["retired_rows_unresolvable"] = int((a2["retired"].fillna(False) & a2["resolved_id"].isna()).sum())
    A["rows_with_imdrf_code"] = int(a2["imdrf"].notna().sum())
    A["incidents_with_any_code"] = int(asg["INCIDENT_ID"].nunique())
    A["incidents_without_codes"] = int(len(inc_ids - set(asg["INCIDENT_ID"])))
    per_inc_type = a2.groupby(["INCIDENT_ID", "type"]).size().unstack(fill_value=0)
    A["mean_codes_per_coded_incident_by_type"] = per_inc_type.mean().round(3).to_dict()
    A["incidents_with_type"] = (per_inc_type > 0).sum().to_dict()
    a2 = a2.merge(inc[["INCIDENT_ID", "year", "HAZARD_SEVERITY_CODE_E"]], on="INCIDENT_ID", how="left")
    a2["is_imdrf"] = a2["imdrf"].notna()
    A["imdrf_share_by_year"] = {
        int(y): round(float(v), 3) for y, v in a2.groupby("year")["is_imdrf"].mean().items()
    }
    A["retired_share_by_year"] = {
        int(y): round(float(v), 3) for y, v in a2.groupby("year")["retired"].mean().items()
    }
    top = (
        a2[a2["type"] == "Medical Device Problem"]
        .groupby(["imdrf", "term"])
        .size()
        .sort_values(ascending=False)
        .head(20)
    )
    A["top_device_problems"] = {f"{k[0]} {k[1]}": int(v) for k, v in top.items()}
    top_any = (
        a2[a2["type"] == "Medical Device Problem"]
        .groupby(["PATIENT_DEV_CD", "term"])
        .size()
        .sort_values(ascending=False)
        .head(10)
    )
    A["top_device_problem_rows_any"] = {f"{k[0]} {k[1]}": int(v) for k, v in top_any.items()}
    # level-1 roll-up for device problems (resolved, IMDRF only)
    id2imdrf = dict(zip(t["id"], t["imdrf"], strict=True))
    id2term = dict(zip(t["imdrf"], t["term"], strict=True))
    a2["resolved_imdrf"] = a2["resolved_id"].map(id2imdrf)
    dp = a2[(a2["type"] == "Medical Device Problem") & a2["resolved_imdrf"].notna()].copy()
    dp["l1"] = dp["resolved_imdrf"].str[:3]
    l1 = dp.groupby("l1")["INCIDENT_ID"].nunique().sort_values(ascending=False)
    A["device_problem_level1_incidents"] = {f"{k} {id2term.get(k, '?')}": int(v) for k, v in l1.items()}
    for typ, key in [
        ("Manufacturer Investigation Conclusion", "top_conclusions"),
        ("Manufacturer Investigation Findings", "top_findings"),
        ("Health Effect", "top_health_effects"),
    ]:
        tt = (
            a2[a2["type"] == typ]
            .groupby(["imdrf", "term"], dropna=False)
            .size()
            .sort_values(ascending=False)
            .head(12)
        )
        A[key] = {f"{k[0]} {k[1]}": int(v) for k, v in tt.items()}
    R["assignments"] = A

    # ---------------- PREF NAME CODES + FDA LINKAGE ----------------
    P: dict = {}
    P["rows"] = len(pref)
    P["code_unique"] = bool(pref["PREF_NAME_CODE"].is_unique)
    P["pattern_ok"] = int(pref["PREF_NAME_CODE"].str.fullmatch(r"\d{2}[A-Z]{3}").sum())
    P["specialty_prefix"] = pref["PREF_NAME_CODE"].str[:2].value_counts().sort_index().to_dict()
    P["suffix_shared_by_multiple_pref_codes"] = int((pref["PREF_NAME_CODE"].str[2:].value_counts() > 1).sum())
    fda = matching.load_fda_codes(a.fda_codes)
    P["fda_codes_loaded"] = len(fda)
    m = matching.classify_all(pref, fda)
    usage = dev["PREF_NAME_CODE"].value_counts()
    m["device_rows"] = m["pref_code"].map(usage).fillna(0).astype(int)
    m.to_csv(out / "pref_code_match.csv", index=False)
    for basis in ["codes", "device_rows"]:
        w = None if basis == "codes" else m["device_rows"]
        if w is None:
            vc = m["match_class"].value_counts()
            tot = len(m)
        else:
            vc = m.groupby("match_class")["device_rows"].sum()
            tot = int(m["device_rows"].sum())
        P[f"match_class_by_{basis}"] = {
            k: {"n": int(v), "pct": round(100 * v / tot, 2)} for k, v in vc.items()
        }
    # legacy baseline (probe rule: jaccard >=0.5 on raw tokens)
    vc = m.groupby("baseline_class")["device_rows"].sum()
    tot = int(m["device_rows"].sum())
    P["baseline_probe_rule_by_device_rows"] = {
        k: {"n": int(v), "pct": round(100 * v / tot, 2)} for k, v in vc.items()
    }
    P["transition_baseline_to_refined_device_rows"] = {
        f"{k[0]} -> {k[1]}": int(v)
        for k, v in m.groupby(["baseline_class", "match_class"])["device_rows"].sum().items()
        if v
    }
    P["rule_by_device_rows"] = {k: int(v) for k, v in m.groupby("rule")["device_rows"].sum().items()}
    P["rule_by_codes"] = m["rule"].value_counts().to_dict()
    P["linked_codes"] = int(m["linked"].sum())
    P["linked_device_rows"] = int(m.loc[m["linked"], "device_rows"].sum())
    P["linked_device_rows_pct"] = round(100 * P["linked_device_rows"] / tot, 2)
    P["suffix_letter_by_class"] = {
        f"{k[0]}|{k[1]}": int(v) for k, v in m.groupby([m["suffix"].str[0], "match_class"]).size().items()
    }
    P["specialty_agreement_among_suffix_hits"] = (
        m[m["fda_label"].notna()]["specialty_agree"].value_counts(dropna=False).to_dict()
    )
    R["pref_codes"] = P

    # ---------------- CHARTS ----------------
    # 1 incidents per year stacked by type group
    def tgroup(x):
        if x.startswith("Batch"):
            return "Batch (foreign, compiled)"
        if "recall" in x:
            return "Linked to a recall"
        if x.startswith("Summary"):
            return "Summary mandatory"
        if x.startswith("Voluntary"):
            return "Voluntary (incl. mixed)"
        if x.startswith("Mandatory"):
            return "Mandatory"
        return "Other / no licence"

    inc["tgroup"] = inc["INCIDENT_TYPE_E"].map(tgroup)
    ty = inc.pivot_table(index="year", columns="tgroup", values="INCIDENT_ID", aggfunc="count", fill_value=0)
    order = [
        "Mandatory",
        "Linked to a recall",
        "Voluntary (incl. mixed)",
        "Summary mandatory",
        "Batch (foreign, compiled)",
        "Other / no licence",
    ]
    ty = ty[[c for c in order if c in ty.columns]]
    fig, ax = plt.subplots(figsize=(10, 4.5))
    bottom = None
    for i, c in enumerate(ty.columns):
        ax.bar(ty.index, ty[c], bottom=bottom, color=PALETTE[i], label=c, width=0.8)
        bottom = ty[c] if bottom is None else bottom + ty[c]
    ax.set_title("Health Canada incident reports per receipt year, by report type")
    ax.set_xlabel("Receipt year")
    ax.set_ylabel("Incidents")
    ax.legend(frameon=False, fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    _savefig(fig, out, "incidents_per_year_by_type.png")

    # 2 severity by year (lines)
    fig, ax = plt.subplots(figsize=(10, 4.5))
    sev_order = [
        "POTENTIAL FOR DEATH/INJURY",
        "INJURY",
        "UNASSIGNED",
        "MINIMAL/NO ADVERSE HEALTH CONSEQUENCES",
        "DEATH",
    ]
    for i, s in enumerate(sev_order):
        if s in sev_year.columns:
            ax.plot(sev_year.index, sev_year[s], color=PALETTE[i], label=s.title(), lw=2)
    ax.set_title("Hazard severity assigned by Health Canada, per receipt year")
    ax.set_xlabel("Receipt year")
    ax.set_ylabel("Incidents")
    ax.legend(frameon=False, fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    _savefig(fig, out, "severity_per_year.png")

    # 3 IMDRF coding share by year
    fig, ax = plt.subplots(figsize=(10, 3.8))
    ys = sorted(A["imdrf_share_by_year"])
    ax.plot(ys, [100 * A["imdrf_share_by_year"][y] for y in ys], color=PALETTE[0], lw=2, label="IMDRF-coded")
    ax.plot(
        ys,
        [100 * A["retired_share_by_year"][y] for y in ys],
        color=PALETTE[3],
        lw=2,
        label="Retired legacy code",
    )
    ax.set_ylabel("% of code assignments")
    ax.set_xlabel("Receipt year")
    ax.set_title("Which coding system each year's problem/effect codes use")
    ax.legend(frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    _savefig(fig, out, "coding_system_by_year.png")

    # 4 device-problem level-1 categories
    l1s = pd.Series(A["device_problem_level1_incidents"]).sort_values().tail(15)
    fig, ax = plt.subplots(figsize=(9, 5.5))
    ax.barh([k[:55] for k in l1s.index], l1s.values, color=PALETTE[0])
    ax.set_title("Incidents per IMDRF device-problem category (level 1, retired codes resolved)")
    ax.set_xlabel("Incidents")
    ax.spines[["top", "right"]].set_visible(False)
    _savefig(fig, out, "device_problem_level1.png")

    # 5 product-code match classes (device rows), baseline vs refined
    cls_order = ["agree", "partial", "collision", "unverifiable", "no_fda_code", "hc_general_code"]
    b = [P["baseline_probe_rule_by_device_rows"].get(c, {"pct": 0})["pct"] for c in cls_order]
    r = [P["match_class_by_device_rows"].get(c, {"pct": 0})["pct"] for c in cls_order]
    fig, ax = plt.subplots(figsize=(10, 4))
    x = range(len(cls_order))
    ax.bar([i - 0.2 for i in x], b, width=0.4, color=PALETTE[7], label="Probe rule (raw-token Jaccard ≥ 0.5)")
    ax.bar([i + 0.2 for i in x], r, width=0.4, color=PALETTE[0], label="Refined matcher")
    for i in x:
        ax.text(i - 0.2, b[i] + 0.8, f"{b[i]:.1f}", ha="center", fontsize=8)
        ax.text(i + 0.2, r[i] + 0.8, f"{r[i]:.1f}", ha="center", fontsize=8)
    ax.set_xticks(
        list(x),
        [
            "names agree",
            "partial",
            "collision",
            "unverifiable\n(no FDA name)",
            "no FDA code",
            "HC general\ncode (ZZZ)",
        ],
    )
    ax.set_ylabel("% of device rows")
    ax.set_title("Can a Health Canada device row be linked to an FDA product code?")
    ax.legend(frameon=False, fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    _savefig(fig, out, "pref_code_match_classes.png")

    # 6 devices per incident
    dist = V["devices_per_incident"]["dist"]
    fig, ax = plt.subplots(figsize=(7, 3.5))
    ax.bar([k if k != "10" else "10+" for k in dist], list(dist.values()), color=PALETTE[2])
    ax.set_yscale("log")
    ax.set_xlabel("Devices listed on the incident")
    ax.set_ylabel("Incidents (log scale)")
    ax.set_title("Devices per incident")
    ax.spines[["top", "right"]].set_visible(False)
    _savefig(fig, out, "devices_per_incident.png")

    (out / "eda.json").write_text(json.dumps(R, indent=1, default=str, ensure_ascii=False))
    print(json.dumps({k: R[k] for k in R if k != "files"}, indent=1, default=str, ensure_ascii=False)[:20000])


if __name__ == "__main__":
    main()
