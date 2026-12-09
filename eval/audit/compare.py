"""Pure comparison and normalisation rules for the independent audit (no I/O, no network).

Each rule is re-implemented from the public source documentation and the sources' DECISIONS.md, not
copied from the pipeline code, so that a shared bug cannot make both sides agree. Unit tests:
``tests/audit/test_compare.py``.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

# ============================================================================ generic
_WS = re.compile(r"\s+")


def norm_ws(value) -> str:
    """Trim and collapse internal whitespace (None -> '')."""
    return _WS.sub(" ", value or "").strip()


def norm_name(value) -> str:
    """Case/space-insensitive key for names (manufacturer, vendor, product)."""
    return norm_ws(value).casefold()


def money_equal(a, b) -> bool:
    """Equal to the cent. Both sides must parse as finite decimals."""
    try:
        da, db = Decimal(str(a).strip()), Decimal(str(b).strip())
    except (InvalidOperation, AttributeError):
        return False
    if not (da.is_finite() and db.is_finite()):
        return False
    return da.quantize(Decimal("0.01")) == db.quantize(Decimal("0.01"))


def us_date_to_iso(value: str | None) -> str | None:
    """CMS dates are MM/DD/YYYY; also accept ISO. Invalid -> None."""
    v = (value or "").strip()
    if not v:
        return None
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(v, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def iso_date_or_none(value: str | None) -> str | None:
    """A valid calendar date in YYYY-MM-DD form, else None (e.g. 2019-02-30 -> None)."""
    v = (value or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return None
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError:
        return None


def yes_no(value) -> bool | None:
    v = (value or "").strip().lower()
    return True if v == "yes" else False if v == "no" else None


# ============================================================================ GS1 / NCT / NPI
def gs1_check_ok(digits: str) -> bool:
    """GS1 mod-10 check digit (works for GTIN-8/12/13/14 because weights run from the right)."""
    if not digits.isdigit() or len(digits) < 2:
        return False
    body, check = digits[:-1], int(digits[-1])
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def expected_di(raw: str | None) -> tuple[str, str | None]:
    """(status, lookup DI) for a reported PDI, following open_payments DECISIONS D6/D7:
    numeric 8/12/13/14 digits with a valid GS1 check digit -> zero-padded GTIN-14; Excel notation ->
    quarantined; alphanumeric (letters AND digits) HIBCC/ICCBBA -> verbatim upper-case; else invalid."""
    s = (raw or "").strip()
    if not s:
        return ("missing", None)
    if re.fullmatch(r"\d+(\.\d+)?[eE][+-]?\d+", s) or re.fullmatch(r"\d+\.\d+", s):
        return ("excel_mangled", None)
    if s.isdigit():
        if len(s) not in (8, 12, 13, 14):
            return ("invalid", None)
        if not gs1_check_ok(s):
            return ("bad_check_digit", None)
        return ("gtin14" if len(s) == 14 else "gtin_padded", s.zfill(14))
    u = s.upper().lstrip("+")
    if (
        re.fullmatch(r"[A-Z0-9][A-Z0-9./-]{5,23}", u)
        and any(c.isalpha() for c in u)
        and any(c.isdigit() for c in u)
    ):
        return ("non_gs1", u)
    return ("invalid", None)


def nct_or_none(raw: str | None) -> str | None:
    v = (raw or "").strip().upper()
    return v if re.fullmatch(r"NCT\d{8}", v) else None


def npi_shaped(value: str | None) -> bool:
    """10 digits, first 1/2, valid Luhn over the 80840 prefix (CMS NPI rule)."""
    v = (value or "").strip()
    if not re.fullmatch(r"[12]\d{9}", v):
        return False
    digits = "80840" + v[:9]
    total = 0
    for i, c in enumerate(reversed(digits)):
        d = int(c)
        if i % 2 == 0:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return (10 - total % 10) % 10 == int(v[9])


# ============================================================================ CMS Open Payments
DEVICE_TYPES = {"device": "Device", "medical supply": "Medical Supply"}
CMS_FIELDS = [
    "record_id",
    "program_year",
    "date_of_payment",
    "total_amount_of_payment_usdollars",
    "applicable_manufacturer_or_applicable_gpo_making_payment_id",
    "applicable_manufacturer_or_applicable_gpo_making_payment_name",
    "form_of_payment_or_transfer_of_value",
    "preclinical_research_indicator",
    "related_product_indicator",
    "covered_recipient_type",
    "change_type",
    "dispute_status_for_publication",
    "payment_publication_date",
    "teaching_hospital_ccn",
    "teaching_hospital_id",
    "name_of_study",
    "clinicaltrials_gov_identifier",
] + [
    f"{c}_{i}"
    for i in range(1, 6)
    for c in (
        "covered_or_noncovered_indicator",
        "indicate_drug_or_biological_or_device_or_medical_supply",
        "product_category_or_therapeutic_area",
        "name_of_drug_or_biological_or_device_or_medical_supply",
        "associated_device_or_medical_supply_pdi",
    )
]
# Personal fields: never requested from the API by the field comparison. Used only by the privacy scan
# (in memory) to prove the graph holds none of these values.
CMS_PERSONAL_PREFIXES = (
    "covered_recipient_npi",
    "covered_recipient_first_name",
    "covered_recipient_last_name",
    "covered_recipient_profile_id",
    "principal_investigator_",
    "recipient_primary_business_street_address",
    "noncovered_recipient_entity_name",
)


def cms_expected(row: dict) -> dict:
    """What the graph should hold for one CMS research row, per the open_payments contract."""
    g = lambda k: norm_ws(row.get(k))  # noqa: E731
    mentions = {}
    for i in range(1, 6):
        t = g(f"indicate_drug_or_biological_or_device_or_medical_supply_{i}").lower()
        if t not in DEVICE_TYPES:
            continue
        pdi_raw = (row.get(f"associated_device_or_medical_supply_pdi_{i}") or "").strip()
        status, di = expected_di(pdi_raw)
        name = g(f"name_of_drug_or_biological_or_device_or_medical_supply_{i}")
        cov = g(f"covered_or_noncovered_indicator_{i}").lower()
        mentions[i] = {
            "type": DEVICE_TYPES[t],
            "name": "" if npi_shaped(name) else name,
            "category": g(f"product_category_or_therapeutic_area_{i}").upper() or None,
            "covered": True if cov == "covered" else False if cov == "non-covered" else None,
            "pdi_raw": pdi_raw or None,
            "pdi_status": status,
            "di": di,
        }
    nct_raw = g("clinicaltrials_gov_identifier")
    study = g("name_of_study")
    return {
        "record_id": g("record_id"),
        "program_year": int(g("program_year")) if g("program_year").isdigit() else None,
        "payment_date": us_date_to_iso(g("date_of_payment")),
        "amount": g("total_amount_of_payment_usdollars"),
        "manufacturer_id": g("applicable_manufacturer_or_applicable_gpo_making_payment_id"),
        "manufacturer_name": g("applicable_manufacturer_or_applicable_gpo_making_payment_name"),
        "form": g("form_of_payment_or_transfer_of_value") or None,
        "preclinical": yes_no(g("preclinical_research_indicator")),
        "related_product": yes_no(g("related_product_indicator")),
        "recipient_category": g("covered_recipient_type") or None,
        "change_type": g("change_type") or None,
        "disputed": yes_no(g("dispute_status_for_publication")),
        "publication_date": us_date_to_iso(g("payment_publication_date")),
        "hospital_ccn": g("teaching_hospital_ccn") or None,
        "hospital_id": g("teaching_hospital_id") or None,
        "study_name": "" if npi_shaped(study) else study,
        "nct": nct_or_none(nct_raw),
        "nct_raw": nct_raw or None,
        "mentions": mentions,
    }


def amount_band(amount: Decimal) -> str:
    if amount < Decimal("1000"):
        return "lt_1k"
    if amount < Decimal("10000"):
        return "1k_10k"
    if amount < Decimal("100000"):
        return "10k_100k"
    return "ge_100k"


# ============================================================================ NVD / KEV / CSAF
def nvd_extract(cve: dict) -> dict:
    """Fields we compare from one NVD API 2.0 ``cve`` object."""
    cwes, other = set(), set()
    for w in cve.get("weaknesses", []) or []:
        for d in w.get("description", []) or []:
            v = (d.get("value") or "").strip()
            if re.fullmatch(r"CWE-\d+", v):
                cwes.add(v)
            elif v:
                other.add(v)
    v3 = []
    for key in ("cvssMetricV31", "cvssMetricV30"):
        for m in (cve.get("metrics") or {}).get(key, []) or []:
            cd = m.get("cvssData") or {}
            v3.append(
                {
                    "version": cd.get("version"),
                    "score": cd.get("baseScore"),
                    "vector": cd.get("vectorString"),
                    "type": m.get("type"),
                    "source": m.get("source"),
                }
            )
    scores = [Decimal(str(m["score"])) for m in v3 if m["score"] is not None]
    return {
        "id": cve.get("id"),
        "published": nvd_ts(cve.get("published")),
        "last_modified": nvd_ts(cve.get("lastModified")),
        "status": cve.get("vulnStatus"),
        "cwes": sorted(cwes),
        "cwe_other": sorted(other),
        "cvss_v3": v3,
        "max_v3": str(max(scores)) if scores else None,
        "vectors": sorted({m["vector"] for m in v3 if m["vector"]}),
    }


def nvd_ts(value: str | None) -> str | None:
    """NVD timestamps have no zone (they are UTC) and milliseconds; normalise to YYYY-MM-DDTHH:MM:SS."""
    v = (value or "").strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", v)
    return m.group(1) if m else None


def graph_ts(value: str | None) -> str | None:
    return nvd_ts((value or "").replace("Z", ""))


def decimal_equal(a, b, places: int = 1) -> bool:
    try:
        q = Decimal(1).scaleb(-places)
        return Decimal(str(a)).quantize(q) == Decimal(str(b)).quantize(q)
    except (InvalidOperation, TypeError):
        return False


def classify_upstream(graph_value, snapshot_value, live_value, equal=lambda a, b: a == b) -> str:
    """Decide why graph and live differ, using the builder's raw snapshot as the tie-breaker:
    - 'match'            graph == live
    - 'changed_upstream' graph == snapshot, snapshot != live (source changed after retrieval)
    - 'our_defect'       graph != snapshot (the transform stored something other than what it read)
    - 'unknown'          no snapshot to decide with."""
    if equal(graph_value, live_value):
        return "match"
    if snapshot_value is _MISSING:
        return "unknown"
    if equal(graph_value, snapshot_value):
        return "changed_upstream"
    return "our_defect"


class _Missing:
    def __repr__(self) -> str:
        return "<missing>"


_MISSING = _Missing()
MISSING = _MISSING


def csaf_extract(doc: dict) -> dict:
    """Own reading of a CSAF 2.0 advisory: ids, dates, CVEs, vendor/product names, scores, remediations."""
    d = doc.get("document", {})
    tr = d.get("tracking", {})
    vendors, products, leaves = set(), set(), {}

    def walk(branches, vendor=None, product=None):
        for b in branches or []:
            cat, name = b.get("category"), norm_ws(b.get("name"))
            v, p = vendor, product
            if cat == "vendor":
                v = name
                vendors.add(name)
            elif cat == "product_name":
                p = name
                products.add((v, name))
            prod = b.get("product")
            if prod and prod.get("product_id"):
                leaves[prod["product_id"]] = (v, p, cat, name)
            walk(b.get("branches"), v, p)

    walk((doc.get("product_tree") or {}).get("branches"))
    vulns = {}
    remediation_total = 0
    for v in doc.get("vulnerabilities", []) or []:
        cve = (v.get("cve") or "").strip()
        rems = v.get("remediations", []) or []
        remediation_total += len(rems)
        scores = []
        for s in v.get("scores", []) or []:
            for key in ("cvss_v3", "cvss_v4", "cvss_v2"):
                c = s.get(key)
                if c:
                    scores.append(
                        (
                            str(c.get("version")),
                            str(Decimal(str(c.get("baseScore")))) if c.get("baseScore") is not None else None,
                            c.get("vectorString"),
                        )
                    )
        cwe = v.get("cwe") or {}
        vulns[cve] = {
            "cwe": cwe.get("id"),
            "scores": sorted(scores, key=str),
            "remediations": len(rems),
            "categories": sorted(r.get("category") for r in rems),
            "known_affected": sorted((v.get("product_status") or {}).get("known_affected", []) or []),
        }
    return {
        "id": tr.get("id"),
        "title": norm_ws(d.get("title")),
        "initial": (tr.get("initial_release_date") or "")[:10] or None,
        "current": (tr.get("current_release_date") or "")[:10] or None,
        "version": str(tr.get("version")) if tr.get("version") is not None else None,
        "revisions": len(tr.get("revision_history", []) or []),
        "cves": sorted(vulns),
        "vendors": sorted(vendors),
        "products": sorted((v or "", p) for v, p in products),
        "leaves": len(leaves),
        "vulns": vulns,
        "remediations": remediation_total,
    }


# ============================================================================ Health Canada
HC_SEVERITY = {
    "DEATH": "SeverityDeath",
    "INJURY": "SeverityInjury",
    "POTENTIAL FOR DEATH/INJURY": "SeverityPotentialDeathInjury",
    "MINIMAL/NO ADVERSE HEALTH CONSEQUENCES": "SeverityMinimal",
    "UNASSIGNED": "SeverityUnassigned",
}
# Published incident type -> (ontology local name, mandatory, voluntary, recall-linked, batch, summary).
# My own reading of the ten published labels (HC glossary), not the transform's table.
HC_TYPES = {
    "mandatory problem report": ("TypeMandatory", True, False, False, False, False),
    "mandatory problem report linked to a recall": ("TypeMandatoryRecall", True, False, True, False, False),
    "voluntary problem report": ("TypeVoluntary", False, True, False, False, False),
    "voluntary problem report linked to a recall": ("TypeVoluntaryRecall", False, True, True, False, False),
    "voluntary and mandatory problem reports": ("TypeVoluntaryAndMandatory", True, True, False, False, False),
    "voluntary and mandatory problem reports linked to a recall": (
        "TypeVoluntaryAndMandatoryRecall",
        True,
        True,
        True,
        False,
        False,
    ),
    "batch entries (compiled foreign mandatory reports)": (
        "TypeBatchForeign",
        True,
        False,
        False,
        True,
        False,
    ),
    "summary mandatory reports": ("TypeSummaryMandatory", True, False, False, False, True),
    "no device licence": ("TypeNoDeviceLicence", None, None, None, None, None),
    "others": ("TypeOther", None, None, None, None, None),
}
HC_ROLES = {
    "MANUFACTURER": "RoleManufacturer",
    "IMPORTER": "RoleImporter",
    "DISTRIBUTOR": "RoleDistributor",
    "HOSPITAL": "RoleHospital",
    "OTHER HEALTH CARE FACILITY": "RoleOtherHealthCareFacility",
    "COMMUNITY": "RoleCommunity",
    "CLINICAL STUDY": "RoleClinicalStudy",
    "MAH": "RoleMarketAuthorizationHolder",
    "OTHER": "RoleOther",
    "UNKNOWN": "RoleUnknown",
}
HC_CODE_TYPES = {
    "Medical Device Problem": "deviceProblem",
    "Health Effect": "healthEffect",
    "Manufacturer Investigation Method": "investigationMethod",
    "Manufacturer Investigation Findings": "investigationFinding",
    "Manufacturer Investigation Conclusion": "investigationConclusion",
    "": "unspecifiedCode",
}


def hc_roles(value: str | None) -> list[str]:
    """'(MANUFACTURER, IMPORTER)' -> ['RoleImporter', 'RoleManufacturer']; unknown words kept as '?WORD'."""
    inner = (value or "").strip().strip("()")
    out = set()
    for part in inner.split(","):
        p = norm_ws(part).upper()
        if p:
            out.add(HC_ROLES.get(p, "?" + p))
    return sorted(out)


def hc_int_or_none(value: str | None) -> int | None:
    v = (value or "").strip()
    return int(v) if re.fullmatch(r"-?\d+", v) else None
