from datetime import date

import pytest

from common import ids


@pytest.mark.parametrize(
    "code",
    [
        "00889842000123"[:-1] + str(ids.gtin_check_digit("0088984200012")),
        "4006381333931",
        "036000291452",
        "96385074",
        "10614141000415",
    ],
)
def test_valid_gtins(code):
    assert ids.is_valid_gtin(code)


@pytest.mark.parametrize("code", ["4006381333932", "abc", "", "123", "400638133393100"])
def test_invalid_gtins(code):
    assert not ids.is_valid_gtin(code)


def test_check_digit_known():
    assert ids.gtin_check_digit("400638133393") == 1
    assert ids.gtin_check_digit("1061414100041") == 5
    with pytest.raises(ValueError):
        ids.gtin_check_digit("12a")


def test_normalize_gtin14():
    assert ids.normalize_gtin14("036000291452") == "00036000291452"
    assert ids.normalize_gtin14(" 4006381333931 ") == "04006381333931"
    assert ids.normalize_gtin14("4006381333932") is None
    assert ids.normalize_gtin14("4006381333932", require_check_digit=False) == "04006381333932"
    assert ids.normalize_gtin14("3.71E+11") is None
    assert ids.normalize_gtin14("") is None


@pytest.mark.parametrize("v", ["3.71E+11", "7.6E+13", "1E+12", "8.88E-05", " 3,71E+11 "])
def test_excel_mangled(v):
    assert ids.is_excel_mangled(v)


@pytest.mark.parametrize("v", ["00371000000000", "K033394", "", None, "E12"])
def test_not_excel_mangled(v):
    assert not ids.is_excel_mangled(v)


def test_nct():
    assert ids.is_nct("NCT01234567")
    assert not ids.is_nct("NCT1234567")
    assert ids.normalize_nct(" nct 01234567 ") == "NCT01234567"
    assert ids.normalize_nct("N/A") is None


def test_cve_cwe():
    assert ids.is_cve("CVE-2024-12345") and ids.is_cve("CVE-1999-0001")
    assert not ids.is_cve("CVE-24-1234") and not ids.is_cve("cve-2024-1234")
    assert ids.is_cwe("CWE-79") and not ids.is_cwe("CWE79")
    assert ids.normalize_cwe(79) == "CWE-79"
    assert ids.normalize_cwe("cwe-787") == "CWE-787"
    assert ids.normalize_cwe("NVD-CWE-noinfo") is None


def test_product_code():
    assert ids.is_product_code("DXY")
    assert not ids.is_product_code("dxy") and not ids.is_product_code("84QKQ")


def test_parse_date():
    assert ids.parse_date("2024-03-05") == date(2024, 3, 5)
    assert ids.parse_date("2024-03-05T10:00:00") == date(2024, 3, 5)
    assert ids.parse_date("03/05/2024") == date(2024, 3, 5)
    assert ids.parse_date("20240305") == date(2024, 3, 5)
    assert ids.parse_date("2024-13-05") is None
    assert ids.parse_date("") is None
