"""IRI minting for the Health Canada incident graph — built only on common.iri (spec §4)."""

from __future__ import annotations

from rdflib import URIRef

from common.iri import HC_INCIDENTS as HC
from common.iri import ref_product_code

NS = HC.NS
METHOD = "pref-code-suffix+name-check"


def t(name: str) -> URIRef:
    """Vocabulary term in the hci: namespace."""
    return HC.term(name)


def dataset(run_id: str) -> URIRef:
    return HC.mint("dataset", run_id)


def incident(incident_id: str) -> URIRef:
    return HC.mint("incident", incident_id)


def incident_device(incident_id: str, device_id: str) -> URIRef:
    return HC.mint("incident-device", incident_id, device_id)


def device(device_id: str) -> URIRef:
    return HC.mint("device", device_id)


def company(company_id: str) -> URIRef:
    return HC.mint("company", company_id)


def company_role(incident_id: str, company_id: str) -> URIRef:
    return HC.mint("company-role", incident_id, company_id)


def code(hc_code_id: str) -> URIRef:
    """A row of PATIENT_DEVICE_CODE_TABLE, keyed on Health Canada's numeric code id."""
    return HC.mint("code", hc_code_id)


def imdrf_stub(imdrf_code: str) -> URIRef:
    """An IMDRF ancestor that Health Canada's table does not list (e.g. level-1 E01)."""
    return HC.mint("imdrf", imdrf_code)


def scheme() -> URIRef:
    return HC.mint("scheme", "hc-imdrf-codes")


def pref_code(code_: str) -> URIRef:
    return HC.mint("pref-code", code_)


def product_code_link(pref: URIRef, fda_code: str) -> URIRef:
    return HC.link_node(str(pref), str(ref_product_code(fda_code)), METHOD)


__all__ = ["HC", "NS", "METHOD", "ref_product_code"]
