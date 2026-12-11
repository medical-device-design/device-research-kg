# Cross-source check: Canadian incidents vs. CMS research payments per product code

Supports the "candidate early finding" in the memo (§5). Computed 2026-12-08 on the VM, read-only.

**Build used:** the Open Payments side was computed on the build of 2026-12-08. The final build (20261210T223408Z)
changed study keys and study-name redaction; the payment, link and amount fields are what this query reads, but it was not re-run.

**This is a description, not a finding.** Incident counts are reports, not rates. Research payments reach a product code
only when the payment names a device identifier that resolves in GUDID (71.4% of payments). "No payments" therefore means
"no linked payments", not "no research".

## Inputs

- Health Canada: `hc_incidents/out/20261208T220405Z/category_year.csv` (PR #6), years 2021–2024, summed per product code.
  Only codes accepted by the link step (1,544 codes) appear.
- Open Payments: `:3040` dataset `open_payments` (PR #8), program years 2021–2024, query below.

```sparql
PREFIX op: <https://bmedesign.org/open-payments-kg/ns/>
SELECT ?code (COUNT(DISTINCT ?pay) AS ?payments) (SUM(?amt) AS ?usd) WHERE {
  { SELECT DISTINCT ?code ?pay ?amt WHERE {
      ?l a op:ProductCodeLink ; op:linkSubject ?prod ; op:productCode ?code .
      ?m op:ofProduct ?prod ; op:inPayment ?pay .
      ?pay op:programYear ?y ; op:amountUSD ?amt .
      FILTER(STR(?y) IN ("2021","2022","2023","2024")) } } }
GROUP BY ?code
```

The two tables are joined on product code with pandas (left join from Health Canada; codes without payments get 0).

## Results

| Measure | Value |
|---|---|
| Product codes with linked Canadian incidents, 2021–2024 | 1,544 |
| … of which have any linked CMS research payment, 2021–2024 | 374 |
| Product codes with linked CMS research payments, 2021–2024 | 787 |
| Of the 50 codes with the most Canadian incidents, codes with any linked payment | 30 |

The 20 codes with the most Canadian incidents, 2021–2024:

| Code | Incidents | Deaths | Injuries | Payments | USD |
|---|---:|---:|---:|---:|---:|
| FRN | 27,609 | 86 | 621 | 18 | 34,475.15 |
| LZG | 18,379 | 66 | 1,816 | 668 | 12,749,797.70 |
| MDS | 8,029 | 14 | 344 | 524 | 3,730,492.62 |
| FTR | 3,459 | 2 | 2,839 | 771 | 3,400,778.10 |
| FPA | 3,255 | 5 | 94 | 11 | 311,890.09 |
| LHE | 3,137 | 0 | 262 | 0 | 0.00 |
| DTB | 2,869 | 19 | 847 | 6,123 | 16,783,804.33 |
| LLD | 2,847 | 20 | 408 | 0 | 0.00 |
| DXY | 1,381 | 11 | 658 | 0 | 0.00 |
| LWS | 1,219 | 20 | 343 | 23,746 | 21,227,276.61 |
| GAA | 1,120 | 0 | 39 | 0 | 0.00 |
| HQL | 945 | 0 | 223 | 2,621 | 15,387,882.40 |
| FOZ | 805 | 1 | 32 | 16 | 206,598.76 |
| KPF | 632 | 21 | 391 | 0 | 0.00 |
| MGB | 499 | 6 | 72 | 221 | 1,668,319.97 |
| HEB | 487 | 0 | 7 | 0 | 0.00 |
| DSQ | 484 | 84 | 114 | 3,306 | 9,053,235.47 |
| CBK | 483 | 4 | 31 | 26 | 149,640.50 |
| GEI | 470 | 3 | 82 | 1,680 | 10,178,862.12 |
| MKJ | 466 | 20 | 11 | 0 | 0.00 |

## Caveats before anyone reads meaning into this

1. FRN (infusion pumps) also holds 769 HeartWare rows (all years) that Health Canada filed under `80FRN` (see `docs/WALKTHROUGH.md`, trace B).
2. The reporting break of May 2025 is outside this window, but near-duplicate reports are not removed
   (39,662 incidents in 12,749 near-duplicate groups across all years, `docs/TEST_REPORT.md` §2.2).
3. Payments are research payments only, and only those whose device identifier resolves to GUDID. Payments with a
   missing, quarantined or unresolved identifier (28.6% of payments) are not counted for any code.
4. Name-matched Canadian links were 70/70 correct in the build check, but human review is not yet done.
