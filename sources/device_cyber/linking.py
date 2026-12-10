"""Name-based candidate links from CSAF vendors/products to the FDA graph (GUDID on FRINK).

Everything here is a CANDIDATE: it becomes a cyber:LinkAssertion node with method, confidence,
evidence and reviewStatus "unreviewed" until a person checks eval/review/device_cyber.csv.

1. vendor -> GUDID company (labeler):
   * ``curated-alias``  (0.85) a vendor string we mapped by hand to a canonical vendor + search names
                        (typos such as "Phillips", compound strings, renamed companies), see VENDORS.
   * ``name-prefix``    (0.75) the normalised vendor name (legal suffixes dropped) is the leading token
                        sequence of the normalised GUDID companyName ("baxter" -> "baxter healthcare corp").
2. product (vendor + product family) -> FDA product code, using only the brands of the matched companies:
   * ``brand-exact``          normalised product == normalised GUDID brandName          (0.90)
   * ``brand-containment``    every distinctive product token occurs in the brand         (0.70)
   * ``brand-overlap``        token Jaccard >= 0.5, or a shared model number + another word (0.50)
   * ``brand-in-product``     every brand token (one of >= 4 letters) occurs in the product
                              ("Medfusion" in "Medfusion 4000 Wireless Syringe Infusion Pump") (0.50)
   Only the best method's brands with the highest token Jaccard are used. confidence = method weight x share of the matched device
   records (distinct, from brand_totals) that carry that product code (a dual-coded device counts for both).
   * ``code-label-keyword``   (0.35) no brand matched; every token of a short FDA product-code label
                              ("Pump, Infusion") occurs in the product name.
3. product -> UDI device records: only for ``brand-exact`` brands with at most MAX_DEVICE_LINKS records.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

MAX_DEVICE_LINKS = 25
WEIGHTS = {
    "curated-alias": Decimal("0.85"),
    "name-prefix": Decimal("0.75"),
    "brand-exact": Decimal("0.90"),
    "brand-containment": Decimal("0.70"),
    "brand-overlap": Decimal("0.50"),
    "brand-in-product": Decimal("0.50"),
    "code-label-keyword": Decimal("0.35"),
}
MIN_SHARE = Decimal("0.05")

# Raw CSAF vendor string -> canonical vendor names (a compound string maps to several vendors).
# Only strings that need a human decision are listed; everything else maps to itself.
VENDORS: dict[str, list[str]] = {
    "Phillips": ["Philips"],  # typo in ICSMA-17-..., same company
    "General Electric (GE)": ["GE Healthcare"],
    "Silex Technology and GE Healthcare": ["Silex Technology", "GE Healthcare"],
    "B. Braun Medical": ["B. Braun"],
    "B. Braun Melsungen AG": ["B. Braun"],
    "Fujifilm": ["FUJIFILM"],
    "FUJIFILM Healthcare Americas Corporation": ["FUJIFILM"],
    "Nextgen Healthcare": ["NextGen Healthcare"],
    "OFFIS DCMTK": ["OFFIS"],
    "Hillrom and ELI, Baxter International Inc.": ["Hillrom", "Baxter"],
    "BMC Medical, 3B Medical": ["BMC Medical", "3B Medical"],
    "Becton, Dickinson and Company (BD)": ["BD"],
    "Natus Medical, Inc. (Natus)": ["Natus Medical"],
    "Quanovate Tech Inc. (operating as Mira / Mira Care)": ["Quanovate Tech"],
    "ENEA, Green Hills Software, ITRON, IP Infusion, and Wind River": [
        "ENEA",
        "Green Hills Software",
        "ITRON",
        "IP Infusion",
        "Wind River",
    ],
}
# A compound vendor string names several vendors, but each product under it belongs to one (or some) of them.
# Pair a product only with its own vendor(s): first matching name prefix (case-insensitive) wins; a product
# with no entry keeps every vendor of the string (BMC/3B Luna, Hillrom/Baxter ELI: both apply). D25.
PRODUCT_VENDORS: dict[str, list[tuple[str, list[str]]]] = {
    "ENEA, Green Hills Software, ITRON, IP Infusion, and Wind River": [  # ICSMA-19-274-01 (URGENT/11)
        ("OSE", ["ENEA"]),
        ("INTEGRITY", ["Green Hills Software"]),
        ("VxWorks", ["Wind River"]),
        ("Ipnet", ["Wind River"]),  # IPnet stack (Interpeak, acquired by Wind River)
        ("Advanced Networking Technology", ["Wind River"]),
        ("ZebOS", ["IP Infusion"]),
        ("", []),  # anything else: no vendor (ITRON is a TRON RTOS specification, not a vendor)
    ],
    "Silex Technology and GE Healthcare": [  # ICSMA-18-128-01
        ("GEH-", ["GE Healthcare", "Silex Technology"]),  # GE-branded, made by Silex
        ("SX-", ["Silex Technology"]),
        ("SD-", ["Silex Technology"]),
    ],
}
# Product nodes that stand for several distinct devices: CISA lists the devices as product_version leaves of
# one product family, so the node (one product family) carries them all. A name-based FDA link would attach
# one device's product codes to all of them, so the linker makes none, and validate fails if one appears
# (guard fda_link_on_multi_device_product). D26.
MULTI_DEVICE_PRODUCTS = frozenset({
    ("Roche Diagnostics", "Point of Care handheld medical devices"),  # Accu-Chek Inform II, CoaguChek, cobas h 232
})  # fmt: skip
# Nodes whose product_version leaves look like model names but were reviewed as one device (version strings,
# options or ids). multi_device_suspects() flags anything not listed here or above, as a warning. D26.
REVIEWED_SINGLE_DEVICE = {
    ("Contec Health", "CMS8000 Patient Monitor Firmware"): "firmware builds of one monitor",
    ("Insulet", "Omnipod Insulin Management System"): "product id / reorder and UDI numbers of one system",
    (
        "Medtronic",
        "MMT-503 Remote Controller",
    ): "versions name the pumps the one remote controller pairs with",
    ("Philips", "Pulsera (718095) and Endura (718075)"): "shipping options; the node name itself names both",
    ("Philips", "Veradius Unity (718132)"): "shipping options of one C-arm",
}
_VERSIONISH = re.compile(
    r"^\s*(vers:|[<>=~*]|v?\.?\d|[a-z]\.\d|all\b|any\b|version|ver\b|prior|before|up to|through|earlier|firmware|"
    r"software|sw\b|fw\b|build|release|rev\b|unknown|n/?a\b)", re.I)  # fmt: skip


def is_multi_device(vendor: str, product: str) -> bool:
    return (vendor, norm(product)) in {(v, norm(p)) for v, p in MULTI_DEVICE_PRODUCTS}


def unreviewed_multi_device_suspects(advisories) -> dict[tuple[str, str], list[str]]:
    reviewed = {(v, norm(p)) for v, p in [*MULTI_DEVICE_PRODUCTS, *REVIEWED_SINGLE_DEVICE]}
    return {k: v for k, v in multi_device_suspects(advisories).items() if (k[0], norm(k[1])) not in reviewed}


def multi_device_suspects(advisories) -> dict[tuple[str, str], list[str]]:
    """(canonical vendor, product) -> model-like names, for product nodes whose product_version leaves are not
    version expressions and differ (e.g. 'Accu-Chek Inform II' / 'CoaguChek XS Plus' under one family)."""
    names: dict[tuple[str, str], set[str]] = defaultdict(set)
    for a in advisories:
        for p in a.products:
            if (
                p.product
                and p.version_kind == "product_version"
                and p.version
                and not _VERSIONISH.match(p.version)
            ):
                for cv in product_vendors(p.vendor, p.product):
                    names[(cv, p.product)].add(p.version)
    return {k: sorted(v) for k, v in sorted(names.items()) if len({norm(x) for x in v}) > 1}


# Canonical vendor -> GUDID companyName prefixes (normalised) when the plain name is not enough.
COMPANY_PREFIXES: dict[str, list[str]] = {
    "BD": ["becton dickinson", "bd", "carefusion"],  # CareFusion (Alaris, Pyxis) is part of BD
    "GE Healthcare": ["ge healthcare", "ge medical systems", "datex ohmeda", "ge ohmeda"],
    "Philips": ["philips"],
    "Medtronic": ["medtronic", "covidien"],  # Valleylab, Puritan Bennett products are labelled Covidien
    "Baxter": ["baxter"],
    "Hillrom": ["hill rom", "welch allyn"],
    "St. Jude Medical": ["st jude medical", "abbott medical"],
    "Abbott Laboratories": ["abbott"],
    "Siemens": ["siemens healthcare", "siemens medical", "siemens healthineers"],
    "Dräger": ["draeger", "drager"],
    "FUJIFILM": ["fujifilm"],
    "B. Braun": ["b braun"],
    "Thermo Fisher": ["thermo fisher"],
    "Johnson & Johnson": ["johnson johnson", "animas"],
    "Roche Diagnostics": ["roche diagnostics"],
    "NIHON KOHDEN": ["nihon kohden"],
    "ZOLL": ["zoll medical", "zoll manufacturing", "zoll circulation"],  # not "Zoll-Dental" (unrelated)
    "Smiths Medical": ["smiths medical", "icu medical"],  # Smiths Medical acquired by ICU Medical (2022)
    "Contec Health": ["contec medical systems"],  # US brand of Contec Medical Systems (CMS8000)
    "Dario Health": ["dariohealth"],
    "Mirion Medical": ["mirion technologies"],
    "SOOIL Developments Co, Ltd.": ["sooil development"],
    "Natus Medical": ["natus"],
}
# Vendors whose CSAF entries are software components, operating systems, network stacks, EHRs or
# open-source DICOM toolkits embedded in / connected to devices. They are not device labelers, so any GUDID
# name match would be a collision: no labeler, product-code or UDI link is ever made for them (D19).
NO_DEVICE_VENDORS = frozenset({
    "OFFIS", "Orthanc", "pydicom", "Open Health Imaging Foundation (OHIF)", "Open Integration Engine",
    "OpenClinic GA", "Wind River", "Green Hills Software", "ENEA", "IP Infusion", "InterSystems Corporation",
    "ITRON",  # TRON RTOS specification named as a vendor in ICSMA-19-274-01
    "NextGen Healthcare",
})  # fmt: skip
_LEGAL = re.compile(
    r"\b(inc|incorporated|llc|l l c|ltd|limited|corp|corporation|co|company|gmbh|ag|sa|s a|plc|bv|b v|"
    r"oy|yhtyma|kg|lp|pte|the|and)\b"
)
_STOP = {
    "system", "systems", "software", "application", "app", "the", "and", "for", "with", "version",
    "versions", "series", "model", "models", "platform", "device", "devices", "medical", "all", "prior",
    "to", "firmware", "of", "vers", "a", "an", "or", "in", "on", "by", "products", "product", "solution",
    "solutions", "family", "android", "ios", "mobile",
}  # fmt: skip
_TM = re.compile(r"[™®©]")


def norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", _TM.sub(" ", text or "")).encode("ascii", "ignore").decode("ascii")
    t = re.sub(r"\([^)]*\)", " ", t.lower())
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def norm_company(text: str) -> str:
    return re.sub(r"\s+", " ", _LEGAL.sub(" ", norm(text))).strip()


def tokens(text: str, drop: set[str] = frozenset()) -> set[str]:
    return {t for t in norm(text).split() if t not in _STOP and t not in drop and len(t) > 1}


def canonical_vendors(raw_vendor: str) -> list[str]:
    return VENDORS.get(raw_vendor, [raw_vendor])


def product_vendors(raw_vendor: str | None, product: str | None) -> list[str]:
    """Canonical vendors a product is paired with: its own vendor(s) under a compound vendor string."""
    if not raw_vendor:
        return []
    for prefix, vendors in PRODUCT_VENDORS.get(raw_vendor, []):
        if (product or "").casefold().startswith(prefix.casefold()):
            return vendors
    return canonical_vendors(raw_vendor)


def vendor_method(raw_vendor: str, canonical: str) -> str:
    return "curated-alias" if raw_vendor in VENDORS or canonical in COMPANY_PREFIXES else "name-prefix"


def company_prefixes(canonical: str) -> list[str]:
    return COMPANY_PREFIXES.get(canonical) or [norm_company(canonical)]


def company_matches(canonical: str, company_name: str) -> bool:
    c = norm_company(company_name)
    for p in company_prefixes(canonical):
        if p and (c == p or c.startswith(p + " ")):
            return True
    return False


@dataclass
class Candidate:
    kind: str  # vendor-company | product-code | product-device
    source_key: tuple  # (canonical vendor,) or (canonical vendor, product)
    target: str  # labeler IRI | product code | device IRI
    method: str
    confidence: Decimal
    evidence: str
    extra: dict = field(default_factory=dict)


def match_vendors(vendors: list[str], companies: list[dict]) -> list[Candidate]:
    """companies: rows {company, labeler, n}. One candidate per (canonical vendor, labeler IRI)."""
    out = []
    for raw in sorted(set(vendors)):
        for can in canonical_vendors(raw):
            if can in NO_DEVICE_VENDORS:
                continue
            by_lab: dict[str, list] = defaultdict(list)
            for row in companies:
                if company_matches(can, row["company"]):
                    by_lab[row["labeler"]].append(row)
            for lab, rows in sorted(by_lab.items()):
                n = sum(int(r["n"]) for r in rows)
                names = "; ".join(sorted({r["company"] for r in rows}))
                out.append(
                    Candidate(
                        "vendor-company",
                        (can,),
                        lab,
                        vendor_method(raw, can),
                        WEIGHTS[vendor_method(raw, can)],
                        f"CSAF vendor '{raw}' ~ GUDID companyName '{names}' ({n} device records)",
                        {"companies": sorted({r["company"] for r in rows}), "devices": n, "raw_vendor": raw},
                    )
                )
    # same canonical vendor from several raw strings -> dedupe
    seen, uniq = set(), []
    for c in out:
        k = (c.source_key, c.target)
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    return uniq


def _brand_method(prod_tokens: set[str], prod_norm: str, brand: str, vendor_tokens: set[str]) -> str | None:
    b_norm = " ".join(t for t in norm(brand).split() if t not in vendor_tokens)
    p_norm = " ".join(t for t in prod_norm.split() if t not in vendor_tokens)
    if p_norm and p_norm == b_norm:
        return "brand-exact"
    bt = tokens(brand, vendor_tokens)
    if not prod_tokens or not bt:
        return None
    if prod_tokens <= bt:
        return "brand-containment"
    shared = prod_tokens & bt
    if len(shared) / len(prod_tokens | bt) >= 0.5:
        return "brand-overlap"
    if len(shared) >= 2 and any(any(ch.isdigit() for ch in t) for t in shared):
        return "brand-overlap"  # shares a model number and another word ("Alaris 8015" ~ "Alaris PCU Model 8015")
    if bt <= prod_tokens and any(len(t) >= 4 and not t.isdigit() for t in bt):
        return "brand-in-product"
    return None


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def match_products(
    products: list[tuple[str, str]],
    vendor_companies: dict[str, set[str]],
    brands: list[dict],
    code_labels: dict[str, str],
    brand_totals: dict[tuple[str, str], int] | None = None,
) -> list[Candidate]:
    """products: (canonical vendor, product family). vendor_companies: canonical vendor -> GUDID company
    names. brands: rows {company, brand, code, n}. code_labels: code -> FDA label."""
    by_company: dict[str, list[dict]] = defaultdict(list)
    for b in brands:
        by_company[b["company"]].append(b)
    short_labels = {}
    for code, label in code_labels.items():
        lt = tokens(label)
        if 2 <= len(lt) <= 3:
            short_labels[code] = lt
    out: list[Candidate] = []
    for vendor, prod in sorted(set(products)):
        if vendor in NO_DEVICE_VENDORS or is_multi_device(vendor, prod):
            continue
        vt = tokens(vendor) | {t for p in company_prefixes(vendor) for t in p.split()}
        pt = tokens(prod, vt)
        pn = norm(prod)
        best_rank = None
        hits: list[tuple[str, dict]] = []
        for comp in sorted(vendor_companies.get(vendor, ())):
            for b in by_company.get(comp, []):
                m = _brand_method(pt, pn, b["brand"], vt)
                if m:
                    hits.append((m, b))
        if hits:
            order = ["brand-exact", "brand-containment", "brand-overlap", "brand-in-product"]
            best_rank = min(order.index(m) for m, _ in hits)
            method = order[best_rank]
            chosen = [b for m, b in hits if m == method]
            # keep only the closest brands (highest token Jaccard) of that method
            jac = {b["brand"]: _jaccard(pt, tokens(b["brand"], vt)) for b in chosen}
            top = max(jac.values())
            chosen = [b for b in chosen if jac[b["brand"]] == top]
            pairs = {(b["company"], b["brand"]) for b in chosen}
            if brand_totals:
                total = sum(brand_totals.get(pr, 0) for pr in pairs)
            else:  # approximation: the most common code's count per brand
                mx: dict[tuple, int] = defaultdict(int)
                for b in chosen:
                    mx[(b["company"], b["brand"])] = max(mx[(b["company"], b["brand"])], int(b["n"]))
                total = sum(mx.values())
            per_code: dict[str, int] = defaultdict(int)
            brands_per_code: dict[str, set] = defaultdict(set)
            for b in chosen:
                per_code[b["code"]] += int(b["n"])
                brands_per_code[b["code"]].add(b["brand"])
            for code, n in sorted(per_code.items(), key=lambda x: (-x[1], x[0])):
                share = min(Decimal(1), Decimal(n) / Decimal(max(total, n)))
                if share < MIN_SHARE and len(per_code) > 3:
                    continue
                bl = sorted(brands_per_code[code])
                out.append(
                    Candidate(
                        "product-code",
                        (vendor, prod),
                        code,
                        method,
                        (WEIGHTS[method] * share).quantize(Decimal("0.01"), ROUND_HALF_UP),
                        f"product '{prod}' ~ GUDID brand(s) {bl[:5]}{' …' if len(bl) > 5 else ''}: "
                        f"{n}/{total} matched device records carry {code} ({code_labels.get(code, '?')})",
                        {"share": share, "devices": n, "brands": bl, "label": code_labels.get(code)},
                    )
                )
            continue
        ptoks = tokens(prod)
        for code, lt in sorted(short_labels.items()):
            if lt <= ptoks:
                out.append(
                    Candidate(
                        "product-code",
                        (vendor, prod),
                        code,
                        "code-label-keyword",
                        WEIGHTS["code-label-keyword"],
                        f"product '{prod}' contains every word of FDA product-code label "
                        f"'{code_labels[code]}' (no GUDID brand of the vendor matched)",
                        {"label": code_labels[code]},
                    )
                )
    return out


def exact_brand_pairs(products, vendor_companies, brands) -> set[tuple[str, str]]:
    """(company, brand) pairs that are brand-exact matches of some product (to fetch device records)."""
    pairs = set()
    by_company: dict[str, set] = defaultdict(set)
    for b in brands:
        by_company[b["company"]].add(b["brand"])
    for vendor, prod in set(products):
        vt = tokens(vendor) | {t for p in company_prefixes(vendor) for t in p.split()}
        pt = tokens(prod, vt)
        for comp in vendor_companies.get(vendor, ()):
            for brand in by_company.get(comp, ()):
                if _brand_method(pt, norm(prod), brand, vt) == "brand-exact":
                    pairs.add((comp, brand))
    return pairs


def device_candidates(products, vendor_companies, devices: list[dict]) -> list[Candidate]:
    """product -> UDI device record, only for brand-exact (company, brand) pairs fetched into devices.tsv."""
    by_pair: dict[tuple, list[dict]] = defaultdict(list)
    for d in devices:
        by_pair[(d["company"], d["brand"])].append(d)
    out = []
    for vendor, prod in sorted(set(products)):
        if vendor in NO_DEVICE_VENDORS or is_multi_device(vendor, prod):
            continue
        vt = tokens(vendor) | {t for p in company_prefixes(vendor) for t in p.split()}
        pt = tokens(prod, vt)
        for (comp, brand), rows in sorted(by_pair.items()):
            if comp not in vendor_companies.get(vendor, ()):
                continue
            if _brand_method(pt, norm(prod), brand, vt) != "brand-exact":
                continue
            for d in rows:
                out.append(
                    Candidate(
                        "product-device",
                        (vendor, prod),
                        d["device"],
                        "brand-exact",
                        WEIGHTS["brand-exact"],
                        f"product '{prod}' == GUDID brand '{brand}' of '{comp}' ({len(rows)} device records; "
                        f"product codes {d['codes']})",
                        {"di": d.get("di"), "codes": d["codes"].split(), "brand": brand, "company": comp},
                    )
                )
    return out
