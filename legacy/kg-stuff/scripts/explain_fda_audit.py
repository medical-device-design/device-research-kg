"""scripts/explain_fda_audit.py -- read-only: explain unresolved FDA identifiers and product-code mentions from an audit report, comparing v1 and v2 extractors
on the exact source fields. Env: STAGE1 (v1 code), STAGE2 (v2 code), R (audit report dir), DATA (scraper data dir),
CAT (FDA catalog dir), TTL (FDA Turtle dir, optional). Prints only; writes nothing."""
import csv
import glob
import importlib.util
import json
import os
import re
import sys
from collections import Counter

E = os.environ
R, DATA, CAT, TTL = E['R'], E['DATA'], E['CAT'], E.get('TTL')


def mod(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


v1 = mod(f"{E['STAGE1']}/KG-stuff/src/mdkg/identifiers.py", 'ids_v1')
v2 = mod(f"{E['STAGE2']}/KG-stuff/src/mdkg/identifiers.py", 'ids_v2')
sys.path.insert(0, f"{E['STAGE2']}/KG-stuff/src")
from mdkg import xmlparse                      # noqa: E402
from mdkg.scraperkg import source              # noqa: E402

rep = json.load(open(f'{R}/fda_identifier_audit.json'))
print('== release', rep.get('release'), '| records scanned', rep['records_scanned'], '| runs', rep['runs'])
print('== pipeline fda_links statuses', rep['pipeline_fda_link_statuses'])
print('== unresolved reasons', rep.get('unresolved_reasons'))
print('== exported', rep['exported'])
print('== product-code mentions (audit)', rep['product_code_mentions'])
for k, v in rep['funnel'].items():
    print('   funnel', k, v)

occ = list(csv.DictReader(open(f'{R}/fda_identifier_occurrences.csv')))
pcs = list(csv.DictReader(open(f'{R}/product_code_mentions.csv')))
unres = [r for r in occ if 'unresolved' in r['pipeline_status']]
print(f'\n== {len(unres)} unresolved occurrence(s) in the existing build')
for r in unres:
    print('  ', {k: r.get(k) for k in ('pmid', 'field', 'scheme', 'number', 'supplement', 'raw', 'context', 'in_catalog', 'in_fda_ttl', 'unresolved_reason')})
    print('   snippet:', r['snippet'])
print(f'\n== {len(pcs)} product-code mention(s) found by the broad scan')
for r in pcs:
    print('  ', {k: r.get(k) for k in ('pmid', 'field', 'code', 'raw', 'label_lowercase', 'in_catalog', 'exported_category')})
    print('   snippet:', r['snippet'])

# reference-list occurrences: duplicates and per-paper uniqueness (occurrences are NOT device associations)
refs = [r for r in occ if r['field'] == 'reference' and r['scheme'] in ('510k', 'pma', 'denovo', 'hde')]
uniq = {(r['pmid'], r['number'], r['supplement']) for r in refs}
ctx = {(r['pmid'], r['number'], r['supplement']) for r in refs if r['context'] == 'True'}
print(f"\n== reference lists: {len(refs)} occurrences, {len(uniq)} unique (paper, identifier), {len(ctx)} with FDA context in the citation, "
      f"{len({k for k in ctx if any(r['in_catalog'] == 'True' for r in refs if (r['pmid'], r['number'], r['supplement']) == k)})} of those in the catalog, "
      f"{len({r['pmid'] for r in refs})} papers")
print('   most repeated:', Counter((r['pmid'], r['number']) for r in refs).most_common(5))

# re-run v1 and v2 extractors on the exact fields the pipeline scans, for the PMIDs above
want = {r['pmid'] for r in unres} | {r['pmid'] for r in pcs}
if want:
    print(f'\n== v1 vs v2 extraction on the source fields of {len(want)} paper(s)')
    seen = set()
    for run in sorted(source.current_runs(DATA, E.get('TOPIC', 'in_vitro')), key=lambda p: p.name, reverse=True):
        for path in sorted(run.glob('efetch-*.xml')):
            for kind, e in xmlparse.iter_records(str(path)):
                if kind != 'upsert':
                    continue
                pm = (e.findtext('.//PMID') or '').strip()
                if pm not in want or pm in seen:
                    continue
                seen.add(pm)
                rec, ch, abstract = xmlparse.parse_article(e)
                fields = [('title', rec['title'] or ''), ('keyword', ' ; '.join(k['keyword'] for k in ch['keywords'])), ('abstract', abstract)]
                fields += [('otherid', i['value']) for i in ch['ids'] if i['scheme'].startswith('otherid')]
                for name, m_ in (('v1', v1), ('v2', v2)):
                    hits = [(x['scheme'], x['value'], x['supplement'], x['location'], x['context']) for f, t in fields for x in m_.extract(t, f)
                            if x['scheme'] in ('pma', 'hde', '510k', 'denovo', 'product-code')]
                    if name == 'v2':
                        hits += [(x['scheme'], x['value'], x['supplement'], x['location'], x['context'])
                                 for x in v2.extract_references(ch.get('ref_citations'))]
                    print(f'   PMID {pm} {name}:', hits or 'nothing in scanned fields')

# catalog / Turtle check for the unresolved numbers
if unres:
    import pyarrow.parquet as pq
    recs = pq.read_table(f'{CAT}/records.parquet', columns=['scheme', 'number', 'supplement', 'iri']).to_pylist()
    for r in unres:
        hit = [x for x in recs if x['number'] == r['number']]
        print(f"\n== catalog records for {r['number']}: {len(hit)}", hit[:5])
        if TTL:
            for f in sorted(glob.glob(f'{TTL}/*.ttl')):
                with open(f, encoding='utf-8', errors='replace') as fh:
                    n = sum(1 for line in fh if f'"{r["number"]}"' in line)
                if n:
                    print(f'   {os.path.basename(f)}: {n} literal(s) "{r["number"]}"')
