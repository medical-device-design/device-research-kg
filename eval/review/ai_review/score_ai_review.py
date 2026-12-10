"""Score the blind AI review of the 520 review-sample items (replaces the team's manual review).

Inputs (this folder):
  blind/<tab>.csv            what each reviewer saw: the reviewer-visible columns only, no keys
  verdicts/<tab>.csv         reviewer 1 verdicts (cybersecurity split into _a / _b)
  verdicts/second_pass_verdicts.csv   reviewer 2 (different model) on a seeded 20% subset (second_pass.csv)
  ../<source>_key.csv        the answer keys (never shown to either reviewer)

Writes ai_review_score.json and prints it. Run: python eval/review/ai_review/score_ai_review.py
Cybersecurity is scored with the source's own scorer (device_cyber_review.score) on
device_cyber_sample_ai.csv, which holds the same verdicts in that scorer's sheet format.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REVIEW = HERE.parent
ROOT = REVIEW.parents[1]
sys.path.insert(0, str(ROOT))

from common.validate import precision_summary  # noqa: E402

TABS = {
    "Canada links": "canada_links",
    "Canada incidents": "canada_incidents",
    "Open Payments": "open_payments",
    "Cybersecurity": "cybersecurity",
    "Abbott numbers": "abbott_numbers",
    "Abbott device links": "abbott_device_links",
    "Canada device fault": "canada_device_fault",
}
OP_COLS = ("payment_ok", "device_ok", "trial_ok")


def read(p: Path) -> list[dict]:
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def norm(v: str | None) -> str:
    return (v or "").strip().lower()


def first_pass() -> dict[str, dict[str, dict]]:
    out: dict[str, dict[str, dict]] = {}
    for tab, stem in TABS.items():
        files = [HERE / "verdicts" / f"{stem}.csv"]
        if stem == "cybersecurity":
            files = [HERE / "verdicts" / "cybersecurity_a.csv", HERE / "verdicts" / "cybersecurity_b.csv"]
        out[tab] = {r["item"]: r for f in files for r in read(f)}
    return out


def counts(rows: dict[str, dict], col: str = "verdict") -> dict:
    return dict(sorted(Counter(norm(r[col]) for r in rows.values()).items()))


def yes_rate(rows: list[dict], col: str = "verdict") -> dict:
    decided = [r for r in rows if norm(r[col]) not in ("n/a", "")]
    return precision_summary(sum(norm(r[col]) == "yes" for r in decided), len(decided))


def score_cyber() -> dict:
    spec = importlib.util.spec_from_file_location("dcr", REVIEW / "device_cyber_review.py")
    dcr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dcr)
    dcr.SAMPLE = HERE / "device_cyber_sample_ai.csv"
    dcr.SAMPLE_SCORE = HERE / "device_cyber_sample_ai_score.json"
    s = dcr.score(sample=True)
    keep = ("reviewed", "unsure", "overall", "by_confidence_band", "population_by_band", "population_estimate",
            "agreement")  # fmt: skip
    out = {k: s[k] for k in keep if k in s}
    # Band-weighted point estimate at the 0.50 cut-off adopted from this review (bands 0.50-0.75 and 0.75-1.00)
    bands, pop = s["by_confidence_band"], s["population_by_band"]
    hi = [b for b in pop if float(b.split("-")[0]) >= 0.5]
    n = sum(pop[b] for b in hi)
    out["population_estimate"]["confidence>=0.50 (category_year after D28)"] = {
        "estimate": round(sum(pop[b] / n * bands[b]["precision"] for b in hi), 4),
        "bands": hi,
    }
    return out


def main() -> int:
    fp = first_pass()
    res: dict = {"items": sum(len(v) for v in fp.values()), "counts": {}}
    for tab, rows in fp.items():
        res["counts"][tab] = {c: counts(rows, c) for c in OP_COLS} if tab == "Open Payments" else counts(rows)

    # Canada links: precision of the links the graph accepted; rejection accuracy on rejected candidates
    key = {r["item_id"]: r for r in read(REVIEW / "hc_incidents_key.csv")}
    rows = fp["Canada links"]
    acc = [r for i, r in rows.items() if key[i]["system_status"] != "rejected"]
    rej = [r for i, r in rows.items() if key[i]["system_status"] == "rejected"]
    res["Canada links"] = {
        "accepted_links_precision": yes_rate(acc),
        "rejected_candidates_judged_no": precision_summary(
            sum(norm(r["verdict"]) == "no" for r in rej), len(rej)
        ),
    }

    res["Canada incidents"] = {
        "record_matches_health_canada": yes_rate(list(fp["Canada incidents"].values()))
    }
    res["Open Payments"] = {c: yes_rate(list(fp["Open Payments"].values()), c) for c in OP_COLS}

    # Abbott numbers: decoys must be judged "no"; real cells "yes"
    key = {r["item_id"]: r for r in read(REVIEW / "crm_performance_key.csv")}
    rows = fp["Abbott numbers"]
    dec = [i for i in rows if key[i]["is_decoy"] == "True"]
    real = [rows[i] for i in rows if key[i]["is_decoy"] != "True"]
    res["Abbott numbers"] = {
        "decoys_caught": precision_summary(sum(norm(rows[i]["verdict"]) == "no" for i in dec), len(dec)),
        "real_cells_confirmed": yes_rate(real),
        "real_cells_judged_wrong": sorted(
            i for i in rows if key[i]["is_decoy"] != "True" and norm(rows[i]["verdict"]) == "no"
        ),  # fmt: skip
    }
    res["Abbott device links"] = {"links_correct": yes_rate(list(fp["Abbott device links"].values()))}

    # Device-fault label: raw, and weighted to all incidents by stratum size
    key = {r["item_id"]: r for r in read(REVIEW / "hc_device_fault_key.csv")}
    rows = fp["Canada device fault"]
    by: dict[str, list[bool]] = {}
    size: dict[str, int] = {}
    for i, r in rows.items():
        v = norm(r["verdict"])
        if v in ("yes", "no"):
            by.setdefault(key[i]["stratum"], []).append(v == "yes")
        size[key[i]["stratum"]] = int(key[i]["stratum_size"])
    tot = sum(size[s] for s in by)
    res["Canada device fault"] = {
        "labels_correct": yes_rate(list(rows.values())),
        "by_stratum": {s: precision_summary(sum(x), len(x)) for s, x in sorted(by.items())},
        "weighted_all_incidents": round(sum(size[s] / tot * sum(x) / len(x) for s, x in by.items()), 4),
        "judged_wrong": sorted(i for i, r in rows.items() if norm(r["verdict"]) == "no"),
    }

    res["Cybersecurity"] = score_cyber()

    # Agreement between reviewer 1 and reviewer 2 (different model) on the 20% subset
    agree: dict[str, list[int]] = {}
    dis = []
    for s in read(HERE / "verdicts" / "second_pass_verdicts.csv"):
        a = fp[s["tab"]][s["item"]]
        for c in OP_COLS if s["tab"] == "Open Payments" else ("verdict",):
            m = agree.setdefault(s["tab"], [0, 0])
            m[1] += 1
            same = norm(a[c]) == norm(s[c])
            m[0] += same
            if not same:
                dis.append({"tab": s["tab"], "item": s["item"], "col": c, "r1": norm(a[c]), "r2": norm(s[c])})
    res["agreement"] = {t: {"agree": a, "n": n, "rate": round(a / n, 4)} for t, (a, n) in agree.items()}
    res["agreement"]["all"] = {
        "agree": sum(a for a, _ in agree.values()),
        "n": sum(n for _, n in agree.values()),
    }
    res["disagreements"] = dis

    (HERE / "ai_review_score.json").write_text(json.dumps(res, indent=2) + "\n")
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
