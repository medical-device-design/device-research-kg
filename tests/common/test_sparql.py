import pytest

from common.sparql import ReadOnlyViolation, assert_read_only, endpoint, ensure_limit, values_batches


@pytest.mark.parametrize(
    "q",
    [
        "SELECT * WHERE { ?s ?p ?o }",
        "SELECT ?insert ?drop WHERE { ?insert ?p ?drop }",
        'SELECT * WHERE { ?s ?p "DELETE everything" }',
        "SELECT * WHERE { ?s <https://x.org/ns/create> ?o } # LOAD <x>",
        "PREFIX ex: <https://x/ns/> SELECT * WHERE { ?s ex:add ?o }",
        "ASK { ?s ?p ?o }",
    ],
)
def test_read_only_allows(q):
    assert assert_read_only(q) == q


@pytest.mark.parametrize(
    "q",
    [
        "INSERT DATA { <a:b> <a:c> <a:d> }",
        "delete where { ?s ?p ?o }",
        "LOAD <https://evil.org/x.ttl>",
        "CLEAR ALL",
        "DROP GRAPH <a:g>",
        "CREATE GRAPH <a:g>",
        "WITH <a:g> DELETE { ?s ?p ?o } WHERE { ?s ?p ?o }",
        "SELECT * WHERE { ?s ?p ?o } ; INSERT DATA { <a:b> <a:c> 1 }",
        "COPY <a:g> TO <a:h>",
        "MOVE DEFAULT TO <a:g>",
        "ADD <a:g> TO <a:h>",
    ],
)
def test_read_only_rejects(q):
    with pytest.raises(ReadOnlyViolation):
        assert_read_only(q)


def test_ensure_limit():
    assert ensure_limit("SELECT * WHERE { ?s ?p ?o }", 100).endswith("LIMIT 100")
    assert ensure_limit("SELECT * WHERE { ?s ?p ?o } LIMIT 5", 100).endswith("LIMIT 5")
    assert ensure_limit("SELECT * WHERE { ?s ?p ?o } LIMIT 5000", 100).endswith("LIMIT 100")
    assert ensure_limit("SELECT * WHERE { ?s ?p ?o } LIMIT 5000 OFFSET 10", 100).endswith(
        "LIMIT 100 OFFSET 10"
    )
    assert "LIMIT" not in ensure_limit("ASK { ?s ?p ?o }", 100)


def test_endpoints_and_batches():
    assert endpoint("local", "open_payments") == "http://localhost:3040/open_payments/sparql"
    assert endpoint("frink").startswith("https://apps.okn.us/")
    assert endpoint("legacy").startswith("http://localhost:3031/")
    with pytest.raises(ValueError):
        endpoint("local")
    assert [len(b) for b in values_batches(list("x" * 450))] == [200, 200, 50]
