# crm_performance: validation and hardening report

Source: Abbott CRM Product Performance Reports, editions 2017-2 … 2026-1 (18 of the 41 listed).

VM run `20261210T050041Z` (current, loaded):
- `scripts/run.sh crm_performance full` under `heavy.lock`, git `713a187` (main with PR #21, plus the
  last-year-column fix below);
- loaded into :3040 dataset `crm_performance` (2,166,717 triples incl. ontology + VoID; 2,166,388 N-Triples);
- validation 61 passed, 1 pending review, 0 failed; both record traces pass (100 seeded facts; all 109,113
  printed facts of 14 kinds, 0 failing);
- determinism: two more transforms of the run's raw dir give the same sorted N-Triples (sha256 `90e45bb9…1f687c`);
- kgctl (own work and report dirs): as built L1 (L2-METADATA: licence not CC0, the PI decision already recorded
  for run `20261210T000811Z`); after `kgctl conform` L2, all checks pass.

Against the previous load, run `20261210T000811Z` (PR #21, the conformance fixes): 2,166,640 → 2,166,388
N-Triples. The 252 removed triples are exactly the 18 `/y11` survival points listed in "Value under the last
year header is not year 11"; none are added. `category_year.csv` and `links.csv` are identical,
`ml_features.csv` differs only in `max_months_reported` (132 → 120 on 12 model-editions) and `void.ttl` only in
`void:triples`.

Before that, run `20261209T094512Z` (git `828be36`): 41 downloads, two renderings, lookups, transform,
validation and load (about 7.5 min once it holds the lock); 19/19 competency queries and the 25-cell spot check
below passed on :3040.

It follows run `20261209T085645Z` (git `f8b7ab2`): the same facts, before the ML roles and the other-printing
annotation described in "Counts printed differently on two pages" below.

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

Also new: the other-printing annotation and ML quality flags (next section), ML table roles / interval counts / labels / `group_id` (D17), and 5157 / 5357 linked by the designation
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

## Value under the last year header is not year 11 (review item C53)

A blind review of the review sheet marked C53 wrong: 2025-1 p165, 5610 INCLUDING, "survival at 11 years" 66.77 %,
printed under "10 YEAR" in a table with year headers 1 to 10 and a further 99.92 % in the FAMILY column. Both
renderings confirm that position (pdfplumber: 99.92 % at x 144 under FAMILY at 145; 66.77 % at x 713 under
"10 YEAR" at 711). The proposed explanation, every value of the row one year off, does not hold:

- **Years 1 to 10 were right.** Read with the FAMILY value as year 1 (D19), the 25 rows of 2024-1 p156 and
  2025-1 p165 match the same models in the previous and next editions (mean absolute difference 0.00 to 0.24
  points per row); read by the header labels they do not (0.004 to 3.55). The 2025-1 FAMILY values of 5626 /
  5620 / 5610 (99.92 / 99.86 / 99.92) are their printed 1-year values in 2024-1 and 2024-2 (5626 and 5620 also
  in 2025-2 and 2026-1, which no longer list 5610).
- **The value under the last year header was wrong.** In the 18 of those rows that fill every column (11 values
  for 10 headers) it equals the previous edition's 10-year value, 18 of 18; no edition prints an 11-year summary
  value. It had been loaded as an 11-year point (5 of them rising above year 10 and excused as a source quirk).
  It is now listed in `assembly_anomalies.csv` (`survival_stale_last_year_column`) and not loaded (D19).
- **No other row.** An independent scan of the layout text of all 41 editions (302 summary and 4,605 detail
  survival tables) finds a value under a non-year column or more values than year columns only on these 25 rows
  (and the two detail rows whose interval labels are printed twice, D6, which neither extractor reads).
- **Guarded.** The positional trace fails a summary survival value whose year lies beyond the table's last
  "N YEAR" header; on the graph of run `20261209T094512Z` it fails exactly the 18 points. Regression and
  mutation tests use a fixture row printed the same way.

| Edition / page | Model | Table | Dropped "y11" | Previous edition y10 | Equal | Kept y10 |
|---|---|---|---|---|---|---|
| 2024-1 p156 | 5810 | EXCLUDING | 95.68% | 95.68% | yes | 95.68% |
| 2024-1 p156 | 5816 | EXCLUDING | 98.65% | 98.65% | yes | 98.64% |
| 2024-1 p156 | 5820 | EXCLUDING | 98.57% | 98.57% | yes | 98.57% |
| 2024-1 p156 | 5826 | EXCLUDING | 99.01% | 99.01% | yes | 99.01% |
| 2024-1 p156 | PM2110 | EXCLUDING | 99.90% | 99.90% | yes | 99.90% |
| 2024-1 p156 | PM2210 | EXCLUDING | 99.69% | 99.69% | yes | 99.69% |
| 2025-1 p165 | 5610 | EXCLUDING | 97.84% | 97.84% | yes | 97.80% |
| 2025-1 p165 | 5620 | EXCLUDING | 99.52% | 99.52% | yes | 99.52% |
| 2025-1 p165 | 5626 | EXCLUDING | 99.71% | 99.71% | yes | 99.71% |
| 2025-1 p165 | PM1110 | EXCLUDING | 99.92% | 99.92% | yes | 99.92% |
| 2025-1 p165 | PM1210 | EXCLUDING | 99.70% | 99.70% | yes | 99.71% |
| 2025-1 p165 | PM1240 | EXCLUDING | 98.41% | 98.41% | yes | 98.28% |
| 2025-1 p165 | 5610 | INCLUDING | 66.77% | 66.77% | yes | 66.30% |
| 2025-1 p165 | 5620 | INCLUDING | 93.35% | 93.35% | yes | 93.36% |
| 2025-1 p165 | 5626 | INCLUDING | 98.88% | 98.88% | yes | 98.89% |
| 2025-1 p165 | PM1110 | INCLUDING | 99.54% | 99.54% | yes | 99.55% |
| 2025-1 p165 | PM1210 | INCLUDING | 99.19% | 99.19% | yes | 99.19% |
| 2025-1 p165 | PM1240 | INCLUDING | 97.64% | 97.64% | yes | 97.49% |

Effect (local build of the fix, confirmed by VM run `20261210T050041Z` against run `20261210T000811Z`): 18
survival points removed (252 triples), nothing added; `ml_features.csv` changes only in `max_months_reported`
(132 → 120 on 12 model-editions); `category_year.csv` and `links.csv` unchanged. The
review sheet keeps C53 as sampled: its "wrong" verdict is this finding.

## Counts printed differently on two pages
A US malfunction count printed on the detail page and in a summary table with different values keeps the
detail-page value (D5). There are 66 such count cells (0 worldwide). Since run `20261209T094512Z` each carries
`rel:quantityInOtherPrinting`, `rel:otherPrintingPage` and `rel:otherPrintingTable` in the graph, and the
citation trace checks the other value on its own page (35 values ≥ 10, 0 failing; the detail values are traced
as `malfunction_quantity`).

34 of the 66 are **Total** cells: the counts `us_malfunctions_total` and the ML labels are computed from. In
`ml_features.csv` their rows get `printings_disagree_label_totals` and `us_malfunctions_total_other_printing`.
**30 rows** have such a Total feeding a label, and **60 rows** carry `label_check_printings` = 1 (that edition,
or the previous / next edition of the same model, whose delta and forecast labels use it). Exclude these rows,
or check that a result holds with the other printing. The 32 non-Total cells (category rows) affect only the
`us_<class>` outcome columns (`printings_disagree_us_counts` > 0 on 34 rows).

The 34 Total cells (all listed in `source_anomalies.csv`, check `detail_vs_summary`):

| Edition | Model (population) | Total | Detail page (used) | Other printing | us_malfunctions_total used → other | Feeds a label |
|---|---|---|---|---|---|---|
| 2017-2 | 1458Q | lead total | 435 (p80) | 434 (p96, lead_malf_us) | 435 → 434 | yes |
| 2018-1 | 1458Q | lead total | 495 (p81) | 494 (p97, lead_malf_us) | 495 → 494 | yes |
| 2018-2 | 1458Q | lead total | 539 (p81) | 538 (p97, lead_malf_us) | 539 → 538 | yes |
| 2019-1 | 1458Q | lead total | 587 (p81) | 586 (p97, lead_malf_us) | 587 → 586 | yes |
| 2019-2 | 1458Q | lead total | 723 (p83) | 722 (p99, lead_malf_us) | 723 → 722 | yes |
| 2019-2 | PM3262 | with comp. therapy | 1 (p68) | 2 (p76, gen_malf_us_with) | 3 → 4 | yes |
| 2019-2 | PM3562 | with comp. therapy | 1 (p67) | 0 (p76, gen_malf_us_with) | 1 → 0 | yes |
| 2020-1 | 1458Q | lead total | 713 (p83) | 712 (p99, lead_malf_us) | 713 → 712 | yes |
| 2020-1 | CD3249-40Q (advisory) | without comp. therapy | 36 (p40) | 38 (p61, gen_malf_us_without) | – → – | no (total blank) |
| 2020-2 | 1458Q | lead total | 765 (p83) | 764 (p99, lead_malf_us) | 765 → 764 | yes |
| 2021-1 | 1458Q | lead total | 816 (p84) | 815 (p100, lead_malf_us) | 816 → 815 | yes |
| 2021-2 | 1458Q | lead total | 862 (p84) | 861 (p100, lead_malf_us) | 862 → 861 | yes |
| 2021-2 | 5380 | with comp. therapy | 2 (p227) | 5 (p235, gen_malf_us_with) | 274 → 303 | yes |
| 2021-2 | 5380 | without comp. therapy | 272 (p227) | 298 (p236, gen_malf_us_without) | 274 → 303 | yes |
| 2021-2 | CD3365-40Q (non_advisory) | with comp. therapy | 18 (p24) | 9 (p61, gen_malf_us_with) | 531 → 511 | yes |
| 2021-2 | CD3365-40Q (non_advisory) | without comp. therapy | 24 (p24) | 13 (p62, gen_malf_us_without) | 531 → 511 | yes |
| 2022-1 | 1458Q | lead total | 905 (p84) | 904 (p100, lead_malf_us) | 905 → 904 | yes |
| 2022-2 | 1458Q | lead total | 939 (p84) | 938 (p100, lead_malf_us) | 939 → 938 | yes |
| 2023-1 | 1458Q | lead total | 980 (p84) | 979 (p100, lead_malf_us) | 980 → 979 | yes |
| 2023-2 | 1458Q | lead total | 1043 (p63) | 1042 (p73, lead_malf_us) | 1043 → 1042 | yes |
| 2024-1 | 1056K | lead total | 59 (p67) | 56 (p71, lead_malf_us) | 59 → 56 | yes |
| 2024-1 | 1056T | lead total | 274 (p66) | 181 (p71, lead_malf_us) | 274 → 181 | yes |
| 2024-1 | 1058T | lead total | 61 (p65) | 35 (p71, lead_malf_us) | 61 → 35 | yes |
| 2024-1 | 1156T | lead total | 267 (p63) | 171 (p71, lead_malf_us) | 267 → 171 | yes |
| 2024-1 | 1158T | lead total | 168 (p64) | 106 (p71, lead_malf_us) | 168 → 106 | yes |
| 2024-1 | 1258T | lead total | 323 (p62) | 317 (p71, lead_malf_us) | 323 → 317 | yes |
| 2024-1 | 1456Q | lead total | 120 (p60) | 118 (p71, lead_malf_us) | 120 → 118 | yes |
| 2024-1 | 1458Q | lead total | 1074 (p61) | 1063 (p71, lead_malf_us) | 1074 → 1063 | yes |
| 2024-1 | CDDRA500Q (non_advisory) | without comp. therapy | 9 (p74) | 13 (p95, gen_malf_us_without) | – → – | no (total blank) |
| 2024-2 | 5826 | without comp. therapy | 212 (p151) | 213 (p155, gen_malf_us_without) | 220 → 221 | yes |
| 2025-1 | LSP201A | with comp. therapy | 0 (p170) | 10 (p174, gen_malf_us_with) | 13 → 23 | yes |
| 2025-1 | LSP202V | with comp. therapy | 0 (p169) | 1 (p174, gen_malf_us_with) | 5 → 6 | yes |
| 2025-1 | PM2160 | without comp. therapy | 33 (p143) | 35 (p153, gen_malf_us_without) | 33 → 35 | yes |
| 2025-2 | LSP202V | with comp. therapy | 0 (p161) | 3 (p166, gen_malf_us_with) | 5 → 8 | yes |

The 2024-1 lead summary (p71) prints lower totals than the detail pages for all eight leads listed, much lower
for four (1056T 274 vs 181, 1058T 61 vs 35, 1156T 267 vs 171, 1158T 168 vs 106), and 1458Q's summary is one lower than its detail page in every edition from 2017-2 to 2024-1. Both
printings are the report's own; the report does not say which is right.

ML roles: `number_of_us_advisories`, `advisory_registered_us_implants`, `populations`,
`estimated_active_us_implants` and `active_share` are `outcome_adjacent`, not default features (advisories
usually follow malfunctions; active implants fall with removals). The 13 `feature` columns are pinned by an
allow-list test.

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
| 3 citation trace | seeded sample of 100 facts (40 malfunction counts ≥ 10, 30 survival %, 30 registered) and **every** printed fact of 14 kinds (109,131, incl. the 35 other-printing counts ≥ 10) found in the model's row and the fact's column on the PDF page it cites (positional trace, `trace.py`) |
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
- `ml_features.csv`: 2,665 rows × 74 columns (one per model per edition), plus `ml_features.dictionary.csv` / `.md`: every column has a role (identifier 6, feature 13, outcome_adjacent 5, outcome 42, label 4, quality 4), `_delta` interval counts, `group_id`, `surv_y1`…`surv_y10`, and how to split without leakage (by `group_id`, or by edition in time order).

## Hardening

| Check | Result |
|---|---|
| tests/crm_performance (CI, synthetic fixture: layout of seven report pages, made-up models and values, no report text, no PDF) | 52 tests pass |
| mutation tests that must fail | 30 |
| determinism, fixture | two builds → identical sorted N-Triples hash, identical CSVs |
| determinism, full scale (VM) | see drills below |
| update drill (fixture, CI) | unchanged → exit 3, cursor untouched; new edition → only it fetched; truncated PDF → refused, exit 1, no pending cursor; HTML page → refused |

The 30 mutation tests cover:
- agreement: B misreads a cell; adjudications removed; stale adjudication; stale label correction; unlisted unparsable value; a parser reading the FAMILY-column value the old way;
- consistency: rate ≠ count, sum ≠ Total, rising survival, active > registered, count > denominator, detail ≠ summary, one model in two groups, a reprinted survival table;
- the 11 graph guards;
- SHACL (link to a non-GUDID IRI);
- reconciliation (one registered value changed);
- trace: wrong page; attribute citations removed; survival values shifted one column (caught by position, while value-on-page alone would pass);
- a Total printed differently on two pages: annotated in the graph, flagged in the ML table, each value traced on its own page.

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
