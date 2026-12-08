"""Polite HTTP: retries with exponential backoff on 429/5xx (honours Retry-After) and a minimum
interval between requests per session. No personal data in headers or URLs."""

from __future__ import annotations

import hashlib
import os
import threading
import time
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = "device-research-kg/0.1 (+https://github.com/medical-device-design/device-research-kg)"
RETRY_STATUS = (429, 500, 502, 503, 504)


class PoliteSession(requests.Session):
    """``requests.Session`` that waits ``min_interval`` seconds between requests."""

    def __init__(self, min_interval: float = 0.0, timeout: float = 60.0):
        super().__init__()
        self.min_interval = min_interval
        self.default_timeout = timeout
        self._last = 0.0
        self._lock = threading.Lock()

    def request(self, method, url, **kwargs):  # type: ignore[override]
        kwargs.setdefault("timeout", self.default_timeout)
        with self._lock:
            wait = self._last + self.min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
        return super().request(method, url, **kwargs)


def make_session(
    min_interval: float = 0.5,
    retries: int = 6,
    backoff_factor: float = 2.0,
    timeout: float = 60.0,
    headers: dict | None = None,
) -> PoliteSession:
    """Session with urllib3 Retry: backoff_factor * 2**(n-1) seconds (2, 4, 8, ...), capped at 120 s;
    Retry-After is respected on 429/503. Examples: NVD without key -> min_interval=6."""
    s = PoliteSession(min_interval=min_interval, timeout=timeout)
    retry = Retry(
        total=retries,
        connect=retries,
        read=retries,
        status=retries,
        backoff_factor=backoff_factor,
        backoff_max=120,
        status_forcelist=RETRY_STATUS,
        allowed_methods=frozenset({"GET", "HEAD", "POST", "OPTIONS"}),
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_maxsize=4)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    s.headers.update({"User-Agent": USER_AGENT, **(headers or {})})
    return s


def download(session: requests.Session, url: str, dest: str | os.PathLike, chunk: int = 1 << 20) -> dict:
    """Stream ``url`` to ``dest`` (atomic rename). Returns {path, bytes, sha256, last_modified, etag}."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    h = hashlib.sha256()
    size = 0
    with session.get(url, stream=True) as r:
        r.raise_for_status()
        with open(tmp, "wb") as fh:
            for block in r.iter_content(chunk_size=chunk):
                fh.write(block)
                h.update(block)
                size += len(block)
        meta = {"last_modified": r.headers.get("Last-Modified"), "etag": r.headers.get("ETag")}
    os.replace(tmp, dest)
    return {"path": str(dest), "url": url, "bytes": size, "sha256": h.hexdigest(), **meta}
