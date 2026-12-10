"""device_cyber: parsers, matcher and the fetch -> transform -> validate contract on a tiny synthetic
raw folder (no network)."""

from __future__ import annotations

import csv
import importlib
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import pytest
from fixture_raw import write_raw

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "sources" / "device_cyber"
REVIEW = ROOT / "eval" / "review"
# device_cyber's scripts import each other by flat names that other sources also use (transform, iri,
# validate, fetch, common_args). Import ours with those names cleared from sys.modules, then put the
# previous entries and sys.path back, so test order never decides which `transform` a test gets.
FLAT = ("common_args", "iri", "csaf", "cwe", "linking", "frink", "fetch", "transform", "validate", "cq",
        "device_cyber_review")  # fmt: skip


@contextmanager
def isolated_imports(*paths: Path):
    saved = {n: sys.modules.pop(n) for n in FLAT if n in sys.modules}
    old_path = list(sys.path)
    sys.path[:0] = [str(p) for p in paths]
    try:
        yield importlib.import_module
    finally:
        sys.path[:] = old_path
        for n in FLAT:
            sys.modules.pop(n, None)
        sys.modules.update(saved)


with isolated_imports(SRC, REVIEW) as _imp:
    C, W, L, TR, R = (_imp(n) for n in ("csaf", "cwe", "linking", "transform", "device_cyber_review"))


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
        "DC_SAMPLE_REVIEW_FILE": str(tmp_path / "no_sample.csv"),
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
    # family conformance (kgctl): 0-1 score is matchScore, retrievedAt is xsd:date, void.ttl in family form
    from common.void import problems

    assert "/ns/confidence>" not in nt and "/ns/matchScore>" in nt
    ra = [ln for ln in nt.splitlines() if "/core/ns/retrievedAt>" in ln]
    assert ra and all(ln.endswith("XMLSchema#date> .") for ln in ra)
    assert problems((src / "out" / run.name / "void.ttl").read_text()) == []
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
    assert Path(TR.__file__).resolve() == SRC / "transform.py"
    out, run = tmp_path / "out", tmp_path / "run"
    TR.build(raw, out, run, reviews={})
    with open(run / "review_candidates.csv", newline="") as fh:
        first = next(csv.DictReader(fh))
    # verdicts come from a sample-style sheet (two reviewers + adjudication); unreviewed rows stay unreviewed
    sheet = tmp_path / "sample.csv"
    R.write(sheet, [{"item_id": first["item_id"], "verdict": "correct", "verdict_2": "wrong", "adjudicated": "wrong"}],
            R.SAMPLE_FIELDS)  # fmt: skip
    reviews = TR.load_reviews((tmp_path / "absent.csv", sheet))
    assert reviews == {first["item_id"]: "rejected"}
    TR.build(raw, out2 := tmp_path / "out2", tmp_path / "run2", reviews=reviews)
    nt = "".join(p.read_text() for p in out2.glob("*.nt"))
    assert nt.count('"rejected"') == 1 and '"unreviewed"' in nt and '"accepted"' not in nt


def test_resolve_verdict_same_in_transform_and_scorer():
    cases = [
        {"verdict": "correct"},
        {"verdict": "Wrong ", "verdict_2": ""},
        {"verdict": "correct", "verdict_2": "correct"},
        {"verdict": "correct", "verdict_2": "wrong"},
        {"verdict": "correct", "verdict_2": "wrong", "adjudicated": "correct"},
        {"verdict": "", "verdict_2": "unsure"},
        {},
    ]
    got = [R.resolve_verdict(c) for c in cases]
    assert got == [TR.resolve_verdict(c) for c in cases]
    assert got == ["correct", "wrong", "correct", "unsure", "correct", "unsure", ""]


def test_review_scorer(tmp_path, monkeypatch):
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


def _population(tmp_path, monkeypatch, n=120):
    for name in ("SHEET", "KEY", "SCORE", "SAMPLE", "SAMPLE_KEY", "SAMPLE_SCORE"):
        monkeypatch.setattr(R, name, tmp_path / f"{name.lower()}.csv")
    vendors = ["Big"] * 6 + ["V1", "V2", "V3", "V4"]  # one vendor holds 60% of candidates
    conf = [0.1, 0.3, 0.6, 0.9, 0.2, 0.55]
    rows = [{"item_id": f"i{i:03d}", "vendor": vendors[i % 10], "product": f"P{i}", "advisories": "A",
             "candidate_product_code": "FRN", "product_code_label": "Pump", "matched_gudid_brands": "B",
             "verdict": "", "reviewer": "", "notes": ""} for i in range(n)]  # fmt: skip
    key = [{"item_id": r["item_id"], "method": "brand-exact", "confidence": str(conf[i % 6]), "evidence": "e"}
           for i, r in enumerate(rows)]  # fmt: skip
    R.write(R.SHEET, rows, R.FIELDS)
    R.write(R.KEY, key, ["item_id", "method", "confidence", "evidence"])
    return rows, {k["item_id"]: float(k["confidence"]) for k in key}


def test_review_sample_is_stratified_blind_and_seeded(tmp_path, monkeypatch):
    rows, conf = _population(tmp_path, monkeypatch)
    res = R.sample(n=40, n_double=8, seed=7)
    first = R.SAMPLE.read_text()
    R.sample(n=40, n_double=8, seed=7, force=True)
    assert R.SAMPLE.read_text() == first  # same seed -> same sample
    sheet = R.read(R.SAMPLE)
    assert len(sheet) == 40 and sum(r["double_review"] == "yes" for r in sheet) == 8
    assert "confidence" not in sheet[0] and "method" not in sheet[0]  # blind
    assert set(res["per_band"]) == {"0.00-0.25", "0.25-0.50", "0.50-0.75", "0.75-1.00"}
    assert all(
        b["sample"] >= 5 for b in res["per_band"].values()
    )  # every band, incl. < 0.25 (in the graph, not counted)
    big = sum(r["vendor"] == "Big" for r in sheet)
    assert big < 0.6 * 40  # round-robin over vendors damps the dominant vendor
    key = R.read(R.SAMPLE_KEY)
    assert {k["item_id"] for k in key} == {r["item_id"] for r in sheet}
    assert all(0 < float(k["inclusion_prob"]) <= 1 for k in key)
    sheet[0]["verdict"] = "correct"
    R.write(R.SAMPLE, sheet, R.SAMPLE_FIELDS)
    with pytest.raises(SystemExit):
        R.sample(n=40, n_double=8, seed=7)  # never redraw over verdicts without --force


def test_review_sample_score_kappa_and_bands(tmp_path, monkeypatch):
    rows, conf = _population(tmp_path, monkeypatch)
    R.sample(n=40, n_double=10, seed=3)
    sheet = R.read(R.SAMPLE)
    for r in sheet:
        r["verdict"] = "correct" if conf[r["item_id"]] >= 0.5 else "wrong"
        if r["double_review"] == "yes":
            r["verdict_2"] = r["verdict"]
    dbl = [r for r in sheet if r["double_review"] == "yes"]
    dbl[0]["verdict_2"] = "wrong" if dbl[0]["verdict"] == "correct" else "correct"  # one disagreement
    R.write(R.SAMPLE, sheet, R.SAMPLE_FIELDS)
    s = R.score(sample=True)
    assert s["reviewed"] == 40 and s["unsure"] == 1 and s["agreement"]["n"] == 10
    assert s["agreement"]["disagreements_not_adjudicated"] == 1
    assert 0 < s["agreement"]["kappa"] < 1 and s["agreement"]["observed_agreement"] == 0.9
    bands = s["by_confidence_band"]
    assert bands["0.75-1.00"]["precision"] == 1.0 and bands["0.00-0.25"]["precision"] == 0.0
    lo, hi = s["overall"]["wilson95"]
    assert 0 < lo < s["overall"]["precision"] < hi < 1
    # verdicts above are "correct" exactly when confidence >= 0.5, so the D28 cut-off keeps only correct links
    est = s["population_estimate"]["confidence>=0.50 (used by category_year, D28)"]
    assert est["bands_without_verdicts"] == [] and est["estimate"] == 1.0
    old = s["population_estimate"]["confidence>=0.25 (category_year cut-off until D28)"]
    assert old["bands_without_verdicts"] == [] and 0 < old["estimate"] < 1
    assert R.SAMPLE_SCORE.exists()


def test_cohen_kappa_known_values():
    perfect = R.cohen_kappa([("correct", "correct"), ("wrong", "wrong")] * 5)
    assert perfect["kappa"] == 1.0
    # classic 2x2: 20 yes/yes, 5 yes/no, 10 no/yes, 15 no/no -> po 0.7, pe 0.5, kappa 0.4
    pairs = [("correct", "correct")] * 20 + [("correct", "wrong")] * 5 + [("wrong", "correct")] * 10
    pairs += [("wrong", "wrong")] * 15
    assert R.cohen_kappa(pairs)["kappa"] == 0.4
    assert R.cohen_kappa([])["kappa"] is None


def test_category_year_cutoff_050_accepted_counts_rejected_never(raw, tmp_path, monkeypatch):
    """D28: category_year counts a product -> product-code candidate when matchScore >= 0.50 or the link is
    accepted, never when rejected. A candidate below the cut-off stays in the graph with its matchScore."""
    assert TR.CATEGORY_YEAR_MIN_CONFIDENCE == Decimal("0.50")
    import dataclasses

    seen, orig_cy, orig_mp = {}, TR.category_year, TR.L.match_products

    def spy(advs, pc, reviews, kev):
        seen.update(advs=advs, pc=pc, kev=kev)
        return orig_cy(advs, pc, reviews, kev)

    monkeypatch.setattr(TR, "category_year", spy)
    TR.build(raw, tmp_path / "out", tmp_path / "run", reviews={})
    frn = next(c for c in seen["pc"] if c.target == "FRN")
    iid = TR.item_id(TR.I.product(*frn.source_key), TR.ref_product_code("FRN"))

    def codes(conf: str, reviews: dict | None = None) -> set[str]:
        c = dataclasses.replace(frn, confidence=Decimal(conf))
        return {r["product_code"] for r in orig_cy(seen["advs"], [c], reviews or {}, seen["kev"])}

    assert codes("0.50") == {"FRN"}  # the cut-off itself counts
    assert codes("0.49") == set() and codes("0.25") == set()  # the old 0.25-0.50 band no longer counts
    assert codes("0.30", {iid: "accepted"}) == {"FRN"}  # a reviewed link counts whatever its score
    assert codes("0.90", {iid: "rejected"}) == set()

    # end to end: the FRN candidate scored 0.30 is still a link in the graph, but FRN leaves category_year
    def low_frn(*a, **k):
        return [
            dataclasses.replace(c, confidence=Decimal("0.30")) if c.target == "FRN" else c
            for c in orig_mp(*a, **k)
        ]

    monkeypatch.setattr(TR.L, "match_products", low_frn)
    TR.build(raw, out := tmp_path / "out_low", tmp_path / "run_low", reviews={})
    nt = "".join(p.read_text() for p in out.glob("*.nt"))
    frn_iri = "<https://bmedesign.org/medical-device-kg/id/product-code/frn>"
    link = next(ln.split(" ", 1)[0] for ln in nt.splitlines() if ln.endswith(f"/ns/linkObject> {frn_iri} ."))
    score = f"{link} <https://bmedesign.org/device-cyber-kg/ns/matchScore> "
    assert any(
        ln.startswith(score) and Decimal(ln[len(score) :].split('"')[1]) == Decimal("0.30")
        for ln in nt.splitlines()
    )
    with open(out / "category_year.csv", newline="") as fh:
        cy = {r["product_code"] for r in csv.DictReader(fh)}
    assert "FRN" not in cy and "MHX" in cy
