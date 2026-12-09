"""IRI minting for device_cyber (built on common.iri; no string-built IRIs anywhere else).

Instances live under ``https://bmedesign.org/device-cyber-kg/id/``:

* advisory/ICSMA-24-352-01          (verbatim, uppercase as published by CISA)
* vulnerability/CVE-2024-10476      (verbatim)
* weakness/CWE-1392                 (verbatim)
* vendor/<slug(vendor name)>
* product/<slug(vendor)>/<product_key>            (one per vendor+product family, across advisories; see
                                                  register_products for names that collide on their slug)
* affected-product/<advisory>/<csaf product id>  (one CSAF product_tree leaf = product + version range)
* remediation/<advisory>/<CVE>/<n>                (n = position in the CSAF remediations list)
* score/<advisory>/<CVE>/<cvss version>/<n>
* cpe/<sha16 of the CPE match string>
* revision/<advisory>/<number>
* dataset/<part>               (cisa-csaf, nvd, cwe, kev, fda-name-links; described in void.ttl)
* link/<hash>  (common.iri link nodes for name-based vendor/product -> FDA links)
"""

from __future__ import annotations

from collections import defaultdict

from rdflib import URIRef

from common.iri import DEVICE_CYBER as DC
from common.iri import short_hash, slug

NS = DC.NS


def advisory(icsma_id: str) -> URIRef:
    return DC.mint_verbatim("advisory", icsma_id.strip().upper())


def vulnerability(cve: str) -> URIRef:
    return DC.mint_verbatim("vulnerability", cve.strip().upper())


def weakness(cwe: str) -> URIRef:
    return DC.mint_verbatim("weakness", cwe.strip().upper())


def vendor(name_key: str) -> URIRef:
    return DC.mint("vendor", name_key)


_PRODUCT_KEYS: dict[tuple[str, str], str] = {}


def name_signature(name: str) -> str:
    """What makes two product names the same product: their letters and digits, case-folded, with '+'
    read as 'plus'. Spacing, punctuation and symbols such as (TM) are spelling (D6), but '+' is part of
    model names: CISA writes GE's 'Discovery XR656 Plus' (ICSMA-18-037-02) as 'Discovery XR656+'
    (ICSMA-20-343-01), next to the different model 'Discovery XR656'."""
    return "".join(ch for ch in name.casefold().replace("+", "plus") if ch.isalnum())


def register_products(pairs) -> None:
    """Make product IRIs collision-proof for one build, given every (canonical vendor, product name) pair.

    A product is keyed by slug(product) (D6), which merges spelling variants. Where names with different
    signatures share a slug (only 'Discovery XR656' / 'Discovery XR656+' on 2026-12-08), each of them is
    keyed by its slug with '+' spelled 'plus' (so 'Discovery XR656+' joins 'Discovery XR656 Plus'), plus a
    6-hex hash of its signature if that key belongs to a different product. Products whose slug is not
    shared keep their plain slug, so their IRIs (and link item ids) never move.
    """
    _PRODUCT_KEYS.clear()
    groups: dict[tuple[str, str], dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for v, p in pairs:
        groups[(slug(v), slug(p))][name_signature(p)].add(p)
    # plain keys of unshared slugs never move; key -> signature, so a name can join the same product
    used = {(vs, ps): next(iter(sigs)) for (vs, ps), sigs in groups.items() if len(sigs) == 1}
    for (vs, _), sigs in sorted(groups.items()):
        if len(sigs) < 2:
            continue
        enc = {sg: slug(sorted(names)[0].replace("+", " plus ")) for sg, names in sigs.items()}
        for sg in sorted(sigs):
            k = enc[sg]
            if used.get((vs, k), sg) != sg or list(enc.values()).count(k) > 1:
                k = f"{k}_{short_hash(sg)[:6]}"
            used[(vs, k)] = sg
            _PRODUCT_KEYS[(vs, sg)] = k


def product_key(vendor: str, name: str) -> str:
    return _PRODUCT_KEYS.get((slug(vendor), name_signature(name)), slug(name))


def product(vendor_key: str, product_name: str) -> URIRef:
    return DC.mint("product", vendor_key, product_key(vendor_key, product_name))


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
