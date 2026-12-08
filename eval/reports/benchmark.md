# Hub benchmark report

Run 2026-12-08 22:58 UTC on the VM; hub build `20261208T225604Z`; 60 questions (15 research, 15 troubleshooting, 15 design, 15 student). Gold answers come from verified SPARQL stored in `eval/questions.jsonl` (`gold_sparql`, `gold_answer`).

## Headline

| Measure | Result |
|---|---|
| (a) template-route accuracy, keyword router, top-1 | 46/60 (77%) |
| (a) template-route accuracy, top-3 | 55/60 (92%) |
| gold route re-run reproduces the gold answer | 60/60 (100%) |
| (b) search success@5 (entity lookups) | 46/49 (94%) |
| (b) search success@1 | 30/49 (61%) (MRR 0.753) |

## By question type

| Type | route top-1 | route top-3 | search@5 | reproduced |
|---|---|---|---|---|
| research | 10/15 (67%) | 15/15 (100%) | 9/9 (100%) | 15/15 (100%) |
| troubleshooting | 14/15 (93%) | 15/15 (100%) | 11/14 (79%) | 15/15 (100%) |
| design | 13/15 (87%) | 15/15 (100%) | 15/15 (100%) | 15/15 (100%) |
| student | 9/15 (60%) | 10/15 (67%) | 11/11 (100%) | 15/15 (100%) |

## (c) Latency per door (seconds)

| Door | n | p50 | p95 |
|---|---|---|---|
| Door 1 web: search page (HTTP) | 50 | 0.068 | 0.136 |
| Door 1 web: category page (HTTP) | 47 | 0.011 | 0.023 |
| Door 2 MCP: find_entity | 49 | 0.057 | 0.177 |
| Door 2 MCP: category_summary | 47 | 0.005 | 0.013 |
| Door 2 MCP: run_verified_query | 60 | 0.057 | 0.451 |
| Door 3 SPARQL: template on its endpoint | 60 | 0.06 | 0.449 |

## Category page vs raw aggregate SPARQL (performance)

The page reads the precomputed product code × year table (SQLite). The raw alternative computes the same per-year aggregates live on Fuseki (:3031, TDB2, FDA sets).

| Code | page (HTTP, s) | recalls/yr | 510(k)/yr | MDR/yr | raw total (s) |
|---|---|---|---|---|---|
| DZE | 0.017 | 0.18 | 0.18 | 0.02 | 0.38 |
| FRN | 0.012 | 0.1 | 0.1 | 0.01 | 0.22 |
| LZG | 0.009 | 0.02 | 0.02 | 0.01 | 0.05 |
| DQY | 0.013 | 0.06 | 0.08 | 0.01 | 0.15 |
| QKQ | 0.006 | 0.01 | 0.01 | 0.01 | 0.02 |

One table-building aggregate (recalls by product code × year, all codes) on Fuseki: 2.1 s.

Read with care: Fuseki timings depend on its cache (a second run of the same queries is several times faster), and these three per-code aggregates are the cheap part of a page. The expensive parts are precomputed at build time: GUDID brand × company counts (~110 s on FRINK/QLever for all codes), MDR problem/outcome lists and paper candidates, plus the joins to the new sources on :3040. The page serves all of that in one SQLite read with a flat cost, warm or cold. QLever for the new-source datasets is a later option if their live aggregates get slow (Fuseki stays the test store).

## Misses (for the next iteration)

Router top-3 misses: S01 (gold product_code_overview, got devices_for_code), S07 (gold product_code_overview, got codes_same_regulation), S08 (gold product_code_overview, got class3_implants), S09 (gold mdr_by_year, got top_device_problems), S15 (gold product_code_overview, got class3_implants)

Search misses: T05, T06, T07

## What these numbers tell us — and what they don't

* Route accuracy uses a deterministic keyword router, i.e. a lower bound for how findable the catalog is without an LLM. With Claude + MCP the model reads all template descriptions; that accuracy is **not measured yet** (no API key). `python eval/run_benchmark.py --llm` is ready for it.
* Search success@5 is measured on the entity phrases written with the questions (not on real user logs).
* Gold answers are what the graph returns today; they prove the queries are reproducible, not that the underlying FDA / Health Canada data are complete or correct, nor that report counts measure risk.
* No question uses the Open Payments or cyber templates yet: their datasets were not on :3040 when the questions were written. Template check at the end of the day (`eval/reports/templates_verify.json`): 33 verified; Open Payments (loaded 22:26 UTC) 2/2 verified; cyber 3 pending (`device_cyber` still empty). Add questions once they load.

## Run history

| Run (UTC, 2026-12-08) | Hub build | search@5 | search@1 | route top-3 | reproduced | raw SPARQL per code (Fuseki) | all-codes recalls × year (Fuseki) |
|---|---|---|---|---|---|---|---|
| 22:47, first run (cold Fuseki cache) | 20261208T223947Z | 42/49 | 24/49 | 55/60 | 60/60 | 0.31–3.76 s | 6.0 s |
| this run (warm cache) | 20261208T225604Z | 46/49 | 30/49 | 55/60 | 60/60 | 0.02–0.38 s | 2.1 s |

Between the runs the search ranking changed once, after reading the first run's misses:
1. Product codes get their everyday names as aliases: FDA's inverted name read forwards ("Syringe, Piston" → "Piston Syringe") and the most common 510(k) device names.
2. An alias equal to the query counts as a name match.
3. Single 510(k)/brand records rank below a category that matches as well.
4. A 3-letter token that is also a product code may be corrected on the retry ("insulin pmp" → "insulin pump").

These changes were tuned on the same questions they are scored on, so the second number is optimistic. A held-out question set (or real search logs) is needed to confirm it.

The remaining search misses come from wording that only a synonym list or an LLM would bridge. "pacemaker lead" vs FDA's "Permanent Pacemaker Electrode" (DTB), and "ICD" vs "Implantable Cardioverter Defibrillator" (LWS). "continuous glucose monitor" is genuinely ambiguous: QBJ sits among 5+ CGM codes. The five router top-3 misses are all student "what is this device?" questions, which the MCP `category_summary` tool answers directly.
