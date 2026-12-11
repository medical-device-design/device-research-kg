"""fetch -> transform -> validate on the synthetic fixture world (offline)."""

import json
import os
import subprocess
import sys
from decimal import Decimal

import pytest
from op_fixtures import EXCEL, FAKE_LAST, FAKE_NPI, FAKE_PI_NPI, GTIN_OK, HIBCC, ROOT, SRC
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, XSD

from common.manifest import commit_cursor
from common.validate import jena_tool

OP = Namespace("https://bmedesign.org/open-payments-kg/ns/")
ID = "https://bmedesign.org/open-payments-kg/id/"


def run(script, run_dir, mode="full", prev=None):
    args = [sys.executable, str(SRC / script), "--run-dir", str(run_dir), "--mode", mode]
    if prev:
        args += ["--prev-run-id", prev]
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    return subprocess.run(args, capture_output=True, text=True, env=env, cwd=ROOT)


@pytest.fixture
def built(op_env):
    src = op_env / "open_payments"
    run_dir = src / "runs" / "20261208T000000Z"
    for script in ("fetch.py", "transform.py"):
        r = run(script, run_dir)
        assert r.returncode == 0, r.stdout + r.stderr
    g = Graph()
    out = src / "out" / run_dir.name
    for f in sorted(out.glob("*.nt")):
        g.parse(f, format="nt")
    return src, run_dir, out, g


def test_fetch_selects_research_years_and_profiles(built):
    src, run_dir, _, _ = built
    info = json.loads((src / "raw" / run_dir.name / "fetch_info.json").read_text())
    assert sorted(e["key"] for e in info) == [
        "reporting-entity-profile",
        "research-2023",
        "research-2024",
        "teaching-hospital-profile",
    ]
    assert all(len(e["sha256"]) == 64 for e in info)
    assert json.loads((src / "cursor.pending.json").read_text())["program_years"] == [2023, 2024]


def test_only_device_rows_and_reconciliation(built):
    _, run_dir, _, g = built
    pays = set(g.subjects(RDF.type, OP.ResearchPayment))
    assert {str(p).rsplit("/", 1)[1] for p in pays} == {
        "1000000001",
        "1000000002",
        "1000000004",
        "1000000101",
        "1000000102",
    }
    total = sum(Decimal(str(o)) for o in g.objects(None, OP.amountUSD))
    assert total == Decimal("3765.50")
    assert all(o.datatype == XSD.decimal for o in g.objects(None, OP.amountUSD))
    stats = json.loads((run_dir / "raw_stats.json").read_text())
    assert stats["device_rows_total"] == 5 and stats["device_mentions_total"] == 7
    assert Decimal(stats["usd_total"]) == total


def test_no_personal_data_anywhere(built):
    _, _, out, _ = built
    text = "".join(f.read_text() for f in out.iterdir() if f.is_file())
    for bad in (
        FAKE_NPI,
        FAKE_PI_NPI,
        FAKE_LAST,
        "Zzfakefirst",
        "Zzpifirst",
        "1 Fake St",
        "@example.org",
        "fake.person",
    ):
        assert bad not in text, bad


def test_device_links_only_for_usable_resolved_pdis(built):
    _, _, _, g = built
    udi_links = {
        (str(s).split("/device-mention/")[1], str(o))
        for s, o in g.subject_objects(OP.udiIdentifier)
        if "/device-mention/" in str(s)
    }
    assert udi_links == {
        ("1000000001/1", f"https://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/{GTIN_OK}"),
        ("1000000002/1", f"https://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/{GTIN_OK}"),
        ("1000000101/1", f"https://bmedesign.org/medical-device-kg/id/udi-identifier/hibcc/{HIBCC.lower()}"),
    }
    excel = URIRef(ID + "device-mention/1000000002/2")
    assert g.value(excel, OP.pdiStatus) == Literal("excel_mangled")
    assert g.value(excel, OP.reportedPDI) == Literal(EXCEL)
    assert g.value(excel, OP.normalizedDI) is None and g.value(excel, OP.udiIdentifier) is None
    # padded GTIN-12 is usable but not in the GUDID fixture -> normalized, not linked
    pump = URIRef(ID + "device-mention/1000000101/2")
    assert str(g.value(pump, OP.normalizedDI)).startswith("00") and g.value(pump, OP.udiIdentifier) is None
    bad = URIRef(ID + "device-mention/1000000102/1")
    assert g.value(bad, OP.pdiStatus) == Literal("bad_check_digit") and g.value(bad, OP.normalizedDI) is None


def test_product_code_and_publication_link_nodes(built):
    _, _, _, g = built
    links = list(g.subjects(RDF.type, OP.ProductCodeLink))
    codes = sorted(str(g.value(x, OP.productCode)) for x in links)
    assert codes == ["DXY", "LLN", "LWP", "MQB"]  # MQB: second GUDID device record sharing the HIBCC DI
    for link in links:
        assert g.value(link, OP.method) == Literal("gudid-di-exact")
        assert Decimal(str(g.value(link, OP.matchScore))) == 1
        assert "GUDID" in str(g.value(link, OP.evidence))
    study = URIRef(ID + "study/nct/nct01234567")
    assert g.value(study, OP.clinicalTrialsStudy) == URIRef(
        "https://bmedesign.org/clinical-trials-kg/id/study/NCT01234567"
    )
    pubs = {
        str(g.value(x, OP.pmid)): Decimal(str(g.value(x, OP.matchScore)))
        for x in g.subjects(RDF.type, OP.PublicationLink)
    }
    assert pubs == {"12345678": Decimal("1.0"), "23456789": Decimal("0.5")}
    # both spellings of the NCT collapse to one study; the invalid id stays only verbatim on its payment
    assert len(set(g.subjects(OP.nctId, None))) == 1
    p4 = URIRef(ID + "payment/1000000004")
    assert g.value(p4, OP.reportedTrialIdentifier) == Literal("CIMRD003369")
    assert g.value(p4, OP.preclinicalResearch) == Literal(True)


def test_category_year_export_for_hub(built):
    import csv

    src, run_dir, out, g = built
    rows = list(csv.DictReader(open(out / "category_year.csv", encoding="utf-8")))
    assert rows and list(rows[0])[:2] == ["product_code", "year"]
    codes = {r["product_code"] for r in rows}
    years = {r["year"] for r in rows}
    linked = {str(o) for o in g.objects(None, OP.productCode)}
    assert codes == linked  # only codes the graph links
    assert len(rows) == len(codes) * len(years)  # every covered (code, year), zeros included
    assert all(len(c) == 3 and c.isupper() for c in codes)
    assert any(r["payments"] == "0" and r["amount_usd"] == "0.00" for r in rows) or len(years) == 1
    for r in rows:
        assert int(r["payments"]) >= 0 and Decimal(r["amount_usd"]) >= 0
        assert (int(r["payments"]) == 0) == (Decimal(r["amount_usd"]) == 0 and r["manufacturers"] == "0")


def test_every_record_has_provenance_and_one_label(built):
    _, _, _, g = built
    from rdflib.namespace import RDFS

    core = Namespace("https://bmedesign.org/core/ns/")
    for cls in (
        OP.ResearchPayment,
        OP.DeviceMention,
        OP.Product,
        OP.Study,
        OP.Manufacturer,
        OP.TeachingHospital,
        OP.ProductCodeLink,
        OP.PublicationLink,
    ):
        for s in g.subjects(RDF.type, cls):
            assert len(list(g.objects(s, RDFS.label))) == 1, s
            for p in (core.sourceDataset, core.retrievedAt, core.sourceRecordId):
                assert g.value(s, p) is not None, (s, p)
    hosp = URIRef(ID + "teaching-hospital/330101")
    assert str(g.value(hosp, RDFS.label)) == "TEST UNIVERSITY HOSPITAL"


def test_update_with_nothing_new_exits_3(built):
    src, run_dir, _, _ = built
    commit_cursor(src)
    r = run("fetch.py", src / "runs" / "20261208T010000Z", mode="update", prev=run_dir.name)
    assert r.returncode == 3, r.stdout + r.stderr
    assert not list((src / "raw" / "20261208T010000Z").iterdir())  # hard links removed again: no trace


@pytest.mark.skipif(jena_tool("tdb2.tdbloader") is None, reason="needs Jena (JENA_HOME) for the temp TDB2")
def test_validate_passes_on_fixture(built):
    src, run_dir, _, _ = built
    r = run("validate.py", run_dir)
    assert (run_dir / "validation.json").exists(), r.stdout[-3000:] + r.stderr[-5000:]
    val = json.loads((run_dir / "validation.json").read_text())
    steps = {k: s["status"] for k, s in val["steps"].items()}
    assert r.returncode == 0, json.dumps(val["steps"], indent=1)[:4000]
    assert steps["reconciliation"] == "pass" and steps["connections"] == "pass" and steps["format"] == "pass"


def test_family_conformance(built):
    """docs/CONFORMANCE.md step 2 for open_payments: A1 retrievedAt is xsd:date, A2 void.ttl in the family
    form, A6 the 0-1 link score is op:matchScore (never op:confidence), A7 organisations are core:Organization."""
    from common import void

    _, _, out, g = built
    core = Namespace("https://bmedesign.org/core/ns/")
    vt = (out / "void.ttl").read_text(encoding="utf-8")
    assert void.problems(vt) == []
    assert void.problems(vt.replace("owl:versionInfo", "rdfs:comment")) != []  # the check can fail
    assert void.top_datasets(vt) == {
        URIRef("https://bmedesign.org/open-payments-kg/id/dataset/open_payments_kg")
    }
    dates = {o.datatype for o in g.objects(None, core.retrievedAt)}
    vdates = {o.datatype for o in Graph().parse(data=vt, format="turtle").objects(None, core.retrievedAt)}
    assert dates == vdates == {XSD.date}
    assert not list(g.subjects(OP.confidence, None)) and list(g.subjects(OP.matchScore, None))
    orgs = set(g.subjects(RDF.type, core.Organization))
    assert orgs == set(g.subjects(RDF.type, OP.Manufacturer)) | set(g.subjects(RDF.type, OP.TeachingHospital))
    assert orgs and all(
        len(list(g.objects(o, URIRef("http://www.w3.org/2000/01/rdf-schema#label")))) == 1 for o in orgs
    )
