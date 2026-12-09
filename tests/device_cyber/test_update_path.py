"""Incremental update path of device_cyber/fetch.py with the network mocked (GitHub listing + raw files,
NVD API, CWE, KEV, FRINK), then transform/validate on the result; plus build determinism.

  run 1  full     -> every advisory downloaded, every CVE requested from NVD once
  run 2  update   -> same commit, NVD range query returns nothing: exit 3, nothing downloaded, no FRINK
  run 3  update   -> one ICSMA blob changed + one CVE newer in NVD (lastModified range query): only that blob / that CVE re-fetched,
                     unchanged blob copied from the previous raw folder; transform + validate pass and the
                     graph shows the change
  run 4  update   -> a corrupted advisory (score inconsistent with its vector): fetch ok, validate FAILS,
                     so scripts/run.sh would not load it
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest
from fixture_raw import write_raw

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "sources" / "device_cyber"
FLAT = (
    "common_args",
    "iri",
    "csaf",
    "cwe",
    "linking",
    "frink",
    "fetch",
    "transform",
    "validate",
    "cq",
    "cvss",
)


@contextmanager
def isolated_imports():
    saved = {n: sys.modules.pop(n) for n in FLAT if n in sys.modules}
    old_path = list(sys.path)
    sys.path[:0] = [str(SRC), str(ROOT)]
    try:
        yield importlib.import_module
    finally:
        sys.path[:] = old_path
        for n in FLAT:
            sys.modules.pop(n, None)
        sys.modules.update(saved)


class Resp:
    def __init__(self, status=200, content=b"", data=None):
        self.status_code, self.content, self._data = status, content, data

    def json(self):
        return self._data if self._data is not None else json.loads(self.content)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class Upstream:
    """A fake GitHub + NVD + MITRE + CISA, backed by a folder in the fixture layout."""

    def __init__(self, raw: Path, fetch):
        self.raw, self.F = raw, fetch
        self.commit = "c0ffee"
        self.nvd_updates: list[dict] = []  # returned by the next lastModified range query
        self.log: list[tuple] = []

    def listing(self, work):
        files = {}
        for p in sorted((self.raw / "csaf").rglob("icsma-*.json")):
            rel = p.relative_to(self.raw / "csaf").as_posix()
            files[self.F.PREFIX + rel] = hashlib.sha1(p.read_bytes()).hexdigest()
        self.log.append(("listing", self.commit))
        return self.commit, files

    def get(self, url, params=None):
        F = self.F
        if url.startswith("https://raw.githubusercontent.com/"):
            path = url.split(f"/{self.commit}/", 1)[1]
            self.log.append(("csaf", path.rsplit("/", 1)[-1]))
            return Resp(content=(self.raw / "csaf" / path[len(F.PREFIX) :]).read_bytes())
        if url == F.CWE_URL:
            self.log.append(("cwe",))
            return Resp(content=(self.raw / "cwe" / "cwec_latest.xml.zip").read_bytes())
        if url == F.KEV_URL:
            self.log.append(("kev",))
            return Resp(content=(self.raw / "kev" / "known_exploited_vulnerabilities.json").read_bytes())
        if url == F.NVD_API and params and "cveId" in params:
            self.log.append(("nvd-cve", params["cveId"]))
            f = self.raw / "nvd" / f"{params['cveId']}.json"
            if not f.exists():
                return Resp(status=404)
            return Resp(data={"vulnerabilities": [{"cve": json.loads(f.read_text())["cve"]}]})
        if url == F.NVD_API and params and "lastModStartDate" in params:
            self.log.append(("nvd-range",))
            vs = [{"cve": c} for c in self.nvd_updates]
            return Resp(data={"vulnerabilities": vs, "resultsPerPage": len(vs), "totalResults": len(vs)})
        raise AssertionError(f"unexpected request {url} {params}")

    def session(self, *a, **k):
        up = self

        class S:
            def get(self, url, params=None, **kw):
                return up.get(url, params)

        return S()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    upstream_raw = write_raw(tmp_path / "upstream")
    src = tmp_path / "device_cyber"
    with isolated_imports() as imp:
        F = imp("fetch")
        manifest = imp("common.manifest")
        up = Upstream(upstream_raw, F)
        monkeypatch.setattr(F, "csaf_listing", up.listing)
        monkeypatch.setattr(F, "make_session", up.session)
        monkeypatch.setattr(F, "nvd_session", up.session)

        def snapshot(out, advisories):
            up.log.append(("frink",))
            shutil.copytree(upstream_raw / "frink", out, dirs_exist_ok=True)
            return {}

        monkeypatch.setattr(F.frink, "snapshot", snapshot)
        for k in ("DC_OFFLINE_DIR", "DC_STAGES", "NVD_API_KEY"):
            monkeypatch.delenv(k, raising=False)

        def run(run_id, mode, prev=None):
            up.log.clear()
            argv = ["fetch.py", "--run-dir", str(src / "runs" / run_id), "--mode", mode]
            if prev:
                argv += ["--prev-run-id", prev]
            monkeypatch.setattr(sys, "argv", argv)
            return F.main()

        yield {
            "src": src,
            "up": up,
            "run": run,
            "commit": lambda: manifest.commit_cursor(src),
            "upstream": upstream_raw,
        }


def _sub(script, src, run_id, extra_env=None):
    e = {**os.environ, "PYTHONPATH": str(ROOT), "DC_OFFLINE": "1", "DC_REVIEW_FILE": str(src / "none.csv"),
         "DC_SAMPLE_REVIEW_FILE": str(src / "none.csv"), **(extra_env or {})}  # fmt: skip
    expected = src / "expected.json"
    if not expected.exists():
        names = [p.stem for p in (SRC / "queries").glob("q*.rq")]
        expected.write_text(json.dumps({n: ({"endpoint_only": True} if n.startswith("q04") else {"min_rows": 0})
                                        for n in names}))  # fmt: skip
    e["DC_QUERIES_EXPECTED"] = str(expected)
    args = [sys.executable, str(SRC / script), "--run-dir", str(src / "runs" / run_id), "--mode", "update"]
    return subprocess.run(args, capture_output=True, text=True, env=e, cwd=ROOT)


def _edit_advisory(upstream: Path, name: str, fn):
    p = next((upstream / "csaf").rglob(name))
    d = json.loads(p.read_text())
    fn(d)
    p.write_text(json.dumps(d, indent=1))


def test_update_path_end_to_end(env):
    src, up, run = env["src"], env["up"], env["run"]
    # run 1: full
    assert run("20261208T010000Z", "full") == 0
    kinds = [x[0] for x in up.log]
    assert kinds.count("csaf") == 2 and sorted(x[1] for x in up.log if x[0] == "nvd-cve") == [
        "CVE-2024-0001",
        "CVE-2024-0002",
    ]
    assert ("frink",) in up.log
    env["commit"]()

    # run 2: nothing changed upstream -> exit 3, no downloads, no per-CVE NVD calls, no FRINK snapshot
    assert run("20261208T020000Z", "update", prev="20261208T010000Z") == 3
    assert [x for x in up.log if x[0] in ("csaf", "nvd-cve", "frink")] == []
    assert ("nvd-range",) in up.log

    # run 3: one advisory blob changed + CVE-2024-0001 newer in NVD
    up.commit = "c0ffee2"
    _edit_advisory(env["upstream"], "icsma-25-010-01.json",
                   lambda d: d["document"]["tracking"].update({"version": "3"}) or d["document"].update(
                       {"title": d["document"]["title"] + " (Update B)"}))  # fmt: skip
    nvd1 = json.loads((env["upstream"] / "nvd" / "CVE-2024-0001.json").read_text())["cve"]
    nvd1 = {**nvd1, "lastModified": "2026-12-09T09:00:00.000", "vulnStatus": "Modified"}
    up.nvd_updates = [nvd1]
    assert run("20261209T010000Z", "update", prev="20261208T010000Z") == 0
    assert [x[1] for x in up.log if x[0] == "csaf"] == ["icsma-25-010-01.json"]  # only the changed blob
    assert [x for x in up.log if x[0] == "nvd-cve"] == []  # NVD change came from the range query
    raw3 = src / "raw" / "20261209T010000Z"
    assert (raw3 / "csaf" / "2024" / "icsma-24-001-01.json").exists()  # unchanged blob copied forward
    cached = json.loads((src / "cache" / "nvd" / "CVE-2024-0001.json").read_text())
    assert cached["cve"]["lastModified"] == "2026-12-09T09:00:00.000"
    for script in ("transform.py", "validate.py"):
        r = _sub(script, src, "20261209T010000Z")
        assert r.returncode == 0, script + r.stdout[-2000:] + r.stderr[-2000:]
    nt = "".join(p.read_text() for p in (src / "out" / "20261209T010000Z").glob("*.nt"))
    assert "(Update B)" in nt, "changed advisory title not in graph"
    assert "2026-12-09T09:00:00" in nt, [ln for ln in nt.splitlines() if "nvdLastModified" in ln]
    env["commit"]()

    # run 4: corrupted upstream advisory -> fetch ok, transform ok, validate fails (run.sh would not load)
    up.commit = "c0ffee3"
    _edit_advisory(env["upstream"], "icsma-24-001-01.json",
                   lambda d: d["vulnerabilities"][0]["scores"][0]["cvss_v3"].update({"baseScore": 4.2}))  # fmt: skip
    up.nvd_updates = []
    assert run("20261209T020000Z", "update", prev="20261209T010000Z") == 0
    assert _sub("transform.py", src, "20261209T020000Z").returncode == 0
    r = _sub("validate.py", src, "20261209T020000Z")
    assert r.returncode != 0
    val = json.loads((src / "runs" / "20261209T020000Z" / "validation.json").read_text())
    failed = [c["name"] for s in val["steps"].values() for c in s["checks"] if c["status"] == "fail"]
    assert (
        "CVSS base score agrees with its vector (v2.0, v3.x recomputed; v4.0 vector well-formed, score 0-10); cvssVersion = vector version"
        in failed
    )


def test_full_mode_reuses_fresh_nvd_cache(env):
    up, run = env["up"], env["run"]
    assert run("20261208T010000Z", "full") == 0
    assert run("20261208T020000Z", "full") == 0  # full again, cache < 7 days old
    assert [x for x in up.log if x[0] == "nvd-cve"] == []


def _build(raw: Path, src: Path, run_id: str, seed: str) -> str:
    e = {**os.environ, "PYTHONPATH": str(ROOT), "DC_OFFLINE_DIR": str(raw), "DC_OFFLINE": "1",
         "PYTHONHASHSEED": seed, "DC_REVIEW_FILE": str(raw / "none.csv"),
         "DC_SAMPLE_REVIEW_FILE": str(raw / "none.csv")}  # fmt: skip
    for script in ("fetch.py", "transform.py"):
        args = [sys.executable, str(SRC / script), "--run-dir", str(src / "runs" / run_id), "--mode", "full"]
        r = subprocess.run(args, capture_output=True, text=True, env=e, cwd=ROOT)
        assert r.returncode == 0, r.stdout + r.stderr
    out = src / "out" / run_id
    lines = sorted(ln for p in out.glob("*.nt") for ln in p.read_text().splitlines() if ln.strip())
    cy = (out / "category_year.csv").read_bytes()
    return hashlib.sha256(("\n".join(lines)).encode() + cy).hexdigest()


def test_build_is_deterministic(tmp_path):
    raw = write_raw(tmp_path / "raw")
    a = _build(raw, tmp_path / "a", "20261208T000000Z", "1")
    b = _build(raw, tmp_path / "b", "20261209T123456Z", "987654")  # other run id, other hash seed
    assert a == b
