"""Fuseki import workflow (Apache Jena 5.2.0 CLI): build a NEW TDB2 store offline with every source in its own named graph.

  python -m mdkg.fusekiload plan   --jena JENA_HOME --loc NEW_TDB2_DIR --fda-manifest load_list.txt [--sample F ...] [--pubmed RDF_DIR ...]
  python -m mdkg.fusekiload build  (same arguments)          stage N-Quads, then one tdb2.tdbloader run into NEW_TDB2_DIR
  python -m mdkg.fusekiload verify --jena JENA_HOME --loc NEW_TDB2_DIR      read-only checks with tdb2.tdbquery (no server needed)
  python -m mdkg.fusekiload config --loc NEW_TDB2_DIR --dataset NAME --out FILE   read-only Fuseki assembler config for a NEW server

Named graphs (also described in <urn:mdkg:catalog>, dcterms:type + dcterms:description + dcterms:source):
  urn:mdkg:fda:<profile>:<file>              complete FDA dataset files from the manifest       (kind fda-full)
  urn:mdkg:fda-sample:<profile>:<file>       MAUDE / UDI SAMPLES (e.g. bigtest6 DSP/BTR/FRN)  (kind fda-sample)
  urn:mdkg:ontology:fda-<profile>:<file>     FDA ontology / UDI extension                       (kind fda-ontology)
  urn:mdkg:scraper:<topic>:publications-bNN  PubMed main graphs                                  (kind pubmed-main)
  urn:mdkg:scraper:<topic>:candidates-bNN    PubMed review-only candidates, separate graphs      (kind pubmed-candidates; --candidates omit to leave out)
Safety: never writes into an existing store, a running Fuseki's --loc, or a --protect path; staging and the store are new folders;
nothing is started, stopped or published. The served dataset (config) is read-only and uses the union of all graphs as default graph.
"""
import argparse
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import fdaprofile, localkg

DEFAULT_PROTECT = ('/srv/medical-device-kg/tdb2', '/srv/medical-device-kg/out/pubmed-fuseki-v2/database', '/srv/medical-device-kg/work/tdb-v006')
PMX_ONTOLOGY = Path(__file__).resolve().parents[2] / 'resources' / 'ontology' / 'pmx.ttl'


def running_locations():
    """--loc / --config / tdb2:location values of running Fuseki/Jena processes (read from `ps`)."""
    try:
        out = subprocess.run(['ps', '-eo', 'args'], capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return set()
    locs = set()
    for line in out.splitlines():
        if 'java' in line.split(' ', 1)[0] and ('fuseki' in line.lower() or 'tdb' in line.lower()):    # Java servers/loaders only
            locs.update(Path(m).resolve() for m in re.findall(r'--loc(?:ation)?[= ](\S+)', line))
    return locs


def entries(a):
    """[(graph, source path, kind)] in load order."""
    prof = fdaprofile.get(a.fda_profile)
    out = localkg.fda_release_files(a.fda_manifest, a.sample, prof) if a.fda_manifest else []
    for d in a.pubmed or []:
        d = Path(d).resolve()
        for f in sorted(d.glob('*.nt.gz')):
            cand = f.name.startswith('candidates')
            if cand and a.candidates == 'omit':
                continue
            out.append((localkg.graph_for(d, f.name[:-len('.nt.gz')]), f, 'pubmed-candidates' if cand else 'pubmed-main'))
        onto = d / 'ontology' / 'pmx.ttl'
        out.append(('urn:mdkg:ontology:pmx', onto if onto.exists() else PMX_ONTOLOGY, 'pubmed-ontology'))
    seen, uniq = set(), []
    for e in out:                                   # the pmx ontology may be listed once per PubMed release
        if e[0] not in seen:
            seen.add(e[0])
            uniq.append(e)
    return uniq


def preflight(a, es):
    loc = Path(a.loc).resolve()
    problems = []
    if loc.exists() and any(loc.iterdir()):
        problems.append(f'{loc} exists and is not empty: this workflow only builds NEW stores')
    protect = {Path(p).resolve() for p in list(DEFAULT_PROTECT) + list(a.protect or [])} | running_locations()
    for p in protect:
        if loc == p or p in loc.parents or loc in p.parents:
            problems.append(f'{loc} overlaps a protected or running store {p}')
    missing = [str(p) for _, p, _ in es if not Path(p).exists()]
    if missing:
        problems.append(f'missing source files: {missing[:5]}' + (' ...' if len(missing) > 5 else ''))
    size = sum(Path(p).stat().st_size for _, p, _ in es if Path(p).exists())
    parent = loc.parent if loc.parent.exists() else Path('.')
    free = shutil.disk_usage(parent).free
    need = size * 6                                 # staging (gzip N-Quads) + TDB2 indexes, conservative
    if free < need:
        problems.append(f'free space {free / 2**30:.1f} GiB < estimated need {need / 2**30:.1f} GiB')
    jena = Path(a.jena) / 'bin'
    for tool in ('riot', 'tdb2.tdbloader', 'tdb2.tdbquery'):
        if not (jena / tool).exists():
            problems.append(f'{jena / tool} not found')
    return dict(loc=str(loc), sources=len(es), source_gib=round(size / 2**30, 2), free_gib=round(free / 2**30, 1),
                estimated_need_gib=round(need / 2**30, 1), protected=sorted(str(p) for p in protect), problems=problems)


def _quads_from_nt(lines, graph, out):
    n = 0
    tail = f' <{graph}> .\n'
    for line in lines:
        s = line.rstrip('\n')
        if s and not s.startswith('#'):
            if not s.endswith(' .'):
                raise ValueError(f'unexpected N-Triples line in {graph}: {s[:120]}')
            out.write(s[:-2] + tail)
            n += 1
    return n


def stage(a, es, staging):
    staging.mkdir(parents=True)
    (staging / '.mdkg-staging').write_text('created by mdkg.fusekiload; safe to delete\n')
    riot = str(Path(a.jena) / 'bin' / 'riot')
    counts = []
    for i, (g, path, kind) in enumerate(es):
        target = staging / f'{i:04d}-{re.sub(r"[^A-Za-z0-9_.-]", "_", g)}.nq.gz'
        t0 = time.monotonic()
        with gzip.open(target, 'wt', encoding='utf-8', compresslevel=1) as out:
            if str(path).endswith('.nt.gz'):
                with gzip.open(path, 'rt', encoding='utf-8') as fh:
                    n = _quads_from_nt(fh, g, out)
            else:                                   # Turtle -> N-Triples with Jena riot (validates while converting)
                proc = subprocess.Popen([riot, '--output=nt', str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                        encoding='utf-8', env=dict(os.environ, JVM_ARGS=a.jvm_args))
                n = _quads_from_nt(proc.stdout, g, out)
                err = proc.stderr.read()
                if proc.wait() != 0:
                    raise RuntimeError(f'riot failed on {path}: {err[-800:]}')
        counts.append(dict(graph=g, kind=kind, source=str(path), staged_triples=n, seconds=round(time.monotonic() - t0, 1)))
        print(f'  staged {n:>10,}  {kind:18s} {g}', flush=True)
    cat = staging / f'{len(es):04d}-catalog.nq.gz'
    with gzip.open(cat, 'wt', encoding='utf-8') as out:
        n = _quads_from_nt(localkg.catalog_ntriples([(g, str(p), k) for g, p, k in es]).splitlines(), localkg.CATALOG_GRAPH, out)
    counts.append(dict(graph=localkg.CATALOG_GRAPH, kind='catalog', source='generated', staged_triples=n))
    return counts


def tdbquery(a, sparql, union=True):
    cmd = [str(Path(a.jena) / 'bin' / 'tdb2.tdbquery'), '--loc', str(a.loc), '--results=json']
    if union:
        cmd += ['--set', 'tdb:unionDefaultGraph=true']
    r = subprocess.run(cmd + [sparql], capture_output=True, text=True, env=dict(os.environ, JVM_ARGS=a.jvm_args), timeout=3600)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-800:])
    res = json.loads(r.stdout)
    cols = res['head']['vars']
    return cols, [[b.get(c, {}).get('value', '') for c in cols] for b in res['results']['bindings']]


def build(a):
    es = entries(a)
    pre = preflight(a, es)
    if pre['problems']:
        raise SystemExit('refusing to build:\n  ' + '\n  '.join(pre['problems']))
    loc = Path(a.loc).resolve()
    staging = Path(a.staging).resolve() if a.staging else loc.parent / (loc.name + '.staging')
    if staging.exists():
        raise SystemExit(f'staging folder {staging} already exists')
    t0 = time.monotonic()
    counts = stage(a, es, staging)
    t1 = time.monotonic()
    cmd = [str(Path(a.jena) / 'bin' / 'tdb2.tdbloader'), '--loc', str(loc), f'--loader={a.loader}'] + sorted(str(p) for p in staging.glob('*.nq.gz'))
    print(f'loading {len(counts)} graphs into {loc} ...', flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True, env=dict(os.environ, JVM_ARGS=a.jvm_args))
    if r.returncode != 0:
        raise SystemExit(f'tdb2.tdbloader failed:\n{r.stderr[-1500:]}')
    report = dict(loc=str(loc), fda_profile=a.fda_profile, fda_manifest=a.fda_manifest, samples=a.sample, pubmed=a.pubmed, candidates=a.candidates,
                  graphs=counts, stage_seconds=round(t1 - t0, 1), load_seconds=round(time.monotonic() - t1, 1),
                  loader_tail=r.stderr.strip().splitlines()[-3:], built_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
    rp = loc.parent / (loc.name + '.load-report.json')
    rp.write_text(json.dumps(report, indent=1))
    if not a.keep_staging and (staging / '.mdkg-staging').exists():
        shutil.rmtree(staging)
    print(json.dumps({k: v for k, v in report.items() if k != 'graphs'}, indent=1))
    print(f'report: {rp}')
    return report


def verify(a):
    """Read-only checks against the new store (before any server opens it)."""
    loc = Path(a.loc).resolve()
    rp = loc.parent / (loc.name + '.load-report.json')
    if not loc.is_dir() or not any(loc.iterdir()) or not rp.exists():   # never let tdb2.tdbquery create a store
        raise SystemExit(f'{loc} is not a store built by this workflow (missing folder or {rp.name})')
    staged = {g['graph']: g for g in json.loads(rp.read_text())['graphs']}
    _, rows = tdbquery(a, 'SELECT ?g (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?s ?p ?o } } GROUP BY ?g', union=False)
    loaded = {g: int(n) for g, n in rows}
    graph_check = []
    for g, info in staged.items():
        n = loaded.get(g, 0)
        graph_check.append(dict(graph=g, kind=info['kind'], staged=info['staged_triples'], loaded=n,
                                ok=0 < n <= info['staged_triples'] or info['staged_triples'] == 0))   # duplicates within a source collapse
    checks = {
        'candidate_status_outside_candidate_graphs': 'PREFIX pmx: <http://medicaldevice.com/ontology/pubmed/> SELECT (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?x pmx:linkStatus "candidate" } FILTER(!CONTAINS(STR(?g), ":candidates-")) }',
        'sample_graphs_not_labelled_sample': 'PREFIX dct: <http://purl.org/dc/terms/> SELECT (COUNT(DISTINCT ?g) AS ?n) WHERE { GRAPH ?g { ?s ?p ?o } FILTER(STRSTARTS(STR(?g), "urn:mdkg:fda-sample:")) FILTER NOT EXISTS { GRAPH <urn:mdkg:catalog> { ?g dct:type "fda-sample" } } }',
        'graphs_without_catalog_entry': 'PREFIX dct: <http://purl.org/dc/terms/> SELECT (COUNT(DISTINCT ?g) AS ?n) WHERE { GRAPH ?g { ?s ?p ?o } FILTER(?g != <urn:mdkg:catalog>) FILTER NOT EXISTS { GRAPH <urn:mdkg:catalog> { ?g dct:type ?k } } }',
    }
    integrity = {k: int(tdbquery(a, q, union=False)[1][0][0]) for k, q in checks.items()}
    reqs = {}
    for name, q in localkg.requirement_queries(a.fda_profile).items():
        if name == 'graphs':
            continue
        try:
            cols, rs = tdbquery(a, q)
            reqs[name] = dict(columns=cols, rows=rs[:15])
        except Exception as exc:
            reqs[name] = dict(error=str(exc)[:300])
    ok = (bool(loaded) and all(g['ok'] for g in graph_check) and set(staged) <= set(loaded) | {g for g, i in staged.items() if i['staged_triples'] == 0}
          and not any(integrity.values()) and not any('error' in v for v in reqs.values()))
    rep = dict(loc=str(loc), ok=ok, graphs=len(loaded), triples=sum(loaded.values()), graph_check=graph_check, integrity=integrity, requirements=reqs)
    out = loc.parent / (loc.name + '.verify.json')
    out.write_text(json.dumps(rep, indent=1))
    print(json.dumps(dict(ok=ok, graphs=len(loaded), triples=sum(loaded.values()), integrity=integrity,
                          graph_mismatches=[g for g in graph_check if not g['ok']][:10],
                          query_errors={k: v['error'] for k, v in reqs.items() if 'error' in v}), indent=1))
    print(f'details: {out}')
    return rep


def fuseki_config(loc, dataset):
    return f'''## Fuseki 5.2.0 assembler config (generated by mdkg.fusekiload): READ-ONLY dataset over the TDB2 store below.
## Start a NEW server on its own port with its OWN FUSEKI_BASE (the full server writes system/, databases/, configuration/ there;
## never point it at the running server's run/ folder). The existing server and its store are not touched. Tested with Fuseki 5.2.0:
##   FUSEKI_HOME=/srv/medical-device-kg/tools/fuseki FUSEKI_BASE=<new empty folder> \\
##     java -Xmx4G -cp $FUSEKI_HOME/fuseki-server.jar org.apache.jena.fuseki.cmd.FusekiCmd --localhost --port=3031 --config=THIS_FILE
## Endpoints: /{dataset}/sparql and /{dataset}/query (SPARQL query), /{dataset}/get (graph store read). Updates are refused (HTTP 405).
PREFIX fuseki: <http://jena.apache.org/fuseki#>
PREFIX tdb2:   <http://jena.apache.org/2016/tdb#>
PREFIX rdf:    <http://www.w3.org/1999/02/22-rdf-syntax-ns#>

<#service> rdf:type fuseki:Service ;
    fuseki:name "{dataset}" ;
    fuseki:endpoint [ fuseki:operation fuseki:query ; fuseki:name "sparql" ] ;
    fuseki:endpoint [ fuseki:operation fuseki:query ; fuseki:name "query" ] ;
    fuseki:endpoint [ fuseki:operation fuseki:gsp-r ; fuseki:name "get" ] ;
    fuseki:dataset <#dataset> .

<#dataset> rdf:type tdb2:DatasetTDB2 ;
    tdb2:location "{Path(loc).resolve()}" ;
    tdb2:unionDefaultGraph true .
'''


def main(argv=None):
    ap = argparse.ArgumentParser(prog='python -m mdkg.fusekiload', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name in ('plan', 'build', 'verify'):
        p = sub.add_parser(name)
        p.add_argument('--jena', required=True, help='Apache Jena home (bin/riot, bin/tdb2.tdbloader, bin/tdb2.tdbquery)')
        p.add_argument('--loc', required=True, help='NEW TDB2 folder (must not exist or be empty)')
        p.add_argument('--fda-profile', default='bmedesign-2026-10')
        p.add_argument('--jvm-args', default='-Xmx4G')
        if name != 'verify':
            p.add_argument('--fda-manifest', help='FDA load manifest (e.g. bigtest6/load_list.txt): complete files + ontologies')
            p.add_argument('--sample', action='append', default=[], help='MAUDE/UDI SAMPLE file (repeatable)')
            p.add_argument('--pubmed', action='append', default=[], help='PubMed release dir (rdf/current) or bulk export (repeatable)')
            p.add_argument('--candidates', choices=['separate', 'omit'], default='separate')
            p.add_argument('--protect', action='append', default=[], help='extra store paths that must never be written')
            p.add_argument('--staging')
            p.add_argument('--keep-staging', action='store_true')
            p.add_argument('--loader', default='parallel', choices=['parallel', 'phased', 'sequential'])
    p = sub.add_parser('config')
    p.add_argument('--loc', required=True)
    p.add_argument('--dataset', default='mdkg-integrated')
    p.add_argument('--out', required=True)
    a = ap.parse_args(argv)
    if a.cmd == 'plan':
        es = entries(a)
        pre = preflight(a, es)
        kinds = {}
        for g, p, k in es:
            kinds.setdefault(k, []).append(dict(graph=g, source=str(p), mib=round(Path(p).stat().st_size / 2**20, 1) if Path(p).exists() else None))
        print(json.dumps(dict(pre, graphs_by_kind={k: dict(count=len(v), first=v[:40]) for k, v in kinds.items()}), indent=1))
        return 1 if pre['problems'] else 0
    if a.cmd == 'build':
        build(a)
    elif a.cmd == 'verify':
        return 0 if verify(a)['ok'] else 1
    else:
        out = Path(a.out)
        if out.exists():
            raise SystemExit(f'{out} exists; choose a new file')
        out.write_text(fuseki_config(a.loc, a.dataset))
        print(out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
