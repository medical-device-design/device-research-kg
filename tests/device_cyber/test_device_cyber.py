"""device_cyber: parsers, matcher and the fetch -> transform -> validate contract on a tiny synthetic
raw folder (no network)."""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fixture_raw import write_raw

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "sources" / "device_cyber"
sys.path.insert(0, str(SRC))

import csaf as C  # noqa: E402
import cwe as W  # noqa: E402
import linking as L  # noqa: E402


@pytest.fixture(scope="module")
def raw(tmp_path_factory) -> Path:
    return write_raw(tmp_path_factory.mktemp("dc") / "raw")


# --- parsers ----------------------------------------------------------------------------------
def test_csaf_parse(raw):
    advs = C.load_dir(raw / "csaf")
    assert [a.id for a in advs] == ["ICSMA-24-001-01", "ICSMA-25-010-01"]
    a = advs[0]
    assert a.year == 2024 and len(a.revisions) == 2 and a.url.endswith("icsma-24-001-01")
    assert [(p.vendor, p.product, p.version) for p in a.products][0] == (
        "Acme Medical",
        "Acme Infusion Pump 9000",
        "<=2.1",
    )
    v = a.vulnerabilities[0]
    assert v.cve == "CVE-2024-0001" and v.cwe_id == "CWE-798" and v.scores[0].base_score == Decimal("9.8")
    assert [r.category for r in v.remediations] == ["vendor_fix", "mitigation"]
    assert C.all_cves(advs) == ["CVE-2024-0001", "CVE-2024-0002"]


def test_cwe_closure(raw):
    cat, version = W.parse_catalog(raw / "cwe" / "cwec_latest.xml.zip")
    assert version == "9.9" and cat["CWE-798"].parents == ["CWE-1391"]
    assert cat["CWE-798"].mitigations == [("Architecture and Design", "Store credentials outside the code.")]
    keep, missing = W.closure(cat, {"CWE-259", "CWE-9999"})
    assert keep == {"CWE-259", "CWE-798", "CWE-1391", "CWE-284"} and missing == {"CWE-9999"}


# --- matcher ----------------------------------------------------------------------------------
def test_vendor_aliases_and_company_matching():
    assert L.canonical_vendors("Phillips") == ["Philips"]
    assert L.canonical_vendors("Silex Technology and GE Healthcare") == ["Silex Technology", "GE Healthcare"]
    assert L.company_matches("Baxter", "BAXTER HEALTHCARE CORPORATION")
    assert L.company_matches("BD", "CAREFUSION 303, INC.")
    assert not L.company_matches("ZOLL", "Zoll-Dental")  # curated exclusion
    assert not L.company_matches("Baxter", "BAXTERIA LABS")  # token boundary


def test_brand_methods():
    vt = L.tokens("Acme Medical")
    pt = L.tokens("Acme Infusion Pump 9000", vt)
    assert (
        L._brand_method(pt, L.norm("Acme Infusion Pump 9000"), "Acme® Infusion Pump 9000", vt)
        == "brand-exact"
    )
    assert (
        L._brand_method(L.tokens("Spectrum"), "spectrum", "SIGMA Spectrum Infusion Pump", set())
        == "brand-containment"
    )
    assert (
        L._brand_method(
            L.tokens("Alaris 8015 PC unit"), "alaris 8015 pc unit", "Alaris PCU Model 8015", set()
        )
        == "brand-overlap"
    )
    assert (
        L._brand_method(L.tokens("Medfusion 4000 Wireless Syringe Pump"), "x", "Medfusion", set())
        == "brand-in-product"
    )
    assert L._brand_method(L.tokens("Optima CT580"), "optima ct580", "Revolution", set()) is None


def test_match_products_confidence_is_weight_times_share():
    brands = [
        {"company": "A INC", "brand": "Pump X", "code": "FRN", "n": "4"},
        {"company": "A INC", "brand": "Pump X", "code": "PHC", "n": "4"},  # dual-coded: both codes on all 4
        {"company": "A INC", "brand": "Pump X", "code": "MRZ", "n": "1"},
    ]
    out = L.match_products(
        [("A", "Pump X")], {"A": {"A INC"}}, brands, {"FRN": "Pump, Infusion"}, {("A INC", "Pump X"): 4}
    )
    conf = {c.target: c.confidence for c in out}
    assert conf == {"FRN": Decimal("0.90"), "PHC": Decimal("0.90"), "MRZ": Decimal("0.23")}
    assert all(c.method == "brand-exact" for c in out)


def test_code_label_keyword_fallback():
    out = L.match_products(
        [("B", "Super Infusion Pump")],
        {},
        [],
        {"FRN": "Pump, Infusion", "MHX": "Monitor, Physiological, Patient"},
    )
    assert [(c.target, c.method) for c in out] == [("FRN", "code-label-keyword")]


# --- contract: fetch (offline copy) -> transform -> validate -----------------------------------
def _run(script, run_dir, env, mode="full"):
    args = [sys.executable, str(SRC / script), "--run-dir", str(run_dir), "--mode", mode]
    return subprocess.run(args, capture_output=True, text=True, env=env, cwd=ROOT)


def test_contract_end_to_end(raw, tmp_path):
    expected = tmp_path / "expected.json"
    names = [p.stem for p in (SRC / "queries").glob("q*.rq")]
    expected.write_text(
        json.dumps({n: ({"endpoint_only": True} if n.startswith("q04") else {"min_rows": 0}) for n in names})
    )
    review = tmp_path / "no_review.csv"
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT),
        "DC_OFFLINE_DIR": str(raw),
        "DC_OFFLINE": "1",
        "DC_QUERIES_EXPECTED": str(expected),
        "DC_REVIEW_FILE": str(review),
    }
    src = tmp_path / "device_cyber"
    run = src / "runs" / "20261208T000000Z"
    for script in ("fetch.py", "eda/run_eda.py", "transform.py", "validate.py"):
        r = _run(script, run, env)
        assert r.returncode == 0, script + r.stdout + r.stderr
    val = json.loads((run / "validation.json").read_text())
    assert val["passed"] is True, json.dumps(val["steps"], indent=1)[:4000]
    rec = next(c for c in val["steps"]["reconciliation"]["checks"])
    got = {r["metric"]: (r["expected"], r["actual"]) for r in rec["rows"]}
    assert got["advisories"] == (2, 2) and got["distinct_cves"] == (2, 2) and got["remediations"] == (4, 4)
    assert got["kev_cves"] == (1, 1) and got["cves_in_nvd"] == (1, 1)
    guards = next(c for c in val["steps"]["connections"]["checks"] if c["name"].startswith("guard"))
    assert all(v == 0 for v in guards["results"].values())
    nt = "".join(p.read_text() for p in (src / "out" / run.name).glob("*.nt"))
    assert "support@acme-medical.com" not in nt and "[e-mail removed]" in nt
    assert "owl#sameAs" not in nt
    assert "<https://bmedesign.org/device-cyber-kg/id/vendor/philips>" in nt  # Phillips -> Philips
    # candidate links + review sheet + category x year table
    with open(run / "review_candidates.csv", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert {(r["product"], r["candidate_product_code"]) for r in rows} >= {("Acme Infusion Pump 9000", "FRN")}
    assert all(r["verdict"] == "" for r in rows)
    with open(src / "out" / run.name / "category_year.csv", newline="") as fh:
        cy = list(csv.DictReader(fh))
    frn = {r["year"]: r for r in cy if r["product_code"] == "FRN"}
    assert (
        frn["2024"]["advisories"] == "1" and frn["2024"]["cves"] == "1" and frn["2024"]["max_cvss"] == "9.8"
    )
    assert frn["2023"]["advisories"] == "0"  # observed zero for a covered code
    assert not any(r["product_code"] == "NSX" for r in cy)  # never linked -> absent (not covered)
    # update run on the same commit -> nothing new
    from common.manifest import commit_cursor

    commit_cursor(src)
    r = _run("fetch.py", src / "runs" / "20261208T010000Z", env, mode="update")
    assert r.returncode == 3, r.stdout + r.stderr


def test_review_verdicts_flow_into_graph(raw, tmp_path):
    sys.path.insert(0, str(ROOT))
    import transform as TR

    out, run = tmp_path / "out", tmp_path / "run"
    TR.build(raw, out, run, reviews={})
    with open(run / "review_candidates.csv", newline="") as fh:
        first = next(csv.DictReader(fh))
    TR.build(raw, out2 := tmp_path / "out2", tmp_path / "run2", reviews={first["item_id"]: "rejected"})
    nt = "".join(p.read_text() for p in out2.glob("*.nt"))
    assert '"rejected"' in nt


def test_review_scorer(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "eval" / "review"))
    import device_cyber_review as R

    monkeypatch.setattr(R, "SHEET", tmp_path / "s.csv")
    monkeypatch.setattr(R, "KEY", tmp_path / "k.csv")
    monkeypatch.setattr(R, "SCORE", tmp_path / "score.json")
    cand, key = tmp_path / "c.csv", tmp_path / "key.csv"
    rows = [
        {"item_id": f"i{i}", "vendor": "V", "product": f"P{i}", "advisories": "A", "candidate_product_code": "FRN",
         "product_code_label": "Pump", "matched_gudid_brands": "", "verdict": "", "reviewer": "", "notes": ""}
        for i in range(4)
    ]  # fmt: skip
    R.write(cand, rows, R.FIELDS)
    R.write(key, [{"item_id": f"i{i}", "method": "brand-exact" if i < 2 else "brand-overlap",
                   "confidence": "0.9" if i < 2 else "0.3", "evidence": ""} for i in range(4)],
            ["item_id", "method", "confidence", "evidence"])  # fmt: skip
    assert R.merge(cand, key)["rows"] == 4
    sheet = R.read(R.SHEET)
    for r, v in zip(sheet, ["correct", "correct", "wrong", "unsure"], strict=True):
        r["verdict"] = v
    R.write(R.SHEET, sheet, R.FIELDS)
    assert R.merge(cand, key)["verdicts_kept"] == 4  # re-merge keeps verdicts
    s = R.score()
    assert s["overall"]["n"] == 3 and s["overall"]["correct"] == 2 and s["unsure"] == 1
    assert s["by_method"]["brand-exact"]["precision"] == 1.0
    assert s["if_threshold"][">=0.5"]["n"] == 2
    lo, hi = s["overall"]["wilson95"]
    assert 0 < lo < 2 / 3 < hi < 1
