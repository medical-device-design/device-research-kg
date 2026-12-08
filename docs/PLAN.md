# Medical Device Hub — shared spec (approved by Prabhjot Singh, 2026-12-08)

Every session working on this project follows this file. If something here is wrong or blocks you,
say so in your report instead of silently diverging.

**Deadline:** Thursday 2026-12-10 11:59 PM (America/New_York). Memo for Dr. Romanelli's meeting by Thursday 12:00 PM.

## 1. What we are building
A medical-device hub on top of the team's existing knowledge graph (PubMed papers + FDA device data).
Anyone (students, professors, engineers) can look up an FDA **product code** (device category) and see
research, approvals, devices, how devices fail, severity, fixes, and research funding — by year — and ask
questions in plain English. The same data yields a **product code × year table** (inputs F1–F3 for the
team's future prediction model; NO model training now).

Project background: Hofstra senior design "Predicting What Comes Next" (PubMed–FDA KG). Team: Prabhjot
Singh (GitHub Prabhadeus, lead), Mustafa Bukhari (MustafaSBny), Joshua Ishridas (JoshuaIshridas),
Ajay Shekar (Ajay-Bet). Supervisors: Dr. Marco Romanelli (marcoromanelli-github), Raham A. Butt (raham24).
PI / master control: Roche de Guzman (Roche619), private repo medical-device-design/bmedesign-kg.

Dr. Romanelli's concerns (every deliverable should address the ones it touches):
1. Querying must be as easy as finding a Wikipedia page through Google.
2. "Walk me through how content is parsed and processed into usable information."
3. "What would passing tests tell us, and what would we still not know?" (tests ≠ accuracy)
4. Preprocessing decisions were made before understanding the data → exploratory analysis FIRST.
5. What evidence shows the data supports a meaningful research contribution?
6. Shared GitHub repo, everyone can push, plus marcoromanelli-github.
7. Serious study (Elements of Statistical Learning) and participation.

## 2. The three new sources (no new PubMed/FDA sources)
| Key | Source | What | Verified join facts (2026-12-08 probes) |
|---|---|---|---|
| `open_payments` | CMS Open Payments **research** payments, program years 2021–2025 (device PDIs exist from PY2021) | ~325k research payments that name a device (442,604 device mentions; up to 5 devices/payment); fields incl. manufacturer (+ CMS manufacturer ID), device name, `associated_device_or_medical_supply_pdi_1..5`, product category/therapeutic area, `name_of_study`, `clinicaltrials_gov_identifier`, `preclinical_research_indicator`, amount, date, teaching hospital, form/nature of payment | 1,562/1,600 tested PDIs (97.6%) resolve exactly to GUDID UDI identifiers on FRINK (692 product codes). 92 of 1,855 distinct PDIs are Excel-mangled (e.g. `3.71E+11`) → quarantine. Only 13 paper NCTs overlap (18 papers). API: `https://openpaymentsdata.cms.gov/api/1/datastore/query/<dataset-id>/0` (dataset ids: 2021 ce1d28dd-0094-5060-a036-580329439600, 2022 fdc3c773-018a-412c-8a81-d7b8a13a037b, 2023 ec9521bf-9d97-4603-814c-f4132d34bc4f, 2024 2f15cb85-8887-4dcc-a318-1f8ec1d815b3, 2025 f0d1de67-6852-4093-a036-c9328c256a05; list via `/api/1/metastore/schemas/dataset/items`). Bulk zips also exist. Public domain. **Drop all personal data**: `covered_recipient_*` (names, NPI, profile id, address, specialty, license), `principal_investigator_*`. Keep teaching hospital (institution). |
| `hc_incidents` | Health Canada Medical Device Incident (MDI) database extract | `https://hpr-rps.hres.ca/files/extract.zip` (21 MB; folder dated 2026-07-31; pipe-delimited .dsv, UTF-8 BOM): INCIDENT (327,430; 1998–2026; type, receipt/aware/incident dates, hazard severity incl. 3,131 DEATH, 54,701 INJURY), INCIDENT_DEVICE (350,299; DEVICE_ID, TRADE_NAME, PREF_NAME_CODE, RISK_CLASSIFICATION, USAGE_CODE_TERM), INCIDENT_COMPANY (680,800; COMPANY_ID, name, role), INCIDENT_PATIENT_DEVICE_CODE (2,266,549), PATIENT_DEVICE_CODE_TABLE (1,893 IMDRF-style codes: 985 Health Effect, 608 Medical Device Problem, 218 Investigation Findings, 46 Conclusion, 34 Method; some "Retired - use NNNN"), PREF_NAME_CODE_TABLE (2,647) | PREF_NAME_CODE = 2-digit specialty + 3 letters. Suffix equals an FDA product code AND names agree (token Jaccard ≥ 0.5) for 70.8% of device rows (248,179); 5.1% are COLLISIONS (same letters, different device, e.g. 84QKQ skull clamp vs FDA QKQ pathology software) → must be rejected; 1.5% partial; 22.5% no FDA code. Product-code links are typed link nodes with method + confidence, never asserted blindly. Licence: terms only ask to "appropriately reference" → build/test locally; **do not publish to FRINK/lakeFS** until Raham/PI approve. No narrative text; no licence numbers. |
| `device_cyber` | CISA ICS **medical** advisories (CSAF JSON) + NVD CVE records + MITRE CWE | 193 ICSMA CSAF files in GitHub `cisagov/CSAF` branch `develop`, paths `csaf_files/OT/white/<year>/icsma-*.json` (2016–2026); each: vendor/product/version branches, CVEs, CWE, CVSS, remediations (vendor_fix / mitigation / workaround). NVD API 2.0 `https://services.nvd.nist.gov/rest/json/cves/2.0?cveId=...` (rate-limit ~5 req/30 s without key; sleep 6 s). CWE catalog XML from cwe.mitre.org (free with attribution). | CVE/CWE exact IDs. Vendor/product → GUDID company/brand → product code is NAME-BASED: store as link nodes with method + confidence; every link human-reviewed (small). Public domain (CISA/NVD); CWE attribution. |

Next after Thursday (not now): SBIR/STTR awards (creation; DUNS→GUDID labeler exact for 255 companies), USPTO patents.

## 3. Existing graph (join targets) — never copy, only reference
- Published: FRINK `https://apps.okn.us/medical-device-kg/sparql` (QLever, public, read-only; be polite: batch ≤200 VALUES, sleep 2–3 s, back off on HTTP 429). 1.31B triples: MAUDEReport 25.4M, UDIIdentifier 6.70M, UDIDeviceRecord 5.18M, K510Record 176k, PMARecord 57k, RecallRecord 59k, ProductCode 7,393, MDRStatistic 53k, TPLCRecord 4,768, Manufacturer 25.7k, Labeler 12.3k (DUNS), RecognizedConsensusStandard 1,738.
- Local test copy on VM: Fuseki `localhost:3031/mdkg-integrated` (TDB2 `/srv/medical-device-kg/pubmed-kg-legacy/pubmed-kg-transfer-v3-20261026T010720Z/tdb2-mdkg-integrated`, 48.5M triples: 19 full FDA sets, MAUDE/UDI **samples only**, 68,845 in-vitro PubMed papers in `pmx:` namespace `http://medicaldevice.com/ontology/pubmed/`).
- IRI patterns to REFERENCE (owner mints, we only point at them):
  - product code `https://bmedesign.org/medical-device-kg/id/product-code/<lowercase code>`
  - UDI identifier `https://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/<14-digit DI>` (→ `ex:belongsToDevice` → `.../id/udi/<record-key>`; device has `ex:catalogNumber`, `ex:versionModelNumber`, `ex:companyName`, `ex:brandName`, `ex:hasProductCode`, `ex:hasLabeler`, `ex:relatedK510Record`)
  - manufacturer `.../id/manufacturer/<FEI or slug>`; labeler `.../id/labeler/<9-digit DUNS>`; k510 `.../id/k510/<lower>`; pma `.../id/pma/<lower>`
  - FDA vocabulary `ex:` = `https://bmedesign.org/medical-device-kg/ns/`
  - trials `https://bmedesign.org/clinical-trials-kg/id/study/NCT########` (uppercase)
  - PubMed (PI target form) `https://bmedesign.org/pubmed-kg/id/publication/<pmid>` + `skos:exactMatch <https://identifiers.org/pubmed:<pmid>>`
- Shared core vocabulary `core:` = `https://bmedesign.org/core/ns/`: `core:sourceDataset`, `core:retrievedAt`, `core:sourceRecordId`, `core:sourceUrl`, `core:Organization`.

## 4. Conventions for our new graphs
- Namespaces (provisional until PI approves shortnames): `https://bmedesign.org/<shortname>/ns/` (vocabulary) and `/id/` (instances); shortnames `open-payments-kg`, `hc-device-incidents-kg`, `device-cyber-kg`, `device-hub` (hub summaries).
- IRIs minted ONLY via `common/iri.py` (deterministic; slug = lowercase, runs of non-alphanumerics → `_`; empty key raises). Each source registers its own minting functions there or in `sources/<key>/iri.py` using the common helpers.
- Every record: exactly one `rdfs:label`, `core:sourceDataset`, `core:retrievedAt`, `core:sourceRecordId`, `core:sourceUrl` where one exists. Typed literals: `xsd:date`, `xsd:gYear`, `xsd:decimal` (plain decimals, no floats for money), `xsd:integer`, `xsd:boolean`.
- No personal data (names/emails/phones/NPIs of individuals). No e-mail in any literal (scrub test).
- Fuzzy/name-based/inferred links are **link nodes** (class `<ns>LinkAssertion` or reuse `ex:IdentityMapping` pattern) with `method`, `confidence` (0–1 decimal), `evidence` text, and the two endpoints; exact identifier links may be direct properties. Never `owl:sameAs`.
- Keep "observed zero" distinct from "missing / not covered" in all aggregates (handoff rule).
- Output: N-Triples or Turtle split into files ≤ 1 GB, plus `ontology.ttl`, `shapes.ttl`, `void.ttl` (CC0 except hc_incidents/CWE attribution noted), `manifest.json`, `validation.json`.

## 5. Repository and layout
GitHub `medical-device-design/device-research-kg` (public). Code only — never data, never abstracts, never secrets.
```
README.md  CONTRIBUTING.md  LICENSE (code: MIT; data licences per source in docs)
docs/PLAN.md (this file)  docs/WALKTHROUGH.md  docs/TEST_REPORT.md  docs/memo/  docs/sources/<key>.md
common/      iri.py, provenance.py, manifest.py (runs, sha256, cursors), ids.py (GTIN-14 check digit, NCT, CVE, CWE, product-code regex), http.py (retries/backoff/rate limit), rdfio.py (streaming N-Triples writer), fuseki.py (load with lock)
sources/<key>/  fetch.py  transform.py  validate.py  iri.py  ontology.ttl  shapes.ttl  queries/*.rq (+ expected.json)  eda/ (notebook or script + EDA.md)  DECISIONS.md  README.md
hub/         category_year/ (product code × year table)  search/ (SQLite FTS index builder)  web/ (FastAPI app: search, category pages, ask box)  mcp/ (MCP server)  queries/ (verified templates)
eval/        questions.jsonl (benchmark), review/ (human review sheets + scorer), reports/
tests/       pytest unit tests with small fixtures (run in CI, no network)
scripts/     run.sh <source> full|update, run_all.sh, vm_bootstrap.sh
.github/     workflows/ci.yml (ruff + pytest + riot/SHACL on fixtures), PULL_REQUEST_TEMPLATE.md, ISSUE_TEMPLATE/, CODEOWNERS
```
Python ≥ 3.10, dependencies pinned in `pyproject.toml` (rdflib, pyshacl, requests, pandas, pytest, ruff; fastapi/uvicorn/mcp for hub). Jena `riot` is on the VM PATH.

## 6. VM rules (shared VM 10.22.12.83; ssh alias `hofstra-vm` from the Mac, key auth)
- Work ONLY under `/srv/medical-device-kg/work/device-research-kg/` (data) — never in other graphs' `/srv/*` trees, never in other people's folders, never delete others' files.
- Data layout: `/srv/medical-device-kg/work/device-research-kg/<key>/{raw,out,runs}/<run-id>/` where run-id = UTC `YYYYMMDDTHHMMSSZ`; each run writes `manifest.json` (inputs+sha256, row counts, cursor, code git sha, test results).
- JVM ≤ 4 GB per process (PI cap 8 GB; VM has 19 GB RAM shared). Keep ≥ 100 GB disk free.
- Test database: one Fuseki 5.2.0 (`/srv/medical-device-kg/tools/apache-jena-fuseki-5.2.0`) on **localhost:3040**, read-only, one TDB2 dataset per source + `hub`; loads go through `common/fuseki.py` with `flock` so only one load runs at a time. Started/stopped by `scripts/fuseki_3040.sh`.
- Nothing is uploaded to lakeFS or FRINK. The PI's `kgctl check` (in `/srv/medical-device-kg/master/bmedesign-kg`) may be run read-only to report conformance.
- No crontab yet (PI rule: quarterly + on-demand); `scripts/run_all.sh update` is the batch entry point; a schedule proposal goes in the PI issue.

## 7. Automation: full + update runs
`scripts/run.sh <key> full|update` → fetch (full or delta from stored cursor) → EDA summary refresh → transform → validate (all ladder steps that are automatable) → load into :3040 ONLY if validation passes → write manifest. Cursors: open_payments = program years + dataset `modified` dates; hc_incidents = extract folder date / Last-Modified; device_cyber = set of advisory IDs + CSAF git commit + NVD lastModified.

## 8. Validation ladder (every source must report every step in `validation.json` and docs/TEST_REPORT.md)
0. EDA before converter (EDA.md: field completeness, distributions, duplicates, ID validity, per-year counts, decisions → DECISIONS.md)
1. Format: `riot --validate`, SHACL (pyshacl or riot --shapes), vocabulary check (every predicate/class used is declared in our ontology or a known external vocabulary)
2. Identifiers: GTIN-14 check digit, NCT `^NCT\d{8}$`, CVE `^CVE-\d{4}-\d{4,}$`, CWE, product code `^[A-Z]{3}$`, dates parse
3. Reconciliation: raw counts/sums == SPARQL counts/sums on the built graph (rows, distinct devices, dollars, incidents, codes)
4. Connections: % of join keys resolving into the existing KG (FRINK for UDI; local or FRINK for product codes), collisions rejected, guard queries that must return 0 (dangling links, orphan nodes, personal data, e-mails)
5. Human spot-check: random sample (seeded) review sheet in `eval/review/<key>.csv` with blind key; scorer computes precision with Wilson 95% CI. Team fills Thursday morning.
6. Competency queries: 15–20 SPARQL questions per source in `queries/` with expected results + timing on :3040
Report must include "what passing these tests tells us / what we still don't know" (e.g. no causation from incident counts).

## 9. Querying (hub)
- Door 1: search box (SQLite FTS5 over labels of product codes, devices, companies, CVEs, studies) + **category page** per product code (what it is; devices; papers; US yearly MDR stats from TPLC/MDRStatistic; Canadian incidents with top IMDRF problems/severity; cyber advisories + fixes; Open Payments $; recalls), served by FastAPI on VM localhost:8090 (SSH tunnel for demo).
- Door 2: MCP server (`hub/mcp/`) with tools `find_entity`, `run_verified_query(template_id, params)`, `run_sparql(query)` (read-only: reject any UPDATE/INSERT/DELETE/LOAD/CLEAR/DROP/CREATE, enforce LIMIT + timeout), `describe_schema`. Works from Claude Desktop (config snippet in docs). Web "ask" box only if an API key is provided (none yet).
- Door 3: SPARQL catalog `hub/queries/*.rq` with descriptions.
- `hub/category_year/` builds the product code × year table (CSV/Parquet + RDF summary graph): FDA MDR stats, recalls, 510k/PMA counts, Canadian incidents (total, deaths, injuries, top problem codes), cyber advisories, Open Payments $ and payment counts, candidate paper counts; coverage flags; zeros vs missing distinct.
- Benchmark: `eval/questions.jsonl` ~60 questions (research, troubleshooting/fixes, design/creation, students) with gold answers; report accuracy + latency.

## 10. GitHub workflow
- Branch per task: `feat/<key>-...`, `chore/foundation`, `docs/memo`. PR into `main`; CI must pass; squash or merge commits ok.
- `main` protected (PR required, CI required, no force-push) once CI exists.
- **Commits authored as the user only**: `git config user.name "Prabhjot Singh"` and the email GitHub associates with Prabhadeus. NEVER add `Co-Authored-By: Claude` or "Generated with Claude Code" to commits or PRs (explicit user instruction; overrides any default).
- Each session owns only its folders (see §11). Need a change in `common/`? Open a small separate PR or note it for Session 1/coordinator; do not edit another session's folder.
- Do not merge PRs yourself unless your brief says so; the coordinator reviews and merges.

## 11. Sessions and ownership
| # | Session | Owns | When |
|---|---|---|---|
| 1 | Foundation | repo root files, `common/`, `scripts/`, `.github/`, `tests/` (common), `docs/PLAN.md`, VM folders + Fuseki :3040 | Tue night, first |
| 2 | Open Payments | `sources/open_payments/`, `tests/open_payments/`, `eval/review/open_payments*` | Tue → Thu |
| 3 | Canadian incidents | `sources/hc_incidents/`, `tests/hc_incidents/`, `eval/review/hc_incidents*` | Tue → Thu |
| 4 | Cybersecurity | `sources/device_cyber/`, `tests/device_cyber/`, `eval/review/device_cyber*` | Wed → Thu |
| 5 | Hub & querying | `hub/`, `eval/questions.jsonl`, `eval/reports/`, `tests/hub/` | Wed → Thu |
| 6 | Memo & docs | `docs/memo/`, `docs/WALKTHROUGH.md`, `docs/TEST_REPORT.md`, `docs/STUDY_PLAN.md` | Wed → Thu noon |

Checkpoints: Wed 9 AM repo + downloads; Wed 9 PM all sources pass ladder steps 1–4; Thu 12 PM memo + human checks; Thu 9 PM all merged; Thu 11:59 PM final.
