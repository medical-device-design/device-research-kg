import json
from datetime import datetime, timezone

from common import manifest as m


def test_run_id_roundtrip():
    rid = m.new_run_id(datetime(2026, 12, 8, 21, 5, 9, tzinfo=timezone.utc))
    assert rid == "20261208T210509Z"
    assert m.parse_run_id(rid).hour == 21


def test_sha256(tmp_path):
    p = tmp_path / "a.txt"
    p.write_bytes(b"abc")
    assert m.sha256_file(p) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_manifest_accumulates(tmp_path):
    run = tmp_path / "runs" / "20261208T210509Z"
    inp = tmp_path / "in.csv"
    inp.write_text("a,b\n1,2\n")
    mf = m.Manifest(run, source="open_payments", mode="full")
    mf.add_input(inp, url="https://example.org/in.csv")
    mf.set_count("rows", 1)
    mf.step("fetch", "ok")
    mf.save()
    mf2 = m.Manifest(run)  # reopened by a later step
    mf2.step("transform", "ok")
    mf2.set_tests({"pytest": "passed"})
    mf2.save()
    data = json.loads((run / "manifest.json").read_text())
    assert data["source"] == "open_payments" and data["mode"] == "full"
    assert data["run_id"] == "20261208T210509Z"
    assert data["inputs"][0]["sha256"] and data["counts"]["rows"] == 1
    assert set(data["steps"]) == {"fetch", "transform"}
    assert data["tests"] == {"pytest": "passed"}


def test_cursor_commit_only_after_pending(tmp_path):
    assert m.read_cursor(tmp_path) is None
    assert m.commit_cursor(tmp_path) is None
    m.write_pending_cursor(tmp_path, {"years": [2024], "modified": "2026-06-30"})
    assert m.read_cursor(tmp_path) is None  # not committed yet
    assert m.commit_cursor(tmp_path) == {"years": [2024], "modified": "2026-06-30"}
    assert m.read_cursor(tmp_path)["years"] == [2024]
    assert not (tmp_path / m.PENDING_CURSOR_FILE).exists()


def test_cli_step(tmp_path):
    run = tmp_path / "r1"
    assert (
        m._cli(["step", "--run-dir", str(run), "--name", "load", "--status", "skipped", "--note", "x"]) == 0
    )
    assert json.loads((run / "manifest.json").read_text())["steps"]["load"]["status"] == "skipped"
