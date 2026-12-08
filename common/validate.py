"""Shared helpers for the validation ladder (spec §8) and ``validation.json``.

Each source's ``validate.py`` builds a ``ValidationReport``, calls the helpers below for each step it can
automate, and saves. ``scripts/run.sh`` loads into :3040 only when ``report.passed`` is true.

Steps: 0 eda · 1 format (riot, SHACL, vocabulary) · 2 identifiers · 3 reconciliation · 4 connections
(+ guard queries) · 5 human spot-check (Wilson CI) · 6 competency queries.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from common.manifest import utc_now_iso, write_json_atomic

STEPS = {
    0: "eda",
    1: "format",
    2: "identifiers",
    3: "reconciliation",
    4: "connections",
    5: "human_spot_check",
    6: "competency_queries",
}
STATUSES = ("pass", "fail", "warn", "skip", "pending")
JENA_HOME = Path(os.environ.get("JENA_HOME", "/srv/medical-device-kg/tools/apache-jena-5.2.0"))

RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
# Vocabularies we may use without declaring the terms ourselves.
KNOWN_EXTERNAL = (
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "http://www.w3.org/2000/01/rdf-schema#",
    "http://www.w3.org/2001/XMLSchema#",
    "http://www.w3.org/2002/07/owl#",
    "http://www.w3.org/2004/02/skos/core#",
    "http://purl.org/dc/terms/",
    "http://www.w3.org/ns/prov#",
    "http://www.w3.org/ns/dcat#",
    "http://rdfs.org/ns/void#",
    "https://schema.org/",
    "https://bmedesign.org/core/ns/",
    "https://bmedesign.org/medical-device-kg/ns/",
)
_NT_LINE = re.compile(r"^<([^>]*)>\s+<([^>]*)>\s+(.*?)\s*\.\s*$")


# --- report ----------------------------------------------------------------------------------
class ValidationReport:
    """``validation.json``: per-step status, checks, and the honest 'tells us / does not tell us'."""

    def __init__(self, source: str, run_id: str):
        self.data: dict[str, Any] = {
            "source": source,
            "run_id": run_id,
            "created_at": utc_now_iso(),
            "steps": {name: {"step": n, "status": "pending", "checks": []} for n, name in STEPS.items()},
            "tells_us": [],
            "does_not_tell_us": [],
        }

    def check(
        self, step: int | str, name: str, ok: bool | None, /, required: bool = True, **details: Any
    ) -> bool:
        """Record one check. ok=None means skipped. A failed required check fails the step."""
        key = STEPS[step] if isinstance(step, int) else step
        status = "skip" if ok is None else ("pass" if ok else ("fail" if required else "warn"))
        details = {k: val for k, val in details.items() if k not in ("name", "status", "required", "ok")}
        self.data["steps"][key]["checks"].append(
            {"name": name, "status": status, "required": required, **details}
        )
        self._rollup(key)
        return bool(ok)

    def set_step(self, step: int | str, status: str, note: str | None = None) -> None:
        key = STEPS[step] if isinstance(step, int) else step
        if status not in STATUSES:
            raise ValueError(status)
        self.data["steps"][key]["status"] = status
        if note:
            self.data["steps"][key]["note"] = note

    def _rollup(self, key: str) -> None:
        sts = [c["status"] for c in self.data["steps"][key]["checks"]]
        if "fail" in sts:
            s = "fail"
        elif "warn" in sts:
            s = "warn"
        elif sts and all(x == "skip" for x in sts):
            s = "skip"
        else:
            s = "pass"
        self.data["steps"][key]["status"] = s

    def interpret(self, tells_us: Iterable[str] = (), does_not_tell_us: Iterable[str] = ()) -> None:
        self.data["tells_us"].extend(tells_us)
        self.data["does_not_tell_us"].extend(does_not_tell_us)

    @property
    def passed(self) -> bool:
        """Gate for loading: no step failed, and steps 1–4 (automatable) are not pending."""
        steps = self.data["steps"]
        if any(s["status"] == "fail" for s in steps.values()):
            return False
        return all(steps[STEPS[n]]["status"] in ("pass", "warn", "skip") for n in (1, 2, 3, 4))

    def save(self, run_dir: str | os.PathLike) -> Path:
        self.data["passed"] = self.passed
        self.data["saved_at"] = utc_now_iso()
        return write_json_atomic(Path(run_dir) / "validation.json", self.data)


# --- step 1: format --------------------------------------------------------------------------
def jena_tool(name: str) -> str | None:
    """Path of a Jena CLI tool (riot, shacl): $JENA_HOME/bin first, then PATH."""
    cand = JENA_HOME / "bin" / name
    if cand.exists():
        return str(cand)
    return shutil.which(name)


def riot_validate(files: Iterable[str | os.PathLike], timeout: int = 3600) -> dict:
    """``riot --validate`` each file. Returns {ok, files, errors}; ok=None if riot is unavailable."""
    riot = jena_tool("riot")
    files = [str(f) for f in files]
    if not riot:
        return {"ok": None, "files": len(files), "errors": ["riot not found (set JENA_HOME)"]}
    env = {**os.environ, "JVM_ARGS": os.environ.get("DRKG_JVM_ARGS", "-Xmx4g")}
    errors = []
    for f in files:
        r = subprocess.run([riot, "--validate", f], capture_output=True, text=True, timeout=timeout, env=env)
        if r.returncode != 0 or "ERROR" in r.stderr:
            errors.append({"file": f, "stderr": r.stderr[-2000:]})
    return {"ok": not errors, "files": len(files), "errors": errors}


def shacl_validate(
    data_files: Iterable[str | os.PathLike],
    shapes: str | os.PathLike,
    ontology: str | os.PathLike | None = None,
    max_results: int = 50,
) -> dict:
    """SHACL with pyshacl (use on samples or small graphs; for multi-GB outputs validate a sample or
    use Jena ``shacl validate`` on the VM). Returns {ok, violations, results:[..]}."""
    from pyshacl import validate as pyshacl_validate
    from rdflib import Graph

    data = Graph()
    for f in data_files:
        data.parse(str(f), format="nt" if str(f).endswith(".nt") else None)
    sg = Graph().parse(str(shapes))
    og = Graph().parse(str(ontology)) if ontology else None
    conforms, results_graph, _ = pyshacl_validate(
        data, shacl_graph=sg, ont_graph=og, inference="none", advanced=True, allow_warnings=True
    )
    q = """PREFIX sh: <http://www.w3.org/ns/shacl#>
    SELECT ?focus ?path ?msg ?sev WHERE { ?r a sh:ValidationResult ; sh:focusNode ?focus ;
      sh:resultSeverity ?sev . OPTIONAL { ?r sh:resultPath ?path } OPTIONAL { ?r sh:resultMessage ?msg } }"""
    rows = list(results_graph.query(q))
    violations = [r for r in rows if str(r.sev).endswith("Violation")]
    return {
        "ok": bool(conforms) or not violations,
        "violations": len(violations),
        "results": [
            {
                "focus": str(r.focus),
                "path": str(r.path) if r.path else None,
                "message": str(r.msg) if r.msg else None,
                "severity": str(r.sev).rsplit("#", 1)[-1],
            }
            for r in rows[:max_results]
        ],
    }


def scan_nt(files: Iterable[str | os.PathLike]) -> dict:
    """One pass over N-Triples: predicate counts, class counts, triple count, subjects."""
    preds: Counter[str] = Counter()
    classes: Counter[str] = Counter()
    n = 0
    for f in files:
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                m = _NT_LINE.match(line)
                if not m:
                    continue
                n += 1
                s, p, o = m.groups()
                preds[p] += 1
                if p == RDF_TYPE and o.startswith("<"):
                    classes[o[1:-1]] += 1
    return {"triples": n, "predicates": preds, "classes": classes}


def declared_terms(ontology_files: Iterable[str | os.PathLike]) -> set[str]:
    """IRIs declared as rdfs:Class / owl:Class / rdf:Property / owl:*Property in the ontology files."""
    from rdflib import Graph
    from rdflib.namespace import OWL, RDF, RDFS

    g = Graph()
    for f in ontology_files:
        g.parse(str(f))
    kinds = {
        RDFS.Class,
        OWL.Class,
        RDF.Property,
        OWL.ObjectProperty,
        OWL.DatatypeProperty,
        OWL.AnnotationProperty,
    }
    return {str(s) for k in kinds for s in g.subjects(RDF.type, k)}


def vocabulary_check(
    files: Iterable[str | os.PathLike],
    ontology_files: Iterable[str | os.PathLike],
    known_external: Iterable[str] = KNOWN_EXTERNAL,
) -> dict:
    """Every predicate and class used is declared in our ontology or comes from a known vocabulary."""
    scan = scan_nt(files)
    declared = declared_terms(ontology_files)
    ext = tuple(known_external)
    used = set(scan["predicates"]) | set(scan["classes"])
    undeclared = sorted(t for t in used if t not in declared and not t.startswith(ext))
    return {
        "ok": not undeclared,
        "undeclared": undeclared,
        "triples": scan["triples"],
        "predicates": len(scan["predicates"]),
        "classes": len(scan["classes"]),
    }


# --- step 2: identifiers ---------------------------------------------------------------------
def id_validity(
    values: Iterable[str | None], is_valid: Callable[[str], bool], max_examples: int = 10
) -> dict:
    """Share of non-empty values passing ``is_valid`` (e.g. common.ids.is_valid_gtin)."""
    total = valid = empty = 0
    bad: list[str] = []
    for v in values:
        if v is None or str(v).strip() == "":
            empty += 1
            continue
        total += 1
        if is_valid(str(v)):
            valid += 1
        elif len(bad) < max_examples:
            bad.append(str(v))
    return {
        "checked": total,
        "valid": valid,
        "invalid": total - valid,
        "empty": empty,
        "valid_rate": (valid / total) if total else None,
        "invalid_examples": bad,
    }


# --- step 3: reconciliation ------------------------------------------------------------------
def reconcile(
    expected: dict[str, float], actual: dict[str, float], rel_tol: float = 0.0, abs_tol: float = 0.0
) -> dict:
    """Compare raw-side numbers (rows, sums) with graph-side SPARQL numbers. Exact by default."""
    rows = []
    for k in sorted(set(expected) | set(actual)):
        e, a = expected.get(k), actual.get(k)
        ok = (
            e is not None
            and a is not None
            and math.isclose(float(e), float(a), rel_tol=rel_tol, abs_tol=abs_tol)
        )
        rows.append({"metric": k, "expected": e, "actual": a, "ok": ok})
    return {"ok": all(r["ok"] for r in rows), "rows": rows}


# --- step 4: connections + guards ------------------------------------------------------------
def resolution_rate(keys: Iterable[str], resolves: Callable[[list[str]], set[str]], batch: int = 200) -> dict:
    """Share of distinct join keys found in the target KG; ``resolves(batch)`` returns the found subset
    (e.g. a FRINK VALUES query)."""
    distinct = sorted({k for k in keys if k})
    found: set[str] = set()
    for i in range(0, len(distinct), batch):
        found |= set(resolves(distinct[i : i + batch]))
    return {
        "distinct": len(distinct),
        "resolved": len(found),
        "rate": (len(found) / len(distinct)) if distinct else None,
        "unresolved_examples": [k for k in distinct if k not in found][:20],
    }


def run_guard_queries(guards: dict[str, str], count: Callable[[str], int]) -> dict:
    """Each guard query must return 0 (dangling links, orphans, personal data, e-mails ...).
    ``count`` runs a query and returns an int (e.g. SparqlClient.count or an rdflib-based function)."""
    results = {name: count(q) for name, q in guards.items()}
    return {"ok": all(v == 0 for v in results.values()), "results": results}


EMAIL_GUARD = """SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o . FILTER(isLiteral(?o) &&
  REGEX(STR(?o), "[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\\\\.[A-Za-z0-9-]+)*\\\\.[A-Za-z]{2,}")) }"""
MULTI_LABEL_GUARD = """PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT (COUNT(*) AS ?n) WHERE { { SELECT ?s WHERE { ?s rdfs:label ?l } GROUP BY ?s HAVING (COUNT(?l) > 1) } }"""
BLANK_NODE_GUARD = "SELECT (COUNT(*) AS ?n) WHERE { { ?s ?p ?o FILTER(isBlank(?s)) } UNION { ?s ?p ?o FILTER(isBlank(?o)) } }"
STANDARD_GUARDS = {
    "email_literals": EMAIL_GUARD,
    "multiple_labels": MULTI_LABEL_GUARD,
    "blank_nodes": BLANK_NODE_GUARD,
}


# --- step 5: human spot-check ----------------------------------------------------------------
def wilson_ci(successes: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Wilson score interval for a proportion (default 95%). n=0 -> (0.0, 1.0)."""
    if n <= 0:
        return (0.0, 1.0)
    if not 0 <= successes <= n:
        raise ValueError("successes must be within [0, n]")
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def precision_summary(correct: int, n: int) -> dict:
    lo, hi = wilson_ci(correct, n)
    return {
        "n": n,
        "correct": correct,
        "precision": (correct / n) if n else None,
        "wilson95_low": round(lo, 4),
        "wilson95_high": round(hi, 4),
    }
