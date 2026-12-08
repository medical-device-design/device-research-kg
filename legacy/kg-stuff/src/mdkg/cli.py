"""mdkg command line. Every command is resumable and safe to re-run.

  mdkg --config mdkg.json init                 create directories, check disk
  mdkg plan                                    discover official baseline + update files (no downloads)
  mdkg ingest [--max-files N | --max-records N | --files a,b] [--workers W]
  mdkg update                                  re-plan, then process new daily update files
  mdkg ingest-local FILE...                    ingest local PubMed XML(.gz) files
  mdkg fetch PMID... | --pmid-file F           E-utilities targeted retrieval (overlay)
  mdkg fda-build | calibrate | link | ctgov | pubtator | relevance | export-rdf | validate-rdf
  mdkg eval-sample | eval-score | status | bench
"""
import argparse
import json
import sys
import time
from pathlib import Path

from . import config as config_mod
from .util import GIB, StorageGuard, log, setup_logging


def _print(obj):
    print(json.dumps(obj, indent=2, default=str))


def main(argv=None):
    p = argparse.ArgumentParser(prog='mdkg', description='PubMed -> medical device knowledge graph pipeline')
    p.add_argument('--config', default=None, help='config JSON (default: $MDKG_CONFIG or ./mdkg.json)')
    p.add_argument('--log-level', default='INFO')
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('init'); s.add_argument('--data-dir'); s.add_argument('--fda-ttl-dir'); s.add_argument('--write-config')
    sub.add_parser('plan')
    sub.add_parser('ncbi-check', help='is NCBI_API_KEY set and accepted? (prints only set/not set and the rate limit NCBI grants)')
    s = sub.add_parser('ingest')
    s.add_argument('--max-files', type=int); s.add_argument('--max-records', type=int); s.add_argument('--files')
    s.add_argument('--workers', type=int); s.add_argument('--kinds', default='baseline')
    s.add_argument('--all', action='store_true', help='full corpus (checks projected storage first)')
    s = sub.add_parser('update'); s.add_argument('--max-files', type=int); s.add_argument('--workers', type=int)
    s.add_argument('--all', action='store_true', help='all pending daily update files')
    s = sub.add_parser('reprocess'); s.add_argument('--files'); s.add_argument('--stale', action='store_true')
    s = sub.add_parser('ingest-local'); s.add_argument('paths', nargs='+')
    s = sub.add_parser('fetch'); s.add_argument('pmids', nargs='*'); s.add_argument('--pmid-file'); s.add_argument('--esearch')
    s.add_argument('--retmax', type=int, default=1000)
    sub.add_parser('fda-build')
    s = sub.add_parser('calibrate'); s.add_argument('--sources', help='comma list of index sources (needs abstracts=private) or raw XML paths')
    s.add_argument('--raw', nargs='*', default=[])
    sub.add_parser('link')
    s = sub.add_parser('ctgov'); s.add_argument('--device-sweep', action='store_true'); s.add_argument('--refresh-days', type=int, default=30)
    s = sub.add_parser('pubtator'); s.add_argument('--limit', type=int, default=1000); s.add_argument('--scope', default='device', choices=['device', 'all'])
    sub.add_parser('relevance')
    s = sub.add_parser('export-rdf'); s.add_argument('--scope', choices=['device', 'all']); s.add_argument('--out')
    s = sub.add_parser('validate-rdf'); s.add_argument('--rdf-dir'); s.add_argument('--shacl-sample', type=int, default=300)
    s = sub.add_parser('eval-sample'); s.add_argument('--per-stratum', type=int, default=60); s.add_argument('--out', required=True)
    s.add_argument('--seed', type=int, default=20261022)
    s.add_argument('--exclude-labels', help='CSV of an earlier sample whose PMIDs must not be reused (held-out evaluation)')
    s = sub.add_parser('eval-score'); s.add_argument('labels'); s.add_argument('--out')
    s = sub.add_parser('link-sample'); s.add_argument('--n', type=int, default=100); s.add_argument('--out', required=True)
    sub.add_parser('status')
    s = sub.add_parser('bench'); s.add_argument('paths', nargs='+')
    args = p.parse_args(argv)
    setup_logging(args.log_level)

    if args.cmd == 'init':
        data_dir = args.data_dir or './mdkg-data'
        cfg = config_mod.Config(data_dir=str(Path(data_dir).expanduser().resolve()), fda_ttl_dir=args.fda_ttl_dir).validate()
        cfg.ensure_dirs()
        if args.write_config:
            cfg.dump(args.write_config)
        g = StorageGuard(cfg.data_dir, cfg.reserve_free_gib, cfg.max_data_gib)
        return _print(dict(data_dir=cfg.data_dir, free_gib=round(g.free() / GIB, 1), config=args.write_config))
    cfg = config_mod.load(args.config)
    cfg.ensure_dirs()
    t0 = time.time()
    if args.cmd == 'plan':
        from . import ingest
        out = ingest.plan(cfg)
    elif args.cmd == 'ncbi-check':
        from . import ingest
        out = ingest.ncbi_check(cfg)
    elif args.cmd == 'ingest':
        from . import ingest
        names = args.files.split(',') if args.files else None
        out = ingest.run(cfg, kinds=tuple(args.kinds.split(',')), max_files=args.max_files, names=names,
                         max_records=args.max_records, workers=args.workers, all_files=args.all)
    elif args.cmd == 'update':
        from . import ingest
        ingest.plan(cfg)
        out = ingest.run(cfg, kinds=('updatefiles',), max_files=args.max_files, workers=args.workers, all_files=args.all)
    elif args.cmd == 'reprocess':
        from . import ingest
        out = ingest.mark_for_reprocess(cfg, args.files.split(',') if args.files else None, stale=args.stale)
        if args.stale:
            out['overlays_refetched'] = ingest.refetch_stale_overlays(cfg)
        out['next'] = 'run: mdkg ingest --files <queued names> (or --max-files N) to rebuild the queued partitions'
    elif args.cmd == 'ingest-local':
        from . import ingest
        out = ingest.ingest_local(cfg, args.paths)
    elif args.cmd == 'fetch':
        from . import ingest
        pmids = list(args.pmids)
        if args.pmid_file:
            pmids += [x.strip() for x in Path(args.pmid_file).read_text().split() if x.strip()]
        if args.esearch:
            pmids += ingest.esearch(cfg, args.esearch, args.retmax)['pmids']
        if not pmids:
            raise SystemExit('no PMIDs given')
        out = ingest.eutils_fetch(cfg, pmids)
    elif args.cmd == 'fda-build':
        from . import fdacatalog
        bg = cfg.path('vocab', 'background-df.json')
        out = fdacatalog.build(cfg, json.loads(bg.read_text()) if bg.exists() else None)
    elif args.cmd == 'calibrate':
        from . import calibrate
        out = calibrate.run(cfg, raw_paths=args.raw)
    elif args.cmd == 'link':
        from . import link
        out = link.run(cfg)
    elif args.cmd == 'ctgov':
        from . import ctgov
        out = ctgov.run(cfg, device_sweep=args.device_sweep, refresh_days=args.refresh_days)
    elif args.cmd == 'pubtator':
        from . import pubtator
        out = pubtator.run(cfg, limit=args.limit, scope=args.scope)
    elif args.cmd == 'relevance':
        from . import link
        out = link.relevance(cfg)
    elif args.cmd == 'export-rdf':
        from . import rdf
        out = rdf.export(cfg, scope=args.scope or cfg.rdf_scope, out_dir=args.out)
    elif args.cmd == 'validate-rdf':
        from . import rdf
        out = rdf.validate(cfg, rdf_dir=args.rdf_dir, shacl_sample=args.shacl_sample)
    elif args.cmd == 'eval-sample':
        from . import evaluate
        import csv as _csv
        excl = [r['pmid'] for r in _csv.DictReader(open(args.exclude_labels))] if args.exclude_labels else ()
        out = evaluate.sample(cfg, args.out, per_stratum=args.per_stratum, seed=args.seed, exclude=excl)
    elif args.cmd == 'eval-score':
        from . import evaluate
        out = evaluate.score(cfg, args.labels, out=args.out)
    elif args.cmd == 'link-sample':
        from . import evaluate
        out = evaluate.link_sample(cfg, args.out, n=args.n)
    elif args.cmd == 'status':
        from . import status
        out = status.run(cfg)
    elif args.cmd == 'bench':
        from . import bench
        out = bench.run(cfg, args.paths)
    out = dict(result=out, elapsed_seconds=round(time.time() - t0, 2)) if isinstance(out, dict) else dict(result=out, elapsed_seconds=round(time.time() - t0, 2))
    _print(out)


def entrypoint():
    try:
        main()
        return 0
    except KeyboardInterrupt:
        log.warning('interrupted; re-run the same command to resume')
        return 130
    except Exception as exc:
        log.error('%s: %s', type(exc).__name__, exc, exc_info=log.isEnabledFor(10))
        return 1


if __name__ == '__main__':
    sys.exit(entrypoint())
