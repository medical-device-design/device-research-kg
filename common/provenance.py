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
    """xsd:dateTime in UTC (or xsd:date when given a date)."""
    if isinstance(when, str):
        when = datetime.fromisoformat(when.replace("Z", "+00:00"))
    if isinstance(when, datetime):
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return Literal(
            when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            datatype=XSD.dateTime,
            normalize=False,
        )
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
