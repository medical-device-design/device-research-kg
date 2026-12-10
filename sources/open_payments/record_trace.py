"""Record-level trace: raw CMS row -> built graph, field by field.

A seeded random sample of raw device rows, stratified by program year and PDI status, is read with the
plain ``csv`` module. Every expected value is re-derived here from the written rules in DECISIONS.md;
nothing is imported from records.py / transform.py. Each kept field is then compared with the graph
through SPARQL, typed: amount (exact decimal, so to the cent), dates, year, manufacturer, teaching
hospital, study / NCT, every device mention (type, name, category, covered flag, reported PDI, PDI
status, normalised DI or quarantine, product node) and provenance. The row's personal values (NPIs,
names, street addresses, the free-text research context) are looked up as literals in the WHOLE graph
and must be absent.

Used by validate.py (step 3, on every build) and runnable on its own against a SPARQL endpoint:
    python record_trace.py --raw-dir <raw/run-id> --endpoint http://localhost:3040/open_payments/sparql
"""

from __future__ import annotations

import argparse
import csv
import functools
import gzip
import hashlib
import json
import random
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

ID = "https://bmedesign.org/open-payments-kg/id/"
OP = "https://bmedesign.org/open-payments-kg/ns/"
CORE = "https://bmedesign.org/core/ns/"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
XSD = "http://www.w3.org/2001/XMLSchema#"
SLOTS = range(1, 6)
DEVICE_TYPES = {"device", "medical supply"}
# D9: reported names that do not identify a product
PLACEHOLDERS = re.compile(
    r"^(clinical trial product(_ic)?|product in development|investigational (device|product)|"
    r"n/?a|none|unknown|other|tbd|not applicable|device|medical device)$",
    re.I,
)
STATUS_PRIORITY = [  # a row's stratum = its "most interesting" mention
    "excel_mangled",
    "bad_check_digit",
    "invalid",
    "non_gs1",
    "gtin_padded",
    "missing",
    "gtin14",
]
NAME_CAP = 20  # transform keeps at most 20 name variants per study / product (D11)
REDACTED = "[investigator]"  # D24: a row's own recipient / PI names are replaced by this in free text
SURNAME_TAG = "[PI]"  # D24: a row's own recipient / PI surname left in a study name is replaced by this
TITLE = r"(?:dr|doctor|prof|professor)"
# D24 restated: surname words of 3+ letters that are not name particles are redacted on their own
SURNAME_MIN = 3
PARTICLES = {"van", "von", "der", "den", "del", "dela", "las", "los", "san", "das", "dos", "ter"}
COMPANY_MIN = 3  # D24 restated: the first word (3+ letters) of a manufacturer / GPO name is never redacted
MFR_NAME = "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name"
PEOPLE = [("Covered_Recipient", "")] + [(f"Principal_Investigator_{i}", "_") for i in SLOTS]
# strong identifiers: must not occur as a literal ANYWHERE in the graph
PERSONAL_GLOBAL = (
    ["Covered_Recipient_NPI"]
    + [f"Principal_Investigator_{i}_NPI" for i in SLOTS]
    + [f"Recipient_Primary_Business_Street_Address_Line{i}" for i in (1, 2)]
    + [f"Principal_Investigator_{i}_Business_Street_Address_Line{j}" for i in SLOTS for j in (1, 2)]
    + ["Context_of_Research"]
)
# weak alone (a surname can also be a product name): must not occur among the row's OWN literals
PERSONAL_LOCAL = (
    [
        "Noncovered_Recipient_Entity_Name",
        "Covered_Recipient_Profile_ID",
        "Recipient_City",
        "Recipient_Zip_Code",
    ]
    + [f"Principal_Investigator_{i}_Profile_ID" for i in SLOTS]
    + [f"Covered_Recipient_{k}_Name" for k in ("First", "Middle", "Last")]
    + [f"Principal_Investigator_{i}_{k}_Name" for i in SLOTS for k in ("First", "Middle", "Last")]
)


# ----------------------------------------------------------------- independent rules
def clean(v: str | None) -> str:
    return re.sub(r"\s+", " ", v or "").strip()


def gs1_ok(d14: str) -> bool:
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(d14[:13]))
    return (10 - total % 10) % 10 == int(d14[13])


def npi_shaped(v: str) -> bool:
    if not re.fullmatch(r"[12]\d{9}", v):
        return False
    digits = [int(c) for c in "80840" + v[:9]]
    t = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 0:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        t += d
    return (10 - t % 10) % 10 == int(v[9])


def pdi_status(raw: str) -> tuple[str, str | None]:
    """D6-D8, written out again: (status, identifier looked up in GUDID or None)."""
    s = raw.strip()
    if not s:
        return "missing", None
    if re.fullmatch(r"\d+(\.\d+)?[eE][+-]?\d+", s) or re.fullmatch(r"\d+\.\d+", s):
        return "excel_mangled", None
    if s.isdigit():
        if len(s) not in (8, 12, 13, 14):
            return "invalid", None
        d14 = s.rjust(14, "0")
        if not gs1_ok(d14):
            return "bad_check_digit", None
        return ("gtin14" if len(s) == 14 else "gtin_padded"), d14
    u = s.upper().lstrip("+")
    if re.fullmatch(r"[A-Z0-9][A-Z0-9./-]{5,23}", u) and re.search(r"[A-Z]", u) and re.search(r"\d", u):
        return "non_gs1", u
    return "invalid", None


def yn(v: str) -> bool | None:
    v = v.strip().lower()
    return True if v == "yes" else False if v == "no" else None


def iso_date(v: str) -> str | None:
    v = v.strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(v[:10] if fmt == "%Y-%m-%d" else v, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def nct_of(v: str) -> str | None:
    n = re.sub(r"\s+", "", v).upper()
    return n if re.fullmatch(r"NCT\d{8}", n) else None


def norm_words(s: str) -> str:
    """Case-folded words only ('Smith, John A.' -> 'smith john a')."""
    return " ".join(re.sub(r"[^\w]+", " ", s or "").casefold().split())


def row_people(row: dict) -> list[tuple[str, str, str]]:
    out = []
    for pre, _ in PEOPLE:
        first, mid, last = (clean(row.get(f"{pre}_{k}_Name")) for k in ("First", "Middle", "Last"))
        if len(first) >= 2 and len(last) >= 2:
            out.append((first, mid, last))
    return out


def person_regex(people: list[tuple[str, str, str]]) -> re.Pattern | None:
    """Over norm_words() text: 'first [one word] last', 'last first [one word]', 'title [up to two
    words] last'."""
    alts = []
    for first, _mid, last in people:
        f, la = re.escape(norm_words(first)), re.escape(norm_words(last))
        alts += [rf"{f}(?: \w+)? {la}", rf"{la} {f}(?: \w+)?", rf"{TITLE} (?:\w+ ){{0,2}}{la}"]
    return re.compile(r"(?<!\w)(?:" + "|".join(alts) + r")(?!\w)") if alts else None


def names_person(text: str | None, rx: re.Pattern | None) -> bool:
    return bool(text and rx and rx.search(norm_words(text)))


def company_words(names) -> frozenset[str]:
    """First word (COMPANY_MIN+ letters, case-folded) of each manufacturer / GPO name: never a '[PI]'."""
    return frozenset(ws[0] for n in names if (ws := norm_words(n).split()) and len(ws[0]) >= COMPANY_MIN)


def surname_regex(people, stop: frozenset[str] = frozenset()) -> re.Pattern | None:
    """Over norm_words() text: a whole surname (also written without spaces, 'delacruz'), or one of its words
    of SURNAME_MIN+ letters that is not a particle nor a word in ``stop`` (what a '[PI]' may stand for, D24).
    Own-row and group surnames are built with no stop list: they always go."""
    alts = set()
    for _first, _mid, last in people:
        words = norm_words(last).split()
        if len(words) > 1:
            alts.add(re.escape(" ".join(words)))
            alts.add(re.escape("".join(words)))
        alts.update(
            re.escape(w) for w in words if len(w) >= SURNAME_MIN and w not in PARTICLES and w not in stop
        )
    return (
        re.compile(r"(?<!\w)(?:" + "|".join(sorted(alts, key=len, reverse=True)) + r")(?!\w)")
        if alts
        else None
    )


def payer_name_words(payer: str | None) -> frozenset[str]:
    """Sixth check restated: the paying company's name words (COMPANY_MIN+ letters, case-folded)."""
    return frozenset(w for w in LETTER_RUN.findall((payer or "").casefold()) if len(w) >= COMPANY_MIN)


def payer_form_key(word: str, nxt: str) -> str:
    """Key of an allowed company-name form (wordlists/payer_name_forms_ok.txt): sha256('<w>|<w> <next>')[:16]
    of the payer's first name word and the word written right after it, case-folded. No name written."""
    return hashlib.sha256(f"{word}|{word} {nxt}".casefold().encode()).hexdigest()[:16]


@functools.lru_cache(maxsize=1)
def payer_forms_ok() -> frozenset[str]:
    """Keys of the '<payer word> <next word>' forms checked by eye as a company name (sixth check, D24)."""
    f = DATA / "payer_name_forms_ok.txt"
    if not f.exists():
        return frozenset()
    return frozenset(
        x.split("\t", 1)[0].strip()
        for x in f.read_text(encoding="utf-8").splitlines()
        if x.strip() and not x.lstrip().startswith("#")
    )


def mask_payer_name(text: str | None, payer: str | None, listed: frozenset[str] | None = None) -> str | None:
    """Sixth check, narrow allowance: the row's payer's first name word, where the text writes it followed
    by a word that makes a LISTED company-name form ('<Word> Vascular', key in payer_name_forms_ok.txt), is
    replaced by '|' (the company, never a person). A bare payer word, or one followed by any unlisted word,
    is left for the own-row checks."""
    ws = LETTER_RUN.findall((payer or "").casefold())
    if not text or not ws or len(ws[0]) < COMPANY_MIN:
        return text
    ok = payer_forms_ok() if listed is None else listed

    def rep(m: re.Match) -> str:
        return "|" + m.group(0)[len(m.group(1)) :] if payer_form_key(ws[0], m.group(2)) in ok else m.group(0)

    return re.sub(rf"(?i)(?<![^\W\d_])({re.escape(ws[0])})[\s\-/]+([^\W\d_]+)", rep, text)


def names_surname(text: str | None, srx: re.Pattern | None) -> bool:
    return bool(text and srx and srx.search(norm_words(text)))


def _surname_group(
    g: str,
    srx: re.Pattern | None,
    first_names,
    stop,
    any_surname: frozenset[str] = frozenset(),
    near_words: frozenset[str] = frozenset(),
) -> bool:
    """What one '[PI]' replaced: a surname of the row's text / NCT group (srx), optionally preceded by
    listed first names (D24); or - the twin rule - a surname listed anywhere in the data (any_surname:
    whole normalised surnames and their words) that another '[PI]' text removed."""
    words = norm_words(g).split()
    while len(words) > 1 and words[0] in first_names and words[0] not in stop:
        words = words[1:]
    rest = " ".join(words)
    near = " " not in rest and any(len(w) >= OWN_FUZZY_MIN and _one_edit(rest, w) for w in near_words)
    return bool((srx and srx.fullmatch(rest)) or (rest in any_surname and rest not in stop) or near)


def redacted_matches(
    graph: str | None,
    raw: str | None,
    rx: re.Pattern | None,
    srx: re.Pattern | None = None,
    first_names: frozenset[str] | set[str] = frozenset(),
    stop: frozenset[str] = frozenset(),
    any_surname: frozenset[str] = frozenset(),
    near_words: frozenset[str] = frozenset(),
    degree_runs: frozenset[str] = frozenset(),
) -> bool:
    """The graph's free text equals the raw text with these people (and only them) replaced: full names
    by '[investigator]', and - in study names (srx given) - surnames, with any listed first name right
    before them, by '[PI]'; no full name (nor, with srx, surname) of them is left. Sixth check: a '[PI]' may
    also stand for a word one edit away from a group surname word (near_words), an '[investigator]' for
    a full name before a degree / after 'Dr.' (degree_runs, from degree_names on the raw text)."""
    if graph is None or raw is None:
        return graph == raw
    if names_person(graph, rx) or names_surname(graph, srx):
        return False
    tags = [REDACTED] + ([SURNAME_TAG] if srx else [])
    parts = re.split("(" + "|".join(re.escape(t) for t in tags) + ")", graph)
    if len(parts) == 1:
        return graph == raw
    pat = "".join("(.+?)" if i % 2 else re.escape(x) for i, x in enumerate(parts))
    m = re.fullmatch(pat, raw)
    if not m:
        return False
    for t, g in zip(parts[1::2], m.groups(), strict=True):
        if t == REDACTED:
            if " ".join(g.replace(",", " ").split()) not in degree_runs and (
                rx is None or not rx.fullmatch(norm_words(g))
            ):
                return False
        elif srx is None or not _surname_group(g, srx, first_names, stop, any_surname, near_words):
            return False
    return True


def redaction_pairs(texts, raw_groups: dict[str, set[str]], stop: frozenset[str] = frozenset()):
    """(redacted text, twin) pairs, D24 (b). For a study text T with '[PI]', the words its tags removed are
    found in the raw data: each raw study text R that T's tags (read as wildcards) turn into, where the
    filled-in part holds a surname listed on R's rows or its NCT's rows (raw_groups, study_text_key ->
    surnames). A twin is any OTHER study text that T's wildcards also match and that still has one of
    those removed words where the tag is: it shows whose name the tag hides. Case-folded, spaces
    collapsed. (Twins holding a different person's surname are not pairs: they reveal nothing about T.)
    A text with no word outside its tags ('[PI]') has no twins: no context ties another text to it
    (the transform's twin rule skips it too)."""
    norm: dict[str, str] = {}
    for t in texts:
        norm.setdefault(" ".join((t or "").casefold().split()), t)
    out = []
    for u, orig in sorted(norm.items()):
        if "[pi]" not in u:
            continue
        bits = re.split(r"(\[pi\]|\[investigator\])", u)
        if not any(re.search(r"\w", x) for x in bits[::2]):  # only tags: nothing ties a twin to it
            continue
        # '[pi]' -> a name; '[investigator]' -> itself (other study names) or a full name (raw texts)
        rx = re.compile(
            "".join(
                r"([^\[\]]{1,80}?)"
                if b == "[pi]"
                else r"(\[investigator\]|[^\[\]]{1,80}?)"
                if b == "[investigator]"
                else re.escape(b)
                for b in bits
            )
        )
        pi_groups = [
            i for i, b in enumerate(x for x in bits if x in ("[pi]", "[investigator]")) if b == "[pi]"
        ]
        lit = max(bits[::2], key=len)
        gone: set[str] = set()
        for r_text, names in raw_groups.items():
            if lit and lit not in r_text:
                continue
            m = rx.fullmatch(r_text)
            if m:
                listed = set(own_surname_words(names)) - stop
                gone |= {w for g in m.groups() for w in level_words(g)} & listed
        if not gone:
            continue
        for v, twin in norm.items():
            if v == u or (lit and lit not in v):
                continue
            m = rx.fullmatch(v)
            if m and any(level_words(m.group(i + 1)) & gone for i in pi_groups):
                out.append((orig, twin))
    return out


def level_words(s: str | None) -> set[str]:
    """Case-folded letter-level words: letter runs ('_' and digits split them) and their camelCase parts
    ('UMMCSmithDE' -> ummcsmithde, ummc, smith, de). The twin check reads removed words at this level
    (a \\w+ split read 'smith2021' or 'ummc_smith_de' as one word and never matched the surname)."""
    out = set()
    for m in LETTER_RUN.finditer(s or ""):
        run = m.group(0)
        out.add(run.casefold())
        cut = (
            [0]
            + [
                k
                for k in range(1, len(run))
                if run[k].isupper() and (run[k - 1].islower() or (k + 1 < len(run) and run[k + 1].islower()))
            ]
            + [len(run)]
        )
        out.update(run[a:b].casefold() for a, b in zip(cut, cut[1:], strict=False))
    return out


def expected(row: dict) -> dict:
    """Everything the graph must say about one raw row (only device rows reach here)."""
    rid = row["Record_ID"].strip()
    mentions = []
    for i in SLOTS:
        t = clean(row.get(f"Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_{i}"))
        if t.lower() not in DEVICE_TYPES:
            continue
        raw_pdi = (row.get(f"Associated_Device_or_Medical_Supply_PDI_{i}") or "").strip()
        status, di = pdi_status(raw_pdi)
        name = clean(row.get(f"Name_of_Drug_or_Biological_or_Device_or_Medical_Supply_{i}"))
        if npi_shaped(name):
            name = ""
        cov = clean(row.get(f"Covered_or_Noncovered_Indicator_{i}")).lower()
        mentions.append(
            {
                "iri": f"{ID}device-mention/{rid}/{i}",
                "slot": i,
                "type": "Device" if t.lower() == "device" else "Medical Supply",
                "name": name or None,
                "category": clean(row.get(f"Product_Category_or_Therapeutic_Area_{i}")).upper() or None,
                "covered": True if cov == "covered" else False if cov == "non-covered" else None,
                "pdi_raw": raw_pdi or None,
                "status": status,
                "di": di,
                "product": "di" if di else (None if (not name or PLACEHOLDERS.match(name)) else "name"),
            }
        )
    study = clean(row.get("Name_of_Study"))
    if npi_shaped(study):
        study = ""
    nct_raw = clean(row.get("ClinicalTrials_Gov_Identifier"))
    amount = row["Total_Amount_of_Payment_USDollars"].strip()
    return {
        "iri": f"{ID}payment/{rid}",
        "record_id": rid,
        "year": row["Program_Year"].strip(),
        "amount": Decimal(amount) if amount else None,
        "date": iso_date(row.get("Date_of_Payment") or ""),
        "publication_date": iso_date(row.get("Payment_Publication_Date") or ""),
        "form": clean(row.get("Form_of_Payment_or_Transfer_of_Value")) or None,
        "preclinical": yn(row.get("Preclinical_Research_Indicator") or ""),
        "related": yn(row.get("Related_Product_Indicator") or ""),
        "disputed": yn(row.get("Dispute_Status_for_Publication") or ""),
        "change_type": clean(row.get("Change_Type")) or None,
        "recipient_category": clean(row.get("Covered_Recipient_Type")) or None,
        "manufacturer": clean(row.get("Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID")),
        "ccn": clean(row.get("Teaching_Hospital_CCN")) or None,
        "hospital_id": clean(row.get("Teaching_Hospital_ID")) or None,
        "people": person_regex(row_people(row)),  # memory only
        "surnames": surname_regex(row_people(row)),  # memory only
        "nct": nct_of(nct_raw),
        "nct_raw": nct_raw or None,
        "study": study or None,
        "mentions": mentions,
    }


def row_stratum(row: dict) -> str | None:
    """PDI status class of the row (None = not a device row)."""
    st = set()
    for i in SLOTS:
        t = clean(row.get(f"Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_{i}")).lower()
        if t in DEVICE_TYPES:
            st.add(pdi_status(row.get(f"Associated_Device_or_Medical_Supply_PDI_{i}") or "")[0])
    return next((s for s in STATUS_PRIORITY if s in st), None)


# ----------------------------------------------------------------- D24 (c) and D28 restated
DATA = Path(__file__).resolve().parent / "wordlists"
LETTER_RUN = re.compile(r"[^\W\d_]+")


def original_study_norm(text: str | None) -> str:
    """D28 restated: a study's original name with case, spacing and punctuation ignored ('' if none)."""
    t = clean(text)
    return "" if not t or npi_shaped(t) else " ".join(re.sub(r"[\W_]+", " ", t).casefold().split())


CODE_NAME_RE = re.compile(r"\S*[a-z][A-Z]\S*(?:CT|MR|CR|AT|AX|PET)")  # no spaces, a case step, a modality


def lone_word(text: str | None) -> str | None:
    """D24 (c) one-word rule restated: a study name with no tag and exactly one word (letter run) is kept by
    the any-listed-surname rule; returns that word case-folded (None otherwise). Only a surname of the
    payment's own people may not be that word (privacy_scan, own-row surname check). A code-like name
    ('MGH<Surname>CardioClinicalMR', CODE_NAME_RE) is not one word: its camelCase parts are read by (c)."""
    if not text or "[" in text or CODE_NAME_RE.fullmatch(text):
        return None
    words = LETTER_RUN.findall(text)
    return words[0].casefold() if len(words) == 1 else None


def surname_words(last_names) -> frozenset[str]:
    """Every word (SURNAME_MIN+ letters, no particle) of the given surnames, case-folded."""
    return frozenset(
        w for x in last_names for w in LETTER_RUN.findall((x or "").casefold()) if len(w) >= SURNAME_MIN
    ) - frozenset(PARTICLES)


@functools.lru_cache(maxsize=1)
def english_set() -> frozenset[str]:
    """The English word list (wordlists/english_words.txt.gz), lower case."""
    with gzip.open(DATA / "english_words.txt.gz", "rt", encoding="utf-8") as fh:
        return frozenset(x.strip() for x in fh if x.strip())


DEGREE_FORMS = ("MD", "M.D.", "DO", "PhD", "RN")
LOWER_PARTICLES = ("de", "la", "del", "della", "der", "den", "van", "von", "da", "di", "du", "le", "dos")


def _cap_or_particle(tok: str) -> str:
    """'W' a capitalised word (each '-' / "'" part Title case), a word in capitals or an initial ('J', 'J.');
    'P' a lower-case name particle; '' anything else (restated with str methods, not the transform's regex)."""
    if tok in LOWER_PARTICLES:
        return "P"
    core = tok[:-1] if tok.endswith(".") and len(tok) == 2 else tok
    if len(core) == 1:
        return "W" if core.isalpha() and core.isupper() else ""
    if core.isalpha() and core.isupper():
        return "W"
    parts = core.replace("'", "-").split("-")
    if not all(parts) or not all(x.isalpha() for x in parts):
        return ""
    head_ok = _title_part(parts[0]) or (len(parts) > 1 and len(parts[0]) == 1 and parts[0].isupper())
    return "W" if head_ok and all(_title_part(x) for x in parts[1:]) else ""


def _title_part(x: str) -> bool:
    """'Smith' or two such joined ('McDonald'): an upper-case letter, then lower case, at most one more step."""
    ups = [k for k, c in enumerate(x) if c.isupper()]
    if not ups or ups[0] != 0 or len(ups) > 2:
        return False
    cuts = ups + [len(x)]
    return all(b - a >= 2 and x[a + 1 : b].islower() for a, b in zip(cuts, cuts[1:], strict=False))


def _person_like(words: list[str], first_names, english) -> bool:
    if not words or _cap_or_particle(words[0]) != "W" or _cap_or_particle(words[-1]) != "W":
        return False
    head = words[0].rstrip(".").lower()
    return len(head) == 1 or head in first_names or head not in english


ROLE_NAMES = (
    "professional",
    "physician",
    "investigator",
    "pi",
    "recipient",
    "surgeon",
    "doctor",
    "researcher",
    "provider",
    "clinician",
)


def _caps_2_4(w: str) -> bool:
    return w.isalpha() and w.isupper() and 2 <= len(w) <= 4


def _names_from(words: list[str], first_names, english, two: bool = False, strict: bool = False) -> list[str]:
    """The name at the start of ``words`` (after 'Dr.' or a role label), restated with str methods: up to 4
    tokens, ending at one with ',' or a possessive 's'; trailing particles and English words that are no
    listed first name dropped; kept when it looks like a person. ``two``: '<name> and <name>' ('Drs.')."""
    after: list[str] = []
    used = 0
    for t in words[:4]:
        used += 1
        last = t.endswith(",")
        t = t.rstrip(",;:")
        for end in ("'s", "\u2019s"):
            if t.endswith(end):
                t, last = t[: -len(end)], True
        if not _cap_or_particle(t):
            used -= 1
            break
        after.append(t)
        if last:
            break
    if strict and after:
        lead = after[0].rstrip(".").lower()
        if len(lead) != 1 and lead not in first_names:
            plain = [x for x in after if _cap_or_particle(x) == "W" and x.lower() in english]
            if plain:
                after = after[: after.index(plain[0])]
        after = after[:3]
    while after and (
        _cap_or_particle(after[-1]) == "P"
        or (after[-1].lower() in english and after[-1].lower() not in first_names)
    ):
        after.pop()
    found: list[str] = []
    if after and (
        _person_like(after, first_names, english)
        or any(_cap_or_particle(x) == "W" and x.lower() not in english for x in after)
    ):
        found.append(" ".join(after))
    if two and found and used < len(words) and words[used] in ("and", "&"):
        found += _names_from(words[used + 1 :], first_names, english)
    return found


def _role_label_values(text: str) -> list[str]:
    """Text after each '=' / ':' whose label (the 1-4 words before it) ends in a role word ('Professional =',
    'Covered Recipient Physician Name =', 'PI:')."""
    out = []
    for pos, ch in enumerate(text):
        if ch not in "=:":
            continue
        label = [w.strip(".,;()").lower() for w in text[:pos].split()[-4:]]
        if not label or "[" in text[max(0, pos - 4) : pos]:
            continue
        last = label[-1][:-1] if label[-1].endswith("s") and label[-1][:-1] in ROLE_NAMES else label[-1]
        if last in ROLE_NAMES or "recipient" in label:
            out.append(text[pos + 1 :])
    return out


@functools.lru_cache(maxsize=1)
def listed_name_keys() -> frozenset[str]:
    """Keys of the hand-kept names (wordlists/names_redacted_by_hash.txt), read here on their own."""
    f = DATA / "names_redacted_by_hash.txt"
    if not f.exists():
        return frozenset()
    return frozenset(
        x.split("\t", 1)[0].strip()
        for x in f.read_text(encoding="utf-8").splitlines()
        if x.strip() and not x.lstrip().startswith("#")
    )


def _letter_runs(text: str) -> list[str]:
    runs, cur = [], []
    for ch in text:
        if ch.isalpha():
            cur.append(ch)
        elif cur:
            runs.append("".join(cur))
            cur = []
    if cur:
        runs.append("".join(cur))
    return runs


def listed_names_in(text: str | None, keys: frozenset[str]) -> list[str]:
    """2-3 consecutive letter runs whose key (sha256 of the case-folded runs joined by one space, 16 hex) is
    on the hand-kept list (memory only)."""
    runs = _letter_runs(text or "")
    found = []
    for n in (2, 3):
        for i in range(len(runs) - n + 1):
            words = " ".join(runs[i : i + n])
            if hashlib.sha256(words.casefold().encode()).hexdigest()[:16] in keys:
                found.append(words)
    return found


def degree_names(text: str | None, first_names, english, keys: frozenset[str] | None = None) -> list[str]:
    """Sixth / seventh checks restated independently: full names (listed or not) a study name keeps
    * right before a degree ('MD', 'M.D.', 'DO', 'PhD', 'RN'): 2-3 capitalised words, any start, the longest
      that looks like a person; a 'Last, First' form counts; before DO / RN only after a name-like word and
      never starting with an all-capitals word of 2-4 letters ('TAVR PCI DO NOT');
    * after 'Dr.' / 'Drs.' (also glued, 'Dr.Zzlast'; 'Drs. X and Y' both) or a CMS-style role label
      ('Professional =', 'PI:'): _names_from;
    * a hand-kept name by hash (listed_names_in).
    A word 'looks like a person' first when it is a listed first name, an initial or no English word. Returns
    the names, words joined by one space (memory only)."""
    words: list[str] = []
    for w in (text or "").split():
        for pre in ("Drs.", "Dr."):  # the period makes it a title in any case ('DR.ZZSMITH')
            if w[: len(pre)].lower() == pre.lower() and len(w) > len(pre) and w[len(pre)].isupper():
                words += [pre, w[len(pre) :]]
                break
        else:
            words.append(w)
    found: list[str] = []
    for i, w in enumerate(words):
        form = w.rstrip(",;:)")
        if form in DEGREE_FORMS:
            weak = form in ("DO", "RN")
            if weak:
                prev = words[i - 1].rstrip(",") if i else ""
                if not prev or _caps_2_4(prev) or _cap_or_particle(prev) != "W":
                    continue
            tail: list[str] = []
            for back in range(1, 6):
                if i - back < 0:
                    break
                t = words[i - back]
                comma_before = back > 1 and t.endswith(",")
                if back == 1 and t.endswith(","):
                    t = t[:-1]
                if comma_before:
                    t = t[:-1]
                if not _cap_or_particle(t):
                    break
                tail = [t] + tail
                if comma_before:
                    break
            for start in range(len(tail)):
                cand = tail[start:]
                if weak and _caps_2_4(cand[0]):
                    continue
                caps = [x for x in cand if _cap_or_particle(x) == "W"]
                if 2 <= len(caps) <= 3 and _person_like(cand, first_names, english):
                    found.append(" ".join(cand))
                    break
        elif w in ("Dr", "Drs") or w.lower() in ("dr.", "drs."):
            found += _names_from(words[i + 1 :], first_names, english, two=w.lower().startswith("drs"))
    for rest in _role_label_values(text or ""):
        found += _names_from(rest.split(), first_names, english, strict=True)
    found += listed_names_in(text, listed_name_keys() if keys is None else keys)
    return found


def name_stop_words(company_names, place_names) -> frozenset[str]:
    """D24 (c) restated: company first words, every word of teaching-hospital names / cities, the English
    list and the hand-kept list (wordlists/) - the words a listed surname may still be in a study name."""
    english = english_set()
    kept = {
        x.strip().casefold()
        for x in (DATA / "name_stop_words.txt").read_text(encoding="utf-8").splitlines()
        if x.strip() and not x.lstrip().startswith("#")
    }
    places = {
        w for n in place_names for w in LETTER_RUN.findall((n or "").casefold()) if len(w) >= SURNAME_MIN
    }
    return company_words(company_names) | frozenset(english | kept | places)


def listed_surnames_in(text: str | None, surnames: frozenset[str], stop: frozenset[str]) -> list[str]:
    """D24 (c) restated: words of a study name that are a listed surname word written like a name
    (initial capital; all capitals only in a text that is >= 80% capitals) and not a stop word."""
    if not text:
        return []
    letters = [c for c in text if c.isalpha()]
    caps_text = bool(letters) and sum(c.isupper() for c in letters) >= 0.8 * len(letters)
    out = []
    for m in LETTER_RUN.finditer(text):
        tok, w = m.group(0), m.group(0).casefold()
        if text[max(m.start() - 1, 0) : m.start()] == "[" and text[m.end() : m.end() + 1] == "]":
            continue  # the tag itself
        if len(w) >= SURNAME_MIN and w in surnames and w not in stop:
            if caps_text if tok.isupper() else tok[0].isupper():
                out.append(w)
        elif (
            tok.endswith("s")
            and tok[:-1].casefold() in surnames
            and tok[:-1].casefold() not in stop
            and tok[0].isupper()
            and len(tok) > SURNAME_MIN
            and re.search(r"(?i)(?:^|[^a-z])(?:dr|drs|prof)\.?\s+$", text[: m.start()])
        ):
            out.append(tok[:-1].casefold())  # 'Dr. <surname>s': a possessive with no apostrophe
    # a code-like name (no spaces, a lower -> upper step, ends in a modality: 'MGH<Surname>CardioClinicalMR'):
    # its Title-case camelCase parts of 4+ letters are words too
    if CODE_NAME_RE.fullmatch(text):
        for part in re.findall(r"[A-Z][a-z]{3,}", text):
            w = part.casefold()
            if w in surnames and w not in stop and w not in out:
                out.append(w)
    return out


OWN_SUBSTRING_MIN = 4  # own-row surname words this long are looked for as plain substrings
TAG_TEXT = re.compile(r"\[(?:PI|investigator)\]")


def own_surname_words(last_names) -> frozenset[str]:
    """Case-folded words (SURNAME_MIN+ letters, no particle) of these surnames, and a multi-word surname
    written without spaces ('De La Cruz' -> 'delacruz')."""
    out = set()
    for x in last_names:
        ws = LETTER_RUN.findall((x or "").casefold())
        out.update(w for w in ws if len(w) >= SURNAME_MIN and w not in PARTICLES)
        if len(ws) > 1:
            out.add("".join(ws))
    return frozenset(out)


def _word_bounds(t: str, i: int, j: int) -> bool:
    """t[i:j] is a word at the letter level: non-letters ('_', digits, spaces) or a lower -> upper step on
    both sides, or an 's' after it with no letter next (a possessive written without an apostrophe)."""
    left = i == 0 or not t[i - 1].isalpha() or (t[i].isupper() and t[i - 1].islower())
    left = left or (i + 1 < len(t) and t[i].isupper() and t[i - 1].isupper() and t[i + 1].islower())
    right = j >= len(t) or not t[j].isalpha() or (t[j].isupper() and t[j - 1].islower())
    right = right or (t[j] in "sS" and (j + 1 >= len(t) or not t[j + 1].isalpha()))
    return left and right


def own_surname_substrings(text: str | None, words: frozenset[str]) -> list[tuple[str, str]]:
    """D24, independent of the transform's matcher (fifth check): each own-row surname word of
    OWN_SUBSTRING_MIN+ letters found ANYWHERE in the text as a case-insensitive substring, after each tag
    is replaced by '|' (so tags never join letters); a 3-letter word only where it stands as a word at
    the letter level ('Lum001', 'UMMC_Lum_CT'). Returns (word, the letter run it sits in), case-folded."""
    if not text or not words:
        return []
    t = TAG_TEXT.sub("|", text)
    low = t.casefold()
    if len(low) != len(t):  # a character whose case-folding changes length: compare on the folded text
        t = low
    runs = [(m.start(), m.end()) for m in LETTER_RUN.finditer(low)]
    out = []
    for w in sorted(words):
        for m in re.finditer(re.escape(w), low):
            if len(w) < OWN_SUBSTRING_MIN and not _word_bounds(t, m.start(), m.end()):
                continue
            a, b = next(((a, b) for a, b in runs if a <= m.start() < b), (m.start(), m.end()))
            out.append((w, low[a:b]))
    return out


OWN_FUZZY_MIN = 5  # own-row surname words this long are also looked for one edit away (sixth check)


def _one_edit(a: str, b: str) -> bool:
    """Levenshtein distance exactly 1 (restated here, not imported from records)."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    for i in range(len(a)):
        if a[i] != b[i]:
            return a[i + 1 :] == b[i + 1 :] if len(a) == len(b) else a[i:] == b[i + 1 :]
    return True  # b is a with one letter added at the end


def own_surname_near(text: str | None, words: frozenset[str]) -> list[tuple[str, str]]:
    """Sixth check, independent of the transform: letter-level words of the text (level_words, tags read
    as '|', no stop list) one edit away from an own-row surname word of OWN_FUZZY_MIN+ letters. Returns
    (surname word, the text's word), case-folded."""
    long_words = [w for w in words if len(w) >= OWN_FUZZY_MIN]
    if not text or not long_words:
        return []
    units = level_words(TAG_TEXT.sub("|", text))
    return [
        (w, u)
        for u in sorted(units)
        if len(u) >= OWN_FUZZY_MIN - 1
        for w in long_words
        if w not in u and _one_edit(u, w)  # a word holding the surname is own_surname_substrings' hit
    ]


def substring_key(word: str, run: str) -> str:
    """Key of an explained own-row substring hit (wordlists/own_surname_substrings_ok.txt): no name is
    written, only sha256('<surname word>|<letter run>')[:16]."""
    return hashlib.sha256(f"{word}|{run}".encode()).hexdigest()[:16]


def explained_substrings() -> dict[str, str]:
    """{key: reason}: own-row surname substrings checked by eye and explained one by one (a surname inside
    an ordinary longer word, such as a 4-letter surname inside a disease name)."""
    f = DATA / "own_surname_substrings_ok.txt"
    out = {}
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                key, _, reason = line.partition("\t")
                out[key.strip()] = reason.strip()
    return out


# ----------------------------------------------------------------- sampling (plain csv module)
def study_text_key(text: str | None) -> str:
    t = clean(text)
    return "" if npi_shaped(t) else " ".join(t.casefold().split())


def _add_to_groups(groups: dict, row: dict) -> None:
    groups.setdefault("companies", set()).add(clean(row.get(MFR_NAME)))
    people = row_people(row)
    if not people:
        return
    last = {p[2] for p in people}
    groups.setdefault("last", set()).update(last)  # D24 (c): every listed surname, any device row
    groups.setdefault("first", set()).update(
        w for p in people for w in norm_words(p[0]).split() if len(w) >= 2
    )
    if key := study_text_key(row.get("Name_of_Study")):
        groups.setdefault("text", {}).setdefault(key, set()).update(last)
    if nct := nct_of(clean(row.get("ClinicalTrials_Gov_Identifier"))):
        groups.setdefault("nct", {}).setdefault(nct, set()).update(last)


def sample_rows(
    raw_files: dict[str, Path],
    n: int = 200,
    seed: int = 20261209,
    min_per_stratum: int = 3,
    groups: dict | None = None,
):
    """Stratified (year x PDI status) seeded sample of raw device rows. Reservoirs per stratum keep the
    scan to one pass; allocation = min(size, min_per_stratum) each, the rest proportional to size.
    groups (memory only) collects, over every device row: the surnames listed per NCT ("nct") and per
    exact study text ("text"), the listed first names ("first") and the manufacturer names
    ("companies") - D24 (b): a study name is redacted with the surnames of every row sharing its NCT or
    its text, company words excepted, a listed first name right before '[PI]' included."""
    rnd = random.Random(seed)
    size: Counter = Counter()
    res: dict[tuple, list] = defaultdict(list)
    csv.field_size_limit(sys.maxsize)
    for year, path in sorted(raw_files.items()):
        with open(path, newline="", encoding="utf-8") as fh:
            rd = csv.reader(fh)
            header = next(rd)
            for rec in rd:
                row = dict(zip(header, rec, strict=False))
                s = row_stratum(row)
                if s is None:
                    continue
                if groups is not None:
                    _add_to_groups(groups, row)
                k = (year, s)
                size[k] += 1
                if len(res[k]) < n:
                    res[k].append(row)
                else:
                    j = rnd.randrange(size[k])
                    if j < n:
                        res[k][j] = row
    keys = sorted(size)
    alloc = {k: min(size[k], min_per_stratum) for k in keys}
    left = max(n - sum(alloc.values()), 0)
    total = sum(size.values())
    for k in keys:
        alloc[k] = min(size[k], alloc[k] + int(left * size[k] / max(total, 1)))
    # top up deterministically (largest strata first) until n or exhausted
    for k in sorted(keys, key=lambda k: (-size[k], k)):
        while sum(alloc.values()) < n and alloc[k] < size[k]:
            alloc[k] += 1
    picked = []
    for k in keys:
        picked += [(k, r) for r in rnd.sample(res[k], min(alloc[k], len(res[k])))]
    return picked, {f"{y}/{s}": {"rows": size[(y, s)], "sampled": alloc[(y, s)]} for (y, s) in keys}


# ----------------------------------------------------------------- graph access
Bindings = Callable[[str], list[dict]]  # SPARQL SELECT -> SPARQL-JSON bindings


def _lit(v: str) -> str:
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r") + '"'


def describe(bindings: Bindings, iris: list[str], batch: int = 60) -> dict[str, dict[str, list[dict]]]:
    """{subject: {predicate: [object binding]}} for the given subjects."""
    out: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    iris = sorted(set(iris))
    for i in range(0, len(iris), batch):
        vals = " ".join(f"<{x}>" for x in iris[i : i + batch])
        for b in bindings(f"SELECT ?s ?p ?o WHERE {{ VALUES ?s {{ {vals} }} ?s ?p ?o }}"):
            out[b["s"]["value"]][b["p"]["value"]].append(b["o"])
    return out


def literal_hits(bindings: Bindings, values: list[str], batch: int = 80) -> dict[str, int]:
    """How often each exact string literal occurs as an object anywhere in the graph."""
    hits: Counter = Counter()
    values = sorted({v for v in values if v})
    for i in range(0, len(values), batch):
        vals = " ".join(_lit(x) for x in values[i : i + batch])
        q = f"SELECT ?lit (COUNT(*) AS ?n) WHERE {{ VALUES ?lit {{ {vals} }} ?s ?p ?lit }} GROUP BY ?lit"
        for b in bindings(q):
            hits[b["lit"]["value"]] += int(b["n"]["value"])
    return dict(hits)


# ----------------------------------------------------------------- comparison
class Checker:
    def __init__(self):
        self.fields = 0
        self.problems: list[dict] = []
        self.by_field: Counter = Counter()

    def eq(self, rid: str, field: str, got, want):
        self.fields += 1
        self.by_field[field] += 1
        if got != want:
            self.problems.append({"record_id": rid, "field": field, "expected": _j(want), "graph": _j(got)})


def _j(x):
    if isinstance(x, Decimal):
        return str(x)
    if isinstance(x, set | frozenset):
        return sorted(map(str, x))
    return x


def vals(node: dict, pred: str) -> list[dict]:
    return node.get(OP + pred, []) if node else []


def one(node: dict, pred: str, datatype: str | None = None):
    """Single literal value (typed check when datatype is given); a list when there are several."""
    xs = vals(node, pred)
    if not xs:
        return None
    if datatype is not None:
        bad = [x for x in xs if x.get("datatype") != XSD + datatype]
        if bad:
            return f"<wrong datatype {bad[0].get('datatype')}>"
    if len(xs) > 1:
        return sorted(x["value"] for x in xs)
    return xs[0]["value"]


def as_bool(v):
    return None if v is None else {"true": True, "false": False}.get(v, v)


def as_dec(v):
    if v is None or isinstance(v, list) or v.startswith("<"):
        return v
    try:
        return Decimal(v)
    except InvalidOperation:
        return v


def compare(samples: list[dict], graph: dict, linked: dict, ck: Checker) -> None:
    for e in samples:
        rid = e["record_id"]
        p = graph.get(e["iri"], {})
        ck.eq(
            rid,
            "payment exists as op:ResearchPayment",
            OP + "ResearchPayment" in {x["value"] for x in p.get(RDF_TYPE, [])},
            True,
        )
        ck.eq(rid, "amountUSD (xsd:decimal, exact)", as_dec(one(p, "amountUSD", "decimal")), e["amount"])
        ck.eq(rid, "paymentDate (xsd:date)", one(p, "paymentDate", "date"), e["date"])
        ck.eq(rid, "programYear (xsd:gYear)", one(p, "programYear", "gYear"), e["year"])
        ck.eq(rid, "publicationDate (xsd:date)", one(p, "publicationDate", "date"), e["publication_date"])
        ck.eq(rid, "formOfPayment", one(p, "formOfPayment"), e["form"])
        ck.eq(rid, "preclinicalResearch", as_bool(one(p, "preclinicalResearch", "boolean")), e["preclinical"])
        ck.eq(
            rid,
            "relatedProductIndicator",
            as_bool(one(p, "relatedProductIndicator", "boolean")),
            e["related"],
        )
        ck.eq(rid, "disputed", as_bool(one(p, "disputed", "boolean")), e["disputed"])
        ck.eq(rid, "changeType", one(p, "changeType"), e["change_type"])
        ck.eq(rid, "recipientCategory", one(p, "recipientCategory"), e["recipient_category"])
        ck.eq(rid, "core:sourceRecordId", [x["value"] for x in p.get(CORE + "sourceRecordId", [])], [rid])
        ck.eq(rid, "core:sourceDataset present", bool(p.get(CORE + "sourceDataset")), True)
        # manufacturer / hospital / study, via the linked node's own identifier
        mf = [x["value"] for x in vals(p, "paidBy")]
        ck.eq(
            rid,
            "paidBy -> cmsManufacturerId",
            [one(linked.get(m), "cmsManufacturerId") for m in mf],
            [e["manufacturer"]],
        )
        th = [x["value"] for x in vals(p, "teachingHospital")]
        ck.eq(
            rid,
            "teachingHospital -> ccn",
            [one(linked.get(h), "ccn") for h in th],
            [e["ccn"]] if e["ccn"] else [],
        )
        if e["ccn"] and e["hospital_id"] and len(th) == 1:
            ids = {x["value"] for x in vals(linked.get(th[0]), "cmsTeachingHospitalId")}
            ck.eq(rid, "teachingHospital keeps this row's CMS hospital id", e["hospital_id"] in ids, True)
        st = [x["value"] for x in vals(p, "forStudy")]
        if e["nct"]:
            ck.eq(rid, "forStudy -> nctId", [one(linked.get(s), "nctId") for s in st], [e["nct"]])
        elif e["study"]:
            ck.eq(rid, "forStudy (name-keyed) exists", len(st), 1)
        else:
            ck.eq(rid, "no forStudy without NCT or study name", st, [])
        if e["study"] and len(st) == 1:
            names = {x["value"] for x in vals(linked.get(st[0]), "studyName")}
            srx = e.get("study_surnames") or e["surnames"]
            fn, stop = e.get("first_names", frozenset()), e.get("stop", frozenset())
            anys = e.get("any_surname", frozenset())
            pay = e.get("payer")
            raw_s = mask_payer_name(e["study"], pay)
            near = e.get("group_words", frozenset())
            deg = frozenset(" ".join(x.split()) for x in degree_names(raw_s, fn, english_set()))
            ok = any(
                redacted_matches(mask_payer_name(n, pay), raw_s, e["people"], srx, fn, stop, anys, near, deg)
                for n in names
            ) or (len(names) >= NAME_CAP)
            ck.eq(rid, "study name kept on the study node (own people redacted)", ok, True)
        for n in vals(linked.get(st[0]) if len(st) == 1 else None, "studyName"):
            if names_person(n["value"], e["people"]):
                ck.eq(rid, "no own recipient / PI name in the study's names", False, True)
            v = mask_payer_name(n["value"], e.get("payer"))
            if any(
                substring_key(w, run) not in e.get("explained", {})
                for w, run in own_surname_substrings(v, e.get("own_words", frozenset()))
                + own_surname_near(v, e.get("own_words", frozenset()))
            ):
                ck.eq(rid, "no own recipient / PI surname in the study's names (letter level)", False, True)
        want_rti = e["nct_raw"] if (e["nct_raw"] and not e["nct"]) else None
        ck.eq(
            rid,
            "reportedTrialIdentifier (non-NCT ids kept verbatim)",
            one(p, "reportedTrialIdentifier"),
            want_rti,
        )
        # device mentions
        got_m = sorted(x["value"] for x in vals(p, "mentionsDevice"))
        ck.eq(rid, "device mentions (one per device slot)", got_m, sorted(m["iri"] for m in e["mentions"]))
        ck.eq(
            rid,
            "deviceMentionCount (xsd:integer)",
            one(p, "deviceMentionCount", "integer"),
            str(len(e["mentions"])),
        )
        for m in e["mentions"]:
            n = graph.get(m["iri"], {})
            ck.eq(rid, "mention.inPayment", [x["value"] for x in vals(n, "inPayment")], [e["iri"]])
            ck.eq(rid, "mention.productType", one(n, "productType"), m["type"])
            ck.eq(
                rid,
                "mention.productName (own people redacted)",
                redacted_matches(one(n, "productName"), m["name"], e["people"]),
                True,
            )
            ck.eq(rid, "mention.productCategory", one(n, "productCategory"), m["category"])
            ck.eq(rid, "mention.coveredProduct", as_bool(one(n, "coveredProduct", "boolean")), m["covered"])
            ck.eq(rid, "mention.reportedPDI (verbatim)", one(n, "reportedPDI"), m["pdi_raw"])
            ck.eq(rid, "mention.pdiStatus", one(n, "pdiStatus"), m["status"])
            ck.eq(rid, "mention.normalizedDI (None = quarantined/missing)", one(n, "normalizedDI"), m["di"])
            if not m["di"]:
                ck.eq(rid, "mention.no udiIdentifier without a usable DI", vals(n, "udiIdentifier"), [])
            for u in vals(n, "udiIdentifier"):
                tail = u["value"].rsplit("/", 1)[-1]
                ck.eq(rid, "mention.udiIdentifier ends with its DI", tail.upper(), (m["di"] or "").upper())
            prods = [x["value"] for x in vals(n, "ofProduct")]
            if m["product"] == "di":
                ck.eq(
                    rid,
                    "mention.ofProduct -> normalizedDI",
                    [one(linked.get(x), "normalizedDI") for x in prods],
                    [m["di"]],
                )
            elif m["product"] == "name":
                rn = {
                    x["value"]
                    for x in vals(linked.get(prods[0]) if len(prods) == 1 else None, "reportedName")
                }
                ok = len(prods) == 1 and (
                    any(redacted_matches(x, m["name"], e["people"]) for x in rn) or len(rn) >= NAME_CAP
                )
                ck.eq(rid, "mention.ofProduct (name-keyed) carries the name", ok, True)
            else:
                ck.eq(rid, "mention.no product for placeholder/blank name without DI", prods, [])


def personal_values(rows: list[dict]) -> tuple[list[str], dict[str, list[str]], dict[str, list[str]]]:
    """(global exact values, {record: own-literal exact values}, {record: surnames for the info scan})."""
    glob: list[str] = []
    local: dict[str, list[str]] = {}
    surnames: dict[str, list[str]] = {}
    for r in rows:
        rid = r["Record_ID"].strip()
        study = clean(r.get("Name_of_Study"))
        g = []
        for c in PERSONAL_GLOBAL:
            v = clean(r.get(c))
            if "Street_Address" in c and not (len(v) >= 8 and re.search(r"\d", v)):
                continue  # an institution / department name in an address line is not a street address
            if c == "Context_of_Research" and v == study:
                continue  # the same text as the row's study name, which is kept (and redacted, D24)
            g.append(v)
        for pre, sep in PEOPLE:
            first = clean(r.get(f"{pre}{sep or '_'}First_Name"))
            mid = clean(r.get(f"{pre}{sep or '_'}Middle_Name"))
            last = clean(r.get(f"{pre}{sep or '_'}Last_Name"))
            if first and last:
                g += [f"{first} {last}", f"{first} {mid} {last}" if mid else "", f"{last}, {first}"]
            if len(last) >= 4:
                surnames.setdefault(rid, []).append(last)
        glob += [x for x in g if len(x) >= 3]
        local[rid] = [clean(r.get(c)) for c in PERSONAL_LOCAL if clean(r.get(c))]
    return glob, local, surnames


def run_trace(
    raw_files: dict[str, Path],
    bindings: Bindings,
    n: int = 200,
    seed: int = 20261209,
    company_names=(),
) -> dict:
    """company_names: manufacturer / GPO names (and alternates) from the reporting-entity profile; the
    manufacturer names of the device rows are added here."""
    groups: dict = {}
    picked, strata = sample_rows(raw_files, n=n, seed=seed, groups=groups)
    stop = company_words((set(company_names) | groups.get("companies", set())) - {""})
    first = frozenset(groups.get("first", ()))
    any_surname = frozenset(
        y
        for x in groups.get("last", ())
        for y in [norm_words(x), *norm_words(x).split()]
        if len(y) >= SURNAME_MIN and y not in PARTICLES
    )
    rows = [r for _, r in picked]
    samples = [expected(r) for r in rows]
    explained = explained_substrings()
    for r, e in zip(rows, samples, strict=True):  # D24 (b): own row + same NCT + same study text
        names = set(groups.get("text", {}).get(study_text_key(r.get("Name_of_Study")), ()))
        names |= groups.get("nct", {}).get(e["nct"], set()) if e["nct"] else set()
        e["surnames"] = surname_regex(row_people(r))  # own and group surnames beat every stop list
        e["own_words"] = own_surname_words(p[2] for p in row_people(r))
        e["payer"] = r.get(MFR_NAME)
        # sixth check: the payer's name words are a '[PI]' only for the row's own people
        exempt = payer_name_words(e["payer"]) - e["own_words"]
        e["study_surnames"] = surname_regex([("", "", x) for x in names], exempt)
        e["group_words"] = own_surname_words(names | {p[2] for p in row_people(r)})
        e["first_names"], e["stop"], e["any_surname"] = first, stop, any_surname
        e["explained"] = explained
    del groups
    iris = [e["iri"] for e in samples] + [m["iri"] for e in samples for m in e["mentions"]]
    graph = describe(bindings, iris)
    targets = {
        o["value"]
        for s in graph.values()
        for pred in ("paidBy", "teachingHospital", "forStudy", "ofProduct")
        for o in s.get(OP + pred, [])
    }
    linked = describe(bindings, sorted(targets))
    ck = Checker()
    compare(samples, graph, linked, ck)
    glob, local, surnames = personal_values(rows)
    hits = literal_hits(bindings, glob)
    for v_, k in sorted(hits.items()):  # values themselves are never written to the report
        ck.problems.append(
            {"field": "personal value present as a literal", "value_length": len(v_), "occurrences": k}
        )
    ck.fields += len(set(glob))
    surname_in_text = 0
    for e in samples:
        own_nodes = [e["iri"], *(m["iri"] for m in e["mentions"])]
        own_nodes += [o["value"] for o in graph.get(e["iri"], {}).get(OP + "forStudy", [])]
        own = {
            o["value"]
            for iri in own_nodes
            for objs in {**graph, **linked}.get(iri, {}).values()
            for o in objs
            if o.get("type") == "literal"
        }
        for v_ in local.get(e["record_id"], []):
            ck.fields += 1
            if v_ in own:
                ck.problems.append(
                    {"record_id": e["record_id"], "field": "dropped column value on the payment"}
                )
        for sn in surnames.get(e["record_id"], []):
            pat = re.compile(rf"\b{re.escape(sn)}\b", re.I)
            surname_in_text += any(pat.search(t) for t in own)
    return {
        "seed": seed,
        "sampled_rows": len(samples),
        "sampled_mentions": sum(len(e["mentions"]) for e in samples),
        "field_checks": ck.fields,
        "personal_values_checked_globally": len(set(glob)),
        "personal_values_checked_on_own_record": sum(len(x) for x in local.values()),
        "info_surname_inside_kept_free_text": surname_in_text,
        "strata": strata,
        "problems": len(ck.problems),
        "examples": ck.problems[:25],
        "problems_by_field": dict(Counter(p["field"] for p in ck.problems)),
        "ok": not ck.problems and len(samples) > 0,
    }


def raw_files_from(raw_dir: Path) -> dict[str, Path]:
    info = json.loads((raw_dir / "fetch_info.json").read_text())
    return {
        str(e["year"]): raw_dir / e["file"] for e in info if str(e.get("key", "")).startswith("research-")
    }


def endpoint_bindings(url: str) -> Bindings:
    import requests

    s = requests.Session()

    def run(q: str) -> list[dict]:
        r = s.post(url, data={"query": q}, headers={"Accept": "application/sparql-results+json"}, timeout=600)
        r.raise_for_status()
        return r.json()["results"]["bindings"]

    return run


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw-dir", type=Path, required=True)
    ap.add_argument("--endpoint", required=True)
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=20261209)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    res = run_trace(raw_files_from(a.raw_dir), endpoint_bindings(a.endpoint), a.n, a.seed)
    text = json.dumps(res, indent=1, default=str)
    if a.out:
        a.out.write_text(text)
    print(text[:4000])
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
