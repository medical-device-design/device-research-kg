# crm_performance — decisions

Each decision names the evidence (EDA section, page, check) it rests on. "Edition" = one PDF; keys `YYYY-N`
(`2025-2` = 2025 Second Edition).

**D1 Scope: editions 2017-2 … 2026-1 (18).** The fetcher downloads all 41 listed editions (cursor = URL +
sha256 of each), but only the layout family with per-model detail pages is parsed (EDA §2). Older editions
have summary tables only and a different design; parsing them would need a third extractor and would
change what "a model's observation" means. `scope.FIRST_IN_SCOPE` is the one switch.

**D2 Two extractors that share no code, compared cell by cell.** Method A (`extract_plumber.py`) reads
pdfplumber words with coordinates and assigns cells by column geometry; method B (`extract_layout.py`) reads
`pdftotext -layout` text and parses by token order and header vocabulary. B never imports A (a test checks
the import graph). A cell is (edition, page, table, row label, dagger, field). Every disagreement fails
validation unless `adjudications.csv` settles it with a decision (`use_a`, `use_b`, `use_value`, `drop`) and
a reason written after looking at the rendered page; extractor errors fail unless accepted for that page.
Stale adjudications fail too. Result: 384,761 cells, 99.977 % identical, 87 disagreements all adjudicated
(48 rows; page-scope rows only for page-wide source defects).

**D3 "Actively monitored study data" pages are skipped** by both methods (2017-2 … 2023-1). They describe
study cohorts, not the registry population of the report, and use other tables.

**D4 Populations.** A model under a battery advisory is reported as two populations from 2018-2: the
detail pages "(BATTERY) ADVISORY POPULATION" and "NON-ADVISORY POPULATION", and in summary tables a row
marked † (advisory) next to a plain row. Checked on 2025-2 CD3365-40Q: the plain summary row (16,839
registered) equals the non-advisory detail page, the † row (24,249) the advisory page. So a plain row of a
model that has a † row in the same edition is `non_advisory`; every other row is `all`. The populations are
disjoint, so `ml_features.csv` adds them.

**D5 One fact, one value: the detail page wins.** Many facts are printed twice (detail page + summary table).
The graph keeps the detail-page printing; the other printing is compared (soft check `detail_vs_summary`,
521 differences, listed in `extraction/conflicts.csv`). Summary-only facts (models without a detail page,
worldwide figures, summary-only survival intervals) come from the summary table with `rel:sourceTable` and
`rel:estimateSource "summary_table"`.

**D6 Pages adjudicated as a whole.** The LDA230Q page carries a hidden legacy text layer under its survival
table in every edition; both extractors report errors there, accepted page by page; in 2025-2 and 2026-1
the detail survival cells are dropped and the summary table supplies the curve. Interval labels printed
twice (2018-1 p117, 2025-1 p187) are not extracted by either method.

**D7 The 2017-2 worldwide tables** head the denominator "REGISTERED US IMPLANTS" but print worldwide sales
(values exceed the US registered counts and match the worldwide sales of 2018-1); read as worldwide sales,
recorded as an assembly anomaly per row.

**D8 Zero vs not reported.** A count node exists only where the report prints a cell. A printed 0 is
`rel:quantity 0` with `reportStatus "reported"`; a blank count that sibling rows print is
`reportStatus "not_reported"` (or `"quantity_not_reported"` when only the rate is printed) with **no**
quantity (guard `zero_written_for_not_reported`). Rates "<0.01%" are `rateBelowPercent 0.01`, never 0.

**D9 Approval month per member** when the report prints "(5342) April 2000" for a grouped row; a member
without a printed month gets none.

**D10 Number reading.** Counts are integers with comma thousands separators; a period in the thousands
position followed by exactly three digits ("130.059") is read as a separator (30 cells, recorded as
anomalies). Malformed groupings ("13,,690", "5,5517") are not guessed: the value is left out and the cell is
listed in `source_anomalies.csv`. Rates and survival are `xsd:decimal` as printed (no float anywhere).

**D11 Links to FRINK are link nodes, never owl:sameAs.** Model → GUDID device record (`ex:UDIDeviceRecord`,
IRI `…/medical-device-kg/id/udi/<public record key>`), Abbott / St. Jude / Pacesetter companies only:
`exact-model` (versionModelNumber = model, 0.95), else `exact-catalog` (catalogNumber = model, 0.90), else
`lead-length` (versionModelNumber or catalogNumber = model + "-" + length in cm, 0.85). St. Jude → Abbott
normalisation is done by accepting all Abbott-owned company names on the record. Each link carries method,
confidence, evidence (the matched field values), the record's primary DI and labeler. Model → product code
links are derived from the linked records (`method "via-gudid"`, `viaDeviceRecord`). Unresolved models are
listed with the reason (`unresolved_models.csv`); AccessGUDID's search is a cross-check only (it does not
match length-suffixed catalogue numbers).

**D12 Failure modes as SKOS.** The report's categories (generators: electrical component, interconnect,
battery, high-voltage capacitor, software/firmware, mechanical, possible early battery depletion, other;
leads: conductor fracture, insulation breach and their sub-categories, crimps/welds/bonds, other, extrinsic
factors) are concepts in one scheme, mapped with `skos:broadMatch` to ten harmonised classes defined in our
own words. The report states its reporting follows ISO 5841-2:2014(E) and the 2009 AdvaMed guidance; there
is no public machine-readable code list for those, so the harmonised classes are ours, not an official
code set. "Extrinsic factors" is kept but `countsAsDeviceMalfunction false`; "Total" is `isAggregate`.

**D13 Label corrections** (`label_corrections.csv`) change which model a printed row belongs to, never a
value, only with evidence in the row (two cases: 2017-2 p58/p59 swapped CD3369 rows; 2025-1 p107 a
CD1311-36 page headed CD1311-36Q). A correction that matches nothing fails validation.

**D14 Source anomalies are listed, not fixed.** Hard consistency violations that are how the source prints
(46: rates not matching count / denominator, categories not summing to Total, rising survival, active >
registered once) are listed one by one in `source_anomalies.csv` with the page and a reason; any new
violation fails validation, and a listed one that disappears fails as stale.

**D15 Survival points** are kept per printed interval with the months after implant, the curve basis
(`overall`, `including_normal_battery_depletion`, `excluding_normal_battery_depletion`), standard error and
effective sample size when printed. Rising values are kept as printed (D14).

**D16 category_year.csv** uses the **last edition of each year** (the second edition, or the first when
only one exists so far: 2026) and the model → product code links. Measures are cumulative since approval
as the report prints them (registered implants, malfunctions), not yearly increments; a group reported on
one row counts once per code. A model linked to several product codes is counted under each, so codes must
not be summed. Only Abbott models are covered: this is not a product-code-wide rate.

**D17 ml_features.csv** has one row per model per edition. Values of a group row are the group's (with
`reporting_group`, `group_size`); split populations are added (D4); harmonised-class columns sum the report
categories mapped to the class; survival columns use the excluding-battery-depletion curve for generators
and the overall curve for leads and ICMs, of the larger population.

**D18 Provenance.** Every node: `core:sourceDataset` (the edition's dataset node, or the link / vocabulary
dataset), `core:retrievedAt`, `core:sourceRecordId`; every printed fact also `core:sourceUrl` = PDF URL +
`#page=N`, `rel:sourcePage` (PDF page) and `rel:printedPage` (footer page number). An observation cites its
detail page (or, without one, its first page); an attribute of it printed on another page (registered implants of
a summary-only model, worldwide sales, percent returned, …) gets a `rel:AttributeCitation` node with that page.
Validation traces every printed fact of 13 kinds (88,841 in the 2026-12-09 build) and a seeded sample of 100 to
the page text it cites; the first exhaustive trace found 82 registered-implant figures cited to the wrong page
(summary-only models), which is why the citation nodes exist.
