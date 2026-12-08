# hub/

Owner: Session 5 — Hub & querying (see docs/PLAN.md §9, §11).

| Folder | What | Status |
|---|---|---|
| [`category_year/`](category_year/README.md) | product code × year table (Parquet/CSV + RDF summary in :3040 `hub`) | built |
| `details.py` | per-code lists for the pages (recalls, 510(k)s, PMAs, GUDID brands, MDR problems, papers; cyber candidate links + CVEs; Open Payments studies / payers / devices) → `hub.sqlite` | built |
| [`search/`](search/README.md) | SQLite FTS5 index: product codes, GUDID brands, companies, 510(k)/PMA, papers, new-source entities (CVEs/CWEs, studies, IMDRF, Canadian devices) | built |
| [`web/`](web/README.md) | Door 1: FastAPI search box + one page per product code, entity pages (VM `127.0.0.1:8090`) | running |
| [`mcp/`](mcp/README.md) | Door 2: MCP server for Claude Desktop (find_entity, category_summary, verified templates, read-only SPARQL, schema) | tested over SSH |
| `queries/` | Door 3: 42 verified SPARQL templates with expected-shape checks (`python -m hub.queries.verify`) | all verified (FDA, papers, hub, Health Canada, Open Payments, cyber) |

Benchmark (60 questions, gold answers from verified SPARQL): [`eval/reports/benchmark.md`](../eval/reports/benchmark.md).

Open a tunnel and browse: `ssh -N -L 8090:localhost:8090 hofstra-vm`, then http://localhost:8090.

`python hub/build.py --mode full|update [--no-load]` rebuilds everything into
`$DRKG_ROOT/hub/{raw,out,runs}/<run-id>/`, loads the RDF summary into :3040 `hub` and points `hub/latest`
at the build. `scripts/run_all.sh` calls it after the sources.

VM environment: `$DRKG_ROOT/hub/venv` (`pip install -e repo[dev,hub] pydantic==2.10.6` — `mcp==1.6.0`
breaks with pydantic ≥ 2.11).
