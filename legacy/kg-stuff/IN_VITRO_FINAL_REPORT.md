# In-vitro PubMed knowledge graph — final report (2026-10-23)

Scope: the graph builder that reads Raham's `pubmed-scraper` outputs (`src/mdkg/scraperkg/`), developed and tested in our
local repository. Nothing was committed or pushed. Raham's repository (unchanged upstream at `5200fed`), the FDA repository,
GraphDB, the VM and every scheduled job were left untouched.

Accuracy figures come from **independent LLM reviewers, not a human-adjudicated gold standard** (§3). The real
~60,000–69,000-record dataset on the VM has **not** been processed (§11). Evidence files are in `reports/scraperkg-v0.2/`.

## 1. What was fixed

| Problem | Fix |
|---|---|
| Low extraction recall (61/90 papers missing an endpoint) | Frozen five-dimension taxonomy (`taxonomy.py`) with broader, evidence-based patterns (§3) |
| Devices, materials, methods and outcomes mixed | Separate dimensions: device types, materials, endpoints, model systems, methods |
| Product-code candidates 29% precise, one level | Multi-signal matcher with confirmed / strong / weak / rejected levels (§4) |
| MAUDE links candidate-only, one relationship type | Five relationship kinds kept apart; verified device matching; weak device matches dropped after measurement (§5) |
| A `fetch --limit` sample run would replace the dataset | Sample runs never picked automatically |
| Partially copied or modified scraper files could be read | Every efetch and PubTator file checked against the manifest (size + sha256) |
| Unfinished PubTator / processed tables could be half-read | Skipped until their manifest / `summary.json` exist and are stable |
| Builds wrote straight into `rdf/current` | Staging release, validated **before** an atomic switch; rollback |
| Interruption could leave a mixed graph | Per-record render state; the next build re-renders whatever is not in an active release |
| Large accidental removals possible | Removal guard (max(50, 5%)), tombstones with reason, `--allow-removals` |
| Fixed cron time only | `update` checks the scraper's status file, run lock and unfinished run folders |

Bugs found during this work (all fixed, with tests):

- After a newer full run, unchanged publications kept the old run as provenance. The new integrity check caught this.
- After a rollback, deltas were computed against the last build instead of the active release, so they were incomplete. The releases themselves were correct.
- An empty update run made source detection fall back to processed tables.
- Two builds in the same second collided on the build id.
- Orphaned pool workers briefly held the build lock after a hard kill.
- Superseded older copies were re-extracted needlessly.
- A newer run that requested a PMID but did not return it could have hidden the older copy.
- Standard designations (ASTM, CLSI, IEC, USP) were mis-normalized.
- The pinned `pyarrow==26.0.0` cannot install on Python 3.10 (it needs ≥ 3.11).
- The abstract-leak check took 98 s per validation; whole-release validation now takes 7–9 s for 1.9 M triples, and the check is exact on parsed literal values.

## 2. What was improved

- **New extraction:**
  - experimental systems: cell lines, primary cells, microbial cultures, tissue models, blood, simulated environments, bench rigs, phantoms, clinical specimens;
  - 31 device types, using MeSH plus text;
  - 26 endpoints;
  - 67 materials, 42 of them resolved to MeSH from the NLM file;
  - 19 method families;
  - review articles get no measurement claims;
  - in-vivo detection requires evidence and ignores background mentions.
- **Operations:**
  - commands `demo doctor inspect build update validate stats maude-check graphdb-check rollback status review-template eval-extraction`;
  - wrapper scripts for setup, the demo, the VM and the weekly update;
  - file-level reuse, so unchanged scraper files are not re-parsed;
  - per-phase timings in every build report.
- **Validation:**
  - integrity checks for broken references, conflicting types, alternate product-code IRIs, provenance, candidate/confirmed separation, duplicates and misplaced publications;
  - stale-triple check, comparing the release against the cache and re-rendering sample buckets;
  - graph statistics;
  - a GraphDB readiness check that loads the full release into a temporary quad store.
- **Ontology** `pmx` 1.2.0: 33 classes, 115 properties, controlled individuals for every taxonomy value. SHACL shapes cover the new node types.

## 3. Extraction: before and after (held-out, precision and recall separately)

**Method.**

- The taxonomy and material vocabulary were frozen first.
- 150 real records were sampled and annotated **blind** by three independent LLM annotators, who saw only title, abstract, MeSH and publication types.
- Rules were developed only on a separate, blind-annotated 100-record dev set and on earlier reviews.
- The held-out labels were opened once, after the rules were frozen.
- Before = extractor v1.3, mapped onto the new taxonomy. After = v2.3 (v2.2 and v2.3 have identical extraction).
- Micro precision/recall with Wilson 95% intervals; tp/fp/fn are given.

| Dimension | Before P | Before R | **After P** | **After R** | After tp/fp/fn |
|---|---|---|---|---|---|
| Study models | 0.92 [0.87–0.95] | 0.71 [0.65–0.77] | **0.95** [0.91–0.97] | **0.84** [0.78–0.88] | 167/9/32 |
| Model systems | 0.79 [0.57–0.91] | 0.11 [0.07–0.17] | **0.74** [0.65–0.81] | **0.57** [0.49–0.65] | 81/29/61 |
| Endpoints | 0.81 [0.75–0.86] | 0.50 [0.45–0.56] | **0.78** [0.74–0.83] | **0.76** [0.71–0.80] | 247/68/80 |
| Device types | – (not extracted) | 0.00 | **0.76** [0.69–0.81] | **0.86** [0.80–0.91] | 144/46/23 |
| Materials* | 0.88 [0.81–0.92] | 0.76 [0.69–0.81] | **0.84** [0.78–0.89] | **0.83** [0.77–0.88] | 147/27/30 |
| **All** | **0.86** [0.83–0.89] | **0.45** [0.42–0.48] | **0.81** [0.79–0.84] | **0.78** [0.75–0.80] | 786/179/226 |

\*Materials are scored on the controlled vocabulary only. The annotators also named 144 materials outside it (for example specific peptides, drugs and composites), which are not counted.

On the dev set (last iteration), overall precision/recall moved from 0.88/0.45 to 0.86/0.82.

**Interpretation:** recall rose from 0.45 to 0.78 at a precision cost of about 5 points. The weakest areas are:

- model systems (recall 0.57; annotators often infer cell types the abstract doesn't name);
- device-type precision (0.76; "scaffold" is broad);
- endpoint precision (0.78).

**Human gold standard:** `review-template N --out DIR` writes a blank annotation CSV, the guide, and hidden predictions. `eval-extraction --reference filled.csv` scores it.

## 4. FDA matching accuracy

| Link | Rule | Real sample (7,032) | Measured precision |
|---|---|---|---|
| Asserted FDA record | exact identifier in the catalog plus regulatory context (or DEN / PMA supplement / structured field) | **0** — no FDA numbers in these abstracts (the scraper's own regex also finds 0) | earlier general-corpus review 8/9 (v0.1 report); path proven with synthetic tests |
| Confirmed product code | labeled "product code XYZ", or the code of an asserted record | 0 | – |
| Product-code candidate, **strong** | code description ≥ 60% covered by the paper, agreement with an extracted device type, and a specific term or brand/manufacturer signal; never a generic term | 511 candidates in 471 papers | **held-out 0.54** [0.39–0.68] (21/39); dev 0.64 |
| Product-code candidate, weak | partial support | 759 | **held-out 0.41** [0.26–0.58] (14/34); dev 0.41 |
| Product-code candidate, rejected | lab reagent/media code in a non-diagnostic paper, a better-covered sibling code, low coverage, or no device context | 2,155 (tables only) | held-out: only 4/29 were actually correct (rejection is right 86% of the time) |

Before this work, all exported product-code candidates were 0.29 precise. The exported set (strong + weak) is now **0.48** precise on held-out data.

**Decision:** name- and term-based product-code matching **stays review-only**, in the candidates graphs. Its precision is not defensible for confirmation.

Unit tests cover:

- ambiguous terminology and generic terms;
- the wrong manufacturer's code;
- sibling-code collisions;
- lab media and unrelated phrases;
- that confirmed is reached only through explicit codes.

## 5. MAUDE compatibility

The real FDA graph was inspected: `maude.ttl` (the local digest has 15,284 reports, 953 product codes and 4,099 device resources).

- **Reports** are `resource/report/{number}` with `ex:productCode`, `ex:eventType`, `ex:dateReceived`, `ex:involvesDevice`.
- **Devices** are `resource/device/{normalized brand}` with only a label: no manufacturer, no product code.
- Report number formats were profiled.
- IRIs are reused exactly, and validation confirms every MAUDE IRI exists.

The relationship kinds are kept apart. Each has its own SPARQL query (`maude-check`), run on a temporary store holding our triples plus the real productCode/type/involvesDevice triples from the FDA TTL:

| Relationship | Meaning | Real sample result |
|---|---|---|
| Same product category (confirmed) | confirmed product code shared with reports | 0 papers |
| Same product category (candidate, strong) | review-only | 286 papers → 1,261 reports (48 codes) |
| Same product category (candidate, weak) | review-only | 245 papers → 1,195 reports |
| Verified commercial device | exact FDA identifier, trade name contains a distinctive MAUDE device label, and product codes agree | 0 papers (requires identifiers; proven on synthetic data) |
| Candidate commercial device (strong) | FDA brand alias in the MAUDE label plus product-code agreement | 28 papers → 64 reports; **held-out precision 0.37** (14/38) |
| Candidate device without code agreement | measured **0.075** (3/40) | now rejected: tables only, never exported |
| Explicit report reference | report number cited with MAUDE/MDR context | 0 papers |

A shared product code is reported only as a category relationship, never as evidence that a paper discusses the device in a particular report. **No verified real MAUDE links exist in this sample, and none are claimed.**

## 6. Real-data processing results (7,032 real records; local Mac, 4 workers, machine busy with other applications)

| Metric | Value |
|---|---|
| Records processed / skipped | 7,032 processed; 156 superseded older copies skipped; 0 quarantined; 0 extraction errors |
| PubTator-annotated | 6,878 |
| Papers with ≥ 1 device type / endpoint / model system / material | 5,264 / 5,251 / 3,581 / 4,292 (of 6,955 after the drop scenario) |
| Top device types | tissue scaffold 2,403; bone graft substitute 848; dental implant 596; dental restoration 453; wound dressing 452 |
| Biomedical entities (normalized) | 29,407 (chemicals 13,180, diseases 7,733, species 4,797, genes 2,816, cell lines 881); 5,955 text-mined relations |
| Confirmed FDA links / candidate FDA links | 0 / 1,270 exported product-code candidates (511 strong, 759 weak) plus 3,867 brand-name candidates |
| MAUDE-compatible links | 0 confirmed; 68 strong device candidates; category candidates as in §5 |
| Triples / size | 1.86 M triples (1.81 M confirmed, 43 k candidate) in 129 named graphs, 16.8 MB gzip; output folder ~60 MB |
| Runtime | clean build 54 s (extract 38, render 6, validate 9); no-op 3 s; 50-record update 20 s |
| Peak memory | ~1.0–1.1 GB |

Compared with v0.1 (previous report), the earlier build produced 1.75 M triples with no device types, model systems or methods.

**63,000-record performance simulation** (real records replicated 9× with renumbered PMIDs; **not** the real dataset; load average 19.6 from other applications at the start):

| Run | Time | Breakdown / notes |
|---|---|---|
| Full build | 596 s | extract 496, render 43, validate 50 |
| Peak memory | 1.49 GB | |
| No-op | 3.6 s | |
| Update, 200 changed | 128 s | |
| Output | 405 MB | 15.7 M triples |

Rendering and validation are single-process. Parallelizing them is the obvious next optimization.

## 7. Incremental update validation (real sample; logs in `reports/scraperkg-v0.2/realdata-scenarios/`)

| Scenario | Result |
|---|---|
| Clean full build | ok, valid |
| Repeat with no change | `unchanged`, 3 s |
| Update run with 50 corrected publications | 50 re-extracted, 36 files reused, 35 graphs changed (−100/+108 triples), valid |
| Newer full run dropping 40 publications | 77 removed (40 dropped + 37 only in the superseded update chain), tombstones written, 88 graphs changed, valid |
| `kill -9` during a forced rebuild | `rdf/current` unchanged; leftover staging folder cleaned on the next build |
| `kill -9` while a release with 40 changes was being written | `rdf/current` unchanged; the next build rendered the 40 cached changes (31 graphs), valid, no stale triples, re-render check identical |
| Rollback, then rebuild | previous release re-activated in 0.2 s; the rebuild produced the full delta against the restored release (88 graphs) |
| `update` with scraper status FAILED / unfinished run folder / status OK | skipped / skipped / built (or unchanged) |

Unit tests additionally cover:

- sample runs ignored;
- corrupted file refused;
- empty update run;
- PubTator finishing later;
- removal guard;
- failed validation never activating;
- consecutive changed/removed updates;
- incomplete newer run;
- deleted base run;
- incremental output byte-identical to a full rebuild.

**Completion signals and their limits.**

- `manifest.json` written last per run is the run identity and completion marker; it is sufficient for raw runs.
- `logs/in_vitro.status` only describes the *last* run and carries no run id, so it serves as a gate (OK/PARTIAL), not as identity.
- The scraper does not snapshot folders. A PubTator folder can appear later; this is handled through its own manifest.
- `processed/` tables are rewritten in place; they are used only when stable.
- Deleting a base run by hand makes the build refuse and keep the current graph.

## 8. RDF validation

The final release passes:

- full parse;
- every `pmx` term and concept declared;
- every FDA/MAUDE/IVD/CLIA IRI exists in the FDA projections;
- canonical product-code IRIs only;
- every publication has provenance to a scraper run;
- 0 broken references, 0 conflicting types, 0 candidates in confirmed graphs, 0 confirmed links in candidate graphs, 0 duplicate or misplaced publications;
- 0 stale publications versus the cache, and identical re-rendered sample buckets;
- SHACL conforms;
- 0 abstract leaks (300 sampled fragments; the check is proven by a planted-leak test).

`graphdb-check`:

- load scripts pass syntax checks;
- all 129 graph files are referenced;
- 1,857,491 triples load into a temporary quad store (equal to the manifest);
- example queries run under GraphDB-like default-graph semantics.

GraphDB itself was not used.

## 9. Test suite

- Full repository: **200 passed, 0 failed** (108 legacy, 48 `mdkg`, 44 scraper graph).
- Scraper-graph tests on **Python 3.10.22**, in a fresh venv made by `setup_scraperkg_env.sh` with only the builder's dependencies: **44 passed**. The demo also ran there.
- Fixtures are synthetic and labelled. Real-data checks are the scenario runs (§7) and the evaluations (§3–5), not unit tests.

## 10. Remaining limitations

- No human-adjudicated gold standard yet; all accuracy figures are LLM-reviewer estimates.
- Recall 0.78 overall. Model systems are weakest (0.57). Material recall is measured only on the controlled vocabulary.
- In-vitro abstracts essentially never cite FDA numbers, so FDA/MAUDE connectivity for this topic is candidate-level (precision 0.37–0.54) and review-only.
- The MAUDE digest is partial. MAUDE device resources lack manufacturer and product-code properties, which limits verified device matching.
- FDA source issues: standards have no numbers; 500 IVD tests are collapsed into 53 IRIs.
- Rendering and validation are single-process, so a 63k update takes about 2 minutes.
- The completion gate uses a 6-hour heuristic for unfinished run folders.
- Processed-table mode lacks references and corrections.

## 11. VM-specific blockers

- SSH to the VM and running Raham's scraper code locally were both blocked by this session's permission system. They were not retried or worked around.
- Therefore the real dataset, the exact folder layout (`data/in_vitro` given vs `data/raw/in_vitro` written by the scraper), the VM's Python version and its disk space are unverified.
- Everything needed is prepared: `run_in_vitro_vm.sh` (verified end to end locally with real data in 1 min 50 s), the setup script (verified on Python 3.10), `doctor`/`inspect`, rollback, and troubleshooting in `RUN_IN_VITRO.md`.

## 12. GitHub integration readiness

Ready for review, **not merged**:

- the builder imports only 10 shared `mdkg` modules plus lxml/pyarrow/pyoxigraph (pyshacl/rdflib for validation);
- no DuckDB, no `requests`, no hard-coded paths;
- config-driven;
- tests run independently on Python 3.10.

`RAHAM_REPOSITORY_INTEGRATION_PLAN.md` lists the exact files, the one mechanical import change, and four PRs. Merging should wait until the VM run (NEXT_STEPS B1–B5) and the owner decisions (C) are done.
