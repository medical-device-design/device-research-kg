"""Background document frequencies for FDA dictionary filtering.

Reads titles+abstracts of ordinary PubMed records (calibration files are downloaded to tmp,
read, and deleted; they are NOT ingested), counts how often each FDA product term / brand alias
and its tokens occur, then rebuilds fda/dictionary.json so that phrases common in ordinary
biomedical text ("high risk", "vital signs", "the addition") cannot act as device names.
"""
import re
from pathlib import Path

from . import fdacatalog, ingest, xmlparse
from .detect import norm_tokens
from .util import Http, log

DEFAULT_CALIBRATION = ['pubmed26n0450.xml.gz', 'pubmed26n0900.xml.gz', 'pubmed26n1300.xml.gz']


def texts(paths):
    for p in paths:
        for kind, e in xmlparse.iter_records(p):
            if kind != 'upsert':
                continue
            try:
                rec, ch, abstract = xmlparse.parse_article(e)
            except ValueError:
                continue
            surnames = [w for a in ch['authors'] for w in norm_tokens(a.get('last') or '')]
            yield (rec['title'] or '') + ' ' + (abstract or ''), surnames


def run(cfg, raw_paths=(), names=None):
    paths = [Path(p) for p in raw_paths]
    downloaded = []
    if not paths:
        http = Http(per_second=2)
        for name in names or DEFAULT_CALIBRATION:
            m = ingest.NAME.fullmatch(name)
            if not m:
                raise ValueError(name)
            url = ingest.BASE + 'baseline/' + name
            md5 = re.search(r'[0-9a-f]{32}', http.get(url + '.md5').text).group(0)
            target = cfg.tmp_dir / ('calib-' + name)
            http.download(url, target, md5)
            paths.append(target)
            downloaded.append(target)
    try:
        out = cfg.path('vocab', 'background-df.json')
        # Count frequencies for the UNFILTERED candidate set, then filter with them.
        fdacatalog.rebuild_dictionary(cfg, None)
        stats = fdacatalog.calibrate(texts(paths), cfg.fda_dir / 'dictionary.json', out)
        log.info('calibration: %s', stats)
        manifest = fdacatalog.rebuild_dictionary(cfg, out)
    finally:
        for p in downloaded:
            p.unlink(missing_ok=True)
    return dict(calibration=stats, sources=[p.name for p in paths], dictionary=dict(product_terms=manifest['product_terms'], brands=manifest['brands']))
