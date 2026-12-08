"""Read-only inspection of an FDA knowledge-graph release, to adapt the PubMed integration to its schema.

Prints (stdout only; writes nothing, starts or stops nothing, downloads nothing):
  1. the load manifest: every line, every referenced path with existence, size, format and the named graph if the line has one
  2. the ontology: IRI/version, prefixes, classes (label, superclasses), properties (domain, range, label), mappings
     (equivalentClass/Property, sameAs, deprecated) - in particular anything mentioning the older medicaldevice.com terms
  3. per data file: the first MAX_SAMPLE_BYTES only -> predicate / class / subject-namespace counts in that sample
  4. full-text (streamed, read-only) search for known identifiers from our test data; for each hit, the complete subject
     block (Turtle) or that subject's lines (N-Triples), capped
  5. Jena / Fuseki environment: binaries, versions, Java, configured datasets, running processes, listening ports, a
     read-only GET of Fuseki's ping/datasets endpoints, free disk

Run on the VM with the existing environment's python (rdflib installed), script read from stdin, e.g.
  ssh host 'LOAD_LIST=... ONTOLOGY=... /path/python -' < scripts/inspect_fda_release.py > fda-release-inspection.txt
Environment: LOAD_LIST, ONTOLOGY (required); MAX_SAMPLE_BYTES (default 2000000), NEEDLES (comma list), MAX_HITS (default 3),
FUSEKI_URL (default http://localhost:3030), SEARCH_MAX_GB (default 40: skip the identifier search in files larger than this).
"""
import gzip
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

E = os.environ
LOAD_LIST, ONTOLOGY = Path(E['LOAD_LIST']), Path(E['ONTOLOGY'])
MAX_SAMPLE = int(E.get('MAX_SAMPLE_BYTES', 2_000_000))
MAX_HITS = int(E.get('MAX_HITS', 4))
SEARCH_MAX = float(E.get('SEARCH_MAX_GB', 40)) * 2 ** 30
# identifiers from our known-positive / sample graphs (510(k), PMA base + supplements, HDE, De Novo, product codes, MAUDE)
NEEDLES = [n for n in E.get('NEEDLES', 'K192764,K213931,P020050,H980008,DEN200078,LZS,NIQ,JEQ,MW5176242,3003288808-2014-01676,'
                                       'ALLEGRETTO,WaveLight').split(',') if n]
OLD = 'medicaldevice.com'


def hdr(t):
    print(f'\n{"=" * 100}\n== {t}\n{"=" * 100}', flush=True)


def opener(p):
    return gzip.open(p, 'rt', encoding='utf-8', errors='replace') if str(p).endswith('.gz') else open(p, encoding='utf-8', errors='replace')


def fmt(p):
    n = str(p).lower().removesuffix('.gz')
    return next((f for f in ('.nt', '.nq', '.ttl', '.trig', '.rdf', '.owl', '.jsonld') if n.endswith(f)), Path(n).suffix or '?')


# ---------------------------------------------------------------- 1. manifest
hdr(f'1. load manifest {LOAD_LIST}')
st = LOAD_LIST.stat()
print(f'size {st.st_size} bytes, modified {time.ctime(st.st_mtime)}')
files, graphs = [], {}
for i, line in enumerate(LOAD_LIST.read_text(errors='replace').splitlines(), 1):
    print(f'{i:4d}| {line}')
    s = line.strip()
    if not s or s.startswith('#'):
        continue
    g = re.search(r'(<[^>]+>|urn:[^\s]+|https?://[^\s]+)', s)
    for tok in re.split(r'[\s,;]+', s):
        tok = tok.strip('"\'')
        if '/' in tok and not tok.startswith(('http', 'urn:', '<')) and re.search(r'\.(nt|nq|ttl|trig|rdf|owl|jsonld)(\.gz)?$', tok):
            p = Path(tok) if tok.startswith('/') else (LOAD_LIST.parent / tok)
            files.append(p)
            if g:
                graphs[str(p)] = g.group(1)
print(f'\nreferenced data files: {len(files)}')
dirs = Counter(str(p.parent) for p in files)
for d, n in sorted(dirs.items()):
    print(f'  dir {d}: {n} file(s)')
total = 0
for p in files:
    ex = p.exists()
    sz = p.stat().st_size if ex else 0
    total += sz
    print(f"  {'OK ' if ex else 'MISSING'} {sz / 2**20:10.1f} MiB  {fmt(p):7s} {p}" + (f'   graph={graphs[str(p)]}' if str(p) in graphs else ''))
print(f'total {total / 2**30:.2f} GiB')

# ---------------------------------------------------------------- 2. ontology
hdr(f'2. ontology {ONTOLOGY}')
try:
    import rdflib
    from rdflib.namespace import OWL, RDF, RDFS
    g = rdflib.Graph()
    g.parse(str(ONTOLOGY))
    print(f'{len(g)} triples; prefixes:')
    for pfx, ns in sorted(g.namespaces()):
        print(f'  {pfx}: {ns}')
    for o in g.subjects(RDF.type, OWL.Ontology):
        print('ontology', o, {str(p).rsplit('/', 1)[-1].rsplit('#', 1)[-1]: str(v)[:200] for p, v in g.predicate_objects(o)})
    n = lambda x: x.n3(g.namespace_manager) if x is not None else '-'      # noqa: E731
    classes = sorted(set(g.subjects(RDF.type, OWL.Class)) | set(g.subjects(RDF.type, RDFS.Class)), key=str)
    print(f'\n-- {len(classes)} classes')
    for c in classes:
        print(f"  C {n(c)} | sub {[n(x) for x in g.objects(c, RDFS.subClassOf)]} | label {g.value(c, RDFS.label)} | "
              f"{str(g.value(c, RDFS.comment) or g.value(c, rdflib.URIRef('http://www.w3.org/2004/02/skos/core#definition')) or '')[:140]}")
    props = sorted(set(g.subjects(RDF.type, OWL.ObjectProperty)) | set(g.subjects(RDF.type, OWL.DatatypeProperty)) |
                   set(g.subjects(RDF.type, RDF.Property)) | set(g.subjects(RDF.type, OWL.AnnotationProperty)), key=str)
    print(f'\n-- {len(props)} properties')
    for p in props:
        kinds = ','.join(sorted(n(t) for t in g.objects(p, RDF.type)))
        print(f'  P {n(p)} [{kinds}] dom {n(g.value(p, RDFS.domain))} rng {n(g.value(p, RDFS.range))} | label {g.value(p, RDFS.label)}')
    print('\n-- mappings / deprecations / anything mentioning the older namespace')
    for s, p, o in g:
        if p in (OWL.equivalentClass, OWL.equivalentProperty, OWL.sameAs, OWL.deprecated, RDFS.seeAlso) or OLD in str(o) or OLD in str(s) \
                or 'replacedBy' in str(p) or 'Match' in str(p):
            print(f'  {n(s)} {n(p)} {n(o) if not isinstance(o, rdflib.Literal) else str(o)[:150]}')
except Exception as exc:                        # rdflib missing or parse error: show the head of the file instead
    print(f'ontology parse failed: {type(exc).__name__}: {exc}')
    with opener(ONTOLOGY) as f:
        for _ in range(300):
            line = f.readline()
            if not line:
                break
            print('  ' + line.rstrip())

# ---------------------------------------------------------------- 3. samples
hdr(f'3. per-file samples (first {MAX_SAMPLE} bytes of each file)')
NT = re.compile(r'^(<[^>]+>|_:\S+)\s+<([^>]+)>\s+(.*?)\s*\.\s*$')
for p in files:
    if not p.exists():
        continue
    preds, classes, subj_ns, prefixes, lines = Counter(), Counter(), Counter(), [], []
    read = 0
    with opener(p) as f:
        for line in f:
            read += len(line)
            if read > MAX_SAMPLE:
                break
            lines.append(line.rstrip('\n'))
            if line.startswith('@prefix') or line.lower().startswith('prefix'):
                prefixes.append(line.strip())
            m = NT.match(line)
            if m:
                preds[m.group(2)] += 1
                subj_ns[re.sub(r'[^/#]+>?$', '', m.group(1))] += 1
                if m.group(2).endswith('#type'):
                    classes[m.group(3)] += 1
            else:                                   # Turtle: count predicate tokens and `a` classes roughly
                for pm in re.finditer(r'(?:^|;)\s*([A-Za-z][\w-]*:[\w-]+|<[^>]+>|a)\s+(\S+)', line):
                    if pm.group(1) == 'a':
                        classes[pm.group(2).rstrip(';.,')] += 1
                    else:
                        preds[pm.group(1)] += 1
                sm = re.match(r'^(<[^>]+>|[A-Za-z][\w-]*:[^\s]+)\s', line)
                if sm:
                    subj_ns[re.sub(r'[^/#:]+>?$', '', sm.group(1))] += 1
    print(f'\n-- {p} ({fmt(p)}, graph={graphs.get(str(p), "-")})')
    for x in prefixes[:20]:
        print('   ' + x)
    print('   subject namespaces:', subj_ns.most_common(6))
    print('   classes:', classes.most_common(12))
    print('   predicates:', preds.most_common(40))
    print('   first lines:')
    for x in lines[:25]:
        print('     ' + x[:300])

# ---------------------------------------------------------------- 4. identifier search
hdr(f'4. known identifiers (streamed search, {MAX_HITS} hit(s) per identifier per file, files <= {SEARCH_MAX / 2**30:.0f} GiB)')
for p in files:
    if not p.exists() or p.stat().st_size > SEARCH_MAX:
        print(f'\n-- skip {p}' + (' (too large)' if p.exists() else ''))
        continue
    t0, found = time.time(), defaultdict(int)
    is_nt = fmt(p) in ('.nt', '.nq')
    subj_open = {}                                  # N-Triples: subjects whose lines we keep printing (capped)
    block, out = [], []
    with opener(p) as f:
        for line in f:
            if is_nt:
                m = NT.match(line)
                s = m.group(1) if m else None
                if s in subj_open:
                    if subj_open[s] < 40:
                        out.append(line.rstrip()[:300])
                        subj_open[s] += 1
                    continue
                for nd in NEEDLES:
                    if nd in line and found[nd] < MAX_HITS:
                        found[nd] += 1
                        out.append(f'   [{nd}] ' + line.rstrip()[:300])
                        if s:
                            subj_open[s] = 0
            else:
                block.append(line.rstrip('\n'))
                if line.rstrip().endswith(' .') or line.rstrip() == '.':
                    text = '\n'.join(block)
                    for nd in NEEDLES:
                        if nd in text and found[nd] < MAX_HITS and not text.lstrip().startswith('@prefix'):
                            found[nd] += 1
                            out.append(f'   [{nd}]\n' + '\n'.join('     ' + x[:300] for x in block[:40]))
                            break
                    block = []
                elif len(block) > 400:                  # not a Turtle block boundary we understand; keep memory flat
                    block = []
    print(f'\n-- {p}: {dict(found)} ({time.time() - t0:.0f}s)')
    for x in out:
        print(x)
    sys.stdout.flush()

# ---------------------------------------------------------------- 5. Jena / Fuseki environment (read-only)
hdr('5. Jena / Fuseki environment')


def sh(cmd):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=60)
        return (r.stdout + r.stderr).strip()
    except Exception as exc:
        return f'{type(exc).__name__}: {exc}'


for b in ('fuseki-server', 'fuseki', 'tdb2.tdbloader', 'tdb2.xloader', 'riot', 'arq', 'tdb2.tdbquery', 'java'):
    print(f'{b}: {shutil.which(b)}')
print('JENA_HOME', E.get('JENA_HOME'), '| FUSEKI_HOME', E.get('FUSEKI_HOME'), '| FUSEKI_BASE', E.get('FUSEKI_BASE'))
print(sh('java -version 2>&1 | head -3'))
print(sh('riot --version 2>&1 | head -3'))
print(sh("ls -d /opt/*jena* /opt/*fuseki* /srv/*/*fuseki* /srv/*/*jena* /usr/local/*jena* /usr/local/*fuseki* ~/apache-jena* 2>/dev/null"))
print('-- fuseki configuration files (names, first lines)')
print(sh("for f in $(ls -d /srv/*/*fuseki*/run/configuration/*.ttl /srv/*/*/run/configuration/*.ttl /opt/*fuseki*/run/configuration/*.ttl "
         "${FUSEKI_BASE:-/nonexistent}/configuration/*.ttl 2>/dev/null | head -20); do echo \"## $f\"; grep -E 'fuseki:name|tdb2:location|"
         "tdb:location|unionDefaultGraph|fuseki:serviceQuery|fuseki:serviceUpdate|fuseki:serviceReadWriteGraphStore' $f | head -12; done"))
print('-- processes'); print(sh("ps -eo pid,user,etime,args | grep -iE 'fuseki|jena|tdb' | grep -v grep | cut -c1-300"))
print('-- listening ports'); print(sh("ss -ltn 2>/dev/null | head -30"))
url = E.get('FUSEKI_URL', 'http://localhost:3030')
print(f'-- GET {url}/$/ping'); print(sh(f"curl -s -m 10 '{url}/$/ping'"))
print(f'-- GET {url}/$/datasets'); print(sh(f"curl -s -m 10 '{url}/$/datasets' | head -c 4000"))
print('-- disk'); print(sh('df -h /srv /tmp 2>/dev/null'))
print('-- bigtest6 / dq-fixes folders (names and sizes only)')
print(sh(f"ls -la {LOAD_LIST.parent} 2>/dev/null | head -60; echo; ls -la {ONTOLOGY.parent} {ONTOLOGY.parent.parent} 2>/dev/null | head -60"))
print('-- small scripts/configs next to the manifest (first 60 lines each)')
print(sh(f"for f in $(ls {LOAD_LIST.parent}/*.sh {LOAD_LIST.parent}/*.md {LOAD_LIST.parent}/*.ttl {LOAD_LIST.parent}/*.txt 2>/dev/null | head -8); do "
         f"[ $(stat -c %s $f) -lt 200000 ] && {{ echo \"## $f\"; head -60 $f; }}; done"))
print('\n== done')
