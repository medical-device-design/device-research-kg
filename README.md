# Medical Device Hub (`device-research-kg`)

Device research, failures, fixes and funding, linked to the team's FDA + PubMed knowledge graphs.
Hofstra University senior design, *"Predicting What Comes Next"* (PubMed–FDA knowledge graph).

Look up an FDA **product code** (a device category, e.g. `DXY`) and see, year by year: research papers,
approvals (510(k)/PMA), devices (UDI), US adverse-event statistics, Canadian device incidents with
problem codes and severity, cybersecurity advisories and their fixes, and industry research funding.

**This repository holds code only — never data, abstracts or secrets.** Data stays on the team VM.

## What's in it
| Source key | Data | Status |
|---|---|---|
| `open_payments` | CMS Open Payments **research** payments that name a device (PY2021–2025) | in progress |
| `hc_incidents` | Health Canada Medical Device Incident extract (1998–2026) | in progress (local only until licence approved) |
| `device_cyber` | CISA ICS medical advisories (CSAF) + NVD CVE + MITRE CWE | planned |
| `hub` | product code × year table, search, category pages, MCP query tools | planned |

New graphs only **reference** the existing ones by IRI:
[medical-device-kg on FRINK](https://apps.okn.us/medical-device-kg/sparql) (FDA product codes, UDI,
510(k), PMA, MAUDE), clinical-trials-kg (NCT studies) and pubmed-kg (publications).

## Layout
```
common/    shared helpers: IRIs, identifiers, provenance, manifests, HTTP, N-Triples writer, Fuseki, SPARQL, validation
sources/   one folder per data source (fetch.py, transform.py, validate.py, ...) — contract in sources/README.md
hub/       product code × year table, search index, web app, MCP server, verified queries
eval/      benchmark questions, human review sheets, reports
tests/     pytest unit tests (no network) + small fixtures
scripts/   run.sh <key> full|update, run_all.sh, vm_bootstrap.sh, fuseki_3040.sh
docs/      PLAN.md (the spec), DATA_LICENSES.md, sources/<key>.md, WALKTHROUGH.md, TEST_REPORT.md, memo/
legacy/    the team's earlier prototype (KG-stuff), history preserved
```

## Quickstart (laptop)
```bash
git clone https://github.com/medical-device-design/device-research-kg.git
cd device-research-kg
python3 -m venv .venv && . .venv/bin/activate      # Python >= 3.10
pip install -e ".[dev]"
ruff check . && pytest
```

## Quickstart (team VM)
```bash
ssh hofstra-vm
cd /srv/medical-device-kg/work/device-research-kg/repo     # created by scripts/vm_bootstrap.sh
. ../.venv/bin/activate
scripts/fuseki_3040.sh status          # test SPARQL endpoint, localhost:3040, read-only
scripts/run.sh open_payments update    # fetch -> transform -> validate -> load (only if validation passes)
scripts/run_all.sh update              # every source
```
Each run writes `/srv/medical-device-kg/work/device-research-kg/<key>/runs/<run-id>/manifest.json`
(inputs + sha256, row counts, cursor, code git sha, test results) and `validation.json`.

## Links
- Spec: [docs/PLAN.md](docs/PLAN.md) · How to contribute: [CONTRIBUTING.md](CONTRIBUTING.md)
- Source plug-in contract: [sources/README.md](sources/README.md)
- Data licences: [docs/DATA_LICENSES.md](docs/DATA_LICENSES.md)

## Licence
Code: MIT ([LICENSE](LICENSE)). Data: per source, see [docs/DATA_LICENSES.md](docs/DATA_LICENSES.md).
