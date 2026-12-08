"""PubTator3 biomedical annotations (optional, resumable, never blocks ingestion).

Fixes the legacy identity bug: identifiers such as None, '-', '' are NOT entities. Each such
mention keeps its own identity (pmid, passage offset, mention offset, type) and no entity IRI.
Normalized identifiers map to canonical IRIs:
  MESH:D000001 -> http://id.nlm.nih.gov/mesh/D000001     NCBI Gene 7157 -> http://identifiers.org/ncbigene/7157
  Taxonomy 9606 -> http://purl.obolibrary.org/obo/NCBITaxon_9606   CVCL_0030 -> https://www.cellosaurus.org/CVCL_0030
  rs123 -> http://identifiers.org/dbsnp/rs123            OMIM:123 -> https://omim.org/entry/123
Status per PMID (state/pubtator.sqlite): complete | no_document | failed (retried, attempts counted).
"""
import re
import sqlite3
import time

import pyarrow as pa
import pyarrow.parquet as pq

from .util import Http, log, now

URL = 'https://www.ncbi.nlm.nih.gov/research/pubtator3-api/publications/export/biocjson'
SCHEMA = pa.schema([('pmid', pa.int64()), ('passage', pa.string()), ('passage_offset', pa.int32()), ('offset', pa.int32()),
                    ('length', pa.int32()), ('entity_type', pa.string()), ('raw_identifier', pa.string()),
                    ('database', pa.string()), ('normalized', pa.bool_()), ('entity_iris', pa.list_(pa.string())),
                    ('mention_id', pa.string()), ('mention_text', pa.string()), ('retrieved_at', pa.string())])
UNNORMALIZED = {'', '-', 'none', 'null', 'nan'}


def entity_iris(raw, etype, database):
    """Return canonical IRIs for a PubTator identifier string (possibly several, ';' or ',' separated)."""
    if raw is None or str(raw).strip().lower() in UNNORMALIZED:
        return []
    out = []
    for part in re.split(r'[;,|]', str(raw)):
        v = part.strip()
        if not v or v.lower() in UNNORMALIZED:
            continue
        ns, sep, val = v.partition(':')
        if not sep:
            ns, val = (database or '').lower(), v
        ns = ns.lower()
        if ns in ('mesh',) and re.fullmatch(r'[CD]\d+', val):
            out.append('http://id.nlm.nih.gov/mesh/' + val)
        elif ns in ('omim',) and val.isdigit():
            out.append('https://omim.org/entry/' + val)
        elif etype == 'Gene' and re.fullmatch(r'\d+', val):
            out.append('http://identifiers.org/ncbigene/' + val)
        elif etype == 'Species' and re.fullmatch(r'\d+', val):
            out.append('http://purl.obolibrary.org/obo/NCBITaxon_' + val)
        elif re.fullmatch(r'CVCL_[0-9A-Z]+', v):
            out.append('https://www.cellosaurus.org/' + v)
        elif ns == 'cvcl' and re.fullmatch(r'[0-9A-Z]{4}', val):  # PubTator3 writes cell lines as CVCL:0409
            out.append('https://www.cellosaurus.org/CVCL_' + val)
        elif re.fullmatch(r'rs\d+', val, re.I):
            out.append('http://identifiers.org/dbsnp/' + val.lower())
    return sorted(set(out))


def parse(data, wanted, retrieved):
    docs = data.get('PubTator3', data.get('documents', [])) if isinstance(data, dict) else data
    rows, found = [], set()
    for doc in docs or []:
        try:
            pmid = int(doc.get('pmid') or doc.get('id'))
        except (TypeError, ValueError):
            continue
        if pmid not in wanted:
            continue
        found.add(pmid)
        for psg in doc.get('passages', []) or []:
            ptype = (psg.get('infons') or {}).get('type', 'unknown')
            poff = psg.get('offset', 0) or 0
            for a in psg.get('annotations', []) or []:
                info = a.get('infons') or {}
                loc = (a.get('locations') or [{}])[0]
                etype = info.get('type') or 'unknown'
                raw = info.get('identifier')
                iris = entity_iris(raw, etype, info.get('database'))
                off = loc.get('offset')
                rows.append(dict(pmid=pmid, passage=ptype, passage_offset=poff, offset=off, length=loc.get('length'),
                                 entity_type=etype, raw_identifier=None if raw is None else str(raw), database=info.get('database'),
                                 normalized=bool(iris), entity_iris=iris, mention_id=f'{pmid}-{ptype}-{off}-{etype}',
                                 mention_text=a.get('text'), retrieved_at=retrieved))
    return rows, found


class Status:
    def __init__(self, cfg):
        self.db = sqlite3.connect(cfg.state_dir / 'pubtator.sqlite')
        self.db.execute('CREATE TABLE IF NOT EXISTS status(pmid INTEGER PRIMARY KEY, status TEXT, attempts INTEGER, updated TEXT)')
        self.db.commit()

    def mark(self, pmids, status):
        for p in pmids:
            self.db.execute('''INSERT INTO status VALUES(?,?,1,?) ON CONFLICT(pmid) DO UPDATE SET status=excluded.status,
                               attempts=status.attempts+1, updated=excluded.updated''', (p, status, now()))
        self.db.commit()

    def done(self):
        return {p for p, in self.db.execute("SELECT pmid FROM status WHERE status IN ('complete','no_document') OR attempts >= 3")}

    def counts(self):
        return dict(self.db.execute('SELECT status, COUNT(*) FROM status GROUP BY 1').fetchall())


def run(cfg, limit=1000, scope='device', http=None):
    """Annotate up to `limit` PMIDs (device-relevant first), batch size cfg.pubtator_batch (<=100)."""
    from . import index  # the index (duckdb) is only needed here; parse/entity_iris stay dependency-light
    http = http or Http(per_second=2.5)
    status = Status(cfg)
    con = index.connect(cfg)
    tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    if scope == 'device' and 'device_relevance' in tables:
        q = "SELECT pmid FROM device_relevance WHERE level IN ('high','candidate') ORDER BY score DESC, pmid"
    elif scope == 'device':
        q = "SELECT pmid FROM articles WHERE device_level IN ('high','candidate') ORDER BY device_score DESC, pmid"
    else:
        q = 'SELECT pmid FROM articles ORDER BY pmid'
    done = status.done()
    todo = [p for (p,) in con.execute(q).fetchall() if p not in done][:limit]
    out_dir = cfg.path('pubtator', 'mentions')
    out_dir.mkdir(parents=True, exist_ok=True)
    batch = max(1, min(100, cfg.pubtator_batch))
    total_rows, counts = 0, dict(complete=0, no_document=0, failed=0)
    rows_buf = []
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        retrieved = now()
        try:
            data = http.get(URL, params={'pmids': ','.join(map(str, chunk))}).json()
            rows, found = parse(data, set(chunk), retrieved)
            status.mark(sorted(found), 'complete')
            status.mark(sorted(set(chunk) - found), 'no_document')
            counts['complete'] += len(found)
            counts['no_document'] += len(set(chunk) - found)
            rows_buf += rows
        except Exception as exc:  # network/API errors are recorded and retried later
            log.warning('PubTator batch failed (%s); will retry', exc)
            status.mark(chunk, 'failed')
            counts['failed'] += len(chunk)
        if len(rows_buf) >= 50000 or i + batch >= len(todo):
            if rows_buf:
                name = out_dir / f'mentions-{time.strftime("%Y%m%d%H%M%S")}-{i:07d}.parquet'
                pq.write_table(pa.Table.from_pylist(rows_buf, schema=SCHEMA), name, compression='zstd')
                total_rows += len(rows_buf)
                rows_buf = []
    return dict(requested=len(todo), batches=(len(todo) + batch - 1) // batch, statuses=counts, mentions_written=total_rows,
                cumulative=status.counts())
