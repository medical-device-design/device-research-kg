# device_cyber — exploratory analysis (ladder step 0, done before the converter)

Snapshot 2026-12-08: CISA CSAF commit `3969dc4` (branch `develop`), NVD API 2.0 (fetched 2026-12-08),
MITRE CWE v5.0, CISA KEV catalog 2026.12.08, FRINK medical-device-kg. Numbers come from
`eda/run_eda.py` (re-run by `scripts/run.sh` after every fetch → `<run>/eda_summary.json`).
What each finding changed is in [DECISIONS.md](DECISIONS.md) (D-numbers).

## 1. Advisories
* **193 ICS medical advisories (ICSMA), 2016-10 → 2026-12**, all IDs valid (`ICSMA-YY-DDD-NN[A]`), all with a
  CISA web URL and an initial release date.

  | year | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
  |---|---|---|---|---|---|---|---|---|---|---|---|
  | advisories | 2 | 16 | 30 | 20 | 24 | 19 | 15 | 10 | 13 | 24 | 20 |

  The low 2022–2024 counts and the 2025–26 rise follow CISA's publication volume, not device safety.
* 53 advisories (27%) were updated (2–5 revisions; 264 revision entries). Revision summaries are free text
  ("Initial Publication", "Update A", "Advisory converted into a CSAF") — older advisories (≤ 2022) were
  **retro-converted** to CSAF, which explains several gaps below.
* 156/193 carry a "Risk evaluation" summary; sector/country/HQ notes are present on most.

## 2. Vendors and products
* **86 raw vendor strings → 83 canonical vendors** (D5). Top: Philips 37 advisories (+2 spelled "Phillips"),
  BD 22, Medtronic 15, Baxter 9, Santesoft 7, MicroDicom 5. 63 vendors appear in a single advisory.
  Spelling problems: "Phillips" typo, General Electric (GE) vs GE Healthcare, three B. Braun spellings, two
  Fujifilm, NextGen case variants, 4 compound strings that name several companies.
* 701 product-tree leaves (396 exact versions, 305 ranges in mixed syntax: `vers:all/*`, `<=3.64`,
  `>= 1.1 | <= 1.3.2`), 584 product names → 616 canonical vendor+product pairs at EDA time (D6); **586 in the final build**
  `20261210T013428Z`, since D25 pairs each product of a compound vendor string only with its own vendor. 32 product names recur in
  2+ advisories (MicroDicom DICOM Viewer 5×, Santesoft Sante DICOM Viewer Pro 4×, BD Pyxis 3×).
* **No CPE in any CSAF product tree** (0/701) — CPE strings only come from NVD.
* A large share of "medical" advisories concern **software, not FDA-listed hardware**: DICOM viewers/PACS
  (MicroDicom, Santesoft, Orthanc, OHIF, pydicom, Pixmeo, Medixant), lab/health IT (OpenClinic, NextGen,
  InterSystems), embedded network stacks (URGENT/11). This bounds how many advisories can ever link to GUDID.

## 3. Vulnerabilities, weaknesses, severity
* 539 advisory–CVE pairs, **532 distinct CVEs** (all valid; none missing). 7 CVEs appear in two advisories
  (e.g. CVE-2017-0143 EternalBlue for Philips and Baxter) → shared node (D2). CVEs per advisory: median 2,
  IQR 1–3, max 35 (ICSMA-18-037-02, legacy GE CVEs back to 2001).
* **CWE present on every vulnerability; 148 distinct CWEs**, all in the MITRE catalog (one deprecated,
  CWE-613). Top weaknesses (advisory–CVE pairs): CWE-287 Improper Authentication 45, CWE-20 Input
  Validation 26, CWE-798 Hard-coded Credentials 26, CWE-319 Cleartext Transmission 19, CWE-284 Access
  Control 19, CWE-79 XSS 14, CWE-306 Missing Authentication 14, CWE-259 Hard-coded Password 13,
  CWE-200 Information Exposure 12, CWE-522 / CWE-787 11 each. → authentication and credential handling
  dominate: the five authentication/credential CWEs (287, 798, 306, 259, 522) are 109 of 539 pairs (20%).
  66 advisory CWE names differ from CWE 5.0 names (aliases dropped in v5.0) (D8).
* **CVSS v3 on every pair (3.0: 383, 3.1: 157), no CVSS v4 in CSAF yet.** Base score median 7.0 (IQR 5.8–8.2).
  Distinct CVEs by max v3 severity: CRITICAL 95, HIGH 173, MEDIUM 225, LOW 39 (D7).
* **12 CVEs are in CISA's Known Exploited Vulnerabilities catalog** — all Windows/IIS/RDP/Tomcat
  components inside devices (EternalBlue family CVE-2017-0143…0148, BlueKeep CVE-2019-0708,
  Ghostcat CVE-2020-1938, CVE-2008-4250), i.e. exploited third-party software, not device firmware.

## 4. Fixes (remediations)
* 2,376 remediation entries: **vendor_fix 1,263, mitigation 1,113; no workaround / none_available /
  no_fix_planned at all** (D3). 820 carry a URL (799 valid http(s); 21 are not URLs). **None carries a date**.
* Per advisory–CVE pair: **61% have a vendor fix, 39% only mitigations**. Per advisory: 132 all-fixed, 2 partly,
  **59 advisories with no vendor fix at all**.
* By year the share without vendor fix is high early (2016: 5/5, 2017: 20/33, 2018: 62/113), near zero in
  2019–2020, and rising again in 2025 (41/57) and 2026 (28/42). Interpretation needs care: the recent rise
  coincides with many open-source/software advisories (DICOM viewers) where CISA lists only mitigations.
* 23 `vendor_fix` texts read like non-fixes ("no longer supported", "will not be patched"); kept verbatim.
* **Time from advisory to fix cannot be measured** (no remediation dates, no `fixed` product status) (D4).
* 86 e-mail addresses (vendor support contacts) in remediation text and one product name → scrubbed (D9).

## 5. NVD vs CSAF
All 532 CVEs resolved in the NVD CVE API 2.0 (fetched 2026-12-08, cached; 0 missing).
* NVD status: Modified 397, Deferred 78, Analyzed 38, Awaiting Analysis 19 → NVD enrichment is
  thin for medical CVEs; CISA's CSAF is the richer record.
* CWE: CISA and NVD agree on 411 CVEs, disagree on 108, NVD has no CWE for 20
  (`NVD-CWE-Other` / `NVD-CWE-noinfo`). Both are kept, with the source on each edge (q15).
* 6 CWE ids named only by NVD (CWE-16, -17, -255, -264, -310, -388; 34 CVEs) are **categories**, not
  weaknesses. The first build reported them "missing from the catalog" (a step-4 warning); the real cause was a
  parser bug: CWE 5.0 (schema v8) renamed `<Category>` to `<Grouping>` (431 entries) and `cwe.py` read only
  `Category`. Fixed (D20): they now carry their MITRE names and status (Obsolete/Deprecated/Draft) and
  `cyber:cweKind "Category"`. All 148 CISA-named CWEs are weaknesses and resolve.
* CVSS v3 comparable for 509: equal 291, NVD higher 187, NVD lower 31; |diff| ≥ 2 for 65.
  CSAF scores are the primary `CvssScore` nodes / `cyber:maxCvssV3`; NVD's v3 score is kept as
  `cyber:nvdCvssV3` on the Vulnerability. 98 CVEs also carry a CVSS v4 score in NVD (not modelled).
* Days from advisory release to NVD publication: median 1 (p25 0, p75 12). Extremes
  (−8,230 / +2,002) are re-published old CVEs, so q11 is labelled approximate.
* CPE: 440 CVEs have configurations (2,091 cpeMatch criteria), 99 have none. Top CPE vendors:
  gehealthcare, philips, belden, siemens, microsoft. CPE vendor/product strings are recorded
  as `cyber:CpeMatch` but are **not** used for linking (they are vendor slugs, not FDA names).
* 178 NVD reference URLs are tagged "Broken Link".
* KEV: 12 of the 532 CVEs are in CISA's Known Exploited Vulnerabilities catalog.

## 6. Joinability with the FDA graph (FRINK)
* FRINK has 7,393 product codes, **299 without `rdfs:label`** (e.g. NSX) (D17); 12,271 GUDID companyName ×
  labeler pairs.
* Vendor → GUDID company (D12): **50 of 83 canonical vendors** have at least one GUDID labeler candidate
  (228 vendor–labeler candidates; 150 of 193 advisories concern such a vendor). The 33 without are mostly
  software makers (see §2), plus companies absent from GUDID under that name.
* Product → product code (D13): **312 of 616 products** get at least one candidate (843 candidates, 116
  distinct product codes with confidence ≥ 0.25, the `category_year` cut-off at the time; it is 0.50 since D28); 96 of 193 advisories reach a product code. 39 products
  match GUDID brands exactly with ≤ 25 records → 163 UDI device-record candidates (D14).
* Most frequent candidate codes (advisories): LLZ radiological image processing (DICOM/PACS) 18, MHX
  patient monitors 13, OSR pacemaker/ICD programmers 7, FRN infusion pumps 6, PHC infusion safety software 5.
* Known ambiguity: GUDID brand names are often family names shared by a device and its disposables
  ("Alaris" → pumps FRN *and* administration sets FPA). Hence every product→code candidate is human-reviewed
  (D15) and confidence is reported as a heuristic, not precision.

## 7. Duplicates / identity
* No duplicate advisory IDs; updated advisories keep their ID (letter suffix "A" is part of some IDs,
  e.g. ICSMA-17-250-02A).
* Product names collide after case/punctuation folding in 3 cases, merged (D6): "Battery pack SP with WiFi/WIFI",
  "Data module compactPlus/compactplus" (same product) and "Discovery XR656 / XR656+" (`+` is dropped by the
  slug — a known over-merge of two model variants, left as is and noted).
