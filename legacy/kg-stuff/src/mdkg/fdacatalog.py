"""Read-only FDA MDKG catalog: identifier/name projection of the FDA Turtle files.

Outputs (under <data_dir>/fda/):
  records.parquet        one row per FDA submission/record resource (510k, PMA + supplements, De Novo, HDE)
  product_codes.parquet  one row per 3-letter product code with ONE canonical IRI and alternates
  dictionary.json        normalized product-term and brand-name dictionaries for detection/candidates
  catalog.json           manifest (input hashes, counts, identity)
The FDA files are only read. IRIs are copied from the FDA data, never re-minted.
"""
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pyoxigraph as ox

from .detect import norm_phrase, norm_tokens
from .identifiers import normalize_fda_literal
from .util import atomic_json, log, now

EX = 'http://medicaldevice.com/ontology/'
RDF_TYPE = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type'
RDFS_LABEL = 'http://www.w3.org/2000/01/rdf-schema#label'
FIELDS = ['k510Number', 'pmaNumber', 'supplementNumber', 'deNovoNumber', 'hdeNumber', 'productCode', 'deviceName',
          'tradeName', 'genericName', 'applicant', 'decisionDate', 'advisoryCommittee', 'medicalSpecialty',
          'medicalSpecialtyDescription', 'deviceClass', 'implantFlag', 'lifeSustainSupportFlag', 'regulationNumber',
          'sourceDataset', 'reviewPanel', 'manufacturerName']
PRED = {EX + f: f for f in FIELDS}
RECORD_CLASSES = {'K510Record': '510k', 'PMARecord': 'pma', 'DeNovoRecord': 'denovo', 'HumanitarianDeviceExemption': 'hde',
                  'HDERecord': 'hde', 'PMAChangeMemo': 'pma'}   # mdkg-legacy; other schemas: mdkg.fdaprofile
STOP = set('a an the and or of for with in on to by at from as is are be this that'.split())
GENERIC_BRAND_TOKENS = set('system systems device devices kit kits set sets unit units instrument instruments monitor monitors '
                           'catheter catheters stent stents assay assays test tests reagent reagents control controls '
                           'implant implants pump pumps sensor sensors software accessories accessory model models series '
                           'plus pro ii iii iv xl xt mini max ultra one new advanced'.split())


def _sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def scan(files, profile=None):
    """Stream triples; keep only identifier/name/type literals for typed FDA records (predicates/classes of `profile`)."""
    from . import fdaprofile
    profile = profile or fdaprofile.LEGACY
    ns, pred = profile.ns, {profile.pred(f): f for f in FIELDS}
    subj = defaultdict(dict)
    types = defaultdict(set)
    for path in files:
        log.info('FDA catalog: reading %s', path.name)
        with open(path, 'rb') as f:
            for t in ox.parse(f, format=ox.RdfFormat.TURTLE):
                s = t.subject
                if not isinstance(s, ox.NamedNode):
                    continue
                p = t.predicate.value
                if p == RDF_TYPE and t.object.value.startswith(ns):
                    types[s.value].add(t.object.value[len(ns):])
                elif p in pred and isinstance(t.object, ox.Literal):
                    d = subj[s.value]
                    d.setdefault(pred[p], t.object.value)
                    d.setdefault('_file', path.name)
    return subj, types


def build(cfg, background=None):
    from . import fdaprofile
    profile = fdaprofile.get(getattr(cfg, 'fda_profile', None))
    files = fdaprofile.catalog_files(cfg)
    if not files:
        raise FileNotFoundError(f'no FDA TTL files found ({getattr(cfg, "fda_manifest", None) or cfg.fda_ttl_dir}, profile {profile.name})')
    out = Path(cfg.fda_dir)
    out.mkdir(parents=True, exist_ok=True)
    subj, types = scan(files, profile)
    record_classes = profile.record_classes
    records, pc_iris, pc_info = [], defaultdict(set), {}
    for iri, cls in types.items():
        d = subj.get(iri, {})
        if any(c in cls for c in profile.product_code_classes):
            code = normalize_fda_literal('product-code', d.get('productCode')) or normalize_fda_literal('product-code', iri.rsplit('/', 1)[-1])
            if code:
                pc_iris[code].add(iri)
                if 'ProductClassificationRecord' in cls:
                    pc_info[code] = d
        scheme = next((record_classes[c] for c in sorted(cls) if c in record_classes), None)
        if not scheme:
            continue
        number = None
        if scheme == '510k':
            raw = d.get('k510Number')
            number = normalize_fda_literal('510k', raw) or normalize_fda_literal('denovo', raw)
            if number and number.startswith('DEN'):
                scheme = 'denovo'
        elif scheme == 'pma':
            number = normalize_fda_literal('pma', d.get('pmaNumber'))
        elif scheme == 'denovo':
            number = normalize_fda_literal('denovo', d.get('deNovoNumber'))
        elif scheme == 'hde':
            number = normalize_fda_literal('hde', d.get('hdeNumber'))
        if not number:
            continue
        records.append(dict(iri=iri, scheme=scheme, number=number,
                            supplement=normalize_fda_literal('supplement', d.get('supplementNumber')),
                            record_class=sorted(cls & set(record_classes))[0], source_file=d.get('_file'),
                            device_name=d.get('deviceName'), trade_name=d.get('tradeName'), generic_name=d.get('genericName'),
                            applicant=d.get('applicant'), product_code=normalize_fda_literal('product-code', d.get('productCode')),
                            decision_date=d.get('decisionDate'), committee=d.get('advisoryCommittee')))
    # Canonical product-code IRI: the hyphenated form used by k510/pma/tplc/recalls, else the first sorted.
    pcs = []
    for code, iris in pc_iris.items():
        clean = sorted(i for i in iris if '&' not in i and 'andnbsp' not in i)
        hyph = [i for i in clean if '/product-code/' in i]
        canonical = (hyph or clean or sorted(iris))[0]
        info = pc_info.get(code, {})
        pcs.append(dict(code=code, canonical_iri=canonical, alternate_iris=sorted(iris - {canonical}),
                        device_name=info.get('deviceName'), specialty=info.get('medicalSpecialty') or info.get('reviewPanel'),
                        specialty_desc=info.get('medicalSpecialtyDescription'), device_class=info.get('deviceClass'),
                        implant=info.get('implantFlag'), life_sustain=info.get('lifeSustainSupportFlag'),
                        regulation=info.get('regulationNumber')))
    pq.write_table(pa.Table.from_pylist(records), out / 'records.parquet', compression='zstd')
    pq.write_table(pa.Table.from_pylist(pcs), out / 'product_codes.parquet', compression='zstd')
    dictionary = build_dictionary(records, pcs, background)
    ids = [[f.name, _sha(f)] for f in files]
    identity = hashlib.sha256(json.dumps(ids if profile is fdaprofile.LEGACY else [profile.name] + ids).encode()).hexdigest()[:16]
    dictionary['catalog'] = identity + '-' + _dict_hash(dictionary)
    (out / 'dictionary.json').write_text(json.dumps(dictionary, sort_keys=True))
    write_brand_table(out, dictionary)
    manifest = dict(identity=identity, built_at=now(), profile=profile.name, namespace=profile.ns, id_prefixes=list(profile.id_prefixes),
                    inputs=[dict(name=f.name, path=str(f), bytes=f.stat().st_size) for f in files],
                    records=len(records), by_scheme=_count(records, 'scheme'), product_codes=len(pcs),
                    product_terms=len(dictionary['terms']), brands=len(dictionary['brands']),
                    background=dictionary.get('background'))
    atomic_json(out / 'catalog.json', manifest)
    return manifest


def _count(rows, key):
    c = defaultdict(int)
    for r in rows:
        c[r[key]] += 1
    return dict(c)


def product_term_variants(name):
    """'Stent, Coronary' -> 'coronary stent'; 'Catheter, Intravascular, Therapeutic' -> 'intravascular catheter'."""
    parts = [p.strip() for p in re.split(r',', name or '') if p.strip()]
    if not parts:
        return set()
    out = {norm_phrase(' '.join(parts))} if len(parts) == 1 else set()
    if len(parts) >= 2:
        out.add(norm_phrase(parts[1] + ' ' + parts[0]))
        out.add(norm_phrase(' '.join(reversed(parts))))
    return {v for v in out if len(v.split()) >= 2}


def _english_words():
    for path in ('/usr/share/dict/words', '/usr/share/dict/web2'):
        if Path(path).exists():
            return {w.strip().lower() for w in Path(path).read_text(errors='ignore').split()}
    return set()


def _mesh_terms():
    from .config import RESOURCES
    from .meshvocab import load_term_index
    path = RESOURCES / 'vocab' / 'mesh-terms-2026.json.gz'
    return load_term_index(path) if path.exists() else {}


def build_dictionary(records, pcs, background=None, max_term_df=0.002, max_brand_df=0.0002, rare_token_df=0.0002):
    """Three-way split of FDA names:
    terms    product-code names + generic device names used by >=3 applicants -> category evidence only
    brands   distinctive trade names (<=2 applicants, not a MeSH chemical/organism/disease term,
             rare in ordinary PubMed text) + distinctive prefixes -> name candidates (never asserted)
    Background document frequencies (calibrate) remove phrases common in ordinary biomedical text."""
    bg_n = (background or {}).get('docs') or 0
    tok_df = (background or {}).get('token_df', {})
    phrase_df = (background or {}).get('phrase_df', {})
    mesh = _mesh_terms()
    english = _english_words()
    mesh_tokens = {t for term in mesh for t in term.split()}
    surnames = set((background or {}).get('surname_df', {}))

    def ordinary(t, names=False):
        # English word (incl. inflections), MeSH vocabulary token, or (single tokens) a person surname
        if t in mesh_tokens or (names and t in surnames):
            return True
        if not english:
            return False
        stems = {t}
        for suf, repl in (('ing', ''), ('ing', 'e'), ('ed', ''), ('ed', 'e'), ('er', ''), ('est', ''), ('es', ''), ('s', '')):
            if t.endswith(suf) and len(t) - len(suf) >= 3:
                stems.add(t[:-len(suf)] + repl)
        return any(x in english for x in stems)

    def df(p):
        return phrase_df.get(p, 0) / bg_n if bg_n else 0.0

    def tdf(t):
        return tok_df.get(t, 0) / bg_n if bg_n else 0.0

    def non_device_mesh(p):
        letters = mesh.get(p)
        return bool(letters) and not set(letters) & set('EJLN')

    terms = {}

    def add_term(v, label, codes, panel):
        if len(v.split()) < 2 or df(v) > max_term_df or non_device_mesh(v):
            return
        t = terms.setdefault(v, dict(label=label, codes=[], panel=panel))
        for c in codes:
            if c and c not in t['codes']:
                t['codes'].append(c)

    for pc in pcs:
        for v in product_term_variants(pc['device_name']):
            add_term(v, pc['device_name'], [pc['code']], pc['specialty'])
    names = {}
    corp = {'inc', 'corp', 'corporation', 'llc', 'ltd', 'co', 'company', 'gmbh', 'ag', 'sa', 'plc', 'limited', 'the', 'usa', 'us', 'medical', 'lp'}
    for r in records:
        for field in ('trade_name', 'device_name'):
            name = r.get(field)
            if not name or (field == 'device_name' and r['scheme'] == 'pma' and r.get('trade_name')):
                continue  # PMA deviceName is the generic classification name
            p = norm_phrase(re.sub(r'[®™©\x99]', ' ', name))
            if not p:
                continue
            n = names.setdefault(p, dict(label=name, keys=[], schemes=[], supp=[], applicants=set(), firms=set(), codes=set()))
            target = n['supp'] if r.get('supplement') else n['keys']
            if r['iri'] not in target:
                target.append(r['iri'])
                if target is n['keys']:
                    n['schemes'].append(r['scheme'])
            firm = [t for t in norm_phrase(r.get('applicant') or '').split() if t not in corp]
            if firm:
                n['applicants'].add(firm[0])
                n['firms'].add(' '.join(firm))
            if r.get('product_code'):
                n['codes'].add(r['product_code'])
    for n in names.values():
        if not n['keys']:
            n['keys'], n['schemes'] = n['supp'][:20], ['supplement'] * len(n['supp'][:20])
    brands = {}

    def distinctive(toks):
        return [t for t in toks if t not in GENERIC_BRAND_TOKENS and not t.isdigit() and len(t) >= 3]

    def brand_ok(p, toks):
        if not distinctive(toks) or len(p) < 4 or p in terms or p in mesh:
            return False
        if len(toks) >= 3 and ' '.join(toks[:-1]) in mesh:   # "deep brain stimulation dbs"
            return False
        if bg_n and (df(p) > max_brand_df or not any(tdf(t) <= rare_token_df for t in distinctive(toks))):
            return False
        if len(toks) == 1 and (len(toks[0]) < 5 or ordinary(toks[0], names=True) or (bg_n and tdf(toks[0]) > 0.0002)):
            return False
        return True

    for p, n in names.items():
        toks = p.split()
        if len(n['applicants']) >= 3:
            add_term(p, n['label'], sorted(n['codes']), None)   # generic name: category evidence only
            continue
        core = toks
        firms = {a for a in n['applicants'] if a}
        for firm in sorted(n['firms'], key=len, reverse=True):   # "INTUITIVE SURGICAL DA VINCI ..." -> "da vinci ..."
            ft = firm.split()
            if len(toks) > len(ft) and toks[:len(ft)] == ft:
                core = toks[len(ft):]
                break
        else:
            if len(toks) > 1 and toks[0] in firms:
                core = toks[1:]
        variants = [(p, 'full')] + [(' '.join(core[:k]), 'prefix') for k in (1, 2, 3) if k < len(core) or core is not toks]
        if core is not toks:
            variants += [(' '.join(toks[:k]), 'prefix') for k in (2, 3) if k < len(toks)]
        for v, kind in dict.fromkeys(variants):
            vt = v.split()
            if not vt or (kind == 'prefix' and (vt[-1] in GENERIC_BRAND_TOKENS or not distinctive(vt))):
                continue
            if vt[0] in STOP or vt[-1] in STOP:
                continue
            # at least one token must not be an ordinary English word (or must contain digits)
            # at least one token must not be an ordinary English word (or must contain digits),
            # unless the alias is essentially absent from ordinary PubMed text (e.g. "watchman")
            if not any((not ordinary(t) and not t.isdigit()) or (any(c.isdigit() for c in t) and any(c.isalpha() for c in t)) for t in distinctive(vt)):
                if not (bg_n and len(vt) > 1 and phrase_df.get(v, 0) <= 1 and all(tdf(t) <= 0.00003 for t in distinctive(vt))):
                    if not (bg_n and len(vt) == 1 and tdf(vt[0]) <= 0.00002 and vt[0] not in mesh_tokens and vt[0] not in surnames):
                        continue
            if not brand_ok(v, vt):
                continue
            label = n['label'] if kind == 'full' else v
            b = brands.setdefault(v, dict(label=label, keys=[], schemes=[], variant=kind, applicants=set()))
            for k, sc in zip(n['keys'], n['schemes']):
                if k not in b['keys']:
                    b['keys'].append(k)
                    b['schemes'].append(sc)
            b['applicants'] |= firms
    # Prefixes shared by several manufacturers are not brands.
    out = {}
    for k, v in brands.items():
        if len(v['applicants']) > 3:
            continue
        v['applicants'] = sorted(a for a in v['applicants'] if a)
        out[k] = v
    return dict(terms=terms, brands=out, background=dict(docs=bg_n) if bg_n else None)


def calibrate(texts_iter, dictionary_path, output):
    """Document frequencies of dictionary phrases and their tokens in ordinary PubMed text."""
    d = json.loads(Path(dictionary_path).read_text())
    phrases = set(d['terms']) | set(d['brands'])
    from .detect import NgramIndex
    index = NgramIndex({p: 1 for p in phrases})
    wanted_tokens = {t for p in phrases for t in p.split()}
    tok_df, phrase_df, docs = defaultdict(int), defaultdict(int), 0
    surname_df = defaultdict(int)
    for item in texts_iter:
        text, surnames = item if isinstance(item, tuple) else (item, ())
        docs += 1
        for t in set(surnames) & wanted_tokens:
            surname_df[t] += 1
        toks = norm_tokens(text)
        for t in set(toks) & wanted_tokens:
            tok_df[t] += 1
        for p in index.find(toks):
            phrase_df[p] += 1
    payload = dict(docs=docs, token_df=dict(tok_df), phrase_df=dict(phrase_df), surname_df=dict(surname_df), created=now())
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    Path(output).write_text(json.dumps(payload))
    return dict(docs=docs, phrases_seen=len(phrase_df), tokens_seen=len(tok_df))


def rebuild_dictionary(cfg, background_path):
    """Re-derive dictionary.json from the stored catalog using background document frequencies."""
    out = cfg.fda_dir
    records = pq.read_table(out / 'records.parquet').to_pylist()
    pcs = pq.read_table(out / 'product_codes.parquet').to_pylist()
    background = json.loads(Path(background_path).read_text()) if background_path else None
    manifest = json.loads((out / 'catalog.json').read_text())
    dictionary = build_dictionary(records, pcs, background)
    dictionary['catalog'] = manifest['identity'] + '-' + _dict_hash(dictionary)
    (out / 'dictionary.json').write_text(json.dumps(dictionary, sort_keys=True))
    write_brand_table(out, dictionary)
    manifest.update(product_terms=len(dictionary['terms']), brands=len(dictionary['brands']),
                    background=dict(docs=background['docs'], file=str(background_path)) if background else None)
    atomic_json(out / 'catalog.json', manifest)
    return manifest


def write_brand_table(out, dictionary):
    rows = [dict(alias=k, label=v['label'], variant=v.get('variant'), applicants=v.get('applicants', []), n_keys=len(v['keys']))
            for k, v in dictionary['brands'].items()]
    pq.write_table(pa.Table.from_pylist(rows), out / 'brands.parquet', compression='zstd')


def _dict_hash(dictionary):
    body = {k: dictionary[k] for k in ('terms', 'brands')}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
