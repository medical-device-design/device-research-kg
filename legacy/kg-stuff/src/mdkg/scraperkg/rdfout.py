"""RDF for scraper-sourced publications: deterministic, bucketed N-Triples so weekly updates are exact diffs.

Files (rdf/current/):
  publications-bNN.nt.gz   non-candidate content of publications whose PMID % buckets == NN: metadata, MeSH, machine-extracted
                           findings + evidence, PubTator3 entities/relations (text-mined), asserted FDA/IVD/MAUDE-report links,
                           product-code categories, derived MAUDE device matches, trial links, and (only when enabled) FDA
                           reference citations. Every link node says how it was obtained (pmx:linkStatus).
  candidates-bNN.nt.gz     candidate-status nodes only (FDA brand names / product-classification names, identifiers without
                           context, CLIA analytes, biomarker-context genes)
  provenance.nt.gz         scraper runs, FDA catalog identities
Each file is one named graph (urn:mdkg:scraper:<topic>:<file stem>), so an update replaces whole graphs and shared
nodes (MeSH, organizations) never get deleted from another bucket. Lines are sorted, so two builds of the same
input are byte-identical and a delta is a set difference of lines.
Same vocabulary as mdkg.rdf (pmx: ontology); no abstracts or other text bodies.
"""
import gzip
import hashlib
from pathlib import Path

from ..detect import DETECTOR_VERSION
from ..rdf import (BIBO, CITED, CT, DCT, DERIVED, FOAF, MESH, PMX, PROV, PT_RELATIONS, PUB, RDF, RDFS, XSD, CORRECTION_PRED, agent_iri, agent_lines,
                   h, iri, lit, machine_extracted, safe)
from . import invitro
from .trials import CT as CT_STUDY, ncts_of

A, LBL = iri(RDF + 'type'), iri(RDFS + 'label')
ORG = 'http://www.w3.org/ns/org#'
CITO = 'http://purl.org/spar/cito/cites'


def P(local):
    return iri(PMX + local)


DETECTOR = agent_iri('device-detector', DETECTOR_VERSION)
EXTRACTOR = agent_iri('invitro-extractor', invitro.EXTRACTOR_VERSION)   # also identifier resolution and the MAUDE device matcher


def pub_iri(pmid):
    return iri(f'{PUB}{pmid}/')


def run_iri(topic, run):
    return P(f'scraper-run/{safe(topic)}/{safe(run)}')


def catalog_iri(identity):
    return P('fda-catalog/' + safe(identity))


def graph_name(topic, stem):
    return f'urn:mdkg:scraper:{safe(topic)}:{stem}'


def _date(meta):
    if meta.get('pub_date') and meta.get('pub_month'):
        return lit(meta['pub_date'], 'date')
    if meta.get('pub_year'):
        return lit(f"{int(meta['pub_year']):04d}", 'gYear')
    return None


def publication(p, topic, catalog_id, extra_id, trials=None, ref_citations=False):
    """Return (main-graph triples, candidate triples) for one payload. `trials`: optional trials.Trials registry cache;
    `ref_citations`: export FDA identifiers found in reference-list citations (pmx:FdaReferenceCitation; off by default)."""
    out, cand = [], []
    t = lambda s, pr, o: out.append(f'{s} {pr} {o} .')  # noqa: E731
    c = lambda s, pr, o: cand.append(f'{s} {pr} {o} .')  # noqa: E731
    pmid, meta = p['pmid'], p['meta']
    s = pub_iri(pmid)
    t(s, A, P('Publication'))
    t(s, iri(BIBO + 'pmid'), lit(pmid))
    t(s, P('inScraperTopic'), lit(topic))
    t(s, iri(PROV + 'wasDerivedFrom'), run_iri(topic, p['run']))
    if meta.get('title'):
        t(s, iri(DCT + 'title'), lit(meta['title']))
    if meta.get('doi'):
        t(s, iri(BIBO + 'doi'), lit(meta['doi']))
    if meta.get('pmcid'):
        t(s, P('pmcid'), lit(meta['pmcid']))
    if meta.get('nlm_unique_id'):
        j = iri('https://www.ncbi.nlm.nih.gov/nlmcatalog/' + safe(meta['nlm_unique_id']))
        t(s, iri(DCT + 'isPartOf'), j)
        if meta.get('journal'):
            t(j, A, iri(BIBO + 'Journal'))
            t(j, iri(DCT + 'title'), lit(meta['journal']))
        if meta.get('issn_linking'):
            t(j, iri(BIBO + 'issn'), lit(meta['issn_linking']))
    d = _date(meta)
    if d:
        t(s, iri(DCT + 'issued'), d)
    for lg in meta.get('languages') or []:
        t(s, iri(DCT + 'language'), lit(lg))
    for key, pred in (('pub_status', 'publicationStatus'), ('citation_status', 'citationStatus')):
        if meta.get(key):
            t(s, P(pred), lit(meta[key]))
    if meta.get('volume'):
        t(s, iri(BIBO + 'volume'), lit(meta['volume']))
    if meta.get('pages'):
        t(s, iri(BIBO + 'pages'), lit(meta['pages']))
    for ui, major, q_uis, q_major in p['mesh']:
        dsc = iri(MESH + ui)
        t(s, iri(DCT + 'subject'), dsc)
        if major:
            t(s, P('majorTopic'), dsc)
        if q_uis:
            hd = P(f'heading/{pmid}-{ui}')
            t(s, P('meshHeading'), hd)
            t(hd, A, P('MeshHeading'))
            t(hd, P('descriptor'), dsc)
            for q, qm in zip(q_uis, q_major or []):
                if q:
                    t(hd, P('qualifier'), iri(MESH + q))
                    if qm:
                        t(hd, P('majorQualifier'), iri(MESH + q))
    for ui in p['pubtypes']:
        t(s, P('publicationType'), iri(MESH + ui))
        if ui == 'D016441':
            t(s, P('isRetracted'), lit('true', 'boolean'))
    for scheme, value in p['ids']:
        t(s, P('publisherItemId' if scheme == 'pii' else 'nihmsId'), lit(value))
    for gid, agency, country in p['grants']:
        g = P('grant/' + h(agency, gid, country))
        t(s, P('fundedBy'), g)
        t(g, A, P('Grant'))
        if gid:
            t(g, P('grantId'), lit(gid))
        if agency:
            t(g, P('fundingAgency'), lit(agency))
        if country:
            t(g, P('fundingCountry'), lit(country))
    for kw in p['keywords']:
        t(s, P('keyword'), lit(kw))
    for reftype, ref in p['corrections']:
        pred = CORRECTION_PRED.get(reftype)
        if pred and ref:
            t(s, P(pred), pub_iri(ref))
        if reftype == 'RetractionIn':
            t(s, P('isRetracted'), lit('true', 'boolean'))
    for ref in p['refs']:
        t(s, iri(CITO), pub_iri(ref))
    for pos, last, fore, coll, orcid, affs in p['authors']:
        person = iri('https://orcid.org/' + orcid) if orcid else P(f'person/{pmid}-{pos}')
        au = P(f'authorship/{pmid}-{pos}')
        t(s, iri(DCT + 'creator'), person)
        t(s, P('authorship'), au)
        t(au, A, P('Authorship'))
        t(au, P('authorPosition'), lit(pos, 'integer'))
        t(au, P('author'), person)
        t(person, A, iri(FOAF + ('Organization' if coll and not last else 'Person')))
        if last:
            t(person, iri(FOAF + 'familyName'), lit(last))
        if fore:
            t(person, iri(FOAF + 'givenName'), lit(fore))
        if coll:
            t(person, iri(FOAF + 'name'), lit(coll))
        for aff in affs or []:
            key = ' '.join(aff.lower().split())
            org = P('organization/' + h(key))
            t(au, P('affiliation'), org)
            t(person, iri(ORG + 'memberOf'), org)
            t(org, A, iri(FOAF + 'Organization'))
            t(org, LBL, lit(aff))
    dev = p['device']
    t(s, P('deviceRelevance'), lit(dev['level']))
    t(s, P('deviceRelevanceScore'), lit(f"{dev['score']:.3f}", 'decimal'))
    for cat in dev['categories']:
        t(s, P('deviceCategory'), P('category/' + safe(cat)))
    for i, (method, key, label, category, location, weight) in enumerate([e for e in dev['evidence'] if e[5] > 0][:5]):
        e = P(f'evidence/{pmid}-{i}')
        t(s, P('deviceEvidence'), e)
        t(e, A, P('DeviceMention' if method in ('lexicon', 'mesh-entry-term', 'fda-product-term', 'fda-brand-name') else 'DeviceEvidence'))
        t(e, P('detectionMethod'), lit(method))
        t(e, P('evidenceKey'), lit(key))
        if label:
            t(e, LBL, lit(label))
        t(e, P('evidenceLocation'), lit(location))
        t(e, P('evidenceWeight'), lit(f'{weight:.3f}', 'decimal'))
        machine_extracted(t, e, DETECTOR)
        if method.startswith('mesh') and key.split('/')[0][:1] == 'D' and key.split('/')[0][1:].isdigit():
            t(e, P('meshDescriptor'), iri(MESH + key.split('/')[0]))
        if category and not category.startswith('fda') and category != 'context':
            t(e, P('deviceCategory'), P('category/' + safe(category)))
    # in-vitro extraction: direct edge + one evidence node per (publication, concept)
    inv = p['invitro']

    def evidence(concept, kind, terms, location, method):
        e = P(f'extraction/{pmid}-{h(kind, concept)}')
        t(s, P('extractionEvidence'), e)
        t(e, A, P('ExtractionEvidence'))
        t(e, P('extractedConcept'), concept)
        t(e, P('extractionMethod'), lit(method))
        t(e, P('evidenceLocation'), lit(location))
        for term in sorted(terms):
            t(e, P('matchedTerm'), lit(term))
        machine_extracted(t, e, EXTRACTOR)

    models = {}
    for m in inv['study_models']:
        models.setdefault(m['model'], m)
    for model, m in sorted(models.items()):
        concept = P('study-model/' + model)
        t(s, P('studyModel'), concept)
        evidence(concept, 'model', [], m['location'], m['method'])
    for mt in sorted({m['model_type'] for m in inv.get('model_types', [])}):
        row = next(m for m in inv['model_types'] if m['model_type'] == mt)
        concept = P('model-type/' + mt)
        t(s, P('usesModelSystem'), concept)
        evidence(concept, 'model-type', [row['term']] if row['method'] == 'lexicon' else [], row['location'], row['method'])
    for dt in sorted({d['device_type'] for d in inv.get('device_types', [])}):
        rows = [d for d in inv['device_types'] if d['device_type'] == dt]
        concept = P('device-type/' + dt)
        t(s, P('studiesDeviceType'), concept)
        evidence(concept, 'device-type', {r['term'] for r in rows}, rows[0]['location'], rows[0]['method'])
    for mth in sorted({m['method'] for m in inv.get('methods', [])}):
        concept = P('method/' + mth)
        t(s, P('usesMethod'), concept)
        evidence(concept, 'method', [], next(m['location'] for m in inv['methods'] if m['method'] == mth), 'lexicon')
    eps = {}
    for e in inv['endpoints']:
        eps.setdefault(e['endpoint'], []).append(e)
    for ep, rows in sorted(eps.items()):
        concept = P('endpoint/' + ep)
        t(s, P('evaluatesEndpoint'), concept)
        evidence(concept, 'endpoint', {r['term'] for r in rows}, rows[0]['location'], 'lexicon')
    for st in inv['standards']:
        concept = P('standard/' + invitro.slug(st['standard']))
        t(s, P('citesStandard'), concept)
        t(concept, A, P('TestStandard'))
        t(concept, LBL, lit(st['standard']))
        t(concept, P('standardDesignation'), lit(st['standard']))
        evidence(concept, 'standard', [st['standard']], st['location'], 'pattern')
    for m in inv['materials']:
        if m.get('mesh_ui'):
            concept = iri(MESH + m['mesh_ui'])
        else:
            concept = P('material/' + invitro.slug(m['material']))
            t(concept, A, P('Material'))
            t(concept, LBL, lit(m['material']))
        t(s, P('studiesMaterial'), concept)
        evidence(concept, 'material', [m['material']], m['location'], m['method'])
    # PubTator3 (normalized only; unnormalized mentions keep their own identity)
    pt = p['pubtator']
    for etype, ent in pt['entities']:
        t(s, P(PT_RELATIONS.get(etype, 'mentionsEntity')), iri(ent))
    for mid, etype, passage in pt['unnormalized']:
        m = P('mention/' + safe(mid))
        t(s, P('hasUnnormalizedMention'), m)
        t(m, A, P('UnnormalizedMention'))
        t(m, P('entityType'), lit(etype or 'unknown'))
        t(m, P('mentionPassage'), lit(passage or 'unknown'))
    for rtype, score, t1, i1, t2, i2 in pt['relations']:
        r = P('relation/' + h(pmid, rtype, i1, i2))
        t(s, P('textMinedRelation'), r)
        t(r, A, P('TextMinedRelation'))
        t(r, P('publication'), s)
        t(r, P('relationType'), lit(rtype))
        t(r, P('relationSubject'), iri(i1))
        t(r, P('relationObject'), iri(i2))
        if score is not None:
            t(r, P('relationScore'), lit(f'{score:.4f}', 'decimal'))
        t(r, P('linkStatus'), lit('text-mined'))
        t(r, iri(PROV + 'wasAttributedTo'), iri('https://www.ncbi.nlm.nih.gov/research/pubtator3/'))
    # ClinicalTrials.gov: every exact NCT identifier (PubMed DataBank or title/abstract/keyword) -> canonical study IRI
    for nct, method, loc in ncts_of(p):
        tr = iri(CT_STUDY + nct)
        t(s, P('relatedTrial'), tr)
        node = P('triallink/' + safe(f'{pmid}-{nct}'))
        t(node, A, P('TrialLink'))
        t(node, P('publication'), s)
        t(node, P('trial'), tr)
        t(node, P('matchMethod'), lit(method))
        t(node, P('evidenceLocation'), lit(loc))
        t(node, P('linkStatus'), lit('asserted'))
        t(tr, A, P('ClinicalTrial'))
        t(tr, iri(DCT + 'identifier'), lit(nct))
        st = trials.studies.get(nct) if trials is not None else None
        if trials is not None and trials.identity != 'none':      # a registry cache was consulted: true/false
            t(tr, P('registryVerified'), lit('true' if st else 'false', 'boolean'))
        if st:
            if st.get('title'):
                t(tr, iri(DCT + 'title'), lit(st['title']))
            if st.get('status'):
                t(tr, P('overallStatus'), lit(st['status']))
            if st.get('study_type'):
                t(tr, P('studyType'), lit(st['study_type']))
            if st.get('is_fda_regulated_device') is not None:
                t(tr, P('isFdaRegulatedDevice'), lit('true' if st['is_fda_regulated_device'] else 'false', 'boolean'))
            for iv in trials.interventions.get(nct, []):
                ivn = P(f"intervention/{nct}-{iv['idx']}")
                t(tr, P('hasIntervention'), ivn)
                t(ivn, A, P('DeviceIntervention' if iv['type'] == 'DEVICE' else 'TrialIntervention'))
                t(ivn, P('interventionType'), lit(iv['type'] or 'UNKNOWN'))
                if iv.get('name'):
                    t(ivn, LBL, lit(iv['name']))
    # FDA links (asserted + category), IVD tests, MAUDE reports
    for lk in p['fda_links']:
        if lk['status'] == 'reference-citation' and ref_citations:
            f = iri(lk['fda_iri'])
            ident = lk['value'] + ('/' + lk['supplement'] if lk['supplement'] else '')
            t(s, P('citesFdaDocument'), f)
            node = P('refcitation/' + h(pmid, lk['scheme'], ident, lk['fda_iri']))
            t(node, A, P('FdaReferenceCitation'))
            t(node, P('publication'), s)
            t(node, P('fdaRecord'), f)
            t(node, P('matchedIdentifier'), lit(ident))
            t(node, P('identifierScheme'), lit(lk['scheme']))
            t(node, P('matchMethod'), lit(lk['method']))
            t(node, P('evidenceLocation'), lit(lk['location']))
            t(node, P('linkStatus'), lit(CITED))
            t(node, iri(PROV + 'wasDerivedFrom'), catalog_iri(catalog_id))
            t(node, iri(PROV + 'wasAttributedTo'), EXTRACTOR)
            continue
        if lk['status'] not in ('asserted', 'category'):
            continue
        f = iri(lk['fda_iri'])
        t(s, P('mentionsFdaRecord' if lk['status'] == 'asserted' else 'mentionsProductCode'), f)
        node = P('fdalink/' + h(pmid, lk['scheme'], lk['value'], lk['supplement'], lk['fda_iri']))
        t(node, A, P('FdaIdentifierLink' if lk['status'] == 'asserted' else 'ProductCodeMention'))
        t(node, P('publication'), s)
        t(node, P('fdaRecord'), f)
        t(node, P('matchedIdentifier'), lit(lk['value'] + ('/' + lk['supplement'] if lk['supplement'] else '')))
        t(node, P('identifierScheme'), lit(lk['scheme']))
        t(node, P('matchMethod'), lit(lk['method']))
        t(node, P('evidenceLocation'), lit(lk['location']))
        if lk['status'] == 'asserted':
            t(node, P('regulatoryContext'), lit('true' if lk['context'] else 'false', 'boolean'))
        t(node, P('linkStatus'), lit(lk['status']))
        t(node, P('confidence'), lit(lk['confidence']))
        t(node, iri(PROV + 'wasDerivedFrom'), catalog_iri(catalog_id))
    for lk in p['ivd_links']:
        if lk['status'] != 'asserted':
            continue
        f = iri(lk['iri'])
        t(s, P('mentionsIvdTest'), f)
        node = P('ivdlink/' + h(pmid, lk['document'], lk['iri']))
        t(node, A, P('IvdTestLink'))
        t(node, P('publication'), s)
        t(node, P('ivdTest'), f)
        t(node, P('matchedIdentifier'), lit(lk['document']))
        t(node, P('matchMethod'), lit('exact-identifier'))
        t(node, P('evidenceLocation'), lit(lk['location']))
        t(node, P('linkStatus'), lit('asserted'))
        t(node, iri(PROV + 'wasDerivedFrom'), catalog_iri('extra-' + extra_id))
    for mm in p['maude']:
        if mm['status'] != 'asserted':
            continue
        f = iri(mm['iri'])
        t(s, P('citesMaudeReport'), f)
        node = P('maudelink/' + h(pmid, mm['report_number']))
        t(node, A, P('MaudeReportMention'))
        t(node, P('publication'), s)
        t(node, P('maudeReport'), f)
        t(node, P('matchedIdentifier'), lit(mm['report_number']))
        t(node, P('matchMethod'), lit('exact-identifier'))
        t(node, P('evidenceLocation'), lit(mm['location']))
        t(node, P('linkStatus'), lit('asserted'))
        t(node, iri(PROV + 'wasDerivedFrom'), catalog_iri('extra-' + extra_id))
    for md in p.get('maude_devices', []):
        if md['level'] == 'verified':
            # derived match: no direct publication -> MAUDE device edge (the paper cites an FDA record, not a MAUDE device)
            node = P('maudedevicematch/' + h(pmid, md['iri'], md['via']))
            t(node, A, P('MaudeDeviceMatch'))
            t(node, P('publication'), s)
            t(node, P('viaFdaRecord'), iri(md['fda_iri']))
            t(node, P('maudeDevice'), iri(md['iri']))
            t(node, P('matchedIdentifier'), lit(md['via']))
            for sg in md['signals']:
                t(node, P('matchSignal'), lit(sg))
            t(node, P('linkStatus'), lit(DERIVED))
            t(node, iri(PROV + 'wasDerivedFrom'), catalog_iri('extra-' + extra_id))
            t(node, iri(PROV + 'wasAttributedTo'), EXTRACTOR)
        elif md['level'] == 'strong':
            node = P('maudedevicecandidate/' + h(pmid, md['iri']))
            c(node, A, P('MaudeDeviceCandidate'))
            c(node, P('publication'), s)
            c(node, P('candidateMaudeDevice'), iri(md['iri']))
            c(node, P('matchedName'), lit(md['via']))
            c(node, P('candidateLevel'), lit(md['level']))
            for sg in md['signals']:
                c(node, P('matchSignal'), lit(sg))
            c(node, P('linkStatus'), lit('candidate'))
    # candidates (separate named graph; review required, never asserted)
    for lk in p['fda_links']:
        if lk['status'] == 'candidate':
            node = P('fdacandidate/' + h(pmid, lk['scheme'], lk['value'], lk['supplement'], lk['fda_iri']))
            c(node, A, P('FdaIdentifierCandidate'))
            c(node, P('publication'), s)
            c(node, P('candidateFdaRecord'), iri(lk['fda_iri']))
            c(node, P('matchedIdentifier'), lit(lk['value'] + ('/' + lk['supplement'] if lk['supplement'] else '')))
            c(node, P('matchMethod'), lit('exact-identifier-without-context'))
            c(node, P('linkStatus'), lit('candidate'))
    for n in p['name_candidates']:
        node = P('namecandidate/' + h(pmid, n['alias'], n['fda_iri']))
        c(node, A, P('FdaNameCandidate'))
        c(node, P('publication'), s)
        c(node, P('candidateFdaRecord'), iri(n['fda_iri']))
        c(node, P('matchedName'), lit(n['alias']))
        c(node, P('evidenceLocation'), lit(n['location']))
        c(node, P('manufacturerInAffiliation'), lit('true' if n['manufacturer_in_affiliation'] else 'false', 'boolean'))
        c(node, P('linkStatus'), lit('candidate'))
    for pc in p.get('product_code_candidates', []):
        if pc.get('level', 'weak') not in ('strong', 'weak'):
            continue        # stated codes are already category links in the main graph; rejected ones are never exported
        node = P('productcodecandidate/' + h(pmid, pc['code']))
        c(node, A, P('ProductCodeCandidate'))
        c(node, P('publication'), s)
        c(node, P('candidateProductCode'), iri(pc['fda_iri']))
        c(node, P('matchedName'), lit(pc['matched']))
        c(node, P('evidenceLocation'), lit(pc['location']))
        c(node, P('linkStatus'), lit('candidate'))
        c(node, P('candidateLevel'), lit(pc.get('level', 'weak')))
        for sg in pc.get('signals', []):
            c(node, P('matchSignal'), lit(sg))
    for a in p['analyte_candidates']:
        node = P('analytecandidate/' + h(pmid, a['iri']))
        c(node, A, P('AnalyteCandidate'))
        c(node, P('publication'), s)
        c(node, P('candidateAnalyte'), iri(a['iri']))
        c(node, P('evidenceLocation'), lit(a['location']))
        c(node, P('linkStatus'), lit('candidate'))
    for gene, passage in pt['biomarkers']:
        node = P('biomarkercandidate/' + h(pmid, gene))
        c(node, A, P('BiomarkerCandidate'))
        c(node, P('publication'), s)
        c(node, P('candidateBiomarker'), iri(gene))
        c(node, P('evidenceLocation'), lit(passage))
        c(node, P('linkStatus'), lit('candidate'))
    return out, cand


def provenance(topic, runs, catalog_id, extra_id):
    out = []
    t = lambda s, pr, o: out.append(f'{s} {pr} {o} .')  # noqa: E731
    for r in runs:
        node = run_iri(topic, r['run'])
        t(node, A, P('ScraperRun'))
        t(node, A, iri(PROV + 'Entity'))
        t(node, LBL, lit(f"pubmed-scraper {topic} run {r['run']}"))
        t(node, P('scraperRunMode'), lit(r['mode']))
        if r.get('query'):
            t(node, P('scraperQuery'), lit(r['query']))
        t(node, P('manifestSha256'), lit(r['manifest_sha256']))
        if r.get('base_run'):
            t(node, P('baseRun'), run_iri(topic, r['base_run']))
        if r.get('started_at'):
            t(node, iri(PROV + 'generatedAtTime'), lit(r['started_at'], 'dateTime'))
    for ident, label in ((catalog_id, 'FDA MDKG catalog (records, product codes, dictionary)'), ('extra-' + extra_id, 'FDA MDKG MAUDE / IVD / CLIA projection')):
        node = catalog_iri(ident)
        t(node, A, iri(PROV + 'Entity'))
        t(node, LBL, lit(f'{label} {ident}'))
    out += agent_lines('device-detector', DETECTOR_VERSION, 'mdkg rule-based device detector')
    out += agent_lines('invitro-extractor', invitro.EXTRACTOR_VERSION, 'mdkg rule-based in-vitro extractor, FDA identifier resolver and MAUDE device matcher')
    return out


def write_sorted(path, lines):
    """Write unique sorted N-Triples lines (gzip, mtime 0 so identical content gives identical bytes). Returns sha256."""
    body = ('\n'.join(sorted(set(lines))) + '\n').encode('utf-8') if lines else b''
    tmp = Path(str(path) + '.tmp')
    with open(tmp, 'wb') as raw:
        with gzip.GzipFile(fileobj=raw, mode='wb', compresslevel=6, mtime=0, filename='') as f:
            f.write(body)
    tmp.replace(path)
    return hashlib.sha256(body).hexdigest(), body.count(b'\n')


def read_lines(path):
    if not Path(path).exists():
        return set()
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        return {line.rstrip('\n') for line in f if line.strip()}


__all__ = ['publication', 'provenance', 'write_sorted', 'read_lines', 'graph_name', 'pub_iri', 'CT', 'XSD']
