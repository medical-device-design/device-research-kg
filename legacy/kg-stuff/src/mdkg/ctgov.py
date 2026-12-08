"""ClinicalTrials.gov API v2 enrichment.

  targeted     NCT IDs found in PubMed (DataBank + text) that are missing or older than refresh_days
  device sweep every study with a DEVICE intervention (filter.advanced=AREA[InterventionType]DEVICE);
               its reference PMIDs link publications to device trials even when PubMed lacks the NCT
Tables (merged by NCT, atomically replaced): ctgov/{studies,interventions,references,conditions}/data.parquet
Only registry metadata is stored (titles, conditions, intervention names/types/descriptions, sponsors,
reference PMIDs). A device intervention is NOT assumed to be any specific FDA-cleared device.
"""
import datetime
import os
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from .util import Http, atomic_json, log, now

API = 'https://clinicaltrials.gov/api/v2/studies'
FIELDS = ','.join(['NCTId', 'BriefTitle', 'OfficialTitle', 'OverallStatus', 'StudyType', 'Phase', 'StartDate', 'LastUpdatePostDate',
                   'LeadSponsorName', 'LeadSponsorClass', 'CollaboratorName', 'IsFDARegulatedDevice', 'IsFDARegulatedDrug',
                   'OrgStudyId', 'SecondaryId', 'Condition', 'ConditionMeshId', 'InterventionType', 'InterventionName',
                   'InterventionDescription', 'InterventionOtherName', 'InterventionMeshId', 'ReferencePMID', 'ReferenceType'])
SCHEMAS = {
    'studies': pa.schema([('nct', pa.string()), ('title', pa.string()), ('official_title', pa.string()), ('status', pa.string()),
                          ('study_type', pa.string()), ('phases', pa.list_(pa.string())), ('start_date', pa.string()),
                          ('last_update', pa.string()), ('sponsor', pa.string()), ('sponsor_class', pa.string()),
                          ('collaborators', pa.list_(pa.string())), ('is_fda_regulated_device', pa.bool_()),
                          ('is_fda_regulated_drug', pa.bool_()), ('org_study_id', pa.string()),
                          ('secondary_ids', pa.list_(pa.string())), ('has_device_intervention', pa.bool_()),
                          ('fetched_at', pa.string()), ('fetch_mode', pa.string())]),
    'interventions': pa.schema([('nct', pa.string()), ('idx', pa.int32()), ('type', pa.string()), ('name', pa.string()),
                                ('description', pa.string()), ('other_names', pa.list_(pa.string())), ('mesh_ids', pa.list_(pa.string()))]),
    'references': pa.schema([('nct', pa.string()), ('pmid', pa.int64()), ('type', pa.string())]),
    'conditions': pa.schema([('nct', pa.string()), ('condition', pa.string()), ('mesh_ids', pa.list_(pa.string()))]),
}


def parse_study(s, mode):
    ps, ds = s.get('protocolSection', {}), s.get('derivedSection', {})
    ident, status = ps.get('identificationModule', {}), ps.get('statusModule', {})
    spon, over = ps.get('sponsorCollaboratorsModule', {}), ps.get('oversightModule', {})
    design, arms = ps.get('designModule', {}), ps.get('armsInterventionsModule', {})
    nct = ident.get('nctId')
    ivs = arms.get('interventions', []) or []
    iv_mesh = [m.get('id') for m in ds.get('interventionBrowseModule', {}).get('meshes', []) or []]
    study = dict(nct=nct, title=ident.get('briefTitle'), official_title=ident.get('officialTitle'), status=status.get('overallStatus'),
                 study_type=design.get('studyType'), phases=design.get('phases') or [],
                 start_date=(status.get('startDateStruct') or {}).get('date'),
                 last_update=(status.get('lastUpdatePostDateStruct') or {}).get('date'),
                 sponsor=(spon.get('leadSponsor') or {}).get('name'), sponsor_class=(spon.get('leadSponsor') or {}).get('class'),
                 collaborators=[c.get('name') for c in spon.get('collaborators', []) or [] if c.get('name')],
                 is_fda_regulated_device=over.get('isFdaRegulatedDevice'), is_fda_regulated_drug=over.get('isFdaRegulatedDrug'),
                 org_study_id=(ident.get('orgStudyIdInfo') or {}).get('id'),
                 secondary_ids=[x.get('id') for x in ident.get('secondaryIdInfos', []) or [] if x.get('id')],
                 has_device_intervention=any(i.get('type') == 'DEVICE' for i in ivs), fetched_at=now(), fetch_mode=mode)
    interventions = [dict(nct=nct, idx=i, type=iv.get('type'), name=iv.get('name'), description=iv.get('description'),
                          other_names=iv.get('otherNames') or [], mesh_ids=iv_mesh) for i, iv in enumerate(ivs)]
    refs = []
    for r in ps.get('referencesModule', {}).get('references', []) or []:
        try:
            refs.append(dict(nct=nct, pmid=int(r['pmid']), type=r.get('type')))
        except (KeyError, TypeError, ValueError):
            pass
    cmesh = [m.get('id') for m in ds.get('conditionBrowseModule', {}).get('meshes', []) or []]
    conditions = [dict(nct=nct, condition=c, mesh_ids=cmesh) for c in ps.get('conditionsModule', {}).get('conditions', []) or []]
    return study, interventions, refs, conditions


def fetch_pages(http, params, mode, max_pages=None):
    token, pages = None, 0
    while True:
        p = dict(params, fields=FIELDS, pageSize=1000 if 'filter.advanced' in params else min(1000, params.get('pageSize', 100)))
        if token:
            p['pageToken'] = token
        data = http.get(API, params=p).json()
        for s in data.get('studies', []):
            yield parse_study(s, mode)
        pages += 1
        token = data.get('nextPageToken')
        if not token or (max_pages and pages >= max_pages):
            break


class Store:
    def __init__(self, cfg):
        self.root = cfg.path('ctgov')
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, t):
        return self.root / t / 'data.parquet'

    def read(self, t):
        p = self.path(t)
        return pq.read_table(p).to_pylist() if p.exists() else []

    def merge(self, parsed):
        """Replace rows for every NCT present in `parsed`; atomic per table."""
        new = {t: [] for t in SCHEMAS}
        for study, ivs, refs, conds in parsed:
            new['studies'].append(study)
            new['interventions'] += ivs
            new['references'] += refs
            new['conditions'] += conds
        ncts = {s['nct'] for s in new['studies']}
        for t, rows in new.items():
            keep = [r for r in self.read(t) if r['nct'] not in ncts]
            p = self.path(t)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name('data.parquet.tmp')
            pq.write_table(pa.Table.from_pylist(keep + rows, schema=SCHEMAS[t]), tmp, compression='zstd')
            os.replace(tmp, p)
        return len(ncts)

    def fetched(self):
        return {s['nct']: s['fetched_at'] for s in self.read('studies')}


def run(cfg, device_sweep=False, refresh_days=30, http=None, max_pages=None):
    http = http or Http(per_second=2.0)
    store = Store(cfg)
    report = dict(started=now())
    if device_sweep:
        parsed = list(fetch_pages(http, {'filter.advanced': 'AREA[InterventionType]DEVICE'}, 'device-sweep', max_pages))
        report['device_sweep_studies'] = store.merge(parsed)
        log.info('CT.gov device sweep: %d studies', report['device_sweep_studies'])
    from . import index   # duckdb only for the bulk index; fetch_pages/Store stay dependency-light
    con = index.connect(cfg, extra=False)
    wanted = [r[0] for r in con.execute("SELECT DISTINCT value FROM regids WHERE scheme = 'nct' ORDER BY 1").fetchall()]
    have = store.fetched()
    cutoff = (datetime.datetime.utcnow() - datetime.timedelta(days=refresh_days)).strftime('%Y-%m-%dT%H:%M:%SZ')
    todo = [n for n in wanted if n not in have or have[n] < cutoff]
    parsed = []
    for i in range(0, len(todo), 100):
        chunk = todo[i:i + 100]
        parsed += list(fetch_pages(http, {'filter.ids': ','.join(chunk), 'pageSize': 100}, 'targeted'))
    found = store.merge(parsed) if parsed else 0
    report.update(pubmed_ncts=len(wanted), requested=len(todo), found=found,
                  not_found=sorted(set(todo) - {p[0]['nct'] for p in parsed})[:50],
                  stored_studies=len(store.fetched()), finished=now())
    atomic_json(store.root / 'ctgov-report.json', report)
    return report
