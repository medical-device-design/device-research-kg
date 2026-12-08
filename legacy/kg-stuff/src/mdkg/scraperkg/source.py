"""Read pubmed-scraper outputs (read-only) with the scraper's own semantics.

Layout written by pubmed-scraper v0.1 (fetch.py, pubtator.py, export.py):
    <data>/raw/<topic>/<YYYYMMDD-HHMMSS>/pmids.txt, efetch-NNNNN.xml, manifest.json (written last)
    <data>/raw/<topic>/<run>/pubtator/batch-NNNNN.json, manifest.json (written last)
    <data>/processed/<topic>/<run>/papers.jsonl, entities.csv, relations.csv, summary.json, ...
Semantics mirrored from pubmed_scraper/runs.py and parse.py:
  * a run without manifest.json is unfinished and ignored
  * the dataset is the latest finished full|sample run plus every update whose base_run is that run (oldest first)
  * when a PMID appears in several runs, the newest run's copy wins; PubTator3 annotations likewise (newest wins)
Nothing here writes to the scraper directory.
"""
import csv
import hashlib
import json
from pathlib import Path

from lxml import etree

from .. import xmlparse

MODES = ('full', 'sample', 'update')


def read_manifest(run_dir):
    return json.loads((Path(run_dir) / 'manifest.json').read_text(encoding='utf-8'))


def mode_of(m):
    """Runs made before update mode existed have no "mode" field (pubmed_scraper.runs.mode_of)."""
    return m.get('mode') or ('sample' if m.get('sample_limit') else 'full')


def finished_runs(topic_dir):
    topic_dir = Path(topic_dir)
    return sorted(p for p in topic_dir.iterdir() if (p / 'manifest.json').is_file()) if topic_dir.is_dir() else []


def unfinished_runs(topic_dir):
    topic_dir = Path(topic_dir)
    return sorted(p.name for p in topic_dir.iterdir() if p.is_dir() and not (p / 'manifest.json').is_file()) if topic_dir.is_dir() else []


def chain(run_dir):
    """Runs making up the dataset that ends at run_dir, oldest first (pubmed_scraper.runs.chain)."""
    run_dir = Path(run_dir)
    m = read_manifest(run_dir)
    if mode_of(m) != 'update':
        return [run_dir]
    base = run_dir.parent / m['base_run']
    if not (base / 'manifest.json').is_file():
        raise FileNotFoundError(f'update run {run_dir.name} is based on {base.name}, which is missing')
    ups = [r for r in finished_runs(run_dir.parent)
           if base.name < r.name <= run_dir.name and mode_of(read_manifest(r)) == 'update' and read_manifest(r).get('base_run') == base.name]
    return [base] + ups


def current_runs(data_dir, topic, run=None, include_sample=False):
    """The dataset to build: the newest finished full/update run and its chain (or the chain ending at `run`).
    Differs deliberately from the scraper's `parse` default in one way: a `sample` run (fetch --limit N, a quick look) is
    never picked automatically, because it would silently shrink the graph to N papers. Pass include_sample or `run`."""
    topic_dir = Path(data_dir) / 'raw' / topic
    if run:
        return chain(topic_dir / run)
    runs = [r for r in finished_runs(topic_dir) if include_sample or mode_of(read_manifest(r)) in ('full', 'update')]
    if not runs:
        return []
    return chain(runs[-1])


class IntegrityError(RuntimeError):
    pass


def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def verify_run(run_dir, checksums=True):
    """Every file listed in a finished run's manifest must exist with the recorded size (and sha256). Raises IntegrityError."""
    m = read_manifest(run_dir)
    problems = []
    for f in m.get('files', []):
        p = Path(run_dir) / f['file']
        if not p.is_file():
            problems.append(f"missing {f['file']}")
        elif f.get('bytes') is not None and p.stat().st_size != f['bytes']:
            problems.append(f"size mismatch {f['file']}: {p.stat().st_size} != {f['bytes']}")
        elif checksums and f.get('sha256') and _sha256(p) != f['sha256']:
            problems.append(f"sha256 mismatch {f['file']}")
    listed = {f['file'] for f in m.get('files', [])}
    unlisted = sorted(p.name for p in Path(run_dir).glob('efetch-*.xml') if p.name not in listed) if listed else []
    if problems:
        raise IntegrityError(f'{Path(run_dir).name}: ' + '; '.join(problems[:10]))
    return dict(run=Path(run_dir).name, files=len(listed), unlisted_ignored=unlisted)


def pubtator_ok(run_dir, checksums=True):
    """A run's PubTator3 folder is usable only if its manifest exists and every listed batch matches it."""
    folder = Path(run_dir) / 'pubtator'
    if not (folder / 'manifest.json').is_file():
        return False, 'no manifest (annotation unfinished or not started)'
    m = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    for f in m.get('files', []):
        p = folder / f['file']
        if not p.is_file() or (f.get('bytes') is not None and p.stat().st_size != f['bytes']) or (checksums and f.get('sha256') and _sha256(p) != f['sha256']):
            return False, f"batch {f['file']} does not match the PubTator manifest"
    return True, 'ok'


def processed_stable(folder, quiet_seconds=120):
    """processed/<topic>/<run>/ is rewritten in place by the scraper's `parse`; use it only when summary.json (written last) is
    present, not older than papers.jsonl, and nothing changed in the last quiet_seconds."""
    import time
    folder = Path(folder)
    if not (folder / 'summary.json').is_file() or not (folder / 'papers.jsonl').is_file():
        return False, 'summary.json or papers.jsonl missing (parse unfinished)'
    if (folder / 'summary.json').stat().st_mtime < (folder / 'papers.jsonl').stat().st_mtime:
        return False, 'summary.json older than papers.jsonl (parse in progress)'
    newest = max(p.stat().st_mtime for p in folder.iterdir() if p.is_file())
    if time.time() - newest < quiet_seconds:
        return False, f'files modified less than {quiet_seconds}s ago'
    return True, 'ok'


def processed_dir(data_dir, topic, runs):
    """processed/<topic>/<latest run of the chain>/ if `parse` was run for that dataset."""
    if not runs:
        return None
    p = Path(data_dir) / 'processed' / topic / runs[-1].name
    return p if (p / 'papers.jsonl').is_file() else None


def fingerprint(runs):
    """Identity of a dataset: run names + manifest hashes (+ PubTator manifest hashes)."""
    parts = []
    for r in runs:
        parts.append([r.name, hashlib.sha256((r / 'manifest.json').read_bytes()).hexdigest()[:16],
                      hashlib.sha256((r / 'pubtator' / 'manifest.json').read_bytes()).hexdigest()[:16]
                      if (r / 'pubtator' / 'manifest.json').is_file() else None])
    return parts


def describe(data_dir, topic):
    topic_dir = Path(data_dir) / 'raw' / topic
    runs = current_runs(data_dir, topic)
    out = dict(data_dir=str(data_dir), topic=topic, finished_runs=[], unfinished_runs=unfinished_runs(topic_dir),
               current_chain=[r.name for r in runs], processed=str(processed_dir(data_dir, topic, runs) or ''))
    for r in finished_runs(topic_dir):
        m = read_manifest(r)
        out['finished_runs'].append(dict(run=r.name, mode=mode_of(m), records_returned=m.get('records_returned'),
                                         pmids_requested=m.get('pmids_requested'), base_run=m.get('base_run'),
                                         pubtator='done' if (r / 'pubtator' / 'manifest.json').is_file() else
                                         'partial' if (r / 'pubtator').is_dir() else 'not yet',
                                         efetch_files=len(list(r.glob('efetch-*.xml'))), emulated_by=m.get('emulated_by')))
    return out


# ---------------------------------------------------------------- raw records
def iter_raw(runs, stats):
    """Yield (pmid, element_bytes_sha, rec, children, abstract, run, file) newest run first, first copy of a PMID wins."""
    stats.setdefault('records', 0)
    stats.setdefault('duplicates_skipped', 0)
    stats.setdefault('book_articles', 0)
    stats.setdefault('quarantined', 0)
    seen = set()
    for run in sorted(runs, key=lambda p: p.name, reverse=True):
        for path in sorted(run.glob('efetch-*.xml')):
            for kind, e in xmlparse.iter_records(str(path)):
                if kind != 'upsert':
                    continue
                if e.tag == 'PubmedBookArticle':
                    stats['book_articles'] += 1
                try:
                    rec, children, abstract = xmlparse.parse_article(e)
                except ValueError:
                    stats['quarantined'] += 1
                    continue
                if rec['pmid'] in seen:
                    stats['duplicates_skipped'] += 1
                    continue
                seen.add(rec['pmid'])
                stats['records'] += 1
                sha = hashlib.sha256(etree.tostring(e, method='c14n')).hexdigest()[:24]
                yield rec['pmid'], sha, rec, children, abstract, run.name, path.name


class PubTatorIndex:
    """pmid -> newest annotated document across the chain. Batches are read lazily (small LRU).
    Runs whose pubtator/ folder has no manifest, or whose batches do not match it, are skipped (never half-read)."""

    def __init__(self, runs, checksums=True):
        self.where, self.not_in_pubtator, self.unannotated_runs, self.skipped = {}, set(), [], {}
        for run in sorted(runs, key=lambda p: p.name, reverse=True):
            folder = run / 'pubtator'
            ok, why = pubtator_ok(run, checksums)
            if not ok:
                self.unannotated_runs.append(run.name)
                self.skipped[run.name] = why
                continue
            m = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
            self.not_in_pubtator.update(str(p) for p in m.get('pmids_not_in_pubtator', []))
            for path in sorted(folder.glob('batch-*.json')):
                for doc in self._read(path):
                    pmid = _doc_pmid(doc)
                    if pmid and pmid not in self.where:
                        self.where[pmid] = path
        self._cache = {}

    @staticmethod
    def _read(path):
        try:
            data = json.loads(Path(path).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return []
        docs = data.get('PubTator3') if isinstance(data, dict) else None
        return docs if isinstance(docs, list) else []

    def get(self, pmid):
        path = self.where.get(str(pmid))
        if path is None:
            return None
        if path not in self._cache:
            if len(self._cache) >= 8:
                self._cache.pop(next(iter(self._cache)))
            self._cache[path] = {_doc_pmid(d): d for d in self._read(path)}
        return self._cache[path].get(str(pmid))


def _doc_pmid(doc):
    return str(doc.get('pmid') or doc.get('id') or '').split('|')[0].strip()


# ---------------------------------------------------------------- processed tables (fallback when raw XML is absent)
def _pub_date(s):
    parts = (s or '').split('-')
    y = int(parts[0]) if parts and parts[0].isdigit() else None
    m = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
    d = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
    return y, m, d


def processed_record(r, pubtype_ui):
    """papers.jsonl record (pubmed_scraper.parse.parse_article) -> (rec, children, abstract) in mdkg's schema."""
    import datetime
    y, m, d = _pub_date(r.get('pub_date'))
    try:
        date = datetime.date(y, m or 1, d or 1) if y else None
    except ValueError:
        date = None
    rec = dict(pmid=int(r['pmid']), version=1, kind='article', title=r.get('title') or '', vernacular_title=None,
               journal_title=r.get('journal'), journal_iso=r.get('journal_iso'), issn_print=r.get('issn'), volume=r.get('volume'),
               issue=r.get('issue'), pages=r.get('pages'), pub_year=y, pub_month=m, pub_day=d, medline_date=None, pub_date=date,
               nlm_unique_id=None, issn_linking=None, doi=(r.get('doi') or '').lower() or None, pmcid=(r.get('pmcid') or '').upper() or None,
               languages=r.get('languages') or [], citation_status=r.get('citation_status'), pub_status=None)
    mesh = [dict(pos=i, ui=h.get('ui'), name=h.get('term'), major=bool(h.get('major')) and not any(q.get('major') for q in h.get('qualifiers') or []),
                 q_uis=[q.get('ui') for q in h.get('qualifiers') or []], q_names=[q.get('term') for q in h.get('qualifiers') or []],
                 q_major=[bool(q.get('major')) for q in h.get('qualifiers') or []]) for i, h in enumerate(r.get('mesh') or [], 1)]
    authors = [dict(pos=i, last=a.get('last_name'), fore=a.get('fore_name'), initials=a.get('initials'), suffix=None,
                    collective=a.get('collective_name'), orcid=a.get('orcid'), equal_contrib=False,
                    affiliations=a.get('affiliations') or [], affiliation_ids=[]) for i, a in enumerate(r.get('authors') or [], 1)]
    children = dict(
        authors=authors, mesh=mesh,
        pubtypes=[dict(ui=pubtype_ui.get(p), name=p) for p in r.get('publication_types') or [] if p],
        ids=[dict(scheme='doi', value=r['doi'], origin='papers.jsonl')] if r.get('doi') else [],
        grants=[dict(grant_id=g.get('id'), acronym=None, agency=g.get('agency'), country=g.get('country')) for g in r.get('grants') or []],
        keywords=[dict(owner=None, keyword=k, major=False) for k in r.get('keywords') or []],
        chemicals=[dict(ui=c.get('ui'), name=c.get('name'), registry=c.get('registry_number')) for c in r.get('chemicals') or []],
        suppl=[], corrections=[dict(reftype='RetractionIn', ref_pmid=None)] if r.get('is_retracted') else [], refs=[],
        databanks=[dict(bank=db.get('name'), accession=acc) for db in r.get('databanks') or [] for acc in db.get('accessions') or []])
    rec.update(has_abstract=bool(r.get('abstract')), abstract_chars=len(r.get('abstract') or ''), n_authors=len(authors), n_mesh=len(mesh), n_refs=0)
    return rec, children, r.get('abstract') or ''


def iter_processed(folder, stats, pubtype_ui):
    stats.setdefault('records', 0)
    with open(Path(folder) / 'papers.jsonl', encoding='utf-8') as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            rec, children, abstract = processed_record(r, pubtype_ui)
            stats['records'] += 1
            yield rec['pmid'], hashlib.sha256(line.encode()).hexdigest()[:24], rec, children, abstract, r.get('source_run'), r.get('source_file')


def processed_entities(folder):
    """entities.csv / relations.csv (one row per paper-entity, aggregated) -> pmid -> (entities, relations)."""
    folder = Path(folder)
    ents, rels = {}, {}
    if (folder / 'entities.csv').is_file():
        with open(folder / 'entities.csv', encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f):
                ents.setdefault(r['pmid'], []).append(r)
    if (folder / 'relations.csv').is_file():
        with open(folder / 'relations.csv', encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f):
                rels.setdefault(r['pmid'], []).append(r)
    return ents, rels
