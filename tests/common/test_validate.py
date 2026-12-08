import json
import shutil

import pytest
from rdflib import Graph

from common import validate as v
from common.ids import is_valid_gtin


def test_wilson_ci_known_values():
    lo, hi = v.wilson_ci(81, 100)
    assert round(lo, 3) == 0.722 and round(hi, 3) == 0.875
    assert v.wilson_ci(0, 0) == (0.0, 1.0)
    lo, hi = v.wilson_ci(10, 10)
    assert hi == pytest.approx(1.0) and round(lo, 3) == 0.722
    with pytest.raises(ValueError):
        v.wilson_ci(11, 10)
    s = v.precision_summary(45, 50)
    assert s["precision"] == 0.9 and s["wilson95_low"] < 0.9 < s["wilson95_high"]


def test_reconcile():
    assert v.reconcile({"rows": 10, "usd": 100.5}, {"rows": 10, "usd": 100.5})["ok"]
    r = v.reconcile({"rows": 10}, {"rows": 9, "extra": 1})
    assert not r["ok"] and len(r["rows"]) == 2
    assert v.reconcile({"usd": 100.0}, {"usd": 100.001}, abs_tol=0.01)["ok"]


def test_id_validity():
    r = v.id_validity(["4006381333931", "4006381333932", "", None], is_valid_gtin)
    assert r["checked"] == 2 and r["valid"] == 1 and r["empty"] == 2 and r["valid_rate"] == 0.5


def test_resolution_rate():
    known = {"a", "b"}
    r = v.resolution_rate(["a", "b", "c", "a", ""], lambda batch: known & set(batch), batch=2)
    assert r == {"distinct": 3, "resolved": 2, "rate": 2 / 3, "unresolved_examples": ["c"]}


def _nt(fixtures_dir, tmp_path):
    out = tmp_path / "sample.nt"
    Graph().parse(fixtures_dir / "common" / "sample.ttl").serialize(out, format="nt")
    return out


def test_vocabulary_check(fixtures_dir, tmp_path):
    nt = _nt(fixtures_dir, tmp_path)
    r = v.vocabulary_check([nt], [fixtures_dir / "common" / "ontology.ttl"])
    assert r["ok"], r
    with open(nt, "a") as fh:
        fh.write('<https://x.org/a> <https://bmedesign.org/test-kg/ns/undeclared> "x" .\n')
    r = v.vocabulary_check([nt], [fixtures_dir / "common" / "ontology.ttl"])
    assert not r["ok"] and r["undeclared"] == ["https://bmedesign.org/test-kg/ns/undeclared"]


def test_shacl(fixtures_dir, tmp_path):
    nt = _nt(fixtures_dir, tmp_path)
    shapes = fixtures_dir / "common" / "shapes.ttl"
    assert v.shacl_validate([nt], shapes)["ok"]
    with open(nt, "a") as fh:
        fh.write(
            '<https://bmedesign.org/test-kg/id/widget/w1> <http://www.w3.org/2000/01/rdf-schema#label> "dup" .\n'
        )
    r = v.shacl_validate([nt], shapes)
    assert not r["ok"] and r["violations"] == 1


def test_guards_on_rdflib(fixtures_dir):
    g = Graph().parse(fixtures_dir / "common" / "sample.ttl")

    def count(q):
        return int(next(iter(g.query(q)))[0])

    assert v.run_guard_queries(v.STANDARD_GUARDS, count)["ok"]
    g.parse(data='<https://x.org/a> <https://x.org/p> "a.b@example.com" .', format="nt")
    r = v.run_guard_queries(v.STANDARD_GUARDS, count)
    assert not r["ok"] and r["results"]["email_literals"] == 1


def test_report_gate(tmp_path):
    rep = v.ValidationReport("open_payments", "20261208T000000Z")
    assert not rep.passed  # steps 1-4 pending
    for step in (1, 2, 3, 4):
        rep.check(step, f"s{step}", True)
    rep.check(5, "spot-check", None)
    assert rep.passed
    rep.check(2, "warn-only", False, required=False)
    assert rep.passed and rep.data["steps"]["identifiers"]["status"] == "warn"
    rep.check(3, "rows", False, expected=10, actual=9)
    assert not rep.passed
    rep.interpret(["counts reconcile"], ["whether incidents are caused by the device"])
    data = json.loads(rep.save(tmp_path).read_text())
    assert data["passed"] is False and data["steps"]["reconciliation"]["status"] == "fail"
    assert data["does_not_tell_us"]


@pytest.mark.skipif(not v.jena_tool("riot"), reason="Jena riot not installed")
def test_riot(fixtures_dir, tmp_path):
    nt = _nt(fixtures_dir, tmp_path)
    assert v.riot_validate([nt])["ok"]
    bad = tmp_path / "bad.nt"
    bad.write_text("<a> <b> .\n")
    assert v.riot_validate([bad])["ok"] is False


def test_riot_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(v, "jena_tool", lambda name: None)
    assert v.riot_validate([tmp_path / "x.nt"])["ok"] is None
    assert shutil.which  # keep import used
