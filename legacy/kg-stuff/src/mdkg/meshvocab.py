"""Curated MeSH device vocabulary built from the official NLM descriptor file.

Each rule is (tree-number prefix, category, weight). The most specific matching
prefix wins for a tree number; a descriptor takes its highest-weighted tree.
Weights are evidence strengths used by detect.py (not probabilities).
"""
import gzip
import json
import re
from pathlib import Path

from lxml import etree

# Weight scale: 3 = the descriptor alone makes a paper device-relevant;
# 2 = strong device signal; 1-1.5 = device-dependent technique (imaging, endoscopy...);
# <=0.5 = equipment that is rarely a regulated medical device (lab ware, materials).
RULES = [
    # --- E07 Equipment and Supplies (whole tree, then refinements) ---
    ('E07', 'general_equipment', 2.0),
    ('E07.039', 'general_equipment', 0.5), ('E07.079', 'lab_equipment', 0.3), ('E07.108', 'general_equipment', 1.0),
    ('E07.115', 'lab_equipment', 0.2), ('E07.123', 'lab_equipment', 0.3), ('E07.161', 'lab_equipment', 0.3),
    ('E07.206', 'lab_equipment', 0.1), ('E07.241', 'lab_equipment', 0.1), ('E07.461', 'lab_equipment', 0.5),
    ('E07.553', 'lab_equipment', 0.5), ('E07.560', 'lab_equipment', 0.3), ('E07.565', 'lab_equipment', 0.3),
    ('E07.595', 'lab_equipment', 0.3), ('E07.705', 'lab_equipment', 0.3), ('E07.710.600', 'lab_equipment', 0.1),
    ('E07.710.680', 'imaging_radiation', 1.0), ('E07.710.520', 'laser', 1.0), ('E07.632.490', 'laser', 1.0),
    ('E07.357', 'general_equipment', 0.5), ('E07.546', 'general_equipment', 0.5), ('E07.315', 'general_equipment', 0.5),
    ('E07.132', 'catheter', 2.5), ('E07.101', 'wound_care', 2.0), ('E07.190', 'implant_prosthesis', 2.0),
    ('E07.222', 'dental', 2.0), ('E07.230', 'diagnostic_equipment', 2.0), ('E07.230.300', 'monitoring_wearable', 2.5),
    ('E07.230.220', 'endoscopy', 2.5), ('E07.230.740', 'monitoring_wearable', 2.5),
    ('E07.305', 'electromedical', 2.0), ('E07.305.250', 'implantable_electronic', 3.0), ('E07.305.906', 'monitoring_wearable', 3.0),
    ('E07.305.076', 'neurostimulation', 3.0),
    ('E07.341', 'rehabilitation', 3.0), ('E07.420', 'imaging_radiation', 2.5), ('E07.430', 'implant_prosthesis', 2.5),
    ('E07.505', 'infusion_drug_delivery', 3.0), ('E07.515', 'general_equipment', 2.5), ('E07.605', 'respiratory', 2.5),
    ('E07.612', 'general_equipment', 1.5), ('E07.632', 'optical', 1.5), ('E07.632.500', 'ophthalmic', 2.5),
    ('E07.652', 'respiratory', 2.5), ('E07.671', 'imaging_radiation', 2.0), ('E07.683', 'imaging_radiation', 2.5),
    ('E07.695', 'implant_prosthesis', 3.0), ('E07.695.750', 'cardiovascular', 3.0), ('E07.695.370', 'orthopedic', 3.0),
    ('E07.695.202', 'implantable_electronic', 3.0),
    ('E07.700', 'protective', 1.5), ('E07.710', 'imaging_radiation', 1.5), ('E07.715', 'general_equipment', 1.0),
    ('E07.720', 'diagnostic_ivd', 2.5), ('E07.796', 'rehabilitation', 2.0), ('E07.814', 'hearing_sensory', 3.0),
    ('E07.858', 'surgical', 2.5), ('E07.858.442', 'orthopedic', 3.0), ('E07.862', 'surgical', 1.0),
    ('E07.877', 'infusion_drug_delivery', 2.0), ('E07.900', 'diagnostic_equipment', 2.0), ('E07.913', 'imaging_radiation', 3.0),
    ('E07.926', 'surgical', 2.0), ('E07.935', 'infusion_drug_delivery', 1.5), ('E07.950', 'respiratory', 3.0),
    ('E07.960', 'imaging_radiation', 2.0), ('E07.970', 'imaging_radiation', 2.0),
    # --- E01 Diagnosis: device-dependent diagnostic techniques ---
    ('E01.158', 'software_ai', 2.5),                       # Diagnosis, Computer-Assisted
    ('E01.370.350', 'imaging', 1.5),                       # Diagnostic Imaging (MRI, CT, US, PET, OCT ...)
    ('E01.370.388', 'endoscopy', 1.5),
    ('E01.370.388.250.250.250.140', 'endoscopy', 2.5),     # Capsule Endoscopy
    ('E01.370.520', 'monitoring_wearable', 1.5),           # Monitoring, Physiologic
    ('E01.370.520.150', 'monitoring_wearable', 3.0),       # Continuous Glucose Monitoring
    ('E01.370.370', 'monitoring_wearable', 1.0), ('E01.370.376', 'monitoring_wearable', 1.0),
    ('E01.370.405', 'monitoring_wearable', 1.0),
    ('E01.370.225', 'diagnostic_ivd', 0.5),                # Clinical Laboratory Techniques (broad)
    ('E01.370.225.880', 'diagnostic_ivd', 1.0),            # Molecular Diagnostic Techniques
    ('E01.370.395', 'diagnostic_ivd', 1.0),
    # --- E02 Therapeutics ---
    ('E02.870', 'dialysis_renal', 2.5),                    # Renal Replacement Therapy
    ('E02.880.820', 'respiratory', 2.5),                   # Respiration, Artificial
    ('E02.041.625', 'respiratory', 2.5),
    ('E02.880.301', 'respiratory', 3.0),                   # ECMO
    ('E02.880.690', 'respiratory', 1.0),                   # Oxygen Inhalation Therapy
    ('E02.331', 'neurostimulation', 2.5),                  # Electric Stimulation Therapy
    ('E02.331.200', 'cardiac_rhythm', 3.0),                # Cardiac Pacing, Artificial
    ('E02.331.300', 'neurostimulation', 3.0), ('E02.331.699', 'neurostimulation', 3.0), ('E02.331.900', 'neurostimulation', 3.0),
    ('E02.621.820', 'neurostimulation', 2.0),              # TMS
    ('E02.148', 'catheter', 1.5),                          # Catheterization
    ('E02.148.442.582', 'cardiovascular', 3.0),            # LAA closure
    ('E02.808.750', 'ablation', 2.0),                      # Radiofrequency/catheter ablation
    ('E02.815', 'radiotherapy', 1.0), ('E02.594', 'laser', 1.5), ('E02.774', 'phototherapy', 1.0),
    ('E02.600', 'lithotripsy', 2.0), ('E02.565.280.945.399', 'ablation', 2.5),
    ('E02.319.300', 'infusion_drug_delivery', 0.5),        # Drug Delivery Systems (mostly formulations)
    ('E02.319.300.508', 'infusion_drug_delivery', 3.0),    # Insulin Infusion Systems
    ('E02.309.610', 'wound_care', 2.5),                    # Negative-Pressure Wound Therapy
    ('E02.900.950', 'diagnostic_ivd', 2.0),                # Self-Testing
    # --- E04 Surgical procedures ---
    ('E04.650', 'implant_prosthesis', 2.5),                # Prosthesis Implantation
    ('E04.650.220', 'hearing_sensory', 3.0),               # Cochlear Implantation
    ('E04.650.410', 'cardiovascular', 3.0),                # Heart valve prosthesis implantation (TAVR)
    ('E04.749', 'robotic_computer_surgery', 2.5),          # Surgery, Computer-Assisted
    ('E04.749.500', 'robotic_computer_surgery', 3.0),      # Robotic Surgical Procedures
    ('E04.502', 'surgical', 1.0),                          # Minimally invasive (laparoscopy ...)
    ('E04.502.382', 'cardiovascular', 2.0),                # Endovascular procedures
    ('E04.100.814.842', 'cardiovascular', 1.5),            # Thrombectomy
    ('E04.292', 'extracorporeal', 2.0), ('E04.050', 'cardiovascular', 2.0),
    ('E04.050.430', 'cardiovascular', 3.0),                # Heart-assist devices
    ('E04.014', 'ablation', 1.5), ('E04.199', 'implant_prosthesis', 3.0),   # Device Removal
    ('E04.555.300.300', 'orthopedic', 2.5), ('E04.555.100.700', 'orthopedic', 1.5),
    ('E04.555.110.110', 'orthopedic', 3.0), ('E04.617.101.110', 'orthopedic', 3.0),  # Arthroplasty, Replacement
    ('E04.987.775.800', 'surgical', 2.5), ('E04.987.550', 'wound_care', 2.5),
    ('E04.540.825.600', 'ophthalmic', 3.0),                # IOL implantation
    ('E04.580.450.220', 'hearing_sensory', 3.0),
    ('E04.100.376.485', 'cardiovascular', 3.0),
    # --- E05 Investigative techniques: equipment as subject ---
    ('E05.320', 'regulatory_safety', 3.0),                 # Equipment Design
    ('E05.325', 'regulatory_safety', 3.0),                 # Equipment Failure (incl. Prosthesis Failure)
    ('E05.330', 'regulatory_safety', 3.0),                 # Equipment Safety
    ('E05.337.275', 'regulatory_safety', 3.0),             # Device Approval
    ('E05.337.800', 'regulatory_safety', 2.0),             # Product Surveillance, Postmarketing
    ('E05.328', 'regulatory_safety', 2.5),                 # Equipment Reuse
    ('E05.318.740.375', 'general_equipment', 2.5),         # Equipment and Supplies Utilization
    ('E05.601.043', 'diagnostic_ivd', 2.0),                # Biosensing Techniques
    ('E05.830.666', 'diagnostic_ivd', 1.0),                # Microfluidics
    ('E05.157.250.582', 'cardiovascular', 3.0),
    # --- E06 Dentistry ---
    ('E06.658', 'dental', 2.5), ('E06.645.550.280', 'dental', 2.5), ('E06.780.314', 'dental', 2.5),
    # --- L01 Information science: software, AI, digital health ---
    ('L01.224.900', 'software_ai', 1.0),                   # Software (mostly research software; weak alone)
    ('L01.224.900.685', 'software_ai', 2.5),               # Mobile Applications
    ('L01.224.050.375', 'software_ai', 1.0),               # Artificial Intelligence (incl. ML, DL)
    ('L01.224.308', 'software_ai', 1.5),                   # Image Processing, Computer-Assisted
    ('L01.224.800', 'software_ai', 1.0),                   # Signal Processing, Computer-Assisted
    ('L01.313.500.750.300.190', 'software_ai', 2.0),       # Clinical Decision Support Systems
    ('L01.313.500.750.100.158', 'software_ai', 2.5),       # Diagnosis, Computer-Assisted
    ('L01.462.500.847.652', 'digital_health', 1.0),        # Telemedicine
    ('L01.224.230.260.550.500.750', 'digital_health', 1.5),  # Smartphone
    # --- N: health care / legislation ---
    ('N03.706.615.473.500', 'regulatory_safety', 3.0),     # Medical Device Legislation
    ('N04.590.874', 'diagnostic_ivd', 2.0),                # Point-of-Care Systems
    ('N04.590.874.500', 'diagnostic_ivd', 2.5),            # Point-of-Care Testing
    ('N06.850.540', 'regulatory_safety', 2.0),             # Equipment Contamination
    ('N06.850.210.275', 'regulatory_safety', 3.0),         # Device Approval / Diagnostic Test Approval
    ('N06.850.585', 'regulatory_safety', 2.5),
    # --- D: materials ---
    ('D25.130', 'biomaterials', 1.5),                      # Biocompatible Materials
    ('C23.550.767.865', 'regulatory_safety', 3.0),         # Prosthesis Failure (disease tree position)
]

# Qualifier signals that make any heading device-relevant evidence.
QUALIFIERS = {'Q000295': ('instrumentation', 3.0), 'Q000009': ('adverse effects', 0.0)}
# Generic entry terms never used for lexical matching.
GENERIC_TERMS = {'equipment', 'supplies', 'devices', 'device', 'instruments', 'instrument', 'tools', 'tool', 'apparatus',
                 'materials', 'material', 'media', 'medium', 'system', 'systems', 'model', 'models', 'kits', 'kit',
                 'products', 'product', 'units', 'unit', 'machines', 'machine', 'glass', 'plastics', 'paper',
                 'computers', 'computer', 'software', 'algorithms', 'algorithm', 'lasers', 'laser', 'electrodes', 'electrode',
                 'masks', 'mask', 'filters', 'filter', 'needles', 'needle', 'tubes', 'tube', 'beds', 'bed', 'chairs',
                 'gloves', 'pins', 'screws', 'nails', 'plates', 'wires', 'wire', 'sensors', 'sensor', 'detectors', 'monitors',
                 'pumps', 'pump', 'valves', 'valve', 'crowns', 'inlays', 'walkers', 'condoms', 'lenses', 'lens',
                 'membranes', 'particles', 'semiconductors', 'transducers', 'nanospheres', 'microspheres', 'eyeglasses',
                 'flowmeters', 'phantoms', 'markers', 'dosimeters', 'cameras', 'tourniquets', 'syringes', 'bandages'}
MIN_TERM_WEIGHT = 2.0  # only descriptors at least this strong contribute lexical entry terms


def rule_for(tree):
    best = None
    for prefix, cat, w in RULES:
        if tree == prefix or tree.startswith(prefix + '.'):
            if best is None or len(prefix) > len(best[0]):
                best = (prefix, cat, w)
    return best


def tokens(text):
    return re.findall(r'[a-z0-9]+', text.casefold())


def build(desc_xml_gz, output):
    vocab = {}
    with gzip.open(desc_xml_gz) as f:
        for _, e in etree.iterparse(f, tag='DescriptorRecord', resolve_entities=False, no_network=True):
            ui = e.findtext('DescriptorUI')
            trees = [t.text for t in e.findall('TreeNumberList/TreeNumber') if t.text]
            hits = [r for r in (rule_for(t) for t in trees) if r]
            if hits:
                prefix, cat, w = max(hits, key=lambda r: (r[2], len(r[0])))
                terms = sorted({t.text for t in e.findall('ConceptList/Concept/TermList/Term/String') if t.text})
                lex = []
                if w >= MIN_TERM_WEIGHT:
                    for term in terms:
                        tk = tokens(term)
                        if not tk or ' '.join(tk) in GENERIC_TERMS:
                            continue
                        if len(tk) == 1 and len(tk[0]) < 6:
                            continue
                        lex.append(' '.join(tk))
                vocab[ui] = dict(name=e.findtext('DescriptorName/String'), category=cat, weight=w,
                                 rule=prefix, trees=trees, terms=sorted(set(lex)))
            e.clear()
            while e.getprevious() is not None:
                del e.getparent()[0]
    if 'D004864' not in vocab:
        raise ValueError('Equipment and Supplies (D004864) missing: wrong MeSH file?')
    payload = dict(source=Path(desc_xml_gz).name, rules=len(RULES), descriptors=len(vocab), vocab=vocab)
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    Path(output).write_text(json.dumps(payload, indent=0, sort_keys=True))
    return dict(descriptors=len(vocab), lexical_terms=sum(len(v['terms']) for v in vocab.values()))


def load(path):
    return json.loads(Path(path).read_text())['vocab']


def build_term_index(desc_xml_gz, output):
    """normalized MeSH term -> sorted top-level tree letters (B organisms, C diseases, D chemicals, E/L/N ...)."""
    import gzip as _gz
    from .detect import norm_phrase
    index = {}
    with gzip.open(desc_xml_gz) as f:
        for _, e in etree.iterparse(f, tag='DescriptorRecord', resolve_entities=False, no_network=True):
            letters = sorted({t.text[0] for t in e.findall('TreeNumberList/TreeNumber') if t.text})
            for t in e.findall('ConceptList/Concept/TermList/Term/String'):
                p = norm_phrase(t.text or '')
                if p:
                    index[p] = ''.join(sorted(set(index.get(p, '')) | set(letters)))
            e.clear()
            while e.getprevious() is not None:
                del e.getparent()[0]
    with _gz.open(output, 'wt') as f:
        json.dump(index, f)
    return len(index)


def load_term_index(path):
    import gzip as _gz
    with _gz.open(path, 'rt') as f:
        return json.load(f)
