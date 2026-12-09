"""Fixes from the independent audit (PR #17): D24 name redaction, every CMS hospital id, every GUDID
device record of a DI, competency expectations from the raw CSVs, and the stricter validation gate.
Each fix is also shown to be caught when broken (test_op_mutations.py: pi_name_*, hospital_id_*,
shared_di_*, unknown_device_type_*, category_year_wrong_study_count)."""

from __future__ import annotations

import json
import sys

import pytest
from op_fixtures import (
    FAKE_LAST,
    FAKE_PI_FIRST,
    SRC,
    STUDY_INITIAL,
    STUDY_INITIAL_REDACTED,
    STUDY_REDACTED,
    STUDY_WITH_PI,
    load_module,
    row,
    rows_2023,
    rows_2024,
    write_csv,
)
from rdflib import Graph, Literal, Namespace, URIRef

R = load_module("records")
T = load_module("record_trace")
RES = load_module("resolve")

EX = Namespace("https://bmedesign.org/medical-device-kg/ns/")
MD = "https://bmedesign.org/medical-device-kg/id/"


# ----------------------------------------------------------------- D24 redaction (records.py)
def _with_people(**kw) -> dict:
    r = row("1", 2024, "1.00", [("Device", kw.pop("product", "Scanner"), "")], study=kw.pop("study"))
    r.update(kw)
    return r


@pytest.mark.parametrize(
    "study,expected",
    [
        (STUDY_WITH_PI, STUDY_REDACTED),  # 'Last, First'
        (f"Feasibility - Dr. {FAKE_PI_FIRST} {FAKE_LAST}", "Feasibility - [investigator]"),
        (f"Feasibility - Dr {FAKE_LAST}", "Feasibility - [investigator]"),
        (f"{FAKE_PI_FIRST.upper()} Q. {FAKE_LAST.upper()} registry", "[investigator] registry"),
        (f"{FAKE_PI_FIRST}  {FAKE_LAST} and Zzfakefirst {FAKE_LAST}", "[investigator] and [investigator]"),
        (
            "Study of the Zzfakelastnameology valve",
            "Study of the Zzfakelastnameology valve",
        ),  # whole words only
        # second independent check: title + initial(s) or other given names
        (STUDY_INITIAL, STUDY_INITIAL_REDACTED),
        (f"Feasibility - Dr. Z. {FAKE_LAST}", "Feasibility - [investigator]"),
        (f"Dr {FAKE_PI_FIRST[0]}. Q. {FAKE_LAST} study", "[investigator] study"),
        (f"Feasibility - Prof. Zzother Zzname {FAKE_LAST}", "Feasibility - [investigator]"),
        # D24 conservative default: an own surname on its own -> '[PI]' (whole words only)
        (f"{FAKE_LAST} pump study", "[PI] pump study"),
        (f"{FAKE_LAST.upper()}/Zzcity Hospital/Registry", "[PI]/Zzcity Hospital/Registry"),
        # forms found by the full-scale validation of the first rebuild (6 rows left after the own pass)
        (f"{FAKE_LAST},{FAKE_PI_FIRST} registry", "[investigator] registry"),  # no space after comma
        (f"Dr.{FAKE_LAST} trial", "[investigator] trial"),  # no space after the title
        (f"{FAKE_PI_FIRST} Quincy {FAKE_LAST} study", "[investigator] study"),  # unlisted middle word
        (f"{FAKE_PI_FIRST}-{FAKE_LAST} study", "[investigator] study"),  # any non-word separator
    ],
)
def test_own_people_are_redacted_from_study_names(study, expected):
    p = R.parse_payment(_with_people(study=study))
    assert p.study_name == expected
    assert (p.names_redacted + p.surnames_redacted > 0) == (study != expected)


def test_surname_rule_bounds():
    """Surname words under 3 letters and name particles are not redacted on their own; a multi-word
    surname is replaced whole; product names keep surnames (the rule is for study names)."""
    assert R.surname_pattern([("Ann", "", "Li")]) is None
    pat = R.surname_pattern([("Ann", "", "Van Der Zzberg")])
    assert R.redact_surnames("Van Der Zzberg registry", pat) == ("[PI] registry", 1)
    assert R.redact_surnames("Van Gogh registry; Zzberg site", pat) == ("Van Gogh registry; [PI] site", 1)
    assert R.redact_surnames("Zzbergen trial", pat) == ("Zzbergen trial", 0)
    p = R.parse_payment(_with_people(study="S", product=f"{FAKE_LAST} nail"))
    assert p.mentions[0].name == f"{FAKE_LAST} nail"
    t = T.surname_regex([("Ann", "", "Van Der Zzberg")])
    assert T.names_surname("Zzberg site", t) and not T.names_surname("Van Gogh", t)
    assert T.surname_regex([("Ann", "", "Li")]) is None


def test_product_names_are_redacted_and_names_never_stored():
    p = R.parse_payment(_with_people(study="S", product=f"Pump (Dr. {FAKE_LAST})"))
    assert p.mentions[0].name == "Pump ([investigator])" and p.mentions[0].names_redacted == 1
    stored = json.dumps(
        {k: str(v) for k, v in vars(p).items()} | {"m": [str(vars(m)) for m in p.mentions]}, default=str
    )
    assert FAKE_PI_FIRST not in stored and "Zzfakefirst" not in stored


def test_name_parts_match_across_punctuation():
    """A hyphenated name in the CMS column matches the spaced form in free text and vice versa, as in
    the validator's word-level comparison (record_trace.person_regex)."""
    for stored, written in [("Zzann-Lee", "Zzann Lee"), ("Zzann Lee", "Zzann-Lee")]:
        pat = R.people_pattern([(stored, "", "Zzlast")])
        assert R.redact_people(f"Study ({written} Zzlast)", pat) == ("Study ([investigator])", 1)
        assert R.redact_people(f"Study (Zzlast, {written})", pat) == ("Study ([investigator])", 1)
        assert T.names_person(f"Study ({written} Zzlast)", T.person_regex([(stored, "", "Zzlast")]))
    pat = R.people_pattern([("Zzann", "", "Zzlast")])
    assert R.redact_people("Zzlastology Zzann trial", pat) == ("Zzlastology Zzann trial", 0)


def test_cross_row_index_finds_hyphenated_surnames():
    index: dict = {}
    R.index_people(index, [("Ann", "", "Zzsmith-Jones")])
    assert R.redact_known_people("Registry - Ann Zzsmith Jones", index) == ("Registry - [investigator]", 1)


def test_trace_personal_values_are_personal():
    """Full-scale trace (2,000 rows) flagged texts that are not personal: an address line holding an
    institution name, and Context_of_Research equal to the kept study name. Street addresses (a digit,
    >= 8 chars, the privacy scan's rule) and any other research context are still checked."""
    base = {"Record_ID": "1", "Name_of_Study": "Registry of valves"}
    rows = [
        base | {"Recipient_Primary_Business_Street_Address_Line1": "General Hospital Of Zzcity"},
        base | {"Recipient_Primary_Business_Street_Address_Line1": "12 Zzfake Street"},
        base | {"Context_of_Research": "Registry of valves"},
        base | {"Context_of_Research": "Registry of valves at Zzsite"},
    ]
    glob, _, _ = T.personal_values(rows)
    assert "General Hospital Of Zzcity" not in glob and "Registry of valves" not in glob
    assert "12 Zzfake Street" in glob and "Registry of valves at Zzsite" in glob


def test_people_listed_on_other_rows_are_redacted_too():
    index: dict = {}
    R.index_people(index, [("Ann", "", "Colleague")])
    memo: dict = {}
    assert R.redact_known_people("Registry - Dr. Ann Colleague", index, memo) == (
        "Registry - [investigator]",
        1,
    )
    assert R.redact_known_people("Colleague valve study", index, memo) == ("Colleague valve study", 0)
    assert R.redact_known_people("", index, memo) == ("", 0)


def test_trace_accepts_only_the_rows_own_redaction():
    rx = T.person_regex([(FAKE_PI_FIRST, "", FAKE_LAST)])
    srx = T.surname_regex([(FAKE_PI_FIRST, "", FAKE_LAST)])
    assert T.redacted_matches(STUDY_INITIAL_REDACTED, STUDY_INITIAL, rx, srx)
    assert not T.redacted_matches(STUDY_INITIAL_REDACTED, STUDY_INITIAL, rx)  # '[PI]' only in study names
    assert not T.redacted_matches(
        "Registry ([investigator]), [PI] site", "Registry (Dr. Z. X), Y site", rx, srx
    )
    assert not T.redacted_matches(f"Registry ([investigator]), {FAKE_LAST} site", STUDY_INITIAL, rx, srx)
    assert T.names_person(f"Registry (Dr. Z. {FAKE_LAST})", rx)  # title + initial
    assert T.redacted_matches(STUDY_REDACTED, STUDY_WITH_PI, rx)
    assert not T.redacted_matches(STUDY_WITH_PI, STUDY_WITH_PI, rx)  # name left in
    assert not T.redacted_matches("Study B (PI: [investigator])", "Study B (PI: Someone Else)", rx)
    assert not T.redacted_matches("Study C", "Study B", rx)
    assert T.redacted_matches("Study B", "Study B", rx)


def _isolated(monkeypatch):
    """Import open_payments' validator modules by their plain names (as validate.py does), dropping
    same-named modules other sources' in-process tests leave in sys.modules (e.g. device_cyber's
    record_trace)."""
    monkeypatch.syspath_prepend(str(SRC))
    for name in (
        "record_trace",
        "raw_scan",
        "privacy_scan",
        "records",
        "common_args",
        "iri",
        "category_year",
    ):
        monkeypatch.delitem(sys.modules, name, raising=False)


def test_privacy_scan_surname_check_reads_free_text_only(tmp_path, monkeypatch):
    """Full build: one false positive came from the fixed 'study-name:<id>|' prefix of a name-keyed
    study's core:sourceRecordId (a PI surname word 'name'). The prefix is skipped; the text after it,
    the label and every studyName are still checked."""
    _isolated(monkeypatch)
    PS = load_module("privacy_scan")
    op, core, idp = PS.OP, PS.CORE, PS.ID
    pay, st = f"<{idp}payment/1>", f"<{idp}study/name/x>"

    def scan(study_name: str) -> dict:
        nt = tmp_path / "g.nt"
        nt.write_text(
            f'{pay} <{core}sourceRecordId> "1" .\n{pay} <{op}forStudy> {st} .\n'
            f'{st} <{core}sourceRecordId> "study-name:100000000144|{study_name}" .\n'
            f'{st} <{op}studyName> "{study_name}" .\n'
        )
        raw = {
            "npis": set(),
            "full_names": set(),
            "streets": set(),
            "people_by_record": {"1": [("Ann", "", "Van Name")]},
        }
        return PS.scan([nt], raw)["own_row_surnames_in_study_names"]

    assert scan("ABC-001493")["count"] == 0
    assert scan("Name registry")["count"] == 2  # studyName and the record id's free-text part


# ----------------------------------------------------------------- every GUDID device record of a DI
def test_gudid_query_follows_every_device_record_of_a_di():
    """One DI shared by two FRINK device records: one via ex:belongsToDevice, the other only via the
    reverse ex:hasIdentifier. Both product codes must come back (audit: 42 shared DIs, 4 lost a code)."""
    g = Graph()
    u = URIRef(MD + "udi-identifier/gs1/00846468084011")
    d1, d2 = URIRef(MD + "udi/d1"), URIRef(MD + "udi/d2")
    g.add((u, EX.identifierId, Literal("00846468084011")))
    g.add((u, EX.issuingAgency, Literal("GS1")))
    g.add((u, EX.belongsToDevice, d1))
    g.add((d2, EX.hasIdentifier, u))
    g.add((d1, EX.hasProductCode, URIRef(MD + "product-code/abc")))
    g.add((d2, EX.hasProductCode, URIRef(MD + "product-code/odp")))
    rows = g.query(RES.GUDID_Q % '"00846468084011"')
    codes = {str(r.pc).rsplit("/", 1)[1] for r in rows if r.pc}
    assert codes == {"abc", "odp"}
    old = RES.GUDID_Q.replace(
        "{ ?u ex:belongsToDevice ?d } UNION { ?d ex:hasIdentifier ?u }", "?u ex:belongsToDevice ?d"
    )
    assert old != RES.GUDID_Q
    assert {str(r.pc).rsplit("/", 1)[1] for r in g.query(old % '"00846468084011"') if r.pc} == {"abc"}


def test_old_gudid_cache_entries_are_re_resolved():
    fresh = {"checked_at": "2999-01-01T00:00:00Z", "hits": []}
    assert not RES._fresh_gudid(fresh)  # no query_version: from the old one-device query
    assert RES._fresh_gudid({**fresh, "query_version": RES.GUDID_QUERY_VERSION})


# ----------------------------------------------------------------- competency expectations
def test_gating_expectations_are_computed_from_each_runs_raw_csvs(tmp_path):
    """The gate's exact values come from the run's own raw CSVs (no fixed numbers): hand-computed on the
    fixture, and they follow a change in the raw data."""
    EFR = load_module("queries/expected_from_raw")
    write_csv(tmp_path / "r23.csv", rows_2023())
    write_csv(tmp_path / "r24.csv", rows_2024())
    (tmp_path / "org.csv").write_text(
        "AMGPO_Making_Payment_ID,AMGPO_Making_Payment_Name\n100000000001,Acme  Devices Inc.\n"
    )
    info = [
        {"key": "research-2023", "file": "r23.csv", "year": 2023},
        {"key": "research-2024", "file": "r24.csv", "year": 2024},
        {"key": "reporting-entity-profile", "file": "org.csv", "year": None},
    ]
    (tmp_path / "fetch_info.json").write_text(json.dumps(info))
    assert EFR.compute(tmp_path) == {
        "q01_payments_by_year": {"year": "2023", "payments": "3", "total_usd": "1760.50"},
        "q06_top_manufacturers": {"name": "Acme Devices Inc.", "total_usd": "3765.50"},
        "q07_top_teaching_hospitals": {"total_usd": "1505.00"},
        "q14_study_by_nct": {"payments": "0"},
        "q16_multi_device_payments": {"devices": "1", "payments": "3"},
    }
    changed = rows_2023()
    changed[1]["Total_Amount_of_Payment_USDollars"] = "260.50"
    write_csv(tmp_path / "r23.csv", changed)
    assert EFR.compute(tmp_path)["q01_payments_by_year"]["total_usd"] == "1770.50"
    exp = json.loads((SRC / "queries" / "expected.json").read_text())
    assert not any("first_row_equals" in e for e in exp.values() if isinstance(e, dict))


# ----------------------------------------------------------------- the gate
def test_gate_fails_on_required_skip_warn_and_empty_reconcile(monkeypatch):
    _isolated(monkeypatch)
    V = load_module("validate")
    rep = V.OpReport("open_payments", "R")
    for step in (1, 2, 3, 4, 6):
        rep.check(step, "ok", True)
    rep.check(5, "human spot-check sheet", None, required=False)
    rep.check(3, "device rows per year vs the last good run", None, required=False)
    assert rep.passed
    rep.check(4, "something that could not run", None, required=False)  # not in ALLOWED_SKIPS
    assert not rep.passed and rep.required_skips() == ["something that could not run"]
    rep2 = V.OpReport("open_payments", "R")
    for step in (1, 2, 3, 4, 6):
        rep2.check(step, "ok", True)
    rep2.check(6, "q01", False, required=False)  # a warn is not a pass any more
    assert not rep2.passed
    rep3 = V.OpReport("open_payments", "R")
    for step in (1, 2, 3, 4):
        rep3.check(step, "ok", True)
    assert not rep3.passed  # step 6 pending
    assert not V.reconcile({}, {})["ok"]
    assert V.reconcile({"a": 1}, {"a": 1})["ok"]
