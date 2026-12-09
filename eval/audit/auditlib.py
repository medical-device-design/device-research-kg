"""Shared plumbing for the independent audit (HTTP, SPARQL, sampling, tallies, Wilson CI).

Written for the audit only: it imports nothing from the repo's ``sources/`` or ``common/`` packages, so a
bug in the pipeline's helpers cannot hide the same bug here. Standard library + ``requests``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import requests

USER_AGENT = (
    "device-research-kg-independent-audit/1.0 (+https://github.com/medical-device-design/device-research-kg)"
)
DEFAULT_SEED = 20261209
DRKG_ROOT = Path(os.environ.get("DRKG_ROOT", "/srv/medical-device-kg/work/device-research-kg"))


def default_work_dir() -> Path:
    """Caches and per-source results live outside the git checkout (they hold downloaded data)."""
    env = os.environ.get("AUDIT_WORK_DIR")
    if env:
        return Path(env)
    if DRKG_ROOT.exists():
        return DRKG_ROOT / "tmp" / "independent-audit-work"
    return Path.cwd() / "audit-work"


# --------------------------------------------------------------------------------------------- statistics
def wilson(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Wilson score 95% interval for k successes out of n (n = 0 -> (0, 1))."""
    if n <= 0:
        return (0.0, 1.0)
    if not 0 <= k <= n:
        raise ValueError(f"k={k} outside [0, {n}]")
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


@dataclass
class FieldTally:
    """Per-field comparison results: n compared, k matched, every mismatch with its evidence."""

    n: int = 0
    k: int = 0
    not_applicable: int = 0
    mismatches: list[dict] = field(default_factory=list)

    def add(self, ok: bool | None, evidence: dict | None = None) -> None:
        if ok is None:  # field absent on both sides / not applicable for this record
            self.not_applicable += 1
            return
        self.n += 1
        if ok:
            self.k += 1
        else:
            self.mismatches.append(evidence or {})

    def summary(self) -> dict:
        lo, hi = wilson(self.k, self.n)
        return {
            "compared": self.n,
            "matched": self.k,
            "match_rate": round(self.k / self.n, 6) if self.n else None,
            "wilson95": [round(lo, 4), round(hi, 4)],
            "not_applicable": self.not_applicable,
            "mismatches": self.mismatches,
        }


class Tallies:
    def __init__(self) -> None:
        self.fields: dict[str, FieldTally] = defaultdict(FieldTally)

    def add(self, name: str, ok: bool | None, **evidence) -> None:
        self.fields[name].add(ok, evidence)

    def summary(self) -> dict:
        return {k: v.summary() for k, v in sorted(self.fields.items())}


# --------------------------------------------------------------------------------------------- sampling
def seeded_sample(items: list, k: int, seed: int, salt: str = "") -> list:
    """Deterministic sample: sort first so the result does not depend on the order SPARQL returns rows."""
    pool = sorted(items)
    rng = random.Random(f"{seed}:{salt}")
    return pool if len(pool) <= k else sorted(rng.sample(pool, k))


def stratified_sample(rows: list[dict], strata_key, k_per_stratum: int, seed: int, id_key: str) -> list[dict]:
    """Equal allocation per stratum; inside a stratum a seeded sample by id."""
    groups: dict = defaultdict(list)
    for r in rows:
        groups[strata_key(r)].append(r)
    out = []
    for s in sorted(groups, key=str):
        by_id = {r[id_key]: r for r in groups[s]}
        for rid in seeded_sample(list(by_id), k_per_stratum, seed, salt=str(s)):
            out.append({**by_id[rid], "_stratum": str(s)})
    return out


# --------------------------------------------------------------------------------------------- HTTP
class Http:
    """Polite HTTP: one request at a time, a minimum interval, retries with backoff on 429/5xx and
    network errors, ``Retry-After`` honoured. Counts what it did for the report."""

    def __init__(self, min_interval: float = 1.0, timeout: float = 120, max_tries: int = 6, headers=None):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = USER_AGENT
        if headers:
            self.s.headers.update(headers)
        self.min_interval = min_interval
        self.timeout = timeout
        self.max_tries = max_tries
        self._last = 0.0
        self.stats = {"requests": 0, "retries": 0, "http_429": 0}

    def _wait(self) -> None:
        dt = time.monotonic() - self._last
        if dt < self.min_interval:
            time.sleep(self.min_interval - dt)

    def request(self, method: str, url: str, **kw) -> requests.Response:
        kw.setdefault("timeout", self.timeout)
        delay = max(self.min_interval, 2.0)
        for attempt in range(1, self.max_tries + 1):
            self._wait()
            self._last = time.monotonic()
            self.stats["requests"] += 1
            try:
                r = self.s.request(method, url, **kw)
            except requests.RequestException:
                if attempt == self.max_tries:
                    raise
                self.stats["retries"] += 1
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code == 429 or r.status_code >= 500:
                if r.status_code == 429:
                    self.stats["http_429"] += 1
                if attempt == self.max_tries:
                    r.raise_for_status()
                self.stats["retries"] += 1
                ra = r.headers.get("Retry-After", "")
                time.sleep(float(ra) if ra.replace(".", "", 1).isdigit() else delay)
                delay *= 2
                continue
            return r
        raise RuntimeError("unreachable")

    def get(self, url: str, **kw) -> requests.Response:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw) -> requests.Response:
        return self.request("POST", url, **kw)


# --------------------------------------------------------------------------------------------- SPARQL
class Sparql:
    """Read-only SELECT client (JSON results). Values come back as plain strings; ``None`` if unbound."""

    def __init__(self, endpoint: str, http: Http | None = None):
        self.endpoint = endpoint
        self.http = http or Http(min_interval=0.0, timeout=900)

    def select(self, query: str) -> list[dict]:
        assert_read_only(query)
        r = self.http.post(
            self.endpoint,
            data={"query": query},
            headers={"Accept": "application/sparql-results+json"},
        )
        r.raise_for_status()
        j = r.json()
        out = []
        for b in j["results"]["bindings"]:
            out.append({v: (b[v]["value"] if v in b else None) for v in j["head"]["vars"]})
        return out

    def select_typed(self, query: str) -> list[dict]:
        """Like select, but each value is (value, datatype-or-None)."""
        assert_read_only(query)
        r = self.http.post(
            self.endpoint, data={"query": query}, headers={"Accept": "application/sparql-results+json"}
        )
        r.raise_for_status()
        j = r.json()
        return [
            {v: ((b[v]["value"], b[v].get("datatype")) if v in b else None) for v in j["head"]["vars"]}
            for b in j["results"]["bindings"]
        ]

    def count(self, query: str) -> int:
        rows = self.select(query)
        return int(next(iter(rows[0].values()))) if rows else 0


_UPDATE = re.compile(r"^\s*(INSERT|DELETE|DROP|CLEAR|LOAD|CREATE|COPY|MOVE|ADD)\b", re.I | re.M)


def assert_read_only(query: str) -> None:
    """The audit only reads. Refuse anything that starts a line with a SPARQL Update keyword."""
    if _UPDATE.search(query):
        raise ValueError("audit SPARQL client is read-only")


def values_clause(var: str, terms: list[str], iri: bool = False) -> str:
    if iri:
        body = " ".join(f"<{t}>" for t in terms)
    else:
        body = " ".join(json.dumps(t) for t in terms)
    return f"VALUES ?{var} {{ {body} }}"


def batched(seq: list, n: int):
    for i in range(0, len(seq), n):
        yield seq[i : i + n]


# --------------------------------------------------------------------------------------------- caching
class JsonCache:
    """Tiny file cache for public API responses (never personal data: callers request only
    non-personal fields). Keyed by a sha256 of the request description."""

    def __init__(self, root: Path, refresh: bool = False):
        self.root = root
        self.refresh = refresh
        root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.root / (hashlib.sha256(key.encode()).hexdigest()[:32] + ".json")

    def get(self, key: str):
        p = self._path(key)
        if self.refresh or not p.exists():
            return None
        return json.loads(p.read_text())

    def put(self, key: str, value) -> None:
        p = self._path(key)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"key": key, "value": value, "saved_at": utc_now()}))
        tmp.replace(p)

    def get_value(self, key: str):
        got = self.get(key)
        return None if got is None else got["value"]


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=False, default=str))
    tmp.replace(path)


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def loaded_runs() -> dict:
    """Which build each :3040 dataset serves: the target of fuseki/databases/<name> plus the Fuseki
    process id, so a reload during an audit run is detected (the owners rebuild while we audit)."""
    db = DRKG_ROOT / "fuseki" / "databases"
    out: dict = {}
    for name in ("open_payments", "hc_incidents", "device_cyber", "hub"):
        link = db / name
        out[name] = link.resolve().name.split(".", 1)[-1] if link.exists() else None
    pid = DRKG_ROOT / "fuseki" / "fuseki.pid"
    out["fuseki_pid"] = pid.read_text().strip() if pid.exists() else None
    return out
