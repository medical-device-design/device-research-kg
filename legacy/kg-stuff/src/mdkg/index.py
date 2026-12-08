"""Parquet metadata index (one immutable partition per source file) and DuckDB views.

Layout: <data_dir>/index/files/<source>/<table>.parquet  (+ _SUCCESS.json)
Every row carries rk = src_order * 2**20 + record_number, a globally unique record-version key.
The *current* version of a PMID is the event (upsert or delete) with the highest rk among
sources of the newest completed baseline vintage (plus E-utilities overlays, which have
negative src_order and therefore never override a file-based record).
"""
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

S, I64, I32, I16, I8, B, F, D = pa.string(), pa.int64(), pa.int32(), pa.int16(), pa.int8(), pa.bool_(), pa.float32(), pa.date32()
L = pa.list_
KEY = [('rk', I64), ('pmid', I64)]
SCHEMAS = {
    'articles': KEY + [('src', S), ('src_order', I32), ('version', I16), ('kind', S), ('title', S), ('vernacular_title', S),
                       ('journal_title', S), ('journal_iso', S), ('issn_print', S), ('issn_electronic', S), ('issn_linking', S),
                       ('nlm_unique_id', S), ('journal_country', S), ('volume', S), ('issue', S), ('pages', S),
                       ('pub_year', I16), ('pub_month', I8), ('pub_day', I8), ('medline_date', S), ('pub_date', D),
                       ('epub_date', D), ('date_completed', D), ('date_revised', D), ('pubmed_date', D), ('languages', L(S)),
                       ('pub_status', S), ('citation_status', S), ('citation_owner', S), ('has_abstract', B),
                       ('abstract_chars', I32), ('n_authors', I16), ('n_mesh', I16), ('n_refs', I32), ('doi', S), ('pmcid', S),
                       ('device_score', F), ('device_level', S), ('device_categories', L(S)), ('heavy_tables', B)],
    'authors': KEY + [('pos', I16), ('last', S), ('fore', S), ('initials', S), ('suffix', S), ('collective', S), ('orcid', S),
                      ('equal_contrib', B), ('affiliations', L(S)), ('affiliation_ids', L(S))],
    'mesh': KEY + [('pos', I16), ('ui', S), ('name', S), ('major', B), ('q_uis', L(S)), ('q_names', L(S)), ('q_major', L(B))],
    'pubtypes': KEY + [('ui', S), ('name', S)],
    'ids': KEY + [('scheme', S), ('value', S), ('origin', S)],
    'grants': KEY + [('grant_id', S), ('acronym', S), ('agency', S), ('country', S)],
    'keywords': KEY + [('owner', S), ('keyword', S), ('major', B)],
    'chemicals': KEY + [('ui', S), ('name', S), ('registry', S)],
    'suppl': KEY + [('ui', S), ('name', S), ('type', S)],
    'corrections': KEY + [('reftype', S), ('ref_pmid', I64)],
    'refs': KEY + [('pos', I32), ('scheme', S), ('value', S)],
    'databanks': KEY + [('bank', S), ('accession', S)],
    'deletions': KEY,
    'evidence': KEY + [('method', S), ('key', S), ('label', S), ('category', S), ('location', S), ('weight', F)],
    'regids': KEY + [('scheme', S), ('value', S), ('supplement', S), ('location', S), ('context', B)],
    'namecands': KEY + [('alias', S), ('kind', S), ('location', S), ('case_ok', B), ('fda_keys', L(S)), ('score', F)],
    'quarantine': [('src', S), ('rec', I32), ('pmid', I64), ('error', S)],
}
HEAVY = {'authors', 'grants', 'keywords', 'chemicals', 'suppl', 'refs'}
PRIVATE_SCHEMA = pa.schema(KEY + [('abstract', S)])
TABLES = list(SCHEMAS)


def schema(name):
    return pa.schema(SCHEMAS[name])


class PartitionWriter:
    """Buffered per-table Parquet writers for one source partition (bounded memory)."""

    def __init__(self, folder, batch_records=5000, private_path=None):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.batch = batch_records
        self.buffers = {t: [] for t in TABLES}
        self.writers = {}
        self.counts = {t: 0 for t in TABLES}
        self.private_path = private_path
        self.private_rows, self.private_writer = [], None
        self.pending = 0

    def add(self, table, row):
        self.buffers[table].append(row)

    def add_private(self, row):
        if self.private_path:
            self.private_rows.append(row)

    def record_done(self):
        self.pending += 1
        if self.pending >= self.batch:
            self.flush()

    def flush(self):
        for t, rows in self.buffers.items():
            if rows:
                self._write(t, rows)
                self.buffers[t] = []
        if self.private_rows:
            if self.private_writer is None:
                Path(self.private_path).parent.mkdir(parents=True, exist_ok=True)
                self.private_writer = pq.ParquetWriter(self.private_path, PRIVATE_SCHEMA, compression='zstd')
            self.private_writer.write_table(pa.Table.from_pylist(self.private_rows, schema=PRIVATE_SCHEMA))
            self.private_rows = []
        self.pending = 0

    def _write(self, t, rows):
        if t not in self.writers:
            self.writers[t] = pq.ParquetWriter(self.folder / f'{t}.parquet', schema(t), compression='zstd', compression_level=6)
        self.writers[t].write_table(pa.Table.from_pylist(rows, schema=schema(t)))
        self.counts[t] += len(rows)

    def close(self):
        self.flush()
        for t in TABLES:
            if t not in self.writers:  # empty but schema-bearing file keeps globs valid
                pq.write_table(schema(t).empty_table(), self.folder / f'{t}.parquet', compression='zstd')
            else:
                self.writers[t].close()
        if self.private_writer:
            self.private_writer.close()
        return dict(self.counts)


def connect(cfg, extra=True):
    """In-memory DuckDB with views over the index (and FDA/CT.gov/PubTator tables when present)."""
    con = duckdb.connect()
    con.execute("SET preserve_insertion_order=false")
    files = cfg.index_dir / 'files'
    have = files.exists() and any(files.glob('*/_SUCCESS.json'))
    for t in TABLES:
        if have:
            con.execute(f"CREATE VIEW raw_{t} AS SELECT * FROM read_parquet('{files}/*/{t}.parquet', union_by_name=true)")
        else:
            cols = ', '.join(f'NULL::{_duck(tp)} AS {n}' for n, tp in SCHEMAS[t])
            con.execute(f'CREATE VIEW raw_{t} AS SELECT {cols} WHERE false')
    # Vintage scoping: once a newer baseline is complete, older-vintage partitions are ignored.
    min_order = current_vintage_floor(cfg)
    con.execute(f'''CREATE VIEW latest AS
        SELECT pmid, max(rk) AS rk FROM (
            SELECT pmid, rk FROM raw_articles WHERE src_order >= {min_order} OR src_order < 0
            UNION ALL SELECT pmid, rk FROM raw_deletions WHERE (rk >> 20) >= {min_order} OR rk < 0)
        GROUP BY pmid''')
    con.execute('CREATE VIEW articles AS SELECT a.* FROM raw_articles a JOIN latest l USING (pmid, rk)')
    for t in TABLES:
        if t not in ('articles', 'deletions', 'quarantine'):
            con.execute(f'CREATE VIEW {t} AS SELECT x.* FROM raw_{t} x JOIN latest l USING (pmid, rk)')
    con.execute('CREATE VIEW deleted AS SELECT d.pmid, d.rk FROM raw_deletions d JOIN latest l USING (pmid, rk)')
    if extra:
        attach_side_tables(cfg, con)
    return con


def current_vintage_floor(cfg):
    import json
    import sqlite3
    db = cfg.state_dir / 'ledger.sqlite'
    if not db.exists():
        return 0
    with sqlite3.connect(db) as c:
        rows = c.execute("SELECT src_order FROM files WHERE kind='baseline' AND status='done'").fetchall()
        planned = c.execute("SELECT src_order FROM files WHERE kind='baseline'").fetchall()
    vintages_done = {}
    for (o,) in planned:
        vintages_done.setdefault(o // 10000, [0, 0])[0] += 1
    for (o,) in rows:
        vintages_done[o // 10000][1] += 1
    complete = [v for v, (n, d) in vintages_done.items() if n and n == d]
    return max(complete) * 10000 if complete else 0


def attach_side_tables(cfg, con):
    fda = cfg.fda_dir
    if (fda / 'records.parquet').exists():
        con.execute(f"CREATE VIEW fda_records AS SELECT * FROM read_parquet('{fda}/records.parquet')")
        con.execute(f"CREATE VIEW fda_product_codes AS SELECT * FROM read_parquet('{fda}/product_codes.parquet')")
    ct = cfg.path('ctgov')
    for t in ('studies', 'interventions', 'references', 'conditions'):
        if list(ct.glob(f'{t}/*.parquet')):
            con.execute(f"CREATE VIEW ct_{t} AS SELECT * FROM read_parquet('{ct}/{t}/*.parquet', union_by_name=true)")
    pt = cfg.path('pubtator')
    if list(pt.glob('mentions/*.parquet')):
        con.execute(f"CREATE VIEW pt_mentions AS SELECT * FROM read_parquet('{pt}/mentions/*.parquet', union_by_name=true)")
    for name in ('fda_links', 'trial_links', 'trial_fda_links', 'name_candidates', 'device_relevance'):
        p = cfg.path('derived', f'{name}.parquet')
        if p.exists():
            con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{p}')")


def _duck(tp):
    if pa.types.is_list(tp):
        return _duck(tp.value_type) + '[]'
    return {pa.string(): 'VARCHAR', pa.int64(): 'BIGINT', pa.int32(): 'INTEGER', pa.int16(): 'SMALLINT', pa.int8(): 'TINYINT',
            pa.bool_(): 'BOOLEAN', pa.float32(): 'FLOAT', pa.date32(): 'DATE'}[tp]
