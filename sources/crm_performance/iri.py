"""IRI minting for crm_performance, graph ``device-reliability-kg`` (provisional shortname).

Built on common.iri (no string-built IRIs anywhere else in this source). Instances live under
``https://bmedesign.org/device-reliability-kg/id/``:

* edition/<YYYY-N>                                      a PPR edition ("2025-2" = 2025 Second Edition)
* model/<model number>                                  a device model (slug of the model number)
* observation/<edition>/<group>/<population>            one reporting row: a model or group of models
                                                        reported together, one population, one edition
* count/<edition>/<group>/<population>/<scope>/<therapy>/<category>
                                                        one printed malfunction count (+ rate)
* clinical/<edition>/<group>/<population>/<phase>/<category>
                                                        one lead acute/chronic observation count (+ rate)
* survival/<edition>/<group>/<population>/<source>/<basis>/<interval>
* longevity/<edition>/<group>/<population>/<pacing>
* failure-mode/<slug>, clinical-category/<slug>, harmonised-class/<slug>, device-type/<slug>  (SKOS)
* dataset/<part>                                        described in void.ttl
* link/<hash>                                           common.iri link nodes (model -> GUDID record,
                                                        model -> FDA product code)

FRINK targets are referenced, never minted: UDI device records ``.../medical-device-kg/id/udi/<record key>``
(the AccessGUDID public record key), product codes and labelers via common.iri.ref_*.
"""

from __future__ import annotations

import re

from rdflib import URIRef

from common.iri import KG, MDKG_ID, ref_labeler, ref_product_code, ref_udi_identifier  # noqa: F401

RELIABILITY = KG("device-reliability-kg")
NS = RELIABILITY.NS
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def T(name: str) -> URIRef:  # noqa: N802 - vocabulary term
    return RELIABILITY.term(name)


def edition(key: str) -> URIRef:
    return RELIABILITY.mint_verbatim("edition", key)


def model(number: str) -> URIRef:
    return RELIABILITY.mint("model", number)


def observation(ed: str, group: str, population: str) -> URIRef:
    return RELIABILITY.mint("observation", ed, group, population)


def count(ed: str, group: str, population: str, scope: str, therapy: str, category: str) -> URIRef:
    return RELIABILITY.mint("count", ed, group, population, scope, therapy, category)


def clinical(ed: str, group: str, population: str, phase: str, category: str) -> URIRef:
    return RELIABILITY.mint("clinical", ed, group, population, phase, category)


def survival(ed: str, group: str, population: str, source: str, basis: str, interval: str) -> URIRef:
    return RELIABILITY.mint("survival", ed, group, population, source, basis, interval)


def longevity(ed: str, group: str, population: str, pacing: str) -> URIRef:
    return RELIABILITY.mint("longevity", ed, group, population, pacing)


def failure_mode(slug: str) -> URIRef:
    return RELIABILITY.mint("failure-mode", slug)


def clinical_category(slug: str) -> URIRef:
    return RELIABILITY.mint("clinical-category", slug)


def harmonised_class(slug: str) -> URIRef:
    return RELIABILITY.mint("harmonised-class", slug)


def device_type(slug: str) -> URIRef:
    return RELIABILITY.mint("device-type", slug)


def scheme(name: str) -> URIRef:
    return RELIABILITY.mint("scheme", name)


def dataset(part: str) -> URIRef:
    return RELIABILITY.mint("dataset", part)


def link(subject: URIRef, obj: URIRef, method: str) -> URIRef:
    return RELIABILITY.link_node(str(subject), str(obj), method)


def ref_udi_record(record_key: str) -> URIRef:
    """FRINK UDI device record (owner: medical-device-kg). The key is GUDID's public device record key."""
    k = (record_key or "").strip().lower()
    if not _UUID.match(k):
        raise ValueError(f"not a GUDID public device record key: {record_key!r}")
    return URIRef(MDKG_ID + "udi/" + k)
