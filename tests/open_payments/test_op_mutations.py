"""Mutation tests: validate.py must FAIL on every kind of defect injected into a good fixture build.

One fixture world is built (fetch + transform) and validated once (must pass). Each mutation then gets
its own copy of the source tree, one defect is injected into the built output, and validate.py is run
on the copy. A mutation is "killed" only if validate exits non-zero, validation.json says passed=false,
AND every check named in its expectation failed (``guard:<name>`` = that guard query returned > 0).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from op_fixtures import (
    FAKE_LAST,
    FAKE_PI_NPI,
    ROOT,
    SRC,
    STUDY_INITIAL_REDACTED,
    STUDY_REDACTED,
    STUDY_WITH_PI,
    build_world,
)

from common.validate import jena_tool

pytestmark = pytest.mark.skipif(
    jena_tool("tdb2.tdbloader") is None, reason="needs Jena (JENA_HOME) for validate.py's temp TDB2"
)

ID = "https://bmedesign.org/open-payments-kg/id/"
NS = "https://bmedesign.org/open-payments-kg/ns/"
XSD = "http://www.w3.org/2001/XMLSchema#"
RUN_ID = "20261208T000000Z"


# ----------------------------------------------------------------- line editors (N-Triples text)
Edit = Callable[[Path], None]


def _subj(line: str, subject: str) -> bool:
    return line.startswith(f"<{ID}{subject}>")


def _pred(line: str, pred: str) -> bool:
    return f"/{pred}> " in line or f"#{pred}> " in line


def edit_nt(out: Path, fn: Callable[[list[str]], list[str]]) -> None:
    for f in sorted(out.glob("*.nt")):
        lines = f.read_text(encoding="utf-8").splitlines(keepends=True)
        new = fn(lines)
        if new != lines:
            f.write_text("".join(new), encoding="utf-8")


def sub(subject: str | None, pred: str | None, old: str, new: str) -> Edit:
    def run(out: Path) -> None:
        hit = []

        def fn(lines):
            res = []
            for ln in lines:
                if (
                    (subject is None or _subj(ln, subject))
                    and (pred is None or _pred(ln, pred))
                    and old in ln
                ):
                    hit.append(ln)
                    ln = ln.replace(old, new)
                res.append(ln)
            return res

        edit_nt(out, fn)
        assert hit, f"mutation found nothing to change: {subject} {pred} {old}"

    return run


def drop(subject: str, pred: str | None = None, obj: str | None = None) -> Edit:
    def run(out: Path) -> None:
        hit = []

        def fn(lines):
            keep = []
            for ln in lines:
                if _subj(ln, subject) and (pred is None or _pred(ln, pred)) and (obj is None or obj in ln):
                    hit.append(ln)
                    continue
                keep.append(ln)
            return keep

        edit_nt(out, fn)
        assert hit, f"mutation found nothing to drop: {subject} {pred} {obj}"

    return run


def add(*triples: str) -> Edit:
    def run(out: Path) -> None:
        f = sorted(out.glob("payments-*.nt"))[0]
        with open(f, "a", encoding="utf-8") as fh:
            for t in triples:
                fh.write(t + "\n")

    return run


def rename_subject(old: str, new: str) -> Edit:
    """Every triple of <old> (and every reference to it) now uses <new>."""
    return sub(None, None, f"<{ID}{old}>", f"<{ID}{new}>")


def copy_subject(old: str, new: str) -> Edit:
    def run(out: Path) -> None:
        hit = []

        def fn(lines):
            extra = [ln.replace(f"<{ID}{old}>", f"<{ID}{new}>", 1) for ln in lines if _subj(ln, old)]
            hit.extend(extra)
            return lines + extra

        edit_nt(out, fn)
        assert hit, f"mutation found nothing to copy: {old}"

    return run


def repoint_study(payment: str, like: str) -> Edit:
    """<payment> now points at the (salted, name-keyed) study node of payment <like> (D28 merge)."""

    def run(out: Path) -> None:
        target = None
        for f in sorted(out.glob("*.nt")):
            for ln in f.read_text(encoding="utf-8").splitlines():
                if _subj(ln, f"payment/{like}") and _pred(ln, "forStudy"):
                    target = ln.split()[2]
        assert target and "/study/name/" in target, "fixture: no name-keyed study to merge into"
        hit = []

        def fn(lines):
            res = []
            for ln in lines:
                if _subj(ln, f"payment/{payment}") and _pred(ln, "forStudy"):
                    hit.append(ln)
                    ln = " ".join([*ln.split()[:2], target, "."]) + "\n"
                res.append(ln)
            return res

        edit_nt(out, fn)
        assert hit, f"mutation found no forStudy of payment/{payment}"

    return run


def chain(*edits: Edit) -> Edit:
    def run(out: Path) -> None:
        for e in edits:
            e(out)

    return run


def sub_csv_field(col: str) -> Edit:
    """Add 1 to one numeric column of the first non-zero category_year.csv row."""

    def run(out: Path) -> None:
        import csv as _csv

        f = out / "category_year.csv"
        rows = list(_csv.DictReader(open(f, encoding="utf-8")))
        r = next(r for r in rows if int(r["payments"]) > 0)
        r[col] = str(int(r[col]) + 1)
        with open(f, "w", encoding="utf-8", newline="") as fh:
            w = _csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)

    return run


def drop_csv_line(n: int) -> Edit:
    def run(out: Path) -> None:
        f = out / "category_year.csv"
        lines = f.read_text(encoding="utf-8").splitlines(keepends=True)
        f.write_text("".join(lines[:n] + lines[n + 1 :]), encoding="utf-8")

    return run


def drop_link_with_code(code: str) -> Edit:
    """Remove every triple of the ProductCodeLink node(s) carrying this product code."""

    def run(out: Path) -> None:
        subs = {
            ln.split(" ", 1)[0]
            for f in out.glob("*.nt")
            for ln in f.read_text(encoding="utf-8").splitlines()
            if f'/productCode> "{code}"' in ln
        }
        assert subs, code
        edit_nt(out, lambda lines: [ln for ln in lines if ln.split(" ", 1)[0] not in subs])

    return run


def raw_csv_sub(old: str, new: str) -> Edit:
    """Edit the RAW CSV of the run (validation re-reads raw files independently of the transform)."""

    def run(out: Path) -> None:
        raw = out.parents[1] / "raw" / out.name
        hit = False
        for f in raw.glob("*RSRCH*.csv"):
            t = f.read_text(encoding="utf-8")
            if old in t:
                f.write_text(t.replace(old, new), encoding="utf-8")
                hit = True
        assert hit, old

    return run


def break_syntax(out: Path) -> None:
    f = sorted(out.glob("entities-*.nt"))[0]
    lines = f.read_text(encoding="utf-8").splitlines(keepends=True)
    lines[3] = lines[3].rstrip().rstrip(".").rstrip() + "\n"  # a triple without its final " ."
    f.write_text("".join(lines), encoding="utf-8")


P1, P2, P4, P101, P102 = (
    f"payment/{r}" for r in ("1000000001", "1000000002", "1000000004", "1000000101", "1000000102")
)
DEC = f"^^<{XSD}decimal>"
MDKG = "https://bmedesign.org/medical-device-kg/id/"

# name -> (edit, checks that must FAIL)
MUTATIONS: dict[str, tuple[Edit, list[str]]] = {
    "wrong_amount": (
        sub(P1, "amountUSD", f'"1500"{DEC}', f'"1500.01"{DEC}'),
        # q01: its expected PY2023 total is computed from this run's raw CSVs, not a fixed number
        ["independent raw recount", "record-level trace", "q01_payments_by_year"],
    ),
    "broken_di_check_digit": (
        sub(None, "normalizedDI", '"00643169845749"', '"00643169845748"'),
        ["GTIN-14 check digit", "guard:udi_identifier_not_its_di", "record-level trace"],
    ),
    "dangling_udi_identifier": (
        add(
            f"<{ID}device-mention/1000000101/2> <{NS}udiIdentifier> <{MDKG}udi-identifier/gs1/00859019006417> .",
            f"<{ID}product/di/00859019006417> <{NS}udiIdentifier> <{MDKG}udi-identifier/gs1/00859019006417> .",
        ),
        ["UDI links exist on FRINK"],
    ),
    "missing_provenance": (
        drop(P1, "retrievedAt"),
        ["guard:records_missing_provenance", "SHACL"],
    ),
    "npi_literal": (
        sub("device-mention/1000000101/1", "productName", '"Scanner Q"', f'"{FAKE_PI_NPI}"'),
        ["whole-graph personal-data scan", "record-level trace"],
    ),
    "email_literal": (
        sub("device-mention/1000000101/1", "productName", '"Scanner Q"', '"pi.contact@example.org"'),
        ["guard:email_literals", "record-level trace"],
    ),
    "two_rows_one_payment_iri": (
        rename_subject(P2, P1),
        ["independent raw recount", "guard:payment_multi_valued", "record-level trace"],
    ),
    "duplicate_payment_same_record_id": (
        copy_subject(P102, "payment/1000000999"),
        ["guard:payments_sharing_record_id", "independent raw recount"],
    ),
    "wrong_program_year": (
        sub(P1, "programYear", '"2023"', '"2024"'),
        ["independent raw recount", "record-level trace"],
    ),
    "orphan_mention": (
        drop(P2, "mentionsDevice", f"<{ID}device-mention/1000000002/2>"),
        ["guard:mention_without_payment", "independent raw recount", "record-level trace"],
    ),
    "float_instead_of_decimal": (
        sub(P1, "amountUSD", f'"1500"{DEC}', f'"1500.0"^^<{XSD}double>'),
        ["guard:float_literals", "record-level trace"],
    ),
    "owl_sameAs": (
        add(f"<{ID}product/di/00643169845749> <http://www.w3.org/2002/07/owl#sameAs> <{MDKG}udi/dev-1> ."),
        ["guard:owl_sameas_used"],
    ),
    "quarantined_pdi_used_as_identifier": (
        add(f'<{ID}device-mention/1000000002/2> <{NS}normalizedDI> "802527000000" .'),
        ["guard:quarantined_pdi_linked", "quarantined PDIs only kept verbatim", "record-level trace"],
    ),
    "wrong_product_code_on_link": (
        chain(
            sub(None, "productCode", '"DXY"', '"DXZ"'),
            sub(None, "linkObject", "/product-code/dxy>", "/product-code/dxz>"),
        ),
        ["every ProductCodeLink re-derived from FRINK", "category_year.csv == SPARQL on every row"],
    ),
    "personal_predicate": (
        add(f'<{ID}{P1}> <{NS}principalInvestigator> "Zzfakelastname" .'),
        ["vocabulary declared", "guard:personal_data_predicates"],
    ),
    "broken_ntriples_syntax": (break_syntax, ["riot --validate", "bulk load into a temporary TDB2"]),
    "category_year_row_missing": (drop_csv_line(1), ["category_year.csv: every linked code x program year"]),
    "pdi_status_flipped": (
        sub("device-mention/1000000101/1", "pdiStatus", '"non_gs1"', '"invalid"'),
        ["every mention's PDI status", "record-level trace"],
    ),
    "payment_deleted": (
        chain(drop(P102), drop("device-mention/1000000102/1")),
        ["independent raw recount", "record-level trace"],
    ),
    "second_label": (
        add(f'<{ID}manufacturer/100000000001> <http://www.w3.org/2000/01/rdf-schema#label> "ACME again" .'),
        ["guard:multiple_labels"],
    ),
    "dangling_manufacturer": (
        sub(P1, "paidBy", "manufacturer/100000000001>", "manufacturer/999>"),
        ["guard:dangling_internal_objects", "guard:payment_without_manufacturer", "record-level trace"],
    ),
    "device_name_changed": (
        sub("device-mention/1000000001/1", "productName", '"Pacer X"', '"Pacer Y"'),
        ["record-level trace"],
    ),
    "teaching_hospital_link_lost": (drop(P1, "teachingHospital"), ["record-level trace"]),
    "mention_count_wrong": (
        sub(P2, "deviceMentionCount", '"2"', '"3"'),
        ["guard:mention_slot_or_count_mismatch", "record-level trace"],
    ),
    "udi_identifier_without_di": (
        drop("device-mention/1000000001/1", "normalizedDI"),
        ["guard:udi_identifier_without_di", "record-level trace"],
    ),
    "link_code_disagrees_with_link_object": (
        sub(None, "productCode", '"LWP"', '"LWQ"'),
        ["guard:product_code_link_code_mismatch", "every ProductCodeLink re-derived from FRINK"],
    ),
    "code_link_from_product_without_udi": (
        drop("product/di/00643169845749", "udiIdentifier"),
        ["guard:product_code_link_from_non_di_product"],
    ),
    "placeholder_product_label": (
        sub("product/di/00643169845749", "label", '"Pacer X"', '"CLINICAL TRIAL PRODUCT"'),
        ["guard:placeholder_named_product"],
    ),
    "product_link_dropped": (
        drop("device-mention/1000000001/1", "ofProduct"),
        ["every mention's PDI status, multi-device payments, product-less mentions", "record-level trace"],
    ),
    "multi_device_count_wrong": (
        sub(P2, "deviceMentionCount", '"2"', '"1"'),
        [
            "every mention's PDI status, multi-device payments, product-less mentions",
            "guard:mention_slot_or_count_mismatch",
            "record-level trace",
        ],
    ),
    # --- independent-audit follow-ups (D24, all hospital ids, every GUDID device record, raw-type policy)
    "pi_name_left_in_study_name": (
        sub(None, "studyName", f'"{STUDY_REDACTED}"', f'"{STUDY_WITH_PI}"'),
        [
            "whole-graph personal-data scan",
            "no study / product / mention text names its own payment's recipient or PIs",
            "record-level trace",
        ],
    ),
    "pi_title_initial_left_in_study_name": (  # 'Dr. <initial>. <Last>' (second independent check)
        sub(None, "studyName", f'"{STUDY_INITIAL_REDACTED}"', f'"Registry (Dr. Z. {FAKE_LAST}), [PI] site"'),
        ["no study / product / mention text names its own payment's recipient or PIs", "record-level trace"],
    ),
    "pi_surname_left_in_study_name": (  # D24 conservative default: an own surname must read '[PI]'
        sub(
            None,
            "studyName",
            f'"{STUDY_INITIAL_REDACTED}"',
            f'"Registry ([investigator]), {FAKE_LAST.upper()} site"',
        ),
        ["no study name keeps a surname of its own payment's recipient or PIs", "record-level trace"],
    ),
    "redacted_study_name_has_unredacted_twin": (  # third check: '[PI]' text + the same text with the surname
        add(
            f'<{ID}study/name/zztwin> <{NS}studyName> "Registry ([investigator]), {FAKE_LAST.upper()} site" .'
        ),
        ["no study name with '[PI]' / '[investigator]' has a twin that shows the redacted surname"],
    ),
    "listed_surname_of_another_row_in_study_name": (  # third re-check: 6 surnames in other rows' studies
        add(f'<{ID}study/name/zzother> <{NS}studyName> "Pump registry {FAKE_LAST.title()} site" .'),
        ["no study name keeps a word that is any listed recipient / PI surname written like a name"],
    ),
    "one_word_study_name_is_own_surname": (  # fourth check: the one-word rule keeps only others' surnames
        sub(None, "studyName", f'"{STUDY_INITIAL_REDACTED}"', f'"{FAKE_LAST.title()}001"'),
        ["no study name keeps a surname of its own payment's recipient or PIs", "record-level trace"],
    ),
    "own_surname_glued_in_capitals": (  # fifth check: a substring the \\w-bounded checks did not see
        sub(None, "studyName", f'"{STUDY_INITIAL_REDACTED}"', f'"UMMC{FAKE_LAST.upper()}DECLINICALCT"'),
        ["no study name keeps a surname of its own payment's recipient or PIs", "record-level trace"],
    ),
    "own_surname_one_letter_off": (  # sixth check: a misspelt own surname (a misspelt surname before '/Performance ...')
        sub(
            None, "studyName", f'"{STUDY_INITIAL_REDACTED}"', f'"{FAKE_LAST[:4]}x{FAKE_LAST[5:]}/Performance"'
        ),
        ["no study name keeps a surname of its own payment's recipient or PIs", "record-level trace"],
    ),
    "unlisted_full_name_before_degree": (  # sixth check: '... MD and <first> <middle> <last> MD'
        sub(None, "studyName", f'"{STUDY_INITIAL_REDACTED}"', '"Study by Zzqmatt Zzqpaul Zzqfeld MD"'),
        ["no study name keeps a word that is any listed recipient / PI surname"],
    ),
    "study_node_merges_two_original_names": (  # third re-check: the IRI came from the redacted name
        repoint_study("1000000102", like="1000000101"),
        ["no name-keyed study node combines payments whose original study names differ"],
    ),
    "pi_name_in_product_name": (
        sub("device-mention/1000000101/1", "productName", '"Scanner Q"', '"Scanner Q (Dr. Zzfakelastname)"'),
        ["no study / product / mention text names its own payment's recipient or PIs", "record-level trace"],
    ),
    "hospital_id_of_one_year_dropped": (
        drop("teaching-hospital/330101", "cmsTeachingHospitalId", '"98"'),
        ["entities recounted from the raw CSVs", "record-level trace"],
    ),
    "shared_di_second_device_code_lost": (
        drop_link_with_code("MQB"),
        ["every ProductCodeLink re-derived from FRINK", "category_year.csv == SPARQL on every row"],
    ),
    "unknown_device_type_value_upstream": (
        raw_csv_sub(",Drug,", ",Drugs,"),
        ["device-type column values are all known"],
    ),
    "category_year_wrong_study_count": (
        sub_csv_field("studies"),
        ["category_year.csv == SPARQL on every row"],
    ),
    "dollars_split_onto_mention": (
        add(f'<{ID}device-mention/1000000002/1> <{NS}amountUSD> "125.25"{DEC} .'),
        ["guard:amount_on_device_mention"],
    ),
}


# ----------------------------------------------------------------- harness
def _run(script: str, run_dir: Path, env: dict, mode: str = "full") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SRC / script), "--run-dir", str(run_dir), "--mode", mode],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
    )


def failing(val: dict) -> tuple[set[str], set[str]]:
    """(names of failed required checks, guard names that returned > 0)."""
    names, guards = set(), set()
    for step in val["steps"].values():
        for c in step["checks"]:
            if c["status"] == "fail":
                names.add(c["name"])
            if c["name"].startswith("guard queries"):
                guards |= {g for g, n in c.get("results", {}).items() if n}
    return names, guards


def killed_by(val: dict, expected: list[str]) -> list[str]:
    """Expected checks that did NOT fail (empty list = mutation killed as specified)."""
    names, guards = failing(val)
    missing = []
    for e in expected:
        if e.startswith("guard:"):
            if e[6:] not in guards:
                missing.append(e)
        elif not any(e in n for n in names):
            missing.append(e)
    return missing


@pytest.fixture(scope="module")
def mutated(tmp_path_factory):
    world = tmp_path_factory.mktemp("op_world")
    env = {**os.environ, **build_world(world), "PYTHONPATH": str(ROOT)}
    src = world / "open_payments"
    run_dir = src / "runs" / RUN_ID
    for script in ("fetch.py", "transform.py"):
        r = _run(script, run_dir, env)
        assert r.returncode == 0, r.stdout + r.stderr
    base = world / "baseline" / "open_payments"
    shutil.copytree(src, base)
    r = _run("validate.py", base / "runs" / RUN_ID, env)
    val = json.loads((base / "runs" / RUN_ID / "validation.json").read_text())
    assert r.returncode == 0 and val["passed"], json.dumps(failing(val), default=sorted)

    def one(name: str):
        root = world / "mut" / name / "open_payments"
        shutil.copytree(src, root)
        MUTATIONS[name][0](root / "out" / RUN_ID)
        rr = _run("validate.py", root / "runs" / RUN_ID, env)
        vf = root / "runs" / RUN_ID / "validation.json"
        return name, rr, (json.loads(vf.read_text()) if vf.exists() else None)

    with ThreadPoolExecutor(max_workers=int(os.environ.get("OP_MUTATION_WORKERS", "4"))) as ex:
        res = {n: (rr, v) for n, rr, v in ex.map(one, sorted(MUTATIONS))}
    if os.environ.get("OP_MUTATION_REPORT"):  # summary for eval/reports/open_payments_hardening.md
        summary = {}
        for n, (rr, v) in res.items():
            names, guards = failing(v) if v else (set(), set())
            summary[n] = {
                "exit": rr.returncode,
                "expected": MUTATIONS[n][1],
                "failed_checks": sorted(names),
                "nonzero_guards": sorted(guards),
            }
        Path(os.environ["OP_MUTATION_REPORT"]).write_text(json.dumps(summary, indent=1))
    return res


def test_at_least_ten_kinds_of_defect():
    assert len(MUTATIONS) >= 10


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_validator_kills_mutation(mutated, name):
    r, val = mutated[name]
    assert val is not None, f"no validation.json: {r.stderr[-3000:]}"
    assert r.returncode != 0, f"validate.py exited 0 on mutation {name}"
    assert val["passed"] is False
    missing = killed_by(val, MUTATIONS[name][1])
    names, guards = failing(val)
    assert not missing, (
        f"{name}: expected failures not seen {missing}; failed checks={sorted(names)}, guards={sorted(guards)}"
    )
