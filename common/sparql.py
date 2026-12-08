"""Read-only SPARQL access to the test endpoint (:3040), FRINK and the legacy :3031 store.

``assert_read_only`` rejects any SPARQL Update keyword (after removing comments, strings and IRIs, so
``?insert`` or ``"drop"`` do not trigger it). ``ensure_limit`` adds/caps a LIMIT on SELECT queries.
FRINK is a shared public service: batch VALUES ≤ 200, sleep 2–3 s between calls, back off on 429.
"""

from __future__ import annotations

import re
import time

from common.http import make_session

LOCAL_3040 = "http://localhost:3040/{dataset}/sparql"
LEGACY_3031 = "http://localhost:3031/mdkg-integrated/sparql"
FRINK_MDKG = "https://apps.okn.us/medical-device-kg/sparql"

UPDATE_KEYWORDS = ("INSERT", "DELETE", "LOAD", "CLEAR", "DROP", "CREATE", "COPY", "MOVE", "ADD")
_UPDATE_RE = re.compile(r"(?<![?$:\w])(" + "|".join(UPDATE_KEYWORDS) + r")\b", re.IGNORECASE)
_STRIP_RE = re.compile(
    r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'|<[^<>\s]*>|#[^\n]*'
)
_LIMIT_RE = re.compile(r"\bLIMIT\s+(\d+)\s*(?:OFFSET\s+\d+\s*)?$", re.IGNORECASE)
_SELECT_RE = re.compile(r"\bSELECT\b", re.IGNORECASE)

FRINK_MIN_INTERVAL = 2.5
FRINK_VALUES_BATCH = 200


class ReadOnlyViolation(ValueError):
    pass


def _strip(query: str) -> str:
    return _STRIP_RE.sub(" ", query)


def assert_read_only(query: str) -> str:
    m = _UPDATE_RE.search(_strip(query))
    if m:
        raise ReadOnlyViolation(f"update keyword {m.group(1).upper()!r} not allowed (read-only)")
    return query


def ensure_limit(query: str, max_limit: int = 1000) -> str:
    """Append ``LIMIT max_limit`` to a SELECT without one; lower a larger trailing LIMIT."""
    q = query.rstrip().rstrip(";")
    if not _SELECT_RE.search(_strip(q)):
        return q
    m = _LIMIT_RE.search(q)
    if m is None:
        return f"{q}\nLIMIT {max_limit}"
    if int(m.group(1)) > max_limit:
        return q[: m.start(1)] + str(max_limit) + q[m.end(1) :]
    return q


def endpoint(name: str, dataset: str | None = None) -> str:
    if name == "local":
        if not dataset:
            raise ValueError("local endpoint needs a dataset name")
        return LOCAL_3040.format(dataset=dataset)
    return {"frink": FRINK_MDKG, "legacy": LEGACY_3031}.get(name, name)


class SparqlClient:
    def __init__(self, url: str, timeout: float = 120, min_interval: float | None = None):
        self.url = url
        polite = FRINK_MIN_INTERVAL if "okn.us" in url else 0.0
        self.session = make_session(
            min_interval=polite if min_interval is None else min_interval, timeout=timeout
        )
        self.timeout = timeout

    def select(self, query: str, max_limit: int | None = None) -> list[dict]:
        """Run a read-only SELECT/ASK; returns rows as {var: value-string}. ASK returns [{'boolean': ..}]."""
        assert_read_only(query)
        if max_limit:
            query = ensure_limit(query, max_limit)
        t0 = time.monotonic()
        r = self.session.post(
            self.url,
            data={"query": query},
            headers={"Accept": "application/sparql-results+json"},
            timeout=self.timeout,
        )
        r.raise_for_status()
        self.last_seconds = time.monotonic() - t0
        data = r.json()
        if "boolean" in data:
            return [{"boolean": data["boolean"]}]
        return [{k: v["value"] for k, v in b.items()} for b in data["results"]["bindings"]]

    def count(self, query: str) -> int:
        """Run a query whose first row's first value is a number (e.g. SELECT (COUNT(*) AS ?n))."""
        rows = self.select(query)
        if not rows:
            return 0
        return int(float(next(iter(rows[0].values()))))


def values_batches(items: list[str], size: int = FRINK_VALUES_BATCH):
    for i in range(0, len(items), size):
        yield items[i : i + size]
