"""Independent audit of the open_payments graph against the live CMS Open Payments API and GUDID.

1. 300 payments drawn from the graph (seeded, stratified 5 program years x 4 amount bands x 15) are
   fetched live from the CMS datastore (only non-personal columns are requested) and compared field by
   field: manufacturer, amount to the cent, date, year, every device slot (type, name, category, PDI,
   PDI status, normalised DI), NCT, study name, and the other kept payment fields.
2. Completeness: device-row counts per program year from the live API vs the graph; 100 device rows
   drawn from the live API at seeded offsets must exist in the graph.
3. Privacy: predicate inventory of the whole graph, and a whole-graph scan of the N-Triples for every
   recipient / investigator NPI, full name, street address and non-covered entity name found in the
   device rows of the raw CMS files (values held in memory only; the report gives counts, never values).
4. GUDID: 200 seeded op:udiIdentifier links re-checked on FRINK (identifier exists, its device's product
   codes == the graph's ProductCodeLinks) and on the live AccessGUDID API; plus 60 usable PDIs the
   graph left unresolved, to look for missed links.
"""

from __future__ import annotations

import argparse
import re
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import compare as C
from auditlib import (
    DEFAULT_SEED,
    DRKG_ROOT,
    Http,
    JsonCache,
    Sparql,
    Tallies,
    batched,
    loaded_runs,
    log,
    seeded_sample,
    stratified_sample,
    utc_now,
    values_clause,
    write_json,
)
from graphutil import describe, many, one

OP = "https://bmedesign.org/open-payments-kg/ns/"
CORE = "https://bmedesign.org/core/ns/"
EX = "https://bmedesign.org/medical-device-kg/ns/"
PREFIXES = f"PREFIX op: <{OP}>\nPREFIX core: <{CORE}>\nPREFIX ex: <{EX}>\n"
CMS_METASTORE = "https://openpaymentsdata.cms.gov/api/1/metastore/schemas/dataset/items"
CMS_QUERY = "https://openpaymentsdata.cms.gov/api/1/datastore/query/{dataset}/0"
FRINK = "https://apps.okn.us/medical-device-kg/sparql"
ACCESSGUDID = "https://accessgudid.nlm.nih.gov/api/v3/devices/lookup.json"
YEARS = (2021, 2022, 2023, 2024, 2025)
PER_STRATUM = 15  # 5 years x 4 bands x 15 = 300
DEVICE_TYPES = ["Device", "Medical Supply"]


# ------------------------------------------------------------------------------------------- CMS API
def cms_datasets(http: Http) -> dict[int, dict]:
    items = http.get(CMS_METASTORE).json()
    out = {}
    for it in items:
        m = re.fullmatch(r"(\d{4}) Research Payment Data", (it.get("title") or "").strip())
        if m:
            out[int(m.group(1))] = {"id": it["identifier"], "modified": it.get("modified")}
    return out


def device_condition() -> dict:
    return {
        "groupOperator": "or",
        "conditions": [
            {
                "property": f"indicate_drug_or_biological_or_device_or_medical_supply_{i}",
                "value": DEVICE_TYPES,
                "operator": "in",
            }
            for i in range(1, 6)
        ],
    }


def cms_post(http: Http, dataset: str, body: dict) -> dict:
    body = {**body, "schema": False}
    r = http.post(CMS_QUERY.format(dataset=dataset), json=body)
    r.raise_for_status()
    return r.json()


def cms_rows_by_id(http: Http, cache: JsonCache, dataset: str, ids: list[str]) -> dict[str, list[dict]]:
    """record_id -> list of live rows (more than one would itself be a finding). Non-personal columns only."""
    out: dict[str, list[dict]] = defaultdict(list)
    for chunk in batched(sorted(ids), 50):
        key = f"cms-rows|{dataset}|{','.join(chunk)}"
        rows = cache.get_value(key)
        if rows is None:
            j = cms_post(
                http,
                dataset,
                {
                    "conditions": [{"property": "record_id", "value": chunk, "operator": "in"}],
                    "properties": C.CMS_FIELDS,
                    "limit": 500,
                },
            )
            rows = [{k: r.get(k) for k in C.CMS_FIELDS} for r in j.get("results", [])]
            cache.put(key, rows)
        for r in rows:
            out[str(r["record_id"])].append(r)
    return out


# ------------------------------------------------------------------------------------------- graph
def graph_payment_index(sp: Sparql) -> list[dict]:
    q = (
        PREFIXES
        + """SELECT ?rid ?y ?a WHERE { ?p a op:ResearchPayment ; core:sourceRecordId ?rid ;
        op:programYear ?y ; op:amountUSD ?a }"""
    )
    rows = sp.select(q)
    return [{"rid": r["rid"], "year": int(r["y"][:4]), "amount": Decimal(r["a"])} for r in rows]


def graph_payment_bundle(sp: Sparql, rids: list[str]) -> dict[str, dict]:
    """For each record id: payment node, its mentions, manufacturer, study, hospital, products, links."""
    q = (
        PREFIXES
        + "SELECT ?rid ?p WHERE { "
        + values_clause("rid", rids)
        + " ?p a op:ResearchPayment ; core:sourceRecordId ?rid }"
    )
    pay_iri = {}
    for r in sp.select(q):
        pay_iri.setdefault(r["rid"], []).append(r["p"])
    all_pay = [i for v in pay_iri.values() for i in v]
    pays = describe(sp, all_pay)
    second = set()
    for n in pays.values():
        for pred in ("mentionsDevice", "paidBy", "forStudy", "teachingHospital"):
            second.update(n.get(pred, []))
    nodes = describe(sp, sorted(second))
    products = {p for n in nodes.values() for p in n.get("ofProduct", [])}
    prod_nodes = describe(sp, sorted(products))
    links: dict[str, list[dict]] = defaultdict(list)
    if products:
        for chunk in batched(sorted(products), 80):
            q = (
                PREFIXES
                + "SELECT ?prod ?code ?u ?dev WHERE { "
                + values_clause("prod", chunk, iri=True)
                + " ?l a op:ProductCodeLink ; op:linkSubject ?prod ; op:productCode ?code ."
                " OPTIONAL { ?l op:viaUdiIdentifier ?u } OPTIONAL { ?l op:viaGudidDevice ?dev } }"
            )
            for r in sp.select(q):
                links[r["prod"]].append(r)
    out = {}
    for rid, iris in pay_iri.items():
        out[rid] = {
            "payment_iris": iris,
            "payment": pays[iris[0]],
            "nodes": nodes,
            "products": prod_nodes,
            "links": links,
        }
    return out


# ------------------------------------------------------------------------------------------- compare
def compare_payment(t: Tallies, rid: str, exp: dict, bundle: dict | None) -> None:
    if bundle is None:
        t.add("present_in_graph", False, record_id=rid)
        return
    t.add("present_in_graph", len(bundle["payment_iris"]) == 1, record_id=rid, iris=bundle["payment_iris"])
    p = bundle["payment"]
    nodes = bundle["nodes"]

    def chk(field, expected, got, ok=None):
        if expected in (None, "") and got in (None, ""):
            t.add(field, None)
            return
        t.add(field, (expected == got) if ok is None else ok, record_id=rid, live=expected, graph=got)

    chk(
        "program_year", exp["program_year"], int(one(p, "programYear")[:4]) if one(p, "programYear") else None
    )
    chk("payment_date", exp["payment_date"], one(p, "paymentDate"))
    g_amt = one(p, "amountUSD")
    chk("amount_to_cent", exp["amount"], g_amt, ok=C.money_equal(exp["amount"], g_amt))
    man = nodes.get(one(p, "paidBy") or "", {})
    chk("manufacturer_id", exp["manufacturer_id"], one(man, "cmsManufacturerId"))
    names = {C.norm_name(x) for x in many(man, "label") + many(man, "alternateName")}
    chk(
        "manufacturer_name",
        exp["manufacturer_name"],
        one(man, "label"),
        ok=C.norm_name(exp["manufacturer_name"]) in names,
    )
    chk("form_of_payment", exp["form"], one(p, "formOfPayment"))
    for fld, pred in (("preclinical", "preclinicalResearch"), ("related_product", "relatedProductIndicator")):
        gv = one(p, pred)
        chk(fld, exp[fld], None if gv is None else gv == "true")
    gd = one(p, "disputed")
    chk("disputed", exp["disputed"], None if gd is None else gd == "true")
    chk("recipient_category", exp["recipient_category"], one(p, "recipientCategory"))
    chk("change_type", exp["change_type"], one(p, "changeType"))
    chk("publication_date", exp["publication_date"], one(p, "publicationDate"))
    hosp = nodes.get(one(p, "teachingHospital") or "", None)
    chk("teaching_hospital_ccn", exp["hospital_ccn"], one(hosp, "ccn"))
    chk("teaching_hospital_id", exp["hospital_id"], one(hosp, "cmsTeachingHospitalId"))
    # study / NCT
    study = nodes.get(one(p, "forStudy") or "", None)
    chk("nct", exp["nct"], one(study, "nctId"))
    if exp["nct"] is None and exp["nct_raw"]:
        chk("reported_trial_identifier", exp["nct_raw"], one(p, "reportedTrialIdentifier"))
    if exp["study_name"]:
        g_names = many(study, "studyName")
        t.add(
            "study_name",
            C.norm_name(exp["study_name"]) in {C.norm_name(x) for x in g_names},
            record_id=rid,
            live=exp["study_name"],
            graph=g_names[:5],
            graph_names_on_study_node=len(g_names),
        )
    else:
        t.add("study_name", None)
    # device slots
    mentions = {int(one(nodes[m], "slot")): nodes[m] for m in many(p, "mentionsDevice") if m in nodes}
    chk("device_slots", sorted(exp["mentions"]), sorted(mentions))
    chk("device_mention_count", len(exp["mentions"]), int(one(p, "deviceMentionCount") or -1))
    for slot, em in exp["mentions"].items():
        gm = mentions.get(slot)
        if gm is None:
            continue
        tag = f"{rid}#{slot}"
        for fld, exp_v, got in (
            ("device_type", em["type"], one(gm, "productType")),
            ("device_name", em["name"] or None, one(gm, "productName")),
            ("device_category", em["category"], one(gm, "productCategory")),
            ("device_pdi_reported", em["pdi_raw"], one(gm, "reportedPDI")),
            ("device_pdi_status", em["pdi_status"], one(gm, "pdiStatus")),
            ("device_normalized_di", em["di"], one(gm, "normalizedDI")),
        ):
            if exp_v in (None, "") and got in (None, ""):
                t.add(fld, None)
            else:
                t.add(fld, exp_v == got, record_id=tag, live=exp_v, graph=got)
        gc = one(gm, "coveredProduct")
        chk("device_covered_indicator", em["covered"], None if gc is None else gc == "true")


# ------------------------------------------------------------------------------------------- privacy
PERSONAL_PRED = re.compile(
    r"npi|first.?name|last.?name|middle|surname|investigator|physician|street|address|zip|postal|"
    r"specialt|licen[cs]e|profile.?id|recipient(?!category)",
    re.I,
)


def predicate_inventory(sp: Sparql) -> dict:
    rows = sp.select("SELECT ?p (COUNT(*) AS ?n) WHERE { ?s ?p ?o } GROUP BY ?p ORDER BY ?p")
    preds = {r["p"]: int(r["n"]) for r in rows}
    flagged = {p: n for p, n in preds.items() if PERSONAL_PRED.search(p.rsplit("/", 1)[-1])}
    return {"predicates": preds, "flagged_personal_looking": flagged, "triples": sum(preds.values())}


def _raw_personal_values(raw_dir: Path) -> tuple[dict[str, set[str]], dict]:
    """Personal values of every device row in the raw CMS research CSVs (memory only)."""
    import pandas as pd

    cats: dict[str, set[str]] = {
        "npi": set(),
        "full_name": set(),
        "street_address": set(),
        "noncovered_entity_name": set(),
    }
    stats = {}
    for f in sorted(raw_dir.glob("OP_DTL_RSRCH_PGYR*.csv")):
        head = pd.read_csv(f, nrows=0).columns.tolist()
        want = [
            c
            for c in head
            if c.startswith("Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_")
            or c in ("Record_ID", "Covered_Recipient_NPI", "Noncovered_Recipient_Entity_Name")
            or c in ("Covered_Recipient_First_Name", "Covered_Recipient_Last_Name")
            or c == "Recipient_Primary_Business_Street_Address_Line1"
            or re.fullmatch(
                r"Principal_Investigator_\d_(NPI|First_Name|Last_Name|Business_Street_Address_Line1)", c
            )
        ]
        n_dev = 0
        for ch in pd.read_csv(f, usecols=want, dtype=str, keep_default_na=False, chunksize=200_000):
            tcols = [c for c in ch.columns if c.startswith("Indicate_Drug")]
            mask = False
            for c in tcols:
                mask = mask | ch[c].str.strip().str.lower().isin(["device", "medical supply"])
            d = ch[mask]
            n_dev += len(d)
            for c in [c for c in d.columns if c.endswith("NPI")]:
                cats["npi"].update(v.strip() for v in d[c] if re.fullmatch(r"\d{10}", v.strip()))
            prefixes = ["Covered_Recipient_"] + [f"Principal_Investigator_{i}_" for i in range(1, 6)]
            for pre in prefixes:
                fc, lc = pre + "First_Name", pre + "Last_Name"
                if fc in d.columns and lc in d.columns:
                    for fn, ln in zip(d[fc], d[lc], strict=True):
                        fn, ln = C.norm_ws(fn), C.norm_ws(ln)
                        if len(fn) >= 2 and len(ln) >= 2:
                            cats["full_name"].add(f"{fn} {ln}")
                            cats["full_name"].add(f"{ln}, {fn}")
            for c in [c for c in d.columns if c.endswith("Street_Address_Line1")]:
                cats["street_address"].update(
                    C.norm_ws(v) for v in d[c] if len(C.norm_ws(v)) >= 8 and re.search(r"\d", v)
                )
            if "Noncovered_Recipient_Entity_Name" in d.columns:
                cats["noncovered_entity_name"].update(
                    C.norm_ws(v) for v in d["Noncovered_Recipient_Entity_Name"] if len(C.norm_ws(v)) >= 8
                )
        stats[f.name] = n_dev
    return cats, stats


def _ngrams(text: str, max_n: int) -> set[str]:
    toks = text.split()
    return {" ".join(toks[i : i + n]) for n in range(1, max_n + 1) for i in range(len(toks) - n + 1)}


_NT_LITERAL = re.compile(r'^<([^>]*)>\s+<([^>]*)>\s+"((?:[^"\\]|\\.)*)"')
_TEN_DIGITS = re.compile(r"(?<!\d)\d{10}(?!\d)")
_RECORD_IRI = re.compile(r"/id/(?:payment|device-mention)/(\d+)")


def _literal_grams(text: str, max_n: int) -> set[str]:
    """Case-folded word n-grams of a literal, with and without punctuation, so 'Last, First' and
    'First Last' inside longer text both match."""
    text = C.norm_ws(text)
    grams = _ngrams(re.sub(r"[^\w,&'.-]+", " ", text), max_n) | _ngrams(text, max_n)
    grams |= _ngrams(re.sub(r"[^\w]+", " ", text), max_n)
    return {g.casefold() for g in grams}


def scan_literals(lines, cats: dict[str, set[str]], progress_every: int = 0) -> dict:
    """Stream N-Triples lines once. NPIs: every 10-digit token anywhere in the line (IRIs included) is
    looked up in the raw NPI set. Names, addresses, entity names: case-folded word n-grams of each literal
    are looked up in the raw value sets (O(1) per gram); results are memoised per distinct literal.
    Returns counts, predicates and subjects only, never values."""
    import time

    npis = cats.get("npi") or set()
    folded = {k: {C.norm_ws(v).casefold() for v in vs} for k, vs in cats.items() if k != "npi"}
    max_n = {k: max((len(v.split()) for v in vs), default=1) for k, vs in folded.items()}
    top_n = min(max(max_n.values(), default=1), 12)  # values longer than 12 words are matched by prefix
    hits = {
        k: {"confirmed": 0, "by_predicate": Counter(), "subjects": set()}
        for k in [*cats, "npi_equal_to_record_id"]
    }
    memo: dict[str, tuple] = {}
    n_lines = n_lit = 0
    t0 = time.monotonic()

    def hit(k, subj, pred):
        h = hits[k]
        h["confirmed"] += 1
        h["by_predicate"][pred.rsplit("/", 1)[-1]] += 1
        if len(h["subjects"]) < 200:
            h["subjects"].add(subj)

    for ln in lines:
        n_lines += 1
        if progress_every and n_lines % progress_every == 0:
            log(f"  privacy scan: {n_lines:,} lines, {time.monotonic() - t0:.0f} s")
        if npis:
            toks = {t for t in _TEN_DIGITS.findall(ln) if t in npis}
            if toks:
                rec_ids = set(_RECORD_IRI.findall(ln))  # CMS Record_IDs share the 10-digit space with NPIs
                parts = ln.split(" ", 2)
                k = "npi" if toks - rec_ids else "npi_equal_to_record_id"
                hit(k, parts[0].strip("<>"), parts[1].strip("<>") if len(parts) > 1 else "?")
        m = _NT_LITERAL.match(ln)
        if not m:
            continue
        n_lit += 1
        lit = m.group(3)
        found = memo.get(lit)
        if found is None:
            text = lit.replace("\\n", " ").replace('\\"', '"')
            found = ()
            if any(c.isalpha() for c in text):
                grams = _literal_grams(text, top_n)
                found = tuple(k for k, vs in folded.items() if not grams.isdisjoint(vs))
            if len(memo) < 3_000_000:
                memo[lit] = found
        for k in found:
            hit(k, m.group(1), m.group(2))
    return {
        "lines": n_lines,
        "literal_lines": n_lit,
        "distinct_literals_memoised": len(memo),
        "scan_seconds": round(time.monotonic() - t0, 1),
        "hits": {
            k: {
                "confirmed": h["confirmed"],
                "by_predicate": dict(h["by_predicate"]),
                "subjects": sorted(h["subjects"]),
            }
            for k, h in hits.items()
        },
    }


def privacy_scan(raw_dir: Path, nt_files: list[Path]) -> dict:
    """Whole-graph scan. Returns counts per category and the subject/predicate of each hit, no values."""
    cats, dev_rows = _raw_personal_values(raw_dir)
    result = {
        "raw_dir": str(raw_dir),
        "device_rows_scanned": dev_rows,
        "distinct_values": {k: len(v) for k, v in cats.items()},
        "nt_files": [str(f) for f in nt_files],
    }

    def lines():
        for f in nt_files:
            with open(f, encoding="utf-8", errors="replace") as fh:
                yield from fh

    result.update(scan_literals(lines(), cats, progress_every=2_000_000))
    return result


# ------------------------------------------------------------------------------------------- GUDID
def frink_identifiers(fr: Sparql, dis_iris: list[str]) -> dict[str, dict]:
    """UDI identifier IRI -> {identifierId, devices, product_codes} on FRINK."""
    out: dict[str, dict] = {}
    for chunk in batched(sorted(dis_iris), 40):
        q = (
            PREFIXES
            + "SELECT ?u ?id ?dev ?pc WHERE { "
            + values_clause("u", chunk, iri=True)
            + " ?u ex:identifierId ?id . OPTIONAL { ?dev ex:hasIdentifier ?u . OPTIONAL { ?dev ex:hasProductCode ?pc } } }"
        )
        for r in fr.select(q):
            d = out.setdefault(r["u"], {"identifierId": set(), "devices": set(), "product_codes": set()})
            d["identifierId"].add(r["id"])
            if r["dev"]:
                d["devices"].add(r["dev"])
            if r["pc"]:
                d["product_codes"].add(r["pc"].rsplit("/", 1)[-1].upper())
    return out


def frink_by_id(fr: Sparql, ids: list[str]) -> dict[str, set[str]]:
    """identifierId literal -> set of product codes (for the missed-link check)."""
    out: dict[str, set[str]] = {}
    for chunk in batched(sorted(ids), 40):
        q = (
            PREFIXES
            + "SELECT ?id ?pc WHERE { "
            + values_clause("id", chunk)
            + " ?u ex:identifierId ?id . OPTIONAL { ?dev ex:hasIdentifier ?u ; ex:hasProductCode ?pc } }"
        )
        for r in fr.select(q):
            s = out.setdefault(r["id"], set())
            if r["pc"]:
                s.add(r["pc"].rsplit("/", 1)[-1].upper())
    return out


def accessgudid(http: Http, cache: JsonCache, di: str) -> dict | None:
    key = f"accessgudid|{di}"
    got = cache.get(key)
    if got is not None:
        return got["value"]
    r = http.get(ACCESSGUDID, params={"di": di})
    if r.status_code == 404:
        val = {"found": False}
    else:
        r.raise_for_status()
        j = r.json()
        dev = (j.get("gudid") or {}).get("device") or {}
        codes = (dev.get("productCodes") or {}).get("fdaProductCode") or []
        if isinstance(codes, dict):
            codes = [codes]
        ids = (dev.get("identifiers") or {}).get("identifier") or []
        if isinstance(ids, dict):
            ids = [ids]
        val = {
            "found": bool(dev),
            "product_codes": sorted({c.get("productCode") for c in codes if c.get("productCode")}),
            "identifiers": sorted({i.get("deviceId") for i in ids if i.get("deviceId")}),
            "public_version_date": dev.get("publicVersionDate"),
        }
    cache.put(key, val)
    return val


def gudid_audit(sp: Sparql, fr: Sparql, http_gudid: Http, cache: JsonCache, seed: int) -> dict:
    rows = sp.select(
        PREFIXES + "SELECT DISTINCT ?u ?di WHERE { ?m op:udiIdentifier ?u ; op:normalizedDI ?di }"
    )
    by_u: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        by_u[r["u"]].add(r["di"])
    sample = seeded_sample(list(by_u), 200, seed, salt="gudid")
    log(f"gudid: {len(by_u)} distinct linked UDI identifiers, sampled {len(sample)}")
    # graph product codes per sampled DI (product node keyed by DI)
    g_codes: dict[str, set[str]] = defaultdict(set)
    g_dev: dict[str, set[str]] = defaultdict(set)
    for chunk in batched(sample, 80):
        q = (
            PREFIXES
            + "SELECT ?u ?code ?dev WHERE { "
            + values_clause("u", chunk, iri=True)
            + " ?m op:udiIdentifier ?u ; op:ofProduct ?prod . "
            "OPTIONAL { ?l op:linkSubject ?prod ; op:productCode ?code . OPTIONAL { ?l op:viaGudidDevice ?dev } } }"
        )
        for r in sp.select(q):
            if r["code"]:
                g_codes[r["u"]].add(r["code"])
            if r["dev"]:
                g_dev[r["u"]].add(r["dev"])
    fr_info = frink_identifiers(fr, sample)
    t = Tallies()
    for u in sample:
        di = sorted(by_u[u])[0]
        f = fr_info.get(u)
        t.add("frink_identifier_exists", f is not None, udi=u)
        if f is None:
            continue
        t.add(
            "frink_identifierId_equals_normalizedDI",
            f["identifierId"] == by_u[u],
            udi=u,
            graph=sorted(by_u[u]),
            frink=sorted(f["identifierId"]),
        )
        t.add(
            "frink_product_codes_equal_graph_links",
            f["product_codes"] == g_codes[u],
            udi=u,
            graph=sorted(g_codes[u]),
            frink=sorted(f["product_codes"]),
        )
        t.add(
            "frink_device_equals_viaGudidDevice",
            (f["devices"] == g_dev[u]) if g_dev[u] else None,
            udi=u,
            graph=sorted(g_dev[u]),
            frink=sorted(f["devices"]),
        )
        live = accessgudid(http_gudid, cache, di)
        t.add("accessgudid_live_found", bool(live and live.get("found")), udi=u, di=di)
        if live and live.get("found"):
            same = set(live["product_codes"]) == g_codes[u]
            t.add(
                "accessgudid_live_product_codes_equal_graph",
                same,
                udi=u,
                di=di,
                graph=sorted(g_codes[u]),
                live=live["product_codes"],
                frink=sorted(f["product_codes"]),
                classification=None
                if same
                else (
                    "changed_upstream_since_frink_snapshot"
                    if set(live["product_codes"]) != f["product_codes"]
                    else "our_defect"
                ),
            )
    # missed links: usable PDIs without udiIdentifier
    rows = sp.select(
        PREFIXES
        + """SELECT DISTINCT ?di WHERE { ?m op:normalizedDI ?di ; op:pdiStatus ?st .
        FILTER(?st IN ("gtin14","gtin_padded","non_gs1")) FILTER NOT EXISTS { ?m op:udiIdentifier ?u } }"""
    )
    unresolved = [r["di"] for r in rows]
    miss_sample = seeded_sample(unresolved, 60, seed, salt="unresolved")
    fr_hit = frink_by_id(fr, miss_sample)
    missed = Tallies()
    for di in miss_sample:
        in_frink = di in fr_hit
        live = accessgudid(http_gudid, cache, di)
        found_live = bool(live and live.get("found"))
        missed.add(
            "unresolved_di_absent_from_frink", not in_frink, di=di, frink_codes=sorted(fr_hit.get(di, []))
        )
        missed.add(
            "unresolved_di_absent_from_live_gudid",
            not found_live,
            di=di,
            live_codes=(live or {}).get("product_codes"),
        )
    return {
        "linked_distinct_udi_identifiers": len(by_u),
        "sample_size": len(sample),
        "fields": t.summary(),
        "unresolved_usable_distinct_dis": len(unresolved),
        "unresolved_sample_size": len(miss_sample),
        "unresolved_fields": missed.summary(),
    }


# ------------------------------------------------------------------------------------------- main
def run(args) -> dict:
    work = Path(args.work_dir)
    cache = JsonCache(work / "cache" / "open_payments", refresh=args.refresh)
    sp = Sparql(f"{args.endpoint_base}/open_payments/sparql")
    http = Http(min_interval=1.0, timeout=180)
    result: dict = {"source": "open_payments", "started": utc_now(), "seed": args.seed}

    ds = cms_datasets(http)
    result["cms_datasets"] = {str(k): v for k, v in sorted(ds.items())}
    log("graph payment index ...")
    index = graph_payment_index(sp)
    result["graph_payments"] = len(index)
    by_year = Counter(r["year"] for r in index)
    result["graph_payments_per_year"] = {str(k): v for k, v in sorted(by_year.items())}

    # completeness: live device-row counts per year
    live_counts = {}
    for y in YEARS:
        j = cms_post(http, ds[y]["id"], {"conditions": [device_condition()], "count": True, "results": False})
        live_counts[str(y)] = int(j["count"])
    result["live_device_rows_per_year"] = live_counts
    result["count_reconciliation"] = {
        str(y): {
            "live": live_counts[str(y)],
            "graph": by_year.get(y, 0),
            "diff": by_year.get(y, 0) - live_counts[str(y)],
        }
        for y in YEARS
    }

    # sample + compare
    sample = stratified_sample(
        index, lambda r: (r["year"], C.amount_band(r["amount"])), PER_STRATUM, args.seed, "rid"
    )
    result["sample_size"] = len(sample)
    result["sample_strata"] = dict(Counter(r["_stratum"] for r in sample))
    log(f"sampled {len(sample)} payments; fetching graph bundles ...")
    bundles = graph_payment_bundle(sp, [r["rid"] for r in sample])
    t = Tallies()
    live_dup = []
    for y in YEARS:
        rids = [r["rid"] for r in sample if r["year"] == y]
        live = cms_rows_by_id(http, cache, ds[y]["id"], rids)
        for rid in rids:
            rows = live.get(rid, [])
            t.add("present_live", len(rows) >= 1, record_id=rid, program_year=y)
            if len(rows) > 1:
                live_dup.append(rid)
            if not rows:
                continue
            compare_payment(t, rid, C.cms_expected(rows[0]), bundles.get(rid))
    result["live_duplicate_record_ids"] = live_dup
    result["fields"] = t.summary()

    # reverse sample: live device rows at seeded offsets must be in the graph
    import random

    rng = random.Random(f"{args.seed}:reverse")
    rev = []
    for y in YEARS:
        n = live_counts[str(y)]
        for off in sorted(rng.sample(range(n), 20)):
            key = f"cms-offset|{ds[y]['id']}|{off}"
            rid = cache.get_value(key)
            if rid is None:
                j = cms_post(
                    http,
                    ds[y]["id"],
                    {
                        "conditions": [device_condition()],
                        "properties": ["record_id"],
                        "sorts": [{"property": "record_id", "order": "asc"}],
                        "limit": 1,
                        "offset": off,
                    },
                )
                rid = str(j["results"][0]["record_id"])
                cache.put(key, rid)
            rev.append((y, rid))
    present = set()
    for chunk in batched([r for _, r in rev], 100):
        q = (
            PREFIXES
            + "SELECT ?rid WHERE { "
            + values_clause("rid", chunk)
            + " ?p a op:ResearchPayment ; core:sourceRecordId ?rid }"
        )
        present.update(r["rid"] for r in sp.select(q))
    rt = Tallies()
    for y, rid in rev:
        rt.add("live_device_row_in_graph", rid in present, record_id=rid, program_year=y)
    result["reverse_sample"] = rt.summary()

    # privacy part 1 (light): predicate inventory; the whole-graph value scan is privacy_main()
    log("predicate inventory ...")
    result["predicate_inventory"] = predicate_inventory(sp)
    result["graph_run_id"] = loaded_runs().get("open_payments")

    log("GUDID ...")
    fr = Sparql(FRINK, Http(min_interval=3.0, timeout=180))
    result["gudid"] = gudid_audit(sp, fr, Http(min_interval=1.0, timeout=60), cache, args.seed)
    result["http_stats"] = http.stats
    result["finished"] = utc_now()
    return result


def privacy_main(work_dir: Path) -> dict:
    """Whole-graph personal-data scan. Streams the raw CSVs (pandas, in chunks) and the N-Triples once,
    in a single nice'd process with small memory, so it does not take the VM's heavy-job lock."""
    import time

    run_id = loaded_runs().get("open_payments") or (DRKG_ROOT / "open_payments" / "latest").resolve().name
    raw_dir = DRKG_ROOT / "open_payments" / "raw" / run_id
    nt_files = sorted((DRKG_ROOT / "open_payments" / "out" / run_id).glob("*.nt"))
    res: dict = {"started": utc_now(), "graph_run_id": run_id}
    if not raw_dir.exists() or not nt_files:
        res["skipped"] = f"missing {raw_dir} or N-Triples"
    else:
        t0 = time.monotonic()
        log("privacy scan: raw device rows (in memory), then one pass over the N-Triples ...")
        res.update(privacy_scan(raw_dir, nt_files))
        res["total_seconds"] = round(time.monotonic() - t0, 1)
        res["raw_read_seconds"] = round(res["total_seconds"] - res.get("scan_seconds", 0), 1)
    res["finished"] = utc_now()
    write_json(work_dir / "results" / "open_payments_privacy.json", res)
    return res


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--endpoint-base", default="http://localhost:3040")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--skip-privacy-scan", action="store_true")
    ap.add_argument("--privacy-only", action="store_true")
    args = ap.parse_args(argv)
    if not args.privacy_only:
        res = run(args)
        write_json(Path(args.work_dir) / "results" / "open_payments.json", res)
    if not args.skip_privacy_scan:
        privacy_main(Path(args.work_dir))
    return {}


if __name__ == "__main__":
    main()
