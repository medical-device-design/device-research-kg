# scripts/

Owner: Session 1 — Foundation (see docs/PLAN.md §11). All scripts source `env.sh` (override
`DRKG_ROOT`, `JENA_HOME`, `FUSEKI_HOME`, `DRKG_PYTHON`, `DRKG_FUSEKI_PORT` as needed).

| Script | Purpose |
|---|---|
| `run.sh <key> full\|update [--no-load]` | one source: fetch → EDA → transform → validate → load (only if passed) → cursor + manifest. Contract: `sources/README.md` |
| `run_all.sh update\|full [--no-load]` | every source, then the hub; the batch entry point (no cron until the PI approves a schedule) |
| `vm_bootstrap.sh [--hub]` | idempotent VM setup under `/srv/medical-device-kg/work/device-research-kg/` (folders, repo clone, `.venv`) |
| `fuseki_3040.sh start\|stop\|restart\|status\|config\|add-dataset <name>\|remove-dataset <name>` | test Fuseki 5.2.0 on localhost:3040, read-only, `-Xmx4g`, one TDB2 per source + `hub` |

Query a dataset on the VM: `curl -s localhost:3040/open_payments/sparql --data-urlencode 'query=SELECT (COUNT(*) AS ?n) WHERE {?s ?p ?o}'`.
From a laptop: `ssh -L 3040:localhost:3040 hofstra-vm`, then open `http://localhost:3040/`.
