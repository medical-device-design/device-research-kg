"""Regression set for the device_cyber name matcher (linking.py): known TRUE and FALSE vendor -> GUDID
company pairs and product -> product-code pairs, using company strings as they appear in GUDID (FRINK).
A change to aliases, prefixes or tokenisation that breaks one of these must be a deliberate decision."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "sources" / "device_cyber"
_spec = importlib.util.spec_from_file_location("device_cyber_linking", SRC / "linking.py")
L = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = L  # unique name: no clash with other sources' modules
_spec.loader.exec_module(L)

# (vendor as CISA writes it, GUDID companyName) that MUST match
TRUE_VENDOR_PAIRS = [
    ("BD", "BECTON, DICKINSON AND COMPANY"),
    ("BD", "CAREFUSION 303, INC."),  # acquisition: Alaris / Pyxis are labelled CareFusion
    ("BD", "Carefusion Corporation"),
    ("Smiths Medical", "ICU MEDICAL, INC."),  # acquisition (2022)
    ("Medtronic", "Covidien LP"),  # acquisition: Puritan Bennett, Valleylab, Nellcor
    ("Medtronic", "MEDTRONIC MINIMED, INC."),
    ("Hillrom", "WELCH ALLYN, INC."),  # acquisition: Connex, Spot monitors
    ("Hillrom", "HILL-ROM, INC."),
    ("ZOLL", "Zoll Medical Corporation"),
    ("ZOLL", "Zoll Circulation, Inc."),
    ("ZOLL", "ZOLL MANUFACTURING CORPORATION"),
    ("GE Healthcare", "Datex-Ohmeda, Inc."),
    ("Phillips", "PHILIPS ELECTRONICS NORTH AMERICA CORPORATION"),  # CSAF typo -> Philips
    ("B. Braun Medical Inc.", "B. BRAUN MEDICAL INC."),
    ("St. Jude Medical", "ST. JUDE MEDICAL, INC."),
    ("Contec Health", "Contec Medical Systems Co., Ltd."),
]
# (vendor, GUDID companyName) that MUST NOT match: unrelated firms sharing a name prefix.
# Zoll-Dental and Phillips-Medisize A/S are real GUDID labelers; the others are realistic decoys.
FALSE_VENDOR_PAIRS = [
    ("ZOLL", "Zoll-Dental"),  # dental supplier, unrelated to ZOLL Medical
    ("Philips", "Phillips-Medisize A/S"),  # contract manufacturer, not Philips
    ("Smiths Medical", "Smiths Detection Inc."),
    ("Siemens", "Siemens Energy, Inc."),
    ("Medtronic", "Medtronix Inc"),
    ("BD", "BDI Pharma"),
    ("GE Healthcare", "GE Lighting"),
    # Known limitation, kept visible: single-word prefixes (baxter, philips, natus, abbott, fujifilm) accept
    # any company starting with that word. On the real snapshot (12,271 GUDID names) every such match is
    # the same corporate family, so no false link exists today; a new namesake labeler would need an alias.
    pytest.param("Baxter", "Baxter Planning Systems",
                 marks=pytest.mark.xfail(strict=True, reason="single-word prefix 'baxter' (known limitation)")),
]  # fmt: skip
# software components / OS / EHR / open-source DICOM toolkits: no FDA link even if a namesake exists
SOFTWARE_ONLY = [
    ("OFFIS", "OFFIS e.V."),
    ("Orthanc", "Orthanc Inc."),
    ("pydicom", "pydicom"),
    ("Wind River", "Wind River Systems, Inc."),
    ("Green Hills Software", "Green Hills Software LLC"),
    ("IP Infusion", "IP Infusion Inc."),
    ("InterSystems Corporation", "InterSystems Corporation"),
    ("NextGen Healthcare", "NextGen Healthcare, Inc."),
]


def _companies(*names):
    return [
        {"company": n, "labeler": f"https://example.org/labeler/{i:09d}", "n": "10"}
        for i, n in enumerate(names)
    ]


def _vendor_targets(vendor, company):
    return {c.extra["raw_vendor"] for c in L.match_vendors([vendor], _companies(company))}


@pytest.mark.parametrize("vendor,company", TRUE_VENDOR_PAIRS)
def test_true_vendor_pairs_match(vendor, company):
    assert _vendor_targets(vendor, company) == {vendor}


@pytest.mark.parametrize("vendor,company", FALSE_VENDOR_PAIRS)
def test_false_vendor_pairs_do_not_match(vendor, company):
    assert _vendor_targets(vendor, company) == set()


@pytest.mark.parametrize("vendor,company", SOFTWARE_ONLY)
def test_software_only_vendors_get_no_labeler(vendor, company):
    assert vendor in L.NO_DEVICE_VENDORS
    assert _vendor_targets(vendor, company) == set()


def _vendor_companies(vendor, companies):
    out = {}
    for c in L.match_vendors([vendor], _companies(*companies)):
        out.setdefault(c.source_key[0], set()).update(c.extra["companies"])
    return out


def _brands(*rows):
    return [{"company": c, "brand": b, "code": code, "n": "5"} for c, b, code in rows]


LABELS = {"FRN": "Pump, Infusion", "MKJ": "Automated External Defibrillators (Non-Wearable)",
          "CBK": "Ventilator, Continuous, Facility Use", "EJL": "Unit, Operative Dental",
          "LLZ": "System, Image Processing, Radiological", "MHX": "Monitor, Physiological, Patient"}  # fmt: skip

# (canonical vendor, product, GUDID companies, brand rows, expected {code}, forbidden {code})
PRODUCT_CASES = [
    ("ZOLL", "X Series", ["Zoll Medical Corporation", "Zoll-Dental"],
     [("Zoll Medical Corporation", "X Series", "MKJ"), ("Zoll-Dental", "X Series", "EJL")], {"MKJ"}, {"EJL"}),
    ("BD", "Alaris PC Unit", ["CAREFUSION 303, INC."], [("CAREFUSION 303, INC.", "Alaris PC Unit", "FRN")],
     {"FRN"}, set()),
    ("Smiths Medical", "Medfusion 4000", ["ICU MEDICAL, INC."], [("ICU MEDICAL, INC.", "Medfusion 4000", "FRN")],
     {"FRN"}, set()),
    ("Medtronic", "Puritan Bennett 980", ["Covidien LP"], [("Covidien LP", "Puritan Bennett 980", "CBK")],
     {"CBK"}, set()),
    ("Hillrom", "Welch Allyn Connex Spot Monitor", ["WELCH ALLYN, INC."],
     [("WELCH ALLYN, INC.", "Connex Spot Monitor", "MHX")], {"MHX"}, set()),
    # software-only: namesake company and brand exist, short label words in the name -> still nothing
    ("Orthanc", "Orthanc Server", ["Orthanc Inc."], [("Orthanc Inc.", "Orthanc Server", "LLZ")], set(), {"LLZ"}),
    ("IP Infusion", "ZebOS Infusion Pump Network Stack", ["IP Infusion Inc."],
     [("IP Infusion Inc.", "ZebOS", "FRN")], set(), {"FRN"}),
]  # fmt: skip


@pytest.mark.parametrize("vendor,prod,companies,brand_rows,expected,forbidden", PRODUCT_CASES,
                         ids=[f"{c[0]}:{c[1]}" for c in PRODUCT_CASES])  # fmt: skip
def test_product_code_pairs(vendor, prod, companies, brand_rows, expected, forbidden):
    vc = _vendor_companies(vendor, companies)
    got = {c.target for c in L.match_products([(vendor, prod)], vc, _brands(*brand_rows), LABELS)}
    assert expected <= got, got
    assert not (forbidden & got), got
    devices = [{"company": c, "brand": b, "di": f"https://example.org/udi/{i}", "device": f"https://example.org/d/{i}",
                "codes": code} for i, (c, b, code) in enumerate(brand_rows)]  # fmt: skip
    if vendor in L.NO_DEVICE_VENDORS:
        assert L.device_candidates([(vendor, prod)], vc, devices) == []
