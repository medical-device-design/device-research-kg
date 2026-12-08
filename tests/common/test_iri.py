import pytest

from common import iri


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("BRT", "brt"),
        ("610.40", "610_40"),
        ("  Acme, Inc.  ", "acme_inc"),
        ("Café Médical", "cafe_medical"),
        ("a--b__c", "a_b_c"),
        (12345, "12345"),
    ],
)
def test_slug(raw, expected):
    assert iri.slug(raw) == expected


@pytest.mark.parametrize("bad", [None, "", "   ", "---", "©"])
def test_slug_empty_raises(bad):
    with pytest.raises(ValueError):
        iri.slug(bad)


def test_kg_mint_and_term():
    kg = iri.OPEN_PAYMENTS
    assert kg.mint("payment", "1234") == iri.URIRef("https://bmedesign.org/open-payments-kg/id/payment/1234")
    assert kg.mint("teaching_hospital", "Mayo Clinic").endswith("/id/teaching-hospital/mayo_clinic")
    assert kg.term("ResearchPayment") == iri.URIRef(
        "https://bmedesign.org/open-payments-kg/ns/ResearchPayment"
    )
    assert str(kg.NS.amount) == "https://bmedesign.org/open-payments-kg/ns/amount"
    with pytest.raises(ValueError):
        kg.mint("payment")
    with pytest.raises(ValueError):
        kg.mint("payment", "")
    with pytest.raises(ValueError):
        kg.term("bad term")


def test_mint_verbatim():
    assert iri.DEVICE_CYBER.mint_verbatim("cve", "CVE-2024-1234").endswith("/id/cve/CVE-2024-1234")
    with pytest.raises(ValueError):
        iri.DEVICE_CYBER.mint_verbatim("cve", "CVE 2024")
    with pytest.raises(ValueError):
        iri.DEVICE_CYBER.mint_verbatim("cve", "")


def test_link_node_deterministic():
    a = iri.HC_INCIDENTS.link_node("https://x/a", "https://x/b", "name-jaccard")
    b = iri.HC_INCIDENTS.link_node("https://x/a", "https://x/b", "Name Jaccard")
    c = iri.HC_INCIDENTS.link_node("https://x/b", "https://x/a", "name-jaccard")
    assert a == b and a != c
    assert "/id/link/" in a


def test_shortnames():
    assert set(iri.SOURCES) == {"open_payments", "hc_incidents", "device_cyber", "hub"}
    assert iri.HC_INCIDENTS.base == "https://bmedesign.org/hc-device-incidents-kg/"
    assert iri.HUB.base == "https://bmedesign.org/device-hub/"


def test_references_match_owner_patterns():
    base = "https://bmedesign.org/medical-device-kg/id/"
    assert iri.ref_product_code("DXY") == iri.URIRef(base + "product-code/dxy")
    assert iri.ref_udi_identifier("00889842000123") == iri.URIRef(base + "udi-identifier/gs1/00889842000123")
    assert iri.ref_labeler("123456789") == iri.URIRef(base + "labeler/123456789")
    assert iri.ref_manufacturer(fei="3001234567") == iri.URIRef(base + "manufacturer/3001234567")
    assert iri.ref_manufacturer(name="0625 LLC") == iri.URIRef(base + "manufacturer/0625_llc")
    assert iri.ref_k510("K033394") == iri.URIRef(base + "k510/k033394")
    assert iri.ref_pma("N10389", "S001") == iri.URIRef(base + "pma/n10389/supplement/s001")
    assert iri.ref_study("nct01234567") == iri.URIRef(
        "https://bmedesign.org/clinical-trials-kg/id/study/NCT01234567"
    )
    assert iri.ref_publication("0012345") == iri.URIRef(
        "https://bmedesign.org/pubmed-kg/id/publication/12345"
    )
    assert iri.ref_pubmed_identifiers(12345) == iri.URIRef("https://identifiers.org/pubmed:12345")
    assert iri.ref_pubmed_url("027179264") == iri.URIRef("https://pubmed.ncbi.nlm.nih.gov/27179264/")


@pytest.mark.parametrize(
    "fn,bad",
    [
        (iri.ref_product_code, "AB"),
        (iri.ref_product_code, "AB1"),
        (iri.ref_product_code, ""),
        (iri.ref_udi_identifier, "889842"),
        (iri.ref_udi_identifier, ""),
        (iri.ref_udi_identifier, "3.71E+11"),
        (iri.ref_labeler, "12345"),
        (iri.ref_study, "NCT123"),
        (iri.ref_publication, "abc"),
        (iri.ref_publication, "0"),
        (iri.ref_k510, ""),
    ],
)
def test_reference_bad_keys_raise(fn, bad):
    with pytest.raises(ValueError):
        fn(bad)


def test_manufacturer_needs_key():
    with pytest.raises(ValueError):
        iri.ref_manufacturer()


def test_prefixes_cover_our_graphs():
    for p in ("core", "ex", "op", "hci", "cyber", "hub"):
        assert iri.PREFIXES[p].startswith("https://bmedesign.org/")
