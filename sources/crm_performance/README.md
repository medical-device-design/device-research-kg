# sources/crm_performance/ — Abbott CRM Product Performance Reports

Graph: `device-reliability-kg` (provisional shortname), :3040 dataset `crm_performance`. Contract:
[../README.md](../README.md). Exploratory analysis: [eda/EDA.md](eda/EDA.md); every choice:
[DECISIONS.md](DECISIONS.md).

**What it answers:** for each Abbott (formerly St. Jude Medical) pacemaker, ICD, CRT device, implantable
cardiac monitor and lead in the manufacturer's Cardiac Rhythm Management Product Performance Report: how many
were registered and are still active in the US, how many malfunctions of each kind were confirmed (with or
without compromised therapy; US and worldwide), what the survival curve looks like (with standard error and
effective sample size), what longevity is estimated, which models are under an advisory — edition by edition
from 2017 Second Edition to 2026 First Edition — and, through link nodes, which GUDID device records and FDA
product codes each model corresponds to (so it joins the FDA graph on FRINK, including MAUDE statistics).

## Licence and what we publish
The report is **© Abbott, All Rights Reserved**. We publish **facts only** (numbers, model numbers, dates,
category names), each cited to its edition and page (`core:sourceUrl` = PDF URL + `#page=N`,
`rel:sourcePage`, `rel:printedPage`). No report text, figures or PDFs are reproduced; the PDFs are never
committed or redistributed (they stay in the VM raw directory). The test fixture is **synthetic**
(`tests/crm_performance/make_fixtures.py`, D22): the page layout of seven report pages with made-up model
numbers, family names and values, no report text. Category definitions are in our own words. Stated in
[void.ttl](void.ttl).

## How raw content becomes usable information (advisor feedback item 2)
1. **fetch.py** — the index page lists every edition (41: 2006-1 … 2026-1); each PDF is downloaded with
   `common.http` (polite interval, retries), checked to be a complete PDF (refused otherwise) and hashed.
   Cursor = edition URL + sha256. `update` downloads only new or changed editions and exits 3 if nothing
   changed. Then **render.py** turns each in-scope PDF into pdfplumber words with coordinates and
   `pdftotext -layout` text (worker processes; the PDF is only read), and **linking.py** looks up FRINK
   (VALUES batches of 150) and AccessGUDID (cross-check) for every model number.
2. **eda/run_eda.py** — per-edition pages, detail pages, models, tables, rows, blanks, footnotes, layout
   markers → `eda_summary.json`.
3. **Two independent extractions** — method A `extract_plumber.py` (geometry) and method B
   `extract_layout.py` (text + regex; never imports A). **agreement.py** compares every cell; disagreements
   are settled only in `adjudications.csv` (D2).
4. **corrections.py / assemble.py** — two misprinted row labels corrected with evidence; cells become facts
   per edition × model group × population (D4, D5); **consistency.py** checks them (D14).
5. **transform.py** — facts → N-Triples (`common.iri`, `common.rdfio`: typed literals, no float, provenance on
   every node), link nodes, `category_year.csv`, `ml_features.csv` + dictionary, extraction artefacts.
6. **validate.py** — ladder steps 0–6 → `validation.json`; `cq.py` holds the 19 competency questions.

## Graph model (`rel:` = `https://bmedesign.org/device-reliability-kg/ns/`)
```
ReportEdition (editionKey, editionYear, isLastEditionOfYear, pdfSha256)
DeviceModel (modelNumber, manufacturerName, familyName, deviceType -> DeviceType, usApprovalMonth, insulation,
             fixation, polarity, steroidEluting, maxDeliveredEnergyJoules, chamberConfiguration, first/lastEdition)
PerformanceObservation --inEdition--> ReportEdition ; --observedModel--> DeviceModel (1..n: a group row)
   population (all | advisory | non_advisory), registeredUsImplants, estimatedActiveUsImplants, worldwideSales,
   normalBatteryDepletion, estimatedLongevityYears, numberOfUsAdvisories, percentReturnedUs/Worldwide, ...
MalfunctionCount --ofObservation--> PerformanceObservation ; --failureMode--> FailureMode (SKOS)
   scope (us|worldwide), therapyImpact (with_/without_compromised_therapy|not_split), quantity (xsd:integer),
   ratePercent | rateBelowPercent (xsd:decimal), rateAsPrinted, reportStatus (reported|not_reported|...)
ClinicalObservationCount (lead acute/chronic: phase, clinicalCategory, quantity, ratePercent)
SurvivalPoint (survivalBasis, estimateSource, monthsAfterImplant, survivalPercent, standardErrorPercent, sampleSize)
LongevityEstimate (pacingCondition, longevityYears)
FailureMode --skos:broadMatch--> HarmonisedClass ; --skos:broader--> FailureMode (lead sub-categories)
LinkAssertion: linkSubject DeviceModel -> linkObject FRINK UDI device record | FDA product code,
   linkType, method, confidence, evidence, reviewStatus, targetDeviceIdentifier, targetLabeler, viaDeviceRecord
AttributeCitation --ofObservation--> PerformanceObservation ; citedProperty (an attribute printed on another page)
every printed fact: rel:sourcePage, rel:printedPage, rel:sourceTable, core:sourceUrl (#page=N)
```
Classes/properties: [ontology.ttl](ontology.ttl); constraints: [shapes.ttl](shapes.ttl); IRIs: [iri.py](iri.py).

## Outputs (`out/<run-id>/`)
| File | What |
|---|---|
| `crm_performance-0000N.nt`, `ontology.ttl`, `void.ttl` | the graph (loaded into :3040 `crm_performance`) |
| `category_year.csv` | FDA product code × edition year (last edition of the year): models, observations, registered / active US implants, US malfunctions (+ with compromised therapy), per 1,000 registered, models with an advisory population. Hub contract ([hub/README](../../hub/category_year/README.md)); cumulative since approval, Abbott models only, do not sum across codes (D16) |
| `ml_features.csv` + `ml_features.dictionary.csv` | one row per model per edition; column roles identifier / feature (default inputs) / outcome_adjacent / outcome / label / quality: `label_check_printings` = 1 flags rows whose label counts are printed differently on the detail page and in a summary table (D17) |
| `links.csv`, `unresolved_models.csv` | model → GUDID records with method / evidence; unresolved models with the reason |
| `extraction/` | `cells_a/b.csv.gz` (each method), `cells.csv.gz` (merged, decided), `agreement.json`, `consistency.json`, `conflicts.csv`, `assembly_anomalies.csv`, `pages.csv` (not loaded) |

## Run
```bash
# VM, own venv with the crm extra (pdfplumber) + poppler-utils; heavy steps under the shared lock
DRKG_PYTHON=<venv>/bin/python flock /srv/medical-device-kg/work/device-research-kg/heavy.lock scripts/run.sh crm_performance full
scripts/run.sh crm_performance update            # exit 3 when no edition is new or changed
python sources/crm_performance/cq.py --out-dir <out> --raw-dir <raw> --endpoint http://localhost:3040/crm_performance/sparql --network
python eval/review/crm_performance_review.py make --out-dir <out> --raw-dir <raw>   # review sheet + blind key (seeded)
python eval/review/crm_performance_review.py score
```
Env: `CRM_RENDER_WORKERS` (3), `CRM_EXTRACT_WORKERS` (3), `CRM_STAGES` (fetch stages, for drills),
`CRM_MAX_EDITION` (ignore later editions; update drill), `CRM_OFFLINE=1` (validate without FRINK).

## Limits (read before using the numbers)
* **Manufacturer self-reporting.** Every number is Abbott's own, from its registry and returned-product
  laboratory. Nothing here is independently verified; we only check that we read it faithfully and that it is
  internally consistent.
* **Undercounting.** Malfunctions are counted when a returned device is confirmed in the lab; devices that are
  not returned (the majority) are not counted. The report itself says underreporting is recognised across the
  industry (2026-1 p7). Rates are lower bounds, not failure probabilities.
* **US-only registration** for registered / active implants and US malfunctions; worldwide tables use sales.
* **500-implant threshold (confirmed):** the report includes only models with at least 500 registered
  implants and reports survival intervals only with an effective sample of at least 200 (2026-1 PDF p8).
  Small or new models are absent, not zero.
* Categories follow the report's definitions (ISO 5841-2:2014(E) / AdvaMed 2009 per the report); our
  harmonised classes are our own grouping (D12). Abbott only: no other manufacturer's report is in this graph.
* Detail page and summary table sometimes print different values for the same fact (365 pairs, each listed
  with its reason in `source_anomalies.csv`; a new one fails validation). Counts and attributes use the
  detail page; survival points are kept for each printing (`rel:estimateSource`) (D5).
* **GUDID product codes are noisy, and `category_year.csv` inherits the noise.** Codes are as the GUDID record
  lists them, and one code spans several of the report's device types: NVZ is on ICD and pacemaker records,
  LWS on defibrillation lead and ICD records, NIK on CRT-D, CRT-P and left-heart lead records, NVY on pacing
  and defibrillation lead records; 5056 (single-chamber pacemaker) carries KRG, the pacing leads 1882TC and
  1948 carry NVY. A product-code row of `category_year.csv` is therefore not one
  device type; group by the report's `device_type` (in `ml_features.csv`) when the type matters.
* GUDID links: 168 links for 123 of 186 models (2 by the printed designation 5157M/S, 5357M/S, D23); older leads and generators (probably discontinued before GUDID listing; not verified one by one) have no
  GUDID record. Links are exact-identifier matches, still `reviewStatus "unreviewed"` until the review sheet is
  scored.

## What validation tells us — and what it does not
See `validation.json` → `interpretation`. In short: passing means the two extractors agree on every cell
(after reasoned adjudication), every printed number is internally consistent or listed as a source anomaly,
per-edition totals recomputed from parser B match the graph, every printed fact in the graph is found in its
row and column on the page it cites (positional trace, D18), the graph is well-formed and conforms to the
shapes, link targets exist on FRINK and the competency questions return independently computed answers. It
does **not** mean the manufacturer's numbers are true, complete or comparable with other manufacturers, that
non-returned devices are counted, or that a link is correct beyond exact identifier matching (or the
report's own printed designation, D23). The human review sheet (step 5) is reported as PENDING until it is filled in.
