"""crm_performance: extractor independence and agreement, consistency checks, graph guards, SHACL,
reconciliation, the 100-fact trace, determinism, the fetch update drills and the review scorer.

Fixtures (tests/crm_performance/fixtures/edition_2026_1, a raw folder built by make_fixtures.py): one edition (2026-1), six pages of
the two text renderings (other pages emptied, so page numbers are the PDF's) and the FRINK / AccessGUDID
lookups of the models on them. No PDF anywhere: the fetch drills use generated dummy PDFs. No network.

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


# ------------------------------------------------------------------------------------------------ agreement
def test_extractors_agree_on_fixture_and_every_disagreement_is_adjudicated(built):
    ag = json.loads((built[0] / "extraction" / "agreement.json").read_text())
    s = ag["summary"]
    assert s["cells_union"] > 800 and s["agreement_rate"] > 0.98
    assert s["unresolved"] == 0 and not ag["stale_adjudications"]
    assert s["disagreements"] > 0  # the adjudicated PM2160 page (p135) is in the fixture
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
    pages = {(ED, p) for p in (19, 20, 40, 122, 131, 135)}
    assert any(a["kind"] == "unparsable" and a["page"] in (20, "20") for a in A.anomalies)  # '5,5517'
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
    bad = _mutate(cells, 131, "total.rate", "9.99%", row="7000/7001")
    assert failing(bad, extracted, "rate_matches_count")


def test_mutation_categories_do_not_sum_to_total(extracted):
    cells = merged_cells(extracted)
    assert not failing(cells, extracted, "categories_sum_to_total")
    tot = next(
        c for c in cells if int(c["page"]) == 131 and c["row"] == "7000/7001" and c["field"] == "total.qty"
    )
    bad = _mutate(cells, 131, "total.qty", str(int(tot["value"].replace(",", "")) + 7), row="7000/7001")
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
    bad = _mutate(cells, 131, "registered_us_implants", "3", row="7000/7001")
    assert failing(bad, extracted, "count_le_denominator")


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
        "/count/2026_1/7122q/",
        "/observation/2026_1/7122q/",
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


def test_counts_are_integers_rates_decimals_no_floats(graph):
    for _s, p, o in graph:
        if isinstance(o, Literal) and o.datatype in (XSD.float, XSD.double):
            pytest.fail(f"float literal on {p}")
    assert all(o.datatype == XSD.integer for o in graph.objects(None, URIRef(REL + "quantity")))
    assert all(o.datatype == XSD.decimal for o in graph.objects(None, URIRef(REL + "ratePercent")))


def test_lead_linked_by_length_suffixed_catalog_number(built):
    with open(built[0] / "links.csv", encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["model"] == "7122Q"]
    assert rows and {r["method"] for r in rows} == {"lead-length"}
    assert all(
        r["catalog_number"].startswith("7122Q-") or r["model_number"].startswith("7122Q-") for r in rows
    )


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
