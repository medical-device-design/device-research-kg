# Hub benchmark report

Run 2026-12-11 01:26 UTC on the VM; hub build `20261210T231649Z`; 75 questions (15 research, 15 troubleshooting, 15 design, 15 student, 15 cross-dataset). Gold answers come from verified SPARQL stored in `eval/questions.jsonl` (`gold_sparql`, `gold_answer`).

## Headline

| Measure | Result |
|---|---|
| (a) template-route accuracy, keyword router, top-1 | 51/75 (68%) |
| (a) template-route accuracy, top-3 | 58/75 (77%) |
| gold route re-run reproduces the gold answer | 63/75 (84%) |
| (b) search success@5 (entity lookups) | 49/52 (94%) |
| (b) search success@1 | 30/52 (58%) (MRR 0.731) |

## By question type

| Type | route top-1 | route top-3 | search@5 | reproduced |
|---|---|---|---|---|
| research | 12/15 (80%) | 15/15 (100%) | 8/8 (100%) | 15/15 (100%) |
| troubleshooting | 15/15 (100%) | 15/15 (100%) | 10/13 (77%) | 15/15 (100%) |
| design | 13/15 (87%) | 15/15 (100%) | 15/15 (100%) | 15/15 (100%) |
| student | 9/15 (60%) | 11/15 (73%) | 11/11 (100%) | 15/15 (100%) |

## (c) Latency per door (seconds)

| Door | n | p50 | p95 |
|---|---|---|---|
| Door 1 web: search page (HTTP) | 0 | None | None |
| Door 1 web: category page (HTTP) | 0 | None | None |
| Door 1 web: CVE / CWE / study page (HTTP, live :3040) | 0 | None | None |
| Door 2 MCP: find_entity | 52 | 0.1 | 1.389 |
| Door 2 MCP: category_summary | 45 | 0.023 | 0.755 |
| Door 2 MCP: run_verified_query | 75 | 0.1 | 1.064 |
| Door 3 SPARQL: template on its endpoint | 63 | 0.12 | 1.12 |

## Misses (for the next iteration)

Router top-3 misses: S01 (gold product_code_overview, got devices_for_code), S08 (gold product_code_overview, got class3_implants), S09 (gold mdr_by_year, got top_device_problems), S15 (gold op_payments_for_code, got op_top_codes), C03 (gold hub_code_years, got hub_us_vs_canada), C04 (gold None, got op_top_codes), C05 (gold None, got cyber_known_exploited), C06 (gold None, got cve_fixes), C07 (gold None, got op_companies_for_code), C08 (gold None, got ca_top_problems), C09 (gold None, got hub_us_vs_canada), C10 (gold None, got op_study_by_nct), C11 (gold None, got hub_top_codes_mdr_year), C12 (gold None, got implant_codes_most_mdr), C13 (gold None, got ca_top_problems), C14 (gold None, got cyber_advisories_for_code), C15 (gold None, got software_recalls_by_year)

Search misses: T05, T06, T07

## What these numbers tell us — and what they don't

* Route accuracy uses a deterministic keyword router, i.e. a lower bound for how findable the catalog is without an LLM. With Claude + MCP the model reads all template descriptions; that accuracy is **not measured yet** (no API key). `python eval/run_benchmark.py --llm` is ready for it.
* Search success@5 is measured on the entity phrases written with the questions (not on real user logs).
* Gold answers are what the graph returns today; they prove the queries are reproducible, not that the underlying FDA / Health Canada data are complete or correct, nor that report counts measure risk.
* Questions on cyber advisories answer from name-matched product -> product code links that nobody has reviewed (candidate); Open Payments questions count research funding, which says nothing about a device's safety. Template status: `eval/reports/templates_verify.json`.

## Run history

| Run (UTC, 2026-12-08) | Hub build | search@5 | search@1 | route top-3 | reproduced | raw SPARQL per code (Fuseki) | all-codes recalls × year (Fuseki) |
|---|---|---|---|---|---|---|---|
| 22:47, first run (cold Fuseki cache) | 20261208T223947Z | 42/49 | 24/49 | 55/60 | 60/60 | 0.31–3.76 s | 6.0 s |
| 22:57, second run (warm cache) | 20261208T225604Z | 46/49 | 30/49 | 55/60 | 60/60 | 0.02–0.38 s | 2.1 s |
| 23:55, question set v2, all sources (warm cache) | 20261208T233952Z | 44/47 | 27/47 | 56/60 | 60/60 | 0.03–0.51 s | 1.5 s |
| 12-10 23:27, final sources (op 223408Z, crm 050041Z, hc 041134Z, cyber 013428Z at 0.50) | 20261210T231649Z | 44/47 | 27/47 | 56/60 | 60/60 (gold re-made) | 0.03–0.07 s | 1.0 s |

Between the runs the search ranking changed once, after reading the first run's misses:
1. Product codes get their everyday names as aliases: FDA's inverted name read forwards ("Syringe, Piston" → "Piston Syringe") and the most common 510(k) device names.
2. An alias equal to the query counts as a name match.
3. Single 510(k)/brand records rank below a category that matches as well.
4. A 3-letter token that is also a product code may be corrected on the retry ("insulin pmp" → "insulin pump").

These changes were tuned on the same questions they are scored on, so the second number is optimistic. A held-out question set (or real search logs) is needed to confirm it.

The remaining search misses come from wording that only a synonym list or an LLM would bridge. "pacemaker lead" vs FDA's "Permanent Pacemaker Electrode" (DTB), and "ICD" vs "Implantable Cardioverter Defibrillator" (LWS). "continuous glucose monitor" is genuinely ambiguous: QBJ sits among 5+ CGM codes. The five router top-3 misses are all student "what is this device?" questions, which the MCP `category_summary` tool answers directly.

**Question set v2 (23:55 run).** Once Open Payments and device_cyber were merged and loaded, 8 questions were
replaced, 2 per audience, all on templates that had been asked 2–5 times. New topics:
- **Research:** most common CWEs, and the most research-funded device categories.
- **Troubleshooting:** the fixes for CVE-2016-5084, and known-exploited CVEs.
- **Design:** CWE-798 mitigations, and cyber advisories for infusion pumps (candidate links).
- **Student:** the funders of NCT03735667, and research money per year for dental implants.

Those questions are marked `"version": 2` in `eval/questions.jsonl`. So the v2 numbers are not strictly comparable with the first two rows: the search denominator went from 49 to 47 entity lookups.

**Fixed in the same change:** `op_payments_for_code` summed amounts over join rows, so it over-counted a payment that names two devices with the same code. For DZE in 2022 it reported $749,169; the corrected distinct-payment figure is $656,200.

**Final sources (2026-12-10).** The hub now also reads crm_performance (`crm_` columns), so R13
(`hub_measures`) lists 60 columns instead of 46; that is the only gold answer that changed when the gold was
re-made on build 20261210T231649Z. Against the rehearsal build 20261210T211751Z (Open Payments
20261210T192927Z), all 60 template answers and the category-page data for 26 codes are identical; only one
Open Payments study name differs in the hub's study list.
