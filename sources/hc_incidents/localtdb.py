"""A throw-away TDB2 store built from the run's N-Triples so validation can ask SPARQL questions of the
*built graph* before anything is loaded into Fuseki :3040 (run.sh loads only after validation passes).

Uses Jena's ``tdb2.tdbloader`` / ``tdb2.tdbquery`` (JVM capped by DRKG_JVM_ARGS, default -Xmx4g).
Also usable against a live endpoint through ``common.sparql.SparqlClient`` (same ``select`` signature).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from common.validate import jena_tool


def jena_available() -> bool:
    return bool(jena_tool("tdb2.tdbloader") and jena_tool("tdb2.tdbquery"))


class RdflibStore:
    """Same select/count/drop interface as LocalTDB, in memory with rdflib. Used by the tests and, when
    Jena is not installed, by validate.py for small (fixture-sized) graphs only."""

    MAX_BYTES = 50_000_000

    def __init__(self, files: list[str | os.PathLike] | None = None, graph=None):
        from rdflib import Graph

        self.g = graph if graph is not None else Graph()
        for f in files or []:
            self.g.parse(str(f), format="nt" if str(f).endswith(".nt") else None)
        self.last_seconds = 0.0

    def select(self, query: str, max_limit: int | None = None) -> list[dict]:
        t0 = time.monotonic()
        rows = [{k: str(v) for k, v in r.asdict().items()} for r in self.g.query(query)]
        self.last_seconds = time.monotonic() - t0
        return rows

    def count(self, query: str) -> int:
        rows = self.select(query)
        return int(float(next(iter(rows[0].values())))) if rows and rows[0] else 0

    def drop(self) -> None:
        self.g = None


class LocalTDB:
    def __init__(self, location: str | os.PathLike):
        self.loc = Path(location)
        self.env = {**os.environ, "JVM_ARGS": os.environ.get("DRKG_JVM_ARGS", "-Xmx4g")}
        self.last_seconds = 0.0

    def load(self, files: list[str | os.PathLike]) -> float:
        loader = jena_tool("tdb2.tdbloader")
        if not loader:
            raise RuntimeError("tdb2.tdbloader not found (set JENA_HOME)")
        if self.loc.exists():
            shutil.rmtree(self.loc)
        t0 = time.monotonic()
        subprocess.run(
            [loader, "--loc", str(self.loc), *map(str, files)],
            check=True,
            env=self.env,
            capture_output=True,
            text=True,
        )
        return time.monotonic() - t0

    def select(self, query: str, max_limit: int | None = None) -> list[dict]:
        tool = jena_tool("tdb2.tdbquery")
        if not tool:
            raise RuntimeError("tdb2.tdbquery not found (set JENA_HOME)")
        with tempfile.NamedTemporaryFile("w", suffix=".rq", delete=False) as fh:
            fh.write(query)
            qfile = fh.name
        try:
            t0 = time.monotonic()
            r = subprocess.run(
                [tool, "--loc", str(self.loc), "--results=JSON", "--query", qfile],
                capture_output=True,
                text=True,
                env=self.env,
                timeout=1800,
            )
            self.last_seconds = time.monotonic() - t0
        finally:
            os.unlink(qfile)
        if r.returncode != 0:
            raise RuntimeError(f"tdbquery failed: {r.stderr[-2000:]}")
        data = json.loads(r.stdout)
        if "boolean" in data:
            return [{"boolean": data["boolean"]}]
        return [{k: v["value"] for k, v in b.items()} for b in data["results"]["bindings"]]

    def count(self, query: str) -> int:
        rows = self.select(query)
        if not rows or not rows[0]:
            return 0
        return int(float(next(iter(rows[0].values()))))

    def drop(self) -> None:
        shutil.rmtree(self.loc, ignore_errors=True)
