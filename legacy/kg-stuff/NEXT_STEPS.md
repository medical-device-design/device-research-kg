# Next steps — in-vitro knowledge graph

Ordered checklists. Each item has a completion criterion. Commands are in `RUN_IN_VITRO.md`.

## A. Ready for you to do now (local computer)

1. **Run the demo.** `bash KG-stuff/scripts/run_in_vitro_demo.sh` from `~/Desktop/pubmed-pipeline`.
   *Done when* it prints `valid=True` and `Demo finished`.
2. **Build the full local sample (7,032 real records).** `... --config scraperkg-sample.json build`, then `validate`, `stats`.
   *Done when* `validate` exits 0 and `stats` shows ~7,000 publications.
3. **Look at the graph in GraphDB (optional).** Create the NEW test repository from `rdf/current/graphdb/repo-config.ttl`
   and run `load-full.sh`. *Done when* the example queries in `queries/scraperkg/` return rows. (Do not load into an existing
   production repository.)
4. **Start a human gold standard.** `... review-template 100 --out ~/invitro-review` → two people annotate
   `annotation_template.csv` independently using `ANNOTATION_GUIDE.md`, adjudicate, then
   `... eval-extraction --reference adjudicated.csv`. *Done when* precision/recall per dimension are computed from
   adjudicated human labels and Cohen's kappa per dimension is reported. Until then all accuracy numbers are LLM-reviewer
   estimates.
5. **Review a sample of candidate links.** Open `tables/product_code_candidates.parquet` and `maude_device_links.parquet`
   (levels `strong`/`weak`). *Done when* you decide whether strong product-code candidates (held-out precision 0.54) are
   useful as review queues or should stay hidden.
6. **Optionally delete local scratch outputs** you do not need: `scraperkg-demo-out/`, `realtest/` (scenario tests),
   `scraperkg-out/` (sample build), `mdkg-data/tmp/` (calibration downloads). Keep `scraper-data-sample/` if you want to rerun
   the demo with real data. *Done when* disk space is as you want it.

## B. Requires VM access (to validate Raham's ~60,000–69,000 records)

1. **Confirm the data layout read-only:** `ls ~/mdkg/pubmed-scraper/data ~/mdkg/pubmed-scraper/data/raw/in_vitro` and
   `cat ~/mdkg/pubmed-scraper/logs/all.status`. *Done when* you know the folder that contains `raw/` and that a full run
   with `manifest.json` exists.
2. **Install:** follow `VM_TRANSFER_CHECKLIST.md` (bundle with `scripts/make_vm_bundle.sh`, unpack outside Raham's checkout, then `PINNED=1 bash KG-stuff/scripts/setup_scraperkg_env.sh python3`).
   *Done when* `python -m mdkg.scraperkg doctor` shows Python ≥ 3.10 and all packages OK.
3. **FDA catalog on the VM:** either copy `mdkg-data/fda/` (about 80 MB) or point `--fda-ttl` at the FDA Turtle files.
   *Done when* `doctor` shows `FDA catalog ... OK` and `MAUDE/IVD/CLIA projections present`.
4. **Smoke test:** `run_in_vitro_vm.sh ... --smoke-only`. *Done when* the 500-record validate step passes.
5. **Full build:** `run_in_vitro_vm.sh ...` (without `--smoke-only`). *Done when* `validate` and `graphdb-check` pass and
   `stats` reports the number of publications that `inspect` reported for the dataset. Record runtime and peak memory.
6. **First real update:** after the next Sunday scraper run, run `scraperkg_weekly.sh <config>` manually. *Done when* it
   reports `ok` (with a delta) or `unchanged`, never `failed-validation`.
7. **(Your decision) schedule it:** a separate crontab line, e.g. `30 * * * 0 bash .../scraperkg_weekly.sh <config> >> <log> 2>&1`.
   *Done when* two consecutive Sundays produced a new release or a correct `unchanged`/`skipped`.

## C. Requires professor / graph-owner decisions

1. **Namespace:** publish `pmx:` (`http://medicaldevice.com/ontology/pubmed/`) next to the FDA ontology, or rename it.
2. **Canonical product-code IRI:** the FDA graph has several IRI forms per code (`/product-code/xyz`, `/productcode/xyz`); we
   link only to one (the hyphenated form when present). Confirm or choose another.
3. **Candidate links in GraphDB:** load the review-only candidate graphs (product-code, MAUDE device, brand-name, biomarker,
   analyte candidates) or keep them out. Measured precision is too low for confirmation (product-code strong 0.54,
   weak 0.41; MAUDE device strong 0.37).
4. **MAUDE modelling:** MAUDE device resources are normalized brand strings without manufacturer or product-code properties;
   verified device matches would need those. The local `maude.ttl` is a digest (15,284 reports), not all of MAUDE.
5. **FDA data quality seen from here:** `recognized_consensus_standards.ttl` has only generic numbers ("ISO", "ASTM"), and
   `ivd_home_use_tests.ttl` collapses ~500 tests into 53 IRIs. Fixing these in the FDA pipeline would allow standard and IVD links.
6. **GraphDB target:** repository name and server for the in-vitro graph (default script target `pubmed-invitro-test`).
7. **Gold standard ownership:** who annotates and adjudicates (item A4).

## D. Ready for GitHub pull requests (when approved)

Exact files and order are in `RAHAM_REPOSITORY_INTEGRATION_PLAN.md` §5 and §11:

1. PR 1 — `kgbuild/core/` (10 shared modules: xmlparse, detect, lexicon, meshvocab, identifiers, pubtator, util, config,
   rdf terms, fdacatalog) + `kgbuild/resources/` + `requirements-kg.txt` + import-isolation test.
2. PR 2 — `source.py`, `taxonomy.py`, `invitro.py`, `extract.py`, `pcmatch.py`, `fdaextra.py`, `build.py` (tables) + contract test.
3. PR 3 — `rdfout.py`, `validate.py`, `pmx.ttl`, `pmx-shapes.ttl`, `queries/`.
4. PR 4 — `cli.py`, `scripts/` (setup, VM run, weekly), `docs/RUN_KG.md`, tests + synthetic fixtures.
*Done when* each PR passes Raham's existing unittest suite plus the ported 44 tests on the VM's Python, and Raham has reviewed it.
Nothing should be pushed before items B1–B5 are done.
