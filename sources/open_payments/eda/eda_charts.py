"""Charts + derived numbers for EDA.md from the outputs of eda_scan.py, resolve_frink.py, nct_overlap.py.

Usage: python eda_charts.py --eda <eda-out-dir> --png <dir for PNGs>
Writes eda_derived.json next to the inputs and PNGs to --png.
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

BLUE, TEXT, MUTED, GRID = "#257de0", "#191919", "#666666", "#e6e6e6"


def style(ax, title, xlabel=None):
    ax.set_title(title, loc="left", fontsize=11, color=TEXT)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=9)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    if xlabel:
        ax.set_xlabel(xlabel, color=MUTED, fontsize=9)


def hbar(path, labels, values, title, xlabel, fmt="{:,.0f}"):
    fig, ax = plt.subplots(figsize=(7.5, 0.42 * len(labels) + 1.1), dpi=130)
    y = np.arange(len(labels))[::-1]
    ax.barh(y, values, color=BLUE, height=0.6)
    ax.set_yticks(y, labels)
    for yi, v in zip(y, values, strict=False):
        ax.text(v, yi, " " + fmt.format(v), va="center", fontsize=8.5, color=TEXT)
    ax.set_xlim(0, max(values) * 1.22)
    style(ax, title, xlabel)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eda", required=True)
    ap.add_argument("--png", required=True)
    a = ap.parse_args()
    os.makedirs(a.png, exist_ok=True)
    S = json.load(open(os.path.join(a.eda, "eda_stats.json")))
    D: dict = {}

    # 1. per-year device payments and dollars (two panels, one scale each)
    yrs = sorted(S["per_year"])
    rows = [S["per_year"][y]["device_rows"] for y in yrs]
    usd = [float(S["per_year"][y]["amount_device_rows"]) / 1e6 for y in yrs]
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.2), dpi=130)
    for ax, vals, title, fmt in (
        (axes[0], rows, "Device research payments per program year", "{:,.0f}"),
        (axes[1], usd, "Dollars in those payments (US$ millions)", "{:,.0f}"),
    ):
        ax.bar(yrs, vals, color=BLUE, width=0.6)
        for x, v in zip(yrs, vals, strict=False):
            ax.text(x, v, fmt.format(v), ha="center", va="bottom", fontsize=8.5, color=TEXT)
        style(ax, title)
        ax.grid(axis="x", visible=False)
        ax.grid(axis="y", color=GRID, linewidth=0.8)
    fig.tight_layout()
    fig.savefig(os.path.join(a.png, "01_device_payments_per_year.png"))
    plt.close(fig)

    # 2. PDI classes over device mentions
    order = [
        ("gtin14", "GTIN-14, check digit OK"),
        ("gtin_zero_stripped_len12", "GTIN-12 (leading zeros lost)"),
        ("gtin_zero_stripped_len13", "GTIN-13 (leading zero lost)"),
        ("other_non_numeric", "Alphanumeric (HIBCC etc.)"),
        ("excel_mangled", "Excel scientific notation"),
        ("bad_check_digit", "Bad check digit"),
        ("numeric_too_short", "Too short"),
        ("empty", "No PDI reported"),
    ]
    pc = S["pdi_classes"]
    hbar(
        os.path.join(a.png, "02_pdi_classes.png"),
        [lbl for _, lbl in order],
        [pc.get(k, 0) for k, _ in order],
        "What the reported device identifier (PDI) looks like",
        "device mentions, PY2021-2025",
    )

    # 3. amount distribution (device rows)
    amt = pd.read_parquet(os.path.join(a.eda, "device_amounts.parquet"))["amount"]
    fig, ax = plt.subplots(figsize=(7.5, 3.2), dpi=130)
    ax.hist(np.log10(amt.clip(lower=0.01)), bins=60, color=BLUE)
    ax.set_xticks(range(-2, 8), ["$0.01", "$0.1", "$1", "$10", "$100", "$1k", "$10k", "$100k", "$1M", "$10M"])
    style(ax, "Payment amounts (device rows), log scale", "amount per payment")
    ax.grid(axis="x", visible=False)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    fig.tight_layout()
    fig.savefig(os.path.join(a.png, "03_amounts.png"))
    plt.close(fig)

    # 4. PDI -> GUDID resolution funnel (mentions)
    res = collections.defaultdict(list)
    for r in csv.DictReader(open(os.path.join(a.eda, "pdi_resolution.csv"))):
        if r["udi_identifier_iri"]:
            res[r["lookup_id"]].append(r)
    pdis = list(csv.DictReader(open(os.path.join(a.eda, "distinct_pdis.csv"))))

    def lid(r):
        if r["di14"]:
            return r["di14"]
        if r["class"] == "other_non_numeric":
            return r["raw_pdi"].strip().upper()
        return None

    usable = [r for r in pdis if lid(r)]
    resolved = [r for r in usable if lid(r) in res]
    total_m = sum(S["per_year"][y]["device_mentions"] for y in yrs)
    with_pdi = sum(int(r["mentions"]) for r in pdis)
    usable_m = sum(int(r["mentions"]) for r in usable)
    resolved_m = sum(int(r["mentions"]) for r in resolved)
    codes = collections.Counter()
    code_usd = collections.Counter()
    for r in resolved:
        cs = {x["product_code_iri"].rsplit("/", 1)[1].upper() for x in res[lid(r)] if x["product_code_iri"]}
        for c in cs:
            codes[c] += int(r["mentions"])
            code_usd[c] += float(r["amount"])
    D["resolution"] = {
        "device_mentions": total_m,
        "mentions_with_pdi": with_pdi,
        "mentions_usable_pdi": usable_m,
        "mentions_resolved": resolved_m,
        "distinct_pdis": len(pdis),
        "distinct_usable": len(usable),
        "distinct_resolved": len(resolved),
        "unresolved_usable_examples": [
            (r["raw_pdi"], r["top_name"], r["mentions"]) for r in usable if lid(r) not in res
        ][:15],
        "distinct_product_codes": len(codes),
        "top_codes_by_mentions": codes.most_common(15),
        "top_codes_by_usd_mention_weighted": [(c, round(v, 2)) for c, v in code_usd.most_common(15)],
        "dis_with_multiple_codes": sum(
            1
            for r in resolved
            if len({x["product_code_iri"] for x in res[lid(r)] if x["product_code_iri"]}) > 1
        ),
        "agencies": collections.Counter(res[lid(r)][0]["issuing_agency"] for r in resolved),
    }
    hbar(
        os.path.join(a.png, "04_resolution_funnel.png"),
        ["All device mentions", "PDI reported", "PDI usable (format OK)", "Found in GUDID (FRINK)"],
        [total_m, with_pdi, usable_m, resolved_m],
        "From device mention to an exact GUDID identifier",
        "device mentions, PY2021-2025",
    )

    # 5. NCT linkage for device studies
    nct = [
        r for r in csv.DictReader(open(os.path.join(a.eda, "nct_overlap.csv"))) if int(r["device_rows"]) > 0
    ]
    D["nct_device"] = {
        "distinct": len(nct),
        "in_clinical_trials_kg": sum(int(r["in_clinical_trials_kg"]) for r in nct),
        "with_registered_pubmed_refs": sum(1 for r in nct if int(r["ct_registered_pubmed_refs"]) > 0),
        "registered_refs_total": sum(int(r["ct_registered_pubmed_refs"]) for r in nct),
        "in_invitro_pubmed_set": sum(1 for r in nct if int(r["invitro_pubmed_papers"]) > 0),
        "not_in_ct_examples": [r["nct"] for r in nct if r["in_clinical_trials_kg"] == "0"][:15],
    }
    allnct = list(csv.DictReader(open(os.path.join(a.eda, "nct_overlap.csv"))))
    D["nct_all"] = {
        "distinct": len(allnct),
        "in_ct": sum(int(r["in_clinical_trials_kg"]) for r in allnct),
        "with_refs": sum(1 for r in allnct if int(r["ct_registered_pubmed_refs"]) > 0),
        "invitro": sum(1 for r in allnct if int(r["invitro_pubmed_papers"]) > 0),
    }
    n = D["nct_device"]
    hbar(
        os.path.join(a.png, "05_nct_linkage.png"),
        [
            "Device-study NCTs",
            "Found in clinical-trials-kg",
            "...with registered PubMed refs",
            "...in legacy in-vitro paper set",
        ],
        [
            n["distinct"],
            n["in_clinical_trials_kg"],
            n["with_registered_pubmed_refs"],
            n["in_invitro_pubmed_set"],
        ],
        "NCT numbers on device payments: how far they connect",
        "distinct NCT numbers",
    )
    json.dump(D, open(os.path.join(a.eda, "eda_derived.json"), "w"), indent=1, default=str)
    print(json.dumps(D, indent=1, default=str))


if __name__ == "__main__":
    main()
