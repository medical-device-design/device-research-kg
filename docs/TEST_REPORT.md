# Test report: what our checks show, and what they do not

Our advisor asked: "What would passing these tests tell us, and what would we still not know?"
This report answers that for each data source. It lists every step of our validation ladder with its real result
and where the evidence is. The last section states plainly what the tests do not establish.

Status, 10 December: the October PubMed graph, Open Payments, Health Canada incidents, device cybersecurity, Abbott CRM
reports and the hub are reported. The tables in §2.1–2.3 and §2.5 give the first build of each source; the latest builds and their
changes are noted under each heading. Step 5 is now a **blind AI review** of 560 sampled items
(`eval/review/ai_review/`, PRs #29, #31), not a human review; a human check of a subset is still to come.
All final builds are merged on `main` and loaded on `:3040`; nothing has been uploaded to lakeFS or FRINK. **Final integration run** (PR #15, `eval/reports/final_run.md`, started 2026-12-11 01:10Z):
cross-dataset suite 68 checks, 58 pass, 3 warn, **7 fail** (known defects: the hub writes 0 for missing cyber and
Canadian top-problem values, totals identical; the hub's `core:sourceDataset` is a string literal; the Health Canada
licence node lacks `core:sourceDataset`; mixed datatypes for `dct:license`, SKOS labels and 4 hub predicates). All 33
cross-dataset questions pass; the hub equals a raw recount for Open Payments and Health Canada. kgctl: every source L1
with 0 L1 errors, device_cyber L2. pytest: 742 passed, 9 skipped, 1 xfailed, 0 failed (`-m vm` 1 passed, `-m network`
1 passed). Independent audit against live sources (finished 04:02Z): no data defect in the final builds; every field
below 100% is a redaction, an upstream change after the build or a comparison artefact; privacy scan 0 NPI / name /
address hits; the stale published numbers it found are corrected (details in `final_run.md`). Union of the new graphs 43,290,967 triples, 0 shared.

## 1. The validation ladder

Every source must report every step in its `validation.json` (`docs/PLAN.md` §8). Steps 1–4 and 6 are automated and run
on every build; a build is loaded into the test database only if they pass. Step 5 needs people.

| Step | Name | Question it answers | Kind of evidence |
|---|---|---|---|
| 0 | Exploratory analysis | What is actually in the raw data, before we decide what to keep? | `sources/<key>/eda/EDA.md`, decisions in `DECISIONS.md` |
| 1 | Format | Is the output valid RDF that follows our own schema? | `riot --validate`, SHACL, vocabulary check |
| 2 | Identifiers | Is every identifier well formed (GTIN-14 check digit, NCT, CVE, CWE, product code, dates)? | regex and check-digit tests |
| 3 | Reconciliation | Does the graph contain exactly what the raw files contain (rows, distinct keys, dollars, incidents)? | raw counts = SPARQL counts |
| 4 | Connections | What share of join keys land on a real record in the existing KG, and are collisions rejected? | join rates; guard queries that must return 0 |
| 5 | Human spot-check | When a person looks at a random sample of links, how many are right? | `eval/review/<key>.csv`, precision with Wilson 95% CI |
| 6 | Competency queries | Can the graph answer the questions it was built for, correctly and fast enough? | `queries/*.rq` with expected results and timings |

Software unit tests (`tests/`, run in CI) are separate from the ladder. They check that the code does what we intended
on small synthetic inputs.

## 2. New sources (December 2026)

### 2.1 Open Payments (`open_payments`)

**Final build** `20261210T223408Z` (PR #26), validation passed, 18,770,219 triples loaded on `:3040`; 449,559 payments,
838 product codes, link rates as below. Determinism: two transforms give byte-identical files. Audit: counts equal live
CMS. kgctl: L1; 4 L2 errors left, all PI-owned (3 identifier mapping rows, 1 kgctl false positive).
**Privacy: pass, with documented limits.** After the first build, independent checks found investigator surnames inside
study-name text that the privacy guard missed; eight rounds of checks and fixes followed (`DECISIONS.md` D24,
`eval/reports/open_payments_hardening.md` §11–§14). The final build passes every privacy check. Known limits: about
26–34 payments may contain the single surname of a person listed on no row (not findable without a name dictionary);
one 2-letter surname glued into a code; a name after a redaction tag used as a label; 51 payments over-redacted (4
words show `[PI]` where no person is named).

PR #8. VM run `20261208T222611Z` (`scripts/run.sh open_payments full`), research payments for program years 2021–2025
(CMS publication of 2026-06-30). Source of every number: the run's `validation.json`, `sources/open_payments/eda/EDA.md`,
`DECISIONS.md` and the PR description. The graph has 18,766,903 triples.

| Step | Result | Evidence |
|---|---|---|
| 0 EDA | Pass. 4,747,581 raw rows scanned before the converter; 18 decisions (D1–D18), each citing a finding; no personal column in the allow-list | `eda/EDA.md`, `DECISIONS.md` |
| 1 Format | Pass. `riot` on 8 files, 0 errors; 8 classes and 56 predicates, all declared; SHACL on a seeded sample of 1,500 payments plus all entities, 0 violations | `validation.json` step 1 |
| 2 Identifiers | Pass. 2,131/2,131 normalised GS1 DIs pass the check digit; 83 non-GS1 DIs well formed; 731/731 NCTs and 837/837 product codes valid. 22 distinct quarantined PDIs (12 Excel-mangled, 5,383 mentions) are kept verbatim and never used as identifiers | step 2 |
| 3 Reconciliation | Pass. An independent pandas recount of the raw CSVs equals SPARQL on 15 metrics (rows, device mentions, cents, per year), 0 mismatches: 449,559 payments; 578,762 device mentions; $2,372,887,757.43 | step 3 |
| 4 Connections | Pass. PDI → GUDID on FRINK: 2,173 of 2,214 distinct usable PDIs (98.1%), 442,531 of 442,855 usable mentions (99.93%); all 2,173 UDI links re-checked, 0 missing. 321,057 payments (71.4%) reach an FDA product code (837 codes). 682 of 731 device NCTs (93.3%) exist in clinical-trials-kg. 15 guard queries = 0, including personal-data predicates, e-mail literals and quarantined PDIs used as links; 0 of 16,667 raw NPIs appear as a literal | step 4 |
| 5 Review | Blind AI review: payment matches CMS 50/50 (Wilson 95% 92.9–100%); device matches 34/36 (81.9–98.5%; 2 unsure); trial matches 6/6 | `eval/review/ai_review/ai_review_score.json` |
| 6 Competency queries | Pass. 20 of 20 queries on `:3040`, 0.02–13.9 s each | `queries/RESULTS_3040.md` |

What the tests cannot fix: 23.5% of device mentions have no usable PDI and cannot be linked; 41 well-formed DIs are not in
GUDID; 398 DIs carry several product codes, so dollar totals per code must count each payment once per code and must not
be summed across codes; and the data covers only research payments that manufacturers report to CMS.
_The source does not yet write the `category_year.csv` export the hub reads, so Open Payments columns are not in the hub
table yet._

### 2.2 Health Canada incidents (`hc_incidents`)

**Latest build** `20261210T041134Z` (PR #30), 19,743,174 triples loaded on `:3040`, local only. Adds a device-fault
label from the investigation conclusion codes: device_caused 40,049; falsified_device 8; known_inherent_risk 14,697;
not_device_caused 13,635; unknown 259,041 (`eval/reports/hc_incidents_device_fault.md`). kgctl: L1 passes; the only L2
finding is the licence (a PI decision).

PR #6. VM run `20261208T220405Z` (`scripts/run.sh hc_incidents full`), extract folder "2026-07-31 extract".
Source of every number: the run's `validation.json`, `sources/hc_incidents/eda/EDA.md` and the PR description.
The graph has 18,872,454 triples and stays local (licence; not published to FRINK).

| Step | Result | Evidence |
|---|---|---|
| 0 EDA | Pass. Written before the converter; 21 decisions (D1–D21), each citing a finding | `eda/EDA.md`, `DECISIONS.md` |
| 1 Format | Pass. `riot` on 6 files, 0 errors; SHACL on a structured sample, 0 violations; 0 undeclared terms | `validation.json` step 1 |
| 2 Identifiers | Pass with warning. 2,647/2,647 preferred-name codes, 1,855/1,855 FDA codes on link nodes, 1,520/1,520 IMDRF codes and 327,430/327,430 receipt dates valid. 5 impossible dates (e.g. `0005-12-27`) dropped; 9 future dates kept and flagged | step 2 |
| 3 Reconciliation | Pass. 105 raw-vs-SPARQL metrics, 0 mismatches: 327,430 incidents; 350,240 incident-device pairs; 22,977 devices; 4,275 companies; 2,266,549 code assignments; 3,131 deaths; 54,701 injuries (also per year) | step 3 |
| 4 Connections | Pass. 1,547 of 2,647 codes linked = 257,355 of 350,299 device rows (73.5%); 1,544/1,544 FDA targets exist on FRINK; 249 collision codes (13,379 rows) rejected; 18 guard queries = 0 (no dangling links, no e-mail literals, no accepted link from a collision or below confidence 0.6) | step 4 |
| 5 Review | Blind AI review: accepted links 78/80 correct (97.5%, 91.3–99.3%), 2 unsure, 0 wrong; incident records match Health Canada 48/50 (the 2 were a display cut on the sheet, not graph errors, PR #30); device-fault label 55/60 before the D13 fix. Earlier build check: 70/70 links | `ai_review_score.json`; `EDA.md` §8 |
| 6 Competency queries | Pass. 20 queries; 19 run locally in 1.0–6.7 s each; 5 answers equal independent pandas answers from the raw files; 1 runs on FRINK | step 6 |

Data-quality findings that the tests do not fix: report volume drops about threefold from May 2025 (flagged `regime_break`);
IMDRF coding covers over 90% of reports only from 2018; 39,662 incidents fall into 12,749 near-duplicate groups (kept);
codes are attached to the incident, not to one device; a device filed under the wrong Health Canada code inherits that
code's link (e.g. 769 HeartWare device rows under `80FRN`, infusion pump).

### 2.3 Device cybersecurity (`device_cyber`)

**Latest build** `20261210T013428Z` (PR #27), 120,084 triples loaded: 119,746 instance triples plus ontology and VoID;
586 products. All 843 candidate links stay in the graph with
their score; `category_year` counts only links scoring ≥ 0.50 (was 0.25), which covers 95 product codes. kgctl: L2.

PR #9. VM run `20261208T231047Z`, loaded into the `:3040` test store `device_cyber`. Sources: CISA ICS medical advisories
(ICSMA, CSAF 2.0), NVD CVE API 2.0, MITRE CWE 5.0 and CISA Known Exploited Vulnerabilities (KEV). Source of every number:
the run's `validation.json` and `cq_fuseki.json`, `sources/device_cyber/EDA.md`, `DECISIONS.md` and the PR description.
The graph has 119,853 N-Triples lines (119,721 distinct triples; 132 duplicate lines, gone in later builds): 193 advisories (2016–2026), 532 CVEs, 2,376 remediations (1,263 vendor fixes, 1,113
mitigations), 148 CWEs used, 12 known-exploited CVEs, 83 vendors and 616 products (586 in the latest build, D25).

| Step | Result | Evidence |
|---|---|---|
| 0 EDA | Pass. Written before the converter; 17 decisions (D1–D17), each citing a finding | `EDA.md`, `DECISIONS.md` |
| 1 Format | Pass. `riot` on 3 files, 0 errors; SHACL 0 violations; all 119,853 triples use declared vocabulary | `validation.json` step 1 |
| 2 Identifiers | Pass. ICSMA, CVE and CWE ids, release dates, CPE 2.3 strings, product codes and the GS1 check digit of linked UDI records | step 2 |
| 3 Reconciliation | Pass. Counts recomputed from the raw files equal the graph on 23 metrics (advisories, CVEs, remediations, products, scores, CWEs, KEV, NVD) | step 3; PR #9 |
| 4 Connections | **Warn.** 532 of 532 CVEs found in NVD. 6 CWE ids named by NVD are retired categories missing from CWE 5.0 (CWE-16, -17, -255, -264, -310, -388). All 137 linked product codes, 227 labelers and 138 UDI records exist on FRINK. 13 guard queries = 0, including e-mail literals and `owl:sameAs`. Name-based candidate links: 50 of 83 vendors to a GUDID labeler; 311 of 616 products to a product code at confidence ≥ 0.25 | step 4 |
| 5 Review | Blind AI review of the 200-row stratified sample: population-weighted precision 69% (62–77%) at score ≥ 0.25 and about 86% at ≥ 0.50, so the cut-off was raised (D28). Second reviewer agreed on 28 of 40 (kappa 0.48), mostly on GUDID secondary codes | `ai_review_score.json`; D18, D28 |
| 6 Competency | 18/18 queries pass on `:3040`, 0.01–3.4 s (one query federates to the October recalls on `:3031`) | `cq_fuseki.json` |

What this source cannot tell us (from the EDA): no remediation carries a date and no product has a "fixed" status, so
**time to fix cannot be measured**; only the lag from advisory to NVD publication (median 1 day) can. NVD and CISA name a
different weakness for 108 CVEs and differ in CVSS v3 score on 218 of 509. Brand family names (e.g. "Alaris") pull in
accessory and disposable product codes, so link precision is unknown until review. Advisories are disclosures, not
counts of vulnerable or patched devices, and a device without an advisory is not shown to be secure.

### 2.4 Abbott CRM Product Performance Reports (`crm_performance`)

PRs #19 and #28. Latest build `20261210T050041Z`: 2,166,388 N-Triples, 2,166,717 loaded with ontology and VoID; 186
models in 18 editions; 168 model → GUDID links. Facts only, each cited to edition and page; no report text in the
repository. Source: the PR descriptions, `eval/reports/crm_performance.md`, the run's `validation.json`.

| Step | Result |
|---|---|
| 1–3 Format, identifiers, reconciliation | Two independent extractors agree on 99.977% of 384,786 cells; all 87 disagreements adjudicated; riot and SHACL clean; per-edition totals equal the graph |
| 4 Connections | 168 links to GUDID records; every target checked on FRINK; unresolved models listed with a reason |
| 5 Review | Blind AI review: real values 51/52 confirmed, 0 wrong; 8/8 planted decoys caught; device links 40/40. The 1 unsure exposed 18 stale values stored as "year 11"; they were dropped in PR #28 (years 1–10 unchanged) |
| 6 Competency and trace | 19/19 queries; all 109,113 printed facts trace to the model's row and the fact's column on the cited page |

kgctl: L1 passes; the only L2 finding is the licence (facts from an "All Rights Reserved" report), a PI decision.

### 2.5 Hub and querying

**Product code × year table** (PR #5, `hub/category_year/`). Final build `20261210T231649Z` (PR #32; 2,490,773 triples
loaded): the same 7,393 codes × 51 years (377,043 rows), with Health Canada, Open Payments, cyber and Abbott columns,
built from the four final source runs.

| Step | Result | Evidence |
|---|---|---|
| 1 Format | Every hub predicate is declared; the summary graph (2,286,831 triples in the first build) loads into the `:3040` test store `hub` | run manifest |
| 2 Identifiers | Product codes well formed; rows with bad years are dropped and counted | `validation.json`: `codes_well_formed` |
| 3 Reconciliation | 377,043 rows = 7,393 product codes × 51 years (1976–2026); unique keys; no negative counts; 0 zero-vs-missing violations (0 means observed zero, empty means not covered) | `validation.json` |

**Search, pages, MCP server and benchmark** (PR #7; figures below are the first run). The current report
(`eval/reports/benchmark.md`, hub build `20261208T233952Z`): 60/60 reproduced, router 49/60 top-1 and 56/60 top-3,
search 44/47 at top 5, category page 0.014 s median. On the final build (PR #32): gold 60/60, route top-3 56/60,
search@5 44/47, 42/42 templates verified. 60 questions (15 each: research, troubleshooting, design, student)
with gold SPARQL and answers (`eval/questions.jsonl`, `eval/reports/benchmark.md`):

| Measure | Result |
|---|---|
| Gold query re-run reproduces the gold answer | 60/60 |
| Right query template chosen by a simple keyword router, top-1 / top-3 | 46/60 (77%) / 55/60 (92%) |
| Search finds the right entity in the top 5 / top 1 | 46/49 (94%) / 30/49 (61%) |
| Latency p50 / p95: category page | 0.011 s / 0.023 s |
| Latency p50 / p95: search page | 0.068 s / 0.136 s |
| Latency p50 / p95: verified query template | 0.06 s / 0.45 s |
| Query templates verified | 33 of 36 (3 cyber templates pending) |

Limits stated in the benchmark report: the search ranking was changed once after the first run (42/49 → 46/49 at top 5);
search phrases were written with the questions, not taken from real users; accuracy with an LLM choosing the queries is not
measured (no API key); no benchmark question uses Open Payments or cyber data yet.

## 3. The October PubMed graph, on the same ladder

The October graph (68,845 in-vitro papers, 16,547,948 triples) was built before this ladder existed. Below, its own
reports are placed on the ladder, so the old and new work can be compared on equal terms. Sources: the release's
`validation.json` as summarised in Raham's notebook `kg_data_quality.ipynb` on the VM (cell outputs, §§1–11);
`tdb2-mdkg-integrated.verify.json`; the October prototype's `IN_VITRO_FINAL_REPORT.md`. The prototype is not in this
repository; a read-only copy is on the VM at `/srv/medical-device-kg/pubmed-kg-legacy/pubmed-kg-transfer-v3-20261026T010720Z/KG-stuff`.

| Step | Result | Evidence |
|---|---|---|
| 0 EDA | **Done after the build, not before.** Raham's data-quality notebook (2 Nov 2026) profiled the finished graph. Of its 40 checks, 15 were rated good, 13 caution, 6 problem and 6 info. | `kg_data_quality.ipynb` §11 |
| 1 Format | Release valid; 0 parse errors; 0 undeclared `pmx` terms; SHACL conforms; 0 abstract text in the RDF; 0 candidates in the main graph. 24 of 24 release checks passed. | notebook §1 |
| 2 Identifiers | 0 bad publication IRIs; 0 FDA IRIs missing from the FDA catalog; 0 duplicate PMIDs. 67 retracted papers are still included. | notebook §§1, 3 |
| 3 Reconciliation | Papers (68,845) and triples (16,547,948) agree across the build report, the RDF manifest, the test-store load and the TDB2 load. The combined store has 154 named graphs and 48,546,832 triples; every graph's staged count equals its loaded count. | notebook §1; `tdb2-mdkg-integrated.verify.json` |
| 4 Connections | **0 exact FDA identifier links.** 45 identifier mentions in 27 papers are reference-list citations (14 510(k), 2 HDE, 29 PMA), plus 3 PMA numbers not in the catalog. 79 trial links (74 trials, 77 papers), of which 21 trials are in the local registry cache and 53 are not. Product-code links are word-match candidates only: 4,903 strong (4,526 papers), 6,388 weak, 26,998 rejected. | `fda_links.parquet`, `product_code_candidates.parquet`; `verify.json` requirements |
| 5 Human review | **Not done.** 0 of 316 human review rows are filled in (100 extraction, 137 in-vitro links, 79 known-positive links). All accuracy figures are estimates from three LLM reviewers on 150 held-out records. Extraction: precision 0.81, recall 0.78 overall. Strong product-code candidates: precision 0.54 (95% CI 0.39–0.68, n = 39). | notebook §§5–6; `IN_VITRO_FINAL_REPORT.md` §§3–4 |
| 6 Competency queries | The requirement queries ran on the combined store (catalog, metadata coverage, PubTator3 entities, trial links, candidate separation). Example timings are in [WALKTHROUGH.md](WALKTHROUGH.md) §A5 (0.5–1.6 s). No expected-answer benchmark existed. | `verify.json` |

**Software tests.** The October prototype's test suite has 221 test functions in 12 files (`KG-stuff/tests/` in the VM
copy). The October report states that 99 passed in the latest VM integration run. We did not find that run's log on the VM.
The only recorded run in the VM copy shows 59 passed (`docs/test-results-v2-final.txt`). These tests use synthetic
fixtures, for example fake PMIDs in the 93000000 range. They show that the code behaves as designed on inputs we wrote.
They say nothing about how accurate it is on real papers.

**Note on one October number.** The October report says 44 catalog-matched FDA citations. The final build tables
show 45 reference-citation rows (42 distinct identifiers). The difference probably comes from a later build;
we report the table value.

## 4. What passing these tests tells us, and what we still do not know

### What passing tells us

1. **The data is complete and was not corrupted in transit.** Reconciliation (step 3) shows that every raw record we
   meant to keep is in the graph exactly once, and totals (rows, distinct devices, dollars, incidents) match the source
   files. Checksums in each run manifest tie the graph to the exact files downloaded.
2. **The output is well formed and uses our vocabulary consistently** (step 1). A tool or person querying the graph
   will not hit undeclared terms, wrong datatypes, or missing labels.
3. **Identifiers are valid** (step 2). A product code, GTIN, CVE or NCT in the graph has the right format and check digit.
   This does not mean it is the *right* identifier for that record.
4. **Joins are measured, not assumed** (step 4). We know what share of payments resolve to a real GUDID device, what
   share of Canadian codes match an FDA product code, and that known collisions are rejected. Guard queries show there are
   no dangling links and no personal data.
5. **The graph answers its intended questions** (step 6), with known answers and response times.

### What we still do not know

1. **How accurate the extracted and name-matched links are.** Format and completeness are not accuracy. Accuracy
   comes only from checking a random sample (step 5). For the new sources that check is a blind AI review against
   primary sources (§2), not a human gold standard; for the October graph only LLM estimates exist. A human check of a
   subset of the AI verdicts is still to come.
2. **Whether a device caused an event.** Incident and adverse-event reports (MAUDE, Health Canada) are reports of
   suspected problems. They are not evidence that the device caused the harm, and our graph does not claim it does.
3. **Rates.** We have counts of incidents and reports, but no exposure denominators (how many devices were in use, or how many
   procedures were done). A category with more incidents may simply have more devices in use. Counts cannot be compared
   across product codes as risks without a denominator.
4. **Completeness of the sources themselves.** Reporting is voluntary or uneven, and it changes over time. Health Canada
   report volume drops about threefold from May 2025, which the Session 3 exploratory analysis links to a change in
   how malfunction-only reports arrive, not to a change in safety. Open Payments device
   identifiers start only in program year 2021. Missing data in a source is not the same as zero events, and we keep the
   two apart.
5. **That a shared product code means a shared subject.** A paper, a payment and an incident attached to the same product
   code are about the same *category* of device. They are not about the same device, and none explains the others.
6. **That the code is correct on real data in all cases.** Unit tests on synthetic fixtures show the intended behaviour
   on cases we thought of. They do not cover cases we did not think of. The walkthrough shows one: lens deposits were
   extracted as the lens material.
7. **That the data supports the prediction targets (H1–H3).** The tests check the data, not a model. Whether F1–F3
   can predict H1–H3 is an open research question, to be answered later with a locked later-year test set.
