"""Blind human-review sheet for crm_performance (ladder step 5): build it, and score the filled copies.

Writes
  eval/review/crm_performance.csv      what reviewers fill in (one row per item; columns below)
  eval/review/crm_performance_key.csv  the blind key (never shown to reviewers)

Items (seed 20261209, drawn from one transform output; the sheet only names facts and pages, no report text)
  C01-C60  printed cells: 30 from model detail pages, 30 from summary tables, numeric cells only. Of the 60,
           8 show a deliberately altered value (decoys, which ones is in the key), so a reviewer who ticks
           "yes" without looking is caught. Question: does PDF page <pdf_page> of edition <edition> print
           <shown_value> for this row and quantity?  yes / no / unsure
  L01-L40  model -> GUDID device record links, stratified by link method. Question: is the AccessGUDID record
           (by its primary DI) this Abbott / St. Jude model (same model or catalogue number; for leads the
           model with a length suffix)?  yes / no / unsure

Sheet columns (also the columns of the team workbook tab):
  item_id, check_type (cell | gudid_link), edition, pdf_page, printed_page, pdf_url, table, model_row,
  population, quantity, shown_value, model, device_type, gudid_di, gudid_company, gudid_model_or_catalog,
  accessgudid_url, how_to_check, verdict, reviewer, notes

Scores (Wilson 95%): cell_accuracy (non-decoy cells judged yes / judged yes or no), decoy_detection (decoys
judged no / judged), link_precision (links judged yes / judged yes or no). Several filled copies, or
repeated item rows, mean double review: consensus verdict, disagreements are excluded and listed, raw
agreement reported. An ``adjudicated`` column, when filled, overrides.

  python eval/review/crm_performance_review.py make --out-dir <out> --raw-dir <raw>
  python eval/review/crm_performance_review.py score [--sheet filled.csv ...] [--out score.json]
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from common.validate import precision_summary  # noqa: E402

HERE = Path(__file__).resolve().parent
SHEET = HERE / "crm_performance.csv"
KEY = HERE / "crm_performance_key.csv"
SEED = 20261209
N_DETAIL, N_SUMMARY, N_DECOY, N_LINKS = 30, 30, 8, 40
ACCESSGUDID = "https://accessgudid.nlm.nih.gov/devices/"
COLUMNS = [
    "item_id", "check_type", "edition", "pdf_page", "printed_page", "pdf_url", "table", "model_row",
    "population", "quantity", "shown_value", "model", "device_type", "gudid_di", "gudid_company",
    "gudid_model_or_catalog", "accessgudid_url", "how_to_check", "verdict", "reviewer", "notes",
]  # fmt: skip
KEY_COLUMNS = ["item_id", "check_type", "system_value", "is_decoy", "field", "link_method", "link_confidence",
               "record_key", "stratum"]  # fmt: skip
VERDICTS = ("yes", "no", "unsure")

TABLE_NAMES = {
    "detail": "model detail page",
    "gen_malf_us": "US malfunctions (summary)",
    "gen_malf_us_with": "US malfunctions WITH compromised therapy (summary)",
    "gen_malf_us_without": "US malfunctions WITHOUT compromised therapy (summary)",
    "gen_malf_ww_with": "worldwide malfunctions WITH compromised therapy (summary)",
    "gen_malf_ww_without": "worldwide malfunctions WITHOUT compromised therapy (summary)",
    "lead_malf_us": "US lead malfunctions (summary)",
    "lead_malf_ww": "worldwide lead malfunctions (summary)",
    "lead_acute": "lead acute clinical observations (summary)",
    "lead_chronic": "lead chronic clinical observations (summary)",
    "surv": "survival probability (summary)",
    "surv_incl": "survival INCLUDING normal battery depletion (summary)",
    "surv_excl": "survival EXCLUDING normal battery depletion (summary)",
    "longevity": "longevity estimates (summary)",
}
NUMBER = re.compile(r"<?\d[\d,]*(\.\d+)?%?")


def describe(table: str, field: str) -> str:
    """Field key -> words a reviewer finds on the page."""
    p = field.split(".")
    words = {"qty": "quantity", "rate": "rate", "with": "with compromised therapy",
             "without": "without compromised therapy", "all": "malfunctions", "malf": "malfunctions",
             "acute": "acute observations", "chronic": "chronic observations"}  # fmt: skip
    basis = {"surv": "survival", "surv_incl": "survival INCLUDING normal battery depletion",
             "surv_excl": "survival EXCLUDING normal battery depletion"}  # fmt: skip
    if p[0] in basis and len(p) == 3:
        at = f"{p[1][1:]} year(s)" if p[1][0] == "y" else f"{p[1][1:]} months"
        return f"{basis[p[0]]} table, at {at}: {p[2].replace('_', ' ')}"
    if re.fullmatch(r"y\d+", p[0]):
        return f"survival at {p[0][1:]} year(s)"
    if table == "longevity":
        return f"longevity, {p[0].replace('_', ' ').replace('pacing ', 'pacing ')}%".replace(
            "no pacing%", "no pacing"
        )
    return ", ".join(words.get(x, x.replace("_", " ")) for x in p)


def population_of(dagger: str) -> str:
    return {
        "True": "† advisory row",
        "battery": "advisory population page",
        "non-battery": "non-advisory population page",
    }.get(dagger, "")


def decoy_of(v: str, rng: random.Random) -> str:
    """Alter one digit of a printed value (never the leading digit to 0)."""
    idx = [i for i, ch in enumerate(v) if ch.isdigit()]
    i = rng.choice(idx[1:] if len(idx) > 1 else idx)
    d = int(v[i])
    new = str((d + rng.choice([1, 2, 3, 4, 5, 6, 7, 8, 9])) % 10)
    if i == idx[0] and new == "0":
        new = str(d % 9 + 1)
    return v[:i] + new + v[i + 1 :]


def _read_csv(p: Path) -> list[dict]:
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _write_csv(p: Path, rows: list[dict], cols: list[str]) -> None:
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def build(out_dir: Path, raw_dir: Path) -> tuple[list[dict], list[dict]]:
    rng = random.Random(SEED)
    cells = _read_csv(out_dir / "extraction" / "cells.csv.gz")
    pages = {(r["edition"], r["page"]): r for r in _read_csv(out_dir / "extraction" / "pages.csv")}
    eds = {e["key"]: e for e in json.loads((raw_dir / "editions.json").read_text())["editions"]}
    num = [c for c in cells if c["field"] != "family" and NUMBER.fullmatch(c["value"] or "")]
    # survival rows printed one column to the left (1-year value under FAMILY; DECISIONS D19)
    shifted = {(c["edition"], c["page"], c["table"], c["row"], c["dagger"]) for c in cells
               if c["field"] == "layout.y1_in_family_column"}  # fmt: skip
    num.sort(key=lambda c: (c["edition"], int(c["page"]), c["table"], c["row"], c["dagger"], c["field"]))
    det = rng.sample([c for c in num if c["table"] == "detail"], N_DETAIL)
    summ = rng.sample([c for c in num if c["table"] != "detail"], N_SUMMARY)
    chosen = det + summ
    rng.shuffle(chosen)
    decoys = set(rng.sample(range(len(chosen)), N_DECOY))
    sheet, key = [], []
    for i, c in enumerate(chosen):
        iid = f"C{i + 1:02d}"
        shown = decoy_of(c["value"], rng) if i in decoys else c["value"]
        pg = pages.get((c["edition"], c["page"]), {})
        sheet.append({
            "item_id": iid, "check_type": "cell", "edition": c["edition"], "pdf_page": c["page"],
            "printed_page": pg.get("printed_page", ""), "pdf_url": f"{eds[c['edition']]['url']}#page={c['page']}",
            "table": TABLE_NAMES.get(c["table"], c["table"]), "model_row": c["row"],
            "population": population_of(c["dagger"]), "quantity": describe(c["table"], c["field"]), "shown_value": shown,
            "how_to_check": "Open the PDF at the PDF page (the viewer's page number, not the printed footer); find the "
            "row and column; is shown_value exactly what is printed?" + (
                " NOTE: this row is printed one column to the left: its 1-year value stands under FAMILY, its 2-year "
                "value under '1 YEAR', and so on; count the values from the FAMILY column."
                if (c["edition"], c["page"], c["table"], c["row"], c["dagger"]) in shifted else ""),
        })  # fmt: skip
        key.append({"item_id": iid, "check_type": "cell", "system_value": c["value"], "is_decoy": i in decoys,
                    "field": c["field"], "stratum": "detail" if c["table"] == "detail" else "summary"})  # fmt: skip
    links = sorted(_read_csv(out_dir / "links.csv"), key=lambda r: (r["model"], r["record_key"]))
    types = {r["model"]: r.get("device_type", "") for r in _read_csv(out_dir / "ml_features.csv")}
    by_m = defaultdict(list)
    for r in links:
        by_m[r["method"]].append(r)
    alloc = {m: round(N_LINKS * len(v) / len(links)) for m, v in sorted(by_m.items())}
    alloc[max(alloc, key=alloc.get)] += N_LINKS - sum(alloc.values())
    picked = [r for m, n in sorted(alloc.items()) for r in rng.sample(by_m[m], n)]
    rng.shuffle(picked)
    for i, r in enumerate(picked):
        iid = f"L{i + 1:02d}"
        sheet.append({
            "item_id": iid, "check_type": "gudid_link", "model": r["model"], "device_type": types.get(r["model"], ""),
            "gudid_di": r["primary_di"], "gudid_company": r["company"],
            "gudid_model_or_catalog": " / ".join(x for x in (r["model_number"], r["catalog_number"]) if x),
            "accessgudid_url": ACCESSGUDID + r["primary_di"],
            "how_to_check": "Open the AccessGUDID record; is it the Abbott / St. Jude device with this model number "
            "(model or catalogue number; for leads the model plus a length such as -52)?",
        })  # fmt: skip
        key.append({"item_id": iid, "check_type": "gudid_link", "link_method": r["method"],
                    "link_confidence": r["confidence"], "record_key": r["record_key"], "stratum": r["method"]})  # fmt: skip
    return sheet, key


# ------------------------------------------------------------------------------------------------ scoring
def _norm(v) -> str:
    v = (v or "").strip().lower()
    return {"y": "yes", "n": "no", "?": "unsure"}.get(v, v)


def consensus(rows: list[dict]) -> tuple[dict[str, str], list[str], dict]:
    by = defaultdict(list)
    adj = {}
    for r in rows:
        v = _norm(r.get("verdict"))
        if v in VERDICTS:
            by[r["item_id"]].append(v)
        if _norm(r.get("adjudicated")) in VERDICTS:
            adj[r["item_id"]] = _norm(r["adjudicated"])
    final, disagree, pairs = {}, [], []
    for iid, vs in by.items():
        if len(vs) > 1:
            pairs.append(vs[0] == vs[1])
        if iid in adj:
            final[iid] = adj[iid]
        elif len(set(vs)) == 1:
            final[iid] = vs[0]
        else:
            disagree.append(iid)
    agree = {
        "double_reviewed": len(pairs),
        "raw_agreement": round(sum(pairs) / len(pairs), 4) if pairs else None,
    }
    return final, sorted(disagree), agree


def score(sheets: list[Path] | None = None, key_path: Path = KEY) -> dict | None:
    """None when no verdict is filled in yet (validate then reports the step as skipped)."""
    sheets = sheets or [SHEET]
    rows = [r for p in sheets for r in _read_csv(p)]
    key = {r["item_id"]: r for r in _read_csv(key_path)}
    final, disagree, agree = consensus(rows)
    if not final:
        return None
    cells = [(i, v) for i, v in final.items() if key[i]["check_type"] == "cell"]
    real = [(i, v) for i, v in cells if key[i]["is_decoy"] != "True" and v != "unsure"]
    dec = [(i, v) for i, v in cells if key[i]["is_decoy"] == "True" and v != "unsure"]
    lk = [(i, v) for i, v in final.items() if key[i]["check_type"] == "gudid_link" and v != "unsure"]
    out = {
        "cell_accuracy": precision_summary(sum(v == "yes" for _, v in real), len(real)),
        "decoy_detection": precision_summary(sum(v == "no" for _, v in dec), len(dec)),
        "link_precision": precision_summary(sum(v == "yes" for _, v in lk), len(lk)),
    }
    for m in sorted({key[i]["link_method"] for i, _ in lk}):
        sub = [(i, v) for i, v in lk if key[i]["link_method"] == m]
        out[f"link_precision_{m}"] = precision_summary(sum(v == "yes" for _, v in sub), len(sub))
    out["review_status"] = {
        "items": len(key), "decided": len(final), "disagreements": disagree,
        "unsure": sum(v == "unsure" for v in final.values()), **agree,
        "cells_judged_wrong": sorted(i for i, v in real if v == "no"),
        "links_judged_wrong": sorted(i for i, v in lk if v == "no"),
    }  # fmt: skip
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    mk = sub.add_parser("make")
    mk.add_argument("--out-dir", type=Path, required=True)
    mk.add_argument("--raw-dir", type=Path, required=True)
    mk.add_argument("--force", action="store_true", help="overwrite a sheet that already has verdicts")
    sc = sub.add_parser("score")
    sc.add_argument("--sheet", type=Path, action="append")
    sc.add_argument("--key", type=Path, default=KEY)
    sc.add_argument("--out", type=Path)
    a = ap.parse_args()
    if a.cmd == "make":
        if SHEET.exists() and any(_norm(r.get("verdict")) for r in _read_csv(SHEET)) and not a.force:
            print("sheet already has verdicts; use --force to redraw", file=sys.stderr)
            return 1
        sheet, key = build(a.out_dir, a.raw_dir)
        _write_csv(SHEET, sheet, COLUMNS)
        _write_csv(KEY, key, KEY_COLUMNS)
        print(f"{SHEET.name}: {Counter(r['check_type'] for r in sheet)}; key {KEY.name}")
        return 0
    res = score(a.sheet, a.key)
    txt = json.dumps(res, indent=1) if res else "no verdicts yet"
    if a.out and res:
        a.out.write_text(txt, encoding="utf-8")
    print(txt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
