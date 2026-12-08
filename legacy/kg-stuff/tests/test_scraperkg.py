"""Tests for mdkg.scraperkg (graph builder over pubmed-scraper outputs). Fixtures under tests/fixtures_scraperkg are SYNTHETIC
and laid out exactly like pubmed-scraper v0.1 writes its data folder."""
import gzip
import json
import shutil
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from mdkg import fdacatalog, pubtator
from mdkg.scraperkg import build, config, fdaextra, invitro, pcmatch, source, validate
from types import SimpleNamespace

FIX = Path(__file__).parent / 'fixtures_scraperkg'
TOPIC = FIX / 'data' / 'raw' / 'in_vitro'


@pytest.fixture
def cfg(tmp_path):
    data = tmp_path / 'scraper-data'
    shutil.copytree(FIX / 'data', data)
    cat = tmp_path / 'catalog'
    fdacatalog.build(SimpleNamespace(fda_ttl_dir=str(FIX / 'fda_ttl'), fda_files=['k510.ttl', 'product_classification.ttl'], fda_dir=cat))
    fdaextra.build(FIX / 'fda_ttl', cat)
    c = config.ScraperKGConfig(scraper_data_dir=str(data), out_dir=str(tmp_path / 'out'), fda_catalog_dir=str(cat), fda_ttl_dir=str(FIX / 'fda_ttl'),
                               workers=1, buckets=4, reserve_free_gib=1, max_out_gib=1, processed_quiet_seconds=0).validate()
    return c


def refresh_manifest(run_dir, **changes):
    """Rewrite a fixture run's manifest the way pubmed-scraper's fetch.py does (sizes + sha256 of every efetch file)."""
    import hashlib
    m = json.loads((run_dir / 'manifest.json').read_text())
    m['files'] = [dict(f, bytes=(run_dir / f['file']).stat().st_size, sha256=hashlib.sha256((run_dir / f['file']).read_bytes()).hexdigest())
                  for f in m['files']]
    m.update(changes)
    (run_dir / 'manifest.json').write_text(json.dumps(m))


def table(c, name):
    p = c.out / 'tables' / f'{name}.parquet'
    return pq.read_table(p).to_pylist() if p.exists() else []


def all_lines(c, prefix=''):
    out = []
    for f in sorted((c.out / 'rdf' / 'current').glob(f'{prefix}*.nt.gz')):
        with gzip.open(f, 'rt') as fh:
            out += fh.read().splitlines()
    return out


# ---------------------------------------------------------------- reading the scraper's data
def test_source_follows_scraper_run_semantics(cfg):
    runs = source.current_runs(cfg.scraper_data_dir, 'in_vitro')
    assert [r.name for r in runs] == ['20260104-020000', '20260111-020000']          # update chains onto its full run
    d = source.describe(cfg.scraper_data_dir, 'in_vitro')
    assert d['unfinished_runs'] == ['20260118-020000']                                 # no manifest.json -> ignored
    stats = {}
    recs = {pmid: (rec['title'], run) for pmid, _, rec, *_, run, _f in source.iter_raw(runs, stats)}
    assert recs[930000002] == ('Revised title: a lateral flow test for procalcitonin.', '20260111-020000')  # newest copy wins
    assert stats['records'] == 4 and stats['duplicates_skipped'] == 1


def test_out_dir_inside_scraper_data_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        config.ScraperKGConfig(scraper_data_dir=str(tmp_path), out_dir=str(tmp_path / 'kg'), fda_catalog_dir=str(tmp_path)).validate()


def test_build_never_writes_into_scraper_folder(cfg):
    before = sorted((p.relative_to(cfg.scraper_data_dir), p.stat().st_mtime_ns) for p in Path(cfg.scraper_data_dir).rglob('*'))
    build.build(cfg)
    after = sorted((p.relative_to(cfg.scraper_data_dir), p.stat().st_mtime_ns) for p in Path(cfg.scraper_data_dir).rglob('*'))
    assert before == after


# ---------------------------------------------------------------- extraction and links
def test_extraction_and_regulatory_links(cfg):
    rep = build.build(cfg)
    assert rep['status'] == 'ok' and rep['counts']['records'] == 4
    links = {(r['pmid'], r['scheme'], r['value']): r for r in table(cfg, 'fda_links')}
    k = links[(930000001, '510k', 'K123456')]
    assert k['status'] == 'asserted' and k['fda_iri'] == 'http://medicaldevice.com/ontology/k510/k123456' and k['context']
    pc = links[(930000001, 'product-code', 'NIQ')]
    assert pc['status'] == 'category' and pc['fda_iri'] == 'http://medicaldevice.com/ontology/product-code/niq'   # one canonical IRI
    assert table(cfg, 'ivd_links')[0]['iri'] == 'http://medicaldevice.com/ontology/ivd_home_use_test/k123456'
    m = table(cfg, 'maude_mentions')[0]
    assert (m['report_number'], m['status']) == ('2023950-2025-00169', 'asserted')
    eps = {(r['pmid'], r['endpoint'], r['term']) for r in table(cfg, 'endpoints')}
    assert (930000001, 'cytotoxicity', 'MTT assay') in eps and (930000001, 'cytotoxicity', 'ISO 10993-5') in eps
    assert (930000002, 'diagnostic_accuracy', 'sensitivity/specificity') in eps and (930000002, 'analytical_performance', 'limit of detection') in eps
    assert (930000004, 'hemocompatibility', 'hemolysis') in eps and (930000003, 'mechanical', 'fracture resistance') in eps
    stds = {(r['pmid'], r['standard']) for r in table(cfg, 'standards')}
    assert {(930000001, 'ISO 10993-5'), (930000004, 'ISO 10993-4')} <= stds
    mats = {(r['pmid'], r['material'], r['mesh_ui']) for r in table(cfg, 'materials')}
    assert (930000001, 'titanium', 'D014025') in mats and (930000004, 'polyetheretherketone', None) in mats
    models = {(r['pmid'], r['model']) for r in table(cfg, 'study_models')}
    assert (930000001, 'in_vitro') in models and (930000003, 'in_vitro') in models
    ents = {(r['pmid'], r['iri']) for r in table(cfg, 'entities')}
    assert (930000001, 'https://www.cellosaurus.org/CVCL_0462') in ents          # PubTator3 "CVCL:0462" form
    rel = table(cfg, 'relations')[0]
    assert (rel['entity1_iri'], rel['entity2_iri']) == ('http://id.nlm.nih.gov/mesh/D014025', 'http://id.nlm.nih.gov/mesh/D007249')
    assert {(r['pmid'], r['gene_iri']) for r in table(cfg, 'biomarker_candidates')} >= {(930000001, 'http://identifiers.org/ncbigene/3569')}
    assert table(cfg, 'analyte_candidates')[0]['iri'].endswith('/procalcitonin')
    agree = rep['tables']['fda_number_agreement_with_scraper']
    assert agree['scraper_numbers'] == 1 and agree['in_both'] == 1


def test_rdf_is_valid_text_free_and_separates_candidates(cfg):
    build.build(cfg)
    rep = validate.validate(cfg)
    assert rep['valid'], rep
    pubs, cands = all_lines(cfg, 'publications'), all_lines(cfg, 'candidates')
    body = '\n'.join(pubs + cands + all_lines(cfg, 'provenance'))
    assert 'SENTINEL-ABSTRACT-TEXT' not in body
    assert any('mentionsFdaRecord> <http://medicaldevice.com/ontology/k510/k123456>' in x for x in pubs)
    assert any('citesMaudeReport> <http://medicaldevice.com/resource/report/2023950-2025-00169>' in x for x in pubs)
    assert any('mentionsIvdTest>' in x for x in pubs)
    assert not any('Candidate>' in x for x in pubs)                       # candidates never in the confirmed graphs
    assert any('AnalyteCandidate>' in x for x in cands) and any('BiomarkerCandidate>' in x for x in cands)
    assert any('inScraperTopic> "in_vitro"' in x for x in pubs)


def test_maude_join_on_asserted_path(cfg):
    build.build(cfg)
    rep = validate.maude_check(cfg)['results']
    cat = rep['same_product_category']
    assert cat['distinct_publications'] == 1 and cat['maude_reports_reachable'] == 2     # NIQ has two synthetic reports
    dev = rep['derived_device_match']                                                       # K123456 trade name contains MAUDE label
    assert dev['distinct_publications'] == 1 and dev['maude_reports_reachable'] == 2
    assert rep['explicit_report_reference']['maude_reports_reachable'] == 1
    assert rep['candidate_commercial_device_weak']['distinct_publications'] == 0


# ---------------------------------------------------------------- incremental behaviour
def test_rebuild_is_noop_and_deterministic(cfg):
    build.build(cfg)
    first = {p.name: p.read_bytes() for p in (cfg.out / 'rdf' / 'current').glob('*.nt.gz')}
    assert build.build(cfg)['status'] == 'unchanged'
    build.build(cfg, force=True)
    second = {p.name: p.read_bytes() for p in (cfg.out / 'rdf' / 'current').glob('*.nt.gz')}
    assert first == second                                                     # byte-identical graphs


def test_weekly_update_changes_only_affected_graphs(cfg):
    build.build(cfg)
    topic = Path(cfg.scraper_data_dir) / 'raw' / 'in_vitro'
    new = topic / '20260125-020000'
    shutil.copytree(topic / '20260111-020000', new)
    xml = (new / 'efetch-00001.xml').read_text().replace('Hemolysis testing of a PEEK spinal cage', 'Hemolysis and cytotoxicity testing of a PEEK spinal cage')
    (new / 'efetch-00001.xml').write_text(xml)
    refresh_manifest(new, previous_run='20260111-020000')
    rep = build.build(cfg)
    assert rep['counts'].get('changed') == 1 and rep['counts'].get('new', 0) == 0
    changed = json.loads(next((cfg.out / 'rdf' / 'deltas').glob('*/delta.json')).read_text())['changed_graphs']
    stems = {c['stem'] for c in changed}
    # 930000004 changed content; 930000002 is unchanged but now comes from the newer run (its provenance triple changes)
    allowed = {f'publications-b{p % cfg.buckets:03d}' for p in (930000004, 930000002)}
    assert f'publications-b{930000004 % cfg.buckets:03d}' in stems and 'provenance' in stems
    assert {s for s in stems if s.startswith('publications')} <= allowed
    assert all(s not in stems for s in {f'publications-b{p % cfg.buckets:03d}' for p in (930000001, 930000003)} - allowed)
    delta = next((cfg.out / 'rdf' / 'deltas').glob('*/'))
    assert (delta / 'apply-delta.sh').exists() and list(delta.glob('publications-*.added.nt.gz'))


def test_new_full_run_removes_dropped_records(cfg):
    build.build(cfg)
    topic = Path(cfg.scraper_data_dir) / 'raw' / 'in_vitro'
    new = topic / '20260201-020000'
    shutil.copytree(topic / '20260104-020000', new)
    xml = (new / 'efetch-00001.xml').read_text()
    start = xml.index('<PubmedArticle><MedlineCitation Status="MEDLINE" Owner="NLM"><PMID Version="1">930000003')
    end = xml.index('</PubmedArticle>', start) + len('</PubmedArticle>')
    (new / 'efetch-00001.xml').write_text(xml[:start] + xml[end:])
    refresh_manifest(new)
    rep = build.build(cfg, allow_removals=True)
    assert rep['counts']['removed'] == 2          # 930000003 dropped; 930000004 only existed in the old chain's update
    assert not any('pubmed.ncbi.nlm.nih.gov/930000003/' in x.split(' ')[0] for x in all_lines(cfg))


def test_limited_build_is_partial_and_removes_nothing(cfg):
    build.build(cfg)
    rep = build.build(cfg, limit=1, force=True)
    assert rep['status'] == 'partial' and rep['counts']['removed'] == 0


def test_processed_tables_fallback(cfg):
    cfg.source = 'processed'
    rep = build.build(cfg)
    assert rep['source'] == 'processed' and rep['counts']['records'] == 2
    ents = {r['iri'] for r in table(cfg, 'entities')}
    assert 'https://www.cellosaurus.org/CVCL_0462' in ents
    assert validate.validate(cfg)['valid']


def test_concurrent_build_is_refused(cfg):
    import fcntl
    (cfg.out / 'state').mkdir(parents=True)
    with open(cfg.out / 'state' / 'build.lock', 'w') as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(RuntimeError):
            build.build(cfg)


# ---------------------------------------------------------------- vocabulary units
@pytest.mark.parametrize('text,expected', [
    ('tested per ISO 10993-5:2009', 'ISO 10993-5'), ('ASTM F2129-19 corrosion', 'ASTM F2129'), ('per CLSI EP17-A2', 'CLSI EP17'),
    ('IEC 60601-1-2 compliance', 'IEC 60601-1-2'), ('USP <87> cytotoxicity', 'USP <87>')])
def test_standard_normalization(text, expected):
    assert [s['standard'] for s in invitro.extract([('abstract', text)], [], [])['standards']] == [expected]


def test_ambiguous_abbreviations_are_not_materials():
    mats = {m['material'] for m in invitro.extract([('abstract', 'HA levels and TCP/IP were measured; ha.')], [], [])['materials']}
    assert 'hydroxyapatite' not in mats and 'tricalcium phosphate' not in mats


def test_pubtator_cellosaurus_colon_form():
    assert pubtator.entity_iris('CVCL:0030', 'CellLine', 'cvcl') == ['https://www.cellosaurus.org/CVCL_0030']
    assert pubtator.entity_iris('CVCL_0030', 'CellLine', None) == ['https://www.cellosaurus.org/CVCL_0030']


# ---------------------------------------------------------------- production safety
def _new_run(cfg, src, name, mode=None, edit=None, **changes):
    topic = Path(cfg.scraper_data_dir) / 'raw' / 'in_vitro'
    shutil.copytree(topic / src, topic / name)
    if edit:
        p = topic / name / 'efetch-00001.xml'
        p.write_text(edit(p.read_text()))
    if mode:
        changes['mode'] = mode
    refresh_manifest(topic / name, **changes)
    return topic / name


def test_sample_runs_never_replace_the_dataset(cfg):
    build.build(cfg)
    _new_run(cfg, '20260104-020000', '20260301-020000', mode='sample', sample_limit=1)
    assert build.build(cfg)['status'] == 'unchanged'


def test_corrupted_source_file_is_refused_and_graph_unchanged(cfg):
    build.build(cfg)
    before = build.active_release(cfg)
    run = Path(cfg.scraper_data_dir) / 'raw' / 'in_vitro' / '20260111-020000'
    p = run / 'efetch-00001.xml'
    p.write_bytes(p.read_bytes().replace(b'Revised', b'REVISED'))        # same size, different content
    with pytest.raises(source.IntegrityError):
        build.build(cfg, force=True)
    assert build.active_release(cfg) == before


def test_empty_update_run_is_harmless(cfg):
    build.build(cfg)
    run = _new_run(cfg, '20260111-020000', '20260201-020000')
    (run / 'efetch-00001.xml').unlink()
    m = json.loads((run / 'manifest.json').read_text())
    m.update(files=[], records_returned=0, pmids_requested=0)
    (run / 'manifest.json').write_text(json.dumps(m))
    rep = build.build(cfg)
    assert rep['status'] == 'ok' and rep['counts']['removed'] == 0 and rep['counts']['records'] == 4


def test_unfinished_pubtator_is_skipped_then_picked_up(cfg):
    run = Path(cfg.scraper_data_dir) / 'raw' / 'in_vitro' / '20260104-020000' / 'pubtator'
    manifest = (run / 'manifest.json').read_text()
    (run / 'manifest.json').unlink()                                    # annotate still running
    rep = build.build(cfg)
    assert '20260104-020000' in rep['pubtator']['runs_not_annotated'] and not table(cfg, 'relations')
    (run / 'manifest.json').write_text(manifest)                        # annotate finished
    rep = build.build(cfg)
    assert rep['counts'].get('changed', 0) >= 2 and table(cfg, 'relations')


def test_mass_removal_is_refused_without_permission(cfg):
    cfg.max_removal_fraction, cfg.removal_guard_min = 0.0, 0
    build.build(cfg)
    release = build.active_release(cfg)
    drop = lambda x: x[:x.index('<PubmedArticle><MedlineCitation Status="MEDLINE" Owner="NLM"><PMID Version="1">930000003')] + '</PubmedArticleSet>\n'
    _new_run(cfg, '20260104-020000', '20260201-020000', edit=drop)
    with pytest.raises(build.RemovalGuard):
        build.build(cfg)
    assert build.active_release(cfg) == release
    assert build.build(cfg, allow_removals=True)['counts']['removed'] == 2      # 930000003 dropped; 930000004 not in the new chain


def test_interrupted_build_leaves_graph_and_recovers(cfg, monkeypatch):
    build.build(cfg)
    release = build.active_release(cfg)
    _new_run(cfg, '20260111-020000', '20260125-020000', edit=lambda x: x.replace('Hemolysis testing', 'Hemolysis and cytotoxicity testing'))
    calls = {'n': 0}
    real = build.rdfout.write_sorted

    def crash(path, lines):
        calls['n'] += 1
        if calls['n'] == 2:
            raise KeyboardInterrupt('simulated kill')
        return real(path, lines)
    monkeypatch.setattr(build.rdfout, 'write_sorted', crash)
    with pytest.raises(KeyboardInterrupt):
        build.build(cfg)
    assert build.active_release(cfg) == release                        # nothing activated
    monkeypatch.setattr(build.rdfout, 'write_sorted', real)
    rep = build.build(cfg)
    assert rep['status'] == 'ok' and rep['validation']['valid']
    assert not list((cfg.out / 'rdf' / 'releases').glob('.staging-*'))
    clean = {p.name: p.read_bytes() for p in build.active_release(cfg).glob('publications-*.nt.gz')}
    build.build(cfg, force=True)
    assert clean == {p.name: p.read_bytes() for p in build.active_release(cfg).glob('publications-*.nt.gz')}


def test_failed_validation_never_activates(cfg, monkeypatch):
    build.build(cfg)
    release = build.active_release(cfg)
    real = validate.validate
    monkeypatch.setattr(validate, 'validate', lambda *a, **k: dict(real(*a, **k), valid=False))
    rep = build.build(cfg, force=True)
    assert rep['status'] == 'failed-validation' and build.active_release(cfg) == release
    assert (cfg.out / 'rdf' / 'failed').is_dir()


def test_rollback_restores_previous_release_and_next_build_recovers(cfg):
    build.build(cfg)
    first = build.active_release(cfg)
    _new_run(cfg, '20260111-020000', '20260125-020000', edit=lambda x: x.replace('Hemolysis testing', 'Hemolysis and cytotoxicity testing'))
    build.build(cfg)
    second = build.active_release(cfg)
    assert second != first
    res = build.rollback(cfg)
    assert res['to_release'] == first.name and build.active_release(cfg) == first
    rep = build.build(cfg)
    assert rep['status'] == 'ok' and rep['validation']['valid']
    assert {p.name: p.read_bytes() for p in build.active_release(cfg).glob('publications-*.nt.gz')} == \
           {p.name: p.read_bytes() for p in second.glob('publications-*.nt.gz')}
    # the delta is computed against the restored (active) release, so it contains every graph that differs from it
    differing = {p.name[:-6] for p in second.glob('*-b*.nt.gz') if p.read_bytes() != (first / p.name).read_bytes()}
    delta = json.loads((cfg.out / 'rdf' / 'deltas' / rep['build'] / 'delta.json').read_text())
    assert differing and differing <= {c['stem'] for c in delta['changed_graphs']}


def test_consecutive_updates_unchanged_changed_removed(cfg):
    assert build.build(cfg)['status'] == 'ok'
    assert build.build(cfg)['status'] == 'unchanged'
    _new_run(cfg, '20260111-020000', '20260125-020000', edit=lambda x: x.replace('Hemolysis testing', 'Hemolysis and cytotoxicity testing'))
    r2 = build.build(cfg)
    assert r2['counts'].get('changed') == 1 and r2['rdf']['deltas']['changed_graphs'] >= 2
    drop = lambda x: x[:x.index('<PubmedArticle><MedlineCitation Status="MEDLINE" Owner="NLM"><PMID Version="1">930000003')] + '</PubmedArticleSet>\n'
    _new_run(cfg, '20260104-020000', '20260201-020000', edit=drop)
    r3 = build.build(cfg, allow_removals=True)
    assert r3['counts']['removed'] == 2 and r3['validation']['valid']
    state = build.State(cfg.out / 'state' / 'scraperkg.sqlite')
    assert {p for (p,) in state.db.execute('SELECT pmid FROM tombstones')} == {930000003, 930000004}
    assert build.build(cfg)['status'] == 'unchanged'


def test_update_gate_reads_scraper_status_and_locks(cfg, tmp_path):
    repo = tmp_path / 'pubmed-scraper'
    (repo / 'logs').mkdir(parents=True)
    cfg.scraper_repo_dir = str(repo)
    assert build.update(cfg)['status'] == 'skipped'                      # no status file yet
    (repo / 'logs' / 'in_vitro.status').write_text('status=FAILED\ntopic=in_vitro\n')
    assert build.update(cfg)['status'] == 'skipped'
    (repo / 'logs' / 'in_vitro.status').write_text('status=PARTIAL\ntopic=in_vitro\nfinished=2026-01-11 02:30:00 UTC\n')
    lockdir = repo / 'logs' / '.in_vitro.lock.d'
    lockdir.mkdir()
    (lockdir / 'pid').write_text(str(__import__('os').getpid()))       # a live process holds the scraper lock
    assert 'in progress' in build.update(cfg)['reason']
    shutil.rmtree(lockdir)
    (Path(cfg.scraper_data_dir) / 'raw' / 'in_vitro' / '20260118-020000').touch()   # unfinished run modified just now
    assert 'in progress' in build.update(cfg)['reason']
    import os
    os.utime(Path(cfg.scraper_data_dir) / 'raw' / 'in_vitro' / '20260118-020000', (0, 0))
    assert build.update(cfg)['status'] == 'ok'
    assert build.update(cfg)['status'] == 'unchanged'


# ---------------------------------------------------------------- product-code matching
PCS = {'NHA': dict(device_name='Abutment, Implant, Dental, Endosseous', specialty='DE', canonical_iri='x/nha'),
       'DZE': dict(device_name='Implant, Endosseous, Root-Form', specialty='DE', canonical_iri='x/dze'),
       'MAL': dict(device_name='Graft, Vascular, Synthetic/Biologic Composite', specialty='CV', canonical_iri='x/mal'),
       'MCI': dict(device_name='Graft, Vascular, Hemodialysis Access, Synthetic/Biological Composite', specialty='CV', canonical_iri='x/mci'),
       'NDS': dict(device_name='Media, Culture, Ex Vivo, Tissue And Cell', specialty='PA', canonical_iri='x/nds'),
       'RFJ': dict(device_name='Process Control', specialty='CH', canonical_iri='x/rfj'),
       'HQL': dict(device_name='Intraocular Lens', specialty='OP', canonical_iri='x/hql')}


def _cls(cands, text, device_types=(), endpoints=(), applicants=None, brand_codes=(), confirmed=()):
    return {c['code']: c for c in pcmatch.classify(cands, text=text, affiliations='', device_types=list(device_types), endpoints=list(endpoints),
                                                    product_codes=PCS, applicants=applicants or {}, brand_codes=set(brand_codes), confirmed_codes=set(confirmed))}


def _c(code, matched, loc='abstract'):
    return dict(code=code, fda_iri=PCS[code]['canonical_iri'], name=PCS[code]['device_name'], matched=matched, location=loc)


def test_pc_specific_term_with_device_agreement_is_strong_never_confirmed():
    r = _cls([_c('NHA', 'implant abutment')], 'Fracture of dental implant abutment screws in endosseous implants', ['dental_implant'])
    assert r['NHA']['level'] == 'strong'


def test_pc_collision_keeps_best_covered_sibling():
    text = 'A synthetic biologic composite vascular graft was tested in a flow loop.'
    r = _cls([_c('MAL', 'vascular graft'), _c('MCI', 'vascular graft')], text, ['vascular_graft'])
    assert r['MAL']['level'] in ('strong', 'weak') and r['MCI']['level'] == 'rejected' and 'rejected:collision-better-sibling-code' in r['MCI']['signals']


def test_pc_lab_media_in_non_diagnostic_paper_rejected():
    r = _cls([_c('NDS', 'culture media')], 'Cells were grown in culture media on titanium discs.', ['dental_implant'])
    assert r['NDS']['level'] == 'rejected'


def test_pc_unrelated_terminology_without_device_context_rejected():
    r = _cls([_c('RFJ', 'process control')], 'Bioprocess control of a fermenter.', [])
    assert r['RFJ']['level'] == 'rejected'


def test_pc_generic_term_cannot_be_strong():
    r = _cls([_c('HQL', 'lens')], 'The intraocular lens was imaged.', ['ophthalmic_device'])
    assert r['HQL']['level'] == 'weak' and 'generic-term' in r['HQL']['signals']


def test_pc_manufacturer_of_another_code_is_not_a_signal():
    apps = {'DZE': {'straumann'}}
    r = _cls([_c('NHA', 'implant abutment')], 'Straumann implant abutment dental endosseous fracture.', ['dental_implant'], applicants=apps)
    assert not any(s.startswith('manufacturer-signal') for s in r['NHA']['signals'])


def test_pc_explicit_code_is_the_only_confirmed_level():
    r = _cls([_c('HQL', 'intraocular lens')], 'intraocular lens', ['ophthalmic_device'], confirmed=['HQL'])
    assert r['HQL']['level'] == 'confirmed' and 'explicit-product-code-or-identifier' in r['HQL']['signals']


def test_maude_generic_label_is_never_a_verified_device(cfg, tmp_path):
    ttl = tmp_path / 'fda_ttl'
    shutil.copytree(FIX / 'fda_ttl', ttl)
    (ttl / 'maude.ttl').write_text((ttl / 'maude.ttl').read_text().replace('ex:label "SYNTHOSTENT"', 'ex:label "CORONARY STENT"'))
    fdaextra.build(ttl, cfg.fda_catalog_dir)
    build.build(cfg)
    assert not [r for r in table(cfg, 'maude_device_links') if r['level'] == 'verified']


# ---------------------------------------------------------------- extraction dimensions
def test_devices_methods_and_models_are_kept_apart():
    out = invitro.extract([('abstract', 'Zirconia crowns were thermocycled and loaded to failure in a universal testing machine; '
                                        'fracture surfaces were examined by SEM. L929 fibroblasts were exposed to extracts (MTT).')], [], [])
    dev = {d['device_type'] for d in out['device_types']}
    assert dev == {'dental_restoration'}                                         # SEM / testing machine are methods, not devices
    assert {'electron_microscopy', 'universal_testing_machine'} <= {m['method'] for m in out['methods']}
    assert {'cell_line', 'simulated_environment', 'bench_test_rig'} <= {m['model_type'] for m in out['model_types']}
    assert {'mechanical', 'cytotoxicity'} <= {e['endpoint'] for e in out['endpoints']}


def test_reviews_get_no_measurement_claims():
    out = invitro.extract([('abstract', 'This review summarizes in vitro cytotoxicity and tensile strength of dental implants.')], [], ['Review'])
    assert not out['endpoints'] and not out['study_models'] and {d['device_type'] for d in out['device_types']} == {'dental_implant'}


def test_background_in_vivo_mentions_are_not_in_vivo_evidence():
    out = invitro.extract([('abstract', 'Future in vivo studies are needed. Cells were cultured on PEEK in vitro.')], ['Animals'], [])
    assert {m['model'] for m in out['study_models']} == {'in_vitro'}


def test_abstract_leak_is_detected(cfg, monkeypatch):
    build.build(cfg)
    rel = build.active_release(cfg)
    frags = validate._abstract_fragments(cfg)
    assert frags
    import gzip as gz
    f = rel / 'provenance.nt.gz'
    lines = gz.open(f, 'rt').read().splitlines() + [f'<urn:x> <http://www.w3.org/2000/01/rdf-schema#label> "{frags[0]} leaked" .']
    f.unlink()
    with gz.open(f, 'wt') as fh:
        fh.write('\n'.join(lines) + '\n')
    assert validate.validate(cfg)['abstract_leaks'] == 1


def test_incremental_reuse_equals_full_rebuild(cfg):
    build.build(cfg)
    _new_run(cfg, '20260111-020000', '20260125-020000', edit=lambda x: x.replace('Hemolysis testing', 'Hemolysis and cytotoxicity testing'))
    rep = build.build(cfg)
    assert rep['counts']['files_reused'] >= 1
    inc = {p.name: p.read_bytes() for p in build.active_release(cfg).glob('*-b*.nt.gz')}
    build.build(cfg, force=True)
    assert inc == {p.name: p.read_bytes() for p in build.active_release(cfg).glob('*-b*.nt.gz')}


def test_incomplete_newer_run_does_not_hide_older_copy(cfg):
    """A newer run that requested a PMID but did not return it must not cause the older copy to be skipped."""
    drop = lambda x: x[:x.index('<PubmedArticle><MedlineCitation Status="In-Process" Owner="NLM"><PMID Version="1">930000004')] + '</PubmedArticleSet>\n'
    run = _new_run(cfg, '20260111-020000', '20260125-020000', edit=drop)
    m = json.loads((run / 'manifest.json').read_text())
    m.update(pmids_requested=2, records_returned=1)          # 930000004 requested (pmids.txt) but not returned
    (run / 'manifest.json').write_text(json.dumps(m))
    rep = build.build(cfg)
    assert rep['counts']['records'] == 4 and any(r['pmid'] == 930000004 for r in table(cfg, 'publications'))


def test_deleted_base_run_is_refused_and_graph_kept(cfg):
    build.build(cfg)
    release = build.active_release(cfg)
    shutil.rmtree(Path(cfg.scraper_data_dir) / 'raw' / 'in_vitro' / '20260104-020000')   # base of the update chain deleted by hand
    with pytest.raises(FileNotFoundError):
        build.build(cfg)
    assert build.active_release(cfg) == release


# ---------------------------------------------------------------- NCT -> ClinicalTrials.gov
def _ctgov_cache(path, ncts):
    import pyarrow as pa
    from mdkg import ctgov
    rows = [dict(nct=n, title=f'SYNTHETIC trial {n}', official_title=None, status='COMPLETED', study_type='INTERVENTIONAL', phases=['NA'],
                 start_date=None, last_update='2025-01-01', sponsor='Acme', sponsor_class='INDUSTRY', collaborators=[], is_fda_regulated_device=True,
                 is_fda_regulated_drug=False, org_study_id=None, secondary_ids=[], has_device_intervention=True, fetched_at='2026-01-01T00:00:00Z',
                 fetch_mode='targeted') for n in ncts]
    (path / 'studies').mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=ctgov.SCHEMAS['studies']), path / 'studies' / 'data.parquet')
    (path / 'interventions').mkdir()
    pq.write_table(pa.Table.from_pylist([dict(nct=ncts[0], idx=0, type='DEVICE', name='Synthostent', description=None, other_names=[], mesh_ids=[])],
                                        schema=ctgov.SCHEMAS['interventions']), path / 'interventions' / 'data.parquet')


def test_nct_links_from_databank_and_text_with_registry_verification(cfg, tmp_path):
    add = ('<DataBankList CompleteYN="Y"><DataBank><DataBankName>ClinicalTrials.gov</DataBankName><AccessionNumberList>'
           '<AccessionNumber>NCT01234567</AccessionNumber></AccessionNumberList></DataBank></DataBankList></Article>')
    def edit(x):
        head, tail = x.split('<PMID Version="1">930000004</PMID>', 1)
        tail = tail.replace('</Article>', add, 1).replace('platelet adhesion were assessed in vitro.', 'platelet adhesion were assessed in vitro (NCT07654321).', 1)
        return head + '<PMID Version="1">930000004</PMID>' + tail
    _new_run(cfg, '20260111-020000', '20260125-020000', edit=edit)
    _ctgov_cache(tmp_path / 'ctgov', ['NCT01234567'])
    cfg.ctgov_dir = str(tmp_path / 'ctgov')
    rep = build.build(cfg)
    assert rep['validation']['valid']
    links = {(r['pmid'], r['nct'], r['method']) for r in table(cfg, 'trial_links')}
    assert links == {(930000004, 'NCT01234567', 'pubmed-databank'), (930000004, 'NCT07654321', 'text-mention')}
    pubs = all_lines(cfg, 'publications')
    assert any('<https://pubmed.ncbi.nlm.nih.gov/930000004/> <http://medicaldevice.com/ontology/pubmed/relatedTrial> <https://clinicaltrials.gov/study/NCT01234567>' in x for x in pubs)
    assert any('<https://clinicaltrials.gov/study/NCT01234567> <http://medicaldevice.com/ontology/pubmed/registryVerified> "true"' in x for x in pubs)
    # cache consulted but study absent: registryVerified false (same rule as the bulk generator), never omitted or true
    assert any('<https://clinicaltrials.gov/study/NCT07654321> <http://medicaldevice.com/ontology/pubmed/registryVerified> "false"' in x for x in pubs)
    assert any('DeviceIntervention' in x for x in pubs)


def test_ctgov_cache_change_rerenders(cfg, tmp_path):
    cfg.ctgov_dir = str(tmp_path / 'ctgov')
    build.build(cfg)
    _ctgov_cache(tmp_path / 'ctgov', ['NCT09999999'])          # registry cache changed -> identity changed -> rebuild
    assert build.build(cfg)['status'] == 'ok'


# ---------------------------------------------------------------- scraper >= 2026-10-23: all.status + .pipeline.lock
def test_gate_reads_all_status_per_topic_lines(cfg, tmp_path):
    repo = tmp_path / 'scraper'
    (repo / 'logs').mkdir(parents=True)
    cfg.scraper_repo_dir = str(repo)
    st = repo / 'logs' / 'all.status'
    st.write_text('status=PARTIAL\ntarget=all\nmode=auto\nstarted=2026-10-25 02:00:00 EDT\nfinished=2026-10-25 02:40:00 EDT\nexit_code=3\n'
                  'log=logs/all-x.log\nin_vitro=FAILED\nin_vivo=PARTIAL\n')
    r = build.update(cfg)
    assert r['status'] == 'skipped' and 'in_vitro' in r['reason'] and 'FAILED' in r['reason']
    st.write_text(st.read_text().replace('in_vitro=FAILED', 'in_vitro=OK'))          # run PARTIAL overall, our topic OK -> build
    assert build.update(cfg)['status'] == 'ok'
    # an older per-topic status file must not override the newer all.status
    (repo / 'logs' / 'in_vitro.status').write_text('status=FAILED\ntopic=in_vitro\nfinished=2026-10-11 02:30:00 EDT\n')
    assert build.update(cfg)['status'] == 'unchanged'


def test_gate_respects_pipeline_lock(cfg, tmp_path):
    import fcntl
    import os
    repo = tmp_path / 'scraper'
    (repo / 'logs').mkdir(parents=True)
    cfg.scraper_repo_dir = str(repo)
    (repo / 'logs' / 'all.status').write_text('status=OK\nfinished=2026-10-25 02:40:00 EDT\nin_vitro=OK\n')
    with open(repo / 'logs' / '.pipeline.lock', 'w') as fh:                    # run_pipeline.sh: exec 9>logs/.pipeline.lock; flock -n 9
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert 'pipeline.lock' in build.update(cfg)['reason']
    (repo / 'logs' / '.pipeline.lock.d').mkdir()                              # no-flock fallback: lock dir with live pid
    (repo / 'logs' / '.pipeline.lock.d' / 'pid').write_text(str(os.getpid()))
    assert 'in progress' in build.update(cfg)['reason']
    shutil.rmtree(repo / 'logs' / '.pipeline.lock.d')
    assert build.update(cfg)['status'] == 'ok'


def test_graph_store_parameter_is_bare_iri(cfg):
    build.build(cfg)
    script = (build.active_release(cfg) / 'graphdb' / 'load-full.sh').read_text()
    assert 'put publications-b000.nt.gz urn%3Amdkg%3Ascraper%3Ain_vitro%3Apublications-b000' in script
    assert '%3C' not in script and 'graph=urn%3Amdkg%3Ascraper%3Ain_vitro%3Aontology' in script


def test_link_review_template_and_scoring(cfg, tmp_path):
    import csv
    from mdkg.scraperkg import cli
    build.build(cfg)
    res = cli.link_review_template(cfg, tmp_path / 'review', per_kind=10, seed=1)
    assert res['rows'] > 0 and 'fda_identifier/asserted' in res['by_kind_level'] and not any('confirmed' in k for k in res['by_kind_level'])
    rows = list(csv.DictReader(open(tmp_path / 'review' / 'link_review_template.csv')))
    assert 'level' not in rows[0] and all(r['judgement'] == '' for r in rows)              # reviewers never see the pipeline level
    for i, r in enumerate(rows):
        r['judgement'] = 'correct' if i % 2 == 0 else 'incorrect'
    with open(tmp_path / 'filled.csv', 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    scores = cli.eval_links(tmp_path / 'filled.csv', tmp_path / 'review' / 'link_key_HIDDEN_from_reviewers.json')
    assert sum(v['judged'] for v in scores.values()) == len(rows)
    assert cli.kappa({'a': 'correct', 'b': 'incorrect'}, {'a': 'correct', 'b': 'incorrect'})['kappa'] == 1.0
    k = cli.kappa({'a': 'correct', 'b': 'correct', 'c': 'incorrect', 'd': 'incorrect'}, {'a': 'correct', 'b': 'incorrect', 'c': 'correct', 'd': 'incorrect'})
    assert k == dict(rows_both=4, agreement=0.5, kappa=0.0)
