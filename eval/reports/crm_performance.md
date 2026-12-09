# crm_performance: validation and hardening report

Source: Abbott CRM Product Performance Reports, editions 2017-2 … 2026-1 (18 of the 41 listed).

VM run `20261209T085645Z` (current, loaded):
- `scripts/run.sh crm_performance full` under `heavy.lock`, git `f8b7ab2`;
- about 7.5 min end to end once it held the lock: 41 downloads, two renderings, lookups, transform, validation and load;
- loaded into :3040 dataset `crm_performance` (2,166,751 triples incl. ontology + VoID; 2,166,442 N-Triples).

It replaces run `20261209T064439Z` (git `487821f`), which an independent check found to hold two systematic
reading errors and a double-counted group; see "Corrections" below. A local build of the current code on a Mac
gives the same cells, the same 87 disagreements and the same consistency results (it lacks only the two
printed-designation links, whose FRINK rows are fetched by the run).

## Corrections since run 20261209T064439Z

| Defect (found by an independent check) | Fix | Before → after |
|---|---|---|
| 2024-1 p156 and 2025-1 p165: survival rows printed with the 1-year value in the FAMILY column were read one year off | both extractors read a percent in the FAMILY column as year 1 (D19); positional trace | 25 rows corrected; positional trace on the old graph: **79 facts in the wrong column** (all on these two pages) → 0 |
| 2025-2 p145: the EXCLUDING table reprints the INCLUDING table; it was loaded as EXCLUDING | detected (cell-for-cell copy on the same page), not loaded, listed as a source anomaly (D20) | EXCLUDING survival points citing p145 in the graph: 40 → 0 |
| Detail-page and summary survival values merged into one curve (rising, mixed curves, e.g. 5810 2025-2) | survival points kept per printing (`rel:estimateSource`), curves checked within one printing (D5, D15) | survival points 38,051 → 58,451 (both printings kept); 81 of the 365 listed detail-vs-summary pairs are survival values |
| Microny "2425T/2525T/2535T" (summary) vs "2425T, 2525T & 2535K" (detail): two groups, counted twice | label correction 2535T → 2535K (52 rows); new hard check `model_in_one_group` (D13, D21) | models 187 → 186; 2425T registered in 2023-1 (ml_features) 15,962 (two groups of 7,981) → 7,981 |
| detail vs summary differences were a soft check | hard check; each of the 365 pairs found printed on both pages and listed with a reason (D5) | 521 soft → 365 hard, all listed |
| Trace checked "value and model somewhere on the page" | positional trace (`trace.py`): value in the model's row and the fact's column (D18) | 88,841 → 109,096 facts traced, 0 failing |
| Test fixture held verbatim text of six report pages | synthetic fixture (layout only; made-up models, names, values) (D22) | removed from the tree (history not rewritten) |
| Review step counted as passing | reported as PENDING | "61 passed, 1 pending review" |

Also new: ML table roles / interval counts / labels / `group_id` (D17), and 5157 / 5357 linked by the designation
the report prints (5157M/S, 5357M/S; D23).

### Spot check of corrected facts (25 cells)
A seeded sample of 25 corrected facts (7 from 2024-1 p156, 8 from 2025-1 p165, 4 Microny rows, 4 detail-page
EXCLUDING points of the formerly merged curves, 2 from the 2025-2 p145 INCLUDING table) was read off page images
rendered from the PDFs with `pdftoppm` (no text extraction; the one small-print FAMILY-column value in the sample zoomed at 400 dpi) and
queried in the loaded :3040 graph: **25 / 25 match** the printed values. On the same pages: the EXCLUDING value
under "1 YEAR" on 2024-1 p156 (PM2210 99.90 %) is below the INCLUDING 1-year value (99.92 %), which is only
possible if that column is year 2, confirming D19; the 2025-2 p145 EXCLUDING table is visibly identical to the
INCLUDING table, while the detail page prints a different EXCLUDING curve (5810: 99.93 / 99.11 vs 99.74 / 88.31).
In the graph: no EXCLUDING summary point cites 2025-2 p145, no observation of 2535T exists, and 2023-1 has one
observation of 2425T (registered 7,981).

## Ladder (validation.json: 61 passed, 1 pending review, 0 failed)

| Step | Result |
|---|---|
| 0 EDA | `eda_summary.json` written; narrative `sources/crm_performance/eda/EDA.md` |
| 1–2 format | riot clean; Jena SHACL on the whole graph: 0 violations |
| 2 identifiers | IRIs minted by `common.iri`, product codes / DIs valid |
| 3 extraction agreement | 384,786 cells, 99.9774 % identical between pdfplumber (A) and pdftotext + regex (B); 87 disagreements, all adjudicated with a reason (48 rows); 0 unaccepted extractor errors; no stale adjudication or label correction |
| 3 consistency (hard) | all pass. Listed source anomalies (each with page and reason): detail page ≠ summary table 365, rate ≠ count / denominator 16, categories ≠ Total 22, rising survival 6, reprinted survival table 1, sub-category > parent 1, active > registered 1, unparsable printed values 5; one model in two groups 0 |
| 3 consistency (soft, reported) | family name differs between printings 360; registered falling between editions 65; % returned with ≠ without 71; < 500 registered 0; survival sample < 200 0 |
| 3 reconciliation | per-edition totals recomputed from parser B alone (+ committed adjudications) = graph: 72 metrics (detail pages, registered implants, US malfunction totals, survival points per edition) |
| 3 citation trace | seeded sample of 100 facts (40 malfunction counts ≥ 10, 30 survival %, 30 registered) and **every** printed fact of 13 kinds (109,096) found in the model's row and the fact's column on the PDF page it cites (positional trace, `trace.py`) |
| 4 connections | all link targets exist on FRINK (UDI records, product codes, labelers, DIs); guards 0: no owl:sameAs, provenance on every typed node, page on every printed fact, counts xsd:integer, rates xsd:decimal, no float/double, no dangling IRI, no link without endpoint/evidence, no quantity on a not-reported count |
| 5 human spot check | **PENDING**: sheet ready (`eval/review/crm_performance.csv`, redrawn from this run), not yet filled |
| 6 competency | 19/19 match answers computed independently from parser B / editions.json / links.csv (TDB2 and live :3040), incl. q12: MAUDE malfunction reports (FRINK `ex:hasMDRStatistic`) for the ICD / CRT-D product codes our models link to |

### What the trace found
- The first exhaustive trace showed that 82 of 2,397 registered-implant figures (3.4 %) cited a page that does not print them.
- All were models without a detail page: the observation cited its first page, while the denominator is printed in another table.
- The seeded sample of 30 had missed it.
- That trace still only required the value somewhere on the page, so it passed the 79 year-shifted survival facts of the old run; the trace is now positional.
- Fix: an attribute printed on another page than the observation's gets a `rel:AttributeCitation` node with its own page (5,240 in the graph).
- Validation now traces every fact of these kinds, not only a sample.

## Graph
- 18 editions, 186 models, 2,693 observations (model group × edition × population).
- 57,458 malfunction counts (1 printed blank → `not_reported`, no quantity), 15,830 lead clinical counts, 58,451 survival points (kept per printing), 3,384 longevity estimates.

## GUDID links
168 model → GUDID record links for 123 models:

| Method | Links |
|---|---|
| exact-model | 91 |
| exact-catalog | 22 |
| printed-designation (5157 → 5157M/S, 5357 → 5357M/S, D23) | 2 |
| lead-length (e.g. 7122Q → 7122Q-52) | 53 |

Also 129 model → product code links, covering 16 product codes: DSI DTB DXY KRG LWO LWP LWS MXC NIK NKE NVN NVY NVZ OJX OSR PNJ.

| Device type | Models | With a GUDID record | Rate |
|---|---|---|---|
| CRT-D | 19 | 18 | 95 % |
| CRT-P | 6 | 6 | 100 % |
| ICD dual | 16 | 14 | 88 % |
| ICD single | 16 | 14 | 88 % |
| ICM | 7 | 7 | 100 % |
| leadless pacemaker | 4 | 4 | 100 % |
| pacemaker dual | 25 | 18 | 72 % |
| pacemaker single | 19 | 14 | 74 % |
| lead, defibrillation | 37 | 13 | 35 % |
| lead, left heart | 10 | 5 | 50 % |
| lead, pacing | 27 | 10 | 37 % |

The 63 unresolved models are listed with the reason in `out/<run>/unresolved_models.csv`. They are mostly older leads and generators, probably discontinued before or soon after GUDID listing began (not verified one by one): Riata / Riata ST defibrillation leads, older Tendril, IsoFlex and QuickSite leads, Affinity / Entity / Integrity pacemakers, and Atlas ICDs. The SPL™ leads (SP01–SP04) have no record on FRINK either. AccessGUDID search is only a cross-check: it does not match length-suffixed catalogue numbers. There is no general suffix rule (the report prints 7120 and 7120Q as different models).

GUDID product codes are as the records list them, and one code spans several of the report's device types
(NVZ: ICD and pacemaker records; LWS: defibrillation lead and ICD records; NIK: CRT-D, CRT-P and left-heart lead
records); `category_year.csv` inherits this, so a product-code row is not one device type.

## Outputs
- `category_year.csv`: 142 rows (product code × edition year, last edition of each year; cumulative since approval, Abbott models only).
- `ml_features.csv`: 2,665 rows × 70 columns (one per model per edition), plus `ml_features.dictionary.csv` / `.md`: every column has a role (identifier 6, feature 18, outcome 42, label 4), `_delta` interval counts, `group_id`, `surv_y1`…`surv_y10`, and how to split without leakage (by `group_id`, or by edition in time order).

## Hardening

| Check | Result |
|---|---|
| tests/crm_performance (CI, synthetic fixture: layout of seven report pages, made-up models and values, no report text, no PDF) | 50 tests pass |
| mutation tests that must fail | 29 |
| determinism, fixture | two builds → identical sorted N-Triples hash, identical CSVs |
| determinism, full scale (VM) | see drills below |
| update drill (fixture, CI) | unchanged → exit 3, cursor untouched; new edition → only it fetched; truncated PDF → refused, exit 1, no pending cursor; HTML page → refused |

The 29 mutation tests cover:
- agreement: B misreads a cell; adjudications removed; stale adjudication; stale label correction; unlisted unparsable value; a parser reading the FAMILY-column value the old way;
- consistency: rate ≠ count, sum ≠ Total, rising survival, active > registered, count > denominator, detail ≠ summary, one model in two groups, a reprinted survival table;
- the 11 graph guards;
- SHACL (link to a non-GUDID IRI);
- reconciliation (one registered value changed);
- trace: wrong page; attribute citations removed; survival values shifted one column (caught by position, while value-on-page alone would pass).

### Full-scale drills (VM, sandbox root, `--no-load`; run on git `487821f`, before the corrections)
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
