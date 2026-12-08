"""Incremental, release-based graph build over the scraper's current dataset.

out_dir/
  state/scraperkg.sqlite     per-PMID content hash, compressed payload (no abstracts), render state, tombstones, builds, updates
  state/build.lock           one build at a time
  tables/*.parquet           analysis tables regenerated from the cache each build
  rdf/releases/<build>/      complete, validated graph releases (publications-bNNN / candidates-bNNN / provenance + ontology, graphdb/)
  rdf/current -> releases/<build>   symlink switched atomically only after the new release validated
  rdf/deltas/<build>/        per changed graph: <stem>.removed.nt.gz / <stem>.added.nt.gz, delta.json, apply-delta.sh
  builds/<build>.json        build report
Guarantees: unchanged input -> no-op; a record is re-extracted only when its PubMed XML (c14n) or PubTator3 document changed or
the extractor/catalog identity changed; a failed or interrupted build never changes rdf/current; the next build re-renders every
bucket whose content is not yet in an active release; `rollback` re-activates the previous release.
"""
import fcntl
import hashlib
import json
import multiprocessing as mp
import os
import shutil
import sqlite3
import time
import zlib
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from .. import xmlparse
from ..detect import DETECTOR_VERSION, Detector
from ..rdf import ONTOLOGY
from ..util import StorageGuard, atomic_json, log, now
from . import __version__, extract, fdaextra, invitro, rdfout, source, trials as trials_mod

_G = {}   # worker globals (fork inherits the parent's loaded detector/catalog/PubTator index)


class RemovalGuard(RuntimeError):
    pass


def _sha(*parts):
    return hashlib.sha256('|'.join(parts).encode()).hexdigest()[:24]


def identity(cfg, cat, extra, trials=None):
    vocab_sha = hashlib.sha256(Path(cfg.invitro_vocab).read_bytes() + Path(cfg.mesh_vocab).read_bytes()).hexdigest()[:12]
    return '-'.join([__version__, invitro.EXTRACTOR_VERSION, DETECTOR_VERSION, cat.identity, extra.identity, vocab_sha,
                     'authors' if cfg.include_authors else 'noauthors', f'b{cfg.buckets}', 'ct' + (trials.identity if trials else 'none')]
                    + (['refcit'] if cfg.reference_citations else []))


class State:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS records(pmid INTEGER PRIMARY KEY, sha TEXT, bucket INTEGER, run TEXT, file TEXT, payload BLOB);
            CREATE INDEX IF NOT EXISTS records_bucket ON records(bucket);
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS builds(id TEXT PRIMARY KEY, started TEXT, finished TEXT, status TEXT, fingerprint TEXT, identity TEXT, stats TEXT);
            CREATE TABLE IF NOT EXISTS graphs(stem TEXT PRIMARY KEY, sha TEXT, triples INTEGER, build TEXT);
            CREATE TABLE IF NOT EXISTS tombstones(pmid INTEGER, build TEXT, reason TEXT, last_run TEXT);
            CREATE TABLE IF NOT EXISTS updates(at TEXT, decision TEXT, reason TEXT, source TEXT, build TEXT);
            CREATE TABLE IF NOT EXISTS files(run TEXT, file TEXT, sha256 TEXT, context TEXT, rows TEXT, PRIMARY KEY(run, file));''')
        cols = {r[1] for r in self.db.execute('PRAGMA table_info(records)')}
        if 'rendered_sha' not in cols:     # state from an earlier version: everything counts as not yet rendered
            self.db.execute('ALTER TABLE records ADD COLUMN rendered_sha TEXT')
        if 'removed' not in cols:
            self.db.execute('ALTER TABLE records ADD COLUMN removed INTEGER DEFAULT 0')
        self.db.commit()

    def get(self, key, default=None):
        row = self.db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key, value):
        self.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)', (key, json.dumps(value)))

    def delete(self, key):
        self.db.execute('DELETE FROM meta WHERE key=?', (key,))

    def shas(self):
        return dict(self.db.execute('SELECT pmid, sha FROM records WHERE removed=0'))

    def payloads(self, bucket=None):
        """Cached payloads; provenance (run/file) always comes from the record's current source columns."""
        q = 'SELECT payload, run, file FROM records WHERE removed=0' + (' AND bucket=? ORDER BY pmid' if bucket is not None else ' ORDER BY pmid')
        for blob, run, fname in self.db.execute(q, (bucket,) if bucket is not None else ()):
            p = json.loads(zlib.decompress(blob))
            p['run'], p['file'] = run, fname
            yield p

    def dirty_buckets(self):
        return {b for (b,) in self.db.execute('SELECT DISTINCT bucket FROM records WHERE removed=1 OR rendered_sha IS NULL OR rendered_sha != sha')}


def _load_shared(cfg):
    cat = extract.Catalog(cfg.fda_catalog_dir)
    extra = fdaextra.Extra(cfg.fda_catalog_dir)
    vocab = json.loads(Path(cfg.invitro_vocab).read_text())
    det = Detector(cfg.mesh_vocab, Path(cfg.fda_catalog_dir) / 'dictionary.json')
    return cat, extra, vocab, det


def _worker_init(lock_fd):
    """Pool workers drop their inherited copy of the build-lock descriptor: if the parent is killed, the lock is released at once."""
    try:
        os.close(lock_fd)
    except OSError:
        pass


def _work_file(task):
    """Worker: parse one efetch file; return (pmid, sha, run, file, payload-or-None) rows plus stats."""
    from lxml import etree
    run_name, path = task
    ex, pt, cached, force = _G['extractor'], _G['pt'], _G['cached'], _G['force']
    superseded = _G.get('superseded', {}).get(run_name, frozenset())
    out, st = [], Counter()
    for kind, e in xmlparse.iter_records(path):
        if kind != 'upsert':
            continue
        try:
            rec, children, abstract = xmlparse.parse_article(e)
        except ValueError:
            st['quarantined'] += 1
            continue
        if rec['pmid'] in superseded:      # a newer run of the chain has this PMID; its copy wins, skip work here
            st['superseded_skipped'] += 1
            continue
        xml_sha = hashlib.sha256(etree.tostring(e, method='c14n')).hexdigest()
        doc = pt.get(rec['pmid'])
        doc_sha = hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest() if doc else '-'
        sha = _sha(xml_sha, doc_sha)
        if not force and cached.get(rec['pmid']) == sha:
            out.append((rec['pmid'], sha, run_name, Path(path).name, None))
            st['unchanged'] += 1
            continue
        try:
            payload = ex(rec, children, abstract, extract.pubtator_rows(rec['pmid'], doc))
        except Exception as exc:   # one bad record must not stop the build; it is counted and logged
            log.warning('extraction failed for PMID %s: %s', rec['pmid'], exc)
            st['extraction_errors'] += 1
            continue
        payload.update(run=run_name, file=Path(path).name)
        out.append((rec['pmid'], sha, run_name, Path(path).name, zlib.compress(json.dumps(payload, separators=(',', ':')).encode(), 6)))
        st['extracted'] += 1
    return out, st


# ---------------------------------------------------------------- releases
def releases_dir(cfg):
    return cfg.out / 'rdf' / 'releases'


def active_release(cfg):
    """Path of the active release (rdf/current target); migrates a pre-release rdf/current folder into releases/."""
    cur = cfg.out / 'rdf' / 'current'
    if cur.is_symlink():
        target = cur.resolve()
        return target if target.is_dir() else None
    if cur.is_dir():   # layout of earlier versions: adopt it as a release
        rel = releases_dir(cfg) / ('legacy-' + time.strftime('%Y%m%d-%H%M%S'))
        rel.parent.mkdir(parents=True, exist_ok=True)
        os.replace(cur, rel)
        _point_current(cfg, rel)
        return rel
    return None


def _point_current(cfg, release):
    cur = cfg.out / 'rdf' / 'current'
    tmp = cur.with_name('.current-tmp')
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    os.symlink(os.path.relpath(release, cur.parent), tmp)
    os.replace(tmp, cur)     # atomic switch


def list_releases(cfg):
    d = releases_dir(cfg)
    return sorted((p for p in d.iterdir() if p.is_dir() and not p.name.startswith('.')), key=lambda p: p.name) if d.is_dir() else []


def _prune_releases(cfg, keep):
    active = active_release(cfg)
    rels = list_releases(cfg)
    for r in rels[:-keep] if len(rels) > keep else []:
        if active is None or r.resolve() != active.resolve():
            shutil.rmtree(r, ignore_errors=True)


def rollback(cfg, to=None):
    """Re-activate an earlier release (default: the one before the active release). The cache is kept; every bucket is marked
    for re-rendering so the next build/update produces a fresh release from the current scraper data."""
    active = active_release(cfg)
    rels = list_releases(cfg)
    if to:
        target = releases_dir(cfg) / to
        if not target.is_dir():
            raise FileNotFoundError(f'no release {to}; available: {[r.name for r in rels]}')
    else:
        older = [r for r in rels if active is None or r.name < active.name]
        if not older:
            raise RuntimeError('no earlier release to roll back to')
        target = older[-1]
    _point_current(cfg, target)
    state = State(cfg.out / 'state' / 'scraperkg.sqlite')
    state.db.execute('UPDATE records SET rendered_sha=NULL')
    state.delete('last_success')
    bid = 'rollback-' + time.strftime('%Y%m%d-%H%M%S')
    state.db.execute('INSERT INTO builds VALUES(?,?,?,?,?,?,?)', (bid, now(), now(), 'rollback', None, None,
                                                                  json.dumps(dict(from_release=active.name if active else None, to_release=target.name))))
    state.db.commit()
    return dict(status='rolled-back', from_release=active.name if active else None, to_release=target.name,
                next_step='GraphDB: run rdf/current/graphdb/load-full.sh to reload the restored release; the next build re-renders from the cache.')


# ---------------------------------------------------------------- build
def build(cfg, limit=None, force=False, workers=None, allow_removals=False, validate_release=True):
    from . import validate as validate_mod
    out = cfg.out
    (out / 'state').mkdir(parents=True, exist_ok=True)
    lock = open(out / 'state' / 'build.lock', 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError('another scraperkg build is running for this out_dir')
    guard = StorageGuard(out, cfg.reserve_free_gib, cfg.max_out_gib)
    guard.check(50 * 2 ** 20, 'scraperkg build start')
    t0 = time.monotonic()
    runs = source.current_runs(cfg.scraper_data_dir, cfg.topic, cfg.run, cfg.include_sample_runs)
    if not runs:
        raise FileNotFoundError(f'no finished pubmed-scraper full/update run for topic {cfg.topic!r} under {cfg.scraper_data_dir}/raw/{cfg.topic}')
    integrity = [source.verify_run(r, cfg.verify_checksums) for r in runs]       # raises IntegrityError before anything is written
    mode = cfg.source
    if mode == 'auto':
        mode = 'raw' if all(any(r.glob('efetch-*.xml')) or not source.read_manifest(r).get('files') for r in runs) else 'processed'
    proc = source.processed_dir(cfg.scraper_data_dir, cfg.topic, runs)
    if mode == 'processed':
        if proc is None:
            raise FileNotFoundError('raw efetch files missing and no processed/<topic>/<run>/papers.jsonl for the current dataset')
        ok, why = source.processed_stable(proc, cfg.processed_quiet_seconds)
        if not ok:
            raise source.IntegrityError(f'processed tables not usable yet: {why}')
    fp = source.fingerprint(runs)
    cat, extra, vocab, det = _load_shared(cfg)
    trials = trials_mod.Trials(cfg.ctgov_dir)
    ident = identity(cfg, cat, extra, trials)
    state = State(out / 'state' / 'scraperkg.sqlite')
    state.db.execute("UPDATE builds SET status='interrupted', finished=? WHERE status='running'", (now(),))   # we hold the lock: none can be running
    state.db.commit()
    for leftover in releases_dir(cfg).glob('.staging-*') if releases_dir(cfg).is_dir() else []:
        shutil.rmtree(leftover, ignore_errors=True)    # an interrupted earlier build
    build_id = time.strftime('%Y%m%d-%H%M%S')
    n = 1
    while state.db.execute('SELECT 1 FROM builds WHERE id=?', (build_id,)).fetchone() or (releases_dir(cfg) / build_id).exists():
        n += 1
        build_id = time.strftime('%Y%m%d-%H%M%S') + f'-{n}'
    last = state.get('last_success') or {}
    prev = active_release(cfg)
    if (not force and not limit and last.get('fingerprint') == fp and last.get('identity') == ident and prev is not None
            and not state.dirty_buckets()):
        return dict(status='unchanged', build=last.get('build'), release=prev.name, runs=[r.name for r in runs],
                    message='input and extractor identity unchanged; nothing to do')
    cache_ident = state.get('cache_identity')
    if cache_ident and cache_ident != ident:   # payloads in the cache were made by another extractor/catalog/vocabulary
        log.info('extractor/catalog identity changed (%s -> %s): re-extracting everything', cache_ident, ident)
        force = True
    state.db.execute('INSERT INTO builds VALUES(?,?,?,?,?,?,?)', (build_id, now(), None, 'running', json.dumps(fp), ident, None))
    state.db.commit()
    cached = state.shas()
    stats = Counter()
    seen = set()
    extractor = extract.Extractor(det, cat, extra, vocab, cfg.include_authors)
    upsert = ('INSERT INTO records(pmid, sha, bucket, run, file, payload, removed) VALUES(?,?,?,?,?,?,0) ON CONFLICT(pmid) DO UPDATE SET '
              'sha=excluded.sha, bucket=excluded.bucket, run=excluded.run, file=excluded.file, payload=excluded.payload, removed=0')

    def store(rows):
        for pmid, sha, run, fname, payload in rows:
            if pmid in seen:
                stats['duplicates_skipped'] += 1
                continue
            if limit and len(seen) >= limit:
                return True
            seen.add(pmid)
            if payload is not None:
                state.db.execute(upsert, (pmid, sha, pmid % cfg.buckets, run, fname, payload))
                stats['new' if pmid not in cached else 'changed'] += 1
            else:   # unchanged content; if it now comes from another run its provenance triples change -> re-render
                state.db.execute('UPDATE records SET rendered_sha=CASE WHEN run IS NOT ? THEN NULL ELSE rendered_sha END, run=?, file=? WHERE pmid=?',
                                 (run, run, fname, pmid))
        return False

    pt_stats = {}
    if mode == 'raw':
        pt = source.PubTatorIndex(runs, cfg.verify_checksums)
        pt_stats = dict(annotated_pmids=len(pt.where), not_in_pubtator=len(pt.not_in_pubtator), runs_not_annotated=pt.unannotated_runs,
                        skipped_pubtator=pt.skipped)
        # file-level skip: same efetch file (manifest sha256) + same PubTator state + same extractor identity -> same record hashes
        # a record's annotation is the newest PubTator document among runs that contain it; for the copy that wins (newest XML) that is
        # this run or an older one, so the context is the PubTator state of this run and every older run of the chain
        pt_state = {name: pth for name, _m, pth in fp}
        pt_manifest = {name: json.dumps([[n, pt_state[n], n in pt.unannotated_runs] for n in sorted(pt_state) if n <= name]) for name in pt_state}
        file_sha = {(r.name, f['file']): f.get('sha256') for r in runs for f in source.read_manifest(r).get('files', [])}
        known = {(rn, fn): (sha, ctx, rows) for rn, fn, sha, ctx, rows in state.db.execute('SELECT * FROM files')}
        tasks, reused = [], []
        for r in sorted(runs, key=lambda p: p.name, reverse=True):
            context = _sha(ident, pt_manifest.get(r.name, ''))
            for p in sorted(r.glob('efetch-*.xml')):
                k = known.get((r.name, p.name))
                rows = json.loads(k[2]) if k else None
                if (not force and k and file_sha.get((r.name, p.name)) and k[0] == file_sha[(r.name, p.name)] and k[1] == context
                        and all(cached.get(pm) == sh for pm, sh in rows)):     # every record still cached with the same hash
                    reused.append(((r.name, str(p)), [(pm, sh, r.name, p.name, None) for pm, sh in rows]))
                else:
                    tasks.append((r.name, str(p)))
        stats['files_reused'] = len(reused)
        superseded, newer = {}, set()
        for r in sorted(runs, key=lambda p: p.name, reverse=True):   # PMIDs present in any newer run (from the scraper's pmids.txt)
            superseded[r.name] = frozenset(newer)
            m_ = source.read_manifest(r)
            # only trust pmids.txt when the run returned every requested record (otherwise an older copy may be the only one)
            if (r / 'pmids.txt').is_file() and m_.get('records_returned') == m_.get('pmids_requested'):
                newer |= {int(x) for x in (r / 'pmids.txt').read_text().split() if x.strip().isdigit()}
        _G.update(extractor=extractor, pt=pt, cached=cached, force=force, superseded=superseded)
        n_workers = max(1, min(workers or cfg.workers, len(tasks) or 1))
        stop = False
        pool = mp.get_context('fork').Pool(n_workers, initializer=_worker_init, initargs=(lock.fileno(),)) if n_workers > 1 and tasks else None
        results = iter(pool.imap(_work_file, tasks) if pool else map(_work_file, tasks))
        reused_rows = dict(reused)
        all_files = [(r.name, str(p)) for r in sorted(runs, key=lambda p: p.name, reverse=True) for p in sorted(r.glob('efetch-*.xml'))]

        def merged():   # streaming, newest-run-first ("newest copy wins"); imap returns results in task order
            for t in all_files:
                if t in reused_rows:
                    yield t, reused_rows[t], Counter(), False
                else:
                    rows_, st_ = next(results)
                    yield t, rows_, st_, True
        try:
            for i, (task, rows, st, parsed) in enumerate(merged(), 1):
                stats.update(st)
                if parsed and file_sha.get((task[0], Path(task[1]).name)):
                    ctx = _sha(ident, pt_manifest.get(task[0], ''))
                    state.db.execute('INSERT OR REPLACE INTO files VALUES(?,?,?,?,?)', (task[0], Path(task[1]).name, file_sha[(task[0], Path(task[1]).name)],
                                                                                      ctx, json.dumps([[r[0], r[1]] for r in rows])))
                stop = store(rows)
                if i % 10 == 0:
                    state.db.commit()
                    guard.check(0, 'scraperkg build')
                    log.info('scraperkg: %d/%d files, %d records (%s)', i, len(tasks), len(seen), dict(stats))
                if stop:
                    break
        finally:
            if pool:
                pool.terminate() if stop else pool.close()
                pool.join()
    else:
        ents, rels = source.processed_entities(proc)
        st = {}
        rows = []
        for pmid, line_sha, rec, children, abstract, run, fname in source.iter_processed(proc, st, vocab['pubtypes']):
            e, r = ents.get(str(pmid)), rels.get(str(pmid))
            sha = _sha(line_sha, hashlib.sha256(json.dumps([e, r], sort_keys=True).encode()).hexdigest())
            if not force and cached.get(pmid) == sha:
                rows.append((pmid, sha, run, fname, None))
                stats['unchanged'] += 1
            else:
                payload = extractor(rec, children, abstract, extract.processed_pubtator_rows(pmid, e, r))
                payload.update(run=run or runs[-1].name, file=fname or 'papers.jsonl')
                rows.append((pmid, sha, run or runs[-1].name, fname, zlib.compress(json.dumps(payload, separators=(',', ':')).encode(), 6)))
                stats['extracted'] += 1
            if len(rows) >= 2000:
                if store(rows):
                    rows = []
                    break
                rows = []
        store(rows)
    # publications no longer in the scraper's current dataset (dropped by a newer full run): removed from the graph, recorded with a
    # reason; this is NOT a claim that PubMed deleted them. A large drop is refused unless explicitly allowed.
    removed = sorted(set(cached) - seen) if not limit else []
    limit_n = max(cfg.removal_guard_min, int(cfg.max_removal_fraction * len(cached)))
    if len(removed) > limit_n and not allow_removals:
        state.db.commit()
        state.db.execute('UPDATE builds SET finished=?, status=? WHERE id=?', (now(), 'refused-removals', build_id))
        state.db.commit()
        raise RemovalGuard(f'{len(removed)} publications would be removed (> {limit_n} = max({cfg.removal_guard_min}, {cfg.max_removal_fraction:.0%} of {len(cached)})). '
                           'If the newest full scraper run is complete and intended, re-run with --allow-removals.')
    state.db.executemany('UPDATE records SET removed=1 WHERE pmid=?', [(p,) for p in removed])
    stats['removed'] = len(removed)
    if force and limit:
        stale = [p for (p,) in state.db.execute('SELECT pmid FROM records WHERE removed=0').fetchall() if p not in seen]
        state.db.executemany('UPDATE records SET removed=1 WHERE pmid=?', [(p,) for p in stale])  # limited forced build: no old-identity payloads
        stats['dropped_stale_identity'] = len(stale)
    state.set('cache_identity', ident)
    stats['records'] = state.db.execute('SELECT count(*) FROM records WHERE removed=0').fetchone()[0]
    state.db.commit()
    dirty = set(range(cfg.buckets)) if (force or prev is None) else state.dirty_buckets()
    runs_info = []
    for r in runs:
        m = source.read_manifest(r)
        runs_info.append(dict(run=r.name, mode=source.mode_of(m), query=m.get('query'), base_run=m.get('base_run'), started_at=m.get('started_at'),
                              manifest_sha256=hashlib.sha256((r / 'manifest.json').read_bytes()).hexdigest(), records_returned=m.get('records_returned'),
                              emulated_by=m.get('emulated_by')))
    phases = dict(extract_seconds=round(time.monotonic() - t0, 1))
    t1 = time.monotonic()
    staging = releases_dir(cfg) / f'.staging-{build_id}'
    rdf_stats = write_release(cfg, state, staging, prev, sorted(dirty), runs_info, cat.identity, extra.identity, build_id, ident, fp, trials)
    phases['render_seconds'] = round(time.monotonic() - t1, 1)
    t1 = time.monotonic()
    validation = None
    if validate_release:
        validation = validate_mod.validate(cfg, rdf_dir=staging, state=state)
        phases['validate_seconds'] = round(time.monotonic() - t1, 1)
        if not validation['valid']:
            failed = cfg.out / 'rdf' / 'failed' / build_id
            failed.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging, failed)
            state.db.execute('UPDATE builds SET finished=?, status=?, stats=? WHERE id=?', (now(), 'failed-validation',
                                                                                         json.dumps(dict(validation=validation), default=str), build_id))
            state.db.commit()
            return dict(build=build_id, status='failed-validation', release_active=prev.name if prev else None, failed_release=str(failed),
                        validation={k: validation[k] for k in validation if k not in ('by_class',)})
    release = releases_dir(cfg) / build_id
    os.replace(staging, release)
    _point_current(cfg, release)
    deltas = write_deltas(cfg, prev, release, rdf_stats['changed'], build_id)
    # the release is active: its buckets now render the cache exactly
    dirty_list = sorted(dirty)
    for i in range(0, len(dirty_list), 500):
        chunk = dirty_list[i:i + 500]
        q = ','.join('?' * len(chunk))
        state.db.execute(f'INSERT INTO tombstones SELECT pmid, ?, ?, run FROM records WHERE removed=1 AND bucket IN ({q})',
                         [build_id, 'not-in-current-scraper-dataset'] + chunk)
        state.db.execute(f'DELETE FROM records WHERE removed=1 AND bucket IN ({q})', chunk)
        state.db.execute(f'UPDATE records SET rendered_sha=sha WHERE bucket IN ({q})', chunk)
    for g in rdf_stats['graph_rows']:
        state.db.execute('INSERT OR REPLACE INTO graphs VALUES(?,?,?,?)', g)
    for stem in rdf_stats['dropped']:
        state.db.execute('DELETE FROM graphs WHERE stem=?', (stem,))
    t1 = time.monotonic()
    tables = write_tables(cfg, state)
    phases['tables_seconds'] = round(time.monotonic() - t1, 1)
    report = dict(build=build_id, status='partial' if limit else 'ok', release=release.name, previous_release=prev.name if prev else None,
                  scraper_data_dir=cfg.scraper_data_dir, topic=cfg.topic, source=mode, runs=runs_info, integrity=integrity, fingerprint=fp, identity=ident,
                  limit=limit, counts=dict(stats), pubtator=pt_stats,
                  rdf={k: v for k, v in rdf_stats.items() if k not in ('graph_rows', 'changed', 'dropped')} | dict(changed_graphs=len(rdf_stats['changed']), deltas=deltas),
                  validation={k: validation[k] for k in validation if k not in ('by_class',)} if validation else None, tables=tables,
                  seconds=round(time.monotonic() - t0, 1), phases=phases, finished_at=now())
    state.db.execute('UPDATE builds SET finished=?, status=?, stats=? WHERE id=?', (now(), report['status'], json.dumps(report, default=str), build_id))
    if not limit:
        state.set('last_success', dict(build=build_id, fingerprint=fp, identity=ident, release=release.name))
    state.db.commit()
    _prune_releases(cfg, cfg.keep_releases)
    atomic_json(out / 'builds' / f'{build_id}.json', report)
    return report


def write_release(cfg, state, staging, prev, dirty, runs_info, catalog_id, extra_id, build_id, ident, fp, trials=None):
    """Build a complete release in `staging`: dirty buckets rendered from the cache, all other graph files hard-linked (or copied)
    from the previous release."""
    staging.mkdir(parents=True)
    changed, graph_rows, dropped = [], [], []
    expected = [f'{k}-b{b:03d}' for b in range(cfg.buckets) for k in ('publications', 'candidates')]
    dirty_set = set(dirty)
    # compare against the ACTIVE release's files (after a rollback that is not the last build)
    prev_manifest = json.loads((prev / 'manifest.json').read_text()) if prev is not None and (prev / 'manifest.json').exists() else {}
    prev_n = prev_manifest.get('graph_sizes', {})

    def prev_sha(stem):
        f = prev / f'{stem}.nt.gz' if prev is not None else None
        if f is None or not f.exists():
            return None
        import gzip
        with gzip.open(f, 'rb') as fh:
            return hashlib.sha256(fh.read()).hexdigest()

    def put(stem, lines):
        sha, n = rdfout.write_sorted(staging / f'{stem}.nt.gz', lines)
        graph_rows.append((stem, sha, n, build_id))
        if prev is None or prev_sha(stem) != sha:
            changed.append(stem)
        return n

    for b in range(cfg.buckets):
        stems = (f'publications-b{b:03d}', f'candidates-b{b:03d}')
        if b in dirty_set or prev is None or not all((prev / f'{st}.nt.gz').exists() for st in stems):
            pubs, cands = [], []
            for p in state.payloads(b):
                a, c = rdfout.publication(p, cfg.topic, catalog_id, extra_id, trials, cfg.reference_citations)
                pubs += a
                cands += c
            put(stems[0], pubs)
            put(stems[1], cands)
        else:
            for st in stems:
                src_f, dst_f = prev / f'{st}.nt.gz', staging / f'{st}.nt.gz'
                try:
                    os.link(src_f, dst_f)
                except OSError:
                    shutil.copy2(src_f, dst_f)
    put('provenance', rdfout.provenance(cfg.topic, runs_info, catalog_id, extra_id))
    for f in (prev.glob('*-b*.nt.gz') if prev is not None else []):
        stem = f.name[:-len('.nt.gz')]
        if stem not in expected:
            dropped.append(stem)
            changed.append(stem)
    (staging / 'ontology').mkdir()
    shutil.copy(ONTOLOGY, staging / 'ontology' / 'pmx.ttl')
    sizes = {st: prev_n.get(st, 0) for st in expected + ['provenance']}
    for st, sha, n, _ in graph_rows:
        sizes[st] = n
    if prev is not None and not prev_n:     # release from an earlier version without graph_sizes: count lines of linked files
        for st in expected:
            if st not in {g[0] for g in graph_rows}:
                sizes[st] = len(rdfout.read_lines(staging / f'{st}.nt.gz'))
    graphs = [dict(stem=st, graph=rdfout.graph_name(cfg.topic, st), triples=sizes.get(st, 0)) for st in sorted(expected + ['provenance'])]
    graphdb_artifacts(cfg, staging, graphs)
    manifest = dict(build=build_id, topic=cfg.topic, identity=ident, source_fingerprint=fp, source_runs=[r['run'] for r in runs_info],
                    code_version=__version__, extractor_version=invitro.EXTRACTOR_VERSION, graphs=len(graphs), triples=sum(g['triples'] for g in graphs),
                    publication_triples=sum(g['triples'] for g in graphs if g['stem'].startswith('publications')),
                    candidate_triples=sum(g['triples'] for g in graphs if g['stem'].startswith('candidates')),
                    rendered_buckets=len(dirty_set) if prev is not None else cfg.buckets, changed_graphs=sorted(changed), graph_sizes=sizes,
                    bytes=sum(p.stat().st_size for p in staging.rglob('*') if p.is_file()), written_at=now())
    atomic_json(staging / 'manifest.json', manifest)
    return dict(manifest, changed=sorted(changed), graph_rows=graph_rows, dropped=dropped)


def write_deltas(cfg, prev, release, changed, build_id):
    if prev is None or not changed:
        return None
    delta_dir = cfg.out / 'rdf' / 'deltas' / build_id
    delta_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for stem in changed:
        old, new = rdfout.read_lines(prev / f'{stem}.nt.gz'), rdfout.read_lines(release / f'{stem}.nt.gz')
        rem, add = old - new, new - old
        if rem:
            rdfout.write_sorted(delta_dir / f'{stem}.removed.nt.gz', rem)
        if add:
            rdfout.write_sorted(delta_dir / f'{stem}.added.nt.gz', add)
        rows.append(dict(stem=stem, graph=rdfout.graph_name(cfg.topic, stem), removed=len(rem), added=len(add),
                         dropped=not (release / f'{stem}.nt.gz').exists()))
    atomic_json(delta_dir / 'delta.json', dict(build=build_id, from_release=prev.name, to_release=release.name, changed_graphs=rows))
    write_apply_delta(cfg, release, delta_dir, rows)
    return dict(dir=str(delta_dir), changed_graphs=len(rows), removed_triples=sum(r['removed'] for r in rows), added_triples=sum(r['added'] for r in rows))


# ---------------------------------------------------------------- completion-aware update
def _lock_held(logs, name):
    """True (with a reason) if the scraper holds lock `name` (flock file, or lock directory with a live PID). Read-only."""
    lock = logs / name
    if lock.is_file():
        with open(lock) as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_SH | fcntl.LOCK_NB)
                fcntl.flock(fh, fcntl.LOCK_UN)
            except BlockingIOError:
                return f'scraper holds {name} (run in progress)'
    lockdir = logs / (name + '.d')
    if lockdir.is_dir():
        pid = (lockdir / 'pid').read_text().strip() if (lockdir / 'pid').exists() else ''
        if pid.isdigit():
            try:
                os.kill(int(pid), 0)
                return f'scraper run in progress ({name}.d, PID {pid})'
            except OSError:
                pass
    return None


def _status_files(logs, topic):
    """Status files that report on `topic`, newest finish first.
    Scraper >= 2026-10-23 (run_pipeline.sh [all|<topic>]) writes logs/<target>.status with run-level `status=` and one
    `<topic>=OK|PARTIAL|FAILED` line per topic (target defaults to `all`); earlier versions wrote logs/<topic>.status with
    only `status=`. Returns [(finished, path, topic_status, fields)]."""
    out = []
    for f in sorted(logs.glob('*.status')):
        fields = {}
        for line in f.read_text(errors='replace').splitlines():
            if '=' in line:
                k, v = line.split('=', 1)
                fields[k.strip()] = v.strip()
        if topic in fields:                                   # per-topic line (new format)
            ts = fields[topic]
        elif f.stem == topic and 'status' in fields:          # single-topic file (old format)
            ts = fields['status']
        else:
            continue
        finished = fields.get('finished', '')[:19] or time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(f.stat().st_mtime))
        out.append((finished, f, ts, fields))
    return sorted(out, key=lambda x: x[0], reverse=True)


def scraper_gate(cfg):
    """Decide whether the scraper has finished a run that we may read. Returns (go, reason). Read-only.
    Order: (1) an unfinished run folder of this topic modified < 6 h ago, (2) the scraper's run lock (`.pipeline.lock`, or the
    per-topic lock of older versions), (3) the newest status file that reports this topic must say OK or PARTIAL for it."""
    topic_dir = Path(cfg.scraper_data_dir) / 'raw' / cfg.topic
    recent_unfinished = [r for r in source.unfinished_runs(topic_dir) if time.time() - (topic_dir / r).stat().st_mtime < 6 * 3600]
    if recent_unfinished:
        return False, f'scraper run in progress (unfinished run folder {recent_unfinished[-1]} modified < 6 h ago)'
    if not cfg.scraper_repo_dir:
        return True, 'no scraper_repo_dir configured: relying on run manifests only'
    logs = Path(cfg.scraper_repo_dir) / 'logs'
    for name in ('.pipeline.lock', f'.{cfg.topic}.lock'):
        held = _lock_held(logs, name)
        if held:
            return False, held
    found = _status_files(logs, cfg.topic) if logs.is_dir() else []
    if not found:
        return False, f'no status file in {logs} reports topic {cfg.topic!r} yet (the scraper has not reported a finished run)'
    finished, path, ts, fields = found[0]
    if ts not in ('OK', 'PARTIAL'):
        return False, f'{path.name}: last {cfg.topic} result is {ts!r} (only OK or PARTIAL are built)'
    return True, f"{path.name}: {cfg.topic}={ts} (run status {fields.get('status')}, finished {fields.get('finished')})"


def update(cfg, allow_removals=False, workers=None):
    state = State(cfg.out / 'state' / 'scraperkg.sqlite')
    go, reason = scraper_gate(cfg)
    runs = source.current_runs(cfg.scraper_data_dir, cfg.topic, cfg.run, cfg.include_sample_runs)
    src = json.dumps([r.name for r in runs])
    if not go:
        state.db.execute('INSERT INTO updates VALUES(?,?,?,?,?)', (now(), 'skipped', reason, src, None))
        state.db.commit()
        return dict(status='skipped', reason=reason, runs=[r.name for r in runs])
    res = build(cfg, workers=workers, allow_removals=allow_removals)
    state.db.execute('INSERT INTO updates VALUES(?,?,?,?,?)', (now(), res['status'], reason, src, res.get('build')))
    state.db.commit()
    return dict(res, gate=reason)


def _q(graph):
    """Graph Store Protocol `graph=` takes the bare IRI (angle brackets are only for /statements?context=)."""
    from urllib.parse import quote
    return quote(graph, safe='')


def graphdb_artifacts(cfg, cur, graphs):
    g = cur / 'graphdb'
    g.mkdir(exist_ok=True)
    repo = f'pubmed-{cfg.topic.replace("_", "")}-test'
    (g / 'repo-config.ttl').write_text(f'''# GraphDB repository config for a NEW test repository (never an existing production repository).
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix rep: <http://www.openrdf.org/config/repository#> .
@prefix sr: <http://www.openrdf.org/config/repository/sail#> .
@prefix sail: <http://www.openrdf.org/config/sail#> .
@prefix graphdb: <http://www.ontotext.com/config/graphdb#> .
[] a rep:Repository ;
   rep:repositoryID "{repo}" ;
   rdfs:label "pubmed-scraper {cfg.topic} literature graph (test)" ;
   rep:repositoryImpl [ rep:repositoryType "graphdb:SailRepository" ;
     sr:sailImpl [ sail:sailType "graphdb:Sail" ; graphdb:ruleset "empty" ] ] .
''')
    onto = rdfout.graph_name(cfg.topic, 'ontology')
    lines = ['#!/usr/bin/env bash', '# Full (re)load: every file replaces its own named graph (Graph Store Protocol PUT). Review before running.',
             '# Candidate graphs (review-only links) load only with LOAD_CANDIDATES=1.', 'set -euo pipefail',
             'GRAPHDB=${GRAPHDB:-http://localhost:7200}', f'REPO=${{REPO:-{repo}}}', 'LOAD_CANDIDATES=${LOAD_CANDIDATES:-0}', 'cd "$(dirname "$0")/.."',
             'put() { gunzip -c "$1" | curl -fsS -X PUT -H "Content-Type: application/n-triples" --data-binary @- "$GRAPHDB/repositories/$REPO/rdf-graphs/service?graph=$2"; }',
             f'curl -fsS -X PUT -H "Content-Type: text/turtle" --data-binary @ontology/pmx.ttl "$GRAPHDB/repositories/$REPO/rdf-graphs/service?graph={_q(onto)}"']
    for gr in graphs:
        cmd = f'put {gr["stem"]}.nt.gz {_q(gr["graph"])}'
        lines.append(f'[ "$LOAD_CANDIDATES" = 1 ] && {cmd} || true' if gr['stem'].startswith('candidates') else cmd)
    (g / 'load-full.sh').write_text('\n'.join(lines) + '\n')
    (g / 'load-full.sh').chmod(0o755)
    (g / 'README.md').write_text(f'''# GraphDB import ({cfg.topic})

Nothing is loaded automatically. Default target: a NEW repository `{repo}` (create it from `repo-config.ttl`).

* `load-full.sh` replaces every named graph from `rdf/current/` (idempotent; safe to re-run).
* After a weekly build, `rdf/deltas/<build>/apply-delta.sh` replaces only the graphs that changed in that build.
  The `*.removed.nt.gz` / `*.added.nt.gz` files in the delta folder list the exact triple changes for audit.
* Named graphs: `urn:mdkg:scraper:{cfg.topic}:publications-bNNN` (main graph: every node carries pmx:linkStatus asserted / category / derived / machine-extracted / text-mined), `...:candidates-bNNN` (review-only
  candidates; loaded only with LOAD_CANDIDATES=1), `...:provenance`, `...:ontology`.
* Joins with the FDA graph: `pmx:mentionsFdaRecord` / `pmx:mentionsProductCode` / `pmx:mentionsIvdTest` /
  `pmx:citesMaudeReport` objects are IRIs copied from the FDA graph. MAUDE reports join through the `ex:productCode`
  literal of the linked product code or FDA record (see `queries/maude_join.rq` in the repository).
''')


def write_apply_delta(cfg, release, delta_dir, changed):
    repo = f'pubmed-{cfg.topic.replace("_", "")}-test'
    lines = ['#!/usr/bin/env bash', f'# Apply build {delta_dir.name}: replace only the named graphs that changed (from release {release.name}). Review first.',
             'set -euo pipefail', 'GRAPHDB=${GRAPHDB:-http://localhost:7200}', f'REPO=${{REPO:-{repo}}}', 'LOAD_CANDIDATES=${LOAD_CANDIDATES:-0}',
             f'REL="$(cd "$(dirname "$0")/../../releases/{release.name}" && pwd)"',
             'put() { gunzip -c "$REL/$1" | curl -fsS -X PUT -H "Content-Type: application/n-triples" --data-binary @- "$GRAPHDB/repositories/$REPO/rdf-graphs/service?graph=$2"; }',
             'drop() { curl -fsS -X DELETE "$GRAPHDB/repositories/$REPO/rdf-graphs/service?graph=$1"; }']
    for c in changed:
        cmd = f'drop {_q(c["graph"])}' if c.get('dropped') else f'put {c["stem"]}.nt.gz {_q(c["graph"])}'
        lines.append(f'[ "$LOAD_CANDIDATES" = 1 ] && {cmd} || true' if c['stem'].startswith('candidates') else cmd)
    lines.append('# Apply deltas in build order (or run load-full.sh of the newest release, which is always complete).')
    (delta_dir / 'apply-delta.sh').write_text('\n'.join(lines) + '\n')
    (delta_dir / 'apply-delta.sh').chmod(0o755)


def write_tables(cfg, state):
    final = cfg.out / 'tables'
    d = cfg.out / '.tables-tmp'
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    rows = defaultdict(list)
    agree = Counter()
    for p in state.payloads():
        pm, dev, inv, pt = p['pmid'], p['device'], p['invitro'], p['pubtator']
        rows['publications'].append(dict(pmid=pm, title=p['meta']['title'], year=p['meta']['pub_year'], journal=p['meta']['journal'], doi=p['meta']['doi'],
                                         has_abstract=p['meta']['has_abstract'], device_level=dev['level'], device_score=dev['score'],
                                         device_categories=dev['categories'], study_models=sorted({m['model'] for m in inv['study_models']}),
                                         endpoints=sorted({e['endpoint'] for e in inv['endpoints']}), n_materials=len(inv['materials']),
                                         model_types=sorted({m['model_type'] for m in inv.get('model_types', [])}),
                                         device_types=sorted({d_['device_type'] for d_ in inv.get('device_types', [])}),
                                         n_standards=len(inv['standards']), pubtator_status=pt['status'], n_entities=len(pt['entities']),
                                         n_relations=len(pt['relations']), run=p['run'], bucket=pm % cfg.buckets))
        for lk in p['fda_links']:
            rows['fda_links'].append(dict(pmid=pm, **{k: lk[k] for k in ('scheme', 'value', 'supplement', 'location', 'context', 'fda_iri', 'record_class',
                                                                          'product_code', 'name', 'status', 'confidence', 'method')}, reason=lk.get('reason')))
        for lk in p['ivd_links']:
            rows['ivd_links'].append(dict(pmid=pm, **lk))
        for m in p['maude']:
            rows['maude_mentions'].append(dict(pmid=pm, **m))
        for n in p['name_candidates']:
            rows['name_candidates'].append(dict(pmid=pm, **n))
        for a in p['analyte_candidates']:
            rows['analyte_candidates'].append(dict(pmid=pm, **a))
        for nct, method, loc in trials_mod.ncts_of(p):
            rows['trial_links'].append(dict(pmid=pm, nct=nct, trial_iri=trials_mod.CT + nct, method=method, location=loc))
        for md in p.get('maude_devices', []):
            rows['maude_device_links'].append(dict(pmid=pm, iri=md['iri'], label=md['label'], level=md['level'], via=md['via'],
                                                   product_code=md['product_code'], signals=md['signals']))
        for pc in p.get('product_code_candidates', []):
            rows['product_code_candidates'].append(dict(pmid=pm, code=pc['code'], fda_iri=pc['fda_iri'], name=pc['name'], matched=pc['matched'],
                                                        location=pc['location'], level=pc.get('level'), coverage=pc.get('coverage'),
                                                        score=pc.get('score'), signals=pc.get('signals', [])))
        for g, passage in pt['biomarkers']:
            rows['biomarker_candidates'].append(dict(pmid=pm, gene_iri=g, passage=passage))
        for e in inv['endpoints']:
            rows['endpoints'].append(dict(pmid=pm, **e))
        for m in inv['materials']:
            rows['materials'].append(dict(pmid=pm, material=m['material'], mesh_ui=m.get('mesh_ui'), location=m['location'], method=m['method']))
        for s in inv['standards']:
            rows['standards'].append(dict(pmid=pm, **s))
        for m in inv.get('model_types', []):
            rows['model_types'].append(dict(pmid=pm, **m))
        for d_ in inv.get('device_types', []):
            rows['device_types'].append(dict(pmid=pm, **d_))
        for m in inv.get('methods', []):
            rows['methods'].append(dict(pmid=pm, **m))
        for m in inv['study_models']:
            rows['study_models'].append(dict(pmid=pm, **m))
        for etype, ent in pt['entities']:
            rows['entities'].append(dict(pmid=pm, entity_type=etype, iri=ent))
        for r in pt['relations']:
            rows['relations'].append(dict(pmid=pm, relation_type=r[0], score=r[1], entity1_type=r[2], entity1_iri=r[3], entity2_type=r[4], entity2_iri=r[5]))
        ours = {lk['value'] for lk in p['fda_links'] if lk['scheme'] in ('510k', 'pma', 'denovo') and lk['status'] in ('asserted', 'candidate')}
        ours_all = {v for s_, v, _sp, loc, *_ in p['regids'] if s_ in ('510k', 'pma', 'denovo') and not str(loc).startswith('reference')}
        theirs = set(p['scraper_fda_numbers'])
        agree['scraper_numbers'] += len(theirs)
        agree['in_both'] += len(theirs & ours_all)
        agree['scraper_only'] += len(theirs - ours_all)
        agree['mdkg_only'] += len(ours_all - theirs)
        agree['scraper_numbers_resolved_in_catalog'] += len(theirs & ours)
    counts = {}
    for name, data in rows.items():
        pq.write_table(pa.Table.from_pylist(data), d / f'{name}.parquet', compression='zstd')
        counts[name] = len(data)
    for name in ('fda_links', 'ivd_links', 'maude_mentions', 'name_candidates', 'analyte_candidates', 'biomarker_candidates', 'standards',
                 'product_code_candidates', 'maude_device_links', 'model_types', 'device_types', 'methods', 'trial_links'):
        counts.setdefault(name, 0)
    counts['fda_number_agreement_with_scraper'] = dict(agree)
    from ..util import replace_dir
    replace_dir(d, final)
    return counts
