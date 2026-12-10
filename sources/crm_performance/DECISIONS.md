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

**D5 Two printings of one fact: compared, every difference listed.** Many facts are printed twice (detail page
+ summary table, or two summary tables). For counts and attributes the graph keeps the detail-page value.
Survival points are kept for each printing (`rel:estimateSource "detail_page"` / `"summary_table"`, D15): an
earlier build merged the two into one curve, which gave curves that mix both printings and rise (e.g. 5810,
2025-2 EXCLUDING). Every difference between two printings is the HARD check `detail_vs_summary`: each pair is
listed in `source_anomalies.csv` after both values were found printed on their pages (365 pairs: approval month
only 64, one digit 175, two digits swapped 5, other 121; large ones checked by eye, e.g. 1782T 2025-1 p186
prints active = registered 16,892 where p191 prints 3,798). A new difference fails validation. Family-name
spelling differences are the soft check `family_name_differs`. The earlier build reported 521 differences
as a soft check; among them were our own reading errors (the year shift of D19, the reprinted table of D20,
merged survival curves), now fixed.
A malfunction count printed twice with different values (66 US counts, 0 worldwide) keeps the detail-page
value as `rel:quantity` and carries the other printing as `rel:quantityInOtherPrinting`, `rel:otherPrintingPage`
and `rel:otherPrintingTable`, so a graph user sees the disagreement; the citation trace checks that value on its
own page and table (kind `malfunction_quantity_other_printing`). In `ml_features.csv` the `quality` columns
flag rows whose label Totals disagree (D17).
Summary-only facts (models without a detail page, worldwide figures, summary-only survival intervals) come from
the summary table with `rel:sourceTable` and `rel:estimateSource "summary_table"`.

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
value, only with evidence in the row (three cases: 2017-2 p58/p59 swapped CD3369 rows; 2025-1 p107 a
CD1311-36 page headed CD1311-36Q; the Microny group printed "2425T/2525T/2535T" in the summary tables of
2017-2 … 2023-2 (52 rows) while its detail page prints "2425T, 2525T & 2535K" and 2535T appears nowhere else,
so the summary rows are read as 2535K; before, the phantom 2535T made a second group and the group's implants
were counted twice). A correction that matches nothing fails validation.

**D14 Source anomalies are listed, not fixed.** Hard consistency violations that are how the source prints
are listed one by one in `source_anomalies.csv` with the page and a reason: 365 `detail_vs_summary` (D5),
22 categories not summing to Total, 16 rates not matching count / denominator, 6 rising survival, 1 reprinted
survival table (D20), 1 sub-category above its parent, 1 active > registered, and 5 unparsable printed values.
Any new violation fails validation, and a listed one that disappears fails as stale.

**D15 Survival points** are kept per printed interval with the months after implant, the curve basis
(`overall`, `including_normal_battery_depletion`, `excluding_normal_battery_depletion`), standard error and
effective sample size when printed, and the printing they come from (`rel:estimateSource`, D5; the record id
is `survival/<edition>/<group>/<population>/<printing>/<basis>/<interval>`). Rising values are kept as printed
(D14); a curve is checked for rising only within one printing.

**D16 category_year.csv** uses the **last edition of each year** (the second edition, or the first when
only one exists so far: 2026) and the model → product code links. Measures are cumulative since approval
as the report prints them (registered implants, malfunctions), not yearly increments; a group reported on
one row counts once per code. A model linked to several product codes is counted under each, so codes must
not be summed. Only Abbott models are covered: this is not a product-code-wide rate.

**D17 ml_features.csv** has one row per model per edition. Values of a group row are the group's (with
`reporting_group`, `group_size`); split populations are added (D4); harmonised-class columns sum the report
categories mapped to the class; survival columns use the excluding-battery-depletion curve for generators
and the overall curve for leads and ICMs, of the larger population, from one printing (`survival_source`:
the one with more yearly points, the detail page on a tie). The dictionary gives each column a role:
`identifier` (model, edition, group, `group_id`, pages), `feature` (known when the edition is printed:
device type, approval, registered implants and their per-edition `_delta`, worldwide sales, GUDID records;
the default model inputs, an allow-list a test enforces), `outcome_adjacent` (known at the edition but shaped
by its malfunctions, so not a default input: `number_of_us_advisories`, `advisory_registered_us_implants` and
`populations`, because advisories usually follow malfunctions; `estimated_active_us_implants` and
`active_share`, because active implants fall with removals, including explants after a malfunction; earlier
builds marked these `feature`), `outcome` (malfunction counts, rates, their `_delta` interval counts,
survival), `label` (targets derived from outcomes: `label_any_malfunction`, rate targets) and `quality` (never
an input). The quality columns come from D5: when a US malfunction Total is printed with a different value on
the detail page and in a summary table, the row uses the detail value and gets
`printings_disagree_label_totals` (cells), `us_malfunctions_total_other_printing` (the total under the other
printing) and `printings_disagree_us_counts` (all disagreeing US count cells, category rows included);
`label_check_printings` = 1 when a label of the row is computed from such a Total (its own edition, the previous
one for `label_any_new_malfunction`, the next one for `label_new_malfunctions_next_edition`). In the build of
2026-12-09: 30 rows have a disagreeing Total that feeds a label (e.g. LSP201A 2025-1: 0 with compromised
therapy on the detail page p170, 10 in the summary table p174), 60 rows carry `label_check_printings` = 1;
the cases are listed in `eval/reports/crm_performance.md`. Exclude these rows, or check that a result holds
with the other printing. Counts are cumulative since approval, so `_delta` = this edition minus
the model's previous edition in the table (negative values occur: 64 registered, 65 malfunctions, where the
report revised its figures; kept as printed). `group_id` joins every model ever reported together in any
edition. `surv_y1` … `surv_y10` only: the summary tables print 1 to 10 years (the former `surv_y11` held only
the shifted values of D19); detail-page points beyond 10 years stay in the graph. Split without leakage by
`group_id` (never by row; a model's editions are cumulative and overlap), or by edition in time order; see
`ml_features.dictionary.md`.

**D18 Provenance.** Every node: `core:sourceDataset` (the edition's dataset node, or the link / vocabulary
dataset), `core:retrievedAt`, `core:sourceRecordId`; every printed fact also `core:sourceUrl` = PDF URL +
`#page=N`, `rel:sourcePage` (PDF page) and `rel:printedPage` (footer page number). An observation cites its
detail page (or, without one, its first page); an attribute of it printed on another page (registered implants of
a summary-only model, worldwide sales, percent returned, …) gets a `rel:AttributeCitation` node with that page.
Validation traces every printed fact of 14 kinds (109,131 in the build of 2026-12-09, incl. the other
printing of counts printed differently, D5) and a seeded sample of 100 to the page text it cites; the first exhaustive trace found 82 registered-implant figures cited to the wrong page
(summary-only models), which is why the citation nodes exist. The trace is positional (`trace.py`, a third
reader of the layout text that imports neither extractor): the value must be printed in the model's row and in
the fact's own column (a survival value under its YEAR column on a detail page or the k-th percent of the
model's row in its section of a summary table; a count with its rate in its category's QTY / RATE pair; a
registered or active count as the first / second count of a summary row). The earlier trace only required value
and model somewhere on the page, which is why it passed the year-shifted rows of D19.

**D19 A survival row printed with its 1-year value in the FAMILY column** (2024-1 p156: 9 rows, 2025-1 p165: 16
rows). The family name is left out and every value sits one column to the left, so the column
read as "1 YEAR" holds year 2. Both extractors now detect a FAMILY cell that is a single percentage on a
survival table and read it as year 1, the rest as years 2 …; the row is listed in
`extraction/assembly_anomalies.csv` (`survival_y1_in_family_column`). Before, 25 rows had every year shifted by
one (e.g. 5620 2025-1 year 1 read as 99.94%, printed 99.97%). The positional trace (D18) now checks each
survival value under its own YEAR column, so a shift of this kind fails validation (mutation test).
The column under the last year header ("10 YEAR") is not year 11. Where such a row fills it (18 of the 25
rows: 11 values for 10 headers), it reprints the previous edition's 10-year value, equal to it in 18 of 18 rows
(2025-1 5610 INCLUDING: 66.77% = 2024-2 y10; the row's own y10, under "9 YEAR", is 66.30%), and no other edition
prints an 11-year summary value. Rows that stop earlier leave it blank (PM1160, PM1272). The value is kept out
of the curve and listed in `assembly_anomalies.csv` (`survival_stale_last_year_column`); before, it was loaded
as an 11-year point (18 points, 5 of them rising above y10 and excused in `source_anomalies.csv` as a
Kaplan-Meier artefact, now removed). Header reading checked against the neighbouring editions on all 25 rows:
mean absolute difference 0.00-0.24 points with the FAMILY value as year 1, 0.004-3.55 with the header labels.
The positional trace fails a summary survival value whose year lies beyond the table's last "N YEAR" header,
and an independent scan of the layout text of all 41 editions (302 summary and 4,605 detail survival tables)
finds no other row with a value under a non-year column or more values than year columns.

**D20 A survival table that reprints another** (2025-2 p145): the table headed EXCLUDING NORMAL BATTERY
DEPLETION repeats the INCLUDING table of the same page cell for cell (the detail pages and 2025-1 print
different EXCLUDING values, e.g. 5810 detail p141). It is detected (same page, every row label and value equal,
>= 10 cells), not loaded as the EXCLUDING curve, and listed in `source_anomalies.csv`
(`survival_table_reprinted`, a hard check).

**D21 One physical model, one group per edition** (hard check `model_in_one_group`): a model number in two
reporting groups of one edition would count its implants and malfunctions twice (the 2535T case of D13).

**D22 Test fixture is synthetic.** The report is All Rights Reserved, so the committed fixture
(`tests/crm_performance/fixtures/edition_2026_1`, built by `make_fixtures.py`) keeps only the page layout of
seven report pages: model numbers are a digit permutation, family names made-up words, counts and denominators
scaled with random factors (rates recomputed, sums and limits kept), survival rescaled; footers read
"SYNTHC FIXTURE NOTREALDATA SAMPLE"; prose footnotes are replaced (kept: section titles, row and column
labels, and the one-line table-end pointers the parsers use as markers). The fixture has its own rule files (`fixtures/.../rules`, used through
`CRM_RULES_DIR`). An earlier commit on this branch held verbatim text of six report pages; it is removed from
the tree (history is not rewritten here).

**D23 Printed designations** (`printed_designations.csv`): the summary tables print 5157 and 5357, while the
detail page headings and the contents print "5157M/S" and "5357M/S" (every edition 2017-2 … 2023-2), which is
the model number of the St. Jude GUDID records. These two models are linked with method
`printed-designation` (0.90), citing the pages. There is no general suffix rule: the report prints 7120 and
7120Q, or 1688T and 1688TC, as different models.

**D24 Family conformance (kgctl L2).** The 0-1 link score is `rel:matchScore`, not `rel:confidence` (the master
reads a local `confidence` as `core:confidence`, which is high/medium/low; a 0-1 score is what `core:matchScore`
means; the CSV column keeps the name `confidence`). `core:retrievedAt` is `xsd:date` (common/provenance.py).
`void.ttl` is written by `common/void.py` (title, `owl:versionInfo`, `dcterms:issued`) with this folder's
`void.ttl` merged in. Its licence says what it is: facts from an All Rights Reserved report, **not** CC0, until
the PI decides whether such facts can be released under CC0 (kgctl L2-METADATA reports it until then).
