"""Pure parsing rules for CMS Open Payments research-payment rows (no I/O, no network).

Every keep/drop/clean rule here is tied to a finding in eda/EDA.md and recorded in DECISIONS.md.
Personal data never enters this module: ``KEEP_COLUMNS`` is the only list of columns read from the CSV
(``usecols``), and it contains no ``Covered_Recipient_*`` name/NPI/profile/address/specialty/licence
column, no ``Principal_Investigator_*`` column, no ``Recipient_*`` address column,
no ``Noncovered_Recipient_Entity_Name`` (D4) and no ``Context_of_Research`` (D5).

The one exception is ``NAME_COLUMNS`` (covered recipient and PI first/middle/last names): they are read
only so that ``redact_people`` can remove those names from the same row's free-text study and product
names (D24). They are used inside ``parse_payment`` and never stored, pickled or written.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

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


def surname_pattern(people: list[tuple[str, str, str]]) -> re.Pattern | None:
    """Surnames of these people on their own (D24, conservative default): the whole surname
    ('De La Cruz', 'Smith-Jones') and each of its words of at least MIN_SURNAME_WORD letters that is not
    a name particle ('Cruz', 'Smith', 'Jones'). Case-insensitive, whole words only."""
    alts = set()
    for _first, _middle, last in people:
        words = re.findall(r"\w+", last)
        if len(words) > 1:
            alts.add(_words(last))
        alts.update(
            re.escape(w)
            for w in words
            if len(w) >= MIN_SURNAME_WORD and w.casefold() not in SURNAME_PARTICLES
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
    surnames_redacted: int = 0  # own surnames replaced by '[PI]' in the study name (D24)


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
    study_name, redacted = redact_people(scrub_free_text(row.get("Name_of_Study")), people)
    study_name, surnames = redact_surnames(study_name, surname_pattern(listed))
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
        surnames_redacted=surnames,
    )


def study_key(p: Payment) -> tuple[str, str] | None:
    """('nct', NCT########) when the NCT is valid, else ('name', <manufacturer id>|<UPPER name>);
    None when there is neither (D12)."""
    if p.nct:
        return ("nct", p.nct)
    if p.study_name:
        return ("name", f"{p.manufacturer_id}|{p.study_name.upper()}")
    return None


def product_key(m: Mention, manufacturer_id: str) -> tuple[str, str] | None:
    """Products are keyed by the GUDID lookup id when the PDI is usable, else by manufacturer + name;
    placeholder / blank names without a usable PDI get no Product node (D9)."""
    if m.pdi.lookup_id:
        return ("di", m.pdi.lookup_id)
    if is_placeholder_name(m.name):
        return None
    return ("name", f"{manufacturer_id}|{m.name.upper()}")
