"""mdkg-scraperkg: build a validated RDF knowledge graph from pubmed-scraper outputs (never scrapes PubMed itself).

Everyday commands (see RUN_IN_VITRO.md):
    demo                      small end-to-end run on local sample data; no config needed
    doctor                    check Python, packages, paths, disk space, FDA catalog
    inspect                   what the scraper has produced (runs, chain, PubTator status, integrity)
    build [--limit N]         build or incrementally update the graph (validated before it becomes current)
    update                    like build, but only after the scraper reports a finished OK/PARTIAL run
    validate                  validate the current release (RDF, ontology, FDA IRIs, integrity, SHACL, no abstracts)
    stats                     graph statistics
    maude-check               FDA/MAUDE relationship queries against the real FDA TTL (temporary in-memory store)
    graphdb-check             GraphDB import readiness (scripts, named graphs, full temporary load, example queries)
    rollback [--to RELEASE]   re-activate the previous graph release
    status                    builds, releases, updates
Setup / evaluation:
    fda-build, fda-extra      FDA catalog and MAUDE/IVD/CLIA projections from the FDA TTL (read-only)
    ctgov-fetch               fetch ClinicalTrials.gov records for linked NCT numbers into ctgov_dir (network; then rebuild)
    review-template N         human annotation template for a gold-standard evaluation (extraction)
    link-review-template      human review template for FDA / product-code / MAUDE / trial links; eval-links scores it
    eval-extraction           score extraction against reference labels
"""
import argparse
import json
import os
import platform
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

from ..util import setup_logging
from . import build as build_mod
from . import config as config_mod
from . import fdaextra, source
from . import validate as validate_mod

REPO = Path(__file__).resolve().parents[3]
WORKSPACE = REPO.parent


def _print(res, as_json, text=None):
    if as_json or text is None:
        print(json.dumps(res, indent=2, default=str))
    else:
        print(text)


def doctor(cfg=None, cfg_path=None):
    """Return (lines, ok). Each line is 'OK|WARN|FAIL  message'."""
    lines, ok = [], True

    def add(level, msg):
        nonlocal ok
        lines.append(f'{level:<5} {msg}')
        ok = ok and level != 'FAIL'

    v = sys.version_info
    add('OK' if v >= (3, 10) else 'FAIL', f'Python {platform.python_version()} ({sys.executable}); 3.10+ required')
    for mod in ('lxml', 'pyarrow', 'pyoxigraph', 'pyshacl', 'rdflib'):
        try:
            m = __import__(mod)
            ver = getattr(m, '__version__', None) or getattr(getattr(m, 'etree', None), '__version__', '?')
            add('OK', f'package {mod} {ver}')
        except ImportError:
            add('FAIL' if mod in ('lxml', 'pyarrow', 'pyoxigraph') else 'WARN', f'package {mod} missing (pip install -r requirements-scraperkg.txt)')
    if cfg is None:
        add('WARN', 'no --config given: only the environment was checked')
        return lines, ok
    add('OK', f'config {cfg_path}')
    data = Path(cfg.scraper_data_dir)
    topic_dir = data / 'raw' / cfg.topic
    if not topic_dir.is_dir():
        add('FAIL', f'scraper data: {topic_dir} not found (scraper_data_dir must be the folder that contains raw/ and processed/)')
    else:
        fin, unf = source.finished_runs(topic_dir), source.unfinished_runs(topic_dir)
        runs = source.current_runs(data, cfg.topic, cfg.run, cfg.include_sample_runs)
        add('OK' if runs else 'FAIL', f'scraper data: {len(fin)} finished run(s), {len(unf)} unfinished; dataset = {[r.name for r in runs] or "none"}')
        for r in runs:
            ok_pt, why = source.pubtator_ok(r, checksums=False)
            add('OK' if ok_pt else 'WARN', f'PubTator3 for {r.name}: {why}')
        if not os.access(data, os.R_OK):
            add('FAIL', f'scraper data not readable: {data}')
    out = Path(cfg.out_dir)
    parent = out if out.exists() else next((p for p in out.parents if p.exists()), Path('/'))
    add('OK' if os.access(parent, os.W_OK) else 'FAIL', f'output folder {out} (writable: {os.access(parent, os.W_OK)})')
    free = shutil.disk_usage(parent).free / 2 ** 30
    add('OK' if free > cfg.reserve_free_gib + 1 else 'FAIL', f'free disk {free:.1f} GiB (reserve {cfg.reserve_free_gib} GiB, output cap {cfg.max_out_gib} GiB)')
    cat = Path(cfg.fda_catalog_dir)
    need = ['records.parquet', 'product_codes.parquet', 'dictionary.json', 'catalog.json']
    missing = [n for n in need if not (cat / n).exists()]
    add('FAIL' if missing else 'OK', f'FDA catalog {cat}' + (f' missing {missing} (run: fda-build)' if missing else ''))
    add('OK' if (cat / 'extra' / 'extra.json').exists() else 'WARN', 'MAUDE/IVD/CLIA projections ' + ('present' if (cat / 'extra' / 'extra.json').exists()
                                                                                                     else 'missing (run: fda-extra)'))
    from .. import fdaprofile
    prof = fdaprofile.get(cfg.fda_profile)
    add('OK', f'FDA schema profile {prof.name} ({prof.ns})')
    if cfg.fda_manifest:
        mf = Path(cfg.fda_manifest)
        if not mf.exists():
            add('FAIL', f'FDA manifest {mf} not found')
        else:
            listed = fdaprofile.read_manifest(mf)
            absent = [str(p) for p in listed if not p.exists()]
            roles = fdaprofile.files_by_role(cfg, prof)
            add('FAIL' if absent else 'OK', f'FDA manifest {mf}: {len(listed)} files (complete datasets + ontologies)' + (f'; missing {absent[:3]}' if absent else ''))
            add('OK' if {'k510', 'pma'} <= set(roles) else 'WARN', f'FDA catalog roles found in the manifest: {sorted(roles)}')
        for kind, files in fdaprofile.sample_files(cfg).items():
            for f in files:
                add('OK' if f.exists() else 'FAIL', f'{kind.upper()} SAMPLE file {f} (not complete data; counts are never totals)')
    elif cfg.fda_ttl_dir:
        add('OK' if Path(cfg.fda_ttl_dir).is_dir() else 'WARN', f'FDA TTL folder {cfg.fda_ttl_dir} (needed for fda-build, fda-extra, maude-check)')
    else:
        add('WARN', 'neither fda_ttl_dir nor fda_manifest set (needed for fda-build, fda-extra, maude-check)')
    if cfg.scraper_repo_dir:
        sts = sorted((Path(cfg.scraper_repo_dir) / 'logs').glob('*.status'))
        add('OK' if sts else 'WARN', f'scraper status files in {Path(cfg.scraper_repo_dir) / "logs"}: ' + (', '.join(s.name for s in sts) if sts else 'none (update will wait)'))
    for res in (cfg.mesh_vocab, cfg.invitro_vocab):
        add('OK' if Path(res).exists() else 'FAIL', f'resource {res}')
    active = build_mod.active_release(cfg) if (out / 'rdf').exists() else None
    add('OK', f'active graph release: {active.name if active else "none yet"}')
    return lines, ok


def stats_text(cfg, st):
    rep = None
    builds = sorted((cfg.out / 'builds').glob('*.json')) if (cfg.out / 'builds').is_dir() else []
    if builds:
        rep = json.loads(builds[-1].read_text())
    t = (rep or {}).get('tables', {})
    lines = [f"Graph release: {build_mod.active_release(cfg).name}", f"  publications        {st['publications']:,}",
             f"  triples             {st['triples']:,}  ({st['bytes'] / 2 ** 20:.1f} MiB on disk, {st['files']} files)",
             f"  main-graph triples  {st['triples_by_family'].get('publications', 0):,}   review-only candidate triples {st['triples_by_family'].get('candidates', 0):,}"]
    if t:
        agree = t.get('fda_number_agreement_with_scraper', {})
        lines += ['Extraction (rows in tables/):',
                  f"  device types {t.get('device_types', 0):,}  materials {t.get('materials', 0):,}  endpoints {t.get('endpoints', 0):,}  "
                  f"model systems {t.get('model_types', 0):,}  study models {t.get('study_models', 0):,}  methods {t.get('methods', 0):,}  standards {t.get('standards', 0):,}",
                  f"  PubTator3 entities {t.get('entities', 0):,}  relations {t.get('relations', 0):,}  biomarker candidates {t.get('biomarker_candidates', 0):,}",
                  'FDA / MAUDE:',
                  f"  FDA identifier links {t.get('fda_links', 0):,}  IVD links {t.get('ivd_links', 0):,}  MAUDE report citations {t.get('maude_mentions', 0):,}",
                  f"  product-code candidates {t.get('product_code_candidates', 0):,}  MAUDE device matches {t.get('maude_device_links', 0):,}  "
                  f"brand-name candidates {t.get('name_candidates', 0):,}",
                  f"  FDA numbers found by the scraper's own regex: {agree.get('scraper_numbers', 0)}"]
    lines += ['Link status counts: ' + ', '.join(f'{k}={v:,}' for k, v in sorted(st.get('link_status', {}).items())),
              'Candidate levels:   ' + (', '.join(f'{k}={v:,}' for k, v in sorted(st.get('candidate_levels', {}).items())) or 'none'),
              'Top classes:        ' + ', '.join(f"{k.split('/')[-1]}={v:,}" for k, v in list(st['by_class'].items())[:8]),
              f"Output folder: {cfg.out}"]
    return '\n'.join(lines)


def demo(args):
    """Small end-to-end run: real local sample if present, else the synthetic test fixtures. Never downloads anything."""
    sample = Path(args.scraper_data) if args.scraper_data else next((p for p in (WORKSPACE / 'scraper-data-sample',) if (p / 'raw').is_dir()), None)
    fixtures = REPO / 'tests' / 'fixtures_scraperkg'
    real = sample is not None
    data = sample if real else fixtures / 'data'
    out = Path(args.out) if args.out else WORKSPACE / 'scraperkg-demo-out'
    catalog = Path(args.fda_catalog) if args.fda_catalog else (WORKSPACE / 'mdkg-data' / 'fda' if (WORKSPACE / 'mdkg-data' / 'fda' / 'catalog.json').exists() else None)
    ttl = Path(args.fda_ttl) if args.fda_ttl else next((p for p in (WORKSPACE.parent / 'KG-Pipelines' / 'FDA_Parse_TPLC_Pipeline' / 'output' / 'digest_ttl',)
                                                        if p.is_dir()), None)
    print(f"== demo: {'REAL local scraper sample ' + str(data) if real else 'SYNTHETIC fixtures (no local sample found)'}")
    out.mkdir(parents=True, exist_ok=True)
    if catalog is None:
        catalog = out / 'fda-catalog'
        from .. import fdacatalog
        print(f'== building a small FDA catalog from the synthetic fixtures into {catalog}')
        fdacatalog.build(SimpleNamespace(fda_ttl_dir=str(fixtures / 'fda_ttl'), fda_files=['k510.ttl', 'product_classification.ttl'], fda_dir=catalog))
        fdaextra.build(fixtures / 'fda_ttl', catalog)
        ttl = fixtures / 'fda_ttl'
    cfg_path = out / 'demo-config.json'
    cfg_data = dict(scraper_data_dir=str(data), out_dir=str(out / 'graph'), fda_catalog_dir=str(catalog), fda_ttl_dir=str(ttl) if ttl else None,
                    topic='in_vitro', workers=args.workers, reserve_free_gib=2, max_out_gib=2)
    cfg_path.write_text(json.dumps(cfg_data, indent=2) + '\n')
    cfg = config_mod.load(cfg_path)
    lines, ok = doctor(cfg, cfg_path)
    print('== doctor\n' + '\n'.join('   ' + x for x in lines))
    if not ok:
        print('demo stopped: fix the FAIL lines above')
        return 1
    if not (Path(catalog) / 'extra' / 'extra.json').exists() and ttl:
        print('== fda-extra (MAUDE / IVD / CLIA projections)')
        fdaextra.build(ttl, catalog)
    print(f'== build (first {args.limit} records; a partial demo build)')
    rep = build_mod.build(cfg, limit=args.limit, workers=args.workers)
    if rep['status'] not in ('ok', 'partial', 'unchanged'):
        print(json.dumps(rep, indent=2, default=str))
        return 1
    print(f"   status {rep['status']}  records {rep.get('counts', {}).get('records')}  release {rep.get('release')}  ({rep.get('seconds')} s)")
    print('== validate')
    v = validate_mod.validate(cfg)
    print(f"   valid={v['valid']}  triples={v['triples']:,}  SHACL conforms={v['shacl']['conforms']}  abstract leaks={v['abstract_leaks']}  "
          f"integrity problems={sum(1 for k, x in v['integrity'].items() if not k.endswith('_count') and (len(x) if isinstance(x, list) else x))}")
    print('== stats')
    print('   ' + stats_text(cfg, v['stats']).replace('\n', '\n   '))
    print(f'\nDemo finished. Output: {out}\n  graph files: {cfg.out}/rdf/current/   tables: {cfg.out}/tables/   config: {cfg_path}')
    return 0 if v['valid'] else 1


def review_template(cfg, n, out, seed):
    """Human gold-standard workflow: blank annotation CSV + guide (reviewers never see predictions) + hidden predictions file."""
    import csv
    import random
    from . import extract_eval, invitro, taxonomy
    state = build_mod.State(cfg.out / 'state' / 'scraperkg.sqlite')
    pmids = sorted(p for (p,) in state.db.execute('SELECT pmid FROM records WHERE removed=0'))
    pick = sorted(random.Random(seed).sample(pmids, min(n, len(pmids))))
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    preds = extract_eval.predict(cfg.scraper_data_dir, cfg.topic, pick)
    titles = {p['pmid']: p['meta']['title'] for p in state.payloads() if p['pmid'] in set(pick)}
    with open(out / 'annotation_template.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['pmid', 'pubmed_url', 'title', 'study_models', 'model_types', 'endpoints', 'device_types', 'materials', 'other_materials',
                    'reviewer', 'notes'])
        for p in pick:
            w.writerow([p, f'https://pubmed.ncbi.nlm.nih.gov/{p}/', titles.get(p, ''), '', '', '', '', '', '', '', ''])
    guide = ['# Annotation guide (in-vitro device literature)', '',
             'Open each PubMed URL, read title + abstract, and fill the label columns with ";"-separated label keys from the lists below.',
             'Do not look at the pipeline output while annotating. Two independent reviewers per record are recommended; adjudicate',
             'disagreements and report agreement (Cohen\'s kappa per dimension) before using the labels as a gold standard.', '']
    for name, d in (('study_models', taxonomy.STUDY_MODELS), ('model_types', taxonomy.MODEL_TYPES), ('endpoints', taxonomy.ENDPOINTS),
                    ('device_types', taxonomy.DEVICE_TYPES)):
        guide += [f'## {name}', ''] + [f'- `{k}`: {v}' for k, v in d.items()] + ['']
    guide += ['## materials', '', ', '.join(f'`{m}`' for m in invitro.MATERIALS), '', 'Other materials go to `other_materials` as free text.', '',
              'Scoring: convert the CSV to JSON lines (one object per pmid with lists) and run',
              '`mdkg-scraperkg --config <cfg> eval-extraction --reference labels.jsonl`.']
    (out / 'ANNOTATION_GUIDE.md').write_text('\n'.join(guide) + '\n')
    (out / 'predictions_HIDDEN_from_reviewers.json').write_text(json.dumps({str(k): v for k, v in preds.items()}, indent=1))
    return dict(records=len(pick), folder=str(out), files=['annotation_template.csv', 'ANNOTATION_GUIDE.md', 'predictions_HIDDEN_from_reviewers.json'])


def link_review_template(cfg, out, per_kind, seed):
    """Human review of links: blank CSV (reviewer sees publication + proposed FDA/MAUDE/trial target, never the pipeline's level)
    and a hidden key (level per row) used by eval-links."""
    import csv
    import random
    import pyarrow.parquet as pq
    rnd = random.Random(seed)
    t = cfg.out / 'tables'
    read = lambda n: pq.read_table(t / f'{n}.parquet').to_pylist() if (t / f'{n}.parquet').exists() else []   # noqa: E731
    titles = {r['pmid']: r['title'] for r in read('publications')}
    items = []
    groups = [('fda_identifier', 'asserted', [r for r in read('fda_links') if r['status'] == 'asserted'],
               lambda r: (r['fda_iri'], f"FDA record {r['value']}{'/' + r['supplement'] if r['supplement'] else ''}: {r['name']}")),
              ('fda_product_code', 'category', [r for r in read('fda_links') if r['status'] == 'category'], lambda r: (r['fda_iri'], f"product code {r['value']}: {r['name']}"))]
    for lvl in ('strong', 'weak', 'rejected'):
        groups.append(('product_code_candidate', lvl, [r for r in read('product_code_candidates') if r['level'] == lvl],
                       lambda r: (r['fda_iri'], f"product code {r['code']}: {r['name']} (matched '{r['matched']}')")))
    for lvl in ('verified', 'strong', 'rejected'):
        groups.append(('maude_device', 'derived' if lvl == 'verified' else lvl, [r for r in read('maude_device_links') if r['level'] == lvl],
                       lambda r: (r['iri'], f"MAUDE device '{r['label']}' (same device as the FDA record the paper cites?)")))
    groups.append(('trial', 'asserted', read('trial_links'), lambda r: (r['trial_iri'], f"ClinicalTrials.gov {r['nct']}")))
    # reviewed before reference citations are enabled (they are extracted but not exported by default)
    groups.append(('fda_reference_citation', 'cited-in-references', [r for r in read('fda_links') if r['status'] == 'reference-citation'],
                   lambda r: (r['fda_iri'], f"reference list cites FDA document {r['value']}{'/' + r['supplement'] if r['supplement'] else ''}: {r['name']}")))
    for kind, lvl, rows, fmt in groups:
        for r in rnd.sample(rows, min(per_kind, len(rows))):
            iri, text = fmt(r)
            items.append(dict(kind=kind, level=lvl, pmid=r['pmid'], target_iri=iri, proposed=text))
    rnd.shuffle(items)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / 'link_review_template.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['row_id', 'pmid', 'pubmed_url', 'title', 'link_kind', 'proposed_target', 'target_iri', 'judgement', 'reviewer', 'notes'])
        for i, it in enumerate(items):
            w.writerow([f'L{i:04d}', it['pmid'], f"https://pubmed.ncbi.nlm.nih.gov/{it['pmid']}/", titles.get(it['pmid'], ''), it['kind'], it['proposed'],
                        it['target_iri'], '', '', ''])
    (out / 'link_key_HIDDEN_from_reviewers.json').write_text(json.dumps({f'L{i:04d}': dict(kind=it['kind'], level=it['level']) for i, it in enumerate(items)}, indent=1))
    (out / 'LINK_REVIEW_GUIDE.md').write_text('''# Link review guide

For each row open the PubMed URL (title + abstract) and judge the proposed target. Write `correct`, `incorrect` or `unsure` in
`judgement`; do not look at the pipeline output or the hidden key.

* FDA record: correct only if the paper refers to that exact submission/device (the identifier really denotes it).
* product code: correct if the device studied in the paper belongs to that FDA product-code category (category, not a specific product).
* MAUDE device: correct only if the paper studies or uses that specific commercial device (same product or product line), not just the same kind.
* ClinicalTrials.gov: correct if the paper reports, uses or is about that registered trial.
* FDA document cited in references: correct if the reference list really cites an FDA document (510(k) summary, PMA SSED,
  De Novo decision ...) for that exact record. This is NOT a claim that the paper studied the device; judge only the citation.

Two independent reviewers per row are recommended; adjudicate disagreements before scoring:
`mdkg-scraperkg --config <cfg> eval-links --labels filled.csv --key link_key_HIDDEN_from_reviewers.json`
(add `--second reviewer2.csv` to report Cohen's kappa between the two reviewers)
''')
    return dict(rows=len(items), folder=str(out), by_kind_level={f"{k}/{l}": sum(1 for x in items if x['kind'] == k and x['level'] == l)
                                                                  for k, l in sorted({(x['kind'], x['level']) for x in items})})


def _judgements(path):
    import csv
    with open(path, newline='') as f:
        return {r['row_id']: j for r in csv.DictReader(f) if (j := (r.get('judgement') or '').strip().lower()) in ('correct', 'incorrect')}


def kappa(a, b):
    """Cohen's kappa between two reviewers' correct/incorrect judgements on the rows both judged."""
    rows = sorted(set(a) & set(b))
    n = len(rows)
    if not n:
        return dict(rows_both=0, agreement=None, kappa=None)
    po = sum(a[r] == b[r] for r in rows) / n
    pa, pb = sum(a[r] == 'correct' for r in rows) / n, sum(b[r] == 'correct' for r in rows) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return dict(rows_both=n, agreement=round(po, 4), kappa=round((po - pe) / (1 - pe), 4) if pe < 1 else None)


def eval_links(labels, key_path, second=None):
    from ..util import wilson
    key = json.loads(Path(key_path).read_text())
    agg = {}
    for row_id, j in _judgements(labels).items():
        if row_id not in key:
            continue
        k = key[row_id]
        a = agg.setdefault(f"{k['kind']}/{k['level']}", [0, 0])
        a[0] += j == 'correct'
        a[1] += 1
    res = {k: dict(correct=c, judged=n, precision=wilson(c, n)) for k, (c, n) in sorted(agg.items())}
    if second:
        res['inter_annotator'] = kappa(_judgements(labels), _judgements(second))
    return res


def csv_to_reference(path):
    import csv
    refs = []
    with open(path, newline='') as f:
        for r in csv.DictReader(f):
            refs.append(dict(pmid=int(r['pmid']), **{k: [x.strip() for x in (r.get(k) or '').split(';') if x.strip()]
                                                     for k in ('study_models', 'model_types', 'endpoints', 'device_types', 'materials', 'other_materials')}))
    return refs


def main(argv=None):
    ap = argparse.ArgumentParser(prog='mdkg-scraperkg', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--config', help='scraperkg JSON config (see scraperkg.example.json); not needed for demo')
    ap.add_argument('--log-level', default='WARNING')
    ap.add_argument('--json', action='store_true', help='machine-readable output')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('demo')
    p.add_argument('--scraper-data', help='scraper data folder (default: ../scraper-data-sample, else synthetic fixtures)')
    p.add_argument('--fda-catalog')
    p.add_argument('--fda-ttl')
    p.add_argument('--out')
    p.add_argument('--limit', type=int, default=500)
    p.add_argument('--workers', type=int, default=2)
    sub.add_parser('doctor')
    sub.add_parser('inspect')
    sub.add_parser('fda-build')
    sub.add_parser('fda-extra')
    p = sub.add_parser('ctgov-fetch')
    p.add_argument('--refresh', action='store_true', help='re-fetch studies already in the cache')
    for name in ('build', 'update'):
        p = sub.add_parser(name)
        p.add_argument('--workers', type=int)
        p.add_argument('--allow-removals', action='store_true', help='accept dropping more publications than max_removal_fraction')
        if name == 'build':
            p.add_argument('--limit', type=int, help='process only the first N records (partial build, removes nothing)')
            p.add_argument('--force', action='store_true', help='re-extract every record')
    sub.add_parser('validate')
    sub.add_parser('stats')
    sub.add_parser('maude-check')
    sub.add_parser('graphdb-check')
    p = sub.add_parser('rollback')
    p.add_argument('--to', help='release name (default: the release before the active one)')
    sub.add_parser('status')
    p = sub.add_parser('review-template')
    p.add_argument('n', type=int)
    p.add_argument('--out', required=True)
    p.add_argument('--seed', type=int, default=1)
    p = sub.add_parser('link-review-template')
    p.add_argument('--out', required=True)
    p.add_argument('--per-kind', type=int, default=25)
    p.add_argument('--seed', type=int, default=1)
    p = sub.add_parser('eval-links')
    p.add_argument('--labels', required=True)
    p.add_argument('--key', required=True)
    p.add_argument('--second', help="a second reviewer's independently filled copy: adds Cohen's kappa (agreement) to the output")
    p = sub.add_parser('eval-extraction')
    p.add_argument('--reference', nargs='+', required=True, help='JSON lines or a filled annotation_template.csv')
    p.add_argument('--predictions', help='saved predictions JSON instead of running the extractor')
    p.add_argument('--out')
    a = ap.parse_args(argv)
    setup_logging(a.log_level)
    if a.cmd == 'demo':
        return demo(a)
    cfg = config_mod.load(a.config) if a.config else None
    if a.cmd == 'doctor':
        lines, ok = doctor(cfg, a.config)
        _print(dict(ok=ok, checks=lines), a.json, '\n'.join(lines) + ('\nAll required checks passed.' if ok else '\nSome required checks FAILED.'))
        return 0 if ok else 1
    if cfg is None:
        ap.error('--config is required for this command')
    if a.cmd == 'inspect':
        res = source.describe(cfg.scraper_data_dir, cfg.topic)
        runs = source.current_runs(cfg.scraper_data_dir, cfg.topic, cfg.run, cfg.include_sample_runs)
        res['dataset_used_by_build'] = [r.name for r in runs]
        res['integrity'] = []
        for r in runs:
            try:
                res['integrity'].append(dict(source.verify_run(r, cfg.verify_checksums), ok=True))
            except source.IntegrityError as exc:
                res['integrity'].append(dict(run=r.name, ok=False, problem=str(exc)))
        res['ready'] = bool(runs) and all(x['ok'] for x in res['integrity'])
        _print(res, True)
        return 0 if res['ready'] else 1
    if a.cmd == 'fda-build':
        from .. import fdacatalog
        res = fdacatalog.build(SimpleNamespace(fda_ttl_dir=cfg.fda_ttl_dir, fda_files=cfg.fda_files, fda_dir=Path(cfg.fda_catalog_dir),
                                               fda_profile=cfg.fda_profile, fda_manifest=cfg.fda_manifest), background=cfg.fda_background)
    elif a.cmd == 'ctgov-fetch':
        from . import trials as trials_mod
        if not cfg.ctgov_dir:
            raise SystemExit('set ctgov_dir in the config first')
        st = build_mod.State(cfg.out / 'state' / 'scraperkg.sqlite')
        ncts = {n for p in st.payloads() for n, _m, _l in trials_mod.ncts_of(p)}
        res = trials_mod.fetch_missing(cfg.ctgov_dir, ncts, a.refresh)
    elif a.cmd == 'fda-extra':
        from .. import fdaprofile
        prof = fdaprofile.get(cfg.fda_profile)
        if prof is fdaprofile.LEGACY and not cfg.fda_manifest:
            if not cfg.fda_ttl_dir:
                raise SystemExit('fda_ttl_dir is required for fda-extra')
            res = fdaextra.build(cfg.fda_ttl_dir, cfg.fda_catalog_dir)
        else:
            roles = fdaprofile.files_by_role(cfg, prof)
            res = fdaextra.build(cfg.fda_ttl_dir, cfg.fda_catalog_dir, prof, {k: v for k, v in roles.items() if k in ('ivd', 'clia')},
                                 fdaprofile.sample_files(cfg)['maude'])
    elif a.cmd in ('build', 'update'):
        try:
            res = (build_mod.build(cfg, limit=a.limit, force=a.force, workers=a.workers, allow_removals=a.allow_removals) if a.cmd == 'build'
                   else build_mod.update(cfg, allow_removals=a.allow_removals, workers=a.workers))
        except (source.IntegrityError, build_mod.RemovalGuard, FileNotFoundError) as exc:
            _print(dict(status='refused', reason=str(exc)), True)
            return 2
        _print(res, True)
        return 0 if res.get('status') in ('ok', 'partial', 'unchanged', 'skipped') else 1
    elif a.cmd == 'validate':
        res = validate_mod.validate(cfg, state=build_mod.State(cfg.out / 'state' / 'scraperkg.sqlite'))
        brief = {k: res[k] for k in ('valid', 'files', 'triples', 'publications', 'errors', 'undeclared_pmx', 'missing_fda_iris', 'bad_publication_iris',
                                     'abstract_fragments_checked', 'abstract_leaks', 'shacl', 'integrity')}
        _print(res if a.json else brief, True)
        return 0 if res['valid'] else 1
    elif a.cmd == 'stats':
        st = validate_mod.graph_stats(cfg)
        _print(st, a.json, stats_text(cfg, st))
        return 0
    elif a.cmd == 'maude-check':
        res = validate_mod.maude_check(cfg)
        res.pop('queries', None)
    elif a.cmd == 'graphdb-check':
        res = validate_mod.graphdb_check(cfg)
        _print(res, True)
        return 0 if res['ready'] else 1
    elif a.cmd == 'rollback':
        res = build_mod.rollback(cfg, a.to)
    elif a.cmd == 'review-template':
        res = review_template(cfg, a.n, a.out, a.seed)
    elif a.cmd == 'link-review-template':
        res = link_review_template(cfg, a.out, a.per_kind, a.seed)
    elif a.cmd == 'eval-links':
        res = eval_links(a.labels, a.key, a.second)
    elif a.cmd == 'eval-extraction':
        from . import extract_eval
        refs = []
        for p in a.reference:
            if p.endswith('.csv'):
                refs += csv_to_reference(p)
            else:
                refs += [json.loads(x) for x in Path(p).read_text().splitlines() if x.strip()]
        ref = {int(r['pmid']): r for r in refs}
        pred = ({int(k): v for k, v in json.loads(Path(a.predictions).read_text()).items()} if a.predictions
                else extract_eval.predict(cfg.scraper_data_dir, cfg.topic, ref))
        res = extract_eval.score(ref, pred)
        if a.out:
            Path(a.out).write_text(json.dumps(res, indent=1))
        res = {k: v for k, v in res.items() if k != 'per_label'}
    else:
        st = build_mod.State(cfg.out / 'state' / 'scraperkg.sqlite')
        res = dict(last_success=st.get('last_success'), records=st.db.execute('SELECT count(*) FROM records WHERE removed=0').fetchone()[0],
                   active_release=(build_mod.active_release(cfg).name if build_mod.active_release(cfg) else None),
                   releases=[r.name for r in build_mod.list_releases(cfg)],
                   builds=[dict(zip(('id', 'started', 'finished', 'status'), r)) for r in st.db.execute(
                       'SELECT id, started, finished, status FROM builds ORDER BY started DESC LIMIT 10')],
                   updates=[dict(zip(('at', 'decision', 'reason', 'source', 'build'), r)) for r in st.db.execute(
                       'SELECT * FROM updates ORDER BY at DESC LIMIT 10')],
                   tombstones=st.db.execute('SELECT count(*) FROM tombstones').fetchone()[0])
    _print(res, True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
