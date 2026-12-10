# hc_incidents review sheet (ladder step 5)

Files:
- `hc_incidents.csv` — the sheet reviewers fill in. It does not show the system's answer.
- `hc_incidents_key.csv` — the blind key. It gives system status, confidence and match class per item, plus `device_rows` and
  `stratum_pairs` for weighting.
- `hc_incidents_sheet.py` — rebuilds both files from a run (seed 20261208).
- `hc_incidents_score.py` — the scorer.

## Items

| Items | What | Sampled from | Question |
|---|---|---|---|
| L001–L100 | 80 accepted + 20 rejected product-code link candidates, shuffled | uniformly from the 1,547 accepted and 308 rejected (HC code, FDA code) pairs | Do the Health Canada device group and the FDA product code describe the same kind of device? |
| I001–I050 | incidents | uniformly from the 327,430 incidents | Does the online Health Canada record match the receipt date, severity, device and problems? |

**`device_problems` shows at most five problems** (the first five English terms in alphabetical order;
`hc_incidents_sheet.py` cuts the list with `probs[:5]`). Two of the 50 incident items have more: I002
(incident 926655, 6 problems; A150208 "Entrapment of Device" is not shown) and I038 (incident 943182, 7
problems; A051201 "Device Dislodged or Dislocated" and A141102 "Increase in Pressure" are not shown). The
graph has all of them: for every one of the 322,975 incidents with a device-problem code, the number of
distinct problem codes in `hci:deviceProblem` equals the raw `INCIDENT_PATIENT_DEVICE_CODE` count (566,291
assignments, 0 incidents differ; checked 2026-12-10 on :3040). A reviewer who sees extra problems online for
these two items is seeing the cut, not a gap in the graph. The sheet is left as it was reviewed.

## How to review

1. Copy `hc_incidents.csv` and put your name in the `reviewer` column.
2. Fill in `verdict` for each item with one of `yes`, `no`, `unsure` or `not found` (`not found` is for incidents only).
   `notes` is free text.
3. Do not open the key until you are done.
4. For agreement, two people review the same items independently, each in their own copy; 20 to 30 shared
   items are enough. To settle a disagreement, add an `adjudicated` column holding the agreed verdict.

To score the copies:

```bash
python eval/review/hc_incidents_score.py --sheet ana.csv --sheet ben.csv --out eval/reports/hc_incidents_review.json
```

## Method

**Final verdict per item.** If every reviewer who answered gave the same verdict, that verdict is final.
If they differ, the item counts as `disagree`: it is left out of every rate and listed in `to_adjudicate`,
unless an `adjudicated` verdict exists. Blank, `unsure` and `not found` are left out of every rate and
counted separately.

**Per-pair rates.** Each sampled pair counts once. These rates describe how well the matcher does across distinct code pairs.
- `link_precision`: of the accepted pairs judged yes or no, the share judged `yes`.
- `false_rejection_rate`: of the rejected candidates judged yes or no, the share judged `yes` (a link the
  matcher should have made). `rejection_accuracy` is 1 minus this rate.
- `incident_agreement`: of the incidents judged yes or no, the share judged `yes`.

Each rate comes with a Wilson 95% interval, which stays sensible at 0 or 100%.

**Incident-row-weighted rates.** Pairs differ greatly in size. In the sample the median accepted pair covers 6
device rows and the largest covers 2,138. So the per-pair precision is not the share of *incident device rows* that are linked
correctly, and that row share is what the hub's counts depend on. The pairs were drawn as a simple random sample
from each stratum, so the row-weighted share is estimated with the ratio estimator

  R = Σ wᵢ yᵢ / Σ wᵢ,

where wᵢ = `device_rows` (raw INCIDENT_DEVICE rows carrying that HC code) and yᵢ = 1 if the pair is judged correct.
Two 95% intervals are reported:
- **Linearised (Taylor):** var(R) ≈ (1 − n/N) · s²_d / (n · w̄²), with dᵢ = wᵢ(yᵢ − R). The finite-population
  correction uses N = `stratum_pairs`. The interval is clipped to [0, 1].
- **Bootstrap:** 10,000 resamples of the reviewed pairs with replacement (seed 20261208), taking the 2.5th and 97.5th percentiles.

Report both. They disagree when a few heavy pairs dominate: `max_weight_share` shows the share of
reviewed rows held by the heaviest pair. If every reviewed pair has the same verdict, both intervals collapse to a point and the
output says so. In that case the per-pair Wilson interval is the uncertainty statement to quote. The same
estimator applied to rejected candidates gives `false_rejection_rate_row_weighted`: the share of device rows
in rejected candidates that should have been linked.

**Reviewer agreement.** Cohen's kappa is computed over the categories `yes`, `no`, `unsure` and `not found`,
using every item that two or more reviewers answered. It is reported for each reviewer pair, for links and
incidents separately, and pooled across reviewer pairs, together with raw percent agreement and the agreement
expected by chance. Kappa is unstable when one category dominates, which is likely here because most links
are correct. Read it together with raw agreement.

`errors` lists every item judged against the system: an accepted link judged `no`, a rejected link judged
`yes`, or an incident judged `no`. Each entry carries its `device_rows`, so a reader can see how many rows the
mistake affects.
