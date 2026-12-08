"""MAUDE, IVD home-use test and CLIA-waived analyte projections of the FDA MDKG Turtle files (read-only).

Outputs (under <catalog_dir>/extra/):
  maude_reports.parquet   report_number, iri, product_code, device_iri, event_type, date_received
  maude_devices.parquet   iri, label, norm (normalized brand label as used by the FDA repo's maude_to_rdf.normalize)
  ivd_tests.parquet       document (K/P/DEN number as published), iri, test_name, test_type
  clia_analytes.parquet   iri, name, norm
  extra.json              input hashes, counts, identity
Join keys with the literature graph:
  MAUDE  ex:productCode literal  == product code of a publication's asserted FDA record or labeled product code
         report IRI (legacy .../resource/report/{n}; bmedesign .../id/report/{n}) for reports cited by number in text
         bmedesign also: report ex:relatedK510Record / ex:relatedPMARecord (record_iris), queried in the FDA graph itself
  IVD    ex:document literal     == exact 510(k)/PMA/De Novo number cited in a publication
IRIs are copied from the FDA files, never minted here.
"""
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from ..detect import norm_phrase
from ..util import atomic_json, log, now

EX = 'http://medicaldevice.com/ontology/'
RDF_TYPE = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type'
FILES = {'maude': 'maude.ttl', 'ivd': 'ivd_home_use_tests.ttl', 'clia': 'clia_waived_analytes.ttl'}
WANTED_LOCAL = ('productCode', 'involvesDevice', 'eventType', 'dateReceived', 'label', 'testName', 'document', 'testType', 'analyteName',
                'reportNumber', 'documentNumber', 'deviceName', 'udiDI')
LINKS_LOCAL = ('relatedK510Record', 'relatedPMARecord')


def _sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def _scan(path, ns=EX):
    import pyoxigraph as ox
    wanted = {ns + p for p in WANTED_LOCAL}
    links = {ns + p for p in LINKS_LOCAL}
    props, types = defaultdict(dict), defaultdict(set)
    with open(path, 'rb') as f:
        for t in ox.parse(f, format=ox.RdfFormat.TURTLE):
            if not isinstance(t.subject, ox.NamedNode):
                continue
            p = t.predicate.value
            if p == RDF_TYPE:
                types[t.subject.value].add(t.object.value.rsplit('/', 1)[-1])
            elif p in wanted:
                props[t.subject.value].setdefault(p[len(ns):], t.object.value)
            elif p in links:
                props[t.subject.value].setdefault('_links', []).append(t.object.value)
    return props, types


def build(fda_ttl_dir, out_dir, profile=None, files=None, maude_samples=None):
    """Legacy: maude/ivd/clia files by name in fda_ttl_dir. Other profiles: `files` = {'ivd': Path, 'clia': Path} from the FDA
    manifest, and MAUDE only from `maude_samples` (e.g. bigtest6 event_parts/*.ttl), recorded as a SAMPLE in extra.json."""
    from .. import fdaprofile
    profile = profile or fdaprofile.LEGACY
    ns, ttl, out = profile.ns, Path(fda_ttl_dir or '.'), Path(out_dir) / 'extra'
    out.mkdir(parents=True, exist_ok=True)
    if profile is fdaprofile.LEGACY and files is None:
        files = {k: ttl / v for k, v in FILES.items() if (ttl / v).exists()}
        maude_files, maude_scope = [files['maude']] if 'maude' in files else [], 'digest'
    else:
        files = dict(files or {})
        maude_files, maude_scope = [Path(m) for m in (maude_samples or [])], 'sample'
    inputs, counts = [], {}
    maude, devices, ivd, clia = [], [], [], []
    for mf in maude_files:
        log.info('FDA extra: reading MAUDE %s %s', maude_scope, mf)
        props, types = _scan(mf, ns)
        for iri, cls in types.items():
            d = props.get(iri, {})
            if profile.maude_report_class in cls:
                number = d.get(profile.maude_number) if profile.maude_number else None
                maude.append(dict(report_number=(number or iri.rsplit('/', 1)[-1]).strip(), iri=iri,
                                  product_code=(d.get('productCode') or '').strip().upper() or None,
                                  device_iri=d.get(profile.maude_device) if profile.maude_device else None, event_type=d.get('eventType'),
                                  date_received=d.get('dateReceived'), record_iris=';'.join(sorted(d.get('_links', []))) or None,
                                  device_name=d.get('deviceName'), udi_di=d.get('udiDI')))
            elif profile.maude_device_class and profile.maude_device_class in cls:
                lab = d.get(profile.maude_device_label)
                devices.append(dict(iri=iri, label=lab, norm=norm_phrase(lab or '')))
        inputs.append([mf.name, _sha(mf)])
    if 'ivd' in files:
        log.info('FDA extra: reading %s', files['ivd'])
        props, types = _scan(files['ivd'], ns)
        for iri, cls in types.items():
            d = props.get(iri, {})
            doc = d.get(profile.ivd_document)
            if 'IVDHomeUseTest' in cls and doc:
                ivd.append(dict(document=re.sub(r'\s+', '', doc).upper(), iri=iri, test_name=d.get('testName'), test_type=d.get('testType')))
        inputs.append([files['ivd'].name, _sha(files['ivd'])])
    if 'clia' in files:
        log.info('FDA extra: reading %s', files['clia'])
        props, types = _scan(files['clia'], ns)
        for iri, cls in types.items():
            d = props.get(iri, {})
            if profile.clia_class in cls and d.get('analyteName'):
                clia.append(dict(iri=iri, name=d['analyteName'], norm=norm_phrase(d['analyteName'])))
        inputs.append([files['clia'].name, _sha(files['clia'])])
    schemas = {
        'maude_reports': pa.schema([(k, pa.string()) for k in ('report_number', 'iri', 'product_code', 'device_iri', 'event_type', 'date_received',
                                                               'record_iris', 'device_name', 'udi_di')]),
        'maude_devices': pa.schema([(k, pa.string()) for k in ('iri', 'label', 'norm')]),
        'ivd_tests': pa.schema([(k, pa.string()) for k in ('document', 'iri', 'test_name', 'test_type')]),
        'clia_analytes': pa.schema([(k, pa.string()) for k in ('iri', 'name', 'norm')]),
    }
    for name, rows in (('maude_reports', maude), ('maude_devices', devices), ('ivd_tests', ivd), ('clia_analytes', clia)):
        pq.write_table(pa.Table.from_pylist(sorted(rows, key=lambda r: r['iri']), schema=schemas[name]), out / f'{name}.parquet', compression='zstd')
        counts[name] = len(rows)
    counts['maude_product_codes'] = len({r['product_code'] for r in maude if r['product_code']})
    identity = hashlib.sha256(json.dumps(sorted(inputs) if profile is fdaprofile.LEGACY else [profile.name] + sorted(inputs)).encode()).hexdigest()[:16]
    note = ('MAUDE coverage is whatever maude.ttl in the FDA repository contains (a digest, not all of MAUDE).' if maude_scope == 'digest' else
            f'MAUDE is a SAMPLE ({len(maude_files)} file(s)), not the complete MAUDE data: report counts are never totals.')
    manifest = dict(identity=identity, built_at=now(), profile=profile.name, maude_scope=maude_scope,
                    maude_files=[str(m) for m in maude_files], inputs=[dict(name=n, sha256=s) for n, s in inputs], counts=counts, note=note)
    atomic_json(out / 'extra.json', manifest)
    return manifest


class Extra:
    """In-memory lookups used during graph building."""

    def __init__(self, catalog_dir):
        d = Path(catalog_dir) / 'extra'
        self.identity = json.loads((d / 'extra.json').read_text())['identity'] if (d / 'extra.json').exists() else 'none'
        self.maude_reports, self.maude_codes, self.ivd, self.clia = {}, defaultdict(int), defaultdict(list), {}
        if (d / 'maude_reports.parquet').exists():
            for r in pq.read_table(d / 'maude_reports.parquet').to_pylist():
                self.maude_reports[r['report_number'].upper()] = r
                if r['product_code']:
                    self.maude_codes[r['product_code']] += 1
        if (d / 'ivd_tests.parquet').exists():
            for r in pq.read_table(d / 'ivd_tests.parquet').to_pylist():
                self.ivd[r['document']].append(r)
        if (d / 'clia_analytes.parquet').exists():
            for r in pq.read_table(d / 'clia_analytes.parquet').to_pylist():
                if r['norm'] and len(r['norm']) >= 4:
                    self.clia.setdefault(r['norm'], r)
        # MAUDE devices: normalized brand-label tokens, and the product codes of the reports that name each device
        self.maude_device_codes = defaultdict(set)
        for r in self.maude_reports.values():
            if r['device_iri'] and r['product_code']:
                self.maude_device_codes[r['device_iri']].add(r['product_code'])
        self.maude_devices, self._first = {}, defaultdict(list)
        if (d / 'maude_devices.parquet').exists():
            for r in pq.read_table(d / 'maude_devices.parquet').to_pylist():
                toks = tuple((r['norm'] or '').split())
                if toks:
                    self.maude_devices[r['iri']] = (r['label'], toks)
                    for i, t in enumerate(toks):
                        self._first[t].append((r['iri'], i))
        self.iris = ({r['iri'] for r in self.maude_reports.values()} | set(self.maude_devices) | {r['iri'] for v in self.ivd.values() for r in v}
                     | {r['iri'] for r in self.clia.values()})

    def devices_containing(self, alias_tokens):
        """MAUDE device IRIs whose normalized label contains alias_tokens as a contiguous sequence."""
        alias_tokens = tuple(alias_tokens)
        if not alias_tokens:
            return []
        out = []
        for iri, i in self._first.get(alias_tokens[0], ()):
            toks = self.maude_devices[iri][1]
            if toks[i:i + len(alias_tokens)] == alias_tokens:
                out.append(iri)
        return sorted(set(out))

    def devices_within(self, tokens):
        """MAUDE device IRIs whose whole normalized label occurs as a contiguous sequence inside tokens."""
        tokens = tuple(tokens)
        out = set()
        for i, t in enumerate(tokens):
            for iri, j in self._first.get(t, ()):
                if j:
                    continue
                lab = self.maude_devices[iri][1]
                if tokens[i:i + len(lab)] == lab:
                    out.add(iri)
        return sorted(out)
