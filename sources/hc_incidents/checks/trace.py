"""Record-level trace: raw .dsv rows -> the built graph, field by field, for a seeded stratified sample.

For each sampled incident the expected triples are re-derived from the raw extract with
``checks.rawread`` (standard-library csv, no pandas, nothing from extract.py / transform.py) and the
mapping tables below, which restate the data dictionary and DECISIONS.md D3-D13 independently. The
graph side is read with SPARQL (a temporary TDB2 store inside validate.py, or Fuseki :3040 from the CLI).

Compared, closed-world (every predicate except rdfs:label and core: provenance must match exactly, so an
unexpected or dropped field is a mismatch):

* the incident node: type, the five type flags, receipt/awareness/incident dates, receipt year,
  severity, region, mandatory-report days, every code assignment (typed property -> code), the
  ``hci:manufacturer`` shortcut;
* every IncidentDevice node (device, trade name, preferred-name code, risk class, usage) and every
  IncidentCompanyRole node (company, roles, submitter flag): the sets of nodes must also match;

and, per referenced node: device and company labels (most frequent name, re-derived), preferred-name
code notation, and for every assigned code its notation, type, retired flag, ``replacedBy`` and
``resolvedTo`` (retired -> replacement chains re-resolved here). Each node must have exactly one
rdfs:label and the provenance triples (sourceRecordId = the raw key). Finally no value of a dropped
column (French duplicates) may appear in any literal of the incident's nodes.

    python -m sources.hc_incidents.checks.trace --extract <raw>/extract \
        --endpoint http://localhost:3040/hc_incidents/sparql --out trace.json
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common.iri import HC_INCIDENTS as HC  # noqa: E402  (the shared IRI contract, spec §4)
from sources.hc_incidents.checks import fault_sql, rawread  # noqa: E402

SEED = 20261208
HCI = HC.base + "ns/"
CORE = "https://bmedesign.org/core/ns/"
XSD = "http://www.w3.org/2001/XMLSchema#"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
SKOS_NOTATION = "http://www.w3.org/2004/02/skos/core#notation"
STRING, BOOL, INT, DATE, GYEAR = (XSD + x for x in ("string", "boolean", "integer", "date", "gYear"))

# --- mapping tables, restated from the data dictionary and DECISIONS.md --------------------------
SEVERITY = {  # D5: blank -> no triple
    "DEATH": "SeverityDeath",
    "INJURY": "SeverityInjury",
    "POTENTIAL FOR DEATH/INJURY": "SeverityPotentialDeathInjury",
    "MINIMAL/NO ADVERSE HEALTH CONSEQUENCES": "SeverityMinimal",
    "UNASSIGNED": "SeverityUnassigned",
}
# D4: concept, mandatory, voluntary, recallLinked, batchForeign, summaryReport
INCIDENT_TYPE = {
    "Mandatory problem report": ("TypeMandatory", 1, 0, 0, 0, 0),
    "Mandatory problem report linked to a recall": ("TypeMandatoryRecall", 1, 0, 1, 0, 0),
    "Voluntary problem report": ("TypeVoluntary", 0, 1, 0, 0, 0),
    "Voluntary problem report linked to a recall": ("TypeVoluntaryRecall", 0, 1, 1, 0, 0),
    "Voluntary and Mandatory problem reports": ("TypeVoluntaryAndMandatory", 1, 1, 0, 0, 0),
    "Voluntary and Mandatory problem reports linked to a recall": (
        "TypeVoluntaryAndMandatoryRecall",
        1,
        1,
        1,
        0,
        0,
    ),
    "Batch Entries (compiled foreign mandatory reports)": ("TypeBatchForeign", 1, 0, 0, 1, 0),
    "Summary mandatory reports": ("TypeSummaryMandatory", 1, 0, 0, 0, 1),
    "No device licence": ("TypeNoDeviceLicence", 0, 0, 0, 0, 0),
    "others": ("TypeOther", 0, 0, 0, 0, 0),
}
FLAGS = ("mandatory", "voluntary", "recallLinked", "batchForeign", "summaryReport")
ROLE = {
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
CODE_PROPERTY = {  # D14
    "Medical Device Problem": ("deviceProblem", "CodeTypeDeviceProblem"),
    "Health Effect": ("healthEffect", "CodeTypeHealthEffect"),
    "Manufacturer Investigation Method": ("investigationMethod", "CodeTypeInvestigationMethod"),
    "Manufacturer Investigation Findings": ("investigationFinding", "CodeTypeInvestigationFinding"),
    "Manufacturer Investigation Conclusion": ("investigationConclusion", "CodeTypeInvestigationConclusion"),
    "": ("unspecifiedCode", "CodeTypeUnspecified"),
}
CODE_CHECKED = ("retired", "codeType", "resolvedTo", "replacedBy")
FAULT_CONCEPT = {  # D25: derived device-fault label -> concept (restated; labels from checks.fault_sql)
    "device_caused": "FaultDeviceCaused",
    "falsified_device": "FaultFalsifiedDevice",
    "known_inherent_risk": "FaultKnownInherentRisk",
    "not_device_caused": "FaultNotDeviceCaused",
    "unknown": "FaultUnknown",
}


def iri(x: object) -> tuple:
    return ("iri", str(x))  # str(): rdflib URIRefs never compare equal to plain strings


def lit(v: object, dt: str = STRING) -> tuple:
    if isinstance(v, bool):
        return ("lit", "true" if v else "false", BOOL)
    return ("lit", str(v), dt)


def h(name: str) -> str:
    return HCI + name


# --- sampling --------------------------------------------------------------------------------
def scan(extract_dir: Path, codes: dict[str, dict]) -> dict:
    """Pass 1: per-incident features for stratification and the coverage quotas."""
    f: dict = {"stratum": {}, "group": defaultdict(set), "incident_rows": Counter()}
    dated: list[tuple[str, object]] = []
    for r in rawread.rows(extract_dir, "INCIDENT"):
        iid = r["INCIDENT_ID"]
        f["incident_rows"][iid] += 1
        f["stratum"][iid] = (r["RECEIPT_DT"][:4], r["HAZARD_SEVERITY_CODE_E"] or "(blank)")
        if not r["HAZARD_SEVERITY_CODE_E"]:
            f["group"]["blank_severity"].add(iid)
        for col in ("INC_AWARE_DT", "INCIDENT_DT"):
            if r[col] and rawread.iso_date(r[col]) is None:
                f["group"]["invalid_date_dropped"].add(iid)
            elif r[col]:
                dated.append((iid, rawread.iso_date(r[col])))
        if r["INCIDENT_DT"]:
            f["group"]["has_incident_date"].add(iid)
    # D3: the extract's date is its last valid receipt date; later awareness/incident dates are dropped
    f["latest_receipt"] = max(
        d for d in (rawread.iso_date(r["RECEIPT_DT"]) for r in rawread.rows(extract_dir, "INCIDENT")) if d
    )
    f["group"]["date_after_extract_dropped"] = {i for i, d in dated if d > f["latest_receipt"]}
    devs: dict[str, set] = defaultdict(set)
    pairs: Counter = Counter()
    for r in rawread.rows(extract_dir, "INCIDENT_DEVICE"):
        devs[r["INCIDENT_ID"]].add(r["DEVICE_ID"])
        pairs[(r["INCIDENT_ID"], r["DEVICE_ID"])] += 1
        if r["RISK_CLASSIFICATION"] == "0":
            f["group"]["risk_class_0"].add(r["INCIDENT_ID"])
        if r["PREF_NAME_CODE"][2:3] >= "Q":
            f["group"]["hc_own_letter_pref_code"].add(r["INCIDENT_ID"])
    f["group"]["multi_device"] = {i for i, s in devs.items() if len(s) > 1}
    f["group"]["duplicate_device_row"] = {i for (i, _), n in pairs.items() if n > 1}
    comps: dict[str, set] = defaultdict(set)
    for r in rawread.rows(extract_dir, "INCIDENT_COMPANY"):
        comps[r["INCIDENT_ID"]].add(r["COMPANY_ID"])
        if "," in r["ROLE_E"]:
            f["group"]["multi_role"].add(r["INCIDENT_ID"])
    f["group"]["multi_company"] = {i for i, s in comps.items() if len(s) > 1}
    coded = set()
    for r in rawread.rows(extract_dir, "INCIDENT_PATIENT_DEVICE_CODE"):
        iid, c = r["INCIDENT_ID"], codes.get(r["PATIENT_DEV_CD"])
        coded.add(iid)
        if c is None:
            continue
        if c["retired"]:
            if len(c["replacements"]) > 1:
                f["group"]["retired_code_two_replacements"].add(iid)
            elif c["final"]:
                f["group"]["retired_code_resolved"].add(iid)
            else:
                f["group"]["retired_code_unresolved"].add(iid)
        elif c["imdrf"]:
            f["group"]["imdrf_code"].add(iid)
        if not c["type"]:
            f["group"]["untyped_code"].add(iid)
    f["group"]["no_codes"] = set(f["stratum"]) - coded
    return f


QUOTAS = {  # coverage minimums drawn first (seeded), then strata are filled round-robin
    "multi_device": 20,
    "multi_company": 20,
    "multi_role": 5,
    "retired_code_resolved": 15,
    "retired_code_unresolved": 5,
    "retired_code_two_replacements": 4,
    "imdrf_code": 15,
    "untyped_code": 3,
    "no_codes": 5,
    "blank_severity": 5,
    "invalid_date_dropped": 5,
    "risk_class_0": 5,
    "duplicate_device_row": 8,
    "date_after_extract_dropped": 5,
    "hc_own_letter_pref_code": 5,
    "has_incident_date": 5,
}


def _num(i: str) -> tuple:
    return (len(i), i)


def sample(features: dict, n: int = 200, seed: int = SEED) -> list[str]:
    """Quota groups first, then one incident per (receipt year, severity) stratum in turn."""
    rng = random.Random(seed)
    every = sorted(features["stratum"], key=_num)
    if n >= len(every):
        return every
    chosen: list[str] = []
    taken: set[str] = set()
    for g, k in QUOTAS.items():
        pool = sorted(features["group"].get(g, set()) - taken, key=_num)
        for i in rng.sample(pool, min(k, len(pool))):
            chosen.append(i)
            taken.add(i)
    strata: dict[tuple, list[str]] = defaultdict(list)
    for i in every:
        if i not in taken:
            strata[features["stratum"][i]].append(i)
    keys = sorted(strata)
    rng.shuffle(keys)
    for k in keys:
        rng.shuffle(strata[k])
    while len(chosen) < n and any(strata.values()):
        for k in keys:
            if strata[k] and len(chosen) < n:
                i = strata[k].pop()
                chosen.append(i)
                taken.add(i)
    return sorted(chosen, key=_num)


def composition(features: dict, ids: list[str]) -> dict:
    s = set(ids)
    years = Counter(features["stratum"][i][0] for i in ids)
    return {
        "incidents": len(ids),
        "receipt_years": dict(sorted(years.items())),
        "before_2018": sum(n for y, n in years.items() if y < "2018"),
        "from_2018": sum(n for y, n in years.items() if y >= "2018"),
        "severity": dict(sorted(Counter(features["stratum"][i][1] for i in ids).items())),
        "groups": {g: len(s & features["group"].get(g, set())) for g in QUOTAS},
        "strata_covered": len({features["stratum"][i] for i in ids}),
        "strata_in_extract": len(set(features["stratum"].values())),
    }


# --- expectations ----------------------------------------------------------------------------
def collect(extract_dir: Path, ids: list[str]) -> dict:
    """Pass 2: raw rows of the sampled incidents, plus every row naming their devices / companies
    (needed to re-derive the 'most frequent name' labels)."""
    want = set(ids)
    raw: dict = {
        "incident": {},
        "device": defaultdict(list),
        "company": defaultdict(list),
        "codes": defaultdict(list),
    }
    for r in rawread.rows(extract_dir, "INCIDENT"):
        if r["INCIDENT_ID"] in want:
            raw["incident"][r["INCIDENT_ID"]] = r
    devs, comps = set(), set()
    for r in rawread.rows(extract_dir, "INCIDENT_DEVICE"):
        if r["INCIDENT_ID"] in want:
            raw["device"][r["INCIDENT_ID"]].append(r)
            devs.add(r["DEVICE_ID"])
    for r in rawread.rows(extract_dir, "INCIDENT_COMPANY"):
        if r["INCIDENT_ID"] in want:
            raw["company"][r["INCIDENT_ID"]].append(r)
            comps.add(r["COMPANY_ID"])
    for r in rawread.rows(extract_dir, "INCIDENT_PATIENT_DEVICE_CODE"):
        if r["INCIDENT_ID"] in want:
            raw["codes"][r["INCIDENT_ID"]].append(r["PATIENT_DEV_CD"])
    dn: dict[str, Counter] = defaultdict(Counter)
    for r in rawread.rows(extract_dir, "INCIDENT_DEVICE"):
        if r["DEVICE_ID"] in devs and r["TRADE_NAME"]:
            dn[r["DEVICE_ID"]][r["TRADE_NAME"]] += 1
    cn: dict[str, Counter] = defaultdict(Counter)
    for r in rawread.rows(extract_dir, "INCIDENT_COMPANY"):
        if r["COMPANY_ID"] in comps and r["COMPANY_NAME"]:
            cn[r["COMPANY_ID"]][r["COMPANY_NAME"]] += 1

    def top(c: Counter) -> str | None:
        return min(c.items(), key=lambda kv: (-kv[1], kv[0]))[0] if c else None

    raw["device_label"] = {d: top(dn[d]) or f"Health Canada device {d}" for d in devs}
    raw["company_label"] = {c: top(cn[c]) or f"(name not given) Health Canada company {c}" for c in comps}
    return raw


def expected(iid: str, raw: dict, codes: dict[str, dict]) -> dict:
    """{'nodes': {iri: {'closed': set|None, 'only': {pred: set}, 'record_id': str}}, 'dropped': set}."""
    r = raw["incident"][iid]
    inc = HC.mint("incident", iid)
    nodes: dict[str, dict] = {}
    e: set = {(RDF_TYPE, iri(h("Incident")))}
    concept, *flags = INCIDENT_TYPE[r["INCIDENT_TYPE_E"]]
    e.add((h("incidentType"), iri(h(concept))))
    for name, val in zip(FLAGS, flags, strict=True):
        e.add((h(name), lit(bool(val))))
    rd = rawread.iso_date(r["RECEIPT_DT"])
    if rd:
        e.add((h("receiptDate"), lit(rd.isoformat(), DATE)))
        e.add((h("receiptYear"), lit(f"{rd.year:04d}", GYEAR)))
    for col, prop in (("INC_AWARE_DT", "awarenessDate"), ("INCIDENT_DT", "incidentDate")):
        d = rawread.iso_date(r[col])
        if d and d <= raw["latest_receipt"]:
            e.add((h(prop), lit(d.isoformat(), DATE)))
    if r["HAZARD_SEVERITY_CODE_E"]:
        e.add((h("hazardSeverity"), iri(h(SEVERITY[r["HAZARD_SEVERITY_CODE_E"]]))))
    if r["SOURCE_OF_RECALL_E"]:
        e.add((h("regionOfOccurrence"), lit(r["SOURCE_OF_RECALL_E"])))
    if r["MANDATORY_RPT"]:
        e.add((h("mandatoryReportDays"), lit(int(r["MANDATORY_RPT"]), INT)))
    lab, reason, basis = raw["fault"][iid]  # D25, from the SQL re-implementation
    e.add((h("deviceFaultLabel"), iri(h(FAULT_CONCEPT[lab]))))
    for x in reason.split(";"):
        e.add((h("deviceFaultReason"), lit(x)))
    for cid in basis:
        e.add((h("deviceFaultBasis"), iri(HC.mint("code", cid))))
    for cid in raw["codes"].get(iid, []):
        e.add((h(CODE_PROPERTY[codes[cid]["type"]][0]), iri(HC.mint("code", cid))))
        c = codes[cid]
        cnode = str(HC.mint("code", cid))
        ce: dict[str, set] = {
            SKOS_NOTATION: {lit(c["imdrf"])} if c["imdrf"] else set(),
            h("retired"): {lit(c["retired"])},
            h("codeType"): {iri(h(CODE_PROPERTY[c["type"]][1]))},
            h("resolvedTo"): {iri(HC.mint("code", f)) for f in c["resolved"]},
            h("replacedBy"): {iri(HC.mint("code", f)) for f in c["final"]} if c["retired"] else set(),
            RDF_TYPE: {iri(h("ImdrfCode")), iri("http://www.w3.org/2004/02/skos/core#Concept")},
        }
        nodes[cnode] = {"kind": "code", "closed": None, "only": ce, "record_id": cid}

    first: dict[str, dict] = {}
    names: dict[str, list[str]] = defaultdict(list)
    for d in raw["device"].get(iid, []):
        first.setdefault(d["DEVICE_ID"], d)  # repeated (incident, device) rows: one node (D8) ...
        if d["TRADE_NAME"] and d["TRADE_NAME"] not in names[d["DEVICE_ID"]]:
            names[d["DEVICE_ID"]].append(d["TRADE_NAME"])  # ... that keeps every distinct trade name
    for did, d in first.items():
        s = str(HC.mint("incident-device", iid, did))
        de = {
            (RDF_TYPE, iri(h("IncidentDevice"))),
            (h("incident"), iri(inc)),
            (h("device"), iri(HC.mint("device", did))),
            (h("prefNameCode"), iri(HC.mint("pref-code", d["PREF_NAME_CODE"]))),
        }
        for tn in names[did]:
            de.add((h("tradeName"), lit(tn)))
        if d["RISK_CLASSIFICATION"]:
            de.add((h("riskClassRecorded"), lit(int(d["RISK_CLASSIFICATION"]), INT)))
            if d["RISK_CLASSIFICATION"] in ("1", "2", "3", "4"):
                de.add((h("riskClass"), lit(int(d["RISK_CLASSIFICATION"]), INT)))
        if d["USAGE_CODE_TERM_E"]:
            de.add((h("usageSpecialty"), lit(d["USAGE_CODE_TERM_E"])))
        nodes[s] = {"kind": "incident-device", "closed": de, "record_id": f"{iid}|{did}"}
        nodes[str(HC.mint("device", did))] = {
            "kind": "device",
            "closed": None,
            "only": {RDF_TYPE: {iri(h("Device"))}, RDFS_LABEL: {lit(raw["device_label"][did])}},
            "record_id": did,
        }
        pc = d["PREF_NAME_CODE"]
        nodes[str(HC.mint("pref-code", pc))] = {
            "kind": "pref-code",
            "closed": None,
            "only": {RDF_TYPE: {iri(h("PreferredNameCode"))}, SKOS_NOTATION: {lit(pc)}},
            "record_id": pc,
        }

    roles: dict[str, set] = defaultdict(set)
    submit: dict[str, bool] = defaultdict(bool)
    for c in raw["company"].get(iid, []):
        roles[c["COMPANY_ID"]] |= {x.strip() for x in c["ROLE_E"].strip("()").split(",") if x.strip()}
        submit[c["COMPANY_ID"]] |= c["SUBMITTER_FLAG_E"] == "Yes"
    for cid, rs in roles.items():
        s = str(HC.mint("company-role", iid, cid))
        ce2 = {
            (RDF_TYPE, iri(h("IncidentCompanyRole"))),
            (h("incident"), iri(inc)),
            (h("company"), iri(HC.mint("company", cid))),
            (h("submitter"), lit(submit[cid])),
        }
        ce2 |= {(h("role"), iri(h(ROLE[x]))) for x in rs}
        nodes[s] = {"kind": "company-role", "closed": ce2, "record_id": f"{iid}|{cid}"}
        nodes[str(HC.mint("company", cid))] = {
            "kind": "company",
            "closed": None,
            "only": {
                RDF_TYPE: {iri(h("Company")), iri("https://bmedesign.org/core/ns/Organization")},
                RDFS_LABEL: {lit(raw["company_label"][cid])},
            },
            "record_id": cid,
        }
        if "MANUFACTURER" in rs:
            e.add((h("manufacturer"), iri(HC.mint("company", cid))))
    nodes[str(inc)] = {"kind": "incident", "closed": e, "record_id": iid}

    dropped = set()  # French duplicates that differ from every kept value of the same row
    pairs = [("INCIDENT", r)] + [("INCIDENT_DEVICE", d) for d in raw["device"].get(iid, [])]
    pairs += [("INCIDENT_COMPANY", c) for c in raw["company"].get(iid, [])]
    for table, row in pairs:
        kept = " ".join(v for k, v in row.items() if k not in rawread.DROPPED[table]).lower()
        for col in rawread.DROPPED[table]:
            v = row[col]
            if len(v) >= 4 and v.lower() not in kept:
                dropped.add(v)
    return {"nodes": nodes, "dropped": dropped, "incident": str(inc)}


# --- graph side ------------------------------------------------------------------------------
def _term(row: dict) -> tuple:
    o = row["o"]
    if "lang" in row and row["lang"]:
        return ("lang", o, row["lang"].lower())
    if "dt" in row and row["dt"]:
        return ("lit", o, row["dt"])
    return ("iri", o)


def fetch(store, iids: list[str], extra_nodes: list[str], batch: int = 25) -> dict[str, set]:
    """subject -> {(p, term)} for the incidents, every node pointing at them with hci:incident, and the
    referenced device / company / pref-code / code nodes."""
    got: dict[str, set] = defaultdict(set)
    sel = "SELECT ?s ?p ?o (DATATYPE(?o) AS ?dt) (LANG(?o) AS ?lang) WHERE {"

    def run(q: str) -> None:
        for row in store.select(q):
            got[row["s"]].add((row["p"], _term(row)))

    incs = [str(HC.mint("incident", i)) for i in iids]
    for k in range(0, len(incs), batch):
        vals = " ".join(f"<{x}>" for x in incs[k : k + batch])
        run(f"{sel} VALUES ?s {{ {vals} }} ?s ?p ?o }}")
        run(f"{sel} VALUES ?i {{ {vals} }} ?s <{h('incident')}> ?i . ?s ?p ?o }}")
    for k in range(0, len(extra_nodes), batch * 4):
        vals = " ".join(f"<{x}>" for x in extra_nodes[k : k + batch * 4])
        run(f"{sel} VALUES ?s {{ {vals} }} ?s ?p ?o }}")
    return got


def compare(exp: dict, got: dict[str, set], dataset: str | None) -> list[dict]:
    """Mismatches for one incident (empty list = every checked field agrees)."""
    bad: list[dict] = []
    inc = exp["incident"]
    pointing = {s for s, po in got.items() if (h("incident"), ("iri", inc)) in po}
    expected_pointing = {s for s, n in exp["nodes"].items() if n["closed"] and s != inc}
    for s in sorted(pointing - expected_pointing):
        bad.append({"node": s, "problem": "unexpected node points at the incident"})
    for s, spec in exp["nodes"].items():
        po = got.get(s, set())
        if not po:
            bad.append({"node": s, "problem": "node missing from graph"})
            continue
        labels = [o for p, o in po if p == RDFS_LABEL]
        if len(labels) != 1:
            bad.append({"node": s, "problem": f"{len(labels)} rdfs:label values"})
        rec = [o for p, o in po if p == CORE + "sourceRecordId"]
        if rec != [lit(spec["record_id"])]:
            bad.append({"node": s, "problem": "sourceRecordId", "got": rec, "expected": spec["record_id"]})
        ds = [o for p, o in po if p == CORE + "sourceDataset"]
        if len(ds) != 1 or (dataset and ds[0] != ("iri", dataset)):
            bad.append({"node": s, "problem": "sourceDataset", "got": ds})
        if len([o for p, o in po if p == CORE + "retrievedAt"]) != 1:
            bad.append({"node": s, "problem": "retrievedAt not exactly once"})
        if spec["closed"] is not None:
            body = {(p, o) for p, o in po if p != RDFS_LABEL and not p.startswith(CORE)}
            for p, o in sorted(spec["closed"] - body):
                bad.append({"node": s, "problem": "missing", "p": p, "o": o})
            for p, o in sorted(body - spec["closed"]):
                bad.append({"node": s, "problem": "unexpected", "p": p, "o": o})
        else:
            for p, want in spec["only"].items():
                have = {o for p2, o in po if p2 == p}
                if have != want:
                    bad.append(
                        {"node": s, "problem": "value", "p": p, "got": sorted(have), "expected": sorted(want)}
                    )
    # French code terms and preferred names are kept on purpose (skos:altLabel@fr), so only the record
    # nodes built from the incident's own rows are searched for dropped values
    own = [s for s, nd in exp["nodes"].items() if nd["kind"] not in ("code", "pref-code")]
    lits = {o[1].lower() for s in own for p, o in got.get(s, set()) if o[0] != "iri"}
    for v in exp["dropped"]:
        hit = [x for x in lits if v.lower() in x]
        if hit:
            bad.append({"node": inc, "problem": "dropped-column value present", "value": v, "in": hit[:2]})
    return bad


def run_trace(
    extract_dir: Path,
    store,
    n: int = 200,
    seed: int = SEED,
    dataset: str | None = None,
    fault_mapping: Path | None = None,
) -> dict:
    extract_dir = Path(extract_dir)
    codes = rawread.code_table(extract_dir)
    feats = scan(extract_dir, codes)
    ids = sample(feats, n, seed)
    raw = collect(extract_dir, ids)
    raw["latest_receipt"] = feats["latest_receipt"]
    raw["fault"] = fault_sql.raw_labels(extract_dir, fault_mapping or fault_sql.DEFAULT_MAPPING, set(ids))[
        "labels"
    ]
    exps = {i: expected(i, raw, codes) for i in ids}
    extra = sorted({s for e in exps.values() for s, nd in e["nodes"].items() if nd["closed"] is None})
    got = fetch(store, ids, extra)
    problems = {i: compare(exps[i], got, dataset) for i in ids}
    bad = {i: p for i, p in problems.items() if p}
    kinds = Counter(
        p["problem"] + (f" {re.split('[/#]', p['p'])[-1]}" if "p" in p else "")
        for v in bad.values()
        for p in v
    )
    return {
        "ok": not bad and bool(ids),
        "seed": seed,
        "sampled": len(ids),
        "nodes_checked": sum(len(e["nodes"]) for e in exps.values()),
        "fields_compared": sum(
            len(nd["closed"]) if nd["closed"] is not None else sum(len(x) for x in nd["only"].values())
            for e in exps.values()
            for nd in e["nodes"].values()
        ),
        "dropped_values_checked": sum(len(e["dropped"]) for e in exps.values()),
        "incidents_with_mismatch": len(bad),
        "mismatch_kinds": dict(kinds.most_common()),
        "examples": {i: v[:5] for i, v in list(bad.items())[:10]},
        "duplicate_incident_ids_in_raw": sorted(i for i, c in feats["incident_rows"].items() if c > 1)[:20],
        "composition": composition(feats, ids),
        "incident_ids": ids,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--extract", required=True, type=Path)
    ap.add_argument("--endpoint", required=True, help="SPARQL endpoint of the loaded graph")
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    from common.sparql import SparqlClient

    res = run_trace(a.extract, SparqlClient(a.endpoint, timeout=600), a.n, a.seed)
    text = json.dumps(res, indent=1, default=str)
    if a.out:
        a.out.write_text(text)
    print(
        json.dumps(
            {
                k: res[k]
                for k in (
                    "ok",
                    "sampled",
                    "nodes_checked",
                    "fields_compared",
                    "incidents_with_mismatch",
                    "mismatch_kinds",
                )
            },
            indent=1,
        )
    )
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
