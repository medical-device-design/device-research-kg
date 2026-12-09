# crm_performance: validation and hardening report

Source: Abbott CRM Product Performance Reports, editions 2017-2 … 2026-1 (18 of the 41 listed).

VM run `20261209T064439Z`:
- `scripts/run.sh crm_performance full` under `heavy.lock`, git `487821f`;
- 19 min 16 s end to end: 41 downloads, two renderings, lookups, transform, validation and load;
- loaded into :3040 dataset `crm_performance` (1,884,772 triples incl. ontology + VoID).

A local build on a Mac (pdftotext 26.12, pdfplumber 0.11.11) and the VM build (pdftotext 22.02, pdfplumber 0.11.10) agree:
- the same cells and the same 87 disagreements;
- the same 1,884,463 N-Triples;
- a byte-identical `category_year.csv`.

## Ladder (validation.json, 59 checks, passed)

| Step | Result |
|---|---|
| 0 EDA | `eda_summary.json` written; narrative `sources/crm_performance/eda/EDA.md` |
| 1–2 format | riot clean; Jena SHACL on the whole graph: 0 violations |
| 2 identifiers | IRIs minted by `common.iri`, product codes / DIs valid |
| 3 extraction agreement | 384,761 cells, 99.9774 % identical between pdfplumber (A) and pdftotext + regex (B); 87 disagreements, all adjudicated with a reason (48 rows); 0 unaccepted extractor errors; no stale adjudication or label correction |
| 3 consistency (hard) | all pass. Listed source anomalies (each with page and reason): rate ≠ count / denominator 16, categories ≠ Total 22, rising survival 6, sub-category > parent 1, active > registered 1, unparsable printed values 5 |
| 3 consistency (soft, reported) | detail page ≠ summary table 521 facts; registered falling between editions 65; % returned with ≠ without 71; < 500 registered 0; survival sample < 200 0 |
| 3 reconciliation | per-edition totals recomputed from parser B alone (+ committed adjudications) = graph: 72 metrics (detail pages, registered implants, US malfunction totals, survival points per edition) |
| 3 citation trace | seeded sample of 100 facts (40 malfunction counts ≥ 10, 30 survival %, 30 registered) and **every** printed fact of 13 kinds (88,841) found on the PDF page it cites (value as printed + model number) |
| 4 connections | all link targets exist on FRINK (UDI records, product codes, labelers, DIs); guards 0: no owl:sameAs, provenance on every typed node, page on every printed fact, counts xsd:integer, rates xsd:decimal, no float/double, no dangling IRI, no link without endpoint/evidence, no quantity on a not-reported count |
| 5 human spot check | sheet ready (`eval/review/crm_performance.csv`), not yet filled |
| 6 competency | 19/19 match answers computed independently from parser B / editions.json / links.csv (TDB2 and live :3040), incl. q12: MAUDE malfunction reports (FRINK `ex:hasMDRStatistic`) for the ICD / CRT-D product codes our models link to |

### What the trace found
- The first exhaustive trace showed that 82 of 2,397 registered-implant figures (3.4 %) cited a page that does not print them.
- All were models without a detail page: the observation cited its first page, while the denominator is printed in another table.
- The seeded sample of 30 had missed it.
- Fix: an attribute printed on another page than the observation's gets a `rel:AttributeCitation` node with its own page (5,253 in the graph).
- Validation now traces every fact of these kinds, not only a sample.

## Graph
- 18 editions, 187 models, 2,706 observations (model group × edition × population).
- 57,666 malfunction counts (1 printed blank → `not_reported`, no quantity), 15,830 lead clinical counts, 38,051 survival points, 3,384 longevity estimates.

## GUDID links
166 model → GUDID record links:

| Method | Links |
|---|---|
| exact-model | 91 |
| exact-catalog | 22 |
| lead-length (e.g. 7122Q → 7122Q-52) | 53 |

Also 127 model → product code links, covering 16 product codes: DSI DTB DXY KRG LWO LWP LWS MXC NIK NKE NVN NVY NVZ OJX OSR PNJ.

| Device type | Models | With a GUDID record | Rate |
|---|---|---|---|
| CRT-D | 19 | 18 | 95 % |
| CRT-P | 6 | 6 | 100 % |
| ICD dual | 16 | 14 | 88 % |
| ICD single | 16 | 14 | 88 % |
| ICM | 7 | 7 | 100 % |
| leadless pacemaker | 4 | 4 | 100 % |
| pacemaker dual | 25 | 17 | 68 % |
| pacemaker single | 20 | 13 | 65 % |
| lead, defibrillation | 37 | 13 | 35 % |
| lead, left heart | 10 | 5 | 50 % |
| lead, pacing | 27 | 10 | 37 % |

The 66 unresolved models are listed with the reason in `out/<run>/unresolved_models.csv`. They are mostly older leads and generators, probably discontinued before or soon after GUDID listing began (not verified one by one): Riata / Riata ST defibrillation leads, older Tendril, IsoFlex and QuickSite leads, Affinity / Entity / Integrity pacemakers, and Atlas ICDs. The SPL™ leads (SP01–SP04) have no record on FRINK either. AccessGUDID search is only a cross-check: it does not match length-suffixed catalogue numbers.

## Outputs
- `category_year.csv`: 142 rows (product code × edition year, last edition of each year; cumulative since approval, Abbott models only).
- `ml_features.csv`: 2,678 rows × 50 columns, plus `ml_features.dictionary.csv`.

## Hardening

| Check | Result |
|---|---|
| tests/crm_performance (CI, fixtures = six pages of the two text renderings of 2026-1, no PDF) | 41 tests pass on py3.10 and py3.12 |
| mutation tests that must fail | 24 |
| determinism, fixture | two builds → identical sorted N-Triples hash, identical CSVs |
| determinism, full scale (VM) | see drills below |
| update drill (fixture, CI) | unchanged → exit 3, cursor untouched; new edition → only it fetched; truncated PDF → refused, exit 1, no pending cursor; HTML page → refused |

The 24 mutation tests cover:
- agreement: B misreads a cell; adjudications removed; stale adjudication; stale label correction; unlisted unparsable value;
- consistency: rate ≠ count, sum ≠ Total, rising survival, active > registered, count > denominator;
- the 11 graph guards;
- SHACL (link to a non-GUDID IRI);
- reconciliation (one registered value changed);
- trace: wrong page; attribute citations removed.

### Full-scale drills (VM, sandbox root, `--no-load`)
Script `drill.sh` (VM `tmp/crm-performance-work`, log kept). Upstream = an offline copy of the real run's index page and PDFs; run under `heavy.lock`.

| Drill | Result |
|---|---|
| 1 `full`, editions ≤ 2025-2 | exit 0, validated (17 editions, 1,796,220 triples, 186 models); cursor at 2025-2 (40 editions listed) |
| 2 `update`, full index | only 2026-1 `new` (40 `unchanged`), 1 edition rendered and 17 renderings reused; rebuilt with 18 editions (1,884,463 triples), validated; cursor → 2026-1 |
| 3 `update`, nothing changed | fetch exit 3 → run.sh "nothing new upstream", cursor unchanged |
| 4 `update`, 2026-1 PDF truncated upstream | refused at fetch ("no %%EOF marker … truncated or corrupted"), run fails (exit 1); cursor unchanged, no pending cursor |
| 5 determinism: transform the real run's raw dir twice | sorted N-Triples sha256 `3f7bc7b3…0e7694` for both, identical to the loaded run `20261209T064439Z` (1,884,463 lines) |

The drills use `--no-load`. The load step is the same `run.sh` path that loaded the real run (load only after validate exits 0).

## What passing tells us, and what it does not
Passing tells us:
- the numbers in the graph are the numbers printed in the reports, on the pages cited;
- they were read by two methods that share no code, with every disagreement explained;
- they are internally consistent, or the inconsistency is the source's own and is listed;
- the graph is well-formed, typed, and linked only to FRINK nodes that exist.

It does not tell us:
- that the manufacturer's numbers are true or complete. They are Abbott's own figures. Malfunctions count only returned and lab-confirmed devices, so they are an undercount (the report says so itself).
- anything about the population behind the US figures beyond what the report defines: US-registered implants only, i.e. those whose patient and device data reached Abbott.
- anything about models below the 500-registered-implant threshold, or survival intervals with fewer than 200 devices; these are absent, not zero.
- anything comparable across manufacturers.
- that a GUDID link is right beyond exact identifier matching. Precision comes from the review sheet once it is filled.
