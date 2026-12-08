# Integration plan: graph builder → `medical-device-design/pubmed-scraper`

Status (2026-10-23): **plan only.** Nothing has been migrated, committed, branched, pushed or opened as a PR. The graph builder
lives and is tested in our local repository (`KG-stuff/src/mdkg/scraperkg/`). Raham's repository was cloned read-only to
`../external-readonly/pubmed-scraper`; `git fetch` on 2026-10-23 shows no change since commit `5200fed`
("Changed libraries to use the VM version"). The clone has no local modifications.

## 1. What Raham's repository implements (v0.1.0, standard library only)

| Area | Implementation | Assessment |
|---|---|---|
| Acquisition | E-utilities client: 3/10 req/s, retries on 429/5xx, `tool`/`email`, API key never logged; POST efetch, 200 PMIDs/batch | Keep. |
| Topics | `topics.toml`: `(device_filter) AND (topic)`; `in_vitro` = `"Equipment and Supplies"[MeSH Major Topic] AND ("in vitro"[tiab] OR "In Vitro Techniques"[MeSH Terms])`; 68,832 matches on 2026-10-22 | Keep. |
| Full fetch | date-window halving under the 9,999 ESearch cap | Keep. |
| Updates | `fetch --update` by mdat since last run − 1 day; refuses if the query changed; `--auto` | Correct semantics. Deletions / papers that stop matching are only reflected by a newer full run. |
| Run contract | `data/raw/<topic>/<YYYYMMDD-HHMMSS>/efetch-NNNNN.xml`, `pmids.txt`, `manifest.json` **written last** (mode, base_run, query, per-file bytes + sha256) | Our reader relies on this contract and verifies it. |
| Dataset assembly | `runs.chain`: latest finished run + its updates; newest copy wins | Mirrored, with one deliberate difference (§7). |
| PubTator3 | resumable batches under `<run>/pubtator/`, manifest written last; per-paper aggregation keeps unnormalized mentions | Read as-is. |
| Processed tables | `papers.jsonl`, CSVs, `summary.json` (written last), rewritten in place by `parse` | Supported as fallback with a stability check. |
| FDA numbers | regex `(DEN\d{6}|K\d{6}|P\d{6})`, no context, no HDE/N-PMA/supplements | Our extractor reports agreement with it (0 numbers in the 7,032-record sample for both). |
| Scheduling | `scripts/run_pipeline.sh` with `flock` (or lock dir + pid), `logs/<target>.status` (since `1e9917b`: `all.status` with `status=`, `finished=` and one `<topic>=OK\|PARTIAL\|FAILED` line per topic), `logs/.pipeline.lock`, cron Sunday 02:00 | Our `update` reads every status file and the lock read-only and builds only when the newest result for its topic is OK/PARTIAL (`scraper_gate` in `build.py`). |
| Knowledge graph | none | Gap we fill. |

## 2. What our local graph builder implements (final state)

`scraper runs → integrity-checked reader → metadata → extraction → FDA / IVD / MAUDE linking → validated RDF release`

* Reader: finished full/update chains only (sample runs never replace the dataset), manifest size + sha256 verification for
  efetch and PubTator files, unfinished PubTator skipped, processed tables only when stable, newest copy / newest annotation
  wins, superseded copies skipped, empty runs handled.
* Extraction (frozen taxonomy, `taxonomy.py`): study models, experimental systems, endpoints (with assay evidence), device
  types, materials (MeSH-resolved), methods, standards; PubTator3 entities/relations; biomarker candidates.
* Linking: exact FDA identifiers (asserted), labeled product codes (confirmed category), product-code candidates with
  strong/weak/rejected levels and signals, IVD home-use tests, MAUDE report citations, MAUDE device matches
  (verified / strong candidate / rejected), NCT numbers → `https://clinicaltrials.gov/study/NCT…` trial nodes with link provenance
  and registry verification from the CT.gov cache (`trials.py`, `ctgov-fetch`).
* Releases: per-record content hashes, file-level reuse, staging release validated **before** activation, atomic switch of
  `rdf/current`, rollback, deltas + GraphDB apply scripts, tombstones, removal guard, completion-aware `update`.
* Validation: RDF, vocabulary, FDA IRIs, canonical product-code IRIs, provenance, broken references, conflicting types,
  candidate/confirmed separation, duplicates, stale triples (cache comparison + re-render), SHACL, abstract-leak check;
  `graphdb-check` (full temporary load + queries), `maude-check`.
* Commands: `demo doctor inspect build update validate stats maude-check graphdb-check rollback status review-template
  eval-extraction fda-build fda-extra ctgov-fetch link-review-template eval-links`. 50 tests (`tests/test_scraperkg.py`).
* Local knowledge graph (`src/mdkg/localkg.py`, standard library + optional pyoxigraph): loads scraperkg releases and bulk
  exports into GraphDB 10.8 Free (or an on-disk Oxigraph store) as one named graph per file, adds the referenced FDA/MAUDE
  subset, and runs the requirement SPARQL queries in `queries/localkg/`. It stays in our repository; it is not proposed for
  Raham's repository. Workflow: `LOCAL_KG_WORKFLOW.md`.

## 3. Overlap and decisions

| Function | Scraper | Ours | Decision |
|---|---|---|---|
| PubMed search/fetch, updates, scheduling | yes | bulk-file engine `mdkg` (not used here) | **Scraper owns it.** The graph builder never contacts PubMed or PubTator. |
| PubTator3 download | yes | `mdkg pubtator` | **Scraper owns it.** |
| XML parsing | `parse.py` (ElementTree, ~25 fields) | `mdkg.xmlparse` (lxml iterparse, ~60 fields incl. refs, corrections, OtherID) | Keep both; ours feeds the graph only. |
| FDA number detection | regex | context-aware `identifiers.py` | Graph uses ours; optional later PR could reuse it in the scraper. |
| RDF, ontology, FDA/MAUDE, validation, GraphDB | none | `scraperkg` + `pmx` | **New in the scraper repo.** |

## 4. What stays in our repository

`mdkg.ingest`, `index`, `link`, `ctgov`, `pubtator.run`, `evaluate`, `bench`, `calibrate`, `status`, `mdkg.cli`, DuckDB
dependencies, the legacy `pubmed_kg` engine, and the bulk-ingestion data folders. The FDA repository stays a read-only input.

## 5. What to add to Raham's repository (minimum set, verified by an import-isolation run on a clean Python 3.10 venv)

```
kgbuild/                                   # sibling of pubmed_scraper/; the scraper stays stdlib-only
  __init__.py __main__.py cli.py config.py source.py taxonomy.py invitro.py extract.py pcmatch.py
  fdaextra.py rdfout.py build.py validate.py extract_eval.py       # = src/mdkg/scraperkg/*
  core/                                    # the 10 shared modules the builder imports (nothing else from mdkg)
    xmlparse.py detect.py lexicon.py meshvocab.py identifiers.py pubtator.py util.py config.py
    rdf.py      (only constants, iri/lit/h/safe, _shacl are used; split into rdfterms.py during migration)
    fdacatalog.py
  resources/vocab/device-mesh-2026.json  resources/vocab/invitro-mesh-2026.json
  resources/ontology/pmx.ttl  resources/ontology/pmx-shapes.ttl
  queries/maude_join.rq invitro_endpoints_by_material.rq confirmed_vs_candidate_links.rq
scripts/
  build_graph.sh            (= scraperkg_weekly.sh)   run_in_vitro_vm.sh   setup_kg_env.sh (= setup_scraperkg_env.sh)
  build_invitro_vocab.py    build_pmx_ontology.py     (regenerate resources from the NLM MeSH descriptor file)
tests/
  test_kgbuild.py + fixtures_kgbuild/      (= tests/test_scraperkg.py + tests/fixtures_scraperkg, all synthetic)
requirements-kg.txt          (= requirements-scraperkg.txt; separate from the scraper's empty requirements.txt)
docs/RUN_KG.md               (= RUN_IN_VITRO.md, paths adjusted)
```

Import change needed when moving: `from .. import xmlparse` → `from .core import xmlparse` (mechanical; no logic change).
`pubtator.py` and `rdf.py` already import DuckDB lazily, so the copied modules work without it (verified: 44 tests pass in a
venv that has only `requirements-scraperkg.txt` + pytest).

## 6. Dependencies

| Package | Why | Tested |
|---|---|---|
| lxml | streaming XML parse, canonical-XML content hashes | 6.1.3 |
| pyarrow | catalog and analysis tables (Parquet) | 26.0.0 on Python 3.14; **25.0.1 on Python 3.10** (26 needs ≥ 3.11) |
| pyoxigraph | FDA TTL streaming, RDF parsing, MAUDE/GraphDB checks | 0.5.12 / 0.5.13 |
| pyshacl, rdflib | SHACL sample in `validate` | 0.40.1 / 7.6.0 |

Python ≥ 3.10. `requirements-scraperkg.txt` uses ranges; `requirements-scraperkg-tested.txt` records exact versions.

## 7. Input/output schema compatibility

Inputs (read-only): `raw/<topic>/<run>/{manifest.json, pmids.txt, efetch-*.xml, pubtator/{manifest.json, batch-*.json}}`,
optionally `processed/<topic>/<run>/{papers.jsonl, entities.csv, relations.csv, summary.json}`, and `logs/<topic>.status`
plus the run lock (`logs/.<topic>.lock` / `.lock.d/pid`).

Deliberate differences from the scraper's `parse` defaults, all for safety:
1. `sample` runs are never picked automatically (`include_sample_runs` to override) — otherwise a `fetch --limit 200`
   quick look would shrink the graph to 200 papers.
2. Files must match the manifest (size + sha256) — a partially copied or modified run is refused, not half-read.
3. An unfinished PubTator folder is ignored until its manifest exists.
4. More than max(50, 5%) publications disappearing in one build is refused unless `--allow-removals`.

Outputs live in a separate `out_dir` (validated to be outside `data/`). Abstracts never leave memory.

Still unverified against the VM (no access from this session): the exact folder (`~/mdkg/pubmed-scraper/data/in_vitro` was
given; the scraper writes `data/raw/in_vitro`), the real run history, and any VM-local changes. `inspect` reports exactly
what it finds and is the first command to run there.

## 8. Ontology alignment

* One extension namespace `pmx:` = `http://medicaldevice.com/ontology/pubmed/` (owl:versionInfo 1.2.0; 33 classes,
  115 properties, controlled individuals for endpoints, model systems, device types, methods), generated by
  `scripts/build_pmx_ontology.py`. FDA classes/properties stay `ex:`; FDA, MAUDE report/device, IVD and CLIA IRIs are copied
  from the FDA TTL (validated to exist; product codes use one canonical IRI form).
* MAUDE semantics kept apart: same product category (confirmed product code), candidate category (product-code
  candidates), verified commercial device (exact FDA identifier + trade name + product code agree with a MAUDE device),
  candidate commercial device (brand alias + product-code agreement), explicit report reference.
* Decisions needed from the graph owners: where `pmx:` is published, the single canonical product-code IRI form, whether
  MAUDE device resources (normalized brand strings) will get manufacturer/product-code properties, GraphDB repository naming.

## 9. Testing requirements for the migration

* Port the 44 tests and synthetic fixtures; run them on the VM's Python before merging.
* Keep the import-isolation check (builder imports with `duckdb`/`requests` unavailable).
* Add a contract test that runs the scraper's own `parse` on its fixtures and then `kgbuild` with `source: processed`.
* On the VM before merging: `run_in_vitro_vm.sh --smoke-only`, then the full run, `validate`, `graphdb-check`, `maude-check`.

## 10. Risks / merge conflicts

* `requirements.txt` must stay empty for the scraper; graph dependencies go into `requirements-kg.txt`.
* `.gitignore`: add the graph output folder (e.g. `kg-out/`).
* `run_pipeline.sh` must NOT call the graph build inline (a graph failure must never mark the scrape FAILED); use the separate
  wrapper / crontab line.
* PubTator identifier formats drift (we found `CVCL:0409` replacing `CVCL_0409`); keep the entity-IRI tests.
* README advice "delete old run folders by hand once a newer full run has finished": deleting a full run that update runs
  still reference makes `chain()` fail; our build then refuses and keeps the current graph (documented in RUN guide).

## 11. Suggested pull requests (each passes the scraper's own `python -m unittest discover -s tests` unchanged)

1. **core + resources + requirements-kg.txt + import-isolation test** (no behaviour change for the scraper).
2. **reader + extraction + tables** (`source.py`, `taxonomy.py`, `invitro.py`, `extract.py`, `pcmatch.py`, `fdaextra.py`,
   `build.py` without RDF) + contract test.
3. **RDF releases + validation + GraphDB artifacts** (`rdfout.py`, `validate.py`, ontology, shapes, queries).
4. **operations** (`cli.py`, wrapper scripts, docs, cron documentation as a separate line).
