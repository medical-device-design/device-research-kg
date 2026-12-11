# Response to your comments on the October report

**To:** Dr. Marco Romanelli · **Cc:** Raham A. Butt  
**From:** Prabhjot Singh, Mustafa Bukhari, Joshua Ishridas, Ajay Shekar  
**Meeting:** Thursday, 10 December 2026, 1:00 PM  
**Repository:** <https://github.com/medical-device-design/device-research-kg> (public; you have write access)

**Summary.** Your comments were right. In October we called the graph ready before it was easy to use, before we had
explored the data, and before anyone had checked its accuracy. This week we changed the order of work: exploratory
analysis first, then a converter, then a fixed validation ladder whose results are reported. We added four sources that
join to FDA product codes by exact identifiers or checked name matches, a hub where a product code page plays the role
of a Wikipedia page, a blind review of sampled links and values, and the PI's conformance gate. Our answers follow.
_Final version, 10 December, with the results of the final integration run (`eval/reports/final_run.md`)._

## What we built this week

| Part | What it adds | How it joins to FDA product codes | Status (triples loaded) |
|---|---|---|---|
| Open Payments (CMS research payments, 2021–2025) | who funds research on which devices, by year | device identifier (PDI) = GUDID UDI, exact | Final (18,770,219) |
| Health Canada incidents (1998–2026) | how devices fail (IMDRF codes), severity, investigation conclusions | preferred-name code suffix + name check | Final, local only (19,743,174) |
| Device cybersecurity (CISA, NVD, CWE) | 193 advisories, 532 CVEs, fixes | CVE/CWE exact; product → code by name, scored | Final (120,084) |
| Abbott CRM Product Performance Reports | survival and malfunctions per pacemaker/ICD/lead model, 18 editions | model number → GUDID record, exact (168 links) | Final (2,166,717) |
| Hub | search, category pages, MCP server, product code × year table (7,393 codes × 51 years) | – | Final (2,490,773) |

Loaded together, the five new graphs hold 43,290,967 triples with none shared. With the existing graphs (October
PubMed/FDA graph `mdkg-integrated`, 48,546,832; `clinical-trials-kg`, 332,444,232) the seven hold **424,282,031**.
Nothing has been uploaded to lakeFS or FRINK.

## 1. "How can we expect someone to query our dataset if it takes more effort than finding a Wikipedia page through Google?"

We now treat this as the acceptance test. The hub (`hub/`) has three entry points: (1) **search, then a category
page**: type a device, company, CVE or study and one page shows the category's devices, papers, U.S. adverse events and
recalls, Canadian incidents, cyber advisories and research funding; (2) **plain-English questions** through an MCP
server that runs read-only, verified query templates and always shows the query; (3) a **SPARQL catalogue**.
Evidence: a live demo and a 60-question benchmark (`eval/reports/benchmark.md`). All 60 reference answers reproduce;
search ranks the right entity in the top five for 44 of 47 lookups (94%); a category page loads in 0.014 s (median).
Not yet measured: answers from an LLM assistant through the MCP server.

## 2. "Walk me through how the content is parsed and processed, and how that turns it into information we can use."

[`docs/WALKTHROUGH.md`](../WALKTHROUGH.md) traces three real records from raw file to answer: PubMed paper
**18602078** to the intraocular-lens product code **HQL** (99 triples; 300 strong HQL papers; 1,687 PMA records and 75
recalls), a Canadian incident to the codes of an insulin pump and its supplies (one code collision rejected), and a research payment through
its device identifier to two FDA codes. It also shows real errors: lens deposits extracted as the lens material, and a
paper-to-FDA link based on word matching that was about 54% precise in October.

## 3. "What would passing these tests tell us, and what would we still not know?"

[`docs/TEST_REPORT.md`](../TEST_REPORT.md) answers this per source on a seven-step ladder (exploration, format,
identifiers, reconciliation with raw counts, joins and collisions, **review of a sample**, competency queries).
**Passing tells us** the data is complete and uncorrupted, well formed, uses valid identifiers, and that join rates are
measured. **It does not tell us** (a) the accuracy of name-matched or extracted links, which only review of a sample measures;
(b) causation, because incident reports are suspected associations; (c) rates, because we have no exposure denominators;
(d) the completeness of the sources themselves.
**Blind review** (`eval/review/ai_review/`): 560 sampled items were judged by AI reviewers that saw only what a human
reviewer would see and checked each item against public primary sources, never our code or answer keys. A second model
re-judged 112 items. Results (Wilson 95% intervals): accepted Canada → FDA links 78/80 correct (91.3–99.3%), 0 wrong;
Open Payments payments 50/50 and devices 34/36; Abbott values 51/52 confirmed, 8/8 planted decoys caught, device links
40/40; cyber links about 86% precise at score ≥ 0.50 but 69% at ≥ 0.25, so category counts now use 0.50. The review
found real errors, all fixed: 18 stale "year 11" Abbott values and a mislabelled code (D13, counterfeit devices).
The two reviewers agree on 118 of 132 verdicts, but on cyber only 28 of 40 (kappa 0.48).
**Conformance:** under the PI's `kgctl` gate every graph passes L1; the cyber graph reaches L2. For Health Canada,
Abbott and the hub the only L2 finding is the licence; Open Payments' 4 remaining L2 errors are identifier mapping rows
and a kgctl false positive. All are PI decisions (`docs/CONFORMANCE.md`).
**Final integration run** (PR #15, `eval/reports/final_run.md`). Cross-dataset suite: 68 checks, **58 pass, 3 warn,
7 fail**. All 33 cross-dataset questions equal their independent answers, and the hub equals a raw recount for Open
Payments and Health Canada. The 7 failures are known defects; no measured value differs: (a) the hub writes 0 where a
source has no value (cyber max CVSS and vendor-fix share in 904 of 1,045 cells; Canadian top-problem columns), totals
identical; (b) the hub's `core:sourceDataset` is a string, not a dataset IRI (2 checks); (c) the Health Canada licence
node lacks `core:sourceDataset`; (d) mixed datatypes across graphs for `dct:license`, SKOS labels and 4 hub numeric
predicates. kgctl: every source passes L1 with 0 errors; only cyber reaches L2 (others as above). Tests: 742 passed,
9 skipped, 1 expected failure, 0 failed. Live audit against the sources: in progress at the deadline, added after;
each source passed its own audit earlier tonight.

## 4. "It sounds like we are making preprocessing decisions before we understand the data."

This was true. The October graph's exploratory analysis (Raham's notebook, 2 November) was done *after* the build.
It rated 6 of 40 checks as problems. Two examples: product-code links at 0.54 precision, and 0 human-reviewed rows. For every new source,
`sources/<key>/eda/EDA.md` is now written **before** the converter, and each decision that follows is recorded in
`DECISIONS.md` with the finding behind it. Examples where exploration changed the design:

- **Health Canada codes collide with FDA codes.** Canada uses Q–Z for its own codes, so Canadian `84QKQ` (skull clamp)
  shares letters with FDA `QKQ` (pathology software). A name and panel check rejects 249 such codes (3.8% of rows).
- **Excel-mangled identifiers in CMS data.** 12 device identifiers (5,383 mentions) look like `3.71E+11`; the digits are
  lost, so they are quarantined, not guessed.
- **No dates on fixes.** CISA advisories have no remediation dates, so we do not claim anything about time to fix.
- **A reporting break.** Canadian reports fall about threefold from May 2025, almost all "potential for death/injury"
  (31,471 in 2023 vs 8,252 in 2025); we flag it as a reporting change, not a safety trend.

## 5. What evidence shows a meaningful research contribution?

We do not yet claim a finding. What we can show is that the data supports **joins that were not possible before**, and
we have measured them:

- **Research funding → devices, exactly.** 449,559 CMS research payments name a device (2021–2025;
  $2.37 billion). 98.1% of usable device identifiers resolve exactly to GUDID, so 71.4% of payments reach an FDA
  product code (838 codes).
- **Canadian incidents → FDA categories, with a measured error mode.** 327,430 Canadian incident reports (1998–2026)
  attach to FDA categories at 73.5% of device rows, with collisions (3.8%) rejected. A device-fault label derived from
  the investigation conclusion codes gives device_caused 40,049, not_device_caused 13,635, known_inherent_risk 14,697,
  falsified_device 8 and unknown 259,041 (79%). It reflects manufacturers' conclusions, not ground truth.
- **Device reliability by model.** Abbott's reports give survival curves and malfunction counts per model; 109,113
  printed facts each trace to their page and column.
- **A product code × year table** (inputs F1–F3) that keeps observed zeros apart from missing coverage, for the
  prediction work with a locked later-year test set.

For discussion, not a finding ([`CROSS_SOURCE.md`](CROSS_SOURCE.md)): of the 50 product codes with the most Canadian
incidents in 2021–2024, 20 have no linked CMS research payment. This may reflect coverage (28.6% of payments do not link).

## 6. Shared GitHub repository

Done. `medical-device-design/device-research-kg` is public; all four students and you can push, Raham can read. `main`
is protected: pull requests with CI (lint, tests, RDF and SHACL checks). No data, abstracts or secrets are stored.

## 7. *The Elements of Statistical Learning*

[`docs/STUDY_PLAN.md`](../STUDY_PLAN.md): 15 weeks (ch. 2–4, 7, 9–10, 14, 18), each with an owner, a book exercise and an
exercise on our product code × year table. We will attend every Thursday 1:00 PM meeting and post notes by Tuesday.

## Limitations

**Open Payments privacy.** Independent checks found investigator surnames inside study-name text that our first
privacy check missed; after eight rounds of fixes the final build passes every privacy check, with documented limits
(D24): about 26–34 payments may keep a surname of a person the data never lists, one 2-letter surname glued into a
code remains, and 51 payments show `[PI]` where no person is named. Nothing has been uploaded.
Counts are reports, not incidence: no exposure denominators, no causation. Name-based links are typed link nodes with a
score. The review is by AI models, not people; its independence comes from blind inputs and primary sources. The local
FDA copy holds MAUDE and UDI **samples** only. Health Canada data stays local until Raham and the PI approve publication.

## Decisions needed from the PI

1. **Licences:** Health Canada, Abbott (facts from an "All Rights Reserved" report) and the hub's Canadian columns.
2. **Hub name:** `device-hub` fails the registry rule that names end in `-kg` (REG-SCHEMA): rename or an exception.
3. **Update schedule:** a monthly cron job (today's rule is quarterly plus on demand).
4. **FRINK upload:** nothing has been uploaded.
5. **Registry rows:** the provisional registry entries and identifier mapping rows.
6. **Medtronic and Boston Scientific** product performance reports: whether to add them like Abbott's.

## Next steps

1. Fix the 7 integration failures (hub blanks written as 0 first, then provenance and datatypes); rerun the suite.
2. Publish nothing until the PI decides on licences and registration; then upload with `kgctl conform`.
3. A human check of a subset of the AI review verdicts; next sources SBIR/STTR awards and USPTO patents.
4. Prediction readiness: freeze H1–H3 and the nine H2 classes, then profile coverage and class balance. No model yet.

## Questions for Raham: the path to a top CS venue

1. Should we aim first for a **resource** contribution (validated graph plus benchmark) or a **research** one?
2. Which venues fit: ISWC/ESWC resource tracks, *J. Biomed. Inform.*, *Scientific Data*, KDD ADS, AMIA?
3. What evaluation would reviewers expect (human gold standards, user studies of the "Google test", held-out years)?
4. What timeline and authorship arrangement do you suggest, given the PI's master repository?

## Individual responsibilities

Proposed assignments; October roles in parentheses.

- **Prabhjot Singh** (pipeline, VM): coordination, repository and VM; FRINK upload once approved; SBIR/STTR source.
- **Mustafa Bukhari** (preprocessing, extraction): Health Canada and Abbott data; failure-mode profiles (ESL ch. 14).
- **Joshua Ishridas** (ontology, FDA integration): ontology review; registry entries with the PI; cyber links.
- **Ajay Shekar** (testing, documentation): test report, benchmark, AI-verdict check; temporal validation (ESL ch. 7).
