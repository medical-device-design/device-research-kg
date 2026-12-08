"""Validate a scraperkg RDF build and demonstrate FDA / MAUDE joinability.

validate(): full parse of every graph file, declared pmx terms and concepts, every FDA/MAUDE/IVD/CLIA IRI used as an object
            exists in the FDA catalog projections (and is the canonical product-code IRI), publication IRI pattern and bucket,
            provenance of every publication, broken references, conflicting types, candidate/main graph separation, deprecated pmx 1.x terms, machine-extraction provenance,
            duplicate publications, stale triples (release vs cache, re-rendered sample buckets), SHACL on a sample, and an
            abstract-leak check (sampled abstract fragments from the scraper's raw XML must not occur in any literal).
            Writes validation.json and stats.json into the release.
maude_check(): load our link/candidate triples + productCode/type/involvesDevice triples of the real FDA TTL into a temporary
            in-memory store and run one query per MAUDE relationship kind (category, candidate category, device, report).
"""
import gzip
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow.parquet as pq

from .. import xmlparse
from ..rdf import EX, PMX, PUB, RDF, ONTOLOGY, _shacl
from ..util import atomic_json
from . import source

RESOURCE = 'http://medicaldevice.com/resource/'
PREFIXES = """PREFIX pmx: <http://medicaldevice.com/ontology/pubmed/>
PREFIX ex: <http://medicaldevice.com/ontology/>
"""
# Each relationship kind is a separate query: a shared product code is only a CATEGORY relationship, and a derived device match
# only says the cited FDA record matches a MAUDE device label. Neither means the paper reports any of those adverse events.
MAUDE_QUERIES = {
    'same_product_category': PREFIXES + """SELECT ?code (COUNT(DISTINCT ?pub) AS ?publications) (COUNT(DISTINCT ?report) AS ?maude_reports) WHERE {
  { ?pub pmx:mentionsProductCode ?pc . ?pc ex:productCode ?code0 . } UNION { ?pub pmx:mentionsFdaRecord ?rec . ?rec ex:productCode ?code0 . }
  BIND(UCASE(REPLACE(STR(?code0), "[^A-Za-z]", "")) AS ?code)
  ?report a ex:MAUDEReport ; ex:productCode ?rcode . FILTER(UCASE(STR(?rcode)) = ?code)
} GROUP BY ?code ORDER BY DESC(?maude_reports)""",
    'same_product_category_candidate_strong': PREFIXES + """SELECT ?code (COUNT(DISTINCT ?pub) AS ?publications) (COUNT(DISTINCT ?report) AS ?maude_reports) WHERE {
  ?cand a pmx:ProductCodeCandidate ; pmx:publication ?pub ; pmx:candidateProductCode ?pc ; pmx:candidateLevel "strong" .
  ?pc ex:productCode ?code0 . BIND(UCASE(REPLACE(STR(?code0), "[^A-Za-z]", "")) AS ?code)
  ?report a ex:MAUDEReport ; ex:productCode ?rcode . FILTER(UCASE(STR(?rcode)) = ?code)
} GROUP BY ?code ORDER BY DESC(?maude_reports)""",
    'same_product_category_candidate_weak': PREFIXES + """SELECT ?code (COUNT(DISTINCT ?pub) AS ?publications) (COUNT(DISTINCT ?report) AS ?maude_reports) WHERE {
  ?cand a pmx:ProductCodeCandidate ; pmx:publication ?pub ; pmx:candidateProductCode ?pc ; pmx:candidateLevel "weak" .
  ?pc ex:productCode ?code0 . BIND(UCASE(REPLACE(STR(?code0), "[^A-Za-z]", "")) AS ?code)
  ?report a ex:MAUDEReport ; ex:productCode ?rcode . FILTER(UCASE(STR(?rcode)) = ?code)
} GROUP BY ?code ORDER BY DESC(?maude_reports)""",
    'derived_device_match': PREFIXES + """SELECT ?device (COUNT(DISTINCT ?pub) AS ?publications) (COUNT(DISTINCT ?report) AS ?maude_reports) WHERE {
  ?m a pmx:MaudeDeviceMatch ; pmx:publication ?pub ; pmx:maudeDevice ?device . ?report a ex:MAUDEReport ; ex:involvesDevice ?device .
} GROUP BY ?device ORDER BY DESC(?maude_reports)""",
    'candidate_commercial_device_strong': PREFIXES + """SELECT ?device (COUNT(DISTINCT ?pub) AS ?publications) (COUNT(DISTINCT ?report) AS ?maude_reports) WHERE {
  ?cand a pmx:MaudeDeviceCandidate ; pmx:publication ?pub ; pmx:candidateMaudeDevice ?device ; pmx:candidateLevel "strong" .
  ?report a ex:MAUDEReport ; ex:involvesDevice ?device .
} GROUP BY ?device ORDER BY DESC(?maude_reports)""",
    'candidate_commercial_device_weak': PREFIXES + """SELECT ?device (COUNT(DISTINCT ?pub) AS ?publications) (COUNT(DISTINCT ?report) AS ?maude_reports) WHERE {
  ?cand a pmx:MaudeDeviceCandidate ; pmx:publication ?pub ; pmx:candidateMaudeDevice ?device ; pmx:candidateLevel "weak" .
  ?report a ex:MAUDEReport ; ex:involvesDevice ?device .
} GROUP BY ?device ORDER BY DESC(?maude_reports)""",
    'explicit_report_reference': PREFIXES + """SELECT ?report (COUNT(DISTINCT ?pub) AS ?publications) (COUNT(DISTINCT ?report) AS ?maude_reports) WHERE {
  ?pub pmx:citesMaudeReport ?report . ?report a ex:MAUDEReport .
} GROUP BY ?report""",
}



# bmedesign-2026-10: MAUDE reports carry the premarket record they concern (FDA graph's own link); reported separately
MAUDE_QUERIES_BMEDESIGN = {
    'reports_linked_to_cited_record': PREFIXES + """SELECT ?rec (COUNT(DISTINCT ?pub) AS ?publications) (COUNT(DISTINCT ?report) AS ?maude_reports) WHERE {
  ?pub pmx:mentionsFdaRecord ?rec . ?report a ex:MAUDEReport .
  { ?report ex:relatedK510Record|ex:relatedPMARecord ?rec } UNION { ?report ex:relatedPMARecord ?x . ?rec ex:supplementOf ?x }
} GROUP BY ?rec ORDER BY DESC(?maude_reports)""",
}


def _fda_profile(catalog_dir):
    """Profile recorded by the FDA catalog build (catalog.json; legacy catalogs have none)."""
    from .. import fdaprofile
    p = Path(catalog_dir) / 'catalog.json'
    return fdaprofile.get(json.loads(p.read_text()).get('profile') if p.exists() else None)


def _fda_instance_test(profile):
    from .. import fdaprofile
    if profile is fdaprofile.LEGACY:     # medicaldevice.com: instances are deeper than the class/predicate namespace
        return lambda ov: (ov.startswith(EX) and ov.count('/') > EX.count('/')) or ov.startswith(RESOURCE)
    prefixes = tuple(profile.id_prefixes)
    return lambda ov: ov.startswith(prefixes)


def _fda_iris(catalog_dir):
    d = Path(catalog_dir)
    iris = set(pq.read_table(d / 'records.parquet', columns=['iri']).column('iri').to_pylist())
    iris |= set(pq.read_table(d / 'product_codes.parquet', columns=['canonical_iri']).column('canonical_iri').to_pylist())
    for name, col in (('maude_reports', 'iri'), ('maude_devices', 'iri'), ('ivd_tests', 'iri'), ('clia_analytes', 'iri')):
        p = d / 'extra' / f'{name}.parquet'
        if p.exists():
            iris |= set(pq.read_table(p, columns=[col]).column(col).to_pylist())
    return iris


def _abstract_fragments(cfg, n=300, seed=7):
    runs = source.current_runs(cfg.scraper_data_dir, cfg.topic, cfg.run)
    files = [p for r in runs for p in sorted(r.glob('efetch-*.xml'))]
    rnd = random.Random(seed)
    frags = []
    for path in rnd.sample(files, min(len(files), 10)):
        for kind, e in xmlparse.iter_records(str(path)):
            if kind == 'upsert':
                try:
                    _, _, ab = xmlparse.parse_article(e)
                except ValueError:
                    continue
                if len(ab) > 200:
                    i = rnd.randrange(0, len(ab) - 80)
                    frags.append(ab[i:i + 60])
            if len(frags) >= n:
                return frags
    return frags


CANDIDATE_CLASSES = {PMX + c for c in ('FdaNameCandidate', 'FdaIdentifierCandidate', 'ProductCodeCandidate', 'MaudeDeviceCandidate', 'AnalyteCandidate',
                                       'BiomarkerCandidate')}
MAIN_LINK_PREDICATES = {PMX + p for p in ('mentionsFdaRecord', 'mentionsProductCode', 'mentionsIvdTest', 'citesMaudeReport', 'citesFdaDocument',
                                            'viaFdaRecord', 'maudeDevice')}
DEPRECATED_TERMS = {PMX + 'mentionsMaudeDevice', PMX + 'MaudeDeviceLink'}       # pmx 1.x, must not appear in a 2.x release
EVIDENCE_CLASSES = {PMX + 'ExtractionEvidence', PMX + 'DeviceEvidence', PMX + 'DeviceMention'}
# reified node families that must be typed somewhere in the release when referenced
NODE_FAMILIES = ('triallink/', 'intervention/', 'extraction/', 'evidence/', 'fdalink/', 'ivdlink/', 'maudelink/', 'maudedevicematch/', 'refcitation/', 'agent/',
                 'relation/', 'heading/', 'authorship/',
                 'mention/', 'grant/', 'organization/', 'person/', 'material/', 'standard/', 'scraper-run/', 'fda-catalog/')
CONCEPT_FAMILIES = ('endpoint/', 'model-type/', 'device-type/', 'method/', 'study-model/', 'category/')
SINGLE_TYPE_CLASSES = {PMX + 'Publication', PMX + 'Grant', PMX + 'Authorship', PMX + 'Material', PMX + 'TestStandard', PMX + 'ExtractionEvidence',
                       PMX + 'TextMinedRelation', PMX + 'FdaIdentifierLink', PMX + 'ProductCodeMention', PMX + 'MeshHeading', PMX + 'UnnormalizedMention',
                       PMX + 'MaudeDeviceMatch', PMX + 'FdaReferenceCitation', PMX + 'TrialLink',
                       'http://xmlns.com/foaf/0.1/Person', 'http://xmlns.com/foaf/0.1/Organization'} | CANDIDATE_CLASSES
PROV_DERIVED = 'http://www.w3.org/ns/prov#wasDerivedFrom'
PROV_ATTRIBUTED = 'http://www.w3.org/ns/prov#wasAttributedTo'


def _alternate_pc_iris(catalog_dir):
    alt = set()
    for row in pq.read_table(Path(catalog_dir) / 'product_codes.parquet', columns=['alternate_iris']).column('alternate_iris').to_pylist():
        alt.update(row or [])
    return alt


def validate(cfg, rdf_dir=None, state=None, shacl_sample=300, rerender_buckets=3):
    """Validate a release directory (default: rdf/current). With `state`, also check the release against the cache (stale triples)."""
    import pyoxigraph as ox
    cur = Path(rdf_dir) if rdf_dir else cfg.out / 'rdf' / 'current'
    onto = ox.Store()
    onto.load(path=str(ONTOLOGY), format=ox.RdfFormat.TURTLE)
    declared = {q.subject.value for q in onto}
    known = _fda_iris(cfg.fda_catalog_dir)
    is_fda = _fda_instance_test(_fda_profile(cfg.fda_catalog_dir))
    alternates = _alternate_pc_iris(cfg.fda_catalog_dir)
    frags = _abstract_fragments(cfg)
    # leak check on parsed literal values: every 24-char window of every 60-char fragment is indexed, so scanning a literal at a
    # stride of 36 (= 60 - 24) is guaranteed to hit a window of any fragment it contains; hits are confirmed on the full fragment
    anchors = defaultdict(list)
    for fr in frags:
        for k in range(len(fr) - 23):
            anchors[fr[k:k + 24]].append(fr)
    pub_rx = re.compile(r'https://pubmed\.ncbi\.nlm\.nih\.gov/([1-9]\d*)/$')
    rep = dict(rdf_dir=str(cur), files=0, triples=0, errors=[], undeclared_pmx=set(), missing_fda_iris=set(), bad_publication_iris=0,
               abstract_fragments_checked=len(frags), abstract_leaks=0, publications=0)
    integ = dict(broken_references=set(), undeclared_concepts=set(), alternate_product_code_iris=set(), publications_without_provenance=set(),
                 conflicting_types=set(), candidates_in_main_graph=0, main_links_in_candidate_graph=0, deprecated_terms=0,
                 evidence_without_machine_provenance=0, regulatory_context_on_non_identifier_link=0, duplicate_publications=set(),
                 misplaced_publications=set(), bad_trial_iris=set(), stale_publications_not_in_cache=0, cache_publications_missing_from_rdf=0, rerender_mismatches=[])
    stats = dict(by_class=Counter(), by_predicate=Counter(), link_status=Counter(), candidate_levels=Counter(), triples_by_family=Counter())
    pub_files, pub_derived, typed_global = defaultdict(set), {}, set()   # per-file sets keep memory flat at scale
    deferred_refs = set()
    sample, sampling, n_sampled, n_cand_sampled = [], True, 0, 0
    cand_nodes_level = {}
    for f in sorted(cur.glob('*.nt.gz')):
        rep['files'] += 1
        fam = f.name.split('-')[0].split('.')[0]
        with gzip.open(f, 'rb') as fh:
            raw = fh.read()
        try:
            triples = list(ox.parse(raw, format=ox.RdfFormat.N_TRIPLES))
        except (SyntaxError, ValueError) as exc:
            rep['errors'].append(f'{f.name}: {exc}')
            continue
        stats['triples_by_family'][fam] += len(triples)
        bucket = int(f.name.split('-b')[1].split('.')[0]) if fam in ('publications', 'candidates') else None
        typed, types_of, referenced = set(), defaultdict(set), set()
        machine_status, attributed, regctx, evidence_nodes, identifier_links = set(), set(), set(), set(), set()
        for t in triples:
            rep['triples'] += 1
            pv, o, sv = t.predicate.value, t.object, t.subject.value
            stats['by_predicate'][pv.replace(PMX, 'pmx:')] += 1
            if pv.startswith(PMX) and pv.count('/') == PMX.count('/') and pv not in declared:
                rep['undeclared_pmx'].add(pv)
            if pv == RDF + 'type' and isinstance(o, ox.NamedNode):
                stats['by_class'][o.value.replace(PMX, 'pmx:')] += 1
                typed.add(sv)
                if o.value in SINGLE_TYPE_CLASSES:
                    types_of[sv].add(o.value)
                if o.value in EVIDENCE_CLASSES:
                    evidence_nodes.add(sv)
                elif o.value == PMX + 'FdaIdentifierLink':
                    identifier_links.add(sv)
                if o.value.startswith(PMX) and o.value not in declared:
                    rep['undeclared_pmx'].add(o.value)
                if fam == 'publications' and o.value in CANDIDATE_CLASSES:
                    integ['candidates_in_main_graph'] += 1
                if o.value == PMX + 'Publication':
                    m = pub_rx.match(sv)
                    pub_files[sv].add(f.name)
                    if m and bucket is not None and int(m.group(1)) % cfg.buckets != bucket:
                        integ['misplaced_publications'].add(sv)
            if pv == PMX + 'linkStatus':
                stats['link_status'][o.value] += 1
                if fam == 'publications' and o.value == 'candidate':
                    integ['candidates_in_main_graph'] += 1
            if pv == PMX + 'candidateLevel':
                cand_nodes_level[sv] = o.value
            if fam == 'candidates' and pv in MAIN_LINK_PREDICATES:
                integ['main_links_in_candidate_graph'] += 1
            if pv in DEPRECATED_TERMS or (pv == RDF + 'type' and o.value in DEPRECATED_TERMS):
                integ['deprecated_terms'] += 1
            if pv == PMX + 'linkStatus' and o.value == 'machine-extracted':
                machine_status.add(sv)
            elif pv == PROV_ATTRIBUTED:
                attributed.add(sv)
            elif pv == PMX + 'regulatoryContext':
                regctx.add(sv)
            if pv == PROV_DERIVED and sv.startswith(PUB):
                pub_derived[sv] = o.value
            if isinstance(o, ox.NamedNode):
                ov = o.value
                if ov.startswith(PMX):
                    rest = ov[len(PMX):]
                    if rest.startswith(NODE_FAMILIES):
                        referenced.add(ov)
                    elif rest.startswith(CONCEPT_FAMILIES) and ov not in declared:
                        integ['undeclared_concepts'].add(ov)
                elif is_fda(ov):
                    if ov not in known:
                        rep['missing_fda_iris'].add(ov)
                    if ov in alternates:
                        integ['alternate_product_code_iris'].add(ov)
            if sv.startswith(PUB) and not pub_rx.match(sv):
                rep['bad_publication_iris'] += 1
            if pv == PMX + 'relatedTrial' and not re.fullmatch(r'https://clinicaltrials\.gov/study/NCT\d{8}', o.value):
                integ['bad_trial_iris'].add(o.value)
            if anchors and isinstance(o, ox.Literal) and len(o.value) >= 60:
                v = o.value
                for k in range(0, len(v) - 23, 36):
                    hit = anchors.get(v[k:k + 24])
                    if hit and any(fr in v for fr in hit):
                        rep['abstract_leaks'] += 1
                        break
            if sampling and fam == 'publications':
                if pv == RDF + 'type' and o.value == PMX + 'Publication':
                    n_sampled += 1
                    sampling = n_sampled <= shacl_sample
                if sampling:
                    sample.append(t)
            elif fam == 'candidates' and n_cand_sampled < shacl_sample * 20:     # candidate shapes are checked too
                n_cand_sampled += 1
                sample.append(t)
        integ['evidence_without_machine_provenance'] += len(evidence_nodes - (machine_status & attributed))
        integ['regulatory_context_on_non_identifier_link'] += len(regctx - identifier_links)
        for sv, cls in types_of.items():
            if len(cls) > 1:
                integ['conflicting_types'].add(sv)
        if fam == 'provenance':
            typed_global |= typed
        deferred_refs |= {r for r in referenced - typed}     # provenance-level nodes (runs, catalogs) are resolved at the end
    integ['broken_references'] = {r for r in deferred_refs if r not in typed_global}
    integ['duplicate_publications'] = {p for p, fs in pub_files.items() if len(fs) > 1}
    runs_typed = {s_ for s_ in typed_global if s_.startswith(PMX + 'scraper-run/')}
    integ['publications_without_provenance'] = {p for p in pub_files if pub_derived.get(p) not in runs_typed}
    for sv, lvl in cand_nodes_level.items():
        stats['candidate_levels'][lvl] += 1
    rep['publications'] = len(pub_files)
    if state is not None:
        rdf_pmids = {int(pub_rx.match(p).group(1)) for p in pub_files if pub_rx.match(p)}
        cache_pmids = {pm for (pm,) in state.db.execute('SELECT pmid FROM records WHERE removed=0')}
        integ['stale_publications_not_in_cache'] = len(rdf_pmids - cache_pmids)
        integ['cache_publications_missing_from_rdf'] = len(cache_pmids - rdf_pmids)
        from . import rdfout, trials as trials_mod
        trials = trials_mod.Trials(cfg.ctgov_dir)
        buckets = sorted({pm % cfg.buckets for pm in cache_pmids})
        ids = _catalog_ids(cur)
        for b in random.Random(17).sample(buckets, min(rerender_buckets, len(buckets))):
            pubs = []
            for p in state.payloads(b):
                pubs += rdfout.publication(p, cfg.topic, ids['catalog'], ids['extra'], trials, cfg.reference_citations)[0]
            expected = sorted(set(pubs))
            actual = sorted(rdfout.read_lines(cur / f'publications-b{b:03d}.nt.gz'))
            if expected != actual:
                integ['rerender_mismatches'].append(dict(bucket=b, expected=len(expected), actual=len(actual)))
    rep['shacl'] = _shacl(sample)
    for k in ('undeclared_pmx', 'missing_fda_iris'):
        rep[k] = sorted(rep[k])[:50]
    integ_out = {k: (sorted(v)[:20] if isinstance(v, set) else v) for k, v in integ.items()}
    integ_out.update({k + '_count': len(v) for k, v in integ.items() if isinstance(v, set)})
    rep['integrity'] = integ_out
    integrity_ok = not any(len(v) if isinstance(v, (set, list)) else v for v in integ.values())
    rep['valid'] = not (rep['errors'] or rep['undeclared_pmx'] or rep['missing_fda_iris'] or rep['bad_publication_iris']
                        or rep['abstract_leaks'] or not rep['shacl']['conforms']) and integrity_ok
    rep['by_class'] = {k: v for k, v in stats['by_class'].most_common()}
    graph_stats = dict(publications=rep['publications'], triples=rep['triples'], files=rep['files'],
                       bytes=sum(p.stat().st_size for p in cur.rglob('*') if p.is_file()),
                       triples_by_family=dict(stats['triples_by_family']), by_class=dict(stats['by_class'].most_common()),
                       link_status=dict(stats['link_status']), candidate_levels=dict(stats['candidate_levels']),
                       top_predicates=dict(stats['by_predicate'].most_common(40)))
    atomic_json(cur / 'validation.json', rep)
    atomic_json(cur / 'stats.json', graph_stats)
    rep['stats'] = graph_stats
    return rep


def _catalog_ids(release):
    """FDA catalog / extra identities used in this release (read from the provenance graph)."""
    ids = dict(catalog='unknown', extra='none')
    for line in rdfout_lines(release / 'provenance.nt.gz'):
        m = re.match(r'<' + re.escape(PMX) + r'fda-catalog/([^>]+)> <' + re.escape(RDF) + 'type>', line)
        if m:
            v = m.group(1)
            if v.startswith('extra-'):
                ids['extra'] = v[len('extra-'):]
            else:
                ids['catalog'] = v
    return ids


def rdfout_lines(path):
    from . import rdfout
    return rdfout.read_lines(path)


def graph_stats(cfg, rdf_dir=None):
    cur = Path(rdf_dir) if rdf_dir else cfg.out / 'rdf' / 'current'
    if (cur / 'stats.json').exists():
        return json.loads((cur / 'stats.json').read_text())
    return validate(cfg, rdf_dir=cur)['stats']


def maude_check(cfg, rdf_dir=None):
    """Load our link/candidate triples + productCode/type/involvesDevice triples of the real FDA TTL into a temporary in-memory
    store (the FDA files are only read) and run every MAUDE relationship query."""
    import pyoxigraph as ox
    from .. import fdaprofile
    prof = fdaprofile.get(cfg.fda_profile)
    legacy = prof is fdaprofile.LEGACY and not cfg.fda_manifest
    if legacy and not cfg.fda_ttl_dir:
        raise ValueError('fda_ttl_dir is required for maude-check')
    ns = prof.ns
    store = ox.Store()
    cur = Path(rdf_dir) if rdf_dir else cfg.out / 'rdf' / 'current'
    keep = {PMX + p for p in ('mentionsProductCode', 'mentionsFdaRecord', 'candidateProductCode', 'candidateLevel', 'publication', 'maudeDevice',
                              'candidateMaudeDevice', 'citesMaudeReport')} | {RDF + 'type'}
    n_links = 0
    for f in sorted(cur.glob('publications-*.nt.gz')) + sorted(cur.glob('candidates-*.nt.gz')):
        with gzip.open(f, 'rb') as fh:
            quads = [ox.Quad(t.subject, t.predicate, t.object) for t in ox.parse(fh, format=ox.RdfFormat.N_TRIPLES) if t.predicate.value in keep]
        n_links += len(quads)
        store.extend(quads)
    if legacy:
        ttl = Path(cfg.fda_ttl_dir)
        sources = [(ttl / n, n == 'maude.ttl') for n in ('product_classification.ttl', 'maude.ttl', 'k510.ttl', 'pma.ttl', 'de_novo.ttl', 'hde.ttl')]
    else:                                   # manifest files (complete) + MAUDE SAMPLE files
        roles = fdaprofile.files_by_role(cfg, prof)
        sources = [(roles[r], False) for r in ('classification', 'k510', 'pma', 'hde') if r in roles]
        sources += [(m, True) for m in fdaprofile.sample_files(cfg)['maude']]
    loaded = []
    for path, is_maude in sources:
        if not path.exists():
            continue
        want = {ns + 'productCode', ns + 'supplementOf'} | ({RDF + 'type', ns + 'involvesDevice', ns + 'relatedK510Record', ns + 'relatedPMARecord'}
                                                           if is_maude else set())
        batch = []
        with open(path, 'rb') as fh:
            for t in ox.parse(fh, format=ox.RdfFormat.TURTLE):
                if t.predicate.value in want and not (t.predicate.value == RDF + 'type' and t.object.value != ns + 'MAUDEReport'):
                    batch.append(ox.Quad(t.subject, t.predicate, t.object))
                    if len(batch) >= 200000:
                        store.extend(batch)
                        batch = []
        store.extend(batch)
        loaded.append(str(path))
    results = {}
    queries = dict(MAUDE_QUERIES) if legacy else {**{k: v for k, v in MAUDE_QUERIES.items() if 'device' not in k}, **MAUDE_QUERIES_BMEDESIGN}
    queries = {k: v.replace(f'PREFIX ex: <{EX}>', f'PREFIX ex: <{ns}>') for k, v in queries.items()}
    for key, q in queries.items():
        rows = [(r[0].value, int(r['publications'].value), int(r['maude_reports'].value)) for r in store.query(q)]
        pub_q = q.split('SELECT', 1)[0] + 'SELECT DISTINCT ?pub WHERE {' + q.split('WHERE {', 1)[1].rsplit('}', 1)[0] + '}'
        pubs = {r['pub'].value for r in store.query(pub_q)}
        results[key] = dict(groups=len(rows), distinct_publications=len(pubs), maude_reports_reachable=sum(r[2] for r in rows),
                            top=rows[:10])
    scope = ('MAUDE coverage is that of maude.ttl in the FDA repository (a digest), not all of MAUDE.' if legacy else
             f'MAUDE here is a SAMPLE ({len(fdaprofile.sample_files(cfg)["maude"])} file(s)); report counts are not totals.')
    rep = dict(fda_profile=prof.name, link_triples_loaded=n_links, fda_files_read=loaded, results=results, queries=queries,
               note=scope + ' Category relationships (shared product code), record-linked reports and candidate device matches must not be read as '
                            'evidence that a publication discusses the device in a specific adverse-event report.')
    atomic_json(cur / 'maude-check.json', rep)
    return rep


def graphdb_check(cfg, rdf_dir=None):
    """GraphDB import readiness without touching any GraphDB: script syntax, named-graph/file consistency, a full load of the
    release into a temporary in-memory quad store (one named graph per file, like load-full.sh), and the example SPARQL queries."""
    import subprocess
    import time as _time
    import pyoxigraph as ox
    from . import rdfout
    cur = Path(rdf_dir) if rdf_dir else cfg.out / 'rdf' / 'current'
    rep = dict(release=str(cur.resolve()), problems=[])
    scripts = [cur / 'graphdb' / 'load-full.sh'] + sorted((cfg.out / 'rdf' / 'deltas').glob('*/apply-delta.sh'))
    for sc in scripts:
        r = subprocess.run(['bash', '-n', str(sc)], capture_output=True, text=True)
        if r.returncode:
            rep['problems'].append(f'{sc.name}: {r.stderr.strip()}')
    rep['scripts_checked'] = len(scripts)
    load = (cur / 'graphdb' / 'load-full.sh').read_text()
    files = sorted(cur.glob('*.nt.gz'))
    for f in files:
        if f.name not in load:
            rep['problems'].append(f'{f.name} not referenced by load-full.sh')
    manifest = json.loads((cur / 'manifest.json').read_text())
    store, t0, loaded = ox.Store(), _time.monotonic(), 0
    for f in files:
        g = ox.NamedNode(rdfout.graph_name(cfg.topic, f.name[:-len('.nt.gz')]))
        with gzip.open(f, 'rb') as fh:
            quads = [ox.Quad(t.subject, t.predicate, t.object, g) for t in ox.parse(fh, format=ox.RdfFormat.N_TRIPLES)]
        store.extend(quads)
        loaded += len(quads)
    with open(cur / 'ontology' / 'pmx.ttl', 'rb') as fh:
        store.extend([ox.Quad(t.subject, t.predicate, t.object, ox.NamedNode(rdfout.graph_name(cfg.topic, 'ontology')))
                      for t in ox.parse(fh, format=ox.RdfFormat.TURTLE)])
    rep.update(files=len(files), triples_loaded=loaded, manifest_triples=manifest.get('triples'), load_seconds=round(_time.monotonic() - t0, 1),
               largest_file_mib=round(max(f.stat().st_size for f in files) / 2 ** 20, 2) if files else 0)
    if manifest.get('triples') is not None and loaded != manifest['triples']:
        rep['problems'].append(f"loaded {loaded} triples but manifest says {manifest['triples']}")
    q = {'publications_per_graph_family': 'SELECT (STRBEFORE(STRAFTER(STR(?g), ":scraper:"), "-b") AS ?family) (COUNT(DISTINCT ?p) AS ?n) WHERE { GRAPH ?g { ?p a <http://medicaldevice.com/ontology/pubmed/Publication> } } GROUP BY ?g ORDER BY ?family LIMIT 3',
         'endpoints_by_device_type': 'PREFIX pmx: <http://medicaldevice.com/ontology/pubmed/> SELECT ?dt ?ep (COUNT(DISTINCT ?p) AS ?n) WHERE { ?p pmx:studiesDeviceType ?dt ; pmx:evaluatesEndpoint ?ep } GROUP BY ?dt ?ep ORDER BY DESC(?n) LIMIT 5',
         'link_statuses': 'PREFIX pmx: <http://medicaldevice.com/ontology/pubmed/> SELECT ?status (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?x pmx:linkStatus ?status } } GROUP BY ?status',
         'labels_from_ontology_graph': 'PREFIX pmx: <http://medicaldevice.com/ontology/pubmed/> PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#> SELECT ?label (COUNT(DISTINCT ?p) AS ?n) WHERE { ?p pmx:usesModelSystem ?m . ?m rdfs:label ?label } GROUP BY ?label ORDER BY DESC(?n) LIMIT 5'}
    rep['queries'] = {}
    for name, text in q.items():
        try:
            # GraphDB answers queries without GRAPH over all statements; emulate that with the union default graph
            rep['queries'][name] = [[x.value for x in row] for row in store.query(text, use_default_graph_as_union=True)]
        except Exception as exc:           # a query that fails to run is an import-readiness problem
            rep['problems'].append(f'query {name}: {exc}')
    rep['ready'] = not rep['problems']
    atomic_json(cur / 'graphdb-check.json', rep)
    return rep
