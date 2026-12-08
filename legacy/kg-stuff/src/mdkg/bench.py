"""Throughput / memory / disk benchmark of the ingestion stage on local PubMed XML files."""
import resource
import shutil
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from .ingest import parse_to_partition, _detector
from .util import dir_bytes


def run(cfg, paths):
    tmp = Path(tempfile.mkdtemp(prefix='mdkg-bench-', dir=cfg.tmp_dir))
    bcfg = replace(cfg, data_dir=str(tmp))
    bcfg.ensure_dirs()
    for name in ('dictionary.json', 'records.parquet', 'product_codes.parquet', 'catalog.json'):
        src = cfg.fda_dir / name
        if src.exists():
            shutil.copy(src, bcfg.fda_dir / name)
    t = time.time()
    _detector(bcfg)
    load = time.time() - t
    out = []
    try:
        for i, p in enumerate(paths, 1):
            p = Path(p)
            t = time.perf_counter()
            s = parse_to_partition(bcfg, p, p.name, 990000 + i)
            dt = time.perf_counter() - t
            out.append(dict(file=p.name, raw_bytes=p.stat().st_size, records=s['records'], deletions=s['deletions'],
                            seconds=round(dt, 2), ms_per_record=round(1000 * dt / max(1, s['records']), 3),
                            index_bytes=s['out_bytes'], index_bytes_per_record=round(s['out_bytes'] / max(1, s['records']), 1),
                            levels=s['levels']))
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        rss_mib = rss / 2 ** 20 if sys.platform == 'darwin' else rss / 1024
        recs = sum(o['records'] for o in out)
        return dict(files=out, records=recs, total_seconds=round(sum(o['seconds'] for o in out), 2),
                    ms_per_record=round(1000 * sum(o['seconds'] for o in out) / max(1, recs), 3),
                    index_bytes_per_record=round(sum(o['index_bytes'] for o in out) / max(1, recs), 1),
                    detector_load_seconds=round(load, 2), peak_rss_mib_single_process=round(rss_mib, 1),
                    fda_dictionary=bool((cfg.fda_dir / 'dictionary.json').exists()))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
