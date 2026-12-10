"""Search index ranking/typos and the verified-template catalog (no network)."""

from __future__ import annotations

import pytest

from common.sparql import ReadOnlyViolation, assert_read_only
from hub.queries import catalog
from hub.search.search import Searcher


@pytest.fixture(scope="module")
def s(hub_dir):
    return Searcher(hub_dir / "hub.sqlite")


def kinds(res):
    return [(h["kind"], h["key"]) for h in res["hits"]]


def test_exact_product_code_first(s):
    res = s.search("dze")
    assert res["hits"][0]["kind"] == "product_code" and res["hits"][0]["key"] == "DZE"
    assert res["hits"][0]["tier"] == 0 and res["hits"][0]["url"] == "/code/DZE"


def test_label_match_and_prefix(s):
    assert ("product_code", "DZE") in kinds(s.search("dental implant"))
    assert ("product_code", "LZG") in kinds(s.search("insul"))  # prefix of the word being typed


def test_typo_tolerance(s):
    res = s.search("dentl implnt")
    assert res["corrected"] == "dental implant"
    assert ("product_code", "DZE") in kinds(res)


def test_identifiers(s):
    assert kinds(s.search("K240001"))[0] == ("clearance", "K240001")
    assert kinds(s.search("PMID 25581979"))[0] == ("paper", "25581979")
    assert s.search("CVE-2019-10964")["hits"][0]["kind"] == "cve"


def test_companies_merged_and_devices(s):
    res = s.search("Nobel Biocare", kind="company")
    # GUDID "Nobel Biocare AB", recall firm "Nobel Biocare" and 510(k) applicant merge into one entity
    assert len(res["hits"]) == 1 and res["hits"][0]["url"] == "/company/nobel_biocare"
    dev = s.search("omnipod", kind="device")["hits"][0]
    assert dev["code"] == "LZG" and dev["url"].startswith("/device?key=LZG%7C")


def test_empty_and_no_match(s):
    assert s.search("")["hits"] == []
    assert s.search("zzzzqqqq")["hits"] == []


# ---- templates ------------------------------------------------------------------------------
def test_catalog_has_templates_for_every_audience():
    ts = catalog.load_all()
    assert len(ts) >= 30
    for aud in ("research", "troubleshooting", "design", "student"):
        assert sum(aud in t.audience for t in ts.values()) >= 8, aud


@pytest.mark.parametrize("tid", sorted(catalog.load_all()))
def test_template_example_fills_read_only(tid):
    t = catalog.get(tid)
    q = t.fill(t.example_params())
    assert_read_only(q)
    assert "{{" not in q
    assert t.expect.get("columns"), f"{tid} declares no expected columns"
    if t.endpoint not in ("frink", "legacy"):
        assert t.endpoint.split(":", 1)[1] in ("hub", "hc_incidents", "open_payments", "device_cyber")


def test_parameter_validation_blocks_injection():
    t = catalog.get("mdr_by_year")
    with pytest.raises(catalog.ParamError):
        t.fill({"code": 'DZE"} DROP ALL #'})
    with pytest.raises(catalog.ParamError):
        t.fill({})
    with pytest.raises(catalog.ParamError):
        t.fill({"code": "DZE", "extra": "1"})
    q = catalog.get("codes_by_specialty").fill({"specialty": 'Den"tal'})
    assert 'den\\"tal' in q  # quotes are escaped, so the literal cannot be closed
    with pytest.raises(ReadOnlyViolation):
        assert_read_only("DELETE WHERE { ?s ?p ?o }")


def test_limit_is_capped():
    q = catalog.get("recalls_for_code").fill({"code": "DZE", "limit": "5000"})
    assert q.rstrip().endswith("LIMIT 1000")


def test_uninvert_fda_names():
    from hub.search.build_index import uninvert

    assert uninvert("Syringe, Piston") == "Piston Syringe"
    assert uninvert("Implant, Endosseous, Root-Form") == "Root-Form Endosseous Implant"
    assert uninvert("Oximeter") == ""
    assert uninvert("Implantable Cardioverter Defibrillator (Non-Crt), Single") == ""


def test_search_finds_source_identifiers(hub_dir):
    from hub.search.search import Searcher

    s = Searcher(hub_dir / "hub.sqlite")
    hit = s.search("NCT04580160")["hits"][0]
    assert hit["kind"] == "study" and hit["key"].endswith("/nct04580160")
    hit = s.search("ICSMA-19-178-01")["hits"][0]
    assert hit["kind"] == "advisory" and hit["url"] == "/advisory/ICSMA-19-178-01"
    assert s.search("CVE-2019-10964")["hits"][0]["url"] == "/cve/CVE-2019-10964"
