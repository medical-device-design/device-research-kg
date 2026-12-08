# Response to your comments on the October report

**To:** Dr. Marco Romanelli · **Cc:** Raham A. Butt  
**From:** Prabhjot Singh, Mustafa Bukhari, Joshua Ishridas, Ajay Shekar  
**Meeting:** Thursday, 10 December 2026, 1:00 PM  
**Repository:** <https://github.com/medical-device-design/device-research-kg> (public; you have write access)

**Summary.** Your comments were right. In October we called the graph ready before it was easy to use, before we had
explored the data, and before anyone had checked its accuracy. This week we changed the order of work. Each new source
gets an exploratory analysis first, then a converter, then a fixed validation ladder whose results are reported. We
added three sources that join to FDA product codes by exact identifiers or checked name matches. We are building a hub
where a product code page plays the role of a Wikipedia page. Our answers to each comment follow.
_[DRAFT: numbers marked † come from the source pull requests and will be updated by Thursday 11:00 AM.]_

## What we built this week

| Part | What it adds | How it joins to FDA product codes | Status |
|---|---|---|---|
| Open Payments (CMS research payments, 2021–2025) | who funds research on which devices, by year | device identifier (PDI) = GUDID UDI, exact | † |
| Health Canada incidents (1998–2026) | how devices fail (IMDRF problem codes), severity | preferred-name code suffix + name check | † |
| Device cybersecurity (CISA ICS medical advisories, NVD, CWE) | vulnerabilities and fixes | CVE/CWE exact; vendor/product by name, reviewed | † |
| Hub | search, category pages, plain-English questions, product code × year table | – | † |
| Tests | validation ladder per source; CI on every pull request | – | † |

## 1. "How can we expect someone to query our dataset if it takes more effort than finding a Wikipedia page through Google?"

We now treat this as the acceptance test. The hub (`hub/`) has three entry points:

1. **Search, then a category page.** Type a device name, company, CVE or study. A search box (SQLite full-text index)
   finds the FDA product code, and its page shows the category on one screen. The page lists what the category is, its devices,
   research papers, U.S. adverse-event statistics and recalls by year, Canadian incidents with their most common
   problems, cybersecurity advisories with fixes, and research funding.
2. **Ask in plain English** through an MCP server that the user's assistant (e.g. Claude Desktop) calls. The server runs
   read-only queries only, using verified templates first, and always shows the query it ran.
3. **A SPARQL catalogue** of documented queries for people who want the raw graph.

Evidence on Thursday: a live demo, and benchmark accuracy and latency on ~60 questions from `eval/questions.jsonl` (†).

## 2. "Walk me through how the content is parsed and processed, and how that turns it into information we can use."

[`docs/WALKTHROUGH.md`](../WALKTHROUGH.md) traces three real records from raw file to answer. For example,
PubMed paper **18602078** (calcification of intraocular lenses) goes from PubMed XML and PubTator3 to extracted
labels, then to a product-code candidate (**HQL**, Intraocular Lens) and 99 RDF triples. From there it answers questions
such as "how many in-vitro papers concern intraocular lenses" (300 strong candidates) and links to FDA records for HQL
(1,687 PMA records, 75 recalls). The trace also shows two real errors. Lens deposits were extracted as the lens
material. The paper-to-FDA link rests on word matching, which was about 54% precise in the October LLM-reviewed sample.
The Health Canada and Open Payments traces follow the same format (†).

## 3. "What would passing these tests tell us, and what would we still not know?"

[`docs/TEST_REPORT.md`](../TEST_REPORT.md) answers this per source on a seven-step ladder: exploratory analysis,
format, identifiers, reconciliation with raw counts, join rates and collision checks, **human spot-check**, and competency
queries.
**Passing tells us** the data is complete and uncorrupted, well formed, uses valid identifiers, and that join rates are
measured. **It does not tell us** (a) the accuracy of name-matched or extracted links, which only human review measures;
(b) causation, because incident reports are suspected associations; (c) rates, because we have no exposure denominators;
(d) the completeness of the sources themselves.
For the October graph: the October prototype's 221 test functions (99 passing in the run the October report cites) are software
tests on synthetic fixtures. The October accuracy figures came from three LLM reviewers, and 0 of 316 human review rows have been filled in.
This week the team fills in the new review sheets on Thursday morning and reports precision with 95% intervals (†).

## 4. "It sounds like we are making preprocessing decisions before we understand the data."

This was true. The October graph's exploratory analysis (Raham's notebook, 2 November) was done *after* the build.
It rated 6 of 40 checks as problems. Two examples: product-code links at 0.54 precision, and 0 human-reviewed rows. For every new source,
`sources/<key>/eda/EDA.md` is now written **before** the converter, and each decision that follows is recorded in
`DECISIONS.md` with the finding behind it. Examples where exploration changed the design:

- **Health Canada codes collide with FDA codes.** Exploration showed that Canada uses the letters Q–Z for its own codes,
  so a Canadian code can share three letters with an unrelated FDA code. Example: Canadian `84QKQ` (skull clamp) vs FDA `QKQ`
  (digital pathology software). We added a name and panel check. Result: 73.5% of Canadian device rows link to an FDA product
  code. 249 codes (3.8% of rows) are rejected as collisions, and 70 of 70 sampled links were correct in the build check
  (95% CI 94.8–100%). The cruder rule from our first probe (raw word overlap) had wrongly called 3,312 rows of true matches collisions.
- **Excel-mangled identifiers in CMS data.** 92 of 1,855 distinct device identifiers (PDIs) in the probe look like `3.71E+11`. The digits
  are lost, so these are quarantined rather than guessed (†).
- **A reporting break.** Canadian incident volume falls about threefold from May 2025, almost all in "potential for
  death/injury" reports (31,471 in 2023 vs 8,252 in 2025), while injuries and deaths do not fall. We flag it as a change
  in reporting, not a safety trend.

## 5. What evidence shows a meaningful research contribution?

We do not yet claim a finding. What we can show is that the data supports **joins that were not possible before**, and
we have measured them:

- **Research funding → devices, exactly.** 1,562 of 1,600 sampled Open Payments device identifiers (97.6%) resolve
  exactly to GUDID records, covering 692 product codes (2026-12-08 probe, `docs/PLAN.md` §2) (†).
- **Canadian incidents → FDA categories, with a measured error mode.** 327,430 Canadian incident reports (1998–2026)
  now attach to FDA categories at 73.5% of device rows, with collisions measured (3.8%) and rejected. Since 2018 they also code
  the manufacturer's investigation conclusion (design, component, manufacturing, user), which MAUDE does not have
  in structured form.
- **A product code × year table** (inputs F1–F3) that keeps observed zeros apart from missing coverage. The prediction work
  will use it, with a locked later-year test set (†).
Candidate early findings for discussion, only if the numbers hold: failure-mode profiles (IMDRF device-problem codes)
compared with research funding per product code; and categories with many incidents but little research (†).

## 6. Shared GitHub repository

Done. `medical-device-design/device-research-kg` is public. All four students and you (`marcoromanelli-github`) have
write access, and Raham has read access. `main` is protected: changes go through pull requests with CI (lint, unit
tests, RDF and SHACL checks on fixtures).
No data, abstracts or secrets are stored in the repository.

## 7. *The Elements of Statistical Learning*

[`docs/STUDY_PLAN.md`](../STUDY_PLAN.md) has a 15-week plan (ch. 2–4, 7, 9–10, 14, 18). Each week has an owner, a book exercise and an
exercise on our own product code × year table. Chapter 7 (temporal validation and leakage) and chapter 14 (exploration
before preprocessing) respond directly to your comments. We commit to attending every Thursday 1:00 PM meeting, posting
notes by Tuesday night, and keeping a written record of participation.

## Limitations

Counts are reports, not incidence. There are no exposure denominators and no causation. Name-based links (Canadian codes,
cyber vendors) are typed link nodes with a confidence value, not facts. Precision is unmeasured until human review. The local FDA
copy holds MAUDE and UDI **samples** only. Health Canada data stays local until Raham and the PI approve publication.

## Next steps

1. Human review of the samples; report precision with 95% intervals.
2. Next sources: SBIR/STTR awards and USPTO patents.
3. PI approval of namespaces and publication to FRINK (issue open in `bmedesign-kg`).
4. Prediction readiness: freeze H1–H3 definitions and the nine H2 classes, then profile coverage and class balance. No model until then.

## Questions for Raham: the path to a top CS venue

1. Is this a **resource** contribution (a validated, reusable graph plus benchmark) or a **research** contribution
   (a new method or finding)? Which should we aim for first?
2. Which venues and tracks fit? Candidates we would like to discuss: the ISWC or ESWC resource tracks; *Journal of
   Biomedical Informatics*; *Scientific Data*; the KDD applied data science track; the AMIA Annual Symposium.
3. What evaluation would reviewers there expect: human-annotated gold standards, user studies of the "Google test",
   or predictive results on held-out years?
4. What timeline and authorship arrangement do you suggest, given the PI's master repository?

## Individual responsibilities

October roles are from the October report. The assignments for the coming weeks are **proposed** and will be confirmed at the meeting.

| Person | October role | Proposed next |
|---|---|---|
| Prabhjot Singh | Pipeline and VM integration | Coordination, repository and VM; Open Payments review sample; SBIR/STTR source |
| Mustafa Bukhari | Preprocessing and extraction | Health Canada review sample; failure-mode profiles (ESL ch. 14) |
| Joshua Ishridas | Ontology and FDA integration | Ontology review; IRIs and namespaces with the PI; cyber review sample |
| Ajay Shekar | Testing and documentation | Validation ladder and test report; benchmark and scorer; temporal validation protocol (ESL ch. 7) |
