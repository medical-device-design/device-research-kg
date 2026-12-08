"""Read-only audit of FDA identifier coverage: source records -> extractor -> FDA catalog -> exported KG links.

For every record in the scraper dataset the graph was built from (same run selection as mdkg.scraperkg: newest finished
full/update chain, newest copy of a PMID wins) it compares four layers:

  1. source       an INDEPENDENT, deliberately broad scan of the raw efetch XML (own lxml field extraction and own
                  case-insensitive regexes; does not use mdkg.identifiers or mdkg.xmlparse)
  2. extractor    the identifiers our pipeline stored in its per-record payload cache (state/scraperkg.sqlite: regids,
                  fda_links with status asserted/candidate/unresolved)
  3. catalog      whether each source identifier exists in the FDA catalog (records.parquet), and - with --fda-ttl - in
                  the KG-Pipelines Turtle files themselves (catalog coverage gaps)
  4. exported     pmx:FdaIdentifierLink / pmx:ProductCodeMention nodes in the active release, FdaIdentifierCandidate nodes
                  in the candidate graphs, and (pmx 2.0.0, only if enabled) pmx:FdaReferenceCitation nodes

Works on releases built by graph builder 0.2.x (pmx 1.2) and 0.3.x (pmx 2.0.0); the release version is reported. Identifiers
in reference lists are reported separately from identifiers stated in the paper (title/abstract/keywords/other IDs).

Also counts product-code category links, device-name candidates and FDA regulatory wording without any identifier.
Nothing is modified: the sqlite cache is opened read-only and output goes only to --out. Snippets (+-70 characters
around each source identifier) are written to the local report only, never to the graph.

usage:
  python scripts/audit_fda_identifiers.py --scraper-data DATA --topic in_vitro --graph-out OUT_DIR/graph \
      --catalog FDA_CATALOG [--fda-ttl DIGEST_TTL] --out REPORT_DIR [--limit N]
  (OUT_DIR/graph is the scraperkg out_dir: it holds state/scraperkg.sqlite and rdf/current)
"""
import argparse
import csv
import gzip
import json
import re
import sqlite3
import sys
import zlib
from collections import Counter, defaultdict
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from mdkg.scraperkg import source  # noqa: E402  (run selection only, so the audit reads exactly the dataset the build used)

SEP = r'\s*[-‐-―]?\s*'
BROAD = [  # scheme, regex (case-insensitive, tolerant of spaces/hyphens/dashes); group 1 = digits, group 2 = supplement digits
    ('510k', re.compile(r'(?<![A-Za-z0-9])K' + SEP + r'(\d{6})(?!\d)', re.I)),
    ('denovo', re.compile(r'(?<![A-Za-z0-9])DEN' + SEP + r'(\d{6})(?!\d)', re.I)),
    ('pma', re.compile(r'(?<![A-Za-z0-9])P' + SEP + r'(\d{6})(?:\s*[/,]?' + SEP + r'S' + SEP + r'(\d{3,4}))?(?!\d)', re.I)),
    ('hde', re.compile(r'(?<![A-Za-z0-9])H' + SEP + r'(\d{6})(?:\s*[/,]?' + SEP + r'S' + SEP + r'(\d{3,4}))?(?!\d)', re.I)),
    ('pma-n', re.compile(r'(?<![A-Za-z0-9])N' + SEP + r'(\d{5})(?!\d)', re.I)),
    # FDA numbers the pipeline does not link (reported only)
    ('other:BK(CBER 510k)', re.compile(r'(?<![A-Za-z0-9])BK' + SEP + r'(\d{6})(?!\d)', re.I)),
    ('other:EUA', re.compile(r'(?<![A-Za-z0-9])EUA' + SEP + r'(\d{6})(?!\d)', re.I)),
    ('other:IDE G-number', re.compile(r'(?<![A-Za-z0-9])G' + SEP + r'(\d{6})(?!\d)', re.I)),
    ('other:Q-Sub', re.compile(r'(?<![A-Za-z0-9])Q' + SEP + r'(\d{6})(?!\d)', re.I)),
]
PRODUCT_CODE = re.compile(r'product\s*codes?\s*(?:\(s\))?\s*[:=(#]?\s*([A-Z]{3})(?![A-Za-z])', re.I)
REG_WORDS = re.compile(r'510\s*\(\s*k\s*\)|premarket notification|pre-?market approval|\bPMA\b|\bde novo\b|\bHDE\b|humanitarian device'
                       r'|FDA[- ](?:cleared|approved|clearance|approval)|cleared by the (?:US |U\.S\. )?FDA|approved by the (?:US |U\.S\. )?FDA', re.I)
CTX = re.compile(r'510\s*\(?\s*k\s*\)?|premarket|pre-market|\bPMA\b|\bFDA\b|clearance|cleared|approval|supplement|de\s*novo|\bHDE\b|humanitarian', re.I)
PREFIX = {'510k': 'K', 'denovo': 'DEN', 'pma': 'P', 'hde': 'H', 'pma-n': 'N'}
LINKED = ('510k', 'pma', 'denovo', 'hde')
FIELDS_SCANNED_BY_PIPELINE = ('title', 'abstract', 'keyword', 'otherid')     # direct identifier links
REFERENCE_FIELD = 'reference'                                                 # separate citation relationship (pmx 2.0.0)


def text(e):
    return ' '.join(' '.join(e.itertext()).split()) if e is not None else ''


def fields(art):
    """Independent field extraction from one PubmedArticle/PubmedBookArticle element."""
    mc = art.find('MedlineCitation')
    out = defaultdict(list)
    if mc is None:
        bd = art.find('BookDocument')
        if bd is not None:
            out['title'] += [text(x) for x in bd.iter('ArticleTitle', 'BookTitle')]
            out['abstract'] += [text(x) for x in bd.iter('Abstract')]
        return (bd.findtext('PMID') if bd is not None else None), out
    a = mc.find('Article')
    if a is not None:
        out['title'] += [text(x) for x in a.iter('ArticleTitle', 'VernacularTitle')]
        out['abstract'] += [text(x) for x in a.iter('Abstract')]
        out['grant'] += [text(x) for x in a.iter('GrantID')]
        out['databank'] += [text(x) for x in a.iter('AccessionNumber')]
    out['abstract'] += [text(x) for x in mc.iter('OtherAbstract')]
    out['keyword'] += [text(x) for x in mc.iter('Keyword')]
    out['otherid'] += [text(x) for x in mc.iter('OtherID')]
    out['mesh/supplementary'] += [text(x) for x in mc.iter('NameOfSubstance', 'SupplMeshName')]
    out['reference'] += [text(x) for x in art.iter('Citation')]
    return mc.findtext('PMID'), out


def scan(pmid, flds):
    hits, regwords, pcs = [], set(), []
    for fld, values in flds.items():
        for v in values:
            if not v:
                continue
            if fld in FIELDS_SCANNED_BY_PIPELINE and REG_WORDS.search(v):
                regwords.add(fld)
            for scheme, rx in BROAD:
                for m in rx.finditer(v):
                    lo, hi = max(0, m.start() - 70), min(len(v), m.end() + 70)
                    ctx = bool(CTX.search(v, max(0, m.start() - 80), min(len(v), m.end() + 80)))
                    if scheme == 'pma-n' and not ctx:
                        continue
                    num = (PREFIX.get(scheme, '') + m.group(1)) if scheme in PREFIX else m.group(0).upper().replace(' ', '')
                    sup = ('S' + m.group(2).zfill(3)) if m.lastindex and m.lastindex >= 2 and m.group(2) else None
                    hits.append(dict(pmid=pmid, field=fld, scheme='pma' if scheme == 'pma-n' else scheme, number=num, supplement=sup,
                                     raw=m.group(0), context=ctx, case_exact=m.group(0)[:1].isupper(), snippet=v[lo:hi]))
            for m in PRODUCT_CODE.finditer(v):
                pcs.append(dict(pmid=pmid, field=fld, code=m.group(1).upper(), raw=m.group(0), label_lowercase=m.group(0)[:1].islower(),
                                snippet=v[max(0, m.start() - 70):m.end() + 70]))
    return hits, regwords, pcs


def ttl_numbers(ttl_dir):
    """Identifier literals present in the KG-Pipelines Turtle files (independent of the catalog)."""
    pat = re.compile(r'ex:(k510Number|pmaNumber|deNovoNumber|hdeNumber)\s+"([^"]+)"')
    sup = re.compile(r'<http://medicaldevice\.com/ontology/(pma|hde)/([a-z]\d{5,6})/supplement/(s\d{3,4})>')
    nums, sups = defaultdict(set), set()
    for f in ('k510.ttl', 'pma.ttl', 'de_novo.ttl', 'hde.ttl', 'pma_design_changes.ttl'):
        p = Path(ttl_dir) / f
        if not p.exists():
            continue
        with open(p, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                m = pat.search(line)
                if m:
                    scheme = {'k510Number': '510k', 'pmaNumber': 'pma', 'deNovoNumber': 'denovo', 'hdeNumber': 'hde'}[m.group(1)]
                    nums[scheme].add(re.sub(r'\s|&nbsp;', '', m.group(2)).upper())
                s = sup.match(line)
                if s:
                    sups.add((s.group(1), s.group(2).upper(), s.group(3).upper()))
    return nums, sups


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--scraper-data', required=True)
    ap.add_argument('--topic', default='in_vitro')
    ap.add_argument('--graph-out', required=True, help='scraperkg out_dir (state/scraperkg.sqlite, rdf/current)')
    ap.add_argument('--catalog', required=True)
    ap.add_argument('--fda-ttl')
    ap.add_argument('--out', required=True)
    ap.add_argument('--limit', type=int)
    a = ap.parse_args()
    import pyarrow.parquet as pq
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    graph = Path(a.graph_out)

    # catalog
    cat = defaultdict(list)
    for r in pq.read_table(Path(a.catalog) / 'records.parquet', columns=['iri', 'scheme', 'number', 'supplement', 'record_class',
                                                                        'trade_name', 'device_name']).to_pylist():
        cat[(r['scheme'], r['number'])].append(r)
    pcodes = {r['code'] for r in pq.read_table(Path(a.catalog) / 'product_codes.parquet', columns=['code']).to_pylist()}
    ttl, ttl_sups = ttl_numbers(a.fda_ttl) if a.fda_ttl else ({}, set())

    # 1. source scan (same run selection as the build)
    runs = source.current_runs(a.scraper_data, a.topic)
    seen, n_rec, all_hits, all_pcs, regword_pmids = set(), 0, [], [], set()
    for run in sorted(runs, key=lambda p: p.name, reverse=True):
        for path in sorted(run.glob('efetch-*.xml')):
            for _, e in etree.iterparse(str(path), events=('end',), tag=('PubmedArticle', 'PubmedBookArticle'), huge_tree=True,
                                        resolve_entities=False, no_network=True):
                pmid, flds = fields(e)
                e.clear()
                if not pmid or pmid in seen:
                    continue
                seen.add(pmid)
                n_rec += 1
                hits, rw, pcs = scan(pmid, flds)
                all_hits += hits
                all_pcs += pcs
                if rw:
                    regword_pmids.add(pmid)
                if a.limit and n_rec >= a.limit:
                    break
            if a.limit and n_rec >= a.limit:
                break

    # 2. extractor payloads (read-only)
    db = sqlite3.connect(f'file:{graph / "state" / "scraperkg.sqlite"}?mode=ro', uri=True)
    ours = {}
    name_cands = pc_cands = 0
    for pmid, blob in db.execute('SELECT pmid, payload FROM records WHERE removed=0'):
        if str(pmid) not in seen:
            continue
        p = json.loads(zlib.decompress(blob))
        ours[str(pmid)] = p
        name_cands += len(p.get('name_candidates', []))
        pc_cands += len([c for c in p.get('product_code_candidates', []) if c.get('level') in ('strong', 'weak')])

    # 4. exported links in the active release
    exported, exp_pc, exp_cand, exp_ref = {}, set(), set(), set()
    node_pub, node_id, node_type, node_iri = {}, {}, {}, {}
    rel = graph / 'rdf' / 'current'
    pat = re.compile(r'^<([^>]+)> <([^>]+)> (.*) \.$')
    PMX = 'http://medicaldevice.com/ontology/pubmed/'
    for f in sorted(rel.glob('publications-*.nt.gz')) + sorted(rel.glob('candidates-*.nt.gz')):
        with gzip.open(f, 'rt', encoding='utf-8') as fh:
            for line in fh:
                if '/fdalink/' not in line and '/fdacandidate/' not in line and '/refcitation/' not in line:
                    continue
                m = pat.match(line.strip())
                if not m:
                    continue
                s, p, o = m.groups()
                if p == PMX + 'publication':
                    node_pub[s] = o.strip('<>').rstrip('/').rsplit('/', 1)[-1]
                elif p == PMX + 'matchedIdentifier':
                    node_id[s] = json.loads(o.split('^^')[0]) if o.startswith('"') else o
                elif p.endswith('#type'):
                    node_type[s] = o.strip('<>').rsplit('/', 1)[-1]
                elif p in (PMX + 'fdaRecord', PMX + 'candidateFdaRecord'):
                    node_iri[s] = o.strip('<>')
    for s, t in node_type.items():
        key = (node_pub.get(s), node_id.get(s))
        if t == 'FdaIdentifierLink':
            exported[key] = node_iri.get(s)
        elif t == 'ProductCodeMention':
            exp_pc.add(key)
        elif t == 'FdaIdentifierCandidate':
            exp_cand.add(key)
        elif t == 'FdaReferenceCitation':
            exp_ref.add(key)

    # compare per source identifier occurrence
    rows, funnel = [], defaultdict(Counter)
    for h in all_hits:
        sch, num, sup = h['scheme'], h['number'], h['supplement']
        p = ours.get(h['pmid'], {})
        regids = {(r[0], r[1], r[2]) for r in p.get('regids', [])}
        is_ref = h['field'] == REFERENCE_FIELD
        links = [lk for lk in p.get('fda_links', []) if lk['scheme'] == sch and lk['value'] == num
                 and str(lk.get('location', '')).startswith('reference') == is_ref]
        recs = cat.get((sch, num), []) if sch in LINKED else []
        sup_in_cat = any(r['supplement'] == sup for r in recs) if sup else None
        base_in_cat = any(r['supplement'] is None for r in recs)
        in_ttl = (num in ttl.get(sch, set())) if ttl and sch in LINKED else None
        ident = num + ('/' + sup if sup else '')
        exp = (h['pmid'], ident) in exported or (h['pmid'], num) in exported
        row = dict(h, detected=any(r[0] == sch and r[1] == num for r in regids), detected_supplement=any(r[0] == sch and r[1] == num and r[2] == sup for r in regids) if sup else None,
                   pipeline_status='|'.join(sorted({lk['status'] for lk in links})) or ('not-in-payload' if any(r[0] == sch and r[1] == num for r in regids) else ''),
                   in_catalog=bool(recs), base_in_catalog=base_in_cat, supplement_in_catalog=sup_in_cat, in_fda_ttl=in_ttl,
                   catalog_iris=';'.join(sorted({r['iri'] for r in recs}))[:300], exported_link=exp,
                   exported_candidate=(h['pmid'], ident) in exp_cand or (h['pmid'], num) in exp_cand,
                   unresolved_reason='|'.join(sorted({str(lk.get('reason')) for lk in links if lk['status'] == 'unresolved'})),
                   exported_reference_citation=(h['pmid'], ident) in exp_ref or (h['pmid'], num) in exp_ref)
        rows.append(row)
        f = funnel[sch]
        f['source occurrences'] += 1
        f['in fields the pipeline scans'] += h['field'] in FIELDS_SCANNED_BY_PIPELINE
        if is_ref and sch in LINKED:
            r = funnel[sch + ' (reference lists)']
            r['occurrences'] += 1
            r['FDA context in citation'] += h['context']
            r['in FDA catalog'] += row['in_catalog']
            r['extracted as reference-citation (pmx 2.0.0)'] += 'reference-citation' in row['pipeline_status']
            r['exported as FdaReferenceCitation (only if enabled)'] += row['exported_reference_citation']
        if h['field'] in FIELDS_SCANNED_BY_PIPELINE:
            f['detected by extractor'] += row['detected']
            f['in FDA catalog'] += row['in_catalog']
            f['exported as asserted link'] += exp
            f['exported as candidate'] += row['exported_candidate']
            if sch in LINKED and not row['in_catalog'] and in_ttl:
                f['in FDA TTL but NOT in catalog'] += 1
    keys = list(rows[0]) if rows else ['pmid']
    with open(out / 'fda_identifier_occurrences.csv', 'w', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    with open(out / 'product_code_mentions.csv', 'w', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=['pmid', 'field', 'code', 'raw', 'label_lowercase', 'snippet', 'in_catalog', 'exported_category'])
        w.writeheader()
        for pc in all_pcs:
            w.writerow(dict(pc, in_catalog=pc['code'] in pcodes, exported_category=(pc['pmid'], pc['code']) in exp_pc))

    # payload links whose identifier the broad scan did NOT see (extractor false positives / fields not scanned here)
    src_keys = {(h['pmid'], h['scheme'], h['number']) for h in all_hits}
    extra_ours = [dict(pmid=pm, scheme=lk['scheme'], value=lk['value'], supplement=lk['supplement'], status=lk['status'], location=lk['location'])
                  for pm, p in ours.items() for lk in p.get('fda_links', []) if lk['scheme'] in LINKED and (pm, lk['scheme'], lk['value']) not in src_keys]
    status_counts = Counter((lk['scheme'], lk['status']) for p in ours.values() for lk in p.get('fda_links', []))
    reasons = Counter(f"{lk['scheme']}/{lk.get('reason') or 'no reason recorded (pre-2.5 build)'}" for p in ours.values()
                      for lk in p.get('fda_links', []) if lk['status'] == 'unresolved')
    manifest = json.loads((rel / 'manifest.json').read_text()) if (rel / 'manifest.json').exists() else {}
    exported_list = [dict(pmid=k[0], identifier=k[1], fda_record=v) for k, v in sorted(exported.items(), key=lambda kv: str(kv[0]))]
    for e in exported_list:   # evidence for each exported link
        e['source_evidence'] = [dict(field=r['field'], raw=r['raw'], context=r['context'], snippet=r['snippet']) for r in rows
                                if r['pmid'] == e['pmid'] and r['number'] in (e['identifier'] or '')][:3]
    coverage = {}
    if ttl:
        for sch in LINKED:
            cat_nums = {n for (s, n) in cat if s == sch}
            coverage[sch] = dict(ttl_numbers=len(ttl.get(sch, ())), catalog_numbers=len(cat_nums), ttl_not_in_catalog=len(ttl.get(sch, set()) - cat_nums),
                                 catalog_not_in_ttl=len(cat_nums - ttl.get(sch, set())))
        cat_sups = {(s, n, r['supplement']) for (s, n), rs in cat.items() for r in rs if r['supplement']}
        coverage['supplements'] = dict(ttl=len(ttl_sups), catalog=len(cat_sups),
                                       ttl_not_in_catalog=len({(s, n, x) for s, n, x in ttl_sups} - cat_sups))
        coverage['pma_numbers_without_base_record_in_catalog'] = sum(1 for (s, n), rs in cat.items() if s == 'pma' and not any(r['supplement'] is None for r in rs))
    rep = dict(records_scanned=n_rec, runs=[r.name for r in runs], payloads_matched=len(ours),
               release=dict(build=manifest.get('build'), code_version=manifest.get('code_version'), extractor_version=manifest.get('extractor_version')),
               unresolved_reasons=dict(reasons),
               funnel={k: dict(v) for k, v in funnel.items()},
               pipeline_fda_link_statuses={f'{k[0]}/{k[1]}': v for k, v in sorted(status_counts.items())},
               exported=dict(asserted_identifier_links=len(exported), product_code_category_links=len(exp_pc), identifier_candidates=len(exp_cand),
                             reference_citations=len(exp_ref),
                             name_candidates_in_payloads=name_cands, product_code_candidates_strong_weak=pc_cands),
               exported_links=exported_list,
               product_code_mentions=dict(source=len(all_pcs), label_starts_uppercase=sum(1 for p in all_pcs if not p['label_lowercase']),
                                          code_in_catalog=sum(1 for p in all_pcs if p['code'] in pcodes),
                                          exported_category=sum(1 for p in all_pcs if (p['pmid'], p['code']) in exp_pc)),
               records_with_fda_regulatory_wording=len(regword_pmids),
               records_with_regulatory_wording_but_no_identifier=len(regword_pmids - {h['pmid'] for h in all_hits if h['scheme'] in LINKED}),
               extractor_links_not_seen_by_broad_scan=extra_ours[:50], fda_catalog_coverage=coverage,
               missed=[r for r in rows if r['field'] in FIELDS_SCANNED_BY_PIPELINE and r['scheme'] in LINKED and not r['exported_link']][:200])
    (out / 'fda_identifier_audit.json').write_text(json.dumps(rep, indent=1, default=str))
    short = {k: v for k, v in rep.items() if k not in ('missed', 'extractor_links_not_seen_by_broad_scan')}
    print(json.dumps(short, indent=1, default=str)[:6000])
    print(f"\nmissed occurrences (scanned fields, linkable scheme, not exported): {len(rep['missed'])}; details in {out}")


if __name__ == '__main__':
    main()
