"""``void.ttl`` in the family form, and the family's rules for it.

The master control (bmedesign-kg ``bmedkg/checks/void_metadata.py``, check L2-METADATA) reads the one
dataset in ``void.ttl`` that has a ``dcterms:title`` and requires:

* ``dcterms:license <https://creativecommons.org/publicdomain/zero/1.0/>`` (this exact IRI: https, trailing slash);
* ``owl:versionInfo`` (or ``dcat:version``) equal to the registry's ``current_release`` (or ``next_release``);
* ``dcterms:issued`` or ``dcterms:modified``.

The master's own writer is ``bmedkg.commons.void_ttl``. :func:`void_ttl` writes the same top block and lets a
source add subsets (the downloads its records point at with ``core:sourceDataset``). Only the top dataset gets
a ``dcterms:title``: kgctl picks an arbitrary subject with a title, so subsets are named with ``rdfs:label``.

A graph whose data is not CC0 (hc_incidents) passes ``license=`` a plain-text statement; it is written as a
literal and :func:`problems` reports it, which is the honest outcome (a PI decision, not a bug).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, XSD

from common.iri import CORE, KG
from common.provenance import retrieved_literal

CC0 = "https://creativecommons.org/publicdomain/zero/1.0/"
VOID = Namespace("http://rdfs.org/ns/void#")
DCAT = Namespace("http://www.w3.org/ns/dcat#")
# The release every graph in this repo registers with (scripts/kgctl_registry_provisional.yaml current_release).
RELEASE = "v0.0.1"
CREATOR = "Hofstra Medical Device Hub team (device-research-kg)"


@dataclass
class Subset:
    """One source download / input the records point at (``core:sourceDataset``)."""

    iri: str
    label: str
    source: str | None = None  # download URL or endpoint
    publisher: str | None = None
    license: str | None = None  # IRI or text
    modified: date | str | None = None  # publisher's snapshot date
    retrieved: date | datetime | str | None = None  # when we fetched it
    rights: str | None = None
    extra: Mapping[URIRef, object] = field(default_factory=dict)


def dataset_iri(kg: KG) -> URIRef:
    """The top dataset: ``<base>id/dataset/<shortname with _>`` (as the sources already mint it)."""
    return URIRef(kg.ID + "dataset/" + kg.shortname.replace("-", "_"))


def _day(v: date | datetime | str) -> Literal:
    if isinstance(v, datetime | str):
        return retrieved_literal(v)
    return Literal(v.isoformat(), datatype=XSD.date)


def _licence(v: str) -> URIRef | Literal:
    return URIRef(v) if v.startswith(("http://", "https://")) else Literal(v)


def top_datasets(void: Graph | str) -> set[URIRef]:
    """``void:Dataset`` nodes that are no other node's ``void:subset``: a description should have exactly one."""
    g = void if isinstance(void, Graph) else Graph().parse(data=void, format="turtle")
    subs = set(g.objects(None, VOID.subset))
    return {s for s in g.subjects(RDF.type, VOID.Dataset) if isinstance(s, URIRef) and s not in subs}


def void_graph(
    kg: KG,
    title: str,
    issued: date | datetime | str,
    *,
    version: str = RELEASE,
    description: str | None = None,
    license: str = CC0,
    rights: str | None = None,
    triples: int | None = None,
    sources: Iterable[str] = (),
    publisher: str | None = None,
    creator: str = CREATOR,
    subsets: Iterable[Subset] = (),
    iri: str | None = None,
    extra: str | None = None,
) -> Graph:
    """``iri`` overrides the top dataset IRI (when records already point at subsets of another IRI).
    ``extra`` is Turtle a source keeps by hand (descriptions, rights, subsets); it is merged in, but the
    fields the family rule reads (title, licence, version, issued) always come from the arguments, and no
    other subject keeps a ``dcterms:title``. A top-level dataset in ``extra`` other than the top IRI is an
    error: its description would sit on an orphan node instead of the titled dataset."""
    g = Graph()
    ds = URIRef(iri) if iri else dataset_iri(kg)
    if extra:
        g.parse(data=extra, format="turtle")
        stray = top_datasets(g) - {ds}
        if stray:
            raise ValueError(
                f"void.ttl describes top dataset {sorted(stray)} but the graph's dataset is <{ds}>"
            )
        g.remove((None, DCTERMS.title, None))
        for p in (
            DCTERMS.license,
            OWL.versionInfo,
            DCAT.version,
            DCTERMS.issued,
            DCTERMS.modified,
            VOID.triples,
        ):
            g.remove((ds, p, None))
    for p, ns in (
        ("void", VOID),
        ("dcterms", DCTERMS),
        ("owl", OWL),
        ("xsd", XSD),
        ("core", CORE),
        ("rdfs", RDFS),
    ):
        g.bind(p, ns)
    g.add((ds, RDF.type, VOID.Dataset))
    g.add((ds, DCTERMS.title, Literal(title)))
    if g.value(ds, RDFS.label) is None:
        g.add((ds, RDFS.label, Literal(title)))
    if description and g.value(ds, DCTERMS.description) is None:
        g.add((ds, DCTERMS.description, Literal(description)))
    g.add((ds, DCTERMS.license, _licence(license)))
    if rights and g.value(ds, DCTERMS.rights) is None:
        g.add((ds, DCTERMS.rights, Literal(rights)))
    g.add((ds, OWL.versionInfo, Literal(version)))
    g.add((ds, DCTERMS.issued, _day(issued)))
    g.add((ds, DCTERMS.creator, Literal(creator)))
    if publisher and g.value(ds, DCTERMS.publisher) is None:
        g.add((ds, DCTERMS.publisher, Literal(publisher)))
    if g.value(ds, VOID.uriSpace) is None:
        g.add((ds, VOID.uriSpace, Literal(kg.ID)))
    if g.value(ds, VOID.vocabulary) is None:
        g.add((ds, VOID.vocabulary, URIRef(str(kg.NS))))
    if triples is not None:
        g.add((ds, VOID.triples, Literal(int(triples))))
    for s in sources:
        g.add((ds, DCTERMS.source, URIRef(s)))
    for sub in subsets:
        si = URIRef(sub.iri)
        g.add((ds, VOID.subset, si))
        g.add((si, RDF.type, VOID.Dataset))
        g.add((si, RDFS.label, Literal(sub.label)))  # never dcterms:title (see module docstring)
        if sub.source:
            g.add((si, DCTERMS.source, URIRef(sub.source)))
        if sub.publisher:
            g.add((si, DCTERMS.publisher, Literal(sub.publisher)))
        if sub.license:
            g.add((si, DCTERMS.license, _licence(sub.license)))
        if sub.rights:
            g.add((si, DCTERMS.rights, Literal(sub.rights)))
        if sub.modified:
            g.add((si, DCTERMS.modified, _day(sub.modified)))
        if sub.retrieved:
            g.add((si, CORE.retrievedAt, retrieved_literal(sub.retrieved)))
        for p, o in sub.extra.items():
            g.add((si, URIRef(p), o if isinstance(o, URIRef | Literal) else Literal(o)))
    return g


def void_ttl(kg: KG, title: str, issued: date | datetime | str, **kw) -> str:
    """Turtle text of :func:`void_graph` (same arguments)."""
    return void_graph(kg, title, issued, **kw).serialize(format="turtle")


def problems(void: Graph | str, version: str = RELEASE, next_version: str | None = None) -> list[str]:
    """Every L2-METADATA problem (kgctl stops at the first; this lists all). Empty list = passes."""
    if isinstance(void, str):
        void = Graph().parse(data=void, format="turtle")
    titled = set(void.subjects(DCTERMS.title, None))
    if not titled:
        return ["no dataset with dcterms:title"]
    out = []
    if len(titled) > 1:
        out.append(f"{len(titled)} subjects have dcterms:title; kgctl picks one arbitrarily")
    for ds in sorted(titled):
        if (ds, DCTERMS.license, URIRef(CC0)) not in void:
            out.append(f"{ds}: licence is not {CC0}")
        ver = void.value(ds, OWL.versionInfo) or void.value(ds, DCAT.version)
        if ver is None:
            out.append(f"{ds}: no owl:versionInfo / dcat:version")
        elif str(ver) not in {version, next_version}:
            out.append(f"{ds}: version {ver} is not the registry release {version}")
        if void.value(ds, DCTERMS.issued) is None and void.value(ds, DCTERMS.modified) is None:
            out.append(f"{ds}: no dcterms:issued / dcterms:modified")
    return out


__all__ = ["CC0", "RELEASE", "Subset", "dataset_iri", "problems", "void_graph", "void_ttl"]
