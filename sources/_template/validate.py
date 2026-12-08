"""TEMPLATE validate: run the automatable ladder steps, write validation.json, exit 0 only if passed."""

from __future__ import annotations

import csv
import sys
from decimal import Decimal
from pathlib import Path

from common_args import EXIT_FAILED, EXIT_OK, parse_args
from rdflib import Graph

from common import validate as v
from common.ids import is_product_code
from common.manifest import Manifest

HERE = Path(__file__).parent


def main() -> int:
    a = parse_args(__doc__)
    rep = v.ValidationReport("_template", a.run_id)
    nts = sorted(a.out_dir.glob("*.nt"))
    rep.set_step(0, "skip", "template has no EDA")
    # 1 format
    r = v.riot_validate(nts)
    rep.check(1, "riot --validate", r["ok"], **{k: r[k] for k in ("files", "errors")})
    s = v.shacl_validate(nts, HERE / "shapes.ttl", HERE / "ontology.ttl")
    rep.check(1, "shacl", s["ok"], violations=s["violations"])
    voc = v.vocabulary_check(nts, [HERE / "ontology.ttl"])
    rep.check(1, "vocabulary", voc["ok"], undeclared=voc["undeclared"])
    # 2 identifiers
    with open(a.raw_dir / "fixture.csv", newline="") as fh:
        raw = list(csv.DictReader(fh))
    ids = v.id_validity((r["product_code"] for r in raw), is_product_code)
    rep.check(2, "product codes", ids["valid_rate"] == 1.0, **ids)
    # 3 reconciliation: raw vs graph
    g = Graph()
    for f in nts:
        g.parse(f, format="nt")
    q = """PREFIX t: <https://bmedesign.org/template-kg/ns/>
    SELECT (COUNT(?w) AS ?n) (SUM(?a) AS ?usd) WHERE { ?w a t:Widget ; t:amount ?a }"""
    n, usd = next(iter(g.query(q)))
    rec = v.reconcile(
        {"rows": len(raw), "usd": float(sum(Decimal(r["amount"]) for r in raw))},
        {"rows": int(n), "usd": float(usd)},
    )
    rep.check(3, "rows and dollars", rec["ok"], rows=rec["rows"])
    # 4 connections / guards
    guards = v.run_guard_queries(v.STANDARD_GUARDS, lambda q: int(next(iter(g.query(q)))[0]))
    rep.check(4, "guard queries", guards["ok"], **guards)
    rep.check(5, "human spot-check", None)
    rep.check(6, "competency queries", None)
    rep.interpret(
        ["the graph is well-formed and the counts match the raw file"],
        ["whether the raw file itself is correct"],
    )
    rep.save(a.run_dir)
    m = Manifest(a.run_dir)
    m.set_tests({"validation_passed": rep.passed})
    m.save()
    return EXIT_OK if rep.passed else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
