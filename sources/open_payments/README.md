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
| `records.py` | Pure parsing rules (column allow-list, PDI classification, NCT, keys). |
| `resolve.py` | Exact lookups: PDI → GUDID on FRINK (≤150 per query, 2.5 s apart, cached 7 days); NCT → clinical-trials-kg (:3032). |
| `transform.py` | Stream CSVs → stage device rows (cached per file sha256) → N-Triples (`payments-*.nt`, `entities-*.nt`) + `ontology.ttl` + `void.ttl`; writes `raw_stats.json`. |
| `category_year.py` | Hub export: FDA product code × program year (`payments`, `amount_usd`, `studies`, `manufacturers`, zeros included) → `out/<run>/category_year.csv`. Called by `transform.py`; can run alone for an existing run. |
| `validate.py` | Ladder steps 0–4 + 6 on a temporary TDB2 of the exact output (see below). |
| `record_trace.py` | Record-level trace (validate step 3, or standalone against :3040): 200 seeded raw rows read with the `csv` module, every kept field compared via SPARQL, personal values looked up as literals. |
| `OpQueryServer.java` | One JVM answering all of validate's SPARQL over the temp TDB2 (falls back to `tdb2.tdbquery` per query without a JDK). |
| `determinism_check.py` | Full-scale determinism: re-transform a run's raw input from scratch, compare file bytes + sorted N-Triples. |
| `update_drill.py` | VM drills of the update path: `nothing_new`, `one_year` (rolled-back cursor), `corrupt` (truncated year). |
| `ontology.ttl`, `shapes.ttl`, `iri.py` | Vocabulary, SHACL shapes, IRI minting (via `common.iri`). |
| `queries/*.rq`, `queries/expected.json` | 20 competency questions; exact expected values come from the independent EDA pass. |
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
1. **Format**: `riot --validate` on every output file; vocabulary check; SHACL (pyshacl) on a seeded sample
   of 1,500 payments plus every entity node; the output must bulk-load into TDB2.
2. **Identifiers**: GTIN-14 check digits of every normalized DI, NCT format, product-code format, dates in
   their program year.
3. **Reconciliation**: per program year rows, device mentions and dollars (to the cent) from an
   **independent** pandas recount of the CMS CSVs == SPARQL on the built graph; entity counts; every
   mention's PDI status, multi-device payments and product-less mentions vs the same recount (PDI rules
   re-implemented in `record_trace.py`); the **record-level trace** (200 seeded raw rows, field by field);
   per-year device rows within ±10% of the last good run (truncation guard, `OP_MAX_YEAR_DELTA`).
4. **Connections**: PDI→GUDID resolution rate (≥95% of distinct usable PDIs required), every
   `op:udiIdentifier` re-checked on FRINK, every `op:ProductCodeLink` re-derived from FRINK (no missing,
   extra or wrong codes), `category_year.csv` totals == SPARQL per code, NCT→trials rate; guard queries that
   must return 0 (e-mails, personal-data predicates, quarantined PDIs used as identifiers, orphan mentions,
   dangling internal links, owl:sameAs, floats, missing provenance, multi-valued payment fields, payments
   sharing a record id, dollars on mentions, UDI ≠ its DI, link code ≠ link object, links from products
   without a UDI, placeholder-named products, mention count ≠ mentions); no individual NPI from the raw
   file appears anywhere in the output.
6. **Competency queries** with expected values.

Passing tells us the graph is a faithful, well-formed, privacy-safe copy of the CMS device research rows
with correct exact links. It does **not** tell us that manufacturers reported correctly, how a multi-device
payment's money is split, or anything causal about devices — see `validation.json` → `does_not_tell_us`.

How we know the validator itself works (31 injected defects it must fail on, determinism, update-path
drills): [eval/reports/open_payments_hardening.md](../../eval/reports/open_payments_hardening.md).
