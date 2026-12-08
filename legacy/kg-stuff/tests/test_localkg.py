"""Local knowledge graph loading/querying (Oxigraph backend; the GraphDB backend uses the same calls over HTTP) and NCBI key hygiene.
Fixtures are SYNTHETIC (tests/fixtures_scraperkg)."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from mdkg import fdacatalog, localkg
from mdkg.scraperkg import build, config, fdaextra

FIX = Path(__file__).parent / 'fixtures_scraperkg'


@pytest.fixture
def release(tmp_path):
    data = tmp_path / 'scraper-data'
    shutil.copytree(FIX / 'data', data)
    cat = tmp_path / 'catalog'
    fdacatalog.build(SimpleNamespace(fda_ttl_dir=str(FIX / 'fda_ttl'), fda_files=['k510.ttl', 'product_classification.ttl'], fda_dir=cat))
    fdaextra.build(FIX / 'fda_ttl', cat)
    cfg = config.ScraperKGConfig(scraper_data_dir=str(data), out_dir=str(tmp_path / 'out'), fda_catalog_dir=str(cat), fda_ttl_dir=str(FIX / 'fda_ttl'),
                                 workers=1, buckets=4, reserve_free_gib=1, max_out_gib=1, processed_quiet_seconds=0).validate()
    build.build(cfg)
    return build.active_release(cfg)


def rows(store, name):
    cols, rs = store.query(localkg.REQUIREMENT_QUERIES[name])
    return [dict(zip(cols, r)) for r in rs]


def test_load_query_and_requirements(release, tmp_path):
    store = localkg.open_store(f'oxigraph:{tmp_path / "kg"}')
    rep = localkg.load(store, release, candidates=True)
    sub = localkg.fda_subset(FIX / 'fda_ttl', [release], tmp_path / 'fda.nt.gz')
    store.clear_graph(localkg.FDA_GRAPH)
    localkg._load_file(store, localkg.FDA_GRAPH, tmp_path / 'fda.nt.gz', 'application/n-triples')
    assert rep['triples'] > 0 and sub['triples_by_file']['k510.ttl'] > 0
    meta = rows(store, 'metadata_coverage')[0]
    assert meta['publications'] == '4' and meta['with_title'] == '4' and meta['with_journal'] in ('1', '4') and meta['with_mesh'] == '3'
    assert rows(store, 'no_abstract_or_fulltext_predicates')[0]['abstract_triples'] == '0'
    fda = {(r['scheme'], r['status']) for r in rows(store, 'fda_links_by_status')}
    assert ('510k', 'asserted') in fda and ('product-code', 'category') in fda and not any(s == 'cited-in-references' for _, s in fda)
    ex = rows(store, 'fda_link_examples_with_fda_graph')
    assert ex[0]['identifier'] == 'K123456' and ex[0]['fdaName'] == 'SYNTHOSTENT CORONARY STENT SYSTEM'      # joined from the FDA subset
    cat = rows(store, 'maude_same_product_code_category')
    assert cat == [dict(code='NIQ', publications='1', reports_with_same_product_code='2')]
    dev = rows(store, 'maude_derived_device_match')
    assert {r['reportForMatchedDevice'] for r in dev} == {'2023950-2025-00169', 'MW5000001'} and {r['status'] for r in dev} == {'derived'}
    assert rows(store, 'deprecated_terms_absent')[0]['deprecated_triples'] == '0'
    prov = {(r['class'].rsplit('/', 1)[-1], r['agent'] == 'MISSING') for r in rows(store, 'machine_extracted_provenance')}
    assert prov and not any(missing for _, missing in prov)
    assert {r['status'] for r in rows(store, 'trial_link_status')} <= {'asserted'}
    assert rows(store, 'maude_report_cited')[0]['publications'] == '1'
    sep = {(r['graphKind'], r['status']) for r in rows(store, 'candidates_kept_separate')}
    assert ('candidate graphs', 'candidate') in sep and ('main graphs', 'candidate') not in sep


def test_reload_is_idempotent(release, tmp_path):
    store = localkg.open_store(f'oxigraph:{tmp_path / "kg"}')
    localkg.load(store, release)
    n1 = sum(int(r[1]) for r in store.query(localkg.REQUIREMENT_QUERIES['graphs'])[1])
    localkg.load(store, release)
    n2 = sum(int(r[1]) for r in store.query(localkg.REQUIREMENT_QUERIES['graphs'])[1])
    assert n1 == n2 > 0                                     # reloading replaces graphs; nothing is duplicated


def test_reload_without_candidates_clears_stale_review_graphs(release, tmp_path):
    store = localkg.open_store(f'oxigraph:{tmp_path / "kg"}')
    localkg.load(store, release, candidates=True)
    pre = localkg.graph_for(release, '')
    assert any(':candidates-' in g for g in localkg.source_graphs(store, pre))
    store.add(pre + 'publications-b999', b'<urn:x> <urn:y> <urn:z> .\n', 'application/n-triples')   # a bucket a newer release dropped
    rep = localkg.load(store, release)
    left = localkg.source_graphs(store, pre)
    assert rep['stale_graphs_cleared'] > 1 and not any(':candidates-' in g for g in left) and pre + 'publications-b999' not in left


def test_fda_subset_keeps_only_referenced_records(release, tmp_path):
    ttl = tmp_path / 'fda_ttl'
    shutil.copytree(FIX / 'fda_ttl', ttl)
    with open(ttl / 'k510.ttl', 'a') as f:
        f.write('<http://medicaldevice.com/ontology/k510/k999999> <http://medicaldevice.com/ontology/k510Number> "K999999" .\n')
    sub = localkg.fda_subset(ttl, [release], tmp_path / 'fda.nt.gz')
    import gzip
    text = gzip.open(tmp_path / 'fda.nt.gz', 'rt').read()
    assert 'k123456' in text and 'k999999' not in text


def test_graph_naming_for_both_pipelines(release, tmp_path):
    assert localkg.graph_for(release, 'publications-b000') == 'urn:mdkg:scraper:in_vitro:publications-b000'
    bulk = tmp_path / 'bulk'
    bulk.mkdir()
    (bulk / 'manifest.json').write_text(json.dumps({'scope': 'device'}))
    assert localkg.graph_for(bulk, 'publications-0001') == 'urn:mdkg:pubmed:publications'
    assert localkg.graph_for(bulk, 'links-0001') == 'urn:mdkg:pubmed:fda-trial-links'


def test_api_key_never_in_errors_or_reports(monkeypatch):
    pytest.importorskip('duckdb')                           # bulk engine only (not in the minimal scraperkg environment)
    from mdkg import ingest
    from mdkg.config import Config
    from mdkg.util import Http
    secret = 'SECRETKEY123456'
    monkeypatch.setenv('NCBI_API_KEY', secret)
    h = Http(per_second=100, attempts=1)

    class Boom(Exception):
        pass
    h._exc = Boom

    def fail(*a, **k):
        raise Boom(f'connection failed for https://eutils.ncbi.nlm.nih.gov/x?api_key={secret}')
    monkeypatch.setattr(h.session, 'request', fail)
    with pytest.raises(RuntimeError) as exc:
        h.get('https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&api_key=' + secret)
    assert secret not in str(exc.value)

    class Resp:
        status_code = 200
        headers = {'X-RateLimit-Limit': '10'}
    cfg = Config(data_dir='x')
    monkeypatch.setattr(Http, 'get', lambda self, url, **kw: Resp())
    out = ingest.ncbi_check(cfg)
    assert out['api_key'] == 'set' and out['key_accepted'] is True and secret not in json.dumps(out)
