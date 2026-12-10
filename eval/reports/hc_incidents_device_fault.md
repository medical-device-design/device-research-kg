# hc_incidents: derived device-fault label

"Did the device fail?" per incident, derived from the investigation conclusion codes (IMDRF Annex D) already in
the graph. Design and justification: `sources/hc_incidents/DECISIONS.md` D25; mapping:
`sources/hc_incidents/mappings/device_fault_label.csv`.

**The label reflects the manufacturer's or Health Canada's investigation conclusion, not ground truth.** Most
investigations are the manufacturer's own; many are never concluded; the IMDRF terms limit what can be said.
The label is not a defect rate, and `not_device_caused` does not mean the device is safe.

Extract: Health Canada MDI extract of 2026-07-31 (327,430 incidents). Mapping as revised after an independent
check against the FDA/IMDRF definitions (NCI EVS; section 5). Sandbox build 20261209T140000Z, then
the real update through `scripts/run.sh hc_incidents update` under `heavy.lock`: build **20261209T143300Z**
(commit 152c309), validation passed on the production profile with no allowed skips, loaded into :3040
(19,743,165 triples with the ontology; the build wrote 19,742,836, 203,525 basis links). The label counts on
:3040 equal the table below. Live checks against :3040: record trace of 200 incidents (3,197 nodes, 19,345
fields) 0 mismatches; `category_year.csv` recount 44,776 rows over 1,544 codes exact; the hub reads
`ca_fault_*` columns that add up to `ca_incidents` (252,796 linked incidents). Determinism: two full rebuilds
(hash seeds 1 and 2) give byte-identical N-Triples, `category_year.csv`, `pref_code_links.csv` and
`incidents.csv`.

## 0. Update: D13 falsified device has its own label (DECISIONS D27)

Build **20261210T041134Z** (commit f0d08a4, same extract), through `scripts/run.sh hc_incidents update` under
`heavy.lock`; validation passed with no allowed skips; loaded into :3040. D13 "Falsified Device" (NCIt
C139475, a counterfeit) is now `falsified_device`, ranked just below `device_caused`, so it counts as neither
a fault of the named device nor an exoneration. 9 incidents carry D13: 8 moved `device_caused` →
`falsified_device`, 1 stays `device_caused` (it also has a device-caused code).

| Label | Incidents | % of all | % with a conclusion |
|---|---:|---:|---:|
| `device_caused` | 40,049 (was 40,057) | 12.2 | 21.0 |
| `falsified_device` | 8 | <0.01 | <0.01 |
| `known_inherent_risk` | 14,697 | 4.5 | 7.7 |
| `not_device_caused` | 13,635 | 4.2 | 7.2 |
| `unknown` | 259,041 | 79.1 | 64.1 |
| definite (`device_caused` + `not_device_caused`) | 53,684 (was 53,692) | 16.4 | 28.2 |

Checks on this build: SQL implementation, graph and `incidents.csv` agree on all 327,430 incidents (0 unmapped
codes); live record trace on :3040, 200 incidents, 3,197 nodes, 19,345 fields, 0 mismatches; `category_year.csv`
recount exact; linked incidents per label in `category_year.csv` / the hub (rebuilt, `hub/out/20261210T044042Z`):
device_caused 33,838, falsified_device 7, known_inherent_risk 9,773, not_device_caused 10,467, unknown 198,711
(sum 252,796). D06 environment and D08 training stay `not_device_caused` (their NCIt definitions support it);
D1108 foreseeable misuse stays `not_device_caused` (IMDRF hierarchy) and is noted as arguable. Sections 1 to 5
below describe the build before this change (20261209T143300Z); the only difference is the 8 incidents above.

## 1. Distribution

| Label | Incidents | % of all | % of the 190,514 with a conclusion code |
|---|---:|---:|---:|
| `device_caused` | 40,057 | 12.2 | 21.0 |
| `known_inherent_risk` | 14,697 | 4.5 | 7.7 |
| `not_device_caused` | 13,635 | 4.2 | 7.2 |
| `unknown` | 259,041 | **79.1** | **64.1** |
| definite (`device_caused` + `not_device_caused`) | **53,692** | 16.4 | 28.2 |

The definite label is what a model can be trained on: 53,692 incidents (40,057 / 13,635, about 3 : 1).
`known_inherent_risk` is neither and should be kept apart; 302 `device_caused` incidents are `end_of_life`
(D1105) and can be left out on the reason.

`unknown` by reason: no conclusion code 136,916; cause not established (D15) 109,045; conclusion pending (D16)
11,327; D14 without finding C1902 10,830; no appropriate code (D17) 455; retired "unable to exclude device
problem" (D1401) 439; legacy device-device incompatibility (5005) 61.

Reasons, by label (an incident whose deciding codes have several reasons counts under each):

- `device_caused`: design 16,200; component 13,847; manufacturing 6,944; linked to device, not traced further
  (D1501) 3,066; labelling 422; software 376; end of life (D1105) 302; falsified device 9; health disparity
  (D21) 2; AI training/validation 1.
- `not_device_caused`: user 8,938; not traced to device 1,152; environment 1,112; procedure 1,042; patient
  condition 866; maintenance 657; retired "device problem excluded" (D1402) 493; training 196;
  transport/storage 136; another device 108; D14 with C1902 (no device problem confirmed) 4; and smaller ones.
- `known_inherent_risk`: 14,697 (D12 only).

FRN (infusion pump, accepted links only; q22): unknown 20,713; device_caused 20,675; not_device_caused 1,261;
known_inherent_risk 166.

### Effect of the D14 rule and the D1105 / D21 changes

Same extract; before = the first mapping (build 20261209T115647Z), after = this one.

| Label | Before | After | Change |
|---|---:|---:|---:|
| `device_caused` | 39,774 | 40,057 | +283 |
| `known_inherent_risk` | 14,706 | 14,697 | −9 |
| `not_device_caused` | 24,737 | 13,635 | −11,102 |
| `unknown` | 248,213 (75.8% of all; 58.4% of those with a conclusion) | 259,041 (79.1%; 64.1%) | +10,828 |
| definite | 64,511 | 53,692 | −10,819 |

Incidents that moved: `not_device_caused` → `unknown` 10,830 (D14 without C1902); `not_device_caused` →
`device_caused` 272 (D1105 end of life now device_caused and outranks the other codes); `known_inherent_risk` →
`device_caused` 9 (D1105 with D12); `unknown` → `device_caused` 2 (D21). Of the 11,842 incidents with D14 the
findings are: C19 "No Device Problem Found" only 9,665; another finding 2,127; no finding 41; C1902 5; C1901
4. D14 + D15 (1,829 incidents) and D14 + D16 (1,300) are now `unknown` unless another code decides: 2,580 of
the 2,937 incidents with D14 and D15 or D16 are `unknown`, the rest are decided by a device_caused (53),
known_inherent_risk (183) or not_device_caused (121) code.

## 2. Where the precedence rule decides

160,499 incidents have one conclusion code; 30,015 have several. Combinations of labels among an incident's
codes (largest 12) and the label the rule gives (D14 counted as `unknown` unless C1902):

| Labels among the codes | Result | Incidents |
|---|---|---:|
| unknown only (e.g. D15 + D16, D14 + D15) | unknown | 9,869 |
| known_inherent_risk + unknown | known_inherent_risk | 7,854 |
| device_caused + unknown | device_caused | 2,930 |
| not_device_caused + unknown | not_device_caused | 2,923 |
| device_caused + not_device_caused | device_caused | 2,746 |
| not_device_caused only | not_device_caused | 1,199 |
| device_caused only | device_caused | 1,047 |
| known_inherent_risk + not_device_caused | known_inherent_risk | 506 |
| known_inherent_risk + not_device_caused + unknown | known_inherent_risk | 360 |
| device_caused + known_inherent_risk | device_caused | 219 |
| device_caused + not_device_caused + unknown | device_caused | 207 |
| device_caused + known_inherent_risk + unknown | device_caused | 120 |

Sensitivity: the order between `device_caused` and `not_device_caused` matters for 2,953 incidents in the rows
above (2,746 + 207), the order between `known_inherent_risk` and `not_device_caused` for 866 (506 + 360).
Everything else follows from "a concrete attribution beats unknown". Codes most often outranked: D15 (10,107 of
119,152 assignments), D16 (4,916 of 16,243), D11 user (1,471), D14 (1,008 of 11,842), D06 environment (869),
D07 (413), D12 (374).

## 3. Checks (all automated, each shown to fail on broken input)

| Check | Tells us | Does not tell us | Result (real build) |
|---|---|---|---|
| Mapping covers every conclusion code in the raw data (hard check); a conditional row needs an unconditional row for the same code | no conclusion code is silently unlabelled | whether a mapping row is right | 46/46 mapped, 0 unmapped (44 of the 46 have an NCI Thesaurus concept; D1401, D1402 and 5005 have none) |
| Build used the committed mapping (byte-equal copy in `out/`) | the graph was built from the mapping under review | – | equal |
| Graph labels/reasons/basis == separate SQL implementation (`checks/fault_sql.py`) on the raw files | the rule is implemented as written, twice independently | whether the rule is the right one | 327,430 / 327,430 agree |
| Graph-internal re-derivation (SQL rule over the graph's own conclusion and finding codes) | labels are consistent with the codes stored next to them, including the C1902 condition | – | 0 differences |
| `incidents.csv` == SQL implementation | the export says what the graph says | – | 0 differences |
| `category_year.csv` `fault_*` columns recounted from raw | the hub's per-label counts are exact | – | exact (part of the full recount) |
| Raw counts == SPARQL counts (`fault::<label>`, basis links) | totals reconcile | – | pass |
| 5 guards: exactly one label, controlled label, basis is the incident's own conclusion, conclusion without basis, no_conclusion consistency | structural rules hold in the graph | – | all 0 |
| Record trace (200 incidents) includes the label, reason and basis triples | field-level agreement on a seeded sample | – | pass |
| q21 / q22 equal answers computed from the raw files; snapshot | the queries a user would run give the raw answer | – | pass |
| Determinism covers `incidents.csv` | rebuilds are byte-identical | – | byte-identical (2 rebuilds, hash seeds 1 and 2) |

Mutations that must fail validation (`tests/hc_incidents/test_hardening.py`): one code's mapping flipped (D01 →
not_device_caused) in the build or only in validation; a device_caused code added to a multi-code incident in
the raw files after the build or in the graph; a mapping row deleted (D14); a label changed in the graph; and
for the D14 + C1902 condition: the C1902 finding removed from the raw files after the build, the C1902 finding
triple dropped from the graph, and the conditional mapping row deleted. Each fails the checks listed for it.
Unit tests: SQL and pandas implementations agree on random incidents over every code and the C19 findings (3
seeds; both D14 rows reached); precedence cases by hand, including D14 alone, with C1902, C1901, C19, D15,
D16 and D11, D1105 and D21; an unmapped code makes the transform refuse; malformed mappings are refused (also
a conditional row without an unconditional one, or with a non-C finding code); the hub shows `ca_fault_*`
columns that add up to `ca_incidents`.

## 4. Human review

`eval/review/hc_device_fault.csv` (60 items, seed 20261209). 20 targeted items (contested rows and D14; D1105
and D21, also changed, are not targeted), 4 each: D14 with C1902, D14 without C1902, D1102 use error, D1108
reasonably foreseeable misuse, D13 falsified device; then 40 stratified
items, label × single/multi code, 5 per stratum (incidents whose codes carry different labels first). Each item
shows the conclusion and the finding codes. Question: given the codes, is the label right? Not yet reviewed.

## 5. Definitions check and limits

- Every mapping row was checked against the FDA definition of its IMDRF code, taken from the NCI Thesaurus
  through the NCI EVS REST API (`api-evsrest.nci.nih.gov`, concepts carrying an `IMDRF:<code>` cross-reference)
  on 2026-12-09. The mapping file carries the concept id and the definition verbatim for 44 of the 46 codes;
  retired D1401 / D1402 and the legacy term 5005 are not in NCIt and keep Health Canada's term. The IMDRF
  spreadsheet itself was not downloaded.
- What changed after the check: D14 "No Problem Detected" (C91894: "Either it was not confirmed that there was
  a problem with the device, or it was confirmed that there was no problem with the device") is
  `not_device_caused` only with finding C1902 "Device Problem Excluded" (C206572: "The investigation findings
  clearly confirm that there was no problem with the device"), else `unknown`; D1105 end of life (C92048) →
  `device_caused`, reason `end_of_life`; D21 health disparity (C193388) → `device_caused`. D02 component failure
  (C139472: "Expected or random component failure without any design or manufacturing issue") stays
  `device_caused`, with that noted in its rationale.
- Contested, under human review: D1102 use error (C91895: "The interaction between the user and device, or
  sample, caused or contributed to the error. This includes unintended inappropriate use of the device and
  incorrect sample preparation.") and D1108 reasonably foreseeable misuse (C187265: "Problems related to the use
  of a device in a way not intended in the instructions for use, but which may result from readily predictable
  human behavior.") are `not_device_caused`, though both can reflect design / human-factors problems; D13
  falsified device (C139475: "Devices that deliberately and/or fraudulently misrepresent their identity,
  composition or source.") is `device_caused`, though the genuine manufacturer's device did not fail.
- The label inherits every limit of the conclusion codes: assigned mostly by manufacturers, not reviewed for
  each report, coding practice changed over time (IMDRF from 2018; D1401/D1402 added in 2024 and retired in
  2026). Finding codes are sparse (C1902 on 5 of 11,842 D14 incidents), so the D14 rule mostly yields `unknown`.
- The label is per incident; an incident with several devices does not say which device the conclusion is about.
