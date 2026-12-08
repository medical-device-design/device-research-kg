"""FDA knowledge-graph schema profiles: which namespace, classes, predicates and files the FDA graph uses.

  mdkg-legacy        http://medicaldevice.com/ontology/ (KG-Pipelines digest_ttl): one folder, fixed file names; MAUDE reports
                     ex:involvesDevice an ex:MedicalDevice with ex:label.
  bmedesign-2026-10  https://bmedesign.org/medical-device-kg/ns/ + instances under .../id/<type>/ (the "rebuild-2026-09"
                     release; files listed in a load manifest such as bigtest6/load_list.txt). Verified against the VM release
                     (localkg-work/fda-release-inspection-targeted.txt, 2026-10-25):
                       510(k) and De Novo  ex:K510Record, number in ex:kNumber (De Novo = "DEN######", not typed DeNovoRecord)
                       PMA / HDE           ex:pmaNumber / ex:hdeNumber + ex:supplementNumber; supplements ex:supplementOf the base
                       product code        hub node .../id/product-code/<code>; records carry ex:productCode and ex:hasProductCode
                       IVD home-use        ex:documentNumber (+ ex:relatedK510Record / ex:relatedPMARecord)
                       MAUDE               .../id/report/<report number>; ex:reportNumber, ex:hasProductCode, ex:deviceName, ex:udiDI,
                                           ex:relatedK510Record / ex:relatedPMARecord; NO device node (ex:involvesDevice/ex:label removed)
                     Full MAUDE (event*.ttl, ~44 GB) and UDI (udi.ttl, ~15 GB) are NOT in the manifest; bigtest6 loads SAMPLES
                     (event_parts/*.ttl = DSP/BTR reports, udi_sample.ttl = DSP/BTR/FRN devices). Samples are always labelled as such.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Profile:
    name: str
    ns: str                               # class/predicate namespace (prefix ex:)
    id_prefixes: tuple                    # IRIs of FDA instances start with one of these
    fields: dict                          # catalog field -> predicate local name
    record_classes: dict                  # class local name -> scheme
    product_code_classes: tuple
    ivd_document: str
    maude_report_class: str = 'MAUDEReport'
    maude_number: str | None = None       # predicate holding the report number (None: last IRI segment)
    maude_device: str | None = None       # report -> device node predicate (legacy only)
    maude_device_class: str | None = None
    maude_device_label: str | None = None
    maude_record_links: tuple = ()        # report -> premarket record predicates
    clia_class: str = 'CliaWaivedAnalyte'
    roles: dict = field(default_factory=dict)      # logical role -> file name (basename) in the folder / manifest
    referenced_iri: str = ''              # regex for FDA record IRIs a publication can reference
    report_iri: str = ''                  # format string for a MAUDE report IRI

    def pred(self, f):
        return self.ns + self.fields.get(f, f)


_FIELDS = ['k510Number', 'pmaNumber', 'supplementNumber', 'deNovoNumber', 'hdeNumber', 'productCode', 'deviceName', 'tradeName',
           'genericName', 'applicant', 'decisionDate', 'advisoryCommittee', 'medicalSpecialty', 'medicalSpecialtyDescription', 'deviceClass',
           'implantFlag', 'lifeSustainSupportFlag', 'regulationNumber', 'sourceDataset', 'reviewPanel', 'manufacturerName']

LEGACY = Profile(
    name='mdkg-legacy', ns='http://medicaldevice.com/ontology/',
    id_prefixes=('http://medicaldevice.com/ontology/', 'http://medicaldevice.com/resource/'),
    fields={f: f for f in _FIELDS},
    record_classes={'K510Record': '510k', 'PMARecord': 'pma', 'DeNovoRecord': 'denovo', 'HumanitarianDeviceExemption': 'hde',
                    'HDERecord': 'hde', 'PMAChangeMemo': 'pma'},
    product_code_classes=('ProductCode', 'ProductClassificationRecord'), ivd_document='document',
    maude_device='involvesDevice', maude_device_class='MedicalDevice', maude_device_label='label',
    roles={'k510': 'k510.ttl', 'pma': 'pma.ttl', 'denovo': 'de_novo.ttl', 'hde': 'hde.ttl', 'classification': 'product_classification.ttl',
           'tplc': 'tplc.ttl', 'pma_changes': 'pma_design_changes.ttl', 'maude': 'maude.ttl', 'ivd': 'ivd_home_use_tests.ttl',
           'clia': 'clia_waived_analytes.ttl'},
    referenced_iri=r'http://medicaldevice\.com/ontology/(?:k510|pma|denovo|hde|product-?code)/[^>\s]+',
    report_iri='http://medicaldevice.com/resource/report/{}')

BMEDESIGN = Profile(
    name='bmedesign-2026-10', ns='https://bmedesign.org/medical-device-kg/ns/',
    id_prefixes=('https://bmedesign.org/medical-device-kg/id/',),
    fields=dict({f: f for f in _FIELDS}, k510Number='kNumber', medicalSpecialty='medicalSpecialtyCode'),   # De Novo: kNumber "DEN..."
    record_classes={'K510Record': '510k', 'PMARecord': 'pma', 'DeNovoRecord': 'denovo', 'HumanitarianDeviceExemption': 'hde',
                    'PMAChangeMemo': 'pma'},
    product_code_classes=('ProductCode', 'ProductClassificationRecord'), ivd_document='documentNumber',
    maude_number='reportNumber', maude_record_links=('relatedK510Record', 'relatedPMARecord'),
    roles={'k510': 'k510.ttl', 'pma': 'pma.ttl', 'hde': 'hde.ttl', 'classification': 'classification.ttl', 'tplc': 'tplc.ttl',
           'devices_fda': 'devices_fda.ttl', 'ivd': 'ivd_home_use.ttl', 'clia': 'clia.ttl'},
    referenced_iri=r'https://bmedesign\.org/medical-device-kg/id/(?:k510|pma|hde|product-code)/[^>\s]+',
    report_iri='https://bmedesign.org/medical-device-kg/id/report/{}')

PROFILES = {p.name: p for p in (LEGACY, BMEDESIGN)}
CATALOG_ROLES = ('k510', 'pma', 'denovo', 'hde', 'classification', 'tplc', 'pma_changes')
ONTOLOGY_NAMES = ('ontology.ttl', 'udi_extension.ttl', 'void.ttl')


def get(name):
    try:
        return PROFILES[name or LEGACY.name]
    except KeyError:
        raise ValueError(f'unknown fda_profile {name!r}; known: {", ".join(PROFILES)}') from None


def read_manifest(path):
    """A load manifest (one file path per line, '#' comments; relative paths resolve against the manifest's folder)."""
    path = Path(path)
    out = []
    for line in path.read_text().splitlines():
        s = line.strip()
        if s and not s.startswith('#'):
            p = Path(s.split()[0])
            out.append(p if p.is_absolute() else (path.parent / p))
    return out


def is_ontology(p):
    return Path(p).name in ONTOLOGY_NAMES or Path(p).parent.name == 'ontology'


def files_by_role(cfg, profile=None):
    """role -> Path for the profile's data files: from cfg.fda_manifest when set, else cfg.fda_ttl_dir + role file names."""
    profile = profile or get(getattr(cfg, 'fda_profile', None))
    manifest = getattr(cfg, 'fda_manifest', None)
    if manifest:
        by_name = {p.name: p for p in read_manifest(manifest) if not is_ontology(p)}
        return {role: by_name[name] for role, name in profile.roles.items() if name in by_name}
    d = Path(getattr(cfg, 'fda_ttl_dir', None) or '')
    return {role: d / name for role, name in profile.roles.items() if (d / name).exists()}


def catalog_files(cfg):
    """Files the FDA catalog reads. Legacy keeps honouring cfg.fda_files (existing configs); the manifest profile uses roles."""
    profile = get(getattr(cfg, 'fda_profile', None))
    if profile is LEGACY and not getattr(cfg, 'fda_manifest', None):
        d = Path(cfg.fda_ttl_dir or '')
        return [d / f for f in cfg.fda_files if (d / f).exists()]
    roles = files_by_role(cfg, profile)
    return [roles[r] for r in CATALOG_ROLES if r in roles]


def sample_files(cfg):
    """MAUDE / UDI SAMPLE files (e.g. bigtest6 event_parts/*.ttl, udi_sample.ttl) -> {'maude': [...], 'udi': [...]}."""
    out = {'maude': [], 'udi': []}
    for s in getattr(cfg, 'fda_sample_files', None) or []:
        p = Path(s)
        out['udi' if 'udi' in p.name.lower() else 'maude'].append(p)
    return out


def referenced_iris(profile, text):
    return re.findall(profile.referenced_iri, text)
