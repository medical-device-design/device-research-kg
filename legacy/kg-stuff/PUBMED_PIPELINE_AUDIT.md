# PubMed → Medical Device Knowledge Graph Pipeline: Audit Report

**Audit date:** 2026-10-22
**Repository:** `~/Desktop/pubmed-pipeline/KG-stuff`. Git remote `github.com/JoshuaIshridas/KG-stuff`. Branch `main`, 2 commits, both "Add files via upload", 2026-10-22. Package `pubmed-mdkg` 0.6.0.
**FDA graph inspected (read-only):** `~/Desktop/KG-Pipelines/FDA_Parse_TPLC_Pipeline`.
**Machine:** Apple M3, 8 cores, 16 GB RAM, 36 GiB free of 460 GiB, Python 3.14.7.

**Method.** I read all 21 source modules, the tests, the docs and the bundled reports. I installed dependencies into an isolated venv outside the repo and ran the test suite and the offline demos. I then ran small, rate-limited live measurements:

- 1,200 random PMIDs and 4 probe sets of 200 records each via EFetch;
- 200 PMIDs via PubTator3 (2 requests);
- 300 PMCIDs via BioC-PMC.

Finally, I built the pipeline's FDA index from the real FDA Turtle files. Measurement scripts and raw results are in [`audit-2026-10-22/`](audit-2026-10-22/). No full-corpus download was started. No FDA file was modified. The only repository change is this report and that folder.

Throughout, **"exists in code"** and **"demonstrated"** are kept separate. Every percentage below is either measured (with its denominator) or explicitly marked as unmeasured or extrapolated.

---

## A. Executive Summary

**Overall readiness: not ready for a full-scale run.** The pipeline is a carefully engineered, integrity-focused prototype. It works on synthetic fixtures and on hundreds of real records. Four measured problems block a full-corpus build:

1. **Throughput.** It ingests at about 150 ms per article and verifies at about 136 ms per article. That extrapolates to roughly **72 days** for one baseline ingest and another **~65 days** for one full verify, all on a single process. The design forbids parallelism because sources must commit in strict order.
2. **Storage.** It writes about **345 KB of state per article**, which is 67× the source XML. For 41.3M records that is roughly **14 TB**, before the Oxigraph query store or the raw XML it must keep. This machine has 36 GiB free.
3. **Graph size.** It emits about **875 quads per article**. 78% of these are a literal mirror of every XML element (the `SourceField` nodes). The full corpus would be about **36 billion quads**, roughly 2,000× the size of the 18.3M-triple FDA graph.
4. **FDA linking precision.** The FDA name matcher matched generic phrases ("the beta", "high risk", "vital signs", "brand name", "interleukin 6") to 510(k) records. It produced an average of 33 candidates per linked article in a random sample.

**What genuinely works (demonstrated):**

- **Parsing.** The parser handled 1,150 of 1,150 real PubMed records (100%).
- **Metadata extraction.** It extracts identifiers (DOI, PMCID, NCT, other IDs), MeSH descriptors and qualifiers, publication types, grants, keywords, chemicals, CommentsCorrections, reference IDs, publication status and deletions.
- **Abstract safety.** Abstracts are kept out of the exported RDF.
- **Integrity.** Checksum, ledger, crash-recovery and replace/delete logic is tested.
- **FDA compatibility.** The FDA ontology bundled in this repo is **byte-identical** to `KG-Pipelines/.../rdf/ontology.ttl` (SHA-256 `f9f455c1…`). Link targets use the FDA graph's own IRIs (`http://medicaldevice.com/ontology/…`) rather than minting duplicate device entities.
- **Exact identifier links.** Explicit K-numbers resolved to the real FDA 510(k) records in 5 of 5 cases in a 510(k) probe set.

**Most important findings:**

- **Bulk sources.** The pipeline does target the NLM baseline and daily update files, which is the right acquisition strategy. On the 2026-10-22 inventory that is 1,334 baseline + 357 update files, about 70 GiB compressed.
- **Never run at scale.** It has never been run beyond 2 partial files and a few hundred records. Device-publication recall has never been measured.
- **Device screening.** Screening uses the MeSH E07 "Equipment and Supplies" tree plus lexical matching. Measured on a random sample:
  - 9.3% of records are flagged.
  - About half of the lexical-only flags are false positives (solar cells, aquifers, ketamine).
  - It misses imaging, dialysis, ventilation, robotic surgery, neurostimulation, IVD and AI/software-device papers.
  - On a probe of articles mentioning "FDA-cleared"/SaMD, only 60.5% were flagged.
- **PubTator3.** The integration works but uses 1 PMID per request, with at most 1,000 per run (default 10). It also turns unnormalized mentions (identifier `None` or `-`) into bogus shared entities.
- **Delivery gap.** There is no loader into the team's GraphDB, and no ClinicalTrials.gov integration.
- **Incomplete upload.** 4 query files are missing, so **2 of 108 tests fail**. The bundled report claims 108/108 passed.

---

## B. Implementation Status

**Status legend:**
- ✅V: implemented and **verified by me** in this audit.
- ✅: implemented; evidence is the repo's own tests or reports only.
- ◐: partial.
- ✗: missing.

| Area | Feature | Status | Evidence / notes |
|---|---|---|---|
| Acquisition | Baseline + update file discovery and frozen plan | ✅ | `corpus.py:49-89`. Repo report: 1,691 files observed. Not re-run, to avoid listing churn. |
| | MD5-verified download | ✅ | `network.py:24-39`, `corpus.py:341-363` |
| | Daily update incremental ingestion | ◐ | `corpus-update` / `pipeline-update` exist. Never run on real update files beyond 1 sample. Annual rollover forces a **fresh full rebuild** (`corpus.py:61-62, 173-176`). |
| | DeleteCitation handling | ✅V | Synthetic deletions verified in my demo runs. The repo report covers 214 real deletions. |
| | E-utilities EFetch for explicit PMIDs | ✅ | `cli.py:286-295`; repo live smoke on 1 PMID. ESearch / history server not implemented. |
| | NCBI API key | ◐ | Read from env (`cli.py:291`), but the rate stays fixed at 3/s even with a key (`network.py:11`). |
| | Full baseline ingestion | ✗ (never run) | `reports/full-coverage-run.json`: `blocked_insufficient_storage` |
| Parsing | PubmedArticle, PubmedBookArticle | ✅V | 1,150/1,150 real records parsed (measured) |
| | Fail-closed on unknown XML elements | ✅V | `metadata.py:491`. 0 of 1,150 real records tripped it, but one unknown element fails the **whole source file**. |
| | Records without abstract / MeSH | ✅V | Retained. 32.3% of the random sample had no abstract and 17.7% had no MeSH. |
| Metadata | PMID, title, version | ✅V | |
| | Journal (name, ISSN, NlmUniqueID) | ✅V | Journal IRI is `journal/unidentified/{pmid}` when there is no NlmUniqueID. |
| | Dates | ◐ | All kinds captured, but as untyped string parts (Year/Month/Day). There is no `xsd:date`. |
| | Publication types | ✅V | Stored as `{id,label}` literal nodes, not IRIs. |
| | MeSH descriptors + qualifiers + major flag | ✅V | Descriptor IRIs point to `id.nlm.nih.gov/mesh/`. Qualifier UI is a literal. |
| | Grants | ✅V | Literal key/value node per grant. |
| | DOI, PMCID, other ArticleIds, ELocationID, OtherID | ✅V | |
| | NCT IDs (DataBank + title/abstract regex) | ✅V | 0.3% of the random sample |
| | Authors, affiliations, ORCID | ◐ | Present **only** as generic `SourceField` path/value strings. There are no Author or Affiliation entities and no ORCID IRIs. |
| | References (citation links) | ◐ | `ReferenceIdentifier` literal nodes (scheme + value). No `cites` edge to article IRIs. |
| | Retraction / correction / publication status | ◐ | CommentsCorrections RefType kept as a string with `relatedArticle`. No typed retraction class or flag. |
| Device screening | MeSH E07 (345 descriptors, 3,683 terms) + lexical | ✅V | Measured precision and recall problems: see §D |
| | MeSH qualifier "/instrumentation" and procedure/imaging trees | ✗ | Qualifiers are captured but unused in screening (`relevance.py:29-30`). |
| Identifier extraction | K######, P######, NCT, labeled product code | ✅V | `parser.py:460-467` |
| | DEN (De Novo), H (HDE), N-prefixed PMA, PMA supplements (S###) | ✗ | |
| Annotation | PubTator3 BioC JSON | ◐ | Works (verified live), but 1 PMID per request (`enrichment.py:70`) and limit ≤1,000 per run (`:51`). Bug in unnormalized IDs (§G). |
| FDA linking | Streaming FDA index | ✅V | Built from 6 real FDA TTLs: 9.5M triples, 89 s, 76 MB RSS. |
| | Exact 510(k) / PMA / product-code match | ✅V | 5/5 K-numbers resolved. N-PMA and DEN not indexed. |
| | Name matching | ✅V (works) / ✗ (quality) | Very low precision (§D.5) |
| | Review workflow (verified/rejected) | ✅ | Synthetic only. Only 510(k)/PMA can be "verified". |
| | Provenance / confidence / evidence location | ✅V | `device_links.py:79-94` |
| RDF | Turtle + N-Quads per delta, SHACL, ontology check | ✅V | `validate` conforms in demo. |
| | Load into team GraphDB `fda-medical-kg` | ✗ | Only a local Oxigraph store (`materialize.py`) |
| | Stable, resolvable namespace | ✗ | `https://example.org/pubmed-kg/v1/` (`graph.py:7`) |
| Clinical trials | ClinicalTrials.gov device interventions | ✗ | Only an optional operator-supplied "crosswalk" file (`pipeline.py:68-107`) |
| Full text | PMC OA | ✗ | Explicitly disabled |
| Benchmark | Recall benchmark harness | ✅ | `verification.py:68-90` (Wilson bound). No real gold standard exists. |
| Tests | 108 tests | ◐ | **106 passed, 2 failed** in this audit. Both failures are missing `queries/02_device_recalls.rq` etc. |
| Observability | Logging / errors | ◐ | `cli.py:336-342` swallows every exception into one generic message. |

---

## C. Current Architecture

**Two engines coexist.** Do not mix them in one state directory (`cli.py:232`).

1. **Snapshot engine** (`store.py`; commands `ingest`, `download`, `update`, `fetch`, `enrich`, `export`). Each ingest **re-publishes the entire current graph** (`store.py:77-115`). That is O(N) per file and only usable for small samples.
2. **Corpus engine** (`corpus.py` + `pipeline.py`; commands `corpus-*`, `pipeline-*`). This is the production path.

### Corpus engine data flow

```
NLM listing (baseline/ + updatefiles/)  ──discover_plan──▶ frozen plan (1 vintage, contiguous numbers)
        │ per file, strictly in order (no parallelism)
        ▼
download + MD5 ──▶ raw-private/<file>.xml.gz   (must be RETAINED for linking)
        ▼
audit.prepare:
   source_inventory (independent flat XML walk)  → 01-source-count.json
   parser.records → records.jsonl (full record JSON incl. every XML field)
   json_inventory + reconcile                     → 02-json-verification.json
        ▼
SQLite ledger (articles: full JSON per PMID; tombstones)
        ▼
write_delta: per 50 articles → rdflib Graph per article → part-N.nq + part-N.ttl
             verify_partition: re-parse both, rdflib isomorphism per article,
             SHACL, ontology check, value-by-value JSON↔RDF check
        ▼
replace.jsonl (graphs to clear) + manifest.json  → single SQLite commit = completion
        ▼
pipeline-link: re-read raw XML, re-parse each article, compare to ledger,
   FDA index lookup (identifiers + name aliases) → link-deltas/ (per-PMID named graphs)
pipeline-enrich: PubTator3, 1 PMID/request → annotation-deltas/<rev>-<pmid>/ (one folder per PMID)
        ▼
materialize: Oxigraph local store, changefeed replay, staged named-graph swap
pipeline-query / pipeline-export (N-Quads), blocked until linking is 100% complete
```

### RDF model

- **Namespace.** `k: = https://example.org/pubmed-kg/v1/`. There is one named graph per PMID each for metadata, annotations and links.
- **Article.** `k:article/{pmid}` (`k:Article`) carries `k:title`, `k:pmid`, `k:journal`, and `k:date`, `k:identifier`, `k:mesh`, `k:grant`, `k:publicationType`, `k:keyword`, `k:chemical`, `k:correction`, `k:reference`, `k:deviceSignal` → numbered child nodes (`k:mesh/{pmid}/{i}`, …).
- **SourceField mirror.** It also carries `k:metadataField` → one node per XML element, with `path`, `element`, `fieldValue` and `attributes`.
- **Device links.** `k:link` → `k:DeviceLinkAssertion` with `k:device` / `k:fdaRecord` / `k:categoryMatch` → **FDA IRIs** (`http://medicaldevice.com/ontology/k510/k123456`), plus `k:status`, `k:confidence`, `k:method`, `k:evidenceLocation`, and `prov:wasDerivedFrom` source and catalog.

### Has it run successfully?

- **Synthetic fixtures (3–4 articles).** Yes. I reproduced `integrated-demo` (12/12 FDA queries, 2,009 triples), `acceptance` (8 queries, because 4 files are missing), `demo`, `verify` and `validate`.
- **Real data, repo evidence.** 100 articles + 214 deletions in 63 s (`reports/corpus-v04/real-source-test.json`), and a 1-PMID live EFetch + PubTator smoke test (`reports/release-v06/live-smoke.json`).
- **Real data, this audit.** 576 random real articles through `ingest_delta` + `verify_corpus`; 1,150 + 800 records through the parser and screener.
- **Full baseline, update stream, live GraphDB join.** **Never run.**

---

## D. PubMed Coverage

Denominators are stated for each metric. "Sample" means the uniform-random sample: 1,200 integers drawn from 1–42,000,000 (seed 20261022), of which 1,150 returned PubMed records. PubMed size on 2026-10-22 (EInfo) was **41,313,585**.

### D.1 PubMed corpus coverage (records the pipeline can ingest)

| Measure | Value | Type |
|---|---|---|
| Records parsed without error | **1,150 / 1,150 = 100%** (95% one-sided lower bound ≈ 99.7%, rule of three) | Measured |
| Records passing independent inventory walk | 1,150 / 1,150 | Measured |
| Publication types / years ingested | Unfiltered: 1790s–2020s, all MEDLINE statuses (82.3% MEDLINE, 16.3% PubMed-not-MEDLINE, 1.0% In-Process, 0.3% Publisher) | Measured |
| Fraction of PubMed actually ingested to date | ≈ 0% (2 partial files, a few hundred records) | Measured from repo state |
| Theoretical capability | 100% of records in the baseline + update files, once file-level fail-closed behaviour holds. One unreviewed XML element anywhere aborts that whole file (about 30k records). | Code analysis |

**Caveats:**
- Records not yet in any NLM file (between update cycles) are reachable only through EFetch top-ups, and those need explicit PMIDs. There is no ESearch.
- EFetch XML is the same DTD as the bulk files, but the bulk files were not sampled here.

### D.2 Medical-device publication recall

**Not measured, and it cannot be measured without a gold standard.** Indicative observations only:

| Stratum (n) | Flagged as device "candidate" | Comment |
|---|---|---|
| Random sample (1,149 parsed) | 107 (9.3%) | 48 via MeSH E07, 59 lexical-only |
| `"Equipment and Supplies"[Majr]` (200) | 100% | Circular: these are E07-indexed by construction |
| Device terms in title/abstract, unindexed (200) | 98.5% | Circular: query terms are in the lexicon. This only shows the screen runs on unindexed records. |
| `"510(k)"[tiab]` (200) | 82.5% | The probe includes some chemistry papers ("510 K" temperature). The misses include FDA-cleared AI, influenza home tests, POC tests and digital therapeutics. |
| SaMD / "FDA-cleared" (200) | **60.5%** | The misses include "FDA-cleared and CE-marked AI systems for mammography" |

**My review of the random sample.** This was a single-reviewer, title-level, preliminary review and is **not a valid recall estimate**.

- **Lexical-only flags (59):** about 13 clear device papers, 12 borderline, and **34 clear false positives**. Examples: solar cells, aquifers, ketamine, organic dyes. Most come from generic E07 synonyms ("equipment", "supplies", "devices", "lasers", "electrodes", "masks"). The lexicon contains 269 single-token terms (`relevance.py:22`).
- **E07 flags (48):** about 39 plausibly medical-device papers. The rest are laboratory or non-medical equipment (bioreactors, culture media, physics lasers).
- **Misses.** A keyword scan of non-candidate titles found about **18 clear and about 10 weaker device-relevant misses**. Examples: MRI/CT/OCT/ultrasound imaging, haemodialysis, assisted ventilation, robot-assisted and laparoscopic surgery, tDCS, wearable sensors, deep-learning chest X-ray, and viscoelastic coagulation monitoring.
- **Rough shape.** Precision is about 50–60%, and recall is plausibly about 65–80%. This is a rough indication of the problem's shape, not a number to cite.

**Structural reasons for misses:**
- Device concepts sit under MeSH E01 (diagnostic imaging), E02/E04 (therapeutic and surgical procedures) and L01 (software/AI) as well as E07.
- The `/instrumentation` qualifier is ignored.
- 32% of records have no abstract and 18% have no MeSH.

### D.3 Metadata completeness

**Presence in source:** the share of the 1,150 sample records whose source XML contains each field.

| Field | Present in source | Preserved by pipeline |
|---|---|---|
| Title | ~100% | Yes, typed property |
| Abstract | 67.7% | Read transiently for screening; not exported (by design) |
| MeSH | 82.3% | Yes, descriptor IRI + qualifiers |
| DOI | 75.0% | Yes |
| PMCID | 26.1% | Yes |
| Affiliation | 67.8% | Only as `SourceField` string |
| ORCID | 15.2% | Only as `SourceField` string |
| References | 29.9% | Reference-ID literal nodes; no citation edge |
| Grants | 12.8% | Yes, literal node |
| NCT (DataBank) | 0.3% | Yes, plus `k:trial/NCT…` node |
| Retraction-related | 0.2% | CommentsCorrections relation string |

**Retention.** "Eligible structured-metadata retention" is 100% by construction for every non-excluded element. The excluded subtrees are: Abstract, OtherAbstract, CopyrightInformation, CoiStatement, GeneralNote, Note, Citation, RefSource, ItemList, Sections, ObjectList. The weakness is **queryability**, not retention: authors, affiliations, ORCID, investigator lists and reference citations are only reachable as XML-path strings.

### D.4 Entity extraction coverage

| Entity class | Measured |
|---|---|
| Explicit 510(k) K-numbers in title/abstract | 0/1,150 random (0.0%); 5/200 in the "510(k)" probe |
| PMA / DEN numbers in title/abstract | 0 in all samples |
| Labeled product codes | 0 random; 2/200 and 1/200 in probes |
| NCT IDs | 4/1,150 random (0.3%) |
| PubTator3, random (100 PMIDs) | 100 documents returned; **83 with ≥1 annotation**; mean 11.6 annotations. Types: Disease, Chemical, Species, Gene, Variant, CellLine. **No device type.** Title/abstract passages only. |
| PubTator3, "510(k)" probe (100) | 98 returned, 75 with annotations |
| Device mentions (non-identifier) | Only via the E07 lexicon and FDA name aliases; quality per §D.2 and §D.5 |

### D.5 FDA identifier linking

**FDA index used.** k510, pma, de_novo, hde, product_classification and tplc TTLs from `KG-Pipelines/.../output/digest_ttl/`:
- 174,822 K-numbers;
- 54,590 PMA resources across 1,623 distinct P-numbers;
- 7,105 product codes;
- 287,296 name aliases.

| Sample | Articles with any FDA candidate | Exact-identifier candidates | Name-only candidates |
|---|---|---|---|
| Random (1,149) | 107 (9.3%) | **0** | 3,555 (**33.2 per linked article**) |
| "510(k)" probe (200) | 60 (30.0%) | 5 K-numbers (5/5 resolved) + 2 product codes | 222 |
| SaMD probe (200) | 45 (22.5%) | 1 product code | 1,870 |
| E07-major probe (200) | 50 (25.0%) | 0 | 183 |

**Name matches mostly look wrong.** Aliases include "the beta", "the addition", "the slide", "high risk", "vital signs", "brand name", "ascorbic acid", "interleukin 6", "x ray diffraction" and "process control". Some are correct, e.g. "Koios DS", "Paige Prostate" (DEN200080), "AXS Vecta", "PREBOA PRO catheter", "BD MAX Vaginal Panel". Extrapolated to the corpus, the matcher would emit on the order of **10⁸ review candidates**, which cannot be reviewed.

**Verified links: 0.** By design, only human review can verify a link, and no real reviews exist.

### D.6 Full-text coverage

| Measure | Value |
|---|---|
| Records with a PMCID | 300 / 1,150 = 26.1% |
| PMCIDs with OA full text via BioC-PMC | ≥208 / 300 (36 requests rate-limited, status unknown) → **18.1–21.2% of all records** |
| Licenses seen | Mixed: CC BY, CC BY-NC-ND, MDPI CC BY, author-manuscript "available for text mining" and others. Must be checked per article. |
| Processed by the pipeline | **0%** (disabled) |

**Endpoint change.** The legacy PMC OA service `www.ncbi.nlm.nih.gov/pmc/utils/oa/oa.fcgi` now returns **HTTP 404**. Any future full-text work must use current PMC endpoints (BioC-PMC, PMC OA bulk packages / AWS Open Data).

---

## E. FDA Graph Integration

### What the FDA graph looks like (verified in data)

- **Namespace and minting.** `ex: = http://medicaldevice.com/ontology/`. It uses `rdfs:Class` / `rdf:Property` (no OWL), 53 classes and 264 properties. IRIs are minted by `rdf/turtle_writer.py:45-68` as lowercase slugs: `k510/k760778`, `pma/p######`, `pma/n17367/supplement/s005`, `denovo/den250025`, `hde/h000001__s014`, `recall/z_2709_2014`, `tplc/gac`, `manufacturer/alcon_laboratories_inc`.
- **Identifier literals keep source case.** `ex:k510Number "K760778"`, `ex:pmaNumber "N17367"`/`"P…"` with `ex:supplementNumber "S005"`, `ex:productCode "GCY"`, `ex:deNovoNumber`, `ex:recallNumber`.
- **Product codes have two IRI forms.** `product-code/xxx` (k510, pma, tplc, recalls) and `productcode/xxx` (classification, De Novo, design changes, NAICS). They are **not linked to each other**. PMA supplements also have two forms (`pma/x/supplement/s005` vs `pma/x_s005`).
- **No device-level entity.** Submission records act as the device node. There is no AccessGUDID/UDI TTL, even though 4.7 GB of GUDID JSONL exists. There are no `hasPredicateDevice` triples and no product-code links on recall records.
- **No literature.** There are **no** PubMed, DOI or NCT references anywhere in the FDA graph. All PubMed nodes would be new.
- **Deployment.** GraphDB `localhost:7200/repositories/fda-medical-kg` has 18,334,513 statements, all in the **default graph**.

### Compatibility of the current PubMed output

| Aspect | Status |
|---|---|
| FDA ontology | **Identical file** (SHA-256 match) |
| Link targets | Uses FDA IRIs directly, so no duplicate device entities ✅ |
| 510(k) | Exact lookup on `ex:k510Number` + `rdf:type ex:K510Record` ✅ (verified) |
| PMA | Base P-numbers only. **N-prefixed PMAs (1,994 FDA resources) dropped** (`parser.py:374`, `fda.py:125`). Supplements are not extracted from text. |
| De Novo / HDE | Not indexed (`fda.py:26`). DEN numbers stored in `k510Number` (477) are also dropped. |
| Product code | Labeled mentions only. Each code matches **both** IRI forms, so candidates double. |
| PubMed namespace | `https://example.org/…` is a placeholder. It is not owned, so it must change before loading next to the FDA graph. |
| Loading | Local Oxigraph only. Nothing writes to GraphDB. The FDA graph uses the default graph, so PubMed data should go in a **named graph** so it can be replaced on update. |
| Trial ↔ device | No predicate exists in either graph (`trial_predicate_declared=False`) |

### Recommended integration contract

1. **Identifier-first, deterministic links.** Normalize to FDA literal conventions, then join on literals (`ex:k510Number`, `ex:pmaNumber` + `ex:supplementNumber`, `ex:deNovoNumber`, `ex:hdeNumber`, `ex:productCode`) rather than reconstructing slugs. Literal joins are robust to the dual-IRI problem. Emit links to **every** matching FDA resource and record which IRI form was hit.
2. **Separate link classes with explicit confidence:**
   - `ExactIdentifierLink` (K/P/DEN/H/NCT seen in the record): high confidence, but still `candidate` until reviewed if you require human verification;
   - `ProductCodeCategoryLink`: category association, never device identity;
   - `NameCandidateLink`: probabilistic. Off by default until precision is measured.

   Each link carries `prov:wasDerivedFrom` (PubMed file + FDA release), method, evidence location (title/abstract/MeSH/DataBank) and score.
3. **No new device entities.** PubMed never mints devices; it points to existing FDA IRIs. Where the FDA side has no node (e.g. GUDID devices), record the identifier literal only.
4. **Load into GraphDB** as named graphs such as `<urn:mdkg:pubmed:metadata>` and `<urn:mdkg:pubmed:links>`, with stable PubMed IRIs. Choosing the base IRI is your decision. Options:
   - `http://medicaldevice.com/pubmed/{pmid}`, consistent with the FDA base;
   - `https://pubmed.ncbi.nlm.nih.gov/{pmid}`, the canonical external IRI.
5. **Ask the FDA side to fix two things** that affect joins: unify `product-code/` vs `productcode/` (or add `ex:sameProductCodeAs`), and emit AccessGUDID TTL so brand and model names become available for matching.

---

## F. Data Extraction Gaps

**Metadata:**
- Structured `Author` entities: name, ORCID IRI, affiliation, equal-contrib and collective names.
- Affiliation-to-organization normalization (ROR) is optional and P2.
- Typed `xsd:date` publication date.
- Publication types as MeSH IRIs.
- MeSH qualifier IRIs.
- `cites` edges from ReferenceList ArticleIds to article IRIs.
- Typed retraction and erratum relations (`RetractionIn`, `ErratumIn`, `UpdateIn`…), plus a boolean `isRetracted`.
- Grant agency normalization.
- Language as a code.
- Journal ISSN-L as an IRI.

**Device signals:**
- MeSH `/instrumentation` (Q000295) and `/adverse effects` on device descriptors.
- Device-relevant descriptors outside E07: E01 imaging, E02/E04 procedures (prosthesis implantation, robotic surgical procedures), Equipment Failure, Device Approval, Product Surveillance Postmarketing, Software, Mobile Applications, Point-of-Care Testing, Telemedicine.
- MeSH Supplementary Concepts.
- IVD and SaMD vocabularies.
- FDA product-code device names curated as a dictionary.

**Identifiers:**
- `DEN\d{6}`, `H\d{6}`, `N\d{4,5}`, `P\d{6}(/S\d{3})?` supplements.
- UDI-DI (GS1/HIBCC patterns, validated against GUDID).
- CE / EUDAMED identifiers are optional.

**Relationships:**
- **ClinicalTrials.gov.** The API v2 gives intervention type `DEVICE`, `isFdaRegulatedDevice`, sponsor, and `references[].pmid`. That yields both PMID→NCT and NCT→device-name links independent of the PubMed text. This is likely the largest single gain for device linking that is not keyword-based.
- Publication ↔ manufacturer, through affiliation or industry grant names (P2, low precision).

**Annotations:**
- PubTator3 for the whole corpus via its bulk downloads. **Assumption to check:** bulk files are distributed from NCBI's FTP; confirm the current location and terms before relying on them.

---

## G. Technical Problems

### Execution blockers

| # | Problem | Location | Evidence |
|---|---|---|---|
| G1 | Throughput: per-article rdflib graph build, double serialization, re-parse and isomorphism check | `corpus.py:283-294`, `102-123`; `audit.py:192-266` (quadratic field scans) | 142–161 ms/article ingest, 136 ms/article verify (measured) |
| G2 | Strict sequential order; no parallelism possible | `corpus.py:213-215` | Design |
| G3 | Storage blow-up: full record JSON in SQLite + audits JSONL + .ttl **and** .nq per delta + raw XML retained for linking | `corpus.py:242, 293`; `device_links.py:175-177` | 345 KB/article (67× source) |
| G4 | `SourceField` mirror is 78% of all quads | `graph.py:58-61` | 394,662 / 504,268 quads in sample |
| G5 | Missing files: `queries/02,05,08,10*.rq`, `.github/workflows/verify.yml`, `reports/readiness/`, `reports/whole-source-json-audit.json` | — | 2 tests fail: `test_corpus.py:68`, `test_pipeline.py:74` |
| G6 | Storage preflight already failed on this machine | `reports/full-coverage-run.json` | 70 GiB compressed vs 4.65 GiB free then (36 GiB now) |

### Correctness bugs

| # | Problem | Location |
|---|---|---|
| G7 | PubTator identifiers `None` / `-` become `normalizedIdentifier "None"`, so all unnormalized Disease/Species/Chemical mentions merge into one bogus entity (`entity/unmapped:Disease|Disease|None`). Observed 11 Disease `None`, 3 Species `None` and 4 Chemical `-` in 40 documents. | `network.py:61-64`, `graph.py:74-77` |
| G8 | N-prefixed PMA, DEN and HDE identifiers are silently not indexed or extracted | `parser.py:374, 463`; `fda.py:26, 125` |
| G9 | Product code matches both FDA IRI forms, so candidates double and some joins are inconsistent | `fda.py:164-165` + FDA data |
| G10 | Name alias filter (≥2 tokens, ≥8 chars) admits generic phrases. There is no stoplist, IDF or manufacturer co-occurrence check. | `fda.py:128-131`, `device_links.py:27-30` |
| G11 | Screening lexicon admits generic single tokens ("equipment", "devices", "supplies") | `relevance.py:20-23` |
| G12 | Journal IRI `journal/unidentified/{pmid}` creates one fake journal per article | `graph.py:29` |
| G13 | `P\d{6}` regex with `re.I` can match non-FDA tokens; there is no context check | `parser.py:463` |
| G14 | API key does not raise the rate (NCBI allows 10/s with a key); the rate limiter is per process only | `network.py:11`, `cli.py:235` |

### Architectural weaknesses

| # | Problem | Location |
|---|---|---|
| G15 | Any change to parser, mapping or vocabulary code invalidates the whole state and forces a **full rebuild** (≈ months at current speed) | `model.py:5-14`, `corpus.py:156-165` |
| G16 | Annual baseline rollover requires a fresh state, i.e. a full rebuild every year | `corpus.py:61-62`, `173-176` |
| G17 | Annotation: one PMID per request; ≤1,000 per run; one directory per PMID. At 3 req/s the full corpus takes ~159 days of requests and creates ~41M directories. | `enrichment.py:51, 70, 78` |
| G18 | Queries and exports are blocked until FDA linking is 100% complete; one slow stage blocks all consumers | `cli.py:191-193` |
| G19 | All exceptions collapse to one message; no structured logs, metrics or progress | `cli.py:336-342` |
| G20 | Placeholder namespace `example.org` | `graph.py:7`, `ontology.ttl` |
| G21 | Committed `__pycache__/*.cpython-314.pyc` and `egg-info` | repo root |
| G22 | No ESearch / history; top-ups need externally supplied PMID lists | `cli.py:286-295` |

---

## H. Recommended Architecture

Principle: **keep a complete PubMed metadata index, and project a medical-device subgraph from it.** Do not filter at ingestion. Screening and linking should be cheap, re-runnable passes over the index, so that improving a classifier never forces re-downloading or re-parsing the corpus.

```
L0  Raw: NLM baseline + updatefiles (MD5-verified, immutable, ~70 GiB)
L1  Parse (parallel, per file) → columnar tables (Parquet / DuckDB), keyed (pmid, version, file_order)
      articles, authors, affiliations, mesh, qualifiers, pubtypes, ids, grants, refs,
      comments_corrections, databank, keywords, chemicals, suppl_concepts, deletions
    "current" view = latest file_order per PMID minus deletions (a SQL window, not a ledger replay)
    Abstract/title text: a private, non-exported table used only for screening/NER
L2  Signals (re-runnable, versioned): MeSH device rules (E07 + curated E01/E02/E04/L01 + /instrumentation),
      identifier regexes (K/P/S/DEN/H/N/NCT/UDI), FDA dictionary matches, PubTator3 bulk, CT.gov device
      interventions, optional ML classifier → device_relevance score + evidence rows
L3  FDA linking: deterministic literal joins → ExactIdentifierLink; product code → Category;
      names → NameCandidate (stoplist + IDF + manufacturer co-occurrence + score); all with PROV
L4  RDF projection (device subset + all identifier-linked + trial-linked articles), lean model
      (~30–60 triples/article, no SourceField mirror), named graphs, typed dates, MeSH IRIs
      → streaming N-Triples writer → GraphDB bulk load (ImportRDF/preload) into named graphs
L5  Validation: SHACL on sampled partitions, count/hash reconciliation per file, gold-standard
      recall/precision report, link-precision audit; Prometheus/JSON metrics per stage
Updates: daily file → L1 append → recompute L2/L3 for changed PMIDs → replace their named graphs
```

**Why this is better:**
- **Parse speed.** The pipeline's parser measured **2.2 ms per record**. That is about 25 CPU-hours for 41M records, or a few hours on 8 cores. The per-record cost today is dominated by RDF verification, not parsing.
- **Storage.** Columnar storage should be tens of GB rather than TB. This is an estimate; measure it in P0.
- **Re-runs.** Signal and linking changes become re-runs over the index rather than rebuilds.
- **Integrity checks kept.** Keep the repo's good ideas: MD5 checks, frozen inventory, deletion handling, per-file count reconciliation and provenance. Replace per-article isomorphism with per-file counts and hashes plus sampled deep verification.

**Retain the full index or filter early?** Retain everything at L1. Device relevance is uncertain, so early filtering permanently loses recall. Measured: about 9% flagged, with clear misses outside E07. Only the **RDF projection** should be filtered. Keep the filter threshold recall-oriented, and expose `deviceRelevanceScore` so consumers can tighten it.

---

## I. Prioritized Improvement Roadmap

Effort scale: S < 2 days, M ≈ 1 week, L ≈ 2–4 weeks (one engineer).

### P0: Correct execution and data integrity

| # | Recommendation | Benefit | Effort | Validation |
|---|---|---|---|---|
| P0-1 | Restore the missing query files, remove committed `.pyc`/egg-info, add CI | Green tests, reproducibility | S | `pytest` 108/108 |
| P0-2 | Replace the per-article rdflib verify path with a columnar L1 index + streaming RDF writer + per-file count/hash reconciliation + sampled SHACL | Measured 150 ms → target ≤5 ms/article; TB → GB | L | Re-run `audit-2026-10-22/scripts/time_ingest.py`-style benchmark on 1 full baseline file; reconcile record counts with NLM file counts |
| P0-3 | Drop the `SourceField` mirror from RDF (keep it in L1) | −78% quads | S | Quad count per article |
| P0-4 | Fix the PubTator `None`/`-` identifier bug; batch 100 PMIDs per request; use bulk files for the backfill | Correct entities; days instead of months | S–M | Unit test on real BioC JSON; zero `|None` entities |
| P0-5 | Identifier normalization aligned to FDA: N-PMA, DEN, HDE, PMA supplements; product-code dual-IRI handling via literal joins | Recovers ~2k PMA + DEN/HDE targets | S | FDA index counts per scheme; fixture K/P/DEN/H/N matches |
| P0-6 | Stable namespace (your decision) + GraphDB named-graph loader | Output usable next to `fda-medical-kg` | M | Load the sample into a GraphDB test repo; run `queries/fda/*.rq` live |
| P0-7 | Disable name-only matching by default (or gate it with stoplist + IDF + score) until precision is measured | Prevents ~10⁸ junk candidates | S | Link-precision audit on 200 sampled candidates |
| P0-8 | Make code and vocabulary changes re-runnable (versioned L2/L3 passes) instead of state invalidation; support annual rollover by diffing the new baseline | No full rebuild per change or year | M | Run a rollover on 2 sample files |
| P0-9 | Structured logging, metrics, and per-stage error reports instead of a blanket exception message | Operability | S | Induced-failure test |

### P1: Major coverage and FDA-linking gains

| # | Recommendation | Benefit | Effort | Validation |
|---|---|---|---|---|
| P1-1 | **Gold-standard benchmark** (§K) | Turns every recall claim into a measurement | M (labeling time dominates) | Wilson CIs per stratum |
| P1-2 | Expand screening: `/instrumentation`, curated E01/E02/E04/L01 descriptors, pubtypes, SaMD/IVD terms; remove generic single tokens; add a scored classifier | Recall on imaging/IVD/SaMD; precision ↑ | M | Gold standard, before and after |
| P1-3 | **ClinicalTrials.gov API v2**: DEVICE interventions, `isFdaRegulatedDevice`, references→PMID; NCT↔PMID both directions | Independent device evidence for trial papers; trial→device path for the graph | M | Count of PMIDs linked via CT.gov; spot-check 100 |
| P1-4 | Curated FDA name dictionary (PMA/De Novo trade names, GUDID brands once the FDA side emits them) + manufacturer co-occurrence | Precise name candidates | M | Link-precision audit ≥90% at chosen threshold |
| P1-5 | Structured authors, ORCID, affiliations, typed dates, MeSH/pubtype IRIs, `cites` edges, typed retraction/correction | Metadata richness, retraction safety | M | SHACL + competency queries |
| P1-6 | Incremental daily-update job with deletion/revision replacement of named graphs and an alert on failure | Reliable freshness | M | Replay 7 consecutive update files; compare with EFetch for 100 changed PMIDs |
| P1-7 | PubTator3 for all articles (bulk) with entity IRIs (MeSH, NCBI Gene, Taxonomy) | Disease/chemical/gene context for device papers | M | Coverage % of current PMIDs with annotations |

### P2: Advanced enrichment and optimization

| # | Recommendation | Benefit | Effort | Validation |
|---|---|---|---|---|
| P2-1 | PMC OA full text (BioC / OA bulk) **with per-article license gating**; extract identifiers/devices from methods sections; never export text | ~18–21% of records have OA text (measured); device names often appear only in methods | L | License audit; gain in identifier and link recall on gold standard |
| P2-2 | Device NER model (fine-tuned on gold-standard mentions) | Recall for unlabeled device names | L | Mention-level P/R |
| P2-3 | Manufacturer normalization (FDA slugs ↔ affiliations / grants) | Manufacturer links | M | Precision audit |
| P2-4 | MAUDE / recall ↔ literature analytics queries | Use-case value | S–M | Competency questions |
| P2-5 | ROR affiliations, citation network enrichment (only if a use case needs it) | Context | M | Use-case driven |

---

## J. Run Instructions

### What exists today (verified in this audit)

```sh
cd ~/Desktop/pubmed-pipeline/KG-stuff
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-tested.txt
pip install --no-deps -e .         # writes src/pubmed_mdkg.egg-info (already committed)

# Tests: expect "2 failed, 106 passed" until missing queries/*.rq are restored
pytest -q -p no:cacheprovider

# Offline synthetic smoke tests (seconds; no network)
pmkg integrated-demo --output /tmp/pmkg-integrated   # expect "queries_passed": 12, "rdf_triples": 2009
pmkg acceptance --output /tmp/pmkg-acceptance        # expect "sparql_queries": 8 (4 query files missing)
pmkg --state /tmp/pmkg-demo demo                     # expect "triples": 785
pmkg --state /tmp/pmkg-demo validate                 # expect "conforms": true
```

### Small real PubMed sample (network; safe)

```sh
export NCBI_EMAIL='you@org'           # optional NCBI_API_KEY
pmkg --state /tmp/pmkg-live fetch 19894120 --order 1      # snapshot engine, explicit PMIDs only
pmkg --state /tmp/pmkg-live enrich --limit 1               # PubTator3, 1 request
pmkg --state /tmp/pmkg-live validate
```

**One real baseline file through the corpus engine.** This downloads about 20–40 MB. At the measured rate, expect roughly **1–1.5 hours** for about 30k records and about 10 GB of state.

```sh
pmkg corpus-plan --output /tmp/pmkg-plan.json             # lists files; downloads none
pmkg --state /tmp/pmkg-corpus corpus-run --plan /tmp/pmkg-plan.json --max-files 1
pmkg --state /tmp/pmkg-corpus corpus-status
pmkg --state /tmp/pmkg-corpus corpus-verify               # about as long again
```

### FDA linking against the real FDA graph

**Build the FDA index (verified: 89 s, 885 MB).** `D` points at the FDA Turtle directory:

```sh
D=~/Desktop/KG-Pipelines/FDA_Parse_TPLC_Pipeline/output/digest_ttl
pmkg fda-index $D/k510.ttl $D/pma.ttl $D/de_novo.ttl $D/hde.ttl $D/product_classification.ttl $D/tplc.ttl \
     --output /tmp/pmkg-fda/fda.sqlite
```

**Run the integrated pipeline.** Create a `pipeline.json` from `pipeline.example.json`. Set `fda_sources` to the files above, point `state`, `plan`, `fda_index` and `rdf_store` to a large volume, and keep `fda_ontology` at `integration/fda/ontology.ttl`. Then:

```sh
pmkg pipeline-init   --config pipeline.json
pmkg pipeline-update --config pipeline.json --max-files 1   # metadata + linking + 10 annotations + local RDF
pmkg pipeline-status --config pipeline.json
pmkg pipeline-export --config pipeline.json --output /tmp/pmkg.nq
```

### Not available or not feasible

| Task | Status |
|---|---|
| Full baseline | `corpus-run --all` / `pipeline-update --all` exist but are **not feasible** on this machine (≈72 days ingest, ≈14 TB state at measured rates). **Do not start without approval.** |
| Daily updates | `pmkg --state S corpus-update --plan P --all`, or `pipeline-update --config C --all` from cron. Untested on real update files. |
| RDF generation | Automatic per delta (`deltas/*/part-*.ttl`, `.nq`). `materialize` builds the local Oxigraph store. |
| Load into GraphDB `fda-medical-kg` | **No command exists.** |
| Trial ↔ device linking | **No command exists**, beyond loading a hand-made crosswalk. |

---

## K. Coverage Measurement Plan

### 1. Corpus coverage (records)

- **Denominator.** The sum of `PubmedArticle` + `PubmedBookArticle` records across the frozen baseline + update files, minus `DeleteCitation`. Cross-check against EInfo `count` and against an EFetch of 1,000 random existing PMIDs.
- **Metric.** current PMIDs in the index ÷ expected current PMIDs. Also report records lost to file-level fail-closed errors, and per-file reconciliation.

### 2. Medical-device recall and precision (publications)

**Definition.** A publication is device-relevant if it reports, evaluates, uses as a studied intervention or exposure, or regulates a product meeting the FDA device definition (FD&C Act §201(h)). That includes IVDs and software as a medical device. Incidental mention, such as a catheter used in routine care in a drug trial, is labeled separately as "incidental".

**Stratified gold standard.** Sample sizes are suggested; positives are sampled to support ±3–5% CIs.

| Stratum | Selection | n |
|---|---|---|
| S1 Uniform random | Random PMIDs (as in this audit) | 2,000 (≈150–200 positives) |
| S2 MeSH-indexed E07 | E07 descriptor present | 300 |
| S3 Device-relevant without device terminology | MeSH E01/E02/E04/L01 descriptors, or `/instrumentation`, with no E07 and no lexicon hit | 400 |
| S4 No MeSH indexing | In-Process / Publisher / PubMed-not-MEDLINE | 400 |
| S5 No abstract | Title-only records | 300 |
| S6 Device only in abstract | Lexicon/FDA-name hit in abstract but not title or MeSH | 300 |
| S7 External positives | PMIDs referenced by ClinicalTrials.gov studies with DEVICE interventions; PMIDs citing FDA K/P/DEN numbers | 300 |
| S8 Historical | Pre-1990 | 200 |
| S9 Hard negatives | Lab, industrial and physics equipment; drug trials with incidental devices | 300 |

**Protocol:**
- Two independent annotators work from title, abstract and MeSH (and full text for S7 when OA), following a written guideline. Measure Cohen's κ and adjudicate disagreements.
- Labels are blind to the screener output, and the set is held out from any training.
- Report per-stratum recall and precision with Wilson 95% CIs, plus a **population recall** reweighted by stratum sampling fractions, with S1 as the anchor.
- The existing `pmkg benchmark` harness can compute S1-style metrics. Extend it for stratified weighting.

### 3. Entity and identifier extraction

- Mention-level P/R on 300 gold abstracts for device names, manufacturers and identifiers.
- Coverage = current PMIDs with ≥1 PubTator annotation ÷ current PMIDs.
- Report "unavailable" separately from "failed".

### 4. FDA linking

- **Exact links.** Precision via review of 200 sampled ExactIdentifierLinks (target ≥99%). Recall = linked K/P/DEN/H mentions ÷ all such mentions in gold abstracts.
- **Name links.** Precision at score thresholds on 300 sampled candidates.
- **Headline metric.** Gold device-relevant publications with ≥1 correct FDA link ÷ gold device-relevant publications. This is the "proportion connected to FDA entities".

### 5. Full text

- Denominator: current PMIDs.
- Report: % with PMCID (26.1% in sample), % in the PMC OA subset by license class (≥18.1% in sample), and % actually processed (0% today).

---

### Appendix: measurement artifacts

All in [`audit-2026-10-22/`](audit-2026-10-22/):

- `results/measure-report.json`: parser, screener and metadata presence for the random and probe samples.
- `results/ingest-timing.json`: `ingest_delta` / `verify_corpus` timing and disk use.
- `results/pubtator-probe.json`, `results/link-measure.json`, `results/oa-probe.json`, `results/fda-index-manifest.json`, `results/fetch-meta.json`.
- `scripts/`: the scripts that produced them.

Raw PubMed XML was kept outside the repo because it contains abstracts. The fixed seed (20261022) makes the PMID draw reproducible, but PubMed itself changes over time.
