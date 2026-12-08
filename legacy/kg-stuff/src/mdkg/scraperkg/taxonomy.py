"""Controlled label sets of the in-vitro graph (also the annotation guide for human / LLM review).

Four separate dimensions, so devices, materials, methods and outcomes are never mixed:
  STUDY_MODELS    what kind of evidence the paper reports
  MODEL_TYPES     which experimental system an in-vitro / bench study uses
  ENDPOINTS       what was measured (outcomes); assay names are evidence for an endpoint, not endpoints themselves
  DEVICE_TYPES    which kind of medical device / device component / diagnostic product is studied
Materials are a fifth dimension (invitro.MATERIALS), mapped to MeSH descriptors where an exact MeSH term exists.
"""

STUDY_MODELS = {
    'in_vitro': 'Laboratory experiments outside a living organism (cells, tissues, blood, microbes, bench rigs, simulated environments).',
    'in_vivo': 'The paper itself reports experiments in living animals or humans (not merely "for in vivo use").',
    'ex_vivo': 'Excised tissue, organs or cadavers tested outside the body.',
    'in_silico': 'Computational modelling or simulation (finite element analysis, CFD, molecular simulation) reported as a method.',
    'clinical': 'Data from patients or human participants (trial, cohort, case series) reported by the paper.',
}

MODEL_TYPES = {
    'cell_line': 'Established/immortalized cell lines (e.g. L929, MC3T3-E1, HaCaT, Caco-2, HUVEC lines).',
    'primary_cells': 'Primary cells or stem cells isolated from donors/animals (e.g. human gingival fibroblasts, BMSCs, PBMCs).',
    'microbial_culture': 'Bacteria, fungi or biofilms cultured in the laboratory.',
    'tissue_model': 'Tissue explants, engineered tissue constructs, 3D cultures, spheroids, organoids, organ-on-chip / microfluidic tissue models.',
    'blood_in_vitro': 'Whole blood, plasma or blood components exposed to materials/devices in vitro.',
    'simulated_environment': 'Artificial physiological media or ageing: simulated body fluid, artificial saliva, thermocycling, chewing simulators, artificial ageing.',
    'bench_test_rig': 'Mechanical/physical bench testing of a device or material (test machines, flow loops, mock circulation, test fixtures, typodonts).',
    'phantom': 'Physical phantoms or anatomical models for imaging, dosimetry or procedure simulation.',
    'clinical_specimens': 'Patient samples (serum, urine, swabs, tissue) used to evaluate a diagnostic test or assay.',
}

ENDPOINTS = {
    'cytotoxicity': 'Cytotoxicity, cell viability, cytocompatibility, apoptosis/cell death.',
    'hemocompatibility': 'Hemolysis, thrombogenicity, platelet adhesion/activation, coagulation, complement activation.',
    'antimicrobial': 'Antibacterial/antifungal/antiviral activity, bacterial adhesion or killing.',
    'biofilm': 'Biofilm formation or removal.',
    'osteogenic': 'Osteogenic differentiation, ALP, mineralization, osteoblast response, osseointegration.',
    'cell_adhesion_proliferation': 'Cell adhesion, attachment, spreading, proliferation, migration.',
    'inflammation_immune': 'Inflammatory or immune response: cytokines, macrophage polarization, foreign-body response.',
    'angiogenesis': 'Angiogenesis, vascularization, endothelial tube formation.',
    'wound_healing': 'Wound healing or closure.',
    'oxidative_stress': 'Antioxidant activity, reactive oxygen species, oxidative stress.',
    'genotoxicity': 'Genotoxicity, mutagenicity (comet, Ames, micronucleus).',
    'sensitization_irritation': 'Sensitization or irritation.',
    'mechanical': 'Strength (tensile, compressive, flexural, bond, fracture), fatigue, wear, hardness, modulus, stiffness, torque, retention force.',
    'dimensional_accuracy': 'Geometric/dimensional accuracy: trueness, precision of fabricated parts or scans, marginal/internal fit, gap, deviation.',
    'surface_characterization': 'Surface roughness, wettability/contact angle, morphology (SEM/AFM), composition (XPS/FTIR/XRD), protein adsorption.',
    'physicochemical': 'Swelling, water sorption/solubility, porosity, degree of conversion, viscosity/rheology, radiopacity, setting time, thermal properties.',
    'optical_color': 'Color stability, staining, translucency, gloss, optical properties.',
    'corrosion_degradation': 'Corrosion, biodegradation, ion release, mass loss, degradation in simulated fluids.',
    'drug_release': 'Release or elution of drugs, ions or bioactive agents; release kinetics.',
    'sealing_leakage': 'Microleakage, sealing ability, bacterial or dye penetration, leak tightness.',
    'flow_hemodynamics': 'Flow, pressure, hemodynamics, particle image velocimetry, mock circulation performance.',
    'electrical': 'Electrical conductivity, impedance, stimulation or recording performance.',
    'imaging_performance': 'Image quality, artefacts, dose, resolution, phantom-based imaging performance.',
    'diagnostic_accuracy': 'Clinical diagnostic accuracy: sensitivity, specificity, predictive values, ROC/AUC.',
    'analytical_performance': 'Analytical performance of an assay/sensor: limit of detection, linearity, range, precision/repeatability, accuracy/recovery, interference, cross-reactivity.',
    'sterilization_cleaning': 'Sterilization, disinfection, cleaning or reprocessing efficacy; endotoxin; bioburden.',
}

DEVICE_TYPES = {
    'dental_implant': 'Dental implants, abutments, implant-abutment connections, scan bodies.',
    'dental_restoration': 'Crowns, bridges, veneers, inlays/onlays, CAD-CAM restorations, posts and cores.',
    'denture': 'Complete or partial dentures, denture bases, liners.',
    'orthodontic_device': 'Brackets, aligners, orthodontic wires, retainers, mini-implants.',
    'endodontic_device': 'Endodontic files/instruments, root canal sealers and obturation materials.',
    'dental_restorative_material': 'Direct restorative/adhesive dental materials as products: composites, cements, adhesives, sealants, liners.',
    'orthopedic_implant': 'Bone screws, plates, nails, joint prostheses (hip/knee/shoulder), spinal cages and rods.',
    'bone_graft_substitute': 'Bone grafts, bone substitutes, bone cements, bone fillers.',
    'cardiovascular_stent': 'Coronary/peripheral/other stents, stent grafts.',
    'heart_valve': 'Prosthetic or transcatheter heart valves.',
    'vascular_graft': 'Vascular grafts and patches.',
    'catheter': 'Catheters, cannulas, sheaths, guidewires, central lines.',
    'circulatory_support': 'Blood pumps, ventricular assist devices, ECMO/oxygenators, extracorporeal circuits, dialyzers.',
    'cardiac_rhythm_device': 'Pacemakers, defibrillators, leads.',
    'neural_device': 'Neural electrodes, neurostimulators, cochlear implants, brain-computer interfaces.',
    'ophthalmic_device': 'Intraocular lenses, contact lenses, glaucoma drainage devices, ocular implants.',
    'hearing_device': 'Hearing aids and middle-ear implants.',
    'wound_dressing': 'Wound dressings, hemostats, skin substitutes.',
    'surgical_mesh_suture': 'Hernia/pelvic meshes, sutures, staples, tissue adhesives/sealants.',
    'tissue_scaffold': 'Tissue-engineering scaffolds, membranes and implantable constructs intended as medical products.',
    'drug_delivery_device': 'Microneedles, drug-eluting implants/coatings, depots, inhalers, infusion devices.',
    'breast_soft_tissue_implant': 'Breast implants, soft-tissue fillers or implants.',
    'urological_gyn_device': 'Ureteral stents, urinary catheters, IUDs, pessaries, condoms.',
    'respiratory_device': 'Ventilators, airway devices, tracheostomy tubes, masks, respirators, nebulizers.',
    'surgical_instrument': 'Surgical instruments, drills, saws, energy devices, robotic instruments, surgical guides.',
    'endoscope_imaging_device': 'Endoscopes, imaging systems/scanners, ultrasound probes, intraoral scanners.',
    'diagnostic_assay': 'In-vitro diagnostic tests, assays, test kits, lateral flow tests, PCR/molecular tests as products.',
    'biosensor': 'Biosensors and wearable or point-of-care sensors.',
    'radiotherapy_device': 'Radiotherapy applicators, brachytherapy sources, radiation shielding devices.',
    'prosthesis_external': 'External prostheses, orthoses, sockets, exoskeletons.',
    'medical_software_ai': 'Medical software or AI tools evaluated as products.',
}
