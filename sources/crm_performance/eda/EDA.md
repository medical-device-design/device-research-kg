# EDA — Abbott CRM Product Performance Reports (crm_performance)

Ladder step 0, done before the converter was written; refreshed each run by `eda/run_eda.py`
(→ `runs/<run-id>/eda_summary.json`). Numbers below are from the run of 2026-12-09 (index page listing 41
editions, 2006 First Edition … 2026 First Edition). Decisions these findings drove are in
[`../DECISIONS.md`](../DECISIONS.md) (D-numbers).

## 1. What the source is
* One PDF per edition, two editions a year, listed on the Abbott HCP "Product Performance Report" page.
  The PDFs are © Abbott, All Rights Reserved: we extract facts only, cite edition + page, and never commit
  or redistribute the files (README §Licence, `void.ttl`).
* Content (2017-2 onward): per pulse-generator / ICM / lead model a **detail page** (US regulatory approval,
  registered and estimated active US implants, longevity, normal battery depletion, advisories, US
  malfunctions by category with / without compromised therapy, survival curve table with standard error and
  effective sample size, for leads acute / chronic clinical observations and a malfunction hierarchy) and
  **summary tables** per device type (US and worldwide malfunctions, survival including / excluding normal
  battery depletion, longevity by pacing condition, lead acute / chronic observations).
* The report's own method statements (2026-1, PDF p6–8): survival by the actuarial life-table method per
  ISO 5841-2:2014(E) and the 2009 AdvaMed reporting guidance; malfunctions confirmed by **returned-product
  analysis** ("underreporting of events is recognized throughout our industry", p7); **a minimum of 500
  registered implants for inclusion and a minimum sample of 200 devices per reported interval** (p8).
  US registration only for the US figures; worldwide tables use worldwide sales as the denominator.

## 2. Editions and layout families (→ D1)
| Editions | Layout | In scope |
|---|---|---|
| 2006-1 … 2010-1 | older report design, different tables | no |
| 2010-2 … 2017-1 | summary tables only, **no per-model detail pages**, no survival tables per model | no |
| 2017-2 … 2026-1 | one consistent layout (detail pages + summary tables); 18 editions | **yes** |

Inside the in-scope family the layout shifts that mattered for parsing:
* **2017-2**: lead detail pages head the malfunction table "LEAD MALFUNCTIONS" (later: "MALFUNCTIONS");
  the worldwide summary tables label the denominator column "REGISTERED US IMPLANTS" although the values are
  worldwide sales (18 rows, p74/p235; D7).
* **2017-2 … 2023-1**: 55–57 pages of "ACTIVELY MONITORED STUDY DATA" per edition (study cohorts, not the
  registry population) — skipped by both extractors (D3). From 2023-2 they are gone.
* **2018-2 onward**: battery-advisory models get two detail pages "(BATTERY) ADVISORY POPULATION" and
  "NON-ADVISORY POPULATION"; the summary tables print the advisory population as a separate row marked †
  (D4).
* **2023-2**: the report shrinks (337 → 258 pages) and fewer models keep a detail page (124 → 98 by
  2026-1); for the rest the summary tables are the only printing (D5).
* **2024-2 p177**: a leadless summary table without a registered-implants column (denominator read from the
  header; D2).
* Survival intervals are printed as years (2, 4, … 20) plus a last "AT n MONTHS" column; 2018-1 p117 and
  2025-1 p187 print one interval label twice (cells not extracted, D6).
* ICM detail pages carry a single malfunction table (no with/without split).

## 3. Per edition (method B, `pdftotext -layout` + regex; method A agrees on 99.977 % of cells)
| Edition | PDF pages | Detail pages | Study pages (skipped) | Row labels | Model numbers | Cells (B) | Summary tables: rows US with / WW with / lead US / surv excl | Dagger (†) cells | Advisory-page cells battery / non-battery |
|---|---|---|---|---|---|---|---|---|---|
| 2017-2 | 351 | 139 | 72 | 191 | 172 | 21,558 | 93 / 62 / 45 / 95 | 1356 | 0 / 0 |
| 2018-1 | 359 | 140 | 73 | 192 | 173 | 21,901 | 93 / 62 / 45 / 96 | 1390 | 0 / 0 |
| 2018-2 | 357 | 138 | 73 | 157 | 170 | 21,853 | 93 / 62 / 45 / 96 | 1404 | 1787 / 472 |
| 2019-1 | 358 | 139 | 73 | 157 | 167 | 22,355 | 93 / 62 / 46 / 96 | 1438 | 1887 / 512 |
| 2019-2 | 356 | 138 | 74 | 153 | 160 | 22,363 | 91 / 63 / 46 / 94 | 1450 | 1907 / 512 |
| 2020-1 | 355 | 137 | 74 | 152 | 159 | 22,438 | 91 / 63 / 46 / 94 | 1484 | 2002 / 552 |
| 2020-2 | 345 | 134 | 73 | 147 | 154 | 22,037 | 89 / 63 / 45 / 92 | 1496 | 1927 / 552 |
| 2021-1 | 344 | 136 | 74 | 149 | 156 | 22,642 | 91 / 65 / 45 / 94 | 1537 | 1962 / 592 |
| 2021-2 | 345 | 136 | 74 | 149 | 156 | 22,821 | 91 / 65 / 45 / 94 | 1541 | 1992 / 592 |
| 2022-1 | 338 | 131 | 74 | 148 | 155 | 22,640 | 89 / 66 / 45 / 89 | 1573 | 2027 / 632 |
| 2022-2 | 339 | 131 | 74 | 148 | 155 | 22,802 | 89 / 66 / 45 / 89 | 1577 | 2032 / 632 |
| 2023-1 | 337 | 129 | 73 | 146 | 153 | 22,444 | 89 / 66 / 43 / 89 | 1603 | 1922 / 672 |
| 2023-2 | 258 | 124 | 0 | 138 | 145 | 22,036 | 90 / 67 / 37 / 94 | 1609 | 1942 / 672 |
| 2024-1 | 242 | 114 | 0 | 128 | 128 | 19,994 | 76 / 59 / 38 / 76 | 1619 | 1842 / 712 |
| 2024-2 | 241 | 114 | 0 | 128 | 128 | 19,887 | 76 / 60 / 38 / 76 | 1625 | 1792 / 712 |
| 2025-1 | 237 | 110 | 0 | 123 | 124 | 19,505 | 77 / 60 / 35 / 76 | 1625 | 1857 / 752 |
| 2025-2 | 214 | 101 | 0 | 112 | 112 | 17,897 | 69 / 55 / 33 / 69 | 1625 | 1862 / 752 |
| 2026-1 | 212 | 98 | 0 | 110 | 111 | 17,521 | 68 / 56 / 33 / 68 | 1625 | 1887 / 592 |

Models added (first edition they appear in): 2018-1: DM3500; 2019-1: LDA220; 2019-2: PM3562; 2021-1: CDDRA500Q, CDHFA500Q; 2022-1: CDVRA500Q, DM4500; 2023-2: LSP112V; 2024-1: DM5300, DM5500, LPA1231; 2024-2: DM5000, LSP201A, LSP202V; 2025-1: CD1311-36; 2026-1: LSP203A

Models dropped (first edition they no longer appear in): 2018-2: 1336T, 1342T, 1346T; 2019-1: SP01, SP02, SP03, SP04; 2019-2: 1368, 5130, 5131, 5226, 5230, 5326, 5330, 5331; 2020-1: 1559; 2020-2: 1488T, 1488TC, 5142, 5342, 5346; 2022-1: 5172, 5370, 5376; 2023-1: 1642T, 1646T; 2023-2: 1570, 1571, 1580, 1581, 1582, 7002, 7010, 7011, 7022; 2024-1: 1207-36, 2207-36, 2425T, 2535K, 2535T, 5056, 5156, 5157, 5180, 5256, 5286, 5356, 5357, 5366, 5380, 5386, V-168, V-193, V-243, V-268; 2024-2: 5586, CD1311-36, DM2100; 2025-1: 1056K, 1590, 1591, 3207-36, V-343; 2025-2: 1648T, 1688T, 1688TC, 2525T, 5610, CD1211-36, CD1211-36Q, CD2211-36, CD2211-36Q, CD3211-36, CD3211-36Q, DM2102; 2026-1: 5810, 5816

## 4. Blanks, zeros and footnotes
* Printed **0** is common (most category cells). A printed **blank** count is rare: across all 18 editions
  one count cell is blank (2025-2 p184, LPA1231 "OTHER" QTY in the worldwide lead table; the rate is
  printed). The graph keeps it as `reportStatus "quantity_not_reported"` with no quantity (D8).
* Rates below 0.01 % are printed "<0.01%" (kept as `rateBelowPercent 0.01` + `rateAsPrinted`).
* Footnotes: "*" after a model number = connector type note (e.g. DF4-LLHH); † = advisory population row.
* Approval dates for grouped rows are sometimes printed per member: "(1336T) August 1999; (1342T, 1346T)
  January 1998" (D9).

## 5. Source defects found during EDA and extraction (each handled, never silently)
| Defect | Where | Handling |
|---|---|---|
| CD3369-40C / -40Q rows swapped in the US malfunction summary | 2017-2 p58, p59 | `label_corrections.csv` with evidence |
| Second detail page headed CD1311-36Q that is CD1311-36 | 2025-1 p107 | `label_corrections.csv` |
| Worldwide denominator labelled "REGISTERED US IMPLANTS" | 2017-2 p74, p235 | read as worldwide sales (D7) |
| FAMILY column holds stray percentages | 2024-1 p156, 2025-1 p165 | family value dropped (25 cells) |
| Hidden legacy text layer under a survival table | LDA230Q page in every edition | adjudicated page by page (D6) |
| Stray column of the previous edition's counts | 2025-2 p136, 2026-1 p135 | adjudicated (`use_b` / `use_a`) |
| Malformed numbers ('13,,690', '34,90', '5,,497', '5,5517') | 5 cells | value left out; listed in `source_anomalies.csv` |
| Period as thousands separator ('130.059', '18.108') | 30 cells | read as thousands (D10) |
| Rates that do not match count / denominator, sums ≠ Total, rising survival | 46 cases | listed one by one in `source_anomalies.csv` |
| Same model printed with different values on the detail page and in a summary table | 521 facts (soft) | detail page wins; both printings kept in `extraction/conflicts.csv` |

## 6. Join keys to FRINK (→ D11)
* Model numbers are Abbott/St. Jude catalogue models. FRINK's GUDID records carry them as
  `ex:versionModelNumber` (generators, ICMs: exact) or, for leads, length-suffixed in `versionModelNumber`
  (LPA1200M-52) or in `catalogNumber` with a family code as model (Tendril 2088TC-58, model "STS").
* AccessGUDID's search API is a loose full-text search that does not match length-suffixed catalogue
  numbers; it is a cross-check only.
* Older leads (Riata 1570/1580/1582, Tendril 1888T/1699T, …) and older generators have no record on FRINK, probably because they were discontinued before or soon after GUDID listing (not verified one by one); see
  `unresolved_models.csv`.
