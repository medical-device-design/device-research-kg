"""Score in-vitro extraction against reference labels (human or LLM; see review-template for the human workflow).

Reference file: JSON lines {"pmid", "study_models", "model_types", "endpoints", "device_types", "materials", ...} with labels from
taxonomy.py / invitro.MATERIALS. Predictions come from re-running the current extractor on the scraper's raw records, or from a
saved predictions JSON (e.g. an earlier extractor version). Micro precision/recall per dimension with Wilson 95% intervals, and
per-label counts. Materials are scored only on the controlled vocabulary (out-of-vocabulary materials are reported separately).
"""
import json
from collections import Counter, defaultdict
from pathlib import Path

from .. import xmlparse
from ..util import wilson
from . import invitro, source

DIMS = ('study_models', 'model_types', 'endpoints', 'device_types', 'materials')


def load_reference(paths):
    ref = {}
    for p in paths:
        for line in Path(p).read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                ref[int(r['pmid'])] = r
    return ref


def predict(data_dir, topic, pmids):
    """Run the current extractor (in-vitro part) on the given PMIDs from the scraper's raw runs."""
    runs = source.current_runs(data_dir, topic)
    pt = source.PubTatorIndex(runs)
    want, out, stats = set(pmids), {}, {}
    for pmid, _sha, rec, children, abstract, _run, _f in source.iter_raw(runs, stats):
        if pmid not in want:
            continue
        texts = [('title', rec.get('title') or '')]
        if children['keywords']:
            texts.append(('keyword', ' ; '.join(k['keyword'] for k in children['keywords'])))
        if abstract:
            texts.append(('abstract', abstract))
        doc = pt.get(pmid)
        pt_types = {a.get('infons', {}).get('type') for p in (doc or {}).get('passages', []) for a in p.get('annotations', [])
                    if (a.get('infons') or {}).get('valid')}
        inv = invitro.extract(texts, [h['name'] for h in children['mesh'] if h['name']], [p['name'] for p in children['pubtypes'] if p['name']],
                              {h['name'] for h in children['mesh'] if h['major']}, pt_types)
        out[pmid] = dict(study_models=sorted({m['model'] for m in inv['study_models']}), model_types=sorted({m['model_type'] for m in inv['model_types']}),
                         endpoints=sorted({e['endpoint'] for e in inv['endpoints']}), device_types=sorted({d['device_type'] for d in inv['device_types']}),
                         materials=sorted({m['material'] for m in inv['materials'] if m['method'] == 'lexicon'}))
    return out


def score(ref, pred):
    vocab = set(invitro.MATERIALS)
    res, per_label, errors = {}, {d: defaultdict(Counter) for d in DIMS}, {d: Counter() for d in DIMS}
    oov = sum(len(r.get('other_materials') or []) for r in ref.values())
    for d in DIMS:
        tp = fp = fn = 0
        for pmid, r in ref.items():
            g = set(r.get(d) or [])
            if d == 'materials':
                g &= vocab
            p = set((pred.get(pmid) or {}).get(d) or [])
            for x in p & g:
                per_label[d][x]['tp'] += 1
            for x in p - g:
                per_label[d][x]['fp'] += 1
                errors[d][('FP', x)] += 1
            for x in g - p:
                per_label[d][x]['fn'] += 1
                errors[d][('FN', x)] += 1
            tp, fp, fn = tp + len(p & g), fp + len(p - g), fn + len(g - p)
        res[d] = dict(tp=tp, fp=fp, fn=fn, precision=wilson(tp, tp + fp), recall=wilson(tp, tp + fn),
                      f1=round(2 * tp / (2 * tp + fp + fn), 4) if tp else 0.0)
    all_tp = sum(res[d]['tp'] for d in DIMS)
    all_fp = sum(res[d]['fp'] for d in DIMS)
    all_fn = sum(res[d]['fn'] for d in DIMS)
    res['all'] = dict(tp=all_tp, fp=all_fp, fn=all_fn, precision=wilson(all_tp, all_tp + all_fp), recall=wilson(all_tp, all_tp + all_fn))
    res['records'] = len(ref)
    res['out_of_vocabulary_materials_in_reference'] = oov
    res['per_label'] = {d: {k: dict(v) for k, v in sorted(per_label[d].items())} for d in DIMS}
    res['top_errors'] = {d: [[a, b, n] for (a, b), n in errors[d].most_common(15)] for d in DIMS}
    return res


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--scraper-data', required=True)
    ap.add_argument('--topic', default='in_vitro')
    ap.add_argument('--reference', nargs='+', required=True)
    ap.add_argument('--predictions', help='saved predictions JSON (pmid -> labels) instead of running the extractor')
    ap.add_argument('--out')
    a = ap.parse_args(argv)
    ref = load_reference(a.reference)
    pred = {int(k): v for k, v in json.loads(Path(a.predictions).read_text()).items()} if a.predictions else predict(a.scraper_data, a.topic, ref)
    res = score(ref, pred)
    if a.out:
        Path(a.out).write_text(json.dumps(dict(res, predictions={str(k): v for k, v in pred.items()}), indent=1))
    print(json.dumps({k: v for k, v in res.items() if k not in ('per_label',)}, indent=1))


if __name__ == '__main__':
    main()
