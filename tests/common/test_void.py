from datetime import date
from pathlib import Path

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, OWL, RDFS, XSD

from common.iri import CORE, DEVICE_CYBER, HC_INCIDENTS, OPEN_PAYMENTS
from common.void import CC0, RELEASE, Subset, dataset_iri, problems, top_datasets, void_graph, void_ttl

ROOT = Path(__file__).resolve().parents[2]

TOP = dataset_iri(OPEN_PAYMENTS)


def _g(**kw):
    return Graph().parse(
        data=void_ttl(OPEN_PAYMENTS, "Open Payments KG", date(2026, 12, 9), **kw), format="turtle"
    )


def test_family_form_passes():
    """The four things kgctl L2-METADATA reads (bmedkg/checks/void_metadata.py) are there."""
    g = _g(triples=10)
    assert problems(g) == []
    assert (TOP, DCTERMS.license, URIRef(CC0)) in g
    assert g.value(TOP, OWL.versionInfo) == Literal(RELEASE)
    assert g.value(TOP, DCTERMS.issued) == Literal("2026-12-09", datatype=XSD.date)
    assert str(TOP) == "https://bmedesign.org/open-payments-kg/id/dataset/open_payments_kg"


def test_only_top_dataset_has_title():
    """kgctl picks an arbitrary subject with dcterms:title, so subsets must not have one."""
    sub = Subset(
        OPEN_PAYMENTS.ID + "dataset/research_2024",
        "CMS Open Payments research 2024",
        source="https://download.cms.gov/x.zip",
        license=CC0,
        modified=date(2026, 6, 30),
        retrieved="2026-12-08T22:26:12Z",
    )
    g = _g(subsets=[sub])
    assert set(g.subjects(DCTERMS.title, None)) == {TOP}
    s = URIRef(sub.iri)
    assert g.value(s, RDFS.label) == Literal(sub.label)
    assert g.value(s, CORE.retrievedAt) == Literal("2026-12-08", datatype=XSD.date)
    assert problems(g) == []


@pytest.mark.parametrize(
    "ttl, expected",
    [
        # what our graphs had on 2026-12-09 (docs/CONFORMANCE.md A2)
        (
            '<x:d> a <http://rdfs.org/ns/void#Dataset> ; <http://www.w3.org/2000/01/rdf-schema#label> "t" .',
            "no dataset",
        ),
        (
            '<x:d> <http://purl.org/dc/terms/title> "t" ; <http://purl.org/dc/terms/license> '
            "<http://creativecommons.org/publicdomain/zero/1.0/> .",
            "licence",
        ),
        (
            '<x:d> <http://purl.org/dc/terms/title> "t" ; <http://purl.org/dc/terms/license> "Not CC0" .',
            "licence",
        ),
    ],
)
def test_problems_catch_the_old_forms(ttl, expected):
    out = problems(ttl)
    assert out and expected in out[0]


def test_problems_lists_all_not_just_first():
    out = problems('<x:d> <http://purl.org/dc/terms/title> "t" .')
    assert len(out) == 3  # licence, version, date


def test_wrong_version_and_next_release():
    g = _g(version="v0.0.2")
    assert any("version" in p for p in problems(g))
    assert problems(g, next_version="v0.0.2") == []


def test_non_cc0_licence_is_a_literal_and_reported():
    g = void_graph(HC_INCIDENTS, "HC incidents", date(2026, 12, 9), license="Not CC0: Health Canada terms")
    top = dataset_iri(HC_INCIDENTS)
    assert isinstance(g.value(top, DCTERMS.license), Literal)
    assert any("licence" in p for p in problems(g))


def test_datetime_issued_becomes_utc_day():
    g = Graph().parse(data=void_ttl(DEVICE_CYBER, "c", "2026-12-09T03:00:00+05:00"), format="turtle")
    assert g.value(dataset_iri(DEVICE_CYBER), DCTERMS.issued) == Literal("2026-12-08", datatype=XSD.date)


def test_extra_turtle_is_merged_but_family_fields_win():
    """A source keeps its hand-written description/subsets; title, licence, version and issued come from
    the helper, and no other subject keeps a title."""
    top = "https://bmedesign.org/device-reliability-kg/id/dataset/crm_performance"
    extra = f"""@prefix dcterms: <http://purl.org/dc/terms/> . @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<{top}> rdfs:label "hand label" ; dcterms:license <http://creativecommons.org/publicdomain/zero/1.0/> ;
  dcterms:rights "facts only" .
<{top}/sub> dcterms:title "a subset title" ."""
    from common.iri import KG

    g = void_graph(KG("device-reliability-kg"), "Reliability KG", date(2026, 12, 9), iri=top, extra=extra)
    t = URIRef(top)
    assert set(g.subjects(DCTERMS.title, None)) == {t}
    assert list(g.objects(t, DCTERMS.license)) == [URIRef(CC0)]
    assert list(g.objects(t, RDFS.label)) == [Literal("hand label")]
    assert g.value(t, DCTERMS.rights) == Literal("facts only")
    assert problems(g) == []


def test_extra_with_another_top_dataset_is_refused():
    """The hand-kept Turtle names the top dataset under another IRI (e.g. crm-performance vs the minted
    crm_performance): refuse, instead of leaving the description and rights on an orphan node."""
    from common.iri import KG

    kg = KG("device-reliability-kg")
    extra = f"""@prefix void: <http://rdfs.org/ns/void#> . @prefix dcterms: <http://purl.org/dc/terms/> .
<{kg.ID}dataset/crm-performance> a void:Dataset ; dcterms:rights "facts only" ."""
    with pytest.raises(ValueError, match="crm-performance"):
        void_graph(kg, "t", date(2026, 12, 9), iri=f"{kg.ID}dataset/crm_performance", extra=extra)


def _source_void_iris():
    """(source, the top dataset IRI its transform writes) for every source whose void.ttl goes through this
    helper. open_payments builds its own void.ttl in code; hc_incidents copies its file (S3's branch)."""
    from common.iri import DEVICE_CYBER
    from sources.crm_performance import iri as crm_iri

    return [
        ("device_cyber", dataset_iri(DEVICE_CYBER)),
        (
            "crm_performance",
            crm_iri.dataset("crm-performance"),
        ),  # the IRI transform.py passes and links subsets to
    ]


@pytest.mark.parametrize(("source", "top"), _source_void_iris(), ids=lambda v: str(v).rsplit("/", 1)[-1])
def test_source_void_ttl_top_dataset_is_the_transform_dataset(source, top):
    """Each source's hand-kept void.ttl names, as its one top-level dataset, the IRI the transform writes."""
    text = (ROOT / "sources" / source / "void.ttl").read_text(encoding="utf-8")
    assert top_datasets(text) == {URIRef(top)}
