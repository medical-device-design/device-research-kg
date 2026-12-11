"""Product code x year table: zero vs missing, coverage flags, source plug-in, RDF summary (no network)."""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import pytest
from rdflib import Graph, URIRef

from hub.build import check_table, point_latest
from hub.category_year import build as cy
from hub.category_year import fda, rdf, sources, table

HUBNS = "https://bmedesign.org/device-hub/ns/"
FIX = Path(__file__).parent / "fixtures"


def frames() -> dict[str, pd.DataFrame]:
    return {
        "product_codes": pd.DataFrame(
            {"code": ["DZI", "QKQ", "ZZZ"], "name": ["Dental implant", "Pathology software", "Unused"]}
        ),
        "tplc_codes": pd.DataFrame({"code": ["DZI"]}),
        "mdr": pd.DataFrame(
            {
                "code": ["DZI", "DZI", "DZI"],
                "year": [2023, 2024, 1900],  # 1900 is a bad date -> dropped
                "reports": [63, 58, 1],
                "deaths": [0, 1, 0],
                "injuries": [5, 4, 0],
                "malfunctions": [58, 53, 1],
                "other": [0, 0, 0],
            }
        ),
        "k510": pd.DataFrame({"code": ["DZI", "QKQ"], "year": [2024, 2024], "n": [2, 1], "denovo": [0, 1]}),
        "pma": pd.DataFrame(columns=["code", "year", "originals", "supplements"]),
        "recalls": pd.DataFrame({"code": ["DZI"], "year": [2024], "n": [3], "class1": [1]}),
        "papers": pd.DataFrame(
            {"code": ["DZI", "DZI"], "year": [2020, 2024], "level": ["strong", "weak"], "n": [2, 1]}
        ),
    }


@pytest.fixture
def drkg_root(tmp_path: Path) -> Path:
    out = tmp_path / "hc_incidents" / "out" / "r1"
    out.mkdir(parents=True)
    (out / "category_year.csv").write_text((FIX / "hc_category_year.csv").read_text())
    return tmp_path


def build(root: Path):
    f = frames()
    df, groups, info = cy.assemble(f, root)
    return f, df, groups, info


def cell(df, code, year, col):
    return df.loc[(df.product_code == code) & (df.year == year), col].iloc[0]


def test_grid_covers_every_code_and_year(drkg_root):
    _, df, _, _ = build(drkg_root)
    assert set(df.product_code) == {"DZI", "QKQ", "ZZZ"}
    assert df.year.min() == table.FIRST_YEAR and df.year.max() == table.LAST_YEAR
    assert len(df) == 3 * (table.LAST_YEAR - table.FIRST_YEAR + 1)


def test_zero_vs_missing_fda(drkg_root):
    _, df, _, info = build(drkg_root)
    assert cell(df, "DZI", 2024, "fda_mdr_reports") == 58
    # covered window, no statistic -> observed zero
    assert cell(df, "QKQ", 2024, "fda_mdr_reports") == 0
    # before the MDR window (1992) -> missing, flag false
    assert pd.isna(cell(df, "DZI", 1980, "fda_mdr_reports"))
    assert not cell(df, "DZI", 1980, "cov_mdr")
    # recall window starts 2002
    assert pd.isna(cell(df, "DZI", 2001, "fda_recalls")) and cell(df, "DZI", 2002, "fda_recalls") == 0
    assert info["dropped_out_of_window"]["mdr"] == 1
    assert cell(df, "QKQ", 2024, "fda_denovo_decisions") == 1


def test_source_export_codes_not_linked_are_missing(drkg_root):
    _, df, _, info = build(drkg_root)
    hc = next(s for s in info["sources"] if s["key"] == "hc_incidents")
    assert hc["status"] == "ok" and hc["validated"] is False
    assert cell(df, "DZI", 2024, "ca_incidents") == 3
    assert cell(df, "DZI", 2024, "ca_deaths") == 0  # observed zero
    assert cell(df, "DZI", 2024, "ca_top_problem_l1_1") == "A05 Mechanical Problem (2)"
    # QKQ is not linked by Health Canada -> missing, not zero
    assert pd.isna(cell(df, "QKQ", 2024, "ca_incidents")) and not cell(df, "QKQ", 2024, "cov_ca")
    # outside the source's years -> missing
    assert pd.isna(cell(df, "DZI", 1990, "ca_incidents"))
    assert cell(df, "DZI", 2024, "ca_partial_year") == 0
    assert {"key": "open_payments", "status": "no export yet"} in info["sources"]


def test_locate_prefers_validated_latest(tmp_path):
    src = tmp_path / "open_payments"
    for rid in ("a", "b"):
        (src / "out" / rid).mkdir(parents=True)
        (src / "out" / rid / "category_year.csv").write_text("product_code,year,amount_usd\nDZI,2024,1.5\n")
    (src / "runs" / "a").mkdir(parents=True)
    os.utime(src / "out" / "a" / "category_year.csv", (1, 1))
    assert sources.locate("open_payments", tmp_path) == (src / "out" / "b" / "category_year.csv", False)
    (src / "latest").symlink_to(src / "runs" / "a")
    assert sources.locate("open_payments", tmp_path) == (src / "out" / "a" / "category_year.csv", True)


def test_read_export_rejects_bad_keys(tmp_path):
    p = tmp_path / "category_year.csv"
    p.write_text("product_code,year,amount_usd\nDZI,2024,10.25\nB1D,2024,1\nQKQ,,3\n")
    df, info = sources.read_export(p, "open_payments")
    assert list(df.columns) == ["product_code", "year", "op_amount_usd"]
    assert info["rows_dropped_bad_key"] == 2
    with pytest.raises(ValueError):
        p.write_text("code,year\nDZI,2024\n")
        sources.read_export(p, "open_payments")


def test_crm_export_keeps_edition_and_is_not_cc0(tmp_path):
    p = tmp_path / "category_year.csv"
    p.write_text(
        "product_code,year,edition,us_malfunctions,coverage\n"
        "DXY,2017,2017-2,1765,Abbott CRM PPR 2017-2 (cumulative since approval; Abbott models only)\n"
    )
    df, info = sources.read_export(p, "crm_performance")
    assert list(df.columns) == ["product_code", "year", "crm_edition", "crm_us_malfunctions"]
    assert df.loc[0, "crm_edition"] == "2017-2" and info["coverage"]
    g = table.Group("crm", "Abbott CRM", (2017, 2017), {"DXY"}, df, [])
    assert rdf.licence([g])[0] != rdf.CC0


def test_checks_pass_and_detect_violation(drkg_root):
    _, df, groups, _ = build(drkg_root)
    assert check_table(df, groups)["passed"]
    broken = df.copy()
    broken.loc[broken.year == 1980, "fda_mdr_reports"] = 0
    res = check_table(broken, groups)
    assert not res["passed"] and "fda_mdr_reports" in res["zero_vs_missing_violations"]


def test_undefined_measures_stay_blank_not_zero(drkg_root, tmp_path):
    """A year with no CVEs has no vendor-fix share and no max CVSS; a year with no problem code has no top
    problem. Covered, but undefined: blank in the table and no RDF triple, never 0 / "0"."""
    out = drkg_root / "device_cyber" / "out" / "r1"
    out.mkdir(parents=True)
    (out / "category_year.csv").write_text(
        "product_code,year,advisories,cves,share_cves_vendor_fix,max_cvss\n"
        "DZI,2023,1,0,,\n"
        "DZI,2024,1,2,0.5,7.5\n"
    )
    _, df, groups, _ = build(drkg_root)
    # HC: 2025 has no problem code -> blank label; 2024 keeps its label; counts stay 0 when covered
    assert pd.isna(cell(df, "DZI", 2025, "ca_top_problem_l1_1"))
    assert cell(df, "DZI", 2024, "ca_top_problem_l1_1") == "A05 Mechanical Problem (2)"
    assert cell(df, "DZI", 2025, "ca_incidents") == 0
    # cyber: no CVEs -> share and max undefined; the counts are observed zeros
    assert pd.isna(cell(df, "DZI", 2023, "cyber_share_cves_vendor_fix"))
    assert pd.isna(cell(df, "DZI", 2023, "cyber_max_cvss"))
    assert cell(df, "DZI", 2023, "cyber_cves") == 0
    assert cell(df, "DZI", 2024, "cyber_max_cvss") == 7.5
    assert cell(df, "DZI", 2024, "cyber_share_cves_vendor_fix") == 0.5
    by_col = {m.column: m for g in groups for m in g.measures}
    assert by_col["cyber_max_cvss"].blank_ok and not by_col["cyber_cves"].blank_ok
    assert check_table(df, groups)["passed"]
    rdf_out = tmp_path / "rdf"
    rdf.write_graph(df, groups, rdf_out, "20261208T000000Z", "2026-12-08T00:00:00Z")
    g = Graph()
    for p in rdf_out.glob("*.nt"):
        g.parse(p, format="nt")
    node = URIRef("https://bmedesign.org/device-hub/id/product-code-year/dzi/2023")
    vals = {str(p).removeprefix(HUBNS): o.toPython() for p, o in g.predicate_objects(node)}
    assert vals["cyberCves"] == 0
    assert "cyberMaxCvss" not in vals and "cyberShareCvesVendorFix" not in vals
    n25 = URIRef("https://bmedesign.org/device-hub/id/product-code-year/dzi/2025")
    assert not any(str(p).endswith("caTopProblemL11") for p in g.predicates(n25))


def test_rdf_summary(drkg_root, tmp_path):
    f, df, groups, _ = build(drkg_root)
    out = tmp_path / "out"
    summary = rdf.write_graph(df, groups, out, "20261208T000000Z", "2026-12-08T00:00:00Z")
    g = Graph()
    for p in out.glob("*.nt"):
        g.parse(p, format="nt")
    g.parse(out / "ontology.ttl", format="turtle")
    node = URIRef("https://bmedesign.org/device-hub/id/product-code-year/dzi/2024")
    vals = {str(p).removeprefix(HUBNS): o.toPython() for p, o in g.predicate_objects(node)}
    assert vals["fdaMdrReports"] == 58 and vals["caDeaths"] == 0  # zero written explicitly
    # QKQ 2024 has a 510(k) -> node exists, but Health Canada does not cover QKQ -> property absent
    q = URIRef("https://bmedesign.org/device-hub/id/product-code-year/qkq/2024")
    qvals = {str(p).removeprefix(HUBNS) for p in g.predicates(q)}
    assert "fda510kDecisions" in qvals and "caIncidents" not in qvals
    # all-zero rows are not emitted
    assert (URIRef("https://bmedesign.org/device-hub/id/product-code-year/zzz/2024"), None, None) not in g
    # every predicate used on a ProductCodeYear node is declared in the generated ontology
    declared = set(g.subjects(URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"), None))
    used = {p for p in g.predicates(node) if str(p).startswith(HUBNS)}
    assert used <= declared
    assert summary["violations"] == {}


def test_prop_name():
    assert rdf.prop_name("fda_mdr_reports") == "fdaMdrReports"
    assert rdf.prop_name("ca_top_problem_l1_1") == "caTopProblemL11"
    assert rdf.prop_name("op_amount_usd") == "opAmountUsd"


def test_queries_are_read_only():
    from common.sparql import assert_read_only

    for name in ("Q_PRODUCT_CODES", "Q_MDR", "Q_K510", "Q_PMA", "Q_RECALL", "Q_PAPER_CANDIDATES"):
        assert_read_only(getattr(fda, name))


def test_write_outputs_and_latest(drkg_root, tmp_path):
    f, df, groups, info = build(drkg_root)
    dim = cy.product_dimension(f["product_codes"], df, {"DZI"})
    out = tmp_path / "hub" / "out" / "r1"
    s = cy.write_outputs(df, groups, info, dim, out, "r1", rdf_out=False)
    back = pd.read_parquet(out / "category_year.parquet")
    assert pd.isna(back.loc[(back.product_code == "QKQ") & (back.year == 2024), "ca_incidents"].iloc[0])
    assert s["columns"][0]["column"] == "fda_mdr_reports"
    point_latest(tmp_path / "hub", "r1")
    assert (tmp_path / "hub" / "latest" / "category_year.parquet").exists()


def _hub_graph(out: Path) -> Graph:
    g = Graph()
    for p in out.glob("*.nt"):
        g.parse(p, format="nt")
    return g


def test_build_node_has_provenance_and_all_dates_are_xsd_date(drkg_root, tmp_path):
    """kgctl L1-PROV (every typed record has core:sourceDataset + core:retrievedAt) and L2-SHAPES
    (core:retrievedAt is a single xsd:date) on the hub's own output."""
    from rdflib.namespace import RDF, XSD

    from common.iri import CORE

    _, df, groups, info = build(drkg_root)
    out = tmp_path / "out"
    rdf.write_graph(df, groups, out, "20261208T233952Z", "2026-12-08T23:39:52Z", cy.build_inputs(info))
    g = _hub_graph(out)
    build_node = rdf.build_dataset_iri("20261208T233952Z")
    src = str(g.value(build_node, CORE.sourceDataset))
    assert "medical-device-kg on FRINK" in src and "hc_incidents run r1 (not validated)" in src
    typed = set(g.subjects(RDF.type, None))
    assert build_node in typed
    lacking = [
        s for s in typed if g.value(s, CORE.sourceDataset) is None or g.value(s, CORE.retrievedAt) is None
    ]
    assert lacking == []
    for s in typed:
        vals = list(g.objects(s, CORE.retrievedAt))
        assert len(vals) == 1 and vals[0].datatype == XSD.date and str(vals[0]) == "2026-12-08"


def test_hub_void_family_form_and_honest_licence(drkg_root, tmp_path):
    from common.void import CC0, problems

    _, df, groups, _ = build(drkg_root)
    out = tmp_path / "out"
    s = rdf.write_graph(df, groups, out, "r1", "2026-12-08T00:00:00Z")
    void = (out / "void.ttl").read_text()
    # the fixture includes Health Canada columns (prefix ca), which are not CC0: the hub must say so
    assert {g.name for g in groups} >= {"ca"}
    probs = problems(void)
    assert s["void_licence"] != CC0 and probs and all("licence" in p for p in probs)
    # without the Health Canada columns everything is CC0 and the void passes the family rule
    no_ca = [g for g in groups if g.name != "ca"]
    out2 = tmp_path / "out2"
    rdf.write_graph(
        df.drop(columns=[m.column for g in groups if g.name == "ca" for m in g.measures]),
        no_ca,
        out2,
        "r2",
        "2026-12-08T00:00:00Z",
    )
    assert problems((out2 / "void.ttl").read_text()) == []


def test_hc_device_fault_label_columns_reach_the_hub_table(tmp_path):
    """category_year.csv from the hc_incidents fixture build: its fault_* columns (DECISIONS D25 there)
    appear in the hub table as ca_fault_*, and they add up to ca_incidents."""
    from sources.hc_incidents import transform

    hc = Path(__file__).parents[1] / "hc_incidents" / "fixtures"
    transform.build(
        hc / "extract",
        hc / "frink" / "product_codes.tsv",
        tmp_path / "hc_incidents" / "out" / "r1",
        "20261208T000000Z",
        "2026-12-08T21:24:45Z",
    )
    f = frames()
    f["product_codes"] = pd.DataFrame({"code": ["DZI", "FRN", "MAF"], "name": ["a", "b", "c"]})
    df, _, _ = cy.assemble(f, tmp_path)
    labels = ("device_caused", "falsified_device", "known_inherent_risk", "not_device_caused", "unknown")
    cols = [f"ca_fault_{x}" for x in labels]
    assert set(cols) <= set(df.columns)
    hc_rows = df[df["ca_incidents"].notna()]
    assert len(hc_rows) and (hc_rows[cols].sum(axis=1) == hc_rows["ca_incidents"]).all()
    assert hc_rows["ca_fault_device_caused"].sum() > 0
