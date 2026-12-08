from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.namespace import RDF, RDFS, XSD

from common.rdfio import GuardError, NTriplesWriter, gyear, literal_nt, to_literal

S = URIRef("https://bmedesign.org/test-kg/id/widget/w1")
P = URIRef("https://bmedesign.org/test-kg/ns/note")


def test_typed_literals():
    assert to_literal(5).datatype == XSD.integer
    assert to_literal(True) == Literal("true", datatype=XSD.boolean)
    assert str(to_literal(Decimal("12.500"))) == "12.5"
    assert str(to_literal(Decimal("100"))) == "100"
    assert str(to_literal(Decimal("1E+3"))) == "1000"
    assert to_literal(date(2024, 1, 2)).datatype == XSD.date
    assert str(to_literal(datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc))) == "2024-01-02T03:04:05Z"
    assert gyear(2024) == Literal("2024", datatype=XSD.gYear)
    with pytest.raises(TypeError):
        to_literal(1.5)
    with pytest.raises(ValueError):
        gyear(24)


def test_escaping_roundtrip(tmp_path):
    text = 'quote " backslash \\ newline\n tab\t unicode é ☃'
    with NTriplesWriter(tmp_path, "t") as w:
        w.add(S, P, text)
        w.add(S, RDFS.label, "Widget")
        w.add(S, RDF.type, URIRef("https://bmedesign.org/test-kg/ns/Widget"))
        w.add(S, URIRef("https://bmedesign.org/test-kg/ns/amount"), Decimal("1.10"))
        w.add(S, P, None)  # skipped
    g = Graph().parse(tmp_path / "t-00001.nt", format="nt")
    assert len(g) == 4
    assert g.value(S, P) == Literal(text)
    assert literal_nt(Literal("x", lang="en")) == '"x"@en'


def test_split_files(tmp_path):
    with NTriplesWriter(tmp_path, "s", max_bytes=300, check_labels=False) as w:
        for i in range(20):
            w.add(S, P, f"value {i}")
    assert len(w.files) > 1
    assert sum(w.file_triples) == 20 == w.triples
    for f in w.files:
        assert f.stat().st_size <= 300
        assert len(Graph().parse(f, format="nt")) > 0


def test_email_guard(tmp_path):
    with NTriplesWriter(tmp_path, "e") as w, pytest.raises(GuardError):
        w.add(S, P, "contact jane.doe@example.com")
    with NTriplesWriter(tmp_path, "e2", on_violation="drop") as w2:
        assert w2.add(S, P, "mail x@y.org") is False
        assert w2.add(S, P, "no mail here @ all") is True
    assert w2.violations["email_in_literal"] == 1


def test_label_guard(tmp_path):
    with NTriplesWriter(tmp_path, "l") as w:
        w.add(S, RDFS.label, "one")
        with pytest.raises(GuardError):
            w.add(S, RDFS.label, "two")
        with pytest.raises(GuardError):
            w.add(URIRef("https://x.org/a"), RDFS.label, "  ")


def test_forbidden_predicate_and_bnode(tmp_path):
    bad = URIRef("https://bmedesign.org/open-payments-kg/ns/recipientName")
    with NTriplesWriter(tmp_path, "f", forbidden_predicates={str(bad)}) as w:
        with pytest.raises(GuardError):
            w.add(S, bad, "someone")
        with pytest.raises(ValueError):
            w.add(S, P, BNode())
        with pytest.raises(TypeError):
            w.add("not-an-iri", P, "x")


def test_bad_iri(tmp_path):
    with NTriplesWriter(tmp_path, "b") as w, pytest.raises(ValueError):
        w.add(URIRef("https://x.org/has space"), P, "x")
