"""crm_performance: extractor independence and agreement, consistency checks, graph guards, SHACL,
reconciliation, the 100-fact trace, determinism, the fetch update drills and the review scorer.

Fixture (tests/crm_performance/fixtures/edition_2026_1, a raw folder built by make_fixtures.py): SYNTHETIC. One
edition key (2026-1), seven pages of the two text renderings in the layout of real report pages (other pages
empty) but with made-up model numbers, family names and values, plus the FRINK / AccessGUDID lookups of the
renamed models and the fixture's own rule files (fixtures/.../rules, used through CRM_RULES_DIR). No report
text and no PDF anywhere: the fetch drills use generated dummy PDFs. No network.

Mutation tests: each changes one thing a real defect would change and asserts that the check meant to catch it
fails (and that the same check passes on the untouched data, so the failure is caused by the mutation).
"""

from __future__ import annotations

import ast
import copy
import csv
import json
import os
import random
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import OWL, XSD

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "sources" / "crm_performance"
FIX = Path(__file__).resolve().parent / "fixtures" / "edition_2026_1"
sys.path.insert(0, str(ROOT))

from common import validate as cv  # noqa: E402
from common.iri import CORE  # noqa: E402
from sources.crm_performance import agreement, consistency, corrections, cq, vocab  # noqa: E402
from sources.crm_performance import assemble as asm  # noqa: E402
from sources.crm_performance import transform as T  # noqa: E402
from sources.crm_performance import validate as V  # noqa: E402

ED = "2026-1"
REL = "https://bmedesign.org/device-reliability-kg/ns/"
FIX_PAGES = (19, 20, 40, 122, 128, 131, 135)
LEAD = "2077Q"  # the fixture's lead with a detail page (p122), summary rows (p128, p131) and GUDID records
SHIFTED = "LDA703"  # p128 row printed with its 1-year value in the FAMILY column (make_fixtures.Y1_IN_FAMILY)


@pytest.fixture(scope="module", autouse=True)
def fixture_rules():
    """the fixture's own adjudications / source anomalies / label corrections (its pages are not the report's)"""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("CRM_RULES_DIR", str(FIX / "rules"))
        yield


# ------------------------------------------------------------------------------------------------ fixtures
@pytest.fixture(scope="module")
def extracted():
    return T.extract_all(FIX, [ED], workers=1)


@pytest.fixture(scope="module")
def built(tmp_path_factory, extracted):
    out = tmp_path_factory.mktemp("out")
    stats = T.build(FIX, out, "20261209T000000Z", workers=1, extracted=copy.deepcopy(extracted))
    return out, stats


@pytest.fixture(scope="module")
def graph(built):
    g = Graph()
    for f in sorted(built[0].glob("*.nt")):
        g.parse(f, format="nt")
    return g


def merged_cells(extracted):
    cmp_ = agreement.compare(extracted["cells_a"], extracted["cells_b"])
    cells, _ = corrections.apply(cmp_["merged"])
    return cells


def page_sections(extracted):
    return {
        (p["edition"], int(p["page"])): vocab.normalise_section(p.get("section", ""))
        for p in extracted["pages_b"]
    }


def failing(cells, extracted, check):
    A = asm.assemble(cells, page_sections(extracted))
    pages = {(c["edition"], int(c["page"])) for c in cells}
    return consistency.evaluate(consistency.run(A), pages=pages)["hard"][check]["failing"]


def count(g: Graph, name: str) -> int:
    rows = cq.rdflib_select(g)(V.GUARDS[name])
    return int(next(iter(rows[0].values()))) if rows else 0


def one(g: Graph, cls: str) -> URIRef:
    return sorted(g.subjects(URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"), URIRef(REL + cls)))[0]


# ------------------------------------------------------------------------------------------------ independence
def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            out |= {f"{n.module}.{a.name}" for a in n.names} | {n.module or ""}
    return out


def test_parser_b_never_imports_parser_a():
    imp_b = _imports(SRC / "extract_layout.py")
    assert not any("extract_plumber" in i or "pdfplumber" in i for i in imp_b), imp_b
    imp_a = _imports(SRC / "extract_plumber.py")
    assert not any("extract_layout" in i for i in imp_a), imp_a


def test_no_pdf_committed():
    assert not [p for d in ("sources", "tests", "eval") for p in (ROOT / d).rglob("*.pdf")]


def test_fixture_is_synthetic_not_report_text():
    import gzip

    text = (FIX / "text" / f"{ED}.layout.txt").read_text(encoding="utf-8")
    pages = [p for p in text.split("\f") if p.strip()]
    assert len(pages) == len(FIX_PAGES) and all("SYNTHC FIXTURE NOTREALDATA SAMPLE" in p for p in pages)
    words = json.loads(gzip.open(FIX / "text" / f"{ED}.words.json.gz", "rt", encoding="utf-8").read())
    assert words["source"].startswith("synthetic fixture")
    assert [p["page"] for p in words["pages"] if p["words"]] == list(FIX_PAGES)
    blob = text + json.dumps(words, ensure_ascii=False)
    for real in (
        "ABBOTT",
        "Abbott",
        "7122Q",
        "CD3365-40Q",
        "PM2160",
        "Durata",
        "Quadra",
        "Optisure",
        "Endurity",
        "Riata",
    ):
        assert real not in blob, (
            real
        )  # model numbers and brands of the real report pages the layout came from
    eds = json.loads((FIX / "editions.json").read_text(encoding="utf-8"))["editions"]
    assert all(e["url"].startswith("https://example.invalid/") for e in eds)


# ------------------------------------------------------------------------------------------------ agreement
def test_extractors_agree_on_fixture_and_every_disagreement_is_adjudicated(built):
    ag = json.loads((built[0] / "extraction" / "agreement.json").read_text())
    s = ag["summary"]
    assert s["cells_union"] > 800 and s["agreement_rate"] > 0.98
    assert s["unresolved"] == 0 and not ag["stale_adjudications"]
    assert (
        s["disagreements"] > 0
    )  # the adjudicated pacemaker page with a stray column (p135) is in the fixture
    assert not ag["errors"]["A"]["unaccepted"] and not ag["errors"]["B"]["unaccepted"]


def test_mutation_parser_b_misreads_a_cell(extracted):
    cb = copy.deepcopy(extracted["cells_b"])
    c = next(c for c in cb if c["page"] == 40 and c["field"].endswith(".qty") and c["raw"] not in ("", "0"))
    c["raw"] = str(int(c["raw"].replace(",", "")) + 1)
    assert agreement.compare(extracted["cells_a"], extracted["cells_b"])["unresolved"] == []
    assert len(agreement.compare(extracted["cells_a"], cb)["unresolved"]) == 1


def test_mutation_adjudications_removed(extracted):
    assert agreement.compare(extracted["cells_a"], extracted["cells_b"], adjudications={})["unresolved"]


def test_mutation_stale_adjudication(extracted):
    adj = agreement.load_adjudications()
    k = (ED, 40, "gen_malf_us_with", "PM9999", "", "total.qty")
    adj[k] = {"decision": "use_a", "value": "", "reason": "test"}
    stale = agreement.compare(extracted["cells_a"], extracted["cells_b"], adjudications=adj)["stale"]
    assert [s["row"] for s in stale] == ["PM9999"]


def test_mutation_stale_label_correction(extracted):
    cells = agreement.compare(extracted["cells_a"], extracted["cells_b"])["merged"]
    _, info = corrections.apply(cells, [{"edition": ED, "page": "40", "table": "gen_malf_us_with",
                                         "printed_label": "NOPE", "corrected_label": "X", "reason": "test"}])  # fmt: skip
    assert info["stale"]


def test_unparsable_value_is_listed_and_detected(extracted):
    A = asm.assemble(merged_cells(extracted), page_sections(extracted))
    pages = {(ED, p) for p in FIX_PAGES}
    assert any(a["kind"] == "unparsable" and a["page"] in (20, "20") for a in A.anomalies)  # '8,8802'
    assert consistency.unparsable(A.anomalies, pages=pages)["unlisted"] == []
    assert consistency.unparsable(A.anomalies, exceptions={}, pages=pages)["unlisted"]


# ------------------------------------------------------------------------------------------------ consistency mutations
def _mutate(cells, page, field_end, value, row=None, cond=lambda c: True):
    cells = copy.deepcopy(cells)
    c = next(c for c in cells if int(c["page"]) == page and c["field"].endswith(field_end)
             and (row is None or c["row"] == row) and cond(c))  # fmt: skip
    c["raw"] = c["value"] = value
    return cells


def test_mutation_rate_does_not_match_count(extracted):
    cells = merged_cells(extracted)
    assert not failing(cells, extracted, "rate_matches_count")
    bad = _mutate(cells, 131, "total.rate", "9.99%", row="2333/2330")
    assert failing(bad, extracted, "rate_matches_count")


def test_mutation_categories_do_not_sum_to_total(extracted):
    cells = merged_cells(extracted)
    assert not failing(cells, extracted, "categories_sum_to_total")
    tot = next(
        c for c in cells if int(c["page"]) == 131 and c["row"] == "2333/2330" and c["field"] == "total.qty"
    )
    bad = _mutate(cells, 131, "total.qty", str(int(tot["value"].replace(",", "")) + 7), row="2333/2330")
    assert failing(bad, extracted, "categories_sum_to_total")


def test_mutation_survival_rises(extracted):
    cells = merged_cells(extracted)
    assert not failing(cells, extracted, "survival_non_increasing")
    pts = [c for c in cells if int(c["page"]) == 122 and c["field"].endswith("survival_probability")]
    last = max(pts, key=lambda c: int(c["field"].split(".")[1][1:]))
    bad = _mutate(cells, 122, last["field"], "100.00%")
    assert failing(bad, extracted, "survival_non_increasing")


def test_mutation_active_above_registered(extracted):
    cells = merged_cells(extracted)
    assert not failing(cells, extracted, "active_le_registered")
    bad = _mutate(cells, 122, "estimated_active_us_implants", "9,999,999")
    assert failing(bad, extracted, "active_le_registered")


def test_mutation_count_above_denominator(extracted):
    cells = merged_cells(extracted)
    assert not failing(cells, extracted, "count_le_denominator")
    bad = _mutate(cells, 131, "registered_us_implants", "3", row="2333/2330")
    assert failing(bad, extracted, "count_le_denominator")


def _cells_on(cells, page, row=None):
    return [c for c in cells if int(c["page"]) == page and (row is None or c["row"] == row)]


def test_mutation_detail_vs_summary_disagreement_is_a_hard_failure(extracted):
    """the same number printed on the detail page and in a summary table with different values fails unless listed"""
    cells = merged_cells(extracted)
    assert not failing(cells, extracted, "detail_vs_summary")
    y2 = next(c for c in _cells_on(cells, 128, LEAD) if c["field"] == "y2")
    worse = f"{Decimal(y2['value'].rstrip('%')) - Decimal('0.01')}%"  # still non-increasing
    bad = _mutate(cells, 128, "y2", worse, row=LEAD, cond=lambda c: c["field"] == "y2")
    fails = failing(bad, extracted, "detail_vs_summary")
    assert len(fails) == 1 and fails[0]["key"].startswith(f"{ED}|{LEAD}|all|overall|y2|")
    reg = next(c for c in _cells_on(cells, 131, LEAD) if c["field"] == "registered_us_implants")
    bad = _mutate(
        cells, 131, "registered_us_implants", f"{int(reg['value'].replace(',', '')) + 1:,}", row=LEAD
    )
    assert failing(bad, extracted, "detail_vs_summary")
    # listed in source_anomalies.csv (with its reason) -> excepted, not failing
    A = asm.assemble(bad, page_sections(extracted))
    viol = consistency.run(A)
    exc = {("detail_vs_summary", v["key"]): {"page": v["page"]} for v in viol["detail_vs_summary"]}
    pages = {(c["edition"], int(c["page"])) for c in bad}
    assert not consistency.evaluate(viol, exceptions=exc, pages=pages)["hard"]["detail_vs_summary"]["failing"]


def test_mutation_model_in_two_groups(extracted):
    """one physical model in two reporting groups of one edition would be counted twice (the 2535T/2535K case)"""
    cells = merged_cells(extracted)
    assert not failing(cells, extracted, "model_in_one_group")
    bad = copy.deepcopy(cells)
    for c in _cells_on(bad, 128, LEAD):
        c["row"] = f"{LEAD}/2073Q"  # the lead printed as part of another group's label on one page
    assert {f["key"] for f in failing(bad, extracted, "model_in_one_group")} >= {f"{ED}|{LEAD}"}


def test_reprinted_survival_table_is_detected_and_not_loaded(extracted):
    """an EXCLUDING table that repeats the INCLUDING table of its page cell for cell (2025-2 p145)"""
    cells = [c for c in merged_cells(extracted) if not (int(c["page"]) == 128 and c["table"] == "surv")]
    surv = [c for c in merged_cells(extracted) if int(c["page"]) == 128 and c["table"] == "surv"]
    incl = [{**c, "table": "surv_incl"} for c in surv]
    excl = [{**c, "table": "surv_excl"} for c in surv]
    assert asm.reprinted_tables(incl + excl) == {(ED, 128, "surv_excl"): "surv_incl"}
    assert failing(cells + incl + excl, extracted, "survival_table_reprinted")
    A = asm.assemble(cells + incl + excl, page_sections(extracted))
    assert not [k for k in A.survival if k[2:5] == ("all", "excluding_normal_battery_depletion", "summary_table")
                and int(A.survival[k].page) == 128]  # fmt: skip
    k = next(i for i, c in enumerate(excl) if c["field"] == "y1")
    excl[k] = {**excl[k], "value": "1.00%", "raw": "1.00%"}  # a genuinely different EXCLUDING table
    assert asm.reprinted_tables(incl + excl) == {}


def test_y1_printed_in_family_column_is_read_as_year_1(extracted):
    """the 2024-1 p156 / 2025-1 p165 layout: 1-year value in the FAMILY column, the rest one column left"""
    for side in ("cells_a", "cells_b"):
        row = {c["field"]: c["raw"] for c in _cells_on(extracted[side], 128, SHIFTED)}
        assert row.get("layout.y1_in_family_column") == "yes" and "family" not in row, side
        assert (row["y1"], row["y2"], row["y9"]) == ("98.25%", "97.62%", "91.67%") and "y10" not in row, side
    A = asm.assemble(merged_cells(extracted), page_sections(extracted))
    assert [
        a for a in A.anomalies if a["kind"] == "survival_y1_in_family_column" and a["page"] in (128, "128")
    ]


def test_mutation_parser_reads_y1_in_family_column_the_old_way(extracted):
    """a parser that takes the FAMILY-column percent as the family name shifts every year by one: caught"""
    cb = []
    for c in extracted["cells_b"]:
        if int(c["page"]) == 128 and c["row"] == SHIFTED:
            if c["field"] == "layout.y1_in_family_column":
                continue
            if c["field"] == "y1":
                c = {**c, "field": "family"}
            elif c["field"][:1] == "y":
                c = {**c, "field": f"y{int(c['field'][1:]) - 1}"}
        cb.append(c)
    assert agreement.compare(extracted["cells_a"], extracted["cells_b"])["unresolved"] == []
    assert len(agreement.compare(extracted["cells_a"], cb)["unresolved"]) >= 8


def test_stale_value_under_last_year_header_is_not_year_11(extracted, graph):
    """regression for 2025-1 5610 (review item C53): a row printed with its 1-year value in the FAMILY column
    that fills every year column has one value more than year headers; the one under "10 YEAR" reprints the
    previous edition's 10-year value (18 of 18 such rows in 2024-1 / 2025-1). It is listed, not loaded as y11,
    and y1 .. y10 keep the D19 reading (make_fixtures.STALE_LAST, on the fixture's lead)"""
    for side in ("cells_a", "cells_b"):
        row = {c["field"]: c["raw"] for c in _cells_on(extracted[side], 128, LEAD)}
        assert row.get("layout.y1_in_family_column") == "yes" and "family" not in row, side
        assert (row["y1"], row["y10"], row["layout.stale_last_year_column"]) == (
            "98.84%",
            "94.63%",
            "94.84%",
        ), side
        assert "y11" not in row, side
    A = asm.assemble(merged_cells(extracted), page_sections(extracted))
    stale = [a for a in A.anomalies if a["kind"] == "survival_stale_last_year_column"]
    assert [(a["row"], a["value"]) for a in stale] == [(LEAD, "94.84%")]
    summ = sorted(int(k[5][1:]) for k in A.survival if k[1] == LEAD and k[4] == "summary_table")
    assert summ == list(range(1, 11))
    pct = URIRef(REL + "survivalPercent")
    curve = f"/survival/2026_1/{LEAD.lower()}/all/summary_table/overall/y"
    years = sorted(int(str(s).rsplit("/y", 1)[1]) for s in graph.subjects(pct, None) if curve in str(s))
    assert years == list(range(1, 11))


def test_mutation_stale_value_read_as_year_11_is_caught(extracted, tmp_path):
    """the reading before this fix (the value under the last year header taken as y11) fails twice: the curve
    rises (hard check survival_non_increasing) and the positional trace finds a summary value beyond the table's
    last year column"""
    ex = copy.deepcopy(extracted)
    for k in ("cells_a", "cells_b"):
        for c in ex[k]:
            if int(c["page"]) == 128 and c["row"] == LEAD and c["field"] == "layout.stale_last_year_column":
                c["field"] = "y11"
    cells = merged_cells(ex)
    assert failing(cells, ex, "survival_non_increasing")
    T.build(FIX, tmp_path, "20261209T000000Z", workers=1, extracted=ex)
    g = Graph()
    for f in sorted(tmp_path.glob("*.nt")):
        g.parse(f, format="nt")
    ta = V.trace_all(cq.rdflib_select(g), FIX)
    beyond = [f for f in ta["failures"] if "beyond the table's last year column" in json.dumps(f)]
    assert not ta["ok"] and len(beyond) == 1 and beyond[0]["kind"] == "survival_percent"


def test_trace_last_year_header():
    from sources.crm_performance import trace

    hdr = " MODELS     FAMILY     1 YEAR   2 YEAR   3 YEAR   10 YEAR"
    assert trace.last_year_header(["x", hdr]) == 10
    assert trace.last_year_header(["YEAR  2  4  6  AT 74 MONTHS"]) is None


def test_mutation_column_shift_caught_by_positional_trace(graph):
    """survival values moved one column (each interval given the next interval's value, the defect of D19): every
    value is still printed on the cited page, so only the column-aware trace can see it"""
    sel = cq.rdflib_select(graph)
    assert V.trace_all(sel, FIX)["ok"]
    g = Graph()
    for t in graph:
        g.add(t)
    pct = URIRef(REL + "survivalPercent")
    curve = f"/survival/2026_1/{LEAD.lower()}/all/detail_page/overall/y"
    pts = sorted((int(str(s).rsplit("/y", 1)[1]), s, o) for s, o in g.subject_objects(pct) if curve in str(s))
    assert len(pts) >= 6
    for (_i, s, _o), (_j, _s2, o2) in zip(pts, pts[1:], strict=False):
        g.set((s, pct, o2))
    ta = V.trace_all(cq.rdflib_select(g), FIX)
    surv = [f for f in ta["failures"] if f["kind"].startswith("survival")]
    assert not ta["ok"] and len(surv) >= len(pts) - 1
    assert all(f["value_on_page"] and f["model_on_page"] for f in surv)  # a value-only trace would pass


# ------------------------------------------------------------------------------------------------ graph guards
def test_guards_pass_on_fixture_graph(graph):
    for name in V.GUARDS:
        assert count(graph, name) == 0, name


@pytest.mark.parametrize(
    "guard,mutate",
    [
        ("sameas_used", lambda g: g.add((one(g, "DeviceModel"), OWL.sameAs, URIRef("https://example.org/x")))),
        ("count_not_integer", lambda g: _retype(g, "quantity", XSD.decimal)),
        ("rate_not_decimal", lambda g: _retype(g, "ratePercent", XSD.integer)),
        ("float_or_double_literal", lambda g: g.add((one(g, "DeviceModel"), URIRef(REL + "x"), Literal(1.5)))),
        ("typed_node_without_provenance", lambda g: g.remove((one(g, "DeviceModel"), CORE.sourceDataset, None))),
        ("printed_fact_without_page", lambda g: g.remove((one(g, "MalfunctionCount"), URIRef(REL + "sourcePage"), None))),
        ("zero_written_for_not_reported", lambda g: g.set((one(g, "MalfunctionCount"), URIRef(REL + "reportStatus"),
                                                           Literal("not_reported")))),
        ("reported_count_without_quantity", lambda g: g.remove((one(g, "MalfunctionCount"), URIRef(REL + "quantity"), None))),
        ("dangling_internal_iri", lambda g: g.add((one(g, "DeviceModel"), URIRef(REL + "x"),
                                                   URIRef("https://bmedesign.org/device-reliability-kg/id/model/nope")))),
        ("link_missing_endpoint", lambda g: g.remove((one(g, "LinkAssertion"), URIRef(REL + "evidence"), None))),
        ("observation_without_model", lambda g: g.remove((one(g, "PerformanceObservation"), URIRef(REL + "observedModel"), None))),
    ],
)  # fmt: skip
def test_mutation_graph_guard(graph, guard, mutate):
    g = Graph()
    for t in graph:
        g.add(t)
    assert count(g, guard) == 0
    mutate(g)
    assert count(g, guard) > 0


def _retype(g: Graph, prop: str, dt):
    s, p, o = sorted(g.triples((None, URIRef(REL + prop), None)))[0]
    g.remove((s, p, o))
    g.add((s, p, Literal(str(o), datatype=dt)))


def test_every_typed_node_has_provenance(graph):
    typed = {s for s, o in graph.subject_objects(URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"))
             if str(o).startswith(REL)}  # fmt: skip
    assert typed and all((s, CORE.sourceDataset, None) in graph for s in typed)


# ------------------------------------------------------------------------------------------------ SHACL
@pytest.fixture(scope="module")
def shacl_sample(graph, tmp_path_factory):
    keep = (
        "/model/",
        "/link/",
        "/edition/",
        "/count/2026_1/2077q/",
        "/observation/2026_1/2077q/",
        "/dataset/",
        "/device-type/",
        "/failure-mode/",
        "/harmonised-class/",
        "/scheme/",
        "/clinical-category/",
    )
    g = Graph()
    for s, p, o in graph:
        if any(k in str(s) for k in keep):
            g.add((s, p, o))
    return g


def _shacl(g: Graph, tmp: Path) -> dict:
    f = tmp / "sample.nt"
    g.serialize(f, format="nt")
    return cv.shacl_validate([f], SRC / "shapes.ttl", SRC / "ontology.ttl")


def test_shacl_conforms_and_mutation_breaks_it(shacl_sample, tmp_path):
    assert _shacl(shacl_sample, tmp_path)["ok"]
    g = Graph()
    for t in shacl_sample:
        g.add(t)
    link = one(g, "LinkAssertion")
    g.set((link, URIRef(REL + "linkObject"), URIRef("https://example.org/not-a-gudid-record")))
    res = _shacl(g, tmp_path)
    assert not res["ok"] and res["violations"] >= 1


# ------------------------------------------------------------------------------------------------ reconciliation + trace
def test_reconciliation_parser_b_vs_graph_and_mutation(graph, extracted):
    sel = cq.rdflib_select(graph)
    cmp_ = agreement.compare(extracted["cells_a"], extracted["cells_b"])
    dis = {agreement.key(d["key"]) for d in cmp_["disagreements"]}
    decided = {agreement.key(c): c["value"] for c in cmp_["merged"]}
    cb = []
    for c in extracted["cells_b"]:
        k = agreement.key(c)
        if k in dis:
            if k not in decided:
                continue
            c = {**c, "raw": decided[k]}
        cb.append(c)
    exp = V.parser_b_totals(cb, {})
    assert cv.reconcile(exp, V.graph_totals(sel))["ok"]
    g = Graph()
    for t in graph:
        g.add(t)
    s, p, o = sorted(t for t in g.triples((None, URIRef(REL + "registeredUsImplants"), None))
                     if (t[0], URIRef(REL + "hasDetailPage"), Literal(True)) in g)[0]  # fmt: skip
    g.set((s, p, Literal(int(o) + 1, datatype=XSD.integer)))
    assert not cv.reconcile(exp, V.graph_totals(cq.rdflib_select(g)))["ok"]


def test_trace_100_seeded_facts_to_their_page(graph):
    tr = V.trace_facts(cq.rdflib_select(graph), FIX, n=100)
    assert tr["traced"] == 100 and tr["ok"], tr["failures"][:5]


def test_mutation_trace_catches_a_wrong_page(graph):
    g = Graph()
    for t in graph:
        g.add(t)
    for s, p, _o in list(g.triples((None, URIRef(REL + "sourcePage"), None))):
        if "/count/" in str(s):
            g.set((s, p, Literal(19, datatype=XSD.integer)))  # every count cited to a generator detail page
    tr = V.trace_facts(cq.rdflib_select(g), FIX, n=100)
    assert not tr["ok"] and any(f["kind"] == "malfunction_quantity" for f in tr["failures"])


def test_trace_every_fact_and_mutation_drops_attribute_citations(graph):
    ta = V.trace_all(cq.rdflib_select(graph), FIX)
    assert ta["ok"] and ta["facts"] > 200, ta["failures"][:5]
    cites = set(
        graph.subjects(
            URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"), URIRef(REL + "AttributeCitation")
        )
    )
    assert cites  # summary-only models: registered implants printed on another page than the observation's
    g = Graph()
    for t in graph:
        if t[0] not in cites:
            g.add(t)
    assert not V.trace_all(cq.rdflib_select(g), FIX)["ok"]


# ------------------------------------------------------------------------------------------------ determinism + outputs
def test_determinism_identical_sorted_ntriples(built, extracted, tmp_path):
    out2 = tmp_path / "out2"
    T.build(FIX, out2, "20261209T000000Z", workers=1, extracted=copy.deepcopy(extracted))
    a, b = sorted(built[0].glob("*.nt")), sorted(out2.glob("*.nt"))
    assert V.nt_sha256(a) == V.nt_sha256(b)
    for name in ("category_year.csv", "ml_features.csv", "links.csv"):
        assert (built[0] / name).read_bytes() == (out2 / name).read_bytes(), name


def test_category_year_contract(built):
    with open(built[0] / "category_year.csv", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert rows and list(rows[0])[:2] == ["product_code", "year"]
    keys = [(r["product_code"], r["year"]) for r in rows]
    assert len(keys) == len(set(keys))
    for r in rows:
        assert r["product_code"].isalpha() and len(r["product_code"]) == 3 and r["year"] == "2026"
        assert int(r["models_reported"]) >= 1


def test_ml_features_dictionary_covers_every_column(built):
    with open(built[0] / "ml_features.csv", encoding="utf-8") as fh:
        cols = next(csv.reader(fh))
    with open(built[0] / "ml_features.dictionary.csv", encoding="utf-8") as fh:
        described = {r["column"] for r in csv.DictReader(fh)}
    assert set(cols) <= described


def test_ml_features_roles_labels_and_split_note(built):
    with open(built[0] / "ml_features.dictionary.csv", encoding="utf-8") as fh:
        d = {r["column"]: r for r in csv.DictReader(fh)}
    with open(built[0] / "ml_features.csv", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert {r["role"] for r in d.values()} == {
        "identifier",
        "feature",
        "outcome_adjacent",
        "outcome",
        "label",
        "quality",
    }
    assert d["label_any_malfunction"]["role"] == "label" and d["group_id"]["role"] == "identifier"
    assert all(d[c]["role"] in ("feature", "outcome") for c in d if c.endswith("_delta"))
    assert "surv_y11" not in d and all(c in d for c in rows[0])
    keys = [(r["model"], r["edition"]) for r in rows]
    assert len(keys) == len(set(keys))  # one row per model per edition
    assert all(r["label_check_printings"] == "0" for r in rows)  # the fixture's two printings agree
    assert all(r["group_id"] for r in rows)
    md = (built[0] / "ml_features.dictionary.md").read_text(encoding="utf-8")
    assert "group_id" in md and "leak" in md.lower()


# Default model inputs. A column becomes one only by being added here on purpose, after asking whether it can leak
# the labels of its own edition (advisories, active implants and the advisory split are outcome_adjacent, D17).
ML_FEATURE_ALLOWLIST = {
    "edition_year", "edition_number", "is_last_edition_of_year", "device_type", "family", "us_approval_month",
    "years_since_approval", "group_size", "registered_us_implants", "registered_us_implants_delta", "worldwide_sales",
    "gudid_records", "product_codes",
}  # fmt: skip


def test_ml_feature_columns_are_allow_listed(built):
    with open(built[0] / "ml_features.dictionary.csv", encoding="utf-8") as fh:
        d = {r["column"]: r["role"] for r in csv.DictReader(fh)}
    assert {c for c, role in d.items() if role == "feature"} == ML_FEATURE_ALLOWLIST
    assert {"number_of_us_advisories", "advisory_registered_us_implants", "active_share",
            "estimated_active_us_implants", "populations"} == {c for c, role in d.items() if role == "outcome_adjacent"}  # fmt: skip
    md = (built[0] / "ml_features.dictionary.md").read_text(encoding="utf-8")
    assert "outcome_adjacent" in md and "quality" in md


def test_mutation_count_printed_differently_is_flagged_in_graph_and_ml_table(extracted, tmp_path):
    """the lead's US Total is printed on its detail page (p122) and in the summary table (p131). Make the detail
    page say one less: the graph keeps the detail value (D5) and carries the other printing; the ML row is flagged
    and gives the total under the other printing; the trace checks each value on its own page."""
    ex = copy.deepcopy(extracted)
    for k in ("cells_a", "cells_b"):
        (c,) = [
            c for c in ex[k] if int(c["page"]) == 122 and c["row"] == LEAD and c["field"] == "malf.total.qty"
        ]
        printed = int(c["raw"].replace(",", ""))
        c["raw"] = str(printed - 1)
    T.build(FIX, tmp_path, "20261209T000000Z", workers=1, extracted=ex)
    g = Graph()
    for f in sorted(tmp_path.glob("*.nt")):
        g.parse(f, format="nt")
    rel = lambda n: URIRef(REL + n)  # noqa: E731
    (node,) = g.subjects(rel("quantityInOtherPrinting"), None)
    assert g.value(node, rel("quantity")).toPython() == printed - 1
    assert g.value(node, rel("quantityInOtherPrinting")).toPython() == printed
    assert g.value(node, rel("otherPrintingPage")).toPython() == 131
    assert str(g.value(node, rel("otherPrintingTable"))) == "lead_malf_us"
    with open(tmp_path / "ml_features.csv", encoding="utf-8") as fh:
        (row,) = [r for r in csv.DictReader(fh) if r["model"] == LEAD]
    assert row["printings_disagree_label_totals"] == "1" and row["label_check_printings"] == "1"
    assert int(row["us_malfunctions_total_other_printing"]) == int(row["us_malfunctions_total"]) + 1
    with open(tmp_path / "ml_features.csv", encoding="utf-8") as fh:
        assert all(r["label_check_printings"] == "0" for r in csv.DictReader(fh) if r["model"] != LEAD)
    ta = V.trace_all(cq.rdflib_select(g), FIX)
    assert ta["by_kind"]["malfunction_quantity_other_printing"] == {
        "facts": 1,
        "failing": 0,
        "on_page_but_wrong_position": 0,
    }
    # the changed detail value is not printed on p122: only that fact fails
    assert [f["kind"] for f in ta["failures"]] == ["malfunction_quantity"]


def test_validate_reports_human_review_as_pending(built, tmp_path):
    """step 5 has no verdicts yet: PENDING, not pass, and the run summary says so"""
    r = subprocess.run([sys.executable, "-I", str(SRC / "validate.py"), "--run-dir", str(tmp_path / "run"), "--mode", "full",
                        "--source-dir", str(tmp_path), "--raw-dir", str(FIX), "--out-dir", str(built[0])],
                       capture_output=True, text=True, timeout=600, env={**os.environ, "CRM_RULES_DIR": str(FIX / "rules")})  # fmt: skip
    rep = json.loads((tmp_path / "run" / "validation.json").read_text())
    step = rep["steps"]["human_spot_check"]
    assert step["status"] == "pending" and [c["status"] for c in step["checks"]] == ["pending"]
    assert rep["summary"]["pending"] == 1 and "1 pending review" in r.stdout


def test_counts_are_integers_rates_decimals_no_floats(graph):
    for _s, p, o in graph:
        if isinstance(o, Literal) and o.datatype in (XSD.float, XSD.double):
            pytest.fail(f"float literal on {p}")
    assert all(o.datatype == XSD.integer for o in graph.objects(None, URIRef(REL + "quantity")))
    assert all(o.datatype == XSD.decimal for o in graph.objects(None, URIRef(REL + "ratePercent")))


def test_lead_linked_by_length_suffixed_catalog_number(built):
    with open(built[0] / "links.csv", encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["model"] == LEAD]
    assert rows and {r["method"] for r in rows} == {"lead-length"}
    assert all(
        r["catalog_number"].startswith(LEAD + "-") or r["model_number"].startswith(LEAD + "-") for r in rows
    )


def test_printed_designation_link_and_no_general_suffix_rule():
    """5157 links to the GUDID record '5157M/S' only because the report prints that designation (cited)"""
    from sources.crm_performance import linking

    des = linking.printed_designations()
    assert set(des) == {"5157", "5357"} and all(
        r["designation"] == m + "M/S" and r["page"] for m, r in des.items()
    )
    fr = "https://bmedesign.org/medical-device-kg/id/udi/"
    sj = "ST. JUDE MEDICAL, INC."
    dev = {fr + k: {"device": fr + k, "record_key": k, "model_number": mn, "catalog_number": mn, "company": sj}
           for k, mn in (("a", "5157M/S"), ("b", "7120Q"))}  # fmt: skip
    m = [{"model": "5157", "device": fr + "a", "how": "printed-designation", "company": sj}]
    res = linking.resolve(["5157", "7120"], m, dev, {})
    (link,) = res["links"]
    assert (
        link["model"] == "5157" and link["method"] == "printed-designation" and "5157M/S" in link["evidence"]
    )
    assert [u["model"] for u in res["unresolved"]] == ["7120"]  # 7120Q is another model, never a suffix match


# ------------------------------------------------------------------------------------------------ fetch drills
def _pdf(path: Path, body: bytes = b"x", eof: bool = True):
    path.write_bytes(b"%PDF-1.4\n%" + body * 60_000 + (b"\n%%EOF\n" if eof else b"\n"))


def _index(offline: Path, eds: list[tuple[str, int, str]]):
    links = "".join(f'<li><a href="/docs/{fn}">{lab} Edition {y}</a></li>' for lab, y, fn in eds)
    (offline / "index.html").write_text(f"<html><body><ul>{links}</ul></body></html>", encoding="utf-8")


def _fetch(src_dir: Path, offline: Path, run: str, mode: str, prev: str | None = None) -> int:
    env = {**os.environ, "CRM_OFFLINE_DIR": str(offline), "CRM_STAGES": "pdf"}
    args = [sys.executable, "-I", str(SRC / "fetch.py"), "--run-dir", str(src_dir / "runs" / run), "--mode", mode,
            "--source-dir", str(src_dir)] + (["--prev-run-id", prev] if prev else [])  # fmt: skip
    return subprocess.run(args, env=env, capture_output=True, text=True, timeout=120).returncode


def test_update_drill(tmp_path):
    from common.manifest import commit_cursor, read_cursor

    off, S = tmp_path / "upstream", tmp_path / "crm"
    off.mkdir()
    _pdf(off / "a.pdf", b"a")
    _pdf(off / "b.pdf", b"b")
    _index(off, [("Second", 2025, "a.pdf"), ("First", 2026, "b.pdf")])
    assert _fetch(S, off, "R1", "full") == 0
    commit_cursor(S)
    eds = json.loads((S / "raw" / "R1" / "editions.json").read_text())["editions"]
    assert [e["key"] for e in eds] == ["2025-2", "2026-1"] and all(len(e["sha256"]) == 64 for e in eds)

    # unchanged upstream -> exit 3, cursor untouched
    before = read_cursor(S)
    assert _fetch(S, off, "R2", "update", "R1") == 3
    assert read_cursor(S) == before

    # a new edition -> exit 0, only it is new
    _pdf(off / "c.pdf", b"c")
    _index(off, [("Second", 2025, "a.pdf"), ("First", 2026, "b.pdf"), ("Second", 2026, "c.pdf")])
    assert _fetch(S, off, "R3", "update", "R1") == 0
    st = {
        e["key"]: e["status"]
        for e in json.loads((S / "raw" / "R3" / "editions.json").read_text())["editions"]
    }
    assert st == {"2025-2": "unchanged", "2026-1": "unchanged", "2026-2": "new"}
    commit_cursor(S)

    # a corrupted (truncated) PDF upstream -> refused, exit 1, no pending cursor written
    _pdf(off / "c.pdf", b"c", eof=False)
    assert _fetch(S, off, "R4", "update", "R3") == 1
    assert not (S / "cursor.pending.json").exists()
    log = json.loads((S / "runs" / "R4" / "manifest.json").read_text())
    assert "refused" in json.dumps(log)


def test_html_error_page_refused(tmp_path):
    off, S = tmp_path / "upstream", tmp_path / "crm"
    off.mkdir()
    (off / "a.pdf").write_bytes(b"<html>" + b"x" * 60_000 + b"</html>")
    _index(off, [("Second", 2025, "a.pdf")])
    assert _fetch(S, off, "R1", "full") == 1


# ------------------------------------------------------------------------------------------------ review sheet
def test_review_sheet_blind_and_scored(tmp_path):
    from eval.review import crm_performance_review as RV

    with open(RV.SHEET, encoding="utf-8") as fh:
        sheet = list(csv.DictReader(fh))
    with open(RV.KEY, encoding="utf-8") as fh:
        key = {r["item_id"]: r for r in csv.DictReader(fh)}
    assert list(sheet[0]) == RV.COLUMNS
    assert (
        sum(r["check_type"] == "cell" for r in sheet) == 60
        and sum(r["check_type"] == "gudid_link" for r in sheet) == 40
    )
    assert sum(key[r["item_id"]]["is_decoy"] == "True" for r in sheet) == RV.N_DECOY
    assert not any(c in RV.COLUMNS for c in ("system_value", "is_decoy", "link_method"))  # blind
    assert RV.score() is None  # nothing filled in yet
    rng = random.Random(1)
    filled = []
    for r in sheet:
        r = dict(r)
        truth = "no" if key[r["item_id"]]["is_decoy"] == "True" else "yes"
        r["verdict"] = truth if r["item_id"] not in ("C01", "L01") else ("no" if truth == "yes" else "yes")
        r["reviewer"] = rng.choice(["a", "b"])
        filled.append(r)
    p = tmp_path / "filled.csv"
    with open(p, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=RV.COLUMNS)
        w.writeheader()
        w.writerows(filled)
    res = RV.score([p])
    n_cells = 60 - RV.N_DECOY
    wrong_cell = 0 if key["C01"]["is_decoy"] == "True" else 1
    assert res["cell_accuracy"]["n"] == n_cells and res["cell_accuracy"]["correct"] == n_cells - wrong_cell
    assert res["link_precision"]["n"] == 40 and res["link_precision"]["correct"] == 39
    assert Decimal(str(res["decoy_detection"]["precision"])) <= 1


def test_eda_runs_on_fixture(tmp_path):
    raw = tmp_path / "raw"
    shutil.copytree(FIX, raw)
    r = subprocess.run([sys.executable, "-I", str(SRC / "eda" / "run_eda.py"), "--run-dir", str(tmp_path / "run"),
                        "--mode", "full", "--raw-dir", str(raw), "--source-dir", str(tmp_path)],
                       capture_output=True, text=True, timeout=120)  # fmt: skip
    assert r.returncode == 0, r.stderr
    s = json.loads((tmp_path / "run" / "eda_summary.json").read_text())
    assert s["editions_in_scope"] == [ED] and s["per_edition"][ED]["detail_pages"] == 4


def test_family_conformance(built, graph):
    """kgctl: the 0-1 link score is matchScore, every core:retrievedAt is one xsd:date, and void.ttl has the
    family fields; its licence is honestly not CC0 (facts from an All Rights Reserved report: PI decision)."""
    from common.void import problems

    ns = "https://bmedesign.org/device-reliability-kg/ns/"
    preds = set(graph.predicates())
    assert URIRef(ns + "matchScore") in preds and URIRef(ns + "confidence") not in preds
    dts = {o.datatype for o in graph.objects(None, CORE.retrievedAt)}
    assert dts == {XSD.date}
    void_text = (built[0] / "void.ttl").read_text()
    probs = problems(void_text)
    assert len(probs) == 1 and "licence" in probs[0]
    # one top dataset, the IRI the data links its edition subsets to, carrying the hand-kept rights text
    from rdflib.namespace import DCTERMS

    from common.void import VOID, top_datasets
    from sources.crm_performance import iri as crm_iri

    top = crm_iri.dataset("crm-performance")
    assert top_datasets(void_text) == {top}
    assert set(graph.subjects(VOID.subset, None)) == {top}
    vg = Graph().parse(data=void_text, format="turtle")
    assert "All Rights Reserved" in str(vg.value(top, DCTERMS.rights)) and vg.value(top, DCTERMS.description)
