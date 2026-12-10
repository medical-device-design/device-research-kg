# Blind AI review of the review samples

This replaces the team's manual review (`eval/review/team/`). The same 560 sampled items were checked by
independent AI reviewers that never saw the system's answers or the answer keys.

## How it was run

1. `blind/<tab>.csv` holds only the columns a human reviewer would have seen in the team workbooks: the
   same `TABS` columns from `eval/review/team/team_review.py`, no keys and no system scores. Rejected
   candidates and deliberately wrong values (decoys) are mixed in, unlabelled.
2. Reviewer 1 (one agent per tab group; cybersecurity was split in two) judged every row by the rules
   in `REVIEW_RULES.md` (a copy of the team instructions). It checked each row against public primary
   sources:
   - the Abbott PDFs, page by page;
   - AccessGUDID;
   - the CMS Open Payments API;
   - ClinicalTrials.gov;
   - CISA advisories;
   - openFDA;
   - Health Canada's MDI API;
   - NCI EVS / IMDRF code definitions.
   
   It was told not to read project code, built data or keys. Each verdict has a note and the evidence
   URL in `verdicts/`.
3. Reviewer 2, a different model, re-judged a seeded 20% subset (`second_pass.csv`, 112 items) without
   seeing reviewer 1's answers. This gives an agreement rate.
4. `score_ai_review.py` scores the verdicts against the answer keys (`eval/review/*_key.csv`) and writes
   `ai_review_score.json`. Cybersecurity uses the source's own scorer (`device_cyber_review.score`) on
   `device_cyber_sample_ai.csv`.

```bash
python eval/review/ai_review/score_ai_review.py
```

## Results (reviewer 1; Wilson 95% intervals)

| Check | Result |
|---|---|
| Canada → FDA links the graph accepted | 78/80 correct, 97.5% (91.3–99.3%); 2 unsure (Canadian group narrower), 0 wrong |
| Canada incidents match Health Canada's record | 48/50 (86.5–98.9%) |
| Open Payments: payment matches CMS | 50/50 (92.9–100%) |
| Open Payments: device matches | 34/36 (81.9–98.5%); 2 unsure (an accessory; a brand-only match) |
| Open Payments: trial matches | 6/6 |
| Abbott numbers: planted decoys caught | 8/8 |
| Abbott numbers: real values confirmed | 51/52 confirmed, 0 wrong. The 1 unsure exposed 18 stale "year 11" values, fixed in PR #28. |
| Abbott device links | 40/40 (91.2–100%) |
| Canada device-fault label | 55/60 before the fix. All 4 D13 "falsified device" rows were wrong, fixed in the hc fix (D13 → `falsified_device`). 1 unsure. |
| Cybersecurity links, population-weighted precision | ≥0.25: 69% (62–77%); ≥0.50: about 86%. Category counts now use 0.50 (PR #27, D28). |

**Agreement between the two reviewers:**
- Overall: 118 of 132 verdicts agree.
- Every tab except cybersecurity: 90 of 92. The 2 differences are both D13 rows, and both reviewers flagged the label.
- Cybersecurity: 28 of 40, kappa 0.48. The disagreements are mostly over whether a product counts as an FDA product code that GUDID lists only as a secondary code, for example a programmer listed under its implant's code. That question is genuinely ambiguous. The cybersecurity figures should be read with that in mind.

## Problems the review found

Each is handled before the final run:
- Abbott: 18 values stored as "year 11" (PR #28).
- Canada incidents: device-problem codes missing on 2 of 50 incidents (hc fix; the cause is being investigated: a graph bug or an older extract).
- D13 labelled device_caused (hc fix).
- Cybersecurity category counts using links down to 0.25 (PR #27).

## Limits

- The reviewers are AI models, not people. Independence comes from what they saw (blind inputs, primary sources), not from who they are. Where we designed part of what was reviewed (the device-fault label scheme), the reviewer was asked to judge the scheme against the official code definitions as well as the label.
- The sample sizes give the intervals above. Small strata, such as Open Payments trials (6), carry wide intervals.
