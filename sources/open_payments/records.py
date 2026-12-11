"""Pure parsing rules for CMS Open Payments research-payment rows (no I/O, no network).

Every keep/drop/clean rule here is tied to a finding in eda/EDA.md and recorded in DECISIONS.md.
Personal data never enters this module: ``KEEP_COLUMNS`` is the only list of columns read from the CSV
(``usecols``), and it contains no ``Covered_Recipient_*`` name/NPI/profile/address/specialty/licence
column, no ``Principal_Investigator_*`` column, no ``Recipient_*`` address column,
no ``Noncovered_Recipient_Entity_Name`` (D4) and no ``Context_of_Research`` (D5).

The one exception is ``NAME_COLUMNS`` (covered recipient and PI first/middle/last names): they are read
only so that ``redact_people`` can remove those names from the same row's free-text study and product
names, and so that ``StudySurnames`` (in transform, memory only) can redact the surnames listed on every
row sharing a study text or NCT (D24). They are never stored, pickled or written; a payment keeps only a
hash of its raw study text (``study_text_key``) to find its group.
"""

from __future__ import annotations

import functools
import gzip
import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from common.ids import is_excel_mangled, normalize_gtin14, normalize_nct, parse_date

PROGRAM_YEARS_FROM = 2021  # device PDIs exist from PY2021 (D1)
SLOTS = (1, 2, 3, 4, 5)
DEVICE_TYPES = {"device", "medical supply"}

BASE_COLUMNS = [
    "Change_Type",
    "Covered_Recipient_Type",
    "Teaching_Hospital_CCN",
    "Teaching_Hospital_ID",
    "Teaching_Hospital_Name",
    "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID",
    "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name",
    "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_State",
    "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Country",
    "Related_Product_Indicator",
    "Total_Amount_of_Payment_USDollars",
    "Date_of_Payment",
    "Form_of_Payment_or_Transfer_of_Value",
    "Preclinical_Research_Indicator",
    "Name_of_Study",
    "Dispute_Status_for_Publication",
    "Record_ID",
    "Program_Year",
    "Payment_Publication_Date",
    "ClinicalTrials_Gov_Identifier",
]
SLOT_TEMPLATES = {
    "covered": "Covered_or_Noncovered_Indicator_{i}",
    "type": "Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_{i}",
    "category": "Product_Category_or_Therapeutic_Area_{i}",
    "name": "Name_of_Drug_or_Biological_or_Device_or_Medical_Supply_{i}",
    "pdi": "Associated_Device_or_Medical_Supply_PDI_{i}",
}
KEEP_COLUMNS = BASE_COLUMNS + [t.format(i=i) for i in SLOTS for t in SLOT_TEMPLATES.values()]
# Read ONLY to redact these people's names out of the same row's free text (D24); never kept.
PEOPLE_PREFIXES = ("Covered_Recipient_",) + tuple(f"Principal_Investigator_{i}_" for i in SLOTS)
NAME_COLUMNS = [f"{p}{part}_Name" for p in PEOPLE_PREFIXES for part in ("First", "Middle", "Last")]
REDACTED = "[investigator]"
SURNAME_TAG = "[PI]"  # a surname of the row's own recipient / PI left in a study name (D24)
MIN_SURNAME_WORD = 3  # shorter surname words are redacted only as part of a full-name form
SURNAME_PARTICLES = {"van", "von", "der", "den", "del", "dela", "las", "los", "san", "das", "dos", "ter"}
MIN_COMPANY_WORD = 3  # company words shorter than this are not surname words anyway (MIN_SURNAME_WORD)
TITLES = r"(?:dr|doctor|prof|professor)"
SEP = r"[^\w]+"  # name parts may be separated by any run of non-word characters (" ", ", ", "-", ". ")

# Column-name prefixes that must never be read (checked by tests and by validate.py).
FORBIDDEN_PREFIXES = (
    "Covered_Recipient_Profile",
    "Covered_Recipient_NPI",
    "Covered_Recipient_First",
    "Covered_Recipient_Middle",
    "Covered_Recipient_Last",
    "Covered_Recipient_Name",
    "Covered_Recipient_Primary",
    "Covered_Recipient_Specialty",
    "Covered_Recipient_License",
    "Principal_Investigator",
    "Recipient_",
    "Noncovered_Recipient_Entity_Name",
    "Context_of_Research",
)

# Reported product names that say nothing about which product it is (EDA §6): no Product node (D9).
PLACEHOLDER_NAME_RE = re.compile(
    r"^(clinical trial product(_ic)?|product in development|investigational (device|product)|"
    r"n/?a|none|unknown|other|tbd|not applicable|device|medical device)$",
    re.I,
)
# HIBCC / ICCBBA device identifiers are alphanumeric (GUDID issuing agencies other than GS1, EDA §5).
NON_GS1_RE = re.compile(r"^[A-Z0-9][A-Z0-9./-]{5,23}$")


@dataclass(frozen=True)
class PdiResult:
    status: str  # gtin14 | gtin_padded | non_gs1 | excel_mangled | bad_check_digit | invalid | missing
    lookup_id: str | None  # identifierId to look up in GUDID (None = quarantined / missing)

    @property
    def linkable(self) -> bool:
        return self.lookup_id is not None


def classify_pdi(raw: str | None) -> PdiResult:
    """Classify a reported PDI (D6-D8). GTIN-12/13 with leading zeros stripped are padded to 14
    digits only if the GS1 check digit is right; Excel scientific notation is quarantined."""
    s = (raw or "").strip()
    if not s:
        return PdiResult("missing", None)
    if is_excel_mangled(s) or re.fullmatch(r"\d+\.\d+", s):
        return PdiResult("excel_mangled", None)
    if s.isdigit():
        if len(s) not in (8, 12, 13, 14):
            return PdiResult("invalid", None)
        d14 = normalize_gtin14(s)
        if d14 is None:
            return PdiResult("bad_check_digit", None)
        return PdiResult("gtin14" if len(s) == 14 else "gtin_padded", d14)
    u = s.upper().lstrip("+")
    # HIBCC/ICCBBA DIs mix letters and digits; words typed into the field ("Catheter", "Device") do not.
    if NON_GS1_RE.match(u) and any(c.isalpha() for c in u) and any(c.isdigit() for c in u):
        return PdiResult("non_gs1", u)
    return PdiResult("invalid", None)


def yes_no(value: str | None) -> bool | None:
    v = (value or "").strip().lower()
    return True if v == "yes" else False if v == "no" else None


def to_amount(value: str | None) -> Decimal | None:
    try:
        d = Decimal((value or "").strip())
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def clean_text(value: str | None) -> str:
    """Trim and collapse internal whitespace (labels must be single-line, D11)."""
    return re.sub(r"\s+", " ", (value or "")).strip()


def looks_like_npi(value: str) -> bool:
    """10 digits starting 1/2 whose last digit is the NPI Luhn check digit (prefix 80840)."""
    v = (value or "").strip()
    if not re.fullmatch(r"[12]\d{9}", v):
        return False
    digits = [int(c) for c in "80840" + v[:9]]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 0:
            d *= 2
            d = d - 9 if d > 9 else d
        total += d
    return (10 - total % 10) % 10 == int(v[9])


def scrub_free_text(value: str | None) -> str:
    """Free-text fields (study / product names) that are just an individual's NPI are blanked (D18)."""
    v = clean_text(value)
    return "" if looks_like_npi(v) else v


def _words(name: str) -> str:
    """Regex for a name's words separated by any non-word characters, so ``Mary-Ann``, ``Mary Ann`` and
    ``Mary. Ann`` are one form (the validator compares case-folded words only, D24)."""
    return SEP.join(re.escape(w) for w in re.findall(r"\w+", name))


def people_of(row: dict) -> list[tuple[str, str, str]]:
    """(first, middle, last) of the covered recipient and PIs 1-5 of this row (memory only)."""
    out = []
    for p in PEOPLE_PREFIXES:
        first, middle, last = (clean_text(row.get(f"{p}{x}_Name")) for x in ("First", "Middle", "Last"))
        if len(first) >= 2 and len(last) >= 2:
            out.append((first, middle, last))
    return out


def people_pattern(people: list[tuple[str, str, str]]) -> re.Pattern | None:
    """Full-name forms of these people: 'First [one middle word | listed middle] Last', 'Last, First
    [listed middle | initial]', and a title + up to two words + surname ('Dr. Last', 'Dr First Last',
    'Dr. F. Last', 'Dr. F. M. Last', 'Dr. <given names> Last'); name parts separated by any non-word characters ('Last,First', 'Dr.Last',
    'Mary-Ann' == 'Mary Ann'). Case-insensitive, whole words only."""
    alts = set()
    for first, middle, last in people:
        f, la = _words(first), _words(last)
        if not f or not la:
            continue
        listed = _words(middle) if middle else ""
        not_last = "(?!" + la + r"(?!\w))"  # a free word between the name parts is never the surname itself
        mid = "(?:" + SEP + "(?:" + (listed + "|" if listed else "") + not_last + r"\w+))?"  # bounded by Last
        tail = "(?:" + SEP + "(?:" + (listed + "|" if listed else "") + r"\w))?"  # listed or initial
        alts.add(f + mid + SEP + la)
        alts.add(la + SEP + f + tail)
        alts.add(TITLES + SEP + "(?:" + not_last + r"\w+" + SEP + "){0,2}" + la)  # 'Dr. [F.] [M.] Last'
    if not alts:
        return None
    body = "|".join(sorted(alts, key=len, reverse=True))
    return re.compile(r"(?<!\w)(?:" + body + r")(?!\w)", re.I)


def redact_people(text: str, pattern: re.Pattern | None) -> tuple[str, int]:
    """Replace every full-name form of the row's people in ``text`` by '[investigator]' (D24)."""
    if not text or pattern is None:
        return text, 0
    out, n = pattern.subn(REDACTED, text)
    return (clean_text(out), n) if n else (text, 0)


def surname_pattern(
    people: Iterable[tuple[str, str, str]], stop: frozenset[str] | set[str] = frozenset()
) -> re.Pattern | None:
    """Surnames of these people on their own (D24, conservative default): the whole surname
    ('De La Cruz', 'Smith-Jones') and each of its words of at least MIN_SURNAME_WORD letters that is not
    a name particle ('Cruz', 'Smith', 'Jones') nor a company word in ``stop`` ('Abbott' of Abbott
    Laboratories, see company_stop_words). Case-insensitive, whole words only."""
    alts = set()
    for _first, _middle, last in people:
        words = re.findall(r"\w+", last)
        if len(words) > 1:
            alts.add(_words(last))
        alts.update(
            re.escape(w)
            for w in words
            if len(w) >= MIN_SURNAME_WORD
            and w.casefold() not in SURNAME_PARTICLES
            and w.casefold() not in stop
        )
    if not alts:
        return None
    body = "|".join(sorted(alts, key=len, reverse=True))
    return re.compile(r"(?<!\w)(?:" + body + r")(?!\w)", re.I)


def redact_surnames(text: str, pattern: re.Pattern | None) -> tuple[str, int]:
    """Replace every surname of the row's people left in a study name by '[PI]' (after redact_people)."""
    if not text or pattern is None:
        return text, 0
    out, n = pattern.subn(SURNAME_TAG, text)
    return (clean_text(out), n) if n else (text, 0)


FIRST_BEFORE_TAG = re.compile(
    r"(?<![\w\]])(\w+)(?:\s+|-)(?=" + re.escape(SURNAME_TAG) + ")"
)  # 'Ron [PI]', 'Sze-[PI]'


def redact_first_names(
    text: str,
    first_names: set[str],
    stop: frozenset[str] | set[str] = frozenset(),
    removed: set[str] | None = None,
):
    """A word directly before '[PI]' that is a listed first name somewhere in the data (and not a company
    word) is part of the redacted name: 'Ron [PI], MD' -> '[PI], MD', and a hyphen-joined one too:
    'Jean-Pierre [PI]' -> '[PI]' (D24). Returns (text, words removed); ``removed`` collects them."""
    if not text or SURNAME_TAG not in text:
        return text, 0
    n = 0

    def drop(m: re.Match) -> str:
        nonlocal n
        w = m.group(1).casefold()
        if w in first_names and w not in stop:
            n += 1
            if removed is not None:
                removed.add(w)
            return ""
        return m.group(0)

    while True:  # 'Mary Ann [PI]' -> 'Mary [PI]' -> '[PI]'
        before = n
        text = FIRST_BEFORE_TAG.sub(drop, text)
        if n == before:
            break
    return (clean_text(text), n) if n else (text, 0)


def study_text_key(text: str | None) -> str:
    """Group key of a raw study text (case-folded, spaces collapsed), hashed so the raw text is not kept."""
    t = " ".join(clean_text(text).casefold().split())
    return hashlib.sha1(t.encode("utf-8")).hexdigest()[:20] if t else ""


PAYER_MARK = "\ue000"  # stands in for a protected payer word while a study name is redacted


def payer_words(payer: str | None) -> frozenset[str]:
    """Sixth check: the paying manufacturer / GPO's own name words (MIN_COMPANY_WORD+ letters, case-folded)."""
    return frozenset(w for w in NAME_TOKEN.findall((payer or "").casefold()) if len(w) >= MIN_COMPANY_WORD)


def payer_form_key(word: str, nxt: str) -> str:
    """sha256('<w>|<w> <next>')[:16] of a payer's first name word and the word right after it, case-folded:
    the key of a hand-kept company-name form (wordlists/payer_name_forms_ok.txt). No name written."""
    return hashlib.sha256(f"{word}|{word} {nxt}".casefold().encode()).hexdigest()[:16]


@functools.lru_cache(maxsize=1)
def payer_forms() -> frozenset[str]:
    """Keys of the hand-kept company-name forms ('<payer word> <division word>', one reason each in D24)."""
    f = DATA_DIR / "payer_name_forms_ok.txt"
    if not f.exists():
        return frozenset()
    return frozenset(
        x.split("\t", 1)[0].strip()
        for x in f.read_text(encoding="utf-8").splitlines()
        if x.strip() and not x.lstrip().startswith("#")
    )


def protect_payer(
    text: str, payer: str | None, listed: frozenset[str] = frozenset()
) -> tuple[str, list[str]]:
    """Sixth check (D): the payer's first name word where the text writes it as the company's name - followed
    right away by the payer's next name word ('<Word> Vascular' paid by '<Word> Vascular Inc'), or by a
    hand-kept division word (``listed`` keys, payer_form_key) - is the company on every row the payer pays,
    its own PIs' rows included. A bare payer word, a one-word payer, or any other next word: not protected.
    Returns the text with each such word replaced by PAYER_MARK, and the words in order."""
    ws = NAME_TOKEN.findall((payer or "").casefold())
    if not text or not ws or len(ws[0]) < MIN_COMPANY_WORD or ws[0] not in text.casefold():
        return text, []
    nxt = ws[1] if len(ws) > 1 else None
    kept: list[str] = []

    def rep(m: re.Match) -> str:
        w1 = m.group(2).casefold()
        if (nxt is not None and w1 == nxt) or payer_form_key(ws[0], w1) in listed:
            kept.append(m.group(1))
            return PAYER_MARK + m.group(0)[len(m.group(1)) :]
        return m.group(0)

    rx = rf"(?i)(?<![^\W\d_])({re.escape(ws[0])})[\s\-/]+([^\W\d_]+)"
    return re.sub(rx, rep, text), kept


def company_stop_words(names: Iterable[str]) -> set[str]:
    """D24: words never redacted as a surname - the first word (MIN_COMPANY_WORD+ letters) of every
    applicable manufacturer / GPO name that pays for device research in the data, so a company's name in a
    study name stays even when a listed surname is the same word. (Not the ~4,500 names of the reporting-entity
    profile: their first words include PI surnames used as surnames in other companies' study names.)"""
    out = set()
    for name in names:
        words = re.findall(r"\w+", (name or "").casefold())
        if words and len(words[0]) >= MIN_COMPANY_WORD:
            out.add(words[0])
    return out


DATA_DIR = Path(__file__).resolve().parent / "wordlists"
NAME_TOKEN = re.compile(r"[^\W\d_]+")  # letters only: 'O\'Brien' -> 'O', 'Brien'
TAG_RE = re.compile(r"\[(?:PI|investigator)\]")


def _seg_left(text: str, i: int) -> bool:
    """Letter-level start of a word at text[i]: after a non-letter ('_', digit, space, punctuation) or at
    a camelCase step ('NYUM|Smith', 'De|Smith', 'F|Smith')."""
    if i == 0 or not text[i - 1].isalpha():
        return True
    return text[i].isupper() and (text[i - 1].islower() or (i + 1 < len(text) and text[i + 1].islower()))


def _seg_right(text: str, j: int) -> bool:
    """Letter-level end of a word before text[j]: a non-letter, a camelCase step ('Smith|DE', 'Smith|MD',
    'Smith|Chest') or a possessive 's' with no apostrophe ('Smith|s P-IDE')."""
    if j >= len(text) or not text[j].isalpha():
        return True
    if text[j].isupper() and text[j - 1].islower():
        return True
    return text[j] in "sS" and (j + 1 >= len(text) or not text[j + 1].isalpha())


def letter_segments(text: str) -> list[tuple[int, int]]:
    """(start, end) of the letter-level words of a text: letter runs split at camelCase steps
    ('UMMCSmithDEClinicalCT' -> UMMC, Smith, DE, Clinical, CT); '_' and digits split too."""
    out = []
    for m in NAME_TOKEN.finditer(text):
        a, b = m.span()
        cut = [a] + [k for k in range(a + 1, b) if _seg_left(text, k)] + [b]
        out += list(zip(cut, cut[1:], strict=False))
    return out


def letter_words(text: str) -> set[str]:
    """Case-folded letter-level words of a text (camelCase segments and whole letter runs), tags aside."""
    t = TAG_RE.sub(" ", text or "")
    return {t[a:b].casefold() for a, b in letter_segments(t)} | {w.casefold() for w in NAME_TOKEN.findall(t)}


CAPS_INSIDE_MIN = 4  # an own surname this long inside an all-capitals stretch of a non-English run goes
LONG_INSIDE_MIN = 6  # an own surname this long goes anywhere inside a non-English run ('CCF<Surname>mmr...')


def surname_spans(
    text: str, words: Iterable[str], plain_words: frozenset[str] | set[str] = frozenset()
) -> list[tuple[int, int]]:
    """D24 (b) at the letter level: spans where one of ``words`` (case-folded surname words) stands at
    letter-level word bounds (_seg_left / _seg_right), case-insensitive: 'UMMC_Smith_DE', 'Smith2021',
    'UMMCSmithDEClinicalCT', 'Dr. SmithMD', 'FSmithH_5C', 'Emory_DeSmith', 'Dr. Smiths P-IDE'; and, for
    words of CAPS_INSIDE_MIN+ letters written in capitals (LONG_INSIDE_MIN+ letters: any case) anywhere
    inside a letter run that is not an ordinary word in ``plain_words`` ('CCFSMITHMMRClinicalMR', 'FSMITH':
    no case step to split on). Not
    inside a word otherwise ('Smithson', 'Blacksmith', 'PRESSURE' with 'press') and not inside a tag.
    Longest word first at each position."""
    ws = sorted({w for w in words if w}, key=len, reverse=True)
    if not text or not ws:
        return []
    rx = re.compile("|".join(re.escape(w) for w in ws), re.I)
    tags = [m.span() for m in TAG_RE.finditer(text)]
    runs = [m.span() for m in NAME_TOKEN.finditer(text)]

    def caps_inside(i: int, j: int) -> bool:
        if j - i < CAPS_INSIDE_MIN or (j - i < LONG_INSIDE_MIN and not text[i:j].isupper()):
            return False
        a, b = next(((a, b) for a, b in runs if a <= i < b), (i, j))
        return text[a:b].casefold() not in plain_words

    out: list[tuple[int, int]] = []
    pos = 0
    while (m := rx.search(text, pos)) is not None:
        i = m.start()
        hit = None
        if not any(a <= i < b for a, b in tags):
            for w in ws:
                j = i + len(w)
                if text[i:j].casefold() == w and (
                    (_seg_left(text, i) and _seg_right(text, j)) or caps_inside(i, j)
                ):
                    hit = (i, j)
                    break
        if hit:
            out.append(hit)
            pos = hit[1]
        else:
            pos = i + 1
    return out


DEGREES = frozenset({"md", "m.d.", "do", "phd", "rn"})
TITLE_WORDS = frozenset({"Dr", "Dr.", "Drs", "Drs."})
NAME_PARTICLES = frozenset(
    {"de", "la", "del", "della", "der", "den", "van", "von", "da", "di", "du", "le", "dos"}
)
_TITLE = r"[A-Z][a-z]+(?:[A-Z][a-z]+)?"  # 'Smith', 'McDonald'
_CAP_WORD = re.compile(rf"(?:{_TITLE}|[A-Z](?=['-]))(?:[-']{_TITLE})*|[A-Z]{{2,}}|[A-Z]\.?")


def _name_token(tok: str) -> str | None:
    """'Kind' of a token in a name run: 'w' a capitalised word / all-capitals word / initial, 'p' a lower-case
    name particle ('de', 'van'); None otherwise. Trailing ',' is the caller's."""
    if _CAP_WORD.fullmatch(tok):
        return "w"
    return "p" if tok in NAME_PARTICLES else None


def _is_name(words: list[str], first_names, plain_words) -> bool:
    """A run of name tokens is a person's name when its first word is a listed first name, an initial or no
    English word (degree / title rule, sixth check)."""
    if not words or _name_token(words[0]) != "w" or _name_token(words[-1]) != "w":
        return False
    w0 = words[0].rstrip(".").casefold()
    return len(w0) == 1 or w0 in first_names or w0 not in plain_words


ROLE_LABEL = re.compile(
    r"(?i)(?<![\w\[])(?:principal\s+investigator|covered\s+recipient(?:\s+[a-z]+){0,3}|professional|physician"
    r"|investigator|pi|recipient|surgeon|doctor|researcher|provider|clinician)s?\s*[=:]\s*"
)  # a CMS-style role label: the value after it is a person (seventh check)
TITLE_AT = re.compile(
    r"(?<![\w.])(?:(Drs?)(?:\.?(?=\s)|\.(?=[A-Z]))\.?|((?i:drs?))\.(?=\s|[A-Z]))"
)  # 'Dr.', 'Dr', 'Drs.', 'Dr.Zzlast'; with the period in any case: 'DR.', 'DR.ZZSMITH' (not 'AutoDx-DR', 'Aveir DR')
POSSESSIVE_END = ("'s", "’s")


def _short_caps(w: str) -> bool:
    """An all-capitals word of 2-4 letters ('TAVR', 'PCI', 'LAA'): never the start of a name before DO / RN."""
    return w.isalpha() and w.isupper() and 2 <= len(w) <= 4


def _merge(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Overlapping or touching spans as one (seventh check: 'Dr. <first> <last> PhD' gave two spans)."""
    out: list[tuple[int, int]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _name_after(
    text: str, pos: int, first_names, plain_words, pair: bool = False, strict: bool = False
) -> list[tuple[int, int]]:
    """Spans of the name written right after ``pos`` (after 'Dr.' or a role label): up to 4 name tokens,
    stopping after a token with ',' or a possessive 's' ('Dr. Zzlast's' -> 'Zzlast'); trailing particles and
    English words that are no listed first name dropped ('Dr. Zzlast Trial' keeps 'Trial'); kept when it looks
    like a name. ``pair`` ('Drs.'): '<name> and <name>' gives both."""
    toks = [(pos + m.start(), m.group(0)) for m in re.finditer(r"\S+", text[pos:])][:9]
    run: list[tuple[int, str]] = []
    k = 0
    while k < len(toks) and len(run) < 4:
        a, t = toks[k]
        stop = t.endswith(",")
        t = t.rstrip(",;:")
        if t.endswith(POSSESSIVE_END):
            t, stop = t[:-2], True
        if _name_token(t) is None:
            break
        run.append((a, t))
        k += 1
        if stop:
            break
    nxt = k
    if strict and run:  # after a role label: a first name / initial first, or no English word at all
        head = run[0][1].rstrip(".").casefold()
        if not (len(head) == 1 or head in first_names):
            for n, (_a, t) in enumerate(run):
                if _name_token(t) == "w" and t.casefold() in plain_words:
                    run = run[:n]
                    break
        run = run[:3]
    while run and (
        _name_token(run[-1][1]) == "p"
        or (run[-1][1].casefold() in plain_words and run[-1][1].casefold() not in first_names)
    ):
        run.pop()
    words = [t for _a, t in run]
    out: list[tuple[int, int]] = []
    if words and (
        _is_name(words, first_names, plain_words)
        or any(_name_token(w) == "w" and w.casefold() not in plain_words for w in words)
    ):
        out.append((run[0][0], run[-1][0] + len(words[-1])))
    if pair and out and nxt < len(toks) and toks[nxt][1] in ("and", "&") and nxt + 1 < len(toks):
        out += _name_after(text, toks[nxt + 1][0], first_names, plain_words)
    return out


def degree_title_spans(text: str, first_names, plain_words) -> list[tuple[int, int]]:
    """Sixth / seventh checks (B): character spans of full names, listed or not, merged where they overlap.
    * before a degree ('MD', 'M.D.', 'DO', 'PhD', 'RN'): the longest run of 2-3 name words (particles aside)
      ending right before it whose first word is a listed first name, an initial or no English word; every
      start is tried, so leading ordinary words stay ('Registry John Zzlast, MD' -> 'Registry [..], MD'); a
      'Last, First MD' form counts ('Zz-Jones, Mary MD'); before DO / RN an all-capitals word of 2-4 letters
      never starts a name and the word right before must look like a name ('TAVR PCI DO NOT', 'LAA Closure RN')
    * after the title 'Dr.' / 'Dr' / 'Drs.' (also 'Dr.Zzlast'), or a CMS-style role label ('Professional =',
      'PI:', 'Covered Recipient Physician ='): _name_after ('Drs. X and Y': both); after a role label
      strictly: up to 3 words, a listed first name or an initial first, else no English word at all
      ('SURGEON: TIME UTILIZATION AND ...' stays).
    All-capitals words count ('ZZSMITH JOHN MD'); tags never do."""
    text = text or ""
    toks = [(m.start(), m.end(), m.group(0)) for m in re.finditer(r"\S+", text)]
    out: list[tuple[int, int]] = []
    for k, (_a, _b, tok) in enumerate(toks):
        bare = tok.rstrip(",;:)").casefold()
        if bare in DEGREES and tok[:2] in ("MD", "M.", "DO", "Ph", "RN"):
            weak = bare in ("do", "rn")
            if weak and (
                k == 0
                or _short_caps(toks[k - 1][2].rstrip(","))
                or _name_token(toks[k - 1][2].rstrip(",")) != "w"
            ):
                continue
            run: list[int] = []
            for j in range(k - 1, max(-1, k - 6), -1):
                t = toks[j][2]
                last = False
                if j == k - 1 and t.endswith(","):
                    t = t[:-1]
                elif t.endswith(","):
                    t, last = t[:-1], True  # 'Last, First MD'
                if _name_token(t) is None:
                    break
                run.insert(0, j)
                if last:
                    break
            for s0 in range(len(run)):
                idx = run[s0:]
                words = [toks[j][2].rstrip(",") for j in idx]
                if weak and _short_caps(words[0]):
                    continue
                if 2 <= sum(_name_token(w) == "w" for w in words) <= 3 and _is_name(
                    words, first_names, plain_words
                ):
                    out.append((toks[idx[0]][0], toks[idx[-1]][0] + len(words[-1])))
                    break
    for m in TITLE_AT.finditer(text):
        out += _name_after(
            text, m.end(), first_names, plain_words, pair=(m.group(1) or m.group(2)).casefold() == "drs"
        )
    for m in ROLE_LABEL.finditer(text):
        out += _name_after(text, m.end(), first_names, plain_words, strict=True)
    return _merge(out)


def name_key(words: Iterable[str]) -> str:
    """Key of a name in the hand-kept list (letter runs, case-folded, one space): no name is written."""
    return hashlib.sha256(" ".join(words).casefold().encode()).hexdigest()[:16]


@functools.lru_cache(maxsize=1)
def names_by_hash() -> frozenset[str]:
    """Keys of names redacted wherever they stand (wordlists/names_redacted_by_hash.txt; backstop, D24)."""
    f = DATA_DIR / "names_redacted_by_hash.txt"
    if not f.exists():
        return frozenset()
    return frozenset(
        x.split("\t", 1)[0].strip()
        for x in f.read_text(encoding="utf-8").splitlines()
        if x.strip() and not x.lstrip().startswith("#")
    )


def hashed_name_spans(text: str, keys: frozenset[str]) -> list[tuple[int, int]]:
    """Spans of 2-3 consecutive letter runs whose name_key is listed."""
    if not keys or not text:
        return []
    ws = [(m.start(), m.end(), m.group(0)) for m in re.finditer(r"[^\W\d_]+", text)]
    out = []
    for n in (3, 2):
        for i in range(len(ws) - n + 1):
            if name_key(w for _a, _b, w in ws[i : i + n]) in keys:
                out.append((ws[i][0], ws[i + n - 1][1]))
    return _merge(out)


def redact_degree_names(
    text: str,
    first_names: Iterable[str],
    plain_words: frozenset[str] | set[str],
    removed: set[str] | None = None,
    keys: frozenset[str] = frozenset(),
) -> tuple[str, int]:
    """Sixth / seventh checks (B): each degree_title_spans name and each hand-kept name (by hash) becomes
    '[investigator]'; overlapping spans are merged first."""
    if not text:
        return text, 0
    spans = degree_title_spans(text, first_names, plain_words) + hashed_name_spans(text, keys)
    if not spans:
        return text, 0
    spans = _merge(spans)
    out = text
    for a, b in sorted(spans, reverse=True):
        if removed is not None:
            removed.update(w.casefold().rstrip(".") for w in NAME_TOKEN.findall(out[a:b]) if len(w) > 1)
        out = out[:a] + REDACTED + out[b:]
    return clean_text(out), len(spans)


FUZZY_MIN = 5  # an own / group surname word this long also matches a word one edit away (sixth check)


def one_edit(a: str, b: str) -> bool:
    """a and b differ by exactly one inserted, deleted or replaced letter (Levenshtein distance 1)."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i + 1 :] == b[i + 1 :] if len(a) == len(b) else a[i:] == b[i + 1 :]


def fuzzy_spans(
    text: str, words: Iterable[str], plain_words: frozenset[str] | set[str] = frozenset()
) -> list[tuple[int, int]]:
    """Sixth check: letter-level words (letter runs and their camelCase parts, as surname_spans splits
    them) one edit away from a surname word of FUZZY_MIN+ letters ('Zzqartinsen' for a PI listed as
    'Zzqortinsen'), unless the word is an ordinary English word in ``plain_words``. Tags are never matched."""
    ws = [w for w in {w for w in words if w} if len(w) >= FUZZY_MIN]
    if not text or not ws:
        return []
    tags = [m.span() for m in TAG_RE.finditer(text)]
    cands = sorted(
        set(letter_segments(text)) | {m.span() for m in NAME_TOKEN.finditer(text)},
        key=lambda s: (s[0], -s[1]),
    )
    out: list[tuple[int, int]] = []
    for a, b in cands:
        u = text[a:b].casefold()
        if b - a < FUZZY_MIN - 1 or u in plain_words or any(x <= a < y for x, y in tags):
            continue
        if any(a < y and x < b for x, y in out):
            continue
        if any(one_edit(u, w) for w in ws):
            out.append((a, b))
    return out


def redact_surname_words(
    text: str,
    words: Iterable[str],
    removed: set[str] | None = None,
    plain_words: frozenset[str] | set[str] = frozenset(),
) -> tuple[str, int]:
    """Replace each letter-level occurrence of ``words`` (surname_spans), and each word one edit away from
    a word of FUZZY_MIN+ letters (fuzzy_spans), by '[PI]'."""
    spans = surname_spans(text, words, plain_words)
    spans += [
        f for f in fuzzy_spans(text, words, plain_words) if not any(f[0] < y and x < f[1] for x, y in spans)
    ]
    spans.sort()
    if not spans:
        return text, 0
    out, pos = [], 0
    for a, b in spans:
        out += [text[pos:a], SURNAME_TAG]
        if removed is not None:
            removed.add(text[a:b].casefold())
        pos = b
    return clean_text("".join(out) + text[pos:]), len(spans)


@functools.lru_cache(maxsize=1)
def english_words() -> frozenset[str]:
    """D24 (c): lower-case English words (SCOWL via Debian wamerican, wordlists/README.md)."""
    with gzip.open(DATA_DIR / "english_words.txt.gz", "rt", encoding="utf-8") as fh:
        return frozenset(w for w in (x.strip() for x in fh) if w)


def curated_stop_words() -> frozenset[str]:
    """D24 (c): hand-kept place / institution / ordinary words (wordlists/name_stop_words.txt)."""
    lines = (DATA_DIR / "name_stop_words.txt").read_text(encoding="utf-8").splitlines()
    return frozenset(x.strip().casefold() for x in lines if x.strip() and not x.startswith("#"))


def place_words(names: Iterable[str]) -> set[str]:
    """D24 (c): every word (MIN_SURNAME_WORD+ letters) of teaching-hospital names and cities: 'Davis' of
    'UC Davis Medical Center', 'Joseph' of 'St. Joseph'."""
    return {w for n in names for w in NAME_TOKEN.findall((n or "").casefold()) if len(w) >= MIN_SURNAME_WORD}


def _upper_text(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(c.isupper() for c in letters) >= 0.8 * len(letters)


def lone_word(text: str | None) -> str | None:
    """D24 (c) one-word rule: the single word (letters only) of a study name that has no tag and exactly one
    word ('SOLIS', 'Luna', 'Lum001'), case-folded; None otherwise. A code-like name (CODE_NAME:
    'MGH<Surname>CardioClinicalMR', no spaces, a case step, a modality at the end) is not one word: (c)
    reads its camelCase parts, which never cuts it to nothing (fifth check)."""
    if not text or "[" in text or CODE_NAME.fullmatch(text):
        return None
    words = NAME_TOKEN.findall(text)
    return words[0].casefold() if len(words) == 1 else None


def redact_any_surnames(
    text: str, surnames: frozenset[str] | set[str], stop: frozenset[str] | set[str], any_shape: bool = False
):
    """D24 (c): a word that is the surname (or a surname word, MIN_SURNAME_WORD+ letters, no particle) of
    ANY recipient / PI listed on a device row becomes '[PI]' in a study name when it is written like a name
    (capitalised; an all-capitals word only in an all-capitals text, elsewhere it is an acronym such as
    'NAM') and is not a stop word (company, teaching hospital / city, English, hand-kept). ``any_shape``:
    every case counts (the one-word rule's own-group surnames, StudySurnames.redact).
    Returns (text, words replaced, the replaced words case-folded)."""
    if not text:
        return text, 0, set()
    up = _upper_text(text)
    gone: set[str] = set()

    def rep(m: re.Match) -> str:
        tok = m.group(0)
        w = tok.casefold()
        shaped = any_shape or (up if tok.isupper() else tok[0].isupper())
        if shaped and len(w) >= MIN_SURNAME_WORD and w in surnames and w not in stop:
            gone.add(w)
            return SURNAME_TAG
        return tok

    out = NAME_TOKEN.sub(lambda m: m.group(0) if _in_tag(m) else rep(m), text)
    # fifth check: 'Dr. <surname>s' (a possessive with no apostrophe) after a title
    out = TITLE_POSSESSIVE.sub(lambda m: _possessive(m, surnames, stop, gone), out)
    # fifth check: in a code-like name ('MGH<Surname>CardioClinicalMR': site, PI, topic, modality, no
    # spaces) a Title-case camelCase part is a word too; elsewhere such parts are product names ('MagLev')
    if CODE_NAME.fullmatch(out):
        out = _code_parts(out, surnames, stop, gone)
    n = out.count(SURNAME_TAG) - text.count(SURNAME_TAG)
    return (clean_text(out), n, gone) if n else (text, 0, set())


TITLE_POSSESSIVE = re.compile(r"(?<![^\W\d_])((?:dr|drs|prof)\.?\s+)([A-Z][a-z]{2,})s(?![^\W\d_])", re.I)
CODE_NAME = re.compile(r"[^\s]*[a-z][A-Z][^\s]*(?:CT|MR|CR|AT|AX|PET)")  # no spaces, a case step, modality


def _possessive(m: re.Match, surnames, stop, gone: set[str]) -> str:
    w = m.group(2).casefold()
    if len(w) >= MIN_SURNAME_WORD and w in surnames and w not in stop and m.group(2)[0].isupper():
        gone.add(w)
        return m.group(1) + SURNAME_TAG + "s"
    return m.group(0)


def _code_parts(text: str, surnames, stop, gone: set[str]) -> str:
    out, pos = [], 0
    for a, b in letter_segments(text):
        w = text[a:b]
        if (
            len(w) >= CAPS_INSIDE_MIN
            and w[0].isupper()
            and w[1:].islower()
            and w.casefold() in surnames
            and w.casefold() not in stop
            and not (a > 0 and text[a - 1] == "[")
        ):
            out += [text[pos:a], SURNAME_TAG]
            gone.add(w.casefold())
            pos = b
    return "".join(out) + text[pos:]


def _in_tag(m: re.Match) -> bool:
    """The letters of '[PI]' / '[investigator]' themselves are never a name."""
    s = m.string
    return m.start() > 0 and s[m.start() - 1] == "[" and m.end() < len(s) and s[m.end()] == "]"


class StudySurnames:
    """D24 (b), memory only: the surnames a study name must not keep. One registered study is one node
    (all rows of an NCT) and one study text reads the same on every row that has it, so a study name is
    redacted with the surnames listed on EVERY device row that shares its NCT or its exact study text
    (otherwise 'X [PI] site' next to 'X <surname> site' would show whose name was removed). Company words
    are never redacted; a listed first name directly before '[PI]' is removed with it."""

    def __init__(self, company_names: Iterable[str] = (), extra_stop: Iterable[str] = ()):
        self.company_names = set(company_names)
        self.extra_stop = {w.casefold() for w in extra_stop}  # D24 (c): place, English, hand-kept words
        self.by_text: dict[str, set[str]] = {}
        self.by_nct: dict[str, set[str]] = {}
        self.first_names: set[str] = set()
        self.all_surnames: set[str] = set()  # D24 (c): every listed surname word, any device row
        self.any_rows = self.any_words = 0
        self._stop: frozenset[str] | None = None
        self._name_stop: frozenset[str] | None = None
        self._memo: dict[frozenset, tuple] = {}
        self.plain_words: frozenset[str] = english_words()  # runs that are ordinary words are not split
        self.own_by_record: dict[str, frozenset[str]] = {}  # sixth check: the row's own surname words
        self._done: dict[tuple, tuple] = {}  # redact() results
        self.payer_forms: frozenset[str] = payer_forms()  # hand-kept '<payer word> <division>' forms

    def add_row(self, row: dict) -> None:
        """Every device row (raw dict with NAME_COLUMNS, Name_of_Study, NCT and manufacturer name)."""
        self.company_names.add(
            clean_text(row.get("Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name"))
        )
        people = people_of(row)
        if not people:
            return
        last = {p[2] for p in people}
        rid = (row.get("Record_ID") or "").strip()
        if rid:
            self.own_by_record[rid] = self._own_words(frozenset(last))
        self.first_names.update(w for p in people for w in re.findall(r"\w+", p[0].casefold()) if len(w) >= 2)
        self.all_surnames.update(
            w
            for x in last
            for w in NAME_TOKEN.findall(x.casefold())
            if len(w) >= MIN_SURNAME_WORD and w not in SURNAME_PARTICLES
        )
        key = study_text_key(scrub_free_text(row.get("Name_of_Study")))
        if key:
            self.by_text.setdefault(key, set()).update(last)
        nct = normalize_nct(clean_text(row.get("ClinicalTrials_Gov_Identifier")))
        if nct:
            self.by_nct.setdefault(nct, set()).update(last)

    @property
    def stop(self) -> frozenset[str]:
        if self._stop is None:
            self._stop = frozenset(company_stop_words(self.company_names))
        return self._stop

    @property
    def name_stop(self) -> frozenset[str]:
        """Words the any-surname rule keeps (D24 (c)); a row's own surnames ignore all but company words."""
        if self._name_stop is None:
            self._name_stop = self.stop | frozenset(self.extra_stop)
        return self._name_stop

    def redact(
        self,
        text: str,
        text_key: str,
        nct: str | None,
        record_id: str | None = None,
        payer: str | None = None,
    ) -> tuple[str, int, int, set[str]]:
        """(study name, surnames replaced by '[PI]' - own text / NCT group, then any listed surname,
        D24 (b), (c) - first names removed, the removed words case-folded). Sixth check: the paying
        company's own name words (``payer``) are never a group or other-row surname, only one of the row's
        own people (``record_id``); written as the company's name (protect_payer: the payer's next name word
        or a hand-kept division word after it) the payer's first word always stays."""
        if not text:
            return text, 0, 0, set()
        # a text / NCT whose rows list nobody has no group (add_row skips rows without people)
        names = frozenset(self.by_text.get(text_key, set()) | (self.by_nct.get(nct, set()) if nct else set()))
        exempt = payer_words(payer) - self.own_by_record.get((record_id or "").strip(), frozenset())
        # one result per (text, group, exempt words, payer's first two words): texts repeat on many rows
        key = (text, names, exempt, tuple(NAME_TOKEN.findall((payer or "").casefold())[:2]))
        if key not in self._done:
            rows, words = self.any_rows, self.any_words
            out = self._redact(text, names, exempt, payer)
            self._done[key] = (out, self.any_rows - rows, self.any_words - words)
        else:
            out, dr, dw = self._done[key]
            self.any_rows += dr
            self.any_words += dw
        t, n, f, removed = out
        return t, n, f, set(removed)

    def _redact(
        self, text: str, names: frozenset[str], exempt: frozenset[str], payer: str | None
    ) -> tuple[str, int, int, set[str]]:
        if (names, exempt) not in self._memo:
            # the group's own surnames beat every stop list (company, place, English, hand-kept); the payer's
            # name words only for the row's own people
            self._memo[names, exempt] = (
                (surname_pattern([("", "", x) for x in names], exempt), self._own_words(names) - exempt)
                if names
                else (None, ())
            )
        whole, own = self._memo[names, exempt]
        text, kept = protect_payer(text, payer, self.payer_forms)
        removed: set[str] = set()
        lone = lone_word(text)
        before = text
        text, n = redact_surnames(text, whole)  # whole multi-word surnames first ('Van Der Zzberg')
        if n:
            gone = letter_words(before) - letter_words(text)
            removed |= {w for x in names for w in NAME_TOKEN.findall(x.casefold())} & gone
        # then each surname word at the letter level: '_', digits, camelCase, possessive 's', glued 'MD'
        text, k = redact_surname_words(text, own, removed, self.plain_words)
        n += k
        if lone is None:
            text, m, gone = redact_any_surnames(text, self.all_surnames, self.name_stop | exempt)
            removed |= gone
        else:
            m = 0  # one-word study name: never cut to nothing by (c); own-group words went above
        if m:
            self.any_rows += 1
            self.any_words += m
            n += m
        text, f = redact_first_names(text, self.first_names, self.stop, removed)
        text, d = redact_degree_names(text, self.first_names, self.plain_words, removed, names_by_hash())
        for w in kept:
            text = text.replace(PAYER_MARK, w, 1)
        return text, n + d, f, removed

    def _own_words(self, names: frozenset[str]) -> frozenset[str]:
        """Surname words (MIN_SURNAME_WORD+ letters, no particle) of these surnames, and a multi-word
        surname written without spaces ('De La Cruz' -> 'delacruz'). No stop list: own surnames always go."""
        out = set()
        for x in names:
            ws = NAME_TOKEN.findall(x.casefold())
            out.update(w for w in ws if len(w) >= MIN_SURNAME_WORD and w not in SURNAME_PARTICLES)
            if len(ws) > 1:
                out.add("".join(ws))
        return frozenset(out)


def _wordset(text: str) -> set[str]:
    """Letter-level words (letter_words): '_', digits and camelCase steps split words, so the twin rule
    sees 'Smith' in 'UMMC_Smith_DE_Clinical_CT' or 'Smith2021' (a \\w+ split recorded the whole run)."""
    return letter_words(text)


TAG_SLOT = r"([^\[\]]{1,80}?)"  # what one '[PI]' stands for in another text (no other tag inside)


def anchored(literal_parts: Iterable[str]) -> bool:
    """D24 (b): a tagged text can have a twin only if some word stands outside its tags ('[PI]' and
    '[investigator]' are tags, not words)."""
    return any(re.search(r"\w", re.sub(r"\[(?:PI|investigator)\]", "", x, flags=re.I)) for x in literal_parts)


def close_twins(removed: dict[str, set[str]], texts: Iterable[str]) -> dict[str, str]:
    """D24 (b) twin rule: a study text that reads like a '[PI]' text except that where the tag is it
    still has one of the words that tag removed ('MDA AT [PI]' and 'MDA AT <first> <surname>', from rows
    listing different people) would show whose name was removed; that part becomes '[PI]' too.
    ``removed``: {redacted text: case-folded words its tags removed}. Repeats until nothing changes.
    A text with no word outside its tags ('[PI]', '[PI] - [PI]') has no twin: nothing ties another text to
    it, and its wildcard would match every short study name (fourth rebuild: 8 studies named '[PI]').
    Returns {text: its redacted form} for the texts that change."""
    removed = {t: set(w) for t, w in removed.items()}
    current = set(texts)
    mapping: dict[str, str] = {}
    for _ in range(5):
        changed = False
        for t in sorted(x for x in current if SURNAME_TAG in x and removed.get(x)):
            if t not in current:
                continue
            parts = t.split(SURNAME_TAG)
            if not anchored(parts):
                continue
            rx = re.compile(TAG_SLOT.join(re.escape(x) for x in parts), re.I)
            lit = max(parts, key=len).casefold()
            words = removed[t]
            for u in sorted(current):
                if u == t or (lit and lit not in u.casefold()):
                    continue
                m = rx.fullmatch(u)
                hit = [i for i, g in enumerate(m.groups(), 1) if _wordset(g) & words] if m else []
                if not hit:
                    continue
                # '[PI]' covers the slot up to its LAST removed word (a name before it goes too); what
                # follows stays ('MDA AT <surname> C00237724' -> 'MDA AT [PI] C00237724', not 'MDA AT [PI]')
                out, pos, gone = [], 0, set()
                for i in hit:
                    g = m.group(i)
                    ends = [b for a, b in letter_segments(g) if g[a:b].casefold() in words] + [
                        x.end() for x in NAME_TOKEN.finditer(g) if x.group(0).casefold() in words
                    ]
                    ends = [max(ends)]
                    cut = m.start(i) + ends[-1]
                    gone |= _wordset(u[m.start(i) : cut])
                    out += [u[pos : m.start(i)], SURNAME_TAG]
                    pos = cut
                new = clean_text("".join(out) + u[pos:])
                mapping[u] = new
                removed[new] = removed.get(new, set()) | removed.get(u, set()) | gone
                current.discard(u)
                current.add(new)
                changed = True
        if not changed:
            break

    def final(x: str) -> str:
        while x in mapping:
            x = mapping[x]
        return x

    return {u: final(u) for u in mapping}


def index_people(index: dict[str, set], people: list[tuple[str, str, str]]) -> None:
    """Add people to a {first word of the surname, case-folded: {(first, middle, last)}} index."""
    for person in people:
        words = re.findall(r"\w+", person[2].casefold())
        if words:
            index.setdefault(words[0], set()).add(person)


def redact_known_people(text: str, index: dict[str, set], memo: dict | None = None) -> tuple[str, int]:
    """Second pass (D24): redact the full names of ANY recipient / PI listed on a device row, not only
    the row's own (a study name can name a PI who is listed on another row of the same study)."""
    if not text:
        return text, 0
    if memo is not None and text in memo:
        return memo[text]
    cands = sorted({p for w in set(re.findall(r"\w+", text.casefold())) for p in index.get(w, ())})
    out = redact_people(text, people_pattern(cands)) if cands else (text, 0)
    if memo is not None:
        memo[text] = out
    return out


def norm_category(value: str | None) -> str | None:
    """Therapeutic area / product category: 1,632 raw spellings differ mostly by case and spacing
    (EDA §7). Keep the text, uppercase + collapse spaces; no taxonomy mapping (D10)."""
    v = clean_text(value).upper()
    return v or None


def is_placeholder_name(name: str) -> bool:
    return not name or bool(PLACEHOLDER_NAME_RE.match(name.strip()))


@dataclass
class Mention:
    slot: int
    product_type: str  # "Device" | "Medical Supply"
    name: str
    category: str | None
    covered: bool | None
    pdi_raw: str
    pdi: PdiResult
    names_redacted: int = 0


@dataclass
class Payment:
    record_id: str
    program_year: int
    payment_date: date | None
    amount: Decimal | None
    form: str
    preclinical: bool | None
    related_product: bool | None
    recipient_category: str
    change_type: str
    disputed: bool | None
    publication_date: date | None
    manufacturer_id: str
    manufacturer_name: str
    manufacturer_state: str
    manufacturer_country: str
    hospital_ccn: str
    hospital_cms_id: str
    hospital_name: str
    study_name: str
    nct_raw: str
    nct: str | None
    mentions: list[Mention] = field(default_factory=list)
    names_redacted: int = 0  # people's names removed from the study name (D24); the names are not kept
    surnames_redacted: int = 0  # surnames replaced by '[PI]' in the study name (D24, StudySurnames)
    first_names_redacted: int = 0  # listed first names directly before '[PI]' removed (D24)
    study_text_key: str = ""  # hash of the raw study text: rows sharing it are redacted alike (D24)


def device_mentions(row: dict, people: re.Pattern | None = None) -> list[Mention]:
    out = []
    for i in SLOTS:
        t = clean_text(row.get(SLOT_TEMPLATES["type"].format(i=i)))
        if t.lower() not in DEVICE_TYPES:
            continue
        raw = (row.get(SLOT_TEMPLATES["pdi"].format(i=i)) or "").strip()
        cov = clean_text(row.get(SLOT_TEMPLATES["covered"].format(i=i))).lower()
        name, n = redact_people(scrub_free_text(row.get(SLOT_TEMPLATES["name"].format(i=i))), people)
        out.append(
            Mention(
                slot=i,
                product_type=t.title() if t.lower() == "device" else "Medical Supply",
                name=name,
                category=norm_category(row.get(SLOT_TEMPLATES["category"].format(i=i))),
                covered=True if cov == "covered" else False if cov == "non-covered" else None,
                pdi_raw=raw,
                pdi=classify_pdi(raw),
                names_redacted=n,
            )
        )
    return out


def parse_payment(row: dict) -> Payment | None:
    """Return a Payment for a row naming at least one device / medical supply, else None (D2)."""
    types = [clean_text(row.get(SLOT_TEMPLATES["type"].format(i=i))).lower() for i in SLOTS]
    if not DEVICE_TYPES.intersection(types):
        return None
    listed = people_of(row)  # names stay inside this call (D24)
    people = people_pattern(listed)
    mentions = device_mentions(row, people)
    g = lambda c: clean_text(row.get(c))  # noqa: E731
    nct_raw = g("ClinicalTrials_Gov_Identifier")
    study_raw = scrub_free_text(row.get("Name_of_Study"))
    study_name, redacted = redact_people(study_raw, people)  # surnames: StudySurnames, in transform (D24)
    return Payment(
        record_id=g("Record_ID"),
        program_year=int(g("Program_Year")),
        payment_date=parse_date(g("Date_of_Payment"), ("%m/%d/%Y", "%Y-%m-%d")),
        amount=to_amount(g("Total_Amount_of_Payment_USDollars")),
        form=g("Form_of_Payment_or_Transfer_of_Value"),
        preclinical=yes_no(g("Preclinical_Research_Indicator")),
        related_product=yes_no(g("Related_Product_Indicator")),
        recipient_category=g("Covered_Recipient_Type"),
        change_type=g("Change_Type"),
        disputed=yes_no(g("Dispute_Status_for_Publication")),
        publication_date=parse_date(g("Payment_Publication_Date"), ("%m/%d/%Y", "%Y-%m-%d")),
        manufacturer_id=g("Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID"),
        manufacturer_name=g("Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name"),
        manufacturer_state=g("Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_State"),
        manufacturer_country=g("Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Country"),
        hospital_ccn=g("Teaching_Hospital_CCN"),
        hospital_cms_id=g("Teaching_Hospital_ID"),
        hospital_name=g("Teaching_Hospital_Name"),
        study_name=study_name,
        nct_raw=nct_raw,
        nct=normalize_nct(nct_raw),
        mentions=mentions,
        names_redacted=redacted,
        study_text_key=study_text_key(study_raw),
    )


def study_key(p: Payment) -> tuple[str, str] | None:
    """('nct', NCT########) when the NCT is valid, else ('name', <manufacturer id>|<hash of the ORIGINAL
    study text>); None when there is neither (D12, D28). Keyed on the text before redaction (case and
    spacing ignored), so two studies whose names read alike only after '[PI]' stay two nodes; the IRI is
    a salted hash of this key (iri.study), so it cannot be reversed by guessing names."""
    if p.nct:
        return ("nct", p.nct)
    if p.study_name:
        return ("name", f"{p.manufacturer_id}|{p.study_text_key}")
    return None


def product_key(m: Mention, manufacturer_id: str) -> tuple[str, str] | None:
    """Products are keyed by the GUDID lookup id when the PDI is usable, else by manufacturer + name;
    placeholder / blank names without a usable PDI get no Product node (D9)."""
    if m.pdi.lookup_id:
        return ("di", m.pdi.lookup_id)
    if is_placeholder_name(m.name):
        return None
    return ("name", f"{manufacturer_id}|{m.name.upper()}")
