"""Read nodes out of a SPARQL endpoint as plain dicts (predicate local name -> list of values)."""

from __future__ import annotations

from collections import defaultdict

from auditlib import Sparql, batched, values_clause


def local(iri: str | None) -> str | None:
    if iri is None:
        return None
    for sep in ("#", "/"):
        if sep in iri:
            iri = iri.rsplit(sep, 1)[1]
    return iri


def describe(sp: Sparql, iris: list[str], batch: int = 80) -> dict[str, dict[str, list[str]]]:
    """{subject IRI: {predicate local name: [object values...]}} for every given subject."""
    out: dict[str, dict[str, list[str]]] = {i: defaultdict(list) for i in iris}
    for chunk in batched(sorted(set(iris)), batch):
        q = f"SELECT ?s ?p ?o WHERE {{ {values_clause('s', chunk, iri=True)} ?s ?p ?o }}"
        for r in sp.select(q):
            out[r["s"]][local(r["p"])].append(r["o"])
    return out


def one(node: dict[str, list[str]] | None, pred: str) -> str | None:
    """The single value of a predicate (None if absent). Several values -> sorted '|'-joined, so a
    comparison against one expected value fails visibly instead of picking one silently."""
    if not node:
        return None
    vals = node.get(pred) or []
    if not vals:
        return None
    if len(vals) == 1:
        return vals[0]
    return "|".join(sorted(vals))


def many(node: dict[str, list[str]] | None, pred: str) -> list[str]:
    return sorted((node or {}).get(pred) or [])
