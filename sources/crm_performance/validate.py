"""crm_performance validation ladder (spec §8) -> run_dir/validation.json. Exit 0 only if every required check
passes; scripts/run.sh loads into :3040 only then.

  0 eda              eda_summary.json of this run
  1 format           riot, SHACL (Jena on the whole graph; pyshacl on a sample when Jena is absent), vocabulary
  2 identifiers      edition keys, model numbers, GUDID record keys, product codes, DIs, labelers, sha256
  3 reconciliation   extraction agreement recomputed from cells_a/cells_b + adjudications (no unresolved,
                     stale or unaccepted), label corrections not stale, consistency checks recomputed from the
                     merged cells (no unexcepted hard violation, no stale exception, every unparsable value
                     listed), per-edition totals from parser B alone == the graph (SPARQL)
  4 connections      every link target exists on FRINK (VALUES batches <= 150), resolution per device type,
                     guard queries (no owl:sameAs, provenance on every typed node, counts xsd:integer, rates
                     xsd:decimal, no float/double literal, no dangling internal IRI, link endpoints)
  5 human check      eval/review/crm_performance review sheet verdicts (pending until filled)
  6 competency       cq.py: 18 offline questions with expected answers from parser B (+ 1 FRINK MAUDE join)

Graph queries run on a throwaway TDB2 store (run_dir/tdb) when Jena is installed, else on rdflib.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import validate as v  # noqa: E402
from common.manifest import Manifest, read_json  # noqa: E402
from sources.crm_performance import (  # noqa: E402
    agreement,
    assemble,
    consistency,
    corrections,
    cq,
    models,
    trace,
    vocab,
)
from sources.crm_performance.common_args import EXIT_FAILED, EXIT_OK, parse_args  # noqa: E402
from sources.crm_performance.transform import read_cells  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REL = "https://bmedesign.org/device-reliability-kg/ns/"
ID_NS = "https://bmedesign.org/device-reliability-kg/id/"
PFX = (
    cq.PFX
    + "PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>\nPREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>\n"
)
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
EDITION_RE = re.compile(r"^\d{4}-[12]$")
OUR_CLASSES = ("ReportEdition", "DeviceModel", "PerformanceObservation", "MalfunctionCount", "ClinicalObservationCount",
               "SurvivalPoint", "LongevityEstimate", "FailureMode", "ClinicalCategory", "HarmonisedClass", "DeviceType",
               "LinkAssertion", "AttributeCitation")  # fmt: skip
INT_PROPS = ("quantity", "registeredUsImplants", "estimatedActiveUsImplants", "worldwideSales", "normalBatteryDepletion",
             "numberOfUsAdvisories", "acuteReturnedForAnalysis", "chronicReturnedForAnalysis", "sampleSize",
             "monthsAfterImplant", "sourcePage", "printedPage", "quantityInOtherPrinting", "otherPrintingPage")  # fmt: skip
DEC_PROPS = ("ratePercent", "rateBelowPercent", "survivalPercent", "standardErrorPercent", "longevityYears",
             "estimatedLongevityYears", "percentReturnedUs", "percentReturnedWorldwide", "matchScore",
             "maxDeliveredEnergyJoules")  # fmt: skip


def _vals(props) -> str:
    return " ".join(f"rel:{p}" for p in props)


GUARDS = {
    **v.STANDARD_GUARDS,
    "sameas_used": "SELECT (COUNT(*) AS ?n) WHERE { ?s <http://www.w3.org/2002/07/owl#sameAs> ?o }",
    "typed_node_without_provenance": PFX
    + f"""SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE {{ VALUES ?c {{ {_vals(OUR_CLASSES)} }} ?s a ?c .
      FILTER NOT EXISTS {{ ?s core:sourceDataset ?d ; core:retrievedAt ?t ; core:sourceRecordId ?r }} }}""",
    "printed_fact_without_page": PFX
    + """SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE { VALUES ?c { rel:PerformanceObservation rel:MalfunctionCount
      rel:ClinicalObservationCount rel:SurvivalPoint rel:LongevityEstimate rel:AttributeCitation } ?s a ?c .
      FILTER NOT EXISTS { ?s rel:sourcePage ?p ; core:sourceUrl ?u FILTER(CONTAINS(STR(?u), "#page=")) } }""",
    "count_not_integer": PFX
    + f"""SELECT (COUNT(*) AS ?n) WHERE {{ VALUES ?p {{ {_vals(INT_PROPS)} }} ?s ?p ?o
      FILTER(DATATYPE(?o) != xsd:integer) }}""",
    "rate_not_decimal": PFX
    + f"""SELECT (COUNT(*) AS ?n) WHERE {{ VALUES ?p {{ {_vals(DEC_PROPS)} }} ?s ?p ?o
      FILTER(DATATYPE(?o) != xsd:decimal) }}""",
    "float_or_double_literal": PFX
    + "SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o FILTER(isLiteral(?o) && DATATYPE(?o) IN (xsd:float, xsd:double)) }",
    "dangling_internal_iri": PFX
    + f"""SELECT (COUNT(DISTINCT ?o) AS ?n) WHERE {{ ?s ?p ?o FILTER(isIRI(?o) && STRSTARTS(STR(?o), "{ID_NS}")
      && ?p != rdf:type) FILTER NOT EXISTS {{ ?o ?q ?x }} }}""",
    "link_missing_endpoint": PFX
    + """SELECT (COUNT(DISTINCT ?l) AS ?n) WHERE { ?l a rel:LinkAssertion FILTER NOT EXISTS {
      ?l rel:linkSubject ?s ; rel:linkObject ?o ; rel:method ?m ; rel:matchScore ?c ; rel:evidence ?e } }""",
    "zero_written_for_not_reported": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE { ?c rel:reportStatus ?s FILTER(?s != "reported") ?c rel:quantity ?q }""",
    "reported_count_without_quantity": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE { ?c rel:reportStatus "reported" FILTER NOT EXISTS { ?c rel:quantity ?q } }""",
    "observation_without_model": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE { ?o a rel:PerformanceObservation FILTER NOT EXISTS { ?o rel:observedModel ?m } }""",
}


# ------------------------------------------------------------------------------------------------ engines
def make_select(nts: list[Path], work: Path):
    """(select, count, engine name). TDB2 + tdb2.tdbquery when Jena is installed, else rdflib in memory."""
    loader, query = v.jena_tool("tdb2.tdbloader"), v.jena_tool("tdb2.tdbquery")
    if loader and query and os.environ.get("CRM_VALIDATE_ENGINE", "tdb") == "tdb":
        loc = work / "tdb"
        shutil.rmtree(loc, ignore_errors=True)
        env = {**os.environ, "JVM_ARGS": os.environ.get("DRKG_JVM_ARGS", "-Xmx4g")}
        subprocess.run(
            [loader, "--loc", str(loc), *map(str, nts)], check=True, capture_output=True, text=True, env=env
        )
        sel = cq.tdb_select(loc, query)
        engine = "tdb2"
    else:
        from rdflib import Graph

        g = Graph()
        for f in nts:
            g.parse(f, format="nt")
        sel = cq.rdflib_select(g)
        engine = "rdflib"

    def count(q: str) -> int:
        rows = sel(q)
        return int(next(iter(rows[0].values()))) if rows else 0

    return sel, count, engine


def shacl_check(nts: list[Path], work: Path) -> dict:
    """Jena ``shacl validate`` on the whole graph (+ ontology for class membership); pyshacl on a sample of the
    vocabulary, editions, models, links and the latest edition's facts otherwise."""
    tool = v.jena_tool("shacl")
    shapes, onto = HERE / "shapes.ttl", HERE / "ontology.ttl"
    if tool:
        env = {**os.environ, "JVM_ARGS": os.environ.get("DRKG_JVM_ARGS", "-Xmx6g")}
        shutil.copyfile(shapes, work / "shapes.ttl")  # Jena cannot resolve a base IRI from a path with spaces
        shapes = work / "shapes.ttl"
        rep = work / "shacl_report.ttl"
        with open(rep, "w") as fh:
            r = subprocess.run([tool, "validate", "--shapes", str(shapes), *sum((["--data", str(f)] for f in nts), [])],
                               stdout=fh, stderr=subprocess.PIPE, text=True, env=env, timeout=7200)  # fmt: skip
        text = rep.read_text(encoding="utf-8", errors="replace")
        conforms = re.search(r"sh:conforms\s+true", text) is not None
        n = len(re.findall(r"sh:ValidationResult", text))
        msgs = re.findall(r'sh:resultMessage\s+"([^"]{0,200})', text)[:20]
        foci = re.findall(r"sh:focusNode\s+(<[^>]+>)", text)[:20]
        return {"ok": conforms and r.returncode == 0, "engine": "jena", "violations": n, "messages": msgs,
                "focus_examples": foci, "stderr": r.stderr[-500:]}  # fmt: skip
    sample = work / "shacl_sample.nt"
    keep = re.compile(
        r"/(edition|model|failure-mode|clinical-category|harmonised-class|device-type|scheme|link|dataset)/|/2026-1/"
    )
    with open(sample, "w", encoding="utf-8") as out:
        for f in nts:
            with open(f, encoding="utf-8") as fh:
                for line in fh:
                    s = line.split(" ", 1)[0]
                    if keep.search(s):
                        out.write(line)
    res = v.shacl_validate([sample], shapes, onto)
    return {**res, "engine": "pyshacl (sample: vocab, editions, models, links, latest edition)"}


# ------------------------------------------------------------------------------------------------ step 3 helpers
def parser_b_totals(cells_b: list[dict], label_fix: dict) -> dict[str, int]:
    """Per edition, from method B alone: detail pages (distinct page), sum of registered US implants printed on
    detail pages, sum of detail-page US malfunction Total QTY (with + without / single table / lead total),
    number of detail-page survival probabilities."""
    out: dict[str, int] = defaultdict(int)
    pages = defaultdict(set)
    for c in cells_b:
        if c["table"] != "detail":
            continue
        ed, f, val = c["edition"], c["field"], c["raw"]
        pages[ed].add(c["page"])
        if f == "registered_us_implants":
            # the one documented misprint rule: a period in the thousands position ('18.108') is a separator
            if re.fullmatch(r"\d{1,3}(,\d{3})*|\d+|\d{1,3}(\.\d{3})+", val):
                out[f"{ed}|detail_registered_sum"] += int(val.replace(",", "").replace(".", ""))
        if f in ("with.total.qty", "without.total.qty", "all.total.qty", "malf.total.qty"):
            out[f"{ed}|detail_us_malfunction_total_sum"] += int(val.replace(",", ""))
        if f.endswith(".survival_probability"):
            out[f"{ed}|detail_survival_points"] += 1
    for ed, ps in pages.items():
        out[f"{ed}|detail_pages"] = len(ps)
    return dict(out)


def graph_totals(sel) -> dict[str, int]:
    out: dict[str, int] = {}
    q = (
        PFX
        + """SELECT ?ed (COUNT(DISTINCT ?p) AS ?pages) WHERE { ?o a rel:PerformanceObservation ; rel:hasDetailPage true ;
      rel:inEdition/rel:editionKey ?ed . ?c rel:ofObservation ?o ; rel:sourceTable "detail" ; rel:sourcePage ?p } GROUP BY ?ed"""
    )
    for r in sel(q):
        out[f"{r['ed']}|detail_pages"] = int(r["pages"])
    q = (
        PFX
        + """SELECT ?ed (SUM(?r) AS ?n) WHERE { ?o a rel:PerformanceObservation ; rel:hasDetailPage true ;
      rel:registeredUsImplants ?r ; rel:inEdition/rel:editionKey ?ed } GROUP BY ?ed"""
    )
    for r in sel(q):
        out[f"{r['ed']}|detail_registered_sum"] = int(r["n"])
    q = (
        PFX
        + """SELECT ?ed (SUM(?q) AS ?n) WHERE { ?c a rel:MalfunctionCount ; rel:sourceTable "detail" ; rel:scope "us" ;
      rel:failureMode/skos:notation "total" ; rel:quantity ?q ; rel:ofObservation/rel:inEdition/rel:editionKey ?ed } GROUP BY ?ed"""
    )
    for r in sel(q):
        out[f"{r['ed']}|detail_us_malfunction_total_sum"] = int(r["n"])
    q = (
        PFX
        + """SELECT ?ed (COUNT(?p) AS ?n) WHERE { ?p a rel:SurvivalPoint ; rel:estimateSource "detail_page" ;
      rel:survivalPercent ?s ; rel:ofObservation/rel:inEdition/rel:editionKey ?ed } GROUP BY ?ed"""
    )
    for r in sel(q):
        out[f"{r['ed']}|detail_survival_points"] = int(r["n"])
    return out


TRACE_SEED = 20261209
_OBS_ATTR = """SELECT ?s ?ed ?page ?m ?v ?table ("{p}" AS ?prop) WHERE {{ ?s a rel:PerformanceObservation ; rel:{p} ?v ;
    rel:sourcePage ?opage ; rel:hasDetailPage ?hd ; rel:inEdition/rel:editionKey ?ed ; rel:observedModel/rel:modelNumber ?m
    OPTIONAL {{ ?c a rel:AttributeCitation ; rel:ofObservation ?s ; rel:citedProperty rel:{p} ; rel:sourcePage ?cpage ;
                rel:sourceTable ?ctable }}
    BIND(COALESCE(?cpage, ?opage) AS ?page) BIND(COALESCE(?ctable, IF(?hd, "detail", "summary")) AS ?table) }}"""
# the observation's page (its detail page when it has one), or the attribute's own citation
TRACE_QUERIES = {
    "malfunction_quantity": """SELECT ?s ?ed ?page ?m ?v ?table ?therapy ?mode ?rate WHERE { ?s a rel:MalfunctionCount ;
        rel:quantity ?v ; rel:sourcePage ?page ; rel:sourceTable ?table ; rel:therapyImpact ?therapy ;
        rel:failureMode/skos:notation ?mode ; rel:ofObservation ?o . OPTIONAL { ?s rel:rateAsPrinted ?rate }
        ?o rel:inEdition/rel:editionKey ?ed ; rel:observedModel/rel:modelNumber ?m FILTER(?v >= 10) }""",
    "survival_percent": """SELECT ?s ?ed ?page ?m ?v ?table ?basis ?months WHERE { ?s a rel:SurvivalPoint ; rel:survivalPercent ?v ;
        rel:sourcePage ?page ; rel:sourceTable ?table ; rel:survivalBasis ?basis ; rel:monthsAfterImplant ?months ;
        rel:ofObservation ?o . ?o rel:inEdition/rel:editionKey ?ed ; rel:observedModel/rel:modelNumber ?m FILTER(?v < 100) }""",
    "registered_us_implants": _OBS_ATTR.format(p="registeredUsImplants"),
}  # fmt: skip
# exhaustive trace: every printed fact of these kinds (counts >= 10 and survival < 100 % only: '0' or '100.00%' is on
# almost every page and would prove nothing)
TRACE_ALL = {
    **TRACE_QUERIES,
    **{p: _OBS_ATTR.format(p=p) for p in ("estimatedActiveUsImplants", "worldwideSales", "normalBatteryDepletion",
                                          "acuteReturnedForAnalysis", "chronicReturnedForAnalysis",
                                          "estimatedLongevityYears", "percentReturnedUs", "percentReturnedWorldwide")},
    "clinical_quantity": """SELECT ?s ?ed ?page ?m ?v ?table ?phase ?mode ?rate WHERE { ?s a rel:ClinicalObservationCount ;
        rel:quantity ?v ; rel:sourcePage ?page ; rel:sourceTable ?table ; rel:phase ?phase ;
        rel:clinicalCategory/skos:notation ?mode ; rel:ofObservation ?o . OPTIONAL { ?s rel:rateAsPrinted ?rate }
        ?o rel:inEdition/rel:editionKey ?ed ; rel:observedModel/rel:modelNumber ?m FILTER(?v >= 10) }""",
    # the other printing of a count printed twice with different values (D5): traced on its own page and table
    "malfunction_quantity_other_printing": """SELECT ?s ?ed ?page ?m ?v ?table ?therapy ?mode WHERE { ?s a rel:MalfunctionCount ;
        rel:quantityInOtherPrinting ?v ; rel:otherPrintingPage ?page ; rel:otherPrintingTable ?table ;
        rel:therapyImpact ?therapy ; rel:failureMode/skos:notation ?mode ; rel:ofObservation ?o .
        ?o rel:inEdition/rel:editionKey ?ed ; rel:observedModel/rel:modelNumber ?m FILTER(?v >= 10) }""",
    "sample_size": """SELECT ?s ?ed ?page ?m ?v ?table ?basis ?months WHERE { ?s a rel:SurvivalPoint ; rel:sampleSize ?v ;
        rel:sourcePage ?page ; rel:sourceTable ?table ; rel:survivalBasis ?basis ; rel:monthsAfterImplant ?months ;
        rel:ofObservation ?o . ?o rel:inEdition/rel:editionKey ?ed ; rel:observedModel/rel:modelNumber ?m }""",
}  # fmt: skip


def _printed(kind: str, v: str) -> list[str]:
    """How the report prints a value. Survival: two decimals; percent returned: one or two. Years: '8 Years' or '8.5'. Counts: with or
    without thousands commas (both occur, e.g. 2026-1 p131 '1085'), or the documented misprint with a period as
    thousands separator ('18.108', DECISIONS D10)."""
    if kind == "survival_percent":
        return [f"{Decimal(v):.2f}%"]
    if kind in ("percentReturnedUs", "percentReturnedWorldwide"):  # printed '9.30%' or '9.3%'
        d = Decimal(v)
        return sorted({f"{d:.2f}%", f"{d:.1f}%", f"{d.normalize():f}%"})
    if kind == "estimatedLongevityYears":
        d = Decimal(v)
        return sorted({f"{d:.1f}", f"{d.normalize():f}"})
    n = int(v)
    return sorted({f"{n:,}", str(n), f"{n:,}".replace(",", ".")})


def _trace_one(kind: str, key: tuple, fact: dict, texts: dict, raw_dir: Path) -> dict:
    s, ed, page, val = key
    if ed not in texts:
        texts[ed] = (raw_dir / "text" / f"{ed}.layout.txt").read_text(encoding="utf-8").split("\f")
    t = texts[ed][page - 1] if page <= len(texts[ed]) else ""
    forms = _printed(kind, val)
    models = fact["models"]
    # a row whose label was corrected (label_corrections.csv) is printed under the other label
    if "_corrected" not in texts:
        texts["_corrected"] = _corrected()
    printed_as = texts["_corrected"].get((ed, page, fact.get("table")), {}).get("+".join(sorted(models)))
    if printed_as:
        models = set(printed_as)
    has_val = any(re.search(r"(?<![\d,.])" + re.escape(f) + r"(?![\d])", t) for f in forms)
    pos_ok, where = trace.check({**fact, "kind": kind, "models": models}, t, forms)
    return {"kind": kind, "fact": s, "edition": ed, "page": page, "table": fact.get("table"), "printed": forms,
            "models": sorted(models), "value_on_page": has_val, "model_on_page": any(m in t for m in models),
            "position_ok": pos_ok, "checked": where}  # fmt: skip


def _corrected() -> dict:
    """(edition, page, table) -> {corrected group: printed label's models} (label_corrections.csv)"""
    out: dict = {}
    for r in corrections.load():
        out.setdefault((r["edition"], int(r["page"]), r["table"]), {})[
            models.group_key(r["corrected_label"])
        ] = models.expand(r["printed_label"])
    return out


def _ok(r: dict) -> bool:
    return r["value_on_page"] and r["model_on_page"] and r["position_ok"]


def _facts(sel, q: str) -> dict[tuple, dict]:
    """one entry per fact (a group fact names several models: any of them may be the printed label), with the
    fields that say where it is printed (table, basis, interval, therapy, category, printed rate)"""
    by_fact: dict[tuple, dict] = {}
    for r in sel(PFX + q):
        f = by_fact.setdefault((r["s"], r["ed"], int(r["page"]), r["v"]), {"models": set()})
        f["models"].add(r["m"])
        for k in ("table", "basis", "months", "therapy", "mode", "phase", "rate", "prop"):
            if r.get(k) is not None:
                f[k] = r[k]
    return by_fact


def trace_facts(sel, raw_dir: Path, n: int = 100, seed: int = TRACE_SEED) -> dict:
    """Seeded sample of n graph facts (40 % malfunction quantities >= 10, 30 % survival percentages, 30 % registered
    implant counts) traced back to the PDF page they cite: the page's text (pdftotext -layout rendering) must
    show the value as printed in the model's row and in the fact's column (trace.py: the YEAR column of its
    curve, the QTY / RATE pair of its category, the n-th count of a summary row), not merely somewhere on the
    page."""
    import random

    rng = random.Random(seed)
    quota = {"malfunction_quantity": n * 4 // 10, "survival_percent": n * 3 // 10}
    quota["registered_us_implants"] = n - sum(quota.values())
    texts: dict = {}
    rows = []
    for kind, q in TRACE_QUERIES.items():
        by_fact = _facts(sel, q)
        for k in rng.sample(sorted(by_fact), min(quota[kind], len(by_fact))):
            rows.append(_trace_one(kind, k, by_fact[k], texts, raw_dir))
    bad = [r for r in rows if not _ok(r)]
    return {"ok": not bad and len(rows) == n, "traced": len(rows), "failures": bad, "seed": seed,
            "by_kind": {k: sum(r["kind"] == k for r in rows) for k in TRACE_QUERIES}}  # fmt: skip


def trace_all(sel, raw_dir: Path) -> dict:
    """Every fact of the TRACE_ALL kinds traced to its row and column on its cited page (same test as trace_facts)."""
    texts: dict = {}
    by_kind, bad = {}, []
    for kind, q in TRACE_ALL.items():
        by_fact = _facts(sel, q)
        rows = [_trace_one(kind, k, by_fact[k], texts, raw_dir) for k in sorted(by_fact)]
        fails = [r for r in rows if not _ok(r)]
        by_kind[kind] = {"facts": len(rows), "failing": len(fails),
                         "on_page_but_wrong_position": sum(r["value_on_page"] and r["model_on_page"] for r in fails)}  # fmt: skip
        bad += fails
    return {
        "ok": not bad,
        "facts": sum(x["facts"] for x in by_kind.values()),
        "by_kind": by_kind,
        "failures": bad,
    }


def nt_sha256(nts: list[Path]) -> str:
    lines = []
    for f in nts:
        with open(f, encoding="utf-8") as fh:
            lines += fh.readlines()
    return hashlib.sha256("".join(sorted(lines)).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------------------ step 4 helpers
def frink_existing(kind: str, iris: list[str]) -> set[str] | None:
    """Targets found on FRINK, in VALUES batches of <= 150 (SparqlClient backs off on 429)."""
    try:
        from common.sparql import SparqlClient, endpoint

        sc = SparqlClient(endpoint("frink"))
    except Exception:  # noqa: BLE001
        return None
    found: set[str] = set()
    pat = {
        "udi": "?x a ex:UDIDeviceRecord",
        "product_code": "?x ?p ?o",
        "labeler": "?x ?p ?o",
        "di": "?x ?p ?o",
    }[kind]
    try:
        for i in range(0, len(iris), 150):
            vals = " ".join(f"<{x}>" for x in iris[i : i + 150])
            q = cq.PFX + f"SELECT DISTINCT ?x WHERE {{ VALUES ?x {{ {vals} }} {pat} }}"
            found |= {r["x"] for r in sc.select(q)}
    except Exception:  # noqa: BLE001
        return None
    return found


def review_precision() -> dict | None:
    """Verdicts in eval/review/crm_performance.csv (filled sheet) scored against the blind key."""
    try:
        sys.path.insert(0, str(ROOT))
        from eval.review import crm_performance_review as RV  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return None
    try:
        return RV.score()
    except FileNotFoundError:
        return None


# ------------------------------------------------------------------------------------------------ main
def main() -> int:
    a = parse_args(__doc__)
    rep = v.ValidationReport("crm_performance", a.run_id)
    out, raw, work = a.out_dir, a.raw_dir, a.run_dir
    nts = sorted(out.glob("*.nt"))
    ttl = [out / "ontology.ttl", out / "void.ttl"]
    stats = read_json(out / "transform_stats.json") or {}

    # 0 EDA
    eda = work / "eda_summary.json"
    rep.check(0, "eda_summary.json written this run", eda.exists(), required=False, path=str(eda))

    # 1 format
    r = v.riot_validate(nts + [t for t in ttl if t.exists()])
    rep.check(1, "riot --validate", r["ok"], files=r["files"], errors=r["errors"][:5])
    s = shacl_check(nts, work)
    rep.check(1, "shacl", s["ok"], **{k: s[k] for k in s if k != "ok"})
    voc = v.vocabulary_check(nts, [HERE / "ontology.ttl"])
    rep.check(1, "vocabulary", voc["ok"], undeclared=voc["undeclared"], triples=voc["triples"])

    # 2 identifiers
    eds = json.loads((raw / "editions.json").read_text())["editions"]
    in_scope = [e for e in eds if e.get("in_scope")]
    rep.check(
        2,
        "edition keys YYYY-N",
        (x := v.id_validity([e["key"] for e in in_scope], lambda s_: bool(EDITION_RE.match(s_))))[
            "valid_rate"
        ]
        == 1.0,
        **x,
    )
    rep.check(2, "edition PDFs have sha256", all(re.fullmatch(r"[0-9a-f]{64}", e.get("sha256") or "") for e in in_scope),
              editions=len(in_scope))  # fmt: skip
    merged = read_cells(out / "extraction" / "cells.csv.gz")
    labels = sorted({c["row"] for c in merged})
    bad = []
    for lab in labels:
        try:
            models.expand(lab)
        except ValueError as e:
            bad.append(str(e))
    rep.check(2, "row labels expand to model numbers", not bad, labels=len(labels), invalid=bad[:10])
    links = list(csv.DictReader(open(out / "links.csv", encoding="utf-8")))
    rep.check(
        2,
        "GUDID public record keys (UUID)",
        (x := v.id_validity([r_["record_key"] for r_ in links], lambda s_: bool(UUID_RE.match(s_))))[
            "valid_rate"
        ]
        in (1.0, None),
        **x,
    )
    from common.ids import is_product_code, is_valid_gtin

    pcs = [pc for r_ in links for pc in r_["product_codes"].split()]
    rep.check(
        2, "product codes", (x := v.id_validity(pcs, is_product_code))["valid_rate"] in (1.0, None), **x
    )
    rep.check(
        2,
        "GUDID primary DIs (GTIN-14 check digit)",
        (x := v.id_validity([r_["primary_di"] for r_ in links], is_valid_gtin))["valid_rate"] in (1.0, None),
        **x,
    )

    # 3 reconciliation: extraction agreement, recomputed from the two methods' raw cells
    ca, cb = (
        read_cells(out / "extraction" / "cells_a.csv.gz"),
        read_cells(out / "extraction" / "cells_b.csv.gz"),
    )
    for c in ca + cb:
        c["raw"] = c.pop("value")
        c["page"] = int(c["page"])
    cmp_ = agreement.compare(ca, cb)
    sm = cmp_["summary"]
    rep.check(3, "extraction agreement: every disagreement adjudicated", sm["unresolved"] == 0,
              agreement_rate=sm["agreement_rate"], cells=sm["cells_union"], disagreements=sm["disagreements"],
              adjudicated=sm["adjudicated"], unresolved=cmp_["unresolved"][:20])  # fmt: skip
    rep.check(3, "adjudications: none stale", not cmp_["stale"], stale=cmp_["stale"][:20])
    ag = read_json(out / "extraction" / "agreement.json") or {}
    errs = ag.get("errors", {})
    unacc = {m: len(errs.get(m, {}).get("unaccepted", [])) for m in ("A", "B")}
    stale_e = {m: len(errs.get(m, {}).get("stale", [])) for m in ("A", "B")}
    rep.check(3, "extractor errors: all accepted on an adjudicated page, none stale",
              bool(errs) and not any(unacc.values()) and not any(stale_e.values()), unaccepted=unacc, stale=stale_e,
              accepted={m: len(errs.get(m, {}).get("accepted", [])) for m in ("A", "B")})  # fmt: skip
    _, cinfo = corrections.apply([dict(c) for c in cmp_["merged"]])
    rep.check(3, "label corrections: all used", not cinfo["stale"], **cinfo)
    # consistency, recomputed from the merged cells written by transform
    pages = {}
    with open(out / "extraction" / "pages.csv", encoding="utf-8") as fh:
        for p in csv.DictReader(fh):
            pages[(p["edition"], int(p["page"]))] = vocab.normalise_section(p["section"])
    asm = assemble.assemble(merged, pages)
    viol = consistency.run(asm)
    ev = consistency.evaluate(viol, pages=set(pages))
    for chk, x in ev["hard"].items():
        rep.check(3, f"consistency: {chk}", not x["failing"], violations=x["violations"], excepted_as_source_anomaly=x["excepted"],
                  failing=x["failing"][:10])  # fmt: skip
    rep.check(
        3,
        "consistency: no stale source-anomaly exception",
        not ev["stale_exceptions"],
        stale=ev["stale_exceptions"][:10],
    )
    un = consistency.unparsable(asm.anomalies, pages=set(pages))
    rep.check(
        3,
        "unparsable printed values all listed as source anomalies",
        not un["unlisted"] and not un["stale"],
        **un,
    )
    for chk, x in ev["soft"].items():
        rep.check(
            3,
            f"consistency (informational): {chk}",
            True,
            required=False,
            n=x["n"],
            examples=x["examples"][:5],
        )

    sel, count, engine = make_select(nts, work)
    fix = {}
    for r_ in corrections.load():
        fix[(r_["edition"], r_["page"], r_["table"], r_["printed_label"])] = r_["corrected_label"]
    # parser B with the committed adjudications applied (a disagreeing cell takes its decided value or is dropped)
    dis = {agreement.key(d["key"]) for d in cmp_["disagreements"]}
    decided = {agreement.key(c): c["value"] for c in cmp_["merged"]}
    cb_adj = []
    for c in cb:
        k = agreement.key(c)
        if k in dis:
            if k not in decided:
                continue
            c = {**c, "raw": decided[k]}
        cb_adj.append(c)
    exp = parser_b_totals(cb_adj, fix)
    got = graph_totals(sel)
    rec = v.reconcile(exp, got)
    rep.check(3, "per-edition totals from parser B (+ committed adjudications) == graph (detail pages, registered, US malfunction totals, survival points)",
              rec["ok"], engine=engine, mismatches=[r_ for r_ in rec["rows"] if not r_["ok"]][:20], metrics=len(rec["rows"]))  # fmt: skip
    tr = trace_facts(sel, raw)
    rep.check(3, f"{tr['traced']} seeded graph facts traced to the PDF page they cite (value in the model's row and the fact's column)",
              tr["ok"], seed=tr["seed"], by_kind=tr["by_kind"], failures=tr["failures"][:20])  # fmt: skip
    ta = trace_all(sel, raw)
    rep.check(3, f"every printed fact of {len(TRACE_ALL)} kinds ({ta['facts']}) traced to its row and column on the page it cites",
              ta["ok"],
              by_kind=ta["by_kind"], failures=ta["failures"][:20])  # fmt: skip
    rep.check(
        3,
        "graph hash (sorted N-Triples sha256, for determinism checks)",
        True,
        required=False,
        sha256=nt_sha256(nts),
    )

    # 4 connections
    udi = sorted({f"https://bmedesign.org/medical-device-kg/id/udi/{r_['record_key']}" for r_ in links})
    pc_iris = sorted({f"https://bmedesign.org/medical-device-kg/id/product-code/{pc.lower()}" for pc in pcs})
    labs = sorted({r_["labeler"] for r_ in links if r_["labeler"]})
    dis = sorted(
        {
            f"https://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/{r_['primary_di']}"
            for r_ in links
            if r_["primary_di"]
        }
    )
    for kind, iris in (("udi", udi), ("product_code", pc_iris), ("labeler", labs), ("di", dis)):
        found = frink_existing(kind, iris)
        if found is None:
            rep.check(
                4, f"link targets exist on FRINK: {kind}", None, reason="FRINK unreachable", checked=len(iris)
            )
        else:
            miss = sorted(set(iris) - found)
            rep.check(
                4, f"link targets exist on FRINK: {kind}", not miss, checked=len(iris), missing=miss[:20]
            )
    res = stats.get("resolution_by_type", {})
    rep.check(4, "model -> GUDID resolution per device type (informational)", True, required=False, by_type=res,
              unresolved=stats.get("unresolved"))  # fmt: skip
    guards = v.run_guard_queries(GUARDS, count)
    rep.check(4, "guard queries (must all be 0)", guards["ok"], **guards)

    # 5 human spot check
    pr = review_precision()
    if pr is None:
        rep.check(5, "review sheet: 60 cells vs PDF page + 40 model->GUDID links (eval/review/crm_performance)", None,
                  reason="PENDING human review: no verdicts in the sheet yet")  # fmt: skip
        # not passed and not skipped: it waits for people (does not block the load, which needs steps 1-4)
        rep.data["steps"]["human_spot_check"]["checks"][-1]["status"] = "pending"
        rep.set_step(5, "pending", note="human review pending (eval/review/crm_performance.csv)")
    else:
        for k, x in pr.items():
            rep.check(5, f"review: {k} (Wilson 95%)", True, required=False, **x)

    # 6 competency queries
    R = cq.Raw(out, raw)
    network = os.environ.get("CRM_OFFLINE") != "1"
    for res_ in cq.run_all(sel, R, network=network):
        rep.check(6, res_["query"], None if res_["status"] == "skip" else res_["status"] == "pass",
                  rows=res_.get("rows"), expected_rows=res_.get("expected_rows"), seconds=res_.get("seconds"),
                  errors=res_.get("errors"), description=res_["description"])  # fmt: skip

    rep.interpret(
        [
            "two extractors that share no code (pdfplumber geometry vs pdftotext text + regex) read the same value for "
            f"{sm['agreement_rate']:.4%} of {sm['cells_union']} cells; every other cell was looked at on the rendered page "
            "and settled in adjudications.csv with a reason",
            "the printed numbers are internally consistent (active <= registered, counts <= denominator, rate = count / "
            "denominator, survival in 0-100 and non-increasing, categories sum to Total, advisory populations consistent) "
            "except for the source misprints listed one by one in source_anomalies.csv",
            "per-edition totals recomputed from parser B alone match the graph, so nothing was lost or duplicated between "
            "extraction and RDF; every fact cites its edition (PDF URL#page=N) and page",
            "the graph is well-formed, conforms to the SHACL shapes, uses only declared vocabulary, has no owl:sameAs, no "
            "float literals, integer counts and decimal rates, and keeps 'not reported' (blank) apart from a printed 0",
            "every link target (GUDID record, product code, labeler, DI) exists on FRINK, and the competency questions "
            "return the answers computed independently from parser B",
        ],
        [
            "that the report's numbers are true: they are the manufacturer's own figures; malfunctions are counted from "
            "returned-product analysis, so devices that are not returned (most are not) are undercounted",
            "anything outside the US registry for the US figures (registered = US implants whose patient and device information was provided to Abbott, 2026-1 PDF p7); "
            "worldwide figures use sales as the denominator",
            "anything about models below the report's 500-registered-implant threshold (not reported) or editions before "
            "2017 Second Edition (out of scope)",
            "that rates are comparable across manufacturers or across editions with changed category definitions",
            "that model -> GUDID links are correct beyond exact model/catalog matching: link precision is measured only "
            "when the review sheet is filled",
            "anything causal: survival and malfunction rates are descriptive and not risk-adjusted",
        ],
    )
    sts = [c["status"] for st in rep.data["steps"].values() for c in st["checks"]]
    rep.data["summary"] = {k: sts.count(k) for k in ("pass", "fail", "warn", "skip", "pending")}
    rep.save(work)
    m = Manifest(work)
    m.set_tests(
        {"validation_passed": rep.passed, "steps": {k: s_["status"] for k, s_ in rep.data["steps"].items()}}
    )
    m.save()
    shutil.rmtree(work / "tdb", ignore_errors=True)
    n = rep.data["summary"]
    print(
        f"[crm_performance validate] {n['pass']} passed, {n['pending']} pending review, {n['fail']} failed, "
        f"{n['warn']} warnings, {n['skip']} skipped"
    )
    print("[crm_performance validate] passed=" + str(rep.passed) + " "
          + " ".join(f"{k}={s_['status']}" for k, s_ in rep.data["steps"].items()))  # fmt: skip
    return EXIT_OK if rep.passed else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
