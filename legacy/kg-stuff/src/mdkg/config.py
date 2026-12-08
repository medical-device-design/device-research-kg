"""Pipeline configuration: one JSON file, every path and limit explicit."""
import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
RESOURCES = PACKAGE_ROOT / 'resources'
DEFAULT_FDA_FILES = ['k510.ttl', 'pma.ttl', 'de_novo.ttl', 'hde.ttl', 'product_classification.ttl',
                     'tplc.ttl', 'pma_design_changes.ttl']


@dataclass
class Config:
    data_dir: str
    # Storage safety: never start work that could leave less than this free.
    reserve_free_gib: float = 8.0
    # Upper bound for everything the pipeline writes under data_dir.
    max_data_gib: float = 20.0
    workers: int = 4
    download_concurrency: int = 3
    batch_records: int = 5000
    keep_raw: bool = False
    # transient: abstracts are read in memory for detection only.
    # private: also stored under private/ (never exported to RDF).
    abstracts: str = 'transient'
    # full: every metadata table for every record.
    # compact: authors/references/grants/keywords/chemicals only for records with device evidence.
    metadata_profile: str = 'full'
    compact_min_score: float = 1.0     # compact: keep heavy tables when inline device score >= this
    fda_ttl_dir: str | None = None
    fda_files: list = field(default_factory=lambda: list(DEFAULT_FDA_FILES))
    ncbi_email: str | None = None
    ncbi_api_key_env: str = 'NCBI_API_KEY'
    ncbi_tool: str = 'mdkg-pubmed'
    pubtator_batch: int = 100
    rdf_scope: str = 'device'          # device | all
    rdf_min_level: str = 'candidate'   # high | candidate
    rdf_partition_articles: int = 200000
    rdf_include_name_candidates: bool = False
    rdf_include_authors: bool = True
    rdf_reference_citations: bool = False
    fda_profile: str = 'mdkg-legacy'         # FDA graph schema (mdkg/fdaprofile.py)
    fda_manifest: str | None = None          # bmedesign: FDA load manifest instead of fda_ttl_dir + fda_files
    fda_sample_files: list = field(default_factory=list)  # MAUDE / UDI sample files   # export pmx:FdaReferenceCitation (FDA documents cited in reference lists); off pending review

    def path(self, *parts):
        return Path(self.data_dir).joinpath(*parts)

    @property
    def raw_dir(self): return self.path('raw')
    @property
    def index_dir(self): return self.path('index')
    @property
    def state_dir(self): return self.path('state')
    @property
    def tmp_dir(self): return self.path('tmp')
    @property
    def fda_dir(self): return self.path('fda')
    @property
    def rdf_dir(self): return self.path('rdf')
    @property
    def private_dir(self): return self.path('private')

    @property
    def api_key(self):
        return os.environ.get(self.ncbi_api_key_env) or None

    def validate(self):
        if self.abstracts not in ('transient', 'private'):
            raise ValueError('abstracts must be transient or private')
        if self.metadata_profile not in ('full', 'compact'):
            raise ValueError('metadata_profile must be full or compact')
        if self.rdf_scope not in ('device', 'all') or self.rdf_min_level not in ('high', 'candidate'):
            raise ValueError('invalid rdf_scope / rdf_min_level')
        if not 1 <= self.workers <= 32 or not 1 <= self.download_concurrency <= 3:
            raise ValueError('workers must be 1..32 and download_concurrency 1..3 (NCBI politeness)')
        if self.reserve_free_gib < 1:
            raise ValueError('reserve_free_gib must be at least 1')
        return self

    def ensure_dirs(self):
        for d in [self.raw_dir, self.index_dir, self.state_dir, self.tmp_dir, self.fda_dir, self.rdf_dir]:
            d.mkdir(parents=True, exist_ok=True)

    def dump(self, path):
        Path(path).write_text(json.dumps(asdict(self), indent=2) + '\n')


def load(path=None):
    path = Path(path or os.environ.get('MDKG_CONFIG') or 'mdkg.json').expanduser()
    data = json.loads(path.read_text())
    known = set(Config.__dataclass_fields__)
    unknown = set(data) - known
    if unknown:
        raise ValueError('unknown config keys: ' + ', '.join(sorted(unknown)))
    base = path.resolve().parent
    for key in ('data_dir', 'fda_ttl_dir', 'fda_manifest'):
        if data.get(key):
            data[key] = str((base / os.path.expanduser(data[key])).resolve())
    return Config(**data).validate()
