"""Coverage evaluation: stratified samples, blind annotation templates, metric scoring.

Recall strata are selected WITHOUT the detector (random, unindexed, no-abstract, and PubMed
text-word topic queries that exclude the corresponding MeSH so MeSH cannot make recall circular).
Precision strata are selected BY the detector (levels, lexical-only, brand, ambiguous terms...).
Templates never show detector output. Labels: relevant | incidental | not_relevant | unsure.
  relevant     a medical device (incl. IVD, imaging equipment, SaMD) is a subject of the study: evaluated,
               developed, compared, its safety/performance/use/regulation studied, or a device-based therapy studied
  incidental   a device is used only as a routine tool (e.g. MRI to measure an outcome; catheter in a drug trial)
  not_relevant no medical device involvement (incl. non-medical "devices", lab equipment as such)
Metrics are reported per stratum with Wilson 95% intervals, under strict (incidental = negative) and
lenient (incidental = positive) policies, at both detector thresholds (candidate, high).
"""
import csv
import json
import random
from pathlib import Path

from . import index
from .ingest import esearch, eutils_fetch
from .util import atomic_json, log, now, wilson  # noqa: F401  (wilson re-exported)

TOPIC_QUERIES = {
    'topic_imaging_dx': '("magnetic resonance imaging"[tiab] OR "computed tomography"[tiab] OR ultrasound[tiab] OR "point-of-care"[tiab] OR "rapid antigen"[tiab]) NOT ("Diagnostic Imaging"[Mesh] OR "Point-of-Care Systems"[Mesh])',
    'topic_robotics': '("robot-assisted"[tiab] OR "robotic surgery"[tiab] OR "da Vinci"[tiab]) NOT "Robotic Surgical Procedures"[Mesh]',
    'topic_implants': '(implant[tiab] OR prosthesis[tiab] OR arthroplasty[tiab] OR stent[tiab]) NOT ("Prostheses and Implants"[Mesh] OR "Prosthesis Implantation"[Mesh] OR "Stents"[Mesh])',
    'topic_resp_dialysis': '(hemodialysis[tiab] OR "mechanical ventilation"[tiab] OR CPAP[tiab] OR ECMO[tiab]) NOT ("Renal Dialysis"[Mesh] OR "Respiration, Artificial"[Mesh] OR "Extracorporeal Membrane Oxygenation"[Mesh])',
    'topic_samd_ai': '("software as a medical device"[tiab] OR "FDA-cleared"[tiab] OR "FDA cleared"[tiab] OR "digital therapeutic"[tiab] OR ("deep learning"[tiab] AND diagnosis[tiab])) NOT "Software"[Mesh]',
    'topic_neurostim': '("deep brain stimulation"[tiab] OR "spinal cord stimulation"[tiab] OR neuromodulation[tiab] OR "cochlear implant"[tiab]) NOT "Electric Stimulation Therapy"[Mesh]',
    'topic_fda_ids': '"510(k)"[tiab] OR "premarket approval"[tiab] OR "De Novo"[tiab] OR "humanitarian device exemption"[tiab]',
    'topic_ivd': '("diagnostic accuracy"[tiab] AND (assay[tiab] OR test[tiab] OR kit[tiab])) NOT "Reagent Kits, Diagnostic"[Mesh]',
}
RECALL_STRATA = {'random', 'unindexed', 'no_abstract'} | set(TOPIC_QUERIES)
AMBIGUOUS = ('catheter', 'imaging modality', 'laser therapy device', 'implant', 'IVD performance', 'protective equipment',
             'AI diagnostic', 'endoscopy', 'surgical device', 'mechanical ventilation')
TEMPLATE_COLS = ['sample_id', 'stratum', 'pmid', 'pubmed_url', 'title', 'journal', 'year', 'mesh_terms', 'keywords', 'has_abstract',
                 'label', 'device_category', 'device_names', 'fda_identifiers_seen', 'reviewer', 'notes']




def sample(cfg, out, per_stratum=60, seed=20261022, topic_pool=2000, fetch_topics=True, exclude=()):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    picks = {}
    exclude = {int(x) for x in exclude}
    if fetch_topics:
        for name, q in TOPIC_QUERIES.items():
            r = esearch(cfg, q, retmax=topic_pool)
            pool = [p for p in r['pmids'] if int(p) not in exclude]
            rng.shuffle(pool)
            picks[name] = [int(p) for p in pool[:per_stratum]]
            log.info('topic %s: %d hits, sampled %d', name, r['count'], len(picks[name]))
        con = index.connect(cfg)
        have = {p for (p,) in con.execute('SELECT pmid FROM articles').fetchall()}
        need = sorted({p for v in picks.values() for p in v} - have)
        if need:
            eutils_fetch(cfg, need)  # overlay: selection is detector-independent
        from .link import run as link_run
        link_run(cfg)
    con = index.connect(cfg)
    q = {
        # bulk-file records only (src_order > 0): E-utilities overlays are topic-biased
        'random': 'SELECT pmid FROM articles WHERE src_order > 0',
        'unindexed': 'SELECT pmid FROM articles WHERE n_mesh = 0 AND src_order > 0',
        'no_abstract': 'SELECT pmid FROM articles WHERE NOT has_abstract AND src_order > 0',
        'det_high': "SELECT pmid FROM device_relevance WHERE level = 'high'",
        'det_candidate': "SELECT pmid FROM device_relevance WHERE level = 'candidate'",
        'det_weak': "SELECT pmid FROM device_relevance WHERE level = 'weak'",
        'det_lexical_only': "SELECT pmid FROM device_relevance WHERE level IN ('high','candidate') AND NOT list_has(methods, 'mesh-descriptor') AND NOT list_has(methods, 'mesh-qualifier')",
        'det_brand': "SELECT DISTINCT pmid FROM evidence WHERE method = 'fda-brand-name'",
        'det_ambiguous': "SELECT DISTINCT e.pmid FROM evidence e JOIN device_relevance r USING (pmid) WHERE e.label IN (" +
                         ','.join(f"'{a}'" for a in AMBIGUOUS) + ") AND r.score < 6",
        'det_regulatory_id': "SELECT DISTINCT pmid FROM regids WHERE scheme IN ('510k','pma','denovo','hde','product-code')",
        'ctgov_device_trial': "SELECT DISTINCT t.pmid FROM trial_links t JOIN ct_interventions i USING (nct) WHERE i.type = 'DEVICE'",
        'hard_negative_nonclinical': "SELECT DISTINCT pmid FROM evidence WHERE method = 'context:nonclinical'",
    }
    tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    topic_set = {p for v in picks.values() for p in v}
    for name, sql in q.items():
        if ('ct_interventions' in sql and 'ct_interventions' not in tables) or ('trial_links' in sql and 'trial_links' not in tables):
            continue
        pool = [p for (p,) in con.execute(sql + ' ORDER BY 1').fetchall()
                if p not in exclude and not (name in ('random', 'unindexed', 'no_abstract') and p in topic_set)]
        rng.shuffle(pool)
        n = per_stratum * (3 if name == 'random' else 1)
        picks[name] = pool[:n]
    rows, sid = [], 0
    meta = {r[0]: r for r in con.execute('''SELECT pmid, title, journal_iso, pub_year, has_abstract FROM articles''').fetchall()}
    mesh = dict(con.execute("SELECT pmid, string_agg(name, '; ' ORDER BY pos) FROM mesh GROUP BY 1").fetchall())
    kws = dict(con.execute("SELECT pmid, string_agg(keyword, '; ') FROM keywords GROUP BY 1").fetchall())
    for stratum, pmids in picks.items():
        for p in pmids:
            if p not in meta:
                continue
            sid += 1
            _, title, journal, year, has_abs = meta[p]
            rows.append(dict(sample_id=f'S{sid:05d}', stratum=stratum, pmid=p, pubmed_url=f'https://pubmed.ncbi.nlm.nih.gov/{p}/',
                             title=title, journal=journal, year=year, mesh_terms=mesh.get(p, ''), keywords=kws.get(p, ''),
                             has_abstract=has_abs, label='', device_category='', device_names='', fda_identifiers_seen='',
                             reviewer='', notes=''))
    with (out / 'annotation_template.csv').open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=TEMPLATE_COLS)
        w.writeheader()
        w.writerows(rows)
    (out / 'ANNOTATION_GUIDE.md').write_text(GUIDE)
    manifest = dict(created=now(), seed=seed, per_stratum=per_stratum, strata={k: len(v) for k, v in picks.items()},
                    recall_strata=sorted(RECALL_STRATA & set(picks)), topic_queries=TOPIC_QUERIES, rows=len(rows))
    atomic_json(out / 'sample-manifest.json', manifest)
    return manifest


def score(cfg, labels_path, out=None):
    con = index.connect(cfg)
    pred = {p: (lvl, sc) for p, lvl, sc in con.execute('SELECT pmid, level, score FROM device_relevance').fetchall()}
    labels = list(csv.DictReader(open(labels_path)))
    by = {}
    for r in labels:
        lab = (r.get('label') or '').strip().lower()
        if lab not in ('relevant', 'incidental', 'not_relevant'):
            continue
        by.setdefault(r['stratum'], []).append((int(r['pmid']), lab))
    res = {}
    for stratum, items in sorted(by.items()):
        s = dict(n=len(items), relevant=sum(1 for _, l in items if l == 'relevant'),
                 incidental=sum(1 for _, l in items if l == 'incidental'), recall_stratum=stratum in RECALL_STRATA)
        for policy in ('strict', 'lenient'):
            for thr in ('candidate', 'high'):
                ok_levels = ('high',) if thr == 'high' else ('high', 'candidate')
                tp = fp = fn = tn = 0
                for p, l in items:
                    gold = l == 'relevant' or (policy == 'lenient' and l == 'incidental')
                    hit = pred.get(p, ('none', 0))[0] in ok_levels
                    tp += gold and hit
                    fp += (not gold) and hit
                    fn += gold and not hit
                    tn += (not gold) and not hit
                prec, rec = wilson(tp, tp + fp), wilson(tp, tp + fn)
                f1 = round(2 * prec[0] * rec[0] / (prec[0] + rec[0]), 4) if prec[0] and rec[0] else None
                s[f'{policy}@{thr}'] = dict(tp=tp, fp=fp, fn=fn, tn=tn, precision=prec, recall=rec, f1=f1,
                                            prevalence=wilson(tp + fn, len(items)))
        res[stratum] = s
    report = dict(scored_at=now(), labels=str(labels_path), labeled=sum(len(v) for v in by.values()), strata=res,
                  note='precision/recall tuples are (estimate, wilson95_low, wilson95_high). Recall is meaningful only in recall strata; '
                       'precision only where the detector selects or in random. Labels are not a gold standard unless produced by '
                       'independent qualified human reviewers with adjudication.')
    if out:
        atomic_json(out, report)
    return report


def link_sample(cfg, out, n=100, seed=20261022):
    """Sample asserted FDA links and name candidates for review (correct | incorrect | unsure)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    con = index.connect(cfg)
    rng = random.Random(seed)
    rows = []
    groups = {
        'asserted_identifier': '''SELECT l.pmid, l.scheme || ':' || l.value || coalesce('/' || l.supplement, ''), l.fda_iri,
                                 coalesce(l.trade_name, l.device_name), l.applicant, l.location FROM fda_links l WHERE l.status = 'asserted' ''',
        'candidate_identifier': '''SELECT l.pmid, l.scheme || ':' || l.value, l.fda_iri, coalesce(l.trade_name, l.device_name), l.applicant, l.location
                                   FROM fda_links l WHERE l.status = 'candidate' ''',
        'product_code': '''SELECT pmid, 'product-code:' || value, fda_iri, device_name, NULL, location FROM fda_links WHERE status = 'category' ''',
        'name_full': '''SELECT pmid, alias, fda_iri, fda_name, applicant, location FROM name_candidates WHERE variant = 'full' ''',
        'name_prefix': '''SELECT pmid, alias, fda_iri, fda_name, applicant, location FROM name_candidates WHERE variant = 'prefix' ''',
        'name_with_manufacturer': '''SELECT pmid, alias, fda_iri, fda_name, applicant, location FROM name_candidates WHERE manufacturer_in_affiliation''',
    }
    tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    titles = dict(con.execute('SELECT pmid, title FROM articles').fetchall())
    for g, sql in groups.items():
        if ('name_candidates' in sql and 'name_candidates' not in tables) or ('fda_links' in sql and 'fda_links' not in tables):
            continue
        pool = con.execute(sql + ' ORDER BY 1, 3').fetchall()
        # one row per (pmid, matched string) so one paper with 20 sibling records is not over-weighted
        seen, uniq = set(), []
        for r in pool:
            if (r[0], r[1]) not in seen:
                seen.add((r[0], r[1]))
                uniq.append(r)
        rng.shuffle(uniq)
        for pmid, matched, fda_iri, fda_name, applicant, loc in uniq[:n]:
            rows.append(dict(group=g, pmid=pmid, title=titles.get(pmid), matched=matched, fda_iri=fda_iri, fda_name=fda_name,
                             applicant=applicant, location=loc, judgement='', reviewer='', notes=''))
    with (out / 'link_review_template.csv').open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ['group'])
        w.writeheader()
        w.writerows(rows)
    return dict(rows=len(rows), groups={g: sum(1 for r in rows if r['group'] == g) for g in groups})


def score_links(labels_path):
    rows = list(csv.DictReader(open(labels_path)))
    out = {}
    for g in sorted({r['group'] for r in rows}):
        items = [r['judgement'].strip().lower() for r in rows if r['group'] == g and r['judgement'].strip().lower() in ('correct', 'incorrect')]
        out[g] = dict(n=len(items), correct=items.count('correct'), precision=wilson(items.count('correct'), len(items)))
    return out


GUIDE = '''# Annotation guide: medical-device relevance

For each row open the PubMed URL and read title + abstract (+ MeSH). Do not consult detector output.
Fill `label` with exactly one of:

- **relevant**: a medical device is a subject of the work. Includes: device evaluation, development, comparison,
  performance/accuracy (incl. in-vitro diagnostics, imaging systems, software as a medical device, AI tools intended
  for diagnosis/triage), safety/complications/failure/recall, regulation/clearance, device-based therapy as the studied
  intervention (implants, stents, dialysis, ventilation, neurostimulation, robotic surgery, CGM/insulin pumps, prosthetics).
- **incidental**: a device is used only as a routine tool and is not studied (e.g. MRI used to measure an outcome;
  a central line placed during a drug trial; ELISA used in basic research).
- **not_relevant**: no medical-device involvement, including non-medical "devices" (electronics, energy, sensors for
  industry), laboratory equipment as such, and the words device/system/model used generically.
- **unsure**: not enough information (explain in notes).

Optional: `device_category` (imaging, ivd, implant, cardiovascular, orthopedic, surgical/robotic, respiratory, dialysis,
neurostimulation, monitoring/wearable, software/AI, dental, ophthalmic, other), `device_names`, `fda_identifiers_seen`.
Two independent reviewers per row are recommended; adjudicate disagreements and report Cohen's kappa.
'''
