"""Team review workbooks: one Excel file per reviewer covering every source's review sample (ladder step 5).

  make     split the blind review sheets into one workbook per reviewer, with every item
           reviewed once and a seeded ~20% of items reviewed by a second person (for Cohen's kappa)
  collect  read the filled workbooks back, write each source's scorer input in that scorer's own
           format, run the scorers and write eval/reports/team_review.md

  python eval/review/team/team_review.py make
  python eval/review/team/team_review.py collect [--returned eval/review/team/returned]

Reviewers see one vocabulary everywhere (yes / no / unsure, plus "not found" for Canadian incidents and
"n/a" for Open Payments claims the row does not make). `collect` maps it back:
  hc_incidents  yes / no / unsure / not found   (one CSV per reviewer, scorer pools them)
  device_cyber  yes -> correct, no -> wrong      (first reviewer -> verdict, second -> verdict_2)
  open_payments yes -> Y, no -> N, unsure -> U   (first reviewer; second reviewer used for agreement)
  crm_performance / hc_device_fault  yes / no / unsure  (one CSV per reviewer; double reviews -> consensus)
Sheets never show the system's answer: the keys stay in eval/review/*_key.* and are not read by `make`.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

HERE = Path(__file__).resolve().parent
REVIEW = HERE.parent
ROOT = REVIEW.parents[1]
REVIEWERS = ["Prabhjot", "Joshua", "Mustafa", "Ajay"]
SEED = 20261209
VERSION = "2026-12-09"
FDA_PC = "https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfPCD/classification.cfm?ID="
GUDID_SEARCH = "https://accessgudid.nlm.nih.gov/devices/search?query="
CISA = "https://www.cisa.gov/news-events/ics-medical-advisories/"

YNU = ["yes", "no", "unsure"]
# tab -> (source, item column, columns shown [(source column, header)], verdict columns {col: choices})
TABS = {
    "Canada links": (
        "hc_incidents",
        "item_id",
        [("hc_code", "Canadian code"), ("hc_name", "Canadian device group"), ("fda_code", "FDA code"),
         ("fda_name", "FDA device name"), ("fda_specialty", "FDA specialty"), ("_fda_link", "FDA definition")],
        {"verdict": YNU},
    ),
    "Canada incidents": (
        "hc_incidents",
        "item_id",
        [("incident_id", "Incident ID"), ("receipt_date", "Receipt date"), ("severity", "Severity"),
         ("incident_type", "Report type"), ("devices", "Device(s)"), ("manufacturers", "Manufacturer(s)"),
         ("device_problems", "Device problem codes"), ("_hc_link", "Where to check")],
        {"verdict": YNU + ["not found"]},
    ),
    "Open Payments": (
        "open_payments",
        "item",
        [("program_year", "Year"), ("manufacturer", "Manufacturer"), ("amount_usd", "Amount (USD)"),
         ("payment_date", "Payment date"), ("device_names", "Device name(s) on the payment"),
         ("cms_record_url", "CMS record"), ("device_di", "Device ID (DI)"), ("accessgudid_url", "AccessGUDID"),
         ("graph_product_codes", "Product code(s) in our graph"), ("nct", "Trial ID"),
         ("clinicaltrials_url", "ClinicalTrials.gov"), ("study_name", "Study name on the payment")],
        {"payment_ok": YNU, "device_ok": YNU + ["n/a"], "trial_ok": YNU + ["n/a"]},
    ),
    "Cybersecurity": (
        "device_cyber",
        "item_id",
        [("vendor", "Vendor"), ("product", "Product in the advisory"), ("advisories", "Advisory"),
         ("_cisa_link", "Advisory page"), ("candidate_product_code", "Linked FDA code"),
         ("product_code_label", "FDA device name"), ("matched_gudid_brands", "Matching GUDID brand names"),
         ("_fda_link", "FDA definition"), ("_gudid_search", "Search AccessGUDID")],
        {"verdict": YNU},
    ),
    "Abbott numbers": (
        "crm_performance",
        "item_id",
        [("edition", "Report edition"), ("pdf_page", "PDF page (viewer page, not footer)"),
         ("pdf_url", "Open the report"), ("table", "Table"), ("model_row", "Model / row"),
         ("population", "Population"), ("quantity", "Quantity"), ("shown_value", "Value to check")],
        {"verdict": YNU},
    ),
    "Abbott device links": (
        "crm_performance",
        "item_id",
        [("model", "Abbott model"), ("device_type", "Device type"), ("gudid_di", "FDA device ID (DI)"),
         ("gudid_company", "Company in FDA record"), ("gudid_model_or_catalog", "Model/catalogue in FDA record"),
         ("accessgudid_url", "AccessGUDID")],
        {"verdict": YNU},
    ),
    "Canada device fault": (
        "hc_device_fault",
        "item_id",
        [("incident_id", "Incident ID"), ("receipt_date", "Receipt date"),
         ("conclusion_codes", "Investigation conclusion code(s)"),
         ("finding_codes", "Investigation finding code(s)"), ("device_fault_label", "Derived label"),
         ("device_fault_reason", "Reason")],
        {"verdict": YNU},
    ),
}  # fmt: skip
QUESTIONS = {
    "Canada links": "verdict: are the Canadian device group and the FDA product code the same kind of device?",
    "Canada incidents": "verdict: does Health Canada's online record match the date, severity, device and "
    "problems shown? (not found = you searched and the incident is not there)",
    "Open Payments": "payment_ok: CMS record matches manufacturer, amount, date. device_ok: AccessGUDID device "
    "matches the device name and product code (n/a if no DI). trial_ok: the trial is the named study (n/a if no "
    "trial ID).",
    "Cybersecurity": "verdict: is the advisory's product this kind of FDA device (the linked FDA code)?",
    "Abbott numbers": "verdict: on that PDF page, is 'Value to check' exactly what is printed for this row and "
    "quantity? (some values are deliberately wrong)",
    "Abbott device links": "verdict: is the AccessGUDID record this Abbott / St. Jude model (same model or "
    "catalogue number; leads may add a length suffix)?",
    "Canada device fault": "verdict: given the conclusion code(s) and findings, is the derived label right? "
    "(with several codes: device_caused > falsified_device > known_inherent_risk > not_device_caused > unknown)",
}
INSTRUCTIONS = (
    (HERE / "INSTRUCTIONS.md").read_text(encoding="utf-8") if (HERE / "INSTRUCTIONS.md").exists() else ""
)


def read_csv(p: Path) -> list[dict]:
    with open(p, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(p: Path, rows: list[dict], fields: list[str]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def load_items(review: Path) -> dict[str, list[dict]]:
    """tab -> sheet rows (blind sheets only; keys are never read here)."""
    hc = read_csv(review / "hc_incidents.csv")
    cy = read_csv(review / "device_cyber_sample.csv")
    for r in hc:
        r["_fda_link"] = FDA_PC + r["fda_code"] if r.get("fda_code") else ""
        r["_hc_link"] = "https://hpr-rps.hres.ca/mdi_landing.php" if r["check_type"] == "incident" else ""
    for r in cy:
        adv = (r.get("advisories") or "").split(";")[0].strip()
        r["_cisa_link"] = CISA + adv.lower() if adv else ""
        r["_fda_link"] = FDA_PC + r["candidate_product_code"]
        r["_gudid_search"] = GUDID_SEARCH + "+".join((r.get("product") or "").split()[:4])
    crm = read_csv(review / "crm_performance.csv")
    return {
        "Canada links": [r for r in hc if r["check_type"] == "product_code_link"],
        "Canada incidents": [r for r in hc if r["check_type"] == "incident"],
        "Open Payments": read_csv(review / "open_payments.csv"),
        "Cybersecurity": cy,
        "Abbott numbers": [r for r in crm if r["check_type"] == "cell"],
        "Abbott device links": [r for r in crm if r["check_type"] == "gudid_link"],
        "Canada device fault": read_csv(review / "hc_device_fault.csv"),
    }


def assign(items: dict[str, list[dict]], seed: int = SEED) -> list[dict]:
    """Every item gets a first reviewer; ~20% (cyber: its own double_review rows) get a second.
    Balanced per tab: first reviewers cycle in a shuffled order, a second reviewer is whoever has the
    fewest rows in that tab so far (never the first reviewer)."""
    rng = random.Random(seed)
    out = []
    for tab, rows in items.items():
        key = TABS[tab][1]
        ids = [r[key] for r in rows]
        if tab == "Cybersecurity":
            double = {r[key] for r in rows if (r.get("double_review") or "").strip().lower() == "yes"}
        else:
            double = set(rng.sample(ids, round(0.2 * len(ids))))
        order = ids[:]
        rng.shuffle(order)
        load = Counter()
        people = REVIEWERS[:]
        rng.shuffle(people)
        for i, item in enumerate(order):
            first = people[i % len(people)]
            load[first] += 1
            out.append({"tab": tab, "item": item, "reviewer": first, "role": "first"})
        for item in sorted(double, key=order.index):
            first = next(a["reviewer"] for a in out if a["tab"] == tab and a["item"] == item)
            second = min((p for p in REVIEWERS if p != first), key=lambda p: (load[p], REVIEWERS.index(p)))
            load[second] += 1
            out.append({"tab": tab, "item": item, "reviewer": second, "role": "second"})
    return out


def _style_header(ws, n: int) -> None:
    for c in ws[1][:n]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E78")
        c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "B2"


def make_workbook(name: str, items: dict[str, list[dict]], plan: list[dict], seed: int = SEED) -> Workbook:
    rng = random.Random(f"{seed}-{name}")
    wb = Workbook()
    start = wb.active
    start.title = "Start here"
    mine = [a for a in plan if a["reviewer"] == name]
    start.append([f"Review workbook for {name}", f"version {VERSION}"])
    start["A1"].font = Font(bold=True, size=14)
    start.append([])
    for tab in TABS:
        start.append([tab, f"{sum(a['tab'] == tab for a in mine)} rows"])
    start.append([])
    for line in INSTRUCTIONS.splitlines():
        start.append([line])
    start.column_dimensions["A"].width = 120
    for tab, (_, key, cols, verdicts) in TABS.items():
        ws = wb.create_sheet(tab)
        by_id = {r[key]: r for r in items[tab]}
        ids = [a["item"] for a in mine if a["tab"] == tab]
        rng.shuffle(ids)
        header = ["item"] + [h for _, h in cols] + list(verdicts) + ["notes"]
        ws.append(header)
        for i in ids:
            r = by_id[i]
            row = [i] + [r.get(c, "") for c, _ in cols]
            for v in verdicts:  # prefill n/a when the row makes no such claim
                row.append("n/a" if v == "device_ok" and not r.get("device_di") else
                           "n/a" if v == "trial_ok" and not r.get("nct") else "")  # fmt: skip
            ws.append(row + [""])
        for j, (c, _) in enumerate(cols, start=2):
            if c.startswith("_") or c.endswith("_url"):
                for cell in ws.iter_rows(min_row=2, min_col=j, max_col=j):
                    if cell[0].value:
                        cell[0].hyperlink = cell[0].value
                        cell[0].style = "Hyperlink"
        first_v = len(cols) + 2
        for k, (_v, choices) in enumerate(verdicts.items()):
            col = ws.cell(row=1, column=first_v + k).column_letter
            dv = DataValidation(type="list", formula1='"' + ",".join(choices) + '"', allow_blank=True)
            dv.error, dv.errorTitle = "Pick one of: " + ", ".join(choices), "Invalid verdict"
            ws.add_data_validation(dv)
            dv.add(f"{col}2:{col}{len(ids) + 1}")
            for cell in ws[col][1:]:
                cell.fill = PatternFill("solid", fgColor="FFF2CC")
        for j in range(1, len(header) + 1):
            ws.column_dimensions[ws.cell(row=1, column=j).column_letter].width = 16 if j > 1 else 14
        ws.cell(row=1, column=first_v).comment = Comment(QUESTIONS[tab], "review")
        _style_header(ws, len(header))
    meta = wb.create_sheet("_meta")
    meta.append(["reviewer", name])
    meta.append(["version", VERSION])
    meta.sheet_state = "hidden"
    return wb


def cmd_make(review: Path, out: Path) -> dict:
    items = load_items(review)
    plan = assign(items)
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "assignments.csv", plan, ["tab", "item", "reviewer", "role"])
    for name in REVIEWERS:
        make_workbook(name, items, plan).save(out / f"review_{name}.xlsx")
    counts = Counter((a["reviewer"], a["tab"]) for a in plan)
    summary = {
        n: {t: counts[(n, t)] for t in TABS} | {"total": sum(counts[(n, t)] for t in TABS)} for n in REVIEWERS
    }
    print(json.dumps(summary, indent=1))
    return summary


NORMAL = {"y": "yes", "n": "no", "u": "unsure", "?": "unsure", "nf": "not found", "na": "n/a", "n.a.": "n/a"}


def norm(v) -> str:
    s = str(v or "").strip().lower()
    return NORMAL.get(s, s)


def read_returned(path: Path) -> tuple[str, dict[tuple[str, str], dict]]:
    wb = load_workbook(path, data_only=True)
    name = dict(wb["_meta"].iter_rows(values_only=True))["reviewer"]
    got = {}
    for tab, (_, _, _cols, verdicts) in TABS.items():
        ws = wb[tab]
        header = [c.value for c in ws[1]]
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or not row[0]:
                continue
            rec = dict(zip(header, row, strict=False))
            got[(tab, str(rec["item"]))] = {v: norm(rec.get(v)) for v in verdicts} | {
                "notes": str(rec.get("notes") or "").strip()
            }
    return name, got


def kappa(pairs: list[tuple[str, str]]) -> dict:
    n = len(pairs)
    if not n:
        return {"n": 0, "agreement": None, "kappa": None}
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    return {"n": n, "agreement": round(po, 4), "kappa": round((po - pe) / (1 - pe), 4) if pe < 1 else 1.0}


TARGETED_FAULT = ("D14+C1902", "D14 without C1902", "D1102", "D1108", "D13")


def score_fault(sheets: list[Path], key_path: Path) -> dict:
    """Device-fault label review: consensus per item (double-reviewed items that disagree are excluded and
    listed), share judged right with a Wilson 95% interval for the 40 stratified items, a stratum-size
    weighted estimate for all incidents, and the 20 targeted items reported per mapping row."""
    sys.path.insert(0, str(ROOT))
    from common.validate import precision_summary

    key = {r["item_id"]: r for r in read_csv(key_path)}
    votes: dict[str, list[str]] = defaultdict(list)
    for p in sheets:
        for r in read_csv(p):
            if r.get("verdict"):
                votes[r["item_id"]].append(norm(r["verdict"]))
    final, disagree = {}, []
    for i, vs in votes.items():
        decided = [v for v in vs if v != "unsure"]
        if len(set(decided)) > 1:
            disagree.append(i)
        elif decided:
            final[i] = decided[0]
    targeted = {i for i in key if key[i]["stratum"].startswith(TARGETED_FAULT)}
    strat = [i for i in final if i not in targeted]
    out = {"stratified": precision_summary(sum(final[i] == "yes" for i in strat), len(strat))}
    num = den = 0.0
    by_stratum = {}
    for s in sorted({key[i]["stratum"] for i in key}):
        ids = [i for i in final if key[i]["stratum"] == s]
        by_stratum[s] = precision_summary(sum(final[i] == "yes" for i in ids), len(ids))
        if s not in {key[i]["stratum"] for i in targeted} and ids:
            w = float(key[ids[0]]["stratum_size"] or 0)
            num += w * by_stratum[s]["precision"]
            den += w
    out["weighted_all_incidents"] = round(num / den, 4) if den else None
    out["by_stratum"] = by_stratum
    out["review_status"] = {
        "items": len(key), "decided": len(final), "disagreements": sorted(disagree),
        "double_reviewed": sum(len(v) > 1 for v in votes.values()),
        "judged_wrong": sorted(i for i, v in final.items() if v == "no"),
    }  # fmt: skip
    return out


def cmd_collect(review: Path, returned: Path, reports: Path, run_scorers: bool = True) -> dict:
    plan = (
        read_csv(returned.parent / "assignments.csv")
        if (returned.parent / "assignments.csv").exists()
        else []
    )
    answers: dict[str, dict] = {}
    for p in sorted(returned.glob("*.xlsx")):
        name, got = read_returned(p)
        answers[name] = got
    problems, missing = [], Counter()
    valid = {tab: {v: set(c) | {""} for v, c in TABS[tab][3].items()} for tab in TABS}
    for name, got in answers.items():
        for (tab, item), rec in got.items():
            for v, val in rec.items():
                if v != "notes" and val not in valid[tab][v]:
                    problems.append(f"{name} {tab} {item}: {v}={val!r}")
    for a in plan:
        rec = answers.get(a["reviewer"], {}).get((a["tab"], a["item"]))
        if not rec or not any(val for k, val in rec.items() if k != "notes"):
            missing[a["reviewer"]] += 1
    role = {(a["tab"], a["item"], a["reviewer"]): a["role"] for a in plan}

    # hc_incidents: one sheet per reviewer in the scorer's own format
    hc_rows = {r["item_id"]: r for r in read_csv(review / "hc_incidents.csv")}
    hc_fields = list(next(iter(hc_rows.values())).keys())
    hc_sheets = []
    for name, got in answers.items():
        rows = []
        for (tab, item), rec in got.items():
            if tab in ("Canada links", "Canada incidents") and rec["verdict"]:
                rows.append(
                    hc_rows[item] | {"verdict": rec["verdict"], "reviewer": name, "notes": rec["notes"]}
                )
        if rows:
            p = reports / "team_review" / f"hc_incidents_{name}.csv"
            write_csv(p, rows, hc_fields)
            hc_sheets.append(p)

    # device_cyber sample: first -> verdict, second -> verdict_2
    cy_map = {"yes": "correct", "no": "wrong", "unsure": "unsure", "": ""}
    cy = read_csv(review / "device_cyber_sample.csv")
    cy_fields = list(cy[0].keys())
    for r in cy:
        for name, got in answers.items():
            rec = got.get(("Cybersecurity", r["item_id"]))
            if not rec or not rec["verdict"]:
                continue
            slot = "_2" if role.get(("Cybersecurity", r["item_id"], name)) == "second" else ""
            r["verdict" + slot], r["reviewer" + slot] = cy_map[rec["verdict"]], name
            if rec["notes"]:
                r["notes"] = "; ".join(x for x in (r.get("notes"), f"{name}: {rec['notes']}") if x)
    write_csv(review / "device_cyber_sample.csv", cy, cy_fields)

    # open_payments: first reviewer into the scorer's sheet; agreement from the second reviewer
    op_map = {"yes": "Y", "no": "N", "unsure": "U", "n/a": "n/a", "": ""}
    op = read_csv(review / "open_payments.csv")
    op_fields = list(op[0].keys())
    pairs: dict[str, list] = defaultdict(list)
    for r in op:
        recs = {role.get(("Open Payments", r["item"], n), "first"): (n, g.get(("Open Payments", r["item"])))
                for n, g in answers.items() if g.get(("Open Payments", r["item"]))}  # fmt: skip
        if "first" in recs:
            n, rec = recs["first"]
            for c in ("payment_ok", "device_ok", "trial_ok"):
                r[c] = op_map[rec[c]]
            r["reviewer"], r["note"] = n, rec["notes"]
        if "first" in recs and "second" in recs:
            for c in ("payment_ok", "device_ok", "trial_ok"):
                a, b = recs["first"][1][c], recs["second"][1][c]
                if a and b and "n/a" not in (a, b):
                    pairs[c].append((a, b))
    write_csv(review / "open_payments.csv", op, op_fields)
    op_agree = {c: kappa(p) for c, p in pairs.items()}

    # crm_performance and hc_device_fault: one CSV per reviewer in the source's own sheet format
    def per_reviewer(source: str, tabs: tuple[str, ...]) -> list[Path]:
        rows_by_id = {r["item_id"]: r for r in read_csv(review / f"{source}.csv")}
        fields = list(next(iter(rows_by_id.values())).keys())
        out = []
        for name, got in answers.items():
            rows = [rows_by_id[item] | {"verdict": rec["verdict"], "reviewer": name, "notes": rec["notes"]}
                    for (tab, item), rec in got.items() if tab in tabs and rec["verdict"]]  # fmt: skip
            if rows:
                p = reports / "team_review" / f"{source}_{name}.csv"
                write_csv(p, rows, fields)
                out.append(p)
        return out

    crm_sheets = per_reviewer("crm_performance", ("Abbott numbers", "Abbott device links"))
    fault_sheets = per_reviewer("hc_device_fault", ("Canada device fault",))

    result = {
        "reviewers": sorted(answers),
        "unfilled_assigned_rows": dict(missing),
        "invalid_values": problems,
        "open_payments_agreement": op_agree,
        "hc_device_fault": score_fault(fault_sheets, review / "hc_device_fault_key.csv")
        if fault_sheets
        else None,
    }
    if run_scorers:
        py = sys.executable
        runs = {
            "hc_incidents": [py, str(REVIEW / "hc_incidents_score.py")]
            + sum((["--sheet", str(p)] for p in hc_sheets), [])
            + ["--out", str(reports / "hc_incidents_review.json")],
            "device_cyber": [py, str(REVIEW / "device_cyber_review.py"), "score", "--sample"],
            "open_payments": [py, str(REVIEW / "score_open_payments.py"), str(review / "open_payments.csv")],
            "crm_performance": [py, str(REVIEW / "crm_performance_review.py"), "score"]
            + sum((["--sheet", str(p)] for p in crm_sheets), [])
            + ["--out", str(reports / "crm_performance_review.json")],
        }
        result["scorers"] = {}
        for k, cmd in runs.items():
            if (k == "hc_incidents" and not hc_sheets) or (k == "crm_performance" and not crm_sheets):
                continue
            p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
            result["scorers"][k] = {
                "exit": p.returncode,
                "stdout": p.stdout[-6000:],
                "stderr": p.stderr[-2000:],
            }
    write_report(reports / "team_review.md", result)
    return result


def write_report(p: Path, res: dict) -> None:
    lines = [
        "# Team review results (ladder step 5)",
        "",
        f"Reviewers returned: {', '.join(res['reviewers'])}",
        "",
    ]
    lines += [
        "## Completeness",
        "",
        f"Assigned rows left blank: {res['unfilled_assigned_rows'] or 'none'}",
        "",
    ]
    lines += [f"Invalid values: {len(res['invalid_values'])}"] + [
        f"- {x}" for x in res["invalid_values"][:50]
    ]
    lines += ["", "## Open Payments agreement (first vs second reviewer)", ""]
    for c, k in res["open_payments_agreement"].items():
        lines.append(f"- {c}: n={k['n']}, agreement={k['agreement']}, kappa={k['kappa']}")
    if res.get("hc_device_fault"):
        lines += [
            "",
            "## hc device-fault label",
            "",
            "```",
            json.dumps(res["hc_device_fault"], indent=1),
            "```",
        ]
    for k, s in res.get("scorers", {}).items():
        lines += [
            "",
            f"## {k} scorer (exit {s['exit']})",
            "",
            "```",
            s["stdout"].strip() or s["stderr"].strip(),
            "```",
        ]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--out", type=Path, default=HERE)
    c = sub.add_parser("collect")
    c.add_argument("--returned", type=Path, default=HERE / "returned")
    c.add_argument("--reports", type=Path, default=ROOT / "eval" / "reports")
    a = ap.parse_args(argv)
    if a.cmd == "make":
        cmd_make(REVIEW, a.out)
    else:
        res = cmd_collect(REVIEW, a.returned, a.reports)
        print(json.dumps({k: v for k, v in res.items() if k != "scorers"}, indent=1))
        bad = [k for k, s in res.get("scorers", {}).items() if s["exit"]]
        if bad:
            print("scorer failures:", bad, file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
