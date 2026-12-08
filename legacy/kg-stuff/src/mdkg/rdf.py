"""Compact RDF export (gzipped N-Triples partitions) + validation + GraphDB import artifacts.

IRIs
  publication  https://pubmed.ncbi.nlm.nih.gov/{pmid}/          (canonical PubMed URL)
  trial        https://clinicaltrials.gov/study/{NCT}
  MeSH         http://id.nlm.nih.gov/mesh/{UI}
  person       https://orcid.org/{ORCID} when available, else pmx:person/{pmid}-{position}
  FDA          IRIs copied from the FDA catalog (never minted here)
  extension    http://medicaldevice.com/ontology/pubmed/  (prefix pmx:, declared in ontology/pmx.ttl)
Never exported: abstracts, full text, raw XML field dumps, PubTator mention strings.
"""
import gzip
import hashlib
import json
import re
import shutil
from pathlib import Path

from .config import RESOURCES
from .util import atomic_json, log, now

PMX = 'http://medicaldevice.com/ontology/pubmed/'
EX = 'http://medicaldevice.com/ontology/'
RDF = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#'
RDFS = 'http://www.w3.org/2000/01/rdf-schema#'
XSD = 'http://www.w3.org/2001/XMLSchema#'
DCT = 'http://purl.org/dc/terms/'
BIBO = 'http://purl.org/ontology/bibo/'
FOAF = 'http://xmlns.com/foaf/0.1/'
PROV = 'http://www.w3.org/ns/prov#'
MESH = 'http://id.nlm.nih.gov/mesh/'
PUB = 'https://pubmed.ncbi.nlm.nih.gov/'
CT = 'https://clinicaltrials.gov/study/'
ONTOLOGY = RESOURCES / 'ontology' / 'pmx.ttl'
CORRECTION_PRED = {'RetractionIn': 'retractedIn', 'RetractionOf': 'retractionOf', 'ErratumIn': 'erratumIn', 'ErratumFor': 'erratumFor',
                   'ExpressionOfConcernIn': 'expressionOfConcernIn', 'ExpressionOfConcernFor': 'expressionOfConcernFor',
                   'UpdateIn': 'updatedIn', 'UpdateOf': 'updateOf', 'CommentIn': 'commentedIn', 'CommentOn': 'commentOn',
                   'RepublishedIn': 'republishedIn', 'RepublishedFrom': 'republishedFrom', 'ReprintIn': 'reprintIn',
                   'ReprintOf': 'reprintOf', 'PartialRetractionIn': 'partiallyRetractedIn', 'PartialRetractionOf': 'partialRetractionOf'}
PT_RELATIONS = {'Disease': 'mentionsDisease', 'Chemical': 'mentionsChemical', 'Gene': 'mentionsGene', 'Species': 'mentionsSpecies',
                'Variant': 'mentionsVariant', 'CellLine': 'mentionsCellLine', 'Mutation': 'mentionsVariant', 'SNP': 'mentionsVariant',
                'DNAMutation': 'mentionsVariant', 'ProteinMutation': 'mentionsVariant'}
_ESC = {'\\': '\\\\', '"': '\\"', '\n': '\\n', '\r': '\\r', '\t': '\\t'}
STREAM_BATCH = 20000
_CTRL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')


def iri(u):
    return '<' + u + '>'


def lit(v, dt=None, lang=None):
    s = _CTRL.sub(' ', str(v))
    s = ''.join(_ESC.get(c, c) for c in s)
    if dt:
        return f'"{s}"^^<{XSD}{dt}>'
    return f'"{s}"@{lang}' if lang else f'"{s}"'


def h(*parts):
    return hashlib.sha1('|'.join(str(p) for p in parts).encode()).hexdigest()[:16]


def safe(s):
    return re.sub(r'[^A-Za-z0-9._~-]', '_', str(s))


# link statuses (pmx:linkStatus values; definitions in the ontology, scripts/build_pmx_ontology.py LINK_STATUSES)
MACHINE, DERIVED, CITED = 'machine-extracted', 'derived', 'cited-in-references'


def agent_iri(name, version):
    """prov:SoftwareAgent for a rule set at one version (device detector, in-vitro extractor / MAUDE matcher)."""
    return iri(f'{PMX}agent/{safe(name)}/{safe(version)}')


def agent_lines(name, version, label):
    a = agent_iri(name, version)
    return [f'{a} <{RDF}type> <{PROV}SoftwareAgent> .', f'{a} <{RDFS}label> {lit(f"{label} {version}")} .',
            f'{a} <{PMX}softwareVersion> {lit(version)} .']


def machine_extracted(t, node, agent):
    """Mark an evidence node as machine-extracted by `agent` (t = triple writer)."""
    t(node, iri(PMX + 'linkStatus'), lit(MACHINE))
    t(node, iri(PROV + 'wasAttributedTo'), agent)


class Writer:
    """Partitioned gzip N-Triples writer."""

    def __init__(self, folder, prefix, per_file):
        self.folder, self.prefix, self.per_file = Path(folder), prefix, per_file
        self.n_files, self.items, self.triples, self.f = 0, 0, 0, None
        self.files = []

    def _open(self):
        self.n_files += 1
        path = self.folder / f'{self.prefix}-{self.n_files:04d}.nt.gz'
        self.files.append(path.name)
        self.f = gzip.open(path, 'wt', encoding='utf-8', compresslevel=6)

    def item(self):
        if self.f is None or self.items >= self.per_file:
            if self.f:
                self.f.close()
            self._open()
            self.items = 0
        self.items += 1

    def t(self, s, p, o):
        if self.f is None:
            self._open()
        self.f.write(f'{s} {p} {o} .\n')
        self.triples += 1

    def close(self):
        if self.f:
            self.f.close()
        return dict(files=self.files, triples=self.triples)


def _pub(pmid):
    return iri(f'{PUB}{pmid}/')


def _date_lit(d, year, month):
    if d is not None and month:
        return lit(d.isoformat(), 'date')
    if year:
        return lit(f'{int(year):04d}', 'gYear')
    return None


def export(cfg, scope='device', out_dir=None):
    from . import index  # duckdb only needed for the index-based export
    con = index.connect(cfg)
    tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    if 'device_relevance' not in tables:
        raise RuntimeError('run "mdkg link" (computes device relevance) before export-rdf')
    out = Path(out_dir) if out_dir else cfg.rdf_dir / time_tag()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    levels = ('high',) if cfg.rdf_min_level == 'high' else ('high', 'candidate')
    lv = ','.join(f"'{x}'" for x in levels)
    con.execute('CREATE TABLE sel AS SELECT pmid FROM articles' if scope == 'all' else f'''CREATE TABLE sel AS
        SELECT pmid FROM device_relevance WHERE level IN ({lv})
        UNION SELECT pmid FROM fda_links WHERE status IN ('asserted','category')''' if 'fda_links' in tables else
        f"CREATE TABLE sel AS SELECT pmid FROM device_relevance WHERE level IN ({lv})")
    if 'trial_links' in tables and 'ct_interventions' in tables and scope != 'all':
        con.execute("INSERT INTO sel SELECT DISTINCT t.pmid FROM trial_links t JOIN ct_interventions i USING (nct) WHERE i.type='DEVICE' AND t.pmid IN (SELECT pmid FROM articles) AND t.pmid NOT IN (SELECT pmid FROM sel)")
    n_sel = con.execute('SELECT count(*) FROM sel').fetchone()[0]
    log.info('RDF export: %d publications (scope=%s, levels=%s)', n_sel, scope, levels)
    pubs = Writer(out, 'publications', cfg.rdf_partition_articles)
    stats = dict(publications=n_sel)
    t = pubs.t
    A, LBL = iri(RDF + 'type'), iri(RDFS + 'label')
    P = lambda local: iri(PMX + local)  # noqa: E731

    def grouped(sql):
        cur = con.cursor().execute(sql)  # own cursor: several result streams are consumed in parallel
        while True:
            rows = cur.fetchmany(STREAM_BATCH)
            if not rows:
                return
            yield from rows

    # child-table lookups keyed by pmid, streamed in pmid order alongside articles
    def stream(sql):
        it = grouped(sql)
        cur = next(it, None)

        def take(pmid):
            nonlocal cur
            out_rows = []
            while cur is not None and cur[0] < pmid:
                cur = next(it, None)
            while cur is not None and cur[0] == pmid:
                out_rows.append(cur)
                cur = next(it, None)
            return out_rows
        return take

    S = 'JOIN sel USING (pmid)'
    mesh = stream(f'SELECT pmid, ui, major, q_uis, q_major FROM mesh {S} ORDER BY pmid, pos')
    ptypes = stream(f'SELECT pmid, ui FROM pubtypes {S} ORDER BY pmid')
    ids = stream(f"SELECT pmid, scheme, value FROM ids {S} WHERE scheme IN ('doi','pmc','pii','mid') ORDER BY pmid")
    grants = stream(f'SELECT pmid, grant_id, agency, country FROM grants {S} ORDER BY pmid')
    kws = stream(f'SELECT pmid, keyword FROM keywords {S} ORDER BY pmid')
    corr = stream(f'SELECT pmid, reftype, ref_pmid FROM corrections {S} WHERE ref_pmid IS NOT NULL ORDER BY pmid')
    refs = stream(f"SELECT pmid, value FROM refs {S} WHERE scheme = 'pubmed' ORDER BY pmid")
    authors = stream(f'SELECT pmid, pos, last, fore, collective, orcid, affiliations FROM authors {S} ORDER BY pmid, pos') if cfg.rdf_include_authors else (lambda p: [])
    rel = stream(f'SELECT pmid, score, level, categories, methods FROM device_relevance {S} ORDER BY pmid')
    ev = stream(f'''SELECT pmid, method, key, label, category, location, weight FROM (
                      SELECT *, row_number() OVER (PARTITION BY pmid ORDER BY weight DESC, method, key) rn FROM evidence {S} WHERE weight > 0)
                    WHERE rn <= 5 ORDER BY pmid, rn''')
    pt = stream(f'''SELECT DISTINCT m.pmid, m.entity_type, unnest(m.entity_iris) FROM pt_mentions m {S} WHERE m.normalized ORDER BY 1''') if 'pt_mentions' in tables else (lambda p: [])
    ptu = stream(f'''SELECT m.pmid, m.mention_id, m.entity_type, m.passage FROM pt_mentions m {S} WHERE NOT m.normalized ORDER BY 1''') if 'pt_mentions' in tables else (lambda p: [])
    sources, agents = set(), set()
    n_auth = n_orgs = 0
    orgs_seen = set()
    from .detect import DETECTOR_VERSION
    from .ingest import Ledger
    # detector version that produced each source's partition (also for files re-queued by `reprocess` but not yet rebuilt)
    det_version = {r['name']: r['detector'] for r in Ledger(cfg).rows('detector IS NOT NULL')}
    for row in grouped(f'''SELECT a.pmid, a.title, a.doi, a.pmcid, a.nlm_unique_id, a.journal_title, a.issn_linking, a.pub_date, a.pub_year,
                                  a.pub_month, a.languages, a.pub_status, a.citation_status, a.src, a.kind, a.volume, a.issue, a.pages
                           FROM articles a {S} ORDER BY a.pmid'''):
        (pmid, title, doi, pmcid, nlm, jtitle, issnl, pdate, pyear, pmonth, langs, pstat, cstat, src, kind, vol, iss, pages) = row
        pubs.item()
        s = _pub(pmid)
        t(s, A, P('Publication'))
        t(s, iri(BIBO + 'pmid'), lit(pmid))
        if title:
            t(s, iri(DCT + 'title'), lit(title))
        if doi:
            t(s, iri(BIBO + 'doi'), lit(doi))
        if pmcid:
            t(s, P('pmcid'), lit(pmcid))
        if nlm:
            j = iri('https://www.ncbi.nlm.nih.gov/nlmcatalog/' + safe(nlm))
            t(s, iri(DCT + 'isPartOf'), j)
            if jtitle:
                t(j, A, iri(BIBO + 'Journal'))
                t(j, iri(DCT + 'title'), lit(jtitle))
            if issnl:
                t(j, iri(BIBO + 'issn'), lit(issnl))
        dl = _date_lit(pdate, pyear, pmonth)
        if dl:
            t(s, iri(DCT + 'issued'), dl)
        for lg in langs or []:
            t(s, iri(DCT + 'language'), lit(lg))
        if pstat:
            t(s, P('publicationStatus'), lit(pstat))
        if cstat:
            t(s, P('citationStatus'), lit(cstat))
        if vol:
            t(s, iri(BIBO + 'volume'), lit(vol))
        if pages:
            t(s, iri(BIBO + 'pages'), lit(pages))
        source = iri(PMX + 'source/' + safe(src))
        t(s, iri(PROV + 'wasDerivedFrom'), source)
        sources.add(src)
        for _, ui, major, q_uis, q_major in mesh(pmid):
            if not ui:
                continue
            d = iri(MESH + ui)
            t(s, iri(DCT + 'subject'), d)
            if major:
                t(s, P('majorTopic'), d)
            if q_uis:
                hd = iri(PMX + f'heading/{pmid}-{ui}')
                t(s, P('meshHeading'), hd)
                t(hd, A, P('MeshHeading'))
                t(hd, P('descriptor'), d)
                for q, qm in zip(q_uis, q_major or []):
                    if q:
                        t(hd, P('qualifier'), iri(MESH + q))
                        if qm:
                            t(hd, P('majorQualifier'), iri(MESH + q))
        for _, ui in ptypes(pmid):
            if ui:
                t(s, P('publicationType'), iri(MESH + ui))
                if ui == 'D016441':
                    t(s, P('isRetracted'), lit('true', 'boolean'))
        for _, scheme, value in ids(pmid):
            if scheme == 'pii':
                t(s, P('publisherItemId'), lit(value))
            elif scheme == 'mid':
                t(s, P('nihmsId'), lit(value))
        for _, gid, agency, country in grants(pmid):
            g = iri(PMX + 'grant/' + h(agency, gid, country))
            t(s, P('fundedBy'), g)
            t(g, A, P('Grant'))
            if gid:
                t(g, P('grantId'), lit(gid))
            if agency:
                t(g, P('fundingAgency'), lit(agency))
            if country:
                t(g, P('fundingCountry'), lit(country))
        for _, kw in kws(pmid):
            t(s, P('keyword'), lit(kw))
        for _, reftype, ref in corr(pmid):
            pred = CORRECTION_PRED.get(reftype)
            if pred:
                t(s, P(pred), _pub(ref))
                if reftype == 'RetractionIn':
                    t(s, P('isRetracted'), lit('true', 'boolean'))
        for _, ref in refs(pmid):
            if ref.isdigit():
                t(s, iri('http://purl.org/spar/cito/cites'), _pub(ref))
        for _, pos, last, fore, coll, orcid, affs in authors(pmid):
            person = iri('https://orcid.org/' + orcid) if orcid else iri(PMX + f'person/{pmid}-{pos}')
            au = iri(PMX + f'authorship/{pmid}-{pos}')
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
            n_auth += 1
            for aff in affs or []:
                key = ' '.join(aff.lower().split())
                org = iri(PMX + 'organization/' + h(key))
                t(au, P('affiliation'), org)
                t(person, iri('http://www.w3.org/ns/org#memberOf'), org)
                if key not in orgs_seen:
                    orgs_seen.add(key)
                    t(org, A, iri(FOAF + 'Organization'))
                    t(org, LBL, lit(aff))
                    n_orgs += 1
        for _, score, level, cats, methods in rel(pmid):
            t(s, P('deviceRelevance'), lit(level))
            t(s, P('deviceRelevanceScore'), lit(f'{score:.3f}', 'decimal'))
            for c in cats or []:
                t(s, P('deviceCategory'), iri(PMX + 'category/' + safe(c)))
        for i, (_, method, key, label, category, location, weight) in enumerate(ev(pmid)):
            e = iri(PMX + f'evidence/{pmid}-{i}')
            t(s, P('deviceEvidence'), e)
            t(e, A, P('DeviceMention' if method in ('lexicon', 'mesh-entry-term', 'fda-product-term', 'fda-brand-name') else 'DeviceEvidence'))
            t(e, P('detectionMethod'), lit(method))
            t(e, P('evidenceKey'), lit(key))
            if label:
                t(e, LBL, lit(label))
            t(e, P('evidenceLocation'), lit(location))
            t(e, P('evidenceWeight'), lit(f'{weight:.3f}', 'decimal'))
            ver = det_version.get(src, DETECTOR_VERSION)
            agents.add(ver)
            machine_extracted(t, e, agent_iri('device-detector', ver))
            if method.startswith('mesh') and re.fullmatch(r'D\d+', key.split('/')[0]):
                t(e, P('meshDescriptor'), iri(MESH + key.split('/')[0]))
            if category and not category.startswith('fda') and category != 'context':
                t(e, P('deviceCategory'), iri(PMX + 'category/' + safe(category)))
        for _, etype, ent in pt(pmid):
            t(s, P(PT_RELATIONS.get(etype, 'mentionsEntity')), iri(ent))
        for _, mid, etype, passage in ptu(pmid):
            m = iri(PMX + 'mention/' + safe(mid))
            t(s, P('hasUnnormalizedMention'), m)
            t(m, A, P('UnnormalizedMention'))
            t(m, P('entityType'), lit(etype))
            t(m, P('mentionPassage'), lit(passage))
    stats['publication_files'] = pubs.close()
    stats.update(authorships=n_auth, organizations=n_orgs)

    # sources (ex:sourceUrl / ex:sourceDataset in the FDA graph's own namespace, which declares both in either profile)
    ex_ns = fda_profile_of(cfg).ns
    w = Writer(out, 'provenance', 10 ** 9)
    for src in sorted(sources):
        node = iri(PMX + 'source/' + safe(src))
        w.t(node, A, iri(PROV + 'Entity'))
        w.t(node, LBL, lit(src))
        url = f'https://ftp.ncbi.nlm.nih.gov/pubmed/{"baseline" if "n0" in src or "n1" in src else "updatefiles"}/{src}' if src.startswith('pubmed') else None
        if url:
            w.t(node, iri(ex_ns + 'sourceUrl'), lit(url))
        w.t(node, iri(ex_ns + 'sourceDataset'), lit('pubmed'))
    for ver in sorted(agents):
        for line in agent_lines('device-detector', ver, 'mdkg rule-based device detector'):
            w.t(*line[:-2].split(' ', 2))
    stats['provenance_files'] = w.close()

    # FDA links (asserted + category) and trial links
    lw = Writer(out, 'links', 10 ** 9)
    n_fda = 0
    if 'fda_links' in tables:
        for pmid, scheme, value, supp, loc, ctx, fda_iri, status, conf, method in con.execute(f'''
                SELECT pmid, scheme, value, supplement, location, context, fda_iri, status, confidence, method
                FROM fda_links WHERE status IN ('asserted', 'category') AND pmid IN (SELECT pmid FROM sel) ORDER BY pmid''').fetchall():
            s, f = _pub(pmid), iri(fda_iri)
            lw.t(s, P('mentionsFdaRecord' if status == 'asserted' else 'mentionsProductCode'), f)
            node = iri(PMX + 'fdalink/' + h(pmid, scheme, value, supp, fda_iri))
            lw.t(node, A, P('FdaIdentifierLink' if status == 'asserted' else 'ProductCodeMention'))
            lw.t(node, P('publication'), s)
            lw.t(node, P('fdaRecord'), f)
            lw.t(node, P('matchedIdentifier'), lit(value + ('/' + supp if supp else '')))
            lw.t(node, P('identifierScheme'), lit(scheme))
            lw.t(node, P('matchMethod'), lit(method))
            lw.t(node, P('evidenceLocation'), lit(loc))
            if status == 'asserted':      # only identifier links carry it (a ProductCodeMention must never look like one)
                lw.t(node, P('regulatoryContext'), lit('true' if ctx else 'false', 'boolean'))
            lw.t(node, P('linkStatus'), lit(status))
            lw.t(node, P('confidence'), lit(conf))
            lw.t(node, iri(PROV + 'wasDerivedFrom'), iri(PMX + 'fda-catalog/' + fda_catalog_id(cfg)))
            n_fda += 1
    n_ref = 0
    if 'fda_links' in tables and cfg.rdf_reference_citations:
        # FDA documents cited in reference lists: separate class and predicate, never pmx:mentionsFdaRecord
        cols = {r[0] for r in con.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'fda_links'").fetchall()}
        if 'reason' in cols:
            for pmid, scheme, value, supp, loc, fda_iri, method in con.execute(f'''
                    SELECT pmid, scheme, value, supplement, location, fda_iri, method FROM fda_links
                    WHERE status = 'reference-citation' AND pmid IN (SELECT pmid FROM sel) ORDER BY pmid''').fetchall():
                s, f, ident = _pub(pmid), iri(fda_iri), value + ('/' + supp if supp else '')
                lw.t(s, P('citesFdaDocument'), f)
                node = iri(PMX + 'refcitation/' + h(pmid, scheme, ident, fda_iri))
                lw.t(node, A, P('FdaReferenceCitation'))
                lw.t(node, P('publication'), s)
                lw.t(node, P('fdaRecord'), f)
                lw.t(node, P('matchedIdentifier'), lit(ident))
                lw.t(node, P('identifierScheme'), lit(scheme))
                lw.t(node, P('matchMethod'), lit(method))
                lw.t(node, P('evidenceLocation'), lit(loc))
                lw.t(node, P('linkStatus'), lit(CITED))
                lw.t(node, iri(PROV + 'wasDerivedFrom'), iri(PMX + 'fda-catalog/' + fda_catalog_id(cfg)))
                n_ref += 1
    n_tl = 0
    if 'trial_links' in tables:
        for pmid, nct, methods, rtypes in con.execute('SELECT pmid, nct, methods, reference_types FROM trial_links WHERE pmid IN (SELECT pmid FROM sel) ORDER BY pmid').fetchall():
            s, tr = _pub(pmid), iri(CT + nct)
            lw.t(s, P('relatedTrial'), tr)
            node = iri(PMX + 'triallink/' + safe(f'{pmid}-{nct}'))
            lw.t(node, A, P('TrialLink'))
            lw.t(node, P('publication'), s)
            lw.t(node, P('trial'), tr)
            for m in methods or []:
                lw.t(node, P('matchMethod'), lit(m))
            for rt in rtypes or []:
                lw.t(node, P('referenceType'), lit(rt))
            lw.t(node, P('linkStatus'), lit('asserted'))
            n_tl += 1
    stats.update(fda_links=n_fda, fda_reference_citations=n_ref, trial_links=n_tl, links_files=lw.close())

    # trials (only those linked to exported publications) with interventions
    tw = Writer(out, 'trials', 10 ** 9)
    n_tr = 0
    if 'trial_links' in tables:
        # every linked study is typed with its identifier; registryVerified only when a registry cache was consulted (true/false),
        # exactly as in mdkg.scraperkg.rdfout
        verified = {r[0] for r in con.execute('SELECT nct FROM ct_studies').fetchall()} if 'ct_studies' in tables else None
        for (nct,) in con.execute('SELECT DISTINCT nct FROM trial_links WHERE pmid IN (SELECT pmid FROM sel) ORDER BY 1').fetchall():
            tr = iri(CT + nct)
            tw.t(tr, A, P('ClinicalTrial'))
            tw.t(tr, iri(DCT + 'identifier'), lit(nct))
            if verified is not None:
                tw.t(tr, P('registryVerified'), lit('true' if nct in verified else 'false', 'boolean'))
            n_tr += 1
    if 'ct_studies' in tables and 'trial_links' in tables:
        for nct, title, status, sponsor, sclass, fda_dev, stype in con.execute('''SELECT DISTINCT s.nct, s.title, s.status, s.sponsor, s.sponsor_class,
                    s.is_fda_regulated_device, s.study_type FROM ct_studies s JOIN trial_links t USING (nct) WHERE t.pmid IN (SELECT pmid FROM sel)''').fetchall():
            tr = iri(CT + nct)
            if title:
                tw.t(tr, iri(DCT + 'title'), lit(title))
            if status:
                tw.t(tr, P('overallStatus'), lit(status))
            if stype:
                tw.t(tr, P('studyType'), lit(stype))
            if fda_dev is not None:
                tw.t(tr, P('isFdaRegulatedDevice'), lit('true' if fda_dev else 'false', 'boolean'))
            if sponsor:
                org = iri(PMX + 'organization/' + h(' '.join(sponsor.lower().split())))
                tw.t(tr, P('leadSponsor'), org)
                tw.t(org, A, iri(FOAF + 'Organization'))
                tw.t(org, LBL, lit(sponsor))
                if sclass:
                    tw.t(org, P('sponsorClass'), lit(sclass))
        for nct, idx, itype, name in con.execute('''SELECT i.nct, i.idx, i.type, i.name FROM ct_interventions i
                    WHERE i.nct IN (SELECT nct FROM trial_links WHERE pmid IN (SELECT pmid FROM sel))''').fetchall():
            iv = iri(PMX + f'intervention/{nct}-{idx}')
            tw.t(iri(CT + nct), P('hasIntervention'), iv)
            tw.t(iv, A, P('DeviceIntervention' if itype == 'DEVICE' else 'TrialIntervention'))
            tw.t(iv, P('interventionType'), lit(itype or 'UNKNOWN'))
            if name:
                tw.t(iv, LBL, lit(name))
        for nct, cond, meshes in con.execute('''SELECT nct, condition, mesh_ids FROM ct_conditions
                    WHERE nct IN (SELECT nct FROM trial_links WHERE pmid IN (SELECT pmid FROM sel))''').fetchall():
            tw.t(iri(CT + nct), P('condition'), lit(cond))
            for m in meshes or []:
                if m and re.fullmatch(r'D\d+', m):
                    tw.t(iri(CT + nct), iri(DCT + 'subject'), iri(MESH + m))
        if 'trial_fda_links' in tables:
            for nct, idx, fda_iri, status, scheme, value in con.execute('''SELECT nct, idx, fda_iri, status, scheme, value FROM trial_fda_links
                    WHERE status = 'asserted' AND nct IN (SELECT nct FROM trial_links WHERE pmid IN (SELECT pmid FROM sel))''').fetchall():
                tw.t(iri(PMX + f'intervention/{nct}-{idx}'), P('interventionFdaRecord'), iri(fda_iri))
    stats.update(trials=n_tr, trials_files=tw.close())

    # optional name candidates (separate file; never asserted)
    if cfg.rdf_include_name_candidates and 'name_candidates' in tables:
        cw = Writer(out, 'candidates', 10 ** 9)
        for pmid, alias, loc, fda_iri, mfr in con.execute('''SELECT DISTINCT pmid, alias, location, fda_iri, manufacturer_in_affiliation
                FROM name_candidates WHERE pmid IN (SELECT pmid FROM sel)''').fetchall():
            node = iri(PMX + 'namecandidate/' + h(pmid, alias, fda_iri))
            cw.t(node, A, P('FdaNameCandidate'))
            cw.t(node, P('publication'), _pub(pmid))
            cw.t(node, P('candidateFdaRecord'), iri(fda_iri))
            cw.t(node, P('matchedName'), lit(alias))
            cw.t(node, P('evidenceLocation'), lit(loc))
            cw.t(node, P('manufacturerInAffiliation'), lit('true' if mfr else 'false', 'boolean'))
            cw.t(node, P('linkStatus'), lit('candidate'))
        stats['candidate_files'] = cw.close()
    # ontology + manifest + GraphDB artifacts
    (out / 'ontology').mkdir()
    shutil.copy(ONTOLOGY, out / 'ontology' / 'pmx.ttl')
    graphdb_artifacts(out, stats)
    stats.update(scope=scope, min_levels=list(levels), exported_at=now(), out_dir=str(out),
                 bytes=sum(p.stat().st_size for p in out.rglob('*') if p.is_file()))
    atomic_json(out / 'manifest.json', stats)
    return stats


def fda_profile_of(cfg):
    """Schema profile the FDA catalog was built with (catalog.json); falls back to the configured one."""
    from . import fdaprofile
    p = cfg.fda_dir / 'catalog.json'
    name = json.loads(p.read_text()).get('profile') if p.exists() else None
    return fdaprofile.get(name or getattr(cfg, 'fda_profile', None))


def fda_catalog_id(cfg):
    p = cfg.fda_dir / 'catalog.json'
    return json.loads(p.read_text())['identity'] if p.exists() else 'unknown'


def time_tag():
    import time
    return 'export-' + time.strftime('%Y%m%d-%H%M%S')


NAMED_GRAPHS = {'publications': 'urn:mdkg:pubmed:publications', 'links': 'urn:mdkg:pubmed:fda-trial-links',
                'trials': 'urn:mdkg:pubmed:clinicaltrials', 'provenance': 'urn:mdkg:pubmed:provenance',
                'candidates': 'urn:mdkg:pubmed:review-candidates', 'ontology': 'urn:mdkg:pubmed:ontology'}


def graphdb_artifacts(out, stats):
    g = out / 'graphdb'
    g.mkdir()
    (g / 'repo-config.ttl').write_text('''# GraphDB repository config for a NEW test repository (does not touch fda-medical-kg).
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix rep: <http://www.openrdf.org/config/repository#> .
@prefix sr: <http://www.openrdf.org/config/repository/sail#> .
@prefix sail: <http://www.openrdf.org/config/sail#> .
@prefix graphdb: <http://www.ontotext.com/config/graphdb#> .
[] a rep:Repository ;
   rep:repositoryID "pubmed-mdkg-test" ;
   rdfs:label "PubMed medical-device literature (test)" ;
   rep:repositoryImpl [ rep:repositoryType "graphdb:SailRepository" ;
     sr:sailImpl [ sail:sailType "graphdb:Sail" ; graphdb:ruleset "empty" ; graphdb:entity-index-size "10000000" ] ] .
''')
    lines = ['#!/usr/bin/env bash', '# Load this export into a GraphDB repository, one named graph per file family.',
             '# Review before running. Default target is a NEW test repository, never fda-medical-kg.',
             'set -euo pipefail', 'GRAPHDB=${GRAPHDB:-http://localhost:7200}', 'REPO=${REPO:-pubmed-mdkg-test}',
             'cd "$(dirname "$0")/.."', '']
    for fam, ctx in NAMED_GRAPHS.items():
        if fam == 'ontology':
            lines.append(f'curl -fsS -X POST -H "Content-Type: text/turtle" --data-binary @ontology/pmx.ttl '
                         f'"$GRAPHDB/repositories/$REPO/statements?context=%3C{ctx}%3E"')
            continue
        lines.append(f'for f in {fam}-*.nt.gz; do [ -e "$f" ] || continue; gunzip -c "$f" | curl -fsS -X POST '
                     f'-H "Content-Type: application/n-triples" --data-binary @- "$GRAPHDB/repositories/$REPO/statements?context=%3C{ctx}%3E"; done')
    (g / 'load.sh').write_text('\n'.join(lines) + '\n')
    (g / 'load.sh').chmod(0o755)
    (g / 'README.md').write_text(f'''# GraphDB import

This export is **not loaded anywhere automatically**. Default target: a new repository `pubmed-mdkg-test`.

1. Create the repository: Workbench → Setup → Repositories → Create → Import from `repo-config.ttl`
   (or `curl -X POST -F "config=@graphdb/repo-config.ttl" $GRAPHDB/rest/repositories`).
2. Load the FDA graph (or federate) if you want joins, then run `graphdb/load.sh` (REST, streaming)
   or, for large exports, GraphDB `importrdf preload` with the files listed in `../manifest.json`.
3. Named graphs: {json.dumps(NAMED_GRAPHS, indent=1)}
4. Replace-on-update: clear the named graphs (`DROP GRAPH <...>`) and reload a newer export.

Join keys with the FDA graph: `pmx:mentionsFdaRecord` / `pmx:fdaRecord` objects are FDA IRIs
(`http://medicaldevice.com/ontology/k510/...`, `.../pma/...`, `.../denovo/...`, `.../hde/...`),
`pmx:mentionsProductCode` objects are canonical FDA product-code IRIs.
''')


def validate(cfg, rdf_dir=None, shacl_sample=300):
    """Syntax (full parse), vocabulary (declared terms), FDA IRI existence, IRI patterns, SHACL on a sample."""
    import pyoxigraph as ox
    import duckdb
    rdf_dir = Path(rdf_dir) if rdf_dir else sorted(p for p in cfg.rdf_dir.glob('export-*') if p.is_dir())[-1]
    onto = ox.Store()
    onto.load(path=str(ONTOLOGY), format=ox.RdfFormat.TURTLE)
    from . import fdaprofile
    prof = fda_profile_of(cfg)
    ex_ns = prof.ns
    fda_onto_path = RESOURCES.parent / 'integration' / 'fda' / 'ontology.ttl'  # byte-identical to KG-Pipelines rdf/ontology.ttl
    if prof is not fdaprofile.LEGACY:     # the release's own ontology from the manifest (if listed), else no ex: vocabulary check
        fda_onto_path = next((p for p in fdaprofile.read_manifest(cfg.fda_manifest) if p.name == 'ontology.ttl'), None) if cfg.fda_manifest else None
    is_fda = ((lambda v: v.startswith(EX) and not v.startswith(PMX) and v.count('/') > EX.count('/')) if prof is fdaprofile.LEGACY
              else (lambda v: v.startswith(tuple(prof.id_prefixes))))
    declared = {q.subject.value for q in onto}
    fda_declared = set()
    if fda_onto_path and fda_onto_path.exists():
        with open(fda_onto_path, 'rb') as f:
            fda_declared = {t.subject.value for t in ox.parse(f, format=ox.RdfFormat.TURTLE)}
    con = duckdb.connect()
    fda_iris = set()
    if (cfg.fda_dir / 'records.parquet').exists():
        fda_iris = {r[0] for r in con.execute(f"SELECT iri FROM '{cfg.fda_dir}/records.parquet'").fetchall()}
        fda_iris |= {r[0] for r in con.execute(f"SELECT canonical_iri FROM '{cfg.fda_dir}/product_codes.parquet'").fetchall()}
    report = dict(rdf_dir=str(rdf_dir), files=0, triples=0, errors=[], undeclared_pmx=set(), undeclared_ex=set(),
                  missing_fda_iris=set(), bad_publication_iris=0, literal_checks=0)
    pub_rx = re.compile(r'https://pubmed\.ncbi\.nlm\.nih\.gov/[1-9]\d*/$')
    sample, pubs_seen, sampling = [], 0, True
    for f in sorted(rdf_dir.glob('*.nt.gz')):
        report['files'] += 1
        try:
            with gzip.open(f, 'rb') as fh:
                for t in ox.parse(fh, format=ox.RdfFormat.N_TRIPLES):
                    report['triples'] += 1
                    for term in (t.predicate, t.object if isinstance(t.object, ox.NamedNode) and t.predicate.value == RDF + 'type' else None):
                        if term is None:
                            continue
                        v = term.value
                        if v.startswith(PMX) and v.count('/') == PMX.count('/') and v not in declared:
                            report['undeclared_pmx'].add(v)
                        elif v.startswith(ex_ns) and v.count('/') == ex_ns.count('/') and not v.startswith(PMX) and fda_declared and v not in fda_declared:
                            report['undeclared_ex'].add(v)
                    o = t.object
                    if isinstance(o, ox.NamedNode) and is_fda(o.value):
                        if fda_iris and o.value not in fda_iris:
                            report['missing_fda_iris'].add(o.value)
                    s = t.subject.value
                    if s.startswith(PUB) and not pub_rx.match(s):
                        report['bad_publication_iris'] += 1
                    if isinstance(o, ox.Literal) and o.datatype is not None:
                        report['literal_checks'] += 1
                    if sampling and f.name.startswith('publications'):
                        if t.predicate.value == RDF + 'type' and t.object.value == PMX + 'Publication':
                            pubs_seen += 1
                            sampling = pubs_seen <= shacl_sample
                        if sampling:
                            sample.append(t)
        except (SyntaxError, ValueError) as exc:
            report['errors'].append(f'{f.name}: {exc}')
    report['shacl'] = _shacl(sample)
    for k in ('undeclared_pmx', 'undeclared_ex', 'missing_fda_iris'):
        report[k] = sorted(report[k])[:50]
    report['valid'] = not (report['errors'] or report['undeclared_pmx'] or report['undeclared_ex'] or report['missing_fda_iris']
                           or report['bad_publication_iris'] or not report['shacl']['conforms'])
    atomic_json(rdf_dir / 'validation.json', report)
    return report


def _shacl(triples):
    from pyshacl import validate as shacl_validate
    from rdflib import Graph, Literal, URIRef
    import pyoxigraph as ox
    g = Graph()
    for t in triples:
        o = t.object
        if isinstance(o, ox.Literal):
            dt = o.datatype.value if o.datatype is not None and not o.language else None
            # RDF 1.1: xsd:string literals are simple literals (rdflib compares them differently in sh:in)
            ob = Literal(o.value, datatype=URIRef(dt) if dt and dt != XSD + 'string' else None, lang=o.language)
        else:
            ob = URIRef(o.value)
        g.add((URIRef(t.subject.value), URIRef(t.predicate.value), ob))
    ok, _, text = shacl_validate(g, shacl_graph=str(RESOURCES / 'ontology' / 'pmx-shapes.ttl'), inference='none')
    return dict(conforms=bool(ok), triples_checked=len(g), report=None if ok else text[:4000])
