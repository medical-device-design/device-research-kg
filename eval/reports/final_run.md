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
| kgctl (`scripts/kgctl_check.sh all`, gate L2) | device_cyber **L2**; open_payments, hc_incidents, crm_performance, hub **L1** (L1 0 errors everywhere) (rc 1) | 28.1 min |
| pytest (offline) | **742 passed**, 9 skipped, 1 xfailed, 0 failed | 19.1 min |
| pytest `-m vm` | 1 passed | 14 s |
| pytest `-m network` | 1 passed | 1 s |
| independent audit vs live sources (`run_audit.py --all`, empty cache) | **running** at the time of this report (started 02:14Z); result added when it ends | |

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

### Integration: the 7 failures (all upstream defects found earlier, none a suite fault)

| check | defect | owner |
|---|---|---|
| `C9.hub_vs_raw.device_cyber`, `C9.hub_vs_export.device_cyber` | hub writes **0** where the source has no value: `cyber_max_cvss` and `cyber_share_cves_vendor_fix` in 904 of 1,045 cells (e.g. BRY 2016). Totals agree; blank ≠ 0 | hub |
| `C9.hub_vs_export.hc_incidents` | same blank → 0 for `ca_top_problem_l1_1..3` (36,874 / 39,238 / 40,930 of 44,776 rows); every count column total equal | hub |
| `A4.provenance.hub` | the hub's `core:sourceDataset` is one string literal ("medical-device-kg on FRINK …; hc_incidents run …"), not a dataset IRI | hub |
| `A4.provenance.hc_incidents` | `…/hc-device-incidents-kg/id/licence/health-canada-mdi-terms-of-use` (dct:LicenseDocument) has no `core:sourceDataset` | hc_incidents |
| `A3.shared_property_datatypes` | `core:sourceDataset` is an IRI everywhere except the hub literal above (`core:retrievedAt` is now `xsd:date` in every source) | hub |
| `A3.predicate_datatypes` | 4 predicates mix term kinds (`dct:license` IRI vs string in crm / hub; `skos:prefLabel` / `skos:definition` plain string in hc vs `@en` in crm; `core:sourceDataset` above) and 4 hub predicates mix `xsd:decimal` with `xsd:integer` (`opAmountUsd`, `cyberMaxCvss`, `cyberShareCvesVendorFix`, `crmUsMalfunctionsPer1000Registered`) | hub, hc_incidents, crm_performance |

Warnings: `rel:` (device-reliability-kg) not in `common.iri.PREFIXES`; device_cyber's description nodes are
several per-feed datasets; FRINK states 47 GUDID identifier → device links in one direction only (owner: the
existing FRINK medical-device-kg; the suite follows both directions).

### kgctl L2 errors (as built)

open_payments `L2-COREIDS` 4 errors (28,742 in the first build); hc_incidents, crm_performance and hub
`L2-METADATA` 1 error each, the same class main's `eval/reports/kgctl.md` records, where `kgctl conform` brings
crm_performance and the hub to L2. Details: `final-20261211T011001Z/kgctl-reports/kgctl.md` on the VM;
`eval/reports/kgctl*.json` in the repo were not overwritten by this run.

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
privacy scan (part of the running audit) is the check for these.
