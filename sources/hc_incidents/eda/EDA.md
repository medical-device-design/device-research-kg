# Health Canada medical device incidents — exploratory analysis (ladder step 0)

Done **before** writing the converter. Every number below comes from
`eda.py` run on the extract downloaded 2026-12-08 21:24 UTC
(`https://hpr-rps.hres.ca/files/extract.zip`, folder `2026-07-31 extract`, HTTP Last-Modified
2026-10-01, sha256 `400acc9c…0a0b`, 21,001,542 bytes). Re-run with:

```bash
python -m sources.hc_incidents.eda.eda --extract <raw>/extract --fda-codes <raw>/frink/product_codes.tsv --out <eda-dir>
```

Decisions that follow from these findings are in [`../DECISIONS.md`](../DECISIONS.md).

## 1. What the data is (in plain English)

Health Canada keeps a database of **problem reports about medical devices** sold in Canada.
Manufacturers and importers must report serious problems (within 10 or 30 days); hospitals
and the public may report voluntarily. Health Canada assigns each *incident* a severity and
codes it with international (IMDRF) terms for *what went wrong with the device*, *what
happened to the patient*, and — since 2018 — *what the manufacturer's investigation found*.
There is no free-text narrative in the extract, and no patient or reporter identity.

The publisher's terms warn (we repeat this in every output): reports are *suspected*
associations; counts cannot be used to estimate incidence or risk, or to compare devices,
because neither the number of devices in use nor the true number of problems is known.

## 2. Files, sizes, completeness

All six files are pipe-delimited, every value in double quotes, **UTF-8 with a BOM**. Physical
line counts equal rows + 1 header in every file, so there are no embedded line breaks. No
exact duplicate rows in any file. No U+FFFD replacement characters (no broken encoding).
French text (accents) appears in the `_F` columns and in 13,139 trade names / 63,299 company
rows (e.g. `HÔPITAL`), which parse correctly as UTF-8.

| File | Rows | Key facts |
|---|---:|---|
| INCIDENT | 327,430 | `INCIDENT_ID` unique; receipt date 100% filled; incident date only 54.2% (field exists since 2018) |
| INCIDENT_DEVICE | 350,299 | every incident has ≥1 device; 22,977 distinct `DEVICE_ID`; pref code 100% valid `NNXXX` |
| INCIDENT_COMPANY | 680,800 | every incident has ≥1 company; 4,275 distinct company IDs; submitter flag on 58.3% of rows |
| INCIDENT_PATIENT_DEVICE_CODE | 2,266,549 | every incident has ≥1 code; 0 orphan incidents, 0 unknown codes |
| PATIENT_DEVICE_CODE_TABLE | 1,893 | 1,520 carry an IMDRF code; 379 are retired legacy terms |
| PREF_NAME_CODE_TABLE | 2,647 | all 2,647 used by at least one device row |

Referential integrity is perfect: 0 orphan rows in every child file and 0 incidents missing a
device, company or code.

Column completeness worth knowing:

| Field | Filled | Note |
|---|---:|---|
| `RECEIPT_DT` | 100% | only date that is always present → our time axis |
| `INC_AWARE_DT` | 99.34% | 3 impossible calendar dates; 14 after the extract date (up to 2030); 2,281 *after* receipt |
| `INCIDENT_DT` | 54.18% | populated from 2018 on (glossary); 8 after extract date, 8 before 1990 (min 1900-01-01) |
| `MANDATORY_RPT` | 94.76% | 30 (255,130), 10 (55,012), blank (17,145), odd values 3 (83) and 2 (60) |
| `HAZARD_SEVERITY_CODE_E` | 99.95% | 170 blank — distinct from the explicit `UNASSIGNED` (30,255) |
| `SOURCE_OF_RECALL_E` | 100% | despite its name the glossary defines it as the **region where the incident occurred**: Canada 97.7%, USA 4,476, "International" 1,779, EU 670 |
| `TRADE_NAME` | 99.99% | 20 blank |
| `SUBMITTER_FLAG_E` | 58.29% | `Yes` or a single space |

Median time from awareness to receipt is 21 days (90th percentile 50 days), consistent with the
10/30-day mandatory deadlines.

## 3. Incidents over time and by type

![Incidents per receipt year by type](figures/incidents_per_year_by_type.png)

* 1998 (from 15 July) to 2026-07-29. Reports grow from ~1k/year (2000s) to 39,051 in 2023.
* **Structural break in May 2025:** monthly receipts fall from ~3,000 (Jan–Apr 2025) to
  ~1,000 (May 2025 onward) and stay there. The drop is almost entirely in
  `POTENTIAL FOR DEATH/INJURY` (31,471 in 2023 → 8,252 in 2025) while `INJURY` (4,560 → 5,539)
  and `DEATH` (176 → 175) do not drop. This looks like a reporting-rule or processing change for
  malfunction-only reports, **not** a safety improvement. Any trend model must treat 2025+ as a
  different regime; 2026 is also a partial year (7 months).
* Report types: mandatory 295,300 (90.2%); mandatory linked to a recall 10,851; voluntary
  11,577; batch entries of compiled *foreign* mandatory reports 7,404; summary mandatory
  reports 1,414; mixed voluntary+mandatory 791; small residual types (`others` 46, recall-linked
  voluntary 23/21, `No device licence` 3).

## 4. Severity

![Severity per year](figures/severity_per_year.png)

| Hazard severity | Incidents |
|---|---:|
| Potential for death/injury | 223,576 |
| Injury | 54,701 |
| Unassigned | 30,255 |
| Minimal / no adverse health consequences | 15,597 |
| Death | 3,131 |
| (blank) | 170 |

Voluntary reports skew mild (7,146 of 11,577 "minimal/no consequences"); batch foreign entries
carry 204 deaths. Severity is Health Canada's *assessment of the reported outcome*, not proof
that the device caused it.

## 5. Devices and companies

![Devices per incident](figures/devices_per_incident.png)

* 1.07 devices per incident on average (max 18); 96.0% of incidents list exactly one device.
  Batch entries average 1.19.
* `DEVICE_ID` is Health Canada's device identifier, **not** unique per row: 12,845 devices appear
  in more than one incident, 25 device IDs carry two different preferred-name codes, and 59
  (incident, device) pairs are repeated (same device listed twice on one incident).
* Risk class (Canadian classes I–IV): class 3 153,035; class 2 97,757; class 4 79,593;
  class 1 12,703; **class 0 7,211** (not a Canadian class — treated as "not classified").
* Usage (specialty) has 38 values incl. 12,791 `UNDEFINED` and legacy starred values
  (`*CARDIO VASCULAR`).
* Companies: 680,800 incident–company rows; roles `MANUFACTURER` 325,438, `IMPORTER` 278,119,
  `HOSPITAL` 62,125, combined roles (e.g. `MANUFACTURER, IMPORTER`) and a few `MAH`,
  `COMMUNITY`, `CLINICAL STUDY`. 311,511 incidents name a submitting company; 81,836 name more
  than one submitter. One company ID has two spellings. Hospitals are anonymised by Health Canada
  as `HOSPITAL / HÔPITAL`; 77 `COMMUNITY` rows have an empty name. **No personal names and no
  e-mail addresses** were found (heuristic scan of all non-company roles).
* Most-reported manufacturers (distinct incidents): Medtronic MiniMed 24,925; CareFusion 303
  22,480; Baxter Healthcare Corp. 18,419; Dexcom 15,074; Insulet 11,604 — diabetes and infusion
  devices dominate.

## 6. Problem / effect / investigation codes (IMDRF)

The code table mixes three generations of terms:

* **IMDRF codes** (1,520): `A` device problem (491; levels 1–3), `B` investigation method (34),
  `C` investigation findings (157), `D` investigation conclusion (45), `E` health effect —
  clinical signs (715), `F` health effect — health impact (78). The letter always matches
  Health Canada's code type.
* **Retired legacy terms** (379), e.g. `Aortic Dissection (Retired - use 1132)`. The number after
  "use" is Health Canada's internal code ID (not an IMDRF code). 310 resolve to an active code
  (309 in one hop, 1 in two hops); 68 give no replacement and 1 chain dead-ends. Two retired
  codes (`USER ERROR`, `KNOWN RISK`) have no code type at all.
* **Placeholders** without IMDRF code: `Not Specified` and `Pending Assessment` (one each for
  device problem and health effect).

Hierarchy is implied by the code itself (`A05` → `A0501` → `A050101`). 544 codes have a parent
that is **not in the table** — mostly every level-2 `E` code (Health Canada does not list the
`E01`… level-1 health-effect categories) plus some `C` codes.

![Coding system by year](figures/coding_system_by_year.png)

Coding practice changed: before 2010 almost no assignments use IMDRF codes; 2011–2017 a mix of
IMDRF and legacy terms (legacy 28–42%); from 2018 more than 90% IMDRF. 243,295 assignments use
retired terms; 183,011 can be resolved to an active code, 60,284 cannot.

Assignments: 2,266,549 rows (health effect 718,632; device problem 566,291; investigation method
459,716; findings 292,451; conclusion 224,066; untyped 5,393). On a coded incident there are on
average 1.73 device-problem and 2.20 health-effect codes. Investigation codes are present on
~58–69% of incidents (they exist only since 2018).

![Device problem categories](figures/device_problem_level1.png)

Device problems rolled up to IMDRF level 1 (distinct incidents, retired terms resolved):
material integrity 83,267; mechanical 62,142; output 33,487; insufficient information 32,649;
infusion/flow 32,203; manufacturing/packaging 30,137; electrical 29,246. Top single codes:
`A0401 Break` 20,672, `A050401 Fluid/Blood Leak` 16,928, `A0202 Defective Component` 14,894.
Placeholders are large: `Pending Assessment` 62,111 and `Not Specified` 34,449 device-problem rows.

Investigation conclusions are mostly uninformative (`D15 Cause Not Established` 119,152;
`D16 Not Yet Available` 16,243) but still give 15,805 incidents traced to **device design**,
13,847 to **component failure**, 5,315 to **manufacturing**, 8,195 to **the user** — this is
the failure-mechanism signal the prediction work needs.

## 7. Duplicates

* No exact duplicate rows; incident IDs unique (Health Canada merges duplicate reports itself,
  per the terms of use).
* 39,662 incidents fall into 12,749 groups that share the same receipt/awareness/incident dates,
  severity, device set and code set. Without narratives these cannot be confirmed as duplicates
  (insulin pumps legitimately generate many identical reports), so they are **kept** and only
  reported.
* 59 repeated (incident, device) pairs; 45 repeated (incident, company, role) rows.

## 8. Can Health Canada devices be joined to FDA product codes?

`PREF_NAME_CODE` = 2-digit **FDA review-panel number** + 3 letters (glossary: "harmonized with
the U.S. FDA as much as is feasible"). We pulled all 7,393 FDA product codes from FRINK
(label, medical specialty, regulation number) and compared every one of the 2,647 Health Canada
codes on two independent signals: name similarity (normalised tokens: punctuation, plurals,
abbreviations, word order) and whether the panel number matches the FDA code's medical specialty.

Key finding: **Health Canada's own codes use the letters Q–Z** (e.g. `74QOO` defibrillator,
`80RCK` IV extension kit, `<panel>ZZZ` "general code"). FDA only began minting Q/R/S codes
recently, so every one of the 247 Q–Z suffixes that also exists at FDA is a coincidence
(0 agreeing names). Suffixes A–N (FDA's historic letter range; no Health Canada code starts
with O or P) that exist at FDA have agreeing names in 1,499 of 1,608 cases and only 2 are true
collisions.

![Match classes](figures/pref_code_match_classes.png)

| Class | Codes | Device rows | % rows | Linked? |
|---|---:|---:|---:|---|
| names agree | 1,499 | 254,302 | 72.6 | yes (confidence 0.6–0.95) |
| partial (some name overlap) | 48 | 3,053 | 0.9 | yes (0.6–0.7) |
| possible FDA rename (no overlap, same panel) | 11 | 943 | 0.3 | no — review |
| collision (HC Q–Z code, or names disagree) | 249 | 13,379 | 3.8 | **no — rejected candidate** |
| unverifiable (FDA code has no official name in the KG) | 48 | 5,737 | 1.6 | no — review |
| no FDA code with these letters | 773 | 61,321 | 17.5 | no |
| Health Canada general code `ZZZ` | 19 | 11,564 | 3.3 | no |
| **linked total** | **1,547** | **257,355** | **73.5** | |

Compared with the 2026-12-08 probe rule (raw-token Jaccard ≥ 0.5: 70.4% agree, 10.2% collision),
the refined matcher recovers 8,224 device rows of true matches (word order, abbreviations,
plurals; 3,312 of them were wrongly called collisions), and splits the old 35,623-row
"collision" bucket into Health Canada general codes (11,564), unverifiable (5,737), recovered
matches (4,954) and true collisions (13,368). (The probe's 22.5% "no FDA code" used a smaller FDA
code list; with all 7,393 FRINK codes it is 17.5%.)

**Hand check (precision).** A seeded sample (seed 20261208) of linked codes was checked by
reading the Health Canada and FDA names side by side: 40 drawn uniformly over linked codes and
30 drawn in proportion to device rows. **70 / 70 correct → precision 100%, Wilson 95% CI
94.8–100%.** 30 rejected candidates were also checked: all 6 Q–Z collisions were truly different
devices; of 15 partial / possible-rename codes, 14 were really the same device under a newer FDA
name — which is why partials with any name overlap are now linked (confidence 0.6–0.7) while
no-overlap renames stay unlinked for review. One rejected `names-disagree` case was a misspelling
(`VAPOCOLLANT`), i.e. a missed link (recall loss, not a precision loss). This check was done by
the build session, not a domain expert; the formal human review (100 links, `eval/review/hc_incidents.csv`)
is ladder step 5.

## 9. What this means for the research question

* 73.5% of Canadian device rows (≈240k incidents) can be attached to an FDA product code with high
  precision, giving a second country's failure data for the same device categories as FDA MAUDE.
* Investigation findings/conclusions (2018+) directly code failure mechanisms (design,
  component, manufacturing, user) — a signal that MAUDE lacks in structured form.
* Limits: counts are not rates; reporting rules changed in 2011 (coding), 2018 (investigation
  codes, incident date) and May 2025 (volume); 2026 is partial.
