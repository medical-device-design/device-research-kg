"""Hardening checks on the fixture world: determinism, query-engine equivalence, incremental update path.

The incremental scenarios drive the real ``scripts/run.sh`` (fetch -> transform -> validate -> load ->
commit cursor). The Fuseki load is replaced by a fake ``python -m common.fuseki`` that only records which
run it was asked to load, so the tests can prove what was (and was not) loaded.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from op_fixtures import ROOT, SRC, build_world, row, write_csv

from common.validate import jena_tool

NEEDS_JENA = pytest.mark.skipif(jena_tool("tdb2.tdbloader") is None, reason="needs Jena for validate.py")
NEEDS_FLOCK = pytest.mark.skipif(shutil.which("flock") is None, reason="run.sh needs flock (Linux)")


def _env(world: Path, **extra) -> dict:
    return {**os.environ, **build_world(world), "PYTHONPATH": str(ROOT), **extra}


def _run(script: str, env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SRC / script), *args], capture_output=True, text=True, env=env, cwd=ROOT
    )


def sorted_nt_digest(out: Path) -> str:
    lines = sorted(ln for f in sorted(out.glob("*.nt")) for ln in f.read_text(encoding="utf-8").splitlines())
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def file_digests(out: Path) -> dict[str, str]:
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(out.iterdir()) if f.is_file()}


# ----------------------------------------------------------------- determinism
def test_transform_is_deterministic(tmp_path):
    """Same raw input, transformed twice (second time: no stage cache, other hash seed, other paths)
    -> byte-identical outputs and identical sorted N-Triples."""
    env = _env(tmp_path)
    src = tmp_path / "open_payments"
    r = _run("fetch.py", env, "--run-dir", str(src / "runs" / "A"), "--mode", "full")
    assert r.returncode == 0, r.stderr
    raw = src / "raw" / "A"
    outs = []
    for run_id, seed in (("A", "1"), ("B", "4242")):
        if run_id == "B":
            shutil.rmtree(src / "stage")  # force re-parsing of the raw CSVs
        r = _run(
            "transform.py",
            {**env, "PYTHONHASHSEED": seed},
            "--run-dir",
            str(src / "runs" / run_id),
            "--mode",
            "full",
            "--raw-dir",
            str(raw),
            "--out-dir",
            str(src / "out" / run_id),
        )
        assert r.returncode == 0, r.stdout + r.stderr
        outs.append(src / "out" / run_id)
    assert sorted_nt_digest(outs[0]) == sorted_nt_digest(outs[1])
    assert file_digests(outs[0]) == file_digests(outs[1])
    stats = [json.loads((src / "runs" / x / "raw_stats.json").read_text()) for x in ("A", "B")]
    assert stats[0] == stats[1]


def test_determinism_digest_detects_a_change(tmp_path):
    """The comparison itself must notice a one-character difference (it is not vacuous)."""
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a, b):
        d.mkdir()
        (d / "x.nt").write_text('<urn:a> <urn:p> "1" .\n<urn:b> <urn:p> "2" .\n')
    assert sorted_nt_digest(a) == sorted_nt_digest(b)
    (b / "x.nt").write_text('<urn:b> <urn:p> "2" .\n<urn:a> <urn:p> "1" .\n')  # order only: same graph
    assert sorted_nt_digest(a) == sorted_nt_digest(b) and file_digests(a) != file_digests(b)
    (b / "x.nt").write_text('<urn:a> <urn:p> "1" .\n<urn:b> <urn:p> "3" .\n')
    assert sorted_nt_digest(a) != sorted_nt_digest(b)


def test_determinism_check_reuses_the_study_salt(tmp_path):
    """determinism_check.py (the VM's full-scale check) re-transforms in a scratch source dir: it must use the
    run's study-IRI salt (D28), so it passes on an unchanged run, and it fails when the salt differs."""
    env = {k: v for k, v in _env(tmp_path).items() if k != "DRKG_OP_STUDY_SALT"}
    src = tmp_path / "open_payments"
    assert _run("fetch.py", env, "--run-dir", str(src / "runs" / "A"), "--mode", "full").returncode == 0
    r = _run(
        "transform.py",
        env,
        *("--run-dir", str(src / "runs" / "A"), "--mode", "full", "--source-dir", str(src)),
        *("--raw-dir", str(src / "raw" / "A"), "--out-dir", str(src / "out" / "A")),
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert any(
        "/id/study/name/" in f.read_text() for f in (src / "out" / "A").glob("*.nt")
    )  # salted IRIs exist
    (src / "cache").mkdir(exist_ok=True)
    check = ("determinism_check.py", env, "--source-dir", str(src), "--run-id", "A")
    r = _run(*check, "--scratch", str(tmp_path / "scr1"))
    assert r.returncode == 0 and json.loads(r.stdout)["ok"], r.stdout[-2000:] + r.stderr[-2000:]
    (src / "secrets" / "study_iri.salt").write_text("f" * 64 + "\n")  # broken: another salt than the run's
    r = _run(*check, "--scratch", str(tmp_path / "scr2"))
    assert r.returncode == 1 and not json.loads(r.stdout)["sorted_ntriples_identical"]


# ----------------------------------------------------------------- EDA edge cases (EDA.md §5-§8)
def test_eda_edge_cases_on_fixture(tmp_path):
    from rdflib import Graph, Namespace
    from rdflib.namespace import RDF, RDFS

    op = Namespace("https://bmedesign.org/open-payments-kg/ns/")
    idn = "https://bmedesign.org/open-payments-kg/id/"
    env = _env(tmp_path)
    run = tmp_path / "open_payments" / "runs" / "R"
    for s in ("fetch.py", "transform.py"):
        assert _run(s, env, "--run-dir", str(run), "--mode", "full").returncode == 0
    out = tmp_path / "open_payments" / "out" / "R"
    g = Graph()
    for f in out.glob("*.nt"):
        g.parse(f, format="nt")
    from rdflib import URIRef

    def u(x):
        return URIRef(idn + x)

    # multi-device payment: two mentions, ONE amount, on the payment only (no dollar split, D-notes / Q16)
    p2 = u("payment/1000000002")
    assert len(list(g.objects(p2, op.mentionsDevice))) == 2
    assert [str(x) for x in g.objects(p2, op.amountUSD)] == ["250.5"]
    assert not any(True for m in g.subjects(RDF.type, op.DeviceMention) for _ in g.objects(m, op.amountUSD))
    # Excel-mangled PDI: kept verbatim, quarantined, never an identifier
    m22 = u("device-mention/1000000002/2")
    assert (
        str(g.value(m22, op.reportedPDI)) == "8.02527E+11"
        and str(g.value(m22, op.pdiStatus)) == "excel_mangled"
    )
    assert g.value(m22, op.normalizedDI) is None and g.value(m22, op.udiIdentifier) is None
    # placeholder name without a PDI: no Product node; no Product is labelled with a placeholder
    m41 = u("device-mention/1000000004/1")
    assert g.value(m41, op.ofProduct) is None
    labels = {str(lb).lower() for pr in g.subjects(RDF.type, op.Product) for lb in g.objects(pr, RDFS.label)}
    assert "clinical trial product" not in labels
    # one DI -> two product codes: two link nodes; each payment counts once PER CODE in category_year
    prod = u("product/di/00643169845749")
    codes = {str(g.value(lk, op.productCode)) for lk in g.subjects(op.linkSubject, prod)}
    assert codes == {"DXY", "LWP"}
    cy = list(csv.DictReader(open(out / "category_year.csv", encoding="utf-8")))
    per = {(r["product_code"], r["year"]): r for r in cy}
    assert per[("DXY", "2023")]["payments"] == per[("LWP", "2023")]["payments"] == "2"
    assert per[("DXY", "2023")]["amount_usd"] == "1750.50"  # 1500.00 + 250.50, each payment once
    total_2023 = sum(float(r["amount_usd"]) for r in cy if r["year"] == "2023")
    assert total_2023 == 2 * 1750.50  # summing ACROSS codes double counts: documented, not additive


# ----------------------------------------------------------------- record trace without Jena (rdflib)
def _rdflib_bindings(g):
    from rdflib import Literal, URIRef

    def term(t):
        if isinstance(t, URIRef):
            return {"type": "uri", "value": str(t)}
        if isinstance(t, Literal):
            d = {"type": "literal", "value": str(t)}
            if t.datatype is not None and str(t.datatype) != "http://www.w3.org/2001/XMLSchema#string":
                d["datatype"] = str(t.datatype)
            return d
        return {"type": "bnode", "value": str(t)}

    def run(q):
        res = g.query(q)
        return [{str(v): term(r[v]) for v in res.vars if r[v] is not None} for r in res]

    return run


def test_record_trace_on_fixture_and_its_failure(tmp_path):
    """The trace passes on a good build and names the exact field when one is broken (no Jena needed)."""
    import importlib.util

    from rdflib import Graph, Literal, Namespace, URIRef
    from rdflib.namespace import XSD

    spec = importlib.util.spec_from_file_location("op_record_trace", SRC / "record_trace.py")
    trace = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(trace)
    env = _env(tmp_path)
    run = tmp_path / "open_payments" / "runs" / "R"
    for s in ("fetch.py", "transform.py"):
        assert _run(s, env, "--run-dir", str(run), "--mode", "full").returncode == 0
    g = Graph()
    for f in (tmp_path / "open_payments" / "out" / "R").glob("*.nt"):
        g.parse(f, format="nt")
    files = trace.raw_files_from(tmp_path / "open_payments" / "raw" / "R")
    ok = trace.run_trace(files, _rdflib_bindings(g))
    assert ok["ok"] and ok["sampled_rows"] == 5 and ok["field_checks"] > 150, ok
    op = Namespace("https://bmedesign.org/open-payments-kg/ns/")
    pay = URIRef("https://bmedesign.org/open-payments-kg/id/payment/1000000101")
    g.set((pay, op.amountUSD, Literal("2000.01", datatype=XSD.decimal)))
    g.set((pay, op.paymentDate, Literal("2024-03-16", datatype=XSD.date)))
    bad = trace.run_trace(files, _rdflib_bindings(g))
    assert not bad["ok"]
    assert set(bad["problems_by_field"]) == {"amountUSD (xsd:decimal, exact)", "paymentDate (xsd:date)"}


# ----------------------------------------------------------------- query engine equivalence
def _strip_timing(val: dict) -> dict:
    drop = {"seconds", "query_engine", "first_row"}
    for step in val["steps"].values():
        for c in step["checks"]:
            for k in drop & set(c):
                c.pop(k)
    return val["steps"]


@NEEDS_JENA
def test_query_server_gives_same_report_as_tdbquery(tmp_path):
    """validate.py's persistent query JVM must give exactly the report the one-JVM-per-query path gives."""
    env = _env(tmp_path)
    src = tmp_path / "open_payments"
    run = src / "runs" / "20261208T000000Z"
    for s in ("fetch.py", "transform.py"):
        assert _run(s, env, "--run-dir", str(run), "--mode", "full").returncode == 0
    reports = []
    for flag in ("1", "0"):
        r = _run("validate.py", {**env, "OP_QUERY_SERVER": flag}, "--run-dir", str(run), "--mode", "full")
        val = json.loads((run / "validation.json").read_text())
        assert r.returncode == 0, r.stderr[-2000:]
        engine = next(c for c in val["steps"]["format"]["checks"] if c["name"].startswith("bulk load"))
        assert engine["query_engine"] == ("query-server" if flag == "1" else "tdb2.tdbquery")
        reports.append(_strip_timing(val))
    assert reports[0] == reports[1]


@NEEDS_JENA
def test_unreachable_frink_fails_validation(tmp_path):
    """No silent skip: if FRINK cannot be reached, the link re-check fails (OFFLINE=1 is the explicit opt-out)."""
    env = _env(
        tmp_path, OP_VALIDATE_OFFLINE="0", OP_FRINK_FIXTURE="", OP_FRINK_ENDPOINT="http://127.0.0.1:9/sparql"
    )
    run = tmp_path / "open_payments" / "runs" / "R"
    for s in ("fetch.py", "transform.py"):
        assert _run(s, env, "--run-dir", str(run), "--mode", "full").returncode == 0
    r = _run("validate.py", env, "--run-dir", str(run), "--mode", "full")
    val = json.loads((run / "validation.json").read_text())
    failed = {c["name"] for st in val["steps"].values() for c in st["checks"] if c["status"] == "fail"}
    assert r.returncode == 1 and "UDI links exist on FRINK (no dangling device links)" in failed, failed


# ----------------------------------------------------------------- incremental update path (run.sh)
def _bump(world: Path, ident: str, modified: str) -> None:
    meta = json.loads((world / "metastore.json").read_text())
    for it in meta:
        if it["identifier"] == ident:
            it["modified"] = modified
    (world / "metastore.json").write_text(json.dumps(meta))


def _fake_python(world: Path) -> Path:
    """DRKG_PYTHON wrapper: `-m common.fuseki ...` is recorded instead of loading :3040."""
    w = world / "python-with-fake-loader"
    w.write_text(
        "#!/usr/bin/env bash\n"
        'if [[ "$1" == "-m" && "$2" == "common.fuseki" ]]; then echo "$*" >> "$FAKE_LOAD_LOG"; exit 0; fi\n'
        f'exec "{sys.executable}" "$@"\n'
    )
    w.chmod(0o755)
    return w


class Pipeline:
    def __init__(self, world: Path):
        self.world = world
        self.src = world / "open_payments"
        self.loads = world / "loads.log"
        self.env = _env(
            world,
            DRKG_ROOT=str(world),
            DRKG_PYTHON=str(_fake_python(world)),
            FAKE_LOAD_LOG=str(self.loads),
            OP_MAX_YEAR_DELTA="0.6",  # fixture years have 2-3 rows: one row is a 33-50% change
        )

    def run(self, mode: str) -> tuple[subprocess.CompletedProcess, str]:
        before = set((self.src / "runs").iterdir()) if (self.src / "runs").exists() else set()
        time.sleep(1.1)  # run ids have one-second resolution
        r = subprocess.run(
            ["bash", str(ROOT / "scripts" / "run.sh"), "open_payments", mode],
            capture_output=True,
            text=True,
            env=self.env,
            cwd=ROOT,
        )
        new = sorted(set((self.src / "runs").iterdir()) - before)
        assert len(new) == 1, (r.stdout, r.stderr)
        return r, new[0].name

    def latest(self) -> str:
        return Path(os.readlink(self.src / "latest")).name

    def loaded(self) -> list[str]:
        if not self.loads.exists():
            return []
        return [ln.split("--run-id ")[1].split()[0] for ln in self.loads.read_text().splitlines()]

    def steps(self, run_id: str) -> dict:
        m = json.loads((self.src / "runs" / run_id / "manifest.json").read_text())
        return {k: s["status"] for k, s in m.get("steps", {}).items()}

    def cursor(self) -> bytes:
        return (self.src / "cursor.json").read_bytes()


@NEEDS_JENA
@NEEDS_FLOCK
def test_incremental_update_path(tmp_path):
    p = Pipeline(tmp_path)
    up = tmp_path / "upstream"

    # 1. first full run: validated, loaded, cursor committed
    r, full = p.run("full")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    assert p.latest() == full and p.loaded() == [full]
    cur = p.cursor()

    # 2. unchanged upstream: fetch exits 3, run.sh reports nothing new; nothing else changes
    r, noop = p.run("update")
    assert r.returncode == 0 and "nothing new" in r.stdout
    assert p.steps(noop).get("fetch") == "nothing_new" and "transform" not in p.steps(noop)
    assert p.latest() == full and p.loaded() == [full] and p.cursor() == cur
    assert not list((p.src / "raw" / noop).iterdir()) and not list((p.src / "out" / noop).iterdir())

    # 3. upstream change in ONE year (PY2024 gains a row): only that year is fetched; rebuild, validate, load
    rows = list(csv.DictReader(open(up / "OP_DTL_RSRCH_PGYR2024_TEST.csv", encoding="utf-8")))
    rows.append(row("1000000103", 2024, "75.25", [("Device", "Pump R", "859019006417")], study="Study B"))
    write_csv(up / "OP_DTL_RSRCH_PGYR2024_TEST.csv", rows)
    _bump(tmp_path, "id-2024", "2027-01-15")
    r, chg = p.run("update")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    info = {e["key"]: e for e in json.loads((p.src / "raw" / chg / "fetch_info.json").read_text())}
    assert "reused_from" not in info["research-2024"]
    assert info["research-2023"]["reused_from"] == full
    f23 = info["research-2023"]["file"]
    assert (p.src / "raw" / chg / f23).stat().st_ino == (
        p.src / "raw" / full / f23
    ).stat().st_ino  # hard link
    man = json.loads((p.src / "runs" / chg / "manifest.json").read_text())
    assert man["notes"]["changed_datasets"] == ["research-2024"]
    assert p.latest() == chg and p.loaded() == [full, chg] and p.cursor() != cur
    nt = "".join(f.read_text() for f in (p.src / "out" / chg).glob("*.nt"))
    assert "/id/payment/1000000103>" in nt
    good_cursor = p.cursor()

    # 4. corrupted input (PY2024 truncated to 1 row): validation fails, nothing loaded, latest/cursor kept
    write_csv(up / "OP_DTL_RSRCH_PGYR2024_TEST.csv", rows[:1])
    _bump(tmp_path, "id-2024", "2027-02-01")
    r, bad = p.run("update")
    assert r.returncode == 1 and "validation did not pass" in r.stdout
    val = json.loads((p.src / "runs" / bad / "validation.json").read_text())
    failed = {c["name"] for s in val["steps"].values() for c in s["checks"] if c["status"] == "fail"}
    assert any("last good run" in n for n in failed), failed
    assert p.steps(bad).get("validate") == "failed" and "load" not in p.steps(bad)
    assert p.latest() == chg and p.loaded() == [full, chg] and p.cursor() == good_cursor

    # 5. unreadable input (not a CSV at all): transform fails, nothing loaded
    (up / "OP_DTL_RSRCH_PGYR2024_TEST.csv").write_bytes(b"\x00\x01garbage\xff\n" * 10)
    _bump(tmp_path, "id-2024", "2027-02-02")
    r, junk = p.run("update")
    assert r.returncode == 1 and p.steps(junk).get("transform") == "failed"
    assert p.latest() == chg and p.loaded() == [full, chg] and p.cursor() == good_cursor

    # 6. upstream fixed again: the next update recovers (validated against the last GOOD run)
    write_csv(up / "OP_DTL_RSRCH_PGYR2024_TEST.csv", rows)
    _bump(tmp_path, "id-2024", "2027-02-03")
    r, fixed = p.run("update")
    assert r.returncode == 0, r.stdout[-3000:]
    assert p.latest() == fixed and p.loaded() == [full, chg, fixed]

    # 7. CMS revises data the gate's competency values depend on (PY2023, the first q01 row): the expected
    #    values are recomputed from this run's raw CSVs, so validation passes and the new numbers load
    r23 = list(csv.DictReader(open(up / "OP_DTL_RSRCH_PGYR2023_TEST.csv", encoding="utf-8")))
    r23[1]["Total_Amount_of_Payment_USDollars"] = "260.50"  # was 250.50
    write_csv(up / "OP_DTL_RSRCH_PGYR2023_TEST.csv", r23)
    _bump(tmp_path, "id-2023", "2027-03-01")
    r, revised = p.run("update")
    assert r.returncode == 0, r.stdout[-3000:]
    val = json.loads((p.src / "runs" / revised / "validation.json").read_text())
    assert val["passed"] and val["competency_expected_from_raw"]["q01_payments_by_year"] == {
        "year": "2023",
        "payments": "3",
        "total_usd": "1770.50",
    }
    q01 = next(c for c in val["steps"]["competency_queries"]["checks"] if c["name"] == "q01_payments_by_year")
    assert q01["status"] == "pass" and q01["first_row"]["total_usd"] in ("1770.5", "1770.50")
    assert p.latest() == revised and p.loaded() == [full, chg, fixed, revised]

    # 8. the drill-only CMS live-count override on a run that may load: a required check fails, not loaded
    r23[1]["Total_Amount_of_Payment_USDollars"] = "270.50"
    write_csv(up / "OP_DTL_RSRCH_PGYR2023_TEST.csv", r23)
    _bump(tmp_path, "id-2023", "2027-03-02")
    good_cursor = p.cursor()
    p.env["OP_CMS_LIVE_OVERRIDE"] = json.dumps({"2023": 3})
    try:
        r, drill = p.run("update")
    finally:
        del p.env["OP_CMS_LIVE_OVERRIDE"]
    assert r.returncode == 1 and "validation did not pass" in r.stdout
    val = json.loads((p.src / "runs" / drill / "validation.json").read_text())
    failed = {c["name"] for s in val["steps"].values() for c in s["checks"] if c["status"] == "fail"}
    assert any("drill-only override" in n for n in failed), failed
    assert val["drill_override"] == {"OP_CMS_LIVE_OVERRIDE": {"2023": 3}}
    assert p.latest() == revised and p.loaded() == [full, chg, fixed, revised] and p.cursor() == good_cursor


@NEEDS_FLOCK
def test_run_sh_never_loads_a_report_with_a_drill_override(tmp_path):
    """run.sh itself (any source): a passing validation.json that carries a top-level drill_override is
    not loaded and the cursor is not committed; the same report without it is loaded."""
    src = tmp_path / "sources" / "_drillcheck"
    src.mkdir(parents=True)
    (src / "fetch.py").write_text("")
    (src / "transform.py").write_text("")
    (src / "validate.py").write_text(
        "import json, os, sys\n"
        "rd = sys.argv[sys.argv.index('--run-dir') + 1]\n"
        "rep = {'passed': True}\n"
        "if os.environ.get('MARK'): rep['drill_override'] = {'X': 1}\n"
        "json.dump(rep, open(os.path.join(rd, 'validation.json'), 'w'))\n"
    )
    loads = tmp_path / "loads.log"
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT),
        "DRKG_ROOT": str(tmp_path / "root"),
        "DRKG_SOURCES_DIR": str(tmp_path / "sources"),
        "DRKG_PYTHON": str(_fake_python(tmp_path)),
        "FAKE_LOAD_LOG": str(loads),
    }
    (tmp_path / "root" / "_drillcheck").mkdir(parents=True)

    def run(**extra):
        time.sleep(1.1)
        return subprocess.run(
            ["bash", str(ROOT / "scripts" / "run.sh"), "_drillcheck", "full"],
            capture_output=True,
            text=True,
            env={**env, **extra},
            cwd=ROOT,
        )

    r = run(MARK="1")
    assert r.returncode == 1 and "drill_override" in r.stdout, r.stdout[-2000:] + r.stderr[-2000:]
    assert not loads.exists() and not (tmp_path / "root" / "_drillcheck" / "latest").exists()
    r = run()
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    assert loads.exists() and len(loads.read_text().splitlines()) == 1
