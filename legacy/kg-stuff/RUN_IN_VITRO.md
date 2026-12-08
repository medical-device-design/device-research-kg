# How to run the in-vitro knowledge-graph pipeline

This guide is for running the pipeline, not for understanding its internals. All commands were run on 2026-10-23
(macOS, Python 3.14.7 and Python 3.10.22). Paths below assume this layout, which is how the project folder looks today:

```
pubmed-pipeline/                 <- the folder you start in
  KG-stuff/                      <- this repository
  scraper-data-sample/           <- 7,032 REAL in-vitro PubMed records in Raham's scraper layout (local sample)
  mdkg-data/fda/                 <- FDA catalog built from the FDA knowledge graph
```

What the pipeline does: it reads the output folder of Raham's `pubmed-scraper` (it never downloads from PubMed), extracts
devices, materials, test endpoints, experimental systems and biomedical entities, links them to the FDA knowledge graph,
and writes a validated RDF graph that GraphDB can import.

---

## 1. Install (once)

You need Python 3.10 or newer.

**On this Mac** the existing environment already works; nothing to install. Check it:

```bash
cd ~/Desktop/pubmed-pipeline
KG-stuff/.venv/bin/python -m mdkg.scraperkg doctor
```

**On a new machine (or the VM)**: create a small environment with only what the graph builder needs:

```bash
cd /path/to/pubmed-pipeline
bash KG-stuff/scripts/setup_scraperkg_env.sh python3            # creates KG-stuff/.venv-scraperkg
```

If `python3` is older than 3.10, pass a newer one, e.g. `bash KG-stuff/scripts/setup_scraperkg_env.sh python3.11`.
On Python 3.10 pip automatically installs pyarrow 25 (pyarrow 26 needs 3.11+); the exact tested versions are in
`KG-stuff/requirements-scraperkg-tested.txt`.

## 2. Run the small demo (about 30 seconds)

```bash
cd ~/Desktop/pubmed-pipeline
bash KG-stuff/scripts/run_in_vitro_demo.sh
```

It checks the environment, builds a graph from the first 500 records of the real local sample, validates it, and prints
statistics. It ends with lines like:

```
== validate
   valid=True  triples=124,139  SHACL conforms=True  abstract leaks=0  integrity problems=0
Demo finished. Output: .../pubmed-pipeline/scraperkg-demo-out
```

Options: `--limit 2000` (more records), `--out SOMEFOLDER`, `--scraper-data OTHERFOLDER`. If the sample folder is missing
the demo falls back to the small synthetic test data and says so.

**Yes, this builds a real knowledge graph** from real PubMed records (a 500-record slice of the sample by default).

## 3. Look at the output

```
scraperkg-demo-out/graph/
  rdf/current/              the graph (a link to the newest validated release)
    publications-b000.nt.gz ... publications-b063.nt.gz   main graph: asserted / category / derived / machine-extracted / text-mined content (one named graph each)
    candidates-b000.nt.gz  ... candidates-b063.nt.gz      review-only candidate links (one named graph each)
    provenance.nt.gz        which scraper runs and FDA catalog were used
    ontology/pmx.ttl        the vocabulary
    graphdb/                load-full.sh, repo-config.ttl, README.md
    validation.json, stats.json, manifest.json
  rdf/releases/             earlier releases (for rollback)
  rdf/deltas/<build>/       what changed in each update (+ apply-delta.sh for GraphDB)
  tables/*.parquet          the same information as tables (publications, device_types, endpoints, materials, ...)
```

Quick ways to look:

```bash
CFG=scraperkg-demo-out/demo-config.json
KG-stuff/.venv/bin/python -m mdkg.scraperkg --config $CFG stats        # readable summary
gunzip -c scraperkg-demo-out/graph/rdf/current/publications-b000.nt.gz | head -40     # raw triples
KG-stuff/.venv/bin/python -c "import pyarrow.parquet as pq; [print(r) for r in pq.read_table('scraperkg-demo-out/graph/tables/device_types.parquet').slice(0, 20).to_pylist()]"
```

### View or query the graph in GraphDB

Nothing is loaded automatically. In GraphDB: Setup → Repositories → Create → import
`graph/rdf/current/graphdb/repo-config.ttl` (creates a NEW repository `pubmed-invitro-test`), then:

```bash
GRAPHDB=http://localhost:7200 bash scraperkg-demo-out/graph/rdf/current/graphdb/load-full.sh
```

Review-only candidate graphs are loaded only with `LOAD_CANDIDATES=1`. Example queries are in `KG-stuff/queries/scraperkg/`.
To check import readiness without GraphDB (full temporary load + example queries):

```bash
KG-stuff/.venv/bin/python -m mdkg.scraperkg --config $CFG graphdb-check
```

## 4. Build the whole local sample (7,032 records, about 1 minute)

```bash
cd ~/Desktop/pubmed-pipeline
KG-stuff/.venv/bin/python -m mdkg.scraperkg --config scraperkg-sample.json build
KG-stuff/.venv/bin/python -m mdkg.scraperkg --config scraperkg-sample.json validate
KG-stuff/.venv/bin/python -m mdkg.scraperkg --config scraperkg-sample.json stats
KG-stuff/.venv/bin/python -m mdkg.scraperkg --config scraperkg-sample.json maude-check     # needs fda_ttl_dir; ~20 s
```

For your own folder, copy `KG-stuff/scraperkg.example.json`, edit the paths, and use it with `--config`.
The important settings:

| Setting | Meaning |
|---|---|
| `scraper_data_dir` | the scraper's `data/` folder — the one that contains `raw/` (and `processed/`) |
| `out_dir` | where the graph is written (must be outside `scraper_data_dir`) |
| `fda_catalog_dir` | FDA catalog folder (`mdkg-data/fda` here; create elsewhere with `fda-build`) |
| `fda_ttl_dir` | FDA knowledge-graph Turtle folder (only for `fda-build`, `fda-extra`, `maude-check`) |
| `scraper_repo_dir` | the scraper checkout; `update` reads `logs/*.status` (`all.status` with one `in_vitro=OK\|PARTIAL\|FAILED` line per topic, or the older `in_vitro.status`) and waits while `logs/.pipeline.lock` is held |
| `ctgov_dir` | ClinicalTrials.gov cache (`mdkg-data/ctgov`); NCT links are always written, cached studies add `registryVerified`, title, status and device interventions. Fill missing studies with `ctgov-fetch` |
| `workers` | parallel processes (4 is fine on a laptop) |

## 5. Run the real dataset on the VM (once you have access)

The real ~60,000–69,000 records have not been processed yet because the VM was not accessible from this session.
On the VM (read-only towards Raham's folders):

```bash
# 1. get the code next to (not inside) Raham's checkout, and create the environment
cd ~ && cp -r /path/to/KG-stuff ~/KG-stuff        # or git clone our repository when it is published
bash ~/KG-stuff/scripts/setup_scraperkg_env.sh python3

# 2. look at the scraper data without changing it (scraper_data_dir is the folder that contains raw/)
ls ~/mdkg/pubmed-scraper/data ~/mdkg/pubmed-scraper/data/raw/in_vitro
cat ~/mdkg/pubmed-scraper/logs/all.status      # status=, finished=, and in_vitro=OK|PARTIAL|FAILED

# 3. one command: doctor, inspect, 500-record smoke test, full build, validation, stats, GraphDB check
bash ~/KG-stuff/scripts/run_in_vitro_vm.sh \
     --scraper-data ~/mdkg/pubmed-scraper/data \
     --scraper-repo ~/mdkg/pubmed-scraper \
     --out ~/in_vitro_kg \
     --fda-catalog ~/fda-catalog \
     --fda-ttl /path/to/KG-Pipelines/FDA_Parse_TPLC_Pipeline/output/digest_ttl
```

Use `--smoke-only` first if you want to stop after the 500-record test. If the FDA Turtle files are not on the VM, copy
our catalog folder there instead (`scp -r mdkg-data/fda <vm>:~/fda-catalog`) and leave out `--fda-ttl`.

**Expected resources** (measured on this Mac with 4 workers while other applications kept the machine busy; the 63k figures
come from a performance simulation, not from the real dataset):

| | 7,032 real records | ~63,000 records (simulation) |
|---|---|---|
| full build | ~1 minute | ~10 minutes |
| update with a few hundred changed records | ~20 seconds | ~2 minutes |
| nothing changed | ~3 seconds | ~4 seconds |
| peak memory | ~1.1 GB | ~1.5 GB |
| output folder (cache + 2–3 releases + tables) | ~60 MB | ~400 MB |

Keep at least 5 GB of free disk.

## 6. Apply updates (after the scraper's Sunday run)

```bash
KG-stuff/.venv/bin/python -m mdkg.scraperkg --config ~/in_vitro_kg/scraperkg.json update
# or the wrapper (suitable for cron; it only reads the scraper's status file):
bash KG-stuff/scripts/scraperkg_weekly.sh ~/in_vitro_kg/scraperkg.json
```

`update` waits (exits with `"status": "skipped"` and a reason) while the scraper is still running or if its last run
failed; it processes only completed runs, does nothing if they were already processed, and validates the new graph before
switching to it. If you schedule it, use a separate crontab line, e.g. hourly on Sundays (`30 * * * 0 ...`); we did not
install any scheduled job.

After an update, GraphDB can be refreshed with the delta script printed in the build report
(`rdf/deltas/<build>/apply-delta.sh`), by re-running `load-full.sh`, or with the local-KG workflow
(`bash KG-stuff/scripts/local_kg.sh scraper <config>`, see `LOCAL_KG_WORKFLOW.md`), which runs `update` and reloads only
when a new release was activated.

**If a newer full scraper run drops many publications**, the build refuses (more than 5% / 50 records) and explains why.
If the drop is intended: `... build --allow-removals`.

**Roll back** to the previous graph release:

```bash
KG-stuff/.venv/bin/python -m mdkg.scraperkg --config ~/in_vitro_kg/scraperkg.json rollback
KG-stuff/.venv/bin/python -m mdkg.scraperkg --config ~/in_vitro_kg/scraperkg.json status
```

## 7. Validate

```bash
KG-stuff/.venv/bin/python -m mdkg.scraperkg --config <config> validate      # exit code 0 = valid
```

It checks: RDF syntax, vocabulary, every FDA/MAUDE IRI exists in the FDA graph, canonical product-code IRIs, provenance of
every publication, broken references, conflicting types, main vs candidate graph separation, no deprecated pmx 1.x terms, machine-extraction provenance, duplicate or stale
publications, SHACL shapes, and that no abstract text leaked into the graph. Every build runs this automatically before the
new release becomes current.

## 8. Troubleshooting

| Message | What to do |
|---|---|
| `FAIL Python ... 3.10+ required` | use a newer Python: `setup_scraperkg_env.sh python3.11` |
| `package pyarrow missing` | run `setup_scraperkg_env.sh`, or `pip install -r KG-stuff/requirements-scraperkg.txt` |
| `scraper data: ... raw/in_vitro not found` | `scraper_data_dir` must be the folder that CONTAINS `raw/` |
| `no finished pubmed-scraper full/update run` | the scraper has not finished a full fetch yet (no `manifest.json`); sample runs (`fetch --limit`) are ignored on purpose |
| `"status": "refused", "reason": "...size mismatch..."` | a scraper file does not match its manifest (copy incomplete or file changed); re-copy the run folder |
| `"status": "skipped", "reason": "scraper run in progress"` | wait; `update` will build after the scraper finishes |
| `RemovalGuard ... would be removed` | check the newest full scraper run; if correct, `build --allow-removals` |
| `"status": "failed-validation"` | the current graph was NOT replaced; see `rdf/failed/<build>/validation.json` |
| `another scraperkg build is running` | only one build per output folder; wait for it |
| `free disk ... would breach reserve` | free space or lower `reserve_free_gib` / raise `max_out_gib` in the config |

Tests (developers): `cd KG-stuff && PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q tests/test_scraperkg.py`.
