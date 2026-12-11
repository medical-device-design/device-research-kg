"""IRIs for the open-payments-kg graph, all minted through common.iri (spec §4).

Instances: https://bmedesign.org/open-payments-kg/id/<kind>/<key>
Vocabulary: https://bmedesign.org/open-payments-kg/ns/<Term>
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path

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


def study(kind: str, key: str, salt: bytes = b"") -> URIRef:
    """('nct', 'NCT01234567') -> id/study/nct/nct01234567; ('name', 'mfr|<text key>') ->
    id/study/name/<HMAC-SHA256(salt, key), 16 hex> (D28: the salt is kept outside the repo, study_salt)."""
    if kind == "nct":
        return OP.mint("study", "nct", key)
    if kind == "name":
        if not salt:
            raise ValueError("a name-keyed study IRI needs the study salt (D28)")
        return OP.mint("study", "name", hmac.new(salt, key.encode("utf-8"), hashlib.sha256).hexdigest()[:16])
    raise ValueError(f"unknown study key kind {kind!r}")


SALT_ENV = "DRKG_OP_STUDY_SALT"


def study_salt(source_dir: Path) -> bytes:
    """D28: the secret salt of name-keyed study IRIs. ``$DRKG_OP_STUDY_SALT`` if set, else
    <source_dir>/secrets/study_iri.salt (outside the repo, created once with 32 random bytes, mode 0600).
    The same salt gives the same IRIs on every build; a new salt renames every name-keyed study."""
    if v := os.environ.get(SALT_ENV, "").strip():
        return v.encode("utf-8")
    f = source_dir / "secrets" / "study_iri.salt"
    if not f.exists():
        f.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "w") as fh:
                fh.write(secrets.token_hex(32) + "\n")
    v = f.read_text().strip()
    if len(v) < 32:
        raise ValueError(f"{f}: study salt too short")
    return v.encode("utf-8")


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
