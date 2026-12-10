"""Validation ladder for open_payments (spec §8): steps 0-4 and 6, written to <run-dir>/validation.json.

The built graph is bulk-loaded into a throw-away TDB2 under the run dir and queried with SPARQL, so
reconciliation compares raw numbers with SPARQL numbers on exactly the files that will be loaded. Raw
numbers come from raw_scan.py: one stdlib-csv pass that imports nothing from records.py / transform.py.

Gate (OpReport.passed): no failed check in any step, steps 1-4 and 6 not pending, and no REQUIRED check
skipped. The only checks allowed to skip are listed in ALLOWED_SKIPS with their reason; offline
skips need OP_VALIDATE_OFFLINE=1 and are recorded under "skipped_on_purpose".
Exit 0 only if the report passed (run.sh loads into :3040 only then).
Env: OP_VALIDATE_OFFLINE=1 skips the network re-checks (FRINK, CMS live counts; unit tests only);
OP_KEEP_TDB=1 keeps the temp store; OP_EXPECTED=<json> replaces queries/expected.json's min_rows floors
(fixtures). Exact competency values are always computed from this run's raw CSVs (expected_from_raw.py).
"""

from __future__ import annotations

import csv
import importlib.util
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path

import privacy_scan as PS  # noqa: N812
import raw_scan as RS  # noqa: N812
import record_trace as T  # noqa: N812
import records as R  # noqa: N812
import requests
from common_args import EXIT_FAILED, EXIT_OK, parse_args
from rdflib import Graph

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
# Floors just under what the real build shows (PY2021-2025): 98.1% of distinct usable PDIs and 99.93% of
# usable mentions resolve; 71.4% of payments reach a product code; 93.3% of NCTs are in clinical-trials-kg.
MIN_RESOLUTION = float(os.environ.get("OP_MIN_RESOLUTION", "0.98"))
MIN_MENTION_RESOLUTION = float(os.environ.get("OP_MIN_MENTION_RESOLUTION", "0.998"))
MIN_PAYMENTS_WITH_CODE = float(os.environ.get("OP_MIN_PAYMENTS_WITH_CODE", "0.70"))
MIN_NCT_IN_CT = float(os.environ.get("OP_MIN_NCT_IN_CT", "0.93"))
MIN_PUBLICATION_LINKS_VS_PREVIOUS = 0.98
# Dates CMS itself reports wrongly (kept as reported, D5); any other out-of-year or missing date fails.
KNOWN_BAD_DATES = {"1154787757": "PY2024 row with Date_of_Payment 11/30/0002 in the CMS file"}
CMS_QUERY = "https://openpaymentsdata.cms.gov/api/1/datastore/query/{cms_id}/0"
# update_drill.py raw_changed only: {year: count} the CMS API would report for the drill's own upstream copy.
# Allowed only with DRKG_NO_LOAD=1 (a required check fails otherwise) and recorded as validation.json's
# top-level "drill_override", which run.sh refuses to load.
CMS_LIVE_OVERRIDE = json.loads(os.environ.get("OP_CMS_LIVE_OVERRIDE") or "{}")
EXPECTED = Path(os.environ.get("OP_EXPECTED") or (Path(__file__).parent / "queries" / "expected.json"))
_spec = importlib.util.spec_from_file_location(
    "op_expected_from_raw", HERE / "queries" / "expected_from_raw.py"
)
EFR = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(EFR)
ID = "https://bmedesign.org/open-payments-kg/id/"
# Terms outside op: that the data may use (explicit, not whole namespaces)
OTHER_TERMS = {
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#type",
    "http://www.w3.org/2000/01/rdf-schema#label",
    "https://bmedesign.org/core/ns/sourceDataset",
    "https://bmedesign.org/core/ns/retrievedAt",
    "https://bmedesign.org/core/ns/sourceRecordId",
    "https://bmedesign.org/core/ns/sourceUrl",
    "https://bmedesign.org/core/ns/Organization",  # D29: Manufacturer / TeachingHospital are also typed core:Organization
    "http://rdfs.org/ns/void#Dataset",
    "http://rdfs.org/ns/void#subset",
    "http://rdfs.org/ns/void#triples",
    "http://purl.org/dc/terms/source",
    "http://purl.org/dc/terms/publisher",
    "http://purl.org/dc/terms/license",
    "http://purl.org/dc/terms/modified",
    # D29: the family void block written by common/void.py on the top dataset
    "http://purl.org/dc/terms/title",
    "http://purl.org/dc/terms/issued",
    "http://purl.org/dc/terms/creator",
    "http://www.w3.org/2002/07/owl#versionInfo",
    "http://rdfs.org/ns/void#uriSpace",
    "http://rdfs.org/ns/void#vocabulary",
}
# Checks that may legitimately not run, and why (anything else that skips fails the gate).
ALLOWED_SKIPS = {
    "device rows per year vs the last good run": "first build: there is no previous run to compare with",
    "publication links vs the last good run": "first build: there is no previous run to compare with",
    "human spot-check sheet": "step 5 is the team's manual review, scored separately",
    "q17_top_codes_with_maude": "federated SERVICE to FRINK; timed on :3040, not in the temp store",
}
QUARANTINE = ("excel_mangled", "bad_check_digit", "invalid", "missing")
USABLE = ("gtin14", "gtin_padded", "non_gs1")
MAX_YEAR_DELTA = float(os.environ.get("OP_MAX_YEAR_DELTA", "0.10"))  # vs the last good run, per program year
TRACE_N = int(os.environ.get("OP_TRACE_N", "2000"))
FRINK_FIXTURE = os.environ.get("OP_FRINK_FIXTURE")  # tests: {udi: [product-code IRIs]} instead of FRINK
PLACEHOLDER_SPARQL = T.PLACEHOLDERS.pattern.replace("\\", "\\\\")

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
    "payment_multi_valued": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE {
        VALUES ?prop { op:amountUSD op:programYear op:paymentDate op:paidBy op:forStudy op:deviceMentionCount }
        ?p a op:ResearchPayment ; ?prop ?a , ?b . FILTER(!sameTerm(?a, ?b)) }""",
    "payments_sharing_record_id": PFX  # one aggregation pass (a self-join is quadratic on 450k payments)
    + """SELECT (COUNT(*) AS ?n) WHERE { { SELECT ?r WHERE { ?a a op:ResearchPayment ; core:sourceRecordId ?r }
        GROUP BY ?r HAVING (COUNT(DISTINCT ?a) > 1) } }""",
    "amount_on_device_mention": PFX
    + "SELECT (COUNT(*) AS ?n) WHERE { ?m a op:DeviceMention ; op:amountUSD ?x }",
    "udi_identifier_not_its_di": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE { ?s op:udiIdentifier ?u ; op:normalizedDI ?d .
        FILTER(LCASE(REPLACE(STR(?u), "^.*/", "")) != LCASE(STR(?d))) }""",
    "udi_identifier_without_di": PFX
    + "SELECT (COUNT(*) AS ?n) WHERE { ?s op:udiIdentifier ?u . FILTER NOT EXISTS { ?s op:normalizedDI ?d } }",
    "product_code_link_code_mismatch": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE { ?l a op:ProductCodeLink ; op:productCode ?c ; op:linkObject ?o .
        FILTER(LCASE(REPLACE(STR(?o), "^.*/", "")) != LCASE(STR(?c))) }""",
    "product_code_link_from_non_di_product": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE { ?l a op:ProductCodeLink ; op:linkSubject ?p .
        FILTER NOT EXISTS { ?p op:udiIdentifier ?u } }""",
    "mention_slot_or_count_mismatch": PFX  # one aggregation pass, no correlated sub-select
    + """SELECT (COUNT(*) AS ?n) WHERE {
        { SELECT ?p (COUNT(DISTINCT ?m) AS ?c) (MIN(?k0) AS ?k) WHERE {
            ?p a op:ResearchPayment ; op:deviceMentionCount ?k0 . OPTIONAL { ?p op:mentionsDevice ?m } }
          GROUP BY ?p }
        FILTER(?c != ?k) }""",
    "placeholder_named_product": PFX
    + f"""SELECT (COUNT(*) AS ?n) WHERE {{ ?p a op:Product ; rdfs:label ?l .
        FILTER(REGEX(STR(?l), "{PLACEHOLDER_SPARQL}", "i")) }}""",
    "required_property_missing": PFX  # the key SHACL minCount constraints, over the WHOLE graph
    + """SELECT (COUNT(*) AS ?n) WHERE {
        { ?s a op:ResearchPayment . VALUES ?p { op:amountUSD op:programYear op:paidBy op:deviceMentionCount op:mentionsDevice }
          FILTER NOT EXISTS { ?s ?p ?o } }
        UNION { ?s a op:DeviceMention . VALUES ?p { op:inPayment op:slot op:productType op:pdiStatus }
          FILTER NOT EXISTS { ?s ?p ?o } }
        UNION { ?s a op:ProductCodeLink . VALUES ?p { op:productCode op:method op:matchScore op:evidence op:viaUdiIdentifier }
          FILTER NOT EXISTS { ?s ?p ?o } }
        UNION { ?s a op:TeachingHospital . VALUES ?p { op:ccn } FILTER NOT EXISTS { ?s ?p ?o } }
        UNION { ?s a op:Manufacturer . VALUES ?p { op:cmsManufacturerId } FILTER NOT EXISTS { ?s ?p ?o } } }""",
    "records_missing_provenance": PFX
    + """SELECT (COUNT(*) AS ?n) WHERE {
        VALUES ?c { op:ResearchPayment op:DeviceMention op:Product op:Study op:Manufacturer op:TeachingHospital op:ProductCodeLink op:PublicationLink }
        ?s a ?c . FILTER(NOT EXISTS { ?s core:sourceDataset ?d } || NOT EXISTS { ?s core:retrievedAt ?r } || NOT EXISTS { ?s core:sourceRecordId ?i } || NOT EXISTS { ?s rdfs:label ?l }) }""",
}


class OpReport(v.ValidationReport):
    """Stricter gate than common: step 6 counts, and a required check that was skipped fails."""

    def required_skips(self) -> list[str]:
        return [
            c["name"]
            for st in self.data["steps"].values()
            for c in st["checks"]
            if c["status"] == "skip"
            and (c["required"] or c["name"] not in ALLOWED_SKIPS)
            and not c.get("skipped_on_purpose")
        ]

    @property
    def passed(self) -> bool:
        steps = self.data["steps"]
        if any(s["status"] in ("fail", "warn") for s in steps.values()):
            return False
        if self.required_skips():
            return False
        return all(steps[v.STEPS[n]]["status"] in ("pass", "skip") for n in (1, 2, 3, 4, 6))

    def save(self, run_dir):
        self.data["skips_not_allowed"] = self.required_skips()
        self.data["allowed_skips"] = ALLOWED_SKIPS
        return super().save(run_dir)


def reconcile(expected: dict, actual: dict) -> dict:
    """common.reconcile, but an empty expected side never passes."""
    r = v.reconcile(expected, actual)
    r["ok"] = bool(expected) and r["ok"]
    return r


# ----------------------------------------------------------------- TDB2 helpers
class QueryServer:
    """One long-running JVM (OpQueryServer.java) answering every validation query over the temp TDB2."""

    END_QUERY, END_RESULT = "#--END-QUERY--", "#--END-RESULT--"

    def __init__(self, loc: Path, env: dict):
        lib = Path(v.jena_tool("tdb2.tdbloader")).resolve().parent.parent / "lib"
        jvm = (env.get("DRKG_JVM_ARGS") or "-Xmx4g").split()
        self.log = open(loc.parent / "query_server.log", "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            ["java", *jvm, "-cp", f"{lib}/*", str(HERE / "OpQueryServer.java"), str(loc)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.log,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.ask("ASK { }")  # fails fast if the JVM cannot compile/start

    def raw(self, query: str) -> dict:
        self.proc.stdin.write(query.rstrip("\n") + "\n" + self.END_QUERY + "\n")
        self.proc.stdin.flush()
        lines = []
        while True:
            line = self.proc.stdout.readline()
            if line == "":
                self.log.flush()
                tail = Path(self.log.name).read_text(encoding="utf-8")[-2000:]
                raise RuntimeError(f"query server exited: {tail}")
            if line.rstrip("\n") == self.END_RESULT:
                break
            lines.append(line)
        data = json.loads("".join(lines))
        if "error" in data:
            raise RuntimeError(f"SPARQL error: {data['error']}\n{query}")
        return data

    def ask(self, query: str) -> bool:
        return bool(self.raw(query).get("boolean"))

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=60)
        except Exception:  # noqa: BLE001
            self.proc.kill()
        self.log.close()


class TempStore:
    """Throw-away TDB2 holding exactly the files run.sh will load. Queries go to one persistent JVM
    (QueryServer) when a JDK is available, else one tdb2.tdbquery JVM per query (same engine)."""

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
        self.server = None
        if os.environ.get("OP_QUERY_SERVER", "1") != "0" and shutil.which("java"):
            try:
                self.server = QueryServer(loc, self.env)
            except Exception as e:  # noqa: BLE001
                print(f"query server unavailable ({e}); using tdb2.tdbquery per query", file=sys.stderr)
        self.engine = "query-server" if self.server else "tdb2.tdbquery"

    def raw(self, query: str) -> dict:
        """SPARQL JSON results (bindings keep type / datatype)."""
        if self.server:
            return self.server.raw(query)
        r = subprocess.run(
            [v.jena_tool("tdb2.tdbquery"), "--loc", str(self.loc), "--results=json", query],
            check=True,
            env=self.env,
            capture_output=True,
            text=True,
        )
        return json.loads(r.stdout)

    def bindings(self, query: str) -> list[dict]:
        return self.raw(query)["results"]["bindings"]

    def select(self, query: str) -> tuple[list[dict], float]:
        t0 = time.monotonic()
        data = self.raw(query)
        secs = round(time.monotonic() - t0, 2)
        if "boolean" in data:
            return [{"boolean": data["boolean"]}], secs
        return [{k: b[k]["value"] for k in b} for b in data["results"]["bindings"]], secs

    def count(self, query: str) -> int:
        rows, _ = self.select(query)
        if not rows or not rows[0]:
            raise RuntimeError(f"count query returned no value:\n{query}")
        return int(float(next(iter(rows[0].values()))))

    def close(self):
        if self.server:
            self.server.close()
        if os.environ.get("OP_KEEP_TDB") != "1":
            shutil.rmtree(self.loc, ignore_errors=True)


# ----------------------------------------------------------------- live CMS counts
def cms_live_device_rows(info: list[dict]) -> dict[str, int] | None:
    """Device rows per program year counted by the CMS datastore API itself (None = offline)."""
    if OFFLINE:
        return None
    out = {}
    s = requests.Session()
    for e in info:
        if not e["key"].startswith("research-"):
            continue
        body = {
            "conditions": [
                {
                    "groupOperator": "or",
                    "conditions": [
                        {
                            "property": f"indicate_drug_or_biological_or_device_or_medical_supply_{i}",
                            "value": ["Device", "Medical Supply"],
                            "operator": "in",
                        }
                        for i in range(1, 6)
                    ],
                }
            ],
            "count": True,
            "results": False,
            "schema": False,
        }
        for attempt in range(5):
            r = s.post(CMS_QUERY.format(cms_id=e["cms_id"]), json=body, timeout=180)
            if r.status_code in (429, 500, 502, 503, 504) and attempt < 4:
                time.sleep(10 * (attempt + 1))
                continue
            r.raise_for_status()
            break
        out[str(e["year"])] = int(r.json()["count"])
        time.sleep(1.0)
    return out | {str(y): int(n) for y, n in CMS_LIVE_OVERRIDE.items()}


def frink_codes(udis: list[str]) -> dict[str, set[str]] | None:
    """{udi: {product code}} for every UDI identifier that exists on FRINK (None = offline, no mock).
    Product codes come from EVERY device record of the identifier (ex:belongsToDevice and the reverse
    ex:hasIdentifier) / ex:hasProductCode, read fresh (not from the cache)."""
    if FRINK_FIXTURE:
        data = json.loads(Path(FRINK_FIXTURE).read_text())
        return {u: {c.rstrip("/").rsplit("/", 1)[1].upper() for c in cs} for u, cs in data.items()}
    if OFFLINE:
        return None
    client = SparqlClient(os.environ.get("OP_FRINK_ENDPOINT") or endpoint("frink"), timeout=180)
    out: dict[str, set[str]] = {}
    for i, b in enumerate(values_batches(udis, 150)):
        if i:
            time.sleep(2.5)  # FRINK politeness (same pacing as resolve.py)
        vals = " ".join(f"<{u}>" for u in b)
        rows = client.select(
            "PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/> SELECT ?u ?pc WHERE { "
            f"VALUES ?u {{ {vals} }} ?u a ex:UDIIdentifier . "
            "OPTIONAL { { ?u ex:belongsToDevice ?d } UNION { ?d ex:hasIdentifier ?u } ?d ex:hasProductCode ?pc } }"
        )
        for x in rows:
            out.setdefault(x["u"], set())
            if x.get("pc"):
                out[x["u"]].add(x["pc"].rstrip("/").rsplit("/", 1)[1].upper())
    return out


def reported_pdi_matching(files: list[Path], values: set[str]) -> int:
    """Number of op:reportedPDI literals whose lexical form is one of ``values``."""
    lit = re.compile(r'<https://bmedesign\.org/open-payments-kg/ns/reportedPDI>\s+"((?:[^"\\]|\\.)*)"')
    hits = 0
    for f in files:
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                if "/ns/reportedPDI>" in line:
                    m = lit.search(line)
                    hits += bool(m and m.group(1) in values)
    return hits


def vocabulary_explicit(store: TempStore, ontology: Path) -> dict:
    """Every predicate and class used by a data node (op id namespace) is declared in ontology.ttl
    (parsed with rdflib) or is in the explicit OTHER_TERMS list; no namespace-wide allow-listing."""
    g = Graph().parse(ontology, format="turtle")
    declared = {str(x) for x in g.subjects() if str(x).startswith(OP)} | OTHER_TERMS
    preds = {
        x["p"]
        for x in store.select(f'SELECT DISTINCT ?p WHERE {{ ?s ?p ?o FILTER(STRSTARTS(STR(?s), "{ID}")) }}')[
            0
        ]
    }
    classes = {
        x["c"]
        for x in store.select(f'SELECT DISTINCT ?c WHERE {{ ?s a ?c FILTER(STRSTARTS(STR(?s), "{ID}")) }}')[0]
    }
    bad = sorted((preds | classes) - declared)
    return {
        "ok": not bad and bool(preds),
        "predicates": len(preds),
        "classes": len(classes),
        "undeclared": bad,
    }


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


def run_competency(store: TempStore, report: v.ValidationReport, raw_dir: Path) -> list[dict]:
    """Every competency query runs on the temp store and gates the load: min_rows (expected.json) and,
    for q01/q06/q07/q14/q16, exact first-row values computed from THIS run's raw CSVs
    (queries/expected_from_raw.py), so a CMS refresh changes the expectation with the data."""
    expected = json.loads(EXPECTED.read_text())
    computed = EFR.compute(raw_dir)
    report.data["competency_expected_from_raw"] = {"raw_dir": raw_dir.name, **computed}
    for q, cols in computed.items():
        expected.setdefault(q, {})["first_row_equals"] = cols
    results = []
    for rq in sorted((HERE / "queries").glob("*.rq")):
        exp = expected.get(rq.stem, {})
        if exp.get("needs_network"):
            report.check(
                6, rq.stem, None, required=False, note="federated (SERVICE to FRINK); timed on :3040 only"
            )
            continue
        try:
            rows, secs = store.select(rq.read_text())
        except RuntimeError as e:
            report.check(6, rq.stem, False, error=str(e)[:500])
            continue
        ok = len(rows) >= exp.get("min_rows", 1)
        detail = {"rows": len(rows), "seconds": secs, "first_row": rows[0] if rows else None}
        for col, want in (exp.get("first_row_equals") or {}).items():
            got = rows[0].get(col) if rows else None
            if want is not None and not _same(got, want):
                ok = False
                detail.setdefault("mismatch", {})[col] = {"expected": want, "actual": got}
        report.check(6, rq.stem, ok, **detail)
        results.append({"query": rq.stem, **detail, "ok": ok})
    return results


# ----------------------------------------------------------------- main
def _offline_skip(rep: v.ValidationReport, step: int, name: str) -> None:
    rep.check(step, name, None, required=False, skipped_on_purpose=True, note="OP_VALIDATE_OFFLINE=1")
    rep.data.setdefault("skipped_on_purpose", []).append(name)


def main() -> int:
    a = parse_args(__doc__)
    rep = OpReport("open_payments", a.run_id)
    man = Manifest(a.run_dir)
    if CMS_LIVE_OVERRIDE:
        rep.data["drill_override"] = {"OP_CMS_LIVE_OVERRIDE": CMS_LIVE_OVERRIDE}
        rep.check(
            0,
            "drill-only override (OP_CMS_LIVE_OVERRIDE) used only by a no-load drill (DRKG_NO_LOAD=1)",
            os.environ.get("DRKG_NO_LOAD") == "1",
            override=CMS_LIVE_OVERRIDE,
        )
    info = json.loads((a.raw_dir / "fetch_info.json").read_text())
    stats = json.loads((a.run_dir / "raw_stats.json").read_text())
    nts = sorted(a.out_dir.glob("*.nt"))
    ttls = sorted(a.out_dir.glob("*.ttl"))
    t_start = time.monotonic()
    research = {str(e["year"]): a.raw_dir / e["file"] for e in info if e["key"].startswith("research-")}
    prev_dir = a.source_dir / "runs" / (a.prev_run_id or "-")
    metrics: dict = {}

    # 0 EDA + column policy
    eda_ok = (HERE / "eda" / "EDA.md").exists() and (HERE / "DECISIONS.md").exists()
    rep.check(0, "EDA.md and DECISIONS.md present", eda_ok, eda=str(HERE / "eda" / "EDA.md"))
    forbidden_read = [c for c in R.KEEP_COLUMNS if c.startswith(R.FORBIDDEN_PREFIXES)]
    rep.check(0, "no personal column in KEEP_COLUMNS", not forbidden_read, offending=forbidden_read)
    name_only = re.compile(r"^(Covered_Recipient|Principal_Investigator_\d)_(First|Middle|Last)_Name$")
    rep.check(
        0,
        "NAME_COLUMNS are only recipient / PI name parts (read to redact, D24)",
        all(name_only.match(c) for c in R.NAME_COLUMNS) and len(R.NAME_COLUMNS) == 18,
        columns=len(R.NAME_COLUMNS),
    )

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
    try:
        sh = v.shacl_validate([sample], HERE / "shapes.ttl", HERE / "ontology.ttl", max_results=20)
    except Exception as e:  # noqa: BLE001  (unparseable output: report it, do not crash)
        sh = {"ok": False, "violations": None, "results": [f"SHACL could not run: {e}"[:500]]}
    rep.check(
        1,
        "SHACL (seeded sample: 1,500 payments + all entities; key minCounts run on the whole graph as guards)",
        sh["ok"],
        violations=sh["violations"],
        results=sh["results"][:20],
    )

    # build temp store (exact files that will be loaded)
    try:
        store = TempStore(tmp / "tdb", nts + ttls)
    except subprocess.CalledProcessError as e:
        rep.check(1, "bulk load into a temporary TDB2", False, error=(e.stderr or e.stdout or "")[-2000:])
        rep.save(a.run_dir)
        man.set_tests(
            {"validation_passed": False, "steps": {k: s["status"] for k, s in rep.data["steps"].items()}}
        )
        man.save()
        shutil.rmtree(tmp, ignore_errors=True)
        print("FAILED: the output does not bulk-load; nothing else was checked")
        return EXIT_FAILED
    rep.check(
        1, "bulk load into a temporary TDB2", True, seconds=store.load_seconds, query_engine=store.engine
    )
    comp: list = []
    try:
        vx = vocabulary_explicit(store, HERE / "ontology.ttl")
        rep.check(
            1,
            "every data predicate / class declared (explicit term list, rdflib-parsed ontology)",
            vx["ok"],
            **vx,
        )

        # 2 identifiers (format sanity; external truth is checked in steps 3-4)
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
        bad_dates = {
            x["r"]
            for x in store.select(
                PFX
                + """SELECT ?r WHERE { ?p op:programYear ?y ; core:sourceRecordId ?r .
                OPTIONAL { ?p op:paymentDate ?d } FILTER(!BOUND(?d) || YEAR(?d) != xsd:integer(STR(?y))) }"""
            )[0]
        }
        rep.check(
            2,
            "payment date parses and falls in its program year (except the listed CMS errors)",
            bad_dates <= set(KNOWN_BAD_DATES),
            unexpected=sorted(bad_dates - set(KNOWN_BAD_DATES))[:20],
            known=sorted(bad_dates & set(KNOWN_BAD_DATES)),
        )
        metrics["pdi_status_by_transform"] = {
            k[4:]: n for k, n in stats["counts"].items() if k.startswith("pdi_")
        }

        # 3 reconciliation against an independent raw scan (stdlib csv)
        raw = RS.scan(research)
        # D24 (b) restated: company words (first word of a manufacturer / GPO name) are never '[PI]'
        company_names = set(raw["manufacturer_names"]) - {""}  # the device rows' paying companies
        company_stop = T.company_words(company_names)
        # D24 (c) restated: what a listed surname may still be in a study name as (teaching hospitals:
        # profile names and cities, plus the device rows' hospital names)
        th_names = set(raw["hospital_names"])
        for e in info:
            if e["key"] == "teaching-hospital-profile":
                with open(a.raw_dir / e["file"], encoding="utf-8-sig", newline="") as fh:
                    for r_ in csv.DictReader(fh):
                        th_names.update((r_.get("Teaching_Hospital_NAME"), r_.get("Teaching_Hospital_CITY")))
        name_stop = T.name_stop_words(company_names, th_names - {None})
        rep.check(
            3,
            "device-type column values are all known (a new CMS value must be classified first)",
            not raw["unknown_type_values"] and raw["unparseable_amounts"] == 0,
            values=raw["type_values"],
            unknown=raw["unknown_type_values"],
            unparseable_amounts=raw["unparseable_amounts"],
        )
        g_rows, g_usd = {}, {}
        for x in store.select(
            PFX
            + """SELECT ?y (COUNT(DISTINCT ?p) AS ?rows) (SUM(?a) AS ?usd) WHERE {
            ?p a op:ResearchPayment ; op:programYear ?y ; op:amountUSD ?a } GROUP BY ?y"""
        )[0]:
            g_rows[x["y"]] = int(x["rows"])
            g_usd[x["y"]] = Decimal(x["usd"])
        g_men = {
            x["y"]: int(x["n"])
            for x in store.select(
                PFX
                + "SELECT ?y (COUNT(?m) AS ?n) WHERE { ?p op:programYear ?y ; op:mentionsDevice ?m } GROUP BY ?y"
            )[0]
        }
        exp, act = {}, {}
        for y, py in raw["per_year"].items():
            exp[f"rows_{y}"], act[f"rows_{y}"] = py["rows"], g_rows.get(y)
            exp[f"mentions_{y}"], act[f"mentions_{y}"] = py["mentions"], g_men.get(y)
            exp[f"usd_cents_{y}"] = int(Decimal(py["usd"]) * 100)
            act[f"usd_cents_{y}"] = int(g_usd.get(y, Decimal(0)) * 100)
        rec = reconcile(exp, act)
        rep.check(
            3,
            "independent raw recount (stdlib csv) == SPARQL (rows, mentions, dollars per year)",
            rec["ok"],
            rows=rec["rows"],
        )
        live = None
        try:
            live = cms_live_device_rows(info)
        except Exception as e:  # noqa: BLE001
            rep.check(3, "device rows per year == CMS datastore API count (live)", False, error=str(e)[:300])
        if live is None and OFFLINE:
            _offline_skip(rep, 3, "device rows per year == CMS datastore API count (live)")
        elif live is not None:
            rl = reconcile(
                {f"rows_{y}": n for y, n in live.items()}, {f"rows_{y}": g_rows.get(y) for y in live}
            )
            rep.check(
                3,
                "device rows per year == CMS datastore API count (live)",
                rl["ok"],
                rows=rl["rows"],
                **({"drill_override": CMS_LIVE_OVERRIDE} if CMS_LIVE_OVERRIDE else {}),
            )
        tr = {f"rows_{y}": stats["device_rows"][y] for y in stats["device_rows"]}
        tr.update({f"usd_cents_{y}": int(Decimal(stats["usd"][y]) * 100) for y in stats["usd"]})
        rec2 = reconcile(tr, {k: exp.get(k) for k in tr})
        rep.check(3, "transform staging == independent raw recount", rec2["ok"], rows=rec2["rows"])
        cnt = lambda q: store.count(PFX + q)  # noqa: E731
        g_hids = {
            (x["c"], x["i"])
            for x in store.select(
                PFX
                + "SELECT ?c ?i WHERE { ?h a op:TeachingHospital ; op:ccn ?c ; op:cmsTeachingHospitalId ?i }"
            )[0]
        }
        rec3 = reconcile(
            {
                "preclinical_rows": sum(py["preclinical"] for py in raw["per_year"].values()),
                "manufacturers (distinct CMS ids)": len(raw["manufacturers"]),
                "teaching_hospitals (distinct CCNs)": len(raw["ccns"]),
                "teaching hospital (CCN, CMS id) pairs": len(raw["hospital_ids"]),
                "studies with an NCT": len(raw["ncts"]),
                "distinct usable lookup ids": len(raw["usable_lookup_ids"]),
                "products keyed by DI": len(raw["usable_lookup_ids"]),
            },
            {
                "preclinical_rows": cnt("SELECT (COUNT(*) AS ?n) WHERE { ?p op:preclinicalResearch true }"),
                "manufacturers (distinct CMS ids)": cnt(
                    "SELECT (COUNT(DISTINCT ?i) AS ?n) WHERE { ?s a op:Manufacturer ; op:cmsManufacturerId ?i }"
                ),
                "teaching_hospitals (distinct CCNs)": cnt(
                    "SELECT (COUNT(DISTINCT ?c) AS ?n) WHERE { ?s a op:TeachingHospital ; op:ccn ?c }"
                ),
                "teaching hospital (CCN, CMS id) pairs": len(g_hids),
                "studies with an NCT": cnt(
                    "SELECT (COUNT(DISTINCT ?n_) AS ?n) WHERE { ?s a op:Study ; op:nctId ?n_ }"
                ),
                "distinct usable lookup ids": len(dis),
                "products keyed by DI": cnt(
                    "SELECT (COUNT(*) AS ?n) WHERE { ?s a op:Product ; op:normalizedDI ?d }"
                ),
            },
        )
        rep.check(
            3,
            "entities recounted from the raw CSVs (manufacturers, hospitals + every CMS id, NCT studies, DIs)",
            rec3["ok"] and g_hids == raw["hospital_ids"],
            rows=rec3["rows"],
            hospital_id_pairs_missing_in_graph=len(raw["hospital_ids"] - g_hids),
            hospital_id_pairs_not_in_raw=len(g_hids - raw["hospital_ids"]),
        )
        rec3b = reconcile(
            {"studies": stats["studies"], "products": stats["products"]},
            {
                "studies": cnt("SELECT (COUNT(*) AS ?n) WHERE { ?s a op:Study }"),
                "products": cnt("SELECT (COUNT(*) AS ?n) WHERE { ?s a op:Product }"),
            },
        )
        rep.check(
            3,
            "name-keyed studies / products: graph == transform count (rules checked per record by the trace)",
            rec3b["ok"],
            rows=rec3b["rows"],
        )
        g_status = {
            x["s"]: int(x["n"])
            for x in store.select(
                PFX
                + "SELECT ?s (COUNT(*) AS ?n) WHERE { ?m a op:DeviceMention ; op:pdiStatus ?s } GROUP BY ?s"
            )[0]
        }
        rec4 = reconcile(
            {
                **{f"pdi_{k}": n for k, n in sorted(raw["pdi_status"].items())},
                "multi_device_payments": raw["multi_device_rows"],
                "mentions_without_product": raw["mentions_without_product"],
            },
            {
                **{f"pdi_{k}": g_status.get(k, 0) for k in sorted(raw["pdi_status"])},
                "multi_device_payments": cnt(
                    "SELECT (COUNT(*) AS ?n) WHERE { ?p op:deviceMentionCount ?k FILTER(?k >= 2) }"
                ),
                "mentions_without_product": cnt(
                    "SELECT (COUNT(*) AS ?n) WHERE { ?m a op:DeviceMention FILTER NOT EXISTS { ?m op:ofProduct ?x } }"
                ),
            },
        )
        extra = sorted(set(g_status) - set(raw["pdi_status"]))
        rep.check(
            3,
            "every mention's PDI status, multi-device payments, product-less mentions == independent recount",
            rec4["ok"] and not extra,
            rows=rec4["rows"],
            statuses_only_in_graph=extra,
        )
        trace = T.run_trace(research, store.bindings, n=TRACE_N, company_names=company_names)
        rep.check(
            3,
            f"record-level trace: {TRACE_N} seeded raw rows (year x PDI status) field by field",
            trace["ok"],
            **{k: x for k, x in trace.items() if k != "ok"},
        )
        if a.prev_run_id and (prev_dir / "raw_stats.json").exists():
            before = json.loads((prev_dir / "raw_stats.json").read_text())["device_rows"]
            now_rows = {y: py["rows"] for y, py in raw["per_year"].items()}
            delta = {
                y: round((now_rows[y] - before[y]) / max(before[y], 1), 4) for y in now_rows if y in before
            }
            gone = sorted(set(before) - set(now_rows))
            rep.check(
                3,
                f"device rows per year within {MAX_YEAR_DELTA:.0%} of the last good run (truncation guard)",
                not gone and all(abs(d) <= MAX_YEAR_DELTA for d in delta.values()),
                previous_run=a.prev_run_id,
                relative_change=delta,
                years_missing_now=gone,
                new_years=sorted(set(now_rows) - set(before)),
            )
        else:
            rep.check(
                3, "device rows per year vs the last good run", None, required=False, note="no previous run"
            )

        # 4 connections
        di_total = cnt("SELECT (COUNT(DISTINCT ?d) AS ?n) WHERE { ?s op:normalizedDI ?d }")
        di_linked = cnt(
            "SELECT (COUNT(DISTINCT ?d) AS ?n) WHERE { ?s op:normalizedDI ?d ; op:udiIdentifier ?u }"
        )
        men_with_di = cnt("SELECT (COUNT(*) AS ?n) WHERE { ?m a op:DeviceMention ; op:normalizedDI ?d }")
        men_linked = cnt(
            "SELECT (COUNT(DISTINCT ?m) AS ?n) WHERE { ?m a op:DeviceMention ; op:udiIdentifier ?u }"
        )
        all_men = sum(py["mentions"] for py in raw["per_year"].values())
        rate_ids, rate_men = di_linked / max(di_total, 1), men_linked / max(men_with_di, 1)
        rep.check(
            4,
            f"PDI -> GUDID resolution by SPARQL (distinct DIs >= {MIN_RESOLUTION:.1%}, usable mentions >= {MIN_MENTION_RESOLUTION:.1%})",
            rate_ids >= MIN_RESOLUTION and rate_men >= MIN_MENTION_RESOLUTION,
            distinct_dis=di_total,
            distinct_dis_linked=di_linked,
            rate=round(rate_ids, 4),
            mentions_with_usable_pdi=men_with_di,
            mentions_linked=men_linked,
            mention_rate_of_usable=round(rate_men, 4),
            mention_rate_of_all_device_mentions=round(men_linked / max(all_men, 1), 4),
        )
        pc_n = cnt("SELECT (COUNT(DISTINCT ?pc) AS ?n) WHERE { ?l a op:ProductCodeLink ; op:linkObject ?pc }")
        pay_pc = cnt(
            """SELECT (COUNT(DISTINCT ?p) AS ?n) WHERE { ?p op:mentionsDevice/op:ofProduct ?x .
            ?l op:linkSubject ?x ; a op:ProductCodeLink }"""
        )
        n_pay = sum(py["rows"] for py in raw["per_year"].values())
        rep.check(
            4,
            f"payments reaching an FDA product code via GUDID >= {MIN_PAYMENTS_WITH_CODE:.0%}",
            pay_pc / max(n_pay, 1) >= MIN_PAYMENTS_WITH_CODE,
            product_codes=pc_n,
            payments_with_code=pay_pc,
            payments=n_pay,
            rate=round(pay_pc / max(n_pay, 1), 4),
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
            and len(cy_rows) == len(cy_codes) * len(raw["per_year"])
            and cy_years == set(raw["per_year"]),
            rows=len(cy_rows),
            codes=len(cy_codes),
            product_codes_in_graph=pc_n,
            years=sorted(cy_years),
        )
        # every row, every column, from one grouped query over distinct (code, payment) pairs
        g_cy = {
            (x["code"], x["y"]): (int(x["n"]), Decimal(x["total"]), int(x["st"]), int(x["mf"]))
            for x in store.select(
                PFX
                + """SELECT ?code ?y (COUNT(?p) AS ?n) (SUM(?usd) AS ?total) (COUNT(DISTINCT ?study) AS ?st)
                (COUNT(DISTINCT ?m) AS ?mf) WHERE {
                { SELECT DISTINCT ?code ?p WHERE { ?l a op:ProductCodeLink ; op:productCode ?code ;
                  op:linkSubject ?prod . ?p op:mentionsDevice/op:ofProduct ?prod } }
                ?p op:programYear ?y ; op:amountUSD ?usd ; op:paidBy ?m . OPTIONAL { ?p op:forStudy ?study } }
                GROUP BY ?code ?y"""
            )[0]
        }
        cy_bad = []
        for r_ in cy_rows:
            want = g_cy.get((r_["product_code"], r_["year"]), (0, Decimal(0), 0, 0))
            got = (
                int(r_["payments"]),
                Decimal(r_["amount_usd"]),
                int(r_["studies"]),
                int(r_["manufacturers"]),
            )
            if got != want:
                cy_bad.append(
                    {
                        "row": f"{r_['product_code']}/{r_['year']}",
                        "csv": list(map(str, got)),
                        "graph": list(map(str, want)),
                    }
                )
        missing_rows = sorted(
            f"{c}/{y}" for c, y in set(g_cy) - {(r_["product_code"], r_["year"]) for r_ in cy_rows}
        )
        usd_with_code = store.select(
            PFX
            + """SELECT (SUM(?usd) AS ?t) WHERE { { SELECT DISTINCT ?p ?usd WHERE { ?l a op:ProductCodeLink ;
            op:linkSubject ?prod . ?p op:mentionsDevice/op:ofProduct ?prod ; op:amountUSD ?usd } } }"""
        )[0]
        usd_with_code = Decimal(usd_with_code[0].get("t", "0")) if usd_with_code else Decimal(0)
        sum_over_codes = sum((t_[1] for t_ in g_cy.values()), Decimal(0))
        rep.check(
            4,
            "category_year.csv == SPARQL on every row (payments, dollars, studies, manufacturers; no dollar splitting)",
            bool(cy_rows) and not cy_bad and not missing_rows,
            rows_checked=len(cy_rows),
            mismatched_rows=len(cy_bad),
            examples=cy_bad[:10],
            graph_rows_missing_from_csv=missing_rows[:10],
            usd_payments_reaching_a_code=str(usd_with_code),
            usd_summed_over_codes=str(sum_over_codes),
            double_count_factor=round(float(sum_over_codes / usd_with_code), 4) if usd_with_code else None,
        )
        n_nct = len(raw["ncts"])
        ct_in = cnt("SELECT (COUNT(*) AS ?n) WHERE { ?s op:nctId ?x ; op:clinicalTrialsStudy ?t }")
        pub_links = cnt("SELECT (COUNT(*) AS ?n) WHERE { ?l a op:PublicationLink }")
        unchecked = stats.get("distinct_ncts_unchecked")
        rep.check(
            4,
            f"NCT -> clinical-trials-kg (exact) >= {MIN_NCT_IN_CT:.0%}, and every NCT was actually checked",
            ct_in / max(n_nct, 1) >= MIN_NCT_IN_CT and unchecked == 0,
            distinct_ncts=n_nct,
            in_clinical_trials_kg=ct_in,
            rate=round(ct_in / max(n_nct, 1), 4),
            ncts_not_checked_endpoint_down=unchecked,
            publication_links=pub_links,
        )
        prev_val = prev_dir / "validation.json"
        prev_pub = None
        if a.prev_run_id and prev_val.exists():
            for st_ in json.loads(prev_val.read_text())["steps"].values():
                for c in st_["checks"]:
                    if c["name"].startswith("NCT -> clinical-trials-kg") and "publication_links" in c:
                        prev_pub = c["publication_links"]
        if prev_pub is None and a.prev_run_id and (prev_dir / "raw_stats.json").exists():
            prev_pub = (
                json.loads((prev_dir / "raw_stats.json").read_text())
                .get("counts", {})
                .get("publication_links")
            )
        if prev_pub:
            rep.check(
                4,
                f"publication links >= {MIN_PUBLICATION_LINKS_VS_PREVIOUS:.0%} of the last good run",
                pub_links >= MIN_PUBLICATION_LINKS_VS_PREVIOUS * prev_pub,
                now=pub_links,
                previous=prev_pub,
            )
        else:
            rep.check(
                4, "publication links vs the last good run", None, required=False, note="no previous run"
            )
        # every UDI link and every ProductCodeLink re-verified on FRINK (independent of the transform cache)
        udis = sorted(
            {x["u"] for x in store.select(PFX + "SELECT DISTINCT ?u WHERE { ?s op:udiIdentifier ?u }")[0]}
        )
        frink, frink_error = None, None
        try:
            frink = frink_codes(udis)
        except Exception as e:  # noqa: BLE001  FRINK unreachable: fail (OP_VALIDATE_OFFLINE=1 to skip knowingly)
            frink_error = str(e)[:500]
        if frink_error:
            rep.check(4, "UDI links exist on FRINK (no dangling device links)", False, error=frink_error)
            rep.check(4, "every ProductCodeLink re-derived from FRINK", False, error="FRINK unreachable")
        elif frink is None:
            _offline_skip(rep, 4, "UDI links exist on FRINK (no dangling device links)")
            _offline_skip(rep, 4, "every ProductCodeLink re-derived from FRINK")
        else:
            missing = [u for u in udis if u not in frink]
            rep.check(
                4,
                "UDI links exist on FRINK (no dangling device links)",
                bool(udis) and not missing,
                checked=len(udis),
                missing=len(missing),
                examples=missing[:10],
            )
            graph_codes: dict[str, set] = {}
            prod_udis: dict[str, set] = {}
            for x in store.select(
                PFX
                + """SELECT ?p ?u ?c WHERE { ?p a op:Product ; op:udiIdentifier ?u .
                OPTIONAL { ?l a op:ProductCodeLink ; op:linkSubject ?p ; op:productCode ?c } }"""
            )[0]:
                prod_udis.setdefault(x["p"], set()).add(x["u"])
                graph_codes.setdefault(x["p"], set())
                if x.get("c"):
                    graph_codes[x["p"]].add(x["c"])
            want = {p_: {c for u in us for c in frink.get(u, ())} for p_, us in prod_udis.items()}
            wrong = sorted(p_ for p_ in want if want[p_] != graph_codes.get(p_, set()))
            rep.check(
                4,
                "every ProductCodeLink re-derived from FRINK (no missing, extra or wrong product codes)",
                bool(want) and not wrong,
                products_with_di=len(want),
                links_in_graph=sum(len(c) for c in graph_codes.values()),
                links_expected_from_frink=sum(len(c) for c in want.values()),
                products_multi_code=sum(1 for c in want.values() if len(c) > 1),
                mismatched_products=len(wrong),
                examples=[
                    {"product": p_, "graph": sorted(graph_codes.get(p_, ())), "frink": sorted(want[p_])}
                    for p_ in wrong[:5]
                ],
            )
        guards = v.run_guard_queries(GUARDS, store.count)
        rep.check(4, "guard queries (all must be 0)", guards["ok"], **guards)
        priv = PS.scan(nts, raw, stop=company_stop, name_stop=name_stop)
        rep.check(
            4,
            "whole-graph personal-data scan: no raw NPI token, recipient / PI full name or street address in any literal",
            all(h["count"] == 0 for h in priv["hits"].values()),
            **{
                k: x
                for k, x in priv.items()
                if k
                not in (
                    "ok",
                    "own_row_names",
                    "own_row_surnames_in_study_names",
                    "redacted_unredacted_study_name_pairs",
                    "any_listed_surname_in_study_names",
                    "name_keyed_studies_merging_names",
                )
            },
        )
        rep.check(
            4,
            "no study / product / mention text names its own payment's recipient or PIs (D24 redaction)",
            priv["own_row_names"]["count"] == 0 and priv["own_row_names"]["payments_checked"] > 0,
            **priv["own_row_names"],
            redacted_rows_by_transform=stats.get("rows_study_name_redacted"),
            redacted_mentions_by_transform=stats.get("mentions_name_redacted"),
        )
        rep.check(
            4,
            "no study name keeps a surname of its own payment's recipient or PIs: plain substring of every surname word of 4+ letters and any word one edit away from one of 5+ letters, independent of the transform, no stop list; explained hits listed by key (D24: '[PI]')",
            priv["own_row_surnames_in_study_names"]["count"] == 0
            and priv["own_row_surnames_in_study_names"]["study_texts_checked"] > 0,
            **priv["own_row_surnames_in_study_names"],
            surname_rows_by_transform=stats.get("rows_study_surname_redacted"),
        )
        rep.check(
            4,
            "no study name with '[PI]' / '[investigator]' has a twin that shows the redacted surname (D24 (b))",
            priv["redacted_unredacted_study_name_pairs"]["count"] == 0
            and priv["redacted_unredacted_study_name_pairs"]["study_names_checked"] > 0,
            **priv["redacted_unredacted_study_name_pairs"],
            first_name_rows_by_transform=stats.get("rows_study_first_name_redacted"),
        )
        rep.check(
            4,
            "no study name keeps a word that is any listed recipient / PI surname written like a name, stop words aside (D24 (c)), nor a full name before 'MD' / 'PhD' / 'RN' / 'DO', after 'Dr.' or a role label ('Professional ='), or on the hand-kept list by hash (sixth / seventh checks)",
            priv["any_listed_surname_in_study_names"]["count"] == 0
            and priv["any_listed_surname_in_study_names"]["study_names_checked"] > 0
            and priv["any_listed_surname_in_study_names"]["surname_words"] > 0,
            **priv["any_listed_surname_in_study_names"],
            rows_by_transform=stats.get("rows_study_any_listed_surname_redacted"),
            words_by_transform=stats.get("words_study_any_listed_surname_redacted"),
        )
        rep.check(
            4,
            "no name-keyed study node combines payments whose original study names differ beyond case, spacing or punctuation (D28)",
            priv["name_keyed_studies_merging_names"]["count"] == 0
            and priv["name_keyed_studies_merging_names"]["payments_checked"] > 0,
            **priv["name_keyed_studies_merging_names"],
        )
        quarantined = set(stats.get("quarantined_pdis", [])) - {""}
        q_as_di = cnt(
            """SELECT (COUNT(*) AS ?n) WHERE { ?m op:reportedPDI ?r ; op:pdiStatus ?s .
            FILTER(?s IN ("excel_mangled","bad_check_digit","invalid")) ?m op:normalizedDI ?d }"""
        )
        rep.check(
            4,
            "quarantined PDIs only kept verbatim, never as identifiers",
            q_as_di == 0,
            quarantined_distinct=len(quarantined),
            reported_pdi_occurrences=reported_pdi_matching(nts, quarantined),
            used_as_identifier=q_as_di,
        )

        # 5 human spot check: filled by the team (eval/review/open_payments.csv + score_open_payments.py)
        rep.check(5, "human spot-check sheet", None, required=False, sheet="eval/review/open_payments.csv")
        # 6 competency queries (gating)
        comp = run_competency(store, rep, a.raw_dir)
    finally:
        store.close()

    rep.interpret(
        [
            "every output file parses (riot), a seeded sample meets the SHACL shapes and the key required properties hold on the whole graph;",
            "rows, device mentions and dollars per program year equal an independent stdlib-csv recount of the CMS files and the CMS API's own live count;",
            f"{TRACE_N} seeded raw rows (year x PDI status) match the graph field by field;",
            "every device link points at a UDI identifier that exists on FRINK and every product-code link is re-derived from FRINK; quarantined PDIs are never identifiers;",
            "no raw NPI, street address or recipient / PI full name occurs in any literal, and no free text names its own payment's recipient or PIs;",
            "no study name keeps a listed recipient / PI surname written like a name (stop words aside), and no name-keyed study node merges studies with different original names;",
            "category_year.csv equals SPARQL on every row and column; the competency queries return the values computed from the raw CSVs.",
        ],
        [
            "whether manufacturers reported the right device or amount to CMS (we mirror CMS; the human spot-check compares graph vs CMS website only);",
            "how a payment naming several devices was split between them (CMS gives one total; per-device / per-code sums double count);",
            "anything about payments whose devices have no usable PDI (about a quarter of device mentions) beyond name and category;",
            "names of people other than the row's recipient / PIs written into free text (only names CMS lists in some device row are scanned for);",
            "whether a kept stop word (company, hospital / city or English word) is in fact someone's surname in that study name;",
            "causation: research money for a product code does not imply safety, quality or clinical benefit;",
            "whether a ClinicalTrials.gov registered reference reports the device's results (BACKGROUND references often do not).",
        ],
    )
    rep.data["metrics"] = metrics
    rep.data["timing_seconds"] = {
        "total": round(time.monotonic() - t_start, 1),
        "tdb_load": store.load_seconds,
        "query_engine": store.engine,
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
        json.dumps({"skips_not_allowed": rep.required_skips()}),
    )
    return EXIT_OK if rep.passed else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
