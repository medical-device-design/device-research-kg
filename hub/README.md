# hub/

Owner: Session 5 — Hub & querying (see docs/PLAN.md §9, §11).

| Folder | What | Status |
|---|---|---|
| [`category_year/`](category_year/README.md) | product code × year table (Parquet/CSV + RDF summary in :3040 `hub`) | built |
| `search/` | SQLite FTS5 index over product codes, devices, companies, papers, studies, CVEs/CWEs, IMDRF codes | next |
| `web/` | FastAPI search box + one page per product code (VM `localhost:8090`) | next |
| `mcp/` | MCP server for Claude Desktop (find_entity, verified templates, read-only SPARQL) | next |
| `queries/` | verified SPARQL templates | next |

`python hub/build.py --mode full|update [--no-load]` rebuilds everything into
`$DRKG_ROOT/hub/{raw,out,runs}/<run-id>/`, loads the RDF summary into :3040 `hub` and points `hub/latest`
at the build. `scripts/run_all.sh` calls it after the sources.

VM environment: `$DRKG_ROOT/hub/venv` (`pip install -e repo[dev,hub] pydantic==2.10.6` — `mcp==1.6.0`
breaks with pydantic ≥ 2.11).
