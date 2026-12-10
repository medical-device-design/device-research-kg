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

