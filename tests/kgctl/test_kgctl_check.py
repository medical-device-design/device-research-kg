"""scripts/kgctl_check.{py,sh}: run discovery, sampling, registry copy, report parsing (no VM, no master repo)."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIX = Path(__file__).resolve().parent / "fixtures"
SPEC = importlib.util.spec_from_file_location("kgctl_check", ROOT / "scripts" / "kgctl_check.py")
kc = importlib.util.module_from_spec(SPEC)
sys.modules["kgctl_check"] = kc
SPEC.loader.exec_module(kc)

NT = """<https://bmedesign.org/device-cyber-kg/id/advisory/A1> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <https://bmedesign.org/device-cyber-kg/ns/Advisory> .
<https://bmedesign.org/device-cyber-kg/id/advisory/A1> <http://www.w3.org/2000/01/rdf-schema#label> "A1" .
<https://bmedesign.org/device-cyber-kg/id/advisory/A1/rev/1> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <https://bmedesign.org/device-cyber-kg/ns/Revision> .
"""


def make_run(root: Path, key: str, run_id: str, passed=True, nt=NT, steps=None, latest=False, triples=3):
    src = root / key
    (src / "runs" / run_id).mkdir(parents=True)
    (src / "out" / run_id).mkdir(parents=True)
    (src / "out" / run_id / f"{key}-00001.nt").write_text(nt)
    (src / "out" / run_id / "ontology.ttl").write_text("")
    (src / "runs" / run_id / "validation.json").write_text(json.dumps({"passed": passed}))
    man = {
        "steps": steps or {"validate": {"status": "ok"}},
        "outputs": [{"path": "x.nt", "triples": triples}],
    }
    (src / "runs" / run_id / "manifest.json").write_text(json.dumps(man))
    if latest:
        link = src / "latest"
        if link.is_symlink():
            link.unlink()
        link.symlink_to(f"runs/{run_id}")


def test_shortnames_match_common_iri():
    from common import iri
    from sources.crm_performance.iri import RELIABILITY

    assert kc.SHORTNAMES == {
        **{k: v.shortname for k, v in iri.SOURCES.items()},
        "crm_performance": RELIABILITY.shortname,
    }


def test_discover_prefers_latest_symlink(tmp_path):
    make_run(tmp_path, "device_cyber", "20261208T100000Z", latest=True)
    make_run(tmp_path, "device_cyber", "20261208T200000Z")  # newer but not what `latest` (Fuseki) serves
    info = kc.discover(tmp_path, "device_cyber")
    assert info["run_id"] == "20261208T100000Z" and info["selected_by"] == "latest"
    assert info["shortname"] == "device-cyber-kg" and info["data_files"] == ["device_cyber-00001.nt"]
    assert info["triples"] == 3 and info["ontology"] and not info["void"]


def test_discover_falls_back_to_newest_validated(tmp_path):
    make_run(tmp_path, "open_payments", "20261201T000000Z")
    make_run(tmp_path, "open_payments", "20261205T000000Z")
    make_run(tmp_path, "open_payments", "20261207T000000Z", passed=False, latest=True)
    make_run(tmp_path, "open_payments", "20261208T000000Z", steps={"validate": {"status": "failed"}})
    info = kc.discover(tmp_path, "open_payments")
    assert info["run_id"] == "20261205T000000Z" and info["selected_by"] == "newest validated"
    assert [s["run_id"] for s in info["skipped"]][:2] == ["20261207T000000Z", "20261208T000000Z"]


def test_discover_hub_layout_and_explicit_run(tmp_path):
    # the hub's `latest` points at out/<run-id>, and its manifest names a "checks" step
    make_run(tmp_path, "hub", "20261208T233952Z", steps={"checks": {"status": "ok"}})
    (tmp_path / "hub" / "latest").symlink_to("out/20261208T233952Z")
    assert kc.discover(tmp_path, "hub")["run_id"] == "20261208T233952Z"
    make_run(tmp_path, "hub", "20261209T000000Z")
    assert kc.discover(tmp_path, "hub", run_id="20261209T000000Z")["selected_by"] == "--run-id"
    with pytest.raises(LookupError):
        kc.discover(tmp_path, "hub", run_id="19990101T000000Z")


def test_discover_errors(tmp_path):
    with pytest.raises(LookupError):
        kc.discover(tmp_path, "no_such_source")
    make_run(tmp_path, "hc_incidents", "20261208T000000Z", passed=False, latest=True)
    with pytest.raises(LookupError):
        kc.discover(tmp_path, "hc_incidents")


def test_stage_symlinks_and_counts(tmp_path):
    make_run(tmp_path, "device_cyber", "R1", latest=True, triples=None)
    info = kc.discover(tmp_path, "device_cyber")
    info["triples"] = None
    dest = kc.stage(info, tmp_path / "rel")
    assert (dest / "data" / "device_cyber-00001.nt").is_symlink() and (dest / "ontology.ttl").is_symlink()
    assert not (dest / "void.ttl").exists() and info["triples"] == 3


def test_root_of_matches_master_rule():
    b = "https://bmedesign.org/device-cyber-kg/"
    assert kc.root_of(f"<{b}id/advisory/A1/rev/1>", b) == f"{b}id/advisory/A1"
    assert kc.root_of(f"<{b}id/advisory/A1>", b) == f"{b}id/advisory/A1"
    assert kc.root_of(f"<{b}id/x>", b) == f"{b}id/x"
    assert kc.root_of("<https://example.org/a/b>", b) == "https://example.org/a/b"


def test_sample_is_record_consistent_seeded_and_covers_every_class(tmp_path):
    b = "https://bmedesign.org/device-cyber-kg/"
    lines = []
    for i in range(400):
        rec = f"<{b}id/advisory/a{i}>"
        lines.append(f"{rec} <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <{b}ns/Advisory> .")
        lines.append(f'{rec} <http://www.w3.org/2000/01/rdf-schema#label> "a{i}" .')
        lines.append(f"<{b}id/advisory/a{i}/rev/1> <{b}ns/partOf> {rec} .")
    lines.append(f"<{b}id/rare/r1> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <{b}ns/Rare> .")
    src = tmp_path / "src"
    (src / "data").mkdir(parents=True)
    (src / "data" / "x.nt").write_text("\n".join(lines) + "\n")
    (src / "void.ttl").write_text("")
    m1 = kc.sample(src, tmp_path / "s1", b, target=300, seed=7, per_class=2)
    kc.sample(src, tmp_path / "s2", b, target=300, seed=7, per_class=2)
    m3 = kc.sample(src, tmp_path / "s3", b, target=300, seed=8, per_class=2)
    out1 = (tmp_path / "s1" / "data" / "x.nt").read_text()
    assert out1 == (tmp_path / "s2" / "data" / "x.nt").read_text()  # same seed, same sample
    assert out1 != (tmp_path / "s3" / "data" / "x.nt").read_text()  # another seed, another sample
    assert m1["triples_in"] == 1201 and m1["triples_out"] >= 300 and m3["triples_out"] >= 300
    assert m1["classes_missing"] == [] and m1["predicates_missing"] == []
    assert m1["classes"][f"<{b}ns/Rare>"]["sample"] == 1  # a one-node class is topped up
    kept = out1.splitlines()
    recs = {ln.split(" ")[0] for ln in kept if "#type> <" + b + "ns/Advisory>" in ln}
    for r in recs:  # whole records: type, label and part travel together
        assert sum(ln.startswith(r[:-1] + "/rev/1>") for ln in kept) == 1
        assert sum(ln.startswith(r + " <http://www.w3.org/2000/01/rdf-schema#label>") for ln in kept) == 1
    assert (tmp_path / "s1" / "void.ttl").exists() and (tmp_path / "s1" / "sample_manifest.json").exists()


def test_make_master_appends_provisional_registry(tmp_path):
    info = kc.make_master(
        FIX / "master", tmp_path / "m", ROOT / "scripts" / "kgctl_registry_provisional.yaml"
    )
    text = (tmp_path / "m" / "registry" / "kgs.yaml").read_text()
    assert text.startswith((FIX / "master" / "registry" / "kgs.yaml").read_text().rstrip("\n"))
    for sn in kc.SHORTNAMES.values():
        assert f"  - shortname: {sn}\n" in text
    assert (FIX / "master" / "registry" / "kgs.yaml").read_text().count("shortname:") == 1  # source untouched
    assert len(info["fragment_sha256"]) == 64
    yaml = pytest.importorskip("yaml")
    names = [g["shortname"] for g in yaml.safe_load(text)["graphs"]]
    assert names == ["example-kg", *kc.SHORTNAMES.values()]


def test_read_checks_line_reader_matches_yaml(monkeypatch):
    path = FIX / "master" / "conformance" / "checks.yaml"
    import builtins

    real_import = builtins.__import__

    def no_yaml(name, *a, **k):
        if name == "yaml":
            raise ImportError
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_yaml)
    plain = kc.read_checks(path)
    monkeypatch.undo()
    assert [c["id"] for c in plain] == [
        "REG-SCHEMA",
        "L1-SYNTAX",
        "L1-PROV",
        "L2-SHAPES",
        "L2-METADATA",
        "L2-RETIRED",
        "L3-LINKS",
    ]
    assert plain[0]["scope"] == "registry" and plain[3]["level"] == "L2" and plain[5]["enabled"] is False
    if importlib.util.find_spec("yaml"):
        assert [(c["id"], c["level"], c["scope"], c["enabled"]) for c in kc.read_checks(path)] == [
            (c["id"], c["level"], c["scope"], c["enabled"]) for c in plain
        ]


def test_parse_counts_triage_and_redaction():
    tri = json.loads((ROOT / "eval" / "reports" / "kgctl_triage.json").read_text())["rules"]
    rep = kc.parse(
        "hc_incidents",
        FIX / "kgctl_run",
        FIX / "master" / "conformance" / "checks.yaml",
        {"mode": "full"},
        tri,
        "L1",
    )
    assert rep["measured_level"] == "L1" and rep["gate_passed"] == "pass" and rep["level_requested"] == "L1"
    assert rep["per_level"]["L1"] == {"result": "pass", "errors": 0, "warnings": 0, "failing_checks": []}
    assert rep["per_level"]["L2"]["result"] == "fail" and rep["per_level"]["L2"]["errors"] == 3
    assert rep["per_level"]["L2"]["failing_checks"] == ["L2-SHAPES", "L2-METADATA"]
    ids = [c["check_id"] for c in rep["checks"]]
    assert ids == ["L1-SYNTAX", "L1-PROV", "L2-SHAPES", "L2-METADATA"]  # graph scope, enabled, L1/L2 only
    shapes = next(c for c in rep["checks"] if c["check_id"] == "L2-SHAPES")
    assert shapes["result"] == "fail" and shapes["errors"] == 2
    g = shapes["groups"][0]
    assert g["triage_id"] == "retrievedAt-datetime" and g["class"] == "a" and g["errors"] == 2
    # local-only graph: record keys and values never reach the committed report
    assert g["examples"][0]["subject"] == "https://bmedesign.org/hc-device-incidents-kg/id/incident/..."
    meta = next(c for c in rep["checks"] if c["check_id"] == "L2-METADATA")
    assert meta["groups"][0]["class"] == "untriaged"
    assert rep["registry_findings"] == [
        {
            "check_id": "REG-SCHEMA",
            "kg": "device-hub",
            "message": "shortname must be lowercase, hyphenated and end in -kg",
            "count": 1,
        }
    ]
    assert rep["local_only_redacted"] is True
    dumped = json.dumps(rep)
    assert "123456" not in dumped and "ACME" not in dumped and "Acme" not in dumped


def test_parse_keeps_examples_for_public_graphs(tmp_path):
    run = tmp_path / "run"
    shutil.copytree(FIX / "kgctl_run", run)
    for name in ("manifest.json", "findings.jsonl"):
        p = run / name
        p.write_text(p.read_text().replace("hc-device-incidents-kg", "device-cyber-kg"))
    rep = kc.parse("device_cyber", run, FIX / "master" / "conformance" / "checks.yaml")
    shapes = next(c for c in rep["checks"] if c["check_id"] == "L2-SHAPES")
    assert shapes["groups"][0]["examples"][0]["subject"].endswith("/id/incident/123456")
    assert rep["gate_passed"] == "fail" and rep["local_only_redacted"] is False


def test_report_markdown(tmp_path):
    tri = json.loads((ROOT / "eval" / "reports" / "kgctl_triage.json").read_text())["rules"]
    checks = FIX / "master" / "conformance" / "checks.yaml"
    rep = kc.parse("hc_incidents", FIX / "kgctl_run", checks, {"mode": "full", "triples": 10}, tri)
    (tmp_path / "kgctl_hc_incidents.json").write_text(json.dumps(rep))
    conf = dict(rep, measured_level="L2")
    (tmp_path / "kgctl_hc_incidents.conformed.json").write_text(json.dumps(conf))
    md = kc.report(tmp_path)
    assert (
        "| hc-device-incidents-kg | as built |" in md
        and "| hc-device-incidents-kg | after kgctl conform |" in md
    )
    assert "`retrievedAt-datetime` (a): 2" in md and "What passing tells us" in md
    assert "123456" not in md


def test_shell_usage_errors():
    sh = ROOT / "scripts" / "kgctl_check.sh"
    for args in (
        [],
        ["all", "--level", "L3"],
        ["all", "--mode", "fast"],
        ["all", "--run-id", "X"],
        ["hub", "--bogus"],
    ):
        r = subprocess.run(["bash", str(sh), *args], capture_output=True, text=True)
        assert r.returncode == 2, (args, r.stderr)


@pytest.mark.skipif(not shutil.which("flock"), reason="flock (util-linux) not available")
def test_shell_end_to_end_with_stand_in_kgctl(tmp_path):
    root = tmp_path / "drkg"
    make_run(root, "device_cyber", "20261208T231047Z", latest=True)
    master = tmp_path / "master"
    shutil.copytree(FIX / "master", master)
    reports = tmp_path / "reports"
    reports.mkdir()
    shutil.copy(ROOT / "eval" / "reports" / "kgctl_triage.json", reports / "kgctl_triage.json")
    sugg = reports / "kgctl_suggested_mappings"
    sugg.mkdir()
    # an older run's suggestions for this graph (this run suggests nothing) go; another graph's stay
    stale = sugg / "suggested_mappings.device-cyber-kg.sssom.tsv"
    other = sugg / "suggested_mappings.open-payments-kg.sssom.tsv"
    stale.write_text("old\n")
    other.write_text("keep\n")
    env = dict(
        os.environ,
        DRKG_ROOT=str(root),
        KGCTL_MASTER=str(master),
        KGCTL_PYTHON=sys.executable,
        KGCTL_WORK=str(tmp_path / "work"),
        KGCTL_LOCK=str(tmp_path / "heavy.lock"),
        KGCTL_REPORTS=str(reports),
    )
    r = subprocess.run(
        ["bash", str(ROOT / "scripts" / "kgctl_check.sh"), "device_cyber", "--level", "L1", "--conform"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert r.returncode == 0, r.stdout + r.stderr  # stand-in measures L1, so the L1 gate passes
    rep = json.loads((reports / "kgctl_device_cyber.json").read_text())
    assert (
        rep["measured_level"] == "L1"
        and rep["meta"]["mode"] == "full"
        and rep["meta"]["run_id"] == "20261208T231047Z"
    )
    assert rep["meta"]["exit_code"] == 1  # kgctl's own exit code is kept (it is 1 whenever any error exists)
    assert (reports / "kgctl_device_cyber.conformed.json").exists()
    md = (reports / "kgctl.md").read_text()
    assert "device-cyber-kg" in md and "retrievedAt-datetime" in md
    assert (master / "registry" / "kgs.yaml").read_text().count("shortname:") == 1  # the master was only read
    assert not stale.exists() and other.read_text() == "keep\n"
    raw = list((tmp_path / "work" / "raw" / "device_cyber").iterdir())[0]
    assert (raw / "as-built" / "findings.jsonl").exists() and (raw / "as-built" / "stdout.txt").exists()
    r2 = subprocess.run(
        ["bash", str(ROOT / "scripts" / "kgctl_check.sh"), "device_cyber", "--level", "L2"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert r2.returncode == 1  # L1 is below the L2 gate
    work = tmp_path / "work"
    assert not (work / "conformed" / "device_cyber" / "DO_NOT_UPLOAD.txt").exists()
    make_run(root, "hc_incidents", "20261208T000000Z", latest=True)
    r3 = subprocess.run(
        [
            "bash",
            str(ROOT / "scripts" / "kgctl_check.sh"),
            "hc_incidents",
            "--level",
            "L1",
            "--conform",
            "--no-report",
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    assert r3.returncode == 0, r3.stdout + r3.stderr
    # conform states CC0 in void.ttl; the local-only graph's conformed copy is marked
    assert (work / "conformed" / "hc_incidents" / "DO_NOT_UPLOAD.txt").exists()
