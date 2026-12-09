# sources/open_payments/ — CMS Open Payments research payments that name a device

Owner: Session 2 (see docs/PLAN.md §11). Contract: [../README.md](../README.md).
Graph shortname (provisional): `open-payments-kg` — vocabulary `https://bmedesign.org/open-payments-kg/ns/`
(`op:`), instances `/id/`. Data licence: CMS Open Payments is US-government public data (CC0 in `void.ttl`).

## What it answers
"How much industry research money went to devices in FDA product code X, per year? Which devices,
manufacturers, teaching hospitals and registered trials? Which of those trials have papers?" —
PY2021 onward, linked by **exact identifiers** to the existing graphs:

```
op:ResearchPayment ──op:mentionsDevice──> op:DeviceMention ──op:udiIdentifier──> ex:UDIIdentifier (FRINK, exact DI)
   │  amountUSD, programYear, paymentDate,        │ reportedPDI, pdiStatus, productName, productCategory
   │  preclinicalResearch, formOfPayment          └──op:ofProduct──> op:Product <──op:linkSubject── op:ProductCodeLink
   ├─op:paidBy──> op:Manufacturer (core:Organization)                     (method gudid-di-exact, confidence, evidence)
   ├─op:teachingHospital──> op:TeachingHospital (core:Organization)          └─op:linkObject──> FDA product code (medical-device-kg)
   └─op:forStudy──> op:Study ──op:clinicalTrialsStudy──> clinical-trials-kg study (exact NCT)
                        └── <─op:linkSubject── op:PublicationLink ──op:linkObject──> pubmed-kg publication (registered reference)
```

No personal data: recipients and principal investigators are never read (column allow-list
`records.KEEP_COLUMNS`), only the recipient *category* is kept.

## Files
| File | Job |
|---|---|
| `fetch.py` | CMS metastore → research CSV per program year (≥2021) + manufacturer / teaching-hospital profiles. `update` re-downloads only years whose CMS `modified` date changed (exit 3 if none). |
| `records.py` | Pure parsing rules (column allow-list, PDI classification, NCT, keys, D24 name redaction). |
| `resolve.py` | Exact lookups: PDI → GUDID on FRINK (≤150 per query, 2.5 s apart, cached 7 days); NCT → clinical-trials-kg (:3032). |
| `transform.py` | Stream CSVs → stage device rows (cached per file sha256) → N-Triples (`payments-*.nt`, `entities-*.nt`) + `ontology.ttl` + `void.ttl`; writes `raw_stats.json`. |
| `category_year.py` | Hub export: FDA product code × program year (`payments`, `amount_usd`, `studies`, `manufacturers`, zeros included) → `out/<run>/category_year.csv`. Called by `transform.py`; can run alone for an existing run. |
| `validate.py` | Ladder steps 0–4 + 6 on a temporary TDB2 of the exact output (see below). |
| `raw_scan.py` | Validation's raw side: one stdlib-`csv` pass (no `records.py`) for per-year totals, PDI statuses, entity sets and, in memory only, personal values. |
| `privacy_scan.py` | Whole-graph personal-data scan (validate step 4): raw NPI tokens, full names and street addresses in any literal; each payment's own people in its study / product text. |
| `record_trace.py` | Record-level trace (validate step 3, or standalone against :3040): 2,000 seeded raw rows read with the `csv` module, every kept field compared via SPARQL, personal values looked up as literals. |
| `OpQueryServer.java` | One JVM answering all of validate's SPARQL over the temp TDB2 (falls back to `tdb2.tdbquery` per query without a JDK). |
| `determinism_check.py` | Full-scale determinism: re-transform a run's raw input from scratch, compare file bytes + sorted N-Triples. |
| `update_drill.py` | VM drills of the update path: `nothing_new`, `one_year` (rolled-back cursor), `raw_changed` (a year changed upstream: the gate recomputes its expected values and passes; run without loading), `corrupt` (truncated year). |
| `ontology.ttl`, `shapes.ttl`, `iri.py` | Vocabulary, SHACL shapes, IRI minting (via `common.iri`). |
| `queries/*.rq`, `queries/expected.json` | 20 competency questions; `expected.json` holds `min_rows` floors only. Exact first-row values are computed from each run's own raw CSVs by `queries/expected_from_raw.py` and recorded in `validation.json` → `competency_expected_from_raw`. |
| `eda/` | `eda_scan.py`, `resolve_frink.py`, `nct_overlap.py`, `eda_charts.py`, **[EDA.md](eda/EDA.md)**, charts. |
| [DECISIONS.md](DECISIONS.md) | Every keep/drop/clean decision tied to an EDA finding. |
| `../../eval/review/make_open_payments_sheet.py`, `score_open_payments.py` | Human spot-check (50 seeded payments) and its scorer. |

## Run (VM)
```bash
scripts/run.sh open_payments full       # ≈ 4.6 GB download + stage + transform + validate + load :3040
scripts/run.sh open_payments update     # only changed program years; exit 0 "nothing new" if none
python eval/review/make_open_payments_sheet.py   # after a load: 50-payment review sheet
```

## Validation (what `validate.py` checks)
Gate: every check below is required; a required check that cannot run **fails** (only a first build's
previous-run comparisons, the manual step 5 and the federated q17 may skip, D27).

0. **Columns**: no personal column kept; the name columns read for redaction are only name parts (D24).
1. **Format**: `riot --validate` on every output file; vocabulary check, plus an explicit term list against
   the rdflib-parsed ontology; SHACL (pyshacl) on a seeded sample of 1,500 payments plus every entity node,
   and the key required properties on the **whole** graph (guard); the output must bulk-load into TDB2.
2. **Identifiers**: GTIN-14 check digits, NCT and product-code format (format sanity only); payment dates in
   their program year except the one listed CMS error.
3. **Reconciliation** against `raw_scan.py` (stdlib `csv`, no transform code): per program year rows,
   device mentions and dollars (to the cent) == SPARQL; device rows == the **CMS API's live count**; every
   device-type value known; manufacturers, CCNs, every (CCN, CMS hospital id) pair, NCT studies and DIs
   recounted; every mention's PDI status, multi-device payments and product-less mentions; the
   **record-level trace** (2,000 seeded raw rows, field by field, redaction-aware); ±10% truncation guard.
4. **Connections**: PDI→GUDID by SPARQL (≥98% of distinct DIs, ≥99.8% of usable mentions); every
   `op:udiIdentifier` re-checked on FRINK and every `op:ProductCodeLink` re-derived from FRINK over every
   device record of the DI; ≥70% of payments reach a product code; NCT→clinical-trials-kg ≥93% with every
   NCT actually checked; publication links ≥98% of the last good run; `category_year.csv` == SPARQL on
   **every row and column**; guard queries that must return 0; the **whole-graph personal-data scan** (no
   raw NPI token, recipient / PI full name or street address in any literal), the **own-row name check**
   (no study / product text names its own payment's recipient or PIs), the **own-row surname check**
   (no study name keeps a surname of its own payment's recipient or PIs, company words excepted; D24
   `[PI]`) and the **pair check** (no `[PI]` study name has a twin that still shows a surname the tag
   removed, D24 (b)), the **any-surname check** (no study name keeps a word that is the surname of any
   recipient / PI listed on a device row, written like a name, stop words aside; D24 (c)) and the
   **study-merge check** (no name-keyed study node holds payments whose original study names differ
   beyond case, spacing or punctuation; D28). A run with the drill-only `OP_CMS_LIVE_OVERRIDE` fails step 0 unless it is a
   no-load run, and `run.sh` never loads a `validation.json` that carries a `drill_override`.
6. **Competency queries** (gating) with expected first-row values computed from **this run's** raw CSVs
   (`queries/expected_from_raw.py`), so a CMS refresh does not fail on stale numbers.

Passing tells us the graph is a faithful, well-formed, privacy-safe copy of the CMS device research rows
with correct exact links. It does **not** tell us that manufacturers reported correctly, how a multi-device
payment's money is split, or anything causal about devices — see `validation.json` → `does_not_tell_us`.

How we know the validator itself works (42 injected defects it must fail on, determinism, update-path
drills): [eval/reports/open_payments_hardening.md](../../eval/reports/open_payments_hardening.md).
