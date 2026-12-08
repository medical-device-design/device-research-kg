"""Baseline/update/E-utilities ingestion into the Parquet index, with a resumable ledger.

Per source file (in a worker process):
  download (HTTP Range resume, official MD5) -> stream parse -> detect -> write partition to
  index/_tmp/<name> -> atomic swap to index/files/<name> -> delete raw (unless keep_raw)
The SQLite ledger (state/ledger.sqlite) is updated only by the parent process.
Re-running any command is idempotent: done files are skipped, failed/interrupted ones retried.
"""
import json
import multiprocessing as mp
import os
import re
import shutil
import sqlite3
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from . import detect, xmlparse
from .config import RESOURCES
from .index import HEAVY, SCHEMAS, PartitionWriter
from .util import GIB, Http, StorageGuard, StorageLimit, atomic_json, dir_bytes, file_md5, log, now, replace_dir

BASE = 'https://ftp.ncbi.nlm.nih.gov/pubmed/'
NAME = re.compile(r'pubmed(\d\d)n(\d{4})\.xml\.gz')
EUTILS = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/'
MESH_VOCAB = RESOURCES / 'vocab' / 'device-mesh-2026.json'


# ---------------------------------------------------------------- ledger
class Ledger:
    def __init__(self, cfg):
        cfg.state_dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(cfg.state_dir / 'ledger.sqlite', timeout=60)
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS files(name TEXT PRIMARY KEY, kind TEXT, src_order INTEGER UNIQUE, url TEXT,
                listed_size TEXT, md5 TEXT, status TEXT DEFAULT 'pending', records INTEGER, deletions INTEGER,
                quarantined INTEGER, attempts INTEGER DEFAULT 0, error TEXT, started TEXT, finished TEXT,
                seconds REAL, raw_bytes INTEGER, out_bytes INTEGER, parser TEXT, detector TEXT, catalog TEXT);
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
        ''')
        self.db.commit()

    def upsert_listing(self, rows):
        for r in rows:
            self.db.execute('INSERT OR IGNORE INTO files(name, kind, src_order, url, listed_size) VALUES(?,?,?,?,?)',
                            (r['name'], r['kind'], r['src_order'], r['url'], r.get('size')))
        self.db.commit()

    def set(self, name, **kw):
        cols = ', '.join(f'{k}=?' for k in kw)
        self.db.execute(f'UPDATE files SET {cols} WHERE name=?', (*kw.values(), name))
        self.db.commit()

    def rows(self, where='1=1', params=()):
        cur = self.db.execute(f'SELECT * FROM files WHERE {where} ORDER BY src_order', params)
        names = [d[0] for d in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]

    def summary(self):
        out = {}
        for kind, status, n, rec, dels, q, secs, ob in self.db.execute(
                'SELECT kind, status, COUNT(*), SUM(records), SUM(deletions), SUM(quarantined), SUM(seconds), SUM(out_bytes) '
                'FROM files GROUP BY kind, status'):
            out.setdefault(kind, {})[status] = dict(files=n, records=rec or 0, deletions=dels or 0, quarantined=q or 0,
                                                    seconds=round(secs or 0, 1), out_mib=round((ob or 0) / 2 ** 20, 1))
        return out


def order_for(name):
    m = NAME.fullmatch(name)
    if not m:
        raise ValueError('not an official PubMed file name: ' + name)
    return int(m.group(1)) * 10000 + int(m.group(2))


def discover(http, kind):
    html = http.get(BASE + kind + '/').text
    rows = []
    for name, size in re.findall(r'href="(pubmed\d\dn\d{4}\.xml\.gz)">[^<]*</a>\s+\S+\s+\S+\s+(\S+)', html):
        rows.append(dict(name=name, kind=kind, src_order=order_for(name), url=BASE + kind + '/' + name, size=size))
    if not rows:
        raise RuntimeError('empty or unparseable NLM listing for ' + kind)
    return rows


def plan(cfg, http=None):
    http = http or Http(per_second=2)
    ledger = Ledger(cfg)
    base, upd = discover(http, 'baseline'), discover(http, 'updatefiles')
    vintages = {r['src_order'] // 10000 for r in base}
    if len(vintages) != 1:
        raise RuntimeError(f'baseline listing mixes vintages {vintages}')
    nums = [r['src_order'] % 10000 for r in base + upd]
    missing = sorted(set(range(1, max(nums) + 1)) - set(nums))
    ledger.upsert_listing(base + upd)
    result = dict(vintage=2000 + vintages.pop(), baseline_files=len(base), update_files=len(upd),
                  first=base[0]['name'], last=(upd or base)[-1]['name'], numbering_gaps=missing[:20], observed_at=now())
    ledger.db.execute("INSERT OR REPLACE INTO meta VALUES('plan', ?)", (json.dumps(result),))
    ledger.db.commit()
    return result


# ---------------------------------------------------------------- worker
_DETECTOR = None
_DL_SEM = None


def _init_worker(sem):
    global _DL_SEM
    _DL_SEM = sem


def _detector(cfg):
    global _DETECTOR
    if _DETECTOR is None:
        dic = cfg.fda_dir / 'dictionary.json'
        _DETECTOR = detect.Detector(MESH_VOCAB, dic if dic.exists() else None)
    return _DETECTOR


def process_source(cfg, name, src_order, path=None, url=None, md5=None, http=None):
    """Download (if needed), parse and write one partition. Returns a stats dict. Runs in a worker."""
    t0 = time.time()
    http = http or Http(per_second=cfg.download_concurrency)
    raw = Path(path) if path else cfg.raw_dir / name
    if not raw.exists():
        if not url:
            raise FileNotFoundError(raw)
        if _DL_SEM is not None:
            _DL_SEM.acquire()
        try:
            if md5 is None and url.startswith(BASE):
                md5 = re.search(r'[0-9a-f]{32}', http.get(url + '.md5').text).group(0)
            http.download(url, raw, md5)
        finally:
            if _DL_SEM is not None:
                _DL_SEM.release()
    elif md5 and file_md5(raw) != md5:
        raw.unlink()
        raise RuntimeError('cached raw file failed MD5; deleted for re-download')
    raw_bytes = raw.stat().st_size
    t_dl = time.time()
    stats = parse_to_partition(cfg, raw, name, src_order)
    stats.update(download_seconds=round(t_dl - t0, 2), raw_bytes=raw_bytes, md5=md5)
    if not cfg.keep_raw and not path:
        raw.unlink(missing_ok=True)
    return stats


def parse_to_partition(cfg, raw, name, src_order):
    det = _detector(cfg)
    tmp = cfg.index_dir / '_tmp' / name
    if tmp.exists():
        shutil.rmtree(tmp)
    private = cfg.private_dir / 'abstracts' / f'{name}.parquet' if cfg.abstracts == 'private' else None
    w = PartitionWriter(tmp, cfg.batch_records, private_path=private)
    t0 = time.time()
    rec_no = records = deletions = quarantined = 0
    levels = {}
    for kind, payload in xmlparse.iter_records(raw):
        rec_no += 1
        rk = src_order * (1 << 20) + rec_no
        if kind == 'delete':
            try:
                w.add('deletions', dict(rk=rk, pmid=int(payload)))
                deletions += 1
            except ValueError:
                w.add('quarantine', dict(src=name, rec=rec_no, pmid=None, error='invalid deletion PMID'))
                quarantined += 1
            continue
        try:
            rec, ch, abstract = xmlparse.parse_article(payload)
            ev, regids, cands, score, lvl, cats = det.detect(rec, ch, abstract)
        except Exception as exc:  # malformed record: isolate, keep going
            pmid = payload.findtext('.//PMID')
            w.add('quarantine', dict(src=name, rec=rec_no, pmid=int(pmid) if pmid and pmid.isdigit() else None,
                                     error=f'{type(exc).__name__}: {exc}'[:300]))
            quarantined += 1
            continue
        pmid = rec['pmid']
        heavy = cfg.metadata_profile == 'full' or score >= cfg.compact_min_score
        rec.update(rk=rk, src=name, src_order=src_order, device_score=score, device_level=lvl, device_categories=cats, heavy_tables=heavy)
        w.add('articles', rec)
        for table, rows in ch.items():
            if table not in SCHEMAS or (table in HEAVY and not heavy):    # transient parser outputs are never stored
                continue
            for r in rows:
                r = dict(r, rk=rk, pmid=pmid)
                w.add(table, r)
        for r in ev:
            w.add('evidence', dict(r, rk=rk, pmid=pmid))
        for m in regids:
            w.add('regids', dict(rk=rk, pmid=pmid, scheme=m['scheme'], value=m['value'], supplement=m['supplement'],
                                 location=m['location'], context=m['context']))
        for c in cands:
            w.add('namecands', dict(c, rk=rk, pmid=pmid))
        if abstract:
            w.add_private(dict(rk=rk, pmid=pmid, abstract=abstract))
        levels[lvl] = levels.get(lvl, 0) + 1
        records += 1
        w.record_done()
    counts = w.close()
    secs = time.time() - t0
    stats = dict(name=name, src_order=src_order, records=records, deletions=deletions, quarantined=quarantined,
                 parse_seconds=round(secs, 2), levels=levels, rows=counts, parser=xmlparse.PARSER_VERSION,
                 detector=detect.DETECTOR_VERSION, catalog=getattr(det, 'fda_catalog', None), finished=now())
    atomic_json(tmp / '_SUCCESS.json', stats)
    stats['out_bytes'] = dir_bytes(tmp)
    final = cfg.index_dir / 'files' / name
    final.parent.mkdir(parents=True, exist_ok=True)
    replace_dir(tmp, final)
    return stats


def _worker(args):
    cfg, row, path = args
    try:
        return dict(ok=True, stats=process_source(cfg, row['name'], row['src_order'], path=path, url=row.get('url'), md5=row.get('md5')))
    except Exception as exc:
        return dict(ok=False, name=row['name'], error=f'{type(exc).__name__}: {exc}', trace=traceback.format_exc()[-2000:])


# ---------------------------------------------------------------- orchestration
def run(cfg, kinds=('baseline',), max_files=None, names=None, max_records=None, retry_failed=True, workers=None, all_files=False):
    """Process pending files in order. Stops cleanly on storage limits; safe to re-run.
    An explicit scope is mandatory: names, max_files, max_records, or all_files=True (full corpus)."""
    if not (names or max_files or max_records or all_files):
        raise ValueError('refusing to run without an explicit scope: give --files, --max-files, --max-records, or --all')
    cfg.ensure_dirs()
    ledger = Ledger(cfg)
    import fcntl
    lock = open(cfg.state_dir / 'ingest.lock', 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError('another ingest run holds state/ingest.lock') from None
    # only one run at a time, so any leftover temporary partition is an interrupted attempt
    for orphan in (cfg.index_dir / '_tmp').glob('*'):
        shutil.rmtree(orphan, ignore_errors=True)
    if all_files:
        projection = project_storage(cfg, ledger, kinds)
        if not projection['fits']:
            raise StorageLimit('projected storage for the remaining files does not fit: ' + json.dumps(projection))
    guard = StorageGuard(cfg.data_dir, cfg.reserve_free_gib, cfg.max_data_gib)
    statuses = ('pending', 'failed', 'running') if retry_failed else ('pending', 'running')
    marks = ','.join('?' * len(statuses))
    kinds_marks = ','.join('?' * len(kinds))
    todo = ledger.rows(f'status IN ({marks}) AND kind IN ({kinds_marks})', (*statuses, *kinds))
    if names:
        todo = [r for r in todo if r['name'] in set(names)]
    if max_files is not None:
        todo = todo[:max_files]
    est_out = _estimate_out_bytes(ledger)
    workers = workers or cfg.workers
    done, failed, total_records, stopped = [], [], 0, None
    ctx = mp.get_context('fork') if hasattr(os, 'fork') else mp.get_context()
    _detector(cfg)  # load once before fork (copy-on-write sharing)
    sem = ctx.Semaphore(cfg.download_concurrency)
    with ProcessPoolExecutor(max_workers=workers, mp_context=ctx, initializer=_init_worker, initargs=(sem,)) as pool:
        futures, queue = {}, list(todo)

        def submit():
            nonlocal stopped
            while queue and len(futures) < workers and stopped is None:
                row = queue[0]
                need = 3 * 40 * 2 ** 20 + est_out  # raw (worst case) + partition + slack
                try:
                    guard.check(need * (len(futures) + 1), what=row['name'])
                except StorageLimit as exc:
                    stopped = str(exc)
                    log.warning('storage guard: %s', exc)
                    return
                queue.pop(0)
                ledger.set(row['name'], status='running', started=now(), attempts=(row['attempts'] or 0) + 1, error=None)
                futures[pool.submit(_worker, (cfg, row, None))] = row

        submit()
        while futures:
            for fut in as_completed(list(futures)):
                row = futures.pop(fut)
                res = fut.result()
                if res['ok']:
                    s = res['stats']
                    ledger.set(row['name'], status='done', records=s['records'], deletions=s['deletions'],
                               quarantined=s['quarantined'], finished=s['finished'], seconds=s['parse_seconds'] + s['download_seconds'],
                               raw_bytes=s['raw_bytes'], out_bytes=s['out_bytes'], md5=s['md5'], parser=s['parser'],
                               detector=s['detector'], catalog=s['catalog'])
                    done.append(s)
                    total_records += s['records']
                    est_out = max(est_out, s['out_bytes'])
                    guard.used(refresh=True)
                    log.info('done %s: %d records, %d deletions, %d quarantined, %.1fs parse',
                             row['name'], s['records'], s['deletions'], s['quarantined'], s['parse_seconds'])
                    if max_records and total_records >= max_records:
                        queue.clear()
                else:
                    ledger.set(row['name'], status='failed', error=res['error'][:500])
                    failed.append(res)
                    log.error('failed %s: %s', row['name'], res['error'])
                submit()
                break
    return dict(processed=len(done), failed=[f['name'] for f in failed], records=total_records,
                stopped_by_storage_guard=stopped, remaining=len(ledger.rows("status != 'done'")), ledger=ledger.summary())


def _estimate_out_bytes(ledger):
    row = ledger.db.execute("SELECT MAX(out_bytes) FROM files WHERE status='done'").fetchone()
    return row[0] or 60 * 2 ** 20


def ingest_local(cfg, paths, kind='local'):
    """Ingest explicitly supplied local XML/XML.GZ files (tests, offline samples)."""
    cfg.ensure_dirs()
    ledger = Ledger(cfg)
    out = []
    for p in paths:
        p = Path(p)
        name = p.name
        try:
            order = order_for(p.name)
        except ValueError:
            row = ledger.db.execute('SELECT src_order FROM files WHERE name=?', (name,)).fetchone()
            order = row[0] if row else 900000 + ledger.db.execute("SELECT COUNT(*) FROM files WHERE kind='local'").fetchone()[0] + 1
        ledger.db.execute('INSERT OR IGNORE INTO files(name, kind, src_order, url) VALUES(?,?,?,?)', (name, kind, order, str(p)))
        ledger.db.commit()
        s = parse_to_partition(cfg, p, name, order)
        ledger.set(name, status='done', records=s['records'], deletions=s['deletions'], quarantined=s['quarantined'],
                   finished=s['finished'], seconds=s['parse_seconds'], raw_bytes=p.stat().st_size, out_bytes=s['out_bytes'],
                   parser=s['parser'], detector=s['detector'], catalog=s['catalog'])
        out.append(s)
    return out


# ---------------------------------------------------------------- E-utilities
def eutils_fetch(cfg, pmids, http=None, batch=200):
    """Targeted retrieval/recovery/refresh. Overlays never override baseline/update records."""
    cfg.ensure_dirs()
    pmids = [str(int(p)) for p in pmids]
    http = http or Http(per_second=9 if cfg.api_key else 2.5)
    ledger = Ledger(cfg)
    last = ledger.db.execute("SELECT MAX(src_order) FROM files WHERE kind='eutils'").fetchone()[0]
    n = (last + 1_000_000 + 1) if last is not None else 1
    name = f'eutils-{time.strftime("%Y%m%d%H%M%S")}-{n:04d}'
    order = -1_000_000 + n
    raw = cfg.tmp_dir / f'{name}.xml'
    with raw.open('wb') as f:
        f.write(b'<?xml version="1.0"?>\n<PubmedArticleSet>\n')
        for i in range(0, len(pmids), batch):
            data = dict(db='pubmed', retmode='xml', id=','.join(pmids[i:i + batch]), tool=cfg.ncbi_tool)
            if cfg.ncbi_email:
                data['email'] = cfg.ncbi_email
            if cfg.api_key:
                data['api_key'] = cfg.api_key
            body = http.request('POST', EUTILS + 'efetch.fcgi', data=data).content
            body = re.sub(rb'^.*?<PubmedArticleSet>', b'', body, flags=re.S)
            body = re.sub(rb'</PubmedArticleSet>\s*$', b'', body)
            f.write(body)
        f.write(b'</PubmedArticleSet>\n')
    ledger.db.execute('INSERT INTO files(name, kind, src_order, url) VALUES(?,?,?,?)', (name, 'eutils', order, 'efetch'))
    ledger.db.commit()
    s = parse_to_partition(cfg, raw, name, order)
    ledger.set(name, status='done', records=s['records'], deletions=0, quarantined=s['quarantined'], finished=s['finished'],
               seconds=s['parse_seconds'], raw_bytes=raw.stat().st_size, out_bytes=s['out_bytes'], parser=s['parser'],
               detector=s['detector'], catalog=s['catalog'])
    raw.unlink()
    s['requested'] = len(pmids)
    return s


def esearch(cfg, term, retmax=10000, http=None):
    """Targeted PMID lists for recovery/top-ups (not corpus acquisition; capped at 10k by NCBI)."""
    http = http or Http(per_second=9 if cfg.api_key else 2.5)
    params = dict(db='pubmed', term=term, retmax=min(retmax, 10000), retmode='json', tool=cfg.ncbi_tool)
    if cfg.api_key:
        params['api_key'] = cfg.api_key
    r = http.get(EUTILS + 'esearch.fcgi', params=params).json()['esearchresult']
    return dict(count=int(r['count']), pmids=r['idlist'])


def mark_for_reprocess(cfg, names=None, stale=False):
    """Queue done files again (e.g. after a detector or FDA-catalog change). Partitions are replaced atomically."""
    ledger = Ledger(cfg)
    rows = ledger.rows("status = 'done' AND kind IN ('baseline', 'updatefiles')")
    if names:
        rows = [r for r in rows if r['name'] in set(names)]
    if stale:
        from .detect import DETECTOR_VERSION
        cat = _detector(cfg).__dict__.get('fda_catalog')
        rows = [r for r in rows if r['detector'] != DETECTOR_VERSION or r['parser'] != xmlparse.PARSER_VERSION or r['catalog'] != cat]
    for r in rows:
        ledger.set(r['name'], status='pending')
    return dict(queued=[r['name'] for r in rows])


def project_storage(cfg, ledger, kinds=('baseline', 'updatefiles')):
    """Projected index bytes for remaining files from measured bytes/record of completed recent files."""
    done = ledger.db.execute("SELECT SUM(out_bytes), SUM(records) FROM files WHERE status='done' AND kind IN ('baseline','updatefiles') AND records > 0").fetchone()
    per_record = (done[0] / done[1]) if done and done[1] else 650.0
    marks = ','.join('?' * len(kinds))
    remaining = ledger.db.execute(f"SELECT COUNT(*) FROM files WHERE status != 'done' AND kind IN ({marks})", kinds).fetchone()[0]
    est_records = remaining * 30000
    need = est_records * per_record * 1.15  # +15% safety (recent files are denser)
    guard = StorageGuard(cfg.data_dir, cfg.reserve_free_gib, cfg.max_data_gib)
    free, used = guard.free(), guard.used(refresh=True)
    fits = need + used <= cfg.max_data_gib * GIB and free - need >= cfg.reserve_free_gib * GIB
    return dict(remaining_files=remaining, est_records=est_records, bytes_per_record=round(per_record, 1),
                projected_gib=round(need / GIB, 2), used_gib=round(used / GIB, 2), free_gib=round(free / GIB, 1),
                max_data_gib=cfg.max_data_gib, reserve_gib=cfg.reserve_free_gib, fits=bool(fits))


def refetch_stale_overlays(cfg):
    """E-utilities overlays have no downloadable source file: re-fetch their PMIDs with the current detector."""
    import duckdb
    ledger = Ledger(cfg)
    from .detect import DETECTOR_VERSION
    cat = _detector(cfg).__dict__.get('fda_catalog')
    stale = [r for r in ledger.rows("status = 'done' AND kind = 'eutils'") if r['detector'] != DETECTOR_VERSION or r['catalog'] != cat]
    out = []
    for r in stale:
        part = cfg.index_dir / 'files' / r['name']
        pmids = [p for (p,) in duckdb.connect().execute(f"SELECT DISTINCT pmid FROM '{part}/articles.parquet'").fetchall()]
        s = eutils_fetch(cfg, pmids)
        shutil.rmtree(part, ignore_errors=True)
        ledger.db.execute('DELETE FROM files WHERE name=?', (r['name'],))
        ledger.db.commit()
        out.append(dict(old=r['name'], new=s['name'], records=s['records']))
    return out


def ncbi_check(cfg, http=None):
    """One ESearch request; reports whether an API key is configured and the rate limit NCBI grants (10/s keyed, 3/s anonymous).
    The key itself is never printed, logged, or written: only 'set' / 'not set'."""
    http = http or Http(per_second=2.5)
    params = dict(db='pubmed', term='"Equipment and Supplies"[MeSH Major Topic]', rettype='count', retmode='json', tool=cfg.ncbi_tool)
    if cfg.api_key:
        params['api_key'] = cfg.api_key
    r = http.get(EUTILS + 'esearch.fcgi', params=params)
    limit = r.headers.get('X-RateLimit-Limit')
    return dict(api_key_env=cfg.ncbi_api_key_env, api_key='set' if cfg.api_key else 'not set', ncbi_rate_limit_per_second=limit,
                key_accepted=(limit == '10') if cfg.api_key else None, eutils_reachable=r.status_code == 200,
                client_rate_used=9 if cfg.api_key else 2.5)
