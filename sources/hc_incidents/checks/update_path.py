"""Incremental update path, end to end through the real ``scripts/run.sh``.

A local HTTP server plays Health Canada (``/extract.zip`` with a chosen ETag / Last-Modified) and FRINK
(``POST /frink`` -> product-code TSV). ``run.sh`` runs in a sandbox ``DRKG_ROOT`` with ``DRKG_PYTHON`` set
to a shim that passes every call to the real interpreter **except** ``-m common.fuseki load``, which it
only records. So a case shows exactly what run.sh would load into :3040, without touching :3040.

Cases (``scenario``; fixture scale in CI, see tests/hc_incidents/test_hardening.py):

1. full run                                   -> loaded once, ``latest`` -> this run, cursor = v1
2. update, same ETag / Last-Modified          -> nothing new (fetch exit 3), no load, nothing changes
3. update, new ETag but identical bytes       -> nothing new (sha256 unchanged), no load
4. update, new ETag and a changed extract     -> rebuilt, validated, loaded; ``latest`` and cursor move
5. update, new ETag, corrupted extract        -> validation fails, nothing loaded, ``latest`` and cursor
   (an impossible receipt date)                  stay on case 4, so :3040 keeps serving case 4's load
6. update, new ETag, truncated zip            -> fetch fails, nothing loaded, nothing changes

``vm-corrupted`` runs case 5 once at full scale on the VM against the real extract (sandbox root; the real
:3040 is only read, to show it still serves the previous load).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
FILES = (
    "INCIDENT",
    "INCIDENT_DEVICE",
    "INCIDENT_COMPANY",
    "INCIDENT_PATIENT_DEVICE_CODE",
    "PATIENT_DEVICE_CODE_TABLE",
    "PREF_NAME_CODE_TABLE",
)
SHIM = """#!/bin/sh
# DRKG_PYTHON shim (checks/update_path.py): record :3040 loads instead of running them
if [ "$1" = "-m" ] && [ "$2" = "common.fuseki" ]; then
  echo "$*" >> "$HC_SHIM_LOG"
  exit 0
fi
exec "$HC_REAL_PYTHON" "$@"
"""


class Upstream:
    """Tiny stand-in for hpr-rps.hres.ca and FRINK."""

    def __init__(self, tsv: bytes):
        self.zip = b""
        self.etag = ""
        self.last_modified = ""
        self.tsv = tsv
        up = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def _head(self, body: bytes) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("ETag", up.etag)
                self.send_header("Last-Modified", up.last_modified)
                self.end_headers()

            def do_HEAD(self):  # noqa: N802
                self._head(up.zip)

            def do_GET(self):  # noqa: N802
                self._head(up.zip)
                self.wfile.write(up.zip)

            def do_POST(self):  # noqa: N802
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                self.send_response(200)
                self.send_header("Content-Type", "text/tab-separated-values")
                self.send_header("Content-Length", str(len(up.tsv)))
                self.end_headers()
                self.wfile.write(up.tsv)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def publish(
        self, zip_path: Path, etag: str, last_modified: str = "Thu, 01 Oct 2026 17:05:19 GMT"
    ) -> None:
        self.zip, self.etag, self.last_modified = Path(zip_path).read_bytes(), etag, last_modified

    def close(self) -> None:
        self.httpd.shutdown()


def make_zip(extract_dir: Path, dest: Path, folder_date: str = "2026-07-31") -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{folder_date} extract/", "")
        for f in FILES:
            z.write(Path(extract_dir) / f"{f}.dsv", f"{folder_date} extract/{f}.dsv")
    return dest


def corrupt_receipt_date(extract_dir: Path, dest: Path) -> Path:
    """Copy of the extract whose first incident has an impossible receipt date (2020-13-45)."""
    shutil.copytree(extract_dir, dest, dirs_exist_ok=True)
    p = dest / "INCIDENT.dsv"
    lines = p.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    cols = lines[1].split("|")
    cols[3] = '"2020-13-45"'
    lines[1] = "|".join(cols)
    p.write_text("".join(lines), encoding="utf-8-sig")
    return dest


def truncate(zip_path: Path, dest: Path) -> Path:
    b = Path(zip_path).read_bytes()
    dest.write_bytes(b[: len(b) // 2])
    return dest


class Sandbox:
    """A DRKG_ROOT with the loader shim; ``run(mode)`` calls the real scripts/run.sh."""

    def __init__(
        self,
        root: Path,
        upstream: Upstream,
        python: str = sys.executable,
        repo: Path = REPO,
        env: dict | None = None,
    ):
        self.root, self.up, self.repo, self.extra_env = Path(root), upstream, Path(repo), env or {}
        self.src = self.root / "hc_incidents"
        self.src.mkdir(parents=True, exist_ok=True)
        self.shim = self.root / "python_shim.sh"
        self.shim.write_text(SHIM)
        self.shim.chmod(self.shim.stat().st_mode | stat.S_IEXEC)
        self.log = self.root / "loads.log"
        self.python = python

    def loads(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def latest(self) -> str | None:
        link = self.src / "latest"
        return Path(os.readlink(link)).name if link.is_symlink() else None

    def cursor(self) -> dict | None:
        p = self.src / "cursor.json"
        return json.loads(p.read_text()) if p.exists() else None

    def run(self, mode: str, timeout: int = 7200) -> dict:
        time.sleep(1.1)  # run ids have one-second resolution
        before = set(os.listdir(self.src / "runs")) if (self.src / "runs").exists() else set()
        env = {
            **os.environ,
            "DRKG_ROOT": str(self.root),
            "DRKG_FUSEKI_ROOT": str(self.root / "fuseki"),
            "DRKG_PYTHON": str(self.shim),
            "HC_REAL_PYTHON": self.python,
            "HC_SHIM_LOG": str(self.log),
            "HC_MDI_URL": self.up.url + "/extract.zip",
            "HC_FRINK_URL": self.up.url + "/frink",
            "HC_FRINK_OFFLINE": "1",
            **self.extra_env,
        }
        t0 = time.monotonic()
        p = subprocess.run(
            ["bash", str(self.repo / "scripts" / "run.sh"), "hc_incidents", mode],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        new = sorted(set(os.listdir(self.src / "runs")) - before)
        run_id = new[-1] if new else None
        steps = {}
        if run_id and (self.src / "runs" / run_id / "manifest.json").exists():
            man = json.loads((self.src / "runs" / run_id / "manifest.json").read_text())
            steps = {k: v.get("status") for k, v in man.get("steps", {}).items()}
        return {
            "rc": p.returncode,
            "run_id": run_id,
            "seconds": round(time.monotonic() - t0, 1),
            "steps": steps,
            "tail": (p.stdout + p.stderr)[-1500:],
        }


def scenario(base_extract: Path, changed_extract: Path, tsv: bytes, work: Path) -> list[dict]:
    """Cases 1-6 (module docstring). Returns one dict per case with 'ok' and the evidence."""
    work = Path(work)
    zips = work / "zips"
    z_a = make_zip(base_extract, zips / "a.zip")
    z_b = make_zip(changed_extract, zips / "b.zip")
    z_c = make_zip(corrupt_receipt_date(changed_extract, work / "corrupt"), zips / "c.zip")
    z_t = truncate(z_b, zips / "t.zip")
    up = Upstream(tsv)
    env = {"HC_VALIDATE_PROFILE": "fixture"}
    from common.validate import jena_tool

    if not jena_tool("riot"):  # CI lint-test job has no Jena: the riot skip must be allowed explicitly
        env["HC_ALLOW_SKIP"] = "riot"
    sb = Sandbox(work / "root", up, env=env)
    out = []

    def case(name: str, mode: str, z: Path, etag: str, expect: dict) -> dict:
        up.publish(z, etag)
        loads0, latest0, cursor0 = sb.loads(), sb.latest(), sb.cursor()
        r = sb.run(mode)
        got = {
            "rc": r["rc"],
            "loads_added": len(sb.loads()) - len(loads0),
            "latest_moved_to_this_run": sb.latest() == r["run_id"] and sb.latest() != latest0,
            "latest_unchanged": sb.latest() == latest0,
            "cursor_etag": (sb.cursor() or {}).get("etag"),
            "cursor_unchanged": sb.cursor() == cursor0,
            "steps": r["steps"],
        }
        ok = all(got[k] == v for k, v in expect.items())
        res = {
            "case": name,
            "ok": ok,
            "expect": expect,
            "got": got,
            "run_id": r["run_id"],
            "seconds": r["seconds"],
        }
        if not ok:
            res["tail"] = r["tail"]
        out.append(res)
        return res

    try:
        case(
            "1 full run",
            "full",
            z_a,
            '"v1"',
            {"rc": 0, "loads_added": 1, "latest_moved_to_this_run": True, "cursor_etag": '"v1"'},
        )
        case(
            "2 unchanged headers",
            "update",
            z_a,
            '"v1"',
            {"rc": 0, "loads_added": 0, "latest_unchanged": True, "cursor_unchanged": True},
        )
        case(
            "3 new ETag, same bytes",
            "update",
            z_a,
            '"v2"',
            {"rc": 0, "loads_added": 0, "latest_unchanged": True, "cursor_unchanged": True},
        )
        case(
            "4 changed extract",
            "update",
            z_b,
            '"v3"',
            {"rc": 0, "loads_added": 1, "latest_moved_to_this_run": True, "cursor_etag": '"v3"'},
        )
        c5 = case(
            "5 corrupted extract",
            "update",
            z_c,
            '"v4"',
            {"rc": 1, "loads_added": 0, "latest_unchanged": True, "cursor_unchanged": True},
        )
        c5["ok"] = c5["ok"] and c5["got"]["steps"].get("validate") == "failed"
        case(
            "6 truncated zip",
            "update",
            z_t,
            '"v5"',
            {"rc": 1, "loads_added": 0, "latest_unchanged": True, "cursor_unchanged": True},
        )
        out.append({"case": "loads recorded", "ok": True, "loads": sb.loads()})
    finally:
        up.close()
    return out


def vm_corrupted(extract: Path, tsv: Path, cursor: Path, work: Path, endpoint: str) -> dict:
    """Case 5 at full scale: real extract with one impossible receipt date, update mode from the real
    cursor, sandbox root, loader shim. :3040 is queried before and after (read only)."""
    from common.sparql import SparqlClient

    q = "SELECT (COUNT(*) AS ?n) WHERE { ?s a <https://bmedesign.org/hc-device-incidents-kg/ns/Incident> }"
    q_ds = "SELECT ?d WHERE { ?d a <http://rdfs.org/ns/void#Dataset> }"
    cl = SparqlClient(endpoint, timeout=600)
    before = {"incidents": cl.count(q), "dataset": [r["d"] for r in cl.select(q_ds)]}
    work = Path(work)
    z = make_zip(corrupt_receipt_date(extract, work / "corrupt"), work / "corrupt.zip")
    up = Upstream(Path(tsv).read_bytes())
    sb = Sandbox(work / "root", up)
    shutil.copyfile(cursor, sb.src / "cursor.json")
    up.publish(z, '"hardening-corrupted"')
    try:
        r = sb.run("update")
    finally:
        up.close()
    after = {"incidents": cl.count(q), "dataset": [r_["d"] for r_ in cl.select(q_ds)]}
    vj = sb.src / "runs" / (r["run_id"] or "-") / "validation.json"
    failed = []
    if vj.exists():
        val = json.loads(vj.read_text())
        failed = [c["name"] for s in val["steps"].values() for c in s["checks"] if c["status"] == "fail"]
    return {
        "ok": r["rc"] == 1 and not sb.loads() and before == after and r["steps"].get("validate") == "failed",
        "rc": r["rc"],
        "steps": r["steps"],
        "loads_recorded": sb.loads(),
        "failed_checks": failed,
        "served_before": before,
        "served_after": after,
        "seconds": r["seconds"],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("vm-corrupted")
    v.add_argument("--extract", required=True, type=Path)
    v.add_argument("--fda", required=True, type=Path)
    v.add_argument("--cursor", required=True, type=Path)
    v.add_argument("--work", required=True, type=Path)
    v.add_argument("--endpoint", default="http://localhost:3040/hc_incidents/sparql")
    v.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    res = vm_corrupted(a.extract, a.fda, a.cursor, a.work, a.endpoint)
    text = json.dumps(res, indent=1)
    if a.out:
        a.out.write_text(text)
    print(text)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
