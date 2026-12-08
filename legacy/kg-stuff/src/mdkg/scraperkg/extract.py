"""Per-record extraction: one parsed record (+ its PubTator3 document) -> a compact payload with no abstract text.

Link statuses (same policy as mdkg.link.LINK_SQL; see IMPLEMENTATION_REPORT.md §7 for measured precision):
  asserted    exact FDA identifier, present in the FDA catalog, with regulatory context nearby, or an unambiguous
              form (DEN######, P######/S###, structured field). MAUDE report numbers: exact number with MAUDE/MDR
              context that exists in the FDA graph. IVD home-use test: exact document number of an asserted FDA link.
  category    labeled FDA product code (device category, not device identity)
  candidate   identifier without context; FDA brand-name matches; FDA product-classification names (-> product code);
              CLIA analyte names; genes in biomarker context
  reference-citation  exact FDA identifier in a reference-list citation of an FDA document (cited, not studied); exported
              as pmx:FdaReferenceCitation only when reference_citations is enabled (off by default)
  unresolved  identifier pattern not resolvable in the FDA catalog / MAUDE digest, with a reason (number-not-in-catalog,
              supplement-not-in-catalog, base-record-not-in-catalog); kept for audit, never exported. A bare P###### is
              never linked to one of its supplements.
"""
import json
import re
from collections import defaultdict
from pathlib import Path

import pyarrow.parquet as pq

from .. import identifiers, pubtator
from ..detect import NgramIndex, norm_tokens
from . import invitro, pcmatch

MDR = re.compile(r'(?<![\w-])(\d{7}-\d{4}-\d{5,6}|\d{10}-\d{4}-\d{5}|MW\d{7})(?![\w-])')
MDR_CTX = re.compile(r'MAUDE|\bMDRs?\b|medical device reports?|adverse event reports?', re.I)
# pubmed-scraper's own FDA-number regex (parse.py), kept to measure agreement with the context-aware extractor
SCRAPER_FDA = re.compile(r'(?<![A-Za-z0-9])(DEN\d{6}|K\d{6}|P\d{6})(?![0-9])', re.I)
BIOMARKER_CTX = re.compile(r'\bbio-?markers?\b|\bmarkers?\b|\bdetect(?:ion|ed|ing)?\s+of\b|\b(?:serum|plasma|urinary|salivary|blood)\s+(?:levels?|concentrations?)\b'
                           r'|\bconcentrations?\s+of\b|\bquantif\w+|\bassay\b|\bimmunoassay\b|\bsensor\b', re.I)
LINK_SCHEMES = ('510k', 'pma', 'denovo', 'hde')
_RANK_BASE = ('DeNovoRecord', 'PMARecord', 'K510Record', 'HumanitarianDeviceExemption')


class Catalog:
    """FDA catalog written by mdkg.fdacatalog (records.parquet, product_codes.parquet, dictionary.json, catalog.json)."""

    def __init__(self, catalog_dir):
        d = Path(catalog_dir)
        self.dir = d
        self.identity = json.loads((d / 'catalog.json').read_text())['identity']
        self.by_number, self.by_iri = defaultdict(list), {}
        for r in pq.read_table(d / 'records.parquet', columns=['iri', 'scheme', 'number', 'supplement', 'record_class', 'device_name',
                                                               'trade_name', 'applicant', 'product_code']).to_pylist():
            self.by_number[(r['scheme'], r['number'])].append(r)
            self.by_iri[r['iri']] = r
        self.product_codes = {r['code']: r for r in pq.read_table(d / 'product_codes.parquet', columns=['code', 'canonical_iri', 'device_name', 'specialty']).to_pylist()}
        self.applicants = pcmatch.applicant_index(self.by_iri.values())
        self.iris = set(self.by_iri) | {r['canonical_iri'] for r in self.product_codes.values()}


def resolve(m, recs):
    """One FDA record for an identifier mention, or (None, method, reason). Never substitutes a supplement for a bare number:
      P######/S### -> that supplement record; if the catalog lacks the supplement, the base PMA record (method says so)
      P######      -> the base (original) record only; if the catalog has only supplements for that number -> unresolved"""
    if not recs:
        return None, 'exact-identifier', 'number-not-in-catalog'
    base = sorted((r for r in recs if not r['supplement']), key=lambda r: (r['record_class'] not in _RANK_BASE, r['iri']))
    if m['supplement']:
        exact = sorted((r for r in recs if r['supplement'] == m['supplement']), key=lambda r: (r['record_class'] != 'PMARecord', r['iri']))
        if exact:
            return exact[0], 'exact-identifier', None
        if base:
            return base[0], 'exact-identifier-base-record', 'supplement-not-in-catalog'
        return None, 'exact-identifier', 'supplement-not-in-catalog'
    if base:
        return base[0], 'exact-identifier', None
    return None, 'exact-identifier', 'base-record-not-in-catalog'


def fda_links(regids, cat):
    """Statuses: asserted / candidate (identifier in title, abstract, keywords, other IDs or DataBank), category (labeled
    product code), reference-citation (identifier in a reference-list citation of an FDA document; exported only when
    enabled), unresolved (with `reason`; never exported)."""
    seen, out = set(), []
    for m in regids:
        if m['scheme'] in LINK_SCHEMES:
            key = (m['scheme'], m['value'], m['supplement'], m['location'])
            if key in seen:
                continue
            seen.add(key)
            r, method, reason = resolve(m, cat.by_number.get((m['scheme'], m['value']), []))
            ref = identifiers.is_reference(m['location'])
            base = dict(scheme=m['scheme'], value=m['value'], supplement=m['supplement'], location=m['location'], context=m['context'], reason=reason)
            if r is None:
                out.append(dict(base, fda_iri=None, record_class=None, product_code=None, name=None, status='unresolved', confidence='none',
                                method='exact-identifier-in-reference' if ref else method))
                continue
            strong = m['context'] or m['location'] in ('databank', 'otherid')
            if ref:
                status, conf, method = 'reference-citation', 'high', method.replace('exact-identifier', 'exact-identifier-in-reference')
            else:
                status = 'asserted' if strong or m['scheme'] == 'denovo' or (m['scheme'] == 'pma' and m['supplement']) else 'candidate'
                conf = 'high' if strong else 'medium'
            out.append(dict(base, fda_iri=r['iri'], record_class=r['record_class'], product_code=r['product_code'], name=r['trade_name'] or r['device_name'],
                            status=status, confidence=conf, method=method))
        elif m['scheme'] == 'product-code' and not identifiers.is_reference(m['location']):
            pc = cat.product_codes.get(m['value'])
            key = ('product-code', m['value'], m['location'])
            if pc and key not in seen:
                seen.add(key)
                out.append(dict(scheme='product-code', value=m['value'], supplement=None, location=m['location'], context=m['context'], reason=None,
                                fda_iri=pc['canonical_iri'], record_class='ProductCode', product_code=m['value'], name=pc['device_name'],
                                status='category', confidence='high', method='labeled-product-code'))
    return out


def maude_mentions(texts, extra):
    out, seen = [], set()
    for loc, text in texts:
        for m in MDR.finditer(text or ''):
            num = m.group(1).upper()
            lo, hi = max(0, m.start() - 120), m.end() + 120
            if num in seen or not MDR_CTX.search(text[lo:hi]):
                continue
            seen.add(num)
            r = extra.maude_reports.get(num)
            out.append(dict(report_number=num, iri=r['iri'] if r else None, product_code=r['product_code'] if r else None, location=loc,
                            status='asserted' if r else 'unresolved'))
    return out


def _distinctive(tokens, generic):
    return {t for t in tokens if t not in generic and len(t) >= 3 and not t.isdigit()}


def maude_device_links(links, names, cat, extra):
    """Commercial-device links to MAUDE device resources (never derived from a shared product code alone).
    verified   the paper cites an exact FDA identifier (asserted link) whose record carries product code C, a MAUDE device's reports
               carry C, and every distinctive word of the record's trade/device name occurs in the MAUDE device label (or every
               distinctive word of the label occurs in the trade name). Distinctive = not a word of C's FDA category name, >= 3 characters,
               not a number; at least one is required, so generic labels ("CORONARY STENT") can never verify.  (confirmed graph)
    strong     an FDA brand-name alias from the paper occurs in the MAUDE label as a contiguous phrase and the label's report product codes
               include a product code of an FDA record with that brand  (candidates graph)
    rejected   brand alias in the label without product-code agreement (tables only; held-out precision 0.075)"""
    out, seen = [], set()
    for lk in links:
        if lk['status'] != 'asserted' or not lk['fda_iri']:
            continue
        rec = cat.by_iri.get(lk['fda_iri']) or {}
        code = rec.get('product_code')
        name = norm_tokens(rec.get('trade_name') or rec.get('device_name') or '')
        if not code or not name:
            continue
        generic = set(norm_tokens((cat.product_codes.get(code) or {}).get('device_name') or ''))
        trade = _distinctive(name, generic)
        if not trade:
            continue
        cands = {iri for t in trade for iri, _i in extra._first.get(t, ())}
        for iri in sorted(cands):
            label_toks = set(extra.maude_devices[iri][1])
            label_d = _distinctive(label_toks, generic)
            if code in extra.maude_device_codes.get(iri, ()) and label_d and (trade <= label_toks or label_d <= set(name)) and iri not in seen:
                seen.add(iri)
                out.append(dict(iri=iri, label=extra.maude_devices[iri][0], level='verified', fda_iri=lk['fda_iri'], via=lk['value'] + ('/' + lk['supplement'] if lk['supplement'] else ''),
                                product_code=code, signals=[f"identifier:{lk['value']}", f'product-code-agreement:{code}',
                                                            'distinctive-name-match:' + ' '.join(sorted(trade & label_toks or label_d))]))
    alias_codes = {}
    for n in names:
        c = (cat.by_iri.get(n['fda_iri']) or {}).get('product_code')
        if c:
            alias_codes.setdefault(n['alias'], set()).add(c)
    for n in names:
        for iri in extra.devices_containing(n['alias'].split()):
            if iri in seen:
                continue
            seen.add(iri)
            agree = sorted(alias_codes.get(n['alias'], set()) & set(extra.maude_device_codes.get(iri, ())))
            out.append(dict(iri=iri, label=extra.maude_devices[iri][0], level='strong' if agree else 'rejected', via=n['alias'],
                            product_code=agree[0] if agree else None,
                            signals=[f"brand-alias:{n['alias']}"] + ([f'product-code-agreement:{agree[0]}'] if agree else [])))
    return out


def pubtator_rows(pmid, doc):
    """Normalized entities, unnormalized mentions (identity kept per mention), relations, biomarker-context genes."""
    if doc is None:
        return dict(status='not_in_pubtator', entities=[], unnormalized=[], relations=[], biomarkers=[])
    rows, _ = pubtator.parse({'PubTator3': [doc]}, {int(pmid)}, None)
    ents = sorted({(r['entity_type'], i) for r in rows if r['normalized'] for i in r['entity_iris']})
    unnorm = sorted({(r['mention_id'], r['entity_type'], r['passage']) for r in rows if not r['normalized']})
    rels = []
    for rel in list(doc.get('relations') or []) + [x for p in doc.get('passages') or [] for x in p.get('relations') or []]:
        inf = rel.get('infons') or {}
        r1, r2 = inf.get('role1') or {}, inf.get('role2') or {}
        i1 = pubtator.entity_iris(r1.get('identifier'), r1.get('type'), r1.get('database'))
        i2 = pubtator.entity_iris(r2.get('identifier'), r2.get('type'), r2.get('database'))
        try:
            score = round(float(inf['score']), 4) if inf.get('score') not in (None, '') else None
        except (TypeError, ValueError):
            score = None
        if i1 and i2 and inf.get('type'):
            rels.append((inf['type'], score, r1.get('type'), i1[0], r2.get('type'), i2[0]))
    bio = set()
    for psg in doc.get('passages') or []:
        text, poff = psg.get('text') or '', psg.get('offset') or 0
        for a in psg.get('annotations') or []:
            inf = a.get('infons') or {}
            if inf.get('type') != 'Gene':
                continue
            iris = pubtator.entity_iris(inf.get('identifier'), 'Gene', inf.get('database'))
            loc = (a.get('locations') or [{}])[0]
            if not iris or loc.get('offset') is None:
                continue
            start = loc['offset'] - poff
            window = text[max(0, start - 80):start + (loc.get('length') or 0) + 80]
            if BIOMARKER_CTX.search(window):
                bio.add((iris[0], (psg.get('infons') or {}).get('type', 'unknown')))
    return dict(status='annotated', entities=[list(e) for e in ents], unnormalized=[list(u) for u in unnorm],
                relations=sorted(set(rels), key=lambda r: (r[0], r[3], r[5])), biomarkers=sorted(map(list, bio)))


def processed_pubtator_rows(pmid, ents, rels):
    """entities.csv / relations.csv rows (aggregated per paper) -> same shape as pubtator_rows (no offsets available)."""
    if ents is None and rels is None:
        return dict(status='not_in_pubtator', entities=[], unnormalized=[], relations=[], biomarkers=[])
    e_out, u_out, r_out = set(), set(), set()
    for r in ents or []:
        iris = pubtator.entity_iris(r.get('identifier'), r.get('entity_type'), r.get('database'))
        if iris:
            e_out.update((r['entity_type'], i) for i in iris)
        else:
            u_out.add((f"{pmid}-agg-{r.get('entity_type')}-{invitro.slug(r.get('name') or '')}", r.get('entity_type'),
                       'title' if str(r.get('in_title')).lower() == 'true' else 'abstract'))
    for r in rels or []:
        i1 = pubtator.entity_iris(r.get('entity1_id'), r.get('entity1_type'), None)
        i2 = pubtator.entity_iris(r.get('entity2_id'), r.get('entity2_type'), None)
        if i1 and i2 and r.get('relation_type'):
            sc = r.get('score')
            r_out.add((r['relation_type'], round(float(sc), 4) if sc not in (None, '') else None, r.get('entity1_type'), i1[0], r.get('entity2_type'), i2[0]))
    return dict(status='annotated', entities=sorted(map(list, e_out)), unnormalized=sorted(map(list, u_out)),
                relations=sorted(map(list, r_out), key=lambda r: (r[0], r[3], r[5])), biomarkers=[])


class Extractor:
    def __init__(self, detector, catalog, extra, vocab, include_authors=True):
        self.det, self.cat, self.extra = detector, catalog, extra
        self.d25 = vocab['d25']
        self.material_mesh = {k: v for k, v in vocab['materials'].items() if v}
        self.include_authors = include_authors
        self.clia = NgramIndex({k: v for k, v in extra.clia.items()}) if extra.clia else None

    def __call__(self, rec, children, abstract, pt):
        pmid = rec['pmid']
        rows, regids, cands, score, level, cats = self.det.detect(rec, children, abstract)
        texts = [('title', rec.get('title') or '')]
        if children['keywords']:
            texts.append(('keyword', ' ; '.join(k['keyword'] for k in children['keywords'])))
        if abstract:
            texts.append(('abstract', abstract))
        links = fda_links(regids, self.cat)
        ivd = []
        for lk in links:
            if lk['scheme'] in ('510k', 'pma', 'denovo') and lk['status'] in ('asserted', 'candidate'):
                for t in self.extra.ivd.get(lk['value'], []):
                    ivd.append(dict(document=lk['value'], iri=t['iri'], test_type=t['test_type'], status=lk['status'], location=lk['location']))
        affs = ' '.join(a for au in children['authors'] for a in au['affiliations']).lower()
        names, seen_n = [], set()
        for c in cands:
            if c['kind'] != 'brand':
                continue
            for key in c['fda_keys'][:5]:
                r = self.cat.by_iri.get(key)
                if r and (c['alias'], key) not in seen_n:
                    seen_n.add((c['alias'], key))
                    app = (r['applicant'] or '').lower()
                    names.append(dict(alias=c['alias'], fda_iri=key, location=c['location'], fda_name=r['trade_name'] or r['device_name'],
                                      manufacturer_in_affiliation=bool(len(app) >= 3 and app.split(',')[0] in affs)))
        raw_pc, seen_pc = [], set()
        for c in cands:
            if c['kind'] != 'product-term':
                continue
            for code in c['fda_keys'][:8]:
                pc = self.cat.product_codes.get(code)
                if pc and (c['alias'], code) not in seen_pc:
                    seen_pc.add((c['alias'], code))
                    raw_pc.append(dict(code=code, fda_iri=pc['canonical_iri'], name=pc['device_name'], matched=c['alias'], location=c['location']))
        inv = invitro.extract(texts, [h['name'] for h in children['mesh'] if h['name']], [p['name'] for p in children['pubtypes'] if p['name']],
                              {h['name'] for h in children['mesh'] if h['major'] and h['name']}, {e[0] for e in pt['entities']})
        for m in inv['materials']:
            mesh = self.material_mesh.get(m['material'])
            m['mesh_ui'] = mesh[0] if mesh else None
        ptr = pt
        mat_seen = {m['mesh_ui'] for m in inv['materials'] if m['mesh_ui']}
        for etype, iri in ptr['entities']:
            ui = iri.rsplit('/', 1)[-1]
            if etype == 'Chemical' and ui in self.d25 and ui not in mat_seen:
                mat_seen.add(ui)
                inv['materials'].append(dict(material=self.d25[ui], location='pubtator', method='pubtator-mesh-d25', mesh_ui=ui))
        confirmed_codes = {lk['value'] for lk in links if lk['status'] == 'category'} | {lk['product_code'] for lk in links
                                                                                       if lk['status'] == 'asserted' and lk['product_code']}
        brand_codes = {(self.cat.by_iri.get(n['fda_iri']) or {}).get('product_code') for n in names} - {None}
        pcands = pcmatch.classify(raw_pc, text=' '.join(t for _, t in texts), affiliations=affs,
                                  device_types=sorted({d['device_type'] for d in inv['device_types']}), endpoints=sorted({e['endpoint'] for e in inv['endpoints']}),
                                  product_codes=self.cat.product_codes, applicants=self.cat.applicants, brand_codes=brand_codes, confirmed_codes=confirmed_codes)
        maude_devices = maude_device_links(links, names, self.cat, self.extra)
        analytes = []
        if self.clia is not None and any(e['endpoint'] in ('diagnostic_accuracy', 'analytical_performance') for e in inv['endpoints']):
            seen_a = set()
            for loc, text in texts:
                for phrase, (hits, _) in self.clia.find(norm_tokens(text)).items():
                    a = hits[0]
                    if a['iri'] not in seen_a:
                        seen_a.add(a['iri'])
                        analytes.append(dict(iri=a['iri'], name=a['name'], location=loc))
        scraper_fda = sorted({m.group(1).upper() for _, t in texts if _ != 'keyword' for m in SCRAPER_FDA.finditer(t or '')})
        return dict(
            pmid=pmid,
            meta=dict(title=rec.get('title'), journal=rec.get('journal_title'), nlm_unique_id=rec.get('nlm_unique_id'), issn_linking=rec.get('issn_linking'),
                      pub_date=rec['pub_date'].isoformat() if rec.get('pub_date') else None, pub_year=rec.get('pub_year'), pub_month=rec.get('pub_month'),
                      languages=rec.get('languages') or [], pub_status=rec.get('pub_status'), citation_status=rec.get('citation_status'),
                      volume=rec.get('volume'), pages=rec.get('pages'), doi=rec.get('doi'), pmcid=rec.get('pmcid'), kind=rec.get('kind'),
                      has_abstract=bool(abstract)),
            mesh=[[h['ui'], h['major'], h['q_uis'], h['q_major']] for h in children['mesh'] if h['ui']],
            pubtypes=[p['ui'] for p in children['pubtypes'] if p['ui']],
            pubtype_names=[p['name'] for p in children['pubtypes'] if p['name']],
            keywords=[k['keyword'] for k in children['keywords']],
            grants=[[g['grant_id'], g['agency'], g['country']] for g in children['grants']],
            corrections=[[c['reftype'], c['ref_pmid']] for c in children['corrections']],
            refs=sorted({r['value'] for r in children['refs'] if r['scheme'] == 'pubmed' and r['value'].isdigit()}, key=int),
            ids=[[i['scheme'], i['value']] for i in children['ids'] if i['scheme'] in ('pii', 'mid')],
            authors=[[a['pos'], a['last'], a['fore'], a['collective'], a['orcid'], a['affiliations']] for a in children['authors']] if self.include_authors else [],
            device=dict(score=score, level=level, categories=cats,
                        evidence=sorted(([r['method'], r['key'], r['label'], r['category'], r['location'], r['weight']] for r in rows),
                                        key=lambda r: (-r[5], r[0], r[1]))),
            regids=[[m['scheme'], m['value'], m['supplement'], m['location'], m['context']] for m in regids],
            fda_links=links, ivd_links=ivd, maude=maude_mentions(texts, self.extra), name_candidates=names, analyte_candidates=analytes,
            product_code_candidates=pcands, maude_devices=maude_devices,
            invitro=inv, pubtator=ptr, scraper_fda_numbers=scraper_fda)
