# Cross-dataset integration report

Run 2026-12-11T01:13:32+00:00 -> 2026-12-11T01:23:11+00:00 on `http://localhost:3041/integration_all/sparql`. Summary: {'pass': 58, 'warn': 3, 'fail': 7, 'skip': 0}. Re-run: `scripts/integration_check.sh`.

## Inputs (latest validated runs)

| source | run | bytes | manifest triples |
|---|---|---:|---:|
| open_payments | 20261210T223408Z | 3,325,859,313 | 18769926 |
| hc_incidents | 20261210T041134Z | 3,679,417,092 | 19742834 |
| device_cyber | 20261210T013428Z | 22,726,491 | 119746 |
| crm_performance | 20261210T050041Z | 509,924,930 | 2166388 |
| hub | 20261210T231649Z | 419,775,132 |  |

## Summary table

| check | status | key numbers | s |
|---|---|---|---:|
| `D.inputs_validated` Every input is the latest validated run of its source | PASS | open_payments=20261210T223408Z; hc_incidents=20261210T041134Z; device_cyber=20261210T013428Z; crm_performance=20261210T050041Z; hub=20261210T231649Z |  |
| `D.combined_store_current` The combined store holds exactly these runs | PASS | expected=open_payments=20261210T223408Z+hc_incidents=20261210T041134Z+device_cyber=20261210T013428Z+crm_performance=20261210T050041Z+hub=20261210T231649Z; loaded=open_payments=20261210T223408Z+hc_incidents=20261210T041134Z+device_cyber=20261210T013428Z+crm_performance=20261210T050041Z+hub=20261210T231649Z |  |
| `D.snapshot_is_latest` No validated source run is newer than the tested snapshot | PASS | mode=served; newer=none |  |
| `D.hub_deployed_current` The deployed hub (:3040 /hub) was built from the source runs :3040 serves | PASS | deployed_hub=20261210T231649Z; tested_hub=20261210T231649Z; tested_hub_origin=deployed |  |
| `A2.union_count` Union triple count = sum of the parts - shared triples | PASS | sum_distinct_parts=43290967; shared_triples=0; shared_overcount=0; expected_union=43290967; union_sparql=43290967 |  |
| `A2.parts_match_3040` Each per-source :3040 dataset holds exactly its validated output files | PASS | mismatch=none | 19.6 |
| `A3.minted_twice` No IRI gets an rdf:type from two sources | PASS | collisions=0; by_source_pair=none | 2.2 |
| `A3.vocabulary` Every class/property used is declared in exactly one source ontology or a shared vocabulary | PASS | terms_used=425; problems=0; warnings=0 | 0.1 |
| `A3.namespaces` No source uses IRIs in another source's own namespace; namespaces do not overlap | PASS | namespace_overlaps=none; foreign_iri_uses=none | 0.0 |
| `A3.blank_nodes` No blank nodes (or, if any, none that can clash) | PASS | files=none | 0.0 |
| `A3.shared_property_datatypes` Shared properties use one datatype/term kind in every source | **FAIL** | sources_not_using=none | 0.0 |
| `A3.predicate_datatypes` Every predicate uses one datatype (or term kind) across the union | **FAIL** | predicates=367; mixed_kinds=4; mixed_numeric_datatypes=4 | 0.0 |
| `A3.label_conflicts` No resource has two different labels in the same language | PASS | labelled_resources=2542610; cross_source_conflicts=0; within_source_conflicts=0 | 4.4 |
| `A3.no_owl_sameas` No owl:sameAs anywhere | PASS | open_payments=0; hc_incidents=0; device_cyber=0; crm_performance=0; hub=0 | 0.0 |
| `A3.statements_about_other_graphs` No source makes statements about nodes it does not own (only points at them) | PASS |  | 0.0 |
| `A4.provenance.open_payments` open_payments: every node has core:sourceDataset pointing to its own source | PASS | own_subjects_without_provenance=0; missing_by_class=none; targets_outside_own_namespace=none; targets_without_any_description=none; targets_described_but_not_void_Dataset=none | 8.5 |
| `A4.provenance.hc_incidents` hc_incidents: every node has core:sourceDataset pointing to its own source | **FAIL** | own_subjects_without_provenance=1; missing_by_class=http://purl.org/dc/terms/LicenseDocument:1; sourceDataset_targets=https://bmedesign.org/hc-device-incidents-kg/id/dataset/20261210t041134z:1392092,https://bmedesign.org/hc-device-incidents-kg/id/dataset/hc_device_incidents_kg:1; targets_outside_own_namespace=none; targets_without_any_description=none | 8.5 |
| `A4.provenance.device_cyber` device_cyber: every node has core:sourceDataset pointing to its own source | warn | own_subjects_without_provenance=0; missing_by_class=none; sourceDataset_targets=https://bmedesign.org/device-cyber-kg/id/dataset/cisa_csaf:5275,https://bmedesign.org/device-cyber-kg/id/dataset/nvd:2623,https://bmedesign.org/device-cyber-kg/id/dataset/fda_name_links:1234,https://bmedesign.org/device-cyber-kg/id/dataset/cwe:221; targets_outside_own_namespace=none; targets_without_any_description=none | 8.5 |
| `A4.provenance.crm_performance` crm_performance: every node has core:sourceDataset pointing to its own source | PASS | own_subjects_without_provenance=0; missing_by_class=none; targets_outside_own_namespace=none; targets_without_any_description=none; targets_described_but_not_void_Dataset=none | 8.5 |
| `A4.provenance.hub` hub: every node has core:sourceDataset pointing to its own source | **FAIL** | own_subjects_without_provenance=0; missing_by_class=none; sourceDataset_targets=medical-device-kg on FRINK (https://apps.okn.us/medical-device-kg/sparql); legacy PubMed candidates (http://localhost:3031/mdkg-integrated/sparql); hc_incidents run 20261210T041134Z; open_payments run 20261210T223408Z; device_cyber run 20261210T013428Z; crm_performance run 20261210T050041Z:1,https://bmedesign.org/device-hub/id/build/20261210t231649z:89559; targets_outside_own_namespace=medical-device-kg on FRINK (https://apps.okn.us/medical-device-kg/sparql); legacy PubMed candidates (http://localhost:3031/mdkg-integrated/sparql); hc_incidents run 20261210T041134Z; open_payments run 20261210T223408Z; device_cyber run 20261210T013428Z; crm_performance run 20261210T050041Z:1; targets_without_any_description=none | 8.5 |
| `A3.prefixes` Prefixes are consistent across all graphs and the shared registry | warn | prefix_bound_to_several_namespaces=0; namespace_with_several_prefixes=0; own_vocabulary_not_in_registry=1 |  |
| `B5.reference_integrity` Every referenced FDA / trials / PubMed IRI exists in its target graph | PASS | referenced_total=15981; dangling_total=0; dangling_undocumented=0; dangling_undocumented_by_source=none |  |
| `B6.product_code_spelling` Product codes are spelled identically (lowercase IRI rule, uppercase literals) across sources and hub | PASS | codes_per_export=open_payments:838,hc_incidents:1544,device_cyber:95,crm_performance:16; hub_table_codes=7393; bad_iris=0; bad_literals=0; literal_iri_mismatch_on_link_nodes=0 | 3.2 |
| `C7.questions` At least 25 cross-dataset questions, each joining >= 2 sources | PASS | questions=33; federated=8; combined_only=25; passed=33; failed=none |  |
| `B6.frink_udi_inverse` FRINK: every GUDID identifier <-> device record link is stated in both directions | warn | identifiers_looked_up=2173; identifier_device_pairs=2220; pairs_in_one_direction_only=47; by_present_direction=hasIdentifier:47 |  |
| `C9.coverage_semantics` cov_<src> True => measures filled (0 = none); False => blank | PASS | rows=377043; problems=none |  |
| `C9.hub_includes_sources` Every source's category_year.csv is in the hub build | PASS | open_payments=read:True,rows_in:4190; hc_incidents=read:True,rows_in:44776; device_cyber=read:True,rows_in:1045; crm_performance=read:True,rows_in:142 |  |
| `C9.fault_columns_add_up` hub ca_fault_* columns sum to ca_incidents in every covered cell | PASS | covered_cells=44776; cells_not_adding_up=0; incidents_total=252796 |  |
| `C9.hub_vs_raw.hc_incidents` hub ca_* columns == independent recount from hc_incidents raw files | PASS | recount_cells=44776; hub_covered_cells=44776; compared_cells=44776; mismatching_cells_per_column=none; recount_cells_missing_from_hub=0 |  |
| `C9.hub_vs_export.hc_incidents` hub ca_* columns == hc_incidents category_year.csv | **FAIL** | export_rows=44776; compared=44776; columns=22; export_columns_missing_from_hub=none; mismatching_cells_per_column=ca_top_problem_l1_1:36874,ca_top_problem_l1_2:39238,ca_top_problem_l1_3:40930 |  |
| `C9.hub_vs_raw.open_payments` hub op_* columns == independent recount from open_payments raw files | PASS | recount_cells=4190; hub_covered_cells=4190; compared_cells=4190; mismatching_cells_per_column=none; recount_cells_missing_from_hub=0 |  |
| `C9.hub_vs_export.open_payments` hub op_* columns == open_payments category_year.csv | PASS | export_rows=4190; compared=4190; columns=4; export_columns_missing_from_hub=none; mismatching_cells_per_column=none |  |
| `C9.hub_vs_raw.device_cyber` hub cyber_* columns == independent recount from device_cyber raw files | **FAIL** | recount_cells=1045; hub_covered_cells=1045; compared_cells=1045; mismatching_cells_per_column=cyber_share_cves_vendor_fix:904,cyber_max_cvss:904; recount_cells_missing_from_hub=0 |  |
| `C9.hub_vs_export.device_cyber` hub cyber_* columns == device_cyber category_year.csv | **FAIL** | export_rows=1045; compared=1045; columns=12; export_columns_missing_from_hub=none; mismatching_cells_per_column=cyber_share_cves_vendor_fix:904,cyber_max_cvss:904 |  |
| `C9.hub_rdf_vs_csv` hub:ProductCodeYear measure triples == hub category_year.csv | PASS | nodes=89499; triples_compared=1770807; mismatches_per_column=none; csv_columns_without_predicate=none |  |

## Cross-dataset questions (C7/C8)

Each question runs on the combined store (federated ones reach FRINK / clinical-trials-kg / the legacy store with SERVICE) and is compared with an answer computed independently from the raw files.

| id | question | sources | federated | rows | graph s | oracle s | status |
|---|---|---|---|---:|---:|---:|---|
| X01 | For infusion pumps (FRN), per year 2021-2025: how many Canadian incident reports, how many Open Payments research payments and dollars, and how many CISA advisories? | hc_incidents, open_payments, device_cyber | - | 5 | 1.02 | 2.27 | PASS |
| X02 | Insulin pumps (LZG), 2021-2025: Canadian deaths and injuries reported per year, next to the number of distinct research studies Open Payments money went to that year. | hc_incidents, open_payments | - | 5 | 1.69 | 5.08 | PASS |
| X03 | Which FDA product codes appear in all three new sources (Canadian incidents through an accepted link, Open Payments research payments through GUDID, and a kept cyber candidate link)? | hc_incidents, open_payments, device_cyber | - | 35 | 4.12 | 0.03 | PASS |
| X04 | Which device categories have a known-exploited vulnerability (CISA KEV) affecting a linked product AND Canadian incident reports? Give the number of KEV CVEs and all-time Canadian incidents. | device_cyber, hc_incidents | - | 6 | 2.45 | 0.07 | PASS |
| X05 | How much Open Payments research money (distinct payments, PY2021-2025) went to device categories that have at least one critical (CVSS v3 >= 9.0) vulnerability in a CISA advisory? | device_cyber, open_payments | - | 1 | 4.3 | 0.21 | PASS |
| X06 | Which manufacturers appear in all three new sources (paying for device research in Open Payments, named as manufacturer in a Canadian incident, and vendor in a CISA medical advisory)? Names compared after lowercase, punctuation and legal-suffix normalisation. | open_payments, hc_incidents, device_cyber | - | 13 | 1.28 | 0.76 | PASS |
| X07 | Which registered trials received Open Payments device research money, have PubMed papers registered on ClinicalTrials.gov, and test a device whose FDA product code has had at least one recall? | open_payments, clinical-trials-kg, frink | frink | 127 | 6.29 | 0.43 | PASS |
| X08 | Which device trials received at least $1M of Open Payments research payments (PY2021-2025), and what are their ClinicalTrials.gov status and phase? | open_payments, clinical-trials-kg | trials | 103 | 31.26 | 0.05 | PASS |
| X09 | Which 10 device categories had the most Canadian incident reports received in 2024, and how many FDA adverse-event (MDR) reports did each have in 2024? | hc_incidents, hub (FRINK MDR) | - | 10 | 1.26 | 0.03 | PASS |
| X10 | For the product codes linked to the BD MAX System advisory (NJR, NQX, OOI, OZN): FDA recalls (all years), CISA advisories and Canadian incident reports. | device_cyber, frink, hc_incidents | frink | 4 | 1.39 | 0.05 | PASS |
| X11 | Which device categories have a CISA-listed vulnerability with no vendor fix (only mitigations), and how much Open Payments research money did each receive in program year 2024? | device_cyber, open_payments | - | 20 | 2.47 | 0.21 | PASS |
| X13 | For device categories with CISA cybersecurity advisories, how many Canadian incidents were coded with an IMDRF 'Computer Software Problem' (A11...) device problem? | hc_incidents, device_cyber | - | 34 | 1.4 | 0.98 | PASS |
| X14 | Of the registered device trials that received Open Payments research money in program year 2024, how many are in clinical-trials-kg and how many have results posted? | open_payments, clinical-trials-kg | trials | 1 | 31.37 | 0.03 | PASS |
| X15 | Per program year 2021-2025: how many teaching hospitals received device research payments for a product code that had at least one Canadian death report received in that same year? | open_payments, hc_incidents | - | 5 | 4.02 | 0.48 | PASS |
| X16 | Per year 2021-2025: how many distinct Canadian incident reports concern a device category that received Open Payments research money in that same program year? | hc_incidents, open_payments | - | 5 | 20.04 | 0.08 | PASS |
| X17 | For each known-exploited CVE in a medical advisory: how many linked device categories, and how much Open Payments research money (distinct payments, PY2021-2025) went to those categories? | device_cyber, open_payments | - | 11 | 0.14 | 1.68 | PASS |
| X18 | Among device categories that appear in at least one CISA medical advisory, which 10 have the most distinct manufacturers named in Canadian incident reports (all years)? | device_cyber, hc_incidents | - | 10 | 0.98 | 0.46 | PASS |
| X19 | Which exact GUDID device records are both named (by UDI device identifier) in Open Payments research payments and linked to a product in a CISA medical advisory? | open_payments, device_cyber, frink | - | 2 | 0.01 | 0.04 | PASS |
| X20 | Which device categories had both FDA MDR death reports and Canadian death reports in 2023, and how many of each? | hc_incidents, hub (FRINK MDR) | - | 37 | 1.21 | 0.02 | PASS |
| X21 | For device categories that had a Class I recall initiated in 2016-2025, what is the highest CVSS v3 score among vulnerabilities affecting their linked products? | device_cyber, hub (FRINK recalls) | - | 23 | 1.19 | 0.18 | PASS |
| X22 | Which trials funded through Open Payments have a registered paper that is also in the team's in-vitro PubMed slice (legacy :3031 store)? | open_payments, clinical-trials-kg, legacy PubMed (:3031) | legacy | 5 | 1.62 | 0.05 | PASS |
| X23 | Which device categories received Open Payments research money in PY2023 but had no 510(k) or De Novo decision in 2021-2025 (research without a recent clearance)? | open_payments, hub (FRINK 510(k)) | - | 262 | 14.49 | 0.02 | PASS |
| X24 | For every device category present in all three new sources: Canadian incidents 2021-2025, Open Payments research payments PY2021-2025 and CISA advisories (all years). | hc_incidents, open_payments, device_cyber | - | 35 | 10.74 | 0.36 | PASS |
| X25 | Which device categories had Open Payments research money in every program year 2021-2025 AND Canadian incident reports in every year 2021-2025? | open_payments, hc_incidents | - | 78 | 5.2 | 0.1 | PASS |
| X26 | For device categories that appear in a CISA medical advisory, how many GUDID device records does FDA list under each product code? | device_cyber, frink | frink | 95 | 1.5 | 7.84 | PASS |
| X27 | Which 10 device categories had the most Canadian death reports received 2016-2025, and what FDA device class is each? | hc_incidents, frink | frink | 10 | 19.47 | 0.03 | PASS |
| X28 | Dental implants (DZE), 2021-2025: FDA adverse-event reports, Canadian incident reports and Open Payments research dollars per year. | hub (FRINK MDR), hc_incidents, open_payments | - | 5 | 0.03 | 0.17 | PASS |
| X29 | Which registered trials (NCT) received Open Payments device research money for a device whose product code had a Canadian death report received in 2024? | open_payments, hc_incidents | - | 28 | 1.79 | 0.19 | PASS |
| X30 | For the FDA product codes of Abbott CRM models (model -> GUDID DI -> product code), how many Abbott models fall under each code, and how many Canadian incidents (all years) were reported under the matching Canadian device code - in total and with device-fault label device_caused? | crm_performance, hc_incidents | - | 8 | 0.26 | 5.5 | PASS |
| X31 | Which Abbott CRM models have a product code that also appears in Open Payments device research payments, and how many distinct payments (PY2021-2025) reached that code? | crm_performance, open_payments | - | 117 | 7.34 | 0.34 | PASS |
| X32 | Which Abbott CRM product codes have a CISA medical cybersecurity advisory affecting a linked product (candidate links, score >= 0.50 or accepted, not rejected), and how many Abbott models and advisories are there per code? | crm_performance, device_cyber | - | 6 | 0.3 | 0.02 | PASS |
| X34 | Per receipt year, summed over the hub's product code x year cells: Canadian incidents and each device-fault label column (device_caused, falsified_device, known_inherent_risk, not_device_caused, unknown). | hub, hc_incidents | - | 29 | 1.19 | 2.6 | PASS |
| X35 | For each FDA product code of Abbott CRM models: Abbott models, FDA MAUDE reports in 2023 (FRINK MDR statistics) and Canadian incidents received in 2023. | crm_performance, frink, hc_incidents | frink | 16 | 0.35 | 0.02 | PASS |

## What each check tells us / does not tell us

- `D.inputs_validated` - passing tells us: The suite tests what the per-source endpoints serve, not stale or failed runs. It does not tell us: That the per-source validation itself is complete.
- `D.combined_store_current` - passing tells us: SPARQL answers in parts A-C come from the same files the scans read. It does not tell us: -
- `D.snapshot_is_latest` - passing tells us: The report covers the newest validated data of every source. It does not tell us: Anything about the newer runs themselves (rebuild the hub, then re-run).
- `D.hub_deployed_current` - passing tells us: The hub that users see agrees with the source graphs they can query. It does not tell us: Whether the hub code includes every source (C9.hub_includes_sources).
- `A2.union_count` - passing tells us: The combined store holds exactly the triples of the four validated outputs: nothing was lost, nothing was merged by accident, and every triple shared by two sources is a deliberate identical statement. It does not tell us: Whether the triples are correct (that is checked per source and in part C) or whether two different IRIs denote the same real-world thing (no cross-source identity is asserted).
- `A2.parts_match_3040` - passing tells us: The per-source endpoints the hub and benchmark query are the same data as the combined store. It does not tell us: Anything about correctness of the data itself.
- `A3.minted_twice` - passing tells us: No node is 'owned' (typed) by two graphs, so a union query never mixes two sources' facts on one node. It does not tell us: Whether two sources describe the same real-world entity under different IRIs (expected: they do, e.g. a company appears in all three; links between them are not asserted).
- `A3.vocabulary` - passing tells us: A query writer can look every term up in exactly one place; no two sources silently share a term with possibly different meanings. It does not tell us: That the declared domains/ranges are respected (SHACL per source) or that labels/comments describe the data correctly.
- `A3.namespaces` - passing tells us: Each source only describes nodes it mints, so ownership of every IRI is unambiguous. It does not tell us: Whether IRIs follow the PI's final shortnames (still provisional).
- `A3.blank_nodes` - passing tells us: Every node is addressable by IRI, so the union cannot merge two sources' anonymous nodes. It does not tell us: -
- `A3.shared_property_datatypes` - passing tells us: A FILTER or ORDER BY on provenance or labels behaves the same over the union as over one source. It does not tell us: That the values are right (e.g. retrievedAt equals the real download time).
- `A3.predicate_datatypes` - passing tells us: Typed comparisons, sums and sorting over a property give the same result for every node. It does not tell us: That the unit/scale is the same (e.g. dollars vs cents) - only that the datatype is.
- `A3.label_conflicts` - passing tells us: Search and pages show one name per node and language. It does not tell us: That the chosen label is the best name (e.g. canonical company spelling).
- `A3.no_owl_sameas` - passing tells us: No reasoner or union query can silently merge entities; every identity claim is a reviewable link node. It does not tell us: -
- `A3.statements_about_other_graphs` - passing tells us: References into FDA/trials/PubMed graphs are pure pointers; our graphs never re-describe those nodes. It does not tell us: -
- `A4.provenance.open_payments` - passing tells us: Every node in the union can be traced to the download it came from, and no node claims to come from another source's dataset. It does not tell us: That the dataset description itself is accurate (dates, URLs) - that is the per-source manifest's job.
- `A3.prefixes` - passing tells us: A prefixed name (rel:, hci:, cyber:, op:, hub:, core:, ex:) means the same IRI in every graph, in the hub's query templates and in combined queries. It does not tell us: That queries use the prefixes correctly; prefixes are not part of the RDF data itself.
- `B5.reference_integrity` - passing tells us: Every pointer from the new graphs into the FDA, trials and PubMed graphs lands on a node that exists, so federated joins lose no rows to typos, case or stale identifiers. It does not tell us: That the pointer is the RIGHT node (exact-id links are right by construction; name-based candidate links need the human review), or that the target graph's own facts are correct.
- `B6.product_code_spelling` - passing tells us: A product code joins across Open Payments, Health Canada, device_cyber, the hub and FRINK by exact string match; no rows are lost to case or format differences. It does not tell us: That the code is the right one for the device (that is link precision, reviewed by humans).
- `C7.questions` - passing tells us: The question set has the breadth the plan asks for (count, joins, federation mix). It does not tell us: Whether the answers are right - see the C8.* checks.
- `C8.X01` - passing tells us: The combined graph returns exactly the answer recomputed from the raw files (+ the sources' accepted link decisions and direct FRINK / clinical-trials-kg lookups) for this cross-source question. It does not tell us: That the link decisions themselves are right (both sides take accepted links as given), or that other questions over the same joins would also agree.
- `B6.frink_udi_inverse` - passing tells us: A lookup PDI -> device record -> product code gives the same answer whichever direction a query follows (open_payments follows hasIdentifier; others may follow belongsToDevice). It does not tell us: Anything about identifiers open_payments does not report.
- `C9.coverage_semantics` - passing tells us: Zero and absent are kept apart in the hub table, as the hub contract says. It does not tell us: That the coverage flag itself is set for the right code x year cells - see C9.hub_vs_raw.*.
- `C9.hub_includes_sources` - passing tells us: The hub's product code x year table covers every graph the suite tests. It does not tell us: That the copied values are right (C9.hub_vs_export / C9.hub_vs_raw).
- `C9.fault_columns_add_up` - passing tells us: The device-fault label reached the hub complete: one label per incident, no incident lost or counted twice under a code x year. It does not tell us: That the labels are right (C9.hub_vs_raw.hc_incidents recounts them from the raw conclusion codes; the mapping itself is under human review).
- `C9.hub_vs_raw.hc_incidents` - passing tells us: Every covered ca_* hub cell (code x year) equals a count recomputed from the raw hc_incidents files plus its accepted links, without using the source's transform code; zero vs absent agree. It does not tell us: That the accepted links are right (both sides use them) or that the columns not recounted here (IMDRF-derived HC columns, link-method text) are right.
- `C9.hub_vs_export.hc_incidents` - passing tells us: The hub copies hc_incidents's own export cell for cell (all 22 shared columns), every export column is in the hub, and each column's total over the export's rows is the same in both. It does not tell us: That the export is right - see C9.hub_vs_raw.
- `C9.hub_vs_raw.open_payments` - passing tells us: Every covered op_* hub cell (code x year) equals a count recomputed from the raw open_payments files plus its accepted links, without using the source's transform code; zero vs absent agree. It does not tell us: That the accepted links are right (both sides use them) or that the columns not recounted here (IMDRF-derived HC columns, link-method text) are right.
- `C9.hub_vs_export.open_payments` - passing tells us: The hub copies open_payments's own export cell for cell (all 4 shared columns), every export column is in the hub, and each column's total over the export's rows is the same in both. It does not tell us: That the export is right - see C9.hub_vs_raw.
- `C9.hub_vs_raw.device_cyber` - passing tells us: Every covered cyber_* hub cell (code x year) equals a count recomputed from the raw device_cyber files plus its accepted links, without using the source's transform code; zero vs absent agree. It does not tell us: That the accepted links are right (both sides use them) or that the columns not recounted here (IMDRF-derived HC columns, link-method text) are right.
- `C9.hub_vs_export.device_cyber` - passing tells us: The hub copies device_cyber's own export cell for cell (all 12 shared columns), every export column is in the hub, and each column's total over the export's rows is the same in both. It does not tell us: That the export is right - see C9.hub_vs_raw.
- `C9.hub_rdf_vs_csv` - passing tells us: What a SPARQL user reads from the hub is what the CSV/SQLite says (no drift between exports). It does not tell us: That cells with no RDF node (all-zero rows) are right - they are checked in the CSV.

## Defects by owning source

### FRINK medical-device-kg (existing KG)

- (B6.frink_udi_inverse, minor) 47 GUDID identifier <-> device record links stated in one direction only  
  evidence: `[{"identifier": "https://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/00191083019512", "device": "https://bmedesign.org/medical-device-kg/id/udi/348c0cf2-81d7-4d1b-9797-fafc2ac1df9d", "only": "hasIdentifier", "product_codes": ["MNH", "MNI", "NKB"]}, {"identifier": "https://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/00191083021225", "device": "https://bmedesign.org/medical-device-kg/id/udi/089c9b68-0eef-4ebf-9a40-f06e44a61ed6", "only": "hasIdentifier", "product_codes": ["KWP", "NKB"]}, {"identifier": "https://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/003806599816`

### crm_performance

- (A3.prefixes) vocabulary https://bmedesign.org/device-reliability-kg/ns/ has no prefix in common.iri.PREFIXES (shared registry)  
  evidence: `[{"rel": ["https://bmedesign.org/device-reliability-kg/ns/"]}]`

### device_cyber / hub

- (C9.hub_vs_raw.device_cyber) hub cyber_* disagrees with raw recount  
  evidence: `{"mismatch_examples": [{"key": "BRY\|2016", "column": "cyber_share_cves_vendor_fix", "hub": "0", "other": ""}, {"key": "BRY\|2016", "column": "cyber_max_cvss", "hub": "0", "other": ""}, {"key": "BRY\|2017", "column": "cyber_share_cves_vendor_fix", "hub": "0", "other": ""}, {"key": "BRY\|2017", "column": "cyber_max_cvss", "hub": "0", "other": ""}, {"key": "BRY\|2019", "column": "cyber_share_cves_vendor_fix", "hub": "0", "other": ""}, {"key": "BRY\|2019", "column": "cyber_max_cvss", "hub": "0", "other": ""}, {"key": "BRY\|2021", "column": "cyber_share_cves_vendor_fix", "hub": "0", "other": ""}, {"key":`

### hc_incidents

- (A4.provenance.hc_incidents) 1 own nodes without core:sourceDataset  
  evidence: `["https://bmedesign.org/hc-device-incidents-kg/id/licence/health-canada-mdi-terms-of-use"]`

### hc_incidents,crm_performance

- (A3.predicate_datatypes, major) http://www.w3.org/2004/02/skos/core#definition mixes datatypes ['literal:@lang', 'literal:http://www.w3.org/2001/XMLSchema#string']  
  evidence: `[{"hc_incidents": {"literal:http://www.w3.org/2001/XMLSchema#string": 5}, "crm_performance": {"literal:@lang": 10}}]`
- (A3.predicate_datatypes, major) http://www.w3.org/2004/02/skos/core#prefLabel mixes datatypes ['literal:@lang', 'literal:http://www.w3.org/2001/XMLSchema#string']  
  evidence: `[{"hc_incidents": {"literal:http://www.w3.org/2001/XMLSchema#string": 5}, "crm_performance": {"literal:@lang": 54}}]`

### hub

- (A3.predicate_datatypes, minor) https://bmedesign.org/device-hub/ns/crmUsMalfunctionsPer1000Registered mixes datatypes ['literal:http://www.w3.org/2001/XMLSchema#decimal', 'literal:http://www.w3.org/2001/XMLSchema#integer']  
  evidence: `[{"hub": {"literal:http://www.w3.org/2001/XMLSchema#decimal": 138, "literal:http://www.w3.org/2001/XMLSchema#integer": 22}}]`
- (A3.predicate_datatypes, minor) https://bmedesign.org/device-hub/ns/cyberMaxCvss mixes datatypes ['literal:http://www.w3.org/2001/XMLSchema#decimal', 'literal:http://www.w3.org/2001/XMLSchema#integer']  
  evidence: `[{"hub": {"literal:http://www.w3.org/2001/XMLSchema#decimal": 94, "literal:http://www.w3.org/2001/XMLSchema#integer": 951}}]`
- (A3.predicate_datatypes, minor) https://bmedesign.org/device-hub/ns/cyberShareCvesVendorFix mixes datatypes ['literal:http://www.w3.org/2001/XMLSchema#decimal', 'literal:http://www.w3.org/2001/XMLSchema#integer']  
  evidence: `[{"hub": {"literal:http://www.w3.org/2001/XMLSchema#decimal": 10, "literal:http://www.w3.org/2001/XMLSchema#integer": 1035}}]`
- (A3.predicate_datatypes, minor) https://bmedesign.org/device-hub/ns/opAmountUsd mixes datatypes ['literal:http://www.w3.org/2001/XMLSchema#decimal', 'literal:http://www.w3.org/2001/XMLSchema#integer']  
  evidence: `[{"hub": {"literal:http://www.w3.org/2001/XMLSchema#decimal": 1969, "literal:http://www.w3.org/2001/XMLSchema#integer": 1937}}]`
- (A4.provenance.hub) core:sourceDataset points outside the source  
  evidence: `["medical-device-kg on FRINK (https://apps.okn.us/medical-device-kg/sparql); legacy PubMed candidates (http://localhost:3031/mdkg-integrated/sparql); hc_incidents run 20261210T041134Z; open_payments run 20261210T223408Z; device_cyber run 20261210T013428Z; crm_performance run 20261210T050041Z"]`

### open_payments,hc_incidents,device_cyber,crm_performance,hub

- (A3.shared_property_datatypes) https://bmedesign.org/core/ns/sourceDataset has several datatypes  
  evidence: `[{"open_payments": {"iri": 1048414}, "hc_incidents": {"iri": 1392093}, "device_cyber": {"iri": 9353}, "crm_performance": {"iri": 143617}, "hub": {"iri": 89559, "literal:http://www.w3.org/2001/XMLSchema#string": 1}}]`
- (A3.predicate_datatypes, major) http://purl.org/dc/terms/license mixes datatypes ['iri', 'literal:http://www.w3.org/2001/XMLSchema#string']  
  evidence: `[{"open_payments": {"iri": 9}, "hc_incidents": {"iri": 1}, "device_cyber": {"iri": 4}, "crm_performance": {"literal:http://www.w3.org/2001/XMLSchema#string": 1}, "hub": {"literal:http://www.w3.org/2001/XMLSchema#string": 1}}]`
- (A3.predicate_datatypes, major) https://bmedesign.org/core/ns/sourceDataset mixes datatypes ['iri', 'literal:http://www.w3.org/2001/XMLSchema#string']  
  evidence: `[{"open_payments": {"iri": 1048414}, "hc_incidents": {"iri": 1392093}, "device_cyber": {"iri": 9353}, "crm_performance": {"iri": 143617}, "hub": {"iri": 89559, "literal:http://www.w3.org/2001/XMLSchema#string": 1}}]`

## Notes

- `A4.provenance.device_cyber`: 532 nodes carry more than one core:sourceDataset (all own): {'cisa_csaf + nvd': 532}
- `A4.provenance.hub`: dataset description nodes not typed void:Dataset (they are described, so provenance resolves): {'https://bmedesign.org/device-hub/id/build/20261210t231649z': ['HubBuild']}
- `B5.reference_integrity`: pubmed-kg publication IRIs use the PI target form, which is not published on FRINK or :3031 yet; they count as found when the PMID exists in the legacy :3031 store or as a clinical-trials-kg publication.
- `C8.X02`: Study = op:Study node (NCT, else manufacturer + study-name slug, open_payments D12); the oracle rebuilds the key from the raw CSV.
- `C8.X05`: Codes counted even when they received no payments; a payment reaching several critical codes counts once.
- `C8.X06`: No shared company identifier exists across the three sources, so this is a NAME match (precision unknown). Graph side: op:Manufacturer rdfs:label + op:alternateName, hci:Company label of companies with a manufacturer role, cyber:Vendor label + cyber:nameAsPublished; normalisation applied in Python to both sides.
- `C8.X08`: Trials not in clinical-trials-kg drop out of both sides (inner SERVICE join).
- `C8.X13`: Uses the code assigned on the incident (no retired-code resolution) on both sides.
- `C8.X15`: Teaching hospital identity = CCN (open_payments keys op:TeachingHospital on the CCN).
- `C8.X17`: Each payment counts once per CVE even when it reaches several of that CVE's codes.
- `C8.X19`: Open Payments side: every resolved DI's GUDID device record (FRINK lookup in the oracle); op records op:viaGudidDevice only on product-code links, so a DI whose device has no product code would be missed on the graph side (none expected).
- `C8.X26`: GUDID device record = node with ex:hasProductCode and ex:hasLabeler. Two-step federation (local codes, then one SERVICE call with VALUES) through the combined endpoint.
- `C8.X30`: Independent side: the model -> GUDID device record links (links.csv, read as data), product codes looked up again on FRINK, Health Canada's accepted code links, and the device-fault label recomputed from the raw investigation-conclusion codes with the run's D25 mapping and precedence.
- `C8.X34`: Sums over code x year cells count an incident once per linked code, on both sides. The label columns (one per label in hc_incidents fault.PRECEDENCE) must also add up to incidents in every cell (C9.fault_columns_add_up).
- `C8.X35`: Two-step federation through the combined endpoint (local codes, then one SERVICE call with VALUES).
- `B6.frink_udi_inverse`: the suite's open_payments recount follows both directions, so these pairs do not cause mismatches; a query that follows only one direction gets a different product code for these identifiers

## Dangling external references

None (every external IRI resolved in its target graph).

## Timings and remote calls

```json
{
 "timings_seconds": {
  "scan": 152.5,
  "scan.open_payments": 152.5,
  "scan.crm_performance": 152.5,
  "scan.hub": 152.5,
  "A": 54.5,
  "B": 3.3,
  "C": 212.6,
  "H": 101.6
 },
 "remote": {
  "calls": {
   "frink": 5
  },
  "seconds": {
   "frink": 8.0
  }
 }
}
```
