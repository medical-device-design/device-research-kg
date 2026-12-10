"""device_cyber fetch: CISA ICSMA CSAF advisories + NVD CVE records + MITRE CWE + CISA KEV + FRINK
name-lookup snapshots, into --raw-dir. Exit 3 in update mode when nothing changed upstream.

raw layout
  csaf/<year>/icsma-*.json   advisories at one pinned commit of github.com/cisagov/CSAF (branch develop;
                             listed with a tree-only git clone, bytes from raw.githubusercontent.com)
  csaf_index.json            commit sha, path -> blob sha
  nvd/<CVE>.json             NVD API 2.0 `cve` object (or {"_not_found": true})
  cwe/cwec_latest.xml.zip    MITRE CWE catalog
  kev/known_exploited_vulnerabilities.json
  frink/*.tsv|json           FRINK snapshots used for name-based linking (product codes, company names,
                             brands + product codes of candidate companies, device records of exact brands)

Cursor = {csaf_commit, advisories: {path: blob sha}, nvd_checked_at, nvd_max_last_modified, cwe_sha256,
          kev_cves}. NVD responses are cached in <source-dir>/cache/nvd/ (reused in `full` mode when younger
than DC_NVD_MAX_AGE_DAYS, default 7; refreshed in `update` mode from NVD's lastModified range query).
Env: NVD_API_KEY (optional; without it we sleep 6.5 s between requests),
DC_STAGES (comma list, default csaf,nvd,cwe,kev,frink), DC_OFFLINE_DIR (copy raw from a folder instead
of the network — used by tests).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from common_args import EXIT_FAILED, EXIT_NOTHING_NEW, EXIT_OK, parse_args

from common.http import make_session
from common.manifest import Manifest, read_cursor, sha256_file, write_pending_cursor

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import csaf as csafmod  # noqa: E402
import frink  # noqa: E402

REPO = "cisagov/CSAF"
BRANCH = "develop"
PREFIX = "csaf_files/OT/white/"
RAW_GH = "https://raw.githubusercontent.com/" + REPO + "/{sha}/{path}"
NVD_API = "https://services.nvd.nist.gov/rest/json/cves/2.0"
CWE_URL = "https://cwe.mitre.org/data/xml/cwec_latest.xml.zip"
KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
STAGES = tuple(os.environ.get("DC_STAGES", "csaf,nvd,cwe,kev,frink").split(","))


def log(msg: str) -> None:
    print(f"[device_cyber fetch] {msg}", flush=True)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000")


# --- CSAF ------------------------------------------------------------------------------------
def csaf_listing(work: Path) -> tuple[str, dict[str, str]]:
    """(commit sha, {path: blob sha}) of the ICSMA files on BRANCH, from a shallow tree-only clone.

    We list with git rather than the REST API: GitHub throttles anonymous API calls from the VM
    (HTTP 429 "temporarily being throttled"), while a blob-less clone downloads only trees."""
    shutil.rmtree(work, ignore_errors=True)
    git = ["git", "-c", "advice.detachedHead=false"]
    subprocess.run(
        [
            *git,
            "clone",
            "-q",
            "--depth",
            "1",
            "--branch",
            BRANCH,
            "--filter=blob:none",
            "--no-checkout",
            f"https://github.com/{REPO}.git",
            str(work),
        ],
        check=True,
    )
    try:
        commit = subprocess.run(
            [*git, "-C", str(work), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
        ).stdout.strip()
        out = subprocess.run(
            [*git, "-C", str(work), "ls-tree", "-r", "HEAD", "--", PREFIX],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    finally:
        shutil.rmtree(work, ignore_errors=True)
    files = {}
    for line in out.splitlines():
        meta, path = line.split("\t", 1)
        _mode, kind, blob = meta.split()
        name = path.rsplit("/", 1)[-1]
        if kind == "blob" and name.startswith("icsma-") and name.endswith(".json"):
            files[path] = blob
    if not files:
        raise RuntimeError(f"no ICSMA files under {PREFIX} at {commit}")
    return commit, files


def fetch_csaf(raw: Path, prev_raw: Path | None, before: dict | None, m: Manifest) -> dict:
    commit, files = csaf_listing(raw / ".csaf_git")
    old = (before or {}).get("advisories", {})
    raw_s = make_session(min_interval=0.05)
    changed = 0
    for path, blob in sorted(files.items()):
        dest = raw / "csaf" / path[len(PREFIX) :]
        dest.parent.mkdir(parents=True, exist_ok=True)
        prev = prev_raw / "csaf" / path[len(PREFIX) :] if prev_raw else None
        if old.get(path) == blob and prev and prev.exists():
            shutil.copyfile(prev, dest)
        else:
            r = raw_s.get(RAW_GH.format(sha=commit, path=path))
            r.raise_for_status()
            dest.write_bytes(r.content)
            changed += 1
        m.add_input(dest, url=RAW_GH.format(sha=commit, path=path), blob_sha=blob)
    removed = sorted(set(old) - set(files))
    idx = {"repo": REPO, "branch": BRANCH, "commit": commit, "files": files, "retrieved_at": iso(utcnow())}
    (raw / "csaf_index.json").write_text(json.dumps(idx, indent=1, sort_keys=True))
    log(f"CSAF commit {commit[:10]}: {len(files)} ICSMA files, {changed} downloaded, {len(removed)} removed")
    return {"csaf_commit": commit, "advisories": files, "csaf_changed": changed + len(removed)}


# --- NVD -------------------------------------------------------------------------------------
def nvd_session():
    key = os.environ.get("NVD_API_KEY")
    return make_session(
        min_interval=0.7 if key else 6.5, timeout=60, headers={"apiKey": key} if key else None
    )


def _cache_write(cache: Path, cve: str, obj: dict) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{cve}.json").write_text(json.dumps({"fetched_at": iso(utcnow()), "cve": obj}, sort_keys=True))


def fetch_nvd(raw: Path, cache: Path, cves: list[str], mode: str, before: dict | None) -> dict:
    s = nvd_session()
    want = set(cves)
    started = utcnow()
    refreshed: set[str] = set()
    if mode == "update" and before and before.get("nvd_checked_at"):
        # NVD lastModified range query (max 120 days per call), keep only our CVEs
        start = datetime.fromisoformat(before["nvd_checked_at"]).replace(tzinfo=timezone.utc)
        while start < started:
            end = min(start + timedelta(days=119), started)
            idx = 0
            while True:
                r = s.get(
                    NVD_API,
                    params={
                        "lastModStartDate": iso(start),
                        "lastModEndDate": iso(end),
                        "startIndex": idx,
                        "resultsPerPage": 2000,
                    },
                )
                r.raise_for_status()
                d = r.json()
                for v in d.get("vulnerabilities", []):
                    c = v["cve"]["id"]
                    if c in want:
                        _cache_write(cache, c, v["cve"])
                        refreshed.add(c)
                idx += d.get("resultsPerPage", 0)
                if idx >= d.get("totalResults", 0) or not d.get("resultsPerPage"):
                    break
            start = end
    max_age = timedelta(days=float(os.environ.get("DC_NVD_MAX_AGE_DAYS", "7")))
    fetched = 0
    for i, c in enumerate(sorted(want)):
        f = cache / f"{c}.json"
        fresh = False
        if f.exists():
            got = json.loads(f.read_text())
            at = datetime.fromisoformat(got["fetched_at"]).replace(tzinfo=timezone.utc)
            fresh = mode == "update" or (started - at) < max_age
        if not fresh:
            r = s.get(NVD_API, params={"cveId": c})
            if r.status_code == 404:
                _cache_write(cache, c, {"_not_found": True, "id": c})
            else:
                r.raise_for_status()
                vs = r.json().get("vulnerabilities", [])
                _cache_write(cache, c, vs[0]["cve"] if vs else {"_not_found": True, "id": c})
            fetched += 1
            refreshed.add(c)
            if fetched % 25 == 0:
                log(f"NVD {i + 1}/{len(want)} ({fetched} requests)")
    out = raw / "nvd"
    out.mkdir(parents=True, exist_ok=True)
    max_lm = ""
    for c in sorted(want):
        shutil.copyfile(cache / f"{c}.json", out / f"{c}.json")
        lm = json.loads((out / f"{c}.json").read_text())["cve"].get("lastModified") or ""
        max_lm = max(max_lm, lm)
    log(f"NVD: {len(want)} CVEs, {fetched} requested now, {len(refreshed)} refreshed")
    return {"nvd_checked_at": iso(started), "nvd_max_last_modified": max_lm, "nvd_refreshed": len(refreshed)}


# --- CWE / KEV -------------------------------------------------------------------------------
def fetch_file(url: str, dest: Path, m: Manifest) -> str:
    s = make_session(min_interval=0.5, timeout=300)
    dest.parent.mkdir(parents=True, exist_ok=True)
    r = s.get(url)
    r.raise_for_status()
    dest.write_bytes(r.content)
    m.add_input(dest, url=url)
    return sha256_file(dest)


def nothing_new(before: dict, after: dict) -> bool:
    """Same ICSMA blobs (or same commit), no NVD record refreshed, same CWE catalog, same KEV hits."""
    same = before.get("csaf_commit") == after.get("csaf_commit") or before.get("advisories") == after.get(
        "advisories"
    )
    return (
        same
        and after.get("nvd_refreshed", 0) == 0
        and before.get("cwe_sha256") == after.get("cwe_sha256")
        and before.get("kev_cves") == after.get("kev_cves")
    )


def main() -> int:
    a = parse_args(__doc__)
    m = Manifest(a.run_dir, source="device_cyber", mode=a.mode)
    before = read_cursor(a.source_dir) if a.mode == "update" else None
    prev_raw = a.source_dir / "raw" / a.prev_run_id if a.prev_run_id else None
    raw: Path = a.raw_dir
    offline = os.environ.get("DC_OFFLINE_DIR")
    if offline:  # tests: copy a prepared raw folder
        shutil.copytree(offline, raw, dirs_exist_ok=True)
        for f in sorted(p for p in raw.rglob("*") if p.is_file()):
            m.add_input(f, url="file://" + str(Path(offline) / f.relative_to(raw)))
        idx = json.loads((raw / "csaf_index.json").read_text())
        after = {"csaf_commit": idx["commit"], "advisories": idx["files"]}
        if before and before.get("csaf_commit") == after["csaf_commit"]:
            m.set_cursor(before=before, after=before)
            m.save()
            return EXIT_NOTHING_NEW
        m.set_cursor(before=before or {}, after=after)
        write_pending_cursor(a.source_dir, after)
        m.save()
        return EXIT_OK

    after: dict = {}
    t0 = time.monotonic()
    if "csaf" in STAGES:
        after.update(fetch_csaf(raw, prev_raw, before, m))
    advisories = csafmod.load_dir(raw / "csaf")
    cves = csafmod.all_cves(advisories)
    m.set_count("advisories", len(advisories))
    m.set_count("cves", len(cves))
    if "nvd" in STAGES:
        after.update(fetch_nvd(raw, a.source_dir / "cache" / "nvd", cves, a.mode, before))
    if "cwe" in STAGES:
        after["cwe_sha256"] = fetch_file(CWE_URL, raw / "cwe" / "cwec_latest.xml.zip", m)
    if "kev" in STAGES:
        fetch_file(KEV_URL, raw / "kev" / "known_exploited_vulnerabilities.json", m)
        kev = json.loads((raw / "kev" / "known_exploited_vulnerabilities.json").read_text())
        after["kev_cves"] = sorted({v["cveID"] for v in kev["vulnerabilities"]} & set(cves))
    # decide "nothing new" before the FRINK snapshot (minutes of polite SPARQL; FRINK is not in the cursor)
    if before and a.mode == "update" and nothing_new(before, after):
        log("nothing new upstream")
        m.set_cursor(before=before, after=before)
        m.save()
        return EXIT_NOTHING_NEW
    if "frink" in STAGES:
        stats = frink.snapshot(raw / "frink", advisories)
        for k, v in stats.items():
            m.set_count("frink_" + k, v)
    for f in sorted((raw / "nvd").glob("*.json")) if (raw / "nvd").exists() else []:
        m.add_input(f, url=f"{NVD_API}?cveId={f.stem}")
    for f in sorted((raw / "frink").glob("*")) if (raw / "frink").exists() else []:
        m.add_input(f, url=frink.FRINK)
    m.set_count("fetch_seconds", round(time.monotonic() - t0, 1))

    after.pop("csaf_changed", None)
    after.pop("nvd_refreshed", None)
    m.set_cursor(before=before or {}, after=after)
    write_pending_cursor(a.source_dir, after)
    m.save()
    return EXIT_OK


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        log(f"FAILED: {e!r}")
        raise SystemExit(EXIT_FAILED) from e
