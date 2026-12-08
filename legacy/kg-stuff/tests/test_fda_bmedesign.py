"""bmedesign-2026-10 FDA schema profile and the Fuseki (Jena TDB2) import workflow.

Fixtures (tests/fixtures_bmedesign/release): REAL records copied from the VM release inspection, plus SYNTHETIC records (marked in the
files) mirroring tests/fixtures_scraperkg so the synthetic publications resolve. The Jena tests run when a Jena CLI is found
(JENA_HOME, or tdb2.tdbloader on PATH); they are skipped otherwise.
"""
import gzip
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pyarrow.parquet as pq
import pytest

from mdkg import fdacatalog, fdaprofile, fusekiload, localkg
from mdkg.scraperkg import build, config, extract, fdaextra, validate

FIX = Path(__file__).parent
REL = FIX / 'fixtures_bmedesign' / 'release'
ID = 'https://bmedesign.org/medical-device-kg/id/'
SAMPLES = [REL / 'bigtest6' / 'event_parts' / 'event_01.ttl', REL / 'bigtest6' / 'udi_sample.ttl']


def _jena_home():
    if os.environ.get('JENA_HOME') and (Path(os.environ['JENA_HOME']) / 'bin' / 'tdb2.tdbloader').exists():
        return Path(os.environ['JENA_HOME'])
    w = shutil.which('tdb2.tdbloader')
    return Path(os.path.realpath(w)).parent.parent if w else None


JENA = _jena_home()
needs_jena = pytest.mark.skipif(JENA is None, reason='Apache Jena CLI not found (set JENA_HOME)')


def _catalog(tmp_path):
    cat = tmp_path / 'cat'
    cfg = SimpleNamespace(fda_profile='bmedesign-2026-10', fda_manifest=str(REL / 'load_list.txt'), fda_ttl_dir=None, fda_files=[],
                          fda_dir=cat, fda_sample_files=[str(s) for s in SAMPLES])
    man = fdacatalog.build(cfg)
    prof = fdaprofile.get(cfg.fda_profile)
    roles = fdaprofile.files_by_role(cfg, prof)
    extra = fdaextra.build(None, cat, prof, {k: v for k, v in roles.items() if k in ('ivd', 'clia')}, fdaprofile.sample_files(cfg)['maude'])
    return cat, man, extra


@pytest.fixture
def scfg(tmp_path):
    shutil.copytree(FIX / 'fixtures_scraperkg' / 'data', tmp_path / 'data')
    cat, _, _ = _catalog(tmp_path)
    return config.ScraperKGConfig(scraper_data_dir=str(tmp_path / 'data'), out_dir=str(tmp_path / 'out'), fda_catalog_dir=str(cat), workers=1, buckets=4,
                                  reserve_free_gib=1, max_out_gib=1, processed_quiet_seconds=0, fda_profile='bmedesign-2026-10',
                                  fda_manifest=str(REL / 'load_list.txt'), fda_sample_files=[str(s) for s in SAMPLES]).validate()


def _lines(folder, prefix=''):
    return [line for f in sorted(Path(folder).glob(f'{prefix}*.nt.gz')) for line in gzip.open(f, 'rt').read().splitlines()]


# ---------------------------------------------------------------- profile + manifest
def test_manifest_roles_and_ontologies():
    files = fdaprofile.read_manifest(REL / 'load_list.txt')
    assert all(p.is_absolute() and p.exists() for p in files)                     # relative entries resolve against the manifest folder
    assert [p.name for p in files if fdaprofile.is_ontology(p)] == ['ontology.ttl']
    cfg = SimpleNamespace(fda_profile='bmedesign-2026-10', fda_manifest=str(REL / 'load_list.txt'))
    roles = fdaprofile.files_by_role(cfg)
    assert {'k510', 'pma', 'hde', 'classification', 'ivd', 'clia'} <= set(roles) and 'maude' not in roles   # MAUDE is never a manifest role here
    with pytest.raises(ValueError):
        fdaprofile.get('no-such-profile')


def test_catalog_reads_bmedesign_records(tmp_path):
    cat, man, _ = _catalog(tmp_path)
    assert man['profile'] == 'bmedesign-2026-10' and man['id_prefixes'] == [ID]
    recs = {(r['scheme'], r['number'], r['supplement']): r for r in pq.read_table(cat / 'records.parquet').to_pylist()}
    assert recs[('510k', 'K192764', None)]['iri'] == ID + 'k510/k192764' and recs[('510k', 'K192764', None)]['product_code'] == 'GYC'
    assert recs[('denovo', 'DEN170009', None)]['iri'] == ID + 'k510/den170009'    # De Novo = K510Record with kNumber "DEN..."
    assert recs[('pma', 'P020050', None)]['iri'] == ID + 'pma/p020050'
    assert recs[('pma', 'P020050', 'S043')]['iri'] == ID + 'pma/p020050/supplement/s043'
    assert ('hde', 'H000001', 'S001') in recs and ('hde', 'H000001', None) not in recs
    pcs = {r['code']: r['canonical_iri'] for r in pq.read_table(cat / 'product_codes.parquet').to_pylist()}
    assert pcs['LZS'] == ID + 'product-code/lzs'


def test_legacy_catalog_identity_is_unchanged(tmp_path):
    """Existing (medicaldevice.com) builds must not be invalidated: legacy identity = sha of [[file, sha256], ...] as before."""
    import hashlib
    ttl = FIX / 'fixtures_scraperkg' / 'fda_ttl'
    man = fdacatalog.build(SimpleNamespace(fda_ttl_dir=str(ttl), fda_files=['k510.ttl', 'product_classification.ttl'], fda_dir=tmp_path / 'c'))
    expect = hashlib.sha256(json.dumps([[f, fdacatalog._sha(ttl / f)] for f in ('k510.ttl', 'product_classification.ttl')]).encode()).hexdigest()[:16]
    assert man['identity'] == expect and man['profile'] == 'mdkg-legacy'


def test_maude_comes_only_from_labelled_samples(tmp_path):
    cat, _, extra = _catalog(tmp_path)
    assert extra['maude_scope'] == 'sample' and 'SAMPLE' in extra['note'] and extra['counts']['maude_devices'] == 0
    reps = {r['report_number']: r for r in pq.read_table(cat / 'extra' / 'maude_reports.parquet').to_pylist()}
    assert reps['1219856-2006-00324']['record_iris'] == ID + 'k510/k040801' and reps['72']['record_iris'] is None
    assert reps['2023950-2025-00169']['iri'] == ID + 'report/2023950-2025-00169'
    ivd = {r['document'] for r in pq.read_table(cat / 'extra' / 'ivd_tests.parquet').to_pylist()}
    assert 'DEN160026' in ivd                                                   # ex:documentNumber (was ex:document)


def test_resolution_against_bmedesign_catalog(tmp_path):
    cat, _, _ = _catalog(tmp_path)
    c = extract.Catalog(cat)
    m = lambda v, s=None: dict(scheme='hde' if v.startswith('H') else 'pma', value=v, supplement=s, location='abstract', context=True, start=0)   # noqa: E731
    got = {(lk['value'], lk['supplement']): (lk['status'], lk['fda_iri'], lk['reason']) for lk in
           extract.fda_links([m('P020050'), m('P020050', 'S043'), m('H000001')], c)}
    assert got[('P020050', None)] == ('asserted', ID + 'pma/p020050', None)
    assert got[('P020050', 'S043')] == ('asserted', ID + 'pma/p020050/supplement/s043', None)
    assert got[('H000001', None)] == ('unresolved', None, 'base-record-not-in-catalog')   # only a supplement exists: never substituted


# ---------------------------------------------------------------- graph builder on the bmedesign profile
def test_build_links_to_bmedesign_iris_and_validates(scfg):
    rep = build.build(scfg)
    v = rep['validation']
    assert v['valid'] and v['shacl']['conforms'] and not v['missing_fda_iris'], v
    lines = _lines(scfg.out / 'rdf' / 'current')
    assert '<https://pubmed.ncbi.nlm.nih.gov/930000001/> <http://medicaldevice.com/ontology/pubmed/mentionsFdaRecord> <https://bmedesign.org/medical-device-kg/id/k510/k123456> .' in lines
    assert any('mentionsProductCode> <https://bmedesign.org/medical-device-kg/id/product-code/niq>' in x for x in lines)
    assert any('citesMaudeReport> <https://bmedesign.org/medical-device-kg/id/report/2023950-2025-00169>' in x for x in lines)
    assert not any('medicaldevice.com/ontology/k510' in x or 'medicaldevice.com/resource/' in x for x in lines)
    assert not any('MaudeDeviceMatch' in x for x in lines)                     # no MAUDE device nodes in this release


def test_validator_flags_missing_bmedesign_iri(scfg):
    build.build(scfg)
    rec = Path(scfg.fda_catalog_dir) / 'records.parquet'
    t = pq.read_table(rec).to_pylist()
    pq.write_table(__import__('pyarrow').Table.from_pylist([r for r in t if r['number'] != 'K123456']), rec)
    v = validate.validate(scfg)
    assert ID + 'k510/k123456' in v['missing_fda_iris'] and not v['valid']


def test_maude_check_on_bmedesign_reports_record_links(scfg):
    build.build(scfg)
    rep = validate.maude_check(scfg)
    assert rep['fda_profile'] == 'bmedesign-2026-10' and 'SAMPLE' in rep['note']
    assert rep['results']['reports_linked_to_cited_record']['maude_reports_reachable'] == 1
    assert rep['results']['same_product_category']['maude_reports_reachable'] == 2
    assert not any('device' in k for k in rep['results'])


# ---------------------------------------------------------------- local store + requirement queries
def test_local_store_requirements_on_bmedesign(scfg, tmp_path):
    build.build(scfg)
    store = localkg.open_store(f'oxigraph:{tmp_path / "kg"}')
    rel = scfg.out / 'rdf' / 'current'
    localkg.load(store, rel, candidates=True)
    prof = fdaprofile.get('bmedesign-2026-10')
    sub = localkg.fda_subset_release(REL / 'load_list.txt', SAMPLES, [rel], tmp_path / 'sub', prof)
    for g in sub['graphs']:
        store.clear_graph(g['graph'])
        localkg._load_file(store, g['graph'], g['file'], 'application/n-triples')
    store.add(localkg.CATALOG_GRAPH, localkg.catalog_ntriples([(g['graph'], g['file'], g['kind']) for g in sub['graphs']]).encode(), 'application/n-triples')
    res = localkg.run_queries(store, profile=prof)
    assert not any('error' in v for v in res.values()), {k: v for k, v in res.items() if 'error' in v}
    rows = lambda k: [dict(zip(res[k]['columns'], r)) for r in res[k]['rows']]   # noqa: E731
    assert rows('maude_same_product_code_category') == [dict(code='NIQ', publications='1', sample_reports_with_same_product_code='2')]
    assert rows('maude_reports_linked_to_cited_record') == [dict(how='report names the cited record', publications='1', sample_reports='1')]
    kinds = {r['kind']: int(r['graphs']) for r in rows('fda_graph_scope')}
    assert kinds['fda-sample'] == 2 and kinds['fda-full'] >= 3 and kinds['fda-ontology'] == 1
    assert rows('fda_link_examples_with_fda_graph')[0]['fdaName'] == 'SYNTHOSTENT CORONARY STENT SYSTEM'
    assert 'maude_derived_device_match' not in res


def test_graph_names_separate_full_sample_and_ontology():
    prof = fdaprofile.get('bmedesign-2026-10')
    es = {Path(p).name: (g, k) for g, p, k in localkg.fda_release_files(REL / 'load_list.txt', SAMPLES, prof)}
    assert es['k510.ttl'] == ('urn:mdkg:fda:bmedesign-2026-10:k510', 'fda-full')
    assert es['event_01.ttl'] == ('urn:mdkg:fda-sample:bmedesign-2026-10:event_01', 'fda-sample')
    assert es['ontology.ttl'] == ('urn:mdkg:ontology:fda-bmedesign-2026-10:ontology', 'fda-ontology')


# ---------------------------------------------------------------- Fuseki / TDB2 workflow
def _args(tmp_path, rel=None, **kw):
    a = SimpleNamespace(jena=str(JENA or tmp_path / 'nojena'), loc=str(tmp_path / 'tdb2-new'), fda_profile='bmedesign-2026-10', jvm_args='-Xmx1G',
                        fda_manifest=str(REL / 'load_list.txt'), sample=[str(s) for s in SAMPLES], pubmed=[str(rel)] if rel else [],
                        candidates='separate', protect=[], staging=None, keep_staging=False, loader='parallel')
    a.__dict__.update(kw)
    return a


def test_preflight_refuses_existing_protected_and_running_stores(tmp_path, monkeypatch):
    (tmp_path / 'tdb2-new').mkdir()
    (tmp_path / 'tdb2-new' / 'Data-0001').mkdir()
    a = _args(tmp_path)
    assert any('not empty' in p for p in fusekiload.preflight(a, fusekiload.entries(a))['problems'])
    b = _args(tmp_path, loc=str(tmp_path / 'other'), protect=[str(tmp_path / 'other')])
    assert any('protected' in p for p in fusekiload.preflight(b, fusekiload.entries(b))['problems'])
    ps = SimpleNamespace(stdout=f'/usr/bin/java -cp fuseki-server.jar org.apache.jena.fuseki.cmd.FusekiCmd --tdb2 --loc={tmp_path / "live"} /ds\n'
                                f'python -m mdkg.fusekiload build --loc {tmp_path / "self"}\n')
    monkeypatch.setattr(fusekiload.subprocess, 'run', lambda *x, **k: ps)
    locs = fusekiload.running_locations()
    assert (tmp_path / 'live').resolve() in locs and (tmp_path / 'self').resolve() not in locs   # only Java servers, never ourselves


def test_candidates_can_be_omitted(scfg, tmp_path):
    build.build(scfg)
    rel = scfg.out / 'rdf' / 'current'
    sep = {k for _, _, k in fusekiload.entries(_args(tmp_path, rel))}
    omit = {k for _, _, k in fusekiload.entries(_args(tmp_path, rel, candidates='omit'))}
    assert 'pubmed-candidates' in sep and 'pubmed-candidates' not in omit and 'fda-sample' in omit


@needs_jena
def test_tdb2_build_verify_named_graphs(scfg, tmp_path):
    build.build(scfg)
    a = _args(tmp_path, scfg.out / 'rdf' / 'current')
    fusekiload.build(a)
    assert not (tmp_path / 'tdb2-new.staging').exists()                     # staging removed after a successful load
    rep = fusekiload.verify(a)
    assert rep['ok'] and not any(rep['integrity'].values()), rep['integrity']
    graphs = {g['graph']: g for g in rep['graph_check']}
    assert graphs['urn:mdkg:fda-sample:bmedesign-2026-10:event_01']['kind'] == 'fda-sample'
    assert any(g.startswith('urn:mdkg:scraper:in_vitro:candidates-') for g in graphs)
    linked = rep['requirements']['maude_reports_linked_to_cited_record']['rows']
    assert linked == [['report names the cited record', '1', '1']]
    with pytest.raises(SystemExit):                                          # never into an existing store
        fusekiload.build(a)


@needs_jena
def test_verify_never_creates_a_store(tmp_path):
    with pytest.raises(SystemExit):
        fusekiload.verify(_args(tmp_path, loc=str(tmp_path / 'nothing-here')))
    assert not (tmp_path / 'nothing-here').exists()


def test_fuseki_config_is_read_only(tmp_path):
    text = fusekiload.fuseki_config(tmp_path / 'db', 'mdkg-integrated')
    assert 'fuseki:update' not in text and 'gsp-rw' not in text and 'tdb2:unionDefaultGraph true' in text and 'FUSEKI_BASE' in text
    import rdflib
    rdflib.Graph().parse(data=text, format='turtle')
