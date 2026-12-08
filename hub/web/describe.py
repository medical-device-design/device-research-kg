"""Live, read-only description of one new-source entity (:3040) in plain English: each property's label
from the source ontology, each linked node's label. One small query per page (sub-second on Fuseki)."""

from __future__ import annotations

from common.sparql import SparqlClient
from hub import config

Q = """PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?p ?plabel ?o ?olabel WHERE {
  <%s> ?p ?o .
  OPTIONAL { ?p rdfs:label ?plabel }
  OPTIONAL { ?o rdfs:label ?olabel }
} LIMIT 300"""

HIDE = {"http://www.w3.org/1999/02/22-rdf-syntax-ns#type", "http://www.w3.org/2000/01/rdf-schema#label"}


def _local(iri: str) -> str:
    return iri.rstrip("/").rsplit("/", 1)[-1].rsplit("#", 1)[-1]


def describe(iri: str, dataset: str) -> tuple[list[dict], str | None]:
    if any(c in iri for c in '<>" {}|\\^`'):
        return [], "invalid IRI"
    try:
        rows = SparqlClient(config.endpoint_url(f"local:{dataset}"), timeout=20).select(Q % iri)
    except Exception as e:  # the page still renders the label
        return [], f"live query failed: {type(e).__name__}"
    props: dict[str, dict] = {}
    for r in rows:
        if r["p"] in HIDE:
            continue
        name = r.get("plabel") or _local(r["p"])
        d = props.setdefault(r["p"], {"label": name, "values": []})
        is_iri = r["o"].startswith("http")
        d["values"].append(
            {
                "text": r.get("olabel") or (_local(r["o"]) if is_iri else r["o"]),
                "iri": r["o"] if is_iri else None,
            }
        )
    return sorted(props.values(), key=lambda d: d["label"].lower()), None
