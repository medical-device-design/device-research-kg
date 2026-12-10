# hc_incidents: hardening report

These checks were run before the team's manual review starts, to test the Health Canada Medical Device
Incident graph on its own. They do not cover integration with other sources, kgctl conformance or the
independent audit; other sessions handle those.

- Branch `test/hc-incidents-hardening`.
- Real data: Health Canada extract dated 2026-07-31 (sha256 `400acc9c…`), 327,430 incidents.
- Final graph: run **`20261209T083403Z`**, built from commit `98fbf42`, validated and loaded into :3040
  (18,872,478 triples). Earlier builds on this branch: `20261209T011432Z` (first hardening build, audited by
  PR #17) and `20261209T054015Z` (after the audit follow-up). Run `20261208T220405Z` is the PR #6 build.
- All heavy steps ran on the VM under `flock heavy.lock`. Nothing was uploaded anywhere.

Every new check is automated in two ways:

- a CI test on the fixture extract, which also shows the check **failing** on a deliberately broken input;
- a step in `validate.py` (so it runs on every real build) or a command-line run on the real build.

## Results

| # | Check | Result on the real build | How it is shown to fail |
|---|---|---|---|
| 1 | Record-level trace: 200 seeded, stratified incidents, raw → graph, field by field | **pass**: 200 incidents, 3,197 nodes, 18,830 fields, 0 mismatches (in `validate.py` on the temporary TDB2 store, and again on the live :3040). On the PR #6 build: 4 mismatches, caused by bug 1 | 32-kind mutation suite; a changed trade name or company label |
| 2 | Validator mutation suite | 32 of 32 defect kinds fail validation (CI; 6 added after the independent audit, 2 after the second review) | every kind is a test case |
| 3 | Determinism: two transforms with different hash seeds, final code | **pass** on the final code (`98fbf42`): identical sorted N-Triples SHA-256 (`c0a9997e…`, 18,872,194 triples) and byte-identical tables | a transform with an unseeded random value |
| 4 | Update path through `run.sh` | **pass**: unchanged, changed and corrupted cases on the VM; all 6 cases in CI. The final build itself went through the changed case | corrupted extract; truncated zip |
| 4b | Latest-run ordering | `runs/devtest` and `out/devtest` moved to `hc_incidents/dev/devtest/` | the naive `sorted()[-1]` picks `devtest` (test) |
| 5 | `category_year.csv` exact recount, every column | **pass**: 44,776 rows, 1,544 codes, 252,796 incident–code pairs, 0 mismatches; all shape and flag rules hold | a changed count, conclusion or top-problem cell; a missing code; wrong flags |
| 6 | Full validation ladder on the final build | **pass**: every step passes (human review is the only skip, by design); no skips allowed (`allowed_skips` empty, profile production); all 39 guards return 0; 110 raw-vs-SPARQL metrics equal; competency answers equal the snapshot; FRINK resolves 1,544 of 1,544 targets | — |

## Independent audit follow-up

The independent audit (PR #17, `eval/reports/independent_audit.md`) compared build `20261209T011432Z`
with a fresh extract. Every one of the 31 per-incident fields matched for 300 of 300 incidents, and every
whole-table aggregate matched. It also found two defects and listed weaknesses in `validate.py`. All are
handled on this branch. The graph was then rebuilt, validated and reloaded as run `20261209T054015Z`, and
after the second review (next section) as the final run **`20261209T083403Z`**.

### Defects

| Defect (audit finding) | Before (`20261209T011432Z`) | After (final build `20261209T083403Z`) | Fix | Shown to fail by |
|---|---|---|---|---|
| Future awareness/incident dates kept without the documented flag (finding 3) | 22 values after the last receipt date (14 awareness, 8 incident; 2026-09-04 … 2030-11-20) | 0 dates outside the window in the graph; the 22 are dropped and counted (`INC_AWARE_DT_after_extract_dropped` 14, `INCIDENT_DT_after_extract_dropped` 8), and the 3 + 2 dates before 1900 stay dropped | Dropped and counted like the other impossible dates (DECISIONS D3); new guard `date_outside_extract_window` (before 1900 or after the last receipt date); the old warn-only check against a hard-coded 2026-12-31 is gone | mutations `awareness_date_after_extract`, `future_incident_date_kept`, `implausible_year_date` |
| Repeated (incident, device) rows collapsed first-wins (finding 7) | 59 repeated pairs: 47 carry a second, different trade name that was missing; 12 pair a name with a blank row, and the name was already first (350,232 trade-name values) | 350,279 trade-name values (+47); 47 incident devices carry two names, equal to the raw rows pair by pair | Every distinct trade name kept (several `hci:tradeName` values, D8); the transform refuses repeated rows that differ in any other column; new reconciliation compares each pair's names with the raw rows | mutations `alternate_trade_name_dropped`, `alternate_trade_name_altered`; transform test |

### Validation weaknesses (audit section "Validation weaknesses"; hc_incidents and shared rows)

| # | Weakness | What changed (or why not) |
|---|---|---|
| 1 | A skipped check counts as a pass (shared `ValidationReport`) | hc_incidents now fails a skipped riot, FRINK-now or competency check unless it is named in `HC_ALLOW_SKIP`, which is recorded as `allowed_skips` in `validation.json` (test `test_unallowed_skips_fail`). The shared `common/validate.py` is left as it is, because it belongs to all sources. Human review (step 5) stays a skip by design. |
| 6 | The raw side of "raw counts == SPARQL counts" came from `transform_stats.json` | Now recounted at validation time by `checks/rawcounts.py`, which uses the csv-module reader and imports nothing from `extract.py`/`transform.py`. It also covers trade names and kept dates. A test asserts that the module does not import the pipeline. |
| 7 | Date checks used pandas (blind to years before 1677) and were warn-only | Replaced by a required guard on the graph (none before 1900 or after the last receipt date) and a receipt-date check with the csv-module reader. Kept dates are now reconciled by count. |
| 8 | `category_year.csv` compared with SPARQL for only one code | The independent recount now covers **every column of every row**: the 5 counts, incidents with a device-problem code, incidents with an investigation conclusion, the 5 mechanism columns and the 3 top-problem strings. It compares against the raw files rather than the graph: the raw files are the ground truth, and the graph's own agreement with the raw files is checked by the reconciliation and the trace. |
| 16 | Future-date check against a hard-coded literal, warn-only, "flagged" without a flag | Removed; see the first defect. |
| 17 | No per-record comparison; repeated rows collapsed unchecked | The 200-incident record trace (section 1). Repeated rows: see the second defect. |
| 18 | Link coverage from the CSV with a 0.70 floor; FRINK failure is a passing skip | Coverage is now computed by SPARQL over incident devices with a floor of 0.73 (observed 0.7347: 257,330 of 350,240 incident devices). The FRINK-now check uses the graph's targets and fails when FRINK is unreachable, unless `HC_ALLOW_SKIP=frink_now` is set. The committed FRINK snapshot check runs offline in every case. |
| 19 | Competency raw answers came from pipeline modules; snapshot mismatches did not gate; 14 of 19 queries only needed rows | Raw answers (q01, q03, q05, q07, q14) are now computed with the csv-module reader; q03 and q05 no longer read `category_year.csv`. Every answer (row count, first row, SHA-256 of all rows) must equal `queries/expected.json`. A mismatch fails when the extract is the snapshot's own (its SHA-256 is recorded). On a new extract the differences are listed as a warning for review, then refreshed with `checks/snapshot.py`. |
| 24 | `reconcile({}, {})` passes | The hc reconciliation also requires the exact expected key set and a non-zero incident count; link-set and snapshot checks require non-empty sets. |
| 26 | Many guards restate construction rules; SHACL runs on a sample of about 0.1% | Kept as regression guards; each one is shown to fail on a mutation. The SHACL sample stays (pyshacl on 18.9 M triples is impractical). The cardinalities that matter are full-graph guards (exactly one receipt date, type and year per incident; at most one severity), and the record trace is an independent per-record check. |
| 28 | Shared vocabulary check allow-lists whole namespaces | Not changed here, because it is shared code. For hc_incidents, the controlled-value guards (type, severity, role, code type, link status) close the gap for individuals, and the trace checks predicates per node under a closed world. |
| 29 | No check relates the three dates | Recorded as metrics, not a gate: incident date after receipt date for 717 incidents (the audit counted 725 before the 8 future incident dates were dropped), awareness date after receipt date for 2,267. An incident date after its receipt date is suspicious but is the source's value. |
| 2–5, 9–15, 20–23, 25, 27 | Other sources (open_payments, device_cyber) | Out of scope for this branch. |

### Found on the way: the competency snapshot and run-specific values

The first real rebuild with these changes (run `20261209T043047Z`) **failed validation and was not
loaded**; :3040 kept serving the previous build. One competency answer, q20 (incident card), differed from
the snapshot on the same extract. q20 lists everything about one incident, including its provenance, and
the dataset IRI and retrieval time change with every build. Run ids and retrieval timestamps are now
masked before comparing. The refreshed snapshot differs from the previous one only in q20's digest, and
test `test_snapshot_digest_ignores_run_specific_values_only` covers the masking. The next run,
`20261209T054015Z`, passed and was loaded.

### Second review: `resolvedTo` crossed code types

A second independent check of build `20261209T054015Z` found that `hci:resolvedTo` could point to a code
of another type. The "use N and M" fix (bug 1) had given D1401 and D1402 (investigation conclusions) a
`resolvedTo` to C1901 and C1902 (investigation findings) as well as to D14. So
`hci:investigationConclusion/hci:resolvedTo` returned finding codes, and competency query q02 (FRN
conclusions) gained a row "C19 – No Device Problem Found" that the snapshot accepted (q02 went from 19 to 20
rows in build `20261209T011432Z`). The same rule finds a third, older case: code 638, a retired health effect
"No Known Device Problem (Retired - use 3003)", resolved to device problem A24 (148 assignments).

| | Before (`20261209T054015Z`) | After (`20261209T083403Z`) |
|---|---|---|
| `resolvedTo` to a code of another type | 3 (8410 → C1901, 8420 → C1902, 638 → A24) | 0 (also 0 on the live :3040) |
| Conclusion level-1 groups reached via `investigationConclusion/resolvedTo` that are not D-codes | C19 | none |
| q02 rows | 20 (with C19) | 19, conclusion codes only, as in the PR #6 build |
| Retired codes with `resolvedTo` / `replacedBy` | 312 / 312 | 311 / 312 |
| Triples | 18,872,481 | 18,872,478 (the 3 cross-type `resolvedTo` triples) |
| `category_year.csv` | — | 53 cells in 36 (code, year) rows of 28 product codes change, all from code 638: `incidents_with_device_problem_code` (29 cells, by 1–3) and the top-problem strings (24 cells, A24 no longer counted). The 5 counts and every conclusion column are unchanged |

- **Fix:** `resolvedTo` keeps only replacements of the same code type, and `replacedBy` keeps every
  replacement (DECISIONS D13). The transform, the `category_year` table, the independent reader, the
  recount and the trace all use the same rule.
- **New guards:** `resolved_to_other_code_type` (every `resolvedTo` target has the source's code type) and
  `retired_resolved_to_non_replacement` (a retired code resolves only to one of its replacements).
  `retired_replacement_not_resolved` now applies to same-type replacements only.
- **Shown to fail by:** mutations `conclusion_resolved_to_finding` (D1401 → C1901 added back) and
  `retired_code_resolved_to_non_replacement`; test `test_resolved_to_keeps_code_type`.
- **Snapshot:** regenerated from a sandbox build of the fixed code on the same extract. Only q02 changed
  (20 → 19 rows); the real run then matched it exactly.
- **Effect on the conclusion-based columns:** none. `category_year` counts conclusions by D level-1 groups,
  which never included C19.

The same review asked for three smaller changes:

- `HC_VALIDATE_PROFILE=fixture` lowers the link-rate floor to 0.5. `validate.py` now refuses it (exit
  non-zero, so nothing is loaded) when the extract has more than 100 incidents, and refuses unknown profile
  names (test `test_fixture_profile_refused_outside_the_fixture`).
- The mutation tests set `HC_FRINK_OFFLINE` through pytest's `monkeypatch`, so it no longer leaks into
  other test modules.
- DECISIONS D8 now says 47 trade names were lost, not 59: 47 of the 59 repeated pairs have two different
  names; the other 12 pair a name with a blank trade name.

### Audit re-run

S9's audit (`eval/audit/run_audit.py --hc`, code from PR #17 at `26b6b83`) was re-run twice against the
live :3040, each time downloading the extract again into a new folder (sha256 `400acc9c…`, the same extract)
and drawing 300 incidents with seed 20261209:

| | Audit of `20261209T011432Z` (PR #17) | Re-run on `20261209T054015Z` | Re-run on the final `20261209T083403Z` |
|---|---|---|---|
| Per-incident fields matching on the sample | 31 of 31, 300/300 | 31 of 31, 300/300 | 31 of 31, 300/300 |
| Whole-table aggregates (per year, severity, type, risk class, year × severity, totals) | all equal | all equal | all equal |
| Implausible dates in the graph (before 1900 or after 2026-07-29) | 22 (27 counting the earlier build's pre-1900 dates) | **0** | **0** |
| Repeated (incident, device) rows in the raw file | 59 pairs (graph kept the first row's name) | 59 pairs | 59 pairs |
| Graph changed during the audit run | no | no | no |

The audit reads the raw file only for the repeated rows, so the trade-name fix is shown by this branch's
reconciliation: the graph's 47 pairs with two names equal the raw rows pair by pair. The audit's code fields
compare assigned codes, not `resolvedTo`, so the second-review fix is shown by the new guards and by q02.

## Bugs found and fixed

1. **Two retired codes were treated as active.** Health Canada writes two codes as
   "(Retired - use N and M)":
   - 8410 `D1401` "Unable to exclude device problem" → 8400 `D14` + 7691 `C1901`
   - 8420 `D1402` "Device problem excluded" → 8400 `D14` + 7692 `C1902`

   The pipeline's regular expression only knew "use N", so these two were modelled as active codes, and
   the "(Retired …)" text stayed in their term. This affected 965 code assignments (454 + 511 incidents).

   The independent reader found it. On the PR #6 build the trace failed on exactly the 4 sampled
   incidents that use these codes (`retired`, `resolvedTo` and `replacedBy` differed); every other field of
   the 200 incidents matched.

   - **Fix:** both replacements are kept as `hci:replacedBy`, because Health Canada lists both. Since the
     second review, `hci:resolvedTo` keeps only the one of the same code type (D14), so a conclusion never
     resolves to a finding (see "Second review" above). DECISIONS D13 is updated: 312 of 381 retired codes
     have a replacement and 311 resolve within their type; 244,260 assignments use retired codes, 183,976
     have a replacement and 183,828 resolve within their type.
   - **Effect on outputs:** none on device-problem counts or conclusion columns: the conclusion columns
     count level-1 `D14` either way.

2. **"Impossible" dates were kept.** DECISIONS D3 said the 3 + 2 impossible awareness and incident dates
   are dropped, and `validation.json` counted them as invalid. They are the years 0005, 0202 and 0222.
   Python's `date` accepts those years, so the transform kept them as `xsd:date` values.
   - **Fix:** a date is kept only if it is a valid calendar date from 1900 on. The same rule is in the
     independent reader, and a new guard (`date_literal_not_a_valid_xsd_date`) also rejects years before 1900.
   - **Effect:** 5 date triples are gone from the graph. Nothing else changes.

3. **The latest run was ambiguous.** A hand-made `runs/devtest` folder sorted after every timestamped run.
   It is moved to `hc_incidents/dev/devtest/`. `checks/runs.py` accepts only real run ids or the `latest`
   link, and a test pins this.

4. **`validate.py` could not be exercised without Jena and network.** It is now `run_validation(...)`:
   - The store is injectable. It falls back to rdflib for fixture-sized graphs when the Jena tools are
     absent.
   - FRINK can be switched off with `HC_FRINK_OFFLINE=1`.
   - `HC_VALIDATE_PROFILE=fixture` is recorded in `validation.json`.
   - The FRINK check now tests the targets **in the graph**, not the CSV. A new offline check requires every
     accepted target to be in the FRINK snapshot that the matcher used.

## Did any link set change?

**No.** Every build on this branch re-fetched the FRINK product-code snapshot and ran the matcher again.
From the PR #6 build to the final build `20261209T083403Z`:

- Accepted links: 1,547 before and after, identical (pref code, FDA code) pairs.
- Rejected links: 308 before and after, identical pairs.
- `pref_code_links.csv` of the final build is identical, cell for cell, to that of `20261209T054015Z`.
- Device rows linked: 257,355 of 350,299 (73.47%), as before; by SPARQL over incident devices, 257,330 of
  350,240 (0.7347).

The only change in `pref_code_links.csv` is the `fda_label` and `evidence` text of the rejected collision
74SCG. The PR #6 snapshot had garbled its non-ASCII character (the UTF-8 decoding fix from PR #6 is now in
the loaded graph). The review sheet and key (`eval/review/hc_incidents*.csv`) regenerate byte-identical with
the final code and build, so **the review workbooks do not need regenerating.** `category_year.csv` changes
in 53 cells, all from code 638 (second review); no link-dependent row appears or disappears.

## The checks one by one

### 1. Record-level trace (`checks/trace.py`; `validate.py` step 3)

**What it does.**

- **Sample.** Draws 200 incidents with seed 20261208, in two stages:
  - Coverage quotas first:
    - incidents with several devices, several companies, or several roles;
    - incidents with resolved retired codes, unresolvable retired codes, a "use N and M" code, or IMDRF codes;
    - incidents with untyped codes, blank severity, a dropped date, risk class 0, a repeated
      (incident, device) row, a Health Canada own-letter (Q–Z) preferred-name code, or an incident date.
  - Then round-robin over the receipt year × severity strata.
- **Independent reading.** Reads the raw `.dsv` files with the standard-library `csv` module and its own
  parsing rules. Nothing is shared with `extract.py` or `transform.py`; only the shared IRI contract
  (`common.iri`) is used.
- **Comparison.** Compares the incident, every IncidentDevice node and every IncidentCompanyRole node
  **closed-world**: every predicate except `rdfs:label` and the provenance triples must match exactly, so a
  missing or an extra (dropped) field is a mismatch. For the referenced nodes it checks:
  - device and company labels: the most frequent name, re-derived from every raw row;
  - preferred-name code notation;
  - for each code: notation, type, retired flag, `replacedBy` and `resolvedTo`, with retired chains
    resolved again.

  Every node must have exactly one label and provenance whose `sourceRecordId` is the raw key. No value of a
  dropped column (French duplicates) may appear in any literal of the incident's own nodes.

**Sample composition (real build).** 200 incidents across all 29 receipt years (1998–2026):

- 90 received before 2018 and 110 from 2018 on.
- Severity: 14 death, 38 injury, 90 potential death or injury, 23 minimal, 25 unassigned, 10 blank.
- 104 of the extract's 150 year × severity strata are covered.
- Coverage groups:

  | Group | Incidents |
  |---|---|
  | several devices | 28 |
  | several companies | 178 |
  | merged multi-role company rows | 8 |
  | resolved retired codes | 81 |
  | unresolvable retired codes | 35 |
  | "use N and M" codes | 4 |
  | IMDRF codes | 144 |
  | untyped codes | 3 |
  | dropped dates (all that exist) | 3 |
  | risk class 0 | 13 |
  | repeated (incident, device) rows | 5 |
  | Q–Z preferred-name codes | 37 |
  | incident date present | 94 |
  | blank severity | 10 |

- 1,018 dropped French values were checked for absence.
- No incident in the extract lacks codes, so that quota is empty.

**Result.**

| Build | Fields compared | Nodes | Mismatches |
|---|---|---|---|
| PR #6 build (`20261208T220405Z`, then live on :3040)¹ | 18,343 | 3,119 | 4 incidents, all from bug 1 |
| First hardening build (`20261209T011432Z`) | 18,593 | 3,155 | 0 (also 0 against the live :3040) |
| Final build (`20261209T083403Z`) | 18,830 | 3,197 | 0 (also 0 against the live :3040) |

The sample grew (more nodes and fields) when the audit follow-up added quotas for repeated (incident,
device) rows and dates after the extract; 1,027 dropped French values were checked for absence.

¹ Traced before the year ≥ 1900 rule was added to the reader. That reader also accepted year 0222, and its sample therefore had no dropped-date incidents.

**What passing tells us.**

- For a broad, seeded sample, every kept field of every node the incident touches equals what an
  independent reading of the raw rows says it should be.
- Nothing dropped has leaked into the graph.
- Retired → replacement resolution is right for the codes the sample uses.

**What it does not tell us.**

- 200 incidents are 0.06% of the extract. A defect that hits only rare records outside the sample is caught
  only if it also moves an aggregate count (reconciliation) or trips a guard.
- The two readers share the specification (data dictionary, DECISIONS.md). A wrong decision would be
  reproduced faithfully. Bug 2 above shows this: both readers accepted year 0222 until the rule was
  restated.
- It does not check whether Health Canada's own data are correct.

### 2. Validator mutation suite (`tests/hc_incidents/test_hardening.py`)

**What it does.** Builds the fixture graph, injects one defect, and runs the whole `validate.py` ladder
(rdflib store, offline). The test requires validation to fail, and the expected check or guard to be among
the failures. An unmutated build must pass.

| Defect kind | Caught by |
|---|---|
| receipt date changed within the same year | record trace |
| impossible calendar date (2021-02-30) | guard `date_literal_not_a_valid_xsd_date`, trace |
| implausible year (0202) | same guard, trace |
| unknown code assigned to an incident | guard `dangling_code_assignment`, reconciliation, trace |
| malformed IMDRF notation (Z0401) | guard `imdrf_notation_malformed`, trace |
| accepted link with match score 0.3 | guard `accepted_link_match_score_below_0_6` (named `accepted_link_confidence_below_0_6` before the matchScore rename, DECISIONS D26) |
| `void.ttl` licence rewritten to CC0 (what `kgctl conform` writes) | `void.ttl in the family form` (D26) |
| `void.ttl` without `owl:versionInfo` / without `dcterms:issued` | `void.ttl in the family form` (D26) |
| `void.ttl` dataset IRI differs from the build node's `core:sourceDataset` | `void.ttl in the family form` (D26) |
| link from a Q–Z (Health Canada own-letter) code accepted | guards `accepted_link_from_hc_own_letter_code` and `accepted_link_not_agree_or_partial`, link-set check |
| `owl:sameAs` | guard `owl_same_as_used` |
| missing provenance (`sourceRecordId`) | guard `record_without_provenance`, trace |
| duplicate incident row in the extract | identifiers (`incident ids unique`), trace; transform itself refuses it (one-label guard) |
| duplicate incident IRI (second receipt date) | guard `incident_not_exactly_one_receipt_date_type_year`, trace |
| dangling FDA product-code IRI (`qqq`) | FRINK-snapshot check, link-set check |
| malformed FDA product-code IRI | guard `product_code_iri_malformed`, link-set check |
| invalid severity concept | guard `severity_not_controlled`, reconciliation, trace |
| severity Death → Injury | reconciliation (deaths, injuries per year), trace |
| orphan IncidentDevice (no `hci:incident`) | guard `orphan_incident_device`, trace |
| incident deleted | reconciliation, guard `dangling_incident_reference`, trace |
| retired code resolved to a retired code | guards `resolved_to_retired_code` and `retired_replacement_not_resolved`, trace |
| retired conclusion D1401 resolved to finding C1901 | guard `resolved_to_other_code_type`, trace |
| retired code resolved to a code that is not its replacement | guards `retired_resolved_to_non_replacement`, `retired_replacement_not_resolved`, `resolved_to_other_code_type`, trace |
| awareness date after the extract (2030-06-01) | guard `date_outside_extract_window`, trace |
| future incident date kept | guard `date_outside_extract_window`, reconciliation (kept dates), trace |
| alternate trade name dropped | several-trade-names check, reconciliation, trace |
| alternate trade name altered | several-trade-names check, trace |
| dropped French value added to a device | trace (unexpected field and dropped value) |
| blank node | guard `blank_nodes` |
| undeclared predicate | vocabulary check, trace |
| `category_year` count changed | recount |
| `category_year` code missing | recount |
| `category_year` flag wrong | recount |
| `category_year` conclusion column changed | recount |
| `category_year` top-problem string changed | recount |

**What passing tells us.** Each listed defect class makes `validate.py` exit non-zero, so `run.sh` would
not load the build.

**What it does not tell us.**

- Defect classes not on the list.
- Some detectors are sample-based (the trace). On the real build a defect confined to unsampled records is
  caught only if it also moves a count or a guard; the tests show the detector works, not that every
  instance would be sampled.

### 3. Determinism (`checks/determinism.py`)

**What it does.**

- Runs `transform.build` twice, in separate processes, with `PYTHONHASHSEED` set to 1 and to 2, using the
  same run id and retrieval time.
- Compares the SHA-256 of the sorted, de-duplicated N-Triples lines, plus the line count.
- Requires `category_year.csv` and `pref_code_links.csv` to be byte-identical.
- CI runs it on the fixture. A test shows that an unseeded random value in the transform makes it fail.

**Result (full scale, under `heavy.lock`).** Two builds of the real extract with hash seeds 1 and 2:

| Code | Seconds | Sorted N-Triples SHA-256 (both) | Triples (both) | Tables |
|---|---|---|---|---|
| First hardening code (before the audit follow-up) | 384, 381 | `53aa8f3e7723b5c0…` | 18,872,172 | byte-identical |
| Final code (`98fbf42`, extract of run `20261209T083403Z`) | 378, 379 | `c0a9997e4b01c6c8…` | 18,872,194 | byte-identical (`category_year.csv` `e68c2817…`, `pref_code_links.csv` `e245817a…`) |

The determinism builds use a fixed run id and no fetch metadata, so their triple count is not the loaded
build's count.

**What passing tells us.**

- A rebuild of the same extract and FRINK snapshot gives the same graph and tables.
- Nothing depends on set or dict iteration order, the hash seed, or the wall clock, beyond the declared run
  id and retrieval time.

**What it does not tell us.**

- Whether a different FRINK snapshot would give the same links. It would not, if FRINK's product-code
  labels change; the snapshot is an input.
- Line order and file split are deliberately ignored.

### 4. Incremental update path (`checks/update_path.py`; `scripts/run.sh`)

**What it does.**

- The real `run.sh` runs against a local HTTP server that plays Health Canada (ETag, Last-Modified) and
  FRINK.
- The sandbox `DRKG_ROOT` uses a loader shim that records each `common.fuseki load` request instead of
  running it.
- CI runs six cases on the fixture.
- On the VM:
  - the unchanged case ran against the real upstream and the real cursor;
  - the changed case ran for real (cursor ETag and hash deliberately staled, then rebuild, validate, and
    load into :3040);
  - the corrupted case ran at full scale in a sandbox, checking that :3040 is untouched.

| Case | Expected | CI (fixture) | VM (full scale) |
|---|---|---|---|
| unchanged ETag/Last-Modified | fetch exit 3 → run.sh "nothing new", exit 0; no load; `latest`/cursor unchanged | pass | pass: run `20261209T004148Z`; HEAD unchanged; fetch exit 3; run.sh exit 0 in 0.5 s; `latest` stays |
| new ETag, same bytes | exit 3 (sha256 unchanged); no load | pass | — |
| changed extract | rebuild → validate → load; `latest` and cursor move | pass | pass three times: runs `20261209T011432Z`, `20261209T054015Z` and the final `20261209T083403Z` (rebuilt, validated, loaded; 94 s TDB2 load for the final one); `latest` moved each time and the cursor was restored to Health Canada's real ETag |
| corrupted extract (receipt date 2020-13-45) | validation fails; nothing loaded; `latest`, cursor and :3040 unchanged | pass | pass: sandbox run `20261209T015909Z` (18 min); run.sh exit 1, failed at validate (receipt dates parse, guard queries, reconciliation); 0 loads recorded; :3040 served 327,430 incidents from dataset `20261209t011432z` before and after |
| truncated zip | fetch fails; nothing loaded | pass | — |

**What passing tells us.**

- The cursor logic and run.sh's "load only if validation passed" gate work end to end.
- A failed update leaves the previous load serving and the cursor un-advanced, so the next update retries.

**What it does not tell us.**

- Behaviour when Health Canada changes the file layout. The extract members are checked, and an
  unexpected header now fails the independent reader, but there is no live test.
- Whether Health Canada's ETag changes on every republication.

### 5. `category_year.csv` recount (`checks/recount.py`; `validate.py` step 3)

**What it does.** Using the independent reader and the accepted links, it recounts every column for every
(FDA product code, receipt year): incidents (distinct), deaths, injuries, potential death or injury,
recall-linked incidents, and the derived code columns. It requires an exact match, and also checks:

- A code is present if and only if at least one linked incident exists for it.
- Each present code has every year from 1998 to the last receipt year exactly once, with zeros for observed
  none.
- No linked incident falls outside the grid.
- `partial_year` is true only for the last receipt year, and that year really is incomplete (last receipt
  2026-07-29).
- `regime_break` is true exactly for years that contain months from May 2025 on.

**Result.**

| Build | Cells | Product codes | Incident–code pairs | Mismatches |
|---|---|---|---|---|
| PR #6 build | 44,776 | 1,544 | 252,796 | 0 (5 count columns only) |
| Final build | 44,776 | 1,544 | 252,796 | 0 (every column) |

**What passing tells us.** The hub's per-code yearly incident, death and injury numbers are exactly what the
raw extract and the accepted links imply, and the zero-versus-absent rule holds.

**What it does not tell us.**

- Whether the links themselves are right; that is the review's job (step 5).
- Since the audit follow-up the derived columns are recounted too (incidents with a device-problem code or
  an investigation conclusion, the 5 mechanism columns, the 3 top-problem strings). The recount resolves
  retired codes with the independent reader, so it depends on the same D13 rule as the transform.

### 6. The full ladder on the final build

Run `20261209T083403Z`: `scripts/run.sh hc_incidents update` from commit `98fbf42` with the cursor's ETag and
hash deliberately staled, so the real extract was downloaded again, rebuilt, validated and loaded.
Profile `production`, `allowed_skips` empty.

| Step | Result |
|---|---|
| format | riot ok; SHACL sample 0 violations; vocabulary ok |
| identifiers | pass: receipt dates valid from 1900 on (csv-module reader); incident ids numeric and unique; every referenced id exists |
| reconciliation | 110 raw-vs-SPARQL metrics equal, raw side recounted at validation time (327,430 incidents; 350,240 incident devices; 2,266,549 assignments; 350,279 trade names; kept dates); 47 pairs with several trade names equal the raw rows; record trace 0 mismatches; `category_year.csv` recount exact on every column; graph link sets equal the CSV (1,547 / 308) |
| connections | 0.7347 of incident devices linked by SPARQL (floor 0.73); every accepted target in the FRINK snapshot and on FRINK now (1,544 / 1,544); **39 guards all 0** |
| competency | all queries pass; raw-checked answers (q01, q03, q05, q07, q14) equal the csv-module answers; every answer equals the committed snapshot on this extract |
| human review | skip, by design (the team fills the sheet) |

Metrics (not gates): incident date after receipt date for 717 incidents, awareness date after receipt date
for 2,267.

The build has 18,872,478 triples loaded. Timings: store load 96 s, guards 276 s, trace 48 s, recount 9 s,
competency 60 s; the whole run took 22 minutes, and the TDB2 load into :3040 94 s. After the run the cursor
holds Health Canada's real ETag again, and `latest` points to `runs/20261209T083403Z`.
