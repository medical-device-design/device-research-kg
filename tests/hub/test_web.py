"""Web pages on the fixture build: content, zero vs missing, accessibility basics, speed."""

from __future__ import annotations

import re
import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from hub.web import charts  # noqa: E402
from hub.web.app import create_app  # noqa: E402


@pytest.fixture(scope="module")
def client(hub_dir):
    return TestClient(create_app(hub_dir))


def test_home_and_search(client):
    r = client.get("/")
    assert r.status_code == 200 and 'role="search"' in r.text and 'lang="en"' in r.text
    r = client.get("/search", params={"q": "dental implant"})
    assert r.status_code == 200 and "/code/DZE" in r.text
    r = client.get("/search", params={"q": "DZE"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/code/DZE"


def test_category_page(client):
    t0 = time.perf_counter()
    r = client.get("/code/DZE")
    assert time.perf_counter() - t0 < 2.0
    html = r.text
    assert r.status_code == 200
    assert "Implant, Endosseous, Root-Form" in html and "21 CFR 872.3640" in html
    assert "Failure to Osseointegrate" in html and "Z-0001-2024" in html and "NobelActive" in html
    assert "candidate · strong" in html  # paper link type labelled
    assert "Copy the SPARQL" in html and "/sparql/mdr_by_year?code=DZE" in html
    assert 'role="img"' in html and "aria-label=" in html
    # no raw IRIs shown as text
    assert not re.search(r">https://bmedesign\.org[^<]*<", html)
    # one h1, sections have headings
    assert html.count("<h1") == 1 and html.count("<h2") >= 8


def test_category_page_not_covered_sources(client):
    html = client.get("/code/QKQ").text
    assert "not linked" in html  # Health Canada does not cover QKQ in the fixture
    assert client.get("/code/XXX").status_code == 404


def test_entity_pages(client):
    assert "Insulet Corporation" in client.get("/company/insulet").text
    assert client.get("/device", params={"key": "LZG|Omnipod 5|Insulet Corporation"}).status_code == 200
    assert "PubMed 25581979" in client.get("/paper/25581979").text


def test_sparql_page_and_api(client):
    r = client.get("/sparql/mdr_by_year", params={"code": "DZE"})
    assert r.status_code == 200 and "ex:productCode &#34;DZE&#34;" in r.text
    assert client.get("/sparql/mdr_by_year", params={"code": "bad!"}).status_code == 400
    assert client.get("/sparql/mdr_by_year.rq", params={"code": "DZE"}).text.startswith("PREFIX")
    j = client.get("/api/code/DZE").json()
    assert j["mdr"]["total"] == 220 and j["canada"]["covered"] is False
    assert len(client.get("/api/templates").json()) >= 30
    assert client.get("/api/search", params={"q": "omnipod"}).json()["hits"][0]["kind"] == "device"


def test_chart_distinguishes_zero_and_missing():
    svg = charts.bar_chart(
        [{"year": 2000, "value": None}, {"year": 2001, "value": 0}, {"year": 2002, "value": 5}], "Reports"
    )
    assert "2000: not covered" in svg and "2001: 0" in svg and "2002: 5" in svg
    assert svg.count('class="bar"') == 1  # zero draws no bar, missing draws a dotted tick
    assert 'class="nocov"' in svg
    assert "not covered for this category" in charts.bar_chart([{"year": 2000, "value": None}], "X")
