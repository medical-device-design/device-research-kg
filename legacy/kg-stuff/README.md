# PubMed → Medical Device Knowledge Graph (mdkg 1.0)

`mdkg` is a pipeline that turns PubMed into medical-device knowledge-graph data linked to the FDA MDKG (`http://medicaldevice.com/ontology/`). It does five things:

- **Ingests** PubMed from the NLM baseline and daily update files into a compressed Parquet/DuckDB index (about 2–6 ms per record per worker, 340–650 bytes per record).
- **Detects** medical-device publications with layered, evidence-backed signals.
- **Links** publications to existing FDA records by exact identifiers. Name matches are kept as candidates only.
- **Enriches** them with ClinicalTrials.gov and PubTator3.
- **Exports** compact, validated RDF ready to import into GraphDB.

**Local end-to-end workflow** (Raham's scraper outputs or NLM baseline/daily + E-utilities top-ups → validated RDF → local GraphDB → requirement queries): [LOCAL_KG_WORKFLOW.md](LOCAL_KG_WORKFLOW.md), wrapper `scripts/local_kg.sh`. Moving to the VM: [VM_TRANSFER_CHECKLIST.md](VM_TRANSFER_CHECKLIST.md). Ontology/extractor update pmx 2.0.0 (link statuses, derived MAUDE matches, reference citations) and migration: [MIGRATION_PMX_2.md](MIGRATION_PMX_2.md). FDA identifier audit: `scripts/audit_fda_identifiers.py`. New FDA release schema (bmedesign.org, profile `bmedesign-2026-10`) and the Jena/Fuseki import workflow: [FDA_BMEDESIGN_PROFILE.md](FDA_BMEDESIGN_PROFILE.md). Proposed MAUDE link acceptance criteria: [MAUDE_ACCEPTANCE_CRITERIA_PROPOSAL.md](MAUDE_ACCEPTANCE_CRITERIA_PROPOSAL.md).

Results, measurements and limitations: [IMPLEMENTATION_REPORT.md](IMPLEMENTATION_REPORT.md). The previous audit: [PUBMED_PIPELINE_AUDIT.md](PUBMED_PIPELINE_AUDIT.md). The legacy v0.6 engine (`pmkg`, package `pubmed_kg`) is unchanged and documented at the end of this file.

## Setup

```sh
cd KG-stuff
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-tested.txt && pip install --no-deps -e .
pytest -q                       # expected: all tests pass (legacy + mdkg)
```

Copy the example config next to the repository and edit the paths:

```sh
cp mdkg.example.json ../mdkg.json            # data_dir, fda_ttl_dir, limits
export MDKG_CONFIG=$PWD/../mdkg.json         # or pass --config to every command
export NCBI_API_KEY=...                      # optional; raises E-utilities rate to ~9/s
```

The FDA repository is only ever **read**: `fda_ttl_dir` points at `KG-Pipelines/FDA_Parse_TPLC_Pipeline/output/digest_ttl`.

### Recommended config for this Mac (M3, 16 GB RAM, ~32 GB free)

| Setting | Value | Why |
|---|---|---|
| `workers` | 4 | ~650 MB RAM per worker |
| `download_concurrency` | 3 | NCBI politeness |
| `reserve_free_gib` | 10 | Never starts work that would leave less free |
| `max_data_gib` | 18 | Hard cap for everything under `data_dir` |
| `metadata_profile` | `"compact"` for a full corpus, `"full"` for samples | Full corpus ≈ 28 GB full vs ≈ 14 GB compact (projected) |
| `abstracts` | `"transient"` | Abstracts are used in memory for detection, never stored |
| `keep_raw` | `false` | Each raw file is deleted after its partition is committed |

## One-time preparation

```sh
mdkg init --data-dir ../mdkg-data --fda-ttl-dir ../KG-Pipelines/FDA_Parse_TPLC_Pipeline/output/digest_ttl --write-config ../mdkg.json
mdkg plan          # list official baseline + update files (no downloads)
mdkg fda-build     # FDA catalog from the FDA Turtle (read-only), ~20 s
mdkg calibrate     # downloads 3 baseline files to tmp, computes background frequencies, deletes them (~2 min)
```

## Runs (every command is resumable; Ctrl-C or a crash loses at most the files in progress)

```sh
# smoke test (offline, synthetic fixtures)
mdkg ingest-local tests/fixtures_mdkg/baseline.xml tests/fixtures_mdkg/update.xml

# ~10k / 100k / 1M records: baseline files hold 30,000 records each
mdkg ingest --max-records 10000                       # one file
mdkg ingest --max-files 4                             # ~120k records, ~3 min with 4 workers
mdkg ingest --max-files 34                            # ~1.0M records, ~25 min, ~0.6 GB index
mdkg ingest --files pubmed26n1300.xml.gz,pubmed26n1301.xml.gz

# full baseline: refuses to start unless projected storage fits max_data_gib and the reserve
mdkg ingest --all

# daily updates (additions, revisions, deletions; idempotent)
mdkg update --all

# targeted E-utilities retrieval (recovery, top-ups, small sets); never overrides bulk records
mdkg fetch 39052134 41836285
mdkg fetch --esearch '"510(k)"[tiab]' --retmax 2000

# enrichment and linking (re-runnable at any time)
mdkg ctgov --device-sweep        # all ~77k DEVICE-intervention studies + NCTs cited in PubMed (~1 min)
mdkg pubtator --limit 20000      # device-relevant PMIDs first, 100 per request (~80 s per 20k)
mdkg link                        # FDA links, trial links, device relevance

# RDF and validation
mdkg export-rdf --out ../mdkg-data/rdf/my-export   # device scope by default; --scope all for every article
mdkg validate-rdf --rdf-dir ../mdkg-data/rdf/my-export

# inspect, rebuild, evaluate
mdkg status
mdkg reprocess --stale           # queue partitions built with an older detector/FDA catalog
mdkg bench ../mdkg-data/tmp/some-file.xml.gz
mdkg eval-sample --out ../mdkg-data/eval/new --per-stratum 40
mdkg eval-score labels.csv --out scores.json
mdkg link-sample --out ../mdkg-data/eval/links --n 60
```

### Stop / resume / inspect

- Stopping is always safe. A worker writes each file's partition to `index/_tmp/` and swaps it in atomically, and the SQLite ledger (`state/ledger.sqlite`) records the file as `done` only after that swap. Re-running the same command resumes.
- Only one ingest run can hold `state/ingest.lock`. Leftover temporary partitions from crashed runs are removed at start.
- `mdkg status` prints the ledger, index counts, link counts, disk usage, and measured bytes and seconds per record.

## Data layout (`data_dir`)

```
index/files/<source>/{articles,authors,mesh,pubtypes,ids,grants,keywords,chemicals,suppl,corrections,refs,databanks,deletions,evidence,regids,namecands,quarantine}.parquet
state/ledger.sqlite, state/pubtator.sqlite
fda/{records,product_codes,brands}.parquet, fda/dictionary.json, fda/catalog.json
ctgov/{studies,interventions,references,conditions}/data.parquet
pubtator/mentions/*.parquet          (mention strings stay here; never exported)
derived/{fda_links,trial_links,trial_fda_links,name_candidates,device_relevance}.parquet
rdf/<export>/{publications,links,trials,provenance}-*.nt.gz, ontology/pmx.ttl, graphdb/, manifest.json, validation.json
```

### Querying with DuckDB

```python
from mdkg import config, index
con = index.connect(config.load('../mdkg.json'))
con.sql("SELECT level, count(*) FROM device_relevance GROUP BY 1")
```

The available views are `articles`, `authors`, `mesh`, `evidence`, `regids`, `fda_links`, `trial_links`, `ct_studies`, `pt_mentions` and others. All views show only current record versions: deleted and superseded versions are excluded.

## Policies

- **Abstracts and full text** are never written to RDF. With `abstracts: "private"` they are also kept under `private/`, which is never exported.
- **FDA links** are asserted only for an exact identifier that is found in the FDA catalog and has regulatory context nearby (or an unambiguous format). Product codes are category associations. Name matches are review candidates only.
- **Canonical IRIs**: `https://pubmed.ncbi.nlm.nih.gov/{PMID}/`, `https://clinicaltrials.gov/study/{NCT}`, `http://id.nlm.nih.gov/mesh/{UI}`, `https://orcid.org/{id}`. FDA IRIs are copied from the FDA data. New terms live in `pmx:` (`http://medicaldevice.com/ontology/pubmed/`, declared in `resources/ontology/pmx.ttl`).
- **GraphDB**: each export contains `graphdb/README.md`, `repo-config.ttl` (a new test repository) and `load.sh`. Nothing is loaded automatically, and `fda-medical-kg` is never touched.

---

# Graph builder for pubmed-scraper outputs (`mdkg.scraperkg`)

Builds a validated RDF knowledge graph from the data folder written by
[pubmed-scraper](https://github.com/medical-device-design/pubmed-scraper) (Raham's scraper). It never contacts PubMed;
scraping stays in the scraper. **How to run it: `RUN_IN_VITRO.md`.** Results and limitations: `IN_VITRO_FINAL_REPORT.md`.
Remaining work: `NEXT_STEPS.md`. Future migration into the scraper repository: `RAHAM_REPOSITORY_INTEGRATION_PLAN.md`.

```
scraper data/raw/<topic>/<run>/ (efetch XML, PubTator3 batches, manifests)  -- read-only, verified against manifests
   -> metadata (mdkg.xmlparse) -> extraction: study models, model systems, endpoints, device types, materials, methods,
      standards, PubTator3 entities/relations -> FDA links (identifiers, product codes), IVD tests, MAUDE (levels)
   -> RDF release (publications-bNNN / candidates-bNNN / provenance named graphs), validated before it becomes rdf/current
```

```bash
bash scripts/run_in_vitro_demo.sh                          # 30-second end-to-end demo on the local sample
PY="python -m mdkg.scraperkg --config scraperkg.json"     # with PYTHONPATH=src or an installed package
$PY doctor | inspect | build | update | validate | stats | maude-check | graphdb-check | rollback | status
bash scripts/run_in_vitro_vm.sh --scraper-data ... --out ... --fda-catalog ...   # one-command build on the VM
bash scripts/scraperkg_weekly.sh scraperkg.json            # completion-aware weekly update
```

Dependencies (graph builder only, Python 3.10+): `requirements-scraperkg.txt`; tested versions in
`requirements-scraperkg-tested.txt`. Tests: `pytest tests/test_scraperkg.py`.

# Legacy engine: pubmed_kg v0.6 (unchanged)


**Version 0.6.0 integrates your supplied FDA ontology, a streaming FDA index, revision-bound device-link review, and an incremental local RDF query store.** Follow the [VM operating guide](docs/production-v06.md) for the complete automated count → JSON → verify → Turtle → verify → load workflow. Configure the actual FDA instance files; an ontology alone is not the FDA dataset. Full PubMed execution and near-100% medical-device recall remain unmeasured.

Schema-v2 automated count → JSON → verify → Turtle → verify workflow. See [coverage and acceptance contract](docs/coverage.md). No claim of near-100% semantic device recall is made without a representative labeled benchmark.

Working Python metadata ingestion, SQLite ledger, deletion-aware replacement, RDF/SHACL, separately retryable PubTator enrichment, and 12 tested SPARQL examples. FDA scrapers are outside scope. The team's FDA versions/deployment details are supplied context, not independently verified.

## Run

From this project directory (Python 3.10+):

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[test]'
pytest -q
pmkg integrated-demo --output integrated-results
pmkg acceptance --output acceptance-results
pmkg --state state/demo demo
pmkg --state state/demo verify
pmkg --state state/demo validate
pmkg --state state/demo query queries/02_device_recalls.rq --adapter-fixture
```

All demonstration records, PMIDs, grants, trial/device/recall resources, and review assertions are **synthetic**. This is an incomplete baseline sample. The demo writes `state/demo/demo.ttl` containing metadata plus synthetic adapter relationships; ordinary snapshots contain metadata and annotations only. No credentials are needed.

## Requirements and FDA inputs

To test complete frozen-inventory coverage, use the [guarded full-coverage test](docs/full-coverage-test.md). The local attempt stopped at the storage guard: about 70 GiB compressed sources versus 4.65 GiB free, before RDF/database overhead. A full reconstruction needs an adequately provisioned VM.

See the [audited requirements checklist](docs/requirements.md). The [FDA bundle](integration/fda/README.md) includes a real, bounded Turtle extract, your exact supplied canonical ontology plus a historical registry-derived snapshot, observed identifier/name predicates and live query results. Full text is disabled; abstracts/bodies are never exported.

## Operations

For the integrated production workflow use [production-v06.md](docs/production-v06.md). The lower-level corpus commands remain available: **`corpus-plan`, `corpus-run`, `corpus-update`, `corpus-status`, `corpus-enrich`, and `corpus-verify`**, as documented in [full-corpus.md](docs/full-corpus.md). The commands below use the original complete-snapshot engine for small, separate states. Do not use it for a full historical backfill or mix the two state types.

```sh
# Discover only; never downloads baseline automatically
pmkg discover --kind baseline > baseline-inventory.json
pmkg discover --kind updatefiles > update-inventory.json
# Selected historical file, not a complete reconstruction
pmkg download https://ftp.ncbi.nlm.nih.gov/pubmed/baseline/SELECT_ACTUAL_FILENAME.xml.gz --order 1 --md5 ACTUAL_MD5
# Or selected locally downloaded file (XML or gzip)
pmkg ingest /absolute/path/selected.xml.gz --order 1
# Complete, reviewed baseline-plus-updates inventory required
pmkg update --manifest manifest.json
pmkg verify
# Explicit top-up: order must be newer than all relevant prior sources
export NCBI_EMAIL='operator@example.org'
# Optional NCBI_API_KEY comes from environment; never commit it
pmkg fetch 19894120 --order 1000000
pmkg enrich --limit 10
pmkg enrich --limit 10 --refresh
pmkg export
pmkg validate
pmkg query queries/11_identifiers.rq
# Schema inspection is read-only; configuration is empty by default
pmkg inspect-mdkg --config config.example.json
# Candidate matches against an operator-supplied RDF extract
pmkg match --config actual-config.json --external mdkg-extract.ttl --output candidates.ttl
```

Replace the example filename and checksum with values from the official inventory/sidecar. This CLI fetches explicit PMID lists in batches of 200, not arbitrary search result sets. It avoids PubMed ESearch's first-10,000 retrieval limitation; for exhaustive historical acquisition use bulk baseline/update files. EFetch `retstart`/`retmax` paginate an explicitly selected/history set, not a way to bypass the PubMed search cap. Network calls have timeouts, bounded retries/backoff, and a conservative 3 requests/sec ceiling even with a key. Coordinate rates across processes sharing an IP/key. No full-text retrieval is implemented.

See [runbook](docs/runbook.md), [mapping](docs/mapping.md), [official sources](docs/sources.md), [query guide](queries/README.md), and [competency questions](docs/competency.md).

## Limits

This is a tested foundation, not a validated full-scale PubMed mirror. Journal and book citations are supported. Unknown XML fields or malformed records fail a source atomically instead of silently losing records. There is no remote graph-store writer, full-text ingestion, scheduler daemon, or automatic assertion of verified device identity. The corpus engine emits only changed articles, with 50-article partitions by default and explicit graph replacement/deletion manifests. The original snapshot engine still republishes its current graph. Measure VM IO, runtime and storage before a full historical run. Version 0.5 discovered the MDKG through the connected OKN service and verified bounded FDA queries against its served predicates. The catalog/native endpoint query timed out, and the full PubMed cross-graph join was not run. See the FDA bundle for namespace differences and observed mappings.

A mention does not establish causation, recall relevance, efficacy, or comprehensive research coverage. Annotation absence, failure and unavailability are distinct. PubTator entity co-occurrence does not establish a biomedical relation.
