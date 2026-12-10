# Device-fault label review (hc_incidents, DECISIONS D25)

`hc_device_fault.csv` holds 60 incidents for a human check of the derived device-fault label. Each row shows
every investigation conclusion code recorded for the incident and every investigation finding code (IMDRF
code and Health Canada's English term), the label the pipeline derived (`device_caused`,
`known_inherent_risk`, `not_device_caused`, `unknown`) and its reason. The question: **given the conclusion
code(s) and findings, is the label right?** (yes / no / unsure).

This review judges the mapping and the precedence rule, not the investigation itself: the label is the
manufacturer's or Health Canada's conclusion, not ground truth.

**Since this sheet was made, D13 has its own label** (DECISIONS D27): the blind review found that D13
"Falsified Device" (a counterfeit that misrepresents its identity or source; 3 of the 4 targeted records say
the device was not made by the reporting manufacturer) is not a fault of the named device. D13 is now
`falsified_device`, ranked just below `device_caused`. The four D13 items in the sheet still show the label
they were reviewed with (`device_caused`); the sheet and key are left as reviewed.

- Sample: seed 20261209, 60 incidents.
  - 20 targeted items, 4 each for the contested mapping rows and for D14, whose label changed after the
    check against the FDA/IMDRF definitions (DECISIONS D25): D14 with finding C1902 (`not_device_caused`),
    D14 without C1902 (`unknown`), D1102 use error, D1108 reasonably foreseeable misuse, D13 falsified
    device. The definitions are in `sources/hc_incidents/mappings/device_fault_label.csv`
    (`fda_definition`; 44 of the 46 mapped codes have an NCI Thesaurus concept, retired D1401/D1402 and
    the legacy term 5005 have none).
  - Not targeted: the two other rows changed by that check, D1105 end of life (now `device_caused` /
    `end_of_life`, 302 incidents) and D21 health disparity (now `device_caused`, 2 incidents). Both follow
    the wording of their FDA definition rather than a judgement call, so they only reach reviewers through
    the stratified items below; filter on reason `end_of_life` to leave wear-out cases out.
  - 40 stratified items, label × (one conclusion code / several), 5 per stratum, from the incidents not
    already picked. Within the multi-code strata, incidents whose codes map to more than one label come
    first, so reviewers judge the precedence rule.
  - Incidents without any conclusion code are left out (their label, `unknown` / `no_conclusion`, has
    nothing to judge).
- Key: `hc_device_fault_key.csv` gives each item's stratum, number of codes, the labels among its codes, the
  deciding codes and the stratum size in the build (for weighting a precision estimate back to all incidents;
  the targeted strata overlap the label strata, so weight only the 40 stratified items, and report the 20
  targeted ones per row).
- Rebuild: `python eval/review/hc_device_fault_sheet.py --extract <raw>/extract --out-dir <hc out/<run>>`.
- Write in `notes` when you disagree with the mapping row itself rather than with one incident.

## Adding it to the team workbooks

Not wired in yet (existing review files are unchanged). In `eval/review/team/team_review.py`:

```python
# TABS
    "Canada device fault": (
        "hc_device_fault",
        "item_id",
        [("incident_id", "Incident ID"), ("receipt_date", "Receipt date"),
         ("conclusion_codes", "Investigation conclusion code(s)"), ("finding_codes", "Investigation finding code(s)"),
         ("device_fault_label", "Derived label"),
         ("device_fault_reason", "Reason")],
        {"verdict": YNU},
    ),
# QUESTIONS
    "Canada device fault": "verdict: given the conclusion code(s) and findings, is the derived label right? "
    "(device_caused > falsified_device > known_inherent_risk > not_device_caused > unknown when there are several codes)",
# load_items(): add to the returned dict
        "Canada device fault": read_csv(review / "hc_device_fault.csv"),
```

`collect` then needs a branch that writes the filled verdicts back to `hc_device_fault.csv` (same columns,
`verdict` / `reviewer` / `notes`); scoring is the share of `yes` with a Wilson 95% interval, overall and per
stratum, weighted by `stratum_size` from the key for an all-incident estimate.
