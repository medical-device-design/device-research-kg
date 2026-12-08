"""Curated device phrase lexicon (title/abstract/keywords) with context rules.

Patterns favour specific multi-word device phrases. Ambiguous single words
("device", "system", "model", "equipment", "laser", "electrode", "sensor") are
either absent or only matched inside a device-specific phrase.
"""
import re

# (label, category, weight, regex). Weights are summed by detect.py.
PATTERNS = [
    # general / regulatory
    ('medical device', 'general_equipment', 3.0, r'medical[- ]devices?|medical equipment|implantable (?:medical )?devices?'),
    ('regulatory clearance', 'regulatory_safety', 3.0, r'510\s?\(k\)|premarket (?:notification|approval)|pre-market approval|de novo (?:classification|request|pathway|authori[sz]ation)|humanitarian device exemption|FDA[- ](?:cleared|approved device|clearance|authori[sz]ed)|cleared by the (?:US )?(?:FDA|Food and Drug Administration)|CE[- ]mark(?:ed|ing)?|EU MDR|medical device regulation|unique device identifi'),
    ('device failure/recall', 'regulatory_safety', 3.0, r'device (?:failure|malfunction|recall|safety|complication|related (?:complication|adverse)|migration|explant)|MAUDE|manufacturer and user facility|field safety notice|lead fracture|lead failure'),
    ('software as a medical device', 'software_ai', 3.0, r'software as a medical device|(?-i:\bSaMD\b)|digital therapeutics?|prescription digital|software-based medical'),
    # AI / software (needs clinical object; scored with context in detect.py)
    ('AI diagnostic', 'software_ai', 1.5, r'(?:deep[- ]learning|machine[- ]learning|artificial intelligence|convolutional neural network|(?-i:\bAI\b))[- ](?:based |assisted |driven |enabled )?(?:algorithm|model|system|tool|software|detection|diagnos\w*|triage|screening|segmentation|classifier|reader)'),
    ('computer-aided detection', 'software_ai', 2.5, r'computer[- ]aided (?:detection|diagnosis)|(?-i:\bCAD[ex]?\b) system|clinical decision support (?:system|software|tool)'),
    ('mobile health app', 'digital_health', 2.0, r'(?:mobile|smartphone|mHealth|digital health) (?:app|application)s?|smartphone[- ]based|app-based (?:intervention|monitoring)'),
    # cardiovascular / rhythm
    ('stent', 'cardiovascular', 3.0, r'\bstent(?:s|ed|ing)?\b|drug[- ]eluting|bioresorbable scaffold|flow diverter'),
    ('pacemaker/ICD', 'cardiac_rhythm', 3.0, r'pacemakers?|implantable cardioverter|defibrillators?|(?-i:\bICDs?\b)(?![-\s]?\d)|cardiac resynchronization|(?-i:\bCRT-[DP]\b)|leadless pacing|wearable cardioverter'),
    ('heart valve device', 'cardiovascular', 3.0, r'(?-i:\bTAV[IR]\b)|transcatheter (?:aortic|mitral|tricuspid|pulmonary) valve|prosthetic (?:heart )?valve|mechanical (?:heart )?valve|bioprosthe\w+|MitraClip|valve-in-valve|annuloplasty ring'),
    ('mechanical circulatory support', 'cardiovascular', 3.0, r'ventricular assist device|(?-i:\b[LRB]VADs?\b)|Impella|intra-?aortic balloon pump|(?-i:\bIABP\b)|(?-i:\bECMO\b)|extracorporeal membrane oxygenation|total artificial heart'),
    ('structural heart occluder', 'cardiovascular', 3.0, r'left atrial appendage (?:occlu|closure)|Watchman|septal occluder|PFO closure device|vascular closure device'),
    ('catheter', 'catheter', 2.0, r'catheters?\b|cannula(?:e|s)?\b|central (?:venous )?line|(?-i:\bPICC\b)|guidewires?|introducer sheath'),
    ('angioplasty/endovascular device', 'cardiovascular', 2.5, r'balloon (?:angioplasty|catheter|dilat\w+)|drug[- ]coated balloon|endovascular (?:aneurysm repair|stent|graft|device)|(?-i:\bEVAR\b)|stent[- ]graft|thrombectomy device|stent retriever|embolic protection|coils? emboli[sz]ation|vena cava filter'),
    ('ablation system', 'ablation', 2.5, r'(?:radiofrequency|cryo|pulsed field|laser|microwave) ablation|ablation catheter|cryoballoon|HIFU|high-intensity focused ultrasound'),
    # neuro
    ('neurostimulation', 'neurostimulation', 3.0, r'neuromodulation|temporal interference stimulation|transcranial (?:alternating current|focused ultrasound|photobiomodulation) stimulation|transcranial focused ultrasound|electrical (?:nerve |muscle )?stimulation|electrical stimulat\w+ (?:device|therapy)|deep brain stimulat\w*|(?-i:\bDBS\b)|spinal cord stimulat\w*|vagus nerve stimulat\w*|neurostimulat\w*|neuromodulation device|sacral (?:nerve|neuro)\w* (?:stimulat|modulat)\w*|hypoglossal nerve stimulat\w*|responsive neurostimulation|cochlear implants?|brain[- ]computer interface|transcranial (?:magnetic|direct current) stimulation|(?-i:\bTMS\b)|\btDCS\b|(?-i:\bTENS\b)'),
    # respiratory / renal / extracorporeal
    ('mechanical ventilation', 'respiratory', 2.0, r'mechanical(?:ly)? ventilat\w+|ventilators?\b|non-?invasive ventilation|(?-i:\bNIV\b)|(?-i:\bCPAP\b)|(?-i:\bBiPAP\b)|high[- ]flow nasal|positive airway pressure|endotracheal tube|tracheostomy tube|oxygen concentrator|nebuli[sz]er|inhaler device|spacer device'),
    ('dialysis', 'dialysis_renal', 2.5, r'h(?:a)?emodialy\w+|dialy[sz](?:er|ers|ate)|peritoneal dialysis|continuous renal replacement|(?-i:\bCRRT\b)|h(?:a)?emo(?:dia)?filtration|arteriovenous (?:fistula|graft)|dialysis (?:catheter|access|machine)'),
    # surgery / robotics
    ('robotic surgery', 'robotic_computer_surgery', 3.0, r'robot(?:ic)?[- ]assist\w*|robotic (?:surgery|surgical|system|platform|arm|approach|-assisted)|da Vinci|surgical robot\w*|computer[- ]assisted (?:surgery|navigation)|navigation system|image[- ]guided surgery'),
    ('surgical device', 'surgical', 2.0, r'surgical (?:mesh|stapler|staples|instrument|device|clips?|sealant|drain)|\bstaplers?\b|hernia mesh|mesh (?:repair|fixation|implant)|sutures?\b|tissue expanders?|electrosurgical|harmonic scalpel|vessel sealing|trocars?|laparoscopes?|endoscopes?'),
    ('wound device', 'wound_care', 2.0, r'negative[- ]pressure wound|wound (?:dressing|vac)|(?-i:\bNPWT\b)|hydrocolloid dressing|skin substitute'),
    # implants / orthopedics / dental / ophthalmic / hearing
    ('implant', 'implant_prosthesis', 2.5, r'\bimplants?\b|\bimplanted (?:device|system|lead|pump|port|electrode)|implantable\b|\bexplant\w*|breast implants?|penile prosthes\w+|artificial urinary sphincter|intrauterine devices?|(?-i:\bIUDs?\b)'),
    ('joint replacement', 'orthopedic', 3.0, r'(?:total|partial|unicompartmental|reverse) (?:knee|hip|shoulder|ankle|elbow|joint) (?:arthroplasty|replacement)|(?-i:\b[TU]KA\b)|(?-i:\bTHA\b)|arthroplast\w+|prosthes[ie]s\b|prosthetic (?:joint|limb|knee|hip)|femoral (?:component|stem)|acetabular (?:cup|component)|polyethylene (?:liner|insert|wear)'),
    ('orthopedic fixation', 'orthopedic', 2.5, r'pedicle screws?|bone screws?|intramedullary nail\w*|locking plate|plate fixation|external fixat\w+|interbody (?:cage|fusion device)|spinal (?:cage|implant|instrumentation)|bone anchor|suture anchor|K-wires?|Kirschner wire'),
    ('prosthetics/orthotics', 'rehabilitation', 2.5, r'prosthetic (?:socket|foot|hand|arm|leg)|lower[- ]limb prosthes\w+|upper[- ]limb prosthes\w+|exoskeleton|orthos[ie]s\b|orthotic device|wheelchairs?|hearing aids?|assistive device'),
    ('dental device', 'dental', 2.0, r'dental implants?|orthodontic (?:appliance|aligner|bracket|wire)|clear aligners?|dentures?\b|zirconia crown|endodontic file|intraoral scanner'),
    ('ophthalmic device', 'ophthalmic', 2.5, r'intraocular lens\w*|(?-i:\bIOLs?\b)|contact lens\w*|keratoprosthes\w+|glaucoma drainage device|minimally invasive glaucoma surgery|(?-i:\bMIGS\b)|retinal prosthes\w+|excimer laser|femtosecond laser'),
    # diabetes / infusion / monitoring / wearables
    ('diabetes device', 'monitoring_wearable', 3.0, r'continuous glucose monitor\w*|(?-i:\bCGMs?\b)|flash glucose monitor\w*|insulin pumps?|closed[- ]loop (?:insulin|system)|artificial pancreas|automated insulin delivery|glucose meters?|glucometers?'),
    ('infusion device', 'infusion_drug_delivery', 2.5, r'infusion pumps?|syringe pumps?|implantable (?:drug )?pumps?|intrathecal pump|auto-?injectors?|prefilled syringe|microneedle (?:patch|array)|drug delivery device'),
    ('wearable/monitoring', 'monitoring_wearable', 2.0, r'wearable (?:device|sensor|monitor|technology|ECG|biosensor)|wearables\b|smartwatch\w*|fitness tracker|accelerometer-based|pulse oximet\w+|Holter|ambulatory (?:ECG|blood pressure) monitor\w*|implantable loop recorder|remote (?:patient )?monitoring|telemonitoring|blood pressure monitors?|patch monitor'),
    # imaging and radiation (device-dependent techniques; lower weight)
    ('imaging modality', 'imaging', 1.0, r'magnetic resonance imaging|(?-i:\bMRI\b)|computed tomography|(?-i:\bCT\b)(?: scan| imaging| angiography)?|positron emission tomography|(?-i:\bPET\b)|ultrasonograph\w*|ultrasound\b|echocardiograph\w*|optical coherence tomography|(?-i:\bOCT\b)|mammograph\w*|tomosynthesis|fluoroscop\w*|radiograph\w*|\bX-ray\b|angiograph\w*|scintigraph\w*|(?-i:\bSPECT\b)|elastograph\w*'),
    ('imaging equipment', 'imaging_radiation', 2.5, r'(?:MRI|MR|CT|PET|SPECT|ultrasound|x-ray) (?:scanner|system|device|unit|equipment|probe|transducer|detector)s?|photon[- ]counting|cone[- ]beam CT|(?-i:\bCBCT\b)|scanners?\b|transducers?\b|gamma camera|image quality|radiation dose|dose reduction|point[- ]of[- ]care ultrasound|(?-i:\bPOCUS\b)|handheld ultrasound|capsule endoscop\w*|linear accelerator|proton therapy system|brachytherapy (?:source|applicator)'),
    ('endoscopy', 'endoscopy', 1.5, r'endoscop\w+|colonoscop\w+|bronchoscop\w+|cystoscop\w+|duodenoscop\w+|laparoscop\w+|arthroscop\w+|hysteroscop\w+'),
    # in-vitro diagnostics
    ('IVD test', 'diagnostic_ivd', 2.5, r'point[- ]of[- ]care (?:test\w*|assay|device|diagnostic\w*)|rapid (?:antigen|diagnostic|molecular|point-of-care) tests?|lateral[- ]flow|home (?:test\w*|use test)|self-test\w*|in vitro diagnostic|companion diagnostic|test kits?|diagnostic (?:kit|device|platform|assay)s?|(?:automated|hematology|chemistry|blood gas|immunoassay) analy[sz]ers?|GeneXpert|cartridge-based|multiplex (?:PCR )?panel|syndromic panel'),
    ('IVD performance', 'diagnostic_ivd', 1.5, r'(?:analytical|clinical) (?:sensitivity|specificity|performance)|limit of detection|diagnostic accuracy|assay performance|immunoassays?|ELISA kits?'),
    ('biosensor', 'diagnostic_ivd', 1.5, r'diagnostic (?:system|test)s? for|biosensors?|electrochemical sensor for (?:glucose|lactate|biomarker)|lab-on-a-chip|microfluidic (?:device|chip|platform)'),
    # other devices
    ('laser therapy device', 'laser', 1.5, r'laser (?:therapy|treatment|photocoagulation|lithotripsy|ablation|resurfacing)|photobiomodulation|low-level laser|Nd:YAG|CO2 laser|diode laser|holmium laser'),
    ('energy-based therapy', 'electromedical', 2.0, r'lithotript\w+|shock ?wave (?:therapy|lithotripsy)|radiofrequency (?:device|energy|treatment)|electroporation device|hyperthermia system|electroconvulsive'),
    ('contraceptive/barrier', 'implant_prosthesis', 1.5, r'condoms?\b|diaphragm device|vaginal ring|contraceptive (?:implant|device)'),
    ('protective equipment', 'protective', 1.0, r'personal protective equipment|(?-i:\bPPE\b)|N95|surgical masks?|respirators?\b'),
]

# Signals that the text is not about clinical/medical use (materials science, physics, ecology...).
NON_CLINICAL = re.compile(
    r'solar cells?|photovoltaic|perovskite|batter(?:y|ies)|supercapacitor|lithium[- ]ion|transistor|semiconductor device|'
    r'optoelectronic|photonic|thin films?|nanowires?|catalys[ti]|electrocatal|wastewater|aquifer|soil\b|groundwater|'
    r'crop|plant growth|seeds?\b|fisher(?:y|ies)|forest|timber|climate|power grid|vehicle|aircraft|satellite|spacecraft|'
    r'quantum (?:dot|computing)|qubit|laser cladding|welding|alloy\b|corrosion|polymer electrolyte|dielectric|'
    r'ferroelectric|magnetometer|interferometr|spectrometer calibration|astronom|galax|black hole|telescope|'
    r'facile synthesis|nanospheres|nanosheets|density functional|molecular dynamics simulation|non-hermitian|'
    r'robot autonomy|autonomous robots?|mobile robots?|industrial robots?|painting|artwork|archaeolog', re.I)
CLINICAL = re.compile(
    r'patients?|clinical|hospital|surgery|surgical|therap(?:y|eutic)|treatment|diagnos\w+|disease|syndrome|'
    r'infant|children|adults?|women|men\b|cohort|trial|outpatient|inpatient|physician|nurs(?:e|ing)|medical|health', re.I)

COMPILED = [(label, cat, w, re.compile(rx, re.I)) for label, cat, w, rx in PATTERNS]
# Combination cues (applied in detect.py): imaging/AI terms become device evidence only with evaluation/clinical context.
AI_TERM = re.compile(r'deep[- ]learning|machine[- ]learning|artificial intelligence|neural networks?|(?-i:\bAI\b)|classifiers?|computer[- ]aided|radiomics', re.I)
DIAG_CONTEXT = re.compile(r'diagnos\w*|screening|triage|detection of|segmentation|classification of|prognos\w*|clinical decision', re.I)
EVAL_CUE = re.compile(r'diagnostic (?:accuracy|performance|yield)|accuracy|agreement|reliability|reproducib\w+|consisten\w+|inter-?observer|'
                      r'intra-?observer|sensitivity and specificity|image quality|protocol|volumetr\w+|automated|quantitative|comparison of|versus|validation', re.I)


def matches(text):
    """Yield (label, category, weight) for each curated pattern present in text (once per label)."""
    if not text:
        return
    for label, cat, w, rx in COMPILED:
        if rx.search(text):
            yield label, cat, w


def _split_top(rx):
    parts, depth, cur, i = [], 0, '', 0
    while i < len(rx):
        c = rx[i]
        if c == '\\':
            cur += rx[i:i + 2]
            i += 2
            continue
        if c == '(':
            depth += 1
        elif c == ')':
            depth -= 1
        if c == '|' and depth == 0:
            parts.append(cur)
            cur = ''
        else:
            cur += c
        i += 1
    parts.append(cur)
    return parts


def _anchor(alt):
    """Leading literal (lowercased) that every match of this alternative must contain, or None."""
    a = alt
    while True:
        for pre in ('(?-i:', '\\b'):
            if a.startswith(pre):
                a = a[len(pre):]
                break
        else:
            break
    m = re.match(r'[A-Za-z0-9][A-Za-z0-9 \-]*', a)
    if not m:
        return None
    lit = m.group(0)
    rest = a[m.end():]
    if rest[:1] in ('?', '*', '{'):
        lit = lit[:-1]
    lit = lit.split('-')[0] if '-' in lit and rest[:1] == '' else lit
    lit = lit.rstrip(' -')
    return lit.lower() if len(lit) >= 3 else None


ANCHORS = []
for _label, _cat, _w, _rx in PATTERNS:
    _anchors = [_anchor(a) for a in _split_top(_rx)]
    ANCHORS.append(None if any(x is None for x in _anchors) else sorted(set(_anchors)))


def candidates(lower_text):
    """Indexes of COMPILED patterns whose literal anchors occur in the (lowercased) text."""
    return [i for i, anchors in enumerate(ANCHORS) if anchors is None or any(x in lower_text for x in anchors)]
