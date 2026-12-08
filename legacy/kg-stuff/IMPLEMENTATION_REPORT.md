# Implementation report: `mdkg` PubMed → Medical Device KG pipeline (v1.0.0)

Date: 2026-10-22. Companion to `PUBMED_PIPELINE_AUDIT.md`.

Scope boundaries:

- Nothing was committed or pushed.
- The FDA repository (`../KG-Pipelines`) was only read.
- No GraphDB repository was created, modified or loaded.
- No full-corpus run was started.

All numbers below come from real runs on this machine unless they are labelled **projection**. Every evaluation label came from **independent LLM reviewers. These labels are not a human gold standard.**

Machine: Apple Silicon, 8 cores, 30 GiB free of 460 GiB.

Measurement caveat: during today's runs, Roblox Studio and Roblox Player were using about 5.8 of the 8 cores. So timings marked "contended" are pessimistic.

---

## 1. What was implemented

A new package, `src/mdkg/`, with the `mdkg` CLI. The legacy `pubmed_kg` v0.6 engine is untouched and still passes its tests.

| Area | Implementation |
|---|---|
| Index | One Parquet partition per source file (`index/files/<file>/<table>.parquet` + `_SUCCESS.json`), queried through DuckDB views. A *current view* keeps the latest version of each PMID across baseline, update and E-utilities sources, applies deletions, and is scoped to the newest completed baseline vintage. |
| Streaming / bounded memory | `lxml.iterparse` with element clearing. Batched writers (`batch_records`). Peak RSS is about 580–650 MiB per worker. |
| Storage safety | `StorageGuard` enforces `reserve_free_gib` (free-space floor) and `max_data_gib` (cap on the data directory). Both are checked before each file is submitted. Every ingest needs an explicit scope (`--files`, `--max-files` or `--all`). `--all` first projects total storage and refuses if it would exceed the limits; on this machine it refuses (27.9 GiB projected against an 18 GiB cap). Raw downloads are deleted after a successful parse (`keep_raw=false`). |
| Resumability | SQLite ledger (`state/ledger.sqlite`) recording status, attempts, MD5, timings and parser/detector/catalog versions per file. Partitions are written atomically (`_tmp` → rename). An exclusive run lock prevents concurrent ingests. Orphaned `_tmp` directories are cleaned at start. `reprocess --stale` rebuilds partitions whose detector or catalog version is out of date. |
| Modes | `ingest` (baseline and/or update files). `update` (daily update files only). `fetch` (E-utilities by PMID list or `--esearch` query; POST efetch; overlays never override file-sourced records). `ingest-local`. |
| Metadata | Dates (including MedlineDate and seasons), languages, authors with ORCID and affiliations, MeSH with qualifiers, publication types, DOI/PMC, grants, keywords, chemicals, supplementary MeSH, comments/corrections (including retractions), references, databank accessions. Canonical IRI: `https://pubmed.ncbi.nlm.nih.gov/{PMID}/`. |
| Device detection | Layered signals, each stored as an evidence row: (1) curated MeSH tree rules across the whole tree, not only E07; (2) the MeSH `instrumentation` qualifier; (3) about 40 curated lexicon patterns, with case-sensitive abbreviations; (4) MeSH entry terms; (5) FDA product-code terms; (6) FDA brand names, filtered for ambiguity against a 90k-record background; (7) regulatory identifiers; (8) combination cues (AI plus clinical diagnosis); (9) non-clinical context dampening. Scoring is a category-capped sum giving levels `high` / `candidate` / `weak` / `none`. The final relevance score also adds FDA-identifier and ClinicalTrials.gov device-trial evidence. |
| FDA linking | Deterministic identifier extraction for 510(k) `K######`, De Novo `DEN######`, PMA `P######` (with `/S###` supplements), N-prefixed PMAs (only in PMA context), HDE `H######`, labelled product codes, and GS1 device identifiers. Matching uses exact literals in a catalog built by streaming the FDA TTL (289,392 records). Statuses: `asserted` (identifier in the catalog plus regulatory context or a strong form), `category` (product code, one canonical IRI per code, so matches are not multiplied), `candidate`, `unresolved`. **Name-only linking is computed into `name_candidates.parquet` but is excluded from the RDF by default** (`rdf_include_name_candidates=false`). |
| ClinicalTrials.gov | API v2 device-intervention sweep (76,673 studies) plus targeted fetches of NCT IDs cited in PubMed. Trial↔publication links come from PubMed databank fields, NCT IDs in text, and CT.gov reference lists. Trial→FDA links come from regulatory identifiers in trial records. |
| PubTator3 | Batched 100 PMIDs per request, with resumable per-PMID status. **Identity bug fixed:** null, `-`, `None` and empty identifiers are kept as distinct unnormalised mentions instead of collapsing into one entity. |
| RDF | Compact gzip N-Triples partitions under the `pmx:` ontology (15 classes, 81 properties, 40 device categories), reusing dcterms/bibo/foaf/prov/cito/org. No abstract or full text is exported. Validation covers a full parse, declared-term checks, FDA IRI existence against the FDA graph, the publication IRI pattern, and SHACL on sampled publications. GraphDB artifacts (`repo-config.ttl` for a **new** test repository, `load.sh`, README) are generated but not executed. |
| Evaluation | Stratified sampler. Recall strata are independent of the detector: random, unindexed, no-abstract, and 8 topic queries built from text words that exclude the matching MeSH. Precision strata are selected by the detector. Includes an annotation guide and template, held-out sampling (`--exclude-labels`), strict/lenient scoring at candidate/high thresholds with Wilson 95% CIs, and a link-precision sampler and scorer. |
| Other | Legacy repo fixes: 4 missing SPARQL files were restored verbatim from `queries/README.md`, which fixed the 2 failing tests. Also `pyproject.toml` entry point, `.gitignore`, `mdkg.example.json`, a rewritten README, and 48 new tests. |

## 2. What is missing / not done

- **Full corpus not processed.** This is by design: it needs your approval and more disk than is free (see §5).
- **No human gold standard.** All labels come from independent LLM reviewers. Two qualified human reviewers with adjudication and kappa are still needed. The sampler, guide and template are ready for that.
- **Name-only FDA linking stays disabled.** Measured precision (§7) is below a reasonable threshold for automatic assertion.
- **No compaction of superseded record versions.** Old versions stay in their source partitions and the current view filters them out. This costs about 10–15% extra index space at full-corpus scale.
- **GraphDB not loaded.** Artifacts only, per your instruction.
- **PubTator enrichment is partial.** 40,000 PMIDs requested; 38,472 complete.
- **No full text** (PMC OA). Detection uses only title, abstract, MeSH and keywords; abstracts are transient.
- **No GUDID catalog.** GS1 DIs are extracted from text but not resolved.
- **No cross-check between identifier and device name.** See §10.
- **Single MeSH vintage** (2026); a vocabulary refresh means re-running `scripts`/`meshvocab.build`.
- `det_regulatory_id` could not be re-evaluated on the held-out sample: all 23 such records in the index were already used in the dev sample.

## 3. Tests

`PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q` → **156 passed, 0 failed**: 108 legacy and 48 new in `tests/test_mdkg.py`. The two previously failing legacy tests now pass because the missing query files were restored verbatim.

New tests use clearly labelled synthetic fixtures (`tests/fixtures_mdkg/`). They cover:

- parsing edge cases (malformed PMID, duplicates, MedlineDate);
- update semantics (revision, retraction, deletion);
- resume after a simulated crash, the run lock, and orphan cleanup;
- overlay numbering, and the storage guard refusing work;
- identifier extraction (N-prefix only in PMA context, PMA supplements, De Novo, HDE, dirty product codes);
- no multiplied product-code matches;
- PubTator null-identifier mentions;
- CT.gov merge and trial links, and background-reference weighting with exact score deltas;
- RDF validity, that no text bodies are exported, and that streams do not interfere.

Note: `src/pubmed_mdkg.egg-info/*` (tracked in git) changed because of the editable install. Revert with `git checkout -- src/pubmed_mdkg.egg-info` if you don't want it.

## 4. How much of PubMed can be processed

**Processed so far** (real data, vintage 2026):

- 13 of 1,334 baseline files: 364,989 records, spread across the file range from n0001 to n1334.
- 5 of 358 update files: 81,095 records and 379 deletions.
- 1,490 records from E-utilities.

That gives 439,033 current articles, about 1.1% of the corpus.

**Capacity:** the design has no corpus-size ceiling. Memory per worker is constant, and processing is per file and resumable. The limit on this machine is **disk**: 30 GiB free, with a 10 GiB reserve and an 18 GiB cap in `mdkg.json`.

- Compact profile: the full corpus fits within the 18 GiB cap (about 11–12 GiB index plus about 3–9 GiB RDF).
- Full profile: does not fit. It needs about 20 GiB of index plus RDF.
- `mdkg ingest --all` currently refuses, as intended. Its own projection (27.9 GiB) is deliberately conservative because it uses recent-file sizes.

## 5. Storage and runtime

Measured:

| Metric | Value |
|---|---|
| Index size, full profile | 171–690 bytes/record depending on era (older records are sparser); 665 B/rec on n1300 |
| Index size, compact profile | 338 B/rec on n1300 (≈ 55% of full) |
| Raw XML (gz), transient | 274–2,800 B/rec; whole corpus listed at 51.7 GB baseline + 20.1 GB updates (downloaded one file at a time and deleted) |
| Parse + detect, single process | **4.1 ms/rec** (n1300, lightly loaded, before v1.1 rules); **10.9 ms/rec** (n1300, v1.1, contended by ~5.8 cores of external load) |
| 4-worker wall-clock, demo | 16 files / 386,084 records in 550 s (**1.42 ms/rec effective**, including download) |
| 4-worker wall-clock, v1.1 rebuild (contended) | 18 files / 427,416 records in 5,101 s (one file needed a retry after an NCBI read timeout) |
| Link + relevance | 151 s for 439k articles |
| FDA catalog build / calibration | 17 s / 44 s |
| CT.gov sweep | 79,177 studies, 24 MB, 71 s |
| PubTator | 20,000 PMIDs in 81–216 s (≈ 90–250 PMIDs/s) |
| RDF export / validation (device scope) | 82,383 publications → 12.25M triples, 104 MB gz, 56 s / 81 s |
| Peak RSS | 578 MiB single process; ≈ 650 MiB per worker |
| Data dir now | ≈ 730 MiB (index 230 MiB, RDF 210 MiB (two exports), FDA 82 MiB, tmp 144 MiB of deletable calibration files) |

**Projections.** These are not measurements. Assumptions: 4 workers; 1.4 ms/rec effective when the machine is idle and about 3.5 ms/rec when contended; index 430 B/rec full and 240 B/rec compact (era-weighted from the 13 sampled baseline files); device-scope RDF about 149 triples and 1.3 KB gz per exported publication; candidate+high rate 18.7%, high-only 10.5%.

| Records | Wall-clock (idle … contended) | Index full / compact | Device RDF (candidate+high) |
|---|---|---|---|
| 100k | 2–6 min | 43 MB / 24 MB | ≈ 2.8M triples, 25 MB |
| 1M | 25–60 min | 430 MB / 240 MB | ≈ 28M triples, 250 MB |
| 10M | 4–10 h | 4.3 GB / 2.4 GB | ≈ 280M triples, 2.5 GB |
| Full (~40M baseline + ~7M update records) | **18–46 h** | **≈ 20 GiB / ≈ 11–12 GiB** | ≈ 1.0B triples, ≈ 9 GB (high only: ≈ 580M, 5 GB; without authors ≈ 40% fewer) |

Full-corpus PubTator for the device subset (about 7M PMIDs) would take an estimated 8–21 h at the measured rates. A billion-triple graph is heavy for GraphDB Free. For a first load I recommend `rdf_min_level=high` and `rdf_include_authors=false`.

## 6. Device-detection performance

Process:

- Detector v1.0 was tuned on a **development sample** (sample-v1, 861 labels) to produce v1.1.
- Detector v1.1 was then measured on a **fresh held-out sample** (sample-v2: 840 records, no overlap with v1, seed 20261022), labelled blind by 6 independent LLM reviewers using the same prompt as v1.
- Labels: 330 relevant, 185 incidental, 322 not relevant, 3 unsure.

Definitions:

- Strict means only `relevant` counts as positive.
- Lenient means `relevant` or `incidental` counts as positive.
- Numbers in brackets are Wilson 95% CIs.

Held-out results (v1.1):

| Stratum (held-out v2) | Threshold | Precision | Recall |
|---|---|---|---|
| Random (n=119; 12 relevant; prevalence 10.1% [5.9–16.8]) | candidate | 0.42 [0.24–0.61] | **0.83 [0.55–0.95]** |
|  | high | 0.53 [0.30–0.75] | 0.67 [0.39–0.86] |
| Random, lenient | candidate | 0.75 | 0.64 |
| 8 topic strata pooled (MeSH-excluded text-word queries, n=319) | candidate | 0.70 [0.64–0.75] | **0.98 [0.95–0.99]** |
|  | high | 0.79 [0.73–0.84] | 0.85 [0.80–0.90] |
| Unindexed (no MeSH yet; 5 relevant) | candidate | 0.50 | 0.80 [0.38–0.96] |
| No abstract (6 relevant) | candidate | 0.80 | 0.67 [0.30–0.90] |
| Hard negatives (non-clinical "device" papers) | candidate | 0 of 40 flagged | – |
| Detector `high` stratum | – | 0.65 [0.50–0.78] | – |
| CT.gov device-trial stratum | candidate | 0.81 [0.65–0.90] | 0.97 |

Per-topic recall at candidate:

| Topic | Recall |
|---|---|
| SaMD/AI | 1.00 |
| Implants | 1.00 |
| Robotics | 1.00 |
| Neurostimulation | 1.00 |
| Respiratory/dialysis | 1.00 |
| Imaging/diagnostics | 0.94 |
| IVD | 0.93 |
| FDA identifiers | 0.50 (only 2 positives) |

Dev sample, v1.0 → v1.1 on the same labels (in-sample, so optimistic):

- Random high recall: 0.36 → 0.45.
- Imaging recall: 0.67 → 0.93.
- Neurostim recall: 0.75 → 1.00.

Interpretation:

- Recall is high.
- Strict precision is moderate. Most false positives are labelled *incidental*: a device is used but is not the subject. The lenient precision of 0.93 on topic strata shows this.
- For a precision-oriented KG, export `high` only.
- The random stratum has few positives, so its CIs are wide. A larger random sample is the cheapest way to tighten the corpus-level estimate.

## 7. FDA link accuracy

Process: a blind review by 2 independent LLM judges, each reading the abstract against the FDA record name and applicant. The review group was hidden and the rows were shuffled. Files: `reports/mdkg-v1/links/`.

| Link type | n | Correct | Precision [95% CI] | In RDF by default? |
|---|---|---|---|---|
| Asserted identifier (510k / PMA+supplement / HDE) | 9 | 8 | 0.89 [0.57–0.98] | yes |
| Product-code category | 9 | 9 | 1.00 [0.70–1.00] | yes |
| Name candidate: full brand name | 58 | 46 | 0.79 [0.67–0.88] | **no** |
| Name candidate: manufacturer also in affiliation | 58 | 34 | 0.59 [0.46–0.70] | **no** |
| Name candidate: prefix match | 59 | 25 | 0.42 [0.31–0.55] | **no** |

About the one "incorrect" asserted link (PMID 42474951): the abstract itself says VBLOC was approved via "HDE #H150003". VBLOC was in fact a PMA, and H150003 is the Flourish device. The pipeline resolved the cited number exactly; the error is in the source text. This is the limitation discussed in §10.

Typical name-candidate errors are common words or other entities that share a brand name: VICON/OptiTrack motion capture, "heatwave", "UCLA shoulder" score, "drawer test", BHK-21 cell line, DPBS reagent, "fast spin echo". That is why name-only links stay as non-exported candidates.

Volume:

- In random corpus slices, explicit identifiers are rare: 0 K-numbers in the random files.
- 26 identifier mentions across 439k articles: 9 asserted, 9 product-code, 8 unresolved (not in the FDA catalog).
- CT.gov adds 150 asserted trial→FDA links across 117 device trials.

## 8. Real data processed

- **PubMed baseline 2026:** n0001, n0002, n0150, n0300, n0500, n0501, n0600, n0750, n1050, n1200, n1250, n1320, n1334.
- **PubMed update files:** n1688–n1692.
- **E-utilities:** 1,490 records, including 906 papers retrieved with an FDA-pathway query.
- **Calibration only, not indexed:** n0450, n0900, n1300 (90k records for brand-ambiguity background frequencies).
- **FDA TTL** from `KG-Pipelines/FDA_Parse_TPLC_Pipeline/output/digest_ttl`, read-only: 174,822 510(k), 111,668 PMA, 955 De Novo and 1,947 HDE records; 7,103 product codes.
- **ClinicalTrials.gov:** 79,177 studies (76,673 from the device sweep plus targeted fetches). 4,043 trial↔publication links; 908+ publications linked to DEVICE trials.
- **PubTator3:** 40,000 PMIDs requested; 38,472 complete, 1,528 with no document; 381k mentions.
- **Resume after interruption:** demonstrated for real. Ingest of n0500/n0501 was SIGKILLed mid-run; the rerun completed both (attempts=2), with no partial partitions and raw files cleaned. A real NCBI read timeout on n1692 was retried successfully.
- **Accidental full-run start (incident):** early in development, `ingest --kinds baseline,updatefiles` without a limit began a full run. I killed it within seconds: 4 files had downloaded and none were committed. The extra raw files were deleted and the ledger reset. Fixes: a mandatory explicit scope, a storage projection for `--all`, and `update` restricted to update files.

## 9. Commands

```bash
cd /Users/prabh/Desktop/pubmed-pipeline
M="KG-stuff/.venv/bin/mdkg --config mdkg.json"

$M init && $M plan                                  # discover files; no downloads
$M fda-build && $M calibrate                        # FDA catalog + brand-ambiguity background
$M ingest --kinds baseline --max-files 10 --workers 4   # bounded, resumable (rerun to resume)
$M ingest --files pubmed26n0001.xml.gz,pubmed26n0002.xml.gz
$M update --max-files 5                             # daily update files
$M fetch --esearch '"510(k)"[tiab]'                 # E-utilities overlay
$M reprocess --stale                                # after detector/catalog changes
$M ctgov --device-sweep                             # or plain `ctgov` for targeted refresh
$M link                                             # FDA + trial links + relevance
$M pubtator --limit 20000
$M export-rdf --out mdkg-data/rdf/device && $M validate-rdf --rdf-dir mdkg-data/rdf/device
$M eval-sample --per-stratum 40 --out mdkg-data/eval/new --exclude-labels <old labels.csv>
$M eval-score <labels.csv>; $M link-sample --out mdkg-data/eval/links
$M status; $M bench <file.xml.gz>
# Full corpus (needs approval + disk): $M ingest --kinds baseline,updatefiles --all
```

Tests: `cd KG-stuff && PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q`.

## 10. Most important next limitation

**Evidence quality, not scale.** The scaling machinery works; the full corpus is a disk and approval decision. Three things now limit KG quality:

1. **Labels are LLM-reviewed, not human-adjudicated.** The precision and recall above are credible but not authoritative. Two qualified human reviewers on sample-v2, with kappa, are the next step before quoting these numbers externally.
2. **Explicit FDA identifiers are rare in abstracts** (26 mentions in 439k articles). Most device↔FDA connectivity will have to come from brand/name matching. That path currently reaches only 0.79 precision for full names. The next technical step is a name linker that must agree with the identifier, manufacturer and product code: require the brand plus a matching applicant or product-code term, and flag identifier/name disagreements like the H150003 case. It should be evaluated against the link review set here before enabling it.
3. **Disk.** About 30 GiB free. A full-profile full-corpus index (≈ 20 GiB) plus RDF does not fit within the configured reserve. Either use the compact profile, or point `data_dir` at an external volume, before running `--all`.

Artifacts: `reports/mdkg-v1/` (scores, LLM-reviewer labels without abstracts, link judgements, RDF manifest and validation, ledger, status). The data directory is `../mdkg-data`. The deletable calibration raw files (144 MiB) are in `../mdkg-data/tmp`.
