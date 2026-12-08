"""Configuration for the scraper graph builder: one JSON file, all paths explicit (relative paths resolve
against the config file's folder). No machine-specific defaults."""
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..config import DEFAULT_FDA_FILES, RESOURCES


@dataclass
class ScraperKGConfig:
    scraper_data_dir: str            # pubmed-scraper's data/ folder (contains raw/ and processed/); only read
    out_dir: str                     # everything this builder writes
    fda_catalog_dir: str             # mdkg FDA catalog (records.parquet, product_codes.parquet, dictionary.json, catalog.json)
    topic: str = 'in_vitro'
    fda_ttl_dir: str | None = None   # FDA MDKG digest_ttl folder (for fda-build / fda-extra); only read
    fda_files: list = field(default_factory=lambda: list(DEFAULT_FDA_FILES))
    fda_background: str | None = None  # optional background-df.json for the brand dictionary (mdkg calibrate)
    source: str = 'auto'             # raw (efetch XML + PubTator batches) | processed (papers.jsonl + entities.csv) | auto
    run: str | None = None           # build the dataset ending at this run instead of the newest finished run
    buckets: int = 64                # RDF named graphs per topic; PMID % buckets
    workers: int = 4
    include_authors: bool = True
    reserve_free_gib: float = 5.0
    max_out_gib: float = 10.0
    include_sample_runs: bool = False  # never let a `fetch --limit` sample replace the dataset unless explicitly allowed
    verify_checksums: bool = True    # check every efetch/PubTator file against the scraper's manifest sha256
    max_removal_fraction: float = 0.05  # refuse to drop more than this share of publications in one build (unless --allow-removals)
    removal_guard_min: int = 50      # ... but always allow up to this many removals
    keep_releases: int = 3           # graph releases kept for rollback
    processed_quiet_seconds: int = 120  # processed/ tables must be unchanged this long before use (they are rewritten in place)
    scraper_repo_dir: str | None = None  # pubmed-scraper checkout (for logs/*.status and its run lock); used by `update`
    ctgov_dir: str | None = None     # ClinicalTrials.gov cache (studies/interventions parquet, mdkg ctgov layout); `ctgov-fetch` fills it
    fda_profile: str = 'mdkg-legacy'   # FDA graph schema: mdkg-legacy (medicaldevice.com) | bmedesign-2026-10 (see mdkg/fdaprofile.py)
    fda_manifest: str | None = None  # bmedesign: FDA load manifest (e.g. bigtest6/load_list.txt) instead of fda_ttl_dir + fixed names
    fda_sample_files: list = field(default_factory=list)  # MAUDE / UDI SAMPLE files (labelled as samples, never as complete data)
    reference_citations: bool = False  # export FDA identifiers cited in reference lists (pmx:FdaReferenceCitation); off pending review
    mesh_vocab: str = str(RESOURCES / 'vocab' / 'device-mesh-2026.json')
    invitro_vocab: str = str(RESOURCES / 'vocab' / 'invitro-mesh-2026.json')

    @property
    def out(self):
        return Path(self.out_dir)

    def validate(self):
        if self.source not in ('auto', 'raw', 'processed'):
            raise ValueError('source must be auto, raw or processed')
        if not 1 <= self.buckets <= 4096 or not 1 <= self.workers <= 32:
            raise ValueError('buckets must be 1..4096 and workers 1..32')
        if not 0 <= self.max_removal_fraction <= 1 or self.keep_releases < 1:
            raise ValueError('max_removal_fraction must be 0..1 and keep_releases >= 1')
        if self.reserve_free_gib < 1:
            raise ValueError('reserve_free_gib must be at least 1')
        from .. import fdaprofile
        fdaprofile.get(self.fda_profile)
        out, src = Path(self.out_dir).resolve(), Path(self.scraper_data_dir).resolve()
        if out == src or src in out.parents:
            raise ValueError('out_dir must not be inside the scraper data folder (the scraper output is read-only)')
        return self

    def dump(self, path):
        Path(path).write_text(json.dumps(asdict(self), indent=2) + '\n')


def load(path):
    path = Path(path).expanduser()
    data = json.loads(path.read_text())
    unknown = set(data) - set(ScraperKGConfig.__dataclass_fields__)
    if unknown:
        raise ValueError('unknown config keys: ' + ', '.join(sorted(unknown)))
    base = path.resolve().parent
    for key in ('scraper_data_dir', 'out_dir', 'fda_catalog_dir', 'fda_ttl_dir', 'fda_background', 'mesh_vocab', 'invitro_vocab', 'scraper_repo_dir', 'ctgov_dir', 'fda_manifest'):
        if data.get(key):
            data[key] = str((base / os.path.expanduser(data[key])).resolve())
    if data.get('fda_sample_files'):
        data['fda_sample_files'] = [str((base / os.path.expanduser(s)).resolve()) for s in data['fda_sample_files']]
    return ScraperKGConfig(**data).validate()
