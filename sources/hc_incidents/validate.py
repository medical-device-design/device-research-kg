"""Validation ladder for hc_incidents (spec §8): steps 0-4 and 6 automated, step 5 = human review sheet.

The built graph is loaded into a temporary TDB2 store (``localtdb``) so reconciliation, guard and
competency queries run as SPARQL on exactly what will be loaded into :3040. Writes
``<run-dir>/validation.json`` and ``<run-dir>/competency_results.json``; exit 0 only if passed.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common_args import EXIT_FAILED, EXIT_OK, parse_args  # noqa: E402

from common import validate as v  # noqa: E402
from common.ids import is_product_code  # noqa: E402
from common.iri import HC_INCIDENTS  # noqa: E402
from common.manifest import Manifest, write_json_atomic  # noqa: E402
from common.void import CC0, dataset_iri, problems  # noqa: E402
from sources.hc_incidents.checks import rawread  # noqa: E402
from sources.hc_incidents.extract import CODE_TYPES, INCIDENT_TYPES, ROLES, SEVERITIES  # noqa: E402

HERE = Path(__file__).resolve().parent
QUERIES = HERE / "queries"
REPO = HERE.parents[1]
P = """PREFIX hci: <https://bmedesign.org/hc-device-incidents-kg/ns/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX core: <https://bmedesign.org/core/ns/>
PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
PREFIX owl: <http://www.w3.org/2002/07/owl#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
"""
ASSIGN_PROPS = (
    "deviceProblem",
    "healthEffect",
    "investigationMethod",
    "investigationFinding",
    "investigationConclusion",
    "unspecifiedCode",
)
OUR_CLASSES = (
    "Incident",
    "IncidentDevice",
    "Device",
    "Company",
    "IncidentCompanyRole",
    "ImdrfCode",
    "PreferredNameCode",
    "ProductCodeLink",
)

GUARDS = {
    **v.STANDARD_GUARDS,
    "accepted_link_not_agree_or_partial": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?l hci:linkStatus hci:LinkAccepted ;
        hci:matchClass ?c FILTER(?c NOT IN ("agree", "partial")) }""",
    "accepted_link_match_score_below_0_6": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?l hci:linkStatus hci:LinkAccepted ;
        hci:matchScore ?c FILTER(?c < 0.6) }""",
    "accepted_link_from_hc_own_letter_code": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?l hci:linkStatus hci:LinkAccepted ;
        hci:fromPrefCode/skos:notation ?n0 FILTER(REGEX(?n0, "^[0-9]{2}[Q-Z]")) }""",
    "pref_code_with_two_accepted_links": P
    + """SELECT (COUNT(*) AS ?n) WHERE { { SELECT ?p WHERE {
        ?l hci:linkStatus hci:LinkAccepted ; hci:fromPrefCode ?p } GROUP BY ?p HAVING (COUNT(?l) > 1) } }""",
    "dangling_code_assignment": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?i ?p ?c .
        FILTER(?p IN (hci:deviceProblem, hci:healthEffect, hci:investigationMethod, hci:investigationFinding,
                      hci:investigationConclusion, hci:unspecifiedCode))
        FILTER NOT EXISTS { ?c a hci:ImdrfCode } }""",
    "dangling_broader": P
    + "SELECT (COUNT(*) AS ?n) WHERE { ?c skos:broader ?p FILTER NOT EXISTS { ?p a hci:ImdrfCode } }",
    "retired_replacement_not_resolved": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?c hci:retired true ; hci:codeType ?t ; hci:replacedBy ?r .
        ?r hci:codeType ?t FILTER NOT EXISTS { ?c hci:resolvedTo ?r } }""",
    "resolved_to_other_code_type": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?c hci:resolvedTo ?r ; hci:codeType ?a .
        ?r hci:codeType ?b FILTER(?a != ?b) }""",
    "retired_resolved_to_non_replacement": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?c hci:retired true ; hci:resolvedTo ?r
        FILTER NOT EXISTS { ?c hci:replacedBy ?r } }""",
    "resolved_to_retired_code": P
    + "SELECT (COUNT(*) AS ?n) WHERE { ?c hci:resolvedTo ?r . ?r hci:retired true }",
    "active_code_not_resolved_to_itself": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?c a hci:ImdrfCode ; hci:retired false
        FILTER NOT EXISTS { ?c hci:resolvedTo ?c } }""",
    "incident_without_device": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?i a hci:Incident
        FILTER NOT EXISTS { ?d a hci:IncidentDevice ; hci:incident ?i } }""",
    "dangling_incident_reference": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?d hci:incident ?i
        FILTER NOT EXISTS { ?i a hci:Incident } }""",
    "dangling_pref_code_reference": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?d hci:prefNameCode ?p
        FILTER NOT EXISTS { ?p a hci:PreferredNameCode } }""",
    "record_without_provenance": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s a ?cls .
        FILTER(?cls IN (hci:Incident, hci:IncidentDevice, hci:Device, hci:Company, hci:IncidentCompanyRole,
                        hci:ImdrfCode, hci:PreferredNameCode, hci:ProductCodeLink))
        FILTER NOT EXISTS { ?s core:sourceRecordId ?r ; core:sourceDataset ?d ; core:retrievedAt ?t } }""",
    # docs/CONFORMANCE.md A3: the build (void:Dataset) and code-scheme nodes carry the provenance block too
    "dataset_or_scheme_node_without_provenance": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s a ?cls .
        FILTER(?cls IN (<http://rdfs.org/ns/void#Dataset>, skos:ConceptScheme))
        FILTER(STRSTARTS(STR(?s), "https://bmedesign.org/hc-device-incidents-kg/id/"))
        FILTER NOT EXISTS { ?s core:sourceRecordId ?r ; core:sourceDataset ?d ; core:retrievedAt ?t } }""",
    # docs/CONFORMANCE.md A1: the family writes core:retrievedAt as xsd:date (also on the dataset/scheme nodes,
    # which the SHACL record shape does not target)
    "retrieved_at_not_xsd_date": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s core:retrievedAt ?t FILTER(DATATYPE(?t) != xsd:date) }""",
    "record_without_label": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s a ?cls .
        FILTER(?cls IN (hci:Incident, hci:IncidentDevice, hci:Device, hci:Company, hci:IncidentCompanyRole,
                        hci:ImdrfCode, hci:PreferredNameCode, hci:ProductCodeLink))
        FILTER NOT EXISTS { ?s rdfs:label ?l } }""",
    "risk_class_out_of_range": P
    + "SELECT (COUNT(*) AS ?n) WHERE { ?d hci:riskClass ?r FILTER(?r < 1 || ?r > 4) }",
    # --- added by the hardening pass (eval/reports/hc_incidents_hardening.md) ---------------------
    "owl_same_as_used": P + "SELECT (COUNT(*) AS ?n) WHERE { ?s owl:sameAs ?o }",
    "incident_type_not_controlled": P
    + f"""SELECT (COUNT(*) AS ?n) WHERE {{ ?s hci:incidentType ?v
        FILTER(?v NOT IN ({", ".join("hci:" + x for x in INCIDENT_TYPES.values())})) }}""",
    "severity_not_controlled": P
    + f"""SELECT (COUNT(*) AS ?n) WHERE {{ ?s hci:hazardSeverity ?v
        FILTER(?v NOT IN ({", ".join("hci:" + x for x in SEVERITIES.values())})) }}""",
    "role_not_controlled": P
    + f"""SELECT (COUNT(*) AS ?n) WHERE {{ ?s hci:role ?v
        FILTER(?v NOT IN ({", ".join("hci:" + x for x in ROLES.values())})) }}""",
    "code_type_not_controlled": P
    + f"""SELECT (COUNT(*) AS ?n) WHERE {{ ?s hci:codeType ?v
        FILTER(?v NOT IN ({", ".join("hci:" + x[1] for x in CODE_TYPES.values())})) }}""",
    "link_status_not_controlled": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s hci:linkStatus ?v
        FILTER(?v NOT IN (hci:LinkAccepted, hci:LinkRejected)) }""",
    "incident_not_exactly_one_receipt_date_type_year": P
    + """SELECT (COUNT(*) AS ?n) WHERE { { SELECT ?i WHERE { ?i a hci:Incident .
        OPTIONAL { ?i hci:receiptDate ?d } OPTIONAL { ?i hci:incidentType ?t } OPTIONAL { ?i hci:receiptYear ?y } }
        GROUP BY ?i HAVING (COUNT(DISTINCT ?d) != 1 || COUNT(DISTINCT ?t) != 1 || COUNT(DISTINCT ?y) != 1) } }""",
    "incident_more_than_one_severity": P
    + """SELECT (COUNT(*) AS ?n) WHERE { { SELECT ?i WHERE { ?i hci:hazardSeverity ?v }
        GROUP BY ?i HAVING (COUNT(DISTINCT ?v) > 1) } }""",
    "receipt_year_differs_from_receipt_date": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?i hci:receiptDate ?d ; hci:receiptYear ?y
        FILTER(SUBSTR(STR(?d), 1, 4) != STR(?y)) }""",
    "date_literal_not_a_valid_xsd_date": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?d
        FILTER(?p IN (hci:receiptDate, hci:awarenessDate, hci:incidentDate))
        FILTER(!isLiteral(?d) || DATATYPE(?d) != xsd:date
               || !REGEX(STR(?d), "^(19|20)[0-9]{2}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")
               || (SUBSTR(STR(?d), 6, 5) IN ("02-30", "02-31", "04-31", "06-31", "09-31", "11-31"))
               || (SUBSTR(STR(?d), 6, 5) = "02-29" && (xsd:integer(SUBSTR(STR(?d), 1, 4)) / 4) !=
                   FLOOR(xsd:integer(SUBSTR(STR(?d), 1, 4)) / 4))) }""",
    "orphan_incident_device": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?d a hci:IncidentDevice
        FILTER(NOT EXISTS { ?d hci:incident ?i . ?i a hci:Incident }
               || NOT EXISTS { ?d hci:device ?x . ?x a hci:Device }
               || NOT EXISTS { ?d hci:prefNameCode ?p }) }""",
    "orphan_company_role": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?r a hci:IncidentCompanyRole
        FILTER(NOT EXISTS { ?r hci:incident ?i . ?i a hci:Incident }
               || NOT EXISTS { ?r hci:company ?c . ?c a hci:Company }
               || NOT EXISTS { ?r hci:role ?x }) }""",
    "link_missing_endpoint_status_or_match_score": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?l a hci:ProductCodeLink
        FILTER NOT EXISTS { ?l hci:fromPrefCode ?p ; hci:toProductCode ?t ; hci:linkStatus ?s ;
                            hci:matchScore ?c } }""",
    "product_code_iri_malformed": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?l hci:toProductCode ?pc
        FILTER(!REGEX(STR(?pc), "^https://bmedesign[.]org/medical-device-kg/id/product-code/[a-z]{3}$")) }""",
    "imdrf_notation_malformed": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?c a hci:ImdrfCode ; skos:notation ?x
        FILTER(!REGEX(STR(?x), "^[A-G][0-9]{2}([0-9]{2})*$")) }""",
    "pref_code_notation_malformed": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?c a hci:PreferredNameCode ; skos:notation ?x
        FILTER(!REGEX(STR(?x), "^[0-9]{2}[A-Z]{3}$")) }""",
    # D3: no awareness/incident date before 1900 or after the extract's last receipt date (the audit found
    # 22 such dates kept without the documented flag; they are now dropped and counted by the transform)
    "date_outside_extract_window": P
    + """SELECT (COUNT(*) AS ?n) WHERE { { SELECT (MAX(?r) AS ?last) WHERE { ?x hci:receiptDate ?r } }
        ?s ?p ?d FILTER(?p IN (hci:awarenessDate, hci:incidentDate))
        FILTER(?d > ?last || ?d < "1900-01-01"^^xsd:date) }""",
    "receipt_date_after_extract_folder_date": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?ds hci:extractFolderDate ?f . ?s hci:receiptDate ?r
        FILTER(?r > ?f) }""",
    "trade_name_empty": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s hci:tradeName ?t FILTER(STRLEN(STR(?t)) = 0) }""",
    # --- derived device-fault label (D25) ----------------------------------------------------------
    "incident_fault_label_not_exactly_one": P
    + """SELECT (COUNT(*) AS ?n) WHERE {
        { SELECT ?s (COUNT(?l) AS ?k) WHERE { ?s a hci:Incident OPTIONAL { ?s hci:deviceFaultLabel ?l } }
          GROUP BY ?s } FILTER(?k != 1) }""",
    "fault_label_not_controlled": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s hci:deviceFaultLabel ?l
        FILTER(?l NOT IN (hci:FaultDeviceCaused, hci:FaultFalsifiedDevice, hci:FaultNotDeviceCaused,
                          hci:FaultKnownInherentRisk, hci:FaultUnknown)) }""",
    "fault_basis_not_own_conclusion": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s hci:deviceFaultBasis ?c
        FILTER NOT EXISTS { ?s hci:investigationConclusion ?c } }""",
    "fault_conclusion_without_basis": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:Incident
        FILTER EXISTS { ?s hci:investigationConclusion ?c } FILTER NOT EXISTS { ?s hci:deviceFaultBasis ?b } }""",
    "fault_no_conclusion_inconsistent": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:Incident
        BIND(EXISTS { ?s hci:investigationConclusion ?c } AS ?has)
        BIND(EXISTS { ?s hci:deviceFaultReason "no_conclusion" } AS ?nc)
        FILTER(?has = ?nc || (!?has && NOT EXISTS { ?s hci:deviceFaultLabel hci:FaultUnknown })) }""",
}


def graph_counts(store) -> dict:
    """Graph-side numbers for reconciliation (all from SPARQL)."""

    def c(q: str) -> int:
        return store.count(P + q)

    out = {
        "incidents": c("SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:Incident }"),
        "incident_device_pairs": c("SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:IncidentDevice }"),
        "devices": c("SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:Device }"),
        "companies": c("SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:Company }"),
        "incident_company_pairs": c("SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:IncidentCompanyRole }"),
        "codes": c("SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:ImdrfCode ; hci:termInSource true }"),
        "pref_codes": c("SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:PreferredNameCode }"),
        "deaths": c("SELECT (COUNT(*) AS ?n) WHERE { ?s hci:hazardSeverity hci:SeverityDeath }"),
        "injuries": c("SELECT (COUNT(*) AS ?n) WHERE { ?s hci:hazardSeverity hci:SeverityInjury }"),
        "links_accepted": c("SELECT (COUNT(*) AS ?n) WHERE { ?s hci:linkStatus hci:LinkAccepted }"),
        "links_rejected": c("SELECT (COUNT(*) AS ?n) WHERE { ?s hci:linkStatus hci:LinkRejected }"),
        "trade_name_values": c(
            "SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:IncidentDevice ; hci:tradeName ?t }"
        ),
        "incident_devices_with_several_trade_names": c(
            """SELECT (COUNT(*) AS ?n) WHERE { { SELECT ?s WHERE { ?s a hci:IncidentDevice ; hci:tradeName ?t }
            GROUP BY ?s HAVING (COUNT(?t) > 1) } }"""
        ),
        "receipt_dates": c("SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:Incident ; hci:receiptDate ?d }"),
        "awareness_dates": c("SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:Incident ; hci:awarenessDate ?d }"),
        "incident_dates": c("SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:Incident ; hci:incidentDate ?d }"),
        "fault_basis_links": c(
            "SELECT (COUNT(*) AS ?n) WHERE { ?s a hci:Incident ; hci:deviceFaultBasis ?b }"
        ),
    }
    for lab, concept in FAULT_CONCEPT.items():
        out[f"fault::{lab}"] = c(
            f"SELECT (COUNT(*) AS ?n) WHERE {{ ?s a hci:Incident ; hci:deviceFaultLabel hci:{concept} }}"
        )
    rows = store.select(
        P
        + """SELECT ?p (COUNT(*) AS ?n) WHERE { ?s ?p ?o
        FILTER(?p IN (hci:deviceProblem, hci:healthEffect, hci:investigationMethod, hci:investigationFinding,
                      hci:investigationConclusion, hci:unspecifiedCode)) } GROUP BY ?p"""
    )
    by = {r["p"].rsplit("/", 1)[1]: int(r["n"]) for r in rows}
    for p in ASSIGN_PROPS:
        out[f"assign::{p}"] = by.get(p, 0)
    out["assignments_total"] = sum(by.values())
    for sev, key in (("SeverityDeath", "deaths_by_year"), ("SeverityInjury", "injuries_by_year")):
        rows = store.select(
            P
            + f"""SELECT ?y (COUNT(*) AS ?n) WHERE {{ ?s hci:hazardSeverity hci:{sev} ;
            hci:receiptYear ?y }} GROUP BY ?y"""
        )
        out[key] = {r["y"][:4]: int(r["n"]) for r in rows}
    rows = store.select(
        P + "SELECT ?y (COUNT(*) AS ?n) WHERE { ?s a hci:Incident ; hci:receiptYear ?y } GROUP BY ?y"
    )
    out["incidents_by_year"] = {r["y"][:4]: int(r["n"]) for r in rows}
    return out


FAULT_CONCEPT = {
    "device_caused": "FaultDeviceCaused",
    "falsified_device": "FaultFalsifiedDevice",
    "known_inherent_risk": "FaultKnownInherentRisk",
    "not_device_caused": "FaultNotDeviceCaused",
    "unknown": "FaultUnknown",
}
_FAULT_LABEL = {v: k for k, v in FAULT_CONCEPT.items()}


def _tail(x: str) -> str:
    return x.rstrip("/").rsplit("/", 1)[1]


def _num(x: str):
    return (0, int(x), "") if x.isdigit() else (1, 0, x)


def graph_fault_labels(store) -> dict[str, tuple[str, str, tuple[str, ...]]]:
    """{incident id: (label, ';'-joined sorted reasons, basis code ids in numeric order)} read from the graph.
    Several labels on one incident are joined with ';' so the comparison shows them."""
    out: dict[str, list] = {}
    for r in store.select(P + "SELECT ?s ?l WHERE { ?s a hci:Incident ; hci:deviceFaultLabel ?l }"):
        out.setdefault(_tail(r["s"]), [[], [], []])[0].append(_FAULT_LABEL.get(_tail(r["l"]), r["l"]))
    for r in store.select(P + "SELECT ?s ?x WHERE { ?s a hci:Incident ; hci:deviceFaultReason ?x }"):
        out.setdefault(_tail(r["s"]), [[], [], []])[1].append(r["x"])
    for r in store.select(P + "SELECT ?s ?b WHERE { ?s a hci:Incident ; hci:deviceFaultBasis ?b }"):
        out.setdefault(_tail(r["s"]), [[], [], []])[2].append(_tail(r["b"]))
    return {
        k: (";".join(sorted(v[0])), ";".join(sorted(set(v[1]))), tuple(sorted(v[2], key=_num)))
        for k, v in out.items()
    }


def graph_conclusion_triples(store) -> tuple[list[tuple[str, str, str]], list[str], list[tuple[str, str]]]:
    """(incident id, conclusion code id, IMDRF notation or '') from the graph, all incident ids, and
    (incident id, finding notation) for the finding codes: the input for re-deriving the label from the graph
    alone (graph-internal consistency)."""
    rows = store.select(
        P
        + """SELECT ?s ?c ?n WHERE { ?s a hci:Incident ; hci:investigationConclusion ?c
        OPTIONAL { ?c skos:notation ?n } }"""
    )
    inc = [_tail(r["s"]) for r in store.select(P + "SELECT ?s WHERE { ?s a hci:Incident }")]
    fnd = store.select(
        P + "SELECT ?s ?n WHERE { ?s a hci:Incident ; hci:investigationFinding ?c . ?c skos:notation ?n }"
    )
    return (
        [(_tail(r["s"]), _tail(r["c"]), r.get("n") or "") for r in rows],
        inc,
        [(_tail(r["s"]), r["n"]) for r in fnd],
    )


def compare_labels(want: dict, got: dict) -> dict:
    """Per-incident comparison of two {incident: (label, reason, basis)} maps."""
    only_w, only_g = sorted(set(want) - set(got)), sorted(set(got) - set(want))
    differ = sorted(k for k in set(want) & set(got) if tuple(want[k]) != tuple(got[k]))
    return {
        "ok": bool(want) and not only_w and not only_g and not differ,
        "incidents": len(want),
        "only_expected": only_w[:5],
        "only_compared": only_g[:5],
        "differ": len(differ),
        "examples": {k: {"expected": list(want[k]), "got": list(got[k])} for k in differ[:5]},
    }


def read_incidents_csv(path: Path) -> dict[str, tuple[str, str, tuple[str, ...]]]:
    with open(path, encoding="utf-8", newline="") as fh:
        return {
            r["incident_id"]: (
                r["device_fault_label"],
                r["device_fault_reason"],
                tuple(x for x in r["device_fault_basis"].split(";") if x),
            )
            for r in csv.DictReader(fh)
        }


def flatten(d: dict) -> dict:
    out = {}
    for k, val in d.items():
        if isinstance(val, dict):
            for k2, v2 in val.items():
                out[f"{k}[{k2}]"] = v2
        else:
            out[k] = val
    return out


def read_query(name: str) -> str:
    return (QUERIES / name).read_text(encoding="utf-8")


SEVERITY_LABEL = {
    "DEATH": "Death",
    "INJURY": "Injury",
    "POTENTIAL FOR DEATH/INJURY": "Potential for death/injury",
    "MINIMAL/NO ADVERSE HEALTH CONSEQUENCES": "Minimal/no adverse health consequences",
    "UNASSIGNED": "Unassigned",
    "": "not recorded",
}


def raw_expectations(
    raw_extract: Path, out_dir: Path, fault_mapping: Path | None = None
) -> dict[str, list[tuple]]:
    """Independent answers for selected competency queries, from the raw .dsv files with the csv-module
    reader (``checks.rawread``) and the matcher's link table; nothing from extract.py, transform.py or
    category_year.csv (independent audit, validation weakness 19)."""
    from sources.hc_incidents.checks import fault_sql
    from sources.hc_incidents.checks import recount as rc

    with open(out_dir / "pref_code_links.csv", encoding="utf-8", newline="") as fh:
        links = list(csv.DictReader(fh))
    accepted = {r["pref_code"]: r["fda_code"] for r in links if r["linked"] == "True"}
    frn_prefs = {p for p, c in accepted.items() if c == "FRN"}
    frn_inc = {
        r["INCIDENT_ID"]
        for r in rawread.rows(raw_extract, "INCIDENT_DEVICE")
        if r["PREF_NAME_CODE"] in frn_prefs
    }
    table = rawread.code_table(raw_extract)
    by_notation: dict[str, set] = {}
    for r in rawread.rows(raw_extract, "INCIDENT_PATIENT_DEVICE_CODE"):
        if r["INCIDENT_ID"] not in frn_inc:
            continue
        for f in table.get(r["PATIENT_DEV_CD"], {}).get("resolved", ()):
            c = table[f]
            if c["type"] == "Medical Device Problem" and c["imdrf"] and c["imdrf"] not in rc.NON_INFORMATIVE:
                by_notation.setdefault(c["imdrf"], set()).add(r["INCIDENT_ID"])
    q01 = sorted(((k, len(v)) for k, v in by_notation.items()), key=lambda x: (-x[1], x[0]))[:10]
    exp = rc.expected_counts(raw_extract, accepted)
    q03 = sorted(
        (str(y), v["incidents"], v["deaths"], v["injuries"])
        for (c, y), v in exp["cells"].items()
        if c == "FRN" and v["incidents"] > 0
    )
    deaths: Counter = Counter()
    for (c, _), cell in exp["cells"].items():
        deaths[c] += cell["deaths"]
    q05 = sorted(((c, n) for c, n in deaths.items() if n > 0), key=lambda x: (-x[1], x[0]))[:15]
    sev = Counter(SEVERITY_LABEL[r["HAZARD_SEVERITY_CODE_E"]] for r in rawread.rows(raw_extract, "INCIDENT"))
    rules = Counter((r["linked"], r["rule"]) for r in links if r["fda_code"])
    fl = fault_sql.raw_labels(raw_extract, fault_mapping or fault_sql.DEFAULT_MAPPING)["labels"]
    q21 = Counter((lab, x) for lab, reason, _ in fl.values() for x in reason.split(";"))
    q22 = Counter(fl[i][0] for i in frn_inc)
    return {
        "q01_top_device_problems_for_product_code.rq": q01,
        "q03_deaths_injuries_per_year_for_product_code.rq": q03,
        "q05_top_product_codes_by_deaths.rq": q05,
        "q07_severity_distribution.rq": sorted(sev.items()),
        "q14_link_quality_summary.rq": sorted((r, n) for (_, r), n in rules.items()),
        "q21_device_fault_label_distribution.rq": sorted(q21.items()),
        "q22_device_fault_labels_for_product_code.rq": sorted(q22.items()),
    }


def graph_answer(name: str, rows: list[dict]) -> list[tuple]:
    """Project a query result to the same tuple shape as raw_expectations."""
    if name.startswith("q01"):
        return [(r["notation"], int(r["incidents"])) for r in rows]
    if name.startswith("q03"):
        return [(r["year"][:4], int(r["incidents"]), int(r["deaths"]), int(r["injuries"])) for r in rows]
    if name.startswith("q05"):
        return [(r["productCode"].rsplit("/", 1)[1].upper(), int(r["deaths"])) for r in rows]
    if name.startswith("q07"):
        return sorted((r["severity"], int(r["incidents"])) for r in rows)
    if name.startswith("q14"):
        return sorted((r["rule"], int(r["links"])) for r in rows)
    if name.startswith("q21"):
        return sorted(((r["label"], r["reason"]), int(r["incidents"])) for r in rows)
    if name.startswith("q22"):
        return sorted((r["label"], int(r["incidents"])) for r in rows)
    raise KeyError(name)


def extract_digest(extract: Path) -> str:
    """SHA-256 over the extract's .dsv files (name + bytes, sorted): which extract a snapshot belongs to."""
    h = hashlib.sha256()
    for f in sorted(Path(extract).glob("*.dsv")):
        h.update(f.name.encode() + b"\0")
        with open(f, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


# Run-specific values (the build's run id in dataset IRIs and labels, the retrieval timestamp) change with
# every build of the same extract; q20 (incident card) shows them. They are masked before comparing.
_RUN_ID = re.compile(r"\b\d{8}t\d{6}z\b", re.I)
_STAMP = re.compile(r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\b")


def normalise(rows: list[dict]) -> list[dict]:
    """Mask the run id and timestamps; on a q20-style card row ({what: retrievedAt, value: ...}) mask the value
    whatever its form: core:retrievedAt is the retrieval *day* (xsd:date), which no timestamp pattern catches and
    which differs between two builds of the same extract fetched on different days."""
    out = []
    for r in rows:
        n = {k: _STAMP.sub("<retrieved>", _RUN_ID.sub("<run>", str(x))) for k, x in r.items()}
        if r.get("what") == "retrievedAt" and "value" in n:
            n["value"] = "<retrieved>"
        out.append(n)
    return out


def rows_digest(rows: list[dict]) -> str:
    """Order-sensitive digest of a whole query result (queries are ORDER BY'd), run-specific values masked."""
    return hashlib.sha256(
        json.dumps(normalise(rows), sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def compare_snapshot(snapshot: dict, results: dict, digest: str) -> dict:
    """Every query answer against the committed snapshot (row count, first row, digest of all rows).

    Same extract as the snapshot -> any difference fails (the graph changed for the same input). A new
    extract -> the differences are listed for review and the snapshot must be refreshed (checks/snapshot.py)."""
    same = snapshot.get("_extract_sha256") == digest
    diffs = {}
    for name, res in results.items():
        if res.get("status") == "skip":
            continue
        snap = snapshot.get(name)
        if not snap:
            diffs[name] = "no snapshot"
            continue
        d = {
            k: (snap.get(k), res.get(k))
            for k in ("rows", "first_row", "rows_sha256")
            if snap.get(k) != res.get(k)
        }
        if d:
            diffs[name] = {
                k: v if k != "first_row" else {"snapshot": v[0], "now": v[1]} for k, v in d.items()
            }
    return {"same_extract": same, "differences": diffs, "queries": len(results)}


def run_competency(
    store, raw_extract: Path, out_dir: Path, run_dir: Path, fault_mapping: Path | None = None
) -> dict:
    raw = raw_expectations(raw_extract, out_dir, fault_mapping)
    results = {}
    for qf in sorted(QUERIES.glob("q*.rq")):
        name = qf.name
        if ".frink." in name:
            results[name] = {"status": "skip", "note": "runs on FRINK (US FDA side); see hub comparison"}
            continue
        t0 = time.monotonic()
        rows = store.select(qf.read_text(encoding="utf-8"))
        secs = round(time.monotonic() - t0, 2)
        res = {
            "rows": len(rows),
            "seconds": secs,
            "first_row": normalise(rows[:1])[0] if rows else None,
            "first_rows": rows[:5],
            "rows_sha256": rows_digest(rows),
        }
        if name in raw:
            got = graph_answer(name, rows)
            res["raw_check"] = got == raw[name]
            if not res["raw_check"]:
                res["raw_expected"] = raw[name][:10]
                res["graph_got"] = got[:10]
        res["status"] = "pass" if rows and res.get("raw_check", True) else "fail"
        results[name] = res
    write_json_atomic(run_dir / "competency_results.json", results)
    return results


def shacl_sample(nts: list[Path], dest: Path, every: int = 997) -> Path:
    """Sample graph for pyshacl: all small node kinds + every incident whose id % every == 0 (+ its
    devices and company roles)."""
    small = re.compile(
        r"^<https://bmedesign\.org/hc-device-incidents-kg/id/(code|imdrf|pref-code|link|company|device|dataset|scheme)/"
    )
    inc_rx = re.compile(
        r"^<https://bmedesign\.org/hc-device-incidents-kg/id/(incident|incident-device|company-role)/(\d+)[/>]"
    )
    n = 0
    with open(dest, "w", encoding="utf-8") as out:
        for f in nts:
            with open(f, encoding="utf-8") as fh:
                for line in fh:
                    m = inc_rx.match(line)
                    if (m and int(m.group(2)) % every == 0) or (not m and small.match(line)):
                        out.write(line)
                        n += 1
    return dest


# Our licence document (DECISIONS D20): not CC0. A void.ttl claiming CC0 (as `kgctl conform` writes) must fail.
HC_LICENCE = "https://bmedesign.org/hc-device-incidents-kg/id/licence/health-canada-mdi-terms-of-use"


def void_check(void_path: Path, store, build_iri: str) -> dict:
    """void.ttl in the family form (common/void.py, kgctl L2-METADATA) apart from the licence, which stays our
    Health Canada terms document (a PI decision, reported as the one expected finding); its titled dataset is
    common.void.dataset_iri(HC_INCIDENTS), and the build node in the graph points at that same IRI."""
    from rdflib import Graph, URIRef
    from rdflib.namespace import DCTERMS

    g = Graph().parse(void_path, format="turtle")
    expected = str(dataset_iri(HC_INCIDENTS))
    found = problems(g)
    licence_finding = [p_ for p_ in found if p_.endswith(f"licence is not {CC0}")]
    other = [p_ for p_ in found if p_ not in licence_finding]
    titled = sorted(str(s_) for s_ in g.subjects(DCTERMS.title, None))
    licences = sorted(str(o) for o in g.objects(URIRef(expected), DCTERMS.license))
    rows = store.select(P + f"SELECT DISTINCT ?d WHERE {{ <{build_iri}> core:sourceDataset ?d }}")
    points_at = sorted({r_["d"] for r_ in rows})
    return {
        "ok": not other and titled == [expected] and licences == [HC_LICENCE] and points_at == [expected],
        "problems_other_than_licence": other,
        "licence_finding_pi_decision": licence_finding,
        "titled_datasets": titled,
        "licence": licences,
        "build_node_source_dataset": points_at,
    }


def make_store(run_dir: Path, files: list[Path]):
    """Temporary TDB2 store (Jena); without Jena, an in-memory rdflib store for fixture-sized graphs."""
    from sources.hc_incidents.localtdb import LocalTDB, RdflibStore, jena_available

    if jena_available():
        store = LocalTDB(run_dir / "tdb_validate")
        store.load(files)
        return store
    size = sum(Path(f).stat().st_size for f in files)
    if size > RdflibStore.MAX_BYTES:
        raise RuntimeError("Jena tdb2 tools not found and the graph is too large for rdflib (set JENA_HOME)")
    return RdflibStore(files)


def frink_offline() -> bool:
    return os.environ.get("HC_FRINK_OFFLINE", "") not in ("", "0")


def snapshot_codes(fda_tsv: Path) -> set[str]:
    """FDA product codes in the FRINK snapshot the matcher used (raw/frink/product_codes.tsv)."""
    if not fda_tsv.exists():
        return set()
    out = set()
    for line in fda_tsv.read_text(encoding="utf-8").splitlines()[1:]:
        cols = line.split("\t")
        if len(cols) > 1 and cols[1].strip('"'):
            out.add(cols[1].strip('"'))
    return out


def link_sets(store) -> dict[str, set[tuple[str, str]]]:
    rows = store.select(
        P
        + """SELECT ?n ?pc ?st WHERE { ?l a hci:ProductCodeLink ; hci:linkStatus ?st ;
        hci:fromPrefCode/skos:notation ?n ; hci:toProductCode ?pc }"""
    )
    out: dict[str, set] = {"accepted": set(), "rejected": set()}
    for r in rows:
        key = "accepted" if r["st"].endswith("LinkAccepted") else "rejected"
        out[key].add((r["n"], r["pc"].rsplit("/", 1)[1].upper()))
    return out


def several_trade_names(store) -> dict[tuple[str, str], list[str]]:
    """{(incident id, device id): sorted trade names} for incident devices with more than one trade name."""
    rows = store.select(
        P
        + """SELECT ?s ?t WHERE { { SELECT ?s WHERE { ?s a hci:IncidentDevice ; hci:tradeName ?x }
        GROUP BY ?s HAVING (COUNT(?x) > 1) } ?s hci:tradeName ?t }"""
    )
    out: dict[tuple[str, str], list[str]] = {}
    for r in rows:
        iid, did = r["s"].rstrip("/").rsplit("/", 2)[-2:]
        out.setdefault((iid, did), []).append(r["t"])
    return {k: sorted(v) for k, v in out.items()}


def link_coverage(store) -> dict:
    """Share of incident devices whose preferred-name code has an accepted product-code link (SPARQL)."""
    total = store.count(P + "SELECT (COUNT(*) AS ?n) WHERE { ?d a hci:IncidentDevice }")
    linked = store.count(
        P
        + """SELECT (COUNT(DISTINCT ?d) AS ?n) WHERE { ?d a hci:IncidentDevice ; hci:prefNameCode ?p .
        ?l hci:linkStatus hci:LinkAccepted ; hci:fromPrefCode ?p }"""
    )
    return {"incident_devices": total, "linked": linked, "rate": round(linked / total, 4) if total else 0.0}


def date_metrics(store) -> dict:
    """Informational (not a gate, independent audit weakness 29): dates that follow the receipt date. An
    incident date after receipt is suspicious; an awareness date after receipt can be legitimate (Health
    Canada informs the manufacturer)."""
    out = {}
    for prop in ("incidentDate", "awarenessDate"):
        out[f"{prop}_after_receiptDate"] = store.count(
            P + f"SELECT (COUNT(*) AS ?n) WHERE {{ ?i hci:{prop} ?d ; hci:receiptDate ?r FILTER(?d > ?r) }}"
        )
    return out


# Checks that may be skipped only when the caller says so, by name; the allowed skips are recorded in
# validation.json. A skip that is not allowed fails (independent audit, validation weakness 1: the shared
# ValidationReport counts a skip as success).
SKIPPABLE = ("riot", "frink_now", "competency")


def allowed_skips(profile: str) -> frozenset[str]:
    env = {x.strip() for x in os.environ.get("HC_ALLOW_SKIP", "").split(",") if x.strip()}
    unknown = env - set(SKIPPABLE)
    if unknown:
        raise SystemExit(f"HC_ALLOW_SKIP: unknown check(s) {sorted(unknown)}; choose from {SKIPPABLE}")
    if profile == "fixture":
        env |= {"frink_now", "competency"}
    return frozenset(env)


# The fixture profile is for the test fixture only (4 incidents); a real extract refuses it.
FIXTURE_MAX_INCIDENTS = 100


def validate_profile(extract: Path) -> str:
    """HC_VALIDATE_PROFILE=fixture lets the update-path test (checks/update_path.py) push the 4-incident
    fixture through run.sh: lower link-rate floor, competency and FRINK-now may be skipped (recorded in
    validation.json). It is refused (SystemExit, so the run fails and nothing is loaded) when the extract
    has more than FIXTURE_MAX_INCIDENTS incidents, so it can never relax a production build."""
    want = os.environ.get("HC_VALIDATE_PROFILE", "") or "production"
    if want not in ("production", "fixture"):
        raise SystemExit(f"HC_VALIDATE_PROFILE={want!r}: choose production or fixture")
    if want == "fixture":
        for n, _ in enumerate(rawread.rows(extract, "INCIDENT"), start=1):
            if n > FIXTURE_MAX_INCIDENTS:
                raise SystemExit(
                    f"HC_VALIDATE_PROFILE=fixture refused: the extract has more than {FIXTURE_MAX_INCIDENTS}"
                    " incidents; the fixture profile is only for the test fixture"
                )
    return want


def main() -> int:
    a = parse_args(__doc__)
    profile = validate_profile(a.raw_dir / "extract")
    fixture = profile == "fixture"
    rep = run_validation(
        a.run_dir,
        a.out_dir,
        a.raw_dir,
        a.run_id,
        min_link_rate=0.5 if fixture else MIN_LINK_RATE,
        competency=not fixture,
        profile=profile,
        allow_skip=allowed_skips(profile),
    )
    m = Manifest(a.run_dir)
    m.set_tests(
        {"validation_passed": rep.passed, "steps": {k: s_["status"] for k, s_ in rep.data["steps"].items()}}
    )
    m.save()
    print(
        json.dumps({k: s_["status"] for k, s_ in rep.data["steps"].items()}, indent=1), "passed:", rep.passed
    )
    return EXIT_OK if rep.passed else EXIT_FAILED


# Floor for the share of incident devices linked by an accepted link, near the observed 0.7347 (audit
# weakness 18: the old 0.70 left room for losing 1 in 20 links unnoticed).
MIN_LINK_RATE = 0.73


def run_validation(
    run_dir: Path,
    out_dir: Path,
    raw_dir: Path,
    run_id: str,
    store_factory=None,
    riot: bool = True,
    trace_n: int = 200,
    min_link_rate: float = MIN_LINK_RATE,
    competency: bool = True,
    profile: str = "production",
    allow_skip: frozenset[str] | set[str] = frozenset(),
    fault_mapping: Path | None = None,
) -> v.ValidationReport:
    """The whole ladder for one build. ``store_factory(files)`` overrides the temporary TDB2 store
    (tests pass an rdflib store); ``riot=False`` skips the riot step (tests without Jena);
    ``min_link_rate`` and ``competency`` exist so the 4-incident fixture can be validated. A check in
    ``SKIPPABLE`` that is skipped fails unless it is named in ``allow_skip``. ``fault_mapping`` is the
    committed device-fault mapping the build must have used (default: mappings/device_fault_label.csv)."""
    from sources.hc_incidents import iri as hiri
    from sources.hc_incidents.checks import fault_sql
    from sources.hc_incidents.checks import rawcounts as rcn_
    from sources.hc_incidents.checks import recount as rc
    from sources.hc_incidents.checks import trace as tr

    run_dir, out_dir, raw_dir = Path(run_dir), Path(out_dir), Path(raw_dir)
    rep = v.ValidationReport("hc_incidents", run_id)
    rep.data["profile"] = profile
    rep.data["allowed_skips"] = sorted(allow_skip)
    nts = sorted(out_dir.glob("*.nt"))
    extract = raw_dir / "extract"
    fault_mapping = Path(fault_mapping) if fault_mapping else fault_sql.DEFAULT_MAPPING
    timings = {}

    def gate(key: str, ok: bool | None) -> bool | None:
        """A skipped SKIPPABLE check becomes a failure unless the caller allowed it."""
        return ok if ok is not None or key in allow_skip else False

    # 0 EDA
    eda_md = HERE / "eda" / "EDA.md"
    rep.check(
        0,
        "EDA.md and DECISIONS.md exist",
        eda_md.exists() and (HERE / "DECISIONS.md").exists(),
        eda=str(eda_md.relative_to(REPO)),
    )

    # 1 format
    t0 = time.monotonic()
    if riot:
        r = v.riot_validate(nts + [out_dir / "ontology.ttl", out_dir / "void.ttl"])
    else:
        r = {"ok": None, "files": 0, "errors": ["riot skipped by caller"]}
    timings["riot"] = round(time.monotonic() - t0, 1)
    rep.check(1, "riot --validate", gate("riot", r["ok"]), files=r["files"], errors=r["errors"][:3])
    t0 = time.monotonic()
    sample = shacl_sample(nts, run_dir / "shacl_sample.nt")
    s = v.shacl_validate([sample], HERE / "shapes.ttl", HERE / "ontology.ttl")
    timings["shacl_sample"] = round(time.monotonic() - t0, 1)
    rep.check(
        1,
        "SHACL (pyshacl) on sample: all codes, pref codes, links, devices, companies + every 997th incident",
        s["ok"],
        violations=s["violations"],
        results=s["results"][:10],
    )
    t0 = time.monotonic()
    voc = v.vocabulary_check(nts, [HERE / "ontology.ttl"])
    timings["vocabulary"] = round(time.monotonic() - t0, 1)
    rep.check(
        1,
        "vocabulary: every predicate/class declared",
        voc["ok"],
        undeclared=voc["undeclared"],
        triples=voc["triples"],
    )

    # 2 identifiers, read with the csv-module reader (checks/rawread.py), not the pipeline's parser
    t0 = time.monotonic()
    pref = [r_["PREF_NAME_CODE"] for r_ in rawread.rows(extract, "PREF_NAME_CODE_TABLE")]
    ids = v.id_validity(pref, lambda x: bool(re.fullmatch(r"\d{2}[A-Z]{3}", x)))
    rep.check(2, "preferred-name codes match NNXXX", ids["valid_rate"] == 1.0, **ids)
    links = pd.read_csv(out_dir / "pref_code_links.csv", dtype=str, keep_default_na=False)
    pcs = v.id_validity(links.loc[links["fda_code"] != "", "fda_code"], is_product_code)
    rep.check(2, "FDA product codes on link nodes match ^[A-Z]{3}$", pcs["valid_rate"] == 1.0, **pcs)
    code_rows = list(rawread.rows(extract, "PATIENT_DEVICE_CODE_TABLE"))
    lead = [m_.group(1) for r_ in code_rows if (m_ := re.match(r"^([A-Z][0-9A-Z]*) - ", r_["DESC_E"]))]
    imd = v.id_validity(lead, lambda x: bool(re.fullmatch(r"[A-G]\d{2}(\d{2})*", x)))
    rep.check(
        2, "IMDRF codes (any 'CODE - term' description) match ^[A-G]NN(NN)*$", imd["valid_rate"] == 1.0, **imd
    )
    receipt, iids, dropped = [], [], Counter()
    for r_ in rawread.rows(extract, "INCIDENT"):
        receipt.append(r_["RECEIPT_DT"])
        iids.append(r_["INCIDENT_ID"])
    rd = v.id_validity(receipt, lambda x: rawread.iso_date(x) is not None)
    rep.check(2, "receipt dates are valid calendar dates from 1900 on", rd["valid_rate"] == 1.0, **rd)
    iid = v.id_validity(iids, str.isdigit)
    rep.check(2, "incident ids numeric", iid["valid_rate"] == 1.0, **iid)
    seen_ids: Counter = Counter(iids)
    dups = sorted(k for k, n in seen_ids.items() if n > 1)
    rep.check(2, "incident ids unique in INCIDENT.dsv", not dups, duplicates=len(dups), examples=dups[:10])
    known = set(seen_ids)
    code_ids = {r_["PATIENT_DEV_CD"] for r_ in code_rows}
    pref_set = set(pref)
    refs = {}
    for f in ("INCIDENT_DEVICE", "INCIDENT_COMPANY", "INCIDENT_PATIENT_DEVICE_CODE"):
        refs[f] = set()
        for r_ in rawread.rows(extract, f):
            if r_["INCIDENT_ID"] not in known:
                refs[f].add(r_["INCIDENT_ID"])
            if f == "INCIDENT_PATIENT_DEVICE_CODE" and r_["PATIENT_DEV_CD"] not in code_ids:
                dropped["unknown_code"] += 1
            if f == "INCIDENT_DEVICE" and r_["PREF_NAME_CODE"] not in pref_set:
                dropped["unknown_pref"] += 1
    rep.check(
        2,
        "every incident id, code id and preferred-name code referenced exists in its table",
        not any(refs.values()) and not dropped,
        unknown_incident_ids={f: sorted(x)[:5] for f, x in refs.items() if x},
        unknown_code_rows=dropped["unknown_code"],
        unknown_pref_rows=dropped["unknown_pref"],
    )
    timings["identifiers"] = round(time.monotonic() - t0, 1)

    # build temporary TDB2 (or the caller's store) for the SPARQL steps
    t0 = time.monotonic()
    files = nts + [out_dir / "ontology.ttl"]
    store = store_factory(files) if store_factory else make_store(run_dir, files)
    timings["store_load"] = round(time.monotonic() - t0, 1)
    try:
        # 1 void.ttl (needs the store: the build node's core:sourceDataset must be void.ttl's dataset)
        vd = void_check(out_dir / "void.ttl", store, str(hiri.dataset(run_id)))
        rep.check(
            1,
            "void.ttl in the family form (title, owl:versionInfo, dcterms:issued; licence = our Health Canada "
            "terms document, not CC0); its dataset IRI is the one the build node's core:sourceDataset names",
            vd.pop("ok"),
            **vd,
        )
        # 3 reconciliation: raw side recounted now with the csv-module reader (checks/rawcounts.py)
        t0 = time.monotonic()
        rawc = rcn_.raw_counts(extract, out_dir / "pref_code_links.csv", fault_mapping)
        raw = rawc["counts"]
        g = graph_counts(store)
        timings["reconciliation_queries"] = round(time.monotonic() - t0, 1)
        rec = v.reconcile(flatten(raw), flatten(g))
        bad = [r_ for r_ in rec["rows"] if not r_["ok"]]
        keys_ok = (
            set(raw) == set(g) == set(rcn_.KEYS) | {"incidents_by_year", "deaths_by_year", "injuries_by_year"}
        )
        rep.check(
            3,
            "raw counts == SPARQL counts (raw side recounted from the .dsv files with the csv module): "
            "incidents, devices, companies, codes, assignments by type, trade names, dates kept, "
            "deaths/injuries total and by year, links",
            rec["ok"] and keys_ok and raw["incidents"] > 0 and bool(raw["incidents_by_year"]),
            metrics=len(rec["rows"]),
            key_set_complete=keys_ok,
            mismatches=bad[:20],
            dates_dropped=rawc["dates_dropped"],
            latest_receipt_date=rawc["latest_receipt_date"],
            headline={
                k: raw.get(k)
                for k in (
                    "incidents",
                    "incident_device_pairs",
                    "trade_name_values",
                    "assignments_total",
                    "deaths",
                    "injuries",
                    "links_accepted",
                )
            },
        )
        st = several_trade_names(store)
        want = rawc["several_trade_names"]
        rep.check(
            3,
            "incident devices with several trade names: every (incident, device) pair and its distinct trade "
            "names equal the raw rows",
            st == want,
            pairs_raw=len(want),
            pairs_graph=len(st),
            only_in_raw=[f"{k[0]}|{k[1]}" for k in sorted(set(want) - set(st))][:5],
            only_in_graph=[f"{k[0]}|{k[1]}" for k in sorted(set(st) - set(want))][:5],
            names_differ=[f"{k[0]}|{k[1]}" for k in sorted(set(st) & set(want)) if st[k] != want[k]][:5],
        )

        # 3b record-level trace: raw rows -> graph, field by field (hardening report)
        t0 = time.monotonic()
        trc = tr.run_trace(
            extract, store, n=trace_n, dataset=str(hiri.dataset(run_id)), fault_mapping=fault_mapping
        )
        timings["record_trace"] = round(time.monotonic() - t0, 1)
        write_json_atomic(run_dir / "record_trace.json", trc)
        rep.check(
            3,
            f"record-level trace of {trace_n} seeded stratified incidents (independent raw reader) matches "
            "the graph field by field, dropped columns absent",
            trc["ok"],
            **{k: trc[k] for k in ("seed", "sampled", "nodes_checked", "fields_compared")},
            incidents_with_mismatch=trc["incidents_with_mismatch"],
            mismatch_kinds=trc["mismatch_kinds"],
            examples=dict(list(trc["examples"].items())[:3]),
        )

        # 3c category_year.csv recount (independent raw reader + accepted links), every column
        t0 = time.monotonic()
        rcn = rc.recount(
            extract, out_dir / "pref_code_links.csv", out_dir / "category_year.csv", fault_mapping
        )
        timings["category_year_recount"] = round(time.monotonic() - t0, 1)
        rep.check(
            3,
            "category_year.csv: every column of every (code, year) row recounted from raw equals exactly; "
            "zero-vs-absent and partial_year/regime_break rules hold",
            rcn["ok"],
            **{
                k: rcn[k]
                for k in ("checks", "rows", "codes", "count_mismatches", "missing_cells", "extra_cells")
            },
            examples=rcn["count_mismatch_examples"][:3] + rcn["flag_mismatches"][:3],
        )

        # 3d the link sets in the graph equal the matcher's table
        ls = link_sets(store)
        csv_acc = {(r_.pref_code, r_.fda_code) for r_ in links[links["linked"] == "True"].itertuples()}
        csv_rej = {
            (r_.pref_code, r_.fda_code)
            for r_ in links[(links["linked"] != "True") & (links["fda_code"] != "")].itertuples()
        }
        rep.check(
            3,
            "accepted / rejected link sets in the graph equal pref_code_links.csv",
            ls["accepted"] == csv_acc and ls["rejected"] == csv_rej and bool(csv_acc),
            accepted=len(ls["accepted"]),
            rejected=len(ls["rejected"]),
            only_in_graph=sorted(ls["accepted"] - csv_acc)[:5] + sorted(ls["rejected"] - csv_rej)[:5],
            only_in_csv=sorted(csv_acc - ls["accepted"])[:5] + sorted(csv_rej - ls["rejected"])[:5],
        )

        # 3e derived device-fault label (D25)
        t0 = time.monotonic()
        rep.check(
            3,
            "device-fault mapping covers every investigation conclusion code used in the data (hard check; "
            "raw .dsv files read with the csv module)",
            not rawc["fault_unmapped"],
            unmapped=rawc["fault_unmapped"][:20],
            mapping=fault_mapping.name,
        )
        copy = out_dir / "device_fault_label_mapping.csv"
        rep.check(
            3,
            "the build used the committed device-fault mapping (byte-equal copy in the output directory)",
            copy.exists() and copy.read_bytes() == fault_mapping.read_bytes(),
            build_copy_exists=copy.exists(),
        )
        want = rawc["fault_labels"]
        gl = graph_fault_labels(store)
        cmp_raw = compare_labels(want, gl)
        rep.check(
            3,
            "every incident's device-fault label, reason and basis in the graph equal the independent SQL "
            "re-implementation run on the raw files (checks/fault_sql.py)",
            cmp_raw["ok"],
            **cmp_raw,
        )
        triples, ids, fnd = graph_conclusion_triples(store)
        internal = fault_sql.label(triples, ids, fault_sql.read_mapping(fault_mapping), fnd)
        cmp_int = compare_labels(internal["labels"], gl)
        rep.check(
            3,
            "graph-internal consistency: re-deriving each label from the graph's own conclusion codes with the "
            "SQL rule gives the label, reason and basis stored in the graph",
            cmp_int["ok"] and not internal["unmapped"],
            unmapped=internal["unmapped"][:10],
            **cmp_int,
        )
        inc_csv = out_dir / "incidents.csv"
        cmp_csv = compare_labels(want, read_incidents_csv(inc_csv)) if inc_csv.exists() else {"ok": False}
        rep.check(
            3,
            "incidents.csv: one row per incident whose device_fault_label/reason/basis equal the SQL "
            "re-implementation on the raw files",
            cmp_csv["ok"],
            **cmp_csv,
        )
        rep.data["device_fault_labels"] = {
            k.split("::", 1)[1]: raw[k] for k in raw if k.startswith("fault::")
        }
        timings["device_fault_label"] = round(time.monotonic() - t0, 1)

        # 4 connections + guards
        cov = link_coverage(store)
        rep.check(
            4,
            f"incident devices linked to an FDA product code by an accepted link (SPARQL; floor {min_link_rate})",
            cov["rate"] >= min_link_rate,
            **cov,
            floor=min_link_rate,
            pref_codes_linked=int((links["linked"] == "True").sum()),
            pref_codes=len(links),
        )
        rep.check(
            4,
            "collisions rejected, not linked",
            int(((links["match_class"] == "collision") & (links["linked"] == "True")).sum()) == 0,
            collision_codes=int((links["match_class"] == "collision").sum()),
        )
        targets = sorted({pc for _, pc in ls["accepted"]})
        snap = snapshot_codes(raw_dir / "frink" / "product_codes.tsv")
        rep.check(
            4,
            "accepted FDA product-code targets in the graph exist in the FRINK snapshot used for matching",
            bool(snap) and bool(targets) and set(targets) <= snap,
            targets=len(targets),
            snapshot_codes=len(snap),
            missing=sorted(set(targets) - snap)[:20],
        )
        if frink_offline():
            fr = {"rate": None, "note": "HC_FRINK_OFFLINE set"}
        else:
            fr = frink_resolution(targets)
        rep.check(
            4,
            "accepted FDA product-code targets in the graph exist on FRINK now",
            gate("frink_now", fr.get("rate") == 1.0 if fr.get("rate") is not None else None),
            **fr,
        )
        t0 = time.monotonic()
        guards = v.run_guard_queries(GUARDS, store.count)
        timings["guards"] = round(time.monotonic() - t0, 1)
        rep.check(4, "guard queries return 0", guards["ok"], **guards)
        rep.data["metrics"] = date_metrics(store)

        # 5 human review
        sheet = REPO / "eval" / "review" / "hc_incidents.csv"
        rep.check(
            5,
            "human review sheet (team fills Thursday; score with eval/review/hc_incidents_score.py)",
            None,
            sheet=str(sheet.relative_to(REPO)),
            exists=sheet.exists(),
        )

        # 6 competency queries
        if not competency:
            rep.check(
                6, "competency queries", gate("competency", None), note="skipped by caller (fixture graph)"
            )
            return _finish(rep, run_dir, timings)
        t0 = time.monotonic()
        cq = run_competency(store, extract, out_dir, run_dir, fault_mapping)
        timings["competency_queries"] = round(time.monotonic() - t0, 1)
        ran = {k: r_ for k, r_ in cq.items() if r_["status"] != "skip"}
        rep.check(
            6,
            "competency queries return rows; raw-checked ones equal answers computed from the raw files",
            all(r_["status"] == "pass" for r_ in ran.values()) and len(ran) > 0,
            queries=len(cq),
            ran=len(ran),
            raw_checked=sum(1 for r_ in ran.values() if "raw_check" in r_),
            failed=[k for k, r_ in ran.items() if r_["status"] != "pass"],
            seconds={k: r_["seconds"] for k, r_ in ran.items()},
        )
        expected_file = QUERIES / "expected.json"
        snapshot = json.loads(expected_file.read_text()) if expected_file.exists() else {}
        digest = extract_digest(extract)
        cmp_ = compare_snapshot(snapshot, cq, digest)
        rep.check(
            6,
            "every competency answer equals the committed snapshot (row count, first row, digest of all rows); "
            "required when the extract is the snapshot's, listed for review when it is new",
            not cmp_["differences"],
            required=cmp_["same_extract"],
            extract_sha256=digest,
            snapshot_extract_sha256=snapshot.get("_extract_sha256"),
            same_extract=cmp_["same_extract"],
            differences=dict(list(cmp_["differences"].items())[:10]),
        )
    finally:
        store.drop()
    return _finish(rep, run_dir, timings)


def _finish(rep: v.ValidationReport, run_dir: Path, timings: dict) -> v.ValidationReport:
    rep.data["timings_seconds"] = timings
    rep.interpret(
        tells_us=[
            "The graph is syntactically valid N-Triples, conforms to the SHACL shapes on a structured sample, "
            "and uses only declared vocabulary.",
            "Every incident, device row, company role, code assignment (by type), trade name, kept date, death "
            "and injury in the raw extract is present exactly once in the graph: SPARQL counts equal counts "
            "taken at validation time from the raw .dsv files with the csv module (not the transform's "
            "statistics), also per year; every repeated (incident, device) pair keeps all its trade names.",
            "No accepted product-code link comes from a collision, a Health Canada own-letter (Q-Z) code or a "
            "match score below 0.6; every accepted FDA target exists on FRINK; no dangling or orphan nodes.",
            "Five competency answers computed by SPARQL equal answers computed from the raw files with the "
            "csv-module reader; every competency answer equals the committed snapshot when the extract is "
            "the snapshot's (on a new extract the differences are listed for review).",
            "No awareness or incident date lies before 1900 or after the extract's last receipt date (D3: such "
            "dates are dropped and counted); no receipt date lies after the extract's folder date.",
            "No check that matters was silently skipped: riot, the FRINK-now check and the competency queries "
            "fail when skipped unless the skip is named in HC_ALLOW_SKIP (recorded as allowed_skips).",
            "For 200 seeded, stratified incidents every kept field (dates, type flags, severity, region, devices, "
            "companies and roles, every code with its retired -> replacement resolution) equals what an "
            "independent csv-module reader derives from the raw rows, and no dropped (French) value is present.",
            "category_year.csv equals an independent recount in every column (counts, code-derived columns, "
            "top level-1 problems) of every row, with zeros only inside coverage and the partial_year / "
            "regime_break flags as documented.",
            "Controlled values (type, severity, role, code type, link status) are all from the declared lists; no "
            "owl:sameAs; incidents carry exactly one receipt date, year and type; dates are valid calendar dates.",
        ],
        does_not_tell_us=[
            "Whether Health Canada's own coding is right (we reproduce the extract faithfully, errors included).",
            "The true precision of the product-code links beyond the build-time hand check (70/70); the team "
            "review sheet (ladder step 5) is still to be filled.",
            "Anything causal: incident counts are suspected associations, not incidence or risk; the May 2025 "
            "volume drop and the partial 2026 year are reporting artefacts.",
            "Whether rejected candidates (possible renames, unverifiable codes) are wrong — they lower recall only.",
            "The record trace covers 200 incidents (0.06%); a defect confined to rare records outside the sample is "
            "caught only if it also moves an aggregate count or a guard.",
            "SHACL runs on a sample (every incident whose id is a multiple of 997, plus every small node kind); "
            "the key cardinalities are also full-graph guard queries.",
            "Whether a date that is merely unusual (an incident date after its receipt date, see metrics) is "
            "a typo; those dates are kept and counted, not judged.",
        ],
    )
    rep.save(run_dir)
    return rep


def frink_resolution(codes: list[str]) -> dict:
    """Share of accepted FDA product codes that exist as ex:ProductCode on FRINK (batches of <= 200)."""
    from common.iri import ref_product_code
    from common.sparql import SparqlClient, endpoint, values_batches

    try:
        cl = SparqlClient(endpoint("frink"))

        def resolves(batch: list[str]) -> set[str]:
            vals = " ".join(f"<{ref_product_code(c)}>" for c in batch)
            rows = cl.select(P + f"SELECT ?pc WHERE {{ VALUES ?pc {{ {vals} }} ?pc a ex:ProductCode }}")
            return {r["pc"].rsplit("/", 1)[1].upper() for r in rows}

        found: set[str] = set()
        for b in values_batches(codes):
            found |= resolves(b)
        return {
            "distinct": len(codes),
            "resolved": len(found & set(codes)),
            "rate": len(found & set(codes)) / len(codes) if codes else None,
            "unresolved_examples": sorted(set(codes) - found)[:20],
        }
    except Exception as e:  # network is optional: report skip rather than fail the build
        return {"rate": None, "error": str(e)[:300]}


if __name__ == "__main__":
    sys.exit(main())
