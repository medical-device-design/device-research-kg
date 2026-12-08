"""FDA product-code matching with explicit evidence levels.

  confirmed  the publication states the product code (labeled "product code XYZ") or cites an exact FDA identifier whose record
             carries that code (asserted identifier link). Only these reach the confirmed graph (as category links).
  strong     several consistent independent signals: the FDA code description is well covered by the paper's text AND agrees
             with a device type extracted from the paper AND (the matched term is specific OR a brand / manufacturer signal
             supports the code). Review-only (candidates graph).
  weak       terminology similarity with partial support. Review-only.
  rejected   contradictory or insufficient evidence (laboratory reagent/stain/media codes in a non-diagnostic paper, a sibling
             code for the same term covers the text better, the code description is mostly absent from the text, or no extracted
             device type / brand / manufacturer supports the code). Kept in
             tables for audit, never exported.
A generic device name alone can never produce a confirmed link.
"""
import re
from collections import defaultdict

from ..detect import norm_tokens

STOP = set('and or of for with without the a an to in on by device devices system systems accessory accessories other general use '
           'non single patient powered nonpowered manual kit kits unit units set sets type component components'.split())
LAB_PANELS = {'CH', 'MI', 'IM', 'HE', 'PA', 'TX'}
LAB_NAME = re.compile(r'(?i)\b(?:stain|media|medium|culture|reagent|calibrator|control material|antisera|antiserum|antigen|kit|assay|test|enzyme|'
                      r'immunoassay|chromatograph|spectrophotometr|electrophores|centrifuge|incubator|microscope|pipett|analy[sz]er|slide)\w*')
IVD_ENDPOINTS = {'diagnostic_accuracy', 'analytical_performance'}
IVD_DEVICES = {'diagnostic_assay', 'biosensor'}
# device type -> regex over the FDA product-code description (and optional panels) that counts as agreement
DEVICE_TYPE_CODE_RULES = {
    'dental_implant': (r'implant|abutment', {'DE'}), 'dental_restoration': (r'crown|bridge|porcelain|ceramic|veneer|prosthes|resin|inlay|post', {'DE'}),
    'denture': (r'denture|reline|liner', {'DE'}), 'orthodontic_device': (r'orthodontic|bracket|aligner|wire|retainer', {'DE'}),
    'endodontic_device': (r'root canal|endodontic|pulp|gutta|obturat|file', {'DE'}),
    'dental_restorative_material': (r'resin|cement|adhesive|sealant|composite|filling|liner|bond|amalgam|varnish', {'DE'}),
    'orthopedic_implant': (r'screw|plate|prosthes|fixat|nail|spinal|spine|hip|knee|shoulder|joint|intervertebral|pedicle|appliance|anchor', {'OR'}),
    'bone_graft_substitute': (r'bone|graft|filler|cement|void', {'OR', 'DE'}), 'cardiovascular_stent': (r'stent', {'CV', 'RA', 'GU', 'NE'}),
    'heart_valve': (r'valve|annuloplasty', {'CV'}), 'vascular_graft': (r'vascular|graft|patch', {'CV'}),
    'catheter': (r'catheter|cannula|guide ?wire|introducer|sheath', None), 'circulatory_support': (r'pump|oxygenator|dialy|bypass|heart|ecmo|extracorporeal|hemodialy', {'CV', 'GU'}),
    'cardiac_rhythm_device': (r'pacemaker|defibrillat|lead|pulse.generator', {'CV'}), 'neural_device': (r'electrode|stimulat|cochlear|neuro', {'NE', 'EN', 'PM'}),
    'ophthalmic_device': (r'lens|ocular|intraocular|aqueous|eye|corneal', {'OP'}), 'hearing_device': (r'hearing|ear|ossicular|tympan', {'EN'}),
    'wound_dressing': (r'dressing|wound|hemosta|skin|burn', {'SU', 'GU'}), 'surgical_mesh_suture': (r'mesh|suture|staple|adhesive|sealant|clip', {'SU', 'OB', 'GU'}),
    'tissue_scaffold': (r'scaffold|matrix|membrane|collagen|barrier|substitute', {'SU', 'OR', 'DE'}),
    'drug_delivery_device': (r'infusion|needle|patch|inhal|nebuli|injector|pump|delivery', None),
    'breast_soft_tissue_implant': (r'breast|filler|implant|expander', {'SU'}), 'urological_gyn_device': (r'ureteral|urinary|urethral|catheter|intrauterine|condom|pessary|vaginal', {'GU', 'OB'}),
    'respiratory_device': (r'ventilator|mask|tube|humidifier|respirator|airway|nebuli|oxygen|breathing', {'AN'}),
    'surgical_instrument': (r'instrument|drill|bur|guide|saw|laser|electrosurg|scalpel|forceps|stapler|scaler|handpiece', None),
    'endoscope_imaging_device': (r'endoscope|scope|x.ray|tomograph|ultrason|imaging|scanner|radiograph|magnetic resonance|camera', {'RA', 'GU', 'EN', 'DE'}),
    'diagnostic_assay': (r'test|assay|reagent|kit|antigen|antibody|nucleic|pcr|immunoassay', LAB_PANELS), 'biosensor': (r'glucose|sensor|monitor|meter', None),
    'radiotherapy_device': (r'radiation|brachytherapy|accelerator|shield|radiotherapy', {'RA'}), 'prosthesis_external': (r'prosthes|orthos|limb|brace|exoskeleton', {'PM'}),
    'medical_software_ai': (r'software|computer|image analysis|algorithm', None),
}
_COMPILED_RULES = {k: (re.compile(r'(?i)' + rx), panels) for k, (rx, panels) in DEVICE_TYPE_CODE_RULES.items()}
_SUFFIX = re.compile(r'(?i)\b(?:inc|llc|ltd|limited|co|corp|corporation|company|gmbh|ag|sa|s\.a|spa|s\.p\.a|bv|b\.v|nv|plc|kk|oy|ab|as|srl|sas|usa|international|intl|group|holdings?)\b\.?')


def norm_applicant(name):
    s = _SUFFIX.sub(' ', (name or '').lower())
    s = re.sub(r'[^a-z0-9& ]+', ' ', s)
    return ' '.join(s.split())


def applicant_index(records, cap=400):
    """product code -> set of normalized applicant names (>= 5 chars) from FDA records."""
    idx = defaultdict(set)
    for r in records:
        if r.get('product_code') and r.get('applicant'):
            a = norm_applicant(r['applicant'])
            if len(a) >= 5 and len(idx[r['product_code']]) < cap:
                idx[r['product_code']].add(a)
    return idx


def name_tokens(device_name):
    return [t for t in norm_tokens(device_name or '') if t not in STOP and not t.isdigit()]


def agrees(device_types, code_name, panel):
    for dt in device_types:
        rule = _COMPILED_RULES.get(dt)
        if rule and rule[0].search(code_name or '') and (rule[1] is None or panel in rule[1] or panel is None):
            return dt
    return None


def classify(cands, *, text, affiliations, device_types, endpoints, product_codes, applicants, brand_codes, confirmed_codes):
    """cands: [dict(code, fda_iri, name, matched, location)] from FDA product-term matches.
    Returns the same dicts with level, score and signals (and confirmed codes appended)."""
    toks = set(norm_tokens(text))
    low = ' ' + re.sub(r'[^a-z0-9& ]+', ' ', (text + ' ' + affiliations).lower()) + ' '
    ivd_paper = bool(set(endpoints) & IVD_ENDPOINTS or set(device_types) & IVD_DEVICES)
    by_alias = defaultdict(list)
    for c in cands:
        by_alias[c['matched']].append(c)
    out = []
    for alias, group in by_alias.items():
        n_codes = len({c['code'] for c in group})
        for c in group:
            pc = product_codes.get(c['code']) or {}
            name, panel = pc.get('device_name') or c.get('name') or '', pc.get('specialty')
            nt = name_tokens(name)
            cov = round(len(set(nt) & toks) / len(set(nt)), 3) if nt else 0.0
            sig = [f"term:{c['location']}", f'coverage:{cov:.2f}']
            if n_codes <= 2 and len(alias.split()) >= 2:
                sig.append('specific-term')
            elif n_codes > 5 or len(alias.split()) == 1:
                sig.append('generic-term')
            dt = agrees(device_types, name, panel)
            if dt:
                sig.append(f'device-type-agreement:{dt}')
            if c['code'] in brand_codes:
                sig.append('brand-signal')
            mfr = next((a for a in applicants.get(c['code'], ()) if f' {a} ' in low), None)
            if mfr:
                sig.append(f'manufacturer-signal:{mfr}')
            reject = None
            if (panel in LAB_PANELS or LAB_NAME.search(name)) and not ivd_paper:
                reject = 'laboratory-product-in-non-diagnostic-paper'
            elif cov < 0.34:
                reject = 'insufficient-coverage'
            elif not dt and c['code'] not in brand_codes and not mfr:
                reject = 'no-device-context'      # the phrase occurs, but nothing in the paper says it is the studied device
            c2 = dict(c, coverage=cov, signals=sig, panel=panel)
            c2['_dt'], c2['_reject'] = dt, reject
            out.append(c2)
        best = max((c['coverage'] for c in out if c['matched'] == alias and not c['_reject']), default=None)
        for c in out:
            if c['matched'] == alias and not c['_reject'] and best is not None and c['coverage'] < best:
                c['_reject'] = 'collision-better-sibling-code'
    for c in out:
        support = any(s in ('specific-term', 'brand-signal') or s.startswith('manufacturer-signal') for s in c['signals'])
        if c['_reject']:
            c['level'] = 'rejected'
            c['signals'].append('rejected:' + c['_reject'])
        elif c['coverage'] >= 0.6 and c['_dt'] and (support or c['coverage'] >= 0.8) and 'generic-term' not in c['signals']:
            c['level'] = 'strong'
        else:
            c['level'] = 'weak'
        c['score'] = round(c['coverage'] + (0.5 if c['_dt'] else 0) + (0.3 if support else 0) - (0.3 if 'generic-term' in c['signals'] else 0), 3)
        del c['_dt'], c['_reject']
    rank = {'confirmed': 0, 'strong': 1, 'weak': 2, 'rejected': 3}
    best_by_code = {}
    for c in out:   # one row per code: the best-supported alias wins
        b = best_by_code.get(c['code'])
        if b is None or (rank[c['level']], -(c['score'] or 0)) < (rank[b['level']], -(b['score'] or 0)):
            best_by_code[c['code']] = c
    out = list(best_by_code.values())
    seen = {c['code'] for c in out}
    for code in sorted(confirmed_codes):
        pc = product_codes.get(code) or {}
        conf = dict(code=code, fda_iri=pc.get('canonical_iri'), name=pc.get('device_name'), matched=code, location='identifier', coverage=None,
                    signals=['explicit-product-code-or-identifier'], panel=pc.get('specialty'), level='confirmed', score=None)
        out = [c for c in out if c['code'] != code] + [conf] if code in seen else out + [conf]
    return sorted(out, key=lambda c: ({'confirmed': 0, 'strong': 1, 'weak': 2, 'rejected': 3}[c['level']], -(c['score'] or 0), c['code']))
