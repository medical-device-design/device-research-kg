"""Regression tests for the pmx 2.0.0 / extractor 2.5 update (MIGRATION_PMX_2.md). Fixtures are SYNTHETIC.

Covers, for both RDF generators (mdkg.scraperkg.rdfout and mdkg.rdf):
  * identifier case handling, PMA/HDE supplement parsing, unresolved reporting, no supplement substituted for a bare number
  * reference-list FDA citations: separate relationship, disabled by default, never device evidence or a device link
  * derived MAUDE device matches (no publication -> MAUDE device edge)
  * regulatoryContext has no domain: RDFS inference never turns a product-code category into an identifier link
  * trial links and registry verification shaped identically by both generators
  * machine-extracted findings carry status + software-agent version
"""
import gzip
import importlib.util
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import rdflib
from rdflib.namespace import RDF

from mdkg import fdacatalog, identifiers
from mdkg import config as mconfig
from mdkg.config import RESOURCES
from mdkg.scraperkg import build, config, extract, fdaextra

ROOT = Path(__file__).resolve().parents[1]
SFIX = Path(__file__).parent / 'fixtures_scraperkg'
MFIX = Path(__file__).parent / 'fixtures_mdkg'
PMX = 'http://medicaldevice.com/ontology/pubmed/'
ONTO = ROOT / 'resources' / 'ontology' / 'pmx.ttl'
SHAPES = ROOT / 'resources' / 'ontology' / 'pmx-shapes.ttl'
FDA_REF = ('<Reference><Citation>U.S. Food and Drug Administration. 510(k) Premarket Notification K123456. '
           'https://www.accessdata.fda.gov/cdrh_docs/pdf12/K123456.pdf</Citation></Reference>'
           '<Reference><Citation>Smith J. J Clin Dent. doi:10.17796/jcpd.36.3.h827442j74862742.</Citation></Reference>')


# ---------------------------------------------------------------- fixtures
def _refresh(run_dir):
    import hashlib
    m = json.loads((run_dir / 'manifest.json').read_text())
    m['files'] = [dict(f, bytes=(run_dir / f['file']).stat().st_size, sha256=hashlib.sha256((run_dir / f['file']).read_bytes()).hexdigest())
                  for f in m['files']]
    (run_dir / 'manifest.json').write_text(json.dumps(m))


@pytest.fixture
def scfg(tmp_path):
    data = tmp_path / 'scraper-data'
    shutil.copytree(SFIX / 'data', data)
    cat = tmp_path / 'catalog'
    fdacatalog.build(SimpleNamespace(fda_ttl_dir=str(SFIX / 'fda_ttl'), fda_files=['k510.ttl', 'product_classification.ttl'], fda_dir=cat))
    fdaextra.build(SFIX / 'fda_ttl', cat)
    return config.ScraperKGConfig(scraper_data_dir=str(data), out_dir=str(tmp_path / 'out'), fda_catalog_dir=str(cat), fda_ttl_dir=str(SFIX / 'fda_ttl'),
                                  workers=1, buckets=4, reserve_free_gib=1, max_out_gib=1, processed_quiet_seconds=0).validate()


def _with_reference_list(scfg):
    """A new scraper run in which PMID 930000004 has a reference list citing FDA 510(k) K123456 (and a DOI that looks like H827442)."""
    topic = Path(scfg.scraper_data_dir) / 'raw' / 'in_vitro'
    shutil.copytree(topic / '20260111-020000', topic / '20260125-020000')
    p = topic / '20260125-020000' / 'efetch-00001.xml'
    head, tail = p.read_text().split('<PMID Version="1">930000004</PMID>', 1)
    tail = tail.replace('</PubmedData>', f'<ReferenceList>{FDA_REF}</ReferenceList></PubmedData>', 1)
    p.write_text(head + '<PMID Version="1">930000004</PMID>' + tail)
    _refresh(topic / '20260125-020000')


try:
    import duckdb  # noqa: F401  (bulk engine; absent in the minimal graph-builder environment)
    HAS_DUCKDB = True
except ImportError:
    HAS_DUCKDB = False
bulk_only = pytest.mark.skipif(not HAS_DUCKDB, reason='bulk engine (duckdb) not installed')


@pytest.fixture
def mcfg(tmp_path):
    if not HAS_DUCKDB:
        yield None          # tests that combine both generators then check the scraper path only
        return
    from mdkg import ingest
    ingest._DETECTOR = None
    c = mconfig.Config(data_dir=str(tmp_path / 'data'), fda_ttl_dir=str(MFIX / 'fda'), fda_files=['k510.ttl', 'pma.ttl', 'other.ttl'],
                       reserve_free_gib=1, max_data_gib=5, workers=1).validate()
    c.ensure_dirs()
    fdacatalog.build(c)
    ingest._DETECTOR = None
    yield c
    ingest._DETECTOR = None


def _bulk(mcfg, tmp_path, monkeypatch, with_ctgov=True):
    from mdkg import ctgov, ingest, link
    base = (MFIX / 'baseline.xml').read_text()
    marker = '<ArticleId IdType="pubmed">910000004</ArticleId></ArticleIdList></PubmedData>'
    assert marker in base
    x = tmp_path / 'baseline-refs.xml'
    x.write_text(base.replace(marker, marker.replace('</PubmedData>', f'<ReferenceList>{FDA_REF}</ReferenceList></PubmedData>')))
    ingest.ingest_local(mcfg, [x, MFIX / 'update.xml'])
    if with_ctgov:
        study = json.loads((MFIX / 'ctgov.json').read_text())['studies'][0]
        monkeypatch.setattr(ctgov, 'fetch_pages', lambda http, params, mode, max_pages=None: iter([ctgov.parse_study(study, mode)]))
        ctgov.run(mcfg)
    link.run(mcfg)


def _ctgov_cache(path, ncts):
    import pyarrow as pa
    import pyarrow.parquet as pq
    rows = [dict(nct=n, title=f'SYNTHETIC trial {n}', official_title=None, status='COMPLETED', study_type='INTERVENTIONAL', phases=['NA'],
                 start_date=None, last_update='2025-01-01', sponsor='Acme', sponsor_class='INDUSTRY', collaborators=[], is_fda_regulated_device=True,
                 is_fda_regulated_drug=False, org_study_id=None, secondary_ids=[], has_device_intervention=True, fetched_at='2026-01-01T00:00:00Z',
                 fetch_mode='targeted') for n in ncts]
    (path / 'studies').mkdir(parents=True)
    from mdkg.ctgov import SCHEMAS
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMAS['studies']), path / 'studies' / 'data.parquet')


def _bulk_export(mcfg, tmp_path, monkeypatch, **kw):
    """Lines of a bulk-engine export of the same synthetic fixtures, or None without duckdb."""
    if mcfg is None:
        return None
    from mdkg import rdf
    _bulk(mcfg, tmp_path, monkeypatch, **kw)
    rdf.export(mcfg, scope='all', out_dir=tmp_path / 'bulk')
    return _lines(tmp_path / 'bulk')


def _lines(folder, prefix=''):
    out = []
    for f in sorted(Path(folder).glob(f'{prefix}*.nt.gz')):
        with gzip.open(f, 'rt') as fh:
            out += fh.read().splitlines()
    return out


def _graph(lines):
    g = rdflib.Graph()
    g.parse(data='\n'.join(lines) + '\n', format='nt')
    return g


def _q(mcfg, sql):
    from mdkg import index
    return index.connect(mcfg).execute(sql).fetchall()


# ---------------------------------------------------------------- 2: case handling
@pytest.mark.parametrize('text,expect', [
    ('Product code: NIQ (FDA)', [('product-code', 'NIQ')]),
    ('PRODUCT CODE NIQ', [('product-code', 'NIQ')]),
    ('product code for the device', []),                                   # lowercase words are never codes
    ('cleared under FDA 510(k) k192764', [('510k', 'K192764')]),           # lowercase prefix + regulatory context
    ('see doi 10.1000/abc.k192764x', []),                                  # lowercase prefix without context (DOI-like)
    ('K192764 was used', [('510k', 'K192764')]),                           # upper case needs no context to be detected
])
def test_identifier_case_handling(text, expect):
    got = [(m['scheme'], m['value']) for m in identifiers.extract(text, 'abstract') if m['scheme'] in ('510k', 'product-code')]
    assert got == expect


# ---------------------------------------------------------------- 3: supplement parsing
@pytest.mark.parametrize('text,value,supp', [
    ('PMA P020050/S012', 'P020050', 'S012'), ('PMA P020050-S012', 'P020050', 'S012'), ('PMA P020050 S12', 'P020050', 'S012'),
    ('PMA P020050/S-012', 'P020050', 'S012'), ('PMA P020050, S012', 'P020050', 'S012'), ('PMA P020050', 'P020050', None),
    ('HDE H980008/S014', 'H980008', 'S014'), ('HDE H980008 s14', 'H980008', 'S014'),
])
def test_supplement_parsing(text, value, supp):
    m = [m for m in identifiers.extract(text, 'abstract') if m['scheme'] in ('pma', 'hde')]
    assert [(x['value'], x['supplement']) for x in m] == [(value, supp)]


# ---------------------------------------------------------------- 4 + 5: resolution (scraper path and bulk path agree)
CAT = [dict(iri='urn:p1', scheme='pma', number='P111111', supplement=None, record_class='PMARecord'),
       dict(iri='urn:p1s1', scheme='pma', number='P111111', supplement='S001', record_class='PMARecord'),
       dict(iri='urn:p2s1', scheme='pma', number='P222222', supplement='S001', record_class='PMARecord'),    # no base record
       dict(iri='urn:p2s2', scheme='pma', number='P222222', supplement='S002', record_class='PMAChangeMemo')]
CASES = [  # (mention value, supplement) -> (fda_iri, status, reason, method)
    (('P111111', None), ('urn:p1', 'asserted', None, 'exact-identifier')),
    (('P111111', 'S001'), ('urn:p1s1', 'asserted', None, 'exact-identifier')),
    (('P111111', 'S099'), ('urn:p1', 'asserted', 'supplement-not-in-catalog', 'exact-identifier-base-record')),
    (('P222222', None), (None, 'unresolved', 'base-record-not-in-catalog', 'exact-identifier')),          # never urn:p2s1
    (('P222222', 'S099'), (None, 'unresolved', 'supplement-not-in-catalog', 'exact-identifier')),         # was silently dropped
    (('P333333', None), (None, 'unresolved', 'number-not-in-catalog', 'exact-identifier')),
]


def _mention(value, supp, location='abstract'):
    return dict(scheme='pma', value=value, supplement=supp, location=location, context=True, start=0)


def test_resolution_rules_scraper_path():
    cat = SimpleNamespace(by_number={}, product_codes={})
    for r in CAT:
        cat.by_number.setdefault((r['scheme'], r['number']), []).append(dict(r, trade_name=None, device_name='X', applicant=None, product_code='ABC'))
    for (value, supp), (iri, status, reason, method) in CASES:
        [lk] = extract.fda_links([_mention(value, supp)], cat)
        assert (lk['fda_iri'], lk['status'], lk['reason'], lk['method']) == (iri, status, reason, method), (value, supp)


@bulk_only
def test_resolution_rules_bulk_path_match_scraper_path():
    import duckdb
    from mdkg import link
    con = duckdb.connect()
    con.execute('CREATE TABLE fda_records(iri VARCHAR, scheme VARCHAR, number VARCHAR, supplement VARCHAR, record_class VARCHAR, device_name VARCHAR, '
                'trade_name VARCHAR, applicant VARCHAR, product_code VARCHAR)')
    con.executemany('INSERT INTO fda_records VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?)', [(r['iri'], r['scheme'], r['number'], r['supplement'],
                                                                                         r['record_class'], 'X', 'ABC') for r in CAT])
    con.execute('CREATE TABLE fda_product_codes(code VARCHAR, canonical_iri VARCHAR, device_name VARCHAR)')
    con.execute('CREATE TABLE regids(pmid BIGINT, scheme VARCHAR, value VARCHAR, supplement VARCHAR, location VARCHAR, context BOOLEAN)')
    con.executemany('INSERT INTO regids VALUES (?, ?, ?, ?, ?, ?)', [(i, 'pma', v, s, 'abstract', True) for i, ((v, s), _) in enumerate(CASES)])
    got = {r[0]: (r[6], r[12], r[15], r[14]) for r in con.execute(link.LINK_SQL).fetchall()}
    for i, (_, expect) in enumerate(CASES):
        assert got[i] == expect, CASES[i]


# ---------------------------------------------------------------- reference-list citations
def test_reference_citation_extraction_rules():
    refs = identifiers.extract_references([(1, 'FDA. 510(k) K123456. https://www.accessdata.fda.gov/cdrh_docs/pdf12/K123456.pdf'),
                                           (2, 'Smith J. doi:10.17796/jcpd.36.3.h827442j74862742.'),        # no FDA context -> ignored
                                           (3, 'Summary of Safety and Effectiveness Data P130021/S058. FDA; 2014.'),
                                           (4, 'NCT01234567 trial results. FDA.')])                         # NCT in references ignored
    assert [(m['scheme'], m['value'], m['supplement'], m['location']) for m in refs] == [
        ('510k', 'K123456', None, 'reference:1'), ('pma', 'P130021', 'S058', 'reference:3')]


def test_reference_identifiers_are_not_device_evidence():
    from mdkg import detect
    det = detect.Detector(RESOURCES / 'vocab' / 'device-mesh-2026.json')
    rec = dict(pmid=1, title='A hydrogel study', kind='article')
    base = dict(mesh=[], keywords=[], databanks=[], ids=[], authors=[], pubtypes=[])
    rows0, ids0, _, score0, _, _ = det.detect(rec, dict(base), 'Cells were cultured.')
    rows1, ids1, _, score1, _, _ = det.detect(rec, dict(base, ref_citations=[(1, 'FDA 510(k) K123456 https://www.accessdata.fda.gov/x.pdf')]),
                                              'Cells were cultured.')
    assert score0 == score1 and rows0 == rows1                       # citing an FDA document is not device evidence
    assert [(m['value'], m['location']) for m in ids1 if m not in ids0] == [('K123456', 'reference:1')]


def test_reference_citations_scraper_path_disabled_by_default_then_enabled(scfg):
    _with_reference_list(scfg)
    build.build(scfg)
    links = [r for r in build_table(scfg, 'fda_links') if r['pmid'] == 930000004]
    assert [(r['value'], r['status'], r['location']) for r in links if r['status'] == 'reference-citation'] == [('K123456', 'reference-citation', 'reference:1')]
    assert not any(r['value'] == 'H827442' for r in links)
    off = _lines(scfg.out / 'rdf' / 'current')
    assert not any('FdaReferenceCitation' in x or 'citesFdaDocument' in x for x in off)
    direct_off = sum('mentionsFdaRecord>' in x for x in off)
    scfg.reference_citations = True
    rep = build.build(scfg)                                          # identity changes -> re-render
    assert rep['validation']['valid'], rep['validation']
    on = _lines(scfg.out / 'rdf' / 'current')
    g = _graph(on)
    cites = list(g.subjects(RDF.type, rdflib.URIRef(PMX + 'FdaReferenceCitation')))
    assert len(cites) == 1
    n = cites[0]
    assert str(g.value(n, rdflib.URIRef(PMX + 'linkStatus'))) == 'cited-in-references'
    assert str(g.value(n, rdflib.URIRef(PMX + 'evidenceLocation'))) == 'reference:1'
    assert str(g.value(n, rdflib.URIRef(PMX + 'fdaRecord'))) == 'http://medicaldevice.com/ontology/k510/k123456'
    assert g.value(n, rdflib.URIRef('http://www.w3.org/ns/prov#wasAttributedTo')) is not None
    assert sum('mentionsFdaRecord>' in x for x in on) == direct_off  # direct device-link counts are not inflated
    assert not g.value(n, RDF.type) == rdflib.URIRef(PMX + 'FdaIdentifierLink')


@bulk_only
def test_reference_citations_bulk_path_disabled_by_default_then_enabled(mcfg, tmp_path, monkeypatch):
    from mdkg import rdf
    _bulk(mcfg, tmp_path, monkeypatch, with_ctgov=False)
    rows = _q(mcfg, "SELECT pmid, value, status, location, method FROM fda_links WHERE status = 'reference-citation'")
    assert rows == [(910000004, 'K123456', 'reference-citation', 'reference:1', 'exact-identifier-in-reference')]
    assert not _q(mcfg, "SELECT 1 FROM fda_links WHERE value = 'H827442'")
    rdf.export(mcfg, scope='all', out_dir=tmp_path / 'off')
    off = _lines(tmp_path / 'off')
    assert not any('FdaReferenceCitation' in x or 'citesFdaDocument' in x for x in off)
    mcfg.rdf_reference_citations = True
    rdf.export(mcfg, scope='all', out_dir=tmp_path / 'on')
    on = _lines(tmp_path / 'on')
    assert sum('FdaReferenceCitation>' in x for x in on) == 1 and sum('mentionsFdaRecord>' in x for x in on) == sum('mentionsFdaRecord>' in x for x in off)
    assert '<https://pubmed.ncbi.nlm.nih.gov/910000004/> <http://medicaldevice.com/ontology/pubmed/citesFdaDocument> <http://medicaldevice.com/ontology/k510/k123456> .' in on
    assert rdf.validate(mcfg, rdf_dir=tmp_path / 'on')['valid']


def build_table(c, name):
    import pyarrow.parquet as pq
    p = c.out / 'tables' / f'{name}.parquet'
    return pq.read_table(p).to_pylist() if p.exists() else []


# ---------------------------------------------------------------- 1: derived MAUDE matches
def test_maude_device_association_is_a_derived_match(scfg):
    build.build(scfg)
    lines = _lines(scfg.out / 'rdf' / 'current', 'publications')
    g = _graph(lines)
    assert not any('mentionsMaudeDevice' in x or 'MaudeDeviceLink' in x for x in lines)
    matches = list(g.subjects(RDF.type, rdflib.URIRef(PMX + 'MaudeDeviceMatch')))
    assert matches
    for m in matches:
        assert str(g.value(m, rdflib.URIRef(PMX + 'linkStatus'))) == 'derived'
        pub, via = g.value(m, rdflib.URIRef(PMX + 'publication')), g.value(m, rdflib.URIRef(PMX + 'viaFdaRecord'))
        assert (pub, rdflib.URIRef(PMX + 'mentionsFdaRecord'), via) in g          # derived from an asserted identifier link
    # the paper is never connected straight to a MAUDE device or report (only citesMaudeReport for a cited report number)
    pubs = set(g.subjects(RDF.type, rdflib.URIRef(PMX + 'Publication')))
    for s, p, o in g:
        if s in pubs and str(o).startswith('http://medicaldevice.com/resource/'):
            assert str(p) == PMX + 'citesMaudeReport', (p, o)


# ---------------------------------------------------------------- 2: inference behaviour (both generators)
def _disjoint_members(onto):
    OWL = rdflib.Namespace('http://www.w3.org/2002/07/owl#')
    node = next(onto.subjects(RDF.type, OWL.AllDisjointClasses))
    return set(rdflib.collection.Collection(onto, onto.value(node, OWL.members)))


def _rdfs_closure(lines, extra_ontology=''):
    import owlrl
    g = rdflib.Graph()
    g.parse(ONTO)
    if extra_ontology:
        g.parse(data=extra_ontology, format='turtle')
    g.parse(data='\n'.join(lines) + '\n', format='nt')
    owlrl.DeductiveClosure(owlrl.RDFS_Semantics).expand(g)
    return g


def _violations(g, members):
    out = []
    for s in set(g.subjects(RDF.type, None)):
        types = set(g.objects(s, RDF.type)) & members
        if len(types) > 1:
            out.append((s, types))
    return out


def test_rdfs_inference_keeps_link_kinds_apart_in_both_generators(scfg, mcfg, tmp_path, monkeypatch):
    members = _disjoint_members(rdflib.Graph().parse(ONTO))
    build.build(scfg)
    bulk = _bulk_export(mcfg, tmp_path, monkeypatch)
    assert bulk is None or any('ProductCodeMention>' in x for x in bulk)  # the case that used to be re-typed
    for lines in filter(None, (_lines(scfg.out / 'rdf' / 'current'), bulk)):
        assert _violations(_rdfs_closure(lines), members) == []


def test_regulatory_context_never_retypes_a_category_mention():
    members = _disjoint_members(rdflib.Graph().parse(ONTO))
    node = '<http://medicaldevice.com/ontology/pubmed/fdalink/x>'
    lines = [f'{node} <{RDF}type> <{PMX}ProductCodeMention> .', f'{node} <{PMX}regulatoryContext> "true"^^<http://www.w3.org/2001/XMLSchema#boolean> .']
    g = _rdfs_closure(lines)
    assert (rdflib.URIRef(node[1:-1]), RDF.type, rdflib.URIRef(PMX + 'FdaIdentifierLink')) not in g
    # sensitivity check: the pmx 1.x domain declaration reproduces the old problem, and the checker catches it
    old = _rdfs_closure(lines, f'<{PMX}regulatoryContext> <http://www.w3.org/2000/01/rdf-schema#domain> <{PMX}FdaIdentifierLink> .')
    assert _violations(old, members)


# ---------------------------------------------------------------- 3: trial links identical across generators
def test_trial_link_status_and_registry_verification_consistent(scfg, mcfg, tmp_path, monkeypatch):
    topic = Path(scfg.scraper_data_dir) / 'raw' / 'in_vitro'
    shutil.copytree(topic / '20260111-020000', topic / '20260125-020000')
    p = topic / '20260125-020000' / 'efetch-00001.xml'
    p.write_text(p.read_text().replace('platelet adhesion were assessed in vitro.', 'platelet adhesion were assessed in vitro (NCT01234567, NCT07654321).', 1))
    _refresh(topic / '20260125-020000')
    _ctgov_cache(tmp_path / 'ctgov', ['NCT01234567'])
    scfg.ctgov_dir = str(tmp_path / 'ctgov')
    build.build(scfg)
    for lines in filter(None, (_lines(scfg.out / 'rdf' / 'current'), _bulk_export(mcfg, tmp_path, monkeypatch))):
        g = _graph(lines)
        tls = list(g.subjects(RDF.type, rdflib.URIRef(PMX + 'TrialLink')))
        assert tls
        for n in tls:
            assert [str(o) for o in g.objects(n, rdflib.URIRef(PMX + 'linkStatus'))] == ['asserted']
            assert {str(p) for p in g.predicates(n)} >= {str(RDF.type), PMX + 'publication', PMX + 'trial', PMX + 'matchMethod', PMX + 'linkStatus'}
        trials = set(g.subjects(RDF.type, rdflib.URIRef(PMX + 'ClinicalTrial')))
        assert trials == {g.value(n, rdflib.URIRef(PMX + 'trial')) for n in tls}       # every linked study is typed
        for t in trials:
            vals = [o.toPython() for o in g.objects(t, rdflib.URIRef(PMX + 'registryVerified'))]
            assert len(vals) == 1 and isinstance(vals[0], bool)                          # cache consulted -> exactly one boolean


# ---------------------------------------------------------------- 4: machine-extracted provenance
def test_machine_extracted_findings_have_status_and_agent(scfg, mcfg, tmp_path, monkeypatch):
    build.build(scfg)
    PROV = rdflib.Namespace('http://www.w3.org/ns/prov#')
    for lines in filter(None, (_lines(scfg.out / 'rdf' / 'current'), _bulk_export(mcfg, tmp_path, monkeypatch, with_ctgov=False))):
        g = _graph(lines)
        ev = {s for c in ('ExtractionEvidence', 'DeviceEvidence', 'DeviceMention') for s in g.subjects(RDF.type, rdflib.URIRef(PMX + c))}
        assert ev
        for e in ev:
            assert str(g.value(e, rdflib.URIRef(PMX + 'linkStatus'))) == 'machine-extracted'
            agent = g.value(e, PROV.wasAttributedTo)
            assert (agent, RDF.type, PROV.SoftwareAgent) in g and g.value(agent, rdflib.URIRef(PMX + 'softwareVersion')) is not None
    # scraper path: every rule-based finding edge has a matching evidence node
    g = _graph(_lines(scfg.out / 'rdf' / 'current'))
    sub = {p for p in rdflib.Graph().parse(ONTO).subjects(rdflib.RDFS.subPropertyOf, rdflib.URIRef(PMX + 'machineExtractedFinding'))}
    assert rdflib.URIRef(PMX + 'usesMethod') in sub
    for s, p, o in g:
        if p in sub:
            assert any(g.value(e, rdflib.URIRef(PMX + 'extractedConcept')) == o for e in g.objects(s, rdflib.URIRef(PMX + 'extractionEvidence'))), (s, p, o)


# ---------------------------------------------------------------- ontology / shapes
def test_generated_ontology_matches_committed_file(tmp_path):
    spec = importlib.util.spec_from_file_location('build_pmx', ROOT / 'scripts' / 'build_pmx_ontology.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.OUT = tmp_path / 'pmx.ttl'
    mod.main()
    assert mod.OUT.read_text() == ONTO.read_text()
    g = rdflib.Graph().parse(ONTO)
    OWL = rdflib.Namespace('http://www.w3.org/2002/07/owl#')
    assert str(g.value(rdflib.URIRef(PMX), OWL.versionInfo)) == '2.0.0'
    assert g.value(rdflib.URIRef(PMX + 'regulatoryContext'), rdflib.RDFS.domain) is None
    assert (rdflib.URIRef(PMX + 'mentionsMaudeDevice'), OWL.deprecated, rdflib.Literal(True)) in g


def test_shapes_reject_v1_patterns_and_accept_v2_output(scfg):
    import pyshacl
    shapes = rdflib.Graph().parse(SHAPES)
    build.build(scfg)
    ok = _graph(_lines(scfg.out / 'rdf' / 'current'))
    conforms, _, text = pyshacl.validate(ok, shacl_graph=shapes)
    assert conforms, text
    bad = [
        f'<https://pubmed.ncbi.nlm.nih.gov/1/> <{PMX}mentionsMaudeDevice> <http://medicaldevice.com/resource/device/x> .',
        f'<{PMX}maudedevicelink/x> <{RDF}type> <{PMX}MaudeDeviceLink> .',
        f'<{PMX}fdalink/y> <{RDF}type> <{PMX}ProductCodeMention> .',
        f'<{PMX}fdalink/y> <{PMX}regulatoryContext> "true"^^<http://www.w3.org/2001/XMLSchema#boolean> .',
        f'<{PMX}triallink/z> <{RDF}type> <{PMX}TrialLink> .',
    ]
    conforms, report, _ = pyshacl.validate(_graph(bad), shacl_graph=shapes)
    assert not conforms
    focus = {str(o) for o in report.objects(None, rdflib.URIRef('http://www.w3.org/ns/shacl#focusNode'))}
    assert {f'{PMX}maudedevicelink/x', f'{PMX}fdalink/y', f'{PMX}triallink/z', 'https://pubmed.ncbi.nlm.nih.gov/1/'} <= focus


@bulk_only
def test_bulk_evidence_keeps_the_detector_version_that_produced_it(mcfg, tmp_path, monkeypatch):
    """A partition ingested by an older detector stays attributed to that version, also after `reprocess` re-queues it."""
    from mdkg import ingest, rdf
    _bulk(mcfg, tmp_path, monkeypatch, with_ctgov=False)
    led = ingest.Ledger(mcfg)
    name = led.rows("status = 'done'")[0]['name']
    led.db.execute("UPDATE files SET detector = '1.1', status = 'pending' WHERE name = ?", (name,))     # as after reprocess --stale
    led.db.commit()
    rdf.export(mcfg, scope='all', out_dir=tmp_path / 'bulk-old')
    lines = _lines(tmp_path / 'bulk-old')
    assert any('/agent/device-detector/1.1>' in x for x in lines)
    assert any('<http://medicaldevice.com/ontology/pubmed/agent/device-detector/1.1> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> '
               '<http://www.w3.org/ns/prov#SoftwareAgent>' in x for x in lines)
