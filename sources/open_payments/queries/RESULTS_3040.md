| Query | Question | Rows | Seconds | Expected |
|---|---|---:|---:|---|
| q01_payments_by_year | Q01 Research payments that name a device, and their dollars, per program year. | 5 | 2.96 | pass |
| q02_usd_by_product_code_year | Q02 Research dollars by FDA product code and program year (via exact GUDID DI links). | 200 | 12.3 | pass |
| q03_top_product_codes | Q03 Top 25 FDA product codes by device research dollars, PY2021 onward (distinct payments per code). | 25 | 13.86 | pass |
| q04_preclinical_studies_per_device | Q04 Preclinical research: devices with the most distinct preclinical studies. | 25 | 0.07 | pass |
| q05_top_funded_devices | Q05 Top 25 funded devices (products) by research dollars, with manufacturer. | 25 | 11.98 | pass |
| q06_top_manufacturers | Q06 Manufacturers ranked by device-research dollars. | 25 | 4.1 | pass |
| q07_top_teaching_hospitals | Q07 Teaching hospitals receiving the most device-research dollars. | 25 | 1.06 | pass |
| q08_ncts_with_papers | Q08 Device studies (NCT) that link to papers: registered ClinicalTrials.gov references (RESULT/DERIVED). | 50 | 0.02 | pass |
| q09_trials_per_product_code | Q09 Registered clinical trials per FDA product code (distinct NCTs found in clinical-trials-kg). | 50 | 4.11 | pass |
| q10_pdi_status | Q10 Data quality: how reported device identifiers (PDIs) were classified. | 7 | 4.11 | pass |
| q11_unresolved_pdis | Q11 Usable PDIs that are NOT in GUDID (on FRINK): candidates for manual review. | 41 | 4.93 | pass |
| q12_device_by_di | Q12 Look up one device by its GUDID DI: name, manufacturer, product codes, research dollars per year. | 1 | 0.31 | pass |
| q13_product_code_devices | Q13 Look up one FDA product code (NPT, the top code by device research dollars): devices and dollars. | 7 | 0.24 | pass |
| q14_study_by_nct | Q14 One device study (NCT03735667) across PY2021+: payments, dollars, manufacturers, years. | 1 | 0.05 | pass |
| q15_form_of_payment | Q15 Form of payment (cash vs in-kind) per program year. | 11 | 3.12 | pass |
| q16_multi_device_payments | Q16 Payments naming several devices (why per-device / per-code sums are not additive). | 5 | 1.91 | pass |
| q17_top_codes_with_maude | Q17 Top-funded product codes with US adverse-event context (FDA MDR reports 2021+, via SERVICE to FRINK). | 15 | 7.72 | pass |
| q18_device_categories | Q18 Most common reported product categories / therapeutic areas for device mentions. | 30 | 2.96 | pass |
| q19_product_code_coverage | Q19 Coverage: share of device payments per year that reach an FDA product code (vs not covered). | 5 | 12.85 | pass |
| q20_manufacturer_by_year | Q20 One manufacturer's device research dollars per year (CMS id 100000010680 = Abbott Laboratories). | 5 | 0.42 | pass |
