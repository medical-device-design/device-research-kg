"""Validation ladder for open_payments (spec §8): steps 0-4 and 6, written to <run-dir>/validation.json.

The built graph is bulk-loaded into a throw-away TDB2 under the run dir and queried with SPARQL
(tdb2.tdbquery), so reconciliation compares raw numbers with SPARQL numbers on exactly the files that
will be loaded. Raw numbers are recounted here INDEPENDENTLY of transform.py (plain pandas over the
CSVs, different code path), and also compared with transform's own raw_stats.json.

Exit 0 only if the report passed (run.sh loads into :3040 only then).
Env: OP_VALIDATE_OFFLINE=1 skips the FRINK re-check (unit tests); OP_KEEP_TDB=1 keeps the temp store.
"""

from __future__ import annotations

import csv
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pandas as pd
import records as R  # noqa: N812
from common_args import EXIT_FAILED, EXIT_OK, parse_args

from common import validate as v
from common.ids import is_nct, is_product_code, is_valid_gtin
from common.manifest import Manifest
from common.sparql import SparqlClient, endpoint, values_batches

HERE = Path(__file__).parent
OP = "https://bmedesign.org/open-payments-kg/ns/"
PFX = f"""PREFIX op: <{OP}>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX core: <https://bmedesign.org/core/ns/>
"""
OFFLINE = os.environ.get("OP_VALIDATE_OFFLINE") == "1"
MIN_RESOLUTION = float(
    os.environ.get("OP_MIN_RESOLUTION", "0.95")
)  # distinct usable PDIs found in GUDID (EDA: 97.2% of distinct, 98.7% of mentions)
PERSONAL_RAW_COLUMNS = ["Covered_Recipient_NPI"] + [f"Principal_Investigator_{i}_NPI" for i in range(1, 6)]
QUARANTINE = ("excel_mangled", "bad_check_digit", "invalid", "missing")

GUARDS = {
    **v.STANDARD_GUARDS,
    "personal_data_predicates": """SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o .
        FILTER(REGEX(STR(?p), "(npi|firstName|lastName|middleName|recipientName|principalInvestigator|address|zipCode|postalCode|licenseState|specialty)", "i")) }""",
    "mention_without_payment": PFX
    + "SELECT (COUNT(*) AS ?n) WHERE { ?m a op:DeviceMention . FILTER NOT EXISTS { ?p op:mentionsDevice ?m . ?p a op:ResearchPayment } }",
    "payment_without_manufacturer": PFX
    + "SELECT (COUNT(*) AS ?n) WHERE { ?p a op:ResearchPayment . FILTER NOT EXISTS { ?p op:paidBy ?m . ?m a op:Manufacturer } }",
    "dangling_internal_objects": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE {
        VALUES ?prop { op:paidBy op:teachingHospital op:forStudy op:mentionsDevice op:ofProduct op:madeBy op:sponsoredBy op:inPayment }
        ?s ?prop ?o . FILTER NOT EXISTS { ?o a ?t } }""",
    "link_without_endpoints": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE { { ?l a op:ProductCodeLink } UNION { ?l a op:PublicationLink }
        FILTER (NOT EXISTS { ?l op:linkSubject ?s . ?s a ?t } || NOT EXISTS { ?l op:linkObject ?o }) }""",
    "quarantined_pdi_linked": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE { ?m op:pdiStatus ?st .
        FILTER(?st IN ("excel_mangled","bad_check_digit","invalid","missing"))
        FILTER(EXISTS { ?m op:normalizedDI ?d } || EXISTS { ?m op:udiIdentifier ?u }) }""",
    "excel_value_as_identifier": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE { { ?s op:normalizedDI ?d } UNION { ?s op:udiIdentifier ?d }
        FILTER(REGEX(STR(?d), "[0-9][.,][0-9]+[eE]\\\\+?[0-9]+")) }""",
    "invalid_nct_linked": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s op:clinicalTrialsStudy ?t .
        FILTER(!REGEX(STR(?t), "/study/NCT[0-9]{8}$") || NOT EXISTS { ?s op:nctId ?x }) }""",
    "owl_sameas_used": "SELECT (COUNT(*) AS ?n) WHERE { ?s <http://www.w3.org/2002/07/owl#sameAs> ?o }",
    "non_positive_amounts": PFX + "SELECT (COUNT(*) AS ?n) WHERE { ?p op:amountUSD ?a FILTER(?a <= 0) }",
    "float_literals": "SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o FILTER(isLiteral(?o) && (DATATYPE(?o) = <http://www.w3.org/2001/XMLSchema#double> || DATATYPE(?o) = <http://www.w3.org/2001/XMLSchema#float>)) }",
    "records_missing_provenance": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE {
        VALUES ?c { op:ResearchPayment op:DeviceMention op:Product op:Study op:Manufacturer op:TeachingHospital op:ProductCodeLink op:PublicationLink }
        ?s a ?c . FILTER(NOT EXISTS { ?s core:sourceDataset ?d } || NOT EXISTS { ?s core:retrievedAt ?r } || NOT EXISTS { ?s core:sourceRecordId ?i } || NOT EXISTS { ?s rdfs:label ?l }) }""",
}


# ----------------------------------------------------------------- TDB2 helpers
class TempStore:
    def __init__(self, loc: Path, files: list[Path]):
        self.loc = loc
        self.env = {**os.environ, "JVM_ARGS": os.environ.get("DRKG_JVM_ARGS", "-Xmx4g")}
        if loc.exists():
            shutil.rmtree(loc)
        t0 = time.monotonic()
        subprocess.run(
            [v.jena_tool("tdb2.tdbloader"), "--loc", str(loc), *map(str, files)],
            check=True,
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.load_seconds = round(time.monotonic() - t0, 1)

    def select(self, query: str) -> tuple[list[dict], float]:
        t0 = time.monotonic()
        r = subprocess.run(
            [v.jena_tool("tdb2.tdbquery"), "--loc", str(self.loc), "--results=json", query],
            check=True,
            env=self.env,
            capture_output=True,
            text=True,
        )
        secs = round(time.monotonic() - t0, 2)
        data = json.loads(r.stdout)
        if "boolean" in data:
            return [{"boolean": data["boolean"]}], secs
        return [{k: b[k]["value"] for k in b} for b in data["results"]["bindings"]], secs

    def count(self, query: str) -> int:
        rows, _ = self.select(query)
        return int(float(next(iter(rows[0].values())))) if rows else 0

    def close(self):
        if os.environ.get("OP_KEEP_TDB") != "1":
            shutil.rmtree(self.loc, ignore_errors=True)


# ----------------------------------------------------------------- independent raw recount
def raw_recount(raw_dir: Path, info: list[dict]) -> dict:
    """Recount device rows / mentions / dollars per year straight from the CSVs (pandas, vectorised),
    and collect individual NPIs (validation only, never written) for the personal-data guard."""
    out = {"device_rows": {}, "device_mentions": {}, "usd": {}, "preclinical_rows": 0}
    npis: set[str] = set()
    type_cols = [R.SLOT_TEMPLATES["type"].format(i=i) for i in R.SLOTS]
    cols = (
        type_cols
        + ["Total_Amount_of_Payment_USDollars", "Preclinical_Research_Indicator"]
        + PERSONAL_RAW_COLUMNS
    )
    for e in info:
        if not e["key"].startswith("research-"):
            continue
        y = str(e["year"])
        rows = mentions = pre = 0
        usd = Decimal(0)
        for ch in pd.read_csv(
            raw_dir / e["file"], usecols=cols, dtype=str, keep_default_na=False, chunksize=250_000
        ):
            is_dev = pd.DataFrame({c: ch[c].str.strip().str.lower().isin(R.DEVICE_TYPES) for c in type_cols})
            mask = is_dev.any(axis=1)
            rows += int(mask.sum())
            mentions += int(is_dev.sum().sum())
            usd += sum(
                (Decimal(x) for x in ch.loc[mask, "Total_Amount_of_Payment_USDollars"] if x), Decimal(0)
            )
            pre += int((ch.loc[mask, "Preclinical_Research_Indicator"].str.strip() == "Yes").sum())
            for c in PERSONAL_RAW_COLUMNS:
                npis.update(x for x in ch.loc[mask, c].str.strip() if x)
        out["device_rows"][y], out["device_mentions"][y], out["usd"][y] = rows, mentions, str(usd)
        out["preclinical_rows"] += pre
    out["npis"] = npis
    return out


def literals_matching(files: list[Path], values: set[str]) -> int:
    """Number of literal objects in the N-Triples whose lexical form is one of ``values``."""
    lit = re.compile(r'"((?:[^"\\]|\\.)*)"(?:\^\^<[^>]+>|@[\w-]+)?\s*\.\s*$')
    hits = 0
    for f in files:
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                if "/core/ns/sourceRecordId>" in line:  # CMS Record_IDs share the 10-digit range of NPIs
                    continue
                m = lit.search(line)
                if m and m.group(1) in values:
                    hits += 1
    return hits


def sample_graph_files(files: list[Path], tmp: Path, n_payments: int = 1500, seed: int = 20261208) -> Path:
    """Seeded sample for SHACL: all triples of n payments + their mentions, plus every entity triple."""
    pay_re = re.compile(
        r"^<(https://bmedesign\.org/open-payments-kg/id/(payment|device-mention)/(\d+)[^>]*)>"
    )
    ids: set[str] = set()
    for f in files:
        if f.name.startswith("payments"):
            with open(f, encoding="utf-8") as fh:
                for line in fh:
                    m = pay_re.match(line)
                    if m and m.group(2) == "payment":
                        ids.add(m.group(3))
    rnd = random.Random(seed)
    keep = set(rnd.sample(sorted(ids), min(n_payments, len(ids))))
    out = tmp / "shacl_sample.nt"
    with open(out, "w", encoding="utf-8") as w:
        for f in files:
            with open(f, encoding="utf-8") as fh:
                for line in fh:
                    if f.name.startswith("payments"):
                        m = pay_re.match(line)
                        if not (m and m.group(3) in keep):
                            continue
                    w.write(line)
    return out


# ----------------------------------------------------------------- competency queries
def _same(got: object, want: object) -> bool:
    """Numeric values compare as decimals (Jena prints 30215759.7 for 30215759.70)."""
    try:
        return Decimal(str(got)) == Decimal(str(want))
    except Exception:  # noqa: BLE001
        return str(got) == str(want)


def run_competency(store: TempStore, report: v.ValidationReport) -> list[dict]:
    expected = json.loads((HERE / "queries" / "expected.json").read_text())
    results = []
    for rq in sorted((HERE / "queries").glob("*.rq")):
        exp = expected.get(rq.stem, {})
        if exp.get("needs_network"):
            report.check(
                6, rq.stem, None, required=False, note="federated (SERVICE to FRINK); timed on :3040 only"
            )
            continue
        rows, secs = store.select(rq.read_text())
        ok = len(rows) >= exp.get("min_rows", 1)
        detail = {"rows": len(rows), "seconds": secs, "first_row": rows[0] if rows else None}
        for col, want in (exp.get("first_row_equals") or {}).items():
            got = rows[0].get(col) if rows else None
            if want is not None and not _same(got, want):
                ok = False
                detail.setdefault("mismatch", {})[col] = {"expected": want, "actual": got}
        report.check(6, rq.stem, ok, required=False, **detail)
        results.append({"query": rq.stem, **detail, "ok": ok})
    return results


# ----------------------------------------------------------------- main
def main() -> int:
    a = parse_args(__doc__)
    rep = v.ValidationReport("open_payments", a.run_id)
    man = Manifest(a.run_dir)
    info = json.loads((a.raw_dir / "fetch_info.json").read_text())
    stats = json.loads((a.run_dir / "raw_stats.json").read_text())
    nts = sorted(a.out_dir.glob("*.nt"))
    ttls = sorted(a.out_dir.glob("*.ttl"))
    t_start = time.monotonic()

    # 0 EDA
    eda_ok = (HERE / "eda" / "EDA.md").exists() and (HERE / "DECISIONS.md").exists()
    rep.check(0, "EDA.md and DECISIONS.md present", eda_ok, eda=str(HERE / "eda" / "EDA.md"))
    forbidden_read = [c for c in R.KEEP_COLUMNS if c.startswith(R.FORBIDDEN_PREFIXES)]
    rep.check(0, "no personal column in KEEP_COLUMNS", not forbidden_read, offending=forbidden_read)

    # 1 format
    r = v.riot_validate(nts + ttls + [HERE / "shapes.ttl"])
    rep.check(
        1, "riot --validate (all output files + shapes)", r["ok"], files=r["files"], errors=r["errors"][:5]
    )
    voc = v.vocabulary_check(nts + [a.out_dir / "void.ttl"], [HERE / "ontology.ttl"])
    rep.check(
        1,
        "vocabulary declared",
        voc["ok"],
        undeclared=voc["undeclared"],
        triples=voc["triples"],
        predicates=voc["predicates"],
        classes=voc["classes"],
    )
    tmp = a.run_dir / "validate_tmp"
    tmp.mkdir(exist_ok=True)
    sample = sample_graph_files(nts, tmp)
    sh = v.shacl_validate([sample], HERE / "shapes.ttl", HERE / "ontology.ttl", max_results=20)
    rep.check(
        1,
        "SHACL (seeded sample: 1,500 payments + all entities)",
        sh["ok"],
        violations=sh["violations"],
        results=sh["results"][:20],
    )

    # build temp store (exact files that will be loaded)
    store = TempStore(tmp / "tdb", nts + ttls)
    try:
        # 2 identifiers
        dis = [x["d"] for x in store.select(PFX + "SELECT DISTINCT ?d WHERE { ?s op:normalizedDI ?d }")[0]]
        gs1 = [d for d in dis if d.isdigit()]
        idv = v.id_validity(gs1, lambda d: len(d) == 14 and is_valid_gtin(d))
        rep.check(2, "GTIN-14 check digit (normalized GS1 DIs)", idv["valid_rate"] == 1.0, **idv)
        nonnum = [d for d in dis if not d.isdigit()]
        rep.check(
            2,
            "non-GS1 DIs alphanumeric",
            all(re.match(r"^[A-Z0-9][A-Z0-9./-]{5,23}$", d) for d in nonnum),
            checked=len(nonnum),
        )
        ncts = [x["n"] for x in store.select(PFX + "SELECT DISTINCT ?n WHERE { ?s op:nctId ?n }")[0]]
        rep.check(2, "NCT format ^NCT\\d{8}$", all(is_nct(n) for n in ncts), **v.id_validity(ncts, is_nct))
        pcs = [x["c"] for x in store.select(PFX + "SELECT DISTINCT ?c WHERE { ?s op:productCode ?c }")[0]]
        rep.check(
            2,
            "product code ^[A-Z]{3}$",
            all(is_product_code(c) for c in pcs),
            **v.id_validity(pcs, is_product_code),
        )
        bad_dates = store.count(
            PFX
            + """SELECT (COUNT(*) AS ?n) WHERE { ?p op:programYear ?y .
            OPTIONAL { ?p op:paymentDate ?d } FILTER(!BOUND(?d) || YEAR(?d) != xsd:integer(STR(?y))) }"""
        )
        rep.check(
            2,
            "payment date parses and falls in its program year",
            bad_dates <= 5,
            required=False,
            mismatches=bad_dates,
            note="EDA found 1 unparseable + 1 out-of-year date in 4.7M raw rows",
        )
        st = Counter(stats["counts"])
        rep.check(
            2,
            "PDI status distribution (mentions)",
            True,
            required=False,
            **{k[4:]: n for k, n in st.items() if k.startswith("pdi_")},
        )

        # 3 reconciliation
        raw = raw_recount(a.raw_dir, info)
        q = (
            PFX
            + """SELECT ?y (COUNT(DISTINCT ?p) AS ?rows) (SUM(?a) AS ?usd) WHERE {
            ?p a op:ResearchPayment ; op:programYear ?y ; op:amountUSD ?a } GROUP BY ?y"""
        )
        g_rows, g_usd = {}, {}
        for x in store.select(q)[0]:
            g_rows[x["y"]] = int(x["rows"])
            g_usd[x["y"]] = Decimal(x["usd"])
        q = (
            PFX
            + "SELECT ?y (COUNT(?m) AS ?n) WHERE { ?p op:programYear ?y ; op:mentionsDevice ?m } GROUP BY ?y"
        )
        g_men = {x["y"]: int(x["n"]) for x in store.select(q)[0]}
        exp, act = {}, {}
        for y in raw["device_rows"]:
            exp[f"rows_{y}"], act[f"rows_{y}"] = raw["device_rows"][y], g_rows.get(y)
            exp[f"mentions_{y}"], act[f"mentions_{y}"] = raw["device_mentions"][y], g_men.get(y)
            exp[f"usd_cents_{y}"] = int(Decimal(raw["usd"][y]) * 100)
            act[f"usd_cents_{y}"] = int(g_usd.get(y, Decimal(0)) * 100)
        rec = v.reconcile(exp, act)
        rep.check(
            3,
            "independent raw recount == SPARQL (rows, mentions, dollars per year)",
            rec["ok"],
            rows=rec["rows"],
        )
        tr = {f"rows_{y}": stats["device_rows"][y] for y in stats["device_rows"]}
        tr.update({f"usd_cents_{y}": int(Decimal(stats["usd"][y]) * 100) for y in stats["usd"]})
        rec2 = v.reconcile(tr, {k: exp[k] for k in tr})
        rep.check(3, "transform staging == independent raw recount", rec2["ok"], rows=rec2["rows"])
        pre = store.count(PFX + "SELECT (COUNT(*) AS ?n) WHERE { ?p op:preclinicalResearch true }")
        rec3 = v.reconcile(
            {
                "preclinical_rows": raw["preclinical_rows"],
                "distinct_lookup_ids": stats["distinct_lookup_ids"],
                "manufacturers": stats["manufacturers"],
                "teaching_hospitals": stats["teaching_hospitals"],
                "studies": stats["studies"],
                "products": stats["products"],
            },
            {
                "preclinical_rows": pre,
                "distinct_lookup_ids": len(dis),
                "manufacturers": store.count(PFX + "SELECT (COUNT(*) AS ?n) WHERE { ?s a op:Manufacturer }"),
                "teaching_hospitals": store.count(
                    PFX + "SELECT (COUNT(*) AS ?n) WHERE { ?s a op:TeachingHospital }"
                ),
                "studies": store.count(PFX + "SELECT (COUNT(*) AS ?n) WHERE { ?s a op:Study }"),
                "products": store.count(PFX + "SELECT (COUNT(*) AS ?n) WHERE { ?s a op:Product }"),
            },
        )
        rep.check(3, "entity counts and preclinical rows", rec3["ok"], rows=rec3["rows"])

        # 4 connections
        res_ids = stats["distinct_lookup_ids_resolved"] / max(stats["distinct_lookup_ids"], 1)
        men_with_di = store.count(
            PFX + "SELECT (COUNT(*) AS ?n) WHERE { ?m a op:DeviceMention ; op:normalizedDI ?d }"
        )
        men_linked = store.count(
            PFX + "SELECT (COUNT(DISTINCT ?m) AS ?n) WHERE { ?m a op:DeviceMention ; op:udiIdentifier ?u }"
        )
        all_men = sum(raw["device_mentions"].values())
        rep.check(
            4,
            f"PDI -> GUDID resolution (distinct ids >= {MIN_RESOLUTION:.0%})",
            res_ids >= MIN_RESOLUTION,
            distinct_ids=stats["distinct_lookup_ids"],
            resolved=stats["distinct_lookup_ids_resolved"],
            rate=round(res_ids, 4),
            mentions_with_usable_pdi=men_with_di,
            mentions_linked=men_linked,
            mention_rate_of_usable=round(men_linked / max(men_with_di, 1), 4),
            mention_rate_of_all_device_mentions=round(men_linked / max(all_men, 1), 4),
        )
        pc_n = store.count(
            PFX + "SELECT (COUNT(DISTINCT ?pc) AS ?n) WHERE { ?l a op:ProductCodeLink ; op:linkObject ?pc }"
        )
        pay_pc = store.count(
            PFX
            + """SELECT (COUNT(DISTINCT ?p) AS ?n) WHERE { ?p op:mentionsDevice/op:ofProduct ?x .
            ?l op:linkSubject ?x ; a op:ProductCodeLink }"""
        )
        rep.check(
            4,
            "payments reaching an FDA product code via GUDID",
            True,
            required=False,
            product_codes=pc_n,
            payments_with_code=pay_pc,
            payments=sum(raw["device_rows"].values()),
            rate=round(pay_pc / max(sum(raw["device_rows"].values()), 1), 4),
        )
        cy = a.out_dir / "category_year.csv"
        cy_rows = list(csv.DictReader(open(cy, encoding="utf-8"))) if cy.exists() else []
        cy_codes = {r["product_code"] for r in cy_rows}
        cy_years = {r["year"] for r in cy_rows}
        rep.check(
            4,
            "category_year.csv: every linked code x program year, zeros included",
            bool(cy_rows)
            and len(cy_codes) == pc_n
            and len(cy_rows) == len(cy_codes) * len(raw["device_rows"])
            and cy_years == set(raw["device_rows"]),
            rows=len(cy_rows),
            codes=len(cy_codes),
            product_codes_in_graph=pc_n,
            years=sorted(cy_years),
        )
        ct_in = stats["distinct_ncts_in_ct"]
        rep.check(
            4,
            "NCT -> clinical-trials-kg (exact)",
            True,
            required=False,
            distinct_ncts=stats["distinct_ncts"],
            in_clinical_trials_kg=ct_in,
            rate=round(ct_in / max(stats["distinct_ncts"], 1), 4),
            publication_links=st.get("publication_links", 0),
        )
        # every UDI link re-verified on FRINK (independent of the transform cache)
        udis = sorted(
            {x["u"] for x in store.select(PFX + "SELECT DISTINCT ?u WHERE { ?s op:udiIdentifier ?u }")[0]}
        )
        if OFFLINE:
            rep.check(
                4, "UDI links exist on FRINK (no dangling device links)", None, required=False, note="offline"
            )
        else:
            client = SparqlClient(endpoint("frink"), timeout=180)
            found: set[str] = set()
            for b in values_batches(udis, 150):
                vals = " ".join(f"<{u}>" for u in b)
                found |= {
                    x["u"]
                    for x in client.select(
                        f"PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/> SELECT ?u WHERE {{ VALUES ?u {{ {vals} }} ?u a ex:UDIIdentifier }}"
                    )
                }
            missing = [u for u in udis if u not in found]
            rep.check(
                4,
                "UDI links exist on FRINK (no dangling device links)",
                not missing,
                checked=len(udis),
                missing=len(missing),
                examples=missing[:10],
            )
        guards = v.run_guard_queries(GUARDS, store.count)
        rep.check(4, "guard queries (all must be 0)", guards["ok"], **guards)
        npi_hits = literals_matching(nts, raw["npis"])
        rep.check(
            4,
            "no individual NPI from the raw file appears as a literal",
            npi_hits == 0,
            npis_checked=len(raw["npis"]),
            hits=npi_hits,
        )
        q_hits = literals_matching(nts, set(stats.get("quarantined_pdis", [])) - {""})
        q_as_di = store.count(
            PFX
            + """SELECT (COUNT(*) AS ?n) WHERE { ?m op:reportedPDI ?r ; op:pdiStatus ?s .
            FILTER(?s IN ("excel_mangled","bad_check_digit","invalid")) ?m op:normalizedDI ?d }"""
        )
        rep.check(
            4,
            "quarantined PDIs only kept verbatim, never as identifiers",
            q_as_di == 0,
            quarantined_distinct=len(stats.get("quarantined_pdis", [])),
            verbatim_occurrences=q_hits,
            used_as_identifier=q_as_di,
        )

        # 5 human spot check: filled by the team (eval/review/open_payments.csv + score_open_payments.py)
        rep.check(5, "human spot-check sheet", None, required=False, sheet="eval/review/open_payments.csv")
        # 6 competency queries
        comp = run_competency(store, rep)
    finally:
        store.close()

    rep.interpret(
        [
            "every output file parses (riot) and a seeded sample meets the SHACL shapes;",
            "rows, device mentions and dollars per program year in the graph equal an independent recount of the CMS CSVs;",
            "every device link points at a UDI identifier that exists on FRINK, and quarantined (Excel-mangled / bad check digit) PDIs are never used as identifiers;",
            "no individual's NPI, name field, address or e-mail is present (column allow-list + guards);",
            "the stated share of payments that reach an FDA product code through an exact GUDID identifier.",
        ],
        [
            "whether manufacturers reported the right device or amount to CMS (we mirror CMS; human spot-check compares graph vs CMS website only);",
            "how a payment naming several devices was split between them (CMS gives one total; per-device / per-code sums double count);",
            "anything about payments whose devices have no usable PDI (about a quarter of device mentions) beyond name and category;",
            "causation: research money for a product code does not imply safety, quality or clinical benefit;",
            "whether a ClinicalTrials.gov registered reference reports the device's results (BACKGROUND references often do not).",
        ],
    )
    rep.data["timing_seconds"] = {
        "total": round(time.monotonic() - t_start, 1),
        "tdb_load": store.load_seconds,
    }
    rep.data["competency"] = comp
    rep.save(a.run_dir)
    man.set_tests(
        {"validation_passed": rep.passed, "steps": {k: s["status"] for k, s in rep.data["steps"].items()}}
    )
    man.save()
    shutil.rmtree(tmp, ignore_errors=True)
    print(
        json.dumps({k: s["status"] for k, s in rep.data["steps"].items()}),
        "passed" if rep.passed else "FAILED",
    )
    return EXIT_OK if rep.passed else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
