"""Unit tests for the independent-audit follow-ups: collision-proof product IRIs and the validate gates
(no silent skips in production, count floors). The end-to-end mutation tests are in
test_validator_mutations.py."""

from __future__ import annotations

import importlib.util
import sys
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "sources" / "device_cyber"


def _load(name: str, file: str):
    """Load a device_cyber module under a unique name (flat module names collide across sources)."""
    sys.path.insert(0, str(SRC))
    try:
        spec = importlib.util.spec_from_file_location(name, SRC / file)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(SRC))


I = _load("device_cyber_iri_audit", "iri.py")  # noqa: E741


@pytest.fixture(autouse=True)
def _clear_registry():
    I.register_products([])
    yield
    I.register_products([])


def test_plus_model_gets_its_own_product():
    I.register_products([("GE Healthcare", "Discovery XR656"), ("GE Healthcare", "Discovery XR656+")])
    a, b = I.product("GE Healthcare", "Discovery XR656"), I.product("GE Healthcare", "Discovery XR656+")
    assert a != b
    assert str(a).endswith("/product/ge_healthcare/discovery_xr656")  # unchanged IRI for the plain model
    assert str(b).endswith("/product/ge_healthcare/discovery_xr656_plus")


def test_spelling_variants_still_merge():
    pairs = [("Baxter", "Battery pack SP with WiFi"), ("Baxter", "Battery pack SP with WIFI")]
    I.register_products(pairs)
    assert I.product(*pairs[0]) == I.product(*pairs[1])


def test_non_colliding_plus_names_keep_their_iri():
    """Products whose slug nobody else shares keep the plain slug, so existing link item ids never move."""
    I.register_products([("Fresenius Kabi", "Agilia Link+"), ("GE Healthcare", "Discovery XR656")])
    assert str(I.product("Fresenius Kabi", "Agilia Link+")).endswith("/fresenius_kabi/agilia_link")


def test_plus_joins_the_spelled_out_product():
    """Real case: 'Discovery XR656 Plus' (ICSMA-18-037-02) is written 'Discovery XR656+' in ICSMA-20-343-01."""
    names = ["Discovery XR656", "Discovery XR656 Plus", "Discovery XR656+"]
    I.register_products([("GE Healthcare", n) for n in names])
    a, b, c = (I.product("GE Healthcare", n) for n in names)
    assert a != b and b == c
    assert str(b).endswith("/discovery_xr656_plus")


def test_encoded_key_taken_by_another_product_gets_a_hash():
    """'A+B' encodes to a_plus_b; 'A plus B+' (a different name, read 'A plus B plus') already owns
    a_plus_b, so 'A+B' gets a hash suffix instead of joining it."""
    names = ["A+B", "A B", "A plus B+"]
    I.register_products([("V", n) for n in names])
    keys = [I.product_key("V", n) for n in names]
    assert len(set(keys)) == 3
    assert keys[2] == "a_plus_b" and keys[0].startswith("a_plus_b_")


def test_name_signature():
    assert I.name_signature("Discovery XR656+") != I.name_signature("Discovery XR656")
    assert I.name_signature("Discovery XR656+") == I.name_signature("Discovery XR656 Plus")
    assert I.name_signature("Alaris™ PC") == I.name_signature("alaris pc")


V = None


def _validate_mod():
    global V
    if V is None:
        sys.path.insert(0, str(ROOT))
        V = _load("device_cyber_validate_audit", "validate.py")
    return V


def _report(checks):
    v = _validate_mod()
    rep = v.DcReport("device_cyber", "t")
    for step, name, ok, required in checks:
        rep.check(step, name, ok, required=required)
    return rep


def test_required_skip_fails_in_production():
    v = _validate_mod()
    rep = _report(
        [
            (1, "riot --validate", None, True),
            (4, "linked product-code IRIs exist on FRINK (live)", None, True),
        ]
    )
    assert len(v.unexpected_skips(rep, offline=False)) == 2
    assert v.unexpected_skips(rep, offline=True) == []


def test_offline_allows_only_the_listed_skips():
    v = _validate_mod()
    rep = _report([(3, "some reconciliation", None, True), (4, "optional thing", None, False)])
    assert v.unexpected_skips(rep, offline=True) == [
        "reconciliation: some reconciliation",
        "connections: optional thing",
    ]


def test_skips_in_steps_5_and_6_fail_the_gate():
    """PR #18 review D2: a skipped review or competency query is not a pass."""
    v = _validate_mod()
    rep = _report([(5, "review", None, False), (6, "q07_critical_without_vendor_fix", None, True)])
    assert v.unexpected_skips(rep, offline=False) == [
        "human_spot_check: review",
        "competency_queries: q07_critical_without_vendor_fix",
    ]
    assert v.unexpected_skips(rep, offline=True) == v.unexpected_skips(rep, offline=False)


def test_pending_is_reported_not_counted_as_pass():
    v = _validate_mod()
    rep = _report([(6, "q01", True, True), (6, "q02", True, True)])
    rep.pending(5, "candidates reviewed", reason="team review not done yet")
    rep.pending(6, "q04_product_codes_cyber_and_recalls", reason="runs on :3040")
    assert v.unexpected_skips(rep, offline=False) == []
    assert rep.tally() == {"pass": 2, "pending": 2}
    assert rep.pending_names() == ["candidates reviewed", "q04_product_codes_cyber_and_recalls"]
    assert rep.data["steps"]["human_spot_check"]["status"] == "pending"
    assert rep.data["steps"]["competency_queries"]["status"] == "pass"  # 2 passed + 1 pending
    rep.check(6, "q03", False, required=True)
    assert rep.data["steps"]["competency_queries"]["status"] == "fail" and not rep.passed


def test_floor():
    v = _validate_mod()
    prev = {"CPE 2.3 match strings": {"checked": 2091}}
    assert v.floor(prev, "CPE 2.3 match strings", "checked") == 1881
    assert v.floor({}, "CPE 2.3 match strings", "checked") == 1


def test_category_year_floor_restarts_when_the_cutoff_changes():
    """D28: the 90% row floor holds between runs with the same cut-off (fails on: 1,045 rows after 1,276 at the same
    cut-off) and restarts at 1 when the cut-off changed or the previous run did not record one (pre-D28 runs)."""
    v = _validate_mod()
    name = v.CATEGORY_YEAR_CHECK
    same = {name: {"rows_csv": 1276, "min_confidence": "0.50"}}
    assert v.category_year_floor(same, Decimal("0.50")) == 1148 > 1045  # a 1,045-row build would fail
    assert v.category_year_floor({name: {"rows_csv": 1276, "min_confidence": "0.25"}}, Decimal("0.50")) == 1
    assert v.category_year_floor({name: {"rows_csv": 1276}}, Decimal("0.50")) == 1  # pre-D28 run
    assert v.category_year_floor({}, Decimal("0.50")) == 1
