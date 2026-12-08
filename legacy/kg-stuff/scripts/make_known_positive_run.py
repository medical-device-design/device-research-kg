"""Fetch REAL PubMed records (efetch) + PubTator3 documents for a PMID list and write them in pubmed-scraper's run layout
(raw/<topic>/<run>/efetch-*.xml, pmids.txt, pubtator/, manifest.json written last), so the graph builder can be tested on
known-positive cases (records known to cite FDA identifiers / product codes / NCT numbers). Manifests are marked
`emulated_by` so they are never mistaken for runs of the real scraper.

usage: python scripts/make_known_positive_run.py PMIDS.json OUT_DATA_DIR [--topic known_positives]
PMIDS.json: {"fda": [...], "nct": [...]} or a plain list. NCBI_API_KEY is used if set (never printed or stored).
"""
import argparse
import hashlib
import json
import os
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

EFETCH = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi'
PUBTATOR = 'https://www.ncbi.nlm.nih.gov/research/pubtator3-api/publications/export/biocjson'


def post(url, data, pause):
    for attempt in range(5):
        time.sleep(pause)
        try:
            with urlopen(Request(url, data=urlencode(data).encode(), headers={'User-Agent': 'mdkg-known-positives/1.0'}), timeout=120) as r:
                return r.read()
        except OSError:
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('pmids')
    ap.add_argument('out')
    ap.add_argument('--topic', default='known_positives')
    a = ap.parse_args()
    data = json.loads(Path(a.pmids).read_text())
    pmids = sorted({str(p) for v in (data.values() if isinstance(data, dict) else [data]) for p in v}, key=int)
    key = os.environ.get('NCBI_API_KEY')
    pause = 0.11 if key else 0.34
    run_name = time.strftime('%Y%m%d-%H%M%S')
    run = Path(a.out) / 'raw' / a.topic / run_name
    (run / 'pubtator').mkdir(parents=True)
    (run / 'pmids.txt').write_text(''.join(p + '\n' for p in pmids))
    files, records = [], 0
    for b, i in enumerate(range(0, len(pmids), 200), 1):
        params = dict(db='pubmed', retmode='xml', id=','.join(pmids[i:i + 200]), tool='mdkg-known-positives')
        if key:
            params['api_key'] = key
        body = post(EFETCH, params, pause)
        p = run / f'efetch-{b:05d}.xml'
        p.write_bytes(body)
        n = body.count(b'<PubmedArticle>')
        records += n
        files.append(dict(file=p.name, url=EFETCH + '?tool=mdkg-known-positives', pmids_requested=len(pmids[i:i + 200]), records_returned=n,
                          bytes=len(body), sha256=hashlib.sha256(body).hexdigest()))
    pfiles, got = [], set()
    for b, i in enumerate(range(0, len(pmids), 100), 1):
        with urlopen(Request(PUBTATOR + '?' + urlencode(dict(pmids=','.join(pmids[i:i + 100]))), headers={'User-Agent': 'mdkg-known-positives/1.0'}),
                     timeout=180) as r:
            body = r.read()
        time.sleep(0.4)
        p = run / 'pubtator' / f'batch-{b:05d}.json'
        p.write_bytes(body)
        docs = json.loads(body).get('PubTator3', [])
        got |= {str(d.get('pmid')) for d in docs}
        pfiles.append(dict(file=p.name, pmids_requested=len(pmids[i:i + 100]), documents_returned=len(docs), reused=False, bytes=len(body),
                           sha256=hashlib.sha256(body).hexdigest()))
    stamp = time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime())
    note = 'mdkg scripts/make_known_positive_run.py (NOT pubmed-scraper); real NCBI records selected as known positives'
    (run / 'pubtator' / 'manifest.json').write_text(json.dumps(dict(source='PubTator3', api=PUBTATOR, run=run_name, pmids_requested=len(pmids),
                                                                    papers_returned=len(got), pmids_not_in_pubtator=[p for p in pmids if p not in got],
                                                                    started_at=stamp, finished_at=stamp, emulated_by=note, files=pfiles), indent=2))
    (run / 'manifest.json').write_text(json.dumps(dict(topic=a.topic, label='Known positives', query='explicit PMID list', mode='full',
                                                       total_matching=len(pmids), sample_limit=None, sort=None, pmids_requested=len(pmids),
                                                       records_returned=records, started_at=stamp, finished_at=stamp, scraper_version=None,
                                                       emulated_by=note, files=files), indent=2))
    print(json.dumps(dict(run=str(run), pmids=len(pmids), records=records, pubtator_documents=len(got))))


if __name__ == '__main__':
    main()
