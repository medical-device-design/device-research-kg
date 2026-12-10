"""Mutation tests for device_cyber/validate.py: build the tiny fixture graph once, then inject one defect
at a time into a copy of its N-Triples and require validate.py to FAIL with the named check.
A validator that passes everything would pass the contract test; these tests show each check bites."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fixture_raw import write_raw

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "sources" / "device_cyber"
NS = "https://bmedesign.org/device-cyber-kg/"
RUN = "20261208T000000Z"


def _env(raw: Path, expected: Path) -> dict:
    return {**os.environ, "PYTHONPATH": str(ROOT), "DC_OFFLINE_DIR": str(raw), "DC_OFFLINE": "1",
            "DC_QUERIES_EXPECTED": str(expected), "DC_REVIEW_FILE": str(raw / "none.csv"),
            "DC_SAMPLE_REVIEW_FILE": str(raw / "none.csv")}  # fmt: skip


def _run(script: str, src: Path, env: dict) -> subprocess.CompletedProcess:
    args = [sys.executable, str(SRC / script), "--run-dir", str(src / "runs" / RUN), "--mode", "full"]
    return subprocess.run(args, capture_output=True, text=True, env=env, cwd=ROOT)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    base = tmp_path_factory.mktemp("mut")
    raw = write_raw(base / "raw")
    expected = base / "expected.json"
    names = [p.stem for p in (SRC / "queries").glob("q*.rq")]
    expected.write_text(json.dumps({n: ({"endpoint_only": True} if n.startswith("q04") else {"min_rows": 0})
                                    for n in names}))  # fmt: skip
    env = _env(raw, expected)
    src = base / "device_cyber"
    for script in ("fetch.py", "eda/run_eda.py", "transform.py"):
        r = _run(script, src, env)
        assert r.returncode == 0, script + r.stdout + r.stderr
    return src, env


def _validate(built, tmp_path, mutate, csv_mutate=None) -> dict:
    src0, env = built
    src = tmp_path / "device_cyber"
    shutil.copytree(src0, src)
    (nt,) = sorted((src / "out" / RUN).glob("*.nt"))
    lines = nt.read_text().splitlines()
    new = mutate(list(lines))
    assert new != lines or csv_mutate, "mutation did not change the graph"
    nt.write_text("\n".join(new) + "\n")
    if csv_mutate:
        cy = src / "out" / RUN / "category_year.csv"
        old = cy.read_text()
        cy.write_text(csv_mutate(old))
        assert cy.read_text() != old, "mutation did not change category_year.csv"
    r = _run("validate.py", src, env)
    val = json.loads((src / "runs" / RUN / "validation.json").read_text())
    val["_exit"] = r.returncode
    return val


def _checks(val: dict) -> dict[str, dict]:
    return {c["name"]: c for step in val["steps"].values() for c in step["checks"]}


# --- mutation helpers -------------------------------------------------------------------------
def _p(local: str) -> str:
    return f"<{NS}ns/{local}>"


def subject_of(lines, pred, obj_frag) -> str:
    return next(ln.split(" ", 1)[0] for ln in lines if f" {_p(pred)} " in ln and obj_frag in ln)


def replace(lines, must_contain: list[str], old: str, new: str):
    for i, ln in enumerate(lines):
        if all(m in ln for m in must_contain) and old in ln:
            lines[i] = ln.replace(old, new, 1)
            return lines
    raise AssertionError(f"no line with {must_contain} / {old}")


def drop(lines, subject: str, pred: str):
    return [ln for ln in lines if not (ln.startswith(subject + " ") and f" {pred} " in ln)]


def pc_link(lines) -> str:
    return subject_of(lines, "linkType", '"product-productcode"')


TRACE_ADV = "record-level trace: every advisory field by field vs raw CSAF (independent reader)"
TRACE_NVD = "record-level trace: NVD and KEV fields of every CVE vs cached NVD JSON / KEV catalog"
MERGE = (
    "every product node reached from an affected product; none merges raw product names that differ in "
    "letters or digits ('+' = 'plus')"
)
CY = "category_year.csv = every row recomputed from the graph by SPARQL"
TRACE_CWE = "record-level trace: CWE parents vs MITRE XML (ChildOf, view 1000)"
SCORE = f"<{NS}id/score/icsma_24_001_01/cve_2024_0001/3_1/0>"
REM = f"<{NS}id/remediation/icsma_24_001_01/cve_2024_0002/0>"


def dup_advisory(lines):
    a = f"<{NS}id/advisory/ICSMA-24-001-01>"
    b = f"<{NS}id/advisory/ICSMA-24-001-01-copy>"
    return lines + [ln.replace(a, b, 1) for ln in lines if ln.startswith(a + " ")]


def drop_remediation(lines):
    r = f"<{NS}id/remediation/icsma_24_001_01/cve_2024_0001/1>"
    return [ln for ln in lines if r not in ln]


def cross_advisory_target(lines):
    other = f"<{NS}id/affected-product/icsma_25_010_01/csafpid_0001>"
    return [
        (
            ln.rsplit(" ", 2)[0] + f" {other} ."
            if ln.startswith(REM + " ") and f" {_p('appliesTo')} " in ln
            else ln
        )
        for ln in lines
    ]


def remove_provenance(lines):
    prod = subject_of(lines, "productName", '"Acme Infusion Pump 9000"')
    return [ln for ln in lines if not (ln.startswith(prod + " ") and "sourceDataset>" in ln)]


ROCHE_POC = f"<{NS}id/product/roche_diagnostics/point_of_care_handheld_medical_devices>"


def link_to_multi_device_product(lines):
    """Point one product-code link at a product node that stands for several devices (D26)."""
    link = pc_link(lines)
    return [ln.split(" ", 2)[0] + f" {_p('linkSubject')} {ROCHE_POC} ." if ln.startswith(link + " ")
            and f" {_p('linkSubject')} " in ln else ln for ln in lines]  # fmt: skip


def add_sameas(lines):
    vendor = subject_of(lines, "nameAsPublished", '"Acme Medical"')
    return lines + [f"{vendor} <http://www.w3.org/2002/07/owl#sameAs> <https://example.org/acme> ."]


# (id, mutation, [(check name, guard name or None)])
MUTATIONS = [
    ("malformed_cve_id", lambda L: replace(L, ["/cveId>"], '"CVE-2024-0001"', '"CVE-24-1"'),
     [("shacl", None), ("vulnerability IRI local name = identifier", None)]),
    ("malformed_cwe_id", lambda L: replace(L, ["/cweId>"], '"CWE-798"', '"CWE798"'),
     [("shacl", None), ("weakness IRI local name = identifier", None)]),
    ("cvss_score_above_10", lambda L: replace(L, [SCORE, "/baseScore>"], '"9.8"', '"11.2"'),
     [("shacl", None), ("CVSS base score agrees with its vector (v2.0, v3.x recomputed; v4.0 vector well-formed, score 0-10); cvssVersion = vector version", None)]),
    ("cvss_score_inconsistent_with_vector", lambda L: replace(L, [SCORE, "/baseScore>"], '"9.8"', '"7.5"'),
     [("CVSS base score agrees with its vector (v2.0, v3.x recomputed; v4.0 vector well-formed, score 0-10); cvssVersion = vector version", None),
      ("vulnerability maxCvssV3 / severity = max over its CVSS 3.x scores (none if it has none)", None)]),
    ("cvss_severity_label_wrong", lambda L: replace(L, [SCORE, "/baseSeverity>"], '"CRITICAL"', '"LOW"'),
     [("CVSS severity label = band of base score (v2.0 bands for v2)", None)]),
    ("remediation_without_target", lambda L: drop(L, REM, _p("appliesTo")), [("shacl", None)]),
    ("remediation_target_in_other_advisory", cross_advisory_target,
     [("guard queries (must all be 0)", "remediation_target_in_other_advisory")]),
    ("link_missing_method", lambda L: drop(L, pc_link(L), _p("method")), [("shacl", None)]),
    ("link_missing_confidence", lambda L: drop(L, pc_link(L), _p("matchScore")), [("shacl", None)]),
    ("link_missing_review_status", lambda L: drop(L, pc_link(L), _p("reviewStatus")), [("shacl", None)]),
    ("link_confidence_above_1", lambda L: replace(L, [pc_link(L), "/matchScore>"], '"0.9"', '"1.5"'),
     [("shacl", None)]),
    ("dangling_fda_product_code", lambda L: replace(L, ["/linkObject>"], "product-code/frn>", "product-code/zzz>"),
     [("linked product codes exist in FRINK product-code snapshot", None)]),
    ("missing_provenance", remove_provenance, [("shacl", None)]),
    ("email_in_literal", lambda L: replace(L, ["/details>"], '"', '"Write to psirt@acme-medical.example. '),
     [("guard queries (must all be 0)", "email_literals")]),
    ("owl_sameas", add_sameas, [("guard queries (must all be 0)", "sameas_used")]),
    ("duplicate_advisory_iri", dup_advisory,
     [("advisory identifiers unique across nodes", None), ("advisory IRI local name = identifier", None)]),
    # defects that keep the graph well-formed and the counts equal: only the record-level trace sees them
    ("product_version_changed", lambda L: replace(L, ["/versionSpec>"], '"<=2.1"', '"<=3.1"'),
     [(TRACE_ADV, None)]),
    ("revision_date_changed", lambda L: replace(L, ["/revisionDate>"], '"2024-03-01"', '"2024-03-02"'),
     [(TRACE_ADV, None)]),
    ("remediation_moved_to_other_product",
     lambda L: replace(L, [REM, "/appliesTo>"], "csafpid_0002>", "csafpid_0001>"), [(TRACE_ADV, None)]),
    ("remediation_text_changed", lambda L: replace(L, ["/details>"], "Update to version 2.2.", "Update to version 2.3."),
     [(TRACE_ADV, None)]),
    ("known_affected_dropped",
     lambda L: [ln for ln in L if not (" <" + NS + "ns/affects> " in ln and "CVE-2024-0002>" in ln.split(" ")[0])],
     [(TRACE_ADV, None)]),
    ("nvd_last_modified_changed", lambda L: replace(L, ["/nvdLastModified>"], '"2024-02-01T10:00:00Z"',
                                                    '"2024-02-02T10:00:00Z"'), [(TRACE_NVD, None)]),
    ("cwe_parent_link_dropped",
     lambda L: [ln for ln in L if not (ln.startswith(f"<{NS}id/weakness/CWE-798> ") and "core#broader>" in ln)],
     [(TRACE_CWE, None)]),
    # audit follow-ups (independent audit of build 20261209T004108Z)
    ("two_products_merged", lambda L: [ln.replace("/acme_gateway>", "/acme_infusion_pump_9000>")
                                       if "/ofProduct> " in ln else ln for ln in L],
     [(MERGE, None), (TRACE_ADV, None)]),
    ("nvd_category_cwe_dropped",
     lambda L: [ln for ln in L if not ("/nvdWeakness> " in ln and "/CWE-255>" in ln)], [(TRACE_NVD, None)]),
    ("kev_flag_flipped", lambda L: replace(L, ["/knownExploited>"], '"true"', '"false"'), [(TRACE_NVD, None)]),
    ("product_node_not_reached", lambda L: [ln for ln in L if not ("/ofProduct> " in ln and "/acme_gateway>" in ln)],
     [(MERGE, None)]),
    ("fda_link_on_multi_device_product", link_to_multi_device_product,
     [("guard queries (must all be 0)", "fda_link_on_multi_device_product")]),
    ("cpe_strings_all_dropped", lambda L: [ln for ln in L if "/criteria> " not in ln],
     [("CPE 2.3 match strings", None)]),
    ("dropped_remediation", drop_remediation,
     [("raw vs SPARQL: advisories, CVEs, remediations, products, scores, CWEs, KEV, NVD", None)]),
]  # fmt: skip


def test_baseline_fixture_passes(built, tmp_path):
    val = _validate(built, tmp_path, lambda L: L + [L[0]])  # duplicate triple = same graph
    assert val["passed"] is True and val["_exit"] == 0, json.dumps(
        {n: c for n, c in _checks(val).items() if c["status"] == "fail"}, indent=1
    )[:3000]


@pytest.mark.parametrize("name,mutate,expect", MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_validator_rejects(built, tmp_path, name, mutate, expect):
    val = _validate(built, tmp_path, mutate)
    assert val["passed"] is False and val["_exit"] != 0, name
    checks = _checks(val)
    for check, guard in expect:
        assert check in checks, f"{name}: no check named {check!r}"
        c = checks[check]
        assert c["status"] == "fail", f"{name}: {check!r} did not fail: {json.dumps(c)[:800]}"
        if guard:
            assert c["results"][guard] > 0, f"{name}: guard {guard} = {c['results'][guard]}"


def test_at_least_ten_defect_kinds():
    assert len(MUTATIONS) >= 10 and len({m[0] for m in MUTATIONS}) == len(MUTATIONS)
    assert all(re.fullmatch(r"[a-z0-9_]+", m[0]) for m in MUTATIONS)


def test_category_year_cell_changed_fails(built, tmp_path):
    """The hub table is recomputed from the graph: one changed cell fails the build."""

    def bump(text: str) -> str:
        head, *rows = text.splitlines()
        cols = head.split(",")
        i = next(n for n, r in enumerate(rows) if r.split(",")[cols.index("cves")] != "0")
        f = rows[i].split(",")
        f[cols.index("cves")] = str(int(f[cols.index("cves")]) + 1)
        rows[i] = ",".join(f)
        return "\n".join([head, *rows]) + "\n"

    val = _validate(built, tmp_path, lambda L: L, csv_mutate=bump)
    assert val["passed"] is False and val["_exit"] != 0
    assert _checks(val)[CY]["status"] == "fail", json.dumps(_checks(val)[CY])[:800]


def test_retired_cwe_category_stays_in_graph(built):
    """Regression (audit finding 4): NVD's retired CWE categories are <Grouping> in CWE 5.0 and were dropped
    from nvdWeakness on 34 CVEs. The fixture's CVE-2024-0001 names CWE-255 (a Grouping) via a second source."""
    src, _ = built
    text = "".join(p.read_text() for p in (src / "out" / RUN).glob("*.nt"))
    w = f"<{NS}id/weakness/CWE-255>"
    assert f"<{NS}id/vulnerability/CVE-2024-0001> {_p('nvdWeakness')} {w} ." in text
    assert f'{w} {_p("cweKind")} "Category" .' in text
    assert f"{w} <http://www.w3.org/2000/01/rdf-schema#label>" in text


def test_no_duplicate_ntriples_lines(built):
    """Audit finding 8: one CWE named by two NVD sources wrote the same triple twice."""
    src, _ = built
    lines = [ln for p in (src / "out" / RUN).glob("*.nt") for ln in p.read_text().splitlines() if ln]
    assert len(lines) == len(set(lines))
