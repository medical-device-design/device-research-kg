# sources/hc_incidents/

Owner: Session 3 — Canadian incidents (see docs/PLAN.md §11). Contract: ../README.md.

Builds the **Health Canada Medical Device Incident (MDI) extract** into RDF under
`https://bmedesign.org/hc-device-incidents-kg/`, and links Health Canada preferred-name codes to FDA
product codes in the FRINK medical-device KG.

> **Local only.** The publisher's terms ask only that the data be "appropriately referenced", but the team
> has not cleared redistribution. Do not upload this graph to FRINK or lakeFS. `void.ttl` carries the
> attribution and interpretation caveats; it is not CC0. It is written in the family form by `common/void.py`
> (title, `owl:versionInfo`, `dcterms:issued`), so kgctl L2-METADATA reports only the licence, which is a PI
> decision (DECISIONS D20, D26). Never use a `kgctl conform` copy of this graph: conform rewrites the licence to CC0.
> kgctl on build 20261210T041134Z (seeded sample of 255,567 triples): L1 passes; at L2 the only finding is
> L2-METADATA "licence is not CC0" (`eval/reports/kgctl_hc_incidents.json`).

## Run it

On the VM (data lives in `$DRKG_ROOT/hc_incidents/{raw,out,runs,eda}/<run-id>/`):

```bash
scripts/run.sh hc_incidents full
scripts/run.sh hc_incidents update
scripts/run.sh hc_incidents full --no-load
```

`update` sends a HEAD request first, and exits with "nothing new" (exit 3 from `fetch.py`) when Last-Modified and ETag match the stored cursor,
or when the downloaded zip has the same sha256 and extract-folder date. Health Canada republishes the whole
extract each time, so an update is a full rebuild.

Steps, one script each (all take the standard flags from `common_args.py`):

| Step | Script | Writes |
|---|---|---|
| fetch | `fetch.py` | `raw/<run>/extract.zip`, `extract/*.dsv` (read-only), `frink/product_codes.tsv` (snapshot of FRINK FDA codes), `fetch_info.json`, pending cursor |
| EDA refresh (non-fatal) | `eda/run_eda.py` | `eda/<run>/eda.json`, figures, `pref_code_match.csv` |
| transform | `transform.py` | `out/<run>/*.nt`, `ontology.ttl`, `void.ttl`, `pref_code_links.csv`, `category_year.csv`, `incidents.csv`, `device_fault_label_mapping.csv`, `transform_stats.json` |
| validate | `validate.py` | `runs/<run>/validation.json`, `competency_results.json` (ladder steps 1–4 and 6; step 5 is FRINK-side and skipped) |

The validator loads the N-Triples into a throw-away TDB2 store (`runs/<run>/tdb_validate`, JVM capped by
`DRKG_JVM_ARGS`, default `-Xmx4g`), then deletes it. Jena tools come from `scripts/env.sh`.

Manual pieces:

```bash
python -m sources.hc_incidents.eda.eda --extract <raw>/extract --fda-codes <raw>/frink/product_codes.tsv --out <dir>
python eval/review/hc_incidents_sheet.py --extract <raw>/extract --links <out>/pref_code_links.csv
python eval/review/hc_incidents_score.py --sheet eval/review/hc_incidents.csv --key eval/review/hc_incidents_key.csv
pytest tests/hc_incidents
```

## Hardening checks (`checks/`)

Results and limits: `eval/reports/hc_incidents_hardening.md`. Each check reads the raw files with
`checks/rawread.py`, a standard-library reader that shares no code with `extract.py` or `transform.py`.

| Check | Where it runs | Command |
|---|---|---|
| Record-level trace: 200 seeded, stratified incidents, field by field | `validate.py` step 3; CLI against :3040 | `python -m sources.hc_incidents.checks.trace --extract <raw>/extract --endpoint http://localhost:3040/hc_incidents/sparql` |
| `category_year.csv` exact recount, zero-vs-absent, flags | `validate.py` step 3; CLI | `python -m sources.hc_incidents.checks.recount --extract <raw>/extract --out-dir <out>` |
| Determinism: two transforms with different `PYTHONHASHSEED` give the same sorted N-Triples hash | CI (fixture); CLI at full scale | `flock $DRKG_ROOT/heavy.lock python -m sources.hc_incidents.checks.determinism --extract <raw>/extract --fda <raw>/frink/product_codes.tsv --work <dir>` |
| Update path through `run.sh` (unchanged, same bytes, changed, corrupted, truncated) | CI (fixture); `vm-corrupted` at full scale | `python -m sources.hc_incidents.checks.update_path vm-corrupted --extract ... --fda ... --cursor ... --work <dir>` |
| Validator mutation suite (48 defect kinds) | CI | `pytest tests/hc_incidents/test_hardening.py` |
| Device-fault label: mapping covers every conclusion code; graph, `incidents.csv` and `category_year.csv` equal a separate SQL implementation on the raw files; graph-internal re-derivation | `validate.py` step 3; CLI | `python -m sources.hc_incidents.checks.fault_sql --extract <raw>/extract [--mapping <csv>]` |
| Raw side of the reconciliation, recounted at validation time | `validate.py` step 3 | `checks/rawcounts.py` (library) |
| Competency snapshot: every answer must equal `queries/expected.json` on the snapshot's extract | `validate.py` step 6 | refresh after review: `python -m sources.hc_incidents.checks.snapshot --run-dir <runs/ID> --extract <raw/ID>/extract` |

A skipped riot, FRINK-now or competency check **fails** validation unless it is named in
`HC_ALLOW_SKIP` (for example `HC_ALLOW_SKIP=frink_now` when FRINK is down); allowed skips are recorded in
`validation.json`.

`checks/runs.py` picks the latest run by run id or the `latest` link, so hand-made folders such as
`runs/devtest` (now moved to `hc_incidents/dev/`) are never taken for the newest run.

## What is in the graph

The design is described in `DECISIONS.md`, and `ontology.ttl` holds every class and property.

- `hci:Incident`: receipt, awareness and incident dates; incident type; hazard severity; region of occurrence;
  recall and batch flags. Coded problems hang directly off the incident (`hci:deviceProblem`,
  `hci:healthEffect`, `hci:investigationConclusion`, and so on).
- `hci:IncidentDevice`: one per (incident, device). It holds the trade name, the preferred-name code and the
  risk class recorded for that report.
- `hci:IncidentCompanyRole`: one per (incident, company). Roles are merged into one node, and `hci:manufacturer`
  is a shortcut property.
- `hci:ImdrfCode` (also `skos:Concept`): the Health Canada code table. IMDRF codes form a hierarchy
  (`skos:broader`), and retired codes point to their replacement. Codes that are missing from the table get
  stub concepts.
- `hci:PreferredNameCode` → `hci:ProductCodeLink` → FDA product code (`common.iri.ref_product_code`, `.../medical-device-kg/id/product-code/<code>`):
  each link carries a match score (`hci:matchScore`, 0-1; called `hci:confidence` before 2026-12-09, renamed
  because kgctl reads a local `confidence` as `core:confidence`, which is high/medium/low), the evidence and
  `hci:linkStatus` (Accepted or Rejected). Only Accepted links have a match score ≥ 0.6. The graph never uses
  `owl:sameAs`.
- `out/<run>/category_year.csv`: one row per linked FDA product code × year, giving incidents, deaths,
  injuries, recall-linked reports, investigation-conclusion mix and incidents per device-fault label
  (`fault_*`), with zero-filled years. The hub shows it (`ca_*` columns).
- Device-fault label (DECISIONS D25): see the next section. `out/<run>/incidents.csv` has one row per incident
  with `device_fault_label`, `device_fault_reason` and the deciding codes.

## Device-fault label ("did the device fail?")

Every incident has exactly one `hci:deviceFaultLabel`: `device_caused`, `falsified_device` (IMDRF D13, a
counterfeit, kept separate), `not_device_caused`, `known_inherent_risk` (IMDRF D12, kept separate) or
`unknown`, with `hci:deviceFaultReason` and
`hci:deviceFaultBasis` (the conclusion code(s) that decided it). It is derived from the investigation
conclusion codes (IMDRF Annex D) by `mappings/device_fault_label.csv` (all 46 conclusion codes in Health
Canada's code table; 44 of them have an NCI Thesaurus concept and FDA definition, retired D1401/D1402 and
the legacy term 5005 have none) and a precedence rule
(`device_caused` > `falsified_device` > `known_inherent_risk` > `not_device_caused` > `unknown`); incidents without a conclusion code
are `unknown` with reason `no_conclusion`. The raw codes stay in the graph unchanged.

**Honesty note.** The label reflects the manufacturer's or Health Canada's investigation conclusion, not
ground truth. Investigations are done by the manufacturer for most reports, are often not completed, and the
coding is limited by the terminology. Do not read `not_device_caused` as "the device is safe" or
`device_caused` as a confirmed defect rate: these are reports (see the caveats below), and most incidents
have no usable conclusion. Each mapping row was checked against the FDA/IMDRF definition of its code: the
mapping file carries the NCI Thesaurus concept (e.g. D14 = C91894, C1902 = C206572) and the FDA definition
verbatim, fetched from the NCI EVS REST API (NCIt concepts with an `IMDRF:<code>` cross-reference) on
2026-12-09; 44 of 46 codes are in NCIt (retired D1401/D1402 and the legacy term 5005 are not). Two rows
are arguable and stay as they are: D1102 use error and D1108 reasonably foreseeable misuse are
`not_device_caused`, following the IMDRF hierarchy (both sit under D11 "cause traced to user"), but both can
stem from device design: misuse that is *reasonably foreseeable* is arguably something the design should
prevent. Read `not_device_caused` with reason `user` with that in mind (DECISIONS D25). `end_of_life`
(D1105, wear-out) is `device_caused`; filter on the reason to leave it out.

**D13 "Falsified Device"** (NCIt C139475: "Devices that deliberately and/or fraudulently misrepresent
their identity, composition or source") is a counterfeit, so it is neither a fault of the manufacturer the
report names nor an exoneration. It has its own label `falsified_device`, ranked just below
`device_caused` (DECISIONS D27; a blind review found 3 of 4 D13 records saying the device was not made by
the reporting manufacturer). 9 incidents carry D13: 8 are `falsified_device`, 1 has a `device_caused` code
as well. D06 environment ("exposure to environmental conditions outside the expected range") and D08
training ("inadequate training") are `not_device_caused`, as their NCIt definitions say.

**D14 "No Problem Detected"** means, per its FDA definition, "Either it was not confirmed that there was a
problem with the device, or it was confirmed that there was no problem with the device". It is therefore
`not_device_caused` only together with the finding C1902 "Device Problem Excluded"; with C1901, with only
C19 "No Device Problem Found" (not reproduced) or with no finding it is `unknown`, reason
`no_problem_confirmed_or_not_reproduced`. Only 5 of the 11,842 incidents with D14 carry C1902 (9,665 carry
C19 alone). D14 with D15 or D16 is `unknown` unless another code decides (2,580 of 2,937 such incidents).

Label distribution (extract of 2026-07-31, build 20261210T041134Z, commit f0d08a4, loaded into :3040; details in
`eval/reports/hc_incidents_device_fault.md`):

| Label | Incidents | Share of all 327,430 | Share of the 190,514 with a conclusion code |
|---|---:|---:|---:|
| `device_caused` | 40,049 | 12.2% | 21.0% |
| `falsified_device` (D13) | 8 | <0.01% | <0.01% |
| `known_inherent_risk` | 14,697 | 4.5% | 7.7% |
| `not_device_caused` | 13,635 | 4.2% | 7.2% |
| `unknown` | 259,041 | **79.1%** | **64.1%** (122,125) |
| of which `no_conclusion` | 136,916 | 41.8% | – |
| of which `cause_not_established` (D15) | 109,045 | 33.3% | 57.2% |
| of which `conclusion_pending` (D16) | 11,327 | 3.5% | 5.9% |
| of which `no_problem_confirmed_or_not_reproduced` (D14 without C1902) | 10,830 | 3.3% | 5.7% |
| **definite label** (`device_caused` + `not_device_caused`) | **53,684** | 16.4% | 28.2% |

**Four in five incidents are `unknown`**: 42% have no conclusion code at all and most of the rest say the
cause was not established. What a model can be trained on is the **53,692 incidents with a definite
label** (40,049 `device_caused`, 13,635 `not_device_caused`; 302 of the former are `end_of_life`); keep
`known_inherent_risk` and `falsified_device` apart. Reasons (an incident can have several): design 16,200, component 13,847,
manufacturing 6,944 (device caused); user 8,938 (not device caused). 30,015 incidents have several
conclusion codes and so go through the precedence rule.

Effect of the D14 rule and the D1105 / D21 changes (same extract; before = first mapping, as in the first
build of this label, 20261209T115647Z; "after" is before the D13 change, which then moved 8 incidents from
`device_caused` 40,057 to `falsified_device`, definite 53,692 → 53,684):

| Label | Before | After | Change |
|---|---:|---:|---:|
| `device_caused` | 39,774 | 40,057 | +283 (272 from `not_device_caused`: D1105 end of life; 9 from `known_inherent_risk`; 2 from `unknown`: D21) |
| `known_inherent_risk` | 14,706 | 14,697 | −9 |
| `not_device_caused` | 24,737 | 13,635 | −11,102 (10,830 to `unknown`: D14 without C1902) |
| `unknown` | 248,213 (75.8%; 58.4% of those with a conclusion) | 259,041 (79.1%; 64.1%) | +10,828 |
| definite (`device_caused` + `not_device_caused`) | 64,511 | 53,692 | −10,819 |

A second implementation (`checks/fault_sql.py`, SQL over the raw files with the standard-library reader,
written separately from `fault.py`) agrees with the pipeline on **all 327,430 incidents** (label, reason and basis; 0 differences), and so
do `incidents.csv` and a re-derivation from the graph's own conclusion and finding codes. Validation
requires that agreement on every incident. 60 incidents are in `eval/review/hc_device_fault.csv` for human
review, 20 of them targeted at the contested rows and D14 (see `eval/review/hc_device_fault_README.md`).

Example SPARQL queries are in `queries/` (q01–q22). q17 crosses into FRINK, so the local validator skips it.

## Caveats for anyone querying it

- **Under-reporting and duplicates.** These are reports, not incidence rates. About 40k incidents look like
  near-duplicates, and they are kept as published (see `eda/EDA.md`).
- **The May 2025 regime break.** Monthly receipts drop about threefold from May 2025. That is a reporting change,
  not a safety signal. `category_year.csv` flags it (`regime_break`).
- **Coding systems changed.** IMDRF coding covers more than 90% of reports only from 2018. Earlier years use
  legacy codes, which are mapped where Health Canada gives a replacement.
- **Product-code links are inferred.** The method checks that the code suffix matches and that the names
  agree. The code's first two digits give an FDA review panel, which is checked against the FDA specialty.
  Codes in Health Canada's own letter range (Q–Z, ZZZ) are never linked. On a hand-check of 70 links, 70 were
  correct; `eval/review/hc_incidents.csv` holds a 150-item blind review sheet.
- **Missing data stays missing.** Blank severities, invalid dates and risk class 0 are left out of the graph
  rather than guessed; `transform_stats.json` counts them.
- **No narrative text, licence numbers or personal data** are in the extract we use or in the graph.
