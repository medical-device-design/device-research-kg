"""Human review of device_cyber name-based links (ladder step 5).

  device_cyber.csv       EVERY product -> FDA product-code candidate (one row each). Reviewers fill
                         `verdict` = correct | wrong | unsure (+ reviewer initials, notes). The matcher's
                         method and confidence are NOT in this sheet (blind review).
  device_cyber_key.csv   the blind key: item_id -> method, confidence, evidence (do not open while reviewing)
  device_cyber_sample.csv      the 200-row review sample the team fills first (DECISIONS D18): stratified by
                         confidence band, spread over vendors, seeded; includes candidates below the 0.25
                         cut-off of the time (0.50 since D28), unmarked. Those stay in the graph with their
                         matchScore; only category_year.csv and the hub's counts leave them out. Rows with double_review=yes get a second,
                         independent verdict in verdict_2/reviewer_2; disagreements are settled in `adjudicated`.
  device_cyber_sample_key.csv  item_id -> band, method, confidence, inclusion probability, evidence

Commands
  merge   --candidates <run>/review_candidates.csv --key <run>/review_key.csv
          add new candidates to the sheets, keep existing verdicts, drop candidates the matcher no longer makes
  sample  [--n 200] [--double 40] [--seed 20261209] [--force]   draw the review sample from sheet + key
  score   [--sample]   precision of the reviewed candidates with Wilson 95% CI: overall, per method, per
          confidence band, per threshold; with --sample also the band-weighted population estimate and
          Cohen's kappa on doubly reviewed rows (writes device_cyber[_sample]_score.json)

A filled sheet feeds back into the graph: transform.py sets cyber:reviewStatus accepted/rejected/unsure
for reviewed item_ids (both sheets; see resolve_verdict), and category_year.csv drops rejected links.
Links nobody reviewed stay "unreviewed".
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHEET = HERE / "device_cyber.csv"
KEY = HERE / "device_cyber_key.csv"
SCORE = HERE / "device_cyber_score.json"
SAMPLE = HERE / "device_cyber_sample.csv"
SAMPLE_KEY = HERE / "device_cyber_sample_key.csv"
SAMPLE_SCORE = HERE / "device_cyber_sample_score.json"
FIELDS = ["item_id", "vendor", "product", "advisories", "candidate_product_code", "product_code_label",
          "matched_gudid_brands", "verdict", "reviewer", "notes"]  # fmt: skip
SAMPLE_FIELDS = ["item_id", "vendor", "product", "advisories", "candidate_product_code", "product_code_label",
                 "matched_gudid_brands", "double_review", "verdict", "reviewer", "verdict_2", "reviewer_2",
                 "adjudicated", "notes"]  # fmt: skip
SAMPLE_KEY_FIELDS = ["item_id", "band", "method", "confidence", "inclusion_prob", "evidence"]
VERDICTS = {"correct", "wrong", "unsure", ""}
BANDS = [(0.0, 0.25), (0.25, 0.5), (0.5, 0.75), (0.75, 1.01)]
SEED = 20261209


def band_of(c: float) -> str:
    for lo, hi in BANDS:
        if lo <= c < hi:
            return f"{lo:.2f}-{min(hi, 1):.2f}"
    raise ValueError(c)


def resolve_verdict(r: dict) -> str:
    """Final verdict of one sheet row: `adjudicated` if filled; else the single verdict; else the two
    verdicts when they agree; a disagreement nobody settled counts as "unsure". Mirrored in
    sources/device_cyber/transform.py (load_reviews); a test checks both give the same answers."""
    a = (r.get("verdict") or "").strip().lower()
    b = (r.get("verdict_2") or "").strip().lower()
    adj = (r.get("adjudicated") or "").strip().lower()
    if adj:
        return adj
    if a and b and a != b:
        return "unsure"
    return a or b


def wilson(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(max(0.0, c - h), 4), round(min(1.0, c + h), 4))


def read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def write(path: Path, rows: list[dict], fields: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def merge(candidates: Path, key: Path) -> dict:
    old = {r["item_id"]: r for r in read(SHEET)}
    new = read(candidates)
    kept = 0
    rows = []
    for r in new:
        prev = old.get(r["item_id"])
        if prev:
            for f in ("verdict", "reviewer", "notes"):
                r[f] = prev.get(f, "")
            kept += bool(prev.get("verdict"))
        rows.append(r)
    rows.sort(key=lambda r: (r["vendor"].lower(), r["product"].lower(), r["candidate_product_code"]))
    write(SHEET, rows, FIELDS)
    write(KEY, sorted(read(key), key=lambda r: r["item_id"]), ["item_id", "method", "confidence", "evidence"])
    dropped = [i for i in old if i not in {r["item_id"] for r in rows}]
    return {"rows": len(rows), "verdicts_kept": kept, "dropped": len(dropped)}


def summarize(pairs: list[tuple[str, float, str]]) -> dict:
    """pairs: (method, confidence, verdict) for decided rows (correct/wrong)."""

    def block(xs):
        k = sum(1 for _, _, v in xs if v == "correct")
        lo, hi = wilson(k, len(xs))
        return {"n": len(xs), "correct": k, "precision": round(k / len(xs), 4) if xs else None,
                "wilson95": [lo, hi]}  # fmt: skip

    by_method = defaultdict(list)
    by_band = defaultdict(list)
    for m, c, v in pairs:
        by_method[m].append((m, c, v))
        for lo, hi in BANDS:
            if lo <= c < hi:
                by_band[f"{lo:.2f}-{min(hi, 1):.2f}"].append((m, c, v))
    thresholds = {}
    for t in (0.25, 0.5, 0.75):
        xs = [p for p in pairs if p[1] >= t]
        thresholds[f">={t}"] = {**block(xs), "recall_of_correct": round(
            sum(1 for p in xs if p[2] == "correct") / max(1, sum(1 for p in pairs if p[2] == "correct")), 4)}  # fmt: skip
    return {
        "overall": block(pairs),
        "by_method": {m: block(x) for m, x in sorted(by_method.items())},
        "by_confidence_band": {b: block(x) for b, x in sorted(by_band.items())},
        "if_threshold": thresholds,
    }


def cohen_kappa(pairs: list[tuple[str, str]]) -> dict:
    """Cohen's kappa for two raters over the categories they used (correct / wrong / unsure)."""
    n = len(pairs)
    if n == 0:
        return {"n": 0, "observed_agreement": None, "kappa": None}
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    kappa = None if pe == 1 else round((po - pe) / (1 - pe), 4)
    return {"n": n, "observed_agreement": round(po, 4), "kappa": kappa}


def weighted_estimate(
    decided: list[tuple[str, float, str]], weights: dict[str, float], min_conf: float
) -> dict:
    """Band-stratified precision for the whole candidate population with confidence >= min_conf:
    sum over bands of (band share of population) x (band precision in the sample), normal-approximation
    95% CI from the stratified variance. Bands with no decided rows are reported, not imputed."""
    by_band = defaultdict(list)
    for _, c, v in decided:
        if c >= min_conf:
            by_band[band_of(c)].append(v == "correct")
    pop = {b: w for b, w in weights.items() if float(b.split("-")[0]) >= min_conf}
    total = sum(pop.values())
    missing = sorted(b for b in pop if not by_band.get(b))
    if not total or missing:
        return {"estimate": None, "ci95": None, "bands_without_verdicts": missing}
    est = var = 0.0
    for b, nb in pop.items():
        xs = by_band[b]
        p = sum(xs) / len(xs)
        w = nb / total
        est += w * p
        var += w * w * p * (1 - p) / len(xs)
    h = 1.959963984540054 * math.sqrt(var)
    return {"estimate": round(est, 4), "ci95": [round(max(0, est - h), 4), round(min(1, est + h), 4)],
            "bands_without_verdicts": []}  # fmt: skip


def score(sample: bool = False) -> dict:
    sheet = read(SAMPLE if sample else SHEET)
    key = {r["item_id"]: r for r in read(KEY)}
    bad = [
        r["item_id"]
        for r in sheet
        if any(
            (r.get(f) or "").strip().lower() not in VERDICTS for f in ("verdict", "verdict_2", "adjudicated")
        )
    ]
    final = {r["item_id"]: resolve_verdict(r) for r in sheet}
    decided = [
        (key[i]["method"], float(key[i]["confidence"]), v)
        for i, v in final.items()
        if v in ("correct", "wrong") and i in key
    ]
    out = {
        "sheet": (SAMPLE if sample else SHEET).name,
        "candidates": len(sheet),
        "reviewed": sum(1 for v in final.values() if v),
        "unsure": sum(1 for v in final.values() if v == "unsure"),
        "invalid_verdicts": bad,
        **summarize(decided),
    }
    if sample:
        pop = Counter(band_of(float(r["confidence"])) for r in key.values())
        double = [
            ((r.get("verdict") or "").strip().lower(), (r.get("verdict_2") or "").strip().lower())
            for r in sheet
            if (r.get("verdict") or "").strip() and (r.get("verdict_2") or "").strip()
        ]
        out["population_by_band"] = dict(sorted(pop.items()))
        out["population_estimate"] = {
            "all_candidates": weighted_estimate(decided, pop, 0.0),
            "confidence>=0.25 (category_year cut-off until D28)": weighted_estimate(decided, pop, 0.25),
            "confidence>=0.50 (used by category_year, D28)": weighted_estimate(decided, pop, 0.5),
        }
        out["agreement"] = {
            **cohen_kappa(double),
            "kappa_correct_vs_wrong_only": cohen_kappa(
                [p for p in double if p[0] != "unsure" and p[1] != "unsure"]
            )["kappa"],
            "disagreements_not_adjudicated": sum(
                1
                for r in sheet
                if (r.get("verdict") or "").strip()
                and (r.get("verdict_2") or "").strip()
                and r["verdict"].strip().lower() != r["verdict_2"].strip().lower()
                and not (r.get("adjudicated") or "").strip()
            ),  # fmt: skip
        }
    (SAMPLE_SCORE if sample else SCORE).write_text(json.dumps(out, indent=1))
    return out


def sample(n: int = 200, n_double: int = 40, seed: int = SEED, force: bool = False) -> dict:
    """Stratified, seeded review sample from the full sheet + key.

    Strata = confidence bands. Quotas proportional to sqrt(band size) (between proportional and equal
    allocation: small high-confidence bands still get enough rows for a usable CI), capped at the band
    size, remainder handed to the bands that still have rows. Inside a band, rows are drawn round-robin
    over vendors in a seeded random order, so no vendor fills a band. n_double rows, spread over bands,
    are flagged for a second independent review."""
    if (
        SAMPLE.exists()
        and not force
        and any(
            (r.get(f) or "").strip() for r in read(SAMPLE) for f in ("verdict", "verdict_2", "adjudicated")
        )
    ):
        raise SystemExit(f"{SAMPLE.name} already has verdicts; use --force to redraw")
    sheet = {r["item_id"]: r for r in read(SHEET)}
    key = {r["item_id"]: r for r in read(KEY) if r["item_id"] in sheet}
    rng = random.Random(seed)
    bands = defaultdict(list)
    for i in sorted(key):
        bands[band_of(float(key[i]["confidence"]))].append(i)
    n = min(n, len(key))
    quota = {b: 0 for b in bands}
    left = n
    while left > 0:
        open_ = {b: len(ids) - quota[b] for b, ids in bands.items() if len(ids) > quota[b]}
        w = {b: math.sqrt(len(bands[b])) for b in open_}
        tw = sum(w.values())
        exact = {b: left * w[b] / tw for b in open_}
        add = {b: min(open_[b], int(exact[b])) for b in open_}
        rest = left - sum(add.values())
        for b in sorted(open_, key=lambda b: (-(exact[b] - int(exact[b])), b)):
            if rest == 0:
                break
            if add[b] < open_[b]:
                add[b] += 1
                rest -= 1
        if not any(add.values()):
            break
        for b in add:
            quota[b] += add[b]
        left = n - sum(quota.values())
    chosen: list[str] = []
    for b in sorted(bands):
        by_vendor = defaultdict(list)
        for i in bands[b]:
            by_vendor[sheet[i]["vendor"]].append(i)
        vendors = sorted(by_vendor)
        rng.shuffle(vendors)
        for v in vendors:
            rng.shuffle(by_vendor[v])
        picked = []
        while len(picked) < quota[b]:
            for v in vendors:
                if by_vendor[v] and len(picked) < quota[b]:
                    picked.append(by_vendor[v].pop())
        chosen += picked
    order = list(chosen)
    rng.shuffle(order)
    # second reviewer: every k-th row of a band-sorted, shuffled list -> spread over bands
    by_band_order = sorted(order, key=lambda i: band_of(float(key[i]["confidence"])))
    step = max(1, len(by_band_order) // max(1, n_double))
    double = set(by_band_order[::step][:n_double])
    rows = []
    for i in chosen:
        r = {f: sheet[i].get(f, "") for f in SAMPLE_FIELDS}
        r.update({"double_review": "yes" if i in double else "", "verdict": "", "reviewer": "",
                  "verdict_2": "", "reviewer_2": "", "adjudicated": "", "notes": ""})  # fmt: skip
        rows.append(r)
    rows.sort(key=lambda r: (r["vendor"].lower(), r["product"].lower(), r["candidate_product_code"]))
    write(SAMPLE, rows, SAMPLE_FIELDS)
    krows = []
    for i in sorted(chosen):
        b = band_of(float(key[i]["confidence"]))
        krows.append({**key[i], "band": b, "inclusion_prob": f"{quota[b] / len(bands[b]):.4f}"})
    write(SAMPLE_KEY, krows, SAMPLE_KEY_FIELDS)
    return {
        "rows": len(rows),
        "seed": seed,
        "double_review": len(double),
        "per_band": {b: {"population": len(bands[b]), "sample": quota[b]} for b in sorted(bands)},
        "vendors": len({sheet[i]["vendor"] for i in chosen}),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("merge")
    m.add_argument("--candidates", type=Path, required=True)
    m.add_argument("--key", type=Path, required=True)
    sp = sub.add_parser("sample")
    sp.add_argument("--n", type=int, default=200)
    sp.add_argument("--double", type=int, default=40)
    sp.add_argument("--seed", type=int, default=SEED)
    sp.add_argument("--force", action="store_true")
    sc = sub.add_parser("score")
    sc.add_argument("--sample", action="store_true", help="score device_cyber_sample.csv")
    a = ap.parse_args()
    if a.cmd == "merge":
        res = merge(a.candidates, a.key)
    elif a.cmd == "sample":
        res = sample(a.n, a.double, a.seed, a.force)
    else:
        res = score(a.sample)
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
