"""Provenance triples every record carries (spec §4): core:sourceDataset, core:retrievedAt,
core:sourceRecordId and core:sourceUrl (when one exists)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, timezone

from rdflib import Literal, URIRef
from rdflib.namespace import XSD

from common.iri import CORE

Triple = tuple[URIRef, URIRef, object]


def retrieved_literal(when: datetime | date | str) -> Literal:
    """``core:retrievedAt`` value: the UTC calendar day as ``xsd:date``.

    The family rule (bmedesign-kg ``core/core.ttl`` range and ``shapes/core-shapes.ttl``
    ``core:ProvenanceDatatypeShape``) is a single ``xsd:date``; medical-device-kg on FRINK uses
    ``xsd:date`` too. The exact retrieval time stays in the run manifest. A datetime (or ISO string
    with a time) is converted to UTC first, so 2026-12-08T23:30-05:00 is 2026-12-09.
    """
    if isinstance(when, str):
        text = when.strip().replace("Z", "+00:00")
        when = datetime.fromisoformat(text) if ("T" in text or " " in text) else date.fromisoformat(text)
    if isinstance(when, datetime):
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        when = when.astimezone(timezone.utc).date()
    return Literal(when.isoformat(), datatype=XSD.date)


def provenance_triples(
    subject: URIRef,
    dataset: URIRef,
    retrieved_at: datetime | date | str,
    record_id: str | int,
    source_url: str | None = None,
) -> Iterator[Triple]:
    """Yield the standard provenance triples for one record. ``dataset`` is the IRI of the
    void:Dataset / dcat:Distribution describing the source download."""
    if record_id is None or str(record_id).strip() == "":
        raise ValueError(f"empty sourceRecordId for {subject}")
    yield subject, CORE.sourceDataset, dataset
    yield subject, CORE.retrievedAt, retrieved_literal(retrieved_at)
    yield subject, CORE.sourceRecordId, Literal(str(record_id).strip())
    if source_url:
        yield subject, CORE.sourceUrl, Literal(source_url, datatype=XSD.anyURI)
