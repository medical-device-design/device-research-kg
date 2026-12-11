"""Open Payments research payments (device rows) -> N-Triples in --out-dir.

1. Stage: stream every research CSV. Only KEEP_COLUMNS are kept; NAME_COLUMNS (recipient / PI names) are
   read only to redact those names from the same row's study and product names, then dropped (D24)
   and keep payments that name a device / medical supply (D2). Parsed years are cached per file sha256
   under <source-dir>/stage/ so re-runs and updates do not re-parse unchanged years.
2. Resolve exact identifiers: PDI -> GUDID UDI identifier (FRINK), NCT -> clinical-trials-kg (:3032).
3. Write payments + device mentions (streamed) and entities (manufacturers, teaching hospitals,
   studies, products, link nodes), plus ontology.ttl, void.ttl and category_year.csv (hub export).

Also writes <run-dir>/raw_stats.json: the raw-side numbers validate.py reconciles against SPARQL.
"""

from __future__ import annotations

import csv
import json
import pickle
import shutil
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

import category_year
import iri as I  # noqa: N812
import pandas as pd
import records as R  # noqa: N812
import resolve
from common_args import EXIT_OK, parse_args
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, RDF, RDFS, VOID, XSD

from common.iri import CORE, LINK_SCORE, OPEN_PAYMENTS, PREFIXES, ref_product_code, ref_publication, ref_study
from common.manifest import Manifest
from common.provenance import provenance_triples, retrieved_literal
from common.rdfio import NTriplesWriter
from common.void import void_graph

HERE = Path(__file__).parent
T = I.term
API = "https://openpaymentsdata.cms.gov/api/1/datastore/query/{cms_id}/0"
FRINK_URL = "https://apps.okn.us/medical-device-kg/sparql"
STAGE_VERSION = "8"  # bump when records.py parsing rules change
PUB_CONFIDENCE = {"RESULT": Decimal("1.0"), "DERIVED": Decimal("0.8"), "BACKGROUND": Decimal("0.5")}
FORBIDDEN = {str(T(n)) for n in ("recipientName", "npi", "principalInvestigator", "recipientAddress")}


def record_url(cms_id: str, record_id: str) -> str:
    """CMS datastore query returning exactly this record (the page a human reviewer checks)."""
    q = f"conditions[0][property]=record_id&conditions[0][value]={record_id}"
    return API.format(cms_id=cms_id) + "?" + quote(q, safe="=&")


def stage_year(path: Path, sha: str, stage_dir: Path) -> list[R.Payment]:
    cache = stage_dir / f"{path.stem}-{sha[:16]}-v{STAGE_VERSION}.pkl"
    if cache.exists():
        with open(cache, "rb") as fh:
            return pickle.load(fh)
    out: list[R.Payment] = []
    for chunk in pd.read_csv(
        path,
        usecols=R.KEEP_COLUMNS + R.NAME_COLUMNS,
        dtype=str,
        keep_default_na=False,
        chunksize=100_000,
        encoding="utf-8",
    ):
        for row in chunk.to_dict("records"):
            p = R.parse_payment(row)
            if p is not None:
                out.append(p)
    stage_dir.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix(".tmp")
    with open(tmp, "wb") as fh:
        pickle.dump(out, fh, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(cache)
    return out


def people_index(
    raw_dir: Path, research: list[dict], places: Iterable[str] = ()
) -> tuple[dict[str, set], R.StudySurnames]:
    """Recipient / PI names of every device row (D24 second pass) and the StudySurnames groups (the
    surnames listed on the device rows of each NCT and of each exact study text, D24 (b); every listed
    surname with its stop-list, D24 (c)). In memory only; never cached."""
    index: dict[str, set] = {}
    place = set(places)
    groups = R.StudySurnames()
    types = [R.SLOT_TEMPLATES["type"].format(i=i) for i in R.SLOTS]
    mfr_col = "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name"
    for e in research:
        for chunk in pd.read_csv(
            raw_dir / e["file"],
            usecols=R.NAME_COLUMNS
            + types
            + [
                "Record_ID",
                "ClinicalTrials_Gov_Identifier",
                "Name_of_Study",
                mfr_col,
                "Teaching_Hospital_Name",
            ],
            dtype=str,
            keep_default_na=False,
            chunksize=200_000,
            encoding="utf-8",
        ):
            dev = chunk[types].apply(lambda c: c.str.strip().str.lower().isin(R.DEVICE_TYPES)).any(axis=1)
            for row in chunk.loc[dev].to_dict("records"):
                R.index_people(index, R.people_of(row))
                groups.add_row(row)
                place.add(row["Teaching_Hospital_Name"])
    groups.extra_stop = R.place_words(place) | R.english_words() | R.curated_stop_words()
    return index, groups


def read_profiles(raw_dir: Path, info: list[dict]) -> tuple[dict, dict]:
    mfr, th = {}, {}
    for e in info:
        p = raw_dir / e["file"]
        if e["key"] == "reporting-entity-profile":
            for r in csv.DictReader(open(p, encoding="utf-8-sig", newline="")):
                alts = [R.clean_text(r.get(f"AMGPO_Making_Payment_Alternate_Name{i}")) for i in range(1, 6)]
                mfr[r["AMGPO_Making_Payment_ID"].strip()] = {
                    "name": R.clean_text(r["AMGPO_Making_Payment_Name"]),
                    "state": R.clean_text(r.get("AMGPO_Making_Payment_State")),
                    "country": R.clean_text(r.get("AMGPO_Making_Payment_Country")),
                    "alt": [a for a in alts if a],
                }
        elif e["key"] == "teaching-hospital-profile":
            for r in csv.DictReader(open(p, encoding="utf-8-sig", newline="")):
                th[r["Teaching_Hospital_CCN"].strip()] = {
                    "name": R.clean_text(r["Teaching_Hospital_NAME"]),
                    "city": R.clean_text(r.get("Teaching_Hospital_CITY")),
                    "state": R.clean_text(r.get("Teaching_Hospital_STATE")),
                }
    return mfr, th


code_of = category_year.code_of


def main() -> int:
    a = parse_args(__doc__)
    m = Manifest(a.run_dir)
    info = json.loads((a.raw_dir / "fetch_info.json").read_text())
    research = sorted((e for e in info if e["key"].startswith("research-")), key=lambda e: e["year"])
    by_key = {e["key"]: e for e in info}
    mfr_profile, th_profile = read_profiles(a.raw_dir, info)

    # ---------- 1. stage ----------
    payments: list[R.Payment] = []
    raw = {"rows_total": {}, "device_rows": {}, "device_mentions": {}, "usd": {}}
    for e in research:
        ps = stage_year(a.raw_dir / e["file"], e["sha256"], a.source_dir / "stage")
        y = str(e["year"])
        raw["device_rows"][y] = len(ps)
        raw["device_mentions"][y] = sum(len(p.mentions) for p in ps)
        raw["usd"][y] = str(sum((p.amount or Decimal(0)) for p in ps))
        payments.extend(ps)
        print(f"staged PY{y}: {len(ps):,} device payments", flush=True)

    # ---------- 1b. redact names of people listed on OTHER device rows (D24, memory only) ----------
    places = [v for h in th_profile.values() for v in (h["name"], h["city"])]
    index, groups = people_index(a.raw_dir, research, places)
    memo: dict = {}
    redacted_other = 0
    for p in payments:
        p.study_name, n = R.redact_known_people(p.study_name, index, memo)
        p.names_redacted += n
        redacted_other += bool(n)
        for mm in p.mentions:
            mm.name, n = R.redact_known_people(mm.name, index, memo)
            mm.names_redacted += n
    del index, memo
    print(f"names of people listed on other rows redacted in {redacted_other:,} payments", flush=True)
    # D24 (b): surnames listed on any device row with the same NCT or the same study text -> '[PI]'
    removed: dict[str, set[str]] = {}
    for p in payments:
        p.study_name, p.surnames_redacted, p.first_names_redacted, gone = groups.redact(
            p.study_name, p.study_text_key, p.nct, p.record_id, p.manufacturer_name
        )
        if gone:
            removed.setdefault(p.study_name, set()).update(gone)
    company_stop_words = len(groups.stop)
    any_rows, any_words, name_stop_words = groups.any_rows, groups.any_words, len(groups.name_stop)
    del groups
    twins = R.close_twins(removed, {p.study_name for p in payments if p.study_name})
    twin_rows = 0
    for p in payments:
        if p.study_name in twins:
            p.study_name = twins[p.study_name]
            p.surnames_redacted += 1
            twin_rows += 1
    del removed, twins
    print(
        f"study names with surnames -> [PI]: {sum(1 for p in payments if p.surnames_redacted):,} payments "
        f"({company_stop_words:,} company words never redacted; any listed surname: {any_words:,} words in "
        f"{any_rows:,} payments, {name_stop_words:,} stop words)",
        flush=True,
    )

    salt = I.study_salt(a.source_dir)  # D28: name-keyed study IRIs, secret outside the repo

    # ---------- 2. resolve ----------
    lookup_ids = {mm.pdi.lookup_id for p in payments for mm in p.mentions if mm.pdi.lookup_id}
    gudid = resolve.resolve_gudid(lookup_ids, a.source_dir / "cache" / "gudid_resolution.json")
    ncts = {p.nct for p in payments if p.nct}
    trials = resolve.resolve_trials(ncts, a.source_dir / "cache" / "trials_resolution.json")

    # ---------- aggregate entity facts ----------
    mfr_names: dict[str, Counter] = defaultdict(Counter)
    mfr_meta: dict[str, tuple] = {}
    th_names: dict[str, Counter] = defaultdict(Counter)
    th_ids: dict[str, set[str]] = defaultdict(set)  # CMS issues a new hospital id every program year
    studies: dict[tuple, dict] = {}
    products: dict[tuple, dict] = {}
    for p in payments:
        mfr_names[p.manufacturer_id][p.manufacturer_name] += 1
        mfr_meta.setdefault(p.manufacturer_id, (p.manufacturer_state, p.manufacturer_country))
        if p.hospital_ccn:
            th_names[p.hospital_ccn][p.hospital_name] += 1
            if p.hospital_cms_id:
                th_ids[p.hospital_ccn].add(p.hospital_cms_id)
        sk = R.study_key(p)
        if sk:
            st = studies.setdefault(sk, {"names": Counter(), "mfrs": Counter()})
            if p.study_name:
                st["names"][p.study_name] += 1
            st["mfrs"][p.manufacturer_id] += 1
        for mm in p.mentions:
            pk = R.product_key(mm, p.manufacturer_id)
            if pk:
                pr = products.setdefault(pk, {"names": Counter(), "mfrs": Counter()})
                if mm.name and not R.is_placeholder_name(mm.name):
                    pr["names"][mm.name] += 1
                pr["mfrs"][p.manufacturer_id] += 1

    # ---------- 3. write ----------
    retrieved = {e["key"]: e.get("retrieved_at") or datetime.now(timezone.utc).isoformat() for e in info}
    ds = {e["key"]: I.dataset(e["key"]) for e in info}
    ds_all = I.dataset("research-payments-device-rows")
    ds_gudid = I.dataset("gudid-resolution-frink")
    ds_ct = I.dataset("clinical-trials-kg-resolution")
    latest_research = research[-1]["key"]
    now = datetime.now(timezone.utc)
    counts = Counter()

    def resolved_udis(lookup_id: str | None) -> list[dict]:
        if not lookup_id:
            return []
        return gudid.get(lookup_id, {}).get("hits", [])

    with NTriplesWriter(a.out_dir, "payments", forbidden_predicates=FORBIDDEN) as w:
        for p in payments:
            e = by_key[f"research-{p.program_year}"]
            s = I.payment(p.record_id)
            w.add(s, RDF.type, T("ResearchPayment"))
            w.add(s, RDFS.label, f"Open Payments research payment {p.record_id} (PY{p.program_year})")
            w.add(s, T("programYear"), Literal(str(p.program_year), datatype=XSD.gYear))
            w.add(s, T("paymentDate"), p.payment_date)
            w.add(s, T("amountUSD"), p.amount)
            w.add(s, T("formOfPayment"), p.form or None)
            w.add(s, T("preclinicalResearch"), p.preclinical)
            w.add(s, T("relatedProductIndicator"), p.related_product)
            w.add(s, T("recipientCategory"), p.recipient_category or None)
            w.add(s, T("changeType"), p.change_type or None)
            w.add(s, T("disputed"), p.disputed)
            w.add(s, T("publicationDate"), p.publication_date)
            w.add(s, T("paidBy"), I.manufacturer(p.manufacturer_id))
            if p.hospital_ccn:
                w.add(s, T("teachingHospital"), I.teaching_hospital(p.hospital_ccn))
            sk = R.study_key(p)
            if sk:
                w.add(s, T("forStudy"), I.study(*sk, salt=salt))
            if p.nct_raw and not p.nct:
                w.add(s, T("reportedTrialIdentifier"), p.nct_raw)
                counts["nct_quarantined_rows"] += 1
            w.add(s, T("deviceMentionCount"), len(p.mentions))
            w.add_all(
                provenance_triples(
                    s, ds[e["key"]], retrieved[e["key"]], p.record_id, record_url(e["cms_id"], p.record_id)
                )
            )
            for mm in p.mentions:
                ms = I.mention(p.record_id, mm.slot)
                w.add(s, T("mentionsDevice"), ms)
                w.add(ms, RDF.type, T("DeviceMention"))
                w.add(
                    ms,
                    RDFS.label,
                    f"{mm.name or 'Unnamed product'} (payment {p.record_id}, product {mm.slot})",
                )
                w.add(ms, T("inPayment"), s)
                w.add(ms, T("slot"), mm.slot)
                w.add(ms, T("productType"), mm.product_type)
                w.add(ms, T("productName"), mm.name or None)
                w.add(ms, T("productCategory"), mm.category)
                w.add(ms, T("coveredProduct"), mm.covered)
                w.add(ms, T("reportedPDI"), mm.pdi_raw or None)
                w.add(ms, T("pdiStatus"), mm.pdi.status)
                counts[f"pdi_{mm.pdi.status}"] += 1
                if mm.pdi.lookup_id:
                    w.add(ms, T("normalizedDI"), mm.pdi.lookup_id)
                    hits = resolved_udis(mm.pdi.lookup_id)
                    for u in sorted({h["udi"] for h in hits}):
                        w.add(ms, T("udiIdentifier"), URIRef(u))
                    counts["mentions_resolved" if hits else "mentions_unresolved"] += 1
                pk = R.product_key(mm, p.manufacturer_id)
                if pk:
                    w.add(ms, T("ofProduct"), I.product(*pk))
                w.add_all(
                    provenance_triples(
                        ms,
                        ds[e["key"]],
                        retrieved[e["key"]],
                        f"{p.record_id}#{mm.slot}",
                        record_url(e["cms_id"], p.record_id),
                    )
                )
    payments_summary = w.summary()

    with NTriplesWriter(a.out_dir, "entities", forbidden_predicates=FORBIDDEN) as w:
        # manufacturers
        for mid, names in sorted(mfr_names.items()):
            s = I.manufacturer(mid)
            prof = mfr_profile.get(mid, {})
            label = prof.get("name") or names.most_common(1)[0][0] or f"CMS manufacturer {mid}"
            w.add(s, RDF.type, T("Manufacturer"))
            w.add(s, RDF.type, CORE.Organization)  # family rule A7
            w.add(s, RDFS.label, label)
            w.add(s, T("cmsManufacturerId"), mid)
            st, co = mfr_meta[mid]
            w.add(s, T("state"), prof.get("state") or st or None)
            w.add(s, T("country"), prof.get("country") or co or None)
            for alt in sorted({*prof.get("alt", []), *names} - {label, ""}):
                w.add(s, T("alternateName"), alt)
            key = "reporting-entity-profile" if prof else latest_research
            w.add_all(provenance_triples(s, ds.get(key, ds_all), retrieved.get(key, now), mid))
            counts["manufacturers"] += 1
        # teaching hospitals
        for ccn, names in sorted(th_names.items()):
            s = I.teaching_hospital(ccn)
            prof = th_profile.get(ccn, {})
            w.add(s, RDF.type, T("TeachingHospital"))
            w.add(s, RDF.type, CORE.Organization)  # family rule A7
            w.add(s, RDFS.label, prof.get("name") or names.most_common(1)[0][0] or f"Teaching hospital {ccn}")
            w.add(s, T("ccn"), ccn)
            for hid in sorted(th_ids.get(ccn, ()), key=lambda x: (len(x), x)):
                w.add(s, T("cmsTeachingHospitalId"), hid)
            w.add(s, T("city"), prof.get("city") or None)
            w.add(s, T("state"), prof.get("state") or None)
            key = "teaching-hospital-profile" if prof else latest_research
            w.add_all(provenance_triples(s, ds.get(key, ds_all), retrieved.get(key, now), ccn))
            counts["teaching_hospitals"] += 1
        # studies (+ exact clinical-trials-kg link, + registered publications as link nodes)
        for (kind, key), st in sorted(studies.items()):
            s = I.study(kind, key, salt=salt)
            name = st["names"].most_common(1)[0][0] if st["names"] else None
            w.add(s, RDF.type, T("Study"))
            w.add(s, RDFS.label, name or (key if kind == "nct" else "Study"))
            for n in sorted(st["names"])[:20]:
                w.add(s, T("studyName"), n)
            for mid in sorted(st["mfrs"]):
                w.add(s, T("sponsoredBy"), I.manufacturer(mid))
            if kind == "nct":
                w.add(s, T("nctId"), key)
                tr = trials.get(key) or {}
                if tr.get("in_ct"):
                    cts = ref_study(key)
                    w.add(s, T("clinicalTrialsStudy"), cts)
                    counts["studies_linked_ct"] += 1
                    for ref in sorted(tr.get("refs", []), key=lambda r: int(r["pmid"])):
                        try:
                            pub = ref_publication(ref["pmid"])
                        except ValueError:
                            continue
                        ln = I.publication_link(str(s), str(pub))
                        rtype = (ref.get("type") or "").upper() or None
                        w.add(ln, RDF.type, T("PublicationLink"))
                        w.add(ln, RDFS.label, f"{key} registered reference PMID {ref['pmid']}")
                        w.add(ln, T("linkSubject"), s)
                        w.add(ln, T("linkObject"), pub)
                        w.add(ln, T("pmid"), str(int(ref["pmid"])))
                        w.add(ln, T("referenceType"), rtype)
                        w.add(ln, T("method"), "clinicaltrials-registered-reference")
                        w.add(
                            ln, T(LINK_SCORE), PUB_CONFIDENCE.get(rtype or "", Decimal("0.5"))
                        )  # 0-1, not core:confidence
                        w.add(
                            ln,
                            T("evidence"),
                            f"ClinicalTrials.gov record {key} lists PMID {ref['pmid']} "
                            f"as a {rtype or 'UNTYPED'} reference (clinical-trials-kg {cts})",
                        )
                        w.add_all(
                            provenance_triples(ln, ds_ct, tr.get("checked_at") or now, f"{key}|{ref['pmid']}")
                        )
                        counts["publication_links"] += 1
                elif tr.get("in_ct") is False:
                    counts["studies_nct_not_in_ct"] += 1
            # D28: a name-keyed study's record id is the manufacturer + the salted IRI hash, never the
            # (unsalted) text key, which could be checked against guessed names
            rid = key if kind == "nct" else f"study-name:{key.split('|', 1)[0]}|{str(s).rsplit('/', 1)[1]}"
            w.add_all(provenance_triples(s, ds_all, retrieved[latest_research], rid))
            counts["studies"] += 1
        # products (+ exact UDI identifier links, + product-code link nodes via GUDID)
        for (kind, key), pr in sorted(products.items()):
            s = I.product(kind, key)
            label = pr["names"].most_common(1)[0][0] if pr["names"] else f"Device DI {key}"
            w.add(s, RDF.type, T("Product"))
            w.add(s, RDFS.label, label)
            for n in sorted(pr["names"])[:20]:
                w.add(s, T("reportedName"), n)
            w.add(s, T("madeBy"), I.manufacturer(pr["mfrs"].most_common(1)[0][0]))
            if kind == "di":
                w.add(s, T("normalizedDI"), key)
                hits = resolved_udis(key)
                for u in sorted({h["udi"] for h in hits}):
                    w.add(s, T("udiIdentifier"), URIRef(u))
                by_pc: dict[str, list] = defaultdict(list)
                for h in hits:
                    if h.get("product_code"):
                        by_pc[h["product_code"]].append(h)
                for pc_iri, hs in sorted(by_pc.items()):
                    code = code_of(pc_iri)
                    pc = ref_product_code(code)
                    ln = I.product_code_link(str(s), str(pc))
                    devs = sorted({h["device"] for h in hs if h.get("device")})
                    udis = sorted({h["udi"] for h in hs})
                    w.add(ln, RDF.type, T("ProductCodeLink"))
                    w.add(ln, RDFS.label, f"{label} -> FDA product code {code} (GUDID DI {key})")
                    w.add(ln, T("linkSubject"), s)
                    w.add(ln, T("linkObject"), pc)
                    w.add(ln, T("productCode"), code)
                    w.add(ln, T("method"), "gudid-di-exact")
                    w.add(
                        ln, T(LINK_SCORE), Decimal("1.0")
                    )  # 0-1 score; not core:confidence (common/README.md)
                    for u in udis:
                        w.add(ln, T("viaUdiIdentifier"), URIRef(u))
                    for d in devs:
                        w.add(ln, T("viaGudidDevice"), URIRef(d))
                    w.add(
                        ln,
                        T("evidence"),
                        f"Reported PDI {key} equals GUDID identifierId of {udis[0]}; "
                        f"{len(devs)} GUDID device record(s) with this identifier list product code {code} "
                        f"({len(by_pc)} product code(s) for this DI)",
                    )
                    w.add_all(
                        provenance_triples(
                            ln, ds_gudid, gudid[key].get("checked_at") or now, f"{key}|{code}", FRINK_URL
                        )
                    )
                    counts["product_code_links"] += 1
            w.add_all(
                provenance_triples(
                    s, ds_all, retrieved[latest_research], key if kind == "di" else f"product-name:{key}"
                )
            )
            counts["products"] += 1
    entities_summary = w.summary()

    # ---------- hub export: product code x program year ----------
    cy_rows = category_year.build_rows(payments, gudid, [int(e["year"]) for e in research])
    cy_path = category_year.write_csv(cy_rows, a.out_dir / "category_year.csv")
    counts["category_year_rows"] = len(cy_rows)

    # ---------- ontology + void ----------
    shutil.copyfile(HERE / "ontology.ttl", a.out_dir / "ontology.ttl")
    v = Graph()
    for pfx, ns in PREFIXES.items():
        v.bind(pfx, ns)
    for e in info:
        d = ds[e["key"]]
        v.add((d, RDF.type, VOID.Dataset))
        v.add((d, RDFS.label, Literal(f"CMS Open Payments: {e['title']}")))
        v.add((d, DCTERMS.source, URIRef(e["url"])))
        v.add((d, DCTERMS.publisher, Literal("Centers for Medicare & Medicaid Services (CMS)")))
        v.add((d, DCTERMS.license, URIRef("https://creativecommons.org/publicdomain/zero/1.0/")))
        if e.get("modified"):
            v.add((d, DCTERMS.modified, Literal(e["modified"], datatype=XSD.date)))
        v.add((d, T("cmsDatasetId"), Literal(e["cms_id"])))
        v.add((d, T("sha256"), Literal(e["sha256"])))
        v.add((d, CORE.retrievedAt, retrieved_literal(retrieved[e["key"]])))
    for d, label, src in (
        (ds_all, "Open Payments research payments naming a device, PY2021+ (aggregate entities)", None),
        (ds_gudid, "Exact PDI -> GUDID UDI identifier resolution on FRINK medical-device-kg", FRINK_URL),
        (ds_ct, "Exact NCT resolution in clinical-trials-kg (registered references)", resolve.CT_ENDPOINT),
    ):
        v.add((d, RDF.type, VOID.Dataset))
        v.add((d, RDFS.label, Literal(label)))
        if src and src.startswith("https://"):
            v.add((d, DCTERMS.source, URIRef(src)))
    # the top dataset in the family form (common/void.py: title, CC0 https IRI, owl:versionInfo, issued);
    # the subsets above (the downloads core:sourceDataset points at) are merged in unchanged, each
    # linked as a void:subset of the one top dataset (the helper refuses a second top-level dataset)
    top = I.dataset("open-payments-kg")
    for d in [*ds.values(), ds_all, ds_gudid, ds_ct]:
        v.add((top, VOID.subset, d))
    vg = void_graph(
        OPEN_PAYMENTS,
        "open-payments-kg: CMS Open Payments research payments that name a device",
        max(retrieved.values()),  # the day of the newest download (deterministic for one raw snapshot)
        iri=str(top),
        triples=payments_summary["triples"] + entities_summary["triples"],
        extra=v.serialize(format="turtle"),
    )
    vg.serialize(a.out_dir / "void.ttl", format="turtle")

    # ---------- raw-side stats for reconciliation ----------
    raw.update(
        {
            "device_rows_total": len(payments),
            "device_mentions_total": sum(len(p.mentions) for p in payments),
            "usd_total": str(sum((p.amount or Decimal(0)) for p in payments)),
            "distinct_lookup_ids": len(lookup_ids),
            "distinct_lookup_ids_resolved": sum(1 for i in lookup_ids if gudid.get(i, {}).get("hits")),
            "distinct_ncts": len(ncts),
            "distinct_ncts_in_ct": sum(1 for n in ncts if (trials.get(n) or {}).get("in_ct")),
            "distinct_ncts_unchecked": sum(1 for n in ncts if (trials.get(n) or {}).get("in_ct") is None),
            "preclinical_rows": sum(1 for p in payments if p.preclinical),
            "rows_study_name_redacted": sum(1 for p in payments if p.names_redacted),
            "rows_redacted_by_other_rows_names": redacted_other,
            "rows_study_surname_redacted": sum(1 for p in payments if p.surnames_redacted),
            "rows_study_first_name_redacted": sum(1 for p in payments if p.first_names_redacted),
            "company_stop_words": company_stop_words,
            "rows_study_surname_redacted_by_twin_rule": twin_rows,
            "rows_study_any_listed_surname_redacted": any_rows,
            "words_study_any_listed_surname_redacted": any_words,
            "any_surname_stop_words": name_stop_words,
            "mentions_name_redacted": sum(1 for p in payments for mm in p.mentions if mm.names_redacted),
            "teaching_hospital_ids": sum(len(x) for x in th_ids.values()),
            "manufacturers": len(mfr_names),
            "teaching_hospitals": len(th_names),
            "studies": len(studies),
            "products": len(products),
            "counts": dict(counts),
            "quarantined_pdis": sorted(
                {
                    mm.pdi_raw
                    for p in payments
                    for mm in p.mentions
                    if mm.pdi.status in ("excel_mangled", "bad_check_digit", "invalid")
                }
            ),
        }
    )
    (a.run_dir / "raw_stats.json").write_text(json.dumps(raw, indent=1, default=str))
    for k in ("device_rows_total", "device_mentions_total", "usd_total"):
        m.set_count(k, raw[k])
    m.set_count("triples", payments_summary["triples"] + entities_summary["triples"])
    for summ in (payments_summary, entities_summary):
        for f in summ["files"]:
            m.add_output(f["path"], triples=f["triples"])
    m.add_output(a.out_dir / "void.ttl")
    m.add_output(cy_path)
    m.add_output(a.out_dir / "ontology.ttl")
    m.data.setdefault("notes", {})["transform_counts"] = dict(counts)
    m.save()
    print(
        json.dumps({"triples": payments_summary["triples"] + entities_summary["triples"], **counts}),
        flush=True,
    )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
