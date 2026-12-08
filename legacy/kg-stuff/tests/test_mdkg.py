"""Tests for the Parquet/DuckDB engine (src/mdkg). Fixtures under tests/fixtures_mdkg are SYNTHETIC."""
import csv
import gzip
import json
import shutil
from pathlib import Path

import pytest

from mdkg import config, ctgov, detect, evaluate, fdacatalog, identifiers, index, ingest, lexicon, link, pubtator, rdf
from mdkg.util import StorageGuard, StorageLimit

FIX = Path(__file__).parent / 'fixtures_mdkg'


@pytest.fixture
def cfg(tmp_path):
    ingest._DETECTOR = None  # detector caches the FDA dictionary per process
    c = config.Config(data_dir=str(tmp_path / 'data'), fda_ttl_dir=str(FIX / 'fda'),
                      fda_files=['k510.ttl', 'pma.ttl', 'other.ttl'], reserve_free_gib=1, max_data_gib=5, workers=1).validate()
    c.ensure_dirs()
    yield c
    ingest._DETECTOR = None


def built(cfg, with_fda=True):
    if with_fda:
        fdacatalog.build(cfg)
    ingest._DETECTOR = None
    return cfg


def q(cfg, sql):
    return index.connect(cfg).execute(sql).fetchall()


# ---------------------------------------------------------------- parsing / baseline
def test_baseline_parsing_extracts_metadata(cfg):
    built(cfg)
    stats = ingest.ingest_local(cfg, [FIX / 'baseline.xml'])[0]
    assert stats['records'] == 5 and stats['quarantined'] == 1        # 6 elements, one invalid PMID
    a = dict(zip(['title', 'doi', 'pmcid', 'year', 'month', 'nlm', 'status', 'lang', 'has_abs'],
                 q(cfg, "SELECT title, doi, pmcid, pub_year, pub_month, nlm_unique_id, citation_status, languages, has_abstract FROM articles WHERE pmid=910000001")[0]))
    assert a['doi'] == '10.9999/jsc.2023.001' and a['pmcid'] == 'PMC9000001' and a['year'] == 2023 and a['month'] == 3
    assert a['nlm'] == '9999999' and a['status'] == 'MEDLINE' and a['lang'] == ['eng'] and a['has_abs']
    au = q(cfg, 'SELECT pos, last, orcid, affiliations FROM authors WHERE pmid=910000001 ORDER BY pos')
    assert au[0][1] == 'Doe' and au[0][2] == '0000-0002-1825-0097' and 'Synthetic University' in au[0][3][0]
    mesh = q(cfg, 'SELECT ui, major, q_uis FROM mesh WHERE pmid=910000001 ORDER BY pos')
    assert mesh[0] == ('D054855', True, ['Q000009'])
    assert q(cfg, 'SELECT grant_id, agency FROM grants')[0] == ('R01 HL000001', 'NHLBI NIH HHS')
    assert q(cfg, "SELECT accession FROM databanks")[0][0] == 'NCT01234567'
    assert q(cfg, "SELECT value FROM refs WHERE pmid=910000001")[0][0] == '910000002'
    assert q(cfg, "SELECT year(pub_date) FROM articles WHERE pmid=910000002")[0][0] == 2022   # MedlineDate "2022 Spring"


def test_malformed_record_quarantined_not_fatal(cfg):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml'])
    rows = q(cfg, 'SELECT error FROM raw_quarantine')
    assert len(rows) == 1 and 'PMID' in rows[0][0]


def test_duplicate_pmid_within_file_keeps_last(cfg):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml'])
    rows = q(cfg, 'SELECT title FROM articles WHERE pmid=910000004')
    assert len(rows) == 1 and 'second version' in rows[0][0]


def test_update_revision_and_deletion(cfg):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml', FIX / 'update.xml'])
    titles = dict(q(cfg, 'SELECT pmid, title FROM articles'))
    assert titles[910000003].startswith('REVISED')
    assert 910000002 not in titles and 910000005 in titles
    assert q(cfg, 'SELECT pmid FROM deleted') == [(910000002,)]
    # child tables follow the current version only
    assert q(cfg, 'SELECT ui FROM mesh WHERE pmid=910000003') == [('D006435',)]


def test_reprocessing_is_idempotent(cfg):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml', FIX / 'update.xml'])
    before = q(cfg, 'SELECT count(*), sum(pmid) FROM articles')
    ingest.ingest_local(cfg, [FIX / 'baseline.xml', FIX / 'update.xml'])
    assert q(cfg, 'SELECT count(*), sum(pmid) FROM articles') == before
    assert q(cfg, 'SELECT count(*) FROM raw_articles')[0][0] == 7  # 5 + 2, partitions replaced not appended


def test_eutils_overlay_never_overrides_file_records(cfg):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml'])
    # an overlay (negative src_order) with an older copy must not win
    ledger = ingest.Ledger(cfg)
    ledger.db.execute("INSERT INTO files(name, kind, src_order, url) VALUES('eutils-test', 'eutils', -999999, 'x')")
    ledger.db.commit()
    xml = (FIX / 'update.xml').read_text().replace('REVISED', 'OVERLAY')
    p = Path(cfg.tmp_dir) / 'overlay.xml'
    p.write_text(xml)
    ingest.parse_to_partition(cfg, p, 'eutils-test', -999999)
    assert not q(cfg, "SELECT title FROM articles WHERE pmid=910000003")[0][0].startswith('OVERLAY')


# ---------------------------------------------------------------- checkpoints / storage / scope
def test_interrupted_partition_is_discarded_and_rerun(cfg, monkeypatch):
    built(cfg)
    ledger = ingest.Ledger(cfg)
    ledger.upsert_listing([dict(name='pubmed26n0001.xml.gz', kind='baseline', src_order=260001, url='file://fixture')])
    ledger.set('pubmed26n0001.xml.gz', status='running')            # crashed run
    junk = cfg.index_dir / '_tmp' / 'pubmed26n0001.xml.gz'
    junk.mkdir(parents=True)
    (junk / 'articles.parquet').write_text('partial')
    src = Path(cfg.tmp_dir) / 'src.xml.gz'
    src.write_bytes(gzip.compress((FIX / 'baseline.xml').read_bytes()))
    monkeypatch.setattr(ingest.Http, 'download', lambda self, url, target, md5=None: shutil.copy(src, target) and Path(target))
    res = ingest.run(cfg, kinds=('baseline',), names=['pubmed26n0001.xml.gz'], workers=1)
    assert res['processed'] == 1 and not res['failed']
    assert ledger.rows("name='pubmed26n0001.xml.gz'")[0]['status'] == 'done'
    assert not junk.exists() and q(cfg, 'SELECT count(*) FROM articles')[0][0] == 4
    assert not (cfg.raw_dir / 'pubmed26n0001.xml.gz').exists()     # raw deleted (keep_raw=False)


def test_scope_is_mandatory(cfg):
    with pytest.raises(ValueError):
        ingest.run(cfg)


def test_storage_guard_blocks_low_space(cfg):
    g = StorageGuard(cfg.data_dir, reserve_free_gib=10 ** 6, max_data_gib=1)
    with pytest.raises(StorageLimit):
        g.check(0)


def test_run_stops_cleanly_on_storage_guard(cfg, monkeypatch):
    built(cfg)
    ledger = ingest.Ledger(cfg)
    ledger.upsert_listing([dict(name='pubmed26n0002.xml.gz', kind='baseline', src_order=260002, url='file://x')])
    monkeypatch.setattr(StorageGuard, 'check', lambda self, need=0, what='': (_ for _ in ()).throw(StorageLimit('test limit')))
    res = ingest.run(cfg, names=['pubmed26n0002.xml.gz'])
    assert res['processed'] == 0 and 'test limit' in res['stopped_by_storage_guard']
    assert ledger.rows("name='pubmed26n0002.xml.gz'")[0]['status'] == 'pending'


def test_compact_profile_reduces_storage(cfg, tmp_path):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml'])
    full_authors = q(cfg, 'SELECT count(*) FROM authors')[0][0]
    compact = config.Config(data_dir=str(tmp_path / 'compact'), fda_ttl_dir=cfg.fda_ttl_dir, fda_files=cfg.fda_files,
                            metadata_profile='compact', reserve_free_gib=1).validate()
    compact.ensure_dirs()
    shutil.copytree(cfg.fda_dir, compact.fda_dir, dirs_exist_ok=True)
    ingest._DETECTOR = None
    ingest.ingest_local(compact, [FIX / 'baseline.xml'])
    heavy = dict(q(compact, 'SELECT pmid, heavy_tables FROM articles'))
    assert heavy[910000001] and not heavy[910000002]                # device paper keeps authors; solar-cell paper does not
    assert q(compact, 'SELECT count(*) FROM authors')[0][0] <= full_authors


# ---------------------------------------------------------------- detection
def _rec(title='', abstract='', mesh=(), keywords=()):
    rec = dict(title=title)
    ch = dict(mesh=[dict(ui=u, name=n, major=m, q_uis=list(qs), q_major=[False] * len(qs)) for u, n, m, qs in mesh],
              keywords=[dict(keyword=k) for k in keywords], databanks=[], ids=[])
    return rec, ch, abstract


@pytest.fixture
def detector():
    return detect.Detector(ingest.MESH_VOCAB)


@pytest.mark.parametrize('title,abstract,expect_cat', [
    ('Robot-assisted radical prostatectomy outcomes', 'Patients underwent surgery.', 'robotic_computer_surgery'),
    ('Arteriovenous fistula maturation in hemodialysis patients', '', 'dialysis_renal'),
    ('Noninvasive ventilation versus high-flow nasal cannula', 'Adults with respiratory failure in hospital.', 'respiratory'),
    ('Spinal cord stimulation for chronic pain', 'Patients with neuropathic pain.', 'neurostimulation'),
    ('Diagnostic accuracy of a rapid antigen test at point-of-care testing sites', 'Clinical sensitivity was measured in patients.', 'diagnostic_ivd'),
    ('An FDA-cleared deep learning algorithm for mammography triage', 'Diagnostic performance in screening patients.', 'regulatory_safety'),
    ('Continuous glucose monitoring in type 1 diabetes', 'Children used CGM devices.', 'monitoring_wearable'),
    ('Total knee arthroplasty with a cemented femoral component', 'Patients were followed.', 'orthopedic'),
])
def test_device_categories_detected(detector, title, abstract, expect_cat):
    rows, regids, cands, score, level, cats = detector.detect(*_rec(title, abstract))
    assert level in ('high', 'candidate') and expect_cat in cats


def test_mesh_and_instrumentation_qualifier(detector):
    rows, _, _, score, level, cats = detector.detect(*_rec('Image quality study', mesh=[('D014057', 'Tomography, X-Ray Computed', True, ['Q000295'])]))
    methods = {r['method'] for r in rows}
    assert {'mesh-descriptor', 'mesh-qualifier'} <= methods and level == 'high'


def test_abstract_only_device_mention(detector):
    rows, _, _, score, level, _ = detector.detect(*_rec('Outcomes in older adults', 'All patients received a dual-chamber pacemaker.'))
    assert level in ('high', 'candidate') and any(r['location'] == 'abstract' for r in rows)


def test_nonclinical_context_dampens_false_positives(detector):
    _, _, _, score, level, _ = detector.detect(*_rec('Perovskite solar cells with laser-patterned electrodes',
                                                     'Thin films for photovoltaic devices and battery cathodes; a semiconductor device was built.'))
    assert level in ('none', 'weak')


@pytest.mark.parametrize('text,hit', [('tens of patients', False), ('TENS reduced pain', True), ('ICD-10 codes were used', False),
                                      ('ICDs prevent sudden death', True), ('pet owners', False), ('Oct 2020', False),
                                      ('OCT angiography', True), ('the model system', False)])
def test_lexicon_abbreviation_case_rules(text, hit):
    assert bool(list(lexicon.matches(text))) == hit


def test_prefilter_matches_plain_scan():
    texts = ['Robot-assisted surgery with the da Vinci system', 'continuous glucose monitoring with an insulin pump',
             'radiofrequency ablation catheter', 'We studied hemodialysis', 'TAVR outcomes', 'MRI scanner image quality']
    for t in texts:
        plain = {lab for lab, _, _ in lexicon.matches(t)}
        fast = {lexicon.COMPILED[i][0] for i in lexicon.candidates(t.lower()) if lexicon.COMPILED[i][3].search(t)}
        assert plain == fast


# ---------------------------------------------------------------- identifiers
def test_identifier_extraction_and_context():
    text = 'Cleared via 510(k) K123456; premarket approval P654321/S012; De Novo DEN654321; HDE H123456; FDA product code: NIQ. NCT01234567.'
    got = {(m['scheme'], m['value'], m['supplement'], m['context']) for m in identifiers.extract(text, 'abstract')}
    assert ('510k', 'K123456', None, True) in got and ('pma', 'P654321', 'S012', True) in got
    assert ('denovo', 'DEN654321', None, True) in got and ('hde', 'H123456', None, True) in got
    assert ('product-code', 'NIQ', None, True) in got and ('nct', 'NCT01234567', None, True) in got
    assert not [m for m in identifiers.extract('Sample N12345 and P<0.001 were used', 'abstract') if m['scheme'] == 'pma']
    assert [m['value'] for m in identifiers.extract('PMA N12345 approval', 'abstract') if m['scheme'] == 'pma'] == ['N12345']
    assert identifiers.normalize_fda_literal('product-code', 'QAS &nbsp;&nbsp;') == 'QAS'


# ---------------------------------------------------------------- FDA catalog + linking
def test_fda_catalog_canonical_product_code_and_records(cfg):
    m = fdacatalog.build(cfg)
    assert m['by_scheme']['510k'] == 4 and m['by_scheme']['denovo'] == 2 and m['by_scheme']['hde'] == 1
    pcs = {r[0]: (r[1], r[2]) for r in q(cfg, 'SELECT code, canonical_iri, alternate_iris FROM fda_product_codes')}
    assert pcs['NIQ'][0].endswith('/product-code/niq') and pcs['NIQ'][1] == ['http://medicaldevice.com/ontology/productcode/niq']
    assert pcs['QAS'][0].endswith('qas_andnbsp_andnbsp')             # only (dirty) IRI available, code normalized


def test_fda_linking_rules(cfg):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml'])
    link.run(cfg)
    rows = q(cfg, 'SELECT pmid, scheme, value, supplement, fda_iri, status FROM fda_links ORDER BY 1, 2, 3')
    by = {(r[1], r[2], r[3]): (r[4], r[5]) for r in rows}
    assert by[('510k', 'K123456', None)] == ('http://medicaldevice.com/ontology/k510/k123456', 'asserted')
    assert by[('pma', 'P654321', 'S012')] == ('http://medicaldevice.com/ontology/pma/p654321/supplement/s012', 'asserted')
    assert by[('denovo', 'DEN654321', None)] == ('http://medicaldevice.com/ontology/denovo/den654321', 'asserted')
    assert by[('product-code', 'NIQ', None)] == ('http://medicaldevice.com/ontology/product-code/niq', 'category')
    # the catalog has only supplement S001 for H123456: a bare H123456 must NOT be linked to that supplement (v2 fix)
    assert by[('hde', 'H123456', None)] == (None, 'unresolved')
    reason = q(cfg, "SELECT reason FROM fda_links WHERE value = 'H123456'")[0][0]
    assert reason == 'base-record-not-in-catalog'
    # one IRI per (publication, identifier, location): no multiplied matches
    assert len(rows) == len({(r[0], r[1], r[2], r[3]) for r in rows})


def test_identifier_without_context_is_only_candidate(cfg, tmp_path):
    built(cfg)
    xml = (FIX / 'baseline.xml').read_text().replace('cleared under 510(k) K123456', 'catalog item K123456')
    p = tmp_path / 'noctx.xml'
    p.write_text(xml)
    ingest.ingest_local(cfg, [p])
    link.run(cfg)
    assert q(cfg, "SELECT status FROM fda_links WHERE value='K123456'") == [('candidate',)]


def test_brand_dictionary_rules():
    recs = [dict(iri=f'http://medicaldevice.com/ontology/k510/k00000{i}', scheme='510k', number=f'K00000{i}', supplement=None,
                 trade_name=None, device_name=n, applicant=a, product_code='ABC') for i, (n, a) in enumerate([
                     ('IMPELLA 2.5 PERCUTANEOUS SYSTEM', 'Abiomed, Inc.'), ('IMPELLA CONTROLLER', 'Abiomed, Inc.'),
                     ('SURGICAL GLOVE', 'A Co.'), ('SURGICAL GLOVE', 'B Co.'), ('SURGICAL GLOVE', 'C Co.'),
                     ('MEDTRONIC INTERSTIM SYSTEM', 'Medtronic Inc.'), ('HIGH RISK', 'X Co.')])]
    d = fdacatalog.build_dictionary(recs, [], None)
    assert 'impella' in d['brands'] and 'interstim' in d['brands']
    assert 'surgical glove' in d['terms'] and 'surgical glove' not in d['brands']   # generic: 3 applicants
    assert 'high risk' not in d['brands']                                         # ordinary English words


# ---------------------------------------------------------------- PubTator
def test_pubtator_identity_fix():
    data = json.loads((FIX / 'pubtator.json').read_text())
    rows, found = pubtator.parse(data, {910000001}, 'now')
    assert found == {910000001}
    un = [r for r in rows if not r['normalized']]
    assert len(un) == 3 and len({r['mention_id'] for r in un}) == 3 and all(r['entity_iris'] == [] for r in un)
    iris = {i for r in rows for i in r['entity_iris']}
    assert {'http://id.nlm.nih.gov/mesh/D003324', 'http://identifiers.org/ncbigene/7157',
            'http://purl.obolibrary.org/obo/NCBITaxon_9606', 'http://identifiers.org/dbsnp/rs1042522'} <= iris
    assert not any('None' in i for i in iris)


def test_pubtator_run_is_resumable(cfg, monkeypatch):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml'])
    link.run(cfg)
    data = json.loads((FIX / 'pubtator.json').read_text())
    calls = []

    class R:
        def json(self):
            return data
    monkeypatch.setattr(pubtator.Http, 'get', lambda self, url, params=None, **kw: calls.append(params) or R())
    r1 = pubtator.run(cfg, limit=50)
    assert r1['statuses']['complete'] == 1 and r1['mentions_written'] == 8
    r2 = pubtator.run(cfg, limit=50)
    assert r2['requested'] == 0                                       # nothing re-fetched


# ---------------------------------------------------------------- ClinicalTrials.gov
def test_ctgov_parse_merge_and_trial_links(cfg, monkeypatch):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml'])
    study = json.loads((FIX / 'ctgov.json').read_text())['studies'][0]
    monkeypatch.setattr(ctgov, 'fetch_pages', lambda http, params, mode, max_pages=None: iter([ctgov.parse_study(study, mode)]))
    rep = ctgov.run(cfg)
    assert rep['requested'] == 1 and rep['found'] == 1
    assert ctgov.run(cfg)['requested'] == 0                          # fresh -> no redundant download
    link.run(cfg)
    tl = {(r[0], r[1]): r[2] for r in q(cfg, 'SELECT pmid, nct, methods FROM trial_links')}
    assert set(tl[(910000001, 'NCT01234567')]) == {'pubmed-databank', 'ctgov-reference'}
    assert tl[(910000004, 'NCT01234567')] == ['ctgov-reference']      # link PubMed itself does not carry
    tf = q(cfg, "SELECT fda_iri, status FROM trial_fda_links WHERE scheme='510k'")
    assert tf == [('http://medicaldevice.com/ontology/k510/k123456', 'asserted')]
    methods = q(cfg, 'SELECT methods FROM device_relevance WHERE pmid=910000004')[0][0]
    assert 'ctgov-device-trial' in methods


# ---------------------------------------------------------------- RDF
def test_rdf_export_is_compact_valid_and_text_free(cfg, monkeypatch):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml', FIX / 'update.xml'])
    study = json.loads((FIX / 'ctgov.json').read_text())['studies'][0]
    monkeypatch.setattr(ctgov, 'fetch_pages', lambda http, params, mode, max_pages=None: iter([ctgov.parse_study(study, mode)]))
    ctgov.run(cfg)
    link.run(cfg)
    out = rdf.export(cfg, scope='all', out_dir=cfg.rdf_dir / 'export-test')
    text = ''.join(gzip.open(f, 'rt').read() for f in sorted((cfg.rdf_dir / 'export-test').glob('*.nt.gz')))
    assert 'SENTINEL-ABSTRACT-TEXT' not in text and 'metadataField' not in text
    assert '<https://pubmed.ncbi.nlm.nih.gov/910000001/> <http://medicaldevice.com/ontology/pubmed/mentionsFdaRecord> <http://medicaldevice.com/ontology/k510/k123456>' in text
    assert not [l for l in text.splitlines() if l.startswith('<https://pubmed.ncbi.nlm.nih.gov/910000002/>')]  # deleted: no node
    assert '<https://pubmed.ncbi.nlm.nih.gov/910000003/> <http://medicaldevice.com/ontology/pubmed/retractedIn> <https://pubmed.ncbi.nlm.nih.gov/910000005/>' in text
    assert '<http://medicaldevice.com/ontology/pubmed/relatedTrial> <https://clinicaltrials.gov/study/NCT01234567>' in text
    v = rdf.validate(cfg, rdf_dir=cfg.rdf_dir / 'export-test')
    assert v['valid'], v
    assert out['publications'] == 4 and (cfg.rdf_dir / 'export-test' / 'graphdb' / 'load.sh').exists()


def test_validator_catches_unknown_fda_iri(cfg):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml'])
    link.run(cfg)
    d = cfg.rdf_dir / 'export-bad'
    rdf.export(cfg, scope='all', out_dir=d)
    with gzip.open(d / 'links-0001.nt.gz', 'at') as f:
        f.write('<https://pubmed.ncbi.nlm.nih.gov/910000001/> <http://medicaldevice.com/ontology/pubmed/mentionsFdaRecord> <http://medicaldevice.com/ontology/k510/k999999> .\n')
    v = rdf.validate(cfg, rdf_dir=d)
    assert not v['valid'] and v['missing_fda_iris'] == ['http://medicaldevice.com/ontology/k510/k999999']


def test_device_scope_export_and_incremental_update(cfg):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml'])
    link.run(cfg)
    first = rdf.export(cfg, scope='device', out_dir=cfg.rdf_dir / 'e1')['publications']
    ingest.ingest_local(cfg, [FIX / 'update.xml'])
    link.run(cfg)
    second = rdf.export(cfg, scope='device', out_dir=cfg.rdf_dir / 'e2')
    text = ''.join(gzip.open(f, 'rt').read() for f in sorted((cfg.rdf_dir / 'e2').glob('publications-*.nt.gz')))
    assert 'REVISED' in text and first >= 2 and rdf.validate(cfg, rdf_dir=cfg.rdf_dir / 'e2')['valid']


# ---------------------------------------------------------------- evaluation
def test_eval_scoring_and_wilson(cfg, tmp_path):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml'])
    link.run(cfg)
    labels = tmp_path / 'labels.csv'
    with labels.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['sample_id', 'stratum', 'pmid', 'label'])
        w.writeheader()
        for i, (p, lab) in enumerate([(910000001, 'relevant'), (910000002, 'not_relevant'), (910000003, 'relevant'), (910000004, 'relevant')]):
            w.writerow(dict(sample_id=i, stratum='random', pmid=p, label=lab))
    s = evaluate.score(cfg, labels)['strata']['random']['strict@candidate']
    assert s['tp'] + s['fn'] == 3 and s['fp'] == 0
    p, lo, hi = evaluate.wilson(9, 10)
    assert p == 0.9 and 0.59 < lo < 0.6 and 0.98 < hi < 0.99


def test_ontology_declares_every_exported_term():
    from rdflib import Graph, RDF as R
    g = Graph().parse(rdf.ONTOLOGY)
    declared = {str(s) for s in g.subjects(R.type, None)}
    import re as _re
    src = (Path(rdf.__file__)).read_text()
    used = set(_re.findall(r"P\('([A-Za-z]+)'\)", src)) | set(rdf.CORRECTION_PRED.values()) | set(rdf.PT_RELATIONS.values())
    missing = sorted(u for u in used if rdf.PMX + u not in declared)
    assert not missing, missing


def test_rdf_streams_do_not_interfere(cfg, monkeypatch):
    """Regression: child-table streams must use separate cursors (bug surfaced only above one fetch batch)."""
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml', FIX / 'update.xml'])
    link.run(cfg)
    a = rdf.export(cfg, scope='all', out_dir=cfg.rdf_dir / 'big-batch')['publication_files']['triples']
    monkeypatch.setattr(rdf, 'STREAM_BATCH', 1)
    b = rdf.export(cfg, scope='all', out_dir=cfg.rdf_dir / 'tiny-batch')['publication_files']['triples']
    assert a == b and a > 50


def test_run_lock_and_orphan_cleanup(cfg):
    import fcntl
    built(cfg)
    orphan = cfg.index_dir / '_tmp' / 'pubmed26n0009.xml.gz'
    orphan.mkdir(parents=True)
    ledger = ingest.Ledger(cfg)
    ledger.upsert_listing([dict(name='pubmed26n0009.xml.gz', kind='baseline', src_order=260009, url='file://x')])
    with open(cfg.state_dir / 'ingest.lock', 'w') as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(RuntimeError):
            ingest.run(cfg, names=['nothing'])
    ingest.run(cfg, names=['nothing-pending'])         # lock free: runs, cleans orphans, processes nothing
    assert not orphan.exists()


def test_overlay_numbering_survives_deletion(cfg, monkeypatch):
    built(cfg)
    body = (FIX / 'update.xml').read_bytes()

    class R:
        content = body
    monkeypatch.setattr(ingest.Http, 'request', lambda self, method, url, **kw: R())
    a = ingest.eutils_fetch(cfg, [910000003])
    ledger = ingest.Ledger(cfg)
    ledger.db.execute('DELETE FROM files WHERE name=?', (a['name'],))
    ledger.db.commit()
    b = ingest.eutils_fetch(cfg, [910000003])
    c = ingest.eutils_fetch(cfg, [910000005])
    orders = [r['src_order'] for r in ledger.rows("kind='eutils'")]
    assert len(orders) == len(set(orders)) == 2 and all(o < 0 for o in orders)


def test_background_trial_reference_is_weak_evidence(cfg, monkeypatch):
    built(cfg)
    ingest.ingest_local(cfg, [FIX / 'baseline.xml'])
    link.run(cfg)
    before = dict(q(cfg, 'SELECT pmid, score FROM device_relevance'))
    study = json.loads((FIX / 'ctgov.json').read_text())['studies'][0]
    monkeypatch.setattr(ctgov, 'fetch_pages', lambda http, params, mode, max_pages=None: iter([ctgov.parse_study(study, mode)]))
    ctgov.run(cfg)
    link.run(cfg)
    after = dict(q(cfg, 'SELECT pmid, score FROM device_relevance'))
    # 910000004: only a BACKGROUND reference -> device-trial 1.0 + FDA-regulated-device flag 1.0
    assert round(after[910000004] - before[910000004], 3) == 2.0
    # 910000001: NCT in its DataBank and a RESULT reference -> 3.0 + 1.0
    assert round(after[910000001] - before[910000001], 3) == 4.0
