"""Read-only lookups in the EXISTING graphs, with an on-disk cache.

* FRINK medical-device-kg (QLever, public): VALUES batches of <= 150, >= 2.5 s apart, backoff on 429
  (``common.http`` honours Retry-After).
* clinical-trials-kg on the VM (:3032 /clinical-trials) and the legacy PubMed/FDA store (:3031).
Each lookup result is cached under ``<work>/cache/<name>.json`` so a re-run of the suite only re-asks for
IRIs it has not seen (pass ``refresh=True`` to re-check everything).
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

FRINK = "https://apps.okn.us/medical-device-kg/sparql"
TRIALS = "http://localhost:3032/clinical-trials/sparql"
LEGACY = "http://localhost:3031/mdkg-integrated/sparql"
BATCH = 150


class Remote:
    def __init__(self, cache_dir: Path, refresh: bool = False, endpoints: dict | None = None):
        from common.sparql import SparqlClient

        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.refresh = refresh
        self.endpoints = {"frink": FRINK, "trials": TRIALS, "legacy": LEGACY, **(endpoints or {})}
        self._clients: dict[str, SparqlClient] = {}
        self._client_cls = SparqlClient
        self.calls: dict[str, int] = {}
        self.seconds: dict[str, float] = {}

    def client(self, name: str):
        if name not in self._clients:
            url = self.endpoints[name]
            self._clients[name] = self._client_cls(
                url, timeout=600, min_interval=2.5 if "okn.us" in url else 0.0
            )
        return self._clients[name]

    def select(self, name: str, query: str) -> list[dict]:
        """Uncached read-only SELECT (timed)."""
        t0 = time.monotonic()
        rows = self.client(name).select(query)
        self.calls[name] = self.calls.get(name, 0) + 1
        self.seconds[name] = self.seconds.get(name, 0.0) + time.monotonic() - t0
        return rows

    def cached_select(self, name: str, query: str) -> list[dict]:
        h = hashlib.sha256(f"{name}\n{query}".encode()).hexdigest()[:20]
        f = self.cache_dir / f"q_{name}_{h}.json"
        if f.exists() and not self.refresh:
            return json.loads(f.read_text())
        rows = self.select(name, query)
        f.write_text(json.dumps(rows))
        return rows

    def existing(self, name: str, iris: list[str], cache: str, pattern: str = "?s ?p ?o") -> set[str]:
        """Subset of ``iris`` that occur as subject (``pattern``) in endpoint ``name``. Cached per IRI."""
        f = self.cache_dir / f"exists_{cache}.json"
        known: dict[str, bool] = {} if self.refresh or not f.exists() else json.loads(f.read_text())
        todo = sorted(i for i in set(iris) if i not in known)
        for i in range(0, len(todo), BATCH):
            batch = todo[i : i + BATCH]
            vals = " ".join(f"<{x}>" for x in batch)
            q = f"SELECT DISTINCT ?s WHERE {{ VALUES ?s {{ {vals} }} {pattern} }}"
            found = {r["s"] for r in self.select(name, q)}
            for x in batch:
                known[x] = x in found
            f.write_text(json.dumps(known))
        return {i for i in iris if known.get(i)}

    def values_query(
        self, name: str, template: str, values: list[str], cache: str, batch: int = BATCH
    ) -> list[dict]:
        """Run ``template`` (with one ``%s`` for VALUES content, already-formatted terms) over batches; cached
        per batch content."""
        rows: list[dict] = []
        vals = sorted(set(values))
        for i in range(0, len(vals), batch):
            chunk = vals[i : i + batch]
            q = template % " ".join(chunk)
            rows.extend(self.cached_select(name, q))
        return rows

    def stats(self) -> dict:
        return {"calls": dict(self.calls), "seconds": {k: round(v, 1) for k, v in self.seconds.items()}}
