# device_cyber hardening report (2026-12-09)

Scope: the `device_cyber` source only (CISA ICSMA CSAF + NVD + CWE + KEV, name-based candidate links to the
FDA graph). Branch `test/device-cyber-hardening`. Inputs of every real build below: CSAF commit
`3969dc434a` (193 ICSMA advisories), NVD cache of 2026-12-08 (532 CVEs), CWE 5.0, KEV 2026.12.08.

* **Before:** VM build 20261209T004108Z, the build the independent audit (`eval/reports/independent_audit.md`)
  checked: 120,126 N-Triples lines (119,994 distinct).
* **After the hardening fixes:** VM build 20261209T044923Z (commit 7182912). Built, validated
  (56 checks, passed) and loaded under heavy.lock: 119,994 N-Triples lines = 119,994 distinct triples.
  The :3040 dataset `device_cyber` held 120,326 with the ontology and VoID (unchanged from before: the fix
  moved one `ofProduct` edge to the existing 'Discovery XR656 Plus' node, and TDB2 had never counted the
  132 duplicate lines).
* **After the PR #18 review fixes (§9):** VM build **20261209T081333Z** (commit 5cf8202). Built,
  validated (57 checks: 55 passed, 2 pending, 0 skipped) and loaded under heavy.lock: **119,746** triples
  (−248, the 30 wrong compound-vendor product nodes); :3040 went from **120,326 to 120,078**. The link set,
  the review key and `category_year.csv` are byte-identical to 20261209T044923Z.

Every check is automated: a CI test on fixtures (`tests/device_cyber/`, 130 tests) and/or a check in
`sources/device_cyber/validate.py`, which runs on every real build (57 checks) and blocks the load when a
required check fails. Every new check was shown to **fail** on a deliberately broken input ("fails on").

## Summary

| # | Check | Where | Result on the real build | Fails on |
|---|---|---|---|---|
| 1a | Record-level trace: every advisory, field by field, independent reader | validate step 3; `record_trace.py` on :3040 | **0 differences**: 193 advisories, 701 products, 539 CVE-in-advisory, 540 scores, 2,376 remediations, 264 revisions | 6 trace-only mutations |
| 1b | NVD + KEV fields of **every** CVE vs cached NVD JSON / KEV catalog | validate step 3; :3040 | **0 differences**, 532/532 | `nvd_last_modified_changed`, `nvd_category_cwe_dropped`, `kev_flag_flipped` |
| 1c | CWE parent links vs MITRE XML (ChildOf, view 1000) | validate step 3; :3040 | **0 differences**, 221 CWE nodes | `cwe_parent_link_dropped` |
| 1d | No product node merges different product names (audit finding 5) | validate step 3 | **pass** (failed on the audited build: XR656+) | `two_products_merged` |
| 1e | `category_year.csv` = every row recomputed from the graph (audit review 10) | validate step 3 | **0 differences**, 1,276/1,276 rows | `test_category_year_cell_changed_fails` |
| 2 | Validator mutation tests | CI | **35 defect kinds**, each makes `validate.py` exit non-zero with the named check failing; the unmutated fixture passes | (is the test) |
| 2a | CVSS score agrees with its vector: v3.x and v2.0 recomputed, v4.0 vector complete, version = vector version (§9, D1) | validate step 2 | pass, 540/540 (all v3.x today; NVD 684/684 checked offline) | 2 + 4 mutations; v2/v4 fixture advisory passes |
| 2b | Severity = band of score; vulnerability max/severity = max of its scores | validate step 2 | pass, 540 / 532 | 2 mutations |
| 2c | Advisory/CVE/CWE ids unique; IRI local name = id | validate step 2 | pass, 193 / 532 / 221 | 3 mutations |
| 2d | Remediation has ≥ 1 target; targets and known_affected in the same advisory | validate steps 1, 4 | pass | 2 mutations |
| 2e | No check skipped in steps 1–6 in production; review and q04 reported as pending (§9, D2); count floors (≥ 90% of previous run, min 1) | validate step 2, 4 | pass ("N passed, 2 pending") | unit tests + `cpe_strings_all_dropped` |
| 3 | Determinism: sorted N-Triples + `category_year.csv` hash | CI (two run ids, two `PYTHONHASHSEED`s); VM full scale | **identical** (`f4e40ec6…`, `c3adfff8…`) | the hash covers every line |
| 4a | Update with nothing new → exit 3, nothing downloaded, nothing loaded | CI (mocked); VM ×2 real | **pass**: 0 CSAF downloads, 0 NVD requests, :3040 unchanged | — |
| 4b | Changed blob / newer NVD record → only those re-fetched; rebuild + validate | CI (mocked); VM against real upstream | **pass**: 1 of 193 advisories downloaded, 1 of 532 NVD records requested, transform + validate pass (56 checks), graph identical to the loaded build apart from `retrievedAt` | — |
| 4c | Corrupted input → validation fails, nothing loaded, :3040 serves the previous load | CI (mocked); VM | **pass**: exit 1, `latest` and the :3040 triple count unchanged | (is the test) |
| 5 | Ladder step-4 warning "6 CWEs missing" | validate step 4 | **fixed** (parser bug); NVD-named CWEs now required to resolve | `nvd_category_cwe_dropped` + regression test |
| 6 | Linker regression set | CI, 39 cases | 38 pass + 1 strict xfail (documented limitation) | the xfail |
| 7 | Independent audit, device_cyber, re-run on the new build | `eval/audit/run_audit.py --cyber` | CVEs: all 8 fields **532/532** (before: 532/532). Advisories: 14 of 15 fields **193/193**; product names **192/193** (before: 192/193). The remaining mismatch is the deliberate XR656+ = XR656 Plus merge, not a different model (§7) | — |
| — | Competency queries | validate step 6; `cq.py` on :3040 | 17/17 offline + q04 on :3040 (18/18) | — |

## Bugs found and fixed

1. **CWE 5.0 categories were not parsed** (`cwe.py`). MITRE's schema v8 renamed `<Category>` to
   `<Grouping>` (431 entries). The six NVD-named ids behind the step-4 warning (CWE-16, -17, -255, -264,
   -310, -388; 34 CVEs) were in the catalog all along and were dropped from `nvdWeakness` in build
   20261208T231047Z (the audit's finding 4). They now carry their MITRE name and status and
   `cyber:cweKind "Category"`. D20. Regression test: `test_retired_cwe_category_stays_in_graph` (the
   fixture's CVE-2024-0001 names CWE-255, a `<Grouping>`, through a second NVD source).
2. **Product slug collision** (audit finding 5). 'Discovery XR656+' and 'Discovery XR656' both slugged to
   `product/ge_healthcare/discovery_xr656`. CISA writes the same GE model 'Discovery XR656 Plus' in
   ICSMA-18-037-02, so 'XR656+' now joins that existing node (`+` read as `plus`). Product keys are
   collision-proof (D23): only products whose slug is shared by a different name get a new key; every
   other product IRI, and so every review item id, is unchanged.
3. **Duplicate N-Triples lines** (audit finding 8). NVD lists one CWE under two sources, which wrote 132
   duplicate lines. The transform now writes each triple once: 119,994 lines = 119,994 distinct triples.
4. **The CI fixture had CVSS scores inconsistent with their vectors** and severity "HIGH" for 9.8. The new
   vector check caught it at once. The real data was already consistent.
5. **Update runs took the FRINK snapshot before deciding "nothing new"**: minutes of SPARQL for nothing.
   The decision now comes first.
6. **No explicit guard against software-only vendors getting device links** (D19). None had links, only
   because no namesake labeler exists in GUDID. Now `linking.NO_DEVICE_VENDORS` (12 vendors) blocks them.
7. **Validator weaknesses** (audit review rows 1, 9, 10, 20–23, 27): see §8. Each is fixed or justified
   there.

**Link set:** the **843** product → product-code candidates, their item ids, methods and confidences are
**identical** to `eval/review/device_cyber_key.csv` (843/843 item ids; 0 added, 0 removed, 0 changed
method or confidence). `category_year.csv` is identical (1,276 rows). One informational column changes:
the `advisories` cell of the 6 'Discovery XR656 Plus' rows in the full sheet (`eval/review/device_cyber.csv`)
gains ICSMA-20-343-01. **None of these 6 rows is in the 200-row sample**, so the sample does not need to be
redrawn. Whether to refresh that one cell in the full sheet is the coordinator's call. I have not
changed `eval/review/*`.

## 1. Record-level trace (`record_trace.py`)

**How.** The CSAF JSON is read with plain `json` (not `csaf.py`), the CWE XML with `ElementTree` (not
`cwe.py`), NVD and KEV from their raw JSON. The graph is read with bulk SPARQL queries (rdflib inside
validate, HTTP on :3040) and compared advisory by advisory:

* advisory level: initial and current release dates; every revision (number + date) and the revision
  count;
* the product tree: product id, full name, vendor as published, product name, and version or range;
* every CVE and its CISA CWE;
* every CVSS score, per advisory (CVE, vector, base score, as a multiset);
* every remediation (CVE, category, text, URL, product ids, as a multiset);
* the known_affected set per CVE.

For **every** CVE (532; it was 100 seeded before the audit) it compares the NVD fields: published,
lastModified, status, max v3 score, CWE set, distinct references and CPE criteria; and the KEV fields
`knownExploited` and `kevDateAdded`. CWE: the direct parents of every CWE node vs ChildOf in view 1000.
Product names are compared on their letters and digits, with `+` read as `plus`. The other
normalisations are the documented ones: whitespace collapsed, e-mails scrubbed (D9), URLs kept only if
http(s) IRIs.

**Result.** 0 differences on all 193 advisories, 532 CVEs and 221 CWE nodes, both inside validate and on
what :3040 serves. Raw-data notes (not errors): 21 remediation URLs in 7 advisories are `mailto:` support
addresses or malformed, and 1 NVD reference (CVE-2014-3566) is `ftp://`. These are deliberately not in the
graph. Going from 100 to all CVEs found that `ftp://` reference. Before this PR the trace's name
normalisation dropped `+`, just like the slug did, so it missed the XR656+ merge. It now fails on it.

**Tells us:** the graph says what the CISA, NVD and KEV files say, field by field, for every advisory and
every CVE. Nothing is dropped, duplicated, shifted, mis-attached or merged, and what :3040 serves equals
what was validated.
**Does not tell us:** whether CISA's files are right or complete (2016–2022 advisories are
retro-converted), whether our cached NVD copy is current (the independent audit compares with live NVD),
or whether the FDA links are correct.

## 2. Mutation tests (`tests/device_cyber/test_validator_mutations.py`)

The fixture graph is built once. Each test injects one defect into a copy of the N-Triples (or of
`category_year.csv`) and requires `validate.py` to exit non-zero **and** the named check to fail. The
unmutated copy must pass.

| Defect | Caught by |
|---|---|
| malformed CVE id / malformed CWE id | SHACL pattern + IRI = id |
| CVSS score 11.2 / 7.5 with a 9.8 vector / severity "LOW" on 9.8 | SHACL range, score-from-vector, severity band |
| remediation without target / target in another advisory | SHACL; guard `remediation_target_in_other_advisory` |
| LinkAssertion without method / confidence / reviewStatus; confidence 1.5 | SHACL |
| dangling FDA product code; missing provenance; e-mail in a literal; `owl:sameAs` | snapshot check; SHACL; guards |
| duplicate advisory IRI; dropped remediation | ids unique + IRI = id; step-3 reconciliation |
| product version / revision date / remediation text changed; remediation moved to another product; known_affected dropped | record-level trace (only it sees these) |
| NVD lastModified changed; NVD category CWE dropped; KEV flag flipped | trace, NVD + KEV |
| CWE parent link dropped | trace, CWE |
| two products merged (one product node, two model names) | product-merge check + trace |
| all CPE strings dropped | CPE check (count floor; it used to accept zero) |
| one `category_year.csv` cell changed | category_year recomputed from the graph |

**Tells us:** each check catches the defect it is meant for. The trace-only defects keep the graph
well-formed and every count equal.
**Does not tell us:** that the list of defect kinds is complete.

## 3. Determinism

CI (`test_build_is_deterministic`): the fixture built under two run ids and two `PYTHONHASHSEED` values
gives the same sha256 over the sorted N-Triples + `category_year.csv`. On the VM, the raw folder of run
20261209T004108Z transformed a second time gives the same sorted N-Triples hash (`f4e40ec6861ea5f4…`) and
the same `category_year.csv` hash (`c3adfff80e98e138…`).

**Tells us:** a rebuild from the same pinned inputs reproduces the graph exactly. No timestamps, run
ids, set order or hash seeds leak into the output.
**Does not tell us:** anything about builds from different inputs (§4).

## 4. Incremental update path

**CI** (`tests/device_cyber/test_update_path.py`, fake upstream that records every request):

* (a) a second update with nothing new exits 3 and makes no CSAF, NVD-per-CVE or FRINK request;
* (b) a new CSAF commit with one changed blob, plus one CVE whose NVD lastModified moved, makes the run
  download exactly that blob (the other is copied forward) and request no per-CVE NVD record (the record
  arrives through the lastModified range query); transform and validate pass and the graph shows both
  changes;
* (c) a corrupted score in the raw input passes fetch and transform, and validate fails on the
  CVSS-vector check.

**VM, real upstream:**

| Run | Result |
|---|---|
| `run.sh device_cyber full` | exit 0 in 952 s, mostly waiting for heavy.lock (fetch 73 s: 193 CSAF files, NVD from cache; transform 26 s; validate 336 s; load 6 s): 193 advisories, 532 CVEs, 120,126 triples; :3040 went from 120,050 to 120,326 triples (graph + ontology + VoID) |
| `run.sh device_cyber update` (1st) | upstream unchanged: "nothing new upstream", 0 downloads, 0 NVD requests; no load, :3040 unchanged |
| `run.sh device_cyber update` (2nd, right after) | the same |
| changed path, real upstream, scratch source dir (never loaded) | the cursor was backdated for one advisory blob (icsma-24-352-01), the CSAF commit and 3 days of NVD, and one CVE (CVE-2024-10476) was removed from the cache. Fetch: **1 of 193** advisories downloaded (byte-identical to the previous copy, since upstream had not changed), **1 of 532** NVD records requested, no other record changed in the 3-day lastModified window. Transform: 119,994 triples. **Validate passed** (all steps; 1 h 7 min wall time, mostly waiting for heavy.lock). The pending cursor holds the real commit `3969dc434a`. The graph equals the loaded build 20261209T044923Z line for line once `retrievedAt` timestamps are ignored (0 differing lines). An earlier attempt at this run used the old transform and the new validate, because I updated the clone mid-run. Validate **failed** it on the product-merge check and the trace (ICSMA-20-343-01 / CSAFPID-00047: raw 'Discovery XR656+', graph 'Discovery XR656'), so it was not loaded. That was the audit's finding, caught on a real build. |
| corrupted input (`DC_OFFLINE_DIR` = real raw with one CVSS base score set to 2.0, new commit id) | fetch and transform OK, **validate exit 1** (CVSS score ≠ score from vector; severity band), "not loaded": `latest` stayed 20261209T004108Z and :3040 kept 120,326 triples; the run's pending cursor was removed |

**Tells us:** an update downloads only what changed, never loads a build that failed validation, and
leaves the previous load serving.
**Does not tell us:** how the path behaves when CISA restructures the repository or NVD changes its API.
Upstream did not change during the test window, so the real changed path ran with a backdated cursor
rather than with a real upstream change.

## 5. Step-4 warning (CWE)

See bug 1. The check is now two required checks: CWEs named by CISA must resolve (148/148), and CWEs named
by NVD must resolve (0 missing; 6 are categories). Neither is a warning any more.

## 6. Linker regression set (`tests/device_cyber/test_linker_regression.py`)

**True pairs (16 vendor → GUDID company):** the acquisitions BD/CareFusion, Smiths Medical/ICU Medical,
Medtronic/Covidien and Hillrom/Welch Allyn; ZOLL Medical/Circulation/Manufacturing; GE/Datex-Ohmeda;
"Phillips" → Philips; the B. Braun spelling.

**False pairs (8):** **Zoll-Dental** and **Phillips-Medisize A/S** are real GUDID labelers; Smiths
Detection, Siemens Energy, Medtronix, BDI Pharma and GE Lighting are decoys.

**Software-only vendors (8, with namesake companies):** they get no device link.

**Product → product-code cases (7):**

* the Zoll-Dental brand is excluded;
* Alaris links via CareFusion;
* Medfusion links via ICU Medical;
* Puritan Bennett links via Covidien;
* Connex links via Welch Allyn;
* Orthanc and IP Infusion get nothing, even with a matching brand and code-label words.

One strict `xfail` keeps a known limitation visible: single-word prefixes (`baxter`, `philips`, `natus`,
`abbott`, `fujifilm`) accept any company starting with that word. On the real snapshot every such match
among 12,271 GUDID company names is the same corporate family.

**Tells us:** the curated aliases and prefixes behave as intended on the cases we know.
**Does not tell us:** link precision. The team's review of the 200-row sample measures that.

## 7. Independent audit re-run (S9's `eval/audit/run_audit.py --cyber`)

Run on the VM against build 20261209T044923Z after it was loaded on :3040, with the audit code from
PR #17 (now on main): `python -I eval/audit/run_audit.py --cyber`. To respect NVD's rate limit (no key), it
reused the cache of live NVD, KEV and GitHub answers from S9's first audit run (2026-12-08, about four
hours earlier), so this run made 0 new requests. CSAF HEAD still equals the pinned commit, and
`nvd_unchanged_since_snapshot` is 532/532, so upstream had not moved since then.

| Audit field | Before (20261209T004108Z) | After (20261209T044923Z) |
|---|---|---|
| CVEs: in NVD, published, status, max v3 score, CWE set, KEV flag, unchanged since snapshot | 532/532 each | **532/532** each |
| CVEs: KEV date added | 12/12 | **12/12** |
| Advisories: 14 fields (ids, dates, version, titles, vendors, CVE set, CWE per CVE, scores and vectors, product leaves, known_affected edges, remediation and revision counts, file present), at HEAD and at the pinned commit | 193/193 each | **193/193** each |
| Advisories: product names | 192/193 | **192/193** |
| CSAF vector also found among NVD's vectors (informational) | 195/502 | 195/502 |

**The one product-name mismatch is the same advisory as before, but a different defect.**
* Before: ICSMA-20-343-01's 'Discovery XR656+' pointed at the 'Discovery XR656' node, a different model.
* After: it points at the node for the same model. That node is named 'Discovery XR656 Plus', the
  spelling CISA uses in ICSMA-18-037-02.

The audit compares names after lowercasing only, so it now reports 'xr656+' missing and 'xr656 plus'
extra. The graph also keeps the advisory's own spelling on the affected product (`rdfs:label
"Discovery XR656+: *"`), and `record_trace`, which reads '+' as 'plus', reports 0 differences.

**How far the merge rule reaches** (measured on :3040): 579 product nodes; 3 carry more than one raw
spelling. 2 differ only in letter case, and 1 is this '+' / 'Plus' pair. No node merges names that differ
in letters or digits.

**The guard is not the literal one.** It enforces "no product IRI carries two names that differ in letters
or digits ('+' = 'plus')". The literal rule, "no two distinct raw names on one IRI", would split those 3
nodes. In an intermediate build that split only XR656+ from XR656 Plus, the link set grew from 843 to 849
candidates: the same 6 product codes, once per node. Keeping the merge leaves the 843 candidates and the
200-row sample unchanged. If the coordinator prefers the literal rule, it is a small change in
`iri.register_products` (signature = the exact name), and the review key and sample would have to be
redrawn.

**Tells us:** a second, independently written checker, partly against live sources, agrees with the
rebuilt graph on every CVE field and every advisory field, apart from that one naming choice.
**Does not tell us:** anything the audit does not compare (remediation text, CPEs, FDA links).

## 8. Validator weaknesses from the independent audit (review of validate.py)

| Audit row | Weakness | Now |
|---|---|---|
| 1 (common) | `passed` counts a skip as a pass; a missing riot or unreachable FRINK still loads | **Fixed for device_cyber:** step-4 check "no required check skipped". A skip is allowed only with `DC_OFFLINE=1` (CI, local) and only for riot and live FRINK. On the VM, live FRINK ran and passed. `common/validate.py` is shared, so I did not change it. |
| 9 | Step-3 "independent" recount used the transform's own parsers | **Fixed:** the raw side now uses `record_trace`'s plain-json / ElementTree readers (CSAF, NVD, KEV, CWE closure) and `cvss.py` for severity bands. Exception, justified: the vendor (83) and product (616) counts still use `linking`/`frink` canonicalisation, because that is a matching policy (D5, D6), not a parse; the names as published are traced field by field. |
| 10 | `category_year.csv` never read | **Fixed:** every row and cell recomputed from the graph by SPARQL (1,276/1,276 equal); a mutation test changes one cell. |
| 20 | Per-CVE NVD fields reconciled only through sums | **Fixed:** every CVE's NVD and KEV fields are traced (532/532). `maxCvssV3` = max of its CSAF scores (step 2), and the scores themselves are traced per advisory. |
| 21 | Step-5 precision recorded with ok=True hard-coded | **Fixed:** ok = Wilson 95% low ≥ 0.80 (`DC_PRECISION_TARGET`). It is a warning, not a failure, until the team agrees a target. Justification: rejected candidates leave `category_year` whatever the precision. |
| 22 | Identifier checks pass with zero items (`valid_rate in (1.0, None)`) | **Fixed:** valid_rate must be 1.0 and the count ≥ 90% of the previous run (min 1); GS1 DI is required now. |
| 23a | NVD resolution warn-only; a failed fetch reconciles 0 = 0 | **Fixed:** required, every CVE needs an NVD answer (record or explicit not-found) and at most 5% (min 1) may be unknown to NVD (now 0/532). |
| 23b | NVD-named retired CWEs warn-only | **Fixed:** required (they resolve since bug 1). |
| 23c | Labeler/device link-target checks are tautological (same snapshot) | **Justified:** they catch IRI-minting bugs in the transform, not stale targets. Stale targets are what the live FRINK check is for, and it is now required in production. |
| 23d | Live FRINK check skipped offline or on any exception | **Fixed:** see row 1; an exception now fails a production build. |
| 27a | Informational link-coverage checks are literal True | **Fixed:** vendors with a labeler candidate (50) and products with a ≥ 0.25 candidate (311) must stay ≥ 90% of the previous run. |
| 27b | `affects`/`appliesTo` silently skip unknown product ids, never reconciled | **Fixed:** the trace compares both sets with the raw CSAF, per CVE and per remediation; a product id absent from the product tree is reported as a raw-data note (0 on this snapshot). |
| 27c | The privacy guard covers only e-mails | **Justified:** device_cyber has no personal data. Its sources describe products and vendors; the only contact data in them are vendor support e-mails (scrubbed, D9) and vendor phone numbers (organisational, kept). |
| 27d | Docs say 18 competency queries; 17 run offline | **Fixed:** validate's summary and README say 17 offline + q04 on :3040. |
| finding 8 | Published triple count counts duplicate lines | **Fixed:** bug 3. |
| claims | "119,853 triples" stale | **Fixed** in the S4 hand-over note. The current build has 119,994 triples (120,326 on :3040 with ontology and VoID). |

## 9. PR #18 review fixes (D1–D4, a, b)

An independent check of PR #18 found one latent defect (D1), three smaller ones (D2–D4) and two older
limits (a, b). All are fixed in commit 5cf8202; each new check fails on a deliberately broken input.

| Item | Problem | Fix | Fails on |
|---|---|---|---|
| D1 | The shape allowed only `CVSS:3.x` vectors and validate parsed every score as v3, so a CSAF `cvss_v4` or `cvss_v2` score would have blocked the next update. (Today's 193 advisories have only v3.0/v3.1, so no build was affected.) | `cvss.py` handles all three: v2.0 base score recomputed from the vector (NIST v2 formula, half-up to 0.1); v3.x recomputed as before; v4.0 checked as a well-formed vector with all 11 base metrics and a score in 0–10 (not recomputed: that needs FIRST's MacroVector table). Every score keeps its own `cvssVersion`, which must equal the vector's version; severity uses v2 bands for v2. `maxCvssV3`/severity are taken over **3.x scores only**; a vulnerability with only v2/v4 has none. The shape now accepts the three vector forms. Fixture advisory ICSMA-26-050-01 carries v3.1 + v4.0 + v2.0 scores, and validate passes on it (`test_cvss_versions.py`). | v4 vector missing a base metric; v2 score that disagrees with its vector; v4 score labelled 3.1; a v4 score counted in the v3 max |
| D2 | `passed` ignored skips in steps 5–6, so the review check and q04 counted as passes | The skip gate covers steps 1–6. The review (no verdicts yet) and q04 (federated SERVICE, runs on :3040) are reported as **pending**, never as passed: `passed=True (55 passed, 2 pending)`, listed by name in the summary and in `validation.json`. Any other skip in steps 5–6 fails the gate. | a skip injected into step 5 and into step 6 |
| D3 | The trace kept one product IRI per affected product, so the merge guard saw 579 of 616 nodes | The trace keeps every product node reached from each raw product, checks each one's names, and requires the traced set = every `cyber:Product` in the graph. VM: **586 of 586** traced, none unreached, 0 merges. | a product node that no advisory reaches |
| D4 | DECISIONS.md D20 said NVD-named CWEs are "reported, not required" | D20 now says both CISA- and NVD-named CWEs must resolve (two required checks, D24). | — (doc) |
| a | The merge guard compares family names only; a node that bundles several devices could get an FDA link | New guard: a product listed in `linking.MULTI_DEVICE_PRODUCTS` may not carry any link (required). The linker skips those products. A warning check flags any product whose CSAF leaves name several models and that is not yet reviewed (0 unreviewed on this snapshot). Roche "Point of Care handheld medical devices" is listed; it had no link. **Correction to the review:** the Valleylab FT10 node is not multi-device. LS10 has its own node, and the FT10 node holds only FT10 product ids; CISA's leaf text names both. Its GEI candidate stays (D26). | an FDA link on the Roche POC node; a model-number suspect left unreviewed |
| b | Multi-vendor advisories paired every vendor with every product (itron/vxworks, enea/vxworks, …) | Each product is paired only with its own vendor (`linking.PRODUCT_VENDORS`: URGENT11 stacks to ENEA / Green Hills / Wind River / IP Infusion; Silex/GE by model prefix). ITRON is also on the no-device list. **30 wrong product nodes removed (616 → 586), 248 triples.** None of them had an FDA link, so the 843 product→product-code candidates, the review key and `category_year.csv` are unchanged. | regression cases per compound vendor; ITRON getting a candidate |

**VM run on the final code (commit 5cf8202, every heavy step under heavy.lock):**

| Step | Result |
|---|---|
| `pytest tests/device_cyber` | 129 passed + 1 strict xfail (130) |
| `run.sh device_cyber full` | build 20261209T081333Z: 119,746 triples, 193 advisories, 532 CVEs, 2,376 remediations; validate `passed=True (55 passed, 2 pending)`; loaded: **:3040 120,326 → 120,078** |
| graph diff vs 20261209T044923Z (ignoring `retrievedAt`) | 218 lines removed (+30 `retrievedAt`), 0 added, all on the 30 compound-vendor product IRIs; 0 link triples changed |
| review key, `category_year.csv` | byte-identical to 20261209T044923Z (843 candidates) |
| `record_trace.py` on :3040 (all) | ok: 193 advisories, 701 products, 540 scores, 2,376 remediations, 264 revisions; 0 differences; 532/532 NVD CVEs; **586/586 product nodes**; 0 merges |
| competency queries on :3040 | 18/18 pass (q04 via SERVICE: 98 rows) |
| drill: nothing new | "nothing new upstream", no build, `latest` and :3040 (120,078) unchanged |
| drill: changed blob + newer NVD | 1 of 193 advisories downloaded, 1 of 532 NVD records requested; transform 119,746 triples; validate passed (1 h wall time, mostly waiting for heavy.lock held by other sessions); graph = loaded build line for line apart from `retrievedAt`; pending cursor at `3969dc434a` |
| drill: corrupted input (one CVSS score set to 2.0) | validate **failed** (identifiers: "CVSS base score agrees with its vector…"), "not loaded": `latest` stayed 20261209T081333Z, :3040 stayed 120,078; pending cursor removed |
| independent audit (`run_audit.py --cyber`) | advisories 193/193 on 14 fields, product names 192/193 (the deliberate 'XR656+' → 'XR656 Plus' merge); CVEs 532/532 on 8 fields; KEV dates 12/12 |

**What passing tells us:** v2 and v4 scores in a future advisory will be checked and stored with their own
version instead of blocking the update or skewing `maxCvssV3`; no check in steps 1–6 can be skipped
silently, and the two that cannot run yet are named as pending; every product node in the graph is traced
to raw names; listed multi-device nodes cannot get FDA links; compound-vendor advisories no longer create
cross-vendor product nodes.

**What it does not tell us:** v4.0 base scores are not recomputed (only well-formedness and range);
`MULTI_DEVICE_PRODUCTS` is a reviewed list plus a model-number heuristic, so a multi-device node whose
leaves do not look like several models would not be flagged; `PRODUCT_VENDORS` covers the two compound
vendor strings on this snapshot, and a new compound vendor string would fall back to pairing with all
listed vendors (D25); link precision still waits on the team review.

## Reproduce

```bash
pytest tests/device_cyber                       # CI: 130 tests (129 pass + 1 strict xfail)
scripts/run.sh device_cyber full                # VM: validate runs every check above
python sources/device_cyber/record_trace.py --raw-dir <raw> --endpoint http://localhost:3040/device_cyber/sparql
python -I eval/audit/run_audit.py --cyber       # independent audit (S9), live NVD/KEV/CSAF
```
