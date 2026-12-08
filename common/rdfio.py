"""Streaming N-Triples writer (spec §4).

* Python values become typed literals: ``int`` -> xsd:integer, ``Decimal`` -> xsd:decimal,
  ``bool`` -> xsd:boolean, ``date`` -> xsd:date, ``datetime`` -> xsd:dateTime, ``str`` -> plain string.
  ``float`` is REFUSED (money and counts must not be floats) — pass ``Decimal(str(x))`` deliberately.
  Use ``gyear(2024)`` for xsd:gYear.
* Output is split into files of at most ``max_bytes`` (default 1 GB), always at line boundaries, so each
  file is valid N-Triples on its own: ``<out_dir>/<prefix>-00001.nt``.
* Guards: exactly one non-empty ``rdfs:label`` per subject; no e-mail address in any literal; optional
  forbidden predicates (personal-data fields). Violations raise ``GuardError`` (or are counted and the
  triple dropped when ``on_violation='drop'``).
* Blank nodes are not allowed (every node gets a deterministic IRI from ``common.iri``).
"""

from __future__ import annotations

import os
import re
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from rdflib import BNode, Literal, URIRef
from rdflib.namespace import RDFS, XSD

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_BAD_IRI_CHARS = re.compile(r'[\x00-\x20<>"{}|^`\\]')
GB = 1_000_000_000


class GuardError(ValueError):
    """A triple violated a data-safety guard (e-mail, label rule, forbidden predicate)."""


def gyear(year: int | str) -> Literal:
    y = int(year)
    if not 1000 <= y <= 9999:
        raise ValueError(f"implausible year {year!r}")
    return Literal(f"{y:04d}", datatype=XSD.gYear)


def to_literal(value: object) -> Literal:
    """Convert a Python value into a typed rdflib Literal (see module docstring)."""
    if isinstance(value, Literal):
        return value
    if isinstance(value, bool):
        return Literal("true" if value else "false", datatype=XSD.boolean)
    if isinstance(value, int):
        return Literal(str(value), datatype=XSD.integer)
    if isinstance(value, float):
        raise TypeError("float literals are not allowed; use Decimal(str(x)) or int")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"non-finite decimal {value!r}")
        text = format(value, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".") or "0"
        return Literal(text, datatype=XSD.decimal)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return Literal(
            value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            datatype=XSD.dateTime,
            normalize=False,
        )
    if isinstance(value, date):
        return Literal(value.isoformat(), datatype=XSD.date)
    if isinstance(value, str):
        return Literal(value)
    raise TypeError(f"cannot convert {type(value).__name__} to a literal")


def _escape(text: str) -> str:
    out = []
    for ch in text:
        o = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif o < 0x20 or o == 0x7F:
            out.append(f"\\u{o:04X}")
        else:
            out.append(ch)
    return "".join(out)


def iri_nt(iri: str) -> str:
    s = str(iri)
    if not s or _BAD_IRI_CHARS.search(s) or ":" not in s:
        raise ValueError(f"invalid IRI for N-Triples: {s!r}")
    return f"<{s}>"


def literal_nt(lit: Literal) -> str:
    body = '"' + _escape(str(lit)) + '"'
    if lit.language:
        return body + "@" + lit.language
    if lit.datatype and str(lit.datatype) != str(XSD.string):
        return body + "^^" + iri_nt(lit.datatype)
    return body


def term_nt(term: object) -> str:
    if isinstance(term, BNode):
        raise ValueError("blank nodes are not allowed; mint an IRI with common.iri")
    if isinstance(term, URIRef):
        return iri_nt(term)
    return literal_nt(to_literal(term))


class NTriplesWriter:
    """Context manager: ``with NTriplesWriter(out_dir, 'payments') as w: w.add(s, p, o)``."""

    def __init__(
        self,
        out_dir: str | os.PathLike,
        prefix: str,
        max_bytes: int = GB,
        forbidden_predicates: set[str] | None = None,
        on_violation: str = "raise",
        check_labels: bool = True,
    ):
        if on_violation not in ("raise", "drop"):
            raise ValueError("on_violation must be 'raise' or 'drop'")
        self.out_dir = Path(out_dir)
        self.prefix = prefix
        self.max_bytes = max_bytes
        self.forbidden = {str(p) for p in (forbidden_predicates or set())}
        self.on_violation = on_violation
        self.check_labels = check_labels
        self.files: list[Path] = []
        self.file_triples: list[int] = []
        self.triples = 0
        self.violations: Counter[str] = Counter()
        self._labelled: set[str] = set()
        self._fh = None
        self._bytes = 0

    # -- file handling --
    def _open_next(self) -> None:
        if self._fh:
            self._fh.close()
        self.out_dir.mkdir(parents=True, exist_ok=True)
        path = self.out_dir / f"{self.prefix}-{len(self.files) + 1:05d}.nt"
        self._fh = open(path, "w", encoding="utf-8", newline="\n")
        self.files.append(path)
        self.file_triples.append(0)
        self._bytes = 0

    def __enter__(self) -> NTriplesWriter:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None

    # -- guards --
    def _violate(self, kind: str, detail: str) -> bool:
        self.violations[kind] += 1
        if self.on_violation == "raise":
            raise GuardError(f"{kind}: {detail}")
        return False

    def _check(self, s: URIRef, p: URIRef, o: object) -> bool:
        if str(p) in self.forbidden:
            return self._violate("forbidden_predicate", str(p))
        if not isinstance(o, URIRef):
            text = str(o)
            if EMAIL_RE.search(text):
                return self._violate("email_in_literal", f"{s} {p}")
            if self.check_labels and p == RDFS.label:
                if not text.strip():
                    return self._violate("empty_label", str(s))
                if str(s) in self._labelled:
                    return self._violate("duplicate_label", str(s))
                self._labelled.add(str(s))
        return True

    # -- writing --
    def add(self, s: URIRef, p: URIRef, o: object) -> bool:
        """Write one triple. Returns False if dropped by a guard (on_violation='drop'); None objects
        are skipped silently (returns False) so optional fields need no if-statements."""
        if o is None:
            return False
        if not isinstance(s, URIRef) or not isinstance(p, URIRef):
            raise TypeError("subject and predicate must be URIRefs")
        if not self._check(s, p, o):
            return False
        line = f"{iri_nt(s)} {iri_nt(p)} {term_nt(o)} .\n"
        size = len(line.encode("utf-8"))
        if self._fh is None or (self._bytes + size > self.max_bytes and self._bytes > 0):
            self._open_next()
        self._fh.write(line)
        self._bytes += size
        self.triples += 1
        self.file_triples[-1] += 1
        return True

    def add_all(self, triples) -> int:
        return sum(1 for t in triples if self.add(*t))

    def summary(self) -> dict:
        return {
            "triples": self.triples,
            "files": [
                {"path": str(f), "triples": n} for f, n in zip(self.files, self.file_triples, strict=True)
            ],
            "labelled_subjects": len(self._labelled),
            "violations": dict(self.violations),
        }
