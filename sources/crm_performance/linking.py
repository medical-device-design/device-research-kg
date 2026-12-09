"""PPR model numbers -> GUDID device records on FRINK (link nodes, never owl:sameAs).

Lookups (fetch stage ``lookups``; written to raw so transform and validate run offline):

  frink/matches.tsv   model, device, how, company           every UDI device record whose versionModelNumber
                                                             or catalogNumber equals a PPR model, or whose
                                                             versionModelNumber is "<model>-<NN>" (lead length)
  frink/devices.tsv   device, record_key, model_number, catalog_number, company, brand, labeler, product_codes,
                      primary_di, distribution_status, mri_status                (details of matched records)
  gudid/<model>.json  AccessGUDID search.json, first page (independent cross-check; see below)
  lookups.json        when, endpoints, counts

Link methods (company normalised: "ST. JUDE MEDICAL, INC.", "ST. JUDE MEDICAL CARDIOVASCULAR DIVISION",
"PACESETTER, INC." and "Abbott ..." are all Abbott, St. Jude being Abbott's since 2017; any other company is
not a candidate, e.g. catalog "1207-36" of DIVERSATEK):

  exact-model    versionModelNumber == model                         confidence 0.95
  exact-catalog  catalogNumber == model (no exact-model record)      confidence 0.90
  printed-designation
                 versionModelNumber or catalogNumber == the model's full designation as the report itself
                 prints it (printed_designations.csv, each row citing its pages): the summary tables print
                 5157 / 5357, the detail page headings and contents print 5157M/S / 5357M/S
                 (no exact-model or exact-catalog record)                confidence 0.90
  lead-length    versionModelNumber or catalogNumber == model + "-" + 2-3 digits (lead length in cm),
                 Abbott/St. Jude records only                          confidence 0.85
                 (Abbott lists each lead length as its own record: "LPA1200M-52")

There is no general suffix rule ("model + letters"): the report itself prints 7120 and 7120Q, or 1688T and
1688TC, as different models, so a suffixed record is linked only when the report prints that designation for
the model.

AccessGUDID's search is a loose full-text OR match, so it is used only as a cross-check: a model "found" there
has a first-page result with the same model number (or model-NN) from an Abbott company; the result's
record key (deviceIdentifier) is the same key FRINK uses in its device IRI (.../id/udi/<key>). The cross-check
tells unresolved models apart: "in GUDID but not in the FRINK snapshot" vs "not in GUDID (pre-UDI or
discontinued before the UDI rule reached class III, 2014)" vs "search inconclusive" (a generic number whose
first result page is other companies' devices).
"""

from __future__ import annotations

import csv
import json
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

METHODS = {"exact-model": 0.95, "exact-catalog": 0.90, "printed-designation": 0.90, "lead-length": 0.85}
PRINTED_DESIGNATIONS = Path(__file__).resolve().parent / "printed_designations.csv"


def printed_designations(path: Path = PRINTED_DESIGNATIONS) -> dict[str, dict]:
    """{model: row} from printed_designations.csv (model, designation, edition, page, reason)"""
    if not path.exists():
        return {}
    with open(path, encoding="utf-8", newline="") as fh:
        return {r["model"]: r for r in csv.DictReader(fh)}


GUDID_SEARCH = "https://accessgudid.nlm.nih.gov/devices/search.json?query={q}"
GUDID_DEVICE_PAGE = "https://accessgudid.nlm.nih.gov/devices/{di}"
UDI_RECORD_PREFIX = "https://bmedesign.org/medical-device-kg/id/udi/"
PFX = "PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>\n"
LEAD_LEN = re.compile(r"^(?P<m>.+)-(?P<len>\d{2,3})$")
BATCH = 150


def is_abbott(company: str | None) -> bool:
    c = (company or "").upper()
    return "ST. JUDE MEDICAL" in c or c.startswith("ABBOTT") or c.startswith("PACESETTER")


def normalise_company(company: str | None) -> str | None:
    return "Abbott" if is_abbott(company) else None


def _lit(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_tsv(path: Path, header: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, header, delimiter="\t", extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in sorted(rows, key=lambda r: tuple(str(r.get(h, "")) for h in header)):
            w.writerow(r)


def read_tsv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


# --- models in the reports ---------------------------------------------------------------------
def models_in_raw(raw_dir: Path) -> dict[str, set[str]]:
    """model number -> device types (report sections) it appears under, from method B's cells (fast)."""
    from sources.crm_performance import extract_layout, models

    out: dict[str, set[str]] = defaultdict(set)
    for f in sorted((raw_dir / "text").glob("*.layout.txt")):
        key = f.name.split(".")[0]
        cells, pages, _err = extract_layout.extract_text(f.read_text(encoding="utf-8"), key)
        section = {p["page"]: p["section"] for p in pages}
        for c in cells:
            for m in models.expand(c["row"]):
                out[m].add(section.get(c["page"], ""))
    return out


# --- FRINK ---------------------------------------------------------------------------------------
def frink_matches(sc, model_list: list[str]) -> list[dict]:
    rows: list[dict] = []
    for i in range(0, len(model_list), BATCH):
        vals = " ".join(_lit(m) for m in model_list[i : i + BATCH])
        q = (
            PFX
            + f"""SELECT ?model ?device ?how ?company WHERE {{ VALUES ?model {{ {vals} }}
          {{ ?device ex:versionModelNumber ?model . BIND("exact-model" AS ?how) }}
          UNION {{ ?device ex:catalogNumber ?model . BIND("exact-catalog" AS ?how) }}
          ?device a ex:UDIDeviceRecord . OPTIONAL {{ ?device ex:companyName ?company }} }}"""
        )
        rows += sc.select(q)
    # lead lengths: "<model>-<cm>" in versionModelNumber (LPA1200M-52) or, for leads whose model field holds a
    # family code (Tendril "STS"), in catalogNumber (2088TC-58). Only Abbott records are scanned.
    for i in range(0, len(model_list), BATCH):
        vals = " ".join(_lit(m + "-") for m in model_list[i : i + BATCH])
        q = (
            PFX
            + f"""SELECT ?prefix ?device ?mn ?company WHERE {{ VALUES ?prefix {{ {vals} }}
          ?device a ex:UDIDeviceRecord ; ex:companyName ?company .
          {{ ?device ex:versionModelNumber ?mn }} UNION {{ ?device ex:catalogNumber ?mn }}
          FILTER(STRSTARTS(?mn, ?prefix))
          FILTER(CONTAINS(UCASE(?company), "JUDE") || STRSTARTS(UCASE(?company), "ABBOTT")
                 || STRSTARTS(UCASE(?company), "PACESETTER")) }}"""
        )
        for r in sc.select(q):
            m = LEAD_LEN.match(r["mn"])
            if m and m.group("m") + "-" == r["prefix"]:
                rows.append(
                    {
                        "model": m.group("m"),
                        "device": r["device"],
                        "how": "lead-length",
                        "company": r.get("company", ""),
                        "matched": r["mn"],
                    }
                )
    return rows


def frink_device_details(sc, devices: list[str]) -> list[dict]:
    det: dict[str, dict] = {}
    for i in range(0, len(devices), BATCH):
        vals = " ".join(f"<{d}>" for d in devices[i : i + BATCH])
        q = (
            PFX
            + f"""SELECT ?device ?mn ?cat ?company ?brand ?labeler ?pc ?id ?dist ?mri WHERE {{ VALUES ?device {{ {vals} }}
          ?device a ex:UDIDeviceRecord .
          OPTIONAL {{ ?device ex:versionModelNumber ?mn }} OPTIONAL {{ ?device ex:catalogNumber ?cat }}
          OPTIONAL {{ ?device ex:companyName ?company }} OPTIONAL {{ ?device ex:brandName ?brand }}
          OPTIONAL {{ ?device ex:hasLabeler ?labeler }} OPTIONAL {{ ?device ex:hasProductCode ?pc }}
          OPTIONAL {{ ?id ex:belongsToDevice ?device }}
          OPTIONAL {{ ?device ex:commercialDistributionStatus ?dist }} OPTIONAL {{ ?device ex:mriSafetyStatus ?mri }} }}"""
        )
        for r in sc.select(q):
            d = det.setdefault(r["device"], {"device": r["device"], "record_key": r["device"].rsplit("/", 1)[-1],
                                             "pcs": set(), "dis": set()})  # fmt: skip
            for k_out, k_in in (("model_number", "mn"), ("catalog_number", "cat"), ("company", "company"),
                                ("brand", "brand"), ("labeler", "labeler"), ("distribution_status", "dist"),
                                ("mri_status", "mri")):  # fmt: skip
                if r.get(k_in) and not d.get(k_out):
                    d[k_out] = r[k_in]
            if r.get("pc"):
                d["pcs"].add(r["pc"].rsplit("/", 1)[-1].upper())
            if r.get("id") and "/udi-identifier/gs1/" in r["id"]:
                d["dis"].add(r["id"].rsplit("/", 1)[-1])
    out = []
    for d in det.values():
        d["product_codes"] = " ".join(sorted(d.pop("pcs")))
        dis = sorted(d.pop("dis"))
        d["primary_di"] = dis[0] if dis else ""
        d["all_dis"] = " ".join(dis)
        out.append(d)
    return out


# --- AccessGUDID -------------------------------------------------------------------------------
def gudid_search(session, model: str, dest: Path) -> dict:
    from urllib.parse import quote

    r = session.get(GUDID_SEARCH.format(q=quote(model)))
    r.raise_for_status()
    data = r.json()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(data, sort_keys=True, ensure_ascii=False, indent=0), encoding="utf-8")
    return data


def gudid_crosscheck(model: str, data: dict | None) -> dict:
    """{status: found|absent|inconclusive|not_queried, record_keys: [...], n_results}"""
    if data is None:
        return {"status": "not_queried", "record_keys": [], "n_results": 0}
    sr = data.get("search_results") or {}
    res = sr.get("result") or []
    n = int(sr.get("number_results") or 0)
    keys = []
    for x in res:
        mn = (x.get("modelNumber") or "").strip()
        lm = LEAD_LEN.match(mn)
        if is_abbott(x.get("companyName")) and (mn == model or (lm and lm.group("m") == model)):
            keys.append(x.get("deviceIdentifier"))
    if keys:
        return {"status": "found", "record_keys": sorted(set(k for k in keys if k)), "n_results": n}
    # every result was read (one page holds 10): the model is not in GUDID under an Abbott company
    if n <= len(res):
        return {"status": "absent", "record_keys": [], "n_results": n}
    return {"status": "inconclusive", "record_keys": [], "n_results": n}


def _designation_evidence(m: str) -> str:
    r = printed_designations().get(m, {})
    return (f"model or catalog number equals {r.get('designation')!r}, the designation the report prints for {m!r} "
            f"(detail page heading, e.g. {r.get('edition')} p{r.get('page')})")  # fmt: skip


# --- fetch stage ---------------------------------------------------------------------------------
def fetch_lookups(raw_dir: Path, prev_raw: Path | None, log) -> dict:
    from common.http import make_session
    from common.sparql import SparqlClient, endpoint

    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    by_model = models_in_raw(raw_dir)
    model_list = sorted(by_model)
    log(f"lookups: {len(model_list)} model numbers in the in-scope editions")
    sc = SparqlClient(endpoint("frink"), timeout=300)
    t = time.time()
    matches = frink_matches(sc, model_list)
    # the full designations the report prints for some models (5157 -> 5157M/S): exact matches only
    desig = {r["designation"]: m for m, r in printed_designations().items() if m in by_model}
    for r in frink_matches(sc, sorted(desig)):
        if r["model"] in desig and r["how"] in ("exact-model", "exact-catalog"):
            matches.append({**r, "model": desig[r["model"]], "how": "printed-designation"})
    devices = sorted({r["device"] for r in matches})
    details = frink_device_details(sc, devices)
    log(
        f"lookups: FRINK {len(matches)} candidate rows, {len(devices)} device records ({time.time() - t:.0f} s)"
    )
    write_tsv(raw_dir / "frink" / "matches.tsv", ["model", "device", "how", "company"], matches)
    write_tsv(raw_dir / "frink" / "devices.tsv", ["device", "record_key", "model_number", "catalog_number", "company",
              "brand", "labeler", "product_codes", "primary_di", "all_dis", "distribution_status", "mri_status"],
              details)  # fmt: skip
    session = make_session(min_interval=1.5, headers={"Accept": "application/json"})
    gdir = raw_dir / "gudid"
    reused = queried = 0
    for m in model_list:
        dest = gdir / f"{m}.json"
        old = prev_raw / "gudid" / f"{m}.json" if prev_raw else None
        if old is not None and old.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(old.read_bytes())
            reused += 1
            continue
        gudid_search(session, m, dest)
        queried += 1
    log(f"lookups: AccessGUDID {queried} searched, {reused} reused from the previous run")
    info = {"started": started, "frink": endpoint("frink"), "accessgudid": GUDID_SEARCH, "models": len(model_list),
            "frink_candidate_rows": len(matches), "frink_devices": len(devices), "gudid_searched": queried,
            "gudid_reused": reused}  # fmt: skip
    (raw_dir / "lookups.json").write_text(json.dumps(info, indent=1, sort_keys=True), encoding="utf-8")
    return info


# --- transform side -------------------------------------------------------------------------------
def load_lookups(raw_dir: Path) -> tuple[list[dict], dict[str, dict], dict[str, dict]]:
    matches = read_tsv(raw_dir / "frink" / "matches.tsv")
    devices = {d["device"]: d for d in read_tsv(raw_dir / "frink" / "devices.tsv")}
    gudid = {}
    for f in sorted((raw_dir / "gudid").glob("*.json")):
        gudid[f.stem] = json.loads(f.read_text(encoding="utf-8"))
    return matches, devices, gudid


def resolve(
    model_list: list[str], matches: list[dict], devices: dict[str, dict], gudid: dict[str, dict]
) -> dict:
    """Returns {links: [...], unresolved: [{model, reason, ...}], rejected: [...]}.

    One link per (model, device record), with the best method for that pair. Only Abbott records qualify.
    A model with an exact-model record does not also get lead-length or catalog links (the exact record is
    the device); exact-catalog is used only without an exact-model record; lead-length only without both."""
    by_model: dict[str, list[dict]] = defaultdict(list)
    rejected = []
    for r in matches:
        if not is_abbott(r.get("company")):
            rejected.append(
                {**r, "reason": f"company {r.get('company') or '(none)'!r} is not Abbott/St. Jude"}
            )
            continue
        if r["device"] not in devices:
            rejected.append({**r, "reason": "device record details missing"})
            continue
        by_model[r["model"]].append(r)
    links, unresolved = [], []
    for m in model_list:
        cands = by_model.get(m, [])
        cc = gudid_crosscheck(m, gudid.get(m))
        best = None
        for method in ("exact-model", "exact-catalog", "printed-designation", "lead-length"):
            sel = [c for c in cands if c["how"] == method]
            if sel:
                best = method
                break
        if best is None:
            reason = {
                "found": "in AccessGUDID (Abbott, same model) but no matching record in the FRINK GUDID snapshot",
                "absent": "no Abbott record with this model number in FRINK (exact, catalog or lead-length match) and the "
                "AccessGUDID search for it lists no Abbott record (likely pre-UDI or discontinued; the search does "
                "not match length-suffixed catalog numbers, so for leads this is weaker evidence)",
                "inconclusive": "not in FRINK; AccessGUDID search inconclusive (generic number, other companies first)",
                "not_queried": "not in FRINK; AccessGUDID not queried",
            }[cc["status"]]
            unresolved.append({"model": m, "reason": reason, "gudid_status": cc["status"],
                               "gudid_record_keys": " ".join(cc["record_keys"])})  # fmt: skip
            continue
        seen = set()
        for c in sorted((c for c in cands if c["how"] == best), key=lambda c: c["device"]):
            if c["device"] in seen:
                continue
            seen.add(c["device"])
            d = devices[c["device"]]
            key = d["record_key"]
            evidence = (f"FRINK {c['device']}: versionModelNumber={d.get('model_number')!r}, "
                        f"catalogNumber={d.get('catalog_number')!r}, companyName={d.get('company')!r}; "
                        + {"exact-model": f"versionModelNumber equals {m!r}",
                           "exact-catalog": f"catalogNumber equals {m!r}",
                           "printed-designation": _designation_evidence(m),
                           "lead-length": f"{c.get('matched') or '?'!r} is {m!r} plus a lead length in cm"}[best])  # fmt: skip
            if cc["status"] == "found":
                evidence += "; AccessGUDID search lists " + (
                    "this record" if key in cc["record_keys"] else "other records"
                )
            links.append({
                "model": m, "device": c["device"], "method": best, "confidence": METHODS[best], "evidence": evidence,
                "record_key": key, "model_number": d.get("model_number", ""), "catalog_number": d.get("catalog_number", ""),
                "company": d.get("company", ""), "brand": d.get("brand", ""), "labeler": d.get("labeler", ""),
                "product_codes": d.get("product_codes", ""), "primary_di": d.get("primary_di", ""),
                "gudid_crosscheck": cc["status"], "gudid_lists_record": key in cc["record_keys"],
            })  # fmt: skip
    return {"links": links, "unresolved": unresolved, "rejected": rejected}
