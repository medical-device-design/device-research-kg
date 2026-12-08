"""FDA linking, trial linking and final device relevance (all re-runnable SQL over the index).

Link policy
  asserted   exact FDA identifier in the record AND found in the FDA catalog AND (regulatory context
             nearby OR an unambiguous format: De Novo DEN######, PMA supplement P######/S###, or a
             structured field). These become pmx:mentionsFdaRecord edges.
  category   labeled product code found in the catalog -> pmx:mentionsProductCode (never device identity).
  candidate  identifier without context, or any name match. Kept for review; never asserted.
  reference-citation  identifier in a reference-list citation of an FDA document (cited, not studied); exported only
             when reference_citations is enabled. Never device evidence, never pmx:mentionsFdaRecord.
  unresolved identifier not resolvable in the FDA catalog, with a reason (kept for audit, never exported).
Exactly one FDA IRI is chosen per (publication, identifier): the original record for base numbers (never one of
its supplements: a bare number with only supplement records is unresolved), the supplement record for supplements
(else the base record, method ...-base-record), the DeNovoRecord for DEN numbers, and the canonical product-code IRI.
"""
import json

import pyarrow.parquet as pq

from . import index
from .detect import CATEGORY_CAP, CANDIDATE, HIGH
from .util import atomic_json, now

LINK_SQL = r'''
WITH ids AS (
    SELECT DISTINCT pmid, scheme, value, supplement, location, context FROM regids
    WHERE scheme IN ('510k', 'pma', 'denovo', 'hde')
),
m AS (
    -- a supplement mention resolves to that supplement, else to the base record; a bare number ONLY to the base record
    SELECT i.*, r.iri, r.record_class, r.device_name, r.trade_name, r.applicant, r.product_code,
           (i.supplement IS NOT NULL AND r.supplement IS NULL) AS base_fallback,
           row_number() OVER (PARTITION BY i.pmid, i.scheme, i.value, coalesce(i.supplement, ''), i.location ORDER BY
               CASE WHEN i.supplement IS NOT NULL AND r.supplement = i.supplement THEN 0 ELSE 1 END,
               CASE WHEN r.record_class IN ('DeNovoRecord', 'PMARecord', 'K510Record', 'HumanitarianDeviceExemption') THEN 0 ELSE 1 END,
               r.iri) AS rn
    FROM ids i JOIN fda_records r ON r.scheme = i.scheme AND r.number = i.value
    WHERE (i.supplement IS NOT NULL AND r.supplement = i.supplement) OR r.supplement IS NULL
)
SELECT pmid, scheme, value, supplement, location, context, iri AS fda_iri, record_class, device_name, trade_name, applicant, product_code,
       CASE WHEN location LIKE 'reference%' THEN 'reference-citation'
            WHEN context OR location IN ('databank', 'otherid') OR scheme = 'denovo' OR (scheme = 'pma' AND supplement IS NOT NULL)
            THEN 'asserted' ELSE 'candidate' END AS status,
       CASE WHEN location LIKE 'reference%' OR context OR location IN ('databank', 'otherid') THEN 'high' ELSE 'medium' END AS confidence,
       CASE WHEN location LIKE 'reference%' THEN 'exact-identifier-in-reference' ELSE 'exact-identifier' END
           || CASE WHEN base_fallback THEN '-base-record' ELSE '' END AS method,
       CASE WHEN base_fallback THEN 'supplement-not-in-catalog' END AS reason
FROM m WHERE rn = 1
UNION ALL
SELECT DISTINCT i.pmid, i.scheme, i.value, i.supplement, i.location, i.context, NULL, NULL, NULL, NULL, NULL, NULL,
       'unresolved', 'none',
       CASE WHEN i.location LIKE 'reference%' THEN 'exact-identifier-in-reference' ELSE 'exact-identifier' END,
       CASE WHEN NOT EXISTS (SELECT 1 FROM fda_records r WHERE r.scheme = i.scheme AND r.number = i.value) THEN 'number-not-in-catalog'
            WHEN i.supplement IS NOT NULL THEN 'supplement-not-in-catalog' ELSE 'base-record-not-in-catalog' END
FROM ids i WHERE NOT EXISTS (SELECT 1 FROM m WHERE m.pmid = i.pmid AND m.scheme = i.scheme AND m.value = i.value
                             AND coalesce(m.supplement, '') = coalesce(i.supplement, '') AND m.location = i.location)
UNION ALL
SELECT DISTINCT g.pmid, 'product-code', g.value, NULL, g.location, g.context, p.canonical_iri, 'ProductCode', p.device_name, NULL, NULL, p.code,
       'category', 'high', 'labeled-product-code', NULL
FROM regids g JOIN fda_product_codes p ON p.code = g.value WHERE g.scheme = 'product-code' AND g.location NOT LIKE 'reference%'
'''

TRIAL_SQL = r'''
SELECT DISTINCT pmid, value AS nct,
       CASE location WHEN 'databank' THEN 'pubmed-databank' ELSE 'text-mention' END AS method,
       location, NULL::VARCHAR AS reference_type
FROM regids WHERE scheme = 'nct' AND location NOT LIKE 'reference%'
'''


def run(cfg):
    con = index.connect(cfg)
    out = cfg.path('derived')
    out.mkdir(parents=True, exist_ok=True)
    res = {}
    tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    if 'fda_records' in tables:
        con.execute(f"COPY ({LINK_SQL}) TO '{out}/fda_links.parquet' (FORMAT parquet, COMPRESSION zstd)")
        res['fda_links'] = dict(con.execute(f"SELECT status, count(*) FROM '{out}/fda_links.parquet' GROUP BY 1").fetchall())
        res['fda_links_by_scheme'] = [list(r) for r in con.execute(
            f"SELECT scheme, status, count(*), count(DISTINCT pmid) FROM '{out}/fda_links.parquet' GROUP BY 1, 2 ORDER BY 1, 2").fetchall()]
        name_candidates(cfg, con, out)
        res['name_candidates'] = con.execute(f"SELECT count(*), count(DISTINCT pmid) FROM '{out}/name_candidates.parquet'").fetchone()
    else:
        res['fda_links'] = 'skipped: run fda-build first'
    trial_sql = TRIAL_SQL
    if 'ct_references' in tables:
        trial_sql += r''' UNION ALL SELECT DISTINCT r.pmid, r.nct, 'ctgov-reference', 'ctgov', r.type FROM ct_references r
                          WHERE r.pmid IN (SELECT pmid FROM articles)'''
    con.execute(f"COPY (SELECT pmid, nct, list(DISTINCT method) AS methods, list(DISTINCT reference_type) FILTER (reference_type IS NOT NULL) AS reference_types "
                f"FROM ({trial_sql}) GROUP BY 1, 2) TO '{out}/trial_links.parquet' (FORMAT parquet, COMPRESSION zstd)")
    res['trial_links'] = con.execute(f"SELECT count(*), count(DISTINCT pmid), count(DISTINCT nct) FROM '{out}/trial_links.parquet'").fetchone()
    if 'ct_interventions' in tables and 'fda_records' in tables:
        trial_fda(cfg, con, out)
        res['trial_fda_links'] = dict(con.execute(f"SELECT status, count(*) FROM '{out}/trial_fda_links.parquet' GROUP BY 1").fetchall())
    res['relevance'] = relevance(cfg)
    atomic_json(out / 'link-report.json', dict(res, built_at=now()))
    return res


def name_candidates(cfg, con, out):
    """Brand-name candidates with manufacturer co-occurrence as supporting evidence. Never asserted."""
    con.execute(f"CREATE OR REPLACE TEMP VIEW brands AS SELECT * FROM read_parquet('{cfg.fda_dir}/brands.parquet')")
    con.execute(f'''COPY (
        WITH c AS (
            SELECT n.pmid, n.alias, n.location, unnest(n.fda_keys) AS fda_iri, n.score
            FROM namecands n WHERE n.kind = 'brand'),
        aff AS (SELECT pmid, lower(string_agg(array_to_string(affiliations, ' '), ' ')) AS affs FROM authors GROUP BY 1)
        SELECT c.pmid, c.alias, c.location, c.fda_iri, r.scheme, r.number, coalesce(r.trade_name, r.device_name) AS fda_name, r.applicant,
               b.variant, b.applicants,
               coalesce(list_bool_or(list_transform(b.applicants, lambda x: x IS NOT NULL AND length(x) >= 3 AND contains(a.affs, x))), false) AS manufacturer_in_affiliation,
               'candidate' AS status, 'fda-brand-name' AS method
        FROM c JOIN fda_records r ON r.iri = c.fda_iri
        LEFT JOIN brands b ON b.alias = c.alias
        LEFT JOIN aff a ON a.pmid = c.pmid
    ) TO '{out}/name_candidates.parquet' (FORMAT parquet, COMPRESSION zstd)''')


def trial_fda(cfg, con, out):
    """Intervention text -> FDA: exact identifiers (asserted with context) and brand names (candidate)."""
    from . import identifiers
    from .detect import Detector, norm_tokens
    from .ingest import MESH_VOCAB
    det = Detector(MESH_VOCAB, cfg.fda_dir / 'dictionary.json')
    rows = []
    for nct, idx, itype, name, desc, other in con.execute(
            'SELECT nct, idx, type, name, description, other_names FROM ct_interventions').fetchall():
        text = ' '.join([name or '', desc or '', ' '.join(other or [])])
        for m in identifiers.extract(text, 'intervention'):
            if m['scheme'] in ('510k', 'pma', 'denovo', 'hde'):
                rows.append(dict(nct=nct, idx=idx, intervention_type=itype, scheme=m['scheme'], value=m['value'],
                                 supplement=m['supplement'], alias=None, context=m['context'], method='exact-identifier'))
        if det.brands is not None:
            for phrase, (hits, _) in det.brands.find(norm_tokens(' '.join([name or ''] + list(other or [])))).items():
                for key in hits[0]['keys'][:5]:   # cap: an alias is a candidate, not 20 sibling records
                    rows.append(dict(nct=nct, idx=idx, intervention_type=itype, scheme='brand', value=key, supplement=None,
                                     alias=phrase, context=False, method='fda-brand-name'))
    import pyarrow as pa
    schema = pa.schema([('nct', pa.string()), ('idx', pa.int32()), ('intervention_type', pa.string()), ('scheme', pa.string()),
                        ('value', pa.string()), ('supplement', pa.string()), ('alias', pa.string()), ('context', pa.bool_()),
                        ('method', pa.string())])
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), out / 'trial_fda_raw.parquet')
    con.execute(f'''COPY (
        SELECT t.nct, t.idx, t.intervention_type, t.scheme, t.value, t.alias, t.method,
               coalesce(r.iri, CASE WHEN t.scheme = 'brand' THEN t.value END) AS fda_iri,
               coalesce(r.trade_name, r.device_name) AS fda_name,
               CASE WHEN t.method = 'exact-identifier' AND r.iri IS NOT NULL AND (t.context OR t.scheme = 'denovo') THEN 'asserted'
                    WHEN t.method = 'exact-identifier' AND r.iri IS NULL THEN 'unresolved' ELSE 'candidate' END AS status
        FROM read_parquet('{out}/trial_fda_raw.parquet') t
        LEFT JOIN fda_records r ON (t.scheme <> 'brand' AND r.scheme = t.scheme AND r.number = t.value AND r.supplement IS NULL)
                                OR (t.scheme = 'brand' AND r.iri = t.value)
    ) TO '{out}/trial_fda_links.parquet' (FORMAT parquet, COMPRESSION zstd)''')


def relevance(cfg):
    """Final device relevance: stored evidence + asserted FDA links + device trials. Category-capped sum."""
    con = index.connect(cfg)
    out = cfg.path('derived')
    out.mkdir(parents=True, exist_ok=True)
    tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    extra = []
    if (out / 'fda_links.parquet').exists():
        extra.append(f"""SELECT pmid, 'fda-identifier' AS method, scheme || ':' || value AS key, 'regulatory_safety' AS category, 4.0 AS weight
                         FROM read_parquet('{out}/fda_links.parquet') WHERE status IN ('asserted', 'category')""")
    if (out / 'trial_links.parquet').exists() and 'ct_interventions' in tables:
        # strong only when the publication reports the device trial (NCT in the record, or a RESULT reference);
        # BACKGROUND/DERIVED references are weak (they are often unrelated citations)
        extra.append(f"""SELECT t.pmid, 'ctgov-device-trial', t.nct, 'clinical_trial_device',
                                CASE WHEN list_has(t.methods, 'pubmed-databank') OR list_has(t.methods, 'text-mention')
                                          OR list_has(t.reference_types, 'RESULT') THEN 3.0 ELSE 1.0 END
                         FROM read_parquet('{out}/trial_links.parquet') t
                         WHERE EXISTS (SELECT 1 FROM ct_interventions i WHERE i.nct = t.nct AND i.type = 'DEVICE')""")
        extra.append(f"""SELECT t.pmid, 'ctgov-fda-regulated-device', t.nct, 'clinical_trial_device', 1.0
                         FROM read_parquet('{out}/trial_links.parquet') t JOIN ct_studies s USING (nct) WHERE s.is_fda_regulated_device""")
    union = ' UNION ALL '.join(['SELECT pmid, method, key, category, weight FROM evidence WHERE weight > 0'] + extra)
    con.execute(f'''COPY (
        WITH ev AS ({union}),
        cat AS (SELECT pmid, category, least(sum(weight), {CATEGORY_CAP}) AS w FROM ev GROUP BY 1, 2),
        agg AS (SELECT pmid, round(sum(w), 3) AS score,
                       list(category ORDER BY w DESC) FILTER (WHERE w >= 1 AND category NOT LIKE 'fda%' AND category <> 'context') AS categories
                FROM cat GROUP BY 1),
        meth AS (SELECT pmid, list(DISTINCT method) AS methods FROM ev GROUP BY 1)
        SELECT a.pmid, coalesce(g.score, 0)::FLOAT AS score,
               CASE WHEN g.score >= {HIGH} THEN 'high' WHEN g.score >= {CANDIDATE} THEN 'candidate'
                    WHEN g.score > 0 THEN 'weak' ELSE 'none' END AS level,
               coalesce(g.categories, []) AS categories, coalesce(m.methods, []) AS methods
        FROM articles a LEFT JOIN agg g USING (pmid) LEFT JOIN meth m USING (pmid)
    ) TO '{out}/device_relevance.parquet' (FORMAT parquet, COMPRESSION zstd)''')
    return dict(con.execute(f"SELECT level, count(*) FROM '{out}/device_relevance.parquet' GROUP BY 1 ORDER BY 2 DESC").fetchall())
