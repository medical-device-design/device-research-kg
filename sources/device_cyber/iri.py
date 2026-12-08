"""IRI minting for device_cyber (built on common.iri; no string-built IRIs anywhere else).

Instances live under ``https://bmedesign.org/device-cyber-kg/id/``:

* advisory/ICSMA-24-352-01          (verbatim, uppercase as published by CISA)
* vulnerability/CVE-2024-10476      (verbatim)
* weakness/CWE-1392                 (verbatim)
* vendor/<slug(vendor name)>
* product/<slug(vendor)>/<slug(product)>          (one per vendor+product family, across advisories)
* affected-product/<advisory>/<csaf product id>  (one CSAF product_tree leaf = product + version range)
* remediation/<advisory>/<CVE>/<n>                (n = position in the CSAF remediations list)
* score/<advisory>/<CVE>/<cvss version>/<n>
* cpe/<sha16 of the CPE match string>
* revision/<advisory>/<number>
* dataset/<part>               (cisa-csaf, nvd, cwe, kev, fda-name-links; described in void.ttl)
* link/<hash>  (common.iri link nodes for name-based vendor/product -> FDA links)
"""

from __future__ import annotations

from rdflib import URIRef

from common.iri import DEVICE_CYBER as DC
from common.iri import short_hash

NS = DC.NS


def advisory(icsma_id: str) -> URIRef:
    return DC.mint_verbatim("advisory", icsma_id.strip().upper())


def vulnerability(cve: str) -> URIRef:
    return DC.mint_verbatim("vulnerability", cve.strip().upper())


def weakness(cwe: str) -> URIRef:
    return DC.mint_verbatim("weakness", cwe.strip().upper())


def vendor(name_key: str) -> URIRef:
    return DC.mint("vendor", name_key)


def product(vendor_key: str, product_key: str) -> URIRef:
    return DC.mint("product", vendor_key, product_key)


def affected_product(icsma_id: str, product_id: str) -> URIRef:
    return DC.mint("affected-product", icsma_id, product_id)


def remediation(icsma_id: str, cve: str, n: int) -> URIRef:
    return DC.mint("remediation", icsma_id, cve, str(n))


def score(icsma_id: str, cve: str, version: str, n: int) -> URIRef:
    return DC.mint("score", icsma_id, cve, version, str(n))


def cpe(criteria: str) -> URIRef:
    return DC.mint("cpe", short_hash(criteria))


def revision(icsma_id: str, number: str) -> URIRef:
    return DC.mint("revision", icsma_id, number)


def dataset(part: str) -> URIRef:
    """Source sub-datasets described in void.ttl: cisa-csaf, nvd, cwe, kev, fda-name-links."""
    return DC.mint("dataset", part)


def link(subject: str, obj: str, method: str) -> URIRef:
    return DC.link_node(str(subject), str(obj), method)


def term(name: str) -> URIRef:
    return DC.term(name)
