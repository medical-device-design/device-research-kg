"""Layered medical-device detection with stored evidence.

Signals (method names stored in evidence rows):
  mesh-descriptor       curated device descriptor (meshvocab RULES), major topic boosted
  mesh-qualifier        /instrumentation on any heading
  lexicon               curated device phrases (lexicon.PATTERNS)
  mesh-entry-term       entry terms of strong device descriptors found in text
  fda-product-term      FDA product-classification device names found in text
  fda-brand-name        distinctive FDA trade/device names found in text (also emitted as name candidates)
  regulatory-id         510(k)/PMA/De Novo/HDE/product-code identifiers in text
  context:nonclinical   materials-science/physics context dampening lexical signals (weight 0)
The final score is recomputed in DuckDB from evidence rows (see index.SCORING_SQL), so thresholds
and weights can be tuned without re-parsing; the inline score is only used for compact retention.
"""
import json
import re
from pathlib import Path

from . import identifiers, lexicon, meshvocab

DETECTOR_VERSION = '1.2'   # 1.2: identifier case/supplement fixes, reference-list FDA identifiers (location 'reference')
LOCATION_WEIGHT = {'title': 1.5, 'keyword': 1.2, 'abstract': 1.0}
HIGH, CANDIDATE = 4.0, 2.0
CATEGORY_CAP = 6.0
_TOKEN = re.compile(r'[A-Za-z0-9]+')


def norm_token(t):
    t = t.lower()
    if len(t) > 4 and t.endswith('s') and not t.endswith(('ss', 'us', 'is')):
        t = t[:-1]
    return t


def norm_tokens(text):
    return [norm_token(t) for t in _TOKEN.findall(text or '')]


def norm_phrase(text):
    return ' '.join(norm_tokens(text))


class NgramIndex:
    """Phrase lookup keyed by first token: only lengths that start with that token are tried."""

    def __init__(self, phrases):
        self.map, self.first = {}, {}
        for phrase, payload in phrases.items():
            key = tuple(phrase.split())
            if key:
                self.map.setdefault(key, []).append(payload)
                self.first.setdefault(key[0], set()).add(len(key))
        self.first = {k: sorted(v) for k, v in self.first.items()}

    def find(self, toks):
        found = {}
        n, first, mp = len(toks), self.first, self.map
        for i, t in enumerate(toks):
            lens = first.get(t)
            if not lens:
                continue
            for L in lens:
                if i + L > n:
                    break
                key = tuple(toks[i:i + L])
                hit = mp.get(key)
                if hit:
                    found.setdefault(' '.join(key), (hit, i))
        return found


def level(score):
    return 'high' if score >= HIGH else 'candidate' if score >= CANDIDATE else 'weak' if score > 0 else 'none'


class Detector:
    def __init__(self, mesh_vocab_path, fda_dictionary_path=None):
        self.mesh = meshvocab.load(mesh_vocab_path)
        terms = {}
        for ui, v in self.mesh.items():
            for t in v['terms']:
                p = norm_phrase(t)
                if p and p not in meshvocab.GENERIC_TERMS:
                    terms.setdefault(p, (ui, v['category'], min(v['weight'], 2.5) * 0.6))
        self.mesh_terms = NgramIndex(terms)
        self.fda_terms = self.brands = None
        if fda_dictionary_path and Path(fda_dictionary_path).exists():
            d = json.loads(Path(fda_dictionary_path).read_text())
            self.fda_terms = NgramIndex({k: v for k, v in d['terms'].items()})
            self.brands = NgramIndex({k: v for k, v in d['brands'].items()})
            self.fda_catalog = d.get('catalog')

    def detect(self, rec, children, abstract):
        """Return (evidence rows, regulatory id rows, name-candidate rows, score, level, categories)."""
        ev = {}

        def add(method, key, label, category, location, weight):
            k = (method, key)
            if k not in ev or ev[k][3] < weight:
                ev[k] = (label, category, location, weight)

        # 1. MeSH descriptors and qualifiers
        mesh_hit = False
        for h in children['mesh']:
            v = self.mesh.get(h['ui'])
            if v:
                mesh_hit = mesh_hit or v['weight'] >= 1.0
                add('mesh-descriptor', h['ui'], v['name'], v['category'], 'mesh-major' if h['major'] else 'mesh',
                    v['weight'] * (1.25 if h['major'] else 1.0))
            for qui, qmaj in zip(h['q_uis'], h['q_major']):
                if qui == 'Q000295':
                    mesh_hit = True
                    cat = v['category'] if v else 'general_equipment'
                    add('mesh-qualifier', h['ui'] + '/Q000295', (h['name'] or '') + '/instrumentation', cat,
                        'mesh-major' if (qmaj or h['major']) else 'mesh', 3.0 if (qmaj or h['major']) else 2.5)
        texts = [('title', rec['title'] or '')]
        if children['keywords']:
            texts.append(('keyword', ' ; '.join(k['keyword'] for k in children['keywords'])))
        if abstract:
            texts.append(('abstract', abstract))
        full = ' '.join(t for _, t in texts)
        nonclinical = len(lexicon.NON_CLINICAL.findall(full))
        clinical = len(lexicon.CLINICAL.findall(full))
        damp = 0.25 if (nonclinical >= 2 and clinical <= 1 and not mesh_hit) else 1.0
        if damp < 1.0:
            add('context:nonclinical', 'nonclinical', f'{nonclinical} non-clinical cues', 'context', 'text', 0.0)
        regids, cands = [], []
        # one scan of the combined text per pattern; locate hits in title/keywords/abstract afterwards
        for idx in lexicon.candidates(full.lower()):
            label, cat, w, rx = lexicon.COMPILED[idx]
            if not rx.search(full):
                continue
            for loc, text in texts:
                if rx.search(text):
                    wt = w * LOCATION_WEIGHT[loc] * damp
                    if label == 'AI diagnostic' and clinical == 0:
                        wt *= 0.25
                    add('lexicon', label, label, cat, loc, wt)
                    break  # strongest location first (title > keyword > abstract)
        # combination cues: imaging technology evaluation, AI for clinical diagnosis
        labels_found = {k[1] for k in ev if k[0] == 'lexicon'}
        if ('imaging modality' in labels_found or any(v[1] == 'imaging' for v in ev.values())) and lexicon.EVAL_CUE.search(full):
            add('lexicon', 'imaging technology evaluation', 'imaging technology evaluation', 'imaging', 'text', 1.0 * damp)
        if lexicon.AI_TERM.search(full) and lexicon.DIAG_CONTEXT.search(full) and clinical:
            add('lexicon', 'AI clinical diagnosis', 'AI clinical diagnosis', 'software_ai', 'text', 2.0 * damp)
        for loc, text in texts:
            lw = LOCATION_WEIGHT[loc]
            toks = norm_tokens(text)
            for phrase, (hits, _) in self.mesh_terms.find(toks).items():
                ui, cat, w = hits[0]
                add('mesh-entry-term', ui, self.mesh[ui]['name'], cat, loc, w * lw * damp)
            if self.fda_terms is not None:
                for phrase, (hits, _) in self.fda_terms.find(toks).items():
                    h = hits[0]
                    add('fda-product-term', phrase, h['label'], 'fda:' + (h.get('panel') or 'unknown'), loc, 1.5 * lw * damp)
                    cands.append(dict(alias=phrase, kind='product-term', location=loc, case_ok=True,
                                      fda_keys=h['codes'][:20], score=1.0))
                for phrase, (hits, _) in self.brands.find(toks).items():
                    h = hits[0]
                    case_ok = _case_ok(text, h['label'], phrase)
                    if not case_ok:
                        continue
                    add('fda-brand-name', phrase, h['label'], 'fda-brand', loc, (2.0 if ' ' in phrase else 1.0) * lw * damp)
                    cands.append(dict(alias=phrase, kind='brand', location=loc, case_ok=case_ok,
                                      fda_keys=h['keys'][:20], score=h.get('score', 1.0)))
            for m in identifiers.extract(text, loc):
                regids.append(m)
        for db in children['databanks']:
            nct = identifiers.normalize_nct(db['accession']) if (db['bank'] or '').lower() == 'clinicaltrials.gov' else None
            if nct:
                regids.append(dict(scheme='nct', value=nct, supplement=None, location='databank', context=True, start=0))
        for i in children['ids']:
            if i['scheme'].startswith('otherid'):
                for m in identifiers.extract(i['value'], 'otherid'):
                    regids.append(m)
        # FDA identifiers in reference-list citations: kept (location 'reference') for the separate, disabled-by-default
        # citation relationship; they never count as device evidence and never become direct FDA links
        regids += identifiers.extract_references(children.get('ref_citations'))
        for m in regids:
            if m['scheme'] in ('510k', 'pma', 'denovo', 'hde', 'product-code') and m['context'] and not identifiers.is_reference(m['location']):
                add('regulatory-id', m['scheme'] + ':' + m['value'], m['value'], 'regulatory_safety', m['location'], 4.0)
        # dedupe regids by (scheme, value, supplement, location)
        seen, uniq = set(), []
        for m in regids:
            k = (m['scheme'], m['value'], m['supplement'], m['location'])
            if k not in seen:
                seen.add(k)
                uniq.append(m)
        rows = [dict(method=k[0], key=k[1], label=v[0], category=v[1], location=v[2], weight=round(v[3], 3)) for k, v in ev.items()]
        score, cats = score_rows(rows)
        return rows, uniq, cands, score, level(score), cats


def score_rows(rows):
    by_cat = {}
    for r in rows:
        if r['weight'] > 0:
            by_cat[r['category']] = by_cat.get(r['category'], 0.0) + r['weight']
    score = sum(min(CATEGORY_CAP, v) for v in by_cat.values())
    cats = sorted((c for c, v in by_cat.items() if v >= 1.0 and not c.startswith('fda')), key=lambda c: -by_cat[c])
    return round(score, 3), cats


def _case_ok(text, label, phrase):
    """Brand names must appear capitalized (or contain digits) in the source text."""
    if any(ch.isdigit() for ch in phrase):
        return True
    words = phrase.split()
    rx = re.compile(r'(?<![A-Za-z0-9])' + r'[^A-Za-z0-9]+'.join(re.escape(w) + r's?' for w in words) + r'(?![A-Za-z0-9])', re.I)
    for m in rx.finditer(text):
        span = m.group(0)
        if any(ch.isupper() for ch in span):
            # reject sentence-initial-only capitalization of a single common-looking word
            if len(words) == 1 and span[0].isupper() and span[1:].islower() and (m.start() == 0 or text[max(0, m.start() - 2):m.start()].strip() in ('.', '')):
                continue
            return True
    return False
