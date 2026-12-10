"""Fixture-scale tests of the cross-dataset integration checks (eval/integration). No network, no VM.

The good fixture must pass every check; each deliberately broken fixture must make the check that guards
against it FAIL (colliding IRI, dangling product code, mismatched case, wrong hub count, missing provenance,
blank node, owl:sameAs, label conflict, mixed datatypes, union-count drift).
"""

from __future__ import annotations

import itertools
import json
from decimal import Decimal

import pandas as pd
import pytest

from eval.integration import checks_a, checks_b, checks_c, checks_hub
from eval.integration.results import FAIL, PASS, WARN

OK = (PASS, WARN)


def by_id(checks):
    return {c.id: c for c in checks}


def part_a(work, keys, union=None):
    from eval.integration.ntscan import count_lines

    if union is None:  # what a store would hold: distinct triples over all sources
        union = len(set().union(*((work / k / "triples.nt").read_text().splitlines() for k in keys)))
        assert union <= sum(count_lines(work / k / "triples.nt") for k in keys)
    return by_id(checks_a.run_part_a(work, keys, union))


# ------------------------------------------------------------------------------------------- good
def test_good_fixture_passes_part_a(make_scan):
    work, keys = make_scan()
    res = part_a(work, keys)
    bad = {i: (c.status, c.counts, c.evidence) for i, c in res.items() if c.status not in OK}
    assert not bad, json.dumps(bad, default=str, indent=1)[:3000]
    assert res["A2.union_count"].counts["shared_triples"] == 0
    assert res["A3.minted_twice"].counts["collisions"] == 0
    for k in keys:
        assert res[f"A4.provenance.{k}"].counts["own_subjects_without_provenance"] == 0


def test_good_fixture_passes_part_b(make_scan, fake_remote):
    work, keys = make_scan()
    checks, dangling = checks_b.check_references(work, keys, fake_remote)
    assert checks[0].status == PASS and dangling == []
    assert (
        checks[0].counts["referenced_total"] == 4
    )  # fmf in op, hc and hub + frn in cyber (counted per source)
    spell = checks_b.check_product_code_spelling(work, keys, {}, None, [])
    assert spell.status == PASS, spell.evidence


def test_shared_identical_statement_is_counted_once_and_explained(make_scan, G):
    same = (G.iri(G.PC + "fmf"), G.iri(G.LABEL), G.lit("Syringe, piston"))

    def mutate(g):  # both op and hc copy the FDA label of the code: identical triple, external subject
        g["open_payments"].append(same)
        g["hc_incidents"].append(same)

    work, keys = make_scan(mutate)
    res = part_a(work, keys)
    u = res["A2.union_count"]
    assert u.counts["shared_triples"] == 1 and u.counts["expected_union"] == u.counts["union_sparql"]
    assert u.status == PASS and u.evidence[0]["explained"]
    # ...but it is a statement about a node neither source owns, which the external-subject check reports
    assert res["A3.statements_about_other_graphs"].status != PASS


# ---------------------------------------------------------------------------------- broken fixtures
def test_broken_colliding_iri_fails(make_scan, G):
    """hc_incidents types an Open Payments payment IRI: minted twice + foreign namespace."""

    def mutate(g):
        g["hc_incidents"].append(
            (
                G.iri(G.iid("open_payments", "payment/1")),
                G.iri(G.RDF_TYPE),
                G.iri(G.ns("hc_incidents") + "Incident"),
            )
        )

    work, keys = make_scan(mutate)
    res = part_a(work, keys)
    assert res["A3.minted_twice"].status == FAIL
    assert res["A3.minted_twice"].evidence[0]["sources"] == ["hc_incidents", "open_payments"]
    assert res["A3.namespaces"].status == FAIL


def test_broken_dangling_product_code_fails(make_scan, fake_remote, G):
    """device_cyber links to product code ZZZ, which FDA does not have."""

    def mutate(g):
        cl = G.iri(G.iid("device_cyber", "link/2"))
        g["device_cyber"] += [
            (cl, G.iri(G.RDF_TYPE), G.iri(G.ns("device_cyber") + "LinkAssertion")),
            (cl, G.iri(G.ns("device_cyber") + "linkObject"), G.iri(G.PC + "zzz")),
            *G.prov("device_cyber", G.iid("device_cyber", "link/2"), "c2"),
        ]

    work, keys = make_scan(mutate)
    checks, dangling = checks_b.check_references(work, keys, fake_remote)
    assert checks[0].status == FAIL
    assert dangling == [
        {
            "source": "device_cyber",
            "type": "mdkg:product-code",
            "iri": G.PC + "zzz",
            "triples": 1,
            "documented_reason": "",
        }
    ]
    # a documented reason turns it into an accepted exception
    checks, _ = checks_b.check_references(work, keys, fake_remote, {G.PC + "zzz": "code retired by FDA"})
    assert checks[0].status == PASS


def test_broken_mismatched_case_fails(make_scan, G):
    """Open Payments spells the product-code IRI in upper case: it would not join hc / hub / FRINK."""

    def mutate(g):
        g["open_payments"] = [
            (s, p, G.iri(G.PC + "FMF") if o == G.iri(G.PC + "fmf") else o) for s, p, o in g["open_payments"]
        ]

    work, keys = make_scan(mutate)
    c = checks_b.check_product_code_spelling(work, keys, {}, None, [])
    assert c.status == FAIL
    assert c.counts["bad_iris"] == 1 and c.evidence[0]["iri"].endswith("/FMF")


def test_broken_literal_disagrees_with_iri_fails(make_scan, G):
    work, keys = make_scan()
    pairs = [
        {
            "source": "open_payments",
            "node": "n",
            "p": "op:productCode",
            "literal": "FMF",
            "iri": G.PC + "fmf",
        },
        {
            "source": "open_payments",
            "node": "m",
            "p": "op:productCode",
            "literal": "FMG",
            "iri": G.PC + "fmf",
        },
    ]
    c = checks_b.check_product_code_spelling(work, keys, {}, None, pairs)
    assert c.status == FAIL and c.counts["literal_iri_mismatch_on_link_nodes"] == 1


def test_broken_missing_provenance_fails(make_scan, G):
    """A Health Canada node without core:sourceDataset (the real defect class found on the VM)."""

    def mutate(g):
        s = G.iri(G.iid("hc_incidents", "scheme/codes"))
        g["hc_incidents"] += [
            (s, G.iri(G.RDF_TYPE), G.iri("http://www.w3.org/2004/02/skos/core#ConceptScheme")),
            (s, G.iri(G.LABEL), G.lit("codes")),
        ]

    work, keys = make_scan(mutate)
    c = part_a(work, keys)["A4.provenance.hc_incidents"]
    assert c.status == FAIL
    assert c.counts["own_subjects_without_provenance"] == 1
    assert c.counts["missing_by_class"] == {"http://www.w3.org/2004/02/skos/core#ConceptScheme": 1}


def test_broken_provenance_pointing_to_other_source_fails(make_scan, G):
    def mutate(g):
        node = G.iid("device_cyber", "product/acme/pump")
        g["device_cyber"] = [
            (
                s,
                p,
                G.iri(G.iid("open_payments", "dataset/main"))
                if s == G.iri(node) and p.endswith("sourceDataset>")
                else o,
            )
            for s, p, o in g["device_cyber"]
        ]

    work, keys = make_scan(mutate)
    c = part_a(work, keys)["A4.provenance.device_cyber"]
    assert c.status == FAIL and c.counts["targets_outside_own_namespace"]


def test_broken_blank_node_and_sameas_fail(make_scan, G):
    def mutate(g):
        g["hub"].append(("_:b0", G.iri(G.LABEL), G.lit("anonymous")))
        g["open_payments"].append(
            (
                G.iri(G.iid("open_payments", "product/di/1")),
                G.iri("http://www.w3.org/2002/07/owl#sameAs"),
                G.iri(G.iid("device_cyber", "product/acme/pump")),
            )
        )

    work, keys = make_scan(mutate)
    res = part_a(work, keys)
    assert res["A3.blank_nodes"].status == FAIL
    assert res["A3.no_owl_sameas"].status == FAIL


def test_broken_label_conflict_fails(make_scan, G):
    """Two sources label the same external node differently in the same language."""

    def mutate(g):
        g["open_payments"].append((G.iri(G.PC + "fmf"), G.iri(G.LABEL), G.lit("Syringe, piston")))
        g["hc_incidents"].append((G.iri(G.PC + "fmf"), G.iri(G.LABEL), G.lit("Piston syringe")))

    work, keys = make_scan(mutate)
    assert part_a(work, keys)["A3.label_conflicts"].status == FAIL


def test_broken_shared_property_datatype_fails(make_scan, G):
    """core:retrievedAt as a plain string in one source (xsd:dateTime elsewhere)."""

    def mutate(g):
        node = G.iri(G.iid("hub", "product-code-year/fmf/2024"))
        g["hub"] = [
            (s, p, G.lit("2026-12-08") if s == node and p.endswith("retrievedAt>") else o)
            for s, p, o in g["hub"]
        ]

    work, keys = make_scan(mutate)
    assert part_a(work, keys)["A3.shared_property_datatypes"].status == FAIL


def test_mixed_numeric_datatypes_on_one_predicate_are_reported(make_scan, G):
    """hub:caIncidents as xsd:integer and xsd:decimal (the opAmountUsd pattern seen on the VM)."""

    def mutate(g):
        row = G.iri(G.iid("hub", "product-code-year/fmf/2023"))
        g["hub"] += [
            (row, G.iri(G.RDF_TYPE), G.iri(G.ns("hub") + "ProductCodeYear")),
            (row, G.iri(G.ns("hub") + "caIncidents"), G.lit("2.0", "decimal")),
            *G.prov("hub", G.iid("hub", "product-code-year/fmf/2023"), "FMF|2023"),
        ]

    work, keys = make_scan(mutate)
    c = part_a(work, keys)["A3.predicate_datatypes"]
    assert c.status in (WARN, FAIL) and c.status != PASS


def test_broken_union_count_fails(make_scan):
    """The store holds one triple fewer than the files (a lost file, a failed load)."""
    work, keys = make_scan()
    res = part_a(
        work,
        keys,
        union=sum(json.loads((work / k / "scan.json").read_text())["distinct_nonblank_triples"] for k in keys)
        - 1,
    )
    assert res["A2.union_count"].status == FAIL


def test_broken_undeclared_term_fails(make_scan, G):
    def mutate(g):
        g["device_cyber"].append(
            (
                G.iri(G.iid("device_cyber", "product/acme/pump")),
                G.iri(G.ns("device_cyber") + "colour"),
                G.lit("red"),
            )
        )

    work, keys = make_scan(mutate)
    c = part_a(work, keys)["A3.vocabulary"]
    assert c.status == FAIL and "colour" in json.dumps(c.evidence)


# ------------------------------------------------------------------------------------------- hub C9
def hub_table(ca_incidents="2", cov_ca="True", op_payments="1"):
    return pd.DataFrame(
        [
            {
                "product_code": "FMF",
                "year": "2024",
                "cov_ca": cov_ca,
                "ca_incidents": ca_incidents,
                "ca_deaths": "0",
                "cov_op": "True",
                "op_payments": op_payments,
                "op_amount_usd": "10.00",
                "partial_year": "False",
            },
            {
                "product_code": "FRN",
                "year": "2024",
                "cov_ca": "False",
                "ca_incidents": "",
                "ca_deaths": "",
                "cov_op": "False",
                "op_payments": "",
                "op_amount_usd": "",
                "partial_year": "False",
            },
        ]
    )


RECOUNT_CA = pd.DataFrame(
    [
        {
            "product_code": "FMF",
            "year": 2024,
            "incidents": 2,
            "deaths": 0,
            "injuries": 0,
            "potential_death_injury": 0,
            "recall_linked": 0,
        }
    ]
)


def test_hub_consistency_good():
    c = checks_hub.hub_vs_raw(hub_table(), "ca", RECOUNT_CA)
    assert c.status == PASS, c.evidence
    assert checks_hub.coverage_semantics(hub_table()).status == PASS


def test_broken_wrong_hub_count_fails():
    c = checks_hub.hub_vs_raw(hub_table(ca_incidents="3"), "ca", RECOUNT_CA)
    assert c.status == FAIL
    assert c.counts["mismatching_cells_per_column"] == {"ca_incidents": 1}
    assert c.evidence["mismatch_examples"][0] == {
        "key": "FMF|2024",
        "column": "ca_incidents",
        "hub": "3",
        "other": "2",
    }


def test_broken_hub_marks_covered_cell_absent_fails():
    c = checks_hub.hub_vs_raw(hub_table(cov_ca="False", ca_incidents=""), "ca", RECOUNT_CA)
    assert c.status == FAIL and c.counts["recount_cells_hub_marks_not_covered"] == 1


def test_broken_zero_vs_absent_fails():
    """A covered cell left blank (absent) where the contract says 0 = observed none."""
    assert checks_hub.coverage_semantics(hub_table(op_payments="")).status == FAIL


def test_hub_vs_export_bool_contract_and_blank_to_zero():
    hub = hub_table().assign(ca_regime_break="0", ca_top_problem_l1_1="0")
    export = pd.DataFrame(
        [
            {
                "product_code": "FMF",
                "year": "2024",
                "incidents": "2",
                "deaths": "0",
                "regime_break": "False",
                "top_problem_l1_1": "",
            }
        ]
    )
    c = checks_hub.hub_vs_export(hub, "ca", export)
    assert c.counts["mismatching_cells_per_column"] == {
        "ca_top_problem_l1_1": 1
    }  # False -> 0 is the contract


def test_hub_vs_export_detects_drift():
    export = pd.DataFrame([{"product_code": "FMF", "year": "2024", "incidents": "2", "deaths": "1"}])
    c = checks_hub.hub_vs_export(hub_table(), "ca", export)
    assert c.status == FAIL and c.counts["mismatching_cells_per_column"] == {"ca_deaths": 1}


def fault_hub(unknown="1"):
    from eval.integration.decisions import FAULT_LABELS

    vals = {lab: "0" for lab in FAULT_LABELS} | {"device_caused": "1", "unknown": unknown}
    return hub_table().assign(**{f"ca_fault_{lab}": [vals[lab], ""] for lab in FAULT_LABELS})


def test_fault_columns_add_up_good_and_broken():
    assert checks_hub.fault_columns_add_up(fault_hub()).status == PASS
    c = checks_hub.fault_columns_add_up(fault_hub(unknown="2"))  # 1 + 0 + 0 + 2 != 2 incidents
    assert c.status == FAIL and c.counts["cells_not_adding_up"] == 1
    assert checks_hub.fault_columns_add_up(hub_table()).status == FAIL  # columns missing from the hub


def test_broken_hub_missing_a_source_fails(tmp_path):
    meta = {"sources": [{"key": k, "rows_in": 1} for k in ("hc_incidents", "open_payments", "device_cyber")]}
    (tmp_path / "category_year.json").write_text(json.dumps(meta))
    c = checks_hub.hub_includes_sources(
        tmp_path / "category_year.json", ["open_payments", "hc_incidents", "device_cyber", "crm_performance"]
    )
    assert (
        c.status == FAIL and c.defects[0]["source"] == "hub" and "crm_performance" in c.defects[0]["summary"]
    )


def test_broken_export_column_missing_from_hub_fails():
    export = pd.DataFrame(
        [{"product_code": "FMF", "year": "2024", "incidents": "2", "deaths": "0", "fault_unknown": "2"}]
    )
    c = checks_hub.hub_vs_export(hub_table(), "ca", export)
    assert c.status == FAIL and c.counts["export_columns_missing_from_hub"] == ["fault_unknown"]
    assert c.counts["column_totals"]["ca_incidents"] == {"hub": "2", "export": "2", "equal": True}


def test_prefixes_consistent_and_clash(tmp_path):
    a = tmp_path / "a.ttl"
    a.write_text(
        "@prefix rel: <https://bmedesign.org/device-reliability-kg/ns/> .\n@prefix core: <https://bmedesign.org/core/ns/> .\n"
    )
    b = tmp_path / "b.ttl"
    b.write_text("@prefix rel: <http://example.org/other#> .\n")
    reg = {"core": "https://bmedesign.org/core/ns/", "rel": "https://bmedesign.org/device-reliability-kg/ns/"}
    own = {"crm_performance": "https://bmedesign.org/device-reliability-kg/"}
    assert checks_a.check_prefixes({"crm_performance": [str(a)]}, reg, own).status == PASS
    c = checks_a.check_prefixes({"crm_performance": [str(a)], "other": [str(b)]}, reg, own)
    assert c.status == FAIL and "rel" in c.evidence[0]["clash"]
    c = checks_a.check_prefixes({"crm_performance": [str(a)]}, {"core": reg["core"]}, own)
    assert c.status == WARN and c.counts["own_vocabulary_not_in_registry"] == 1  # rel: not in the registry


@pytest.mark.parametrize("score", ["confidence", "matchScore"])
def test_questions_read_link_score_before_and_after_rename(score):
    """PR #21 renames <ns>confidence -> <ns>matchScore; the shared link pattern must match either."""
    from rdflib import Graph

    from eval.integration.questions import CY_PROD, PFX

    g = Graph()
    g.parse(
        data=f"""@prefix cyber: <https://bmedesign.org/device-cyber-kg/ns/> .
<urn:l> a cyber:LinkAssertion ; cyber:linkType "product-productcode" ; cyber:linkSubject <urn:p> ;
  cyber:linkObject <https://bmedesign.org/medical-device-kg/id/product-code/fmf> ; cyber:reviewStatus "unreviewed" ;
  cyber:{score} 0.5 .""",
        format="turtle",
    )
    assert len(list(g.query(PFX + f"SELECT ?pc WHERE {{ {CY_PROD} }}"))) == 1


def test_cyber_cutoff_is_read_from_the_source_and_applied_with_accepted_and_rejected():
    """device_cyber D16/D28: score >= transform.CATEGORY_YEAR_MIN_CONFIDENCE or accepted, never rejected. The
    suite reads the cut-off from the source (no literal), and the oracle rule and the SPARQL pattern agree."""
    from rdflib import Graph

    from eval.integration import decisions
    from eval.integration.questions import CY_PROD, PFX

    cut = decisions.module_constant(decisions.CYBER_TRANSFORM, "CATEGORY_YEAR_MIN_CONFIDENCE")
    assert decisions.CYBER_MIN_CONFIDENCE == cut and f">= {cut}" in CY_PROD
    below, above = cut - Decimal("0.01"), cut
    cases = {  # (score, status) -> counts
        (below, "unreviewed"): False,
        (above, "unreviewed"): True,
        (below, "accepted"): True,
        (Decimal("0.99"), "rejected"): False,
    }
    ttl = ["@prefix cyber: <https://bmedesign.org/device-cyber-kg/ns/> ."]
    for i, (score, st) in enumerate(cases):
        assert decisions.cyber_link_counts(score, st) is cases[(score, st)]
        ttl.append(
            f"""<urn:l{i}> a cyber:LinkAssertion ; cyber:linkType "product-productcode" ; cyber:linkSubject <urn:p{i}> ;
  cyber:linkObject <https://bmedesign.org/medical-device-kg/id/product-code/fmf> ; cyber:reviewStatus "{st}" ;
  cyber:matchScore {score} ."""
        )
    g = Graph().parse(data="\n".join(ttl), format="turtle")
    got = {str(r.cprod) for r in g.query(PFX + f"SELECT ?cprod WHERE {{ {CY_PROD} }}")}
    assert got == {f"urn:p{i}" for i, k in enumerate(cases) if cases[k]}


def _cyber_links_graph(cases):
    from rdflib import Graph

    ttl = ["@prefix cyber: <https://bmedesign.org/device-cyber-kg/ns/> ."]
    for i, (score, st) in enumerate(cases):
        ttl.append(
            f"""<urn:l{i}> a cyber:LinkAssertion ; cyber:linkType "product-productcode" ; cyber:linkSubject <urn:p{i}> ;
  cyber:linkObject <https://bmedesign.org/medical-device-kg/id/product-code/fmf> ; cyber:reviewStatus "{st}" ;
  cyber:matchScore {score} ."""
        )
    return Graph().parse(data="\n".join(ttl), format="turtle")


def test_cyber_cutoff_follows_a_changed_transform(tmp_path):
    """If transform.CATEGORY_YEAR_MIN_CONFIDENCE changes again, the oracle rule and the question SPARQL move with
    it (fails on: a copied literal in decisions / questions / oracle)."""
    from eval.integration import decisions
    from eval.integration.questions import PFX, cy_prod

    other = tmp_path / "transform.py"
    other.write_text('from decimal import Decimal\nCATEGORY_YEAR_MIN_CONFIDENCE = Decimal("0.70")\n')
    cut = decisions.cyber_min_confidence(other)
    assert cut == Decimal("0.70")
    cases = [(Decimal("0.60"), "unreviewed"), (Decimal("0.70"), "unreviewed"), (Decimal("0.10"), "accepted")]
    g = _cyber_links_graph(cases)
    for c, want in ((cut, {"urn:p1", "urn:p2"}), (Decimal("0.50"), {"urn:p0", "urn:p1", "urn:p2"})):
        got = {str(r.cprod) for r in g.query(PFX + f"SELECT ?cprod WHERE {{ {cy_prod(c)} }}")}
        assert got == want
        assert {
            f"urn:p{i}" for i, (sc, st) in enumerate(cases) if decisions.cyber_link_counts(sc, st, c)
        } == want


def test_suite_hub_and_source_use_one_cyber_cutoff():
    """The hub (hub/details.py) keeps its own copy; the suite reads the source. All three must agree, or the hub
    recount (C9.hub_vs_raw.device_cyber) would fail on the VM instead of here."""
    from eval.integration import decisions
    from hub import details

    src = decisions.module_constant(decisions.CYBER_TRANSFORM, "CATEGORY_YEAR_MIN_CONFIDENCE")
    assert decisions.CYBER_MIN_CONFIDENCE == src == Decimal(str(details.CYBER_MIN_CONFIDENCE))


def test_no_cyber_cutoff_literal_in_the_suite():
    """No score threshold is written into eval/integration: no float or Decimal("0.x") in [0.05, 1) and no
    ``>= 0.x`` comparison in a query string (fails on: the pre-D28 ``0.25`` literals)."""
    import ast
    import re

    from eval.integration.decisions import REPO

    cmp = re.compile(r"[<>]=?\s*0\.\d")
    found = []
    for path in sorted((REPO / "eval" / "integration").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, float) and 0.05 <= node.value < 1:
                found.append((path.name, node.lineno, node.value))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and cmp.search(node.value):
                found.append((path.name, node.lineno, cmp.search(node.value).group()))
            elif (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", "") == "Decimal"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
                and re.fullmatch(r"0\.\d+", node.args[0].value)
                and Decimal(node.args[0].value) >= Decimal("0.05")
            ):
                found.append((path.name, node.lineno, node.args[0].value))
    assert not found, found


def hc_raw(tmp_path, mapping_rows, assign, labels=None):
    """Minimal hc raw index for Oracle.hc_fault: three incidents, a code table and a mapping."""
    from eval.integration.oracle import Oracle

    raw = tmp_path / "raw"
    raw.mkdir(parents=True)
    pd.DataFrame(
        {
            "INCIDENT_ID": ["1", "2", "3"],
            "RECEIPT_DT": ["2024-01-01"] * 3,
            "HAZARD_SEVERITY_CODE_E": [""] * 3,
            "INCIDENT_TYPE_E": [""] * 3,
        }
    ).to_parquet(raw / "hc_incident.parquet")
    pd.DataFrame(
        {
            "PATIENT_DEV_CD": ["10", "11", "12", "20"],
            "DESC_E": [
                "D14 - No Problem Detected",
                "D01 - Design",
                "D99 - Falsified",
                "C1902 - Device Problem Excluded",
            ],
        }
    ).to_parquet(raw / "hc_patient_device_code_table.parquet")
    pd.DataFrame(assign, columns=["INCIDENT_ID", "PATIENT_DEV_CD"]).to_parquet(
        raw / "hc_incident_patient_device_code.parquet"
    )
    cols = ["imdrf_code", "hc_code_id", "requires_finding", "label", "reason"]
    pd.DataFrame(mapping_rows, columns=cols).to_parquet(raw / "hc_fault_mapping.parquet")
    o = Oracle(tmp_path, remote=None)
    if labels is not None:
        o.FAULT_RANK = {lab: len(labels) - i for i, lab in enumerate(labels)}
    return o


D14_ROWS = [
    ("D14", "10", "", "unknown", "npd"),
    ("D14", "10", "C1902", "not_device_caused", "npd_excluded"),  # same key twice: the run crashed on this
    ("D01", "11", "", "device_caused", "design"),
]


def test_hc_fault_conditional_row_replaces_the_unconditional_one(tmp_path):
    o = hc_raw(
        tmp_path,
        D14_ROWS,
        [("1", "10"), ("1", "20"), ("2", "10"), ("2", "11")],  # 1: D14 + C1902; 2: D14 + D01; 3: nothing
    )
    assert o.hc_fault.to_dict() == {"1": "not_device_caused", "2": "device_caused", "3": "unknown"}


NEW_LABEL = "zz_label_not_in_precedence"  # stands for a label added upstream after this checkout


def test_hc_fault_labels_rank_as_the_source_precedence(tmp_path):
    """Every label in fault.PRECEDENCE (falsified_device included since the hc D13 fix) is used and ranked in
    that order: an incident with two labelled codes gets the higher one."""
    from eval.integration.decisions import FAULT_LABELS

    assert len(FAULT_LABELS) >= 2 and FAULT_LABELS[-1] == "unknown"
    for i, (hi, lo) in enumerate(itertools.pairwise(FAULT_LABELS)):
        rows = [("D01", "11", "", hi, "hi"), ("D99", "12", "", lo, "lo")]
        o = hc_raw(tmp_path / str(i), rows, [("1", "11"), ("1", "12"), ("2", "12")])
        assert o.hc_fault.to_dict() == {"1": hi, "2": lo, "3": "unknown"}, (hi, lo)


def test_hc_fault_unknown_label_is_an_error_until_the_precedence_has_it(tmp_path):
    """A mapping label the precedence does not know is an error, not a silent 'unknown'; once the precedence
    lists it, it is ranked from there."""
    from eval.integration.decisions import FAULT_LABELS

    assert NEW_LABEL not in FAULT_LABELS
    rows = [*D14_ROWS, ("D99", "12", "", NEW_LABEL, "new")]
    o = hc_raw(tmp_path / "a", rows, [("1", "12")])
    with pytest.raises(ValueError, match=NEW_LABEL):
        o.hc_fault  # noqa: B018
    o = hc_raw(
        tmp_path / "b", rows, [("1", "12"), ("1", "11"), ("2", "10")], labels=(NEW_LABEL, *FAULT_LABELS)
    )
    assert o.hc_fault.to_dict() == {"1": NEW_LABEL, "2": "unknown", "3": "unknown"}


def test_fault_columns_follow_the_label_set():
    from eval.integration.decisions import FAULT_LABELS

    assert checks_hub.FAULT_COLS == tuple(f"ca_fault_{x}" for x in FAULT_LABELS)
    c = checks_hub.fault_columns_add_up(fault_hub().assign(**{f"ca_fault_{NEW_LABEL}": ["0", ""]}))
    assert c.status == FAIL and c.counts["unexpected_in_hub"] == [f"ca_fault_{NEW_LABEL}"]


def test_column_totals_count_booleans_as_one():
    export = pd.DataFrame([{"product_code": "FMF", "year": "2024", "incidents": "2", "partial_year": "True"}])
    hub = hub_table().assign(ca_partial_year=["1", ""])
    c = checks_hub.hub_vs_export(hub, "ca", export)
    assert c.counts["column_totals"]["ca_partial_year"] == {"hub": "1", "export": "1", "equal": True}


# ---------------------------------------------------------------------------------- C8 comparison
@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("10", 10),
        ("10.00", Decimal("10")),
        ("2372887757.43", Decimal("2372887757.430")),
        ("1.0E1", 10),
        ("true", True),
        ("", None),
        ("", float("nan")),
        ("RECRUITING", " RECRUITING "),
    ],
)
def test_norm_equates_equal_values(a, b):
    assert checks_c.norm(a) == checks_c.norm(b)


def test_compare_rows_and_sets():
    from eval.integration.questions import Question

    q = Question(id="T", persona="t", question="t", sources=["a", "b"], sparql="", expected=None)
    exp = [{"code": "FMF", "n": 2}, {"code": "FRN", "n": 1}]
    assert checks_c.compare(q, exp, [{"code": "FRN", "n": "1"}, {"code": "FMF", "n": "2.0"}])["equal"]
    r = checks_c.compare(
        q, exp, [{"code": "FMF", "n": "2"}, {"code": "FRN", "n": "1"}, {"code": "FRN", "n": "1"}]
    )
    assert not r["equal"] and r["n_extra"] == 1  # duplicate rows matter in "rows" mode
    q.compare = "set"
    assert checks_c.compare(
        q, exp, [{"code": "FMF", "n": "2"}, {"code": "FRN", "n": "1"}, {"code": "FRN", "n": "1"}]
    )["equal"]


def test_question_set_meets_plan():
    from eval.integration.questions import QUESTIONS

    assert len(QUESTIONS) >= 25
    for q in QUESTIONS.values():
        assert len({s.split(" ")[0] for s in q.sources}) >= 2, q.id
    assert sum(1 for q in QUESTIONS.values() if q.federated) >= 5
    for q in QUESTIONS.values():
        if isinstance(q.sparql, str):
            from rdflib.plugins.sparql import prepareQuery

            prepareQuery(q.sparql)  # every static question parses


def test_question_runner_reports_failures_not_crashes():
    from eval.integration.questions import Question

    q = Question(
        id="T",
        persona="t",
        question="t",
        sources=["a", "b"],
        sparql="SELECT * {}",
        expected=lambda o: [{"x": 1}],
    )
    assert checks_c.run_question(q, lambda s: [{"x": "1"}], None).status == PASS
    assert checks_c.run_question(q, lambda s: [{"x": "2"}], None).status == FAIL

    def boom(_):
        raise RuntimeError("endpoint down")

    c = checks_c.run_question(q, boom, None)
    assert c.status == FAIL and "endpoint down" in c.evidence["error"]


# ---------------------------------------------------------------------------------- raw re-implementations
def test_raw_rules():
    from eval.integration.oracle import looks_like_npi
    from eval.integration.rawindex import classify_pdi, gs1_check_ok, norm_nct

    assert gs1_check_ok("00885074358994") and not gs1_check_ok("00885074358998")
    assert classify_pdi("00885074358994") == ("gtin14", "00885074358994")
    assert classify_pdi("885074358994") == ("gtin_padded", "00885074358994")
    assert classify_pdi("885074358998")[0] == "bad_check_digit"
    assert classify_pdi("8.85074E+11")[0] == "excel_mangled"
    assert classify_pdi("+H123ABC1")[1] == "H123ABC1"
    assert classify_pdi("")[0] == "missing"
    assert norm_nct(" nct 01234567 ") == "NCT01234567" and norm_nct("NCT123") is None
    assert looks_like_npi("1234567893") and not looks_like_npi("1234567890")


def test_report_renders(tmp_path):
    from eval.integration.report import write_report
    from eval.integration.results import Check

    c = Check(
        "A3.x",
        "t",
        FAIL,
        counts={"n": 1},
        tells_us="a",
        does_not_tell_us="b",
        defects=[{"source": "hc_incidents", "summary": "s", "evidence": ["e"]}],
    )
    q = Check("C8.X01", "question?", PASS, counts={"sources": ["a", "b"], "federated": [], "rows": 5})
    res = {
        "started": "s",
        "finished": "f",
        "endpoint": "e",
        "summary": {"pass": 1, "fail": 1},
        "inputs": {"hub": {"run_id": "r", "bytes": 1, "manifest_triples": None}},
        "timings_seconds": {},
        "remote": {},
        "dangling": [],
        "checks": [c.to_dict(), q.to_dict()],
    }
    md, js = write_report(res, tmp_path)
    text = md.read_text()
    assert "## Defects by owning source" in text and "### hc_incidents" in text and "| X01 |" in text
    assert json.loads(js.read_text())["summary"]["fail"] == 1


@pytest.mark.vm
def test_vm_combined_store_answers():  # pragma: no cover - needs the VM's :3041
    from common.sparql import SparqlClient

    n = SparqlClient("http://localhost:3041/integration_all/sparql").select(
        "SELECT (COUNT(*) AS ?n) { ?s ?p ?o }"
    )
    assert int(n[0]["n"]) > 0
