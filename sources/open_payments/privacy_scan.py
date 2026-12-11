"""Whole-graph personal-data scan (validate.py step 4), one streaming pass over the N-Triples.

Adapted from the independent audit's op_audit.privacy_scan (eval/audit, PR #17), which found the 78
study names with an investigator's name that led to D24. Personal values come from raw_scan.scan()
(memory only). Only counts and subject IRIs are returned, never the values.

* NPIs: every 10-digit token anywhere in a line (IRIs included) is looked up in the raw NPI set. A token
  that is also the line's own CMS Record_ID (same 10-digit space) is counted separately, not as a hit.
* Full names ('first last', 'last, first' of every covered recipient / PI of a device row) and street
  addresses: case-folded word n-grams of every literal are looked up in the raw sets.
* Own row: every study name / label / record id, product name, mention label and product reportedName
  reachable from a payment is checked against THAT payment's own people (first [middle] last,
  last first, title [+ first or initial] + surname), so a full name inside longer text is caught too;
  study texts are also checked for any of that payment's own surnames (D24: they must read '[PI]'),
  company words (first word of a manufacturer / GPO name) excepted.
* Pairs: no study name with '[PI]' / '[investigator]' may have a twin study name that differs only by a
  listed surname where the tag is (the twin would show whose name was removed, D24 (b)).
* Any listed surname: no study name may keep a word that is the surname (word) of ANY recipient / PI on a
  device row, written like a name (initial capital; all capitals only in an all-capitals text), unless it
  is a stop word: company, teaching-hospital name / city, English or hand-kept word (D24 (c)).
* Merged studies: a name-keyed study node holds the payments of ONE original study name (case, spacing
  and punctuation aside); different studies that read alike after '[PI]' are different nodes (D28).
"""

from __future__ import annotations

import re
import time
from collections import Counter, defaultdict
from pathlib import Path

import record_trace as T  # noqa: N812

ID = "https://bmedesign.org/open-payments-kg/id/"
OP = "https://bmedesign.org/open-payments-kg/ns/"
CORE = "https://bmedesign.org/core/ns/"
LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
LINE = re.compile(r'^<([^>]*)>\s+<([^>]*)>\s+(?:<([^>]*)>|"((?:[^"\\]|\\.)*)")')
TEN = re.compile(r"(?<!\d)\d{10}(?!\d)")
RECORD_IRI = re.compile(r"/id/(?:payment|device-mention)/(\d+)")
KEY_PREFIX = re.compile(
    r"^[a-z]+-name:[^|]*\|"
)  # 'study-name:<manufacturer id>|' of a name-keyed node's record id
ESC = re.compile(r"\\(u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|.)")
SIMPLE = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "b": "\b", "f": "\f", "'": "'"}
HEX_KEY = re.compile(r"[0-9a-f]{16,64}")
STUDY_TEXT = {OP + "studyName", LABEL, CORE + "sourceRecordId"}
MENTION_TEXT = {OP + "productName", LABEL}
PRODUCT_TEXT = {OP + "reportedName", LABEL}


def unescape(lit: str) -> str:
    def f(m):
        x = m.group(1)
        return chr(int(x[1:], 16)) if x[0] in "uU" and len(x) > 1 else SIMPLE.get(x, x)

    return ESC.sub(f, lit) if "\\" in lit else lit


def _ngrams(text: str, n: int) -> set[str]:
    w = text.split()
    return {" ".join(w[i : i + k]) for k in range(1, n + 1) for i in range(len(w) - k + 1)}


def literal_grams(text: str, n: int) -> set[str]:
    """Case-folded word n-grams, with and without punctuation ('Last, First' and 'First Last')."""
    text = T.clean(text)
    g = (
        _ngrams(text, n)
        | _ngrams(re.sub(r"[^\w,&'.-]+", " ", text), n)
        | _ngrams(re.sub(r"[^\w]+", " ", text), n)
    )
    return {x.casefold() for x in g}


def scan(
    nt_files: list[Path],
    raw: dict,
    max_subjects: int = 50,
    stop: frozenset[str] = frozenset(),
    name_stop: frozenset[str] = frozenset(),
) -> dict:
    """stop: company words (a row's own surnames, D24 (b)); name_stop: every word a listed surname may
    still be in a study name as (D24 (c): company, teaching hospital / city, English, hand-kept)."""
    t0 = time.monotonic()
    npis = raw["npis"]
    sets = {"full_name": raw["full_names"], "street_address": raw["streets"]}
    top_n = min(max((len(v.split()) for vs in sets.values() for v in vs), default=1), 12)
    hits = {k: {"count": 0, "by_predicate": Counter(), "subjects": set()} for k in [*sets, "npi"]}
    npi_eq_record = 0
    memo: dict[str, tuple] = {}
    pay_rid: dict[str, str] = {}
    pay_study: dict[str, str] = {}
    men_pay: dict[str, str] = {}
    men_prod: dict[str, str] = {}
    texts: dict[str, list[str]] = defaultdict(list)  # study / mention / product IRI -> its free text
    study_names: dict[str, set[str]] = defaultdict(set)  # op:studyName text -> study IRIs
    names_of_study: dict[str, list[str]] = defaultdict(list)  # study IRI -> its op:studyName texts
    lines = lit_lines = 0

    def hit(k, s, p):
        h = hits[k]
        h["count"] += 1
        h["by_predicate"][p.rsplit("/", 1)[-1].rsplit("#", 1)[-1]] += 1
        if len(h["subjects"]) < max_subjects:
            h["subjects"].add(s)

    for f in nt_files:
        with open(f, encoding="utf-8", errors="replace") as fh:
            for ln in fh:
                lines += 1
                toks = {t for t in TEN.findall(ln) if t in npis} if npis else ()
                m = LINE.match(ln)
                if not m:
                    continue
                s, p, o_iri, o_lit = m.groups()
                if toks:
                    if (
                        toks
                        - set(RECORD_IRI.findall(ln))
                        - ({o_lit} if p == CORE + "sourceRecordId" else set())
                    ):
                        hit("npi", s, p)
                    else:
                        npi_eq_record += 1
                if o_iri is not None:
                    if p == OP + "forStudy":
                        pay_study[s] = o_iri
                    elif p == OP + "inPayment":
                        men_pay[s] = o_iri
                    elif p == OP + "ofProduct":
                        men_prod[s] = o_iri
                    continue
                lit_lines += 1
                text = unescape(o_lit)
                if p == CORE + "sourceRecordId" and s.startswith(ID + "payment/"):
                    pay_rid[text] = s
                if (
                    (s.startswith(ID + "study/") and p in STUDY_TEXT)
                    or (s.startswith(ID + "device-mention/") and p in MENTION_TEXT)
                    or (s.startswith(ID + "product/") and p in PRODUCT_TEXT)
                ):
                    # the fixed 'study-name:<id>|' prefix is not free text ('name' can be a surname word)
                    texts[s].append(KEY_PREFIX.sub("", text) if p == CORE + "sourceRecordId" else text)
                    if p == OP + "studyName":
                        study_names[text].add(s)
                        names_of_study[s].append(text)
                found = memo.get(o_lit)
                if found is None:
                    found = ()
                    if any(c.isalpha() for c in text):
                        g = literal_grams(text, top_n)
                        found = tuple(k for k, vs in sets.items() if not g.isdisjoint(vs))
                    if len(memo) < 3_000_000:
                        memo[o_lit] = found
                for k in found:
                    hit(k, s, p)
    # own row: each payment's own people vs every free text reachable from it
    mentions_of: dict[str, list[str]] = defaultdict(list)
    for mnt, pay in men_pay.items():
        mentions_of[pay].append(mnt)
    own = {"payments_checked": 0, "texts_checked": 0, "count": 0, "by_node": Counter(), "subjects": set()}
    # own-row surnames, independent of the transform's matcher: a plain case-insensitive substring of every
    # surname word of 4+ letters (3-letter words where they stand as a letter-level word), tags -> '|';
    # no stop list. Hits explained one by one by eye are listed by key (record_trace.explained_substrings).
    explained = T.explained_substrings()
    sur = {
        "study_texts_checked": 0,
        "count": 0,
        "payments_with_hits": 0,
        "hits": 0,
        "explained_hits": Counter(),
        "payer_form_texts": 0,
        "subjects": set(),
    }
    for rid, people in raw["people_by_record"].items():
        pay = pay_rid.get(rid)
        if pay is None:
            continue
        rx = T.person_regex(people)
        own_words = T.own_surname_words(p[2] for p in people)
        bad = False
        for t in texts.get(pay_study.get(pay), ()):
            if HEX_KEY.fullmatch(t):
                continue  # a name-keyed study's record id is a keyed hash (D28), not text
            sur["study_texts_checked"] += 1
            payer = raw.get("payer_by_record", {}).get(rid)
            v = T.mask_payer_name(t, payer)  # listed '<Company> <word>' forms only
            if v != t and (T.LETTER_RUN.findall((payer or "").casefold()) or [""])[0] in own_words:
                sur["payer_form_texts"] += (
                    1  # an own-row surname that is the payer's word, kept as the company
                )
            for w, run in T.own_surname_substrings(v, own_words) + T.own_surname_near(v, own_words):
                sur["hits"] += 1
                key = T.substring_key(w, run)
                if key in explained:
                    sur["explained_hits"][key] += 1
                else:
                    sur["count"] += 1
                    bad = True
                    if len(sur["subjects"]) < max_subjects:
                        sur["subjects"].add(pay_study[pay])
        sur["payments_with_hits"] += bad
        nodes = (
            [pay_study.get(pay)]
            + mentions_of.get(pay, [])
            + [men_prod.get(x) for x in mentions_of.get(pay, [])]
        )
        own["payments_checked"] += 1
        for node in {n for n in nodes if n}:
            for t in texts.get(node, ()):
                own["texts_checked"] += 1
                if T.names_person(t, rx):
                    own["count"] += 1
                    own["by_node"][node[len(ID) :].split("/", 1)[0]] += 1
                    if len(own["subjects"]) < max_subjects:
                        own["subjects"].add(node)
    pairs = T.redaction_pairs(study_names, raw["study_text_surnames"], stop)
    twin_iris = sorted({i for _t, twin in pairs for i in study_names[twin]})
    # D24 (c): no study name keeps a word that is ANY listed surname written like a name (stop words aside)
    surnames = raw.get("surname_words", frozenset())
    anyn = {
        "study_names_checked": 0,
        "count": 0,
        "subjects": set(),
        "kept_as_stop_words": 0,
        "one_word_names_kept": 0,
        "degree_or_title_names": 0,
    }
    first_names, english = raw.get("first_name_words", frozenset()), T.english_set()
    for text, iris in study_names.items():
        anyn["study_names_checked"] += 1
        if T.degree_names(
            text, first_names, english
        ):  # a full name before 'MD', after 'Dr.' / a role label, or listed by hash
            anyn["degree_or_title_names"] += 1
            anyn["count"] += 1
            anyn["subjects"].update(sorted(iris)[: max(0, max_subjects - len(anyn["subjects"]))])
            continue
        if T.lone_word(text) is not None:
            # one-word rule: never cut to nothing; the own-row surname check above still covers it
            if T.listed_surnames_in(text, surnames, name_stop):
                anyn["one_word_names_kept"] += 1
            continue
        if T.listed_surnames_in(text, surnames, name_stop):
            anyn["count"] += 1
            anyn["subjects"].update(sorted(iris)[: max(0, max_subjects - len(anyn["subjects"]))])
        elif T.listed_surnames_in(text, surnames, frozenset()):
            anyn["kept_as_stop_words"] += 1  # informational: texts whose only such words are stop words
    # D28: a name-keyed study node holds payments of ONE original study name (case / spacing / punctuation)
    node_names: dict[str, set[str]] = defaultdict(set)
    for rid, norm in raw.get("study_original_by_record", {}).items():
        st = pay_study.get(pay_rid.get(rid, ""))
        if st and st.startswith(ID + "study/name/"):
            node_names[st].add(norm)
    merged = sorted(n for n, v in node_names.items() if len(v) > 1)
    out = {
        "lines": lines,
        "literal_lines": lit_lines,
        "distinct_values": {"npi": len(npis), **{k: len(v) for k, v in sets.items()}},
        "npi_equal_to_record_id": npi_eq_record,
        "hits": {
            k: {
                "count": h["count"],
                "by_predicate": dict(h["by_predicate"]),
                "subjects": sorted(h["subjects"]),
            }
            for k, h in hits.items()
        },
        "own_row_names": {
            **{k: own[k] for k in ("payments_checked", "texts_checked", "count")},
            "by_node": dict(own["by_node"]),
            "subjects": sorted(own["subjects"]),
        },
        "own_row_surnames_in_study_names": {**sur, "subjects": sorted(sur["subjects"])},
        "redacted_unredacted_study_name_pairs": {
            "study_names_checked": len(study_names),
            "with_tag": sum(1 for t in study_names if "[PI]" in t or "[investigator]" in t),
            "company_words_never_redacted": len(stop),
            "count": len(pairs),
            "subjects": twin_iris[:max_subjects],
        },
        "any_listed_surname_in_study_names": {
            **{k: v for k, v in anyn.items() if k != "subjects"},
            "surname_words": len(surnames),
            "stop_words": len(name_stop),
            "subjects": sorted(anyn["subjects"]),
        },
        "name_keyed_studies_merging_names": {
            "nodes_checked": len(node_names),
            "payments_checked": sum(1 for r in raw.get("study_original_by_record", {}) if r in pay_rid),
            "count": len(merged),
            "subjects": merged[:max_subjects],
        },
        "seconds": round(time.monotonic() - t0, 1),
    }
    out["ok"] = (
        out["own_row_names"]["count"] == 0
        and sur["count"] == 0
        and not pairs
        and anyn["count"] == 0
        and not merged
        and all(h["count"] == 0 for h in out["hits"].values())
    )
    return out
