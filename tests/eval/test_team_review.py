"""Round trip of the team review workbooks: make -> fill -> collect -> scorer inputs."""

from __future__ import annotations

import csv
import importlib.util
import random
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

openpyxl = pytest.importorskip("openpyxl")

ROOT = Path(__file__).resolve().parents[2]
REVIEW = ROOT / "eval" / "review"
SPEC = importlib.util.spec_from_file_location("team_review", REVIEW / "team" / "team_review.py")
tr = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tr)


@pytest.fixture
def review_copy(tmp_path: Path) -> Path:
    d = tmp_path / "review"
    d.mkdir()
    for f in (
        "hc_incidents.csv",
        "hc_incidents_key.csv",
        "device_cyber_sample.csv",
        "open_payments.csv",
        "crm_performance.csv",
        "crm_performance_key.csv",
        "hc_device_fault.csv",
        "hc_device_fault_key.csv",
    ):
        shutil.copy(REVIEW / f, d / f)
    return d


def test_assignment_is_balanced_and_never_self_doubled():
    plan = tr.assign(tr.load_items(REVIEW))
    per_person = Counter(a["reviewer"] for a in plan)
    assert max(per_person.values()) - min(per_person.values()) <= 4
    seen = Counter((a["tab"], a["item"], a["reviewer"]) for a in plan)
    assert max(seen.values()) == 1  # nobody reviews the same item twice
    firsts = Counter((a["tab"], a["item"]) for a in plan if a["role"] == "first")
    assert max(firsts.values()) == 1
    items = tr.load_items(REVIEW)
    assert sum(firsts.values()) == sum(len(v) for v in items.values())  # every item covered
    seconds = sum(a["role"] == "second" for a in plan)
    assert 0.15 <= seconds / sum(firsts.values()) <= 0.25


def test_sheets_are_blind():
    items = tr.load_items(REVIEW)
    shown = {c for _, _, cols, _ in tr.TABS.values() for c, _ in cols}
    for leak in ("status", "confidence", "method", "band", "match_class", "double_review", "evidence"):
        assert leak not in shown
    assert all("status" not in r for r in items["Canada links"])


def test_make_fill_collect_round_trip(tmp_path: Path, review_copy: Path):
    out = tmp_path / "team"
    items = tr.load_items(review_copy)
    plan = tr.assign(items)
    out.mkdir()
    tr.write_csv(out / "assignments.csv", plan, ["tab", "item", "reviewer", "role"])
    returned = out / "returned"
    returned.mkdir()
    rng = random.Random(1)
    for name in tr.REVIEWERS:
        wb = tr.make_workbook(name, items, plan)
        for tab, (_, _, cols, verdicts) in tr.TABS.items():
            ws = wb[tab]
            first_v = len(cols) + 2
            for row in ws.iter_rows(min_row=2):
                for k, (_v, choices) in enumerate(verdicts.items()):
                    cell = row[first_v - 1 + k]
                    if cell.value != "n/a":
                        cell.value = rng.choice(
                            [c for c in choices if c != "n/a"]
                        ).upper()  # case-insensitive
        wb.save(returned / f"review_{name}.xlsx")

    res = tr.cmd_collect(review_copy, returned, tmp_path / "reports", run_scorers=False)
    assert res["invalid_values"] == []
    assert res["unfilled_assigned_rows"] == {}
    assert sorted(res["reviewers"]) == sorted(tr.REVIEWERS)

    cy = list(csv.DictReader(open(review_copy / "device_cyber_sample.csv", encoding="utf-8")))
    assert all(r["verdict"] in ("correct", "wrong", "unsure") for r in cy)
    doubled = [r for r in cy if r["double_review"] == "yes"]
    assert doubled and all(r["verdict_2"] and r["reviewer_2"] != r["reviewer"] for r in doubled)
    assert all(not r["verdict_2"] for r in cy if r["double_review"] != "yes")

    op = list(csv.DictReader(open(review_copy / "open_payments.csv", encoding="utf-8")))
    assert all(r["payment_ok"] in ("Y", "N", "U") and r["reviewer"] for r in op)
    assert set(res["open_payments_agreement"]) >= {"payment_ok"}

    hc_sheets = sorted((tmp_path / "reports" / "team_review").glob("hc_incidents_*.csv"))
    assert len(hc_sheets) == 4
    total = sum(len(list(csv.DictReader(open(p, encoding="utf-8")))) for p in hc_sheets)
    assert total == sum(1 for a in plan if a["tab"] in ("Canada links", "Canada incidents"))

    crm_sheets = sorted((tmp_path / "reports" / "team_review").glob("crm_performance_*.csv"))
    assert len(crm_sheets) == 4
    assert sum(len(list(csv.DictReader(open(p, encoding="utf-8")))) for p in crm_sheets) == sum(
        1 for a in plan if a["tab"].startswith("Abbott")
    )
    fault = res["hc_device_fault"]
    assert fault and fault["review_status"]["items"] == 60
    assert fault["review_status"]["decided"] + len(fault["review_status"]["disagreements"]) <= 60
    assert fault["stratified"]["n"] > 0 and 0 <= fault["weighted_all_incidents"] <= 1

    # the scorers accept what collect wrote
    cmd = [
        sys.executable,
        str(REVIEW / "hc_incidents_score.py"),
        "--key",
        str(review_copy / "hc_incidents_key.csv"),
    ]
    cmd += sum((["--sheet", str(p)] for p in hc_sheets), []) + ["--out", str(tmp_path / "hc.json")]
    assert subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True).returncode == 0
    p = subprocess.run([sys.executable, str(REVIEW / "score_open_payments.py"), str(review_copy / "open_payments.csv")],
                       cwd=ROOT, capture_output=True, text=True)  # fmt: skip
    assert p.returncode == 0, p.stderr
    cmd = [
        sys.executable,
        str(REVIEW / "crm_performance_review.py"),
        "score",
        "--key",
        str(review_copy / "crm_performance_key.csv"),
    ] + sum((["--sheet", str(p)] for p in crm_sheets), [])
    p = subprocess.run(cmd + ["--out", str(tmp_path / "crm.json")], cwd=ROOT, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert (tmp_path / "reports" / "team_review.md").exists()
    assert "hc device-fault label" in (tmp_path / "reports" / "team_review.md").read_text()
