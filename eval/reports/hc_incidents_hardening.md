# hc_incidents: hardening report

These checks were run before the team's manual review starts, to test the Health Canada Medical Device
Incident graph on its own. They do not cover integration with other sources, kgctl conformance or the
independent audit; other sessions handle those.

- Branch `test/hc-incidents-hardening`.
- Real data: Health Canada extract dated 2026-07-31 (sha256 `400acc9c…`), 327,430 incidents.
- Graph built and loaded in run **`20261209T011432Z`** (after the fixes below); for comparison, run `20261208T220405Z` is
  the PR #6 build.
- All heavy steps ran on the VM under `flock heavy.lock`. Nothing was uploaded anywhere.

Every new check is automated in two ways:

- a CI test on the fixture extract, which also shows the check **failing** on a deliberately broken input;
- a step in `validate.py` (so it runs on every real build) or a command-line run on the real build.

## Results

| # | Check | Result on the real build | How it is shown to fail |
|---|---|---|---|
| 1 | Record-level trace: 200 seeded, stratified incidents, raw → graph, field by field | **pass**: 200 incidents, 3,155 nodes, 18,593 fields, 0 mismatches (in `validate.py` on the temporary TDB2 store, and again on the live :3040). On the PR #6 build: 4 mismatches, caused by bug 1 | 24-kind mutation suite; a changed trade name or company label |
| 2 | Validator mutation suite | 24 of 24 defect kinds fail validation (CI) | every kind is a test case |
| 3 | Determinism: two transforms with different hash seeds | **pass**: identical sorted N-Triples SHA-256 (`53aa8f3e…`, 18,872,172 triples) and byte-identical tables | a transform with an unseeded random value |
| 4 | Update path through `run.sh` | **pass**: unchanged, changed and corrupted cases on the VM; all 6 cases in CI | corrupted extract; truncated zip |
| 4b | Latest-run ordering | `runs/devtest` and `out/devtest` moved to `hc_incidents/dev/devtest/` | the naive `sorted()[-1]` picks `devtest` (test) |
| 5 | `category_year.csv` exact recount | **pass**: 44,776 cells, 1,544 codes, 0 mismatches; all shape and flag rules hold | a changed cell, a missing code, a missing year, wrong flags |
| 6 | Full validation ladder on the new build | **pass**: every step passes except identifiers, which only warns (9 future-dated awareness/incident dates, kept by design); all 34 guards return 0; FRINK resolves 1,544 of 1,544 targets | — |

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

   - **Fix:** both replacements are kept, as two `hci:replacedBy` / `hci:resolvedTo` values, because Health
     Canada lists both. The SHACL `resolvedTo` maximum is now 2. `category_year.csv` and the competency
     answers use every replacement. DECISIONS D13 is updated: 312 of 381 retired codes resolve; 244,260
     assignments use retired codes, of which 183,976 are resolvable.
   - **Effect on outputs:** none on device-problem counts, because both codes are investigation
     conclusions. `category_year.csv` is byte-identical to the PR #6 build: the conclusion columns count level-1 `D14` either way, and `C19` is a finding.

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

**No.** The new build re-fetched the FRINK product-code snapshot and ran the matcher again:

- Accepted links: 1,547 before and after, identical (pref code, FDA code) pairs.
- Rejected links: 308 before and after, identical pairs.
- Device rows linked: 257,355 of 350,299 (73.47%), as before.

The only change in `pref_code_links.csv` is the `fda_label` and `evidence` text of the rejected collision
74SCG. The PR #6 snapshot had garbled its non-ASCII character (the UTF-8 decoding fix from PR #6 is now in
the loaded graph). The review sheet and key (`eval/review/hc_incidents*.csv`) regenerate byte-identical with
the new code, so **the review workbooks do not need regenerating.**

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
| New build | 18,593 | 3,155 | 0 (also 0 when traced against the live :3040) |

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
| accepted link with confidence 0.3 | guard `accepted_link_confidence_below_0_6` |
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
| dropped French value added to a device | trace (unexpected field and dropped value) |
| blank node | guard `blank_nodes` |
| undeclared predicate | vocabulary check, trace |
| `category_year` count changed | recount |
| `category_year` code missing | recount |
| `category_year` flag wrong | recount |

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

**Result (full scale, under `heavy.lock`).** Two builds of the real extract with hash seeds 1 and 2, taking 384 s and 381 s:

- Sorted N-Triples SHA-256 `53aa8f3e7723b5c0…`: equal, with 18,872,172 triples and lines in both.
- `category_year.csv` and `pref_code_links.csv`: byte-identical.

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
| changed extract | rebuild → validate → load; `latest` and cursor move | pass | pass: run `20261209T011432Z`; rebuilt, validated, loaded (97 s TDB2 load); `latest` and cursor moved |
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

**What it does.** Using the independent reader and the accepted links, it recounts these figures for every
(FDA product code, receipt year): incidents (distinct), deaths, injuries, potential death or injury, and
recall-linked incidents. It requires an exact match, and also checks:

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
| PR #6 build | 44,776 | 1,544 | 252,796 | 0 |
| New build | 44,776 | 1,544 | 252,796 | 0 |

**What passing tells us.** The hub's per-code yearly incident, death and injury numbers are exactly what the
raw extract and the accepted links imply, and the zero-versus-absent rule holds.

**What it does not tell us.**

- Whether the links themselves are right; that is the review's job (step 5).
- The derived columns (top problems, conclusion mix) are not recounted here. They come from the same
  incident–code pairs, and competency query q01 checks a sample of them against pandas.

### 6. The full ladder on the new build

Run `20261209T011432Z`: `scripts/run.sh hc_incidents update` with the cursor's ETag and hash deliberately
staled, so the real extract was downloaded again, rebuilt, validated and loaded.

| Step | Result |
|---|---|
| format | riot ok; SHACL sample 0 violations; vocabulary ok |
| identifiers | warn only: 9 future-dated awareness/incident dates, kept and flagged; incident ids unique; every referenced id exists |
| reconciliation | 105 raw-vs-SPARQL metrics equal; record trace 0 mismatches; recount exact; graph link sets equal the CSV (1,547 / 308) |
| connections | 73.47% of device rows linked; every accepted target in the FRINK snapshot and on FRINK (1,544/1,544); **34 guards all 0** |
| competency | all queries pass; 5 raw-checked against pandas |

The build has 18,872,455 triples loaded, 1 more than the PR #6 build: 5 dropped dates, and 6 more
replacement triples for codes 8410 and 8420.

Timings: store load 96 s, guards 259 s, trace 47 s, recount 3 s, competency 50 s. Validation took about
11 minutes and the whole run 20 minutes. After the run the cursor holds Health Canada's real
ETag/Last-Modified again, and `latest` points to `runs/20261209T011432Z`.
