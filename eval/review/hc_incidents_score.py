"""Score the filled hc_incidents review sheet(s) against the blind key (ladder step 5).

  python eval/review/hc_incidents_score.py --sheet a.csv [--sheet b.csv ...] [--key ...] [--out score.json]

Each reviewer fills their own copy of eval/review/hc_incidents.csv (``reviewer`` column filled in).
Several copies, or repeated item rows inside one file, mean an item was double-reviewed. The method is
described in eval/review/hc_incidents_README.md; in short:

Verdict per item
  consensus of the non-blank verdicts; when reviewers disagree the item counts as "disagree" (excluded and
  listed) unless an ``adjudicated`` column gives the final verdict.

Per pair (each sampled item counts once), Wilson 95% intervals
  link_precision        accepted links judged "yes" / accepted judged yes or no
  false_rejection_rate  rejected candidates judged "yes" / rejected judged yes or no
  rejection_accuracy    1 - false_rejection_rate (same interval, mirrored)
  incident_agreement    incidents judged "yes" / incidents judged yes or no ("not found" reported apart)

Incident-row weighted (each pair weighted by its device_rows from the key)
  link_precision_row_weighted        ratio estimator sum(w*y)/sum(w) over reviewed accepted pairs, with
                                     (a) a linearised (Taylor) 95% CI with finite-population correction and
                                     (b) a seeded percentile bootstrap 95% CI (pairs resampled).
  false_rejection_rate_row_weighted  the same for rejected candidates (device rows wrongly left unlinked).
  When every reviewed pair has the same verdict both intervals collapse to a point; the per-pair Wilson
  interval is then the honest uncertainty statement and the output says so.

Reviewer agreement
  Cohen's kappa (categories yes / no / unsure / not found) per reviewer pair, per check type and pooled
  over all double-reviewed items, plus raw percent agreement.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from common.validate import precision_summary  # noqa: E402

HERE = Path(__file__).resolve().parent
SEED = 20261208
N_BOOT = 10_000
Z95 = 1.959963984540054
CATEGORIES = ["yes", "no", "unsure", "not found"]


def _norm(v) -> str:
    v = "" if v is None or (isinstance(v, float) and math.isnan(v)) else str(v).strip().lower()
    return {"y": "yes", "n": "no", "nf": "not found", "not_found": "not found", "?": "unsure"}.get(v, v)


# ---------------------------------------------------------------- verdicts
def _long(sheets: list[pd.DataFrame]) -> pd.DataFrame:
    """One row per (item, reviewer) with a normalised verdict; blank verdicts dropped."""
    parts = []
    for k, s in enumerate(sheets):
        s = s.copy()
        if "reviewer" not in s.columns:
            s["reviewer"] = ""
        if "notes" not in s.columns:
            s["notes"] = ""
        s["reviewer"] = s["reviewer"].fillna("").astype(str).str.strip()
        s.loc[s["reviewer"] == "", "reviewer"] = f"sheet{k + 1}"
        s["v"] = s["verdict"].map(_norm)
        parts.append(s)
    df = pd.concat(parts, ignore_index=True)
    return df[df["v"] != ""].drop_duplicates(["item_id", "reviewer"], keep="last")


def final_verdicts(sheets: list[pd.DataFrame]) -> pd.DataFrame:
    """item_id -> final verdict ('' blank, 'disagree' unresolved), n_reviewers, notes."""
    allrows = pd.concat(sheets, ignore_index=True)
    long = _long(sheets)
    adj: dict[str, str] = {}
    if "adjudicated" in allrows.columns:
        a = allrows[allrows["adjudicated"].map(_norm) != ""]
        adj = dict(zip(a["item_id"], a["adjudicated"].map(_norm), strict=True))
    out = []
    for iid in allrows["item_id"].drop_duplicates():
        vs = long[long["item_id"] == iid]
        notes = "; ".join(n for n in vs["notes"].fillna("").astype(str) if n)
        if iid in adj:
            v = adj[iid]
        elif vs.empty:
            v = ""
        elif vs["v"].nunique() == 1:
            v = vs["v"].iloc[0]
        else:
            v = "disagree"
        out.append({"item_id": iid, "v": v, "n_reviewers": len(vs), "notes": notes})
    return pd.DataFrame(out)


# ---------------------------------------------------------------- estimators
def ratio_estimate(w: np.ndarray, y: np.ndarray, population: int | None, seed: int = SEED) -> dict:
    """Row-weighted share sum(w*y)/sum(w) from a simple random sample of pairs.

    Linearised CI: var(R) ~ (1 - n/N) * s_d^2 / (n * mean(w)^2), d_i = w_i * (y_i - R).
    Bootstrap CI: percentile, N_BOOT resamples of pairs with a fixed seed."""
    n = len(w)
    if n == 0 or w.sum() == 0:
        return {"n_pairs": n, "estimate": None}
    r = float((w * y).sum() / w.sum())
    fpc = 1.0 - n / population if population and population >= n else 1.0
    se = math.sqrt(fpc * (w * (y - r)).var(ddof=1) / (n * w.mean() ** 2)) if n > 1 else None
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(N_BOOT, n))
    ws, ys = w[idx], y[idx]
    boot = (ws * ys).sum(axis=1) / ws.sum(axis=1)
    lo_b, hi_b = np.percentile(boot, [2.5, 97.5])
    res = {
        "n_pairs": n,
        "device_rows_reviewed": int(w.sum()),
        "estimate": round(r, 4),
        "linearised_se": None if se is None else round(se, 4),
        "linearised95_low": None if se is None else round(max(0.0, r - Z95 * se), 4),
        "linearised95_high": None if se is None else round(min(1.0, r + Z95 * se), 4),
        "bootstrap95_low": round(float(lo_b), 4),
        "bootstrap95_high": round(float(hi_b), 4),
        "bootstrap_resamples": N_BOOT,
        "bootstrap_seed": seed,
        "population_pairs": population,
        "finite_population_correction": round(fpc, 4),
        "max_weight_share": round(float(w.max() / w.sum()), 4),
    }
    if bool(np.all(y == y[0])):
        res["note"] = (
            "all reviewed pairs share one verdict, so both intervals collapse to a point; "
            "use the per-pair Wilson interval as the uncertainty statement"
        )
    return res


def cohen_kappa(a: list[str], b: list[str], categories: list[str] = CATEGORIES) -> dict:
    """Cohen's kappa for two raters over the same items."""
    n = len(a)
    if n == 0:
        return {"n": 0, "kappa": None, "agreement": None}
    cats = sorted(set(categories) | set(a) | set(b))
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    pe = sum((a.count(c) / n) * (b.count(c) / n) for c in cats)
    kappa = 1.0 if pe == 1 else (po - pe) / (1 - pe)
    return {"n": n, "kappa": round(kappa, 4), "agreement": round(po, 4), "chance_agreement": round(pe, 4)}


def agreement(sheets: list[pd.DataFrame], key: pd.DataFrame) -> dict:
    long = _long(sheets).merge(key[["item_id", "system_status"]], on="item_id", how="left")
    multi = long.groupby("item_id")["reviewer"].nunique()
    multi = set(multi[multi >= 2].index)
    long = long[long["item_id"].isin(multi)]
    out: dict = {"double_reviewed_items": len(multi), "pairs": {}}
    pooled_a: list[str] = []
    pooled_b: list[str] = []
    by_type: dict[str, tuple[list[str], list[str]]] = {}
    for r1, r2 in itertools.combinations(sorted(long["reviewer"].unique()), 2):
        x = long[long["reviewer"] == r1].set_index("item_id")
        y = long[long["reviewer"] == r2].set_index("item_id")
        common = sorted(set(x.index) & set(y.index))
        if not common:
            continue
        a, b = list(x.loc[common, "v"]), list(y.loc[common, "v"])
        out["pairs"][f"{r1}|{r2}"] = cohen_kappa(a, b)
        pooled_a += a
        pooled_b += b
        for iid, va, vb in zip(common, a, b, strict=True):
            t = "link" if x.at[iid, "system_status"] in ("accepted", "rejected") else "incident"
            ta, tb = by_type.setdefault(t, ([], []))
            ta.append(va)
            tb.append(vb)
    out["pooled"] = cohen_kappa(pooled_a, pooled_b)
    out["by_check_type"] = {t: cohen_kappa(a, b) for t, (a, b) in sorted(by_type.items())}
    return out


# ---------------------------------------------------------------- score
def score(sheet: pd.DataFrame | list[pd.DataFrame], key: pd.DataFrame) -> dict:
    sheets = sheet if isinstance(sheet, list) else [sheet]
    df = final_verdicts(sheets).merge(key, on="item_id", how="left")
    for col in ("device_rows", "stratum_pairs"):
        if col not in df.columns:
            df[col] = ""
    df["w"] = pd.to_numeric(df["device_rows"], errors="coerce")
    first = sheets[0].drop_duplicates("item_id").set_index("item_id")
    out: dict = {"items": int(len(df)), "reviewers": sorted(_long(sheets)["reviewer"].unique().tolist())}

    def block(name: str, rows: pd.DataFrame, good: str) -> None:
        judged = rows[rows["v"].isin(["yes", "no"])]
        out[name] = {
            **precision_summary(int((judged["v"] == good).sum()), len(judged)),
            "unsure": int((rows["v"] == "unsure").sum()),
            "blank": int((rows["v"] == "").sum()),
            "not_found": int((rows["v"] == "not found").sum()),
            "disagree": int((rows["v"] == "disagree").sum()),
        }

    def weighted(name: str, rows: pd.DataFrame, hit: str) -> None:
        judged = rows[rows["v"].isin(["yes", "no"]) & rows["w"].notna()]
        pop = pd.to_numeric(rows["stratum_pairs"], errors="coerce").dropna()
        out[name] = ratio_estimate(
            judged["w"].to_numpy(float),
            (judged["v"] == hit).to_numpy(float),
            int(pop.iloc[0]) if len(pop) else None,
        )

    acc = df[df["system_status"] == "accepted"]
    rej = df[df["system_status"] == "rejected"]
    block("link_precision", acc, "yes")
    block("false_rejection_rate", rej, "yes")
    fr = out["false_rejection_rate"]
    out["rejection_accuracy"] = {
        "n": fr["n"],
        "correct": fr["n"] - fr["correct"],
        "precision": None if fr["precision"] is None else round(1 - fr["precision"], 4),
        "wilson95_low": round(1 - fr["wilson95_high"], 4),
        "wilson95_high": round(1 - fr["wilson95_low"], 4),
    }
    block("incident_agreement", df[df["system_status"] == "incident"], "yes")
    if df.loc[df["system_status"].isin(["accepted", "rejected"]), "w"].notna().any():
        weighted("link_precision_row_weighted", acc, "yes")
        weighted("false_rejection_rate_row_weighted", rej, "yes")
    else:
        out["link_precision_row_weighted"] = {"note": "key has no device_rows column; regenerate the key"}
    out["reviewer_agreement"] = agreement(sheets, key)

    def ctx(iid: str, col: str) -> str:
        return str(first.at[iid, col]) if iid in first.index and col in first.columns else ""

    bad = df[
        ((df["system_status"] == "accepted") & (df["v"] == "no"))
        | ((df["system_status"] == "rejected") & (df["v"] == "yes"))
        | ((df["system_status"] == "incident") & (df["v"] == "no"))
    ]
    out["errors"] = [
        {
            "item_id": r.item_id,
            "system_status": r.system_status,
            "hc_code": ctx(r.item_id, "hc_code"),
            "fda_code": ctx(r.item_id, "fda_code"),
            "incident_id": ctx(r.item_id, "incident_id"),
            "device_rows": None if pd.isna(r.w) else int(r.w),
            "notes": r.notes,
        }
        for r in bad.itertuples(index=False)
    ]
    out["to_adjudicate"] = df.loc[df["v"] == "disagree", "item_id"].tolist()
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sheet", type=Path, action="append", help="filled sheet; repeat once per reviewer")
    ap.add_argument("--key", type=Path, default=HERE / "hc_incidents_key.csv")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    paths = a.sheet or [HERE / "hc_incidents.csv"]
    sheets = [pd.read_csv(p, dtype=str, keep_default_na=False) for p in paths]
    res = score(sheets, pd.read_csv(a.key, dtype=str, keep_default_na=False))
    text = json.dumps(res, indent=2)
    if a.out:
        a.out.write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
