"""IRIs for the open-payments-kg graph, all minted through common.iri (spec §4).

Instances: https://bmedesign.org/open-payments-kg/id/<kind>/<key>
Vocabulary: https://bmedesign.org/open-payments-kg/ns/<Term>
"""

from __future__ import annotations

from rdflib import URIRef

from common.iri import OPEN_PAYMENTS as OP
from common.iri import short_hash, slug

NS = OP.NS


def payment(record_id: str) -> URIRef:
    """One research payment = one CMS Record_ID (unique across PY2021-2025, EDA §4)."""
    return OP.mint("payment", record_id)


def mention(record_id: str, slot: int) -> URIRef:
    """The i-th product slot (1-5) of a payment that names a device / medical supply."""
    return OP.mint("device-mention", record_id, str(slot))


def manufacturer(cms_id: str) -> URIRef:
    """Applicable manufacturer / GPO keyed on the CMS 'Making_Payment_ID'."""
    return OP.mint("manufacturer", cms_id)


def teaching_hospital(ccn: str) -> URIRef:
    """Teaching hospital keyed on its CMS Certification Number (CCN)."""
    return OP.mint("teaching-hospital", ccn)


def study(kind: str, key: str) -> URIRef:
    """('nct', 'NCT01234567') -> id/study/nct/nct01234567; ('name', 'mfr|NAME') -> id/study/name/<hash>."""
    if kind == "nct":
        return OP.mint("study", "nct", key)
    if kind == "name":
        return OP.mint("study", "name", short_hash(key))
    raise ValueError(f"unknown study key kind {kind!r}")


def product(kind: str, key: str) -> URIRef:
    """('di', '00643169845749') -> id/product/di/00643169845749; ('name', 'mfr|NAME') -> hashed."""
    if kind == "di":
        return OP.mint("product", "di", key)
    if kind == "name":
        return OP.mint("product", "name", short_hash(key))
    raise ValueError(f"unknown product key kind {kind!r}")


def product_code_link(product_iri: str, product_code_iri: str) -> URIRef:
    return OP.link_node(product_iri, product_code_iri, "gudid-di-exact")


def publication_link(study_iri: str, publication_iri: str) -> URIRef:
    return OP.link_node(study_iri, publication_iri, "clinicaltrials-registered-reference")


def dataset(name: str) -> URIRef:
    """Source dataset descriptions (void:Dataset), e.g. 'research-payments-py2023'."""
    return OP.mint("dataset", slug(name))


def term(name: str) -> URIRef:
    return OP.term(name)
