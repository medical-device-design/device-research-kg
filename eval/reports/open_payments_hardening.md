# open_payments — hardening report (2026-12-09)

Goal: be confident in the `open_payments` graph **before** the team's manual review, by testing the data
and the validator on their own. Code: `sources/open_payments/`, tests: `tests/open_payments/`.

Builds:
* `20261208T222611Z`: the build this hardening started on (18,767,189 triples on :3040). Determinism,
  nothing-new drill and the first full validation (200-row trace) ran on it.
* `20261209T060621Z`: the rebuild with the fixes from the independent audit (PR #17, §7); passed the
  stricter validator (§6, §8). Built from a working tree with uncommitted changes (manifest `7125c8c+dirty`).
* `20261209T121931Z`: the rebuild with the fixes from the second independent check of PR #14 (§9), built from
  a **clean checkout** of commit `d11b026` (manifest `code_git_sha` without `+dirty`).
* `20261209T203151Z`: the rebuild for the third independent check (§10), clean checkout of `546ac7d`.
* `20261210T055712Z`: the rebuild for the fourth independent check (§11: D28, D24 (c), D29), clean checkout
  of `450e5e5`. It over-redacted study names (§11).
* `20261210T094533Z`: the rebuild with the over-redaction fix (§12: D24 (c) one-word rule, 17 hand-kept
  words), clean checkout of `f63e3c7`.
* `20261210T143936Z`, `20261210T170646Z`: the rebuilds for the fifth and sixth independent checks (§13), clean
  checkouts of `d6375a3` and `b3ecdca`.
* `20261210T192927Z`: the rebuild for the third verification of the sixth check (§13: misspelt surnames from
  5 letters, degree / title names at every start), clean checkout of `beb6d67`.
* `20261210T213932Z`: the rebuild for the seventh check (§14: role labels, hash list, merged spans), clean
  checkout of `8b819a4`.
* `20261210T223408Z`: **now loaded** (18,770,219 triples on :3040). The rebuild for the eighth check (§14:
  `DR.` / `DRS.` with the period in any case), clean checkout of `ec6ca16`. Later commits change Markdown only.

Every check below is automated (CI on fixtures and/or a `validate.py` step on every real build) and has been
shown to **fail** on deliberately broken input.

## Summary

| # | Check | Where it runs | Result on the real build | Shown to fail on |
|---|---|---|---|---|
| 1 | Record-level trace: 2,000 seeded raw rows (year × PDI status), every kept field via SPARQL, redaction-aware; personal values looked up as literals | validate step 3; `record_trace.py` vs :3040 | **pass** on `20261209T060621Z`: 2,000 rows, 2,531 mentions, 85,662 field checks, 0 mismatches; 7,665 personal values absent from the whole graph, 12,297 absent from their own record (200-row version on `20261208T222611Z`: 8,942 checks, 0 mismatches) | 24 of the 40 mutations (wrong amount, date, year, name, lost hospital link or hospital id, PI name left in, …); rdflib test names the exact fields |
| 2 | Validator mutation tests: 42 kinds of injected defect | CI (`test_op_mutations.py`, Jena job) | n/a (fixture) | **42 / 42 killed**, each by the checks it was meant to trip (table below) |
| 3 | Determinism: transform twice → byte-identical files, identical sorted N-Triples | CI (fixture, 2 seeds, no stage cache); `determinism_check.py` on the VM | **pass** on both builds: `20261208T222611Z` 8/8 files byte-identical (18,766,903 lines, re-parse 587 s); **`20261209T060621Z` (audit fixes)** 8/8 byte-identical, sorted N-Triples sha256 `f3657188…29ff0fd` both times (18,768,587 lines, re-parse 699 s) | the digest test proves a one-character change is detected and a pure re-ordering is not mistaken for a change |
| 4a | Update, nothing new upstream | CI (`run.sh` + fake loader); `update_drill.py nothing_new` on the VM | **pass**: `fetch` exit 3 → run.sh exit 0 "nothing new"; latest, cursor sha, :3040 triples (18,767,189) and Q01 unchanged; no files left in raw/ or out/ | CI asserts each of these |
| 4b | Update, one program year changed | CI (PY2024 gains a row); `update_drill.py one_year` (PY2025 cursor rolled back) | **pass**: only `research-2025` fetched, 6 datasets reused; validated + loaded (run `20261209T031501Z`, 26 min); :3040 triples and Q01 for all 5 years identical. The same route then built `20261209T060621Z` with the audit fixes | CI: only the changed year fetched, others hard-linked (same inode), new row in graph, loaded |
| 4c | Update, corrupted input | CI (truncated year; unreadable file); `update_drill.py corrupt` (PY2025 cut to half) | **pass**: PY2025 cut to 465,979 of 931,959 records → transform ok, **validation failed** (truncation guard: 2025 −73.3%; record trace) → not loaded; latest, cursor sha and :3040 unchanged | CI: validation / transform fails, loader never called, latest + cursor kept; recovery run passes |
| 5 | EDA edge cases re-checked | validate steps 3–4 (every build) + CI fixture test | **pass** with two EDA.md corrections (below) | mutations `pdi_status_flipped`, `multi_device_count_wrong`, `product_link_dropped`, `dollars_split_onto_mention`, `placeholder_product_label`, `wrong_product_code_on_link` |
| 6 | Stricter validator on the full build (all checks required, §8) | `validate.py` | **pass** on `20261209T060621Z` (24 min); the first rebuild attempt **failed** it and was not loaded (§6) | each new check has a mutation (§2) |
| 7 | Independent-audit fixes: names redacted from free text (D24), every CMS hospital id (D25), every GUDID device record of a DI (D26) | transform + validate steps 3–4 + CI | **pass**; audit re-run: full names 234 → 0 hits; live CMS hospital id in the graph 6/63 → 63/63; FRINK codes == graph links 199/200 → 200/200; every other field still 300/300 | mutations `pi_name_*`, `hospital_id_of_one_year_dropped`, `shared_di_second_device_code_lost`; unit tests |

**Link sets: changed by the audit fixes; the review sample is not affected.** Diff between `20261208T222611Z`
and `20261209T060621Z` (both on :3040, before and after the reload):

| Link set | Before | After | Change |
|---|---|---|---|
| `op:ProductCodeLink` (product → FDA code, confidence 1.0) | 2,936 | 2,940 | **+4**, 0 removed, 0 confidence changes: `product/di/00846468084011` +ODP, `product/di/00860006566708` +OWW, `product/di/00860006566715` +OWW, `product/di/b139wv1500a1` +KDQ (exactly the 4 the audit listed). Products with ≥ 2 codes 393 → 395; product codes 837 → 838 |
| `op:udiIdentifier` on mentions (PDI → GUDID) | 442,531 | 442,531 | none |
| `op:PublicationLink` (NCT → paper) | 1,049 | 1,049 | none |
| payment → study (`op:forStudy`) | 446,951 | 446,951 | 353 payments now point to another **name-keyed** study (the redacted name is the key); 0 NCT-keyed. Study nodes 11,010 → 11,001 (9 name variants merged once the name was removed) |
| teaching-hospital CMS ids | 683 (one each) | 2,323 | every (CCN, id) pair in the raw CSVs, none extra |

Review sheet `eval/review/open_payments.csv` (50 items): **0 items change**: same payment, same study IRI,
the sheet's `study_name` is still the graph's study name, and the product codes of every `device_di` are
unchanged (none of the 4 products above is in the sample). The workbooks do not need regenerating.

## Bugs found and fixed

1. **Validator crashed instead of failing** on an unparseable output file (SHACL step raised) and when an
   amount was multi-valued (trace). Found by mutations `broken_ntriples_syntax` and
   `two_rows_one_payment_iri`; both now produce a failed `validation.json` (and a bulk-load failure is a
   failed check, not a traceback).
2. **Unreachable FRINK crashed validation.** Now a failed check (`OP_VALIDATE_OFFLINE=1` is the only,
   explicit way to skip it). Test: `test_unreachable_frink_fails_validation`.
3. **Two new guard queries were quadratic at full scale** (a correlated sub-select and a self-join over 450k
   payments; fine on fixtures, > 20 min on the real build). Rewritten as single aggregations (6–8 s). Every
   guard is now timed on the real data (slowest: the e-mail regex scan, 177 s, unchanged).
4. **EDA.md / DECISIONS.md figures:** the PDI table counted the 8 too-short `101` mentions twice (text
   values are 118, not 126; total `invalid` 126), and "398 DIs with several product codes" is **393** (EDA's
   own resolution file, the transform cache, FRINK and the graph all give 393).
5. **A "nothing new" update left hard links in `raw/<run>`.** `fetch.py` now removes them (D22).

Before the independent audit, the 200-row trace, the counts and the FRINK re-derivation found no data bug.
The audit (PR #17) then found three data bugs that those checks could not see, and its validate.py review
found gaps in the gate itself (§8):

6. **Investigators' full names in free-text study names** (78 names; privacy). The column allow-list kept the
   name *columns* out, but manufacturers type the PI into the study name. Fixed by D24 (redaction, names in
   memory only); now checked on every build by a whole-graph scan and an own-row check (§7).
7. **One CMS hospital id per hospital** (57 of 63 audited hospital payments carried an id the graph lacked):
   CMS issues a new `Teaching_Hospital_ID` every program year. Fixed by D25; the entity recount now compares
   the exact (CCN, id) set with the raw CSVs, and the trace checks each row's id.
8. **Product codes lost for DIs shared by several GUDID device records** (4 codes). The resolver followed
   only `ex:belongsToDevice`. The validator's FRINK re-derivation used the **same** one-direction query and so
   agreed with it. That is the limit of re-deriving with the pipeline's own query; the audit's live
   AccessGUDID check is the external one. Fixed by D26 (both directions), with an rdflib test built on the
   FRINK shape.
9. **The stricter validator stopped the first rebuild with these fixes** (not loaded). (a) 18 study nodes
   (6 payment rows) still named their own PI in forms the transform pattern missed but the validator's
   word-level comparison caught: an unlisted whole middle word, and name parts separated by punctuation
   (for example a hyphenated first name written with a space). The pattern now accepts any non-word
   separator and one middle word; checked on all 438,144 device rows with a study name: 0 left. (b) The
   10× larger trace flagged 8 "personal values" that were not personal: research-context text identical to
   the kept study name, and business-address lines holding an institution or department name. The trace now
   uses the whole-graph scan's street rule (≥ 8 characters with a digit).

## 1. Record-level trace (`record_trace.py`)

* **What it does.** One pass over the raw CMS CSVs with the plain `csv` module; device rows are grouped by
  program year × PDI status (the row's most unusual mention) and 2,000 (200 before the audit) are drawn with
  seed 20261209 (at least
  3 per stratum, the rest proportional). Expected values are re-derived from DECISIONS.md without importing
  `records.py`. Checked per payment: type, amount (exact `xsd:decimal`, hence to the cent), payment and
  publication dates (`xsd:date`), program year (`xsd:gYear`), form of payment, preclinical / related-product /
  disputed flags, change type, recipient category, provenance record id, manufacturer (via the node's
  `cmsManufacturerId`), teaching hospital (via `ccn`) and that it keeps this row's CMS hospital id, study (NCT
  or name; the graph's name must equal the raw name with only this row's people replaced by `[investigator]`,
  and must not name them), non-NCT trial ids kept verbatim,
  mention count; per mention: payment back-link, type, name (NPI-shaped names blank), category, covered flag,
  reported PDI verbatim, PDI status, normalised DI or none, no UDI link without a DI, UDI ends with its DI,
  product node (DI / name / none for placeholders).
* **Personal data.** NPIs, street addresses (≥ 8 characters with a digit), research-context text (unless it is
  the row's own study name) and full names of the recipient and up to 5 PIs must not occur as a literal
  **anywhere** in the graph; single names, profile ids, city, ZIP and the
  non-covered entity name must not occur among the row's own literals. Values are never written to reports.
* **Real build** (`20261209T060621Z`): strata 2021–2025 × {gtin14, missing, non_gs1, gtin_padded,
  excel_mangled, bad_check_digit, invalid} (20 non-empty strata; bad check digits, invalid and zero-stripped
  GTINs occur only in PY2021). 0 problems in 85,662 field checks; 0 personal hits. Info only: 7 sampled rows
  have a recipient / PI surname inside kept free text without the first name or a title. D24 keeps a bare
  surname, because it is often part of a device or study name.
* **Tells us:** individual records are copied faithfully, field by field, including the unusual PDI classes,
  and dropped columns really are gone for those rows.
* **Does not tell us:** anything about the other 447,559 rows individually (a defect hitting a handful of
  records could be missed; systematic defects would not). The aggregate checks (step 3) cover all rows for
  counts and dollars only. It also cannot say whether CMS's own data is right.

## 2. Validator mutation tests (`tests/open_payments/test_op_mutations.py`)

A fixture world (5 device payments covering GTIN-14, zero-stripped GTIN-12, HIBCC, Excel-mangled, bad check
digit, placeholder name, multi-device, one DI with two product codes, a DI shared by two GUDID device
records, NCT and non-NCT trial ids, a study name naming its PI, a teaching hospital with two yearly CMS
ids) is built and validated (must pass); each mutation copies it, injects one defect into the built
output and runs `validate.py`. Killed = exit ≠ 0, `passed: false` and **every** expected check failed.

| Mutation | Expected to fail (all must) | Also failed |
|---|---|---|
| wrong_amount (+$0.01) | raw recount == SPARQL; record trace; q01 (its expected PY total is computed from this run's raw CSVs, §9) | category_year totals; q06, q07 |
| wrong_program_year | raw recount; record trace | |
| broken_di_check_digit | GTIN-14 check digit; guard udi_identifier_not_its_di; record trace | |
| dangling_udi_identifier (UDI not on FRINK) | UDI links exist on FRINK | |
| missing_provenance (no retrievedAt) | guard records_missing_provenance; SHACL | |
| npi_literal (PI NPI as a product name) | no individual NPI literal; record trace | |
| email_literal | guard email_literals; record trace | |
| two_rows_one_payment_iri | raw recount; guard payment_multi_valued; record trace | SHACL; guards multiple_labels, mention count |
| duplicate_payment_same_record_id | guard payments_sharing_record_id; raw recount | |
| orphan_mention | guard mention_without_payment; raw recount; record trace | guard mention count |
| float_instead_of_decimal | guard float_literals; record trace | SHACL |
| owl_sameAs | guard owl_sameas_used | |
| quarantined_pdi_used_as_identifier | guard quarantined_pdi_linked; quarantine check; record trace | GTIN-14; SHACL; entity counts |
| wrong_product_code_on_link (DXY→DXZ, consistent) | ProductCodeLink re-derived from FRINK; category_year totals | |
| link_code_disagrees_with_link_object | guard product_code_link_code_mismatch; FRINK re-derivation | category_year totals |
| code_link_from_product_without_udi | guard product_code_link_from_non_di_product | |
| udi_identifier_without_di | guard udi_identifier_without_di; record trace | |
| personal_predicate (op:principalInvestigator) | vocabulary declared; guard personal_data_predicates | record trace |
| broken_ntriples_syntax | riot; bulk load | SHACL |
| category_year_row_missing | category_year coverage | category_year totals |
| pdi_status_flipped | PDI-status recount; record trace | guard quarantined_pdi_linked; quarantine check; SHACL |
| payment_deleted | raw recount; record trace | PDI-status recount |
| second_label | guard multiple_labels | |
| dangling_manufacturer | guards dangling_internal_objects, payment_without_manufacturer; record trace | SHACL |
| device_name_changed | record trace | |
| teaching_hospital_link_lost | record trace | |
| mention_count_wrong | guard mention_slot_or_count_mismatch; record trace | |
| multi_device_count_wrong | PDI-status / multi-device recount; guard mention count; record trace | |
| product_link_dropped | product-less mention recount; record trace | category_year totals |
| placeholder_product_label | guard placeholder_named_product | |
| dollars_split_onto_mention | guard amount_on_device_mention | |
| pi_name_left_in_study_name (audit fix) | whole-graph personal-data scan; own-row name check; record trace | |
| pi_name_in_product_name (audit fix) | own-row name check; record trace | |
| pi_title_initial_left_in_study_name (second check, §9) | own-row name check (`Dr. <initial>. <Last>`); record trace | own-row surname check |
| pi_surname_left_in_study_name (second check, §9) | own-row surname check (D24 `[PI]`); record trace | |
| redacted_study_name_has_unredacted_twin (third check, §10) | redacted / unredacted twin check (D24 (b)) | |
| listed_surname_of_another_row_in_study_name (fourth check, §11) | any-listed-surname check (D24 (c)) | |
| study_node_merges_two_original_names (fourth check, §11) | study-merge check (D28) | |
| hospital_id_of_one_year_dropped (audit fix) | entities recounted from the raw CSVs ((CCN, id) set); record trace | |
| shared_di_second_device_code_lost (audit fix) | ProductCodeLink re-derived from FRINK; category_year.csv == SPARQL on every row | |
| unknown_device_type_value_upstream (`Drugs` in the raw file) | device-type column values all known | |
| category_year_wrong_study_count | category_year.csv == SPARQL on every row | |

Plus: `test_unreachable_frink_fails_validation` (FRINK down ⇒ fail, not skip),
`test_query_server_gives_same_report_as_tdbquery` (D20: the faster query path gives the identical report), and
`test_op_audit_fixes.py`: every redaction form, names never stored on the parsed payment, the cross-row pass,
the GUDID union query against an rdflib graph shaped like FRINK (the old query loses the code), stale cache
entries re-resolved, `expected.json` == values computed from the raw CSVs, and the gate (a required skip, a
warn, step 6 not passing or an empty reconciliation each fail).

* **Tells us:** each of these defect classes, if a future change introduced it, would stop the load.
* **Does not tell us:** that no *other* kind of defect exists. Several classes are caught by one check only
  — a changed device name or a lost hospital link is caught **only** by the record trace, so on the real build
  only if one of the 2,000 sampled rows is affected; a dangling UDI link only by the FRINK re-check (needs the
  network; the fixture uses a mock of FRINK).

## 3. Determinism

* CI: the fixture is transformed twice — the second time with the stage cache deleted (raw CSVs re-parsed)
  and another `PYTHONHASHSEED` — and every output file plus `raw_stats.json` must be byte-identical.
* VM (`determinism_check.py`, under `heavy.lock`): run `20261208T222611Z` re-transformed from its raw CSVs
  into a scratch dir (empty stage cache, seed 20261209, GUDID/CT resolution cache copied so no network):
  `payments-0000{1..4}.nt`, `entities-00001.nt`, `ontology.ttl`, `void.ttl`, `category_year.csv` all
  byte-identical; sorted N-Triples identical (18,766,903 lines each). Repeated on the loaded build with the
  audit fixes, `20261209T060621Z` (hash seed 20261209, empty stage cache, 699 s): all 8 files byte-identical,
  sorted N-Triples identical (18,768,587 lines). The redaction, hospital-id and union-query changes kept
  the output deterministic.
* **Tells us:** a rebuild of the same input gives the same graph, so a diff between two runs is a real
  upstream change; the loaded graph is exactly what today's code produces.
* **Does not tell us:** that a rebuild with a *fresh* FRINK / clinical-trials resolution gives the same
  links — FRINK can change between runs (that is what the FRINK re-derivation in validation checks).

## 4. Incremental update path

CI (`test_incremental_update_path`) drives the real `scripts/run.sh` on the fixture world with a fake
`common.fuseki` loader that only records which run it was asked to load:

1. `full` → validated, loaded, cursor committed.
2. `update`, nothing changed → `fetch.py` exits 3, run.sh exits 0 "nothing new"; no transform; latest, cursor
   and loads unchanged; nothing left in `raw/<run>` or `out/<run>`.
3. `update` after PY2024 gains a row → only PY2024 downloaded, PY2023 hard-linked (same inode);
   `changed_datasets == ["research-2024"]`; new payment in the graph; loaded; cursor moved.
4. `update` after PY2024 is truncated to 1 row → transform succeeds but validation fails (truncation guard,
   D21); **the loader is never called**; latest and cursor stay on the last good run.
5. `update` after PY2024 becomes binary junk → transform fails; nothing loaded.
6. upstream fixed → next update validates against the last **good** run and loads.

VM drills (`update_drill.py`, real CMS data, :3040; `one_year` and `corrupt` under `heavy.lock`):

| Drill | What it did | Result |
|---|---|---|
| `nothing_new` | real CMS metastore, nothing changed | fetch exit 3 → run.sh exit 0 "nothing new"; latest, cursor sha, :3040 (18,767,189 triples) and Q01 unchanged; nothing left in raw/ or out/ |
| `one_year` | PY2025's `modified` date rolled back in the cursor | only `research-2025` fetched, the other 4 years and both profiles reused (hard links); transform → validate → load ok (run `20261209T031501Z`, 1,564 s); cursor advanced; :3040 triples and Q01 (all 5 years) identical before and after, as expected for unchanged upstream data |
| `corrupt` | PY2025 re-served cut to 465,979 of 931,959 records | fetch + transform ok; validation **failed**: truncation guard (2025 device rows −73.3% vs the last good run) and record trace; run.sh stopped before load; latest (`20261209T031501Z`), cursor sha and :3040 unchanged. Afterwards the drill's truncated copy, its out/ folder and stage pickle were deleted |

The trace failure in the `corrupt` drill was an institution-name false positive (bug 9 b, since fixed). The
truncation guard alone would have stopped the load.

Note: `run.sh` maps fetch's exit 3 to exit 0 ("nothing new") by design (spec §7); a no-op run still leaves
its `runs/<id>/` (manifest + log) as a record, and empty `raw/<id>/`, `out/<id>/` folders (run.sh creates
them; outside this source's files).

* **Tells us:** the update path only re-fetches what changed, never loads an unvalidated or truncated build,
  and keeps serving the last good graph when something goes wrong.
* **Does not tell us:** how CMS will publish future corrections (CMS republishes whole years; a change of
  < 10% in a year passes the truncation guard by design and is then checked by reconciliation only).

## 5. EDA edge cases

| Edge case (EDA.md) | Rule | Real build | Checked by |
|---|---|---|---|
| Multi-device payments | one payment, N mentions, ONE amount on the payment | 40,513 payments name ≥ 2 devices (2: 9,444; 3: 1,384; 4: 1,749; 5: 27,936) = independent recount; 0 amounts on mentions | step 3 recount; guards `amount_on_device_mention`, `mention_slot_or_count_mismatch` |
| Dollar split rule | never split; per-code totals count each payment once per code | `category_year.csv` == SPARQL on all 4,190 rows (838 codes × 5 years) and all 4 measures; summing over codes counts a payment once per code (1.49× the dollars of payments that reach a code, as documented) | step 4 category_year totals |
| Placeholder names | no Product node for placeholder / blank names without a DI | "CLINICAL TRIAL PRODUCT" 21,259 mentions, blank name 16,539: 0 with a product; 0 placeholder-labelled products; product-less mentions == recount | step 3 recount; guard `placeholder_named_product` |
| Excel-mangled PDIs | quarantined, kept verbatim, never an identifier | 12 distinct, 5,383 mentions (= EDA); 0 with a DI or UDI link | step 3 PDI-status recount; guards `quarantined_pdi_linked`, `excel_value_as_identifier` |
| DIs with several product codes | every code its own link node | 395 products with ≥ 2 codes (393 before D26); all 2,940 links re-derived from FRINK over every device record of each DI: 0 missing, extra or wrong | step 4 FRINK re-derivation |
| PDI classes (all 578,762 mentions) | D6–D8 | gtin14 435,448 · missing 130,221 · excel_mangled 5,383 · non_gs1 4,444 · gtin_padded 2,963 · bad_check_digit 177 · invalid 126 — each equal to the independent recount | step 3 |

## 6. Validator on the full build (all new checks)

`validate.py` on `20261209T060621Z` (temporary TDB2 of the exact output, 1,432 s, under `heavy.lock`). Gate:
every check required; only the 4 checks in `ALLOWED_SKIPS` may skip (none of the previous-run comparisons
skipped here; q17 and the manual step 5 did). Result: **passed**, `skips_not_allowed: []`.

| Step | Check (new or changed for this PR in bold) | Result |
|---|---|---|
| 0 | no personal column kept; **`NAME_COLUMNS` are only name parts** | pass (18 name columns) |
| 1 | riot; vocabulary; **explicit term list vs rdflib-parsed ontology**; SHACL sample **+ key minCounts on the whole graph**; bulk load | pass (64 predicates, 9 classes; 0 violations) |
| 2 | GTIN-14 / NCT / product-code format; **payment dates in program year except the listed CMS error** | pass (2,131 GTINs, 731 NCTs, 838 codes; only `1154787757`) |
| 3 | **device-type values all known**; **stdlib-csv recount** == SPARQL per year (rows, mentions, cents); **device rows == CMS API live count**; staging == recount; **entity recount incl. every (CCN, hospital id) pair**; PDI statuses; **trace 2,000 rows**; truncation guard | pass (0 unknown types; 0 (CCN, id) pairs missing or extra; 0 trace problems; 0.0% change per year) |
| 4 | **PDI→GUDID by SPARQL ≥ 98% / 99.8%**; **payments with a code ≥ 70%**; **category_year.csv == SPARQL on every row**; **NCT rate ≥ 93% with 0 unchecked**; **publication links ≥ 98% of last run**; UDI links on FRINK; **ProductCodeLinks re-derived over every device record**; guards; **whole-graph personal-data scan**; **own-row name check** | pass (98.15% / 99.93%; 71.42%; 4,190 rows; 93.3%, 0 unchecked; 1,049 = 1,049; 2,173 UDIs, 0 missing; 2,940 links, 0 mismatches; personal scan 0 NPI / 0 full-name / 0 street hits over 13.5 M literal lines; own-row 0 over 3.85 M texts) |
| 6 | **20 competency queries, required; first rows computed from the raw CSVs** (`expected_from_raw.py`) | pass (19; q17 federated, allowed skip) |

The first rebuild with the audit fixes (`20261209T045647Z`) **failed** this gate and was not loaded: own-row
check 18 study nodes, trace 8 values (bug 9 above). The rerun after the fix is the one above.

* **Tells us:** the loaded graph passed every check with nothing skipped that matters. A check that cannot
  run (FRINK down, CMS API down, :3032 down) now stops the load instead of passing quietly.
* **Does not tell us:** what the checks themselves do not cover (§8 lists what remains), nor that CMS's data
  is right.

## 7. Independent-audit fixes, before → after

| Audit finding (PR #17) | Fix | Before | After (this build, audit re-run) |
|---|---|---|---|
| Investigator full names in study names | D24: redact the row's recipient / PIs (own-row pass), then any recipient / PI listed on a device row (cross-row pass). Names read in memory only, never pickled or written | audit privacy scan: `full_name` 234 hits (78 studies × label, studyName, record id) | audit privacy scan on this build (18,768,587 lines): `full_name` **0**, `npi` 0, `street_address` 0. Audit field `study_name` 294/297: the 3 differences are this redaction (the graph has `[investigator]` where CMS has the PI's name). Transform: 353 rows redacted (30 by the cross-row pass), 0 product names. Validator: whole-graph scan 0, own-row check 0 |
| `cmsTeachingHospitalId` one per hospital | D25: keep every CMS id (one per program year) | 683 ids; audit 6 / 63 hospital payments matched (57 missing) | 2,323 ids, (CCN, id) set == raw; for all 63 audited hospital payments the live CMS id is one of the hospital's ids (**63/63**; the 57 previously missing are all among them; 2–5 ids per hospital). The audit's own field still prints 0/63: it reads one value of the now multi-valued property (`one(hosp, "cmsTeachingHospitalId")`) and needs a set-membership comparison (S9's code, not changed here) |
| Shared DIs lose a product code | D26: follow `belongsToDevice` and `hasIdentifier`; cached resolutions re-resolved | 2,936 links; 4 codes missing | 2,940 links (+4, listed above); audit: FRINK product codes == graph links 199/200 → **200/200**; live AccessGUDID == graph 199/200 → 198/200. Both differences changed upstream after the FRINK snapshot. One is `B139WV1500A1`: FRINK and the graph have KDQ + QEZ, live GUDID now lists only QEZ, so the code this fix adds is already stale upstream; links follow FRINK by design |
| validate.py weaknesses | §8 | skip / warn passed; self-referential raw sides | §8 |

Other audit numbers re-run on the new build: device rows per year graph == live CMS API (0 difference in all 5 years); 26 other fields 300/300 (or all applicable rows); reverse sample 100/100 live rows found in the graph; 41/41 unresolved DIs absent from FRINK and from live GUDID; non-covered entity names 759 → 753 hits (organisations, informational, D4); `npi_equal_to_record_id` 109 (CMS record ids that also pass the NPI check digit; they are CMS's own ids, kept as provenance). A Fuseki restart by another session happened during the audit (`graph_load.changed_during_run`), but `open_payments` stayed on `20261209T060621Z` throughout.

The 50-row review sheet is not affected (0 items changed; see "Link sets" above).

## 8. Audit's validate.py review: each open_payments item

| # | Weakness (audit) | Status |
|---|---|---|
| 1 | skip counts as pass; network errors become skips | **Fixed for open_payments** (`OpReport`): a required check that skips fails; only `ALLOWED_SKIPS` (first-build previous-run comparisons, manual step 5, federated q17) may skip, each with its reason in `validation.json`; FRINK, CMS API or :3032 unreachable fails unless `OP_VALIDATE_OFFLINE=1`, which is recorded. Justification for not changing `common/validate.py`: it is shared with the other sources and outside this PR's scope; the open_payments gate wraps it. |
| 2 | no per-record comparison | **Fixed**: trace of 2,000 seeded rows, stdlib `csv`, every kept field (§1), 100% equality required. |
| 3 | competency queries do not gate | **Fixed**: step 6 is required and part of `passed`; every query with expected values is required. |
| 4 | category_year.csv checked for shape only | **Fixed**: one grouped SPARQL query, exact equality on every row and all 4 measures (4,190 rows). |
| 5 | NPI / name guard only whole-literal | **Fixed**: `privacy_scan.py`, token-level scan of every literal (raw NPI tokens, recipient / PI full names in both orders, street addresses), plus a per-payment own-row check; 0 hits required. Non-covered entity names (organisations, 759 audit hits) stay informational: they are institutions, not people (D4). |
| 11 | raw recount reuses records.py / pandas settings | **Fixed**: `raw_scan.py` (stdlib `csv`, columns found from each file's header, imports nothing from `records.py`); device-type values must all be known (a new CMS value fails); per-year device rows == the CMS datastore API's live count. |
| 12 | entity counts from raw_stats.json | **Fixed** for manufacturers, CCNs, (CCN, hospital id) pairs, NCT studies and usable DIs (recounted from the raw CSVs). Justification for name-keyed studies / products, still compared with the transform's count: their keys depend on name normalisation, the 20-variant cap and D24 redaction, so an independent recount would have to re-implement the transform. The trace checks those rules per record on 2,000 rows. |
| 13 | low resolution threshold from transform stats; FRINK only checks UDI existence | **Fixed**: SPARQL rates with floors 98% (distinct DIs) and 99.8% (usable mentions); every UDI re-checked and **every** ProductCodeLink (not a sample) re-derived from FRINK over every device record. Remaining limit: the re-derivation uses the same FRINK data and query family as the resolver (bug 8); the external check is the audit's live AccessGUDID comparison. |
| 14 | literal-True / warn-only checks; :3032 failure swallowed | **Fixed**: required floors (payments with a code ≥ 70%, NCT rate ≥ 93%, publication links ≥ 98% of the last good run); unchecked NCTs (endpoint down) must be 0; bad dates must be in the listed set (1 record); the PDI distribution is now under `metrics`, not a check. |
| 15 | expected.json values copied from the graph | **Fixed**: `queries/expected_from_raw.py` computes q01, q06, q07, q14 and q16 from **each run's own** raw CSVs (stdlib `csv`) inside `validate.py`, recorded in `validation.json` → `competency_expected_from_raw`; `expected.json` keeps only `min_rows` floors (the first version of this fix pinned the values of one raw snapshot, which the first CMS refresh would have failed; §9). |
| 24 | `reconcile({}, {})` passes; fake checks; count() returns 0 | **Fixed**: an empty expected side fails; informational numbers moved to `metrics`; `TempStore.count` raises on no row. |
| 25 | tautological identifier checks; SHACL on a sample; verbatim count | **Partly fixed**: key minCount constraints run on the whole graph as a guard; the quarantine check counts only `op:reportedPDI` objects. Justification for keeping the format checks: they are cheap regression guards; external truth comes from the trace and FRINK. Justification for the SHACL sample: pyshacl on 450k payments takes hours, and the whole-graph guards cover the constraints that matter. |
| 28 | namespace allow-list; .ttl scanned by regex; count() 0; SHACL warnings | **Fixed**: explicit term list checked against the rdflib-parsed ontology; count raises. Justification for SHACL warnings: `shapes.ttl` has no Warning or Info severities, so every result is a violation and fails. |

## 9. Second independent check of this PR, before → after

The independent check of PR #14 confirmed the numbers above and asked for four fixes. All four are done;
the rebuild `20261209T121931Z` (clean checkout of `d11b026`) passed validation and is loaded.

| # | Finding | Fix | Before (`20261209T060621Z`) | After (`20261209T121931Z`) |
|---|---|---|---|---|
| 1a | `Dr. <initial>. <Last>` slipped through (`records.py`: title + full first name only); one study name still named its own PI | D24: title + **up to two words** + surname is a full-name form (`Dr. F. Last`, `Dr. F. M. Last`, `Dr. <given names> Last`); a free word between name parts can no longer be the surname itself. The validator's restatement (`record_trace.person_regex`) was widened the same way, which is why it had not caught the form | own-row name check passed while missing the form | own-row name check **0** over 3,854,173 texts of 441,735 payments; full names redacted in 364 rows (was 353; 14 by the cross-row pass, was 30, the rest now caught on their own row). Mutation `pi_title_initial_left_in_study_name` killed |
| 1b | 161 of 270 PI surnames still in study names, often next to the institution | D24 conservative default: an own recipient / PI surname left in a study name becomes `[PI]` (the whole surname and each word of 3+ letters that is not a particle; whole words; study names only). Rows of one NCT study share its node, so they use the surnames listed on all its rows (15 rows needed this). New required check: **no study name keeps a surname of its own payment's recipient or PIs**; the trace accepts a `[PI]` only where the raw text had that row's (or its NCT's) surname | 1,578 device rows' study names still held an own surname (measured on the raw CSVs) | own-row surname check **0** over 1,407,214 study texts; **1,578 rows** changed (15 by the same-NCT rule); 220 study-name variants with `[PI]` on 212 studies (1,585 payments). Mutation `pi_surname_left_in_study_name` killed |
| 2 | `queries/expected.json` held fixed numbers from raw snapshot `20261208T222611Z` | `validate.py` computes the q01, q06, q07, q14 and q16 first-row values from **each run's own** raw CSVs (`expected_from_raw.compute`), records them in `validation.json` → `competency_expected_from_raw`; `expected.json` keeps `min_rows` only; the snapshot file is gone | first real CMS refresh would fail q01 / q06 / q07 / q14 / q16 | `raw_changed` drill: validation passes on changed raw data (below); CI: fixture update test with a revised PY2023 amount passes, and `wrong_amount` now also trips q01 |
| 3 | manifest said `7125c8c+dirty` | rebuild from a clean `git clone` of the PR head | `7125c8c+dirty` | `d11b0269598832042ec74474e399cb61c908bb9c` (clean) |
| 4 | drills only in CI | VM drills on the final code | — | below |

**Spot-check of the surname rule (by eye, names masked).** 143 distinct surname words were replaced; none
has 2 letters (2-letter surnames like `Li` are only redacted inside a full-name form). 13 are also English
dictionary words (49 rows). All 15 distinct texts with a dictionary-word hit, and 20 random `[PI]` texts,
have the surname in a name position (`<surname>/<institution>/<title>`, `<site> [PI] <modality>`,
`[PI] - <protocol>`, `… [PI] MD`); none was an ordinary word inside a phrase. **Not covered:** a given name
or nickname that differs from the CMS name columns stays next to `[PI]` (2 of the 35 texts); a surname of a
PI listed only on *another* payment of a name-keyed study is kept (the rule is the payment row, or the NCT).

**Drills on the final code** (VM, under `heavy.lock`, clean checkouts):

| Drill | Code | Result |
|---|---|---|
| `raw_changed` (PY2021 without every 100th device row: 965 of 96,525) | `d11b026` | validation **passed** with the recomputed values: q01 expected = graph = 95,560 payments / $447,884,292.79 (served build: 96,525 / $453,564,963.57, which a fixed expectation would have demanded); run with `--no-load`: :3040 (18,768,873 triples), latest and cursor restored. The drill marked itself not ok only because it read the cursor before restoring it (fixed in `78d9a6a`) |
| one-year rebuild (PY2025 cursor rolled back) | `d11b026` | validated (2,000-row trace: 85,662 field checks, 0 problems; whole-graph scan 0; own-row name 0; own-row surname 0) and loaded: 18,768,873 → 18,768,938 triples |
| `nothing_new` | `d11b026` | **pass**: fetch exit 3, latest / cursor / :3040 (18,768,938) unchanged, no files left |
| `corrupt` (PY2025 cut to 465,979 of 931,959 records) | `d11b026` | **pass**: validation failed (truncation guard 2025 −73.3%, record trace, live CMS count, resolution floors), not loaded; latest, cursor, :3040 unchanged |
| `raw_changed`, again | `78d9a6a` (final code) | **ok**: run `20261209T135941Z` validated (q01 95,560 / $447,884,292.79 == expected from its raw), `load` skipped; latest, cursor (changed by the no-load run, restored) and :3040 (18,768,938) back as before |
| `nothing_new`, again | `78d9a6a` | **ok**: fetch exit 3; latest, cursor, :3040 (18,768,938) unchanged; no files left |
| `corrupt`, again | `78d9a6a` | **ok**: validation failed (7 checks, truncation guard 2025 −73.3%), not loaded; the run never touched the cursor; latest and :3040 unchanged |

**Validator false positive found on the full data and fixed.** The first `raw_changed` run (commit `a509f60`)
failed the new surname check on one study: a PI surname word (`name`) matched the fixed `study-name:<id>|`
prefix of the study's `core:sourceRecordId`, not its text (the study name was clean; transform and trace
agreed). `privacy_scan.py` now skips that prefix (unit test fails without the fix). Separately, CI on the merge
with `main` failed because `main` added `sources/device_cyber/record_trace.py` and device_cyber's in-process
tests leave it in `sys.modules`; the open_payments in-process tests now drop same-named modules first.

**Link sets** (`20261209T060621Z` → `20261209T121931Z`, both on :3040): `op:ProductCodeLink` 2,940 → 2,940
(0 added, 0 removed); `op:udiIdentifier` 442,531 unchanged; `op:PublicationLink` 1,049 unchanged; payment →
study: **1,595 payments** now point to another **name-keyed** study (the redacted name is the key), 0
NCT-keyed; study nodes 11,001 → 11,011. **Review sheet: 0 of 50 items change** (study IRI, product codes, and
every item's `study_name` is still one of its study's names in the graph).

**Audit re-run** (`run_audit.py --op`, PR #17 code, on `20261209T121931Z`, no reload during the run):
privacy scan `full_name` 0, `npi` 0, `street_address` 0 (unchanged from `20261209T060621Z`); non-covered
entity names 753 → 756 (organisations, informational, D4); `study_name` 294/297 (the 3 are `[investigator]`
redactions); FRINK product codes == graph links 200/200; live AccessGUDID == graph 198/200 (upstream changes,
§7); `teaching_hospital_id` still prints 0/63 because the audit reads one value of a multi-valued property
(63/63 by set membership, §7). The audit has no surname check; the validator's own-row surname check above is
the measure for 1b.

**Note on `record_trace.personal_values`** (the check loosened in the first round, lines 500–502 at
`e3f8508`): street-address values are looked up only if they look like a street address (≥ 8 characters with a
digit, the same rule as the whole-graph scan), and `Context_of_Research` is skipped when it equals the row's
own study name. Both were false positives at 2,000 rows (an address line holding an institution name; a
context identical to the kept, redacted study name). What it no longer tells us: an address line without a
digit (e.g. a building name) is not looked up, and a context text equal to the study name is checked only
through the study-name checks. Unchanged here, as agreed.

## 10. Third independent check (PR #14, round 3), before → after

The third check found surnames that the redaction itself gave away (`… [PI] Body …` next to
`… <surname> Body …` on rows of one study without an NCT) and one company name redacted. Fixes (D24 (b)):
the text-group rule, the company stop-list, the first-name rule and the twin rule, with a new required
check (no redacted study name has a twin that shows a removed word) and mutation
`redacted_study_name_has_unredacted_twin` (killed; 40 mutations). Rebuild `20261209T203151Z`, clean
checkout of `546ac7d`, passed validation and is loaded (18,768,562 triples).

| Measure | Before (`20261209T121931Z`) | After (`20261209T203151Z`) |
|---|---|---|
| redacted / unredacted study-name pairs (11,194 names checked) | 13 | **0** |
| surname words removed by `[PI]` that are still visible in some other study name (of 147) | 21 | 11 (rows that do not list that person; §11) |
| device rows whose study name had an own-row surname → `[PI]` | 1,578 | 1,622 (518 company words never redacted) |
| rows changed by the first-name rule / the twin rule | — | 5 / 1 |
| full names → `[investigator]` (cross-row pass) | 364 (14) | 364 (14) |
| study-name texts with `[PI]` | 220 | 221 |
| own-row name / own-row surname / whole-graph scan hits | 0 / 0 / 0 | 0 / 0 / 0 |

**Study names that changed:** 54 payments, 19 distinct texts: 47 payments gained a `[PI]` (text-group and twin
rules), 2 lost one (a company word no longer redacted), 5 lost a first name next to `[PI]`. All 19 were checked
by eye with names masked.

**Link sets:** `op:ProductCodeLink` 2,940, `op:udiIdentifier` 442,531, `op:PublicationLink` 1,049, all
unchanged; payment → study: **53 payments** moved to another name-keyed study, 0 NCT-keyed; study nodes
11,011 → 10,998. That drop is the defect the fourth check found: the study key was the *redacted* name, so
studies of different PIs that read alike after `[PI]` merged (fixed in §11, D28). Review sheet: 0 of 50 items change.

**Audit re-run** (`run_audit.py --op` on `20261209T203151Z`): identical to §9 (privacy scan 0 / 0 / 0,
`study_name` 294/297, FRINK product codes 200/200, live AccessGUDID 198/200); the graph was not reloaded
during the run.

## 11. Fourth independent check (PR #26), before → after

The fourth check found three things: study nodes merged across PIs because the study key was the redacted name,
surnames still visible in study names of rows that do not list that person, and family-conformance gaps that
kgctl reports at L2. Fixes: **D28** (name-keyed studies keyed on the salted original text), **D24 (c)** (any
listed surname, with stop words), **D29** (`op:matchScore`, `core:Organization`, `xsd:date`, `common/void.py`).
Each new check is required in `validate.py` and has a mutation that is killed (42 mutations).

**Build.** `20261210T055712Z`, from a clean `git clone` of `450e5e5` (manifest `code_git_sha` without `+dirty`),
under `heavy.lock`, detached. It passed validation and **is loaded** on :3040 (`open_payments.20261210T055712Z`,
18,770,219 triples; 18,769,926 N-Triples lines). The first build with (c), `20261210T050946Z` (clean checkout of
the commit before), **failed** validation and was not loaded: the twin check found 13 pairs, all from 8 studies
whose whole name had become `[PI]`. With no word outside the tag, the twin rule read the name as a bare
wildcard that matched 13 unrelated short study names. Fix `450e5e5`: a text needs a word outside its tags to
have a twin, on both sides (transform `records.close_twins`, validator `record_trace.redaction_pairs`); test
`test_twin_rule_needs_a_word_outside_the_tags` fails without either side's condition. A second fix, `9890ad7`:
`determinism_check.py` copied only `cache/` into its scratch source dir, so the re-run minted a new salt
and would have renamed every name-keyed study; it now copies `secrets/` too, and
`test_determinism_check_reuses_the_study_salt` shows the check fails (exit 1) when the salt differs.

| Measure | Before (`20261209T203151Z`) | After (`20261210T055712Z`) |
|---|---|---|
| validate.py (all steps required) | pass | **pass** (format, identifiers, reconciliation, connections, competency queries, EDA; human spot-check skipped as always) |
| record trace (2,000 rows) | 85,662 field checks, 0 problems | 85,662 field checks, **0** problems |
| SHACL violations / classes / predicates | 0 / 9 / 56 | **0** / 9 / 56 |
| name-keyed study nodes whose payments have different original names (D28 check) | 3 (found by the fourth check) | **0** (10,279 nodes, 363,887 payments) |
| study nodes: all / name-keyed / NCT | 10,998 / 10,267 / 731 | 11,010 / 10,279 / 731 (9 old nodes split, 0 merged) |
| payments whose study grouping changed | — | **51**, all on name-keyed studies (0 on NCT studies) |
| name-keyed study IRIs unchanged | — | 0 of 10,279 (the salt renames all of them, by design) |
| words replaced by any-listed-surname (D24 (c)) | — | **3,425 words in 3,414 payments** (121 distinct texts, 72 distinct words) |
| device rows with `[PI]` in the study name | 1,622 | 4,987 |
| study-name texts with `[PI]` | 221 | 314 |
| study names keeping a surname of any listed person (D24 (c) check) | not checked (§10: 11 removed surnames still visible elsewhere) | **0** (10,984 surname words; 1,689 kept as stop words) |
| redacted / unredacted twin pairs (11,186 names, 462 with a tag) | 0 | **0** |
| own-row name / own-row surname / whole-graph scan | 0 / 0 / 0 | **0 / 0 / 0** |
| removed surname words still a word of some study name | 11 | 8 (all stop words, below) |
| determinism (stage cache empty, all years re-parsed) | pass | **pass**: all files byte-identical, sorted N-Triples identical (720 s) |
| `core:Organization` nodes | 0 | 1,279 (596 manufacturers + 683 teaching hospitals) |

**Link sets:** `op:ProductCodeLink` 2,940 → 2,940 (same IRIs, same scores, now `op:matchScore`),
`op:udiIdentifier` 442,531 → 442,531, `op:PublicationLink` 1,049 → 1,049; payment → study: 446,951 payments,
51 regrouped (above). Review sheet `eval/review/open_payments.csv`: **0 of 50 items change**. 44 items sit on
name-keyed studies whose IRI the salt renamed, but the sheet carries no study IRI; it is not regenerated.

**kgctl** (`scripts/kgctl_check.sh open_payments --run-id 20261210T055712Z --conform`, own `KGCTL_WORK` /
`KGCTL_REPORTS`, sample 361,512 of 18,769,926 triples, seed 20261208): measured level **L1** both as built and
after `kgctl conform`. L2 errors **28,742 → 4** as built (6 → 4 after conform). Gone: `retrievedAt-datetime`
(28,735), `organization-not-typed-core`, `void-no-dcterms-title`, `confidence-name-collision`, all class a
(defects in our output). The 4 left are not defects in our output: 3 `local-id-property-unmapped` (class b,
provisional registration: the master has no `mappings/open-payments-kg.sssom.tsv` yet) and 1
`nih-pattern-false-positive` (class c, kgctl limitation: `op:reportedTrialIdentifier` values such as `CIMRD` +
6 digits match the NIH regex). Both are PI-owned (docs/CONFORMANCE.md). L2-SHAPES, L2-METADATA, L2-MAPPING,
L2-CANONICAL and L2-IDFORMAT pass.

**Audit re-run** (`run_audit.py --op` on `20261210T055712Z`, graph not reloaded during the run): device rows per
year graph == live CMS API (0 difference, all 5 years); reverse sample 100/100; 25 of 27 fields exact on all
applicable rows. `study_name` 290/297 (was 294/297): each of the 7 is the graph text equal to the live text with one
tag in place of the removed words (checked by pattern, not by eye), 4 more than before because of (c).
`teaching_hospital_id` prints 0/63 as before (multi-valued since D25; the live id is among the graph's ids
for 63/63). FRINK product codes == graph links 200/200; live AccessGUDID found 200/200, product codes 198/200
(upstream changes, as before). Privacy scan: `npi` 0, `street_address` 0; `npi_equal_to_record_id` 109
(CMS record ids that pass the NPI check digit, kept as provenance, as before).

**Update drills on the final code** (`450e5e5`, VM, under `heavy.lock`):

| Drill | Result |
|---|---|
| one-year rebuild (PY2025 cursor rolled back) | built **this** build: only `research-2025` fetched, 6 datasets reused, validated and loaded; :3040 18,768,848 → 18,770,219 triples; Q01 identical for all 5 years. The drill prints `ok: false` because it requires the same graph (`same_graph`), and this rebuild changes the graph on purpose (D28 IRIs, D24 (c), D29); every other condition holds |
| `raw_changed` (PY2021 without every 100th device row: 965 of 96,525) | **ok**: run `20261210T074004Z` validated with q01 = expected from its own raw (95,560 payments / $447,884,292.79), `load` skipped; latest, cursor (restored) and :3040 (18,770,219) unchanged |
| `nothing_new` | **ok**: fetch exit 3 ("nothing new upstream"); latest, cursor, :3040 unchanged |
| `corrupt` (PY2025 cut to 465,979 of 931,959 records) | **ok**: run `20261210T081550Z` failed validation (reconciliation, connections, competency queries), not loaded; latest, cursor, :3040 unchanged |

**What (c) redacted, and over-redaction.** Old vs new study names per payment (446,951 payments in both
builds): 3,414 payments changed (3,413 gained a `[PI]`, 1 lost one); 121 distinct texts; 72 distinct words
replaced. Each word was classified on the VM by features, without printing it: is it a surname of a person
listed on the same row, does it occur in the CMS device-name columns, how is it written, and in what context
(other name words masked). A word is named below only where it is an ordinary, medical or product term.

| Class | Words | Payments | Verdict |
|---|---|---|---|
| surname of a person listed **on the same row**, joined to other text by `_` or digits (`<site>_[PI]_<modality>_CT`, `IRB_[PI], [PI]_<protocol>`) | 15 | 38 | **correct**. Rule (b) matches whole words, and `_` counts as a word character, so 203151Z still showed these (one of them was a full name); (c) splits on letters |
| a listed person's surname in a name position, not listed on that row (`UCSF [PI]/[PI] AX …`, `[PI]-<grant code>`, `(O'[PI])`, `[PI]/<sponsor> <protocol>`) | 20 | 105 | **correct**: the case (c) was made for |
| unclear: inside a code (`VAS/[PI]-105`, `[PI]003`, `RX-[PI]-001`, `PRO [PI] C`) or a word I could not place (`MDA 2023 AT [PI] Oncology`, `UWMadison [PI] Advanced Guidance`) | 14 | 48 | not settled |
| **over-redaction, all-capitals texts**: one study label after a device name (`WAVEWRITER [PI]`; 2,681 payments, no row lists a person of that name, not in any device name); 5 one-word all-capitals study names that became just `[PI]` (230 payments; probably acronyms); `MAC-ECHO` → `[PI]` (27, `Echo` also as a first name before the tag); `LAL` (light adjustable lens, 72, also in the device names); `SUR` inside a code (`21[PI]`, 20) | 10 | 3,030 | **wrong** |
| **over-redaction, eponyms / product terms / typo**: Barrett (esophagus; Universal II formula), Crawford (aneurysm type), Brady (MRI pacing study), Luna and Vega (device names), Evans (wedge), Brostrom (repair), Ross (probably the procedure, in a consortium name), Ehlers(-Danlos), Wagner (ulcer grade), Brian (typo for "Brain") | 11 | 182 | **wrong** |
| **over-redaction, month / institution**: June (`In-kind shipment 02 [PI] 2023`), Grossman (`NYU [PI] School of Medicine`) | 2 | 16 | **wrong** |

(A payment can count in two rows of the table.) So of the 3,414 payments (c) changed, about **143 are real names**
(38 own-row + 105 cross-row), **about 3,230 are over-redaction**, and 48 are unclear. The over-redaction comes
almost entirely from one rule: in an all-capitals text every capitalised word that is a listed surname is read
as a name. Product and study labels in all-capitals texts hit it; one label alone accounts for 2,681 payments.
The redacted words stay out of the graph, so this is lost information, not a privacy problem. A follow-up could
add the listed terms to `wordlists/name_stop_words.txt` (as with Davis or Cooper) and stop treating a one-word
all-capitals study name as a name. Both changes were made and rebuilt in §12.

**Spot-check by eye** (30 random changed texts, seed 15, names masked as `[N]`, output kept on the VM):
**11 correct** (own-row full name `IRB_[PI], [PI]_…`; `Duke_[PI]_PCCT…`; `(O'[PI])`; `UCSF [PI]/[PI] AX CBF`;
`UCSF [PI] [PI] AX 4D DSA`; `[PI] [PI] 2023 AT …`; `IRB, [PI]/[PI], MDRG…`; `[PI]-TCMF-2021-029`;
`[PI]-TCMF-2022-081 … Drs. [PI] and [PI]`; `[PI]-SPINE-2022-023`; `[PI]/Masimo INVSENSOR00072`), **11 over-redacted**
(Wagner grade, Barrett's epithelium, Barrett Universal formula, `June` ×2, `21[PI]` code, `LAL`, Ehlers-Danlos, the
219-payment one-word name, a 1-payment one-word name, `MAC-ECHO`), **8 unclear** (`AKI/[PI]-111`, `AKI/[PI]-106`,
`[PI]003`, `RX-[PI]-001`, `PRO [PI] C`, `MDA 2023 AT [PI] Oncology`, `Non-Anticoagulated [PI] and Arterl Specimens`,
`[PI] Research & … Foundation`).

**Surnames still visible.** The D24 (c) check is 0: no study name keeps a word that is a surname of any listed
person, except stop words. 1,689 of the 10,984 surname words are stop words (company, teaching-hospital or
city, English, hand-kept). Of the 221 surname words that a tag removed somewhere, 8 are still a word of some
other study name (§10: 11). They are 7 stop words (**Angle, Cooper, Davis, Hammer, Strain** (English or
hand-kept), **NAM, SAH** (acronyms, hand-kept)) and 1 company word: the second half of a cochlear-implant
maker's hyphenated capitals name (`MED-…`), which the acronym rule keeps. **No real surname is visible**
under the D24 (c) definition. The two strings the check named: the hyphenated first-name fragment before
`[PI]` (3 N-Triples lines in 203151Z) is gone (0 lines; the fragment goes with the tag), and the `MD <surname>` form
does not occur in 203151Z or in this build (0 lines each, case-insensitive whole-word search).

## 12. Over-redaction fix (PR #26), before → after

§11 found that D24 (c) cut words that are not people in about 3,230 payments. Fix `f63e3c7`:
**one-word rule** (a study name with no tag and exactly one word is never cut to nothing by (c); its word
goes only if it is a surname word of its own text / NCT group, any case, also joined to digits or `_`) and
**17 hand-kept words** (`wordlists/name_stop_words.txt`, one reason and count each in DECISIONS D24). The
own-row surname check in `validate.py` / `privacy_scan.py` now also applies the one-word rule, and the
any-listed-surname check counts kept one-word names (`one_word_names_kept`). Tests
`test_one_word_study_name_is_not_cut_to_nothing`, `test_privacy_scan_one_word_rule` and the mutation
`one_word_study_name_is_own_surname` (43 mutations, all killed) fail with each part of the change removed.

**Build.** `20261210T094533Z`, from a clean `git clone` of `f63e3c7` (manifest `code_git_sha` without
`+dirty`), under `heavy.lock`, detached, by the one-year update route (only `research-2025` fetched, 6
datasets reused). It passed validation and **is loaded** on :3040 (`open_payments.20261210T094533Z`,
18,770,219 triples; 18,769,926 N-Triples lines).

| Measure | Before (`20261210T055712Z`) | After (`20261210T094533Z`) |
|---|---|---|
| validate.py (all steps required) | pass | **pass** (human spot-check skipped as always) |
| record trace (2,000 rows) | 85,662 field checks, 0 problems | 85,662 field checks, **0** problems |
| SHACL violations / classes / predicates | 0 / 9 / 56 | **0** / 9 / 56 |
| D28 check (name-keyed node with different original names) | 0 | **0** (10,279 nodes, 363,887 payments) |
| study nodes: all / name-keyed / NCT | 11,010 / 10,279 / 731 | 11,010 / 10,279 / 731; **0** payments regrouped, all 10,279 name-keyed IRIs unchanged |
| own-row name / own-row surname (with the one-word rule) / whole-graph scan | 0 / 0 / 0 | **0 / 0 / 0** |
| study names keeping any listed surname outside the stop list (D24 (c) check) | 0 | **0** (10,984 surname words; 1,709 texts keep only stop words; 10 one-word names kept by the one-word rule, 236 payments) |
| redacted / unredacted twin pairs | 0 (11,186 names, 462 with a tag) | **0** (11,192 names, 420 with a tag) |
| words replaced by (c), in device rows | 3,425 in 3,414 | **186 in 180** |
| device rows with `[PI]` in the study name (`20261209T203151Z`: 1,622) | 4,987 | **1,773** |
| study-name texts with `[PI]` (`20261209T203151Z`: 221) | 314 | **272** |
| first names removed before a tag (rows) | 32 | 5 |
| removed surname words still a word of some study name | 8 | **5**: Angle, Cooper, Hammer, Strain (English / hand-kept) and the same company word as in §11 |
| determinism (stage cache empty, all years re-parsed) | pass | **pass**: 8/8 files byte-identical, sorted N-Triples identical (sha256 `8e64ea33…e7b6894`, 718 s) |

**Payments given back.** Old vs new study name per payment (446,951 payments in both builds): **3,234
payments** (53 distinct texts) have fewer `[PI]` tags than in `20261210T055712Z`, none has more. 24 words are
no longer replaced anywhere: the 17 hand-kept words, `Echo` (the first-name rule beside the `MAC` tag), the
words of the 5 one-word all-capitals study names that had become just `[PI]` (230 payments), and one word
written with digits in 5 one-word study names (6 payments; not a surname of anyone on those rows).
Link sets unchanged: `op:ProductCodeLink` 2,940 (same IRIs), `op:udiIdentifier` 442,531,
`op:PublicationLink` 1,049; review sheet `eval/review/open_payments.csv` **0 of 50 items change**.

**What is still redacted** compared with `20261209T203151Z` (the build before (c)): 180 payments, 48 words,
classified on the VM by features (own-row person, device-name use, how the word is written across all study
names, English / first-name / surname counts) and masked context, without printing the word:

| Class | Words | Payments | Verdict |
|---|---|---|---|
| surname of a person listed **on the same row**, joined by `_` or digits (`<site>_[PI]_<modality>_CT`, `IRB_[PI], [PI]_…`, `Dr. [PI]_<product>`) | 15 | 38 | **correct**: the 38 catches of §11, all kept |
| a listed person's surname in a name position on other rows (`UCSF [PI] [PI] AX …`, `<institution> [PI] Advanced Guidance`, `[PI]-TCMF-…`, `[PI]/Masimo …`, `Mount Sinai [PI] [PI] Neuro …`, `(O'[PI])`) | 19 | 77 | **correct** |
| **over-redaction still left**: `Ganz` (the Swan-Ganz catheter, also in 37 device names), the Kirschner wire (1), an acronym written in capitals 1,210 times in study names (`AKI/[PI]-106`, 7), a specimen term written in capitals 1,695 times (6) | 4 | 51 | **wrong** |
| unclear: inside codes (`[PI] PS-607 [PI]`, `RX-[PI]-001`, `SRC_NRC-…`), a foundation name, `[PI] Project`, `[PI]-gated` | 10 | 19 | not settled |

(A payment can count in two rows.) §11 put `Ganz` (37 payments) among the cross-row names; it is a catheter
eponym, so §11's over-redaction count was about 37 too low. Of the about 3,270 payments §11 should have
counted as over-redaction, 3,234 are given back and **51 are left** (4 words). **Known limitation,
recorded in DECISIONS D24:**

| Word | Payments | What it is |
|---|---|---|
| `ganz` | 37 | the Swan-Ganz catheter (also in 37 device names) |
| `kirschner` | 1 | Kirschner wire |
| hash `bdab28c8` | 7 | an acronym in capitals protocol codes (`AKI/[PI]-106`, `VAS/[PI]-105`), written in capitals 1,210 times in study names |
| hash `f734ad4e` | 6 | a specimen term, written in capitals 1,695 times in study names |

(Hash: first 8 hex digits of SHA-256 of the case-folded word; `replaced_words.py` prints it.) Planned fix: add
them to the stop list in the next scheduled build. The stop list in code is not changed now, so the loaded
build matches the code.

**Spot-check by eye** (30 random texts still redacted vs `20261209T203151Z`, seed 16, names masked as `[N]`,
output kept on the VM): **25 correct** (10 own-row `_` / digit joins such as `UMMC_[PI]_AI_Clinical_CT`,
`Dr. [PI]_Attune LPS`; `[PI] / Ascada research / …`; `UWMadison [PI] AdvancedImaging …`; `UWMadison [PI]
Advanced Guidance`; `MUSC 2023 Ct 03 01 [PI] <number>`; `[PI] [PI] [PI] Neuro Clinical 2023`; `IRB, [PI]/[PI],
MDRG…`; `[PI]-[PI]/Clinical Permance of Masimo …`; `[PI]-SPINE-2022-023`; `[PI]-TCMF-2022-081 … Drs. [PI] and
[PI]`; `[PI]-TCMF-2023-007`; `UCSF [PI] [PI] AX CBF`; `UCSF [PI] [PI] AX 4D DSA`; `UCSF [PI]/[PI] AT Neuro
Detection`; `S/M [PI]/[PI] Neuro Clinical AT`; `[N] [PI], In-Kind Shipment`), **2 over-redacted** (`AMI001-08
AKI/[PI]-106`, `AMI003-08 VAS/[PI]-105`: the capitals acronym above), **3 unclear** (`[PI] PS-607 [PI]`,
`iCAST RX-[PI]-001`, `[PI] Research & [N] Foundation`). §11's sample (seed 15) was 11 / 11 / 8.

**One-word names kept.** 10 one-word study names (236 payments) have a word that is a listed surname of someone on **other** rows, and the one-word rule keeps them, as the request asked: the 5 all-capitals names that §11 cut to just `[PI]` (219, 5, 4, 1 and 1 payments) and 5 texts of one `Lum001`-style word joined to digits (6 payments). None is a surname of anyone on its own rows (own-row surname check 0, one-word rule included). Masked features: the 219-payment word is no listed person's first name and is in capitals in its only text; two of the 5 capitals words are also common first names (405 and 4,334 rows), which fits acronyms or labels more than surnames.

**kgctl** (`--run-id 20261210T094533Z --conform`, own work dirs, seed 20261208): **L1** as built and after
conform; L2 errors **4** as built and 4 after conform (§11: 4 after conform), the same 3
`local-id-property-unmapped` (b) and 1 `nih-pattern-false-positive` (c), both PI-owned; the other L2 checks pass.

**Audit re-run** (`run_audit.py --op` on `20261210T094533Z`, graph not reloaded during the run): device rows
per year == live CMS API (0 difference, 5 years); reverse sample 100/100; 25 of 27 fields exact on all
applicable rows. `study_name` **291/297** (was 290/297): each of the 6 is the graph text equal to the live
text with one tag in place of the removed words (checked by pattern). `teaching_hospital_id` 0/63 as before
(multi-valued; set membership 63/63). FRINK product codes == graph links 200/200; live AccessGUDID found
200/200, product codes 198/200 (upstream, as before). Privacy scan: `npi` 0, `full_name` 0, `street_address` 0;
`npi_equal_to_record_id` 109 (provenance, as before); non-covered entity (organisation) names 614 (was 612,
kept by design; one more study-name text now shows one).

**Update drills on the final code** (`f63e3c7`, VM, under `heavy.lock`):

| Drill | Result |
|---|---|
| one-year rebuild (PY2025 cursor rolled back) | built **this** build: only `research-2025` fetched, validated and loaded; :3040 18,770,219 → 18,770,219 triples; Q01 identical for all 5 years; **ok** |
| `raw_changed` (PY2021 without every 100th device row: 965 of 96,525) | **ok**: run `20261210T111345Z` validated with q01 = expected from its own raw (95,560 payments / $447,884,292.79), `load` skipped; latest, cursor (restored) and :3040 unchanged |
| `nothing_new` | **ok**: fetch "nothing new"; latest, cursor, :3040 unchanged |
| `corrupt` (PY2025 cut to 465,979 of 931,959 records) | **ok**: run `20261210T115043Z` failed validation (reconciliation, connections, competency queries, record trace), not loaded; latest, cursor, :3040 unchanged |

## 13. Fifth and sixth independent checks (PR #26), before → after

**Corrections to §11 / §12.** (1) The "278" study-name texts with `[PI]` given in a message for `094533Z` was a
triple count; the distinct count is **272**, as in the §12 table. (2) §12 put the over-redaction left in
`094533Z` at 51 payments (4 words); the fifth check's recount is **71 payments**. A further 11 payments are
institutions named after a person, still redacted on purpose; with them the verifier counted 82. All 71 are
given back in `20261210T192927Z` (below).

**What changed** (each part has a test that fails with the part removed; all in DECISIONS D24):
* fifth check (`6816c5a`, `d6375a3`): own-row surnames matched letter by letter (camelCase glue, `_`, digits, a
  glued `MD` / initial / particle, a possessive `s`); own and group surnames beat every stop list; an
  independent own-row check in `validate.py` / `privacy_scan.py` (plain substring of every own surname word of
  4+ letters, no stop list, separate from the redactor, hits explained one by one by key in
  `wordlists/own_surname_substrings_ok.txt`); `Dr. <surname>s` and code-like names on other rows; 9 hand-kept
  words (DUA, AST, ARAS, Ver, Ven, Mali, Dev, Ganz, Kirschner);
* sixth check (`b99b827`, `b3ecdca`): (A) an own / group surname word also matches a word one edit away;
  (B) a full name, listed or not, before `MD` / `M.D.` / `DO` / `PhD` / `RN` or after `Dr.` becomes
  `[investigator]`; (D) the paying company's name words are never a group or other-row surname, and on its own
  rows the payer's first word stays only in the company-name form (next payer word, or a division word listed
  by hash in `wordlists/payer_name_forms_ok.txt`: one entry, `<word> Vascular`);
* third verification of the sixth check (`beb6d67`): (A) from **5** letters (was 6) in the redactor and the
  validator; (B) every start position is tried, words in capitals, particles (`de la`), `O'` / hyphen / `Mc`
  forms count, trailing English words after `Dr.` are kept (`Dr. <last> Trial`); the validator's degree check
  is written independently (string methods, not the redactor's regex). 0 cases of the new (B) forms in this
  data; tests only.

**Leaks and over-redaction by build** (payments; `192927Z` was loaded until §14):

| Case | `094533Z` | `143936Z` | `170646Z` | **`192927Z`** |
|---|---|---|---|---|
| own-row surname glued in a code / `_` / digits (letter level) | 32 | 0 | 0 | **0** |
| possessive / code-name leaks (cross-row) | 3 / 3 | 0 / 0 | 0 / 0 | **0 / 0** |
| (A) own-row surname misspelt, 6+ letters | 23 | 23 | 0 | **0** |
| (A) own-row surname misspelt, 5 letters | 2 | 2 | 2 | **0** |
| (B) unlisted full name before a degree | 2 | 2 | 0 | **0** |
| (C) 2-letter surname glued into a code | 1 | 1 | 1 | **1**, documented gap |
| (D) paying company's word cut | 0 | 195 | 0 | **0** |
| over-redaction of §12 (corrected count) | 71 | 0 | 0 | **0** |

Old vs new study name per payment, `094533Z` → `192927Z` (446,951 payments in both): **135 change**; **71**
have fewer tags (16 texts: all the over-redaction above given back) and **64** more (35 texts: the leak rows
above; a payment can fall in two rows). `170646Z` → `192927Z`: exactly **2 payments** change, both one more
`[PI]`: the two 5-letter misspellings (masked: `MGH [S] Neurosurgery Clinical AT`, `[S] / UTSouthwestern [N] /
Evaluation of SEDLine EEG monitoring …`). No other text changes, so no new over-redaction. Study-name texts
with `[PI]`: 289 → 290.

**Spot-check by eye** (30 random payments of the 135, seed 20, unknown words masked as `[N]`, output kept on
the VM): **17 newly redacted, all correct** (own-row surnames in name positions: `CCF[PI][N]`, `BWH [PI][N]`,
`UMMC[PI]Liver [N]`, `NYU[PI][N] [N]`, `HUP[PI][N]`, `SM [PI][PI] [N] Clinical AT`, `[PI]/Performance of [N]
[N]00057 …` ×5, the (B) text `… [investigator] MD and [investigator] MD`); **13 given back** (`[N] Data
Collection Study` ×7, `AMI00x AKI/AST-1xx` ×2, `NG3DEV`, `Clinical Evaluation of the [N] CG4+ Cartridge …` ×2,
`[N]2022-023 - UC [N]`). 0 over-redacted, 0 unclear.

**Validator on `20261210T192927Z`** (all required steps pass):

| Check | Result |
|---|---|
| own-row surname, independent (4+ letters as substring; one edit from 5+ letters) | **0** payments with an unexplained hit; 328 hits in 1,049,022 study texts, all from the 9 listed keys; payer-form allowance on 4 texts (2 payments) |
| own-row name in study / product / mention text | **0** (3,854,173 texts, 441,735 payments) |
| any listed surname written like a name / full name before a degree or after `Dr.` | **0 / 0** (91 words in 89 rows replaced by the cross-row rule; 10 one-word names kept) |
| redacted / unredacted twin pairs | **0** (11,191 names, 438 with a tag) |
| D28 (name-keyed node with different original names) | **0** (10,279 nodes, 363,887 payments) |
| whole-graph scan: NPI / full name / street address | **0 / 0 / 0** (18,769,926 lines) |
| record trace (2,000 rows) | 85,662 field checks, **0** problems |
| SHACL | **0** violations |

The own-row check's label in this build's `validation.json` still said "6+ letters"; the check ran at 5 (the two
5-letter keys are among its explained hits). The label is fixed in the code after the build (text only).

**Link sets** (`192927Z` vs `170646Z`): `op:ProductCodeLink` 2,940, same IRIs; `op:udiIdentifier` 442,531;
`op:PublicationLink` 1,049; study nodes 11,010 / 10,279 name-keyed / 731 NCT, **0** payments regrouped, all
10,279 name-keyed IRIs unchanged; review sheet `eval/review/open_payments.csv` **0 of 50 items change**.

**Determinism** (`192927Z`, stage cache empty, all years re-parsed, 736 s): **8/8 files byte-identical**,
sorted N-Triples identical (sha256 `d4e4fedd…1e050cf2e`, 18,769,926 lines).

**kgctl** (`--run-id 20261210T192927Z --conform`, sample 361,512 of 18,769,926 triples, seed 20261208):
**L1** as built and after conform; L2 errors **4** both times, the same 3 `local-id-property-unmapped` (b) and
1 `nih-pattern-false-positive` (c), both PI-owned; the other L2 checks pass.

**Audit re-run** (`run_audit.py --op` on `192927Z`, graph not reloaded during the run): device rows per year ==
live CMS API (0 difference, 5 years); reverse sample 100/100; 25 of 27 fields exact on all applicable rows.
`study_name` **292/297** (was 291/297): each of the 5 is the graph text equal to the live text with one tag in
place of words (checked by pattern). `teaching_hospital_id` 0/63 as before (multi-valued; set membership
63/63). FRINK identifier, device, DI and product codes 200/200; live AccessGUDID found 200/200, product codes
198/200 (upstream, as before); the 41 unresolved DIs are absent from FRINK and live GUDID 41/41. Privacy scan:
`npi` 0, `full_name` 0, `street_address` 0; `npi_equal_to_record_id` 109 (provenance); non-covered entity
(organisation) names 614 (kept by design, as in §12).

**Update drills.** The one-year rebuild ran at `beb6d67` and built this build: only `research-2025` fetched,
6 datasets reused, validated and loaded; :3040 18,770,219 → 18,770,219 triples; Q01 identical for all 5 years;
**ok**. The other three ran at `b3ecdca` against `20261210T170646Z`:

| Drill | Result |
|---|---|
| `raw_changed` (PY2021 without every 100th device row: 965 of 96,525) | **ok**: run `20261210T182352Z` validated with q01 = expected from its own raw (95,560 payments / $447,884,292.79), `load` skipped; cursor restored from backup; latest and :3040 unchanged |
| `nothing_new` | **ok**: run `20261210T185831Z`, fetch "nothing new" (6 s); latest, cursor, :3040 unchanged |
| `corrupt` (PY2025 cut to 465,979 of 931,959 records) | **ok**: run `20261210T185909Z` failed validation (7 checks: q20, PDI → GUDID resolution, product-code reach, publication links, CMS API row count 24,988 vs 93,708, record trace, truncation guard), not loaded; cursor, latest and :3040 unchanged |

Why `b3ecdca` stands for `beb6d67` here: the drills test the update path (fetch, cursor, validation gate,
`latest`, the load switch and rollback). From `b3ecdca` to `beb6d67` only `records.py` and `record_trace.py`
(study-name redaction and its independent check), one wordlist, tests and DECISIONS changed; none of the
update-path code. The one-year drill exercised that path again at `beb6d67` itself.

**Known gaps** (DECISIONS D24): (1) a single surname of a person listed on **no** device row (for example a
site code with a PI's surname, where the PI is no recipient or listed PI of any row) has nothing to match; the
third verification's heuristic estimate is **about 26–34 payments** in site-code slots, and the true count is
unknowable without a name dictionary. (2) (C) a 2-letter surname glued into a code on a row that lists no
people: 1 payment. (3) Payer exemption: a one-word payer never protects its word on its own rows, and a division
word not on the list is not protected (a new one needs a line in `payer_name_forms_ok.txt` after a check by eye).

## 14. Seventh and eighth independent checks (PR #26), before → after

**What changed** (each part has a test that fails with the part removed; all in DECISIONS D24):
* seventh check (`8b819a4`, fourth verification of `192927Z`, which found 1 payment): (1) the value after a
  CMS-style role label (`Professional =`, `PI:`, `Covered Recipient … =` and the like) becomes `[investigator]`
  when it looks like a person (up to 3 name words, a listed first name or an initial first, else no English
  word); (2) a hand-kept backstop list by hash, `wordlists/names_redacted_by_hash.txt` (1 key, no name
  written); (3) overlapping degree / title / role spans are merged before replacing; (4) an all-capitals word of
  2-4 letters never starts a name before `DO` / `RN`, and `DO` / `RN` is a degree only after a name-like word;
  (5) `Drs. X and Y`, `Dr.X`, `Dr X's` and `Last, First MD` forms. The validator restates each part
  independently (`record_trace.degree_names`: string methods, its own role-word list and key reader);
* eighth check (`ec6ca16`, fifth verification of `213932Z`, which found 1 payment; final, minimal): `DR.` /
  `DRS.` **with the period** is a title in any case, in the redactor and the validator; an all-capitals `DR`
  without the period stays (`AutoDx-DR`, `FiberTak DR Bridge`, `Aveir DR`, tests). No other logic changed.
  D24 records the over-redaction risks the verifier named, **0 cases in this data** (`Provider: Medtronic`,
  `PI: TAVR Registry`, `Clinician = CRNA Staff`, `Dr. Reddy's` / `Dr. Scholl's`), and the gap of a name
  after `[investigator]:`.

Each fix was dry-run on the previous build's raw files before its build: exactly 1 payment had to change, and
exactly 1 did.

**Old vs new study name per payment** (446,951 payments in all three builds; 0 added or dropped):

| Step | Payments changed | The change (name masked) |
|---|---|---|
| `192927Z` → `213932Z` | **1** | `… CA2 Professional = [investigator]` (role label; also on the hash list) |
| `213932Z` → `223408Z` | **1** | `ISR STUDY DR.[investigator] 1ST MILESTONE …` (all-capitals `DR.`) |

No other text changed in either step, so neither fix over-redacted. Role labels in `213932Z`: 17 study-name
texts (57 payments): 15 already redacted, the 1 new one, and `THE NEW SURGEON: TIME UTILIZATION AND …`
(2 payments) kept correctly (a looser first version of the rule cut it; the dry run caught that). The other
seventh-check parts found **0** cases in this data (no garbled overlapping spans, no acronym before `DO` / `RN`
read as a name, none of the four title / comma forms left): tests only. The validator of `ec6ca16` run on
`213932Z` flags 1 text (the `DR.` payment); on `223408Z` it flags 0.

**Validator on `20261210T223408Z`** (all required steps pass):

| Check | Result |
|---|---|
| full name before a degree, after `Dr.` / `DR.` or a role label, or on the hash list (independent) | **0** |
| own-row surname, independent (4+ letters as substring; one edit from 5+ letters) | **0** payments with an unexplained hit; 328 hits, all from the 9 listed keys; payer-form allowance on 4 texts; 1,773 surname rows by transform |
| own-row name in study / product / mention text | **0** (3,854,173 texts, 441,735 payments) |
| any listed surname written like a name | **0** (91 words in 89 rows replaced by the cross-row rule; 10 one-word names kept) |
| redacted / unredacted twin pairs | **0** (11,191 names, 440 with a tag) |
| D28 (name-keyed node with different original names) | **0** (10,279 nodes, 363,887 payments) |
| whole-graph scan: NPI / full name / street address | **0 / 0 / 0** (18,769,926 lines) |
| record trace (2,000 rows) | 85,662 field checks, **0** problems |
| SHACL | **0** violations |

**Link sets** (`223408Z` vs `213932Z`): `op:ProductCodeLink` 2,940, same IRIs, 0 products whose codes changed;
`op:udiIdentifier` 442,531; `op:PublicationLink` 1,049; study nodes 11,010 / 10,279 name-keyed / 731 NCT,
**0** payments regrouped, all 10,279 name-keyed IRIs unchanged; review sheet `eval/review/open_payments.csv`
**0 of 50 items change**.

**Determinism** (`223408Z`, stage cache empty, all years re-parsed, 751 s): **8/8 files byte-identical**,
sorted N-Triples identical (sha256 `38c43a51…2f6a3`, 18,769,926 lines).

**kgctl** (`--run-id 20261210T223408Z --conform`, sample 361,512 of 18,769,926 triples, seed 20261208):
**L1** as built and after conform; L2 errors **4** both times, the same 3 `local-id-property-unmapped` (b) and
1 `nih-pattern-false-positive` (c), both PI-owned; the other L2 checks pass.

**Audit re-run** (`run_audit.py --op` on `223408Z`, graph not reloaded during the run): device rows per year ==
live CMS API (0 difference, 5 years); reverse sample 100/100; 25 of 27 fields exact on all applicable rows.
`study_name` **292/297**: each of the 5 is the live text with one tag in place of words (checked by pattern,
5/5). `teaching_hospital_id` 0/63 as before (multi-valued; set membership 63/63). FRINK identifier, device,
DI and product codes 200/200; live AccessGUDID found 200/200, product codes 198/200 (changed upstream, as
before); the 41 unresolved DIs are absent from FRINK and live GUDID 41/41. Privacy scan: `npi` 0,
`full_name` 0, `street_address` 0; `npi_equal_to_record_id` 109 (provenance); non-covered entity
(organisation) names 614 (kept by design).

**Update drills: not re-run.** They test the update path (fetch, cursor, validation gate, `latest`, the load
switch and rollback); from `b3ecdca` (§13 drills) to `ec6ca16` only the study-name redaction, its independent
check, one new wordlist, tests and Markdown changed, none of the update-path code. Both builds here went
through that path end to end (fetch, transform, validate, load on :3040 through the locked loader).

**Known gaps** (DECISIONS D24), unchanged except for one addition: (1) a single surname of a person listed on
**no** device row, estimated at **about 26–34 payments**; (2) (C) a 2-letter surname glued into a code on a
row that lists no people: still 1 payment; (3) the payer exemption limits of §13; (4) new: a name after a label
that is itself a tag (`[investigator]: <name>`) is not read as a role label; and the over-redaction risks
above (0 cases).

## Reproduce

```bash
# CI-equivalent (needs JENA_HOME and a JDK for the Jena job's tests)
pytest tests/open_payments -q
# VM, heavy jobs under the shared lock
flock $DRKG_ROOT/heavy.lock python sources/open_payments/determinism_check.py --source-dir $DRKG_ROOT/open_payments --run-id <run> --scratch <dir>
python sources/open_payments/record_trace.py --raw-dir $DRKG_ROOT/open_payments/raw/<run> --endpoint http://localhost:3040/open_payments/sparql
python sources/open_payments/update_drill.py --scenario nothing_new --scratch <dir>
flock $DRKG_ROOT/heavy.lock python sources/open_payments/update_drill.py --scenario one_year --year 2025 --scratch <dir>
flock $DRKG_ROOT/heavy.lock python sources/open_payments/update_drill.py --scenario corrupt --year 2025 --scratch <dir>
```
