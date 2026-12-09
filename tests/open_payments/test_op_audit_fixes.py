"""Fixes from the independent audit (PR #17): D24 name redaction, every CMS hospital id, every GUDID
device record of a DI, competency expectations from the raw CSVs, and the stricter validation gate.
Each fix is also shown to be caught when broken (test_op_mutations.py: pi_name_*, hospital_id_*,
shared_di_*, unknown_device_type_*, category_year_wrong_study_count)."""

from __future__ import annotations

import json

import pytest
from op_fixtures import FAKE_LAST, FAKE_PI_FIRST, SRC, STUDY_REDACTED, STUDY_WITH_PI, load_module, row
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
        (f"{FAKE_LAST} pump study", f"{FAKE_LAST} pump study"),  # a surname alone (no title) is kept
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
    assert (p.names_redacted > 0) == (study != expected)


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
    assert T.redacted_matches(STUDY_REDACTED, STUDY_WITH_PI, rx)
    assert not T.redacted_matches(STUDY_WITH_PI, STUDY_WITH_PI, rx)  # name left in
    assert not T.redacted_matches("Study B (PI: [investigator])", "Study B (PI: Someone Else)", rx)
    assert not T.redacted_matches("Study C", "Study B", rx)
    assert T.redacted_matches("Study B", "Study B", rx)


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
def test_gating_expectations_come_from_the_raw_csvs():
    exp = json.loads((SRC / "queries" / "expected.json").read_text())
    raw = json.loads((SRC / "queries" / "expected_from_raw.json").read_text())
    gated = {
        k: e["first_row_equals"] for k, e in exp.items() if isinstance(e, dict) and "first_row_equals" in e
    }
    gated.pop("q17_top_codes_with_maude")  # federated, not run in the temp store
    assert gated == {k: v for k, v in raw.items() if not k.startswith("_")}


# ----------------------------------------------------------------- the gate
def test_gate_fails_on_required_skip_warn_and_empty_reconcile(monkeypatch):
    monkeypatch.syspath_prepend(str(SRC))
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
