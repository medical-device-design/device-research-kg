# Local knowledge-graph workflow (ingest → validated RDF → local GraphDB → requirement queries)

This is the one workflow for both input paths:

- **A. Raham's `pubmed-scraper` outputs.** The folder holds `raw/<topic>/<run>/` plus `logs/*.status` and
  `logs/.pipeline.lock`. They go through `mdkg.scraperkg build|update` and become versioned, validated releases.
- **B. NLM PubMed baseline and daily update files**, with targeted E-utilities top-ups (`NCBI_API_KEY` is used when set).
  They go through the `mdkg` bulk engine (Parquet/DuckDB index plus ledger) and are exported as validated RDF.

Both paths load into the same local graph store and are checked by the same SPARQL queries (`queries/localkg/*.rq`). All
commands below were run on this Mac on 2026-10-25, from the project folder `~/Desktop/pubmed-pipeline`. The wrapper is
`KG-stuff/scripts/local_kg.sh`. Every step it runs is also shown as a plain command.

```
pubmed-pipeline/
  KG-stuff/                         this repository (.venv has the dependencies)
  external-readonly/pubmed-scraper  Raham's scraper, read-only clone (never modified)
  scraper-data-sample/              7,032 REAL in-vitro records in the scraper layout (local sample)
  known-positives-data/             40 REAL records known to cite FDA identifiers / NCT numbers
  mdkg-data/                        bulk index, ledger, FDA catalog, CT.gov cache, PubTator cache
  localkg-work/                     configs, releases, bulk RDF export, FDA subset, query reports
  graphdb-home/                     GraphDB data directory (docker volume)
```

## 0. Prerequisites and disk

- You need Python 3.10 or newer with the project dependencies (`KG-stuff/.venv`, or
  `bash KG-stuff/scripts/setup_scraperkg_env.sh`), and Docker for GraphDB.
- **Disk:** GraphDB refuses writes when less than 5% of the disk is free. On this 460 GB disk that means about 23 GB.
  Keep **at least 30 GB free**. The pipeline checks free space itself: scraperkg `reserve_free_gib`/`max_out_gib`, and the
  bulk engine's `reserve_free_gib`/`max_data_gib` (a baseline ingest refuses to start if its projected size does not fit).
  At the time of this run the disk had 24 GiB free (95% used), which is only just above the GraphDB threshold.
- The FDA knowledge-graph Turtle files are read from `../KG-Pipelines/FDA_Parse_TPLC_Pipeline/output/digest_ttl`
  (read-only).

## 1. Start a local GraphDB (once)

```bash
bash KG-stuff/scripts/local_kg.sh graphdb-up
# = docker run -d --name mdkg-graphdb -p 127.0.0.1:7200:7200 -v $PWD/graphdb-home:/opt/graphdb/home \
#     -e GDB_HEAP_SIZE=3g ontotext/graphdb:10.8.14
```

Use GraphDB **10.8.14 Free**, which needs no licence. GraphDB 11.x refused queries here with "No license was set". The
repository `mdkg-local` (ruleset `empty`, so there is no inference) is created on the first load. The workbench is at
http://localhost:7200.

If you have no Docker, set `STORE=oxigraph:$PWD/localkg-work/oxigraph` before any command below. The commands and queries
are the same, without a server.

## 2A. Raham's scraper outputs

```bash
cp KG-stuff/scraperkg.example.json localkg-work/invitro-config.json   # then edit; the one used here:
# {"scraper_data_dir": "../scraper-data-sample", "out_dir": "invitro-out", "fda_catalog_dir": "../mdkg-data/fda",
#  "fda_ttl_dir": "../../KG-Pipelines/FDA_Parse_TPLC_Pipeline/output/digest_ttl", "ctgov_dir": "../mdkg-data/ctgov",
#  "scraper_repo_dir": "<scraper checkout, for logs/*.status and .pipeline.lock>", "topic": "in_vitro",
#  "workers": 4, "reserve_free_gib": 5, "max_out_gib": 3}

M="KG-stuff/.venv/bin/python -m mdkg.scraperkg --config localkg-work/invitro-config.json"
$M doctor && $M inspect                 # read-only checks of the scraper folder
$M ctgov-fetch                          # optional: cache CT.gov studies for NCT numbers found (adds registryVerified)
$M build                                # first time
bash KG-stuff/scripts/local_kg.sh load localkg-work/invitro-out/rdf/current   # LOAD_CANDIDATES=1 adds review-only graphs

# every week after the scraper run (no-op if nothing changed; skipped while the scraper runs or its topic FAILED):
bash KG-stuff/scripts/local_kg.sh scraper localkg-work/invitro-config.json
```

How `update` stays compatible with Raham's current workflow (`run_pipeline.sh`, upstream `1e9917b`):

| Situation | What happens |
|---|---|
| `logs/.pipeline.lock` held (flock), or `.pipeline.lock.d/pid` names a live process, or an unfinished run folder was modified less than 6 h ago | `skipped`; nothing changes |
| Newest `*.status` reporting the topic says `in_vitro=FAILED` | `skipped` with the reason `all.status: last in_vitro result is 'FAILED'` |
| `in_vitro=OK` or `PARTIAL`, even when the overall `status=PARTIAL` because another topic failed | builds |
| Older single-topic `logs/in_vitro.status` | still read |
| Nothing new | `unchanged`; the active release is kept |
| Records changed or corrected | Only changed records are re-rendered and only changed graph files are replaced. The new release is validated in staging before `rdf/current` switches, and a delta plus `apply-delta.sh` are written |
| A publication disappears | Tombstone. A drop above 5% / 50 records is refused unless you pass `--allow-removals` |
| Interrupted build (Ctrl-C, crash) | The staging release is discarded and the active release is untouched. Rerun the same command |
| Bad release | `$M rollback`, then `local_kg.sh load .../rdf/current` |

The wrapper reloads only after a new release becomes active. Each load replaces its named graphs
(`urn:mdkg:scraper:<topic>:<file>`) and clears graphs of the same topic that the release no longer contains, so GraphDB
always holds exactly the active release.

**Full dataset (Raham's ~60–69k records, not available locally).** Run this on the machine that has the scraper data:

```bash
bash KG-stuff/scripts/run_in_vitro_vm.sh --scraper-data ~/mdkg/pubmed-scraper/data --scraper-repo ~/mdkg/pubmed-scraper \
     --out ~/in_vitro_kg --fda-catalog ~/fda-catalog --fda-ttl /path/to/digest_ttl
STORE=graphdb:http://localhost:7200/mdkg-local bash KG-stuff/scripts/local_kg.sh load ~/in_vitro_kg/graph/rdf/current
```

## 2B. NLM baseline / daily files with E-utilities top-ups

```bash
export NCBI_API_KEY=...                 # optional; never printed. 10 requests/s with a key, 3/s without
B="KG-stuff/.venv/bin/mdkg --config localkg-work/mdkg-local.json"
$B ncbi-check                           # {"api_key": "set|not set", "ncbi_rate_limit_per_second": ..., "key_accepted": ...}
$B plan                                 # lists baseline/update files and projected storage; downloads nothing
$B update --max-files 1                 # newest daily file(s): additions, revisions, deletions (resumable, idempotent)
$B ingest --max-files 2                 # baseline files (30k records each); the full baseline refuses to start without disk
$B fetch --esearch '<query>' --retmax 500   # E-utilities top-up; never overrides a newer bulk record
$B link && $B ctgov && $B pubtator --limit 5000
$B export-rdf --out localkg-work/bulk-rdf && $B validate-rdf --rdf-dir localkg-work/bulk-rdf
bash KG-stuff/scripts/local_kg.sh load localkg-work/bulk-rdf
# or all of the above in one go (N update files + optional top-up query):
bash KG-stuff/scripts/local_kg.sh bulk localkg-work/mdkg-local.json 1 '<query>'
```

How each requirement is handled:

- **Provenance.** Every publication carries its source file or E-utilities request, its version and its ingest time. The
  ledger (`mdkg-data/state/ledger.sqlite`) records every file with its sha256 and status.
- **Deduplication.** There is one row per PMID. The newest bulk version wins, and E-utilities records never replace a newer
  bulk record.
- **Corrections.** A revised record replaces the older version.
- **Deletions.** `DeleteCitation` entries in the daily files remove the PMID from the index and the export. The run below
  applied 19 deletions.

The bulk export uses the graphs `urn:mdkg:pubmed:{publications,fda-trial-links,clinicaltrials,provenance}` and, with
`LOAD_CANDIDATES=1`, `urn:mdkg:pubmed:review-candidates`.

## 3. FDA / MAUDE subset

```bash
bash KG-stuff/scripts/local_kg.sh fda ../KG-Pipelines/FDA_Parse_TPLC_Pipeline/output/digest_ttl \
     localkg-work/invitro-out/rdf/current known-positives-out/rdf/current localkg-work/bulk-rdf
```

This writes the graph `urn:mdkg:fda:subset`. It contains the complete MAUDE, product classification, De Novo, HDE, IVD and
CLIA files, plus only the 510(k), PMA and PMA-supplement records that the loaded releases reference. Here that was
329,633 triples covering 1,678 referenced FDA IRIs. Rerun it after loading new releases.

## 4. Requirement queries

```bash
bash KG-stuff/scripts/local_kg.sh check localkg-work/requirements-report.json     # all 14 queries, JSON + printed tables
bash KG-stuff/scripts/local_kg.sh query KG-stuff/queries/localkg/maude_derived_device_match.rq
```

| Query file | Shows |
|---|---|
| `metadata_coverage` | title, journal, date, publication type, MeSH, grants, DOI, PMCID, NCT counts |
| `pubtator_entities` | publications with PubTator3 chemicals, diseases, genes, cell lines, … |
| `no_abstract_or_fulltext_predicates` | must be 0: abstracts and full text are never exported |
| `trials_linked`, `trial_examples` | NCT → `https://clinicaltrials.gov/study/NCT…`, link method, registry verification |
| `fda_links_by_status`, `fda_link_examples_with_fda_graph` | exact identifiers stated in the paper (asserted), product-code categories, and (only if enabled) FDA documents cited in reference lists, kept apart; FDA names joined |
| `candidates_kept_separate`, `candidate_levels` | candidates only in candidate graphs; strong/weak levels |
| `maude_same_product_code_category`, `maude_derived_device_match`, `maude_candidate_device_strong`, `maude_report_cited` | the MAUDE relationship kinds (see `MAUDE_ACCEPTANCE_CRITERIA_PROPOSAL.md`) |
| `trial_link_status` | every trial link must say `asserted` (both generators) |
| `link_status_summary`, `machine_extracted_provenance`, `deprecated_terms_absent` | how each statement was obtained; rule-based findings carry their extractor version; no pmx 1.x terms remain |
| `graphs` | triples per named graph |

## 5. Policies

- **No abstracts or full text in the graph.** Abstracts are only kept transiently for extraction
  (`"abstracts": "transient"`). Validation fails if abstract text leaks, and the query above must return 0.
- **Full-text ingestion is disabled.** There is no PMC code path. It stays off until PMC Open Access eligibility and
  per-article licence checks are implemented and approved.
- **Link statuses (pmx 2.0.0).** Every link or finding says how it was obtained (`pmx:linkStatus`): `asserted` (exact
  identifier stated in the paper), `category` (labeled product code), `derived` (rule-based MAUDE device match from an
  asserted FDA identifier; not stated by the paper), `machine-extracted` (rule-based findings, with the extractor version),
  `text-mined` (PubTator3), `cited-in-references` (FDA document in the reference list; off by default), `candidate`
  (review only, separate graphs, not loaded by default). See `MIGRATION_PMX_2.md`.
- **Reference-list FDA citations** are extracted but not exported unless `reference_citations: true` (scraper config) or
  `rdf_reference_citations: true` (bulk config). They never count as device links or device evidence.
- **Secrets.** `NCBI_API_KEY` comes only from the environment and is redacted from errors and logs (tested). It is never
  written to configs or reports.

## 6. Human review (no AI labels are used as gold)

```bash
# extraction: review/extraction-human-sample-v1 (100 records), fill annotation_template.csv, then
KG-stuff/.venv/bin/python -m mdkg.scraperkg --config localkg-work/invitro-config.json eval-extraction \
    --reference review/extraction-human-sample-v1/annotation_template.csv
# links: review/links-human-sample-{invitro,known-positives}-v1 (137 / 79 rows), two reviewers fill copies independently, then
KG-stuff/.venv/bin/python -m mdkg.scraperkg --config localkg-work/invitro-config.json eval-links \
    --labels reviewer1.csv --second reviewer2.csv --key review/links-human-sample-invitro-v1/link_key_HIDDEN_from_reviewers.json
```

Run these from `KG-stuff/` (the `review/` paths are relative to it). `eval-links` reports precision with a Wilson 95%
interval for each kind and level, plus Cohen's κ when `--second` is given. Reviewers must not open the `*_HIDDEN_*` files.

## 7. New FDA release (bmedesign.org) and Fuseki

For the rebuilt FDA graph (`https://bmedesign.org/medical-device-kg/…`, files listed in a load manifest), see
`FDA_BMEDESIGN_PROFILE.md`. It covers:
- the `fda_profile`, `fda_manifest` and `fda_sample_files` settings;
- `--fda-profile bmedesign-2026-10` for `mdkg.localkg` queries;
- `python -m mdkg.localkg load-fda-release` for a server-less local store;
- `python -m mdkg.fusekiload` for a new Jena TDB2 store served read-only by Fuseki;
- how full FDA datasets are kept apart from MAUDE/UDI samples.

