# How content becomes information: three records traced end to end

Our advisor asked us to "walk me through how the content is parsed and processed, and how that turns it into
information we can use." This document follows three real records, one from each kind of source, from the raw file
to a question the graph can answer. Every identifier below is real and can be looked up. Each step says what was
kept, what was dropped, and what can go wrong.

| Trace | Source | Record | Status |
|---|---|---|---|
| A | PubMed paper (October in-vitro graph) | PMID 18602078 | Done: October prototype build on the VM, Fuseki `:3031` |
| B | Health Canada medical device incident | incident 982797 | Done: PR #6, VM run `20261208T220405Z`, `:3040` |
| C | CMS Open Payments research payment | record 967242407 | Done: PR #8, VM run `20261208T222611Z`, `:3040`. Final build `20261210T223408Z` (PR #26) |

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

## B. One Health Canada incident: incident 982797

Source: Health Canada Medical Device Incident extract (folder "2026-07-31 extract", downloaded 2026-12-08, sha256
`400acc9c…`), built by `sources/hc_incidents/` (PR #6), VM run `20261208T220405Z`, loaded into the `:3040` test store.
Decisions D1–D21 are in `sources/hc_incidents/DECISIONS.md`; every one cites a finding in `eda/EDA.md`.

```mermaid
flowchart TD
  R1["INCIDENT.dsv row 982797<br/>mandatory, INJURY, received 2022-01-05"] --> I[hci:Incident 982797]
  R2["INCIDENT_DEVICE.dsv<br/>3 devices: 80FRN, 80LLD, 80LZG"] --> D[3 hci:IncidentDevice nodes]
  R3["INCIDENT_PATIENT_DEVICE_CODE.dsv<br/>13 code IDs"] --> C["IMDRF codes<br/>2 device problems, 5 health effects,<br/>4 methods, 1 finding, 1 conclusion"]
  C --> I
  D --> P["Preferred-name codes<br/>80FRN, 80LLD, 80LZG"]
  P --> M{"suffix = FDA code?<br/>names agree?<br/>panel agrees?"}
  M -- "yes (0.95)" --> A["ProductCodeLink accepted<br/>FRN, LLD, LZG"]
  M -- "84QKQ: HC letter range,<br/>names disagree (0.02)" --> X[ProductCodeLink rejected]
  A --> T["category_year.csv rows<br/>FRN/LLD/LZG × 2022"]
```

### B1. Raw rows

The extract is six pipe-delimited files, UTF-8 with a byte-order mark. The incident row, unchanged:

```
INCIDENT:  982797|"Mandatory problem report"|…|"2022-01-05"|"Canada"|…|"INJURY"|…|"2021-12-30"|10|"2021-12-30"
           (id | type | receipt date | region | severity | awareness date | report days | incident date)
INCIDENT_DEVICE:
           982797|803310|"MEDTRONIC MINIMED PARADIGM MEDICATION RESERVOIRS"|"80FRN"|"2"|"GENERAL HOSPITAL"|…
           982797|1013643|"MINIMED SILHOUETTE"|"80LLD"|"2"|"GENERAL HOSPITAL"|…
           982797|1023393|"MINIMED 770G"|"80LZG"|"4"|"GENERAL HOSPITAL"|…
INCIDENT_COMPANY: 982797|106916|"MEDTRONIC CANADA ULC"|"(IMPORTER)"|…|"Yes"   (submitter)
                  982797|107099|"MEDTRONIC MINIMED"|"(MANUFACTURER)"|…
INCIDENT_PATIENT_DEVICE_CODE: 982797 → 6012, 1002, 266, 1001, 6017, 6014, 8500, 2505, 92, 6015, 1269, 2488, 7700
```

Exploration before the converter changed how several of these fields are read. The field called `SOURCE_OF_RECALL` is,
according to the glossary, the region where the incident occurred, so it becomes `hci:regionOfOccurrence` (D6). Receipt
date is the only date that is always filled, so it is the time axis (D3). There is no narrative text and no patient identity.

### B2. Codes: from numbers to meaning

The 13 code IDs are looked up in `PATIENT_DEVICE_CODE_TABLE` (1,893 codes):

| Kind | Codes for 982797 |
|---|---|
| Device problem | A0509 Physical Resistance / Sticking; A26 Insufficient Device Problem Information (a placeholder, D15) |
| Health effect | E1206 Hypoglycemia; E011901 Coma; F08 Hospitalization; F23 Unexpected Medical Intervention; F2303 Medication Required |
| Investigation method | B14 production records; B15 user information; B17 device not returned; B12 Trend Analysis, **retired, "use 6011"** → resolved to B11 Historical Data Analysis (D13) |
| Investigation finding | C20 No Findings Available |
| Investigation conclusion | D15 **Cause Not Established** |

Each code becomes a typed property on the incident (`hci:deviceProblem`, `hci:healthEffect`, …), pointing at a SKOS concept with
its IMDRF notation, English and French labels, its parent (`A0509` → `A05` Mechanical Problem) and, for retired codes, its
replacement. Two limits are visible in this one record. Codes belong to the **incident**, not to one of its three devices, so the
data cannot say whether the reservoir, the infusion set or the pump stuck. And the manufacturer's conclusion is "cause not established":
the report links an event to the devices, it does not show the devices caused it.

### B3. Product-code link: the name check

Health Canada's preferred-name code is a 2-digit panel number plus 3 letters. When the letters equal an FDA product code
**and** the names agree, we link them. Each pair is a `hci:ProductCodeLink` node, accepted or rejected, never `owl:sameAs`
(D16, D17, `sources/hc_incidents/matching.py`):

| Health Canada code | Health Canada name | FDA code | FDA name | Decision | Confidence |
|---|---|---|---|---|---|
| 80LZG | PUMP, INFUSION, INSULIN | LZG | Pump, Infusion, Insulin | accepted (names agree, panel agrees) | 0.95 |
| 80FRN | PUMP, INFUSION | FRN | Pump, Infusion | accepted | 0.95 |
| 80LLD | PORT & CATHETER, INFUSION, SUBCUTANEOUS | LLD | Port & Catheter, Implanted, Subcutaneous, Intraperitoneal | accepted (Jaccard 0.5, containment 0.75) | 0.95 |
| **84QKQ** | **CLAMP, SKULL** | **QKQ** | **Digital Pathology Image Viewing And Management Software** | **rejected: collision** (Health Canada's own letter range Q–Z; names share no words; panel Neurology vs Pathology) | 0.02 |

The accepted link as stored:

```turtle
hci-id:link/cd921c134405b927 a hci:ProductCodeLink ;
    rdfs:label "80LZG -> FDA LZG (accepted)" ;
    hci:fromPrefCode hci-id:pref-code/80lzg ;
    hci:toProductCode <https://bmedesign.org/medical-device-kg/id/product-code/lzg> ;
    hci:method "pref-code-suffix+name-check" ; hci:matchRule "agree/panel-agree" ;
    hci:confidence 0.95 ; hci:nameSimilarity 1.0 ; hci:panelAgreement true ;
    hci:evidence "HC 80LZG 'PUMP, INFUSION, INSULIN' vs FDA LZG 'Pump, Infusion, Insulin'; token Jaccard 1.0, ..." ;
    hci:linkStatus hci:LinkAccepted .
```

Across the whole extract: 1,547 of 2,647 Health Canada codes are linked, covering 257,355 of 350,299 device rows (73.5%).
249 codes (13,379 rows, 3.8%) are rejected collisions. All 1,544 distinct FDA targets exist on FRINK. In a build-time hand
check, 70 of 70 sampled links were correct (Wilson 95% CI 94.8–100%). That check was done by the build session, not by a
domain expert; the team's review of 100 links is ladder step 5 (`eval/review/hc_incidents.csv`).

The name check works on codes, not on devices, so it cannot catch a device that Health Canada filed under the wrong code.
Example: 769 device rows whose trade name contains "HEARTWARE" (a ventricular assist device) carry code `80FRN`
(pump, infusion), and so count toward FDA `FRN`.

### B4. Category-year rows

The incident is counted once in each linked product code for its receipt year (D18). The three rows it contributes to
(`out/category_year.csv`):

| Product code | Year | Incidents | Deaths | Injuries | With investigation conclusion | Top device-problem categories (IMDRF level 1) |
|---|---|---|---|---|---|---|
| LZG insulin pump | 2022 | 4,556 | 14 | 424 | 1,167 | A04 Material Integrity (1,993); A05 Mechanical (1,161); A14 Infusion or Flow (770) |
| FRN infusion pump | 2022 | 3,039 | 23 | 177 | 1,650 | A14 Infusion or Flow (824); A07 Electrical (610); A02 Manufacturing/Packaging (485) |
| LLD port & catheter | 2022 | 665 | 4 | 95 | 71 | A14 Infusion or Flow (238); A05 Mechanical (192); A04 Material Integrity (188) |

Every linked code has a row for every year 1998–2026; 0 means "observed none", and codes without a link are absent
(not covered). Rows from May 2025 on are flagged `regime_break` because volume drops about threefold, and 2026 is flagged
`partial_year`. These are counts of reports. Without the number of pumps in use they are not failure rates.

## C. One Open Payments research payment: record 967242407

Source: CMS Open Payments research-payment files, program years 2021–2025 (publication of 2026-06-30), built by
`sources/open_payments/` (PR #8), VM run `20261208T222611Z`, loaded into the `:3040` test store. Decisions D1–D18 are in
`sources/open_payments/DECISIONS.md`.

_Update, 10 December: later independent checks found investigator surnames inside other payments' study-name text,
which the first privacy guard missed. The final build `20261210T223408Z` (PR #26) redacts them, with documented limits
(`DECISIONS.md` D24). This payment's study name, `VISION`, contains no personal data, and its other fields are unchanged._

```mermaid
flowchart TD
  R["CMS CSV row, Record_ID 967242407<br/>252 columns, incl. investigator names"] --> K["Allow-list of columns<br/>personal fields never read (D4, D5)"]
  K --> P["op:ResearchPayment 967242407<br/>$3,000.00, 2023-09-01"]
  K --> M["op:DeviceMention slot 1<br/>reported PDI 00860001580907"]
  M --> V{"PDI check<br/>14 digits, GS1 check digit"}
  V -- "valid" --> U["exact match on FRINK<br/>GUDID UDI identifier gs1/00860001580907"]
  V -- "Excel-mangled, bad digit" --> Q["quarantined: kept verbatim,<br/>never linked (D6)"]
  U --> G["GUDID device record<br/>SIS System, 2 product codes"]
  G --> L1["ProductCodeLink → LLZ<br/>gudid-di-exact, 1.0"]
  G --> L2["ProductCodeLink → QIH<br/>gudid-di-exact, 1.0"]
  P --> S["Study NCT05774041 (VISION)<br/>→ clinical-trials-kg"]
```

### C1. Raw row and what is dropped

Each program-year file has 252 columns. The converter reads only an allow-list (`records.KEEP_COLUMNS`). It never reads
recipient names, NPIs, profile IDs, addresses, specialties, licences or principal-investigator fields (D4). It drops the
free-text `Context_of_Research`, which held 716 e-mail addresses (D5). This row names investigators in its personal columns;
none of them reach the graph. The kept fields for this row:

| CMS column | Value |
|---|---|
| `Record_ID` | 967242407 |
| `Program_Year`, `Date_of_Payment` | 2023, 09/01/2023 |
| `Total_Amount_of_Payment_USDollars` | 3000.00 |
| `Applicable_Manufacturer_..._Making_Payment_ID` / `_Name` | 100000961864 / Surgical Information Sciences, Inc. |
| `Covered_Recipient_Type`, `Teaching_Hospital_CCN` | Covered Recipient Teaching Hospital, 070025 (Hartford Hospital): an institution, kept |
| `Name_of_Study`, `ClinicalTrials_Gov_Identifier` | VISION, NCT05774041 |
| `Preclinical_Research_Indicator` | No |
| Product slot 1: type, category, name, PDI | Device; Deep Brain Stimulation; SIS System; `00860001580907` |

Money is stored as an exact decimal, never a float, and stays on the payment. It is not split across the up to five
devices a payment can name (D11).

### C2. The device identifier (PDI)

The PDI is the device's identifier as the manufacturer reported it. Exploration found it is often damaged, so each mention
is classified before any join (D6, D7). Across all 578,762 device mentions:

| PDI status | Mentions | Treatment |
|---|---|---|
| valid 14-digit GTIN | 435,448 | look up exactly |
| GTIN with leading zeros stripped, check digit verifies after padding | 2,963 | pad to 14 digits, look up |
| non-GS1 (HIBCC/ICCBBA) code | 4,444 | look up verbatim |
| Excel scientific notation (e.g. `8.02527E+11`) | 5,383 | **quarantined**: digits are lost, never guessed |
| bad check digit / invalid | 177 / 126 | quarantined |
| missing or placeholder ("CLINICAL TRIAL PRODUCT") | 130,221 | kept as a name only, no link |

`00860001580907` has 14 digits and its GS1 check digit (7) verifies, so it is looked up as is.

### C3. Exact join to GUDID, then to product codes

The DI is matched **exactly** against GUDID UDI identifiers on FRINK (`.../udi-identifier/gs1/00860001580907`). That identifier
belongs to GUDID device record `b2837479-3166-4590-ba09-9afece213dc6`: brand *SIS System*, company Surgical Information
Sciences Inc., cleared under 510(k) K230977 and K241083. The record lists **two** product codes:

- **LLZ**, System, Image Processing, Radiological (class 2)
- **QIH**, Automated Radiological Image Processing Software (class 2)

The mention gets a direct `op:udiIdentifier` property, because that is an exact identifier match. The product-to-product-code step
is derived through GUDID, so each code is a link node (D8):

```turtle
op-id:link/55fdf2f555929d63 a op:ProductCodeLink ;
    rdfs:label "SIS System -> FDA product code LLZ (GUDID DI 00860001580907)" ;
    op:linkSubject op-id:product/di/00860001580907 ;
    op:linkObject <https://bmedesign.org/medical-device-kg/id/product-code/llz> ;
    op:method "gudid-di-exact" ; op:confidence 1.0 ;
    op:viaUdiIdentifier <https://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/00860001580907> ;
    op:viaGudidDevice <https://bmedesign.org/medical-device-kg/id/udi/b2837479-3166-4590-ba09-9afece213dc6> ;
    op:evidence "Reported PDI 00860001580907 equals GUDID identifierId of ...; its device record lists product code LLZ (2 product code(s) for this DI)" .
```

Across the source, 2,173 of 2,214 distinct usable PDIs (98.1%) resolve, covering 442,531 of 442,855 usable-PDI mentions
(99.93%). 321,057 of 449,559 payments (71.4%) reach at least one FDA product code. 398 DIs carry more than one code, like this one.

The study is linked as well: NCT05774041 exists in the clinical-trials graph, so the payment's study gets an exact
`op:clinicalTrialsStudy` link (682 of 731 device NCTs resolve, 93.3%).

### C4. Category-year figures

Because one payment can reach two product codes, totals per code count each payment once **per code**, and must not be added
across codes (D11). For program year 2023 (SPARQL on `:3040`, distinct payments per code):

| Product code | Year | Research payments | Dollars |
|---|---|---|---|
| LLZ image processing, radiological | 2023 | 25 | $779,970.11 |
| QIH automated radiological image processing software | 2023 | 32 | $430,946.00 |

Payment 967242407 is one of the 25 and one of the 32. Over all years the SIS System DI appears in 12 payments totalling
$270,596.22. These figures measure research funding reported to CMS. They are not the cost of the research, and they say
nothing about the device's safety.

_Note: the figures above come straight from the graph. The hub table now also has Open
Payments columns (`op_*`); the final hub build is `20261210T231649Z`._
