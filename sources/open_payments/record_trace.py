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


def surname_regex(people: list[tuple[str, str, str]]) -> re.Pattern | None:
    """Over norm_words() text: a whole surname, or one of its words of SURNAME_MIN+ letters that is not
    a particle (what must not be left in a study name, D24)."""
    alts = set()
    for _first, _mid, last in people:
        words = norm_words(last).split()
        if len(words) > 1:
            alts.add(re.escape(" ".join(words)))
        alts.update(re.escape(w) for w in words if len(w) >= SURNAME_MIN and w not in PARTICLES)
    return (
        re.compile(r"(?<!\w)(?:" + "|".join(sorted(alts, key=len, reverse=True)) + r")(?!\w)")
        if alts
        else None
    )


def names_surname(text: str | None, srx: re.Pattern | None) -> bool:
    return bool(text and srx and srx.search(norm_words(text)))


def redacted_matches(
    graph: str | None, raw: str | None, rx: re.Pattern | None, srx: re.Pattern | None = None
) -> bool:
    """The graph's free text equals the raw text with this row's people (and only them) replaced:
    full names by '[investigator]', and - in study names (srx given) - surnames by '[PI]'; no full name
    (nor, with srx, surname) of them is left."""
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
    want = [rx if t == REDACTED else srx for t in parts[1::2]]
    return all(w is not None and w.fullmatch(norm_words(g)) for w, g in zip(want, m.groups(), strict=True))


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


# ----------------------------------------------------------------- sampling (plain csv module)
def sample_rows(
    raw_files: dict[str, Path],
    n: int = 200,
    seed: int = 20261209,
    min_per_stratum: int = 3,
    nct_surnames: dict[str, set] | None = None,
):
    """Stratified (year x PDI status) seeded sample of raw device rows. Reservoirs per stratum keep the
    scan to one pass; allocation = min(size, min_per_stratum) each, the rest proportional to size.
    nct_surnames (memory only) collects the surnames listed on every device row of each NCT: rows of one
    registered study share its node, so their names are redacted with all of them (D24)."""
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
                if nct_surnames is not None:
                    nct = nct_of(clean(row.get("ClinicalTrials_Gov_Identifier")))
                    if nct:
                        nct_surnames.setdefault(nct, set()).update(p[2] for p in row_people(row))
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
            ok = any(redacted_matches(n, e["study"], e["people"], srx) for n in names) or (
                len(names) >= NAME_CAP
            )
            ck.eq(rid, "study name kept on the study node (own people redacted)", ok, True)
        for n in vals(linked.get(st[0]) if len(st) == 1 else None, "studyName"):
            if names_person(n["value"], e["people"]):
                ck.eq(rid, "no own recipient / PI name in the study's names", False, True)
            if names_surname(n["value"], e["surnames"]):
                ck.eq(rid, "no own recipient / PI surname in the study's names", False, True)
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


def run_trace(raw_files: dict[str, Path], bindings: Bindings, n: int = 200, seed: int = 20261209) -> dict:
    nct_surnames: dict[str, set] = {}
    picked, strata = sample_rows(raw_files, n=n, seed=seed, nct_surnames=nct_surnames)
    rows = [r for _, r in picked]
    samples = [expected(r) for r in rows]
    for e in samples:  # a registered study's names are redacted with every surname listed on its rows
        if e["nct"] in nct_surnames:
            e["study_surnames"] = surname_regex([("", "", x) for x in nct_surnames[e["nct"]]])
    del nct_surnames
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
