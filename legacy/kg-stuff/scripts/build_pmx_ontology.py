"""Generate resources/ontology/pmx.ttl (PubMed extension of the FDA MDKG ontology) from one spec.

Run: python scripts/build_pmx_ontology.py
Every pmx: term emitted by src/mdkg/rdf.py or src/mdkg/scraperkg/rdfout.py must be declared here (validate-rdf enforces it).
Version history and migration: MIGRATION_PMX_2.md.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'resources' / 'ontology' / 'pmx.ttl'

CLASSES = {
    'Publication': 'A PubMed citation (journal article or book record), identified by its canonical PubMed URL.',
    'MeshHeading': 'A MeSH descriptor assignment with qualifiers for one publication.',
    'Grant': 'A grant or funding award listed on a publication.',
    'Authorship': 'The role of one author (person or collective) at one position on one publication.',
    'DeviceEvidence': 'Machine-extracted (rule-based device detector): a stored signal (MeSH, lexicon term, regulatory identifier) that a publication concerns a medical device. Carries linkStatus machine-extracted and prov:wasAttributedTo the detector version.',
    'DeviceMention': 'A device term found in the title, abstract or keywords (text itself is not stored).',
    'UnnormalizedMention': 'A PubTator3 entity mention without a normalized identifier; distinct per mention, never merged.',
    'FdaIdentifierLink': 'Asserted: the publication states this exact FDA identifier (510(k), PMA, De Novo, HDE) in its title, abstract, keywords, other IDs or DataBank list, and the identifier resolves to this existing FDA record.',
    'ProductCodeMention': 'A labeled FDA product code in a publication: a device-category association, not device identity.',
    'FdaNameCandidate': 'A name-based candidate match to an FDA record. Review required; never an asserted link.',
    'TrialLink': 'Asserted: an exact NCT number in the publication (PubMed DataBank list or text) or a ClinicalTrials.gov reference to the publication. Same shape from both RDF generators.',
    'ClinicalTrial': 'A ClinicalTrials.gov registered study.',
    'TrialIntervention': 'An intervention arm element of a registered study.',
    'DeviceIntervention': 'A trial intervention of type DEVICE. Not assumed to be any specific FDA-cleared device.',
    'DeviceCategory': 'A device category used by the PubMed device detector (imaging, dialysis, software, ...).',
    'FdaIdentifierCandidate': 'An FDA identifier found without regulatory context. Review required; never an asserted link.',
    'ScraperRun': 'A finished pubmed-scraper fetch run (raw/<topic>/<run>/ with manifest.json) that supplied publications.',
    'ExtractionEvidence': 'Machine-extracted (rule-based, not curated): evidence that a publication reports a concept (study model, model system, device type, method, endpoint, material, standard); matched labels only, no text. Carries linkStatus machine-extracted and prov:wasAttributedTo the extractor version.',
    'InVitroEndpoint': 'An in-vitro test endpoint family (cytotoxicity, hemocompatibility, mechanical, analytical performance ...).',
    'StudyModel': 'The kind of evidence a publication reports: in vitro, in vivo, ex vivo, in silico, clinical.',
    'TestStandard': 'A test standard cited in title/abstract (ISO 10993-5, ASTM F2129, CLSI EP17 ...).',
    'Material': 'A curated biomaterial concept used when no MeSH descriptor matches the material term exactly.',
    'TextMinedRelation': 'A PubTator3 relation between two normalized entities in one publication. Machine-extracted, not curated.',
    'MaudeReportMention': 'Asserted: the publication cites (with MAUDE/MDR context) a MAUDE report number that exists in the FDA graph.',
    'IvdTestLink': 'Asserted: an exact FDA document number in the publication matches an FDA IVD home-use test record.',
    'ModelSystemType': 'An experimental system used by an in-vitro / bench study (cell line, primary cells, microbial culture, tissue model, simulated environment, bench test rig, phantom ...).',
    'DeviceType': 'A kind of medical device, device component or diagnostic product (dental implant, stent, catheter, diagnostic assay ...). Not a specific commercial product.',
    'AssayMethod': 'A measurement, imaging, molecular or computational method (SEM, micro-CT, ELISA, qPCR, finite element analysis ...). Methods are never device types.',
    'MaudeDeviceLink': 'DEPRECATED in 2.0.0 (replaced by pmx:MaudeDeviceMatch): overstated a rule-based match as an asserted mention.',
    'MaudeDeviceMatch': 'Derived, not stated by the publication: the FDA record the publication cites by exact identifier (pmx:viaFdaRecord) was matched by rule to a MAUDE device resource (same product code; distinctive trade-name words agree; product-line matches are possible). It does not mean the publication mentions this MAUDE device, studied that specific unit, or reports any of its adverse events. MAUDE device resources group reports by device label.',
    'FdaReferenceCitation': 'The publication reference list cites an FDA document (510(k) summary, PMA SSED, De Novo decision ...) for this FDA record. Cited, not studied: does not imply the publication studied, used or evaluated the device, and is never a pmx:FdaIdentifierLink. Exported only when reference citations are enabled.',
    'MaudeDeviceCandidate': 'Candidate: an FDA brand-name alias from the publication occurs in a MAUDE device label. Review required; never asserted.',
    'ProductCodeCandidate': 'An FDA product-classification name found in the text, proposing a product code (category). Review required; never asserted.',
    'AnalyteCandidate': 'A CLIA-waived analyte name found in an IVD-evaluation publication. Review required; never asserted.',
    'BiomarkerCandidate': 'A PubTator3 gene/protein mentioned within biomarker/assay context. Review required; never asserted.',
}
SUBCLASS = {'DeviceMention': 'DeviceEvidence', 'DeviceIntervention': 'TrialIntervention'}
# no individual can be two of these (an OWL reasoner reports a contradiction if, e.g., a category mention were inferred to be
# an asserted identifier link); RDFS-only stores ignore this, which is why no domain/range below may cross these classes
DISJOINT = ['Publication', 'ClinicalTrial', 'FdaIdentifierLink', 'ProductCodeMention', 'FdaReferenceCitation', 'MaudeDeviceMatch',
            'MaudeReportMention', 'IvdTestLink', 'TrialLink', 'DeviceEvidence', 'ExtractionEvidence', 'TextMinedRelation',
            'FdaIdentifierCandidate', 'FdaNameCandidate', 'ProductCodeCandidate', 'MaudeDeviceCandidate', 'AnalyteCandidate', 'BiomarkerCandidate']
DEPRECATED = {'MaudeDeviceLink': 'MaudeDeviceMatch', 'mentionsMaudeDevice': 'MaudeDeviceMatch'}
# rule-based extraction edges: sub-properties of machineExtractedFinding (which deliberately has no domain or range)
MACHINE_EXTRACTED = ['studyModel', 'usesModelSystem', 'studiesDeviceType', 'usesMethod', 'evaluatesEndpoint', 'studiesMaterial', 'citesStandard']
LINK_STATUSES = {
    'asserted': 'the publication states the exact identifier (FDA number, NCT number, MAUDE report number)',
    'category': 'the publication states a labeled FDA product code: device category, not device identity',
    'derived': 'inferred by a rule from asserted links plus FDA data; not stated by the publication',
    'machine-extracted': 'rule-based text extraction (pmx extractor / device detector); not curated',
    'text-mined': 'PubTator3 machine annotation; co-occurrence, not curated',
    'cited-in-references': 'the publication reference list cites the document; cited, not studied',
    'candidate': 'proposed match; review required; never used as a fact',
}
# name: (domain, range, comment); range 'IRI' = any resource, xsd:* literal
P = 'Publication'
PROPS = {
    'pmcid': (P, 'xsd:string', 'PubMed Central identifier (PMC...). Presence does not imply open-access reuse rights.'),
    'publicationStatus': (P, 'xsd:string', 'PubMed PublicationStatus (ppublish, epublish, aheadofprint ...).'),
    'citationStatus': (P, 'xsd:string', 'MEDLINE citation status (MEDLINE, PubMed-not-MEDLINE, In-Process, Publisher ...).'),
    'majorTopic': (P, 'IRI', 'MeSH descriptor marked as a major topic.'),
    'meshHeading': (P, 'MeshHeading', 'MeSH heading with qualifiers.'),
    'descriptor': ('MeshHeading', 'IRI', 'MeSH descriptor of the heading.'),
    'qualifier': ('MeshHeading', 'IRI', 'MeSH qualifier of the heading.'),
    'majorQualifier': ('MeshHeading', 'IRI', 'MeSH qualifier marked major topic.'),
    'publicationType': (P, 'IRI', 'MeSH publication type.'),
    'isRetracted': (P, 'xsd:boolean', 'True when PubMed lists a retraction or the Retracted Publication type.'),
    'publisherItemId': (P, 'xsd:string', 'Publisher item identifier (PII).'),
    'nihmsId': (P, 'xsd:string', 'NIH Manuscript Submission identifier.'),
    'fundedBy': (P, 'Grant', 'Grant listed on the publication.'),
    'grantId': ('Grant', 'xsd:string', 'Grant number as listed.'),
    'fundingAgency': ('Grant', 'xsd:string', 'Funding agency as listed.'),
    'fundingCountry': ('Grant', 'xsd:string', 'Funding agency country as listed.'),
    'keyword': (P, 'xsd:string', 'Author or NLM keyword.'),
    'authorship': (P, 'Authorship', 'Authorship role on the publication.'),
    'authorPosition': ('Authorship', 'xsd:integer', '1-based author position.'),
    'author': ('Authorship', 'IRI', 'Person (ORCID IRI when available) or collective.'),
    'affiliation': ('Authorship', 'IRI', 'Organization (affiliation string) for this authorship.'),
    'deviceRelevance': (P, 'xsd:string', 'Detector level: high or candidate (exported scopes only).'),
    'deviceRelevanceScore': (P, 'xsd:decimal', 'Category-capped sum of evidence weights.'),
    'deviceCategory': ('IRI', 'DeviceCategory', 'Device category supported by evidence.'),
    'deviceEvidence': (P, 'DeviceEvidence', 'Strongest stored detection evidence (top 5).'),
    'detectionMethod': ('DeviceEvidence', 'xsd:string', 'mesh-descriptor, mesh-qualifier, lexicon, mesh-entry-term, fda-product-term, fda-brand-name, regulatory-id ...'),
    'evidenceKey': ('IRI', 'xsd:string', 'Identifier of the matched vocabulary item (MeSH UI, lexicon label, FDA phrase, identifier).'),
    'evidenceLocation': ('IRI', 'xsd:string', 'Where the evidence was found: title, abstract, keyword, mesh, mesh-major, databank ...'),
    'evidenceWeight': ('DeviceEvidence', 'xsd:decimal', 'Evidence weight used in scoring.'),
    'meshDescriptor': ('DeviceEvidence', 'IRI', 'MeSH descriptor behind MeSH-based evidence.'),
    'mentionsDisease': (P, 'IRI', 'Normalized PubTator3 disease (MeSH/OMIM IRI). Co-occurrence only.'),
    'mentionsChemical': (P, 'IRI', 'Normalized PubTator3 chemical (MeSH IRI). Co-occurrence only.'),
    'mentionsGene': (P, 'IRI', 'Normalized PubTator3 gene (NCBI Gene IRI).'),
    'mentionsSpecies': (P, 'IRI', 'Normalized PubTator3 species (NCBI Taxonomy IRI).'),
    'mentionsVariant': (P, 'IRI', 'Normalized PubTator3 variant (dbSNP IRI).'),
    'mentionsCellLine': (P, 'IRI', 'Normalized PubTator3 cell line (Cellosaurus IRI).'),
    'mentionsEntity': (P, 'IRI', 'Other normalized PubTator3 entity.'),
    'hasUnnormalizedMention': (P, 'UnnormalizedMention', 'PubTator3 mention without a normalized identifier.'),
    'entityType': ('UnnormalizedMention', 'xsd:string', 'PubTator3 entity type.'),
    'mentionPassage': ('UnnormalizedMention', 'xsd:string', 'Passage type (title/abstract) of the mention.'),
    'mentionsFdaRecord': (P, 'IRI', 'Asserted: the publication cites this FDA record by exact identifier (see FdaIdentifierLink for provenance).'),
    'mentionsProductCode': (P, 'IRI', 'The publication cites this FDA product code (category association).'),
    'publication': ('IRI', P, 'Publication the link/candidate is about.'),
    'fdaRecord': ('IRI', 'IRI', 'Existing FDA graph resource (IRI copied from the FDA catalog).'),
    'matchedIdentifier': ('IRI', 'xsd:string', 'Identifier as normalized (K123456, P123456/S001, DEN123456, H123456, product code).'),
    'identifierScheme': ('IRI', 'xsd:string', '510k, pma, denovo, hde, product-code.'),
    'matchMethod': ('IRI', 'xsd:string', 'exact-identifier, labeled-product-code, pubmed-databank, text-mention, ctgov-reference ...'),
    'regulatoryContext': ('IRI', 'xsd:boolean', 'Regulatory words (FDA, 510(k), PMA, De Novo, HDE) occur near the identifier. Used only on pmx:FdaIdentifierLink. Deliberately has no rdfs:domain (since 2.0.0): a domain would make RDFS reasoners re-type any node carrying it.'),
    'linkStatus': ('IRI', 'xsd:string', 'How the statement was obtained: ' + '; '.join(f'{k} = {v}' for k, v in LINK_STATUSES.items()) + '.'),
    'confidence': ('IRI', 'xsd:string', 'high or medium.'),
    'relatedTrial': (P, 'ClinicalTrial', 'Publication associated with a registered trial (see TrialLink for method).'),
    'trial': ('TrialLink', 'ClinicalTrial', 'Trial of the link (https://clinicaltrials.gov/study/{NCT}). Every TrialLink carries linkStatus asserted and one or more matchMethod values (pubmed-databank, text-mention, ctgov-reference).'),
    'referenceType': ('TrialLink', 'xsd:string', 'ClinicalTrials.gov reference type (RESULT, BACKGROUND, DERIVED).'),
    'overallStatus': ('ClinicalTrial', 'xsd:string', 'Recruitment status.'),
    'studyType': ('ClinicalTrial', 'xsd:string', 'INTERVENTIONAL, OBSERVATIONAL ...'),
    'isFdaRegulatedDevice': ('ClinicalTrial', 'xsd:boolean', 'ClinicalTrials.gov oversight flag: studies a U.S. FDA-regulated device product.'),
    'leadSponsor': ('ClinicalTrial', 'IRI', 'Lead sponsor organization.'),
    'sponsorClass': ('IRI', 'xsd:string', 'INDUSTRY, NIH, OTHER ...'),
    'hasIntervention': ('ClinicalTrial', 'TrialIntervention', 'Intervention of the trial.'),
    'interventionType': ('TrialIntervention', 'xsd:string', 'DEVICE, DRUG, PROCEDURE ...'),
    'condition': ('ClinicalTrial', 'xsd:string', 'Condition as registered.'),
    'interventionFdaRecord': ('TrialIntervention', 'IRI', 'Asserted: exact FDA identifier in the intervention record.'),
    'candidateFdaRecord': ('IRI', 'IRI', 'FDA record proposed by a name match or an identifier without context (not asserted).'),
    'matchedName': ('IRI', 'xsd:string', 'Normalized FDA name that matched.'),
    'manufacturerInAffiliation': ('FdaNameCandidate', 'xsd:boolean', 'The FDA applicant name occurs in an author affiliation.'),
    'inScraperTopic': (P, 'xsd:string', 'pubmed-scraper topic the publication was collected under (e.g. in_vitro).'),
    'scraperRunMode': ('ScraperRun', 'xsd:string', 'full, sample or update (from the run manifest).'),
    'scraperQuery': ('ScraperRun', 'xsd:string', 'PubMed query recorded in the run manifest.'),
    'manifestSha256': ('ScraperRun', 'xsd:string', 'SHA-256 of the run manifest.json the build used.'),
    'baseRun': ('ScraperRun', 'ScraperRun', 'Full run that an update run builds on.'),
    'studyModel': (P, 'StudyModel', 'Machine-extracted: kind of evidence reported (in vitro, in vivo, ex vivo, in silico, clinical).'),
    'evaluatesEndpoint': (P, 'InVitroEndpoint', 'Machine-extracted: in-vitro test endpoint the publication reports (see ExtractionEvidence for matched assay labels).'),
    'citesStandard': (P, 'TestStandard', 'Machine-extracted: test standard cited in title/abstract.'),
    'standardDesignation': ('TestStandard', 'xsd:string', 'Normalized designation, e.g. ISO 10993-5.'),
    'studiesMaterial': (P, 'IRI', 'Machine-extracted: material studied or used (MeSH descriptor IRI when one matches exactly, else a pmx:Material).'),
    'extractionEvidence': (P, 'ExtractionEvidence', 'Evidence node for an extracted concept.'),
    'extractedConcept': ('ExtractionEvidence', 'IRI', 'Concept the evidence supports.'),
    'extractionMethod': ('ExtractionEvidence', 'xsd:string', 'lexicon, pattern, mesh-descriptor, publication-type, pubtator-mesh-d25.'),
    'matchedTerm': ('IRI', 'xsd:string', 'Curated label that matched (assay name, material term, standard). The source text is not stored.'),
    'textMinedRelation': (P, 'TextMinedRelation', 'PubTator3 relation extracted from this publication.'),
    'relationType': ('TextMinedRelation', 'xsd:string', 'PubTator3 relation type (Association, Positive_Correlation, Comparison ...).'),
    'relationSubject': ('TextMinedRelation', 'IRI', 'First normalized entity (role1).'),
    'relationObject': ('TextMinedRelation', 'IRI', 'Second normalized entity (role2).'),
    'relationScore': ('TextMinedRelation', 'xsd:decimal', 'PubTator3 relation confidence score.'),
    'citesMaudeReport': (P, 'IRI', 'Asserted: the publication cites this MAUDE report (IRI from the FDA graph).'),
    'maudeReport': ('MaudeReportMention', 'IRI', 'MAUDE report resource in the FDA graph.'),
    'mentionsIvdTest': (P, 'IRI', 'Asserted: the publication cites the FDA document number of this IVD home-use test record.'),
    'ivdTest': ('IvdTestLink', 'IRI', 'IVD home-use test resource in the FDA graph.'),
    'registryVerified': ('ClinicalTrial', 'xsd:boolean', 'Written only when a ClinicalTrials.gov registry cache was consulted for the build: true = the study is in that cache; false = not in that cache (not proof that the study is unregistered).'),
    'usesModelSystem': (P, 'ModelSystemType', 'Machine-extracted: experimental system used (see ExtractionEvidence for the matched term).'),
    'studiesDeviceType': (P, 'DeviceType', 'Machine-extracted (title/abstract/keyword rules): kind of medical device / component / diagnostic product that appears to be a subject of the study.'),
    'usesMethod': (P, 'AssayMethod', 'Machine-extracted: measurement or computational method used.'),
    'candidateLevel': ('IRI', 'xsd:string', 'strong or weak (candidate links only; see matchSignal).'),
    'matchSignal': ('IRI', 'xsd:string', 'Independent signal supporting a candidate link (term, device-type agreement, brand, manufacturer, specificity ...).'),
    'mentionsMaudeDevice': (P, 'IRI', 'DEPRECATED in 2.0.0 and no longer written: implied the publication mentions a MAUDE device. Use pmx:MaudeDeviceMatch nodes.'),
    'maudeDevice': ('MaudeDeviceMatch', 'IRI', 'MAUDE device resource (http://medicaldevice.com/resource/device/...) of a derived match.'),
    'viaFdaRecord': ('MaudeDeviceMatch', 'IRI', 'FDA record (cited by the publication through an asserted pmx:FdaIdentifierLink) from which the MAUDE device match was derived.'),
    'citesFdaDocument': (P, 'IRI', 'The publication reference list cites an FDA document for this FDA record (see pmx:FdaReferenceCitation). Cited, not studied; not a device link. Only when reference citations are enabled.'),
    'machineExtractedFinding': ('IRI', 'IRI', 'Super-property of every rule-based extraction edge (studyModel, usesModelSystem, studiesDeviceType, usesMethod, evaluatesEndpoint, studiesMaterial, citesStandard): machine-extracted, not curated; provenance on the matching pmx:ExtractionEvidence node. No domain or range by design.'),
    'softwareVersion': ('IRI', 'xsd:string', 'Version of the rule set (prov:SoftwareAgent) that produced a machine-extracted finding or a derived match.'),
    'candidateMaudeDevice': ('MaudeDeviceCandidate', 'IRI', 'MAUDE device resource proposed by a brand-name match (candidate).'),
    'candidateProductCode': ('ProductCodeCandidate', 'IRI', 'Canonical FDA product-code IRI proposed by a product-classification name match (candidate).'),
    'candidateAnalyte': ('AnalyteCandidate', 'IRI', 'CLIA-waived analyte resource in the FDA graph (candidate).'),
    'candidateBiomarker': ('BiomarkerCandidate', 'IRI', 'NCBI Gene IRI of the candidate biomarker.'),
}
CORRECTIONS = ['retractedIn', 'retractionOf', 'erratumIn', 'erratumFor', 'expressionOfConcernIn', 'expressionOfConcernFor', 'updatedIn',
               'updateOf', 'commentedIn', 'commentOn', 'republishedIn', 'republishedFrom', 'reprintIn', 'reprintOf',
               'partiallyRetractedIn', 'partialRetractionOf']


def label(name):
    import re
    return re.sub(r'(?<!^)(?=[A-Z])', ' ', name).lower() if name[0].islower() else re.sub(r'(?<!^)(?=[A-Z])', ' ', name)


def main():
    import sys
    sys.path.insert(0, str(ROOT / 'src'))
    from mdkg.meshvocab import RULES
    from mdkg.scraperkg.invitro import ENDPOINTS, METHODS, STUDY_MODELS
    from mdkg.scraperkg.taxonomy import DEVICE_TYPES, MODEL_TYPES
    cats = sorted({c for _, c, _ in RULES} | {'clinical_trial_device', 'regulatory_safety', 'fda-brand'})
    lines = ['@prefix pmx: <http://medicaldevice.com/ontology/pubmed/> .', '@prefix ex: <http://medicaldevice.com/ontology/> .',
             '@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .', '@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .',
             '@prefix owl: <http://www.w3.org/2002/07/owl#> .', '@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .',
             '@prefix dcterms: <http://purl.org/dc/terms/> .', '@prefix prov: <http://www.w3.org/ns/prov#> .', '',
             '<http://medicaldevice.com/ontology/pubmed/> a owl:Ontology ;',
             '    rdfs:label "PubMed extension of the Medical Device Knowledge Graph ontology" ;',
             '    rdfs:comment "Publication, trial, evidence and link terms used by the mdkg PubMed pipeline. FDA entities keep their ex: IRIs; this vocabulary only adds literature-side terms. Reused external vocabularies: dcterms, bibo, foaf, prov, cito, org." ;',
             '    owl:versionInfo "2.0.0" ;',
             '    owl:versionIRI <http://medicaldevice.com/ontology/pubmed/2.0.0> ;',
             '    owl:priorVersion <http://medicaldevice.com/ontology/pubmed/1.2.0> ;',
             '    dcterms:modified "2026-10-25"^^xsd:date ;',
             '    rdfs:seeAlso "MIGRATION_PMX_2.md" .', '']
    for c, comment in CLASSES.items():
        lines.append(f'pmx:{c} a rdfs:Class, owl:Class ; rdfs:label "{label(c)}" ; rdfs:comment "{comment}"'
                     + (f' ; rdfs:subClassOf pmx:{SUBCLASS[c]}' if c in SUBCLASS else '') + ' .')
    lines.append('')
    lines.append('[] a owl:AllDisjointClasses ; owl:members ( ' + ' '.join(f'pmx:{c}' for c in DISJOINT) + ' ) .')
    for old, new in DEPRECATED.items():
        lines.append(f'pmx:{old} owl:deprecated true ; dcterms:isReplacedBy pmx:{new} .')
    lines.append('')
    for p, (dom, rng, comment) in PROPS.items():
        kind = 'owl:DatatypeProperty' if rng.startswith('xsd:') else 'owl:ObjectProperty'
        parts = [f'pmx:{p} a rdf:Property, {kind}', f'rdfs:label "{label(p)}"', f'rdfs:comment "{comment}"']
        if p in MACHINE_EXTRACTED:
            parts.append('rdfs:subPropertyOf pmx:machineExtractedFinding')
        if dom != 'IRI':
            parts.append(f'rdfs:domain pmx:{dom}')
        if rng.startswith('xsd:'):
            parts.append(f'rdfs:range {rng}')
        elif rng != 'IRI':
            parts.append(f'rdfs:range pmx:{rng}')
        lines.append(' ; '.join(parts) + ' .')
    for p in CORRECTIONS:
        lines.append(f'pmx:{p} a rdf:Property, owl:ObjectProperty ; rdfs:label "{label(p)}" ; rdfs:comment "PubMed CommentsCorrections relation." ; '
                     'rdfs:domain pmx:Publication ; rdfs:range pmx:Publication .')
    lines.append('')
    for c in cats:
        lines.append(f'<http://medicaldevice.com/ontology/pubmed/category/{c}> a pmx:DeviceCategory ; rdfs:label "{c.replace("_", " ")}" .')
    for ep, (lbl, _) in ENDPOINTS.items():
        lines.append(f'<http://medicaldevice.com/ontology/pubmed/endpoint/{ep}> a pmx:InVitroEndpoint ; rdfs:label "{lbl}" .')
    for model in [m for m, _ in STUDY_MODELS] + ['clinical']:
        lines.append(f'<http://medicaldevice.com/ontology/pubmed/study-model/{model}> a pmx:StudyModel ; rdfs:label "{model.replace("_", " ")}" .')
    for mt, comment in MODEL_TYPES.items():
        lines.append(f'<http://medicaldevice.com/ontology/pubmed/model-type/{mt}> a pmx:ModelSystemType ; rdfs:label "{mt.replace("_", " ")}" ; rdfs:comment "{comment}" .')
    for dt, comment in DEVICE_TYPES.items():
        lines.append(f'<http://medicaldevice.com/ontology/pubmed/device-type/{dt}> a pmx:DeviceType ; rdfs:label "{dt.replace("_", " ")}" ; rdfs:comment "{comment}" .')
    for mth in METHODS:
        lines.append(f'<http://medicaldevice.com/ontology/pubmed/method/{mth}> a pmx:AssayMethod ; rdfs:label "{mth.replace("_", " ")}" .')
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text('\n'.join(lines) + '\n')
    print(OUT, len(CLASSES), 'classes', len(PROPS) + len(CORRECTIONS), 'properties', len(cats), 'categories')


if __name__ == '__main__':
    main()
