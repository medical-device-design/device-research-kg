"""Hardening checks for hc_incidents (eval/reports/hc_incidents_hardening.md), on the fixture extract.

Every check here is also shown to FAIL on a deliberately broken input:
* mutation suite: 48 defect kinds injected into a built fixture output -> validate.py must fail;
* record trace, category_year recount, determinism, run-directory ordering, update path.
"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import sys
from pathlib import Path

import pytest
from rdflib import URIRef

from common.iri import HC_INCIDENTS as HC
from sources.hc_incidents import fault, transform
from sources.hc_incidents import validate as hv
from sources.hc_incidents.checks import determinism, rawread, recount, runs, trace, update_path
from sources.hc_incidents.extract import parse_code_table, read_all, resolve_retired
from sources.hc_incidents.localtdb import RdflibStore

FIX = Path(__file__).parent / "fixtures"
RUN_ID = "20261208T000000Z"
NS = HC.base + "ns/"
ID = HC.ID
DEC = "http://www.w3.org/2001/XMLSchema#decimal"


def _i(path: str) -> str:
    return f"<{ID}{path}>"


def _n(name: str) -> str:
    return f"<{NS}{name}>"


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    root = tmp_path_factory.mktemp("base")
    raw, out = root / "raw", root / "out"
    shutil.copytree(FIX / "extract", raw / "extract")
    shutil.copytree(FIX / "frink", raw / "frink")
    transform.build(raw / "extract", raw / "frink" / "product_codes.tsv", out, RUN_ID, "2026-12-08T21:24:45Z")
    return root


def _validate(
    tmp: Path,
    base: Path,
    nt=None,
    extract=None,
    table=None,
    extract_after=None,
    build_mapping=None,
    mapping=None,
    void=None,
):
    """Copy the fixture build, apply one mutation, run validate.run_validation offline.

    ``build_mapping`` / ``mapping`` edit the device-fault mapping the build uses / validation checks against."""
    raw, out, run = tmp / "raw", tmp / "out", tmp / "runs" / RUN_ID
    shutil.copytree(base / "raw", raw)
    if extract or build_mapping:
        if extract:
            extract(raw / "extract")
        transform.build(
            raw / "extract",
            raw / "frink" / "product_codes.tsv",
            out,
            RUN_ID,
            "2026-12-08T21:24:45Z",
            fault_mapping=build_mapping(tmp / "build_mapping.csv") if build_mapping else fault.MAPPING,
        )
    else:
        shutil.copytree(base / "out", out)
    if nt:
        f = sorted(out.glob("*.nt"))[0]
        f.write_text("".join(nt(f.read_text(encoding="utf-8").splitlines(keepends=True))), encoding="utf-8")
    if table:
        table(out / "category_year.csv")
    if void:
        void(out / "void.ttl")
    if extract_after:  # the graph came from a different extract than the one validated against
        extract_after(raw / "extract")
    run.mkdir(parents=True)
    return hv.run_validation(
        run,
        out,
        raw,
        RUN_ID,
        store_factory=RdflibStore,
        riot=False,
        min_link_rate=0.5,
        competency=False,
        allow_skip=ALLOW,
        fault_mapping=mapping(tmp / "mapping.csv") if mapping else None,
    )


ALLOW = frozenset({"riot", "frink_now", "competency"})  # no Jena, no network, no competency on 4 incidents


@pytest.fixture(autouse=True)
def _frink_offline(monkeypatch):
    """Validation here never calls FRINK; monkeypatch keeps the variable out of other test modules."""
    monkeypatch.setenv("HC_FRINK_OFFLINE", "1")


def failures(rep) -> set[str]:
    out = set()
    for step in rep.data["steps"].values():
        for c in step["checks"]:
            if c["status"] == "fail":
                out.add(c["name"])
                if isinstance(c.get("results"), dict):
                    out |= {f"guard:{k}" for k, v in c["results"].items() if v}
    return out


# ---------------- N-Triples mutation helpers ----------------
def replace(subj: str, pred: str, old: str, new: str):
    def f(lines):
        hit = [
            i for i, ln in enumerate(lines) if ln.startswith(subj + " ") and f" {pred} " in ln and old in ln
        ]
        assert hit, (subj, pred, old)
        for i in hit:
            lines[i] = lines[i].replace(old, new)
        return lines

    return f


def drop(subj: str, pred: str | None = None):
    def f(lines):
        keep = [ln for ln in lines if not (ln.startswith(subj + " ") and (pred is None or f" {pred} " in ln))]
        assert len(keep) < len(lines), (subj, pred)
        return keep

    return f


def add(*triples: str):
    return lambda lines: lines + [t + " .\n" for t in triples]


def link_subject(lines, code: str) -> str:
    for ln in lines:
        if f"{_n('toProductCode')} <https://bmedesign.org/medical-device-kg/id/product-code/{code}>" in ln:
            return ln.split(" ", 1)[0]
    raise AssertionError(code)


def on_link(code: str, pred: str, rx: str, new: str):
    def f(lines):
        s = link_subject(lines, code)
        out = [re.sub(rx, new, ln) if ln.startswith(s + " ") and f" {pred} " in ln else ln for ln in lines]
        assert out != lines
        return out

    return f


def dup_incident_row(ex: Path) -> None:
    p = ex / "INCIDENT.dsv"
    lines = p.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    lines.append(lines[1].replace('"2020-03-02"', '"2020-04-02"'))
    p.write_text("".join(lines), encoding="utf-8-sig")


def edit_table(fn):
    def f(path: Path) -> None:
        with open(path, encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        rows = fn(rows)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)

    return f


def set_cell(code, year, col, val):
    def fn(rows):
        for r in rows:
            if r["product_code"] == code and r["year"] == str(year):
                r[col] = val
        return rows

    return fn


INC101, INC102, INC103 = _i("incident/101"), _i("incident/102"), _i("incident/103")
ID102 = _i("incident-device/102/9001")


def drop_line(text: str):
    def f(lines):
        keep = [ln for ln in lines if text not in ln]
        assert len(keep) == len(lines) - 1, text
        return keep

    return f


def edit_void(fn):
    """void.ttl parsed, edited by ``fn(graph)`` and written back (Turtle layout is rdflib's, so no text edits)."""

    def f(path: Path) -> None:
        from rdflib import Graph

        g = Graph().parse(path, format="turtle")
        fn(g)
        path.write_text(g.serialize(format="turtle"), encoding="utf-8")

    return f


def _void_set(pred: str, value):
    def fn(g):
        ds = URIRef(str(transform.VOID_DATASET))
        g.remove((ds, URIRef(pred), None))
        if value is not None:
            g.add((ds, URIRef(pred), value))

    return fn


def _void_rename(new: str):
    def fn(g):
        old = URIRef(str(transform.VOID_DATASET))
        for s_, p_, o_ in list(g.triples((old, None, None))):
            g.remove((s_, p_, o_))
            g.add((URIRef(new), p_, o_))

    return fn


DCT = "http://purl.org/dc/terms/"
VOID_CHECK = "void.ttl in the family form"


def edit_mapping(fn):
    """A device-fault mapping edited by ``fn(rows) -> rows``, written to the given path."""

    def f(dest: Path) -> Path:
        with open(fault.MAPPING, encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        rows = fn(rows)
        with open(dest, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        return dest

    return f


def flip(imdrf: str, label: str):
    def fn(rows):
        for r in rows:
            if r["imdrf_code"] == imdrf:
                r["label"] = label
        return rows

    return fn


def add_assignment(iid: str, code: str):
    def f(ex: Path) -> None:
        p = ex / "INCIDENT_PATIENT_DEVICE_CODE.dsv"
        p.write_text(p.read_text(encoding="utf-8-sig") + f"{iid}|{code}\n", encoding="utf-8-sig")

    return f


def drop_assignment(iid: str, code: str):
    def f(ex: Path) -> None:
        p = ex / "INCIDENT_PATIENT_DEVICE_CODE.dsv"
        lines = p.read_text(encoding="utf-8-sig").splitlines(keepends=True)
        keep = [ln for ln in lines if ln.strip() != f"{iid}|{code}"]
        assert len(keep) == len(lines) - 1
        p.write_text("".join(keep), encoding="utf-8-sig")

    return f


INC104 = _i("incident/104")
FAULT_RAW = "device-fault label, reason and basis in the graph equal"
FAULT_INTERNAL = "graph-internal consistency"
DATE = "<http://www.w3.org/2001/XMLSchema#date>"
MUTATIONS = {
    # kind: (mutation kwargs, failures that must appear)
    "wrong_receipt_date_same_year": (
        {"nt": replace(INC101, _n("receiptDate"), '"2020-03-02"', '"2020-03-09"')},
        ["record-level trace"],
    ),
    "impossible_calendar_date": (
        {"nt": replace(INC102, _n("awarenessDate"), '"2021-06-01"', '"2021-02-30"')},
        ["guard:date_literal_not_a_valid_xsd_date", "record-level trace"],
    ),
    "implausible_year_date": (
        {"nt": replace(INC102, _n("awarenessDate"), '"2021-06-01"', '"0202-06-01"')},
        ["guard:date_literal_not_a_valid_xsd_date", "record-level trace"],
    ),
    "unknown_imdrf_code_assigned": (
        {"nt": add(f"{INC101} {_n('deviceProblem')} {_i('code/999999')}")},
        ["guard:dangling_code_assignment", "record-level trace", "raw counts == SPARQL counts"],
    ),
    "malformed_imdrf_notation": (
        {
            "nt": replace(
                _i("code/11"), "<http://www.w3.org/2004/02/skos/core#notation>", '"A0401"', '"Z0401"'
            )
        },
        ["guard:imdrf_notation_malformed", "record-level trace"],
    ),
    "accepted_link_match_score_below_0_6": (
        {"nt": on_link("frn", _n("matchScore"), r'"[0-9.]+"', '"0.3"')},
        ["guard:accepted_link_match_score_below_0_6"],
    ),
    # void.ttl (kgctl L2-METADATA): family fields present, our licence kept, same dataset IRI as the build node
    "void_claims_cc0": (  # what `kgctl conform` writes: must never pass for this graph
        {"void": edit_void(_void_set(DCT + "license", URIRef(hv.CC0)))},
        [VOID_CHECK],
    ),
    "void_without_version": (
        {"void": edit_void(_void_set("http://www.w3.org/2002/07/owl#versionInfo", None))},
        [VOID_CHECK],
    ),
    "void_without_issued": (
        {"void": edit_void(_void_set(DCT + "issued", None))},
        [VOID_CHECK],
    ),
    "void_dataset_iri_not_the_build_nodes": (  # the IRI void.ttl used before the family form
        {"void": edit_void(_void_rename(HC.ID + "void/hc-device-incidents-kg"))},
        [VOID_CHECK],
    ),
    "accepted_link_from_q_z_letter_code": (
        {"nt": on_link("qkq", _n("linkStatus"), "LinkRejected", "LinkAccepted")},
        [
            "guard:accepted_link_from_hc_own_letter_code",
            "guard:accepted_link_not_agree_or_partial",
            "accepted / rejected link sets",
        ],
    ),
    "owl_same_as": (
        {
            "nt": add(
                f"{_i('device/9001')} <http://www.w3.org/2002/07/owl#sameAs> <https://bmedesign.org/medical-device-kg/id/product-code/frn>"
            )
        },
        ["guard:owl_same_as_used"],
    ),
    "missing_provenance": (
        {"nt": drop(INC103, "<https://bmedesign.org/core/ns/sourceRecordId>")},
        ["guard:record_without_provenance", "record-level trace"],
    ),
    "dataset_node_without_provenance": (
        {"nt": drop(_i(f"dataset/{RUN_ID.lower()}"), "<https://bmedesign.org/core/ns/sourceRecordId>")},
        ["guard:dataset_or_scheme_node_without_provenance"],
    ),
    "scheme_node_without_provenance": (
        {"nt": drop(_i("scheme/hc_imdrf_codes"), "<https://bmedesign.org/core/ns/sourceDataset>")},
        ["guard:dataset_or_scheme_node_without_provenance"],
    ),
    "retrieved_at_written_as_datetime": (  # a code node: every code is in the SHACL sample
        {
            "nt": replace(
                _i("code/11"),
                "<https://bmedesign.org/core/ns/retrievedAt>",
                '"2026-12-08"^^<http://www.w3.org/2001/XMLSchema#date>',
                '"2026-12-08T21:24:45Z"^^<http://www.w3.org/2001/XMLSchema#dateTime>',
            )
        },
        ["guard:retrieved_at_not_xsd_date", "SHACL"],
    ),
    "duplicate_incident_row_in_extract": (
        {"extract_after": dup_incident_row},
        ["incident ids unique", "record-level trace"],
    ),
    "duplicate_incident_iri_in_graph": (
        {"nt": add(f'{INC102} {_n("receiptDate")} "2021-06-16"^^{DATE}')},
        ["guard:incident_not_exactly_one_receipt_date_type_year", "record-level trace"],
    ),
    "dangling_fda_product_code_iri": (
        {"nt": on_link("frn", _n("toProductCode"), "product-code/frn", "product-code/qqq")},
        ["FRINK snapshot used for matching", "accepted / rejected link sets"],
    ),
    "malformed_fda_product_code_iri": (
        {"nt": on_link("maf", _n("toProductCode"), "product-code/maf", "product-code/MAF1")},
        ["guard:product_code_iri_malformed", "accepted / rejected link sets"],
    ),
    "invalid_severity": (
        {"nt": replace(INC101, _n("hazardSeverity"), "SeverityDeath", "SeverityCatastrophic")},
        ["guard:severity_not_controlled", "raw counts == SPARQL counts", "record-level trace"],
    ),
    "severity_swapped_death_to_injury": (
        {"nt": replace(INC101, _n("hazardSeverity"), "SeverityDeath", "SeverityInjury")},
        ["raw counts == SPARQL counts", "record-level trace"],
    ),
    "orphan_incident_device": (
        {"nt": drop(_i("incident-device/104/9005"), _n("incident"))},
        ["guard:orphan_incident_device", "record-level trace"],
    ),
    "incident_deleted": (
        {"nt": drop(INC103)},
        ["raw counts == SPARQL counts", "guard:dangling_incident_reference", "record-level trace"],
    ),
    "conclusion_resolved_to_finding": (  # D1401 (23) -> C1901 (22): a conclusion resolving to a finding
        {"nt": add(f"{_i('code/23')} {_n('resolvedTo')} {_i('code/22')}")},
        ["guard:resolved_to_other_code_type", "record-level trace"],
    ),
    "retired_code_resolved_to_non_replacement": (
        {"nt": replace(_i("code/12"), _n("resolvedTo"), "code/11>", "code/21>")},
        [
            "guard:retired_resolved_to_non_replacement",
            "guard:retired_replacement_not_resolved",
            "guard:resolved_to_other_code_type",
            "record-level trace",
        ],
    ),
    "retired_code_resolved_to_retired_code": (
        {"nt": replace(_i("code/13"), _n("resolvedTo"), "code/11>", "code/12>")},
        ["guard:resolved_to_retired_code", "guard:retired_replacement_not_resolved", "record-level trace"],
    ),
    "dropped_french_field_present": (
        {"nt": add(f'{_i("incident-device/101/9001")} {_n("usageSpecialty")} "HOPITAL GENERALE"')},
        ["record-level trace"],
    ),
    "blank_node": (
        {"nt": add('_:b0 <http://www.w3.org/2000/01/rdf-schema#label> "x"')},
        ["guard:blank_nodes"],
    ),
    "undeclared_predicate": (
        {"nt": add(f'{INC101} {_n("narrative")} "free text"')},
        ["vocabulary", "record-level trace"],
    ),
    "category_year_count_changed": (
        {"table": edit_table(set_cell("FRN", 2020, "deaths", "2"))},
        ["category_year.csv"],
    ),
    "category_year_code_missing": (
        {"table": edit_table(lambda rows: [r for r in rows if r["product_code"] != "MAF"])},
        ["category_year.csv"],
    ),
    # --- independent audit follow-up (dates after the extract, trade names, every category_year column) ---
    "awareness_date_after_extract": (
        {"nt": replace(INC102, _n("awarenessDate"), '"2021-06-01"', '"2030-06-01"')},
        ["guard:date_outside_extract_window", "record-level trace"],
    ),
    "future_incident_date_kept": (
        {"nt": add(f'{INC101} {_n("incidentDate")} "2030-11-20"^^{DATE}')},
        ["guard:date_outside_extract_window", "raw counts", "record-level trace"],
    ),
    "alternate_trade_name_dropped": (
        {"nt": drop_line('"ACME INFUSION PUMP II"')},
        ["several trade names", "raw counts", "record-level trace"],
    ),
    "alternate_trade_name_altered": (
        {"nt": replace(ID102, _n("tradeName"), '"ACME INFUSION PUMP II"', '"ACME PUMP 2"')},
        ["several trade names", "record-level trace"],
    ),
    "category_year_conclusion_changed": (
        {"table": edit_table(set_cell("FRN", 2020, "conclusion_design", "7"))},
        ["category_year.csv"],
    ),
    "category_year_top_problem_changed": (
        {"table": edit_table(set_cell("FRN", 2021, "top_problem_l1_1", "A99 Invented (1)"))},
        ["category_year.csv"],
    ),
    "category_year_flag_wrong": (
        {"table": edit_table(set_cell("FRN", 2021, "partial_year", "True"))},
        ["category_year.csv"],
    ),
    # --- derived device-fault label (D25) -------------------------------------------------------------
    # flip one code's mapping: D01 (incident 101) device_caused -> not_device_caused
    "fault_mapping_flipped_in_build": (
        {"build_mapping": edit_mapping(flip("D01", "not_device_caused"))},
        [
            "committed device-fault mapping",
            FAULT_RAW,
            "incidents.csv",
            "raw counts == SPARQL counts",
            "record-level trace",
            "category_year.csv",
        ],
    ),
    "fault_mapping_flipped_in_validation": (
        {"mapping": edit_mapping(flip("D01", "not_device_caused"))},
        ["committed device-fault mapping", FAULT_RAW, FAULT_INTERNAL, "incidents.csv", "raw counts"],
    ),
    # incident 104 has D1401 (unknown) + D14 (not_device_caused) -> not_device_caused; a D01 code must win
    "device_caused_code_added_to_multi_code_incident_raw": (
        {"extract_after": add_assignment("104", "17")},  # 104 has no accepted link: not in category_year
        [FAULT_RAW, "incidents.csv", "raw counts", "record-level trace"],
    ),
    "device_caused_code_added_to_multi_code_incident_graph": (
        {"nt": add(f"{INC104} {_n('investigationConclusion')} {_i('code/17')}")},
        [FAULT_INTERNAL, "raw counts", "record-level trace"],
    ),
    "fault_mapping_row_deleted": (
        {"mapping": edit_mapping(lambda rows: [r for r in rows if r["imdrf_code"] != "D14"])},
        ["mapping covers every investigation conclusion code", "committed device-fault mapping"],
    ),
    # D14 is not_device_caused only with finding C1902 (incident 104 has D14 + C1902, code 24)
    "d14_c1902_finding_removed_from_raw": (
        {"extract_after": drop_assignment("104", "24")},
        [FAULT_RAW, "incidents.csv", "raw counts", "record-level trace"],
    ),
    "d14_c1902_finding_removed_from_graph": (
        {"nt": drop_line(f"{INC104} {_n('investigationFinding')} {_i('code/24')}")},
        [FAULT_INTERNAL, "raw counts", "record-level trace"],
    ),
    "d14_c1902_condition_row_deleted": (
        {"mapping": edit_mapping(lambda rows: [r for r in rows if r["requires_finding"] != "C1902"])},
        ["committed device-fault mapping", FAULT_RAW, FAULT_INTERNAL, "incidents.csv", "raw counts"],
    ),
    "fault_label_concept_changed_in_graph": (
        {"nt": replace(INC101, _n("deviceFaultLabel"), "FaultDeviceCaused", "FaultUnknown")},
        [FAULT_RAW, FAULT_INTERNAL, "raw counts", "record-level trace"],
    ),
}


def test_family_conformance_on_fixture_build(base):
    """kgctl L2: the 0-1 link score is hci:matchScore (not a local 'confidence', which kgctl reads as
    core:confidence high|medium|low); void.ttl is in the family form and its only finding is the licence (a PI
    decision); its dataset is the one the build node names with core:sourceDataset."""
    from common.void import CC0, problems

    out = base / "out"
    nt = "".join(f.read_text(encoding="utf-8") for f in sorted(out.glob("*.nt")))
    assert "/ns/confidence>" not in nt and _n("matchScore") in nt
    assert problems((out / "void.ttl").read_text(encoding="utf-8")) == [
        f"{transform.VOID_DATASET}: licence is not {CC0}"
    ]
    assert str(transform.VOID_DATASET) == HC.ID + "dataset/hc_device_incidents_kg"
    build = _i(f"dataset/{RUN_ID.lower()}")
    assert f"{build} <https://bmedesign.org/core/ns/sourceDataset> <{transform.VOID_DATASET}> ." in nt


def test_unmutated_fixture_build_passes(base, tmp_path):
    rep = _validate(tmp_path, base)
    assert rep.passed, failures(rep)
    trc = [c for c in rep.data["steps"]["reconciliation"]["checks"] if c["name"].startswith("record-level")][
        0
    ]
    assert trc["status"] == "pass" and trc["sampled"] == 4 and trc["fields_compared"] > 100


def test_unallowed_skips_fail(base, tmp_path):
    """A skipped riot / FRINK-now / competency check fails unless the caller names it (audit weakness 1)."""
    rep = _validate(tmp_path / "a", base)
    assert rep.passed and rep.data["allowed_skips"] == sorted(ALLOW)
    raw, out, run = tmp_path / "a" / "raw", tmp_path / "a" / "out", tmp_path / "b"
    run.mkdir()
    rep = hv.run_validation(
        run, out, raw, RUN_ID, store_factory=RdflibStore, riot=False, min_link_rate=0.5, competency=False
    )
    got = failures(rep)
    assert not rep.passed
    assert {"riot --validate", "competency queries"} <= got
    assert any(g.startswith("accepted FDA product-code targets in the graph exist on FRINK now") for g in got)


def test_allowed_skips_env(monkeypatch):
    monkeypatch.setenv("HC_ALLOW_SKIP", "riot")
    assert hv.allowed_skips("production") == {"riot"}
    assert hv.allowed_skips("fixture") == {"riot", "frink_now", "competency"}
    monkeypatch.setenv("HC_ALLOW_SKIP", "guards")
    with pytest.raises(SystemExit):
        hv.allowed_skips("production")


def test_fixture_profile_refused_outside_the_fixture(tmp_path, monkeypatch):
    """HC_VALIDATE_PROFILE=fixture lowers the link floor; a real-sized extract must refuse it."""
    ext = tmp_path / "extract"
    shutil.copytree(FIX / "extract", ext)
    monkeypatch.delenv("HC_VALIDATE_PROFILE", raising=False)
    assert hv.validate_profile(ext) == "production"
    monkeypatch.setenv("HC_VALIDATE_PROFILE", "fixture")
    assert hv.validate_profile(ext) == "fixture"
    f = ext / "INCIDENT.dsv"
    text = f.read_text(encoding="utf-8-sig")
    last = text.splitlines()[-1]
    rest = last.split("|", 1)[1]
    extra = "".join(f"{9000 + k}|{rest}\n" for k in range(hv.FIXTURE_MAX_INCIDENTS))
    f.write_text(text.rstrip("\n") + "\n" + extra, encoding="utf-8-sig")
    with pytest.raises(SystemExit, match="refused"):
        hv.validate_profile(ext)
    monkeypatch.setenv("HC_VALIDATE_PROFILE", "lenient")
    with pytest.raises(SystemExit):
        hv.validate_profile(ext)


def test_resolved_to_keeps_code_type():
    """D1401 'use D14 and C1901': replacedBy keeps both, resolvedTo only the conclusion (D13)."""
    t = parse_code_table(read_all(FIX / "extract")["PATIENT_DEVICE_CODE_TABLE"])
    res = resolve_retired(t)
    assert res["final_all"]["23"] == ("21", "22") and res["resolved_all"]["23"] == ("21",)
    assert res["stats"]["replacement_of_other_code_type"] == 1
    raw = rawread.code_table(FIX / "extract")
    assert raw["23"]["final"] == ("21", "22") and raw["23"]["resolved"] == ("21",)
    assert raw["21"]["resolved"] == ("21",)


def test_competency_snapshot_gates_same_extract_only():
    res = {"q.rq": {"status": "pass", "rows": 2, "first_row": {"a": "1"}, "rows_sha256": "x"}}
    snap = {"_extract_sha256": "E", "q.rq": {"rows": 2, "first_row": {"a": "1"}, "rows_sha256": "x"}}
    assert hv.compare_snapshot(snap, res, "E") == {"same_extract": True, "differences": {}, "queries": 1}
    snap["q.rq"]["rows_sha256"] = "y"
    c = hv.compare_snapshot(snap, res, "E")
    assert c["same_extract"] and "q.rq" in c["differences"]
    assert not hv.compare_snapshot(snap, res, "NEW")["same_extract"]
    assert "no snapshot" in hv.compare_snapshot({}, res, "E")["differences"].values()


def test_snapshot_digest_ignores_run_specific_values_only():
    a = [
        {"what": "sourceDataset", "value": "https://x/id/dataset/20261209t011432z"},
        {"what": "retrievedAt", "value": "2026-12-09T01:14:32Z"},
        {"what": "receiptDate", "value": "2020-03-02"},
    ]
    b = [
        {"what": "sourceDataset", "value": "https://x/id/dataset/20261209t043047z"},
        {"what": "retrievedAt", "value": "2026-12-09T04:30:47Z"},
        {"what": "receiptDate", "value": "2020-03-02"},
    ]
    assert hv.rows_digest(a) == hv.rows_digest(b)
    # retrievedAt is an xsd:date since the family conformance fix: a build fetched a day later must match too
    a[1]["value"], b[1]["value"] = "2026-12-09", "2026-12-10"
    assert hv.rows_digest(a) == hv.rows_digest(b)
    b[2]["value"] = "2020-03-03"  # a real value still counts, including a date
    assert hv.rows_digest(a) != hv.rows_digest(b)
    b[2]["value"] = "2020-03-02"
    b[0]["value"] = "https://x/id/dataset/other"
    assert hv.rows_digest(a) != hv.rows_digest(b)


def test_transform_keeps_every_trade_name_and_drops_dates_after_extract(base):
    nt = "".join(f.read_text(encoding="utf-8") for f in sorted((base / "out").glob("*.nt")))
    names = [ln for ln in nt.splitlines() if ln.startswith(ID102 + " " + _n("tradeName"))]
    assert sorted(names) == sorted(
        f'{ID102} {_n("tradeName")} "{x}" .' for x in ("ACME INFUSION PUMP", "ACME INFUSION PUMP II")
    )
    assert "2030-11-20" not in nt
    stats = json.loads((base / "out" / "transform_stats.json").read_text())["stats"]
    assert stats["INCIDENT_DT_after_extract_dropped"] == 1 and stats["incident_device_extra_trade_names"] == 1


def test_transform_refuses_repeated_device_rows_that_differ_beyond_trade_name(tmp_path):
    ex = tmp_path / "raw" / "extract"
    shutil.copytree(FIX / "extract", ex)
    p = ex / "INCIDENT_DEVICE.dsv"
    s = p.read_text(encoding="utf-8-sig")
    s = s.replace(
        '102|9001|"ACME INFUSION PUMP II"|"80FRN"|"2"', '102|9001|"ACME INFUSION PUMP II"|"80FRN"|"3"'
    )
    p.write_text(s, encoding="utf-8-sig")
    with pytest.raises(Exception, match="differs outside TRADE_NAME"):
        transform.build(
            ex, FIX / "frink" / "product_codes.tsv", tmp_path / "out", RUN_ID, "2026-12-08T21:24:45Z"
        )


# ---------------- derived device-fault label (D25) ----------------
FIXTURE_FAULT = {
    "101": ("device_caused", "design", ("17",)),  # D01
    "102": ("device_caused", "design", ("18",)),  # D0101
    "103": ("unknown", "no_conclusion", ()),  # no conclusion code
    "104": ("not_device_caused", "no_device_problem_confirmed", ("21",)),  # D1401 + D14 with C1902 finding
}


def test_fault_label_on_fixture_graph_table_and_sql(base):
    from sources.hc_incidents.checks import fault_sql

    out = base / "out"
    assert hv.read_incidents_csv(out / "incidents.csv") == FIXTURE_FAULT
    assert fault_sql.raw_labels(base / "raw" / "extract")["labels"] == FIXTURE_FAULT
    assert hv.graph_fault_labels(_graph_store(out)) == FIXTURE_FAULT
    with open(out / "incidents.csv", encoding="utf-8", newline="") as fh:
        rows = {r["incident_id"]: r for r in csv.DictReader(fh)}
    assert rows["104"]["device_fault_basis_imdrf"] == "D14" and rows["103"]["device_fault_basis"] == ""
    assert (out / "device_fault_label_mapping.csv").read_bytes() == fault.MAPPING.read_bytes()


def test_category_year_counts_incidents_per_fault_label(base):
    with open(base / "out" / "category_year.csv", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:  # the five label columns partition the incidents of each cell
        assert sum(int(r[f"fault_{lab}"]) for lab in fault.PRECEDENCE) == int(r["incidents"])
    assert sum(int(r["fault_device_caused"]) for r in rows) > 0


def _synthetic(seed: int, n: int = 600):
    """Random incidents over every mapped code, the finding codes the mapping conditions on (C1902) and its
    siblings, plus a non-conclusion code that must be ignored."""
    import random

    import pandas as pd

    m = fault.load_mapping()
    rnd = random.Random(seed)
    one = m.drop_duplicates(subset=["imdrf_code", "hc_code_id"])
    codes = pd.DataFrame(
        {
            "id": [r.hc_code_id or f"9{i}" for i, r in enumerate(one.itertuples())]
            + ["70", "71", "72", "73"],
            "imdrf": [r.imdrf_code or None for r in one.itertuples()] + ["A0401", "C1902", "C1901", "C19"],
            "type": [fault.CONCLUSION_TYPE] * len(one)
            + ["Medical Device Problem"]
            + [fault.FINDING_TYPE] * 3,
        }
    )
    pool = codes["id"].tolist()
    d14 = one.loc[one["imdrf_code"] == "D14", "hc_code_id"].iloc[0]
    d13 = one.loc[one["imdrf_code"] == "D13", "hc_code_id"].iloc[0]
    ids = [str(1000 + i) for i in range(n)]
    asg = [(i, c) for i in ids for c in rnd.sample(pool, rnd.choice([0, 1, 1, 2, 3, 5]))]
    asg += [(i, d14) for i in ids[::7]] + [(i, "71") for i in ids[::11]]  # enough D14 and D14+C1902
    asg += [(i, d13) for i in ids[3::13]]  # enough D13 (falsified_device) next to every other label
    asg += asg[:20]  # repeated rows count once
    return ids, codes, pd.DataFrame(asg, columns=["INCIDENT_ID", "PATIENT_DEV_CD"]), m


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_sql_and_pandas_implementations_agree(seed):
    import pandas as pd

    from sources.hc_incidents.checks import fault_sql

    ids, codes, asg, m = _synthetic(seed)
    py = fault.label_incidents(pd.Series(ids), asg, codes, m)
    got_py = {r.incident_id: (r.label, r.reason, r.basis) for r in py.itertuples()}
    imdrf = dict(zip(codes["id"], codes["imdrf"].fillna(""), strict=True))
    conc = set(codes.loc[codes["type"] == fault.CONCLUSION_TYPE, "id"])
    fnd = set(codes.loc[codes["type"] == fault.FINDING_TYPE, "id"])
    triples = [(i, c, imdrf[c]) for i, c in asg.itertuples(index=False) if c in conc]
    findings = [(i, imdrf[c]) for i, c in asg.itertuples(index=False) if c in fnd]
    sql = fault_sql.label(triples, ids, fault_sql.read_mapping(), findings)
    assert not sql["unmapped"] and got_py == sql["labels"]
    labels = {v[0] for v in got_py.values()}
    assert labels == set(fault.PRECEDENCE)  # every label reached
    assert any(len(v[2]) > 1 for v in got_py.values())  # several deciding codes reached
    reasons = {x for v in got_py.values() for x in v[1].split(";")}
    assert {
        "no_device_problem_confirmed",
        "no_problem_confirmed_or_not_reproduced",
    } <= reasons  # both D14 rows


def test_precedence_rule_by_hand():
    import pandas as pd

    m = fault.load_mapping()
    hcid = {r.imdrf_code: r.hc_code_id for r in m.itertuples() if r.imdrf_code}
    finding = {"C1902": "71", "C1901": "72", "C19": "73"}
    codes = pd.DataFrame(
        {
            "id": list(hcid.values()) + list(finding.values()),
            "imdrf": list(hcid) + list(finding),
            "type": [fault.CONCLUSION_TYPE] * len(hcid) + [fault.FINDING_TYPE] * len(finding),
        }
    )
    nr = "no_problem_confirmed_or_not_reproduced"
    cases = {
        "1": (["D15", "D11", "D12", "D02"], ("device_caused", "component", ("D02",))),
        "2": (["D15", "D11", "D12"], ("known_inherent_risk", "known_inherent_risk", ("D12",))),
        "3": (
            ["D15", "D16", "D1001", "D11"],
            ("not_device_caused", "patient_condition;user", ("D1001", "D11")),
        ),
        "4": (["D15", "D16"], ("unknown", "cause_not_established;conclusion_pending", ("D15", "D16"))),
        "5": ([], ("unknown", "no_conclusion", ())),
        "6": (["D01", "D0101", "D03"], ("device_caused", "design;manufacturing", ("D01", "D0101", "D03"))),
        # D14 counts as not_device_caused only with finding C1902 (DECISIONS D25)
        "7": (["D14"], ("unknown", nr, ("D14",))),
        "8": (["D14", "C1902"], ("not_device_caused", "no_device_problem_confirmed", ("D14",))),
        "9": (["D14", "C1901"], ("unknown", nr, ("D14",))),
        "10": (["D14", "C19"], ("unknown", nr, ("D14",))),
        "11": (["D14", "D15"], ("unknown", f"cause_not_established;{nr}", ("D14", "D15"))),
        "12": (["D14", "D16", "C1902"], ("not_device_caused", "no_device_problem_confirmed", ("D14",))),
        "13": (["D14", "D11", "C1901"], ("not_device_caused", "user", ("D11",))),
        "14": (["D1105", "D11"], ("device_caused", "end_of_life", ("D1105",))),
        "15": (["D21"], ("device_caused", "health_disparity", ("D21",))),
        "16": (["C1902"], ("unknown", "no_conclusion", ())),  # a finding alone is no conclusion
        # D13 falsified device: its own label, just below device_caused (DECISIONS D27)
        "17": (["D13"], ("falsified_device", "falsified_device", ("D13",))),
        "18": (["D13", "D01"], ("device_caused", "design", ("D01",))),
        "19": (["D13", "D12", "D11", "D15"], ("falsified_device", "falsified_device", ("D13",))),
        "20": (["D13", "D14", "C1902"], ("falsified_device", "falsified_device", ("D13",))),
    }
    code_of = {**hcid, **finding}
    asg = pd.DataFrame(
        [(i, code_of[c]) for i, (cs, _) in cases.items() for c in cs],
        columns=["INCIDENT_ID", "PATIENT_DEV_CD"],
    )
    out = fault.label_incidents(pd.Series(list(cases)), asg, codes, m)
    back = {v: k for k, v in hcid.items()}
    for r in out.itertuples():
        lab, reason, basis = cases[r.incident_id][1]
        assert (r.label, r.reason) == (lab, reason), r
        assert sorted(back[b] for b in r.basis) == sorted(basis), r


def test_transform_refuses_an_unmapped_conclusion_code(tmp_path):
    dest = edit_mapping(lambda rows: [r for r in rows if r["imdrf_code"] != "D01"])(tmp_path / "m.csv")
    with pytest.raises(fault.MappingError, match="without a device-fault mapping"):
        transform.build(
            FIX / "extract",
            FIX / "frink" / "product_codes.tsv",
            tmp_path / "out",
            RUN_ID,
            "2026-12-08T21:24:45Z",
            fault_mapping=dest,
        )


def test_mapping_rejects_unknown_label_duplicate_and_blank_reason(tmp_path):
    for fn, msg in (
        (flip("D01", "probably_device"), "unknown label"),
        (lambda rows: rows + [rows[0]], "mapped twice"),
        (
            lambda rows: [{**r, "reason": ""} if r["imdrf_code"] == "D02" else r for r in rows],
            "needs a reason",
        ),
        (
            lambda rows: [r for r in rows if not (r["imdrf_code"] == "D14" and not r["requires_finding"])],
            "needs an unconditional row",
        ),
        (
            lambda rows: [{**r, "requires_finding": "X1902"} if r["requires_finding"] else r for r in rows],
            "finding code",
        ),
        (lambda rows: rows + [r for r in rows if r["requires_finding"]], "mapped twice"),
    ):
        with pytest.raises(fault.MappingError, match=msg):
            fault.load_mapping(edit_mapping(fn)(tmp_path / "m.csv"))


def test_mapping_covers_every_conclusion_code_of_the_fixture_and_cites_imdrf():
    from sources.hc_incidents.checks import fault_sql

    m = fault_sql.read_mapping()
    assert len(m) == len({(r["imdrf_code"] or "id:" + r["hc_code_id"], r["requires_finding"]) for r in m})
    assert all(f"IMDRF {r['imdrf_code']} " in r["rationale"] for r in m if r["imdrf_code"])
    # every code still in NCIt cites its concept and the FDA definition (retired D1401/D1402 and the legacy
    # term without IMDRF code are not in NCIt)
    absent = {"D1401", "D1402", ""}
    assert all(
        re.fullmatch(r"C[0-9]+", r["nci_concept"]) and r["fda_definition"]
        for r in m
        if r["imdrf_code"] not in absent
    )
    assert [(r["requires_finding"], r["label"]) for r in m if r["imdrf_code"] == "D14"] == [
        ("", "unknown"),
        ("C1902", "not_device_caused"),
    ]
    assert {r["label"] for r in m} == set(fault.PRECEDENCE)
    assert [r["imdrf_code"] for r in m if r["label"] == "known_inherent_risk"] == ["D12"]
    assert [r["imdrf_code"] for r in m if r["label"] == "falsified_device"] == ["D13"]
    assert fault.PRECEDENCE[:2] == ("device_caused", "falsified_device")
    # D06 environment and D08 training: not_device_caused, as their NCIt definitions say
    assert {
        r["imdrf_code"]: (r["label"], r["nci_concept"]) for r in m if r["imdrf_code"] in ("D06", "D08")
    } == {
        "D06": ("not_device_caused", "C139473"),
        "D08": ("not_device_caused", "C91889"),
    }


def test_fault_sql_is_independent_of_the_pipeline():
    from sources.hc_incidents.checks import fault_sql

    src = Path(fault_sql.__file__).read_text()
    code = src.split('"""', 2)[2]
    assert "import fault" not in code and "transform" not in code and "extract import" not in code
    assert "pandas" not in code


def test_rawcounts_independent_of_pipeline(base):
    from sources.hc_incidents.checks import rawcounts

    rc_ = rawcounts.raw_counts(base / "raw" / "extract", base / "out" / "pref_code_links.csv")
    c = rc_["counts"]
    assert c["incident_device_pairs"] == 6 and c["trade_name_values"] == 6
    assert rc_["several_trade_names"] == {("102", "9001"): ["ACME INFUSION PUMP", "ACME INFUSION PUMP II"]}
    assert rc_["dates_dropped"] == {
        "INC_AWARE_DT_invalid": 1,
        "INCIDENT_DT_invalid": 1,
        "INCIDENT_DT_after_extract": 1,
    }
    assert rc_["latest_receipt_date"] == "2022-01-10"
    src = Path(rawcounts.__file__).read_text()
    assert "extract import" not in src and "transform" not in src.split('"""', 2)[2]


@pytest.mark.parametrize("kind", sorted(MUTATIONS))
def test_validator_fails_on_mutation(kind, base, tmp_path):
    kwargs, must = MUTATIONS[kind]
    rep = _validate(tmp_path, base, **kwargs)
    got = failures(rep)
    assert not rep.passed
    missing = [m for m in must if not any(m in g for g in got)]
    assert not missing, (missing, sorted(got))


# ---------------- independent raw reader ----------------
def test_rawread_agrees_with_pipeline_parser_including_two_replacements():
    raw = rawread.code_table(FIX / "extract")
    t = parse_code_table(read_all(FIX / "extract")["PATIENT_DEVICE_CODE_TABLE"])
    fin = resolve_retired(t)["final_all"]
    for r in t.itertuples():
        c = raw[r.id]
        assert c["retired"] == r.retired and c["imdrf"] == (r.imdrf if isinstance(r.imdrf, str) else None)
        assert c["final"] == (fin.get(r.id, ()) if r.retired else (r.id,))
    assert raw["23"]["replacements"] == ["21", "22"] and raw["23"]["final"] == ("21", "22")
    assert rawread.parse_code("X (Retired - use 1 and 2)")["replacements"] == ["1", "2"]
    assert rawread.parse_code("A04 - Material")["imdrf"] == "A04"
    assert rawread.iso_date("2019-02-30") is None and rawread.iso_date("2020-02-29") is not None


def test_rawread_rejects_unexpected_header(tmp_path):
    ex = tmp_path / "ex"
    shutil.copytree(FIX / "extract", ex)
    p = ex / "INCIDENT.dsv"
    p.write_text(
        p.read_text(encoding="utf-8-sig").replace('"RECEIPT_DT"', '"RECEIVED"'), encoding="utf-8-sig"
    )
    with pytest.raises(ValueError, match="unexpected header"):
        list(rawread.rows(ex, "INCIDENT"))


# ---------------- record trace ----------------
def _graph_store(out: Path) -> RdflibStore:
    return RdflibStore(sorted(out.glob("*.nt")))


def test_trace_passes_on_fixture_and_covers_every_node_kind(base):
    res = trace.run_trace(
        base / "raw" / "extract", _graph_store(base / "out"), dataset=str(HC.mint("dataset", RUN_ID))
    )
    assert res["ok"], res["examples"]
    assert res["sampled"] == 4 and res["dropped_values_checked"] >= 8
    g = res["composition"]["groups"]
    assert (
        g["multi_device"] == 2 and g["retired_code_two_replacements"] == 1 and g["invalid_date_dropped"] == 2
    )


def test_trace_fails_when_a_field_or_label_is_wrong(base, tmp_path):
    out = tmp_path / "out"
    shutil.copytree(base / "out", out)
    f = sorted(out.glob("*.nt"))[0]
    lines = f.read_text(encoding="utf-8").splitlines(keepends=True)
    lines = replace(_i("incident-device/103/9003"), _n("tradeName"), "CORO STENT", "CORO STENT X")(lines)
    lines = replace(_i("company/500"), "<http://www.w3.org/2000/01/rdf-schema#label>", "ACME", "ACMEE")(lines)
    f.write_text("".join(lines), encoding="utf-8")
    res = trace.run_trace(base / "raw" / "extract", _graph_store(out))
    assert not res["ok"]
    kinds = res["mismatch_kinds"]
    assert kinds.get("missing tradeName") and kinds.get("unexpected tradeName") and kinds.get("value label")


def test_transform_refuses_a_duplicated_incident_row(tmp_path):
    from common.rdfio import GuardError

    ex = tmp_path / "ex"
    shutil.copytree(FIX / "extract", ex)
    dup_incident_row(ex)
    with pytest.raises(GuardError, match="duplicate_label"):
        transform.build(
            ex, FIX / "frink" / "product_codes.tsv", tmp_path / "out", RUN_ID, "2026-12-08T21:24:45Z"
        )


def test_trace_sampler_is_seeded_stratified_and_meets_quotas():
    feats = {"stratum": {}, "group": {}, "incident_rows": {}}
    for k in range(2000):
        iid = str(1000 + k)
        feats["stratum"][iid] = (str(1998 + k % 29), ("DEATH", "INJURY", "(blank)", "UNASSIGNED")[k % 4])
    feats["group"]["multi_device"] = {str(1000 + k) for k in range(0, 2000, 7)}
    feats["group"]["retired_code_two_replacements"] = {"1003", "1500"}
    a = trace.sample(feats, 200, seed=1)
    assert a == trace.sample(feats, 200, seed=1) and a != trace.sample(feats, 200, seed=2)
    assert len(a) == 200 == len(set(a))
    comp = trace.composition(feats, a)
    assert comp["groups"]["multi_device"] >= 20 and comp["groups"]["retired_code_two_replacements"] == 2
    assert comp["strata_covered"] >= 100  # 116 strata exist; round-robin reaches most of them
    assert comp["before_2018"] and comp["from_2018"]


# ---------------- category_year recount ----------------
def test_recount_matches_fixture_table(base):
    res = recount.recount(
        base / "raw" / "extract", base / "out" / "pref_code_links.csv", base / "out" / "category_year.csv"
    )
    assert res["ok"], res
    assert res["codes"] == 2 and res["incident_code_pairs"] == 3 and res["csv_incidents_total"] == 3


@pytest.mark.parametrize(
    "fn,check",
    [
        (set_cell("FRN", 2021, "injuries", "0"), "counts_exact"),
        (set_cell("MAF", 2021, "incidents", "2"), "counts_exact"),
        (
            lambda rows: [r for r in rows if not (r["product_code"] == "FRN" and r["year"] == "2019")],
            "every_year_present_once_for_present_codes",
        ),
        (lambda rows: rows + [dict(rows[0], product_code="QKQ")], "codes_present_iff_linked_incidents"),
        (set_cell("MAF", 2022, "partial_year", "False"), "flags_match_rules"),
        (set_cell("MAF", 2021, "regime_break", "True"), "flags_match_rules"),
    ],
)
def test_recount_fails_on_broken_table(base, tmp_path, fn, check):
    out = tmp_path / "out"
    shutil.copytree(base / "out", out)
    edit_table(fn)(out / "category_year.csv")
    res = recount.recount(base / "raw" / "extract", out / "pref_code_links.csv", out / "category_year.csv")
    assert not res["ok"] and not res["checks"][check], res["checks"]


# ---------------- determinism ----------------
def test_transform_is_deterministic_across_processes_and_hash_seeds(tmp_path):
    res = determinism.check(FIX / "extract", FIX / "frink" / "product_codes.tsv", tmp_path)
    assert res["ok"], res["same"]
    assert res["a"]["nt"]["triples"] > 300


def test_determinism_check_detects_a_run_varying_value(tmp_path, monkeypatch):
    import random
    from decimal import Decimal

    a, b = tmp_path / "a", tmp_path / "b"
    args = (FIX / "extract", FIX / "frink" / "product_codes.tsv")
    transform.build(*args, a, determinism.RUN_ID, determinism.RETRIEVED)
    rng = random.Random()  # unseeded, like an accidental random tie-break

    monkeypatch.setattr(transform, "_dec", lambda x: Decimal(str(round(float(x) + rng.random() / 100, 3))))
    transform.build(*args, b, determinism.RUN_ID, determinism.RETRIEVED)
    res = determinism.compare(determinism.digests(a), determinism.digests(b))
    assert not res["ok"] and not res["same"]["nt"]


# ---------------- run-directory ordering ----------------
def test_latest_run_ignores_non_timestamp_folders(tmp_path):
    for d in (
        "runs/20261208T220405Z",
        "runs/20261208T222304Z",
        "runs/devtest",
        "out/20261208T220405Z",
        "out/devtest",
    ):
        (tmp_path / d).mkdir(parents=True)
    assert sorted(os.listdir(tmp_path / "runs"))[-1] == "devtest"  # the naive choice is wrong
    assert runs.latest_run_id(tmp_path) == "20261208T220405Z"  # newest run that has an output
    (tmp_path / "latest").symlink_to("runs/20261208T222304Z")
    assert runs.latest_run_id(tmp_path) == "20261208T222304Z"


# ---------------- update path ----------------
def _changed_extract(dest: Path) -> Path:
    shutil.copytree(FIX / "extract", dest)
    for name, row in (
        (
            "INCIDENT",
            '105|"Mandatory problem report"|"x"|"2022-02-01"|"Canada"|"Canada"|"INJURY"|"BLESSURE"|"2022-01-20"|10|""\n',
        ),
        (
            "INCIDENT_DEVICE",
            '105|9001|"ACME INFUSION PUMP"|"80FRN"|"2"|"GENERAL HOSPITAL"|"HOPITAL GENERALE"\n',
        ),
        ("INCIDENT_COMPANY", '105|500|"ACME MEDICAL INC."|"(MANUFACTURER)"|"(FABRICANT)"|"Yes"|"Oui"\n'),
    ):
        p = dest / f"{name}.dsv"
        text = p.read_text(encoding="utf-8-sig")
        p.write_text(text + ("" if text.endswith("\n") else "\n") + row, encoding="utf-8-sig")
    return dest


@pytest.mark.skipif(
    not (sys.platform.startswith("linux") and shutil.which("flock")),
    reason="run.sh needs GNU flock and mv -T",
)
def test_update_path_end_to_end_through_run_sh(tmp_path):
    tsv = (FIX / "frink" / "product_codes.tsv").read_bytes()
    cases = update_path.scenario(
        FIX / "extract", _changed_extract(tmp_path / "changed"), tsv, tmp_path / "work"
    )
    assert all(c["ok"] for c in cases), [c for c in cases if not c["ok"]]
    loads = cases[-1]["loads"]
    assert len(loads) == 2 and cases[0]["run_id"] in loads[0] and cases[3]["run_id"] in loads[1]


def test_fetch_update_decisions_against_local_upstream(tmp_path, monkeypatch):
    from sources.hc_incidents import fetch

    up = update_path.Upstream((FIX / "frink" / "product_codes.tsv").read_bytes())
    monkeypatch.setattr(fetch, "URL", up.url + "/extract.zip")
    monkeypatch.setattr(fetch, "FRINK_URL", up.url + "/frink")
    src = tmp_path / "hc"
    z1 = update_path.make_zip(FIX / "extract", tmp_path / "a.zip")
    z2 = update_path.make_zip(_changed_extract(tmp_path / "chg"), tmp_path / "b.zip")
    calls = iter(range(10))

    def run(mode):
        rid = f"20261208T00000{next(calls)}Z"
        argv = ["fetch", "--run-dir", str(src / "runs" / rid), "--mode", mode, "--source-dir", str(src)]
        monkeypatch.setattr(sys, "argv", argv)
        return fetch.main(), src / "raw" / rid

    def commit():
        os.replace(src / "cursor.pending.json", src / "cursor.json")

    try:
        up.publish(z1, '"v1"')
        rc, raw = run("full")
        assert rc == 0 and (raw / "fetch_info.json").exists()
        commit()
        assert run("update")[0] == 3 and not (src / "cursor.pending.json").exists()  # same headers
        up.publish(z1, '"v2"')
        assert run("update")[0] == 3 and not (src / "cursor.pending.json").exists()  # same bytes
        up.publish(z2, '"v3"')
        rc, raw = run("update")
        assert rc == 0 and (src / "cursor.pending.json").exists()
        assert json.loads((src / "cursor.pending.json").read_text())["etag"] == '"v3"'
    finally:
        up.close()


def test_device_fault_review_sheet_on_fixture(base, tmp_path):
    sys.path.insert(0, str(Path(__file__).parents[2] / "eval" / "review"))
    import hc_device_fault_sheet as sheet

    res = sheet.build(base / "raw" / "extract", base / "out", tmp_path)
    with open(tmp_path / "hc_device_fault.csv", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert res["items"] == len(rows) == 3  # 101, 102, 104 have conclusion codes; 103 has none
    assert list(rows[0]) == sheet.SHEET_COLS and {r["verdict"] for r in rows} == {""}
    r104 = next(r for r in rows if r["incident_id"] == "104")
    assert (
        r104["device_fault_label"] == "not_device_caused"
        and "D14 No Problem Detected" in r104["conclusion_codes"]
    )
    with open(tmp_path / "hc_device_fault_key.csv", encoding="utf-8", newline="") as fh:
        key = {r["item_id"]: r for r in csv.DictReader(fh)}
    assert key[r104["item_id"]]["labels_among_codes"] == "not_device_caused;unknown"
    # D14 + C1902 is a targeted stratum (D25), and the finding that decided it is shown to the reviewer
    assert key[r104["item_id"]]["stratum"] == "D14+C1902"
    assert r104["finding_codes"] == "C1902 Device Problem Excluded"
