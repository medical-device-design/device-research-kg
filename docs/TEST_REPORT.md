# Test report: what our checks show, and what they do not

Dr. Romanelli asked: "What would passing these tests tell us, and what would we still not know?"
This report answers that for each data source. It lists every step of our validation ladder with its real result
and where the evidence is. The last section states plainly what the tests do not establish.

Status as of this draft: the October PubMed graph (built by the October prototype) is reported in full. The three new sources and the hub
are filled in as their pull requests land.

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

_Pending the Session 2 pull request. Each row will cite `validation.json` from the run on the VM._

| Step | Result | Evidence |
|---|---|---|
| 0 EDA | | `sources/open_payments/eda/EDA.md` |
| 1 Format | | |
| 2 Identifiers | | |
| 3 Reconciliation | | |
| 4 Connections | | |
| 5 Human review | | `eval/review/open_payments*.csv` |
| 6 Competency queries | | |

### 2.2 Health Canada incidents (`hc_incidents`)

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
| 5 Human review | **Not yet.** Sheet ready: 100 links + 50 incidents with a blind key (`eval/review/hc_incidents.csv`). Build-time hand check by the build session: 70/70 links correct (Wilson 95% CI 94.8–100%) | step 5 = skip; `EDA.md` §8 |
| 6 Competency queries | Pass. 20 queries; 19 run locally in 1.0–6.7 s each; 5 answers equal independent pandas answers from the raw files; 1 runs on FRINK | step 6 |

Data-quality findings that the tests do not fix: report volume drops about threefold from May 2025 (flagged `regime_break`);
IMDRF coding covers over 90% of reports only from 2018; 39,662 incidents fall into 12,749 near-duplicate groups (kept);
codes are attached to the incident, not to one device; a device filed under the wrong Health Canada code inherits that
code's link (e.g. 769 HeartWare device rows under `80FRN`, infusion pump).

### 2.3 Device cybersecurity (`device_cyber`)

_Pending the Session 4 pull request._

| Step | Result | Evidence |
|---|---|---|
| 0 EDA | | `sources/device_cyber/eda/EDA.md` |
| 1 Format | | |
| 2 Identifiers | | |
| 3 Reconciliation | | |
| 4 Connections | | |
| 5 Human review | | `eval/review/device_cyber*.csv` |
| 6 Competency queries | | |

### 2.4 Hub and querying

**Product code × year table** (PR #5, `hub/category_year/`). _Preliminary_: VM run `20261208T220946Z` merged an
unvalidated Health Canada test export; the final numbers come from the rebuild after the source PRs pass.

| Step | Result | Evidence |
|---|---|---|
| 1 Format | Every hub predicate is declared; the summary graph (2,286,831 triples) loaded into the `:3040` test store `hub` in 10.9 s | run manifest |
| 2 Identifiers | Product codes well formed; rows with bad years are dropped and counted | `validation.json`: `codes_well_formed` |
| 3 Reconciliation | 377,043 rows = 7,393 product codes × 51 years (1976–2026); unique keys; no negative counts; 0 zero-vs-missing violations (0 means observed zero, empty means not covered) | `validation.json` |
| 4–6 | Search index, query templates and benchmark not yet built | `steps.search`: "not implemented yet" |

Search, the MCP server and the benchmark (`eval/questions.jsonl`, accuracy and latency in `eval/reports/`) follow in
later Session 5 PRs.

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
   comes only from people checking a random sample (step 5). For the October graph that has not happened. The October
   accuracy figures were estimates from LLM reviewers, not a human gold standard. For the new sources the review sheets
   exist; the team fills them in on Thursday morning, and until then precision is unmeasured.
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
