"""Parsing rules (DECISIONS.md D2-D12) on hand-made values."""

from decimal import Decimal

import pytest
from op_fixtures import EXCEL, GTIN12, GTIN_OK, HIBCC, load_module, row

R = load_module("records")
I = load_module("iri")  # noqa: E741


@pytest.mark.parametrize(
    "raw,status,lookup",
    [
        (GTIN_OK, "gtin14", GTIN_OK),
        (f" {GTIN_OK} ", "gtin14", GTIN_OK),
        (GTIN12, "gtin_padded", "00" + GTIN12),
        ("5060116920314", "gtin_padded", "05060116920314"),
        (HIBCC, "non_gs1", HIBCC),
        ("+m32803140060", "non_gs1", HIBCC),
        (EXCEL, "excel_mangled", None),
        ("3.71E+11", "excel_mangled", None),
        ("643169845749.0", "excel_mangled", None),
        ("00643169845748", "bad_check_digit", None),
        ("101", "invalid", None),
        ("123456789012345", "invalid", None),
        ("N/A", "invalid", None),
        ("Catheter", "invalid", None),
        ("Temperature Management System", "invalid", None),
        ("", "missing", None),
        (None, "missing", None),
    ],
)
def test_classify_pdi(raw, status, lookup):
    r = R.classify_pdi(raw)
    assert (r.status, r.lookup_id) == (status, lookup)
    assert r.linkable == (lookup is not None)


def test_keep_columns_have_no_personal_data():
    assert not [c for c in R.KEEP_COLUMNS if c.startswith(R.FORBIDDEN_PREFIXES)]
    assert "Noncovered_Recipient_Entity_Name" not in R.KEEP_COLUMNS
    assert "Context_of_Research" not in R.KEEP_COLUMNS
    assert not any("NPI" in c or "Name_Suffix" in c or "Address" in c for c in R.KEEP_COLUMNS)


def test_parse_payment_device_row():
    p = R.parse_payment(
        row("1", 2023, "1500.10", [("Drug", "Pill", ""), ("Device", "Pacer  X", GTIN_OK)], nct=" nct01234567")
    )
    assert p.amount == Decimal("1500.10")
    assert p.nct == "NCT01234567"
    assert p.program_year == 2023 and p.payment_date.isoformat() == "2023-03-15"
    assert [m.slot for m in p.mentions] == [2]  # drug slot ignored, slot number preserved
    m = p.mentions[0]
    assert m.name == "Pacer X" and m.category == "CARDIOLOGY/VASCULAR DISEASES" and m.covered is True
    assert not any("Zzfake" in str(v) for v in vars(p).values())


def test_parse_payment_drug_only_is_dropped():
    assert R.parse_payment(row("2", 2023, "5", [("Drug", "Pill", ""), ("Biological", "Mab", "")])) is None


def test_invalid_nct_is_quarantined():
    p = R.parse_payment(row("3", 2023, "5", [("Device", "X", "")], nct="CIMRD003369"))
    assert p.nct is None and p.nct_raw == "CIMRD003369"
    # D28: manufacturer + hash of the original study text (case and spacing ignored), not the text
    assert R.study_key(p) == ("name", f"100000000001|{R.study_text_key('study  a')}")


def test_product_and_study_keys():
    p = R.parse_payment(
        row(
            "4",
            2023,
            "5",
            [
                ("Device", "Clinical Trial Product", ""),
                ("Device", "Pacer", GTIN_OK),
                ("Medical Supply", "Lead", EXCEL),
            ],
            nct="NCT01234567",
        )
    )
    keys = [R.product_key(m, p.manufacturer_id) for m in p.mentions]
    assert keys == [None, ("di", GTIN_OK), ("name", "100000000001|LEAD")]
    assert R.study_key(p) == ("nct", "NCT01234567")


def test_iris_are_deterministic_and_namespaced():
    base = "https://bmedesign.org/open-payments-kg/id/"
    assert str(I.payment("1000000001")) == base + "payment/1000000001"
    assert str(I.mention("1000000001", 2)) == base + "device-mention/1000000001/2"
    assert str(I.study("nct", "NCT01234567")) == base + "study/nct/nct01234567"
    salt = b"test-salt-test-salt-test-salt-test"
    assert (
        I.study("name", "m|A", salt=salt)
        == I.study("name", "m|A", salt=salt)
        != I.study("name", "m|B", salt=salt)
    )
    assert str(I.product("di", GTIN_OK)) == base + f"product/di/{GTIN_OK}"
    with pytest.raises(ValueError):
        I.payment("")


def test_npi_shaped_free_text_is_blanked():
    assert R.looks_like_npi("1194836676")  # valid NPI check digit (seen as a study name in PY2021-25)
    assert not R.looks_like_npi("1194836677") and not R.looks_like_npi("0643169845")
    p = R.parse_payment(row("5", 2023, "5", [("Device", "1194836676", "")], study="1194836676"))
    assert p.study_name == "" and p.mentions[0].name == ""
    assert R.study_key(p) is None
