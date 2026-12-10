"""The single place where IRIs are minted (spec §3–4).

Rules
-----
* Deterministic: same input -> same IRI. No timestamps, counters or randomness.
* ``slug()`` = lowercase, every run of non-[a-z0-9] -> ``_``, strip edge ``_``; an empty result raises
  (a record without a usable key must fail loudly instead of becoming an "unknown" orphan node).
  This matches medical-device-kg's ``pipeline/iri.py`` so references resolve.
* Our graphs: ``https://bmedesign.org/<shortname>/ns/`` (vocabulary) and ``/id/`` (instances).
  Shortnames are provisional until the PI approves them.
* Existing graphs (medical-device-kg, clinical-trials-kg, pubmed-kg) are only REFERENCED: the
  ``ref_*`` helpers reproduce the owner's IRI patterns; we never mint new nodes in their namespaces.
* Fuzzy / name-based links are link nodes (``link_node``), never ``owl:sameAs``.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass

from rdflib import Namespace, URIRef

BASE = "https://bmedesign.org/"

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_SAFE_VERBATIM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~-]*$")
_TERM = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def slug(value: object) -> str:
    """Lowercase URI-safe slug; accents are folded to ASCII first. Raises ValueError on empty."""
    if value is None:
        raise ValueError("slug() received None")
    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode("ascii")
    s = _NON_ALNUM.sub("_", text.strip().lower()).strip("_")
    if not s:
        raise ValueError(f"value {value!r} slugs to empty; cannot mint an IRI")
    return s


def verbatim(value: object) -> str:
    """Return an already URI-safe key unchanged (e.g. ``CVE-2024-1234``, a UUID). Raises if unsafe/empty."""
    s = "" if value is None else str(value).strip()
    if not s or not _SAFE_VERBATIM.match(s):
        raise ValueError(f"key {value!r} is empty or not URI-safe for verbatim use")
    return s


def short_hash(*parts: object, n: int = 16) -> str:
    """Deterministic hex digest of the parts (joined with U+001F). Used for link nodes / composite keys."""
    if not parts or any(p is None or str(p) == "" for p in parts):
        raise ValueError(f"short_hash() needs non-empty parts, got {parts!r}")
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:n]


@dataclass(frozen=True)
class KG:
    """One of our graphs. ``KG('open-payments-kg').mint('payment', '123')``."""

    shortname: str

    @property
    def base(self) -> str:
        return f"{BASE}{self.shortname}/"

    @property
    def NS(self) -> Namespace:  # noqa: N802 - mirrors rdflib naming
        return Namespace(self.base + "ns/")

    @property
    def ID(self) -> str:  # noqa: N802
        return self.base + "id/"

    def term(self, name: str) -> URIRef:
        """Vocabulary term (class/property) — our own controlled names, not slugged."""
        if not name or not _TERM.match(name):
            raise ValueError(f"invalid vocabulary term name: {name!r}")
        return URIRef(self.base + "ns/" + name)

    def mint(self, kind: str, *keys: object) -> URIRef:
        """Instance IRI ``<id>/<kind>/<slug(key1)>/<slug(key2)>...``. At least one key required."""
        if not keys:
            raise ValueError("mint() needs at least one key")
        return URIRef(self.ID + slug(kind).replace("_", "-") + "/" + "/".join(slug(k) for k in keys))

    def mint_verbatim(self, kind: str, key: object) -> URIRef:
        """Instance IRI keeping a URI-safe identifier as-is (CVE-…, CWE-…, ICSMA-…)."""
        return URIRef(self.ID + slug(kind).replace("_", "-") + "/" + verbatim(key))

    def link_node(self, subject: str, obj: str, method: str) -> URIRef:
        """Link-assertion node for a fuzzy / name-based / inferred link (spec §4). Deterministic in
        (subject, object, method), so re-runs give the same node; the node carries method, confidence,
        evidence and both endpoints."""
        return URIRef(self.ID + "link/" + short_hash(subject, obj, slug(method)))


# Local name of the 0-1 score on link-assertion nodes. Not "confidence": the family's core:confidence is
# high|medium|low (common/README.md "Renamed properties"); a 0-1 score is what core:matchScore means.
LINK_SCORE = "matchScore"

# --- our graphs (provisional shortnames, spec §4) -------------------------------------------
OPEN_PAYMENTS = KG("open-payments-kg")
HC_INCIDENTS = KG("hc-device-incidents-kg")
DEVICE_CYBER = KG("device-cyber-kg")
HUB = KG("device-hub")

SOURCES: dict[str, KG] = {
    "open_payments": OPEN_PAYMENTS,
    "hc_incidents": HC_INCIDENTS,
    "device_cyber": DEVICE_CYBER,
    "hub": HUB,
}

# --- shared / external vocabularies ---------------------------------------------------------
CORE = Namespace(BASE + "core/ns/")
MDKG_NS = Namespace(BASE + "medical-device-kg/ns/")  # FDA vocabulary, prefix ex:
EX = MDKG_NS
MDKG_ID = BASE + "medical-device-kg/id/"
CTKG_ID = BASE + "clinical-trials-kg/id/"
PUBMED_KG_ID = BASE + "pubmed-kg/id/"
PMX = Namespace("http://medicaldevice.com/ontology/pubmed/")  # legacy local PubMed namespace (:3031)
IDENTIFIERS_PUBMED = "https://identifiers.org/pubmed:"
PUBMED_URL = "https://pubmed.ncbi.nlm.nih.gov/"
SCHEMA = Namespace("https://schema.org/")

PREFIXES: dict[str, str] = {
    "core": str(CORE),
    "ex": str(MDKG_NS),
    "op": str(OPEN_PAYMENTS.NS),
    "hci": str(HC_INCIDENTS.NS),
    "cyber": str(DEVICE_CYBER.NS),
    "hub": str(HUB.NS),
    "pmx": str(PMX),
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "owl": "http://www.w3.org/2002/07/owl#",
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "dcterms": "http://purl.org/dc/terms/",
    "prov": "http://www.w3.org/ns/prov#",
    "void": "http://rdfs.org/ns/void#",
    "sh": "http://www.w3.org/ns/shacl#",
    "schema": str(SCHEMA),
}

# --- references into existing graphs (owner mints; we only point) ---------------------------
_PRODUCT_CODE = re.compile(r"^[A-Za-z]{3}$")
_NCT = re.compile(r"^NCT\d{8}$")
_DIGITS = re.compile(r"^\d+$")
_DUNS = re.compile(r"^\d{9}$")


def ref_product_code(code: str) -> URIRef:
    """FDA product code: ``.../medical-device-kg/id/product-code/<lowercase>``. Requires 3 letters."""
    c = (code or "").strip()
    if not _PRODUCT_CODE.match(c):
        raise ValueError(f"not an FDA product code: {code!r}")
    return URIRef(MDKG_ID + "product-code/" + c.lower())


def ref_udi_identifier(di: str, agency: str = "GS1") -> URIRef:
    """UDI device identifier: ``.../id/udi-identifier/gs1/<DI>``. For GS1 the DI must be 14 digits
    (normalise first with ``common.ids.normalize_gtin14``). Leading zeros are kept."""
    d = (di or "").strip()
    if not d:
        raise ValueError("empty UDI device identifier")
    if slug(agency) == "gs1" and not (len(d) == 14 and _DIGITS.match(d)):
        raise ValueError(f"GS1 DI must be 14 digits: {di!r}")
    return URIRef(MDKG_ID + "udi-identifier/" + slug(agency) + "/" + slug(d))


def ref_labeler(duns: str) -> URIRef:
    """UDI labeler keyed on 9-digit DUNS."""
    d = (duns or "").strip()
    if not _DUNS.match(d):
        raise ValueError(f"DUNS must be 9 digits: {duns!r}")
    return URIRef(MDKG_ID + "labeler/" + d)


def ref_manufacturer(fei: str | None = None, name: str | None = None) -> URIRef:
    """Manufacturer keyed on FEI (preferred) or name slug — same rule as medical-device-kg."""
    if fei:
        return URIRef(MDKG_ID + "manufacturer/" + slug(fei))
    if name:
        return URIRef(MDKG_ID + "manufacturer/" + slug(name))
    raise ValueError("ref_manufacturer() needs an fei or a name")


def ref_k510(number: str) -> URIRef:
    """510(k) / De Novo clearance: ``.../id/k510/k033394``."""
    return URIRef(MDKG_ID + "k510/" + slug(number))


def ref_pma(number: str, supplement: str | None = None) -> URIRef:
    """PMA (optionally a supplement): ``.../id/pma/p123456[/supplement/s001]``."""
    iri = MDKG_ID + "pma/" + slug(number)
    if supplement:
        iri += "/supplement/" + slug(supplement)
    return URIRef(iri)


def ref_study(nct: str) -> URIRef:
    """clinical-trials-kg study: ``.../clinical-trials-kg/id/study/NCT########`` (uppercase)."""
    n = (nct or "").strip().upper()
    if not _NCT.match(n):
        raise ValueError(f"not an NCT id: {nct!r}")
    return URIRef(CTKG_ID + "study/" + n)


def ref_publication(pmid: str | int) -> URIRef:
    """pubmed-kg publication (PI target form): ``.../pubmed-kg/id/publication/<pmid>``."""
    p = str(pmid).strip() if pmid is not None else ""
    if not _DIGITS.match(p) or int(p) == 0:
        raise ValueError(f"not a PMID: {pmid!r}")
    return URIRef(PUBMED_KG_ID + "publication/" + str(int(p)))


def ref_pubmed_identifiers(pmid: str | int) -> URIRef:
    """``https://identifiers.org/pubmed:<pmid>`` (target of skos:exactMatch)."""
    return URIRef(IDENTIFIERS_PUBMED + ref_publication(pmid).rsplit("/", 1)[1])


def ref_pubmed_url(pmid: str | int) -> URIRef:
    """``https://pubmed.ncbi.nlm.nih.gov/<pmid>/`` — the publication subject used by the legacy local store
    (:3031 ``pmx:Publication`` nodes, verified 2026-12-08) and kept as an alias by pubmed-kg (P-04)."""
    return URIRef(PUBMED_URL + ref_publication(pmid).rsplit("/", 1)[1] + "/")
