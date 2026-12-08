"""In-vitro and biomedical extraction for device literature (curated, explainable, evidence per match).

What the pubmed-scraper `in_vitro` topic contains: papers indexed with a device ("Equipment and Supplies" MeSH major
topic) AND "in vitro" in title/abstract or the In Vitro Techniques MeSH. That is mostly bench / biocompatibility /
materials / in-vitro diagnostic work, so the extraction targets:

  study models   in vitro, in vivo, ex vivo, in silico, clinical (what kind of evidence the paper reports)
  endpoints      in-vitro test endpoints and the assay names that support them (cytotoxicity via MTT/CCK-8/LDH ...)
  standards      test standards cited in text (ISO 10993-5, ASTM F2129, CLSI EP17 ...)
  materials      curated biomaterial terms (titanium, PEEK, hydroxyapatite, GelMA ...) with MeSH UIs resolved from the
                 MeSH descriptor file at resource-build time (never typed from memory), plus PubTator3 chemicals whose
                 MeSH descriptor lies in tree D25 (Biomedical and Dental Materials)
Diseases, genes/biomarkers, species, cell lines and their relations come from PubTator3 (normalized IRIs only).
Text itself is never stored: only labels, locations and identifiers.
"""
import re

EXTRACTOR_VERSION = '2.5'   # 2.5: identifier case/supplement/resolution fixes, reference-list FDA citations, derived MAUDE matches

STUDY_MODELS = [
    ('in_vitro', r'(?i:\bin[\s-]?vitro\b)'),
    ('in_vivo', r'(?i:\bin[\s-]?vivo\b|\banimal (?:model|study|experiment)s?\b)'),
    ('ex_vivo', r'(?i:\bex[\s-]?vivo\b|\bcadaver(?:ic)?\b)'),
    ('in_silico', r'(?i:\bin[\s-]?silico\b|\bfinite[\s-]element\b|\bcomputational fluid dynamics\b)|\bCFD\b'),
]
# MeSH descriptor names (from the record) that imply a study model
MESH_MODELS = {'In Vitro Techniques': 'in_vitro', 'Finite Element Analysis': 'in_silico', 'Computer Simulation': 'in_silico',
               'Cadaver': 'ex_vivo'}
# narrative/systematic reviews report no measurements of their own: no study-model or endpoint claims for them
REVIEW_PUBTYPES = {'Review', 'Systematic Review', 'Meta-Analysis', 'Scoping Review', 'Narrative Review'}
CLINICAL_PUBTYPES = {'Clinical Trial', 'Randomized Controlled Trial', 'Clinical Study', 'Controlled Clinical Trial',
                     'Clinical Trial, Phase I', 'Clinical Trial, Phase II', 'Clinical Trial, Phase III', 'Clinical Trial, Phase IV',
                     'Observational Study', 'Multicenter Study'}

# endpoint slug -> (label, [(assay/term label, regex)])
ENDPOINTS = {
    'cytotoxicity': ('Cytotoxicity / cell viability', [
        ('MTT assay', r'\bMTT\b'), ('MTS assay', r'\bMTS assay'), ('CCK-8 assay', r'\bCCK[\s-]?8\b|cell counting kit[\s-]?8'),
        ('XTT assay', r'\bXTT\b'), ('alamarBlue/resazurin', r'alamar\s?blue|\bresazurin\b'), ('LDH release', r'\bLDH\b|lactate dehydrogenase release'),
        ('live/dead staining', r'live\s?/\s?dead'), ('cytotoxicity', r'\bcytotoxic(?:ity)?\b'), ('cell viability', r'\bcell viability\b'),
        ('cytocompatibility', r'\bcytocompatib\w*|\bin vitro biocompatib\w*'), ('apoptosis assay', r'\bapoptosis\b|\bapoptotic\b'),
        ('cell death / necrosis', r'\bcell death\b|\bnecrosis\b'), ('toxicity', r'\bnon[\s-]?toxic\b|\btoxicity\b|\b(?:EC|cell) viability\b|\bviability\b'),
        ('biocompatibility (in vitro statement)', r'\b(?:good|excellent|favou?rable|high|satisfactory|superior|great|outstanding|enhanced|improved|acceptable) (?:in vitro )?(?:bio|cyto|hemo)compatib\w*|\bbiocompatib\w+ (?:was|were|of the|test\w*|assessment|evaluation|assays?|studies)\b'),
        ('ISO 10993-5', r'ISO\s?10993[\s-]5\b')]),
    'hemocompatibility': ('Hemocompatibility', [
        ('hemolysis', r'\bha?emoly(?:sis|tic)\b'), ('hemocompatibility', r'\bha?emocompatib\w*|\bblood compatib\w*'),
        ('platelet adhesion/activation', r'\bplatelet (?:adhesion|activation|aggregation)\b'), ('thrombogenicity', r'\bthrombogenic\w*'),
        ('coagulation time', r'\b(?:APTT|aPTT|activated partial thromboplastin|prothrombin time)\b'),
        ('complement activation', r'\bcomplement activation\b'), ('ISO 10993-4', r'ISO\s?10993[\s-]4\b')]),
    'antimicrobial': ('Antibacterial / antimicrobial activity', [
        ('antibacterial activity', r'\banti[\s-]?bacterial\b|\bbactericidal\b'), ('antimicrobial activity', r'\banti[\s-]?microbial\b'),
        ('antifungal activity', r'\banti[\s-]?fungal\b'), ('inhibition zone', r'\b(?:zone of inhibition|inhibition zones?)\b'),
        ('bacterial adhesion', r'\bbacterial (?:adhesion|colonization)\b'), ('colony-forming units', r'\bcolony[\s-]forming units?\b|\bCFUs?\b')]),
    'biofilm': ('Biofilm formation', [('biofilm', r'\bbiofilms?\b')]),
    'osteogenic': ('Osteogenic differentiation / mineralization', [
        ('osteogenic differentiation', r'\bosteogen(?:ic|esis)\b'), ('alkaline phosphatase activity', r'\balkaline phosphatase\b|\bALP\b'),
        ('Alizarin Red staining', r'\balizarin red\b'), ('mineralization', r'\b(?:bio)?minerali[sz]ation\b'), ('osteoblast response', r'\bosteoblast(?:s|ic)?\b'),
        ('osseointegration', r'\bosseointegration\b'), ('apatite formation', r'\bapatite[\s-]forming|apatite formation\b')]),
    'cell_adhesion_proliferation': ('Cell adhesion / proliferation', [
        ('cell adhesion', r'\bcell(?:ular)? (?:adhesion|attachment)\b|\b(?:cells?|ECs?|endothelial\w*|fibroblasts?|osteoblasts?|MSCs?|stem cells?|keratinocytes?|chondrocytes?|myoblasts?|HUVECs?)(?: \w+){0,3} (?:adhesion|attachment|spreading|infiltration|recruitment|growth)\b|\badhesion and proliferation\b'),
        ('cell proliferation', r'\bcell(?:ular)? proliferation\b|\bproliferat\w+'),
        ('cell spreading', r'\bcell spreading\b'), ('cell migration', r'\bcell migration\b|\bscratch (?:assay|wound)\b')]),
    'inflammation_immune': ('Inflammatory / immune response', [
        ('macrophage polarization', r'\bmacrophage (?:polari[sz]ation|response|activation)\b|\bM1\b.{0,20}\bM2\b'),
        ('cytokine release', r'\bcytokines?\b|\bTNF[\s-]?(?:α|alpha|a)\b|\bIL[\s-]?(?:1β|1b|6|8|10)\b'),
        ('inflammatory response', r'\binflammatory (?:response|cytokines?|markers?|factors?|reaction)\b|\banti[\s-]?inflammatory\b|\bpro[\s-]?inflammatory\b|\bimmunomodulat\w+|\bmacrophages?\b|\bimmune response\b'), ('foreign body response', r'\bforeign[\s-]body (?:response|reaction)\b')]),
    'genotoxicity': ('Genotoxicity', [('genotoxicity', r'\bgenotoxic\w*'), ('comet assay', r'\bcomet assay\b'), ('Ames test', r'\bAmes test\b'),
                                      ('micronucleus test', r'\bmicronucle(?:us|i) (?:test|assay)\b')]),
    'sensitization_irritation': ('Sensitization / irritation', [('sensitization', r'\bsensiti[sz]ation\b'), ('irritation', r'\birritation\b')]),
    'mechanical': ('Mechanical / bench performance', [
        ('tensile testing', r'\btensile (?:strength|test\w*|properties)\b'), ('compressive testing', r'\bcompressive (?:strength|test\w*|modulus)\b'),
        ('flexural testing', r'\bflexural (?:strength|modulus|test\w*)\b'), ('fatigue testing', r'\bfatigue\b'),
        ('elastic modulus', r"\b(?:elastic|young'?s) modulus\b"), ('hardness', r'\b(?:micro|nano|vickers )?hardness\b'),
        ('fracture resistance', r'\bfracture (?:toughness|resistance|strength|load)\b'), ('bond strength', r'\b(?:shear |tensile |micro-?tensile )?bond strength\b'),
        ('wear testing', r'\bwear (?:test\w*|rate|resistance|behaviou?r)\b'), ('pull-out / insertion torque', r'\bpull[\s-]?out\b|\binsertion torque\b'),
        ('bench testing', r'\bbench(?:top)?[\s-](?:test\w*|model|study)\b'), ('burst pressure', r'\bburst pressure\b'),
        ('radial force', r'\bradial (?:force|strength)\b'), ('stiffness', r'\bstiffness\b|\brigidity\b'),
        ('load to failure', r'\b(?:load(?:ed|ing)? (?:to|until) (?:failure|fracture)|failure loads?|maximum loads?|ultimate loads?|load[\s-]bearing capacity|fracture loads?)\b'),
        ('retention force', r'\bretenti(?:on|ve) (?:force|strength|values?)\b|\bpull[\s-]off\b'), ('push-out bond strength', r'\bpush[\s-]out\b'),
        ('removal / reverse torque', r'\b(?:removal|reverse|loosening|tightening) torque\b|\bscrew loosening\b|\btorque (?:loss|values?)\b'),
        ('strength (general)', r'\bmechanical (?:properties|strength|performance|behaviou?r|testing)\b|\bstrength\b'),
        ('deformation / displacement', r'\b(?:deformation|displacement|deflection|micromotion)\b'), ('stress distribution', r'\bstress distribution\b|\bvon mises\b'),
        ('toughness / elongation', r'\btoughness\b|\belongation at break\b|\bductility\b')]),
    'dimensional_accuracy': ('Dimensional accuracy / fit', [
        ('marginal / internal fit', r'\b(?:marginal|internal) (?:fit|gap|adaptation|discrepanc\w+)\b|\bmisfit\b'), ('trueness / precision', r'\btrueness\b'),
        ('dimensional accuracy', r'\bdimensional (?:accuracy|stability|changes?|deviations?)\b|\b(?:printing|scanning|milling|fabrication) accuracy\b'),
        ('deviation / discrepancy', r'\b(?:root mean square|RMS) (?:error|deviation)\b|\b(?:3D|three-dimensional|linear|angular) deviations?\b'),
        ('accuracy of digital scans / impressions', r'\baccuracy of (?:the )?(?:digital |intraoral |conventional )?(?:scans?|scanners?|impressions?|models?|implant positions?)\b')]),
    'angiogenesis': ('Angiogenesis / vascularization', [('angiogenesis', r'\bangiogen\w*|\bvasculari[sz]ation\b'), ('tube formation assay', r'\btube formation\b')]),
    'wound_healing': ('Wound healing', [('wound healing', r'\bwound (?:healing|closure|repair)\b')]),
    'oxidative_stress': ('Oxidative stress / antioxidant activity', [('antioxidant activity', r'\bantioxidant\w*'),
                                                                      ('reactive oxygen species', r'\breactive oxygen species\b|\bROS\b(?! ?\d)'),
                                                                      ('oxidative stress', r'\boxidative stress\b')]),
    'corrosion_degradation': ('Corrosion / degradation', [
        ('corrosion', r'\bcorrosion\b'), ('degradation', r'\b(?:bio)?degradation (?:rate|behaviou?r|profile|products?|tests?|studies)\b|\bdegradab\w+|\bin vitro degradation\b|\b(?:weight|mass) loss\b|\b(?:bio)?degrad(?:ed|es|ing)\b'),
        ('ion release', r'\bion release\b|\b(?:nickel|metal) ion\w*\b'), ('simulated body fluid', r'\bsimulated body fluid\b|\bSBF\b')]),
    'drug_release': ('Drug / agent release', [('drug release', r'\b(?:drug|antibiotic|controlled|sustained|prolonged|burst|cumulative|on[\s-]demand|sequential|ion) release\b|\brelease (?:of|rates?|behaviou?r)\b|\breleased\b'),
                                              ('release kinetics', r'\brelease (?:kinetics|profile)\b'), ('elution', r'\belut(?:ion|ing)\b')]),
    'surface_characterization': ('Surface / material characterization', [
        ('scanning electron microscopy', r'\bscanning electron microscop\w*|\bSEM\b'), ('contact angle', r'\bcontact angle\b|\bwettability\b'),
        ('surface roughness', r'\bsurface roughness\b|\bprofilometr\w*'), ('XPS', r'\bXPS\b|x-ray photoelectron'),
        ('FTIR', r'\bFT-?IR\b|fourier[\s-]transform infrared'), ('XRD', r'\bXRD\b|x-ray diffraction'), ('AFM', r'\bAFM\b|atomic force microscop\w*'),
        ('surface morphology / topography', r'\bsurface (?:morpholog\w+|topograph\w+|characteri[sz]ation|properties|chemistry|energy)\b'),
        ('protein adsorption', r'\bprotein adsorption\b'), ('hydrophilicity / microstructure', r'\bhydrophilic\w*|\bhydrophobic\w*|\bmicrostructur\w+|\bsurface morpholog\w+|\bzeta potential\b|\bcrystallin\w+'), ('coating adhesion / thickness', r'\bcoating (?:adhesion|thickness|stability)\b')]),
    'physicochemical': ('Physicochemical properties', [
        ('swelling', r'\bswell\w*'), ('particle size', r'\bparticle size\b|\bsize distribution\b|\bencapsulation efficiency\b|\bloading capacity\b'), ('water sorption / solubility', r'\bwater (?:sorption|solubility|uptake|absorption)\b|\bsorption and solubility\b'),
        ('porosity', r'\bporosity\b|\bpore size\b'), ('degree of conversion', r'\bdegree of (?:conversion|polymeri[sz]ation)\b|\bpolymeri[sz]ation shrinkage\b'),
        ('viscosity / rheology', r'\bviscosity\b|\brheolog\w+'), ('radiopacity', r'\bradiopacit\w+'), ('setting time', r'\bsetting time\b'),
        ('flow / film thickness', r'\bfilm thickness\b|\bflowability\b'), ('thermal properties', r'\bthermal (?:stability|conductivity|properties|expansion)\b|\bheat generation\b|\btemperature rise\b'),
        ('pH change', r'\bpH (?:changes?|values?|variation)\b'), ('shrinkage', r'\bshrinkage\b')]),
    'optical_color': ('Color / optical properties', [
        ('color stability / change', r'\bcolou?r (?:stability|change|difference|changes|alteration)\b|\bΔE\b|\bdiscolou?ration\b'),
        ('staining', r'\bstainability\b|\bstaining (?:resistance|susceptibility)\b|\bstain (?:resistance|removal)\b'),
        ('translucency / gloss', r'\btranslucen\w+|\bgloss\b|\bopalescen\w+|\bwhiteness\b|\boptical properties\b')]),
    'sealing_leakage': ('Sealing / leakage', [
        ('microleakage', r'\bmicro[\s-]?leakage\b|\bnanoleakage\b'), ('sealing ability', r'\bseal(?:ing)? (?:ability|capacity|quality)\b'),
        ('dye / bacterial penetration', r'\b(?:dye|bacterial|fluid) (?:penetration|leakage|infiltration)\b'), ('leak tightness', r'\bleak(?:age)? (?:rate|test\w*|tightness)\b')]),
    'electrical': ('Electrical properties', [
        ('electrical conductivity', r'\bconductiv\w+|\belectroactiv\w+|\bpiezoelectric\w*'), ('impedance', r'\bimpedance\b'),
        ('charge storage / injection', r'\bcharge (?:storage|injection)\b'), ('stimulation / recording performance', r'\b(?:stimulation|recording) (?:performance|threshold|quality)\b')]),
    'flow_hemodynamics': ('Flow / hemodynamic bench model', [
        ('mock circulation loop', r'\bmock (?:circulat\w*|loop)\b|\bflow loop\b'), ('particle image velocimetry', r'\bparticle image velocimetry\b|\bPIV\b'),
        ('pulsatile flow model', r'\bpulsatile flow\b'), ('hemodynamics', r'\bha?emodynamic\w*')]),
    'imaging_performance': ('Imaging performance', [('image quality', r'\bimage quality\b|\bimage resolution\b|\bspatial resolution\b'),
                                                 ('dosimetry / dose', r'\bdosimetr\w*|\b(?:radiation|absorbed|effective) dose\b'),
                                                 ('artifacts', r'\bartifacts?\b|\bartefacts?\b'), ('signal / contrast to noise', r'\b(?:signal|contrast)[\s-]to[\s-]noise\b|\bSNR\b|\bCNR\b')]),
    'diagnostic_accuracy': ('Diagnostic accuracy', [
        ('sensitivity/specificity', r'\bsensitivity\b.{0,60}\bspecificity\b'), ('diagnostic accuracy', r'\bdiagnostic accuracy\b'),
        ('ROC / AUC', r'\bROC\b|\breceiver operating characteristic\b|\bAUC\b|\barea under the curve\b'),
        ('predictive value', r'\b(?:positive|negative) predictive value\b|\bPPV\b|\bNPV\b')]),
    'analytical_performance': ('Analytical performance (IVD)', [
        ('limit of detection', r'\blimits? of (?:detection|quantification)\b|\bLOD\b|\bLOQ\b|\bdetection limit\b'),
        ('linearity / dynamic range', r'\blinear(?:ity| range)\b|\bdynamic range\b'), ('precision / reproducibility', r'\b(?:intra|inter)[\s-]?assay\b|\bcoefficient of variation\b|\brepeatability\b'),
        ('interference / cross-reactivity', r'\binterference\b|\bcross[\s-]?reactivity\b'), ('recovery', r'\brecover(?:y|ies) (?:rate|of|was|were)\b'),
        ('measurement agreement / accuracy', r'\bBland[\s-]Altman\b|\bmean absolute (?:relative )?(?:difference|error)\b|\bMARD\b|\bmeasurement accuracy\b|\bagreement\b'),
        ('selectivity / detection range', r'\bselectivity\b|\bdetection range\b|\bcalibration curve\b'),
        ('sensitivity (analytical)', r'\b(?:high|ultra)[\s-]?sensitiv\w+ detection\b|\bsensitivity of \d')]),
    'sterilization_cleaning': ('Sterilization / cleaning / reprocessing', [
        ('sterilization', r'\bsteril(?:i[sz]ation|ity|i[sz]ed)\b'), ('disinfection', r'\bdisinfect\w*'), ('reprocessing', r'\breprocess\w*'),
        ('endotoxin', r'\bendotoxins?\b|\bLAL\b'), ('bioburden', r'\bbioburden\b')]),
}

# Test standards cited in text, normalized as "ISO 10993-5", "ASTM F2129", "CLSI EP17", "IEC 60601-1", "USP <87>"
STANDARD = re.compile(r'\b(?:(ISO)(?:/IEC)?\s?(\d{3,5})(?:[\s-](\d{1,2}))?(?::\s?(?:19|20)\d{2})?'
                      r'|(ASTM)\s?([A-G])\s?(\d{2,4})(?:[\s-](?:\d{2}[a-z]?))?'
                      r'|(CLSI)\s?([A-Z]{1,3})\s?(\d{1,3})(?:-A\d)?'
                      r'|(IEC)\s?(\d{5})(?:-(\d{1,2}(?:-\d{1,2})?))?'
                      r'|(USP)\s?<\s?(\d{2,4})\s?>)')

# curated biomaterials: label -> regex. MeSH UIs are resolved by scripts/build_invitro_vocab.py (exact MeSH term match).
MATERIALS = {
    'titanium': r'(?i:\btitanium\b)|\bTi\b(?![\s-]?\d{2,})', 'titanium alloy': r'\bTi[\s-]?6Al[\s-]?4V\b|\btitanium alloys?\b',
    'stainless steel': r'\bstainless steel\b', 'cobalt-chromium alloy': r'\bcobalt[\s-]chrom\w*|\bCo[\s-]?Cr\b', 'nitinol': r'\bnitinol\b|\bnickel[\s-]titanium\b|\bNiTi\b',
    'magnesium alloy': r'\bmagnesium (?:alloy|scaffold|implant|screw|stent)s?\b|\bMg alloys?\b', 'zinc alloy': r'\bzinc alloys?\b|\bZn alloys?\b', 'tantalum': r'\btantalum\b',
    'zirconia': r'\bzirconia\b|\bzirconium (?:di)?oxide\b', 'alumina': r'\balumina\b|\baluminum oxide\b', 'hydroxyapatite': r'(?i:\bhydroxy\s?apatite\b)|\bHAp\b',
    'tricalcium phosphate': r'(?i:\btricalcium phosphate\b)|[αβ]-?TCP\b', 'calcium phosphate': r'\bcalcium phosphates?\b', 'bioactive glass': r'\bbioactive glass\w*|\bbioglass\b',
    'polyetheretherketone': r'\bPEEK\b|\bpoly(?:ether[\s-]?ether[\s-]?ketone|etheretherketone)\b', 'UHMWPE': r'\bUHMWPE\b|ultra[\s-]high[\s-]molecular[\s-]weight polyethylene',
    'polyethylene': r'\bpolyethylene\b(?! glycol)', 'polymethyl methacrylate': r'\bPMMA\b|\bpoly\s?\(?methyl methacrylate\)?', 'bone cement': r'\bbone cements?\b',
    'silicone': r'\bsilicones?\b', 'polydimethylsiloxane': r'\bPDMS\b|\bpolydimethylsiloxane\b', 'polyurethane': r'\bpolyurethanes?\b|\bPU\b(?= (?:foam|film|scaffold))',
    'polytetrafluoroethylene': r'\bPTFE\b|\bePTFE\b|\bpolytetrafluoroethylene\b', 'polylactic acid': r'\bPLLA\b|\bPDLLA\b|\bPLA\b|\bpoly\s?\(?(?:L-)?lactic acid\)?|\bpolylactide\b',
    'PLGA': r'\bPLGA\b|poly\s?\(?lactic[\s-]co[\s-]glycolic', 'polycaprolactone': r'\bPCL\b|\bpolycaprolactone\b', 'polyethylene glycol': r'\bPEG\b|\bpolyethylene glycol\b',
    'polyvinyl alcohol': r'\bPVA\b|\bpoly\s?\(?vinyl alcohol\)?', 'chitosan': r'\bchitosan\b', 'collagen': r'\bcollagen\b', 'gelatin': r'\bgelatin\b(?! methacr)',
    'gelatin methacryloyl': r'\bGelMA\b|\bgelatin methacryl\w*', 'alginate': r'\balginates?\b', 'silk fibroin': r'\bsilk fibroin\b|\bfibroin\b', 'hyaluronic acid': r'\bhyaluronic acid\b|\bhyaluronan\b',
    'hydrogel': r'\bhydrogels?\b', 'graphene': r'\bgraphene(?: oxide)?\b', 'carbon nanotubes': r'\bcarbon nanotubes?\b|\bCNTs?\b', 'silver nanoparticles': r'\bsilver nanoparticles?\b|\bAgNPs?\b',
    'gold nanoparticles': r'\bgold nanoparticles?\b|\bAuNPs?\b', 'electrospun nanofibers': r'\belectrospun\b|\bnanofib(?:er|re)s?\b',
    'composite resin': r'\b(?:resin[\s-]based )?composite resins?\b|\bresin composites?\b', 'glass ionomer': r'\bglass[\s-]ionomer\b', 'lithium disilicate': r'\blithium disilicate\b',
    'polyester (PET)': r'\bPET\b(?= (?:fabric|graft|mesh|fib))|\bpolyethylene terephthalate\b', 'polypropylene': r'\bpolypropylene\b',
    'decellularized matrix': r'\bdecellulari[sz]ed\b', 'resin cement': r'\bresin(?:[\s-]based)? cements?\b|\bself[\s-]adhesive (?:resin )?cements?\b',
    'polydopamine': r'\bpolydopamine\b|\bPDA coating\b', 'carbon dots': r'\bcarbon (?:quantum )?dots\b|\bCQDs?\b',
    'fibrin': r'\bfibrin (?:glue|sealant|gel|hydrogel|scaffold|matrix)s?\b',
    'copper': r'\bcopper\b|\bCu\b(?=[\s-](?:doped|ions?|nanoparticles?|containing|alloy))', 'magnesium': r'\bmagnesium\b(?! (?:alloy|scaffold|implant|screw|stent))',
    'zinc': r'\bzinc\b(?! (?:alloy|oxide[\s-]eugenol|phosphate cement))', 'mineral trioxide aggregate': r'\bmineral trioxide aggregate\b|\bMTA\b',
    'calcium silicate cement': r'\bcalcium silicate(?:[\s-]based)?(?: cements?| sealers?| materials?)?\b|\bbioceramic sealers?\b|\bBiodentine\b',
    'gutta-percha': r'\bgutta[\s-]?percha\b', 'glass ceramic': r'\bglass[\s-]ceramics?\b|\bfeldspathic (?:ceramic|porcelain)\b|\bleucite\b',
    'polyamide': r'\bpolyamides?\b|\bnylon\b', 'polycarbonate': r'\bpolycarbonate\b', 'cellulose': r'\b(?:bacterial |nano)?cellulose\b',
    'lipid nanoparticles': r'\blipid nanoparticles?\b|\bLNPs?\b|\bliposom(?:e|es|al)\b', 'microbubbles': r'\bmicrobubbles?\b',
    'mesoporous silica': r'\bmesoporous silica\b|\bMSNs?\b', 'iron oxide nanoparticles': r'\biron oxide nanoparticles?\b|\bSPIONs?\b|\bmagnetite nanoparticles?\b',
    'self-assembling peptide': r'\bself[\s-]assembling peptides?\b', '3D-printing resin': r'\b(?:3D[\s-]print(?:ing|ed)|photopolymer|SLA|DLP)\b.{0,40}\bresins?\b',
}
# D25 descriptors that are NOT specific materials: generic classes, drugs/hygiene products, carriers, and one device.
D25_EXCLUDE = {
    'Biomedical and Dental Materials', 'Biocompatible Materials', 'Dental Materials', 'Polymers', 'Alloys', 'Plastics', 'Biopolymers',
    'Resins, Synthetic', 'Smart Materials', 'Coated Materials, Biocompatible', 'Stimuli Responsive Polymers', 'Dental Implants',
    'Dentifrices', 'Toothpastes', 'Mouthwashes', 'Denture Cleansers', 'Fluorides, Topical', 'Sodium Fluoride', 'Tin Fluorides',
    'Acidulated Phosphate Fluoride', 'Cariogenic Agents', 'Cariostatic Agents', 'Pharmaceutical Preparations, Dental', 'Saliva, Artificial',
    'Root Canal Irrigants', 'Liposomes', 'Unilamellar Liposomes', 'Phytosomes', 'Virosomes', 'Nonoxynol', 'Octoxynol', 'Polidocanol',
    'Poloxalene', 'Polysorbates', 'Povidone-Iodine', 'Cholestyramine Resin', 'Colestipol', 'Hexadimethrine Bromide', 'Polyanetholesulfonate',
    'Polyphloretin Phosphate', 'Pyran Copolymer', 'Simethicone', 'Cetomacrogol', 'Microplastics', 'Plant Mucilage'}

_CASE_SENSITIVE = {'mineral trioxide aggregate', 'lipid nanoparticles', 'mesoporous silica', 'iron oxide nanoparticles', 'titanium', 'hydroxyapatite', 'tricalcium phosphate', 'polyurethane', 'polyester (PET)', 'carbon nanotubes', 'carbon dots', 'polydopamine',
                   'polylactic acid', 'polycaprolactone', 'polyethylene glycol', 'polyvinyl alcohol'}

_ASSAY_CS = {'MTT assay', 'XTT assay', 'LDH release', 'SEM', 'scanning electron microscopy', 'XPS', 'FTIR', 'XRD', 'AFM', 'ELISA', 'PCR',
             'qPCR / RT-PCR', 'LAMP', 'CRISPR-based detection', 'ROC / AUC', 'predictive value', 'limit of detection', 'alkaline phosphatase activity',
             'colony-forming units', 'endotoxin', 'immunohistochemistry', 'simulated body fluid', 'cytokine release', 'macrophage polarization',
             'particle image velocimetry', 'coagulation time', 'point-of-care testing', 'reactive oxygen species'}


def _compile(rx, case_sensitive):
    return re.compile(rx) if case_sensitive else re.compile(rx, re.I)


COMPILED_ENDPOINTS = [(slug, label, term, _compile(rx, term in _ASSAY_CS))
                      for slug, (label, terms) in ENDPOINTS.items() for term, rx in terms]
COMPILED_MODELS = [(model, re.compile(rx)) for model, rx in STUDY_MODELS]
COMPILED_MATERIALS = [(label, _compile(rx, label in _CASE_SENSITIVE)) for label, rx in MATERIALS.items()]


def slug(s):
    return re.sub(r'[^a-z0-9]+', '-', s.lower()).strip('-')


def normalize_standard(m):
    g = m.groups()
    if g[0]:
        return f'ISO {g[1]}' + (f'-{g[2]}' if g[2] else '')
    if g[3]:
        return f'ASTM {g[4]}{g[5]}'
    if g[6]:
        return f'CLSI {g[7]}{g[8]}'
    if g[9]:
        return f'IEC {g[10]}' + (f'-{g[11]}' if g[11] else '')
    if g[12]:
        return f'USP <{g[13]}>'
    return None


# assay / instrument / computational METHODS: how something was measured (never a device type or an endpoint)
METHODS = {
    'electron_microscopy': [r'\bscanning electron microscop\w*|\bSEM\b|\btransmission electron microscop\w*|\bTEM\b'],
    'atomic_force_microscopy': [r'\batomic force microscop\w*|\bAFM\b'],
    'micro_ct': [r'\bmicro[\s-]?(?:CT|computed tomography)\b|\b[µμ]CT\b'],
    'spectroscopy': [r'\bFT-?IR\b|fourier[\s-]transform infrared|\bRaman\b|\bXPS\b|x-ray photoelectron|\bEDS\b|\bEDX\b|energy[\s-]dispersive'],
    'x_ray_diffraction': [r'\bXRD\b|x-ray diffraction'],
    'confocal_fluorescence_microscopy': [r'\bconfocal\b|\bfluorescence microscop\w*|\bimmunofluorescen\w*'],
    'elisa_immunoassay': [r'\bELISA\b|enzyme[\s-]linked immunosorbent|\bimmunoassays?\b'],
    'pcr_gene_expression': [r'\b(?:RT-?q?PCR|qPCR|real[\s-]time PCR|quantitative PCR|PCR)\b|\bgene expression\b'],
    'western_blot': [r'\bwestern blot\w*'], 'flow_cytometry': [r'\bflow cytometr\w*'],
    'histology_ihc': [r'\bhistolog\w+|\bimmunohistochem\w*|\bIHC\b|\bH&E\b'],
    'sequencing_omics': [r'\bRNA[\s-]?seq\w*|\btranscriptom\w+|\bproteom\w+|\bsequencing\b'],
    'finite_element_analysis': [r'\bfinite[\s-]element\b|\bFEA\b|\bFEM\b'], 'computational_fluid_dynamics': [r'\bcomputational fluid dynamics\b|\bCFD\b'],
    'universal_testing_machine': [r'\buniversal testing machine\b|\bInstron\b'], 'nanoindentation': [r'\bnano[\s-]?indentation\b'],
    'thermal_analysis': [r'\b(?:DSC|TGA)\b|differential scanning calorimetr\w*|thermogravimetr\w*'],
    'profilometry': [r'\bprofilometr\w*|\boptical profil\w+'],
    'machine_learning': [r'\bmachine learning\b|\bdeep learning\b|\bneural networks?\b|\bartificial intelligence\b'],
}
_METHOD_CS = {'electron_microscopy', 'atomic_force_microscopy', 'micro_ct', 'spectroscopy', 'x_ray_diffraction', 'elisa_immunoassay',
              'pcr_gene_expression', 'histology_ihc', 'finite_element_analysis', 'computational_fluid_dynamics', 'thermal_analysis'}

CELL_LINES = (r'L-?929|MC3T3(?:-E1)?|HaCaT|Caco-?2|Saos-?2|MG-?63|hFOB(?:\s?1\.19)?|NIH[\s/-]?3T3|3T3|RAW\s?264\.7|THP-?1|HepG2|HEK[\s-]?293T?|'
              r'A549|HeLa|MCF-?7|MDA-MB-231|U2OS|SH-SY5Y|PC-?12|C2C12|BALB/c?\s?3T3|V79|Vero|HL-?60|Jurkat|HT-?29|ARPE-?19|EA\.hy926|HMEC-1|'
              r'U-?87|4T1|B16(?:-?F10)?|CT26|HCT116|SW480|H9c2|ATDC5|MLO-Y4|J774(?:A\.1)?|HGF-1|HDF[a-z]?|BEAS-2B|16HBE|Calu-3|HT-?1080')
# experimental systems (MODEL_TYPES in taxonomy.py)
MODEL_TYPE_PATTERNS = {
    'cell_line': [r'\b(?:' + CELL_LINES + r')\b', r'(?i:\bcell lines?\b|\bimmortali[sz]ed\b)'],
    'primary_cells': [r'(?i:\bprimary (?:human |rat |mouse |porcine |bovine )?(?:cells?|cultures?|\w+ cells|fibroblasts|osteoblasts|chondrocytes|keratinocytes|hepatocytes|neurons))',
                      r'(?i:\b(?:mesenchymal|stromal|dental pulp|periodontal ligament|adipose[\s-]derived|bone marrow[\s-]derived|induced pluripotent|embryonic) stem cells?\b)',
                      r'\b(?:h?BM-?MSCs?|hMSCs?|MSCs?|ADSCs?|ASCs|DPSCs?|PDLSCs?|SHED|iPSCs?|hiPSCs?|HUVECs?|PBMCs?|HGFs?|HDFs?|BMSCs?|rBMSCs?)\b',
                      r'(?i:\b(?:human|rat|mouse|murine|porcine|bovine|canine|rabbit) (?:gingival |dermal |periodontal |umbilical vein )?(?:fibroblasts?|osteoblasts?|chondrocytes?|keratinocytes?|endothelial cells?|macrophages|neutrophils|monocytes|platelets|erythrocytes|red blood cells|tenocytes|myoblasts|neurons|astrocytes|hepatocytes))',
                      r'(?i:\bisolated from\b.{0,40}\b(?:donors?|patients?|rats?|mice|pigs?|teeth|tissue)\b)'],
    'microbial_culture': [r'(?i:\b(?:Staphylococcus|Streptococcus|Escherichia|Pseudomonas|Enterococcus|Porphyromonas|Candida|Klebsiella|Acinetobacter|Fusobacterium|Aggregatibacter|Lactobacillus|Actinomyces|Prevotella|Bacillus|Salmonella|Listeria|Proteus|Mycobacterium|Aspergillus)\b)',
                          r'\b(?:S\.|E\.|P\.|C\.|K\.|A\.)\s?(?:aureus|epidermidis|mutans|sanguinis|coli|aeruginosa|gingivalis|albicans|faecalis|pneumoniae|baumannii|nucleatum|actinomycetemcomitans)\b',
                          r'\bMRSA\b|(?i:\bbacterial (?:strains?|cultures?|suspensions?|isolates?)\b|\bbiofilms?\b|\bfungal strains?\b|\bmicroorganisms?\b)'],
    'tissue_model': [r'(?i:\bexplants?\b|\bengineered tissues?\b|\btissue[\s-]engineered\b.{0,30}\b(?:model|construct|equivalent)|\b3D (?:cell )?culture\b|\bthree[\s-]dimensional (?:cell )?cultures?\b|\bspheroids?\b|\borganoids?\b|\b(?:organ|lab)[\s-]on[\s-](?:a[\s-])?chips?\b|\bmicrophysiological\b|\b(?:skin|mucosa|epithelial|cornea\w*) (?:equivalents?|models?)\b|\bco[\s-]?cultures?\b)',
                     r'(?i:\b(?:porcine|bovine|ovine|chicken|(?:micro|mini)?pig) (?:skin|cornea|cartilage|tendon|aorta|arter\w+|veins?|heart|liver|kidney|lung|mucosa|brain|eyes?|tissues?|stomach|colon|intestine)\b|\b(?:excised|harvested|freshly isolated|cadaveric) (?:\w+ ){0,2}(?:tissues?|skin|organs?)\b)'],
    'blood_in_vitro': [r'(?i:\bplatelet (?:aggregation|deposition|adhesion|activation)\b|\banticoagula\w+|\bclotting\b|\bwhole blood\b|\bhuman blood\b|\bfresh(?:ly)? (?:drawn )?blood\b|\bplatelet[\s-]rich plasma\b|\bplatelet[\s-]poor plasma\b|\b(?:red blood cells|erythrocytes)\b|\bhemolysis\b|\bhaemolysis\b|\bblood (?:samples?|contact|flow loop)\b|\bplasma (?:proteins?|samples?)\b)'],
    'simulated_environment': [r'(?i:\bsimulated (?:body|gastric|intestinal|oral|wound|physiological|lung|uterine|vaginal|urine|sweat|saliva)\w*\b|\bSBF\b|\bartificial (?:saliva|urine|sweat|tears|ageing|aging|plasma)\b|\bthermo-?cycl\w+|\bchewing simulat\w+|\bmastication simulat\w+|\b(?:accelerated|artificial|hydrothermal|thermal) (?:ageing|aging)\b|\baged? in\b.{0,30}\b(?:water|saliva|solution)|\bHank\W?s balanced\b|\bHBSS\b|\btooth[\s-]?brushing simulat\w+|\bimmers(?:ed|ion) in\b.{0,40}\b(?:coffee|tea|wine|cola|saliva|solution|fluid|media|medium|buffer|water)\b|\bstorage in (?:water|distilled water)\b|\b(?:immers|incubat|soak)\w*.{0,30}\b(?:PBS|phosphate[\s-]buffered saline)\b|\baccelerated degradation\b)'],
    'bench_test_rig': [r'(?i:\buniversal testing machine\b|\bInstron\b|\bmock (?:circulat\w+|loop)\b|\bflow loop\b|\btest(?:ing)? (?:rig|fixture|setup|bench)\b|\bbench(?:top)?[\s-](?:test\w*|model|study|experiments?)\b|\btypodonts?\b|\bmanikins?\b|\bmannequins?\b|\b(?:wear|joint|hip|knee|spine|spinal|fatigue|chewing) simulators?\b|\bservohydraulic\b|\bin vitro (?:mechanical|biomechanical|flow|benchtop) (?:test\w*|model|study|evaluation)\b|\bbiomechanical (?:test\w*|study|evaluation|analysis)\b|\bload(?:ed|ing) (?:to failure|until (?:failure|fracture))\b|\bcyclic(?:ally)? load\w*|\bpull[\s-]?out (?:test\w*|strength)\b|\btest lungs?\b|\b(?:circulatory|cardiovascular|flow|pulsatile|breathing) simulators?\b|\b(?:cascade|next generation) impactor\b|\bin vitro (?:\w+ )?(?:bladder|flow|airway|vascular|aneurysm) models?\b)'],
    'phantom': [r'(?i:\bphantoms?\b|\b(?:resin|plastic|acrylic|polyurethane|foam|sawbones?|artificial bone|bone[\s-]analog\w*) (?:models?|blocks?|jaws?|mandibles?|maxilla\w*)\b|\banatomical (?:models?|replicas?)\b|\b3D[\s-]printed (?:models?|replicas?)\b|\bsimulation models?\b)'],
    'clinical_specimens': [r'(?i:\b(?:clinical|patient|patients\W?|human) (?:samples?|specimens?|isolates?|swabs?|sera|serum samples?|urine samples?|blood samples?|sputum|biopsies)\b|\b(?:serum|plasma|urine|saliva|sputum|swab|stool|cerebrospinal fluid) samples? (?:from|of|were collected|collected)\b|\bsamples? (?:from|of) (?:\d+ )?(?:patients|participants|subjects|individuals|volunteers)\b)'],
}
# device types (DEVICE_TYPES in taxonomy.py): text patterns + MeSH descriptor names
DEVICE_TYPE_PATTERNS = {
    'dental_implant': [r'(?i:\bdental implants?\b|\bimplant[\s-]abutment\b|\babutments?\b|\bscan bod(?:y|ies)\b|\bzygomatic implants?\b|\bmini[\s-]?implants?\b|\bimplant[\s-]supported\b|\bendosseous implants?\b|\bimplant fixtures?\b|\bnarrow[\s-]diameter implants?\b)'],
    'dental_restoration': [r'(?i:\bcrowns?\b|\bveneers?\b|\binlays?\b|\bonlays?\b|\bendocrowns?\b|\bfixed (?:dental |partial )?(?:prosthes[ie]s|dentures?|bridges?)\b|\bbridges?\b(?= (?:made|fabricated|restoration))|\bFDPs?\b|\bCAD[\s/-]?CAM (?:restorations?|blocks?|crowns?|materials?|ceramics?)\b|\bposts?\b(?= (?:and cores?|systems?))|\bfiber posts?\b|\bfibre posts?\b|\bpost[\s-]and[\s-]core\b|\bdental restorations?\b|\bmonolithic (?:zirconia|crowns?|restorations?|ceramics?)\b|\binterim (?:crowns?|restorations?)\b|\bprovisional (?:crowns?|restorations?)\b)'],
    'denture': [r'(?i:\bdentures?\b|\bdenture bases?\b|\bdenture liners?\b|\bsoft liners?\b|\bobturators?\b|\bremovable partial\b|\bRPDs?\b|\bclasps?\b)'],
    'orthodontic_device': [r'(?i:\borthodontic (?:brackets?|wires?|appliances?|aligners?|retainers?|mini[\s-]?screws?|bands?|attachments?|elastics?|devices?)\b|\bbrackets?\b(?= (?:bond|debond|base|adhesive))|\bclear aligners?\b|\baligners?\b|\barchwires?\b|\bretainers?\b|\bTADs?\b|\btemporary anchorage devices?\b)'],
    'endodontic_device': [r'(?i:\bendodontic (?:files?|instruments?|sealers?|systems?|irrigants?)\b|\broot canal (?:sealers?|filling|obturation|instruments?|files?)\b|\bsealers?\b|\b(?:nickel[\s-]titanium|NiTi) (?:files?|instruments?|rotary)\b|\brotary (?:files?|instruments?)\b|\breciprocating (?:files?|instruments?)\b|\bgutta[\s-]?percha\b|\bobturation\b|\bpulp capping (?:materials?|agents?)\b|\bretrograde filling\b)'],
    'dental_restorative_material': [r'(?i:\b(?:resin[\s-]based |bulk[\s-]fill |flowable |nano[\s-]?hybrid )?composite resins?\b|\bresin composites?\b|\bbulk[\s-]fill\b|\bdental (?:adhesives?|cements?|composites?|materials?|sealants?|liners?|bonding agents?)\b|\b(?:universal |self[\s-]etch |etch[\s-]and[\s-]rinse )adhesives?\b|\bresin cements?\b|\bluting (?:agents?|cements?)\b|\bglass[\s-]ionomer\b|\bfissure sealants?\b|\bpit and fissure\b|\bcompomers?\b|\bbonding agents?\b)'],
    'orthopedic_implant': [r'(?i:\b(?:porous |3D[\s-]printed |additively manufactured )?(?:titanium|Ti6Al4V|Ti-6Al-4V|tantalum|magnesium|Mg|PEEK)(?: alloy)? (?:implants?|scaffolds?|cages?|screws?)\b|\b(?:bone|pedicle|cortical|cancellous|interference|cannulated|locking|lag) screws?\b|\b(?:bone|locking|fixation|compression) plates?\b|\bintramedullary (?:nails?|rods?)\b|\b(?:hip|knee|shoulder|ankle|elbow|joint|total joint) (?:prosthes[ie]s|replacements?|implants?|arthroplast\w+)\b|\barthroplast\w+\b|\bspinal (?:cages?|rods?|implants?|fixation|fusion devices?)\b|\binterbody (?:cages?|fusion devices?)\b|\bfemoral (?:stems?|heads?|components?)\b|\bacetabular (?:cups?|liners?|components?)\b|\btibial (?:trays?|inserts?|components?)\b|\borthopa?edic (?:implants?|devices?|screws?|plates?)\b|\bexternal fixators?\b|\bK-wires?\b|\bsuture anchors?\b)'],
    'bone_graft_substitute': [r'(?i:\bbone (?:grafts?|graft substitutes?|substitutes?|fillers?|void fillers?|cements?)\b|\bxenografts?\b|\ballografts?\b|\bautografts?\b|\bdemineralized bone matrix\b|\bDBM\b|\bbone regeneration (?:materials?|scaffolds?)\b|\bvertebroplasty\b|\bkyphoplasty\b)'],
    'cardiovascular_stent': [r'(?i:\b(?:coronary |drug[\s-]eluting |bare[\s-]metal |bioresorbable |vascular |peripheral |carotid |intracranial |self[\s-]expanding |balloon[\s-]expandable )?stents?\b(?! (?:graft|ureteral))|\bstent[\s-]grafts?\b|\bscaffolds?\b(?= (?:strut|deploy))|\bflow diverters?\b|\bDES\b(?= )|\bendografts?\b)'],
    'heart_valve': [r'(?i:\b(?:prosthetic |transcatheter |bioprosthetic |mechanical |aortic |mitral |tricuspid |pulmonary )?heart valves?\b|\bTAVR\b|\bTAVI\b|\bvalve prosthes[ie]s\b|\bbioprosthe\w+ valves?\b|\bvalve leaflets?\b|\bannuloplasty rings?\b)'],
    'vascular_graft': [r'(?i:\bvascular (?:grafts?|patch\w*|prosthes[ie]s|conduits?)\b|\bsmall[\s-]diameter (?:vascular )?grafts?\b|\bblood vessel substitutes?\b|\barteriovenous grafts?\b)'],
    'catheter': [r'(?i:\bcatheters?\b|\bcannula[se]?\b|\bguidewires?\b|\bintroducer sheaths?\b|\bcentral (?:venous )?lines?\b|\bPICC\b|\bballoon(?:s)? (?:catheter|angioplasty)\b|\bmicrocatheters?\b)'],
    'circulatory_support': [r'(?i:\b(?:blood pumps?|ventricular assist devices?|VADs?|LVADs?|ECMO|extracorporeal (?:circuits?|membrane oxygenation|circulation)|oxygenators?|dialy[sz]ers?|hemodialy\w+|cardiopulmonary bypass|heart[\s-]lung machines?|artificial hearts?|total artificial heart|hemoperfusion)\b)'],
    'cardiac_rhythm_device': [r'(?i:\bpacemakers?\b|\b(?:implantable )?(?:cardioverter[\s-])?defibrillators?\b|\bICDs?\b(?= )|\bpacing leads?\b|\bleadless pacemakers?\b|\bcardiac (?:leads?|resynchronization))'],
    'neural_device': [r'(?i:\bneural (?:electrodes?|probes?|implants?|interfaces?)\b|\bmicroelectrode arrays?\b|\bdeep brain stimulat\w+|\bneurostimulat\w+|\bspinal cord stimulat\w+|\bvagus nerve stimulat\w+|\bcochlear implants?\b|\bbrain[\s-](?:computer|machine) interfaces?\b|\bnerve (?:conduits?|guidance conduits?|cuffs?)\b|\bintracortical\b|\belectrocorticograph\w+)'],
    'ophthalmic_device': [r'(?i:\bintraocular lens(?:es)?\b|\bIOLs?\b|\bcontact lens(?:es)?\b|\bglaucoma (?:drainage )?(?:devices?|implants?|shunts?)\b|\bocular implants?\b|\bkeratoprosthes[ie]s\b|\bpunctal plugs?\b|\bcorneal (?:implants?|inlays?)\b|\bretinal (?:implants?|prosthes[ie]s)\b)'],
    'hearing_device': [r'(?i:\bhearing aids?\b|\bmiddle[\s-]ear (?:implants?|prosthes[ie]s)\b|\bossicular (?:prosthes[ie]s|replacement)\b|\bbone[\s-]anchored hearing\b|\btympanostomy tubes?\b)'],
    'wound_dressing': [r'(?i:\b(?:hydrogels?|scaffolds?|patch(?:es)?|films?|membranes?|nanofib\w+|sponges?|e-skin|electronic skin|mats?)\b.{0,80}\b(?:wounds?|burns?)\b(?! of)|\b(?:diabetic|chronic|infected|burn) wounds?\b.{0,60}\b(?:hydrogels?|scaffolds?|patch(?:es)?|films?|membranes?|dressings?)\b|\bwound dressings?\b|\bdressings?\b|\bhemosta(?:ts?|tic (?:agents?|materials?|dressings?|sponges?))\b|\bskin substitutes?\b|\bwound (?:patches?|matrices?|care products?)\b)'],
    'surgical_mesh_suture': [r'(?i:\babdominal wall (?:patch\w*|repair|reconstruction)\b|\bhernia (?:repair|patch\w*|meshe?s?)\b|\b(?:surgical |hernia |pelvic |polypropylene )meshe?s?\b|\bsutures?\b|\bsurgical staples?\b|\bstaplers?\b|\btissue adhesives?\b|\bsurgical (?:sealants?|glues?)\b|\bcyanoacrylate\w*\b|\bfibrin (?:glue|sealant)s?\b|\banti[\s-]?adhesion (?:barriers?|membranes?)\b)'],
    'tissue_scaffold': [r'(?i:\bscaffolds?\b|\bmembranes?\b(?= (?:for|in) (?:guided|bone|tissue|periodontal))|\bguided (?:bone|tissue) regeneration\b|\bGBR\b|\bGTR\b|\bbarrier membranes?\b|\btissue[\s-]engineered (?:grafts?|constructs?|implants?)\b|\bbioprinted\b|\bconduits?\b(?= for))'],
    'drug_delivery_device': [r'(?i:\bmicroneedles?\b|\b(?:transdermal|microneedle|immunization|drug[\s-]loaded|vaccine) patch(?:es)?\b|\belastomeric (?:infusion )?pumps?\b|\bdrug[\s-]eluting\b|\bin situ (?:gel\w*|forming)\b|\bsustained[\s-]release (?:implants?|systems?|formulations?|devices?)\b|\bintravaginal\b|\bdrug[\s-]eluting (?:implants?|coatings?|beads?|balloons?|lenses?|devices?)\b|\b(?:implantable|subcutaneous) (?:drug )?depots?\b|\binhalers?\b|\bnebuli[sz]ers?\b|\binfusion (?:pumps?|sets?|devices?)\b|\btransdermal (?:patches?|systems?)\b|\b(?:local|controlled) drug delivery (?:systems?|devices?|implants?|coatings?)\b|\bdrug[\s-]loaded (?:implants?|coatings?|membranes?|scaffolds?|beads?|cements?))'],
    'breast_soft_tissue_implant': [r'(?i:\bbreast implants?\b|\bsilicone implants?\b|\bdermal fillers?\b|\bsoft[\s-]tissue (?:fillers?|implants?)\b|\btissue expanders?\b)'],
    'urological_gyn_device': [r'(?i:\bureteral stents?\b|\burinary (?:catheters?|stents?|devices?)\b|\bFoley\b|\bintrauterine (?:devices?|systems?)\b|\bIUDs?\b|\bpessar(?:y|ies)\b|\bcondoms?\b|\bvaginal (?:rings?|meshes?)\b|\bpenile (?:prosthes[ie]s|implants?)\b|\burethral\b(?= (?:stents?|catheters?|slings?))|\bmidurethral slings?\b)'],
    'respiratory_device': [r'(?i:\bhumidifiers?\b|\boxygen (?:concentrators?|therapy devices?)\b|\bventilators?\b|\bmechanical ventilation\b|\bendotracheal tubes?\b|\btracheostomy tubes?\b|\b(?:face|surgical|N95|KN95|FFP2) ?masks?\b|\brespirators?\b|\bCPAP\b|\bairway (?:devices?|stents?|management devices?)\b|\blaryngeal mask\w*\b|\bspacers?\b(?= (?:device|for|with) )|\bhigh[\s-]flow nasal\b|\bnebuli[sz]ers?\b)'],
    'surgical_instrument': [r'(?i:\bsurgical (?:instruments?|guides?|drills?|tools?|blades?|robots?|systems?)\b|\b(?:implant|bone|surgical|osteotomy) drills?\b|\bdrilling\b|\bpiezo(?:electric )?surger\w+\b|\bultrasonic (?:scalers?|instruments?|tips?)\b|\b(?:electro|radiofrequency|laser) (?:surgical )?(?:devices?|knives?|scalpels?|ablation)\b|\belectrosurg\w+|\blasers?\b(?= (?:irradiation|treatment|ablation|cutting|surgery))|\bscalpels?\b|\bforceps\b|\btrocars?\b|\bsurgical staplers?\b|\bstaplers?\b|\brobotic[\s-]assisted\b|\bburs?\b(?= )|\bdiamond burs?\b|\bcurettes?\b|\bscalers?\b)'],
    'endoscope_imaging_device': [r'(?i:\bendoscopes?\b|\bbronchoscopes?\b|\bcolonoscopes?\b|\bduodenoscopes?\b|\blaparoscopes?\b|\bintraoral scanners?\b|\bIOS\b(?= )|\b(?:CBCT|cone[\s-]beam computed tomography|MRI scanners?|CT scanners?|ultrasound (?:probes?|transducers?|systems?|devices?)|imaging (?:systems?|devices?)|optical coherence tomography|OCT (?:devices?|systems?))\b|\bCEUS\b|\bcontrast[\s-]enhanced ultrasound\b|\bultrasound imaging\b|\bdental scanners?\b|\bdesktop scanners?\b|\bX-ray (?:units?|systems?|detectors?)\b|\bradiographic (?:systems?|sensors?)\b)'],
    'diagnostic_assay': [r'(?i:\b(?:diagnostic|rapid|point[\s-]of[\s-]care|antigen|antibody|serological|molecular|PCR|nucleic acid|lateral[\s-]flow) (?:tests?|assays?|kits?|devices?|strips?|platforms?)\b|\blateral[\s-]flow\b|\b(?:test|assay|diagnostic) kits?\b|\bimmunochromatograph\w+|\bin[\s-]vitro diagnostic\w*|\bIVDs?\b|\bdipsticks?\b|\btest strips?\b|\bpregnancy tests?\b|\bself[\s-]tests?\b|\bhome tests?\b|\bLAMP assays?\b|\bCRISPR[\s-](?:based )?(?:detection|diagnostic\w*|assays?)\b|\bdetection (?:kits?|platforms?|assays?)\b)'],
    'biosensor': [r'(?i:\b(?:implantable|wireless|flexible|wearable|pressure|strain|stretchable) (?:\w+[\s-])?sensors?\b|\be-skin\b|\belectronic skin\b|\bbiosensors?\b|\bimmunosensors?\b|\baptasensors?\b|\belectrochemical sensors?\b|\bwearable (?:sensors?|devices?|patches?)\b|\bcontinuous glucose monitor\w*|\bCGMs?\b|\bglucose (?:sensors?|meters?|monitors?)\b|\bsweat sensors?\b|\bsensors?\b(?= for (?:the )?(?:detection|monitoring|measurement)))'],
    'radiotherapy_device': [r'(?i:\bbrachytherapy (?:sources?|applicators?|seeds?)\b|\bradiotherapy (?:applicators?|devices?|systems?|bolus)\b|\bradiation shields?\b|\bshielding (?:devices?|materials?|aprons?)\b|\blead aprons?\b|\blinear accelerators?\b|\bLINACs?\b|\bbolus materials?\b)'],
    'prosthesis_external': [r'(?i:\b(?:limb|upper[\s-]limb|lower[\s-]limb|transtibial|transfemoral|ankle[\s-]foot|hand|myoelectric) prosthes[ie]s\b|\bprosthetic (?:sockets?|limbs?|feet|foot|hands?|liners?)\b|\borthos[ie]s\b|\bexoskeletons?\b|\bfacial prosthes[ie]s\b|\bmaxillofacial prosthes[ie]s\b|\binsoles?\b)'],
    'medical_software_ai': [r'(?i:\b(?:software|algorithm|app|application|tool|system|model)s?\b(?= (?:for|to) (?:the )?(?:automat\w+ )?(?:diagnos|detect|segment|classif|predict|triage|monitor))|\bcomputer[\s-]aided (?:diagnosis|detection|design)\b|\bCAD/CAM software\b|\bsoftware as a medical device\b|\b(?:planning|segmentation) software\b|\bautomatic (?:segmentation|detection|diagnosis)\b)'],
}
MESH_DEVICE_TYPES = {
    'Dental Implants': 'dental_implant', 'Dental Abutments': 'dental_implant', 'Dental Implant-Abutment Design': 'dental_implant', 'Dental Prosthesis, Implant-Supported': 'dental_implant',
    'Crowns': 'dental_restoration', 'Dental Veneers': 'dental_restoration', 'Inlays': 'dental_restoration', 'Post and Core Technique': 'dental_restoration',
    'Denture, Partial, Fixed': 'dental_restoration', 'Dental Prosthesis': 'dental_restoration',
    'Dentures': 'denture', 'Denture Bases': 'denture', 'Denture, Complete': 'denture', 'Denture, Partial, Removable': 'denture', 'Denture Liners': 'denture',
    'Orthodontic Brackets': 'orthodontic_device', 'Orthodontic Wires': 'orthodontic_device', 'Orthodontic Appliances': 'orthodontic_device',
    'Orthodontic Appliances, Removable': 'orthodontic_device', 'Orthodontic Anchorage Procedures': 'orthodontic_device',
    'Root Canal Filling Materials': 'endodontic_device', 'Root Canal Obturation': 'endodontic_device', 'Root Canal Preparation': 'endodontic_device',
    'Dental Instruments': 'surgical_instrument', 'Pulp Capping and Pulpectomy Agents': 'endodontic_device',
    'Composite Resins': 'dental_restorative_material', 'Dental Cements': 'dental_restorative_material', 'Resin Cements': 'dental_restorative_material',
    'Dentin-Bonding Agents': 'dental_restorative_material', 'Glass Ionomer Cements': 'dental_restorative_material', 'Pit and Fissure Sealants': 'dental_restorative_material',
    'Dental Restoration, Permanent': 'dental_restorative_material',
    'Bone Screws': 'orthopedic_implant', 'Bone Plates': 'orthopedic_implant', 'Bone Nails': 'orthopedic_implant', 'Hip Prosthesis': 'orthopedic_implant',
    'Knee Prosthesis': 'orthopedic_implant', 'Joint Prosthesis': 'orthopedic_implant', 'Shoulder Prosthesis': 'orthopedic_implant', 'Internal Fixators': 'orthopedic_implant',
    'External Fixators': 'orthopedic_implant', 'Suture Anchors': 'orthopedic_implant', 'Arthroplasty, Replacement, Hip': 'orthopedic_implant',
    'Arthroplasty, Replacement, Knee': 'orthopedic_implant', 'Spinal Fusion': 'orthopedic_implant',
    'Bone Substitutes': 'bone_graft_substitute', 'Bone Cements': 'bone_graft_substitute', 'Bone Transplantation': 'bone_graft_substitute',
    'Stents': 'cardiovascular_stent', 'Drug-Eluting Stents': 'cardiovascular_stent', 'Self Expandable Metallic Stents': 'cardiovascular_stent', 'Blood Vessel Prosthesis': 'vascular_graft',
    'Heart Valve Prosthesis': 'heart_valve', 'Transcatheter Aortic Valve Replacement': 'heart_valve',
    'Catheters': 'catheter', 'Catheters, Indwelling': 'catheter', 'Central Venous Catheters': 'catheter', 'Urinary Catheters': 'urological_gyn_device',
    'Heart-Assist Devices': 'circulatory_support', 'Oxygenators, Membrane': 'circulatory_support', 'Extracorporeal Membrane Oxygenation': 'circulatory_support',
    'Renal Dialysis': 'circulatory_support', 'Extracorporeal Circulation': 'circulatory_support', 'Heart, Artificial': 'circulatory_support',
    'Pacemaker, Artificial': 'cardiac_rhythm_device', 'Defibrillators, Implantable': 'cardiac_rhythm_device',
    'Electrodes, Implanted': 'neural_device', 'Cochlear Implants': 'neural_device', 'Deep Brain Stimulation': 'neural_device', 'Brain-Computer Interfaces': 'neural_device',
    'Neural Prostheses': 'neural_device', 'Lenses, Intraocular': 'ophthalmic_device', 'Contact Lenses': 'ophthalmic_device', 'Glaucoma Drainage Implants': 'ophthalmic_device',
    'Hearing Aids': 'hearing_device', 'Ossicular Prosthesis': 'hearing_device', 'Bandages': 'wound_dressing', 'Occlusive Dressings': 'wound_dressing', 'Hemostatics': 'wound_dressing',
    'Surgical Mesh': 'surgical_mesh_suture', 'Sutures': 'surgical_mesh_suture', 'Tissue Adhesives': 'surgical_mesh_suture', 'Surgical Staplers': 'surgical_mesh_suture',
    'Guided Tissue Regeneration': 'tissue_scaffold', 'Breast Implants': 'breast_soft_tissue_implant', 'Dermal Fillers': 'breast_soft_tissue_implant',
    'Intrauterine Devices': 'urological_gyn_device', 'Pessaries': 'urological_gyn_device', 'Condoms': 'urological_gyn_device',
    'Ventilators, Mechanical': 'respiratory_device', 'Masks': 'respiratory_device', 'Respiratory Protective Devices': 'respiratory_device', 'N95 Respirators': 'respiratory_device',
    'Intubation, Intratracheal': 'respiratory_device', 'Nebulizers and Vaporizers': 'respiratory_device',
    'Surgical Instruments': 'surgical_instrument', 'Robotic Surgical Procedures': 'surgical_instrument', 'Endoscopes': 'endoscope_imaging_device',
    'Reagent Kits, Diagnostic': 'diagnostic_assay', 'Point-of-Care Systems': 'diagnostic_assay', 'Point-of-Care Testing': 'diagnostic_assay', 'Diagnostic Tests, Routine': 'diagnostic_assay',
    'Biosensing Techniques': 'biosensor', 'Wearable Electronic Devices': 'biosensor', 'Blood Glucose Self-Monitoring': 'biosensor', 'Continuous Glucose Monitoring': 'biosensor',
    'Brachytherapy': 'radiotherapy_device', 'Radiation Protection': 'radiotherapy_device', 'Artificial Limbs': 'prosthesis_external', 'Orthotic Devices': 'prosthesis_external',
    'Exoskeleton Device': 'prosthesis_external', 'Maxillofacial Prosthesis': 'prosthesis_external', 'Microinjections': 'drug_delivery_device', 'Drug Implants': 'drug_delivery_device',
}

COMPILED_METHODS = [(m, re.compile('|'.join(rxs)) if m in _METHOD_CS else re.compile('|'.join(rxs), re.I)) for m, rxs in METHODS.items()]
COMPILED_MODEL_TYPES = [(m, re.compile('|'.join(rxs))) for m, rxs in MODEL_TYPE_PATTERNS.items()]
COMPILED_DEVICE_TYPES = [(d, re.compile('|'.join(rxs))) for d, rxs in DEVICE_TYPE_PATTERNS.items()]
_IN_VIVO_EVIDENCE = re.compile(r'(?i:\b(?:rats?|mice|mouse|rabbits?|dogs?|beagles?|pigs?|minipigs?|swine|sheep|goats?|zebrafish|primates?|monkeys?|hamsters?|guinea pigs?)\b'
                               r'.{0,120}\b(?:implant\w*|inject\w*|model|subcutaneous\w*|defects?|calvari\w+|femora?l?|tibia\w*|treated|received|underwent|were (?:used|divided|randomi[sz]ed)|in vivo)\b'
                               r'|\bin[\s-]?vivo\b.{0,80}\b(?:showed|demonstrated|revealed|confirmed|results|experiments?|studies|evaluation|implantation|model|assay|test\w*)\b'
                               r'|\b(?:animal|murine|rat|rabbit|porcine|canine|ovine) (?:models?|experiments?|study|studies)\b(?!.{0,30}\b(?:are needed|is needed|required|future)\b))')
_IN_VIVO_NEGATED = re.compile(r'(?i:\b(?:future|further|subsequent|needed|required|warrant\w*|potential|prior to|before) (?:\w+ ){0,4}in[\s-]?vivo\b|\bin[\s-]?vivo (?:studies|experiments|validation|investigations?|testing) (?:are|is|will be|should be) (?:needed|required|warranted|necessary)\b|\bwithout (?:in[\s-]?vivo|animal)\b|\b(?:alternatives? to|replac\w+|reduc\w+|traditional|costly|resource[\s-]intensive|instead of|beyond)\b.{0,40}\banimal (?:studies|models|experiments|testing)\b)')
_CLINICAL_TEXT = re.compile(r'(?i:\b(?:\d+|one hundred|twenty|thirty|forty|fifty) (?:consecutive )?(?:patients|participants|subjects|volunteers|individuals|children|adults|women|men|cases)\b(?! (?:samples?|specimens?|teeth|sera)\b)'
                            r'|\b(?:randomi[sz]ed (?:controlled |clinical )?trial|clinical (?:trial|study|evaluation|follow[\s-]?up)|retrospective(?:ly)?|prospective(?:ly)?|cohort study|case series|case report)\b)')
_BONE_CONTEXT = re.compile(r'(?i)\bscaffolds?\b.{0,60}\bbone (?:tissue engineering|regeneration|repair|defects?|substitutes?|grafts?)\b|\bbone (?:tissue engineering|regeneration|repair|defects?|substitutes?|grafts?)\b.{0,60}\bscaffolds?\b|\bbone scaffolds?\b')
_NON_RIG_MECH = {'strength (general)', 'deformation / displacement', 'stress distribution', 'toughness / elongation', 'stiffness', 'elastic modulus', 'hardness'}
_DEVICE_LEVEL_MECH = {'fatigue testing', 'fracture resistance', 'bond strength', 'wear testing', 'pull-out / insertion torque', 'load to failure', 'retention force',
                      'push-out bond strength', 'removal / reverse torque', 'burst pressure', 'radial force', 'bench testing', 'flexural testing'}
_ANIMAL_MESH = {'Rats', 'Mice', 'Rabbits', 'Dogs', 'Swine', 'Sheep', 'Swine, Miniature', 'Rats, Sprague-Dawley', 'Rats, Wistar', 'Mice, Inbred C57BL', 'Mice, Nude', 'Zebrafish', 'Goats'}


def extract(texts, mesh_names, pubtype_names, mesh_major=(), pt_types=()):
    """texts: [(location, text)] strongest location first. Returns dict of extraction rows (no text stored).
    mesh_major: MeSH names marked major topic; pt_types: PubTator3 entity types present (e.g. {'CellLine'})."""
    out = dict(study_models=[], model_types=[], endpoints=[], standards=[], materials=[], device_types=[], methods=[])
    seen = set()

    def add(kind, row, key):
        if (kind, key) not in seen:
            seen.add((kind, key))
            out[kind].append(row)

    review = any(p in REVIEW_PUBTYPES for p in pubtype_names)
    mesh_set = set(mesh_names)
    for name in mesh_names:
        if name in MESH_MODELS and not review:
            add('study_models', dict(model=MESH_MODELS[name], location='mesh', method='mesh-descriptor'), MESH_MODELS[name])
        if name in MESH_DEVICE_TYPES:
            add('device_types', dict(device_type=MESH_DEVICE_TYPES[name], term=name, location='mesh-major' if name in mesh_major else 'mesh',
                                     method='mesh-descriptor'), MESH_DEVICE_TYPES[name])
    if any(p in CLINICAL_PUBTYPES for p in pubtype_names):
        add('study_models', dict(model='clinical', location='publication-type', method='publication-type'), 'clinical')
    if 'CellLine' in pt_types and not review:
        add('model_types', dict(model_type='cell_line', term='PubTator3 cell line', location='pubtator', method='pubtator'), 'cell_line')
    full = ' '.join(t for _, t in texts if t)
    for loc, text in texts:
        if not text:
            continue
        if not review:
            for model, rx in COMPILED_MODELS:
                if model == 'in_vivo':
                    continue
                if rx.search(text):
                    add('study_models', dict(model=model, location=loc, method='lexicon'), model)
            for mt, rx in COMPILED_MODEL_TYPES:
                m = rx.search(text)
                if m:
                    add('model_types', dict(model_type=mt, term=m.group(0)[:60], location=loc, method='lexicon'), mt)
            for ep, label, term, rx in COMPILED_ENDPOINTS:
                if rx.search(text):
                    add('endpoints', dict(endpoint=ep, term=term, location=loc), (ep, term))
        for mth, rx in COMPILED_METHODS:
            if rx.search(text):
                add('methods', dict(method=mth, location=loc), mth)
        for m in STANDARD.finditer(text):
            std = normalize_standard(m)
            if std:
                add('standards', dict(standard=std, location=loc), std)
        for label, rx in COMPILED_MATERIALS:
            if rx.search(text):
                add('materials', dict(material=label, location=loc, method='lexicon'), label)
        for dt, rx in COMPILED_DEVICE_TYPES:
            m = rx.search(text)
            if m:
                add('device_types', dict(device_type=dt, term=m.group(0)[:60], location=loc, method='lexicon'), dt)
    dts = {d['device_type'] for d in out['device_types']}
    if 'tissue_scaffold' in dts and _BONE_CONTEXT.search(full):
        add('device_types', dict(device_type='bone_graft_substitute', term='scaffold in bone-regeneration context', location='text', method='lexicon-context'), 'bone_graft_substitute')
    if 'dental_implant' in dts:
        out['device_types'] = [d for d in out['device_types'] if not (d['device_type'] == 'orthopedic_implant' and d['method'] == 'mesh-descriptor')]
    if re.search(r'(?i)\bscaffold[\s-]free\b', full):
        out['device_types'] = [d for d in out['device_types'] if d['device_type'] != 'tissue_scaffold']
    if not review:
        if (_IN_VIVO_EVIDENCE.search(full) and not _IN_VIVO_NEGATED.search(full)) or (mesh_set & _ANIMAL_MESH and re.search(r'(?i)\b(?:implanted|subcutaneous\w*|injected|defects? (?:model|were)|in[\s-]?vivo (?:results|experiments|studies|evaluation|implantation))\b', full) and not _IN_VIVO_NEGATED.search(full)):
            add('study_models', dict(model='in_vivo', location='text', method='lexicon-evidence'), 'in_vivo')
        if _CLINICAL_TEXT.search(full) and 'clinical_specimens' not in {m['model_type'] for m in out['model_types']}:
            add('study_models', dict(model='clinical', location='text', method='lexicon'), 'clinical')
        types = {m['model_type'] for m in out['model_types']}
        if any(e['endpoint'] == 'mechanical' and e['term'] not in _NON_RIG_MECH for e in out['endpoints']) and 'bench_test_rig' not in types:
            add('model_types', dict(model_type='bench_test_rig', term='mechanical testing reported', location='derived', method='derived'), 'bench_test_rig')
            types.add('bench_test_rig')
        if types - {'phantom', 'clinical_specimens'} and 'in_vitro' not in {m['model'] for m in out['study_models']}:
            add('study_models', dict(model='in_vitro', location='derived', method='derived-from-model-type'), 'in_vitro')
    return out
