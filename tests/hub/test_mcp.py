"""MCP tools on the fixture build (no network): guard, search, summary, templates."""

from __future__ import annotations

import pytest

pytest.importorskip("mcp")

from common.sparql import ReadOnlyViolation  # noqa: E402


@pytest.fixture
def server(hub_dir, monkeypatch):
    monkeypatch.setenv("HUB_DATA", str(hub_dir))
    from hub.mcp import server as srv

    srv._data.cache_clear()
    return srv


@pytest.mark.parametrize(
    "q",
    [
        "INSERT DATA { <a:b> <a:c> 1 }",
        "PREFIX x: <a:> DELETE WHERE { ?s ?p ?o }",
        "LOAD <http://example.org/x>",
        "CLEAR ALL",
        "DROP GRAPH <a:g>",
        "CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }",
        "SELECT * WHERE { ?s ?p ?o } ; DROP ALL",
    ],
)
def test_guard_rejects(server, q):
    with pytest.raises(ReadOnlyViolation):
        server.guard_sparql(q)


def test_guard_caps_limit_and_allows_reads(server):
    assert server.guard_sparql("SELECT * WHERE { ?s ?p ?o }").rstrip().endswith("LIMIT 1000")
    assert server.guard_sparql("SELECT * WHERE { ?s ?p ?o } LIMIT 99999").rstrip().endswith("LIMIT 1000")
    q = 'PREFIX ex: <https://x/> SELECT ?insert WHERE { ?s ex:p "drop table" }'
    assert server.guard_sparql(q)
    assert server.guard_sparql("ASK { ?s ?p ?o }")


def test_run_sparql_refuses_unknown_endpoint(server):
    assert "error" in server.run_sparql("SELECT * WHERE { ?s ?p ?o }", endpoint="http://evil.example/sparql")
    assert "error" in server.run_sparql("DELETE WHERE { ?s ?p ?o }")


def test_find_entity_and_summary(server):
    res = server.find_entity("dentl implnt")
    assert res["corrected"] == "dental implant" and res["hits"][0]["code"] == "DZE"
    s = server.category_summary("dze")
    assert s["name"].startswith("Implant") and s["fda_adverse_event_reports"]["total"] == 220
    assert s["papers_candidate_links"]["note"].startswith("candidate")
    assert "error" in server.category_summary("12")


def test_templates(server):
    ts = server.list_templates("troubleshooting")
    assert len(ts) >= 8 and all("troubleshooting" in t["audience"] for t in ts)
    assert "error" in server.run_verified_query("mdr_by_year", {"code": "D Z E"})
    assert "error" in server.run_verified_query("nope", {})


def test_describe_schema(server):
    assert "fda" in server.describe_schema()["sources"]
    assert "TPLCRecord" in server.describe_schema("fda")["classes"]
