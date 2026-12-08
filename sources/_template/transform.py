"""TEMPLATE transform: raw -> N-Triples (+ ontology.ttl) in --out-dir, via common.iri + common.rdfio."""

from __future__ import annotations

import csv
import shutil
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from common_args import EXIT_OK, parse_args
from rdflib import URIRef
from rdflib.namespace import RDF, RDFS

from common.iri import KG, ref_product_code
from common.manifest import Manifest
from common.provenance import provenance_triples
from common.rdfio import NTriplesWriter

KGT = KG("template-kg")
HERE = Path(__file__).parent


def main() -> int:
    a = parse_args(__doc__)
    m = Manifest(a.run_dir)
    dataset = KGT.mint("dataset", a.run_id)
    retrieved = datetime.now(timezone.utc)
    rows = 0
    with NTriplesWriter(a.out_dir, "template") as w, open(a.raw_dir / "fixture.csv", newline="") as fh:
        for row in csv.DictReader(fh):
            rows += 1
            s = KGT.mint("widget", row["id"])
            w.add(s, RDF.type, KGT.term("Widget"))
            w.add(s, RDFS.label, row["name"])
            w.add(s, KGT.term("amount"), Decimal(row["amount"]))
            w.add(s, KGT.term("forProductCode"), ref_product_code(row["product_code"]))
            w.add_all(provenance_triples(s, URIRef(dataset), retrieved, row["id"]))
    shutil.copyfile(HERE / "ontology.ttl", a.out_dir / "ontology.ttl")
    m.set_count("raw_rows", rows)
    m.set_count("triples", w.triples)
    for f, n in zip(w.files, w.file_triples, strict=True):
        m.add_output(f, triples=n)
    m.save()
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
