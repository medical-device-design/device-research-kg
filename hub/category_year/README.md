# Product code × year table (`hub/category_year/`)

One row per **FDA product code** (device category, e.g. `DZI` = endosseous dental implant) per **calendar
year 1976–2026**. It is the organised input for the team's future prediction work (F1–F3: what happens
next to a device category); **no model is trained here**.

Build (VM): `python hub/build.py --mode full` (whole hub) or only the table:
`python -m hub.category_year.build --out-dir <dir> [--raw-dir <dir>] [--from-raw]`.
Outputs in `$DRKG_ROOT/hub/out/<run-id>/` (`hub/latest` points at the last good build):

| File | What |
|---|---|
| `category_year.parquet` / `.csv` | the table (377,043 rows = 7,393 codes × 51 years on 2026-12-08) |
| `product_codes.parquet` / `.csv` | one row per code: name, device class, review panel, specialty, regulation number + title, implant / life-sustaining flags, `has_tplc` |
| `category_year.json` | column dictionary (label, source, meaning, coverage window, coverage flag), inputs + sha256, rows dropped |
| `hub-00001.nt`, `ontology.ttl` | RDF summary loaded into Fuseki :3040 dataset `hub` |
| `../../raw/<run-id>/*.csv` | the raw results of every SPARQL query below (re-assemble offline with `--from-raw`) |

## Zero vs missing (the rule this table is built around)
* **`0` = observed zero**: the source covers this code in this year and recorded nothing.
* **empty / null = not covered**: the year is outside the source's window, or the source does not link this
  product code at all (e.g. Health Canada uses its own codes; only accepted links are covered).
* **empty / null in a covered year = undefined**, only for measures that are not counts: a ratio with no
  denominator, a maximum of nothing, a top-N label when there was nothing to rank
  (`cyber_share_cves_vendor_fix` and `cyber_max_cvss` in a year with no CVEs, `ca_top_problem_l1_1..3` in a
  year with no problem code). The hub keeps the source's blank there: never `0`, and no RDF triple.
  `category_year.json` marks them `"blank_when_covered": true`; a source column gets the mark when its
  export has blanks.
* Every column group has a boolean **`cov_<group>`** column. `hub/build.py` refuses to publish a build where
  a covered count cell is null or an uncovered cell has a value (`validation.json` →
  `zero_vs_missing_consistent`).
* `partial_year` = 2026 (data run to Oct–Dec 2026 depending on the source); never compare it with full years.

## Columns and provenance
Query constants are in [`fda.py`](fda.py); "copy the SPARQL" = that constant. FRINK =
`https://apps.okn.us/medical-device-kg/sparql` (FDA data retrieved 2026-10-10); :3031 = legacy local store.

| Column | Group / flag | Source | Meaning | Window |
|---|---|---|---|---|
| `fda_mdr_reports` | `cov_mdr` | FRINK `ex:MDRStatistic` via `ex:TPLCRecord` (`Q_MDR`) | MDR reports FDA received for the code that year (openFDA device/event aggregated by TPLC). Passive surveillance: **not a failure rate; causation not established**. Sum over all codes 26.1 M (reports can name several codes). | 1992–2026 |
| `fda_mdr_deaths` / `_injuries` / `_malfunctions` / `_other` | `cov_mdr` | same | split by event type | 1992–2026 |
| `fda_510k_decisions` | `cov_k510` | FRINK `ex:K510Record` (`Q_K510`) | 510(k) + De Novo records decided that year (any decision code) | 1976–2026 |
| `fda_denovo_decisions` | `cov_k510` | same | subset with a `DEN…` number | 1976–2026 |
| `fda_pma_originals` / `fda_pma_supplements` | `cov_pma` | FRINK `ex:PMARecord` (`Q_PMA`) | original PMAs vs supplements decided that year | 1976–2026 |
| `fda_recalls` / `fda_recalls_class1` | `cov_recall` | FRINK `ex:RecallRecord` (`Q_RECALL`) | recall records (one per recalled product) by initiation year; Class I subset | 2002–2026 |
| `papers_candidate_strong` / `_weak` | `cov_papers` | :3031 `pmx:ProductCodeCandidate` (`Q_PAPER_CANDIDATES`) | in-vitro PubMed papers (68,845-paper slice only) published that year whose abstract text-matches the code's device name. **Candidate links, not verified.** strong = full name match, weak = partial | publication years present |
| `ca_*` | `cov_ca` | Health Canada MDI extract → `hc_incidents/out/<run>/category_year.csv` (Session 3, DECISIONS D18) | incidents, deaths, injuries, potential death/injury, recall-linked, IMDRF investigation conclusions (design / component / manufacturing / user / known risk), top-3 IMDRF level-1 device problems, `ca_partial_year`, `ca_regime_break` (≥ May 2025 Health Canada stopped receiving malfunction-only reports the old way: **not a safety trend**) | 1998–2026, 1,544 linked codes |
| `op_*` | `cov_op` | CMS Open Payments research payments → `open_payments/out/<run>/category_year.csv` (Session 2) | `op_payments`, `op_amount_usd`, `op_studies`, `op_manufacturers` per code and program year (reported device identifier = GUDID DI → product code, exact only; ~71% of device payments reach a code). Distinct payments per code: **amounts do not add up across codes**, and studies/companies are per year (do not sum them over years) | program years 2021–2025, 837 codes |
| `cyber_*` | `cov_cyber` | CISA ICSMA + NVD → `device_cyber/out/<run>/category_year.csv` (Session 4) | `cyber_advisories`, `cyber_cves`, `cyber_cves_with_vendor_fix` (+ share), `cyber_max_cvss`, `cyber_critical_or_high_cves`, `cyber_known_exploited_cves` per code and advisory year, plus the link behind the code (`cyber_linked_products`, `cyber_link_confidence_max/min`, `cyber_link_methods`, `cyber_link_review_status`). Product → code links are **candidate name matches (match score ≥ 0.50 or accepted; device_cyber D28), unreviewed today**; the pages say so | 2016–2026, 95 codes at the 0.50 cut-off |
| `crm_*` | `cov_crm` | Abbott CRM Product Performance Reports → `crm_performance/out/<run>/category_year.csv` (Session 10) | `crm_edition` (the report edition the year's values come from), `crm_models_reported`, `crm_observations`, `crm_registered_us_implants`, `crm_estimated_active_us_implants`, `crm_us_malfunctions`, `crm_us_malfunctions_compromised_therapy`, `crm_us_malfunctions_per_1000_registered`, `crm_models_with_advisory_population`. Values are **cumulative since approval and cover Abbott models only**: never sum them across codes or years, and they say nothing about other manufacturers' devices. Not CC0 (facts from an Abbott report, cited to edition and page): the hub's void.ttl says so | edition years 2017–2026, 16 codes |

New-source columns are copied with a prefix (`ca_`, `op_`, `cyber_`, `crm_`); booleans become 0/1. A build records
which export file it used, its sha256 and whether it came from a **validated** run (`<key>/latest`) or, until
one exists, the newest unvalidated export (`validated: false` in `category_year.json`).

### Contract for a source's `out/<run-id>/category_year.csv`
`product_code` (3 letters), `year` (int), then measures. Every (code, year) the source **covers** is present,
zeros included; anything absent is treated as **not covered**. An optional text column `coverage` goes to
the manifest, not the table.

## RDF summary (`:3040/hub`)
* `hub:ProductCodeYear` node `https://bmedesign.org/device-hub/id/product-code-year/<code>/<year>` for every
  row with at least one non-zero value (89,146 nodes, 2.29 M triples): `hub:productCode` → the FDA product
  code IRI, `hub:year` (`xsd:gYear`), one property per column (`fda_mdr_reports` → `hub:fdaMdrReports`, …),
  `rdfs:label`, `core:sourceDataset/retrievedAt/sourceRecordId/sourceUrl`.
* On a node, covered measures are written **even when 0**; uncovered measures are **absent**. All-zero rows
  are only in the Parquet/CSV grid.
* `hub:Measure` nodes describe every column (label, meaning, source, coverage years, the SPARQL used).

Example: `SELECT ?y ?n WHERE { ?r hub:productCode <https://bmedesign.org/medical-device-kg/id/product-code/dzi> ; hub:year ?y ; hub:fdaMdrReports ?n }`.

## What the tests tell us — and what they don't
`tests/hub/test_category_year.py` (fixtures, no network) proves the grid is complete, zeros and nulls land
where the coverage rules say, bad source keys are dropped and counted, unlinked codes stay null, the RDF
writes explicit zeros and omits uncovered values, and every hub predicate is declared. They do **not** show
that FDA's counts are right, that report counts measure device risk (MDR/incident data are passive,
duplicated and influenced by publicity, litigation and reporting rules), that candidate paper links are
correct (they are unverified text matches), or that a product code means the same device across 50 years.
