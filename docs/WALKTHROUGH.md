# How content becomes information: three records traced end to end

Dr. Romanelli asked us to "walk me through how the content is parsed and processed, and how that turns it into
information we can use." This document follows three real records, one from each kind of source, from the raw file
to a question the graph can answer. Every identifier below is real and can be looked up. Each step says what was
kept, what was dropped, and what can go wrong.

| Trace | Source | Record | Status |
|---|---|---|---|
| A | PubMed paper (October in-vitro graph) | PMID 18602078 | Done: October prototype build on the VM, Fuseki `:3031` |
| B | Health Canada medical device incident | _filled from the `hc_incidents` PR_ | Pending |
| C | CMS Open Payments research payment | _filled from the `open_payments` PR_ | Pending |

The general pattern is the same for every source:

```mermaid
flowchart LR
  R[Raw file<br/>exactly as downloaded,<br/>sha256 in manifest] --> P[Parse<br/>fields to typed values]
  P --> X[Extract / normalise<br/>identifiers, codes, labels]
  X --> L{How sure is<br/>the link?}
  L -- exact identifier --> D[Direct property<br/>in the main graph]
  L -- name or term match --> C[Link node with method,<br/>confidence, evidence<br/>kept apart for review]
  D --> G[(RDF graph<br/>validated, loaded)]
  C --> G
  G --> Q[SPARQL question,<br/>category page,<br/>product code x year row]
```

Code paths in trace A refer to the team's **October prototype** (`KG-stuff`). It is not part of this repository. A read-only copy
is on the VM at `/srv/medical-device-kg/pubmed-kg-legacy/pubmed-kg-transfer-v3-20261026T010720Z/KG-stuff`, and paths below are relative to that folder.

The rule that matters most: **a link made by matching names or words is never stored as a fact.** It is stored as a
separate "candidate" or "link assertion" node that says how it was made and how much we trust it, so a user (or a
model) can always tell an exact identifier match from a guess.

---

## A. One in-vitro PubMed paper: PMID 18602078

*Opacification of hydrophilic acrylic intraocular lens attributable to calcification: investigation on mechanism.*
American Journal of Ophthalmology, 2008. DOI 10.1016/j.ajo.2008.04.032. <https://pubmed.ncbi.nlm.nih.gov/18602078/>

We chose this paper because it shows every step, including two kinds of error the pipeline makes. It is one of the
68,845 papers in the October in-vitro graph.

```mermaid
flowchart TD
  A1["PubMed efetch XML<br/>run 20261022-161958, efetch-00100.xml"] --> B1[Parse XML<br/>title, journal, date, DOI,<br/>24 MeSH headings, 4 chemicals]
  A2["PubTator3 JSON<br/>batch-00200.json"] --> B2[Entities<br/>11 normalised mentions,<br/>5 without an identifier]
  B1 --> C[Rule-based extractor 2.5<br/>study model, device type,<br/>material, endpoint, method]
  B2 --> C
  C --> D[Product-code matcher<br/>HQL strong;<br/>MTA, NAA, MJP, RBW rejected]
  B1 --> E["Main graph<br/>urn:mdkg:scraper:in_vitro:publications-b030<br/>99 triples about the paper"]
  C --> E
  D --> F["Candidate graph<br/>urn:mdkg:scraper:in_vitro:candidates-b030<br/>review-only"]
  E --> Q[SPARQL on Fuseki :3031]
  F --> Q
  G[(FDA graphs<br/>PMA, recalls, standards<br/>for product code HQL)] --> Q
```

### A1. Raw input

Raham's scraper (`medical-device-design/pubmed-scraper`) runs this PubMed query:

```
("Equipment and Supplies"[MeSH Major Topic]) AND ("in vitro"[tiab] OR "In Vitro Techniques"[MeSH Terms])
```

The full run `20261022-161958` returned 68,829 records in 348 efetch files of up to 200 records each. Two later update
runs (`20261023-191135`, 53 records; `20261023-201525`, 42 records) bring the graph to 68,845 unique papers.
The run manifest stores the byte size and sha256 of every file. The graph builder refuses any file whose checksum does not
match (October prototype, `src/mdkg/scraperkg/source.py`, `verify_run`).

Our paper is in `data/raw/in_vitro/20261022-161958/efetch-00100.xml`. The record contains:

| Field in the XML | Value for this paper | Kept in the graph? |
|---|---|---|
| `PMID` | 18602078 | yes (`bibo:pmid`) |
| `ArticleTitle` | as above | yes (`dcterms:title`) |
| Journal, volume, pages, date | Am J Ophthalmol, 146, 395–403, 2008-09 | yes |
| `ArticleIdList` | doi, pii | yes (`bibo:doi`, `pmx:publisherItemId`) |
| `Abstract` | 5 labelled sections (purpose, design, methods, results, conclusions) | **no**: read during extraction, never exported (copyright) |
| `MeshHeadingList` | 24 headings; major topics *Acrylic Resins* (D000180) and *Prosthesis Failure* (D011475) | yes (`dcterms:subject`, `pmx:majorTopic`) |
| `ChemicalList` | Acrylic Resins, Calcium Phosphates, Durapatite, calcium phosphate | yes, as MeSH IRIs |
| `PublicationType` | Journal Article | yes |
| Authors (5) | names | yes, as PubMed lists them (one node per authorship) |
| Grants, databank (NCT) entries | none | – |

PubTator3 (NCBI's entity tagger) was fetched for the same PMIDs; this paper is in
`pubtator/batch-00200.json`. PubTator3 found 16 entity mentions in the title and abstract:

| Mention | PubTator3 type | Identifier |
|---|---|---|
| calcification | Disease | MeSH D002114 |
| calcium phosphate (×2) | Chemical | MeSH C020243 |
| octacalcium phosphate, OCP (×2) | Chemical | MeSH C022045 |
| hydroxyapatite, HAP (×5) | Chemical | MeSH D017886 |
| acrylic (×3), polyacrylic materials (×2) | Chemical | **none** |

The 11 mentions with an identifier become `pmx:mentionsChemical` / `pmx:mentionsDisease` links to MeSH. The 5 without one
are kept as `pmx:UnnormalizedMention` nodes, so they cannot be joined to anything. Here that matters: the lens material
(acrylic) is exactly the mention that could not be normalised.

### A2. Extraction (what the paper is about)

The October prototype's extractor (`src/mdkg/scraperkg/invitro.py`, `extract()`, version 2.5) applies a frozen vocabulary of
5 study models, 9 model systems, 31 device types, 26 endpoints, 67 materials and 19 method families. For each label it keeps the
**first** source that supports it, in this order: MeSH, PubTator3, title, keywords, abstract.

| Dimension | Extracted for 18602078 | Where it was found | Correct? (our reading of the abstract; not a formal review) |
|---|---|---|---|
| Study model | `in_vitro`, `clinical` | abstract; title/abstract | Yes. The lenses were explanted from patients and analysed in the lab. |
| Device type | `ophthalmic_device` | title ("intraocular lens") | Yes |
| Materials | hydroxyapatite (D017886), calcium phosphate (D002130) | abstract | **Partly.** These are the *deposits* on the lens. The lens *material*, hydrophilic acrylic, was missed. |
| Endpoints | `surface_characterization`, `physicochemical` | title, abstract (SEM, FTIR, XRD, particle size) | Yes |
| Methods | electron microscopy, spectroscopy, X-ray diffraction, confocal microscopy | abstract | Yes |

The materials row is a typical extraction error. The extractor cannot tell "the device is made of X" from "X was found on
the device". It is the kind of error the October accuracy figures do not show, and it is why we need human review (see
[TEST_REPORT.md](TEST_REPORT.md)).

### A3. Linking the paper to an FDA product code

In-vitro abstracts almost never cite FDA numbers (510(k), PMA). The October audit found **0** exact FDA identifier links
in the 68,845 papers. So the only route to FDA data is to match words in the paper to FDA product-code names.
The prototype's matcher (`src/mdkg/scraperkg/pcmatch.py`, `classify()`) scores every product-code name that appears in the text:

| Code | FDA name | Matched text | Decision | Why |
|---|---|---|---|---|
| **HQL** | Intraocular Lens | "intraocular lens" (abstract) | **strong candidate** | whole name covered (coverage 1.0), specific term, agrees with the extracted device type `ophthalmic_device` |
| MTA | Lens, Intraocular, Phakic | "intraocular lens" (title) | rejected | `collision-better-sibling-code`: a sibling code (HQL) covers the text better |
| NAA | Lens, Intraocular, Accommodative | "intraocular lens" (title) | rejected | same |
| MJP | Lens, Intraocular, Toric Optics | "intraocular lens" (title) | rejected | same |
| RBW | X-Ray Diffraction | "x ray diffraction" (abstract) | rejected | `no-device-context`: a method, not the device studied |

The strong candidate is stored as its own node in a **separate candidate graph**, never as a fact on the paper:

```turtle
# graph <urn:mdkg:scraper:in_vitro:candidates-b030>
pmx:productcodecandidate/2ac5a86281580670
    a pmx:ProductCodeCandidate ;
    pmx:publication          <https://pubmed.ncbi.nlm.nih.gov/18602078/> ;
    pmx:candidateProductCode <https://bmedesign.org/medical-device-kg/id/product-code/hql> ;
    pmx:candidateLevel       "strong" ;
    pmx:linkStatus           "candidate" ;
    pmx:matchedName          "intraocular lense" ;
    pmx:evidenceLocation     "abstract" ;
    pmx:matchSignal          "term:abstract", "coverage:1.00", "specific-term",
                             "device-type-agreement:ophthalmic_device" .
```

How far can this link be trusted? On a held-out sample, three LLM reviewers judged 21 of 39 strong candidates correct:
precision 0.54, Wilson 95% interval 0.39–0.68 (October prototype, `IN_VITRO_FINAL_REPORT.md` §4). These were LLM
reviewers, not people, and the 316 rows of the human review templates have not been filled in yet
(Raham's `kg_data_quality.ipynb`, §6). This is why product-code links from papers stay "review-only".

### A4. What lands in the graph

The paper's node in `urn:mdkg:scraper:in_vitro:publications-b030` has **99 triples** (counted on `:3031`). An excerpt:

```turtle
<https://pubmed.ncbi.nlm.nih.gov/18602078/>
    a pmx:Publication ;
    dcterms:title  "Opacification of hydrophilic acrylic intraocular lens attributable to calcification: ..." ;
    bibo:pmid "18602078" ; bibo:doi "10.1016/j.ajo.2008.04.032" ; dcterms:issued "2008-09-01" ;
    pmx:majorTopic mesh:D011475, mesh:D000180 ;            # Prosthesis Failure; Acrylic Resins
    pmx:studyModel  pmx:study-model/in_vitro, pmx:study-model/clinical ;
    pmx:studiesDeviceType pmx:device-type/ophthalmic_device ;
    pmx:studiesMaterial mesh:D017886, mesh:D002130 ;       # hydroxyapatite; calcium phosphate
    pmx:evaluatesEndpoint pmx:endpoint/surface_characterization, pmx:endpoint/physicochemical ;
    pmx:usesMethod pmx:method/electron_microscopy, pmx:method/x_ray_diffraction, ... ;
    pmx:mentionsChemical mesh:D017886, mesh:C020243, mesh:C022045 ;
    pmx:mentionsDisease mesh:D002114 ;                     # Calcinosis
    pmx:deviceEvidence pmx:evidence/18602078-0 ;           # one evidence node per extracted label
    prov:wasDerivedFrom pmx:scraper-run/in_vitro/20261022-161958 .
```

Each extracted label has an evidence node. For example, `pmx:evidence/18602078-0` records the label (ophthalmic device), where it was found (title), the
method (lexicon), the weight (3.75) and the software agent (`device-detector/1.2`). The release that holds this paper passed 24 of 24
automated checks before it was activated: no abstract text in the RDF, SHACL conformance, no candidates in the main graph,
and others (`kg_data_quality.ipynb`, §1).

### A5. Questions this record helps answer

All three queries ran on the local test store (`localhost:3031/mdkg-integrated`, 48.5 million triples) on 2026-12-08.

**Q1. How many in-vitro papers are strong candidates for intraocular lenses (HQL), and how many measure surface properties?**

```sparql
PREFIX pmx: <http://medicaldevice.com/ontology/pubmed/>
SELECT (COUNT(DISTINCT ?paper) AS ?papers) (COUNT(DISTINCT ?p2) AS ?with_surface_endpoint) WHERE {
  GRAPH ?cg { ?c a pmx:ProductCodeCandidate ; pmx:candidateLevel "strong" ;
                 pmx:candidateProductCode <https://bmedesign.org/medical-device-kg/id/product-code/hql> ;
                 pmx:publication ?paper }
  OPTIONAL { GRAPH ?g { ?paper pmx:evaluatesEndpoint <http://medicaldevice.com/ontology/pubmed/endpoint/surface_characterization> .
                        BIND(?paper AS ?p2) } } }
```

Result: **300** papers, **122** with a surface-characterisation endpoint (0.5 s). HQL is the second-largest product code
among strong candidates; the largest is NSK, partial dentures, with 337 papers (`kg_data_quality.ipynb`, §8).
Strong candidates were about 54% precise on the October review sample. If that rate holds for this code, roughly 160 of the 300
(about 115–205) are really about intraocular lenses. This is a reading list for a person, not a count to report.

**Q2. Which materials do those papers study?** Grouping the same 300 papers by `pmx:studiesMaterial` gives
polymethyl methacrylate 75, silicone 53, hydrogel 18, collagen 13, polyethylene glycols 7 (1.4 s). These are the real IOL
material families. The hydroxyapatite in our paper shows the error from A2: deposits counted as materials.

**Q3. What does FDA data say about the same product code?** In the same store, product code HQL (Intraocular Lens,
device class 3, regulation 21 CFR 886.3600, implantable) is linked to 1,687 PMA records (60 original approvals and 1,627
supplements), 75 recall records and 11 recognised consensus standards (October FDA snapshot `bmedesign-2026-10`).
The link between the papers and these FDA records is only the shared category. No paper here cites a specific PMA.

**Also in the graph:** a 2023 paper in the corpus (PMID 37171476, on calcification of hydrophilic acrylic lenses) cites
18602078 (`cito:cites`). There are 77,562 citation edges like this inside the corpus, and 46.8% of papers touch at least one
(`kg_data_quality.ipynb`, §7.4).

### A6. What this trace shows

- Parsing and loading are deterministic and checked: counts agree across the build report, the RDF manifest and the
  TDB2 load (68,845 papers; 16,547,948 triples).
- Extraction is useful but imperfect. In this one paper, 4 of 5 dimensions are right and materials are half right.
- The FDA connection for lab papers is the weak point. It depends on word matching, at about 0.54 precision for the best level.
  This is why the hub builds the product code × year table from sources with **exact identifiers** (Open Payments → GUDID, CVE/CWE),
  and keeps name-based links as typed, reviewable link nodes (Canadian incidents, cyber advisories).

---

## B. One Health Canada incident → IMDRF codes → product code → category-year row

_Pending the `hc_incidents` PR (Session 3). This section will trace one real incident ID through:_

1. the raw row in `INCIDENT` and its devices in `INCIDENT_DEVICE` (Health Canada extract, folder dated 2026-07-31);
2. its IMDRF-style problem and health-effect codes from `INCIDENT_PATIENT_DEVICE_CODE` → `PATIENT_DEVICE_CODE_TABLE`;
3. the preferred-name code (2-digit specialty + 3 letters) and the **name check** that accepts the FDA product code only
   when the names agree, with a real rejected collision shown next to it (spec example: Health Canada `84QKQ` skull clamp vs FDA `QKQ`, a
   digital pathology product);
4. the link node (method, confidence, evidence) and the resulting row in the product code × year table
   (incidents, deaths, injuries, top problem codes; zero vs missing kept apart).

## C. One Open Payments research payment → PDI → GUDID device → product code

_Pending the `open_payments` PR (Session 2). This section will trace one real record ID through:_

1. the raw CMS research-payment row (program year, amount, manufacturer, `associated_device_or_medical_supply_pdi_1..5`),
   with personal fields dropped before anything is written;
2. normalisation of the PDI to a 14-digit GTIN with a check digit, and quarantine of Excel-mangled values such as `3.71E+11`;
3. the exact join to a GUDID UDI identifier (`.../id/udi-identifier/gs1/<DI>`) and from there to the device record and its product code;
4. the resulting dollars and payment count in the product code × year table.
