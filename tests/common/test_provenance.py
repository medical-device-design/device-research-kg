from datetime import date, datetime, timedelta, timezone

import pytest
from rdflib import URIRef
from rdflib.namespace import XSD

from common.iri import CORE
from common.provenance import provenance_triples, retrieved_literal

S = URIRef("https://bmedesign.org/open-payments-kg/id/payment/1")
D = URIRef("https://bmedesign.org/open-payments-kg/id/dataset/py2024")


def test_provenance_triples_complete():
    t = list(provenance_triples(S, D, "2026-12-08T10:00:00Z", 1, "https://example.org/x"))
    preds = [p for _, p, _ in t]
    assert preds == [CORE.sourceDataset, CORE.retrievedAt, CORE.sourceRecordId, CORE.sourceUrl]
    assert t[1][2].datatype == XSD.date and str(t[1][2]) == "2026-12-08"
    assert str(t[2][2]) == "1"


def test_provenance_without_url():
    t = list(provenance_triples(S, D, date(2026, 12, 8), "abc"))
    assert len(t) == 3 and t[1][2].datatype == XSD.date


def test_empty_record_id_raises():
    with pytest.raises(ValueError):
        list(provenance_triples(S, D, "2026-12-08T10:00:00Z", " "))


def test_naive_datetime_is_utc():
    lit = retrieved_literal(datetime(2026, 1, 2, 3, 4, 5))
    assert str(lit) == "2026-01-02" and lit.datatype == XSD.date
    lit2 = retrieved_literal(datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc))
    assert lit == lit2


@pytest.mark.parametrize(
    "when, day",
    [
        ("2026-12-08T22:26:12Z", "2026-12-08"),
        ("2026-12-08T23:30:00-05:00", "2026-12-09"),  # UTC day, not the local day
        ("2026-12-09T01:14:32+00:00", "2026-12-09"),
        ("2026-12-08", "2026-12-08"),
        (date(2026, 12, 8), "2026-12-08"),
        (datetime(2026, 12, 8, 23, 59, tzinfo=timezone(timedelta(hours=-1))), "2026-12-09"),
    ],
)
def test_retrieved_at_is_xsd_date(when, day):
    """Family rule: core:retrievedAt is a single xsd:date (bmedesign-kg core-shapes.ttl lines 7-10)."""
    lit = retrieved_literal(when)
    assert lit.datatype == XSD.date and str(lit) == day
