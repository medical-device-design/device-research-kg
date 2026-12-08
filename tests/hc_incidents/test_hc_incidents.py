"""Unit tests for sources/hc_incidents on a tiny hand-made extract (no network, no Jena)."""

from __future__ import annotations

import json
import zipfile
from collections import Counter
from pathlib import Path

import pandas as pd
import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDFS, XSD

from common import validate as v
from sources.hc_incidents import fetch, matching, transform
from sources.hc_incidents import validate as hv
from sources.hc_incidents.extract import parse_code_table, read_all, resolve_retired, split_roles

FIX = Path(__file__).parent / "fixtures"
HCI = "https://bmedesign.org/hc-device-incidents-kg/ns/"
ID = "https://bmedesign.org/hc-device-incidents-kg/id/"


class RdflibStore:
    """Same select/count interface as LocalTDB, backed by rdflib (for tests)."""

    def __init__(self, g: Graph):
        self.g = g

    def select(self, q: str, max_limit=None):
        return [{k: str(val) for k, val in r.asdict().items()} for r in self.g.query(q)]

    def count(self, q: str) -> int:
        rows = self.select(q)
        return int(float(next(iter(rows[0].values())))) if rows and rows[0] else 0


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    summary = transform.build(
        FIX / "extract",
        FIX / "frink" / "product_codes.tsv",
        out,
        "20261208T000000Z",
        "2026-12-08T21:24:45Z",
        {"extract_folder_date": "2026-07-31", "sha256": "ab" * 32},
    )
    g = Graph()
    for f in sorted(out.glob("*.nt")):
        g.parse(f, format="nt")
    return out, summary, g


# ---------------- matcher ----------------
def test_tokens_normalise_order_plural_abbrev():
    assert matching.tokens("ANALYZER, GAS (ANESTHETIC CONC.)") == matching.tokens(
        "Gas analyzers, anesthetic concentration"
    )
    assert "ACCESSORY" in matching.tokens("CATHETER ACCY")


def test_classify_fixture_codes():
    pref = read_all(FIX / "extract")["PREF_NAME_CODE_TABLE"]
    fda = matching.load_fda_codes(FIX / "frink" / "product_codes.tsv")
    m = matching.classify_all(pref, fda).set_index("pref_code")
    assert m.loc["80FRN", "rule"] == "agree/panel-agree" and m.loc["80FRN", "linked"]
    assert m.loc["84QKQ", "rule"] == "collision/hc-own-letter-range" and not m.loc["84QKQ", "linked"]
    assert m.loc["74MAF", "rule"] == "partial/panel-unknown" and m.loc["74MAF", "linked"]
    assert m.loc["79ZZZ", "match_class"] == "hc_general_code" and not m.loc["79ZZZ", "linked"]
    assert m.loc["73AAC", "match_class"] == "no_fda_code"


def test_specialty_agreement_uses_panel_and_cfr_fallback():
    assert matching.specialty_agree("80", "General Hospital", None) is True
    assert matching.specialty_agree("84", "Pathology", None) is False
    assert matching.specialty_agree("88", "Unknown", "864") is True
    assert matching.specialty_agree("99", "Unknown", None) is None


# ---------------- extract helpers ----------------
def test_code_table_parsing_and_retired_chains():
    t = parse_code_table(read_all(FIX / "extract")["PATIENT_DEVICE_CODE_TABLE"]).set_index("id")
    assert t.loc["11", "imdrf"] == "A0401" and t.loc["11", "term"] == "Break"
    assert t.loc["12", "retired"] and t.loc["12", "replacement_id"] == "11"
    assert t.loc["16", "placeholder"]
    res = resolve_retired(t.reset_index())
    assert res["final"] == {"12": "11", "13": "11", "14": None}
    assert res["stats"]["resolved_in_2_hop"] == 1


def test_split_roles():
    assert split_roles("(MANUFACTURER, IMPORTER)") == ["MANUFACTURER", "IMPORTER"]


# ---------------- transform ----------------
def test_counts_and_raw_side(built):
    out, s, g = built
    st = s["stats"]
    assert st["incidents"] == 4 and st["incident_devices"] == 6 and st["incident_device_duplicate_rows"] == 1
    assert st["incident_company_roles"] == 5
    assert st["links_accepted"] == 2 and st["links_rejected"] == 1
    assert st["imdrf_stub_codes"] == 2  # E01 and C06 are not in the table
    assert st["severity_blank"] == 1 and st["INC_AWARE_DT_invalid_dropped"] == 1
    assert s["raw"]["deaths"] == 1 and s["raw"]["injuries"] == 1
    assert s["writer"]["violations"] == {}


def test_every_record_has_one_label(built):
    _, _, g = built
    labels = Counter(s for s, _, _ in g.triples((None, RDFS.label, None)))
    assert max(labels.values()) == 1
    assert g.value(URIRef(ID + "company/700"), RDFS.label).startswith("(name not given)")


def test_typed_literals_and_dates(built):
    _, _, g = built
    inc = URIRef(ID + "incident/102")
    assert g.value(inc, URIRef(HCI + "receiptDate")) == Literal("2021-06-15", datatype=XSD.date)
    assert g.value(inc, URIRef(HCI + "receiptYear")).datatype == XSD.gYear
    assert g.value(URIRef(ID + "incident/103"), URIRef(HCI + "awarenessDate")) is None
    assert g.value(URIRef(ID + "incident/103"), URIRef(HCI + "hazardSeverity")) is None  # blank != Unassigned
    risk0 = URIRef(ID + "incident-device/104/9004")
    assert g.value(risk0, URIRef(HCI + "riskClass")) is None
    assert g.value(risk0, URIRef(HCI + "riskClassRecorded")) == Literal(0)


def test_roles_merged_and_manufacturer_shortcut(built):
    _, _, g = built
    roles = set(g.objects(URIRef(ID + "company-role/104/500"), URIRef(HCI + "role")))
    assert roles == {URIRef(HCI + "RoleManufacturer"), URIRef(HCI + "RoleImporter")}
    assert (URIRef(ID + "incident/104"), URIRef(HCI + "manufacturer"), URIRef(ID + "company/500")) in g


def test_collision_recorded_but_rejected(built):
    _, _, g = built
    q = (
        hv.P
        + """SELECT ?status WHERE { ?l hci:fromPrefCode/skos:notation "84QKQ" ; hci:linkStatus ?status }"""
    )
    assert [r[0] for r in g.query(q)] == [URIRef(HCI + "LinkRejected")]


def test_category_year_zero_vs_missing(built):
    out, _, _ = built
    cy = pd.read_csv(out / "category_year.csv")
    assert set(cy["product_code"]) == {"FRN", "MAF"}  # QKQ (collision) and ZZZ absent = not covered
    frn = cy[cy["product_code"] == "FRN"].set_index("year")
    assert list(frn.index) == list(range(1998, 2023))
    assert frn.loc[2019, "incidents"] == 0  # observed zero inside coverage
    assert frn.loc[2020, "deaths"] == 1 and frn.loc[2021, "injuries"] == 1
    assert frn.loc[2020, "conclusion_design"] == 1 and frn.loc[2021, "conclusion_design"] == 1
    assert frn.loc[2020, "top_problem_l1_1"].startswith("A04")
    assert frn.loc[2022, "partial_year"]


# ---------------- validation queries on the fixture graph ----------------
def test_reconciliation_and_guards(built):
    _, s, g = built
    store = RdflibStore(g)
    raw = dict(s["raw"])
    for p in hv.ASSIGN_PROPS:
        raw.setdefault(f"assign::{p}", 0)
    rec = v.reconcile(hv.flatten(raw), hv.flatten(hv.graph_counts(store)))
    assert rec["ok"], [r for r in rec["rows"] if not r["ok"]]
    guards = v.run_guard_queries(hv.GUARDS, store.count)
    assert guards["ok"], guards["results"]


def test_shapes_conform_on_fixture(built):
    out, _, _ = built
    here = Path(transform.__file__).parent
    res = v.shacl_validate(sorted(out.glob("*.nt")), here / "shapes.ttl", here / "ontology.ttl")
    assert res["ok"], res["results"]
    voc = v.vocabulary_check(sorted(out.glob("*.nt")), [here / "ontology.ttl"])
    assert voc["ok"], voc["undeclared"]


def test_competency_queries_parse_and_q03_matches(built):
    out, _, g = built
    store = RdflibStore(g)
    for qf in sorted(hv.QUERIES.glob("q*.rq")):
        if ".frink." not in qf.name:
            store.select(qf.read_text())  # must parse and run
    rows = store.select(hv.read_query("q03_deaths_injuries_per_year_for_product_code.rq"))
    got = hv.graph_answer("q03_deaths_injuries_per_year_for_product_code.rq", rows)
    assert got == [("2020", 1, 1, 0), ("2021", 1, 0, 1)]


# ---------------- fetch ----------------
def test_safe_unzip_flattens_and_rejects_traversal(tmp_path):
    z = tmp_path / "extract.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("2026-07-31 extract/", "")
        for f in fetch.EXPECTED:
            zf.writestr(f"2026-07-31 extract/{f}", "x")
    assert fetch.safe_unzip(z, tmp_path / "x") == "2026-07-31"
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("../evil.dsv", "x")
    with pytest.raises(ValueError):
        fetch.safe_unzip(bad, tmp_path / "y")


# ---------------- review scorer ----------------
def test_review_scorer():
    import importlib.util

    p = Path(__file__).resolve().parents[2] / "eval" / "review" / "hc_incidents_score.py"
    spec = importlib.util.spec_from_file_location("hc_score", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sheet = pd.DataFrame(
        {
            "item_id": ["L1", "L2", "L3", "I1"],
            "verdict": ["yes", "no", "no", "unsure"],
            "hc_code": "",
            "fda_code": "",
            "incident_id": "",
            "notes": "",
        }
    )
    key = pd.DataFrame(
        {
            "item_id": ["L1", "L2", "L3", "I1"],
            "system_status": ["accepted", "accepted", "rejected", "incident"],
        }
    )
    res = mod.score(sheet, key)
    assert res["link_precision"]["correct"] == 1 and res["link_precision"]["n"] == 2
    assert res["rejection_accuracy"]["precision"] == 1.0
    assert res["incident_agreement"]["unsure"] == 1
    json.dumps(res)
