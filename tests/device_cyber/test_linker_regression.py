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


# A compound vendor string: each product is paired only with its own vendor(s) (D25). Before, every product of
# ICSMA-19-274-01 was paired with all five names (itron/vxworks, enea/vxworks, ...).
URGENT11 = "ENEA, Green Hills Software, ITRON, IP Infusion, and Wind River"
COMPOUND_CASES = [
    (URGENT11, "VxWorks", ["Wind River"]),
    (URGENT11, "VxWorks under CURRENT support (6.9.4.11, Vx7 SR540, Vx7 SR610)", ["Wind River"]),
    (URGENT11, "VxWorks bootrom network stack", ["Wind River"]),
    (URGENT11, "Ipnet TCP/IP Stack", ["Wind River"]),
    (URGENT11, "Advanced Networking Technology (ANT)", ["Wind River"]),
    (URGENT11, "OSE", ["ENEA"]),
    (URGENT11, "INTEGRITY RTOS", ["Green Hills Software"]),
    (URGENT11, "Some other stack", []),  # no vendor guessed (ITRON is a specification)
    ("Silex Technology and GE Healthcare", "SX-500", ["Silex Technology"]),
    ("Silex Technology and GE Healthcare", "SD-320AN", ["Silex Technology"]),
    ("Silex Technology and GE Healthcare", "GEH-500", ["GE Healthcare", "Silex Technology"]),
    ("BMC Medical, 3B Medical", "Luna CPAP Machine", ["BMC Medical", "3B Medical"]),  # both apply
    ("Phillips", "IntelliVue", ["Philips"]),  # a single-vendor string is unchanged
]  # fmt: skip


@pytest.mark.parametrize("raw_vendor,product,expected", COMPOUND_CASES)
def test_compound_vendor_pairs_each_product_with_its_own_vendor(raw_vendor, product, expected):
    assert L.product_vendors(raw_vendor, product) == expected


def test_itron_is_not_a_device_vendor():
    assert "ITRON" in L.NO_DEVICE_VENDORS
    assert not any("ITRON" in L.product_vendors(URGENT11, p) for _, p, _ in COMPOUND_CASES)


def test_multi_device_product_gets_no_fda_link():
    """D26: a product node standing for several devices (Roche POC handhelds) never gets a code or UDI link,
    even when GUDID has an exact brand match for one of its devices."""
    vendor, prod = "Roche Diagnostics", "Point of Care handheld medical devices"
    assert L.is_multi_device(vendor, prod)
    vc = _vendor_companies(vendor, ["Roche Diagnostics"])
    rows = [("Roche Diagnostics", "Point of Care handheld medical devices", "MHX")]
    assert L.match_products([(vendor, prod)], vc, _brands(*rows), LABELS) == []
    devices = [{"company": "Roche Diagnostics", "brand": prod, "di": "https://example.org/udi/1",
                "device": "https://example.org/d/1", "codes": "MHX"}]  # fmt: skip
    assert L.device_candidates([(vendor, prod)], vc, devices) == []
    # the same brand row under a single-device product does link: the block is what stops it
    assert L.match_products([(vendor, "Point of Care handheld")], vc, _brands(*rows), LABELS)


class _P:
    def __init__(self, vendor, product, version, kind="product_version"):
        self.vendor, self.product, self.version, self.version_kind = vendor, product, version, kind


class _A:
    def __init__(self, *products):
        self.products = list(products)


def test_multi_device_suspects_flags_model_names_not_versions():
    advs = [_A(_P("Acme", "Handhelds", "Gluco One"), _P("Acme", "Handhelds", "Coag Two"),
               _P("Acme", "Pump", "v1.2"), _P("Acme", "Pump", "<= 3.0", "product_version_range"),
               _P("Acme", "Monitor", "B.02"), _P("Acme", "Monitor", "C.03"))]  # fmt: skip
    assert L.multi_device_suspects(advs) == {("Acme", "Handhelds"): ["Coag Two", "Gluco One"]}
    assert L.unreviewed_multi_device_suspects(advs) == {("Acme", "Handhelds"): ["Coag Two", "Gluco One"]}
