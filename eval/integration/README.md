# Cross-dataset integration suite

Tests open_payments, hc_incidents, device_cyber, crm_performance and the hub **together** and against the graphs
we already have (FRINK medical-device-kg, clinical-trials-kg on :3032, the legacy PubMed/FDA store on :3031).

```bash
scripts/integration_check.sh               # on the VM: load (if needed) + parts A, B, C, H -> eval/reports/integration.md
scripts/integration_check.sh --benchmark   # + refresh the cross-dataset benchmark rows and re-run eval/run_benchmark.py
pytest tests/integration                   # fixture-scale checks (CI, no network)
```

## What gets tested

**Snapshot.** By default (`INTEGRATION_INPUTS=served`) the source runs the per-source Fuseki (:3040) serves
now, and a hub built from exactly those runs: the deployed hub if it was, otherwise
`eval/integration/hubbuild.py` builds the hub code of this checkout over them into a private root
(`$DRKG_ROOT/integration/work/hubroot`; `--no-load`, `hub/latest` untouched, FDA columns from the deployed
hub's raw FRINK results). Check `D.hub_deployed_current` reports a stale deployed hub; `D.snapshot_is_latest`
warns when a newer validated source run exists. `INTEGRATION_INPUTS=hub` tests the deployed hub plus the runs
it was built from; `latest` the newest validated run of each. Nothing depends on a source's exact triple count:
the union check compares the combined store with the scans of the same files.

**Link-score rename.** Queries read link scores as `(<ns>matchScore|<ns>confidence)`, so the suite runs before
and after the conformance rename (PR #21); a fixture test covers both names.

**Combined store.** `scripts/integration_load.sh` bulk-loads the exact files each per-source :3040 load
used into a separate TDB2 dataset `integration_all`, served by its own Fuseki on **:3041**
(root `$DRKG_ROOT/integration/fuseki`). :3040 is never restarted. The load runs under
`flock $DRKG_ROOT/heavy.lock` and is skipped when the store already holds the same run ids.

| part | checks | how |
|---|---|---|
| A2 | union count = sum of parts − shared triples; every shared triple explained | `ntscan` streams every file into sorted side files; `sort -m \| uniq -d` finds shared triples; one COUNT on :3041 (and on :3040 when it serves the same runs) |
| A3 | prefixes: one namespace per prefix across every graph's Turtle files and `common.iri.PREFIXES`, each graph's own vocabulary registered; no IRI typed by two sources; every class/property declared in exactly one source ontology or a shared vocabulary; no IRI in another source's namespace; no blank nodes; shared properties (`core:sourceDataset`, `retrievedAt`, `sourceRecordId`, `sourceUrl`, `rdfs:label`) with one datatype; one datatype per predicate; no conflicting labels in one language; no `owl:sameAs`; no statements about other graphs' nodes | k-way merges over the sorted side files |
| A4 | every own node has `core:sourceDataset` pointing to its own source's dataset node; no dangling internal objects | same |
| B5 | every external IRI (product codes, UDI identifiers and device records, labelers, 510(k)/PMA, NCT studies, PubMed publications) exists in its target graph | VALUES batches of 150 on FRINK (2.5 s apart, 429 backoff), :3032, :3031; cached in `work/cache` |
| B6 | FRINK states each GUDID identifier ↔ device record link both ways (`belongsToDevice` / `hasIdentifier`) for every identifier open_payments looks up; WARN + list when one direction is missing | `run.frink_udi_inverse` (computed with part C) |
| B6 | product codes spelled identically (`…/product-code/<lowercase>` IRIs, uppercase literals agreeing with the IRI on the same link node) across graphs, exports and the hub table | |
| C7/C8 | 33 realistic cross-dataset questions (`questions.py`), each joining ≥ 2 sources, 9 federated; X30-X35 cover crm_performance (Abbott model → DI → product code) with Canadian device-fault labels, Open Payments, CISA advisories and FRINK MAUDE counts, and the hub's fault columns (SERVICE to FRINK / :3032 / :3031) | the graph answer must equal an answer computed **independently** (`oracle.py`) from the raw files (`rawindex.py`, which re-implements each source's parsing rules from its DECISIONS.md without importing `sources/*`) plus the sources' accepted link decisions and direct FRINK / trials lookups |
| C9 (H) | every source is in the hub build; every export column is in the hub and column totals agree; `ca_fault_*` add up to `ca_incidents`; every hub product code × year cell for `ca_*` (incl. the device-fault label, recomputed from raw conclusion codes with D25), `op_*`, `cyber_*` equals the raw recount; equals the source's own `category_year.csv`; hub RDF equals the hub CSV; `cov_*` True ⇒ filled (0 = observed none), False ⇒ blank (absent = not covered) | `checks_hub.py` |
| C10 | cross-dataset questions in `eval/questions.jsonl` (category `cross-dataset`), gold = verified answers | `benchmark_ext.py`, then `eval/run_benchmark.py` |

Every check reports what passing tells us and what it does not (`results.Check`), and every defect names
its owning source. Nothing is fixed in `sources/*` by this suite.

## What the independent answers take as given

* hc_incidents: `pref_code_links.csv` of the tested run (accepted = `linked` True) — link decisions, read as data.
* device_cyber: `review_candidates.csv` + `review_key.csv` (product → code candidates and score) and,
  from the graph, the CSAF product id → canonical product mapping, product record ids and each link's
  `reviewStatus` (`oracle.CYBER_LINK_QUERIES`); vendor/product canonicalisation is a curated alias table, not
  something a recount should re-guess. The `category_year` cut-off is read from the source
  (`decisions.CYBER_MIN_CONFIDENCE` = `sources/device_cyber/transform.py CATEGORY_YEAR_MIN_CONFIDENCE`, 0.50 since
  device_cyber D28): score ≥ cut-off or accepted, never rejected — the same rule in the oracle, the questions'
  SPARQL and the hub. The served device_cyber run must have been built with the checkout's cut-off.
* open_payments: nothing from the source; PDI → GUDID → product code is looked up again on FRINK, following
  BOTH `?identifier ex:belongsToDevice ?device` and `?device ex:hasIdentifier ?identifier` (FRINK does not always
  state both; `B6.frink_udi_inverse` lists the gaps). Studies without an NCT are keyed on manufacturer + the
  original study text, case and spacing ignored (open_payments D28, #26); a run built before #26 keys on the
  redacted text and shows a few `op_studies` differences in `C9.hub_vs_raw.open_payments`.
* hc_incidents device-fault label: the run's `device_fault_label_mapping.csv` (D25 mapping, a curated decision)
  and the label order `sources/hc_incidents/fault.py PRECEDENCE` (`decisions.FAULT_LABELS`; a new label such as
  `falsified_device` adds a `fault_*` column, a hub `ca_fault_*` check and an X34 column automatically); the
  conditional-row rule (`requires_finding`, D14/C1902), the precedence and "no conclusion = unknown" are
  re-implemented.
* crm_performance: `links.csv` (model → GUDID device record; link decisions). Product codes are looked up again on
  FRINK from the linked device records. The report PDFs are not re-extracted (the source runs two independent
  extractors itself).

So the questions test that the graphs and the hub carry the raw data and the accepted links faithfully; they
do not test whether the links are right (that is the human link review).

## Files

`inputs.py` snapshot · `ntscan.py` streaming scan · `checks_a.py` / `checks_b.py` / `checks_c.py` /
`checks_hub.py` checks · `remote.py` cached read-only lookups · `rawindex.py` raw indexes · `oracle.py`
independent answers · `questions.py` the questions · `benchmark_ext.py` C10 · `run.py` orchestrator ·
`report.py` Markdown/JSON report. Work files live in `$DRKG_ROOT/integration/work` on the VM (scans,
raw indexes, caches, `results.json`); Health Canada data stays there (local only).
