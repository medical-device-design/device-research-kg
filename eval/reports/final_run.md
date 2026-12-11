# Final integration run (2026-12-11)

One detached job on the VM, under `heavy.lock` for its whole length (nested steps used a private lock file):
code `734638b` (main `ad7a686` merged into `test/integration`), started 2026-12-11T01:10:02Z.
Log: `$DRKG_ROOT/integration/work/final-20261211T011001Z/final.log` (per-step logs next to it).

## Builds tested (what :3040 serves)

| graph | run | triples (served = output files) |
|---|---|---:|
| open_payments | 20261210T223408Z | 18,770,219 |
| hc_incidents | 20261210T041134Z | 19,743,174 |
| device_cyber | 20261210T013428Z | 120,084 |
| crm_performance (device-reliability-kg) | 20261210T050041Z | 2,166,717 |
| hub | 20261210T231649Z (deployed, not rebuilt) | 2,490,773 |
| **new-source union** (combined TDB2 load on :3041) | | **43,290,967** (0 shared triples; union = sum of parts) |
| clinical-trials-kg (existing, :3032) | | 332,444,232 |
| mdkg-integrated (existing, :3031) | | 48,546,832 |
| **all 7 graphs** | | **424,282,031** |

Counts are distinct triples, file lines and SPARQL `COUNT(*)` on :3040 (all equal, `A2.parts_match_3040`). The
manifests' own triple counts are a little lower (for example open_payments 18,769,926); the suite counts
what is served. The two existing graphs' counts are as given by the
coordinating session (not re-counted in this run).

## Results

| step | result | time |
|---|---|---:|
| integration suite (`scripts/integration_check.sh --benchmark`) | 68 checks: **58 pass, 3 warn, 7 fail, 0 skip** (rc 1); cross-dataset benchmark rebuilt | 16.6 min |
| kgctl (`scripts/kgctl_check.sh all`, gate L2) | **L1 for all five, 0 L1 errors**; device_cyber **L2**; the other four fail the L2 gate (licence not CC0, OP core-id mappings) (rc 1) | 28.1 min |
| pytest (offline) | **742 passed**, 9 skipped, 1 xfailed, 0 failed | 19.1 min |
| pytest `-m vm` | 1 passed | 14 s |
| pytest `-m network` | 1 passed | 1 s |
| independent audit vs live sources (`run_audit.py --all`, empty cache) | finished 04:02Z (rc 0): **no data defect found in the final builds**; every field below 100% is a D24 redaction, an upstream change after the build, or a comparison artefact (see below); the stale published numbers are corrected in this PR | 108 min |

Each source's own audit passed earlier the same night (reported by the coordinating session; Open Payments' audit
exited 0 at 23:55Z).

### Integration: what passed

* Union = sum of parts, no shared triple, no duplicate line, each :3040 part equals its files (A2).
* No IRI typed by two sources, one declaration per term, no namespace overlap, no blank nodes, no `owl:sameAs`,
  no statement about another graph's node, no label conflict (2,542,610 labelled resources) (A3).
* Provenance complete for open_payments and crm_performance (A4).
* 15,981 external references (FRINK / :3032 / :3031): 0 dangling; product codes spelled identically (B5, B6).
* **All 33 cross-dataset questions (C8) and the question set (C7) equal their independent answers**, including
  the crm_performance and device-fault questions added in this PR (X30–X35).
* Hub vs raw recount: open_payments and hc_incidents equal in every cell (the open_payments `op_studies` ±1 cells
  of the earlier run are gone with #26's study key); hub includes all four sources; fault columns add up; hub RDF
  equals the hub CSV.

### Integration: the 7 failures, triaged (all 7 also failed in the 2026-12-10 dry run; none is a suite fault)

Kinds: **data** = a wrong value in the published data; **model** = right values, but a modelling / datatype
convention the union needs is broken. No failure is a precision or formatting difference.

| check | kind | evidence | owner |
|---|---|---|---|
| `C9.hub_vs_raw.device_cyber`, `C9.hub_vs_export.device_cyber` | data | `cyber_max_cvss` and `cyber_share_cves_vendor_fix`: in all 904 mismatching cells (of 1,045) the export and the raw recount are **blank** (no CVE linked that year) and the hub has `0.0`. Example: BRY 2016 hub `0.0` / export blank / raw blank; same for BRY 2017 and BRY 2019. Every cell where both have a value is equal (e.g. BRY 2018 max CVSS 6.8 = 6.8; `1.0` vs `1.000` is normalized by the check). A max CVSS of 0.0 reads as a real score. | hub |
| `C9.hub_vs_export.hc_incidents` | data | `ca_top_problem_l1_1..3`: in all 36,874 / 39,238 / 40,930 mismatching rows (of 44,776) the export is **blank** (no problem code that year) and the hub has the label `0`. Every row where both are filled is identical (e.g. BRY 2022 "A05 Mechanical Problem (1)"), so it is not tie-breaking. `hub_vs_raw.hc_incidents` passes because its recount covers the count and fault columns, not the top-problem labels. | hub |
| `A4.provenance.hub` | model | the hub's `core:sourceDataset` is one string literal listing its inputs ("medical-device-kg on FRINK …; hc_incidents run 20261210T041134Z; …"); `core:sourceDataset` is an IRI to the node's own dataset in every other graph. Citing the inputs is intended; the property used for it is not. | hub |
| `A3.shared_property_datatypes` | model | the same literal: `core:sourceDataset` is an IRI in 2.68 M triples and a string in 1 (hub). `core:retrievedAt` is now `xsd:date` everywhere. | hub |
| `A3.predicate_datatypes` | model | 4 predicates mix term kinds: `dct:license` IRI (OP, hc, cyber) vs string (crm, hub); `skos:prefLabel` / `skos:definition` plain string in hc vs `@en` in crm; `core:sourceDataset` (above). 4 hub predicates mix `xsd:decimal` with `xsd:integer`: `opAmountUsd`, `cyberMaxCvss`, `cyberShareCvesVendorFix`, `crmUsMalfunctionsPer1000Registered`. | hub, hc_incidents, crm_performance |
| `A4.provenance.hc_incidents` | model | 1 node without `core:sourceDataset`: `…/hc-device-incidents-kg/id/licence/health-canada-mdi-terms-of-use` (dct:LicenseDocument); every other hc node has it. | hc_incidents |


**Update 2026-12-11 04:29Z (after this run):**
- The 3 hub **data** failures are fixed in hub build `20261211T042321Z` (PR #34): `C9.hub_vs_raw.device_cyber`, `C9.hub_vs_export.device_cyber` and `C9.hub_vs_export.hc_incidents`.
  - The hub now leaves undefined values blank instead of writing `0`: share and max CVSS in years with no CVE, and top problems in years with no problem code. It writes no triple for them.
  - The same build inputs were used. The build is loaded on :3040/hub with 2,406,699 triples (was 2,490,773). 20261210T231649Z is kept as the rollback.
- Re-run of the 10 C9 checks against that build: all PASS. Logs are in `$DRKG_ROOT/tmp/s5-hub-blank/c9_after.txt`.
- The 4 **model / format** failures above are still open: `A4.provenance.hub`, `A3.shared_property_datatypes`, `A3.predicate_datatypes`, `A4.provenance.hc_incidents`.
  - In `A3.predicate_datatypes`, the hub's `cyberMaxCvss` / `cyberShareCvesVendorFix` still mix `xsd:integer` (whole values such as 7) with `xsd:decimal`.
- The numbers in this report are those of the run as made; they are not rewritten.

Warnings: `rel:` (device-reliability-kg) not in `common.iri.PREFIXES`; device_cyber's description nodes are
several per-feed datasets; FRINK states 47 GUDID identifier → device links in one direction only (owner: the
existing FRINK medical-device-kg; the suite follows both directions).

### kgctl

**L1 passes for all five graphs with 0 errors** (L1-SYNTAX, L1-LICENSED, L1-PROV, L1-LABEL, L1-SCRUB,
L1-CORE-OWNERSHIP). L2, as built:

* device_cyber: **L2**, 0 errors.
* hc_incidents, crm_performance, hub: 1 `L2-METADATA` error each, "dataset licence is not CC0". The licence is the
  sources' terms (an open-licence decision for the PI), not a data defect.
* open_payments: 4 `L2-COREIDS` errors, "local property carries a shared identifier but has no core mapping":
  `nctId`, `pmid`, `fdaProductCode`, `nihProjectNumber` (suggested `core:` rows). The first build had 28,742.

kgctl also prints "shortname must be lowercase, hyphenated and end in -kg" for every graph, device_cyber's
included, without failing a level. Details: `final-20261211T011001Z/kgctl-reports/kgctl.md` on the VM; the repo's
`eval/reports/kgctl*.json` were not overwritten.

## Open Payments privacy limits (DECISIONS D24, documented, unchanged)

No personal column is kept (D4); the recipient / PI name columns are read in memory only, to redact names from
study and product names. Known limits, recorded in `sources/open_payments/DECISIONS.md` D24 and
`eval/reports/open_payments_hardening.md` §12–§14:

1. A single surname of a person who is listed on **no** device row can remain in a study name: about 26–34 payments
   (estimate).
2. A 2-letter surname glued into a code on a row that lists no people: 1 payment.
3. The payer-name exemption limits of hardening §13.
4. A name after a label that is itself a redaction tag (`[investigator]: <name>`) is not read as a role label.
5. Over-redaction left: 51 payments across 4 words (a catheter eponym, a wire eponym, an acronym in protocol codes,
   a specimen term) show `[PI]` where no person is named.

The integration suite does not re-test redaction; it checks keys, counts and links. The audit's open_payments
privacy scan is the check for these (result below).

## Independent audit against the live sources (finished 2026-12-11T04:02Z)

`python -I eval/audit/run_audit.py --all` with a private, empty cache: every comparison fetched live (CMS Open
Payments API, AccessGUDID, NVD API 2.0, CISA KEV, cisagov/CSAF, a fresh Health Canada extract). Builds: the final
builds above (privacy scan on open_payments 20261210T223408Z). Raw output on the VM:
`final-20261211T011001Z/independent_audit.{md,json}` and `audit-work/results/`.

The generated `independent_audit.md` opens with the curated summary and defect list in `eval/audit/findings.json`,
written for the 2026-12-08 builds; the run does not regenerate that text. It is not used here, and
`eval/reports/independent_audit.*` on main is not overwritten. The numbers below are from this run's tables.

| check | matched | below 100%, explained |
|---|---|---|
| Open Payments vs live CMS (300 payments, 27 fields) | 7,410 / 7,478 | `teaching_hospital_id` 0/63: the graph keeps **every** CMS id of the hospital (D25, e.g. `11263\|12648\|14002\|14104\|15626`); the live id is in that list for **63 of 63**. The audit compares one value and labels it with its pre-D25 note: comparison artefact. `study_name` 292/297: all 5 differences are D24 redactions (`BWH_[PI]_DE_Clinical_CT`, `… / [investigator]`): redaction working. |
| Open Payments completeness (100 live rows → graph) | 100 / 100 | – |
| Open Payments → GUDID (FRINK + live AccessGUDID) | 1,280 / 1,282 | 2 DIs whose product codes changed in GUDID after the FRINK snapshot |
| device_cyber CVEs vs NVD + KEV (all 532) | 3,736 / 3,736 | – |
| device_cyber advisories vs CSAF (all 193, pinned commit and HEAD) | 5,778 / 5,790 | 10: ICSMA-26-335-01 / -02 were updated by CISA on 2026-12-10 ("Update A") after the build's pinned commit; the pinned commit matches. 2: ICSMA-20-343-01 lists 'Discovery XR656+', the graph names that product 'Discovery XR656 Plus' (same GE model; the slug-collision fix in `device_cyber_hardening.md` §2); the audit's note is the pre-fix text. |
| hc_incidents vs fresh extract (300 incidents, 31 fields) | 10,215 / 10,215 | – |
| hc_incidents whole-table aggregates (327,430 incidents) | 205 / 205 | – |
| Hub exports `category_year.csv` vs SPARQL (every row) | 50,014 / 50,014 | – |
| Published numbers vs graph (32 numbers + 18 benchmark gold queries) | 46 / 50 | **corrected in this PR** (checked on the final builds: 586 cyber products, 119,746 cyber instance triples, 838 OP product codes, 7,186 hc class-0 incident-devices; text that describes an earlier build keeps its number and now also gives the final one): stale docs: device_cyber `EDA.md:28` "616 canonical products" (graph 586), `docs/TEST_REPORT.md` "119,853 triples" (graph 119,746 instance triples); `open_payments/eda/EDA.md:115` "837 product codes" (graph 838); hc `DECISIONS.md:16` 7,211 class-0 raw rows = 7,186 incident-devices (25 repeated pairs; nuance) |

**Open Payments privacy scan** (all 18,769,926 lines of 20261210T223408Z against the recipient / PI values of all
449,559 raw device rows, in memory): NPI **0**, full name **0**, street address **0**. As documented in
`open_payments_hardening.md` §12–§14: 109 CMS record ids that pass the NPI check digit (provenance) and 614
non-covered entity (organisation) names (kept by design).

