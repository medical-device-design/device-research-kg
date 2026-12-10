# sources/device_cyber/ — medical-device cybersecurity failures and their fixes

Owner: Session 4 — Cybersecurity (see docs/PLAN.md §11). Contract: [../README.md](../README.md).

**What it answers:** which medical devices had disclosed cybersecurity vulnerabilities, what kind of weakness
caused them (CWE), how severe they were (CVSS), whether the vendor shipped a fix or only mitigations, how to
prevent that weakness class in new designs (CWE mitigations), and — through reviewed candidate links —
which FDA product codes / GUDID devices they concern. Exploratory analysis: [EDA.md](EDA.md); choices:
[DECISIONS.md](DECISIONS.md).

## Sources (all public)
| Source | What we take | Licence |
|---|---|---|
| CISA ICS **medical** advisories, CSAF 2.0, `github.com/cisagov/CSAF` branch `develop`, `csaf_files/OT/white/<year>/icsma-*.json` (193 files, 2016–2026) | advisory id/title/dates/revisions, vendor → product → version tree, CVEs, CWE, CVSS, remediations (+ URLs), affected product ids | US Gov, public domain (CC0) |
| NVD CVE API 2.0 (one request per CVE, cached) | published / lastModified / status, English description, NVD CWE, CVSS, CPE match strings, reference URLs | public domain (NVD notice in void.ttl) |
| MITRE CWE catalog `cwec_latest.xml.zip` (v5.0) | name, abstraction, status, description, potential mitigations, ChildOf (view 1000) — only used CWEs + ancestors | © MITRE, CWE Terms of Use, attribution in void.ttl |
| CISA Known Exploited Vulnerabilities (JSON) | flag + date added for our CVEs | public domain |
| FRINK medical-device-kg (read-only SPARQL snapshots) | product codes + labels, GUDID company names × labelers, brands × product codes, device records of exact brands | reference only (no FDA data copied into our graph except labels in link evidence) |

## How raw content becomes usable information (advisor feedback item 2)
1. **fetch.py** — GitHub tree of one pinned CSAF commit → 193 JSON files; every CVE → NVD (6.5 s apart,
   cached); CWE zip; KEV JSON; FRINK snapshots (TSV). Cursor = commit sha + blob shas, NVD check time and
   max lastModified, CWE sha256, KEV hits. `update` downloads only changed files and NVD changes; exit 3 if
   nothing changed.
2. **eda/run_eda.py** — completeness, distributions, duplicates, ID validity, NVD-vs-CSAF agreement →
   `eda_summary.json` (numbers in EDA.md).
3. **csaf.py / cwe.py** — parse CSAF (walk the product tree, collect vulnerabilities, scores, remediations)
   and CWE XML into plain records, used by EDA and transform. validate does **not** use them for its raw
   side: `record_trace.py` reads CSAF, NVD, KEV and CWE with its own plain json / ElementTree code.
4. **linking.py** — name-based candidates: vendor → GUDID labeler, product → FDA product code, product →
   UDI device record (methods/weights in the module docstring).
5. **transform.py** — records → N-Triples via `common.iri` + `common.rdfio` (typed literals, one label each,
   provenance on every node, e-mail scrubbing), plus `category_year.csv`, the review sheet and the blind key.
6. **validate.py** — ladder steps 0–6 → `validation.json`. Step 3 recounts the raw files with the
   independent reader, traces every advisory and every CVE field by field, and recomputes
   `category_year.csv` from the graph; step 4 fails on any check skipped in steps 1–6 (allowed only with
   `DC_OFFLINE=1`: riot, live FRINK); step 6 runs 17 competency queries on the built graph. Work that
   cannot run inside validate is reported as **pending**, never as passed: the team review (step 5) and
   q04, which federates to :3031 and runs on :3040 via `cq.py` after the load. CVSS v2.0 / v3.x / v4.0
   scores are all kept with their version (D21). Checks and their limits: `eval/reports/device_cyber_hardening.md`.

## Graph model (`cyber:` = `https://bmedesign.org/device-cyber-kg/ns/`)
```
Advisory --hasVulnerability--> Vulnerability (CVE) --hasWeakness/nvdWeakness--> Weakness (CWE) --skos:broader--> Weakness
   |  \--hasAffectedProduct--> AffectedProduct --ofProduct--> Product --madeBy--> Vendor (core:Organization)
   |                               ^ affects (CVE known_affected)
   \--hasRevision--> Revision      Remediation --remediates--> Vulnerability ; --inAdvisory--> Advisory ; --appliesTo--> AffectedProduct
Vulnerability --hasScore--> CvssScore (per advisory) ; --hasCpeMatch--> CpeMatch (NVD)
LinkAssertion: linkSubject (Vendor|Product) -> linkObject (FDA labeler | product code | UDI device record),
               linkType, method, confidence, evidence, reviewStatus (unreviewed|accepted|rejected|unsure)
```
Classes/properties: [ontology.ttl](ontology.ttl); constraints: [shapes.ttl](shapes.ttl); dataset/licences:
[void.ttl](void.ttl). IRIs: [iri.py](iri.py).

## Run
```bash
scripts/run.sh device_cyber full     # on the VM; loads :3040 dataset device_cyber only if validation passes
scripts/run.sh device_cyber update
python sources/device_cyber/cq.py --endpoint http://localhost:3040/device_cyber/sparql   # timings, incl. SERVICE query
# record-level trace of what :3040 serves against the raw files (also runs inside validate.py on every build)
python sources/device_cyber/record_trace.py --raw-dir <raw> --endpoint http://localhost:3040/device_cyber/sparql
python eval/review/device_cyber_review.py merge --candidates <run>/review_candidates.csv --key <run>/review_key.csv
python eval/review/device_cyber_review.py score
# review sample (D18): 200 stratified rows, 40 of them double-reviewed; fill this one first
python eval/review/device_cyber_review.py sample            # already drawn; --force redraws (seeded)
python eval/review/device_cyber_review.py score --sample    # precision + Wilson CI, bands, kappa
```
Env: `NVD_API_KEY` (optional, faster), `DC_NVD_MAX_AGE_DAYS` (default 7).

## Outputs for the hub
`out/<run>/category_year.csv` — product code × advisory year: advisories, CVEs, CVEs with vendor fix (+share),
max CVSS v3 (`max_cvss`), critical/high CVEs, known-exploited CVEs, and the link confidence/method/review status behind
the code. Only codes with a candidate link (matchScore ≥ 0.50 or accepted, not rejected) appear; they get a row
for every year 2016…last (0 = observed zero). Absent code = not covered, **not** zero. The cut-off was 0.25
until the blind AI review of the 200-row sample (D28; verdicts and scoring in `eval/review/ai_review/`): population-weighted precision is 69% (95% CI 62–77%) at
≥ 0.25 and about 86% at ≥ 0.50 (band precision 0.25–0.50: 38%, 25–53%; 0.50–0.75: 85%, 73–92%; 0.75–1.00: 96%,
80–99%). Every candidate stays in the graph with its `matchScore`; only the counts use the cut-off, and the
hub, q01/q04/q18 and validate use the same one.

## What the tests tell us / what they do not
They show the graph is well-formed, complete with respect to the raw files, and that identifiers and link
targets resolve. They do **not** show that the name-based FDA links are right (that is the review sheet's
job), nor how many devices in the field are vulnerable; an advisory is a disclosure, not an incident count,
and devices without advisories are not shown to be secure.
