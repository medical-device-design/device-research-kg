"""Inspect pipeline state: ledger, index, derived tables, disk, projections."""
import json

from . import index
from .ingest import Ledger
from .util import GIB, StorageGuard, dir_bytes


def run(cfg):
    ledger = Ledger(cfg)
    guard = StorageGuard(cfg.data_dir, cfg.reserve_free_gib, cfg.max_data_gib)
    out = dict(ledger=ledger.summary())
    plan = ledger.db.execute("SELECT value FROM meta WHERE key='plan'").fetchone()
    out['plan'] = json.loads(plan[0]) if plan else None
    con = index.connect(cfg)
    tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    out['index'] = dict(current_articles=con.execute('SELECT count(*) FROM articles').fetchone()[0],
                        deleted_pmids=con.execute('SELECT count(*) FROM deleted').fetchone()[0],
                        quarantined=con.execute('SELECT count(*) FROM raw_quarantine').fetchone()[0])
    if 'device_relevance' in tables:
        out['device_relevance'] = dict(con.execute('SELECT level, count(*) FROM device_relevance GROUP BY 1').fetchall())
    if 'fda_links' in tables:
        out['fda_links'] = dict(con.execute('SELECT status, count(*) FROM fda_links GROUP BY 1').fetchall())
    if 'trial_links' in tables:
        out['trial_links'] = con.execute('SELECT count(*) FROM trial_links').fetchone()[0]
    sizes = {d.name: round(dir_bytes(d) / 2 ** 20, 1) for d in cfg.path().iterdir() if d.is_dir()}
    done = ledger.db.execute("SELECT SUM(records), SUM(out_bytes), SUM(seconds) FROM files WHERE status='done' AND kind IN ('baseline','updatefiles')").fetchone()
    out['disk'] = dict(free_gib=round(guard.free() / GIB, 1), data_dir_mib=sizes, reserve_gib=cfg.reserve_free_gib, max_data_gib=cfg.max_data_gib)
    if done and done[0]:
        out['measured_per_record'] = dict(index_bytes=round(done[1] / done[0], 1), seconds=round(done[2] / done[0], 5))
    return out
