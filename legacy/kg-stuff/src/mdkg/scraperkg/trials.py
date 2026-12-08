"""NCT -> ClinicalTrials.gov: lookup of a local registry cache (mdkg ctgov layout) and fetching of missing linked studies.

Trial IRIs are https://clinicaltrials.gov/study/{NCT} whether or not the study is in the cache; registry metadata (title, status,
study type, FDA-regulated-device flag, interventions) is added only for studies present in the cache, and only those trial nodes
carry pmx:registryVerified true.
"""
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import pyarrow.parquet as pq

CT = 'https://clinicaltrials.gov/study/'


def ncts_of(payload):
    """(nct, method, location) for a payload: PubMed DataBank accessions and NCT numbers in title/abstract/keywords."""
    out = {}
    for scheme, value, _supp, loc, _ctx in payload.get('regids', []):
        if scheme == 'nct' and value:
            method = 'pubmed-databank' if loc == 'databank' else 'text-mention'
            if value not in out or method == 'pubmed-databank':
                out[value] = (method, loc)
    return sorted((n, m, l) for n, (m, l) in out.items())


class Trials:
    def __init__(self, ctgov_dir):
        self.studies, self.interventions, self.identity = {}, defaultdict(list), 'none'
        d = Path(ctgov_dir) if ctgov_dir else None
        if d is None or not (d / 'studies' / 'data.parquet').exists():
            return
        sp = d / 'studies' / 'data.parquet'
        self.identity = hashlib.sha256(sp.read_bytes()).hexdigest()[:12]
        cols = ['nct', 'title', 'status', 'study_type', 'is_fda_regulated_device', 'has_device_intervention', 'last_update']
        for r in pq.read_table(sp, columns=cols).to_pylist():
            self.studies[r['nct']] = r
        ip = d / 'interventions' / 'data.parquet'
        if ip.exists():
            for r in pq.read_table(ip, columns=['nct', 'idx', 'type', 'name']).to_pylist():
                self.interventions[r['nct']].append(r)


def fetch_missing(ctgov_dir, ncts, refresh=False):
    """Fetch linked NCTs that are not yet in the cache from the ClinicalTrials.gov API v2 (network)."""
    from types import SimpleNamespace
    from .. import ctgov
    from ..util import Http
    d = Path(ctgov_dir)
    store = ctgov.Store(SimpleNamespace(path=lambda *parts: d))
    have = store.fetched()
    todo = sorted(n for n in set(ncts) if refresh or n not in have)
    http = Http(per_second=2.0)
    parsed = []
    for i in range(0, len(todo), 100):
        parsed += list(ctgov.fetch_pages(http, {'filter.ids': ','.join(todo[i:i + 100]), 'pageSize': 100}, 'targeted'))
    found = store.merge(parsed) if parsed else 0
    got = {p[0]['nct'] for p in parsed}
    rep = dict(linked=len(set(ncts)), requested=len(todo), found=found, not_found=sorted(set(todo) - got), cached=len(store.fetched()))
    (d / 'scraperkg-fetch-report.json').write_text(json.dumps(rep, indent=2))
    return rep
