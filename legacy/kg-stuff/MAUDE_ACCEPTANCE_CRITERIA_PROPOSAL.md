# MAUDE link acceptance criteria — proposal for Raham to confirm

Status: **proposal**. The rules below are implemented in `src/mdkg/scraperkg/extract.py` (`maude_device_links`,
extractor 2.5, pmx 2.0.0) and `rdfout.py`, and measured on real records (2026-10-25). They are not yet accepted by the graph owner, and
the precision of the candidate levels has not been measured by human reviewers. Please confirm, change or reject each one.

## 1. Relationship kinds between a publication and MAUDE

A publication never links straight to a MAUDE report by name. Every MAUDE relationship goes through an FDA identifier, a
product code, or an explicit report number.

| # | Kind | How it is derived | Graph | Proposed acceptance |
|---|---|---|---|---|
| 1 | **Same product category** | Publication → stated product code (asserted 510(k)/PMA/HDE/De Novo record's code, or a code written in the text with its label) → MAUDE reports whose device has that product code | confirmed | Accept as *category-level context*. It does not mean the publication studied the reported device. |
| 2 | **Candidate category** | Same join, from a product-code *candidate* (strong / weak) | candidates (review only) | Do not accept until humans have reviewed it. Strong candidates may be promoted only once precision has been measured (§4). |
| 3 | **Derived device match** (was "verified commercial device" before pmx 2.0.0) | All of the following: (a) the publication asserts an FDA identifier (K/P/H/DEN number); (b) that record's product code equals a product code of the MAUDE device's reports; (c) every *distinctive* token of the record's trade name occurs in the MAUDE device label, **or** every distinctive token of the MAUDE label occurs in the trade name. A token is distinctive when it has 3 or more characters, is not a number, and is not a word of the product code's category name. | main graph, `pmx:MaudeDeviceMatch` node with `linkStatus "derived"`, `pmx:viaFdaRecord` (the cited FDA record) and the matcher version; **no** publication → MAUDE device edge | Accept as *the cited FDA record and this MAUDE device label denote the same device / product line*. Never as "the paper mentions this MAUDE device" or "reports its events". |
| 4 | **Candidate device (strong)** | A brand alias found in the publication occurs contiguously in the MAUDE device label, **and** the label's product codes intersect the codes of every FDA record carrying that alias | candidates (level `strong`) | Do not accept until reviewed. |
| — | rejected device match | Anything else (alias only, code disagreement, generic words only) | not written | Never shown in the graph. Counted only for review sampling. |
| 5 | **Explicit report reference** | The text cites a MAUDE report number (MDR key / report number pattern) that exists in the FDA graph | main graph (`asserted`) | Accept: the text names the report directly. |

**Product-line case to decide.** PMA P020050 has supplements S012 and S043. S043 matched the MAUDE label
"WAVELIGHT® EX500 EXCIMER LASER SYSTEM", which is the exact model. S012 matched "ALLEGRETTO EXCIMER LASER SYSTEM", which is
the same PMA product line under an earlier model name. Rule 3 derives both matches (status `derived`).
*Decision needed:* is a product-line match acceptable as a derived match, or should it get its own level, for
example `derived-product-line`?

## 2. Known-positive evidence (real PubMed records, real FDA/MAUDE data)

These are 40 real PubMed records chosen because they cite FDA identifiers or NCT numbers:

- the PMID list is in `known-positives-data/pmids.json`;
- they were fetched with `scripts/make_known_positive_run.py`, and the run is marked `emulated_by`, so it is never mistaken
  for a scraper run;
- they were built with `mdkg.scraperkg` and loaded into local GraphDB with the FDA subset graph.

| Check | Result |
|---|---|
| FDA identifiers asserted in text | 9 reproduced: 510(k) K192764 (2 publications), K213931, K233002, K233249; HDE H980008, H150003; PMA P020050/S012, P020050/S043 |
| Confirmed product-code categories | 9 |
| Kind 1, same product category: MAUDE reports per code | GEI 226, HAW 110, LZS 73, DTE 5, MBU 2, MSH 1 |
| Kind 3, derived device match | PMID 41016970 → ALLEGRETTO EXCIMER LASER SYSTEM (report 3003288808-2014-01676, Injury) and WAVELIGHT® EX500 EXCIMER LASER SYSTEM (report MW5176242, Injury) |
| Kind 3 negative control | The WaveZ device on the same publication shares a brand alias but fails the token/code rule, so it stays a strong candidate and is not verified |
| Kind 5 explicit report reference | 0 in the real data (covered by a synthetic unit test only) |

Representative real records from the in-vitro sample (7,032 records) and the bulk NLM slice (85,165 records), queried in
GraphDB:

| Query | Result |
|---|---|
| `maude_candidate_device_strong` | 35 publications, 25 MAUDE devices, 73 reports (all in candidate graphs) |
| Candidate levels | ProductCodeCandidate strong 524, weak 785; MaudeDeviceCandidate strong 78 |
| Candidates in main graphs | 0 (`candidates_kept_separate`) |

Reproduce:

```bash
bash KG-stuff/scripts/local_kg.sh query KG-stuff/queries/localkg/maude_same_product_code_category.rq
bash KG-stuff/scripts/local_kg.sh query KG-stuff/queries/localkg/maude_derived_device_match.rq
bash KG-stuff/scripts/local_kg.sh query KG-stuff/queries/localkg/maude_candidate_device_strong.rq
```

## 3. What is *not* evidence yet

- Precision of strong/weak candidates. The only figures so far come from an AI reviewer, not from humans:
  product-code strong 0.54, weak 0.41; MAUDE device strong 0.37. They are not human validation and must not be reported as
  accuracy.
- Recall. There is no gold set of publication–device pairs.

## 4. Proposed acceptance procedure

1. Two people label `review/links-human-sample-invitro-v1/link_review_template.csv` (137 rows) and
   `review/links-human-sample-known-positives-v1/link_review_template.csv` (79 rows) independently. The level is hidden from
   them; the key is in `link_key_HIDDEN_from_reviewers.json`. Instructions are in `LINK_REVIEW_GUIDE.md`.
2. Score the labels:
   `KG-stuff/.venv/bin/python -m mdkg.scraperkg --config <cfg> eval-links --labels reviewer1.csv --second reviewer2.csv --key <link_key_HIDDEN_from_reviewers.json>`.
   This reports precision with a Wilson 95% interval for each kind and level, plus Cohen's κ between the two reviewers. Run
   it again on the adjudicated file.
3. Proposed thresholds, for Raham to confirm:
   - **Kinds 1, 3 and 5** stay in the main graphs if the *lower* Wilson bound of precision is at least 0.90 on at least
     25 reviewed links per kind.
   - **A candidate level** may be promoted out of the candidate graphs only if its lower bound is at least 0.90 on at least 50 reviewed
     links. Otherwise it stays review-only.
   - **Inter-annotator agreement** (Cohen's κ) must be at least 0.6 before any threshold decision is made.
4. Record each decision, with the rule version (`EXTRACTOR_VERSION`), in this file.
