"""Fixture-based tests of the independent audit's comparison rules (offline; no repo `sources/` imports)."""

import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

AUDIT = Path(__file__).resolve().parents[2] / "eval" / "audit"
FIX = Path(__file__).resolve().parent / "fixtures"
if str(AUDIT) not in sys.path:
    sys.path.insert(0, str(AUDIT))

import auditlib as A  # noqa: E402
import compare as C  # noqa: E402


def load(name):
    return json.loads((FIX / name).read_text())


# ------------------------------------------------------------------ generic
def test_money_equal_to_the_cent():
    assert C.money_equal("10000.00", "10000.0")
    assert C.money_equal("0.1", "0.10")
    assert not C.money_equal("10000.01", "10000.0")
    assert not C.money_equal("abc", "1")
    assert not C.money_equal("NaN", "NaN")


def test_dates():
    assert C.us_date_to_iso("03/12/2021") == "2021-03-12"
    assert C.us_date_to_iso("2021-03-12") == "2021-03-12"
    assert C.us_date_to_iso("13/12/2021") is None
    assert C.iso_date_or_none("2019-02-30") is None
    assert C.iso_date_or_none("2019-02-28") == "2019-02-28"
    assert C.nvd_ts("2024-12-17T16:15:23.140") == "2024-12-17T16:15:23"
    assert C.graph_ts("2024-12-17T16:15:23Z") == "2024-12-17T16:15:23"


def test_gs1_and_expected_di():
    assert C.gs1_check_ok("00020221662009")
    assert not C.gs1_check_ok("00020221662008")
    assert C.expected_di("00020221662009") == ("gtin14", "00020221662009")
    assert C.expected_di("20221662009") == ("invalid", None)  # 11 digits
    assert C.expected_di("020221662009") == ("gtin_padded", "00020221662009")  # GTIN-12, check digit ok
    assert C.expected_di("8.02527E+11") == ("excel_mangled", None)
    assert C.expected_di("00020221662008") == ("bad_check_digit", None)
    assert C.expected_di("+H123ABC4560") == ("non_gs1", "H123ABC4560")
    assert C.expected_di("Catheter") == ("invalid", None)
    assert C.expected_di("") == ("missing", None)


def test_nct_and_npi():
    assert C.nct_or_none(" nct04580160 ") == "NCT04580160"
    assert C.nct_or_none("NCT0458016") is None
    assert C.npi_shaped("1234567893")  # the CMS documentation's example NPI
    assert not C.npi_shaped("1234567890")
    assert not C.npi_shaped("123456789")


def test_cms_expected_keeps_device_slots_only_and_never_reads_personal_fields():
    row = load("cms_row.json")
    exp = C.cms_expected(row)
    assert sorted(exp["mentions"]) == [1, 3]  # slot 2 is a drug
    m1, m3 = exp["mentions"][1], exp["mentions"][3]
    assert m1["type"] == "Device" and m1["category"] == "DEEP VENOUS DISEASE"
    assert m1["pdi_status"] == "gtin14" and m1["di"] == "00020221662009"
    assert m3["type"] == "Medical Supply" and m3["pdi_status"] == "excel_mangled" and m3["di"] is None
    assert exp["amount"] == "10000.00" and exp["payment_date"] == "2021-03-12"
    assert exp["nct"] == "NCT04580160" and exp["preclinical"] is False and exp["related_product"] is True
    for f in C.CMS_FIELDS:
        assert not f.startswith(C.CMS_PERSONAL_PREFIXES), f


def test_study_or_product_name_that_is_an_npi_is_blanked():
    row = load("cms_row.json")
    row["name_of_study"] = "1234567893"
    assert C.cms_expected(row)["study_name"] == ""


def test_amount_band():
    assert C.amount_band(Decimal("999.99")) == "lt_1k"
    assert C.amount_band(Decimal("1000")) == "1k_10k"
    assert C.amount_band(Decimal("99999.99")) == "10k_100k"
    assert C.amount_band(Decimal("100000")) == "ge_100k"


# ------------------------------------------------------------------ NVD / CSAF
def test_nvd_extract():
    x = C.nvd_extract(load("nvd_cve.json"))
    assert x["cwes"] == ["CWE-1392"] and x["cwe_other"] == ["NVD-CWE-noinfo"]
    assert x["max_v3"] == "8.8"  # max of primary 8.0 and secondary 8.8
    assert x["published"] == "2024-12-17T16:15:23"
    assert "CVSS:3.1/AV:A/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:H" in x["vectors"]


def test_classify_upstream():
    assert C.classify_upstream("a", "a", "a") == "match"
    assert C.classify_upstream("a", "a", "b") == "changed_upstream"
    assert C.classify_upstream("a", "c", "b") == "our_defect"
    assert C.classify_upstream("a", C.MISSING, "b") == "unknown"
    eq = lambda a, b: C.decimal_equal(a, b)  # noqa: E731
    assert C.classify_upstream("8.0", "8", "8.00", eq) == "match"


def test_csaf_extract():
    x = C.csaf_extract(load("csaf_advisory.json"))
    assert x["id"] == "ICSMA-99-001-01" and x["title"] == "Example Pump (Update A)"
    assert x["initial"] == "2024-12-17" and x["current"] == "2025-01-28" and x["revisions"] == 2
    assert x["cves"] == ["CVE-2099-0001", "CVE-2099-0002"]
    assert x["vendors"] == ["Example Medical"]
    assert x["products"] == [("Example Medical", "Pump 3000"), ("Example Medical", "Pump 3000+")]
    assert x["leaves"] == 3 and x["remediations"] == 3
    assert x["vulns"]["CVE-2099-0001"]["scores"] == [
        ("3.1", "8.0", "CVSS:3.1/AV:A/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:H")
    ]
    assert x["vulns"]["CVE-2099-0002"]["known_affected"] == ["CSAFPID-0001", "CSAFPID-0003"]


# ------------------------------------------------------------------ Health Canada
def test_hc_roles_and_types():
    assert C.hc_roles("(MANUFACTURER, IMPORTER)") == ["RoleImporter", "RoleManufacturer"]
    assert C.hc_roles("(MAH)") == ["RoleMarketAuthorizationHolder"]
    assert C.hc_roles("(SOMETHING NEW)") == ["?SOMETHING NEW"]
    t = C.HC_TYPES["batch entries (compiled foreign mandatory reports)"]
    assert t[0] == "TypeBatchForeign" and t[1] is True and t[4] is True
    assert C.HC_SEVERITY["POTENTIAL FOR DEATH/INJURY"] == "SeverityPotentialDeathInjury"
    assert C.hc_int_or_none(" 30 ") == 30 and C.hc_int_or_none("") is None


def test_hc_expected_incident_drops_implausible_dates():
    from hc_audit import expected_incident

    row = {
        "INCIDENT_TYPE_E": "Mandatory problem report linked to a recall",
        "RECEIPT_DT": "2021-05-03",
        "INC_AWARE_DT": "0222-01-14",
        "INCIDENT_DT": "2030-01-01",
        "HAZARD_SEVERITY_CODE_E": "",
        "SOURCE_OF_RECALL_E": "Canada",
        "MANDATORY_RPT": "30",
    }
    e = expected_incident(row, latest="2026-07-29")
    assert e["awareness_date"] is None and e["incident_date"] is None
    assert e["severity"] is None and e["type"] == "TypeMandatoryRecall"
    assert e["flags"]["recallLinked"] is True and e["flags"]["voluntary"] is False
    assert e["mandatory_days"] == 30


# ------------------------------------------------------------------ statistics / plumbing
def test_wilson():
    lo, hi = A.wilson(300, 300)
    assert hi == pytest.approx(1.0) and 0.987 < lo < 0.988
    assert A.wilson(0, 0) == (0.0, 1.0)
    lo, hi = A.wilson(50, 100)
    assert lo == pytest.approx(0.4038, abs=1e-4) and hi == pytest.approx(0.5962, abs=1e-4)
    with pytest.raises(ValueError):
        A.wilson(5, 4)


def test_tallies_keep_every_mismatch():
    t = A.Tallies()
    t.add("x", True)
    t.add("x", False, record_id="r1", live=1, graph=2)
    t.add("x", None)
    s = t.summary()["x"]
    assert (s["compared"], s["matched"], s["not_applicable"]) == (2, 1, 1)
    assert s["mismatches"] == [{"record_id": "r1", "live": 1, "graph": 2}]


def test_seeded_sampling_is_deterministic_and_order_free():
    items = [str(i) for i in range(1000)]
    a = A.seeded_sample(items, 10, 7)
    b = A.seeded_sample(list(reversed(items)), 10, 7)
    assert a == b and len(set(a)) == 10
    rows = [{"id": str(i), "y": 2021 + i % 5} for i in range(500)]
    s = A.stratified_sample(rows, lambda r: r["y"], 3, 1, "id")
    assert len(s) == 15 and {r["_stratum"] for r in s} == {"2021", "2022", "2023", "2024", "2025"}


def test_benchmark_gold_rows_allow_truncation_unbound_and_ties():
    import claims_audit as Q

    now = [
        {"year": "1991", "n": "10", "x": None, "t": "a" * 250},
        {"year": "1992", "n": "1.0", "x": None, "t": "b"},
    ]
    gold = [{"year": "1991", "n": "10", "t": "a" * 200 + "\u2026"}, {"year": "1992", "n": "1", "t": "b"}]
    assert Q.gold_rows_equal(now, gold) == (True, True)
    assert Q.gold_rows_equal(list(reversed(now)), gold) == (False, True)
    assert Q.gold_rows_equal(now, [{"year": "1991", "n": "11", "t": "a"}]) == (False, False)
    assert Q.gold_rows_equal(now, [{"year": "1992", "n": "1", "t": "b", "x": "1"}]) == (False, False)


def test_report_summary_pools_fields_and_diffs_lists():
    import report as R

    data = {
        "groups": {
            "g": {
                "a": {"compared": 10, "matched": 10, "mismatches": []},
                "b": {"compared": 10, "matched": 9, "mismatches": [{"classification": "our_defect"}]},
            }
        },
        "meta": {"g": {"sample": "s"}},
    }
    row = R.source_summary(data)["g"]
    assert (row["fields"], row["fields_perfect"], row["compared"], row["matched"]) == (2, 1, 20, 19)
    assert row["classes"] == {"our_defect": 1}
    d = R._diff_view({"id": "X", "csaf": ["a", "b"], "graph": ["a"]})
    assert d == {"id": "X", "only_in_csaf": ["b"], "only_in_graph": [], "common": 1}


def test_privacy_scan_finds_names_and_npis_inside_longer_literals():
    import op_audit as O

    cats = {
        "npi": {"1234567893"},
        "full_name": {"Jane Roe", "Roe, Jane"},
        "street_address": {"12 Main Street"},
        "noncovered_entity_name": set(),
    }
    lines = [
        '<http://x/s1> <http://x/ns/studyName> "Pilot study (PI Roe, Jane) of a stent" .\n',
        '<http://x/s2> <http://x/ns/label> "Device 1234567893 kit"@en .\n',
        '<http://x/s3> <http://x/ns/label> "JANE ROEBUCK clinic" .\n',
        "<http://x/s4> <http://x/ns/link> <http://x/o> .\n",
        '<http://x/s5> <http://x/ns/note> "ships from 12 main street, Springfield" .\n',
        '<https://b.org/id/payment/1234567893> <http://x/ns/sourceRecordId> "1234567893" .\n',
    ]
    r = O.scan_literals(lines, cats)
    assert r["literal_lines"] == 5
    assert r["hits"]["full_name"]["subjects"] == ["http://x/s1"]
    assert r["hits"]["npi"]["by_predicate"] == {"label": 1}
    assert r["hits"]["npi_equal_to_record_id"]["confirmed"] == 1
    assert r["hits"]["street_address"]["confirmed"] == 1
    assert "values" not in json.dumps(r)


def test_report_strips_health_canada_record_level_data():
    import report as R

    d = {"aggregates": {"implausible": {"by_property": {"x": {"count": 2}}, "records": [{"incident": "1"}]}}}
    d["fields"] = {"f": {"mismatches": [{"incident": "123", "field": "receipt_date"}]}}
    out = R.hc_public(d)
    assert "records" not in out["aggregates"]["implausible"]
    assert out["fields"]["f"]["mismatches"] == [{"field": "receipt_date"}]


def test_sparql_client_refuses_updates():
    with pytest.raises(ValueError):
        A.assert_read_only("PREFIX x: <y>\nDELETE WHERE { ?s ?p ?o }")
    A.assert_read_only('SELECT ?s WHERE { ?s ?p "INSERT DATA" }')


def test_audit_does_not_import_pipeline_code():
    for f in AUDIT.glob("*.py"):
        src = f.read_text()
        assert "from sources" not in src and "import sources" not in src, f
        assert "from common" not in src and "import common" not in src, f


@pytest.mark.network
def test_cms_metastore_lists_research_years():
    import op_audit

    ds = op_audit.cms_datasets(A.Http(min_interval=1.0))
    assert {2021, 2022, 2023} <= set(ds)
