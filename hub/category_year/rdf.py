"""Small RDF summary of the product code x year table for the :3040 ``hub`` dataset.

* one ``hub:ProductCodeYear`` node per (code, year) that has at least one non-zero value in any
  covered measure (all-zero rows are left to the Parquet/CSV grid, which keeps them explicitly);
* on an emitted node, a covered measure is written even when it is 0 (observed zero) and an uncovered
  measure is omitted (missing) -- so inside the graph, absent never means zero;
* one ``hub:Measure`` node per column: label, meaning, source, coverage window, SPARQL that made it.
Vocabulary: ``https://bmedesign.org/device-hub/ns/``; instances ``.../device-hub/id/``.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd
from rdflib import Literal, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, XSD

from common import iri
from common.iri import CORE
from common.provenance import provenance_triples, retrieved_literal
from common.rdfio import NTriplesWriter, gyear
from common.void import CC0, void_ttl
from hub import config
from hub.category_year import fda
from hub.category_year.table import Group

HUB = iri.HUB
NS = HUB.NS
BUILD_SOURCE_URL = "https://github.com/medical-device-design/device-research-kg/tree/main/hub/category_year"


def prop_name(column: str) -> str:
    """``fda_mdr_reports`` -> ``fdaMdrReports`` (vocabulary term for a table column)."""
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", column) if p]
    name = parts[0].lower() + "".join(p[:1].upper() + p[1:] for p in parts[1:])
    return name if name[:1].isalpha() else "m" + name


def _value(v):
    """pandas/numpy cell -> Python value for a typed literal; None for missing."""
    if v is None or v is pd.NA:
        return None
    if hasattr(v, "item") and not isinstance(v, str):
        v = v.item()
    if isinstance(v, bool | int):
        return v
    if isinstance(v, float):
        if math.isnan(v):
            return None
        return int(v) if v.is_integer() else Decimal(str(v))
    return str(v)


def build_dataset_iri(run_id: str) -> URIRef:
    return HUB.mint("build", run_id)


HUB_TITLE = "Medical Device Hub: FDA product code x year summary"
HUB_DESCRIPTION = (
    "One node per FDA product code and year with FDA counts (FRINK medical-device-kg), legacy PubMed "
    "candidate counts and the counts exported by the new source graphs. Absent value = not covered; "
    "0 = observed zero."
)


def build_inputs(groups: list[Group], inputs: list[str] | None = None) -> str:
    """``core:sourceDataset`` of the build node: what the build read, one string (core range xsd:string)."""
    names = list(inputs) if inputs else [f"{g.label} ({g.name})" for g in groups]
    return "; ".join(dict.fromkeys(names))


def licence(groups: list[Group]) -> tuple[str, str | None]:
    """(dcterms:license, dcterms:rights) for the hub's void.ttl: CC0 unless a non-CC0 source has columns."""
    restricted = [
        text
        for key, text in config.NON_CC0_SOURCES.items()
        if config.SOURCE_PREFIX.get(key) in {g.name for g in groups}
    ]
    if not restricted:
        return CC0, None
    return (
        "Not CC0: contains counts derived from "
        + "; ".join(restricted)
        + ". Other columns are public-domain "
        "or CC0 sources.",
        "Columns with the prefix of a restricted source follow that source's terms.",
    )


def ontology_ttl(groups: list[Group]) -> str:
    """Turtle declaring every class/property the summary graph uses (one property per column)."""
    lines = [
        "@prefix hub: <" + str(NS) + "> .",
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .",
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .",
        "",
        "<https://bmedesign.org/device-hub/ns/> a owl:Ontology ;",
        '  rdfs:label "Medical Device Hub summary vocabulary" ;',
        '  rdfs:comment "Product code x year summary built from FDA (FRINK), legacy PubMed candidates and the '
        'new sources. Absent value on a node = not covered; 0 = observed zero." .',
        "",
        'hub:ProductCodeYear a owl:Class ; rdfs:label "Product code in a year" ;',
        '  rdfs:comment "One FDA product code (device category) in one calendar year." .',
        'hub:Measure a owl:Class ; rdfs:label "Table column (measure)" .',
        'hub:HubBuild a owl:Class ; rdfs:label "Hub build run" .',
        'hub:productCode a owl:ObjectProperty ; rdfs:label "product code" ; rdfs:range '
        "<https://bmedesign.org/medical-device-kg/ns/ProductCode> .",
        'hub:year a owl:DatatypeProperty ; rdfs:label "year" ; rdfs:range xsd:gYear .',
        'hub:column a owl:DatatypeProperty ; rdfs:label "table column name" .',
        'hub:coverageGroup a owl:DatatypeProperty ; rdfs:label "coverage group" .',
        'hub:coverageStartYear a owl:DatatypeProperty ; rdfs:label "coverage start year" .',
        'hub:coverageEndYear a owl:DatatypeProperty ; rdfs:label "coverage end year" .',
        'hub:measureProperty a owl:ObjectProperty ; rdfs:label "property carrying this measure" .',
        'hub:sparql a owl:DatatypeProperty ; rdfs:label "SPARQL that produced the input" .',
        'hub:sourceLabel a owl:DatatypeProperty ; rdfs:label "source (plain English)" .',
        'hub:partialYear a owl:DatatypeProperty ; rdfs:label "partial year" ; rdfs:range xsd:boolean .',
    ]
    for g in groups:
        for m in g.measures:
            label = m.label.replace('"', "'")
            lines.append(
                f'hub:{prop_name(m.column)} a owl:DatatypeProperty ; rdfs:label "{label}" ; '
                f"rdfs:domain hub:ProductCodeYear ."
            )
    return "\n".join(lines) + "\n"


def write_graph(
    df: pd.DataFrame,
    groups: list[Group],
    out_dir: Path,
    run_id: str,
    retrieved_at: str,
    inputs: list[str] | None = None,
) -> dict:
    """Write ``hub-*.nt`` + ``ontology.ttl`` + ``void.ttl`` into ``out_dir``. Returns writer summary.

    ``inputs`` names what the build read (FRINK, legacy store, each source export with its run id); it
    becomes the build node's ``core:sourceDataset``. Every record points its ``core:sourceDataset`` at
    the build node, and the build node carries its own provenance (kgctl L1-PROV)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ontology.ttl").write_text(ontology_ttl(groups), encoding="utf-8")
    ds = build_dataset_iri(run_id)
    when = datetime.fromisoformat(retrieved_at.replace("Z", "+00:00")).astimezone(timezone.utc)
    numeric = [m for g in groups for m in g.measures if pd.api.types.is_numeric_dtype(df[m.column])]
    textual = [m for g in groups for m in g.measures if not pd.api.types.is_numeric_dtype(df[m.column])]
    num_cols = [m.column for m in numeric]
    active = df[num_cols].fillna(0).ne(0).any(axis=1) if num_cols else pd.Series(False, index=df.index)
    with NTriplesWriter(out_dir, "hub") as w:
        w.add(ds, RDF.type, NS.HubBuild)
        w.add(ds, RDFS.label, Literal(f"Hub build {run_id}"))
        w.add(ds, DCTERMS.created, retrieved_literal(when))
        w.add(ds, CORE.sourceDataset, Literal(build_inputs(groups, inputs)))
        w.add(ds, CORE.retrievedAt, retrieved_literal(when))
        w.add(ds, CORE.sourceRecordId, Literal(run_id))
        w.add(ds, CORE.sourceUrl, Literal(BUILD_SOURCE_URL, datatype=XSD.anyURI))
        for g in groups:
            for m in g.measures:
                node = HUB.mint("measure", m.column)
                w.add(node, RDF.type, NS.Measure)
                w.add(node, RDFS.label, Literal(m.label))
                w.add(node, RDFS.comment, Literal(m.description))
                w.add(node, NS.column, Literal(m.column))
                w.add(node, NS.coverageGroup, Literal(g.name))
                w.add(node, NS.measureProperty, NS[prop_name(m.column)])
                w.add(node, NS.sourceLabel, Literal(m.source))
                if g.years[0]:
                    w.add(node, NS.coverageStartYear, gyear(g.years[0]))
                    w.add(node, NS.coverageEndYear, gyear(g.years[1]))
                if m.query:
                    w.add(node, NS.sparql, Literal(getattr(fda, m.query)))
                w.add_all(provenance_triples(node, ds, when, m.column, BUILD_SOURCE_URL))
        rows = df[active]
        for rec in rows.to_dict("records"):
            code, year = rec["product_code"], int(rec["year"])
            node = HUB.mint("product-code-year", code, year)
            w.add(node, RDF.type, NS.ProductCodeYear)
            w.add(node, RDFS.label, Literal(f"{code} in {year}"))
            w.add(node, NS.productCode, iri.ref_product_code(code))
            w.add(node, NS.year, gyear(year))
            if rec.get("partial_year"):
                w.add(node, NS.partialYear, True)
            for m in numeric + textual:
                v = _value(rec.get(m.column))
                if v is None:
                    continue
                w.add(node, NS[prop_name(m.column)], v)
            w.add_all(provenance_triples(node, ds, when, f"{code}/{year}", BUILD_SOURCE_URL))
        summary = w.summary()
    summary["nodes"] = int(active.sum())
    lic, rights = licence(groups)
    (out_dir / "void.ttl").write_text(
        void_ttl(
            HUB,
            HUB_TITLE,
            when,
            description=HUB_DESCRIPTION,
            license=lic,
            rights=rights,
            triples=summary.get("triples"),
            sources=[config.FRINK, BUILD_SOURCE_URL],
        ),
        encoding="utf-8",
    )
    summary["void_licence"] = lic
    return summary


__all__ = ["write_graph", "ontology_ttl", "prop_name", "OWL"]
