"""Local knowledge graph: load pipeline RDF releases + an FDA/MAUDE subset into a local graph store and query it.

Backends
  graphdb:http://localhost:7200/<repo>   GraphDB (tested with the GraphDB 10.8.14 Free Docker image; standard-library HTTP only)
  oxigraph:/path/to/store                Oxigraph on-disk store (pyoxigraph; no server needed)
Commands (python -m mdkg.localkg --store <backend> ...)
  graphdb-up [--image IMG] [--home DIR]  start a local GraphDB container (docker), port 7200 on localhost only
  create                                 create the GraphDB repository if it does not exist (no-op for oxigraph)
  load RDF_DIR [--candidates]            load every *.nt.gz of a release/export into its own named graph (replace = idempotent),
                                         plus ontology files; works for scraperkg releases and mdkg bulk exports
  load-fda --fda-ttl DIR RDF_DIR...      FDA subset into <urn:mdkg:fda:subset>: MAUDE, product classification, De Novo, HDE, IVD home-use,
                                         CLIA (complete files) + only those 510(k)/PMA records referenced by the given releases; FDA ontology
  query (FILE.rq | --sparql TEXT)        run SPARQL (SELECT/ASK) and print CSV
  requirements --out FILE                run the requirement query battery and write a JSON report
  stats                                  triples per named graph
Nothing here writes to the FDA files, the scraper folder, or any remote system.
"""
import argparse
import base64
import csv
import gzip
import io
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from .config import RESOURCES

FDA_GRAPH = 'urn:mdkg:fda:subset'
FDA_COMPLETE_FILES = ('maude.ttl', 'product_classification.ttl', 'de_novo.ttl', 'hde.ttl', 'ivd_home_use_tests.ttl', 'clia_waived_analytes.ttl')
FDA_FILTERED_FILES = ('k510.ttl', 'pma.ttl', 'pma_design_changes.ttl')
FDA_ONTOLOGY = RESOURCES.parent / 'integration' / 'fda' / 'ontology.ttl'
CHUNK = 100000


# ---------------------------------------------------------------- backends
class GraphDB:
    def __init__(self, url):
        m = re.match(r'(https?://[^/]+)/(.+)$', url)
        if not m:
            raise ValueError('graphdb store must look like graphdb:http://localhost:7200/<repository>')
        self.base, self.repo = m.group(1), re.sub(r'^repositories/', '', m.group(2).strip('/'))   # accept .../<repo> or .../repositories/<repo>

    def _req(self, method, path, data=None, headers=None, timeout=600):
        req = Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except HTTPError as e:
            return e.code, e.read()

    def create(self, label='mdkg local knowledge graph'):
        st, body = self._req('GET', '/rest/repositories')
        if st == 200 and any(r.get('id') == self.repo for r in json.loads(body)):
            return dict(created=False, repository=self.repo)
        ttl = f'''@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix rep: <http://www.openrdf.org/config/repository#> .
@prefix sr: <http://www.openrdf.org/config/repository/sail#> .
@prefix sail: <http://www.openrdf.org/config/sail#> .
@prefix graphdb: <http://www.ontotext.com/config/graphdb#> .
[] a rep:Repository ; rep:repositoryID "{self.repo}" ; rdfs:label "{label}" ;
   rep:repositoryImpl [ rep:repositoryType "graphdb:SailRepository" ;
     sr:sailImpl [ sail:sailType "graphdb:Sail" ; graphdb:ruleset "empty" ; graphdb:entity-index-size "10000000" ] ] .
'''.encode()
        boundary = 'mdkgboundary'
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="config"; filename="config.ttl"\r\nContent-Type: text/turtle\r\n\r\n'.encode()
                + ttl + f'\r\n--{boundary}--\r\n'.encode())
        st, resp = self._req('POST', '/rest/repositories', body, {'Content-Type': f'multipart/form-data; boundary={boundary}'})
        if st not in (200, 201, 204):
            raise RuntimeError(f'GraphDB repository creation failed: HTTP {st} {resp[:200]!r}')
        return dict(created=True, repository=self.repo)

    def clear_graph(self, graph):
        st, body = self._req('DELETE', f'/repositories/{self.repo}/rdf-graphs/service?graph={quote(graph, safe="")}')
        if st not in (200, 204, 404):
            raise RuntimeError(f'clear {graph}: HTTP {st} {body[:200]!r}')

    def add(self, graph, data, content_type):
        st, body = self._req('POST', f'/repositories/{self.repo}/statements?context={quote("<" + graph + ">", safe="")}', data,
                             {'Content-Type': content_type})
        if st not in (200, 204):
            raise RuntimeError(f'load into {graph}: HTTP {st} {body[:300]!r}')

    def query(self, sparql):
        st, body = self._req('POST', f'/repositories/{self.repo}', urlencode(dict(query=sparql)).encode(),
                             {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/sparql-results+json'})
        if st != 200:
            raise RuntimeError(f'query failed: HTTP {st} {body[:300]!r}')
        res = json.loads(body)
        if 'boolean' in res:
            return ['ask'], [[str(res['boolean']).lower()]]
        cols = res['head']['vars']
        return cols, [[b.get(c, {}).get('value', '') for c in cols] for b in res['results']['bindings']]


class Oxigraph:
    def __init__(self, path):
        import pyoxigraph as ox
        self.ox = ox
        Path(path).mkdir(parents=True, exist_ok=True)
        self.store = ox.Store(str(path))

    def create(self, label=None):
        return dict(created=False, repository='oxigraph')

    def clear_graph(self, graph):
        self.store.remove_graph(self.ox.NamedNode(graph)) if self.ox.NamedNode(graph) in set(self.store.named_graphs()) else None

    def add(self, graph, data, content_type):
        fmt = self.ox.RdfFormat.TURTLE if 'turtle' in content_type else self.ox.RdfFormat.N_TRIPLES
        self.store.load(data, format=fmt, to_graph=self.ox.NamedNode(graph))

    def query(self, sparql):
        res = self.store.query(sparql, use_default_graph_as_union=True)
        if isinstance(res, bool):
            return ['ask'], [[str(res).lower()]]
        cols = [v.value for v in res.variables]
        return cols, [[(row[c].value if row[c] is not None else '') for c in cols] for row in res]

    def flush(self):
        self.store.flush()


def open_store(spec):
    kind, _, loc = spec.partition(':')
    if kind == 'graphdb':
        return GraphDB(loc)
    if kind == 'oxigraph':
        return Oxigraph(loc)
    raise ValueError('store must be graphdb:http://host:port/<repo> or oxigraph:/path')


# ---------------------------------------------------------------- loading
def graph_for(rdf_dir, stem):
    """Named graph for a file: scraperkg releases use urn:mdkg:scraper:<topic>:<stem>; mdkg bulk exports urn:mdkg:pubmed:<family>."""
    man = json.loads((Path(rdf_dir) / 'manifest.json').read_text()) if (Path(rdf_dir) / 'manifest.json').exists() else {}
    if man.get('topic'):
        return f'urn:mdkg:scraper:{man["topic"]}:{stem}'
    fam = stem.split('-')[0]
    return {'publications': 'urn:mdkg:pubmed:publications', 'links': 'urn:mdkg:pubmed:fda-trial-links', 'trials': 'urn:mdkg:pubmed:clinicaltrials',
            'provenance': 'urn:mdkg:pubmed:provenance', 'candidates': 'urn:mdkg:pubmed:review-candidates'}.get(fam, f'urn:mdkg:pubmed:{fam}')


def _load_file(store, graph, path, fmt):
    """Stream a (gzipped) N-Triples file in CHUNK-line batches (bounded memory)."""
    n = 0
    opener = gzip.open if str(path).endswith('.gz') else open
    with opener(path, 'rb') as fh:
        buf = []
        for line in fh:
            buf.append(line)
            if len(buf) >= CHUNK:
                store.add(graph, b''.join(buf), fmt)
                n += len(buf)
                buf = []
        if buf:
            store.add(graph, b''.join(buf), fmt)
            n += len(buf)
    return n


def load(store, rdf_dir, candidates=False):
    rdf_dir = Path(rdf_dir).resolve()
    t0, loaded, graphs = time.monotonic(), 0, {}
    files = sorted(rdf_dir.glob('*.nt.gz'))
    if not candidates:
        files = [f for f in files if not f.name.startswith('candidates')]
    by_graph = {}
    for f in files:
        by_graph.setdefault(graph_for(rdf_dir, f.name[:-len('.nt.gz')]), []).append(f)
    for g, fs in by_graph.items():
        store.clear_graph(g)                     # replace semantics: re-loading a release never duplicates triples
        n = sum(_load_file(store, g, f, 'application/n-triples') for f in fs)
        graphs[g] = n
        loaded += n
    # graphs of the same source that this release no longer has (dropped buckets, or candidates when not requested) are
    # cleared, so the store always holds exactly the loaded release and never a stale review graph
    prefix = graph_for(rdf_dir, 'x')[:-1] if (rdf_dir / 'manifest.json').exists() and graph_for(rdf_dir, 'x').startswith('urn:mdkg:scraper:') \
        else 'urn:mdkg:pubmed:'
    stale = [g for g in source_graphs(store, prefix) if g not in graphs]
    for g in stale:
        store.clear_graph(g)
    for onto in sorted((rdf_dir / 'ontology').glob('*.ttl')) if (rdf_dir / 'ontology').is_dir() else []:
        g = 'urn:mdkg:ontology:' + onto.stem
        store.clear_graph(g)
        store.add(g, onto.read_bytes(), 'text/turtle')
    if hasattr(store, 'flush'):
        store.flush()
    return dict(rdf_dir=str(rdf_dir), graphs=len(graphs), triples=loaded, seconds=round(time.monotonic() - t0, 1), candidates_loaded=candidates,
                stale_graphs_cleared=len(stale))


def source_graphs(store, prefix):
    _, rows = store.query(f'SELECT DISTINCT ?g WHERE {{ GRAPH ?g {{ ?s ?p ?o }} FILTER(STRSTARTS(STR(?g), "{prefix}")) }}')
    return [r[0] for r in rows]


def fda_subset(fda_ttl_dir, rdf_dirs, out_path):
    """Write the FDA subset as N-Triples: complete small files + referenced 510(k)/PMA records (+ their product-code nodes)."""
    import pyoxigraph as ox
    ttl = Path(fda_ttl_dir)
    wanted = set()
    for d in rdf_dirs:
        for f in Path(d).glob('*.nt.gz'):
            with gzip.open(f, 'rt', encoding='utf-8') as fh:
                for line in fh:
                    for iri in re.findall(r'<(http://medicaldevice\.com/ontology/(?:k510|pma|denovo|hde|product-?code)/[^>]+)>', line):
                        wanted.add(iri)
    counts = {}
    with gzip.open(out_path, 'wt', encoding='utf-8') as out:
        for name in FDA_COMPLETE_FILES + FDA_FILTERED_FILES:
            p = ttl / name
            if not p.exists():
                continue
            n = 0
            with open(p, 'rb') as fh:
                for t in ox.parse(fh, format=ox.RdfFormat.TURTLE):
                    if name in FDA_FILTERED_FILES and t.subject.value not in wanted:
                        continue
                    out.write(f'{t.subject} {t.predicate} {t.object} .\n')
                    n += 1
            counts[name] = n
    return dict(file=str(out_path), referenced_fda_iris=len(wanted), triples_by_file=counts)


# ---------------------------------------------------------------- bmedesign-2026-10 FDA release (manifest + samples)
CATALOG_GRAPH = 'urn:mdkg:catalog'
DCT = 'http://purl.org/dc/terms/'
KIND_TEXT = {'fda-full': 'complete FDA dataset file from the release manifest',
             'fda-sample': 'SAMPLE ONLY (not complete): MAUDE/UDI subset; never report its counts as totals',
             'fda-ontology': 'FDA release ontology / vocabulary extension',
             'pubmed-main': 'PubMed main graph (asserted, category, derived, machine-extracted, text-mined statements)',
             'pubmed-candidates': 'PubMed review-only candidate links (not facts)', 'pubmed-ontology': 'pmx ontology'}


def fda_graph_name(profile, path, kind):
    """Named graph for one FDA release file: complete files, samples and ontologies get visibly different graph names."""
    stem = re.sub(r'[^A-Za-z0-9_.-]', '_', Path(path).name.rsplit('.ttl', 1)[0])
    return {'fda-full': f'urn:mdkg:fda:{profile.name}:{stem}', 'fda-sample': f'urn:mdkg:fda-sample:{profile.name}:{stem}',
            'fda-ontology': f'urn:mdkg:ontology:fda-{profile.name}:{stem}'}[kind]


def fda_release_files(manifest, samples, profile):
    """[(graph, path, kind)] for every manifest file (full or ontology) and every sample file."""
    from . import fdaprofile
    out = []
    for p in fdaprofile.read_manifest(manifest):
        kind = 'fda-ontology' if fdaprofile.is_ontology(p) else 'fda-full'
        out.append((fda_graph_name(profile, p, kind), Path(p), kind))
    for s in samples or []:
        out.append((fda_graph_name(profile, s, 'fda-sample'), Path(s), 'fda-sample'))
    return out


def catalog_ntriples(entries, created=None):
    """N-Triples for the catalog graph: one description per named graph (kind, meaning, source file)."""
    created = created or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    esc = lambda v: str(v).replace('\\', '\\\\').replace('"', '\\"')    # noqa: E731
    lines = []
    for g, path, kind in entries:
        lines += [f'<{g}> <{DCT}type> "{kind}" .', f'<{g}> <{DCT}description> "{esc(KIND_TEXT[kind])}" .',
                  f'<{g}> <{DCT}created> "{created}"^^<http://www.w3.org/2001/XMLSchema#dateTime> .']
        if path:
            lines.append(f'<{g}> <{DCT}source> "{esc(path)}" .')
    return '\n'.join(lines) + '\n'


def fda_subset_release(manifest, samples, rdf_dirs, out_dir, profile):
    """For a server-less local store: per-file N-Triples (gz) of the release - complete small files, referenced records of the
    large premarket files, and the samples in full - each written for its own named graph. Returns [(graph, file, kind)]."""
    import pyoxigraph as ox
    wanted = set()
    for d in rdf_dirs:
        for f in Path(d).glob('*.nt.gz'):
            with gzip.open(f, 'rt', encoding='utf-8') as fh:
                for line in fh:
                    wanted.update(re.findall(profile.referenced_iri, line))
    filtered = {'k510.ttl', 'pma.ttl', 'devices_fda.ttl'}
    keep_full = {'classification.ttl', 'hde.ttl', 'ivd_home_use.ttl'}
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    result = []
    for g, path, kind in fda_release_files(manifest, samples, profile):
        if kind == 'fda-full' and path.name not in filtered | keep_full:
            continue
        target = out_dir / (re.sub(r'[^A-Za-z0-9_.-]', '_', g) + '.nt.gz')
        n = 0
        with gzip.open(target, 'wt', encoding='utf-8') as out, open(path, 'rb') as fh:
            for t in ox.parse(fh, format=ox.RdfFormat.TURTLE):
                if path.name in filtered and t.subject.value not in wanted and not (isinstance(t.object, ox.NamedNode) and t.object.value in wanted):
                    continue
                out.write(f'{t.subject} {t.predicate} {t.object} .\n')
                n += 1
        result.append((g, target, kind, n))
    return dict(referenced_fda_iris=len(wanted), graphs=[dict(graph=g, file=str(f), kind=k, triples=n) for g, f, k, n in result])


# ---------------------------------------------------------------- requirement queries
P = ('PREFIX pmx: <http://medicaldevice.com/ontology/pubmed/> PREFIX ex: <http://medicaldevice.com/ontology/> PREFIX dct: <http://purl.org/dc/terms/> '
     'PREFIX bibo: <http://purl.org/ontology/bibo/> PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#> PREFIX prov: <http://www.w3.org/ns/prov#> ')
REQUIREMENT_QUERIES = {
    'metadata_coverage': P + '''SELECT (COUNT(DISTINCT ?p) AS ?publications) (COUNT(DISTINCT ?t) AS ?with_title) (COUNT(DISTINCT ?j) AS ?with_journal)
      (COUNT(DISTINCT ?d) AS ?with_date) (COUNT(DISTINCT ?pt) AS ?with_pubtype) (COUNT(DISTINCT ?m) AS ?with_mesh) (COUNT(DISTINCT ?g) AS ?with_grant)
      (COUNT(DISTINCT ?doi) AS ?with_doi) (COUNT(DISTINCT ?pmc) AS ?with_pmcid) (COUNT(DISTINCT ?nct) AS ?with_nct) WHERE {
      ?p a pmx:Publication ; bibo:pmid ?pmid .
      OPTIONAL { ?p dct:title ?x1 . BIND(?p AS ?t) } OPTIONAL { ?p dct:isPartOf ?x2 . BIND(?p AS ?j) } OPTIONAL { ?p dct:issued ?x3 . BIND(?p AS ?d) }
      OPTIONAL { ?p pmx:publicationType ?x4 . BIND(?p AS ?pt) } OPTIONAL { ?p dct:subject ?x5 . BIND(?p AS ?m) } OPTIONAL { ?p pmx:fundedBy ?x6 . BIND(?p AS ?g) }
      OPTIONAL { ?p bibo:doi ?x7 . BIND(?p AS ?doi) } OPTIONAL { ?p pmx:pmcid ?x8 . BIND(?p AS ?pmc) } OPTIONAL { ?p pmx:relatedTrial ?x9 . BIND(?p AS ?nct) } }''',
    'pubtator_entities': P + '''SELECT ?kind (COUNT(DISTINCT ?p) AS ?publications) (COUNT(DISTINCT ?e) AS ?entities) WHERE {
      VALUES (?pred ?kind) { (pmx:mentionsChemical "chemical") (pmx:mentionsDisease "disease") (pmx:mentionsGene "gene") (pmx:mentionsCellLine "cell line") }
      ?p ?pred ?e } GROUP BY ?kind ORDER BY ?kind''',
    'no_abstract_or_fulltext_predicates': P + '''SELECT (COUNT(*) AS ?abstract_triples) WHERE {
      ?s ?p ?o . FILTER(?p IN (dct:abstract, bibo:abstract, <http://purl.org/spar/fabio/hasAbstract>, pmx:abstract, pmx:fullText, bibo:content)) }''',
    'trials_linked': P + '''SELECT (COUNT(DISTINCT ?p) AS ?publications) (COUNT(DISTINCT ?t) AS ?trials) (COUNT(DISTINCT ?v) AS ?in_registry_cache)
      (COUNT(DISTINCT ?nv) AS ?not_in_registry_cache) (COUNT(DISTINCT ?unchecked) AS ?registry_not_checked) WHERE {
      ?p pmx:relatedTrial ?t . OPTIONAL { ?t pmx:registryVerified true . BIND(?t AS ?v) } OPTIONAL { ?t pmx:registryVerified false . BIND(?t AS ?nv) }
      OPTIONAL { FILTER NOT EXISTS { ?t pmx:registryVerified ?any } BIND(?t AS ?unchecked) } }''',
    'trial_link_status': P + '''SELECT ?status ?method (COUNT(DISTINCT ?n) AS ?trial_links) WHERE {
      ?n a pmx:TrialLink ; pmx:matchMethod ?method . OPTIONAL { ?n pmx:linkStatus ?s0 } BIND(COALESCE(?s0, "MISSING") AS ?status) } GROUP BY ?status ?method''',
    'trial_examples': P + '''SELECT DISTINCT ?pmid ?nct ?status ?title WHERE { ?p bibo:pmid ?pmid ; pmx:relatedTrial ?t . ?t dct:identifier ?nct .
      OPTIONAL { ?t pmx:overallStatus ?status } OPTIONAL { ?t dct:title ?title } } ORDER BY ?pmid LIMIT 5''',
    'fda_links_by_status': P + '''SELECT ?kind ?scheme ?status (COUNT(DISTINCT ?n) AS ?links) (COUNT(DISTINCT ?p) AS ?publications) WHERE {
      VALUES (?class ?kind) { (pmx:FdaIdentifierLink "exact identifier stated in the paper") (pmx:ProductCodeMention "product-code category")
                              (pmx:FdaReferenceCitation "FDA document cited in references (not a device link)") }
      ?n a ?class ; pmx:publication ?p ; pmx:identifierScheme ?scheme ; pmx:linkStatus ?status } GROUP BY ?kind ?scheme ?status ORDER BY ?kind ?scheme''',
    'fda_link_examples_with_fda_graph': P + '''SELECT DISTINCT ?pmid ?identifier ?fdaRecord ?fdaName ?applicant WHERE {
      ?n a pmx:FdaIdentifierLink ; pmx:publication ?p ; pmx:fdaRecord ?fdaRecord ; pmx:matchedIdentifier ?identifier . ?p bibo:pmid ?pmid .
      OPTIONAL { GRAPH <urn:mdkg:fda:subset> { ?fdaRecord ex:deviceName|ex:tradeName ?fdaName } }
      OPTIONAL { GRAPH <urn:mdkg:fda:subset> { ?fdaRecord ex:applicant ?applicant } } } ORDER BY ?pmid LIMIT 10''',
    'candidates_kept_separate': P + '''SELECT ?graphKind ?status (COUNT(*) AS ?nodes) WHERE { GRAPH ?g { ?n pmx:linkStatus ?status }
      BIND(IF(CONTAINS(STR(?g), "candidates") || CONTAINS(STR(?g), "review-candidates"), "candidate graphs", "main graphs") AS ?graphKind) }
      GROUP BY ?graphKind ?status ORDER BY ?graphKind ?status''',
    'candidate_levels': P + '''SELECT ?class ?level (COUNT(*) AS ?n) WHERE { ?c pmx:candidateLevel ?level ; a ?class } GROUP BY ?class ?level''',
    # MAUDE: a shared product code or a derived device match never means the paper reports those adverse events
    'maude_same_product_code_category': P + '''SELECT ?code (COUNT(DISTINCT ?p) AS ?publications) (COUNT(DISTINCT ?report) AS ?reports_with_same_product_code) WHERE {
      { ?p pmx:mentionsProductCode ?pc . ?pc ex:productCode ?c0 } UNION { ?p pmx:mentionsFdaRecord ?r . ?r ex:productCode ?c0 }
      BIND(UCASE(REPLACE(STR(?c0), "[^A-Za-z]", "")) AS ?code) ?report a ex:MAUDEReport ; ex:productCode ?rc . FILTER(UCASE(STR(?rc)) = ?code) }
      GROUP BY ?code ORDER BY DESC(?maude_reports)''',
    'maude_derived_device_match': P + '''SELECT DISTINCT ?pmid ?citedFdaIdentifier ?matchedMaudeDevice ?status ?reportForMatchedDevice ?event WHERE {
      ?m a pmx:MaudeDeviceMatch ; pmx:publication ?p ; pmx:matchedIdentifier ?citedFdaIdentifier ; pmx:maudeDevice ?device ; pmx:linkStatus ?status .
      ?p bibo:pmid ?pmid . OPTIONAL { ?device ex:label ?matchedMaudeDevice }
      ?report a ex:MAUDEReport ; ex:involvesDevice ?device . OPTIONAL { ?report ex:eventType ?event }
      BIND(STRAFTER(STR(?report), "/report/") AS ?reportForMatchedDevice) } ORDER BY ?pmid ?citedFdaIdentifier''',
    'maude_candidate_device_strong': P + '''SELECT (COUNT(DISTINCT ?p) AS ?publications) (COUNT(DISTINCT ?d) AS ?devices) (COUNT(DISTINCT ?report) AS ?reports_for_candidate_devices) WHERE {
      ?c a pmx:MaudeDeviceCandidate ; pmx:publication ?p ; pmx:candidateMaudeDevice ?d ; pmx:candidateLevel "strong" .
      ?report a ex:MAUDEReport ; ex:involvesDevice ?d }''',
    'maude_report_cited': P + '''SELECT (COUNT(DISTINCT ?p) AS ?publications) WHERE { ?p pmx:citesMaudeReport ?r }''',
    'link_status_summary': P + '''SELECT ?status ?class (COUNT(DISTINCT ?n) AS ?nodes) WHERE { ?n pmx:linkStatus ?status ; a ?class } GROUP BY ?status ?class ORDER BY ?status ?class''',
    'machine_extracted_provenance': P + '''SELECT ?class ?agent (COUNT(DISTINCT ?e) AS ?evidence_nodes) WHERE {
      VALUES ?class { pmx:ExtractionEvidence pmx:DeviceEvidence pmx:DeviceMention } ?e a ?class .
      OPTIONAL { ?e pmx:linkStatus "machine-extracted" ; prov:wasAttributedTo ?a0 } BIND(COALESCE(?a0, "MISSING") AS ?agent) } GROUP BY ?class ?agent''',
    'deprecated_terms_absent': P + '''SELECT (COUNT(*) AS ?deprecated_triples) WHERE { { ?s pmx:mentionsMaudeDevice ?o } UNION { ?s a pmx:MaudeDeviceLink } }''',
    'graphs': '''SELECT ?g (COUNT(*) AS ?triples) WHERE { GRAPH ?g { ?s ?p ?o } } GROUP BY ?g ORDER BY ?g''',
}


_BME_OVERRIDES = {
    'fda_link_examples_with_fda_graph': '''SELECT DISTINCT ?pmid ?identifier ?fdaRecord ?fdaName ?applicant WHERE {
      ?n a pmx:FdaIdentifierLink ; pmx:publication ?p ; pmx:fdaRecord ?fdaRecord ; pmx:matchedIdentifier ?identifier . ?p bibo:pmid ?pmid .
      OPTIONAL { ?fdaRecord ex:tradeName|ex:deviceName ?fdaName } OPTIONAL { ?fdaRecord ex:applicant ?applicant } } ORDER BY ?pmid LIMIT 10''',
    # MAUDE in this release is loaded from SAMPLE files only: columns say so; shared product code = category, never "the paper's events"
    'maude_same_product_code_category': '''SELECT ?code (COUNT(DISTINCT ?p) AS ?publications) (COUNT(DISTINCT ?report) AS ?sample_reports_with_same_product_code) WHERE {
      { ?p pmx:mentionsProductCode ?pc } UNION { ?p pmx:mentionsFdaRecord ?r . ?r ex:hasProductCode ?pc }
      ?report a ex:MAUDEReport ; ex:hasProductCode ?pc . OPTIONAL { ?pc ex:productCode ?c0 } BIND(COALESCE(?c0, STRAFTER(STR(?pc), "/product-code/")) AS ?code) }
      GROUP BY ?code ORDER BY DESC(?sample_reports_with_same_product_code)''',
    'maude_reports_linked_to_cited_record': '''SELECT ?how (COUNT(DISTINCT ?p) AS ?publications) (COUNT(DISTINCT ?report) AS ?sample_reports) WHERE {
      ?n a pmx:FdaIdentifierLink ; pmx:publication ?p ; pmx:fdaRecord ?r . ?report a ex:MAUDEReport .
      { ?report ex:relatedK510Record|ex:relatedPMARecord ?r BIND("report names the cited record" AS ?how) }
      UNION { ?report ex:relatedPMARecord ?b . ?r ex:supplementOf ?b BIND("report names the base PMA/HDE of the cited supplement" AS ?how) } }
      GROUP BY ?how''',
    'fda_graph_scope': '''SELECT ?kind (COUNT(DISTINCT ?g) AS ?graphs) (SAMPLE(?d) AS ?meaning) WHERE {
      GRAPH <urn:mdkg:catalog> { ?g dct:type ?kind ; dct:description ?d } } GROUP BY ?kind ORDER BY ?kind''',
}
_BME_DROP = ('maude_derived_device_match', 'maude_candidate_device_strong')   # need MAUDE device nodes, which this release does not have


def requirement_queries(profile=None):
    """REQUIREMENT_QUERIES for an FDA schema profile (legacy unchanged)."""
    from . import fdaprofile
    profile = profile if isinstance(profile, fdaprofile.Profile) else fdaprofile.get(profile)
    if profile is fdaprofile.LEGACY:
        return dict(REQUIREMENT_QUERIES)
    p = P.replace('PREFIX ex: <http://medicaldevice.com/ontology/>', f'PREFIX ex: <{profile.ns}>')
    out = {}
    for k, q in REQUIREMENT_QUERIES.items():
        if k in _BME_DROP:
            continue
        out[k] = p + _BME_OVERRIDES[k] if k in _BME_OVERRIDES else q.replace('PREFIX ex: <http://medicaldevice.com/ontology/>', f'PREFIX ex: <{profile.ns}>')
    for k, q in _BME_OVERRIDES.items():
        out.setdefault(k, p + q)
    return out


def run_queries(store, names=None, profile=None):
    out = {}
    for name, q in requirement_queries(profile).items():
        if names and name not in names:
            continue
        t0 = time.monotonic()
        try:
            cols, rows = store.query(q)
            out[name] = dict(columns=cols, rows=rows if name != 'graphs' else rows[:400], seconds=round(time.monotonic() - t0, 2))
        except Exception as exc:
            out[name] = dict(error=str(exc)[:300])
    return out


# ---------------------------------------------------------------- CLI
def _print_csv(cols, rows):
    w = csv.writer(sys.stdout)
    w.writerow(cols)
    w.writerows(rows)


def graphdb_up(image, home, heap):
    if not shutil.which('docker'):
        raise SystemExit('docker not found: install Docker Desktop, or use --store oxigraph:/path')
    Path(home).mkdir(parents=True, exist_ok=True)
    running = subprocess.run(['docker', 'ps', '-q', '-f', 'name=^mdkg-graphdb$'], capture_output=True, text=True).stdout.strip()
    if not running:
        subprocess.run(['docker', 'rm', '-f', 'mdkg-graphdb'], capture_output=True)
        r = subprocess.run(['docker', 'run', '-d', '--name', 'mdkg-graphdb', '-p', '127.0.0.1:7200:7200', '-e', f'GDB_HEAP_SIZE={heap}',
                            '-v', f'{Path(home).resolve()}:/opt/graphdb/home', image], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(r.stderr.strip())
    for _ in range(100):
        try:
            with urlopen('http://localhost:7200/rest/info/version', timeout=3) as resp:
                return json.loads(resp.read())
        except OSError:
            time.sleep(3)
    raise SystemExit('GraphDB did not answer on http://localhost:7200 within 5 minutes (see: docker logs mdkg-graphdb)')


def main(argv=None):
    ap = argparse.ArgumentParser(prog='python -m mdkg.localkg', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--store', default='graphdb:http://localhost:7200/mdkg-local', help='graphdb:http://host:port/<repo> | oxigraph:/path')
    ap.add_argument('--fda-profile', default='mdkg-legacy', help='FDA graph schema: mdkg-legacy | bmedesign-2026-10 (queries, FDA loading)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('graphdb-up')
    p.add_argument('--image', default='ontotext/graphdb:10.8.14')
    p.add_argument('--home', default='graphdb-home')
    p.add_argument('--heap', default='3g')
    sub.add_parser('create')
    p = sub.add_parser('load')
    p.add_argument('rdf_dir')
    p.add_argument('--candidates', action='store_true', help='also load review-only candidate graphs')
    p = sub.add_parser('load-fda')
    p.add_argument('--fda-ttl', required=True)
    p.add_argument('--subset-file', default='fda-subset.nt.gz')
    p.add_argument('rdf_dirs', nargs='+')
    p = sub.add_parser('load-fda-release', help='bmedesign: FDA release subset (manifest + SAMPLE files) into per-file named graphs + catalog graph')
    p.add_argument('--manifest', required=True)
    p.add_argument('--sample', action='append', default=[], help='MAUDE/UDI sample file (repeatable); loaded into urn:mdkg:fda-sample:... graphs')
    p.add_argument('--work-dir', default='fda-release-subset')
    p.add_argument('rdf_dirs', nargs='+')
    p = sub.add_parser('query')
    p.add_argument('file', nargs='?')
    p.add_argument('--sparql')
    p = sub.add_parser('requirements')
    p.add_argument('--out', required=True)
    sub.add_parser('stats')
    a = ap.parse_args(argv)
    if a.cmd == 'graphdb-up':
        print(json.dumps(graphdb_up(a.image, a.home, a.heap)))
        return 0
    store = open_store(a.store)
    if a.cmd == 'create':
        print(json.dumps(store.create()))
    elif a.cmd == 'load':
        store.create()
        print(json.dumps(load(store, a.rdf_dir, a.candidates)))
    elif a.cmd == 'load-fda':
        store.create()
        sub_rep = fda_subset(a.fda_ttl, a.rdf_dirs, a.subset_file)
        store.clear_graph(FDA_GRAPH)
        n = _load_file(store, FDA_GRAPH, a.subset_file, 'application/n-triples')
        if FDA_ONTOLOGY.exists():
            store.clear_graph('urn:mdkg:ontology:fda')
            store.add('urn:mdkg:ontology:fda', FDA_ONTOLOGY.read_bytes(), 'text/turtle')
        if hasattr(store, 'flush'):
            store.flush()
        print(json.dumps(dict(sub_rep, loaded_triples=n, graph=FDA_GRAPH)))
    elif a.cmd == 'load-fda-release':
        from . import fdaprofile
        prof = fdaprofile.get(a.fda_profile)
        store.create()
        rep = fda_subset_release(a.manifest, a.sample, a.rdf_dirs, a.work_dir, prof)
        for g in rep['graphs']:
            store.clear_graph(g['graph'])
            _load_file(store, g['graph'], g['file'], 'application/n-triples')
        store.clear_graph(CATALOG_GRAPH)
        store.add(CATALOG_GRAPH, catalog_ntriples([(g['graph'], g['file'], g['kind']) for g in rep['graphs']]).encode(), 'application/n-triples')
        if hasattr(store, 'flush'):
            store.flush()
        print(json.dumps(rep))
    elif a.cmd == 'query':
        text = a.sparql or Path(a.file).read_text()
        _print_csv(*store.query(text))
    elif a.cmd == 'requirements':
        res = run_queries(store, profile=a.fda_profile)
        Path(a.out).write_text(json.dumps(res, indent=1))
        for k, v in res.items():
            if k == 'graphs':
                continue
            print(f'== {k}')
            if 'error' in v:
                print('   ERROR', v['error'])
            else:
                print('   ' + ' | '.join(v['columns']))
                for r in v['rows'][:10]:
                    print('   ' + ' | '.join(str(x)[:70] for x in r))
    else:
        _print_csv(*store.query(REQUIREMENT_QUERIES['graphs']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
