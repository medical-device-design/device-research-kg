# Open Payments research payments — exploratory analysis (ladder step 0)

Done **before** writing the converter (advisor feedback item 4). Every number below comes from one pass
over the raw CMS files with [`eda_scan.py`](eda_scan.py) (which never loads any personal column), plus
[`resolve_frink.py`](resolve_frink.py) (PDI → GUDID on FRINK), [`nct_overlap.py`](nct_overlap.py)
(NCT → clinical-trials-kg and papers) and [`eda_charts.py`](eda_charts.py). The decisions these findings
drove are in [`../DECISIONS.md`](../DECISIONS.md) (D1–D16).

## 1. What we downloaded

CMS publishes one *Research Payment Data* CSV per program year. The list comes from the CMS metastore
(`openpaymentsdata.cms.gov/api/1/metastore/schemas/dataset/items`); all five files are from the
**2026-06-30 publication** (metastore `modified` = 2026-06-30). Downloaded 2026-12-08 21:24 UTC to
`/srv/medical-device-kg/work/device-research-kg/open_payments/raw/20261208T212453Z/` on the VM.

| Program year | CMS dataset id | Bytes | sha256 (first 16) | Rows |
|---|---|---:|---|---:|
| 2021 | ce1d28dd-0094-5060-a036-580329439600 | 871,858,558 | 60dab97885705bc1 | 894,317 |
| 2022 | fdc3c773-018a-412c-8a81-d7b8a13a037b | 956,306,630 | 505f911332990758 | 1,011,616 |
| 2023 | ec9521bf-9d97-4603-814c-f4132d34bc4f | 1,046,409,521 | f862223bf1f141f7 | 1,092,474 |
| 2024 | 2f15cb85-8887-4dcc-a318-1f8ec1d815b3 | 787,357,633 | 95edbd8d1e642a26 | 817,215 |
| 2025 | f0d1de67-6852-4093-a036-c9328c256a05 | 897,481,081 | e2527c5c815c9985 | 931,959 |
| **all** | | **4.56 GB** | | **4,747,581** |

All five files have the **identical 252-column header**. We also downloaded two small CMS reference tables:
*Reporting entity profile information* (2,960 manufacturers/GPOs with canonical names) and *Teaching
Hospital profile information* (1,522 hospitals by CCN).

The CMS **"Medical Device/Supply Name and PDI" reference file is not publicly downloadable**: it sits in the
Resources tab of the Open Payments *reporting system* and needs a login. CMS builds it from FDA GUDID, so we
check PDIs directly against GUDID on FRINK instead (§5).

## 2. Devices are a small slice of research payments

Each payment lists up to five products; each product slot says whether it is a *Drug*, *Biological*,
*Device* or *Medical Supply*.

| | Rows | Share |
|---|---:|---:|
| Name at least one Device / Medical Supply | **449,559** | 9.5% |
| Drugs / biologicals only | 1,968,413 | 41.5% |
| No product named (Related_Product_Indicator = No or blank slots) | 2,329,609 | 49.1% |

Device rows hold **578,762 device mentions** (576,680 *Device* + 2,082 *Medical Supply*) and
**$2.37 billion** (of $43.6 B total research money). 409,046 device rows name one device; 27,936 name five.

![Device research payments per year](img/01_device_payments_per_year.png)

| PY | Device rows | Device mentions | $ in device rows | Preclinical | With NCT |
|---|---:|---:|---:|---:|---:|
| 2021 | 96,525 | 130,100 | 453,564,963.57 | 1,339 | 14,588 |
| 2022 | 90,654 | 125,349 | 477,845,115.96 | 1,707 | 15,215 |
| 2023 | 86,364 | 114,492 | 492,594,368.52 | 1,350 | 17,353 |
| 2024 | 82,308 | 109,517 | 492,890,840.73 | 930 | 17,732 |
| 2025 | 93,708 | 99,304 | 455,992,468.65 | 581 | 18,176 |

(The planning probe's "≈325k payments" counted rows with a non-empty PDI; rows with at least one *valid*
PDI are 317,684. We keep all 449,559 device rows — D2.)

## 3. Completeness of the columns we keep (all rows, per year 2021→2025)

| Column | Filled |
|---|---|
| Record_ID, Program_Year, amount, date, form of payment, preclinical flag, manufacturer id/name/country, Change_Type, dispute flag | 100% every year |
| Manufacturer state | 73–88% (foreign manufacturers have none) |
| Name_of_Study | 98.6–99.7% |
| ClinicalTrials_Gov_Identifier | 19–48% (rises after 2022) |
| Teaching hospital CCN / id / name | 11–16% (only when the recipient is a teaching hospital) |
| Expenditure_Category1 | 0.4–2.2% → dropped (D13) |
| Research_Information_Link | 2.7–4.9%, 96% of them are clinicaltrials.gov links → dropped (D13) |
| Delay_in_Publication_Indicator | always "No" → dropped |
| PDI (slot 1) | 5.6–8.0% of *all* rows; 77.5% of *device mentions* |

## 4. Identity, duplicates, stability

* **Record_ID is unique** across all 4,747,581 rows and all five years (0 repeats within or across years);
  all numeric, 754,259,958 – 1,255,081,497 → safe key for payment IRIs (D3).
* 1,856,787 rows are identical to an earlier row **in every column we keep** — but they differ in the
  recipient / investigator columns we deliberately never read (e.g. one $30 site fee paid to many sites
  of one study). They are distinct payments with distinct Record_IDs, so nothing is de-duplicated (D3).
* `Change_Type` vs the previous CMS publication: UNCHANGED 57.5%, NEW 20.2%, CHANGED 17.8%, ADD 4.5% —
  CMS revises old years at every publication, so an update must re-fetch any year whose metastore
  `modified` date changes (D15).
* Dates: 1 unparseable date and 1 date outside its program year in 4.7 M rows. Dispute flag = Yes on
  766 rows.

## 5. Device identifiers (PDI)

![PDI classes](img/02_pdi_classes.png)

Of the 578,762 device mentions, **448,541 (77.5%) report a PDI**; 2,263 distinct values:

| Kind (distinct values) | Mentions | What we do |
|---|---:|---|
| GTIN-14 with a correct GS1 check digit (2,088) | 435,448 | look up in GUDID |
| GTIN-12/13 written without the leading zeros (70), check digit correct | 2,963 | zero-pad to 14, look up (D7) |
| Alphanumeric HIBCC / ICCBBA codes (letters + digits, e.g. `M32803140060`) | 4,444 | look up as-is in GUDID (D7) |
| Product *names* or other text typed in the PDI field (`Catheter`, `Device`, …) (6) | 118 | invalid, kept verbatim only |
| **Excel scientific notation** (`8.02527E+11`) (12) | 5,383 | **quarantined**: digits are lost (D6) |
| Bad GS1 check digit (3) | 177 | quarantined (D6) |
| Too short (`101`) (1) | 8 | invalid, kept verbatim only |
| No PDI | 130,221 | name + category only |

(Corrected 2026-12-09 by the hardening checks: the text row said 126 and also counted the 8 `101`
mentions; the graph and an independent recount give 118 + 8 = 126 `invalid`. Multi-code DIs are 393, not 398.)

(The planning note's "92 Excel-mangled" counted zero-stripped GTIN-12/13 too; those are recoverable because
leading zeros carry no information and the check digit still verifies.)

**Resolution against GUDID on FRINK** (exact `ex:identifierId` match, 15 queries of ≤150 values, 2.5 s apart):

![Resolution funnel](img/04_resolution_funnel.png)

* **2,173 of 2,214 usable distinct PDIs resolve (98.1%)**; by mentions **442,531 of 442,855 (99.93%)** —
  i.e. **76.5% of all device mentions** reach an exact GUDID identifier. Agencies: GS1 2,124, HIBCC 75,
  ICCBBA 1. (Counts from the converter run 20261208T215649Z, which uses the final PDI rules.)
* **321,057 of 449,559 device payments (71.4%)** reach at least one FDA product code through GUDID.
* Through GUDID they reach **837 FDA product codes** in that run; **838 in the final build** `20261210T223408Z`. 393 DIs list more than one product code in GUDID
  (a device record can carry several) — every code is kept, each as its own link node (D8).
* Unresolved examples (worth a human look): `00869582000323` Paragonix SherpaPak (61 mentions),
  `00855920006690` GalaFLEX (31), `04035479147693` Enitra (10). Likely DIs not (yet) in the GUDID snapshot.
* Top codes by mentions: NVY, NVN, LWS, MFK, MRM, OJX, DTB, NPT, HPT, PFN.

## 6. Products, manufacturers, categories

* 3,509 distinct device names (uppercased). Placeholders are common: **"CLINICAL TRIAL PRODUCT"**
  (21,259 mentions, $112 M), **blank name** (16,539, $106 M), "PRODUCT IN DEVELOPMENT" ($16 M) — these
  identify nothing, so they get no Product node (D9).
* Top named devices by mentions: SOLIA (23,059), SENTUS, FORESEE HOME, ACTICOR 7 VR-T DX, ACRYSOF IQ
  RESTOR IOL; by dollars: I-STAT ($39.5 M), ELECSYS TROPONIN T GEN 5 STAT, SYMPLICITY G3, AMPLATZER AMULET,
  COREVALVE EVOLUT R.
* 596 manufacturers pay for device research (1,204 for all research). Top by device $: Abbott ($336 M),
  Medtronic ($230 M), Boston Scientific ($224 M), Alcon ($67 M), Siemens Medical Solutions ($52 M).
  Manufacturer names vary in case/punctuation between rows; the CMS profile table gives one canonical
  name per id (D14).

## 7. Therapeutic area / product category

1,632 distinct raw values (all products), many differing only in case or double spaces ("Oncology" vs
"ONCOLOGY", "INFLAMMATION AND  IMMUNOLOGY"). For devices the top values are CARDIOLOGY/VASCULAR DISEASES
(113,176 mentions), OPHTHALMOLOGY (74,958), STRUCTURAL HEART, LEADS, DEVICES, VASCULAR, EPILEPSY. Some are
not categories at all ("CLINICAL TRIAL PRODUCT", "DEVICES"). We only normalise case/spacing (D10); the FDA
product code (via GUDID) is the reliable category.

## 8. Studies and ClinicalTrials.gov numbers

* 48,878 distinct study names overall, 10,916 on device rows.
* NCT field: 1,529,367 valid `NCT########` values, 169 non-NCT values (internal codes such as
  `CIMRD003369`, `MOZOBL07094`) → kept verbatim on the payment, never linked (D12).
* 6,266 distinct NCTs overall; **731 on device payments**.

![NCT linkage](img/05_nct_linkage.png)

* **682 / 731 device NCTs (93.3%) exist in clinical-trials-kg** (local Fuseki :3032, snapshot 2026-11-21).
  The 49 that do not include a run of 14 consecutive numbers `NCT03610738…NCT03610752` from one sponsor —
  format-valid but not registered studies. They keep `op:nctId` but get no trial link (D12).
* 257 device NCTs list **1,049 PubMed references** on ClinicalTrials.gov (RESULT / DERIVED / BACKGROUND) →
  study→paper link nodes (D16).
* Only **1** NCT of all 6,266 (and **0** device NCTs) appears in the team's legacy 68,845-paper in-vitro
  PubMed set — the existing paper corpus and industry-funded device trials barely overlap.

## 9. Amounts

![Amounts](img/03_amounts.png)

No zero or negative amounts. Device rows: min $0.01, median $825, 90th pct $10,795, 99th pct $72,501,
max $3.62 M (all rows: max $62.3 M). Many small fixed amounts ($30, $55) are per-visit site fees. Amounts
are kept exactly as decimals (D5); a payment naming several devices has **one** total — CMS does not split
it, so per-device / per-product-code sums double count multi-device payments (D11).

## 10. Teaching hospitals and other recipients

* Recipient category: non-covered entity 83.6%, teaching hospital 13.5%, physician 2.8%, non-physician
  practitioner 0.1%, non-covered individual 922 rows. Only the **category** is kept.
* 959 teaching hospitals (CCN), 683 on device rows; 669 CCNs appear with more than one spelling → label from
  the CMS profile table (D14). Top by device $: Cleveland Clinic ($30.2 M), Langley Porter Psychiatric
  Hospital ($28.4 M), Emory University Hospital, Massachusetts General Hospital, Hospital of the Univ. of Penna.
* `Noncovered_Recipient_Entity_Name` (70,177 distinct) is an organisation name, but 4,982 of them look like
  one person's practice ("… MD PA", "… PLLC", 223,046 rows) → dropped (D4).

## 11. Personal data scan

* `Covered_Recipient_*` (name, NPI, profile id, address, specialty, licence) and `Principal_Investigator_1..5_*`
  identify individuals → never read (D4).
* **`Context_of_Research` contains 716 e-mail addresses** and free-text names ("HCP was listed as the
  Primary Investigator …") → dropped (D5). No e-mail in Name_of_Study, product names or hospital names.

## What this EDA does *not* tell us

* Whether manufacturers reported the right device or amount (we can only mirror CMS).
* How money in a multi-device payment is split between devices.
* Anything about payments whose device has no usable PDI (23.5% of mentions) beyond name and category.
* Whether a GUDID product code is the "right" category for research on a device-in-development.
