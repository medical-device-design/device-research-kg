"""FRINK (public medical-device-kg SPARQL, QLever) snapshots for name-based linking. Read-only and
polite (common.sparql: >= 2.5 s between calls, retries with backoff on 429/5xx, VALUES batches).

Written to <raw>/frink/ so transform/validate run offline and are reproducible:
  product_codes.tsv   code, label, device_class            (all FDA product codes, 3-letter)
  companies.tsv       company, labeler, n                  (GUDID companyName x labeler, device counts)
  brands.tsv          company, brand, code, n              (only companies matched to a CSAF vendor)
  devices.tsv         company, brand, device, di, codes    (only brand-exact pairs with <= 25 records)
"""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

import iri as I
import linking as L

from common.sparql import SparqlClient, endpoint, values_batches

FRINK = endpoint("frink")
PFX = """PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
"""
PC_PREFIX = "https://bmedesign.org/medical-device-kg/id/product-code/"


def _lit(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_tsv(path: Path, header: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, header, delimiter="\t", extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def read_tsv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def code_of(iri: str) -> str:
    return iri.rsplit("/", 1)[-1].upper()


def snapshot(out: Path, advisories) -> dict:
    sc = SparqlClient(FRINK, timeout=300)
    out.mkdir(parents=True, exist_ok=True)
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    pcs = sc.select(
        PFX
        + """SELECT ?pc ?label ?cls WHERE { ?pc a ex:ProductCode .
        OPTIONAL { ?pc rdfs:label ?label } OPTIONAL { ?pc ex:deviceClass ?cls } }"""
    )
    write_tsv(out / "product_codes.tsv", ["code", "label", "device_class"], sorted(
        ({"code": code_of(r["pc"]), "label": r.get("label", ""), "device_class": r.get("cls", "")}
         for r in pcs if r["pc"].startswith(PC_PREFIX)), key=lambda x: x["code"]))  # fmt: skip
    comps = sc.select(
        PFX
        + """SELECT ?company ?labeler (COUNT(?d) AS ?n) WHERE { ?d ex:companyName ?company ;
        ex:hasLabeler ?labeler } GROUP BY ?company ?labeler"""
    )
    write_tsv(out / "companies.tsv", ["company", "labeler", "n"], comps)
    vendors = sorted({p.vendor for a in advisories for p in a.products if p.vendor})
    vc = L.match_vendors(vendors, comps)
    matched = sorted({c for cand in vc for c in cand.extra["companies"]})
    brands: list[dict] = []
    for batch in values_batches(matched, 40):
        vals = " ".join(_lit(c) for c in batch)
        rows = sc.select(
            PFX
            + f"""SELECT ?company ?brand ?pc (COUNT(?d) AS ?n) WHERE {{ VALUES ?company {{ {vals} }}
            ?d ex:companyName ?company ; ex:brandName ?brand ; ex:hasProductCode ?pc }}
            GROUP BY ?company ?brand ?pc"""
        )
        brands += [{**r, "code": code_of(r["pc"])} for r in rows]
    write_tsv(out / "brands.tsv", ["company", "brand", "code", "n"], brands)
    totals: list[dict] = []
    for batch in values_batches(matched, 40):
        vals = " ".join(_lit(c) for c in batch)
        totals += sc.select(
            PFX
            + f"""SELECT ?company ?brand (COUNT(DISTINCT ?d) AS ?n) WHERE {{ VALUES ?company {{ {vals} }}
            ?d ex:companyName ?company ; ex:brandName ?brand }} GROUP BY ?company ?brand"""
        )
    write_tsv(out / "brand_totals.tsv", ["company", "brand", "n"], totals)
    vendor_companies = vendor_company_map(vc)
    products = canonical_products(advisories)
    pairs = L.exact_brand_pairs(products, vendor_companies, brands)
    sizes: dict[tuple, int] = {}
    for b in brands:
        sizes[(b["company"], b["brand"])] = sizes.get((b["company"], b["brand"]), 0) + int(b["n"])
    small = sorted(p for p in pairs if sizes.get(p, 0) <= L.MAX_DEVICE_LINKS)
    agg: dict[tuple, dict] = {}
    for batch in values_batches(small, 20):
        vals = " ".join(f"({_lit(c)} {_lit(b)})" for c, b in batch)
        rows = sc.select(
            PFX
            + f"""SELECT ?company ?brand ?d ?di ?pc WHERE {{ VALUES (?company ?brand) {{ {vals} }}
            ?d ex:companyName ?company ; ex:brandName ?brand ; ex:hasProductCode ?pc .
            OPTIONAL {{ ?d ex:hasIdentifier ?di }} }}"""
        )
        for r in rows:
            k = (r["company"], r["brand"], r["d"], r.get("di", ""))
            e = agg.setdefault(
                k, {"company": k[0], "brand": k[1], "device": k[2], "di": k[3], "codes": set()}
            )
            e["codes"].add(code_of(r["pc"]))
    devices = [{**e, "codes": " ".join(sorted(e["codes"]))} for _, e in sorted(agg.items())]
    write_tsv(out / "devices.tsv", ["company", "brand", "device", "di", "codes"], devices)
    (out / "meta.json").write_text(json.dumps({"endpoint": FRINK, "retrieved_at": started}, indent=1))
    return {
        "product_codes": len(pcs),
        "companies": len(comps),
        "matched_companies": len(matched),
        "brand_rows": len(brands),
        "exact_brand_pairs": len(pairs),
        "device_rows": len(devices),
    }


def brand_totals(path: Path) -> dict[tuple[str, str], int]:
    return {(r["company"], r["brand"]): int(r["n"]) for r in read_tsv(path)}


def vendor_company_map(vendor_candidates) -> dict[str, set[str]]:
    m: dict[str, set[str]] = {}
    for c in vendor_candidates:
        m.setdefault(c.source_key[0], set()).update(c.extra["companies"])
    return m


def canonical_products(advisories) -> list[tuple[str, str]]:
    """(canonical vendor, product family) pairs, one per product IRI (spelling variants such as
    'Battery pack SP with WiFi' / 'Battery pack SP with WIFI' collapse to the first spelling). Registers the
    build's product names with iri.register_products first, so names that only slug alike stay apart."""
    pairs = [(cv, p.product) for a in advisories for p in a.products if p.product
             for cv in L.product_vendors(p.vendor, p.product)]  # fmt: skip
    I.register_products(pairs)
    seen: dict[str, tuple[str, str]] = {}
    for cv, name in pairs:
        seen.setdefault(str(I.product(cv, name)), (cv, name))
    return sorted(seen.values())
