# Source plug-in contract

Every data source lives in `sources/<key>/` (key = `open_payments`, `hc_incidents`, `device_cyber`, …;
lowercase, `[a-z][a-z0-9_]*`). Owner: the session named in `docs/PLAN.md` §11; this contract: Session 1.
A complete offline example is [`_template/`](_template/) — `cp -r sources/_template sources/<key>`.

## Required files
| File | Job |
|---|---|
| `fetch.py` | Download everything (`full`) or only what changed since the committed cursor (`update`) into `--raw-dir`. Record inputs (`Manifest.add_input`: path, url, sha256). Write the new cursor with `write_pending_cursor()`. **Exit 3** if `update` finds nothing new (run stops cleanly). |
| `transform.py` | Raw → RDF in `--out-dir`: `*.nt` (≤ 1 GB each, via `common.rdfio.NTriplesWriter`) + `ontology.ttl` (+ `void.ttl`). `--out-dir` must hold the **complete** graph for the dataset after this run (the loader rebuilds the TDB2 from it); in `update` mode reuse unchanged parts from `<source-dir>/out/<prev-run-id>/` (hard-link or copy). |
| `validate.py` | Run every automatable ladder step (spec §8) with `common.validate`, write `<run-dir>/validation.json` (`ValidationReport.save`). **Exit 0 only if `report.passed`** — otherwise nothing is loaded and the cursor does not move. A report with a top-level `drill_override` (a test-only override of an upstream number) is never loaded by `run.sh`. |
| `iri.py` | Source-specific minting built on `common.iri.KG` (no string-built IRIs anywhere else). |
| `ontology.ttl`, `shapes.ttl` | Vocabulary (every class/property used) and SHACL shapes. `shapes*.ttl` is never loaded into Fuseki. |
| `queries/*.rq` (+ `expected.json`) | Competency queries (ladder step 6). |
| `eda/` (+ `EDA.md`), `DECISIONS.md`, `README.md` | EDA before conversion (ladder step 0) and the decisions it drove. Optional `eda/run_eda.py` is run by `run.sh` after fetch (non-fatal). |

## CLI flags (all three scripts accept the same set; `_template/common_args.py` parses them)
| Flag | Value |
|---|---|
| `--run-dir` | `$DRKG_ROOT/<key>/runs/<run-id>/` — `manifest.json`, `validation.json`, `run.log` |
| `--mode` | `full` or `update` (an `update` with no committed cursor must behave like `full`) |
| `--source-dir` | `$DRKG_ROOT/<key>/` — `cursor.json` (committed), `cursor.pending.json`, `latest` → last good run |
| `--raw-dir` | `$DRKG_ROOT/<key>/raw/<run-id>/` |
| `--out-dir` | `$DRKG_ROOT/<key>/out/<run-id>/` |
| `--prev-run-id` | last successful run id (absent on the first run) |

`$DRKG_ROOT` = `/srv/medical-device-kg/work/device-research-kg` on the VM; run-id = UTC `YYYYMMDDTHHMMSSZ`.
Exit codes: `0` ok · `1` failed · `3` nothing new (fetch only).

## What `scripts/run.sh <key> full|update [--no-load]` does
1. new run-id, folders, `run.log`; `flock` so one run per source at a time
2. `fetch.py` → (exit 3 ⇒ stop, success) → optional `eda/run_eda.py`
3. `transform.py` → `validate.py`
4. load `--out-dir` into Fuseki **:3040** dataset `<key>` (`python -m common.fuseki load`; global load lock,
   new TDB2 dir, symlink swap, restart) — **only if validation passed**
5. commit the pending cursor, point `<source-dir>/latest` at the run, mark the manifest `done`

`scripts/run_all.sh update` runs every `sources/<key>/` that has the three scripts (skips `_*`), then
`hub/build.py --mode update` if it exists.

## Shared helpers (`common/`)
| Module | Use it for |
|---|---|
| `iri` | `KG('<shortname>').mint(kind, *keys)`, `.term(name)`, `.mint_verbatim()`, `.link_node()`; `ref_product_code`, `ref_udi_identifier`, `ref_labeler`, `ref_manufacturer`, `ref_k510`, `ref_pma`, `ref_study`, `ref_publication`, `ref_pubmed_identifiers`, `ref_pubmed_url` (legacy :3031 subject); `PREFIXES` |
| `ids` | `is_valid_gtin`, `normalize_gtin14`, `is_excel_mangled`, `normalize_nct`, `is_cve`, `normalize_cwe`, `is_product_code`, `parse_date` |
| `provenance` | `provenance_triples(subject, dataset, retrieved_at, record_id, source_url)` |
| `rdfio` | `NTriplesWriter(out_dir, prefix, forbidden_predicates=..., on_violation='raise'|'drop')`, `gyear()` |
| `manifest` | `Manifest(run_dir)`, `read_cursor`, `write_pending_cursor`, `sha256_file`, `new_run_id` |
| `http` | `make_session(min_interval=…)` (retries + backoff on 429/5xx, Retry-After), `download()` |
| `sparql` | `SparqlClient(endpoint('local', key) / 'frink' / 'legacy')`, `assert_read_only`, `ensure_limit`, `values_batches` |
| `validate` | `ValidationReport`, `riot_validate`, `shacl_validate`, `vocabulary_check`, `id_validity`, `reconcile`, `resolution_rate`, `run_guard_queries` + `STANDARD_GUARDS`, `wilson_ci`, `precision_summary` |
| `fuseki` | `load(name, nt_dir, run_id)` (called by run.sh) |

## Rules (spec §4)
Exactly one `rdfs:label` per record + `core:sourceDataset`, `core:retrievedAt`, `core:sourceRecordId`
(`core:sourceUrl` where one exists). Typed literals; money as `xsd:decimal` (floats are refused). No
personal data, no e-mails (the writer refuses them). Fuzzy links are link nodes with method, confidence,
evidence — never `owl:sameAs`. Keep "observed zero" distinct from "not covered".
