"""Validation ladder for hc_incidents (spec §8): steps 0-4 and 6 automated, step 5 = human review sheet.

The built graph is loaded into a temporary TDB2 store (``localtdb``) so reconciliation, guard and
competency queries run as SPARQL on exactly what will be loaded into :3040. Writes
``<run-dir>/validation.json`` and ``<run-dir>/competency_results.json``; exit 0 only if passed.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common_args import EXIT_FAILED, EXIT_OK, parse_args  # noqa: E402

from common import validate as v  # noqa: E402
from common.ids import is_product_code  # noqa: E402
from common.manifest import Manifest, read_json, write_json_atomic  # noqa: E402
from sources.hc_incidents.extract import (  # noqa: E402
    parse_code_table,
    read_all,
    resolved_id,
)

HERE = Path(__file__).resolve().parent
QUERIES = HERE / "queries"
REPO = HERE.parents[1]
P = """PREFIX hci: <https://bmedesign.org/hc-device-incidents-kg/ns/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX core: <https://bmedesign.org/core/ns/>
PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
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
    "accepted_link_confidence_below_0_6": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?l hci:linkStatus hci:LinkAccepted ;
        hci:confidence ?c FILTER(?c < 0.6) }""",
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
    + """SELECT (COUNT(*) AS ?n) WHERE { ?c hci:retired true ; hci:replacedBy ?r
        FILTER NOT EXISTS { ?c hci:resolvedTo ?r } }""",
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
    "record_without_label": P
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s a ?cls .
        FILTER(?cls IN (hci:Incident, hci:IncidentDevice, hci:Device, hci:Company, hci:IncidentCompanyRole,
                        hci:ImdrfCode, hci:PreferredNameCode, hci:ProductCodeLink))
        FILTER NOT EXISTS { ?s rdfs:label ?l } }""",
    "risk_class_out_of_range": P
    + "SELECT (COUNT(*) AS ?n) WHERE { ?d hci:riskClass ?r FILTER(?r < 1 || ?r > 4) }",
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
    }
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


def raw_expectations(raw_extract: Path, out_dir: Path) -> dict[str, list[tuple]]:
    """Independent pandas answers (from the raw .dsv files / category_year.csv) for selected queries."""
    D = read_all(raw_extract)
    codes = parse_code_table(D["PATIENT_DEVICE_CODE_TABLE"])
    rid = resolved_id(codes)
    links = pd.read_csv(out_dir / "pref_code_links.csv", dtype=str, keep_default_na=False)
    acc = links[links["linked"] == "True"]
    frn_prefs = set(acc.loc[acc["fda_code"] == "FRN", "pref_code"])
    dev = D["INCIDENT_DEVICE"]
    frn_inc = set(dev.loc[dev["PREF_NAME_CODE"].isin(frn_prefs), "INCIDENT_ID"])
    asg = D["INCIDENT_PATIENT_DEVICE_CODE"]
    a = asg[asg["INCIDENT_ID"].isin(frn_inc)].copy()
    a["rid"] = a["PATIENT_DEV_CD"].map(rid)
    info = codes.set_index("id")
    a = a.dropna(subset=["rid"])
    a = a[a["rid"].map(info["type"]) == "Medical Device Problem"]
    a = a[~a["rid"].map(info["placeholder"]).astype(bool)]
    a["notation"] = a["rid"].map(info["imdrf"])
    a = a.dropna(subset=["notation"])
    q01 = a.groupby("notation")["INCIDENT_ID"].nunique().reset_index(name="n")
    q01 = q01.sort_values(["n", "notation"], ascending=[False, True]).head(10)
    cy = pd.read_csv(out_dir / "category_year.csv", dtype={"product_code": str})
    frn = cy[(cy["product_code"] == "FRN") & (cy["incidents"] > 0)]
    sev = D["INCIDENT"]["HAZARD_SEVERITY_CODE_E"].str.strip()
    labels = {
        "DEATH": "Death",
        "INJURY": "Injury",
        "POTENTIAL FOR DEATH/INJURY": "Potential for death/injury",
        "MINIMAL/NO ADVERSE HEALTH CONSEQUENCES": "Minimal/no adverse health consequences",
        "UNASSIGNED": "Unassigned",
        "": "not recorded",
    }
    deaths_by_code = cy.groupby("product_code")["deaths"].sum()
    deaths_by_code = deaths_by_code[deaths_by_code > 0].reset_index()
    deaths_by_code = deaths_by_code.sort_values(["deaths", "product_code"], ascending=[False, True]).head(15)
    rules = links[links["fda_code"] != ""].groupby(["linked", "rule"]).size()
    return {
        "q01_top_device_problems_for_product_code.rq": [(r.notation, int(r.n)) for r in q01.itertuples()],
        "q03_deaths_injuries_per_year_for_product_code.rq": [
            (str(r.year), int(r.incidents), int(r.deaths), int(r.injuries)) for r in frn.itertuples()
        ],
        "q05_top_product_codes_by_deaths.rq": [
            (r.product_code, int(r.deaths)) for r in deaths_by_code.itertuples()
        ],
        "q07_severity_distribution.rq": sorted(((labels[k], int(n)) for k, n in sev.value_counts().items())),
        "q14_link_quality_summary.rq": sorted((r, int(n)) for (_, r), n in rules.items()),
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
    raise KeyError(name)


def run_competency(store, raw_extract: Path, out_dir: Path, run_dir: Path) -> dict:
    expected_file = QUERIES / "expected.json"
    snapshot = json.loads(expected_file.read_text()) if expected_file.exists() else {}
    raw = raw_expectations(raw_extract, out_dir)
    results = {}
    for qf in sorted(QUERIES.glob("q*.rq")):
        name = qf.name
        if ".frink." in name:
            results[name] = {"status": "skip", "note": "runs on FRINK (US FDA side); see hub comparison"}
            continue
        t0 = time.monotonic()
        rows = store.select(qf.read_text(encoding="utf-8"))
        secs = round(time.monotonic() - t0, 2)
        res = {"rows": len(rows), "seconds": secs, "first_rows": rows[:5]}
        if name in raw:
            got = graph_answer(name, rows)
            res["raw_check"] = got == raw[name]
            if not res["raw_check"]:
                res["raw_expected"] = raw[name][:10]
                res["graph_got"] = got[:10]
        snap = snapshot.get(name)
        if snap:
            res["snapshot_rows_match"] = snap.get("rows") == len(rows)
            res["snapshot_first_row_match"] = snap.get("first_row") == (rows[0] if rows else None)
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


def main() -> int:
    a = parse_args(__doc__)
    from sources.hc_incidents.localtdb import LocalTDB

    rep = v.ValidationReport("hc_incidents", a.run_id)
    nts = sorted(a.out_dir.glob("*.nt"))
    stats = read_json(a.out_dir / "transform_stats.json") or {}
    raw = stats.get("raw", {})
    for p_ in ASSIGN_PROPS:
        raw.setdefault(f"assign::{p_}", 0)
    extract = a.raw_dir / "extract"
    timings = {}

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
    r = v.riot_validate(nts + [a.out_dir / "ontology.ttl", a.out_dir / "void.ttl"])
    timings["riot"] = round(time.monotonic() - t0, 1)
    rep.check(1, "riot --validate", r["ok"], files=r["files"], errors=r["errors"][:3])
    t0 = time.monotonic()
    sample = shacl_sample(nts, a.run_dir / "shacl_sample.nt")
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

    # 2 identifiers
    D = read_all(extract)
    pref = D["PREF_NAME_CODE_TABLE"]["PREF_NAME_CODE"]
    ids = v.id_validity(pref, lambda x: bool(re.fullmatch(r"\d{2}[A-Z]{3}", x)))
    rep.check(2, "preferred-name codes match NNXXX", ids["valid_rate"] == 1.0, **ids)
    links = pd.read_csv(a.out_dir / "pref_code_links.csv", dtype=str, keep_default_na=False)
    pcs = v.id_validity(links.loc[links["fda_code"] != "", "fda_code"], is_product_code)
    rep.check(2, "FDA product codes on link nodes match ^[A-Z]{3}$", pcs["valid_rate"] == 1.0, **pcs)
    codes = parse_code_table(D["PATIENT_DEVICE_CODE_TABLE"])
    imd = v.id_validity(codes["imdrf"].dropna(), lambda x: bool(re.fullmatch(r"[A-G]\d{2}(\d{2})*", x)))
    rep.check(2, "IMDRF codes match ^[A-G]NN(NN)*$", imd["valid_rate"] == 1.0, **imd)
    inc = D["INCIDENT"]
    rd = v.id_validity(
        inc["RECEIPT_DT"], lambda x: bool(pd.to_datetime(x, format="%Y-%m-%d", errors="coerce") is not pd.NaT)
    )
    rep.check(2, "receipt dates parse", rd["valid_rate"] == 1.0, **rd)
    for col in ("INC_AWARE_DT", "INCIDENT_DT"):
        dd = v.id_validity(
            inc[col], lambda x: bool(pd.to_datetime(x, format="%Y-%m-%d", errors="coerce") is not pd.NaT)
        )
        rep.check(2, f"{col} parse (invalid ones dropped, D3)", dd["invalid"] <= 10, required=False, **dd)
    future = int((inc["INC_AWARE_DT"] > "2026-12-31").sum() + (inc["INCIDENT_DT"] > "2026-12-31").sum())
    rep.check(
        2, "awareness/incident dates in the future (kept, flagged)", future == 0, required=False, count=future
    )
    iid = v.id_validity(inc["INCIDENT_ID"], str.isdigit)
    rep.check(2, "incident ids numeric", iid["valid_rate"] == 1.0, **iid)

    # build temporary TDB2 for SPARQL steps
    store = LocalTDB(a.run_dir / "tdb_validate")
    timings["tdb_load"] = round(store.load(nts + [a.out_dir / "ontology.ttl"]), 1)
    try:
        # 3 reconciliation
        t0 = time.monotonic()
        g = graph_counts(store)
        timings["reconciliation_queries"] = round(time.monotonic() - t0, 1)
        rec = v.reconcile(flatten(raw), flatten(g))
        bad = [r_ for r_ in rec["rows"] if not r_["ok"]]
        rep.check(
            3,
            "raw counts == SPARQL counts (incidents, devices, companies, codes, assignments by type, "
            "deaths/injuries total and by year, links)",
            rec["ok"],
            metrics=len(rec["rows"]),
            mismatches=bad[:20],
            headline={
                k: raw.get(k)
                for k in (
                    "incidents",
                    "incident_device_pairs",
                    "devices",
                    "companies",
                    "assignments_total",
                    "deaths",
                    "injuries",
                    "links_accepted",
                )
            },
        )

        # 4 connections + guards
        dr = links.assign(rows=0)
        usage = D["INCIDENT_DEVICE"]["PREF_NAME_CODE"].value_counts()
        dr["rows"] = dr["pref_code"].map(usage).fillna(0).astype(int)
        linked_rows = int(dr.loc[dr["linked"] == "True", "rows"].sum())
        rate = linked_rows / int(dr["rows"].sum())
        rep.check(
            4,
            "device rows linked to an FDA product code (accepted links)",
            rate >= 0.70,
            rate=round(rate, 4),
            linked_rows=linked_rows,
            total_rows=int(dr["rows"].sum()),
            pref_codes_linked=int((dr["linked"] == "True").sum()),
            pref_codes=len(dr),
        )
        rep.check(
            4,
            "collisions rejected, not linked",
            int(((dr["match_class"] == "collision") & (dr["linked"] == "True")).sum()) == 0,
            collision_codes=int((dr["match_class"] == "collision").sum()),
            collision_device_rows=int(dr.loc[dr["match_class"] == "collision", "rows"].sum()),
        )
        fr = frink_resolution(sorted(links.loc[links["linked"] == "True", "fda_code"].unique()))
        rep.check(
            4,
            "accepted FDA product-code targets exist on FRINK",
            fr.get("rate") == 1.0 if fr.get("rate") is not None else None,
            **fr,
        )
        t0 = time.monotonic()
        guards = v.run_guard_queries(GUARDS, store.count)
        timings["guards"] = round(time.monotonic() - t0, 1)
        rep.check(4, "guard queries return 0", guards["ok"], **guards)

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
        t0 = time.monotonic()
        cq = run_competency(store, extract, a.out_dir, a.run_dir)
        timings["competency_queries"] = round(time.monotonic() - t0, 1)
        ran = {k: r_ for k, r_ in cq.items() if r_["status"] != "skip"}
        rep.check(
            6,
            "competency queries return rows; raw-checked ones equal pandas answers",
            all(r_["status"] == "pass" for r_ in ran.values()),
            queries=len(cq),
            ran=len(ran),
            raw_checked=sum(1 for r_ in ran.values() if "raw_check" in r_),
            failed=[k for k, r_ in ran.items() if r_["status"] != "pass"],
            seconds={k: r_["seconds"] for k, r_ in ran.items()},
        )
    finally:
        store.drop()

    rep.data["timings_seconds"] = timings
    rep.interpret(
        tells_us=[
            "The graph is syntactically valid N-Triples, conforms to the SHACL shapes on a structured sample, "
            "and uses only declared vocabulary.",
            "Every incident, device row, company role, code assignment (by type), death and injury in the raw "
            "extract is present exactly once in the graph (SPARQL counts equal raw counts, also per year).",
            "No accepted product-code link comes from a collision, a Health Canada own-letter (Q-Z) code or a "
            "confidence below 0.6; every accepted FDA target exists on FRINK; no dangling or orphan nodes.",
            "Selected competency answers computed by SPARQL equal answers computed independently with pandas "
            "from the raw files.",
        ],
        does_not_tell_us=[
            "Whether Health Canada's own coding is right (we reproduce the extract faithfully, errors included).",
            "The true precision of the product-code links beyond the build-time hand check (70/70); the team "
            "review sheet (ladder step 5) is still to be filled.",
            "Anything causal: incident counts are suspected associations, not incidence or risk; the May 2025 "
            "volume drop and the partial 2026 year are reporting artefacts.",
            "Whether rejected candidates (possible renames, unverifiable codes) are wrong — they lower recall only.",
        ],
    )
    rep.save(a.run_dir)
    m = Manifest(a.run_dir)
    m.set_tests(
        {"validation_passed": rep.passed, "steps": {k: s_["status"] for k, s_ in rep.data["steps"].items()}}
    )
    m.save()
    print(
        json.dumps({k: s_["status"] for k, s_ in rep.data["steps"].items()}, indent=1), "passed:", rep.passed
    )
    return EXIT_OK if rep.passed else EXIT_FAILED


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
