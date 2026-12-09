# Independent audit of open_payments, device_cyber and hc_incidents

Generated 2026-12-09T03:02:58Z by `python -I eval/audit/run_audit.py` (per-source runs, then `--report`) on the team VM (Fuseki :3040, read-only). The audit code imports nothing from `sources/` or `common/`. Match rates are k/n with a Wilson 95% interval in brackets.

**Builds audited (loaded on :3040 at the end of the audit):** open_payments 20261208T222611Z, hc_incidents 20261209T011432Z, device_cyber 20261209T004108Z, hub 20261208T233952Z. hc_incidents and device_cyber were rebuilt and reloaded by their owners while the audit ran. Their earlier builds (20261208T220405Z and 20261208T231047Z) were audited too, and the differences are listed under 'Earlier builds'.

**Bottom line.** Every sampled or exhaustive field comparison against the live sources matched, except the items under Defects.

- **Open Payments:** 300 of 300 payments matched on 26 of 27 fields. Per-year device-row counts equal the live CMS API exactly, and 100 of 100 live rows were found in the graph.

- **device_cyber:** 532 of 532 CVEs matched NVD and KEV on every field, and 193 of 193 advisories matched CSAF on 14 of 15 fields.

- **hc_incidents:** 300 of 300 incidents matched on all 31 fields, and every whole-table aggregate matched.

- **Hub exports and benchmark:** every row of the three category_year.csv exports equals SPARQL, and all 15 local benchmark gold answers still hold.

**Most serious findings.**

1. Open Payments: 78 free-text study names contain an investigator's full name, although no personal field exists and no NPI or street address appears anywhere in the graph. Separately, `cmsTeachingHospitalId` keeps one CMS id per hospital while CMS issues a new id every program year, so 57 of 63 sampled hospital payments carry an id the graph does not have.

2. hc_incidents still keeps 22 future awareness/incident dates without a flag. Earlier build: 27 impossible dates, including years 0005 and 0222.

3. device_cyber dropped NVD's retired CWE ids on 34 CVEs in the earlier build. This is fixed in the current build.

Each validate.py has structural gaps: skip counts as pass, warn-only checks, and self-referential reconciliations. None of the defects above was caught by validation.

## Per-source summary

| Check | Sample | Fields at 100% | Field comparisons matched [95% CI] | Mismatches by class |
|---|---|---|---|---|
| Open Payments (live CMS Open Payments API) | 300 payments, seeded 20261209, stratified 5 program years × 4 amount bands × 15 | 26/27 | 7421/7478 = 99.2% [99.0–99.4] | our_defect 57 |
| Open Payments completeness (live device rows → graph) | 100 live device rows at seeded offsets (20 per year) | 1/1 | 100/100 = 100.0% [96.3–100.0] | – |
| Open Payments → GUDID links (FRINK + live AccessGUDID) | 200 of 2173 linked UDI identifiers + 41 of 41 unresolved usable DIs | 5/8 | 1274/1282 = 99.4% [98.8–99.7] | changed_upstream_since_frink_snapshot 1, our_defect 7 |
| device_cyber CVEs (live NVD API 2.0 + live CISA KEV) | all 532 of 532 CVEs | 8/8 | 3736/3736 = 100.0% [99.9–100.0] | – |
| device_cyber advisories (cisagov/CSAF, pinned commit and HEAD) | all 193 advisories × 2 commits | 28/30 | 5788/5790 = 100.0% [99.9–100.0] | our_defect 2 |
| hc_incidents incidents (fresh Health Canada extract) | 300 incidents, seeded 20261209 | 31/31 | 10215/10215 = 100.0% [100.0–100.0] | – |
| hc_incidents whole-table aggregates | all 327,430 incidents (whole tables) | 6/7 | 204/205 = 99.5% [97.3–99.9] | our_defect 1 |
| Published numbers (README / EDA / DECISIONS) vs graph now | 32 published numbers + 15 benchmark gold queries | 5/7 | 45/47 = 95.7% [85.8–98.8] | doc_nuance 1, doc_stale 1 |
| Hub exports category_year.csv vs SPARQL (all rows) | every row of the three category_year.csv files | 6/6 | 50240/50240 = 100.0% [100.0–100.0] | – |

## Match rates per source and field

### Open Payments (live CMS Open Payments API)

Sample: 300 payments, seeded 20261209, stratified 5 program years × 4 amount bands × 15

| Field | matched / compared [95% CI] | n/a | mismatch classes |
|---|---|---|---|
| `amount_to_cent` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `change_type` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `device_category` | 343/343 = 100.0% [98.9–100.0] | 2 | – |
| `device_covered_indicator` | 345/345 = 100.0% [98.9–100.0] | 0 | – |
| `device_mention_count` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `device_name` | 333/333 = 100.0% [98.9–100.0] | 12 | – |
| `device_normalized_di` | 246/246 = 100.0% [98.5–100.0] | 99 | – |
| `device_pdi_reported` | 249/249 = 100.0% [98.5–100.0] | 96 | – |
| `device_pdi_status` | 345/345 = 100.0% [98.9–100.0] | 0 | – |
| `device_slots` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `device_type` | 345/345 = 100.0% [98.9–100.0] | 0 | – |
| `disputed` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `form_of_payment` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `manufacturer_id` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `manufacturer_name` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `nct` | 49/49 = 100.0% [92.7–100.0] | 251 | – |
| `payment_date` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `preclinical` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `present_in_graph` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `present_live` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `program_year` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `publication_date` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `recipient_category` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `related_product` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `study_name` | 297/297 = 100.0% [98.7–100.0] | 3 | – |
| `teaching_hospital_ccn` | 63/63 = 100.0% [94.3–100.0] | 237 | – |
| `teaching_hospital_id` | 6/63 = 9.5% [4.4–19.3] | 237 | our_defect 57 |

<details><summary>Mismatch evidence</summary>

**`teaching_hospital_id`** (57; first 8 shown, all in the JSON)

- {"record_id": "901711401", "live": "12674", "graph": "11289", "classification": "our_defect", "note": "graph keeps one CMS Teaching_Hospital_ID per CCN (first seen); CMS issues a new id every program year; raw snapshot = live"}
- {"record_id": "914545911", "live": "12676", "graph": "11292", "classification": "our_defect", "note": "graph keeps one CMS Teaching_Hospital_ID per CCN (first seen); CMS issues a new id every program year; raw snapshot = live"}
- {"record_id": "914562847", "live": "12672", "graph": "11287", "classification": "our_defect", "note": "graph keeps one CMS Teaching_Hospital_ID per CCN (first seen); CMS issues a new id every program year; raw snapshot = live"}
- {"record_id": "915609107", "live": "11369", "graph": "10001", "classification": "our_defect", "note": "graph keeps one CMS Teaching_Hospital_ID per CCN (first seen); CMS issues a new id every program year; raw snapshot = live"}
- {"record_id": "957882185", "live": "12118", "graph": "10745", "classification": "our_defect", "note": "graph keeps one CMS Teaching_Hospital_ID per CCN (first seen); CMS issues a new id every program year; raw snapshot = live"}
- {"record_id": "914496753", "live": "12671", "graph": "11286", "classification": "our_defect", "note": "graph keeps one CMS Teaching_Hospital_ID per CCN (first seen); CMS issues a new id every program year; raw snapshot = live"}
- {"record_id": "914578217", "live": "11566", "graph": "10198", "classification": "our_defect", "note": "graph keeps one CMS Teaching_Hospital_ID per CCN (first seen); CMS issues a new id every program year; raw snapshot = live"}
- {"record_id": "918815067", "live": "11604", "graph": "10241", "classification": "our_defect", "note": "graph keeps one CMS Teaching_Hospital_ID per CCN (first seen); CMS issues a new id every program year; raw snapshot = live"}

</details>

### Open Payments completeness (live device rows → graph)

Sample: 100 live device rows at seeded offsets (20 per year)

| Field | matched / compared [95% CI] | n/a | mismatch classes |
|---|---|---|---|
| `live_device_row_in_graph` | 100/100 = 100.0% [96.3–100.0] | 0 | – |

### Open Payments → GUDID links (FRINK + live AccessGUDID)

Sample: 200 of 2173 linked UDI identifiers + 41 of 41 unresolved usable DIs

| Field | matched / compared [95% CI] | n/a | mismatch classes |
|---|---|---|---|
| `accessgudid_live_found` | 200/200 = 100.0% [98.1–100.0] | 0 | – |
| `accessgudid_live_product_codes_equal_graph` | 199/200 = 99.5% [97.2–99.9] | 0 | changed_upstream_since_frink_snapshot 1 |
| `frink_device_equals_viaGudidDevice` | 194/200 = 97.0% [93.6–98.6] | 0 | our_defect 6 |
| `frink_identifierId_equals_normalizedDI` | 200/200 = 100.0% [98.1–100.0] | 0 | – |
| `frink_identifier_exists` | 200/200 = 100.0% [98.1–100.0] | 0 | – |
| `frink_product_codes_equal_graph_links` | 199/200 = 99.5% [97.2–99.9] | 0 | our_defect 1 |
| `unresolved:unresolved_di_absent_from_frink` | 41/41 = 100.0% [91.4–100.0] | 0 | – |
| `unresolved:unresolved_di_absent_from_live_gudid` | 41/41 = 100.0% [91.4–100.0] | 0 | – |

<details><summary>Mismatch evidence</summary>

**`accessgudid_live_product_codes_equal_graph`** (1; first 1 shown, all in the JSON)

- {"udi": "https://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/10886705013128", "di": "10886705013128", "graph": ["MBI"], "live": ["HTY", "JDR", "MAI", "MBI"], "frink": ["MBI"], "classification": "changed_upstream_since_frink_snapshot"}

**`frink_device_equals_viaGudidDevice`** (6; first 6 shown, all in the JSON)

- {"udi": "https://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/07630008435455", "classification": "our_defect", "note": "resolver follows single-valued ex:belongsToDevice; FRINK has several device records per DI via ex:hasIdentifier", "only_in_graph": [], "only_in_frink": ["https://bmedesign.org/medical-device-kg/id/udi/3b43c1bf-8c02-4c41-9981-dd585c1ad27c", "https://bmedesign.org/medical…
- {"udi": "https://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/07630008435479", "classification": "our_defect", "note": "resolver follows single-valued ex:belongsToDevice; FRINK has several device records per DI via ex:hasIdentifier", "only_in_graph": [], "only_in_frink": ["https://bmedesign.org/medical-device-kg/id/udi/5ea60171-ed25-4555-8139-a032810f49d6", "https://bmedesign.org/medical…
- {"udi": "https://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/10850014593039", "classification": "our_defect", "note": "resolver follows single-valued ex:belongsToDevice; FRINK has several device records per DI via ex:hasIdentifier", "only_in_graph": [], "only_in_frink": ["https://bmedesign.org/medical-device-kg/id/udi/bdcd57c4-6b9f-444a-a7a1-ac2766e21257"], "common": 1}
- {"udi": "https://bmedesign.org/medical-device-kg/id/udi-identifier/hibcc/b0046001300", "classification": "our_defect", "note": "resolver follows single-valued ex:belongsToDevice; FRINK has several device records per DI via ex:hasIdentifier", "only_in_graph": [], "only_in_frink": ["https://bmedesign.org/medical-device-kg/id/udi/21b819a3-4d64-4408-a806-17be71017c40"], "common": 1}
- {"udi": "https://bmedesign.org/medical-device-kg/id/udi-identifier/hibcc/b0046120050", "classification": "our_defect", "note": "resolver follows single-valued ex:belongsToDevice; FRINK has several device records per DI via ex:hasIdentifier", "only_in_graph": [], "only_in_frink": ["https://bmedesign.org/medical-device-kg/id/udi/7962e62a-2fe0-47d8-b858-57f73f3875d9"], "common": 1}
- {"udi": "https://bmedesign.org/medical-device-kg/id/udi-identifier/hibcc/b139wv1500a1", "classification": "our_defect", "note": "resolver follows single-valued ex:belongsToDevice; FRINK has several device records per DI via ex:hasIdentifier", "only_in_graph": [], "only_in_frink": ["https://bmedesign.org/medical-device-kg/id/udi/b858b9ad-f74b-487f-a672-963629c6bb01"], "common": 1}

**`frink_product_codes_equal_graph_links`** (1; first 1 shown, all in the JSON)

- {"udi": "https://bmedesign.org/medical-device-kg/id/udi-identifier/hibcc/b139wv1500a1", "classification": "our_defect", "note": "same cause: product code of a second device record sharing the DI is missed", "only_in_graph": [], "only_in_frink": ["KDQ"], "common": 1}

</details>

### device_cyber CVEs (live NVD API 2.0 + live CISA KEV)

Sample: all 532 of 532 CVEs

| Field | matched / compared [95% CI] | n/a | mismatch classes |
|---|---|---|---|
| `in_nvd` | 532/532 = 100.0% [99.3–100.0] | 0 | – |
| `kev_date_added` | 12/12 = 100.0% [75.8–100.0] | 0 | – |
| `kev_flag` | 532/532 = 100.0% [99.3–100.0] | 0 | – |
| `nvd_cvss_v3_max_base_score` | 532/532 = 100.0% [99.3–100.0] | 0 | – |
| `nvd_cwe_set` | 532/532 = 100.0% [99.3–100.0] | 0 | – |
| `nvd_published` | 532/532 = 100.0% [99.3–100.0] | 0 | – |
| `nvd_status` | 532/532 = 100.0% [99.3–100.0] | 0 | – |
| `nvd_unchanged_since_snapshot` | 532/532 = 100.0% [99.3–100.0] | 0 | – |

### device_cyber advisories (cisagov/CSAF, pinned commit and HEAD)

Sample: all 193 advisories × 2 commits

| Field | matched / compared [95% CI] | n/a | mismatch classes |
|---|---|---|---|
| `head:advisory_id` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:affected_product_leaves` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:current_release_date` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:cve_set` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:cvss_scores_and_vectors` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:cwe_per_cve` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:document_version` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:file_exists` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:initial_release_date` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:known_affected_edges` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:product_names` | 192/193 = 99.5% [97.1–99.9] | 0 | our_defect 1 |
| `head:remediation_count` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:revision_count` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:title` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `head:vendor_names` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:advisory_id` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:affected_product_leaves` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:current_release_date` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:cve_set` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:cvss_scores_and_vectors` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:cwe_per_cve` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:document_version` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:file_exists` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:initial_release_date` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:known_affected_edges` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:product_names` | 192/193 = 99.5% [97.1–99.9] | 0 | our_defect 1 |
| `pinned:remediation_count` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:revision_count` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:title` | 193/193 = 100.0% [98.0–100.0] | 0 | – |
| `pinned:vendor_names` | 193/193 = 100.0% [98.0–100.0] | 0 | – |

<details><summary>Mismatch evidence</summary>

**`head:product_names`** (1; first 1 shown, all in the JSON)

- {"advisory": "ICSMA-20-343-01", "csaf": "<106 items>", "graph": "<105 items>", "missing_in_graph": ["discovery xr656+"], "extra_in_graph": [], "classification": "our_defect", "note": "same as pinned (HEAD = pinned commit)"}

**`pinned:product_names`** (1; first 1 shown, all in the JSON)

- {"advisory": "ICSMA-20-343-01", "csaf": "<106 items>", "graph": "<105 items>", "missing_in_graph": ["discovery xr656+"], "extra_in_graph": [], "classification": "our_defect", "note": "product slug collision: 'Discovery XR656+' and 'Discovery XR656' share product/ge_healthcare/discovery_xr656"}

</details>

### hc_incidents incidents (fresh Health Canada extract)

Sample: 300 incidents, seeded 20261209

| Field | matched / compared [95% CI] | n/a | mismatch classes |
|---|---|---|---|
| `awareness_date` | 298/298 = 100.0% [98.7–100.0] | 2 | – |
| `codes_deviceProblem` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `codes_healthEffect` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `codes_investigationConclusion` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `codes_investigationFinding` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `codes_investigationMethod` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `codes_unspecifiedCode` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `company_ids` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `company_label_is_most_frequent_name` | 625/625 = 100.0% [99.4–100.0] | 0 | – |
| `company_roles` | 625/625 = 100.0% [99.4–100.0] | 0 | – |
| `company_submitter` | 625/625 = 100.0% [99.4–100.0] | 0 | – |
| `device_ids` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `device_pref_name_code` | 318/318 = 100.0% [98.8–100.0] | 0 | – |
| `device_risk_class` | 312/312 = 100.0% [98.8–100.0] | 6 | – |
| `device_risk_class_recorded` | 318/318 = 100.0% [98.8–100.0] | 0 | – |
| `device_trade_name` | 318/318 = 100.0% [98.8–100.0] | 0 | – |
| `device_usage_specialty` | 318/318 = 100.0% [98.8–100.0] | 0 | – |
| `flag_batchForeign` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `flag_mandatory` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `flag_recallLinked` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `flag_summaryReport` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `flag_voluntary` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `hazard_severity` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `incident_date` | 174/174 = 100.0% [97.8–100.0] | 126 | – |
| `incident_type` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `mandatory_report_days` | 284/284 = 100.0% [98.7–100.0] | 16 | – |
| `manufacturer_shortcut` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `present_in_graph` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `receipt_date` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `receipt_year` | 300/300 = 100.0% [98.7–100.0] | 0 | – |
| `region_of_occurrence` | 300/300 = 100.0% [98.7–100.0] | 0 | – |

### hc_incidents whole-table aggregates

Sample: all 327,430 incidents (whole tables)

| Field | matched / compared [95% CI] | n/a | mismatch classes |
|---|---|---|---|
| `incident_devices_per_risk_class` | 5/5 = 100.0% [56.6–100.0] | 0 | – |
| `incidents_per_receipt_year` | 29/29 = 100.0% [88.3–100.0] | 0 | – |
| `incidents_per_severity` | 6/6 = 100.0% [61.0–100.0] | 0 | – |
| `incidents_per_type` | 10/10 = 100.0% [72.2–100.0] | 0 | – |
| `incidents_per_year_and_severity` | 143/143 = 100.0% [97.4–100.0] | 0 | – |
| `no_implausible_dates_in_graph` | 0/1 = 0.0% [0.0–79.3] | 0 | our_defect 1 |
| `totals` | 11/11 = 100.0% [74.1–100.0] | 0 | – |

<details><summary>Mismatch evidence</summary>

**`no_implausible_dates_in_graph`** (1; first 1 shown, all in the JSON)

- {"detail": {"awarenessDate": {"count": 14, "min": "2026-09-04", "max": "2030-11-20"}, "incidentDate": {"count": 8, "min": "2026-09-04", "max": "2029-04-30"}}, "classification": "our_defect", "note": "dates after the extract's last receipt date kept without a flag"}

</details>

### Published numbers (README / EDA / DECISIONS) vs graph now

Sample: 32 published numbers + 15 benchmark gold queries

| Field | matched / compared [95% CI] | n/a | mismatch classes |
|---|---|---|---|
| `benchmark_gold:device_cyber` | 5/5 = 100.0% [56.6–100.0] | 0 | – |
| `benchmark_gold:hc_incidents` | 2/2 = 100.0% [34.2–100.0] | 0 | – |
| `benchmark_gold:hub` | 5/5 = 100.0% [56.6–100.0] | 0 | – |
| `benchmark_gold:open_payments` | 3/3 = 100.0% [43.9–100.0] | 0 | – |
| `claims:device_cyber` | 11/12 = 91.7% [64.6–98.5] | 0 | doc_stale 1 |
| `claims:hc_incidents` | 8/9 = 88.9% [56.5–98.0] | 0 | doc_nuance 1 |
| `claims:open_payments` | 11/11 = 100.0% [74.1–100.0] | 0 | – |

<details><summary>Mismatch evidence</summary>

**`claims:device_cyber`** (1; first 1 shown, all in the JSON)

- {"id": "cy-triples", "where": "s4 note / memo (N-Triples only; Fuseki also loads ontology.ttl + void.ttl)", "claim": "119,853 instance triples", "published": "119853", "graph_now": "119994", "classification": "doc_stale", "note": "'119,853 triples' counts N-Triples lines of build 20261208T231047Z incl. 132 duplicate lines (119,721 distinct); current build has 120,126 lines / 119,994 distinct"}

**`claims:hc_incidents`** (1; first 1 shown, all in the JSON)

- {"id": "hc-class0", "where": "sources/hc_incidents/DECISIONS.md:16", "claim": "7,211 class-0 rows, no riskClass", "published": "7211", "graph_now": "7186", "classification": "doc_nuance", "note": "DECISIONS counts 7,211 raw rows; 25 of them repeat an (incident, device) pair, so the graph has 7,186 class-0 incident-devices"}

</details>

### Hub exports category_year.csv vs SPARQL (all rows)

Sample: every row of the three category_year.csv files

| Field | matched / compared [95% CI] | n/a | mismatch classes |
|---|---|---|---|
| `device_cyber` | 1276/1276 = 100.0% [99.7–100.0] | 0 | – |
| `device_cyber:graph_code_years_missing_from_csv` | 1/1 = 100.0% [20.7–100.0] | 0 | – |
| `hc_incidents` | 44776/44776 = 100.0% [100.0–100.0] | 0 | – |
| `hc_incidents:graph_code_years_missing_from_csv` | 1/1 = 100.0% [20.7–100.0] | 0 | – |
| `open_payments` | 4185/4185 = 100.0% [99.9–100.0] | 0 | – |
| `open_payments:graph_code_years_missing_from_csv` | 1/1 = 100.0% [20.7–100.0] | 0 | – |

## Earlier builds audited in this session

The owners rebuilt and reloaded hc_incidents and device_cyber on :3040 while this audit ran. The tables above are for the builds loaded at the end; these are the fields that were below 100% on the earlier builds (full results kept in the work directory, `results_prev/`).

- `device_cyber.20261208T231047Z.json` (build 20261208T231047Z): `{"cves:nvd_cwe_set": "498/532", "advisories:head:product_names": "192/193", "advisories:pinned:product_names": "192/193"}`
- `hc_incidents.20261208T220405Z.json` (build 20261208T220405Z): `{"aggregates:no_implausible_dates_in_graph": "0/1"}`

## Context numbers

- **open_payments**: `{"graph_payments": 449559, "count_reconciliation": {"2021": {"live": 96525, "graph": 96525, "diff": 0}, "2022": {"live": 90654, "graph": 90654, "diff": 0}, "2023": {"live": 86364, "graph": 86364, "diff": 0}, "2024": {"live": 82308, "graph": 82308, "diff": 0}, "2025": {"live": 93708, "graph": 93708, "diff": 0}}, "sample_strata": {"(2021, '10k_100k')": 15, "(2021, '1k_10k')": 15, "(2021, 'ge_100k')": 15, "(2021, 'lt_1k')": 15, "(2022, '10k_100k')": 15, "(2022, '1k_10k')": 15, "(2022, 'ge_100k')": 15, "(2022, 'lt_1k')": 15, "(2023, '10k_100k')": 15, "(2023, '1k_10k')": 15, "(2023, 'ge_100k')": 15, "(2023, 'lt_1k')": 15, "(2024, '10k_100k')": 15, "(2024, '1k_10k')": 15, "(2024, 'ge_100k')": 15, "(2024, 'lt_1k')": 15, "(2025, '10k_100k')": 15, "(2025, '1k_10k')": 15, "(2025, 'ge_100k')": 15, "(2025, 'lt_1k')": 15}, "cms_datasets": {"2019": {"id": "713a6016-1930-4a0c-b7c2-3e3de4f244c5", "modified": "2026-06-30"}, "2020": {"id": "9c248e7e-7c7f-478b-ab84-ce0919d72c1c", "modified": "2026-06-30"}, "2021": {"id": "ce1d28dd-0094-5060-a036-580329439600", "modified": "2026-06-30"}, "2022": {"id": "fdc3c773-018a-412c-8a81-d7b8a13a037b", "modified": "2026-06-30"}, "2023": {"id": "ec9521bf-9d97-4603-814c-f4132d34bc4f", "modified": "2026-06-30"}, "2024": {"id": "2f15cb85-8887-4dcc-a318-1f8ec1d815b3", "modified": "2026-06-30"}, "2025": {"id": "f0d1de67-6852-4093-a036-c9328c256a05", "modified": "2026-06-30"}}, "graph_run_id": "20261208T222611Z", "http_stats": {"requests": 116, "retries": 0, "ht…`
- **device_cyber_cves**: `{"kev_catalog_version": "2026.12.08", "kev_live_count": 1815, "nvd_http": {"requests": 0, "retries": 0, "http_429": 0}, "vector_agreement_informational": {"csaf_v3_vector_in_nvd_v3_vectors": {"compared": 502, "matched": 195, "match_rate": 0.388446, "wilson95": [0.3468, 0.4318], "not_applicable": 30, "examples": [{"cve": "CVE-2004-2761", "csaf": ["CVSS:3.0/AV:N/AC:H/PR:N/UI:N/S:U/C:N/I:L/A:N"], "nvd": ["CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"], "classification": "source_data_quirk (CISA and NVD score independently)"}, {"cve": "CVE-2005-1794", "csaf": ["CVSS:3.0/AV:N/AC:L/PR:N/UI:N/S:U/C:L/I:L/A:N"], "nvd": ["CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:N"], "classification": "source_data_quirk (CISA and NVD score independently)"}, {"cve": "CVE-2008-4250", "csaf": ["CVSS:3.0/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"], "nvd": ["CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"], "classification": "source_data_quirk (CISA and NVD score independently)"}, {"cve": "CVE-2015-1635", "csaf": ["CVSS:3.0/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"], "nvd": ["CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"], "classification": "source_data_quirk (CISA and NVD score independently)"}, {"cve": "CVE-2016-1181", "csaf": ["CVSS:3.0/AV:L/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N"], "nvd": ["CVSS:3.0/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:H"], "classification": "source_data_quirk (CISA and NVD score independently)"}]}}}`
- **device_cyber_advisories**: `{"pinned_commit": "3969dc434a1224978627da9e898eb5864407f076", "head_commit": "3969dc434a1224978627da9e898eb5864407f076", "head_equals_pinned": true, "icsma_files_at_head": 193}`
- **hc_incidents**: `{"newer_extract_published": false, "rows": {"INCIDENT": 327430, "INCIDENT_DEVICE": 350299, "INCIDENT_COMPANY": 680800, "INCIDENT_PATIENT_DEVICE_CODE": 2266549, "PATIENT_DEVICE_CODE_TABLE": 1893, "PREF_NAME_CODE_TABLE": 2647}, "pandas_equals_line_count": {"INCIDENT": true, "INCIDENT_DEVICE": true, "INCIDENT_COMPANY": true, "INCIDENT_PATIENT_DEVICE_CODE": true, "PATIENT_DEVICE_CODE_TABLE": true, "PREF_NAME_CODE_TABLE": true}, "graph_run_id": "20261209T011432Z", "download": {"sha256": "400acc9c23a069d86c4eec9dfa34206fbac4b0123a416a5f8931acca62880a0b", "last_modified": "Thu, 01 Oct 2026 17:05:19 GMT", "etag": "\"1407546-65cca6ba0853e\"", "extract_folder_dates": ["2026-07-31"], "downloaded_at": "2026-12-09T02:08:54Z"}}`
- **hc_incidents_aggregates**: `{"implausible_dates_in_graph": {"by_property": {"awarenessDate": {"count": 14, "min": "2026-09-04", "max": "2030-11-20"}, "incidentDate": {"count": 8, "min": "2026-09-04", "max": "2029-04-30"}}, "latest_receipt_date_in_extract": "2026-07-29"}, "duplicate_incident_device_rows": {"rows": 118, "pairs": 59, "pairs_whose_rows_differ": 59}}`
- **hub_exports**: `{"open_payments": {"csv": "/srv/medical-device-kg/work/device-research-kg/open_payments/out/20261208T222611Z/category_year.csv", "rows": 4185}, "hc_incidents": {"csv": "/srv/medical-device-kg/work/device-research-kg/hc_incidents/out/20261209T011432Z/category_year.csv", "rows": 44776}, "device_cyber": {"csv": "/srv/medical-device-kg/work/device-research-kg/device_cyber/out/20261209T004108Z/category_year.csv", "rows": 1276}}`

## Defects, most serious first

| # | Severity | Source | Defect | Classification | Evidence |
|---|---|---|---|---|---|
| 1 | medium | open_payments | Investigator names inside free-text study names | our_defect | whole-graph scan (18.8 M lines, 6 min 21 s, no lock): 78 study nodes whose op:studyName, rdfs:label and core:sourceRecordId contain the full name of a principal investigator or covered recipient from the raw rows (typical form '… - Dr. <first> <last>'). 0 NPIs (109 raw hits were CMS Record_IDs that equal an NPI numerically), 0 street addresses; no personal predicate exists |
| 2 | medium | open_payments | cmsTeachingHospitalId holds one year's CMS id per hospital | our_defect | 57/63 sampled hospital payments: live and raw Teaching_Hospital_ID ≠ graph (e.g. record 901711401: 12674 vs 11289). Raw CSVs: 814 of 959 CCNs have several ids, 0 of 3,567 ids span two program years |
| 3 | medium | hc_incidents | Future awareness/incident dates kept without the documented flag | our_defect | build 20261209T011432Z: 22 values after the extract's last receipt date (awarenessDate 14, incidentDate 8; 2026-09-04 … 2030-11-20); at least one awarenessDate is eight years after its own receipt date. Build 20261208T220405Z additionally had pre-1900 dates (years 0005, 0202, 0222): 27 in total |
| 4 | medium | device_cyber | nvdWeakness dropped NVD's retired CWE ids (fixed in current build) | our_defect | build 20261208T231047Z: 34/532 CVEs lost CWE-255 (21), CWE-310 (7), CWE-264 (3), CWE-16, CWE-17, CWE-388 (1 each); 26 CVEs had no NVD weakness at all although NVD lists one (e.g. CVE-2001-1594). Build 20261209T004108Z: 532/532 match |
| 5 | low | device_cyber | Product slug collision merges 'Discovery XR656+' into 'Discovery XR656' | our_defect | ICSMA-20-343-01: CSAFPID-00046 and CSAFPID-00047 both point to product/ge_healthcare/discovery_xr656; the '+' model's name is absent from the graph (192/193 advisories match on product names, both builds) |
| 6 | low | open_payments | GUDID link follows only ex:belongsToDevice, missing other device records that share the DI | our_defect | all 2,173 linked UDI identifiers checked on FRINK: 42 are shared by 2-3 device records (ex:hasIdentifier) and the graph keeps one; 4 DIs miss a product code (00846468084011 ODP, 00860006566715 OWW, 00860006566708 OWW, HIBCC B139WV1500A1 KDQ) |
| 7 | low | hc_incidents | Repeated (incident, device) rows collapsed first-wins, dropping alternate trade names | our_defect | 59 pairs (118 rows) in INCIDENT_DEVICE; every pair differs only in TRADE_NAME, so 59 trade names are not in the graph |
| 8 | info | device_cyber | Published triple count counts duplicate N-Triples lines | doc_nuance | build 20261208T231047Z: 119,853 lines, 119,721 distinct triples (132 duplicate lines, 112 of them nvdWeakness); current build 120,126 lines / 119,994 distinct |
| 9 | info | open_payments | One GUDID DI gained product codes upstream after the FRINK snapshot | changed_upstream | DI 10886705013128: graph and FRINK (2026-10-10) list MBI; live AccessGUDID lists HTY, JDR, MAI, MBI |

- **Investigator names inside free-text study names** — CMS's Name_of_Study is free text and companies often put the investigator's name in it. The graph has no recipient or investigator field, but the README / validate `tells_us` claim that no individual's name is present is not true for these values, and the NPI-only guard cannot see them. Either redact names found in the same row's PI/recipient columns from the study name (keep the rest), or document the exception. The study IRIs are listed in independent_audit.json (context → open_payments → privacy_scan); the names themselves are not reproduced in the report.
- **cmsTeachingHospitalId holds one year's CMS id per hospital** — transform.py:140 `th_ids.setdefault(ccn, hospital_cms_id)` keeps the first payment's id. CMS reissues Teaching_Hospital_ID every program year, so for most payments the id that CMS reports is absent from the graph and the stored one only identifies the hospital in one year. Fix: keep the reported id on the payment (or every (id, year) pair on the hospital) and say in the ontology that the id is per program year.
- **Future awareness/incident dates kept without the documented flag** — The pre-1900 dates were fixed between builds; the future ones remain. validate.py says future dates are 'kept, flagged' but no flag property exists, and the check is warn-only against a hard-coded 2026-12-31. Either drop them like other impossible dates (DECISIONS D3) or emit an explicit quality flag and count it.
- **nvdWeakness dropped NVD's retired CWE ids (fixed in current build)** — Graph ≠ the builder's own NVD snapshot = live NVD, so this was a transform defect, not an upstream change. It was only a validation warning. Already fixed; recorded because the validator would not catch a regression (see weaknesses).
- **Product slug collision merges 'Discovery XR656+' into 'Discovery XR656'** — Slugging strips '+', so two distinct CSAF products become one product node (DECISIONS D6 keys products by vendor + slug). Keep a disambiguating suffix or key by the normalised name with '+' spelled out.
- **GUDID link follows only ex:belongsToDevice, missing other device records that share the DI** — resolve.py:28 uses the single-valued forward edge. Query `?d ex:hasIdentifier ?u` instead (or as well) and emit a ProductCodeLink per distinct code.
- **Repeated (incident, device) rows collapsed first-wins, dropping alternate trade names** — Assert repeated rows are identical before collapsing, or keep every TRADE_NAME (e.g. as alternate names). Also explains DECISIONS' 7,211 class-0 rows vs 7,186 in the graph.
- **Published triple count counts duplicate N-Triples lines** — Harmless for the store, but documented counts and any line-based reconciliation are off by the duplicates; de-duplicate on write or count distinct triples.
- **One GUDID DI gained product codes upstream after the FRINK snapshot** — Not a defect of this build; refreshes with the next FRINK snapshot.

## Validation weaknesses (adversarial review of each validate.py)

Read-only review of each source's validate.py, its guard and competency queries, and common/validate.py, at main 17d0e8a. 'Verified' = I re-read the cited lines myself, or the live audit reproduced the effect. Line numbers are at main 17d0e8a; hardening branches may have moved them.

| # | Severity | Source | Weakness | Where | Stronger check | Verified |
|---|---|---|---|---|---|---|
| 1 | high | all (common) | `ValidationReport.passed` treats `skip` as success for steps 1-4, and a `None` result is a skip. A missing riot binary, or FRINK being unreachable (all three sources turn network errors into None), still lets a run load. | common/validate.py:107-112, 73 | A required check that returns None fails unless an explicit, recorded ALLOW_SKIP=<check> is set. | code read |
| 2 | high | open_payments | No per-record comparison against the raw rows. Step 3 reconciles only per-year totals (rows, mentions, USD), which are invariant to swapped or mis-parsed dates, manufacturers, hospitals, NCTs, forms or PDIs on individual payments. | sources/open_payments/validate.py:329-360 | A seeded per-record comparison (at least 2,000 Record_IDs, read with the stdlib csv module) of every kept field, with 100% equality required. This audit's op_audit.compare_payment is a template. | code read; the audit's 300-payment comparison found cmsTeachingHospitalId wrong for 57 of 63 hospital payments, which per-year totals cannot see |
| 3 | high | open_payments | Competency queries (step 6) are `required=False` and `passed` never looks at step 6, so a wrong total in q01/q06/q07/q14/q16 only becomes `warn`. The README lists them as validation. | sources/open_payments/validate.py:233; common/validate.py:107-112 | Make step 6 part of `passed` and every query with `first_row_equals` required. | code read |
| 4 | high | open_payments | The hub export category_year.csv is checked for shape only (codes x years, zeros present). `payments`, `amount_usd`, `studies` and `manufacturers` are never compared with the graph. | sources/open_payments/validate.py:423-438 | Recompute every row with one grouped SPARQL query over distinct (payment, code) pairs and require exact equality on all 4,185 rows. This audit's export_audit.py does it. | code read; see hub-export results above |
| 5 | high | open_payments | The personal-data guard counts only literals whose whole value equals a raw NPI. An NPI or an investigator's name inside a longer study or product name is not detected, yet `tells_us` claims no individual's NPI or name field is present. The predicate-name regex cannot fire because the vocabulary is controlled. | sources/open_payments/validate.py:52-53, 160-176, 515 | Token-level scan of every literal for raw NPIs (10-digit tokens) and for investigator/recipient full names (first+last, both orders), held in memory; 0 hits required or a reviewed allow-list. This audit's op_audit.privacy_scan does it. | code read; the audit's token-level scan found 78 study names carrying an investigator's full name that this guard passes |
| 6 | high | hc_incidents | 'Raw counts == SPARQL counts' takes the raw side from transform_stats.json, computed in the transform process from the same read_dsv dataframes, so a parsing or code-type mapping error would be identical on both sides. | sources/hc_incidents/validate.py:288-291, 369; transform.py:369-398 | Recount at validation time without extract.py (line counts, csv module) and compare exactly, as this audit does (all aggregates match). | code read |
| 7 | high | hc_incidents | The date checks read the raw file with pandas (which rejects years before 1677), while the transform keeps any date that `date.fromisoformat` accepts. The check is labelled 'invalid ones dropped, D3' and is warn-only, so impossible dates reached the graph unnoticed. | sources/hc_incidents/validate.py:346-353; transform.py:65-72; DECISIONS.md D3 | Required SPARQL check on the graph: no receipt/awareness/incident date before 1990 (or before 1900) and none after the extract's last receipt date, except an explicit reviewed list. | audit: build 20261208T220405Z had 27 implausible date values (years 0005, 0202, 0222 and future dates up to 2030); build 20261209T011432Z drops the pre-1900 ones but keeps 22 future dates, still unflagged |
| 8 | high | hc_incidents | category_year.csv (44,776 rows) is compared with SPARQL only for one code (FRN, q03) and the death totals of the top-15 codes (q05); potential_death_injury, recall_linked, the conclusion columns and every other code are never compared. | sources/hc_incidents/validate.py:190-203 | Grouped SPARQL per (code, year) for every numeric column, exact equality on all rows (this audit covers incidents, deaths, injuries, potential_death_injury, recall_linked). | reviewer, spot-checked |
| 9 | high | device_cyber | The 'independent' reconciliation imports the transform's own modules (csaf, cwe, frink, linking, transform) and calls the same functions, so a parser omission, severity-banding error or vendor canonicalisation error is reproduced on both sides. README line 28 even says the same parser is used. | sources/device_cyber/validate.py:18-25, 64-117 | A plain-json recount that imports nothing from the source, as this audit's compare.csaf_extract (all 193 advisories match on 14 fields except one merged product). | code read |
| 10 | high | device_cyber | category_year.csv (1,276 rows) is never read by validate.py. | sources/device_cyber/validate.py (absent); transform.py:480-481 | Recompute advisories, CVEs and KEV counts per (code, year) by SPARQL and require equality (this audit's export_audit.py). | code read |
| 11 | medium | open_payments | The 'independent' raw recount reuses records.py's slot templates and device-type set, and the same pandas read_csv settings as the transform, so a wrong device-type rule or a CSV quoting problem would drop rows on both sides. | sources/open_payments/validate.py:128-150 | Count rows with the stdlib csv module and build the device-type set from a fresh value_counts; also compare per-year device-row counts with the CMS datastore count API, as this audit does. | code read; live counts match (see count_reconciliation) |
| 12 | medium | open_payments | Entity counts (manufacturers, hospitals, studies, products, distinct lookup ids) are compared with the transform's own raw_stats.json, not recounted. | sources/open_payments/validate.py:244, 361-382 | Recount distinct manufacturer IDs, CCNs, NCTs and usable PDIs from the raw CSVs in the recount pass. | reviewer, spot-checked |
| 13 | medium | open_payments | PDI resolution threshold is 95% of distinct ids while 98.15% (and 99.93% of mentions) is observed, and it is computed from transform stats, not the graph. Product-code links are only counted; FRINK checks only that each UDI node exists. | sources/open_payments/validate.py:44-46, 385-396, 405-407, 466 | Distinct >= 0.98 and mentions >= 0.998 computed by SPARQL; for every UDI re-derive identifierId and product codes on FRINK and require set equality with the ProductCodeLinks (this audit: 200-link sample). | code read |
| 14 | medium | open_payments | Several checks are literal `True` or warn-only: PDI distribution, payments reaching a product code, NCT -> clinical-trials-kg rate, bad dates (<= 5, warn). resolve.py swallows an unavailable :3032, so losing every publication link would still pass. | sources/open_payments/validate.py:306-326, 413-422, 439-449; resolve.py:106 | Required floors near observed values (NCT rate >= 0.93, publication links >= 0.98 x previous run, payments with code >= 0.70) and an explicit list of known bad dates. | reviewer, spot-checked |
| 15 | medium | open_payments | expected.json says its values come from the EDA pass, but eda_scan.py does not compute the q06/q07/q16 figures (per-manufacturer and per-hospital totals, devices-per-payment histogram); they were probably copied from the graph. | sources/open_payments/queries/expected.json:2; eda/eda_scan.py:247-253 | Generate those expectations with a standalone script over the raw CSVs and commit script and output. | reviewer; origin unverified |
| 16 | medium | hc_incidents | The future-date check compares with the hard-coded literal 2026-12-31, is warn-only, and says 'kept, flagged' although no flag property exists. | sources/hc_incidents/validate.py:354-356 | Compare with the extract's max RECEIPT_DT / folder date and either require 0 or emit an explicit quality flag whose count is reconciled. | code read |
| 17 | medium | hc_incidents | No per-record field comparison; the 59 repeated (incident, device) rows are collapsed first-wins without checking they are identical. | sources/hc_incidents/transform.py:314-316 | Seeded per-incident field comparison; assert repeated rows are identical or keep every trade name. | audit: all 59 repeated pairs differ in TRADE_NAME, so 59 alternate trade names are dropped |
| 18 | medium | hc_incidents | Link coverage threshold 0.70 (observed 0.7347) is computed from pref_code_links.csv, not the graph; the FRINK target check returns None on any exception, which is a passing skip, and uses the CSV's codes. | sources/hc_incidents/validate.py:394-422, 489-512 | Compute coverage by SPARQL with a floor near the observed value; take target IRIs from the graph; fail (or use the committed FRINK snapshot) when FRINK is unreachable. | code read |
| 19 | medium | hc_incidents | Competency 'raw' sides for q01/q03/q05/q14 come from extract.py, category_year.csv or pref_code_links.csv; snapshot mismatches are computed but do not change the status; 14 of 19 queries only need >= 1 row. | sources/hc_incidents/validate.py:171-203, 255-257 | Make snapshot mismatch a failure (or a reviewed diff) and compute the raw sides without the transform's modules. | reviewer, spot-checked |
| 20 | medium | device_cyber | Per-CVE NVD-derived fields (nvdCvssV3, nvdPublished, nvdWeakness, kevDateAdded, maxCvssV3) are never reconciled; only sums and bucket counts are, which are invariant to swaps between CVEs. | sources/device_cyber/validate.py:81-97, 132 | Per-CVE equality against the raw NVD JSON and KEV feed for all 532 CVEs (this audit does it against live NVD with the snapshot as tie-breaker). | code read; audit found build 20261208T231047Z dropped retired CWE ids from nvdWeakness on 34 CVEs (fixed in 20261209T004108Z) - no validator check noticed it |
| 21 | medium | device_cyber | Step-5 link precision is recorded with ok=True hard-coded, so any precision (even 10%) is a pass once verdicts exist. | sources/device_cyber/validate.py:374 | ok = Wilson lower bound >= the agreed target (e.g. 0.80), required once verdicts exist. | code read |
| 22 | medium | device_cyber | Three identifier checks accept `valid_rate in (1.0, None)`, so zero linked codes, zero DIs or zero CPEs pass. | sources/device_cyber/validate.py:250-268 | Require checked >= a floor (e.g. 0.9 x previous run) and valid_rate == 1.0. | code read |
| 23 | medium | device_cyber | NVD resolution (>= 95%) is warn-only; if the NVD fetch failed entirely both raw and graph sides would be 0 and reconcile. Link-target checks for labelers/devices are tautological (candidates come from the same snapshot) and the live FRINK check is skipped offline or on any exception. | sources/device_cyber/validate.py:165-183, 296-352 | NVD rate required >= 0.99; explicit allow-list for the 6 retired CWEs; live FRINK check required for production runs. | code read (336-341) |
| 24 | medium | all (common) | `reconcile({}, {})` passes (`all([])` is True), so an empty raw side reconciles; `warn` never gates, and many checks pass a literal True. | common/validate.py:268-283, 74 | ok = bool(rows) and all(...); a fixed non-empty expected key set; informational numbers under a separate `metrics` key instead of fake checks. | code read |
| 25 | low | open_payments | Identifier checks are tautological (the transform can only emit ids that passed the same functions); SHACL runs on 1,500 of 449,559 payments; `verbatim_occurrences` counts every 'Device' literal (583,553). | sources/open_payments/validate.py:178-203, 272-305, 488 | Replace with checks against external truth; run the key shape constraints as full-graph SPARQL counts; count only op:reportedPDI objects. | reviewer, spot-checked |
| 26 | low | hc_incidents | Most guards re-assert the transform's construction rules (risk class range, resolvedTo, link-status vs confidence) and cannot fail; SHACL runs on incidents with id % 997 == 0 (~0.1%, not random). | sources/hc_incidents/validate.py:60-107, 263-281 | Keep as regression guards but add an independent link-quality check and full-graph shape counts. | reviewer |
| 27 | low | device_cyber | Informational link-coverage checks are literal True; `affects`/`appliesTo` edges are silently skipped for unknown product ids and never reconciled; the privacy guard covers only e-mails; docs say 18 competency queries ran, 17 ran offline (q04 is endpoint-only). | sources/device_cyber/validate.py:361-364; transform.py:289, 316 | Floors near observed values; reconcile affects with known_affected references (this audit: 193/193 advisories match exactly). | reviewer; affects completeness verified by the audit |
| 28 | low | all (common) | The vocabulary check allow-lists the whole core/ and medical-device-kg/ns/ namespaces and checks only predicates and rdf:type objects, so a typo'd core predicate or individual passes; .ttl files are scanned with an N-Triples regex. count() helpers return 0 when a query returns no row; SHACL Warning-severity results never fail. | common/validate.py:38-52, 169, 191; sparql.py:95-100 | Explicit term lists, parse .ttl with rdflib, raise on empty count results, track warning counts. | reviewer |
| 29 | low | hc_incidents | No check relates the three dates: 725 incidents have incidentDate after receiptDate (2016-10-27 … 2029-04-30). Some may be source typos; awarenessDate after receipt (2,281) can be legitimate when Health Canada informs the manufacturer. | sources/hc_incidents/validate.py (absent) | Warn with counts on incidentDate > receiptDate and fail on any date after the extract date. | audit SPARQL on build 20261209T011432Z |

Checked and **not** a weakness:

- Reviewer suspected riot reports ill-formed typed literals only as WARN with exit 0, so common/validate.py:139 would miss them. Tested on the VM with riot 5.2.0: `"abc"^^xsd:decimal` and `"2019-02-30"^^xsd:date` give WARN lines and exit code 1, so the existing check catches them. (A lexically valid but implausible date such as 0005-12-27 is not caught by riot; see the hc_incidents date weakness.)
- reconcile() is exact by default (rel_tol = abs_tol = 0) in all three sources; no tolerance is hiding differences.

## Method and limits

- Code: everything under eval/audit/ was written for this audit. It imports nothing from sources/ or common/ (a unit test enforces this) and reads the graphs only through SELECT queries on Fuseki :3040 (the client refuses update keywords).
- Sampling: seed 20261209. Open Payments: 300 payments stratified 5 program years x 4 amount bands (<1k, 1k-10k, 10k-100k, >=100k) x 15; reverse completeness sample of 20 seeded offsets per year in the live device-row result set. GUDID: 200 seeded linked UDI identifiers plus 60 unresolved usable DIs. hc_incidents: 300 seeded incidents. device_cyber: all 532 CVEs and all 193 advisories (no sampling).
- Upstream sources were fetched live on 2026-12-08/09 (UTC): CMS Open Payments datastore API (dataset ids from the metastore, all modified 2026-06-30), FRINK medical-device-kg SPARQL and AccessGUDID v3 lookup, NVD API 2.0 (6.5 s between requests, no key), CISA KEV JSON, cisagov/CSAF raw files at the pinned commit and at HEAD (git ls-remote), and the Health Canada MDI extract.zip into a new empty folder, parsed with pandas (sep='|', every column as string, no NA conversion).
- Classification of a mismatch: `changed_upstream` when graph == the builder's raw snapshot != live; `our_defect` when graph != snapshot (or != live with no upstream change); `source_quirk` when the source itself is inconsistent and the graph follows a documented rule; `audit_artifact` for a fault in this audit's own query or comparison (kept visible, not counted as a defect).
- Polite access: one client per API with a minimum interval, retries with exponential back-off honouring Retry-After on 429/5xx; CMS queries batched 50 Record_IDs per request; every response cached by request hash under the work directory so re-runs do not re-hit the APIs (use --refresh to force).
- Privacy: CMS requests list only non-personal columns (no recipient or principal-investigator columns are requested or stored). The personal-data scan reads recipient/PI values from the builder's raw CSVs in memory only and reports counts, predicates and subject IRIs, never the values. Health Canada data stays on the VM; nothing was uploaded anywhere. The whole-graph scan streams the raw CSVs (pandas, in chunks) and the N-Triples once in one nice'd process (18.8 M lines in about 6.5 min, 0.65 GB peak) and does not take the VM's heavy-job lock; 10-digit tokens anywhere in a line are looked up in the raw NPI set, names by case-folded word n-grams of each literal.
- Limits: samples give Wilson 95% intervals, not proofs; a 0/300 failure rate bounds the true rate below about 1.3%. Live APIs can change between the build and the audit, which is why the snapshot tie-breaker is used. GUDID checks use FRINK's 2026-10-10 snapshot plus live AccessGUDID for DIs FRINK lacks. The CSAF repository had no new commit since the pinned one, so 'HEAD' equals 'pinned' this time.
