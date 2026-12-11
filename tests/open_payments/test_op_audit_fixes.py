"""Fixes from the independent audit (PR #17): D24 name redaction, every CMS hospital id, every GUDID
device record of a DI, competency expectations from the raw CSVs, and the stricter validation gate.
Each fix is also shown to be caught when broken (test_op_mutations.py: pi_name_*, hospital_id_*,
shared_di_*, unknown_device_type_*, category_year_wrong_study_count)."""

from __future__ import annotations

import itertools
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
            "Study of the [PI]ology valve",
        ),  # fifth check: a 6+ letter own surname inside a run that is no English word goes too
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
    assert _redacted(_with_people(study=study)) == expected


def _redacted(*rows: dict, groups=None) -> str:
    """Study name of the FIRST row as transform writes it: own-row full names (parse_payment), then the
    surnames of every row sharing its study text or NCT (StudySurnames)."""
    g = groups or R.StudySurnames()
    for r in rows:
        g.add_row(r)
    p = R.parse_payment(rows[0])
    text, n, f, gone = g.redact(p.study_name, p.study_text_key, p.nct, p.record_id, p.manufacturer_name)
    assert (p.names_redacted + n + f > 0) == (text != R.clean_text(rows[0]["Name_of_Study"]))
    assert bool(gone) == bool(n + f)
    return text


_IDS = itertools.count(1000)


def _person(study: str, first: str, last: str, mfr: str = "ACME DEVICES INC", nct: str = "") -> dict:
    r = row(str(next(_IDS)), 2024, "1.00", [("Device", "Scanner", "")], study=study, nct=nct)
    for pre in ("Covered_Recipient", "Principal_Investigator_1"):
        r[f"{pre}_First_Name"], r[f"{pre}_Last_Name"] = first, last
    r["Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name"] = mfr
    return r


def test_rows_sharing_a_study_text_are_redacted_alike():
    """Second re-check: 'CCF [PI] Body IR AT' on the rows listing the PI and 'CCF <surname> Body IR AT' on
    the rows that do not showed whose name was removed. Every row with that text now gets '[PI]'."""
    text = "CCF Zzpairname Body IR AT"
    listing, other = _person(text, "Zzann", "Zzpairname"), _person(text, "Zzbob", "Zzelse")
    assert _redacted(other, listing) == _redacted(listing, other) == "CCF [PI] Body IR AT"
    # a different text: the word written like a name goes too, as a surname listed anywhere (D24 (c)); in
    # lower case it is an ordinary word and stays
    assert _redacted(_person("Zzpairname valve trial", "Zzbob", "Zzelse"), listing) == "[PI] valve trial"
    assert (
        _redacted(_person("zzpairname valve trial", "Zzbob", "Zzelse"), listing) == "zzpairname valve trial"
    )
    # rows of one NCT share the study node: all its surnames, whatever the text
    a = _person("Pump trial at Zzsite (Zzpairname)", "Zzbob", "Zzelse", nct="NCT07654321")
    b = _person("Other text", "Zzann", "Zzpairname", nct="NCT07654321")
    assert _redacted(a, b) == "Pump trial at Zzsite ([PI])"
    # a study text whose rows list nobody has no text group (the first real rebuild crashed here)
    assert _redacted(_person("Zzsolo registry Zzpairname", "", "")) == "Zzsolo registry Zzpairname"
    solo = _person("Zzsolo text Zzpairname", "", "", nct="NCT07654322")
    assert _redacted(solo, _person("x", "Zzann", "Zzpairname", nct="NCT07654322")) == "Zzsolo text [PI]"


def test_company_words_are_never_redacted_as_surnames():
    """A company's own word in a study name became '[PI]' because a listed surname is the same word: the
    first word of every company that pays for device research is never a '[PI]' for a surname listed on OTHER
    rows (D24 (c)). Fifth check: a surname of the row's own people (or its text / NCT group) beats every
    stop list, the company words included, so there it goes; a full name always goes."""
    pi = _person("Zzabbot Vascular / XIENCE", "Zzann", "Zzabbot")
    payer = _person("Unrelated", "Zzbob", "Zzelse", mfr="ZZABBOT VASCULAR INC")
    assert _redacted(pi, payer) == "[PI] Vascular / XIENCE"
    other = _person("Zzabbot Vascular / XIENCE", "Zzbob", "Zzelse")
    assert _redacted(other, payer, _person("Unrelated 2", "Zzann", "Zzabbot")) == "Zzabbot Vascular / XIENCE"
    assert (
        _redacted(_person("Zzann Zzabbot registry", "Zzann", "Zzabbot"), payer) == "[investigator] registry"
    )
    assert R.company_stop_words(["ZZABBOT VASCULAR INC", "3M Company", "", "GE Healthcare"]) == {"zzabbot"}
    assert T.company_words(["ZZABBOT VASCULAR INC", "3M Company", "", "GE Healthcare"]) == {"zzabbot"}


def test_listed_first_name_right_before_pi_tag_goes_with_it():
    """'Ron [PI], MD' -> '[PI], MD' when 'Ron' is a first name listed somewhere in the data (here a
    nickname: the row lists 'Zzronald', so the full-name form did not match); other words stay."""
    nick = _person("Registry Zzron Zzlastx, MD", "Zzronald", "Zzlastx")
    lists_zzron = _person("Unrelated", "Zzron", "Zzother")
    assert _redacted(nick, lists_zzron) == "Registry [PI], MD"
    assert _redacted(nick) == "Registry Zzron [PI], MD"  # 'Zzron' is nobody's listed first name
    assert R.redact_first_names("CCF [PI] AT", {"ccf"}, {"ccf"}) == ("CCF [PI] AT", 0)  # company word
    assert R.redact_first_names("Mary Ann [PI] site", {"mary", "ann"}) == ("[PI] site", 2)
    # a hyphen-joined first name goes whole ('Sze-[PI]' was left by the space-only rule)
    assert R.redact_first_names("Zzsze-Zzming [PI] site", {"zzsze", "zzming"}) == ("[PI] site", 2)
    assert R.redact_first_names("Anti-[PI] trial", {"zzsze"}) == ("Anti-[PI] trial", 0)


def test_any_listed_surname_is_redacted_where_written_like_a_name():
    """D24 (c), third check: 6 PI surnames stayed in study names of rows that do not list that person.
    A word equal to ANY listed surname word becomes '[PI]' when written like a name, unless it is a stop
    word (company, hospital / city, English, hand-kept). Lower case and acronyms in mixed-case text stay."""
    sur, stop = {"zzkurt", "strain", "zzdavis", "nam", "zzbrien", "zzvaut"}, {"strain", "zzdavis"}
    red = lambda t: R.redact_any_surnames(t, sur, stop)  # noqa: E731
    assert red("Zzkurt/Stanford/Pulse study") == ("[PI]/Stanford/Pulse study", 1, {"zzkurt"})
    assert red("MD ZZVaut liver series")[0] == "MD [PI] liver series"  # odd capitals are still a name
    assert red("CCF ZZKURT BODY IR AT")[0] == "CCF [PI] BODY IR AT"  # all-capitals text
    assert red("SAH and NAM outcomes")[0] == "SAH and NAM outcomes"  # an acronym in mixed-case text
    assert red("zzkurt strain gauge")[0] == "zzkurt strain gauge"  # lower case: an ordinary word
    assert red("Strain study at Zzdavis")[0] == "Strain study at Zzdavis"  # English / place stop words
    assert red("O'Zzbrien registry")[0] == "O'[PI] registry"
    assert red("Registry ([investigator]) Zzkurt")[0] == "Registry ([investigator]) [PI]"
    # in StudySurnames: every row's surnames, the stop-list on top of company words
    g = R.StudySurnames(extra_stop={"strain"})
    g.add_row(_person("Unrelated", "Zzann", "Zzkurt"))
    g.add_row(_person("Unrelated", "Zzbob", "Strain"))
    g.add_row(_person("Unrelated", "Zzcy", "Zzpayer", mfr="ZZPAYER MEDICAL INC"))
    p = R.parse_payment(_person("Zzkurt Strain Zzpayer trial", "Zzdee", "Zzelse"))
    text, n, _f, gone = g.redact(p.study_name, p.study_text_key, p.nct)
    assert (text, n, gone) == ("[PI] Strain Zzpayer trial", 1, {"zzkurt"}) and g.any_rows == 1
    assert {"strain", "zzpayer"} <= g.name_stop and "strain" not in g.stop
    assert "strain" in R.english_words() and len(R.english_words()) > 60_000
    assert {"davis", "nam", "sah"} <= R.curated_stop_words()
    assert R.place_words(["UC Zzdavis Medical Center", "Sacramento"]) >= {"zzdavis", "medical", "sacramento"}


def test_one_word_study_name_is_not_cut_to_nothing():
    """Fourth check, over-redaction: (c) turned five one-word study names into just '[PI]' (230 payments) and
    cut labels, eponyms, a month and an institution out of 3,000+ payments. A one-word study name now keeps
    its word unless it is a surname of its own text / NCT group (also joined to digits, 'Lum001', which the
    whole-word rule (b) does not see); the label words are hand-kept stop words."""
    assert [R.lone_word(t) for t in ("SOLIS", "Zzlum001", "Luna, Karma", "[PI]", "WAVEWRITER-SOLIS", "")] == [
        "solis",
        "zzlum",
        None,
        None,
        None,
        None,
    ]
    g = R.StudySurnames()
    g.add_row(_person("Unrelated", "Zzann", "Zzsolis"))  # a surname listed on another row only
    for text, first, last, want in [
        ("ZZSOLIS", "Zzbob", "Zzelse", "ZZSOLIS"),  # one word, another row's surname: kept
        ("Zzsolis", "Zzbob", "Zzelse", "Zzsolis"),
        ("WAVEWRITER ZZSOLIS", "Zzbob", "Zzelse", "WAVEWRITER [PI]"),  # two words: (c) as before
        ("Zzlum001", "Zzcy", "Zzlum", "[PI]001"),  # one word, own surname joined to digits: redacted
        ("zzlum", "Zzcy", "Zzlum", "[PI]"),  # one word, own surname, any case
    ]:
        g.add_row(_person(text, first, last))
        p = R.parse_payment(_person(text, first, last))
        assert g.redact(p.study_name, p.study_text_key, p.nct)[0] == want, text
    stop = R.curated_stop_words()
    assert {"solis", "barrett", "crawford", "brady", "lal", "june", "grossman", "mac"} <= stop
    sur = {"solis", "barrett", "zzkurt"}
    assert R.redact_any_surnames("WAVEWRITER SOLIS", sur, stop)[0] == "WAVEWRITER SOLIS"
    assert (
        R.redact_any_surnames("Refractory Barrett's Esophagus", sur, stop)[0]
        == "Refractory Barrett's Esophagus"
    )


def test_privacy_scan_one_word_rule(tmp_path, monkeypatch):
    """The validator restates the one-word rule: a one-word study name that is a listed surname of someone
    else passes the any-listed-surname check (counted as kept), but one that is a surname of the payment's
    own people fails the own-row surname check, also when joined to digits; two words fail as before."""
    _isolated(monkeypatch)
    PS = load_module("privacy_scan")
    op, core, idp = PS.OP, PS.CORE, PS.ID
    pay, st = f"<{idp}payment/1>", f"<{idp}study/name/x>"

    def scan(study_name: str) -> dict:
        nt = tmp_path / "g.nt"
        nt.write_text(
            f'{pay} <{core}sourceRecordId> "1" .\n{pay} <{op}forStudy> {st} .\n'
            f'{st} <{op}studyName> "{study_name}" .\n'
        )
        raw = {
            "npis": set(),
            "full_names": set(),
            "streets": set(),
            "people_by_record": {"1": [("Ann", "", "Zzlum")]},
            "study_text_surnames": {},
            "surname_words": frozenset({"zzlum", "zzsolis"}),
        }
        res = PS.scan([nt], raw)
        return res["own_row_surnames_in_study_names"]["count"], res["any_listed_surname_in_study_names"]

    own, anyn = scan("ZZSOLIS")
    assert (own, anyn["count"], anyn["one_word_names_kept"]) == (0, 0, 1)
    own, anyn = scan("WAVEWRITER ZZSOLIS")
    assert (own, anyn["count"]) == (0, 1)
    assert scan("Zzlum001")[0] == 1  # the whole-word match alone does not see it
    assert scan("ZZLUM")[0] == 1


def test_privacy_scan_own_surname_substring_check(tmp_path, monkeypatch):
    """Fifth check: the own-row surname check reused the transform's \\w-bounded regex, so it could not see
    what the transform missed. It is now a plain case-insensitive substring of every own surname word of
    4+ letters (3-letter words where they stand as a letter-level word), tags read as '|', no stop list;
    a hit inside an ordinary longer word is passed only if explained one by one (keyed, no name written)."""
    _isolated(monkeypatch)
    PS = load_module("privacy_scan")
    op, core, idp = PS.OP, PS.CORE, PS.ID
    pay, st = f"<{idp}payment/1>", f"<{idp}study/name/x>"

    def scan(study_name: str, last: str = "Zzsmith") -> dict:
        nt = tmp_path / "g.nt"
        nt.write_text(
            f'{pay} <{core}sourceRecordId> "1" .\n{pay} <{op}forStudy> {st} .\n'
            f'{st} <{op}studyName> "{study_name}" .\n'
        )
        raw = {
            "npis": set(),
            "full_names": set(),
            "streets": set(),
            "people_by_record": {"1": [("Ann", "", last)]},
            "study_text_surnames": {},
            "surname_words": frozenset(),
        }
        return PS.scan([nt], raw)["own_row_surnames_in_study_names"]

    for text in [
        "UMMCZZSMITHDE",
        "UMMCZzsmithDEClinicalCT",
        "Dr. Zzsmiths P-IDE",
        "zzsmithology",
        "COOPER_CT",
    ]:
        want = 0 if text == "COOPER_CT" else 1
        assert scan(text)["count"] == want, text
    assert scan("COOPER_CT", "Cooper")["count"] == 1  # no stop list for own surnames
    assert scan("UMMC[PI]DEClinicalCT")["count"] == 0  # tags never join letters into a surname
    assert scan("Zzl[PI]mith")["count"] == 0
    assert scan("Lum001", "Lum")["count"] == 1 and scan("Columbia", "Lum")["count"] == 0  # 3 letters: words
    key = T.substring_key("zzsmith", "zzsmithology")
    monkeypatch.setattr(PS.T, "explained_substrings", lambda: {key: "test"})
    res = scan("zzsmithology")
    assert res["count"] == 0 and res["explained_hits"] == {key: 1}


def test_study_iri_is_a_salted_hash_of_the_original_study_text(tmp_path, monkeypatch):
    """D28, third check: the study IRI was built from the REDACTED name, so studies of different PIs that
    read alike after '[PI]' became one node. Now: manufacturer + original text (case and spacing ignored),
    hashed with a secret salt kept outside the repo."""
    I = load_module("iri")  # noqa: E741
    a, b = (
        _person("CCF Zzgill Body IR AT", "Zzann", "Zzgill"),
        _person("CCF Zzkaru Body IR AT", "Zzbob", "Zzkaru"),
    )
    pa, pb = R.parse_payment(a), R.parse_payment(b)
    assert _redacted(a) == _redacted(b) == "CCF [PI] Body IR AT"
    assert R.study_key(pa) != R.study_key(pb)
    same = R.parse_payment(_person("ccf  ZZGILL body ir at", "Zzann", "Zzgill"))
    assert R.study_key(same) == R.study_key(pa)  # case and spacing ignored
    assert "zzgill" not in R.study_key(pa)[1].casefold()  # the key holds a hash, not the text
    monkeypatch.delenv(I.SALT_ENV, raising=False)
    salt = I.study_salt(tmp_path)
    f = tmp_path / "secrets" / "study_iri.salt"
    assert f.stat().st_mode & 0o777 == 0o600 and I.study_salt(tmp_path) == salt  # created once, then kept
    iri = I.study(*R.study_key(pa), salt=salt)
    assert iri != I.study(*R.study_key(pa), salt=b"another-salt-another-salt-another!")
    assert iri == I.study(*R.study_key(pa), salt=salt) and "/id/study/name/" in str(iri)
    with pytest.raises(ValueError):
        I.study(*R.study_key(pa))  # no salt, no name-keyed IRI
    monkeypatch.setenv(I.SALT_ENV, "x" * 40)
    assert I.study_salt(tmp_path) == b"x" * 40
    assert "/id/study/nct/" in str(I.study("nct", "NCT01234567"))  # NCT-keyed studies need no salt


@pytest.mark.parametrize(
    "study,expected",
    [  # fifth check: own-row surnames the \\w-bounded match did not see (names are fixtures)
        ("UMMCZzsmithDEClinicalCT", "UMMC[PI]DEClinicalCT"),  # camelCase glue
        ("NYUMZzsmithChest", "NYUM[PI]Chest"),
        ("CornellMZzsmithOnco", "CornellM[PI]Onco"),
        ("JHUWZzsmithGeneral", "JHUW[PI]General"),
        ("WUSTLKZzsmithCardiac", "WUSTLK[PI]Cardiac"),
        ("UpennDZzsmithPulmo", "UpennD[PI]Pulmo"),
        ("Pump trial, Dr. ZzsmithMD", "Pump trial, Dr. [PI]MD"),  # a title glued on
        ("FZzsmithH_5C", "F[PI]H_5C"),  # an initial glued on
        ("Emory_DeZzsmith_Cardiac", "Emory_De[PI]_Cardiac"),  # a particle glued on
        ("Dr. Zzsmiths P-IDE", "Dr. [PI]s P-IDE"),  # a possessive with no apostrophe
        ("UMMC_Zzsmith_DE_Clinical_CT", "UMMC_[PI]_DE_Clinical_CT"),  # '_' (a \\w character)
        ("Zzsmith2021 registry", "[PI]2021 registry"),  # digits
        ("ZZSMITH_CT_TRIAL", "[PI]_CT_TRIAL"),
        ("UMMCZZSMITHDE", "UMMC[PI]DE"),  # capitals: no case step to split on, run is no English word
        ("FZZSMITH", "F[PI]"),
        ("CCFZzsmithmmrClinicalMR", "CCF[PI]mmrClinicalMR"),  # 6+ letters: any case inside a non-word run
        ("Zzsmithson trial", "[PI]son trial"),  # 6+ letters inside a run that is no English word
        ("Blackzzsmith study", "Black[PI] study"),
    ],
)
def test_own_surnames_are_redacted_at_the_letter_level(study, expected):
    assert _redacted(_person(study, "Zzann", "Zzsmith")) == expected


def test_own_surname_beats_every_stop_list():
    """Fifth check, stop-list leak: an own-row surname that is also an English, place, hand-kept or company
    word was missed by (b) when joined by '_' or digits and skipped by (c) as a stop word."""
    assert "cooper" in R.curated_stop_words() and "strain" in R.english_words()
    g = R.StudySurnames(extra_stop={"cooper", "strain", "zzplace"})
    assert _redacted(_person("COOPER_CT_TRIAL", "Zzann", "Cooper"), groups=g) == "[PI]_CT_TRIAL"
    g = R.StudySurnames(extra_stop={"cooper", "strain", "zzplace"})
    assert _redacted(_person("HUP_Strain_Neuro_Clinical_CT", "Zzann", "Strain"), groups=g) == (
        "HUP_[PI]_Neuro_Clinical_CT"
    )
    g = R.StudySurnames(extra_stop={"cooper", "strain", "zzplace"})
    assert _redacted(_person("UMMC_Zzplace_LiverPerfusion", "Zzann", "Zzplace"), groups=g) == (
        "UMMC_[PI]_LiverPerfusion"
    )
    # a shorter surname inside a longer word stays ('Zzsmion' is not 'Zzsmi'), and so does one inside
    # an English word in capitals ('PRESSURE' is not the surname 'Press')
    assert _redacted(_person("Zzsmion trial", "Zzann", "Zzsmi")) == "Zzsmion trial"
    assert _redacted(_person("PRESSURE GAUGE TRIAL", "Zzann", "Press")) == "PRESSURE GAUGE TRIAL"
    # a multi-word surname written without spaces goes whole
    assert _redacted(_person("Emory_DeZzlorn_Cardiac", "Zzann", "De Zzlorn")) == "Emory_[PI]_Cardiac"
    # the trace accepts these redactions and still rejects a surname left in
    srx = T.surname_regex([("Zzann", "", "De Zzlorn")])
    assert T.redacted_matches("Emory_[PI]_Cardiac", "Emory_DeZzlorn_Cardiac", None, srx)
    srx = T.surname_regex([("Zzann", "", "Zzsmith")])
    assert T.redacted_matches("UMMC[PI]DEClinicalCT", "UMMCZzsmithDEClinicalCT", None, srx)
    assert T.redacted_matches("Dr. [PI]s P-IDE", "Dr. Zzsmiths P-IDE", None, srx)


def test_any_listed_surname_in_code_names_and_possessives():
    """Fifth check, cross-row: 'MGH<Surname>CardioClinicalMR' (a site + PI + topic + modality code with no
    spaces) and 'Dr. <Surname>s P-IDE' kept a surname listed on other rows. In code-like names a Title-case
    camelCase part is a word; elsewhere such parts are product names and stay ('MagZzsmith Technology');
    the validator's (c) check restates both."""
    sur, stop = {"zzsmith", "zzkurt", "cardio"}, {"cardio"}
    red = lambda t: R.redact_any_surnames(t, sur, stop)[0]  # noqa: E731
    assert red("MGHZzsmithCardioClinicalMR") == "MGH[PI]CardioClinicalMR"
    assert red("MUSCZzkurtCardiacPCCTCombinationCT") == "MUSC[PI]CardiacPCCTCombinationCT"
    assert red("Dr. Zzsmiths P-IDE for a branch device") == "Dr. [PI]s P-IDE for a branch device"
    assert red("MagZzsmith Technology in MCS therapy") == "MagZzsmith Technology in MCS therapy"
    assert red("SRC-300401-ZzsmithViewBenchmark") == "SRC-300401-ZzsmithViewBenchmark"  # no modality end
    assert red("Zzsmiths trial") == "Zzsmiths trial"  # no title before it: not read as a possessive
    # a code name has no spaces, but the one-word rule does not keep it: the pipeline reads its parts too
    assert (
        R.lone_word("MGHZzsmithCardioClinicalMR") is None
        and T.lone_word("MGHZzsmithCardioClinicalMR") is None
    )
    assert R.lone_word("WAVEWRITER") == "wavewriter" and T.lone_word("WAVEWRITER") == "wavewriter"
    other = _person("MGHZzkurtCardioClinicalMR", "Zzbob", "Zzelse")
    assert _redacted(other, _person("Unrelated", "Zzann", "Zzkurt")) == "MGH[PI]CardioClinicalMR"
    for text in ["MGHZzsmithCardioClinicalMR", "Dr. Zzsmiths P-IDE for a branch device"]:
        assert T.listed_surnames_in(text, frozenset(sur), frozenset(stop)) == ["zzsmith"], text
    assert T.listed_surnames_in("MagZzsmith Technology", frozenset(sur), frozenset(stop)) == []


def test_own_surname_one_edit_away_is_redacted():
    """Sixth check (A): a misspelt own-row surname (one letter off, before '/Performance of ...', 20 payments) stayed. An own /
    group surname word of 5+ letters (6+ before the third verification) now also matches a letter-level word one edit away; each part of a
    multi-word surname counts on its own; an English word one edit away stays; the independent check finds
    the same words."""
    own = _person("Zzqartinsen/Performance of a device", "Zzann", "Zzqortinsen")
    assert _redacted(own) == "[PI]/Performance of a device"
    assert _redacted(_person("Site Zzqelbraner cardiac", "Zzann", "Zzqelbranner")) == "Site [PI] cardiac"
    assert _redacted(_person("Site Zzqumblt AT", "Zzann", "Zzqumbolt")) == "Site [PI] AT"
    assert (
        _redacted(_person("Site ZzqovinterZzbergCardioClinicalMR", "Zzann", "Zzqavinter Zzberg"))
        == "Site [PI][PI]CardioClinicalMR"
    )
    # 5 letters (third verification: 'MGH P*g*el Neurosurgery', 'S***ck / UTSouthwestern'): one edit too
    assert (
        _redacted(_person("MGH Zzpxl Neurosurgery Clinical AT", "Zzann", "Zzpel"))
        == "MGH [PI] Neurosurgery Clinical AT"
    )
    assert (
        _redacted(_person("Zzqok / Site Dallas registry", "Zzann", "Zzqock")) == "[PI] / Site Dallas registry"
    )
    assert T.own_surname_near("Zzqok / Site", T.own_surname_words(["Zzqock"])) == [("zzqock", "zzqok")]
    assert T.own_surname_near("MGH Zzpxl", T.own_surname_words(["Zzpel"])) == [("zzpel", "zzpxl")]
    # 4-letter surname: exact only; an English word one edit away is the word ('charter', not 'Carter')
    assert _redacted(_person("Zzsx trial", "Zzann", "Zzsm")) == "Zzsx trial"
    assert (
        _redacted(_person("Charter school device study", "Zzann", "Carter")) == "Charter school device study"
    )
    words = T.own_surname_words(["Zzqortinsen"])
    assert T.own_surname_near("Zzqartinsen/Performance", words) == [("zzqortinsen", "zzqartinsen")]
    assert (
        T.own_surname_near("Zzqortinsens trial", words) == []
    )  # holds the surname: the substring check's hit
    assert R.one_edit("abcdef", "abxdef") and R.one_edit("abcdef", "abcdefg") and not R.one_edit("abc", "abc")


def test_full_name_before_a_degree_or_after_dr_is_redacted():
    """Sixth check (B): '... MD and <first> <middle> <last> MD' kept a physician listed nowhere. 2-3
    capitalised words right before MD / M.D. / DO / PhD / RN, or after 'Dr.', are a full name when the first
    word is a listed first name or no English word; 'AutoDx-DR Prospective Clinical Validation' stays."""
    t = "Zzbob Zzelse MD and Zzmatt Zzpaul Zzfeld MD study"
    assert _redacted(_person(t, "Zzbob", "Zzelse")) == "[investigator] MD and [investigator] MD study"
    assert (
        _redacted(_person("Dr. Zzann Zzlast cardiac trial", "Zzbob", "Zzelse"))
        == "Dr. [investigator] cardiac trial"
    )
    # every start is tried; all-capitals names, particles, O' / hyphen / Mc forms; trailing English kept
    listed = ("Zzbob", "Zzelse")
    for text, want in [
        ("Protocol Matthew Zzlast MD", "Protocol [investigator] MD"),
        ("Registry Zzjohn Zzlast, MD", "Registry [investigator], MD"),
        ("Device Study Zzmaria Zzlast MD", "Device Study [investigator] MD"),
        ("ZZSMITH ZZJOHN MD", "[investigator] MD"),
        ("Dr. Zzmaria de la Zzcruz", "Dr. [investigator]"),
        ("Dr. Zzlast Trial", "Dr. [investigator] Trial"),
        ("Study by O'Zzbrien Zzlast MD", "Study by [investigator] MD"),
        ("J. Zzlast MD", "[investigator] MD"),
        ("Zzann Smith-Zzjones, M.D., trial", "[investigator], M.D., trial"),
        ("Dr. McZzdonald study", "Dr. [investigator] study"),
    ]:
        assert _redacted(_person(text, *listed)) == want, text
    for kept in [
        "AutoDx-DR Prospective Clinical Validation Study",
        "Advanced Imaging PhD program",
        "Dr. Smith",
        "PHASE III RN",
        "Study Do Not Use",
    ]:
        assert _redacted(_person(kept, "Zzbob", "Zzelse")) == kept, kept
    fn, en = frozenset({"zzmatt"}), T.english_set()
    assert T.degree_names("A trial by Zzmatt Q Zzfeld, MD", fn, en) == ["Zzmatt Q Zzfeld"]
    assert T.degree_names("Registry Zzmatt Zzfeld, MD", fn, en) == ["Zzmatt Zzfeld"]
    assert T.degree_names("ZZFELD ZZMATT MD", fn, en) == ["ZZFELD ZZMATT"]
    assert T.degree_names("Dr. Zzfeld Trial", fn, en) == ["Zzfeld"]
    assert T.degree_names("Dr. Zzmatt de la Zzfeld", fn, en) == ["Zzmatt de la Zzfeld"]
    assert T.degree_names("Dr. Smith", fn, en) == []
    assert T.degree_names("AutoDx-DR Prospective Clinical Validation Study", fn, en) == []
    assert T.degree_names("a trial by [investigator] MD", fn, en) == []


def test_role_label_value_is_redacted():
    """Seventh check (1): '<codes> CA2 Professional = <first> <last>' kept a person listed on no row. The value
    after a CMS-style role label is a name when it looks like one; ordinary words after a label stay."""
    listed = ("Zzbob", "Zzelse")
    for text, want in [
        (
            "123_456_VWF.ag_PR_RI_MC_Zzcity. CA2 Professional = Zzqil Zzbof",
            "123_456_VWF.ag_PR_RI_MC_Zzcity. CA2 Professional = [investigator]",
        ),
        ("Site 4 Physician = Mary Zzlast", "Site 4 Physician = [investigator]"),
        ("Registry PI: Zzlast", "Registry PI: [investigator]"),
        ("Covered Recipient Physician Name = J. Zzlast", "Covered Recipient Physician Name = [investigator]"),
        ("Investigator=Zzann Zzlast, site 3", "Investigator=[investigator], site 3"),
    ]:
        assert _redacted(_person(text, *listed)) == want, text
    for kept in [
        "THE NEW SURGEON: TIME UTILIZATION AND ZZQUIRK ACCURACY",  # an English word first: no name
        "THE NEW SURGEON: TIME UTILIZATION AND ACCURACY",
        "Physician = Study Coordinator",
        "[PI]: Valve Study",
    ]:
        assert _redacted(_person(kept, *listed)) == kept, kept
    fn, en = frozenset({"mary"}), T.english_set()
    assert T.degree_names("CA2 Professional = Zzqil Zzbof", fn, en) == ["Zzqil Zzbof"]
    assert T.degree_names("Site 4 Physician = Mary Zzlast", fn, en) == ["Mary Zzlast"]
    assert T.degree_names("THE NEW SURGEON: TIME UTILIZATION AND ACCURACY", fn, en) == []
    assert T.degree_names("THE NEW SURGEON: TIME UTILIZATION AND ZZQUIRK ACCURACY", fn, en) == []


def test_names_listed_by_hash_are_redacted_anywhere(monkeypatch):
    """Seventh check (1), backstop: a name on wordlists/names_redacted_by_hash.txt goes wherever it stands,
    in any case; the independent check reads the same keys on its own."""
    # the shipped list: one key, the fourth verification's name; the same key read on both sides
    assert R.names_by_hash() == T.listed_name_keys() == frozenset({"27d8d86dbaebc640"})
    key = R.name_key(["zzqa", "zzqb"])
    assert R.hashed_name_spans("Study of zzqa ZZQB device", frozenset({key})) == [(9, 18)]
    monkeypatch.setattr(R, "names_by_hash", lambda: frozenset({key}))
    assert (
        _redacted(_person("Study of Zzqa Zzqb device", "Zzbob", "Zzelse")) == "Study of [investigator] device"
    )
    assert T.degree_names("Study of zzqa ZZQB device", frozenset(), T.english_set(), frozenset({key})) == [
        "zzqa ZZQB"
    ]
    assert T.degree_names("Study of zzqa device", frozenset(), T.english_set(), frozenset({key})) == []


def test_overlapping_degree_and_title_spans_are_merged():
    """Seventh check (2): 'Dr. <first> <last> PhD' gave a title span and a degree span over the same name;
    replaced one by one they garbled the text ('Dr. [investigator]tor] PhD')."""
    for text in ["Dr. Zzann Zzlast PhD", "Dr. Lee Zzx Zzy PhD", "Dr. Zzann Zzmid Zzlast, MD study"]:
        out = _redacted(_person(text, "Zzbob", "Zzelse"))
        assert out.count("[investigator]") == 1 and "tor]" not in out.replace("[investigator]", ""), out
    assert R._merge([(5, 10), (0, 6), (12, 14), (10, 11)]) == [(0, 11), (12, 14)]


def test_acronyms_before_do_or_rn_are_no_names():
    """Seventh check (3): all-capitals words of 2-4 letters never start a name before DO / RN, and DO / RN is a
    degree only right after a name-like word."""
    listed = ("Zzbob", "Zzelse")
    fn, en = frozenset({"john"}), T.english_set()
    for kept in [
        "TAVR PCI DO NOT RESUSCITATE",
        "SAFETY OF TAVR IN DO PATIENTS",
        "ECMO VV RN TRAINING",
        "LAA Closure RN Survey",
        "Patients Who DO Not Respond",
    ]:
        assert _redacted(_person(kept, *listed)) == kept, kept
        assert T.degree_names(kept, fn, en) == [], kept
    assert _redacted(_person("Zzjohn Zzlast DO", *listed)) == "[investigator] DO"
    assert _redacted(_person("Site Zzann ZZLASTNAME RN", *listed)) == "Site [investigator] RN"
    assert T.degree_names("John Zzlast DO", fn, en) == ["John Zzlast"]


def test_cheap_gap_forms_after_dr_and_last_comma_first():
    """Seventh check (4): 'Drs. X and Y' (both), 'Dr.X' (no space), 'Dr X's' (possessive), 'X-Jones, Mary MD'."""
    listed = ("Zzbob", "Zzelse")
    fn, en = frozenset({"mary"}), T.english_set()
    for text, want, names in [
        ("Drs. Zzone and Zztwo study", "Drs. [investigator] and [investigator] study", ["Zzone", "Zztwo"]),
        ("Dr.Zzlast registry", "Dr.[investigator] registry", ["Zzlast"]),
        ("Dr Zzlast's trial", "Dr [investigator]'s trial", ["Zzlast"]),
        ("Zz-Jones, Mary MD protocol", "[investigator] MD protocol", ["Zz-Jones Mary"]),
    ]:
        assert _redacted(_person(text, *listed)) == want, text
        assert T.degree_names(text, fn, en) == names, text
    assert _redacted(_person("Registry, Study MD", *listed)) == "Registry, Study MD"


def test_all_capitals_dr_with_period_is_a_title():
    """Eighth check: 'ISR STUDY DR.<SURNAME> 1ST MILESTONE PAYMNT' kept a name; 'DR.' / 'DRS.' with the period
    is a title in any case. Without the period an all-capitals 'DR' is a product suffix and stays."""
    listed = ("Zzbob", "Zzelse")
    fn, en = frozenset(), T.english_set()
    for text, want, names in [
        ("DR. ZZSMITH TRIAL", "DR. [investigator] TRIAL", ["ZZSMITH"]),
        ("DR.ZZSMITH", "DR.[investigator]", ["ZZSMITH"]),
        (
            "ISR STUDY DR.ZZSMITH 1ST MILESTONE PAYMNT",
            "ISR STUDY DR.[investigator] 1ST MILESTONE PAYMNT",
            ["ZZSMITH"],
        ),
        (
            "DRS. ZZONE AND ZZTWO",
            "DRS. [investigator]",
            ["ZZONE AND ZZTWO"],
        ),  # capitals: AND reads as a name word
    ]:
        assert _redacted(_person(text, *listed)) == want, text
        assert T.degree_names(text, fn, en) == names, text
    for kept in ["AutoDx-DR Prospective Clinical Validation Study", "FiberTak DR Bridge", "Aveir DR"]:
        assert _redacted(_person(kept, *listed)) == kept, kept
        assert T.degree_names(kept, fn, en) == [], kept


def test_paying_company_words_are_not_group_or_other_row_surnames():
    """Sixth check (D): 195 payments of '<Company> Vascular / XIENCE' became '[PI] Vascular / XIENCE' because a
    PI on 2 of them shares the company's first word. The paying company's name words are never a group or
    other-row surname. On the PI's own rows the word stays only written as the company's name: followed by
    the payer's next name word, or by a hand-kept division word listed by hash (payer_name_forms_ok.txt)."""
    mfr = "ZZACME VASCULAR INC"
    form = "Zzacme Vascular / XIENCE"
    own, group = _person(form, "Zzann", "Zzacme", mfr=mfr), _person(form, "Zzbob", "Zzelse", mfr=mfr)
    # own row, company form: kept; twin consistency: every row of the text reads alike
    assert _redacted(own, group) == form and _redacted(group, own) == form
    # own row, bare word / followed by another word / by a capitalised word that is not listed: redacted
    assert _redacted(_person("Zzacme registry", "Zzann", "Zzacme", mfr=mfr)) == "[PI] registry"
    assert _redacted(_person("Zzacme Heart Study", "Zzann", "Zzacme", mfr=mfr)) == "[PI] Heart Study"
    assert (
        _redacted(_person("Zzacme Structural Valve", "Zzann", "Zzacme", mfr=mfr)) == "[PI] Structural Valve"
    )
    # a one-word payer is never exempt on its own: no next name word, nothing listed
    one = "ZZACME"
    assert (
        _redacted(_person("Zzacme Vascular / XIENCE", "Zzann", "Zzacme", mfr=one)) == "[PI] Vascular / XIENCE"
    )
    assert _redacted(_person("Zzacme study", "Zzann", "Zzacme", mfr=one)) == "[PI] study"
    # a division word listed by hash protects '<word> <division>' for a payer named '<word> Laboratories'
    labs = "ZZACME LABORATORIES"
    g = R.StudySurnames()
    g.payer_forms = frozenset({R.payer_form_key("zzacme", "vascular")})
    assert _redacted(_person(form, "Zzann", "Zzacme", mfr=labs), groups=g) == form
    assert _redacted(_person(form, "Zzann", "Zzacme", mfr=labs)) == "[PI] Vascular / XIENCE"  # not listed
    # a bare payer word on a row of the PI's NCT group (not the PI's own row) stays
    nct_row = _person("Zzacme registry", "Zzbob", "Zzelse", mfr=mfr, nct="NCT07654399")
    nct_pi = _person("Other text", "Zzann", "Zzacme", mfr="OTHER DEVICES INC", nct="NCT07654399")
    assert _redacted(nct_row, nct_pi) == "Zzacme registry"
    assert (
        _redacted(_person("Zzacme registry", "Zzbob", "Zzelse", nct="NCT07654399"), nct_pi) == "[PI] registry"
    )
    # twin consistency when the own row is cut: the twin rule cuts the group row's copy too
    twins = R.close_twins({"[PI] Heart Study": {"zzacme"}}, {"[PI] Heart Study", "Zzacme Heart Study"})
    assert twins == {"Zzacme Heart Study": "[PI] Heart Study"}
    # the validator allows ONLY listed forms, the payer's own next word included
    ok = frozenset({T.payer_form_key("zzacme", "vascular")})
    assert T.mask_payer_name(form, mfr, ok) == "| Vascular / XIENCE"
    assert T.mask_payer_name(form, mfr, frozenset()) == form
    assert T.mask_payer_name("Zzacme Heart Study", mfr, ok) == "Zzacme Heart Study"
    assert T.mask_payer_name("Zzacme registry", mfr, ok) == "Zzacme registry"
    assert R.payer_form_key("Zzacme", "Vascular") == T.payer_form_key("zzacme", "vascular")


def test_edge_cases_kept_on_purpose():
    """Over-redaction the sixth check accepts, pinned so it cannot change unnoticed: a possessive with no
    apostrophe ('Zzbells palsy' with a PI named Zzbell), capitals inside a non-English run ('ZZHARTFORD'
    with a PI named Zzhart), and 6+ letters inside a longer non-English word ('Zzsmithson')."""
    assert _redacted(_person("Zzbells palsy trial", "Zzann", "Zzbell")) == "[PI]s palsy trial"
    assert _redacted(_person("ZZHARTFORD HOSPITAL", "Zzann", "Zzhart")) == "[PI]FORD HOSPITAL"
    assert _redacted(_person("Zzsmithson trial", "Zzann", "Zzsmith")) == "[PI]son trial"


def test_twin_rule_reads_removed_words_at_the_letter_level():
    """Fifth check: the removed words were a \\w+ split of the text before and after, so 'UMMC_Zzsmith_DE'
    recorded 'ummc_zzsmith_de' and the twin rule never found the surname elsewhere. Now letter-level."""
    g = R.StudySurnames()
    r = _person("UMMC_Zzsmith_DE_Clinical_CT", "Zzann", "Zzsmith")
    g.add_row(r)
    p = R.parse_payment(r)
    text, _n, _f, gone = g.redact(p.study_name, p.study_text_key, p.nct)
    assert (text, gone) == ("UMMC_[PI]_DE_Clinical_CT", {"zzsmith"})
    twins = R.close_twins(
        {text: gone}, {text, "UMMC_Zzsmith2021_DE_Clinical_CT", "UMMC_Zzother_DE_Clinical_CT"}
    )
    assert twins == {"UMMC_Zzsmith2021_DE_Clinical_CT": "UMMC_[PI]2021_DE_Clinical_CT"}
    assert R.letter_words("NYUMZzsmithChest") >= {"nyum", "zzsmith", "chest"}
    raw = {"ummc_zzsmith_de_clinical_ct": {"Zzsmith"}}
    assert T.redaction_pairs([text, "UMMC_Zzsmith2021_DE_Clinical_CT"], raw) == [
        (text, "UMMC_Zzsmith2021_DE_Clinical_CT")
    ]
    assert T.level_words("UMMCZzsmithDE") >= {"ummc", "zzsmith", "de"}


def test_twin_rule_redacts_a_text_that_shows_what_a_tag_removed():
    """A text that matches a '[PI]' text except where the tag is, and still has a word that tag removed
    there (a nickname + surname written on rows that list other people), is redacted too; a twin with a
    different person's name is not (it reveals nothing about the tag)."""
    removed = {"MDA 2021 AT [PI]": {"zzlastx"}}
    texts = {"MDA 2021 AT [PI]", "MDA 2021 AT Zzron Zzlastx", "MDA 2021 AT Zzother", "Other"}
    assert R.close_twins(removed, texts) == {"MDA 2021 AT Zzron Zzlastx": "MDA 2021 AT [PI]"}
    # only up to the removed word: a protocol id after it stays (first full rebuild dropped it)
    assert R.close_twins(removed, {"MDA 2021 AT [PI]", "MDA 2021 AT Zzlastx C00237724"}) == {
        "MDA 2021 AT Zzlastx C00237724": "MDA 2021 AT [PI] C00237724"
    }
    raw = {"mda 2021 at zzlastx": {"Zzlastx"}, "mda 2021 at zzron zzlastx": {"Zzelse"}}
    assert T.redaction_pairs(["MDA 2021 AT [PI]", "MDA 2021 AT Zzron Zzlastx"], raw) == [
        ("MDA 2021 AT [PI]", "MDA 2021 AT Zzron Zzlastx")
    ]
    assert T.redaction_pairs(["MDA 2021 AT [PI]", "MDA 2021 AT Zzother", "Other"], raw) == []


def test_twin_rule_needs_a_word_outside_the_tags():
    """A study name that is only tags ('[PI]', '[investigator] - [PI]') has no twin: no text ties another
    study name to it, and its wildcard would match every short name (fourth rebuild: 8 studies named
    '[PI]' made 13 false pairs and would have cut whole titles). Both the transform rule and the
    validator's pair check skip it; an anchored text is still caught (the check can fail)."""
    texts = {"[PI]", "[investigator] - [PI]", "Zzlastx Pump Registry", "MDA AT [PI]", "MDA AT Zzlastx"}
    removed = {"[PI]": {"zzlastx"}, "[investigator] - [PI]": {"zzlastx"}}
    assert R.close_twins(removed, texts) == {}
    raw = {"zzlastx": {"Zzlastx"}, "mda at zzlastx": {"Zzlastx"}, "zzon - zzlastx": {"Zzlastx"}}
    assert T.redaction_pairs(sorted(texts - {"MDA AT [PI]"}), raw) == []
    assert R.close_twins({**removed, "MDA AT [PI]": {"zzlastx"}}, texts) == {"MDA AT Zzlastx": "MDA AT [PI]"}
    assert T.redaction_pairs(sorted(texts), raw) == [("MDA AT [PI]", "MDA AT Zzlastx")]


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
    # third round: a listed first name right before the surname goes with it; company words never do
    first = frozenset({"zzron"})
    raw_text = f"Registry Zzron {FAKE_LAST}, MD"
    assert T.redacted_matches("Registry [PI], MD", raw_text, rx, srx, first)
    assert not T.redacted_matches("Registry [PI], MD", raw_text, rx, srx)
    stop = frozenset({FAKE_LAST.casefold()})
    assert T.surname_regex([(FAKE_PI_FIRST, "", FAKE_LAST)], stop) is None
    # twin rule: a surname listed anywhere in the data (not this row's) is accepted under '[PI]'
    other = "Registry Zzlastx, MD"
    assert not T.redacted_matches("Registry [PI], MD", other, rx, srx)
    assert T.redacted_matches("Registry [PI], MD", other, rx, srx, any_surname=frozenset({"zzlastx"}))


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
            "study_text_surnames": {},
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
