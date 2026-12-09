# Conformance to the master control (`kgctl check`)

The PI's master control repository (bmedesign-kg, private) has one gate before any lakeFS upload:
`python kgctl check <graph> --path <release folder or sample>`. A graph must measure **L1** for lakeFS
`develop` and **L2** for `main`. This page says what those levels check, how we run the gate on our four
graphs without touching the master control, what it found, and what the PI has to decide.

Latest results: [`eval/reports/kgctl.md`](../eval/reports/kgctl.md) (generated). Root-cause rules:
[`eval/reports/kgctl_triage.json`](../eval/reports/kgctl_triage.json).

## 1. What L1 and L2 check (read from bmedesign-kg `conformance/checks.yaml` and `bmedkg/checks/*.py`)

kgctl loads the release folder (`data/*.nt|*.ttl`, `ontology.ttl`, `*_extension.ttl`, `void.ttl`,
`alignment/_core_alignment.ttl`) into rdflib in memory and runs every enabled check. There is no `--level`
flag: it always runs L1 and L2 and reports the highest level with no error at that level or below. Warnings
never block. A check that crashes is an error (fail-closed). The exit code is 1 whenever any error exists,
including registry errors about other graphs, so read the measured level, not the exit code.

**Registry (L1, about `registry/kgs.yaml` itself, not the data)**
- REG-SCHEMA: each graph entry has the required fields; the shortname is lowercase, hyphenated and **ends in `-kg`**;
  the namespace is `https://bmedesign.org/<shortname>/`.
- REG-DEVELOPERS: an owner and developers who are defined people with allowed roles; the owner is also a developer;
  no contact details.
- REG-RESOURCES: hosts point to active resources whose roles cover the job; no credentials.

**L1 "valid" (gate for lakeFS develop)**
- L1-SYNTAX: every data file parses.
- L1-LABEL: every typed node has exactly one `rdfs:label`. A node whose IRI extends a record IRI
  (`<ns>id/<type>/<key>/...`, "part of record") needs none but may not have two.
- L1-PROV: every typed record has `core:sourceDataset` and `core:retrievedAt` (or a mapped local property, or a local
  property with that local name). Part-of-record nodes inherit them from their record; if the record is not in the
  checked data, that is only a warning.
- L1-SCRUB: no literal contains an e-mail address (phone numbers are allowed by PI decision).
- L1-LICENSED: no MedDRA, GMDN-definition or UMLS IRIs or predicates.
- L1-CORE-OWNERSHIP: the graph does not declare or describe terms in the core namespace.

**L2 "aligned" (gate for main)**
- L2-IDFORMAT: values of core identifier properties (`core:nctId`, `core:fdaProductCode`, ...) match
  `ids/identifiers.yaml` after normalization.
- L2-COREIDS: local properties that carry a shared identifier (found by name tokens such as `nct`, `product code`,
  `pmid`, or by value patterns such as `NCT\d{8}`) must be mapped to a core property in the master's
  `mappings/<kg>.sssom.tsv` with the core triple present (overlay built by `kgctl align`), or emitted as the core
  property natively. A local property named like a core provenance property (`sourceDataset`, `retrievedAt`,
  `confidence`, ...) must also be mapped. Suggested mapping rows are written to the run folder.
- L2-MAPPING: every predicate is core, a recognized standard vocabulary, or declared in `ontology.ttl`.
- L2-CANONICAL: identifier IRIs (PMID, NCT, DOI, FDA records) use the canonical template, not an alias form
  (e.g. PubMed page URLs are an alias of `https://identifiers.org/pubmed:<pmid>`).
- L2-SHAPES: pySHACL with no inference, data + overlay against `shapes/core-shapes.ttl` (every `core:retrievedAt` is
  a single `xsd:date`; `core:confidence` is high|medium|low with a `core:extractionMethod`) and the registry's
  profiles (e.g. `organization`: every `core:Organization` has exactly one label; a profile whose target class has
  no instance is an error).
- L2-METADATA: `void.ttl` exists; a dataset with `dcterms:title` has licence
  `https://creativecommons.org/publicdomain/zero/1.0/`, `owl:versionInfo` (or `dcat:version`) equal to the registry's
  `current_release` or `next_release`, and `dcterms:issued` or `dcterms:modified`.

**L3 "linked"** (L3-LINKS, federation scope) checks cross-graph identifier resolution across all registered pilot
graphs; `kgctl check --path` does not run it.

Related master step, not a check: **`kgctl conform`** is the family's mandatory last build step (PI decision
2026-11-23). It rewrites a release folder: local provenance mapped to core, `core:retrievedAt` truncated to
`xsd:date` and one per node, one label per node (others to `skos:altLabel`), e-mail scrub, FEI padding, a fresh
`ontology.ttl` declaration block and a **new `void.ttl` that always states CC0**.

## 2. How we run it (`scripts/kgctl_check.sh`)

```
scripts/kgctl_check.sh <key>|all [--level L1|L2] [--mode auto|full|sample] [--run-id ID] [--seed N] [--target N] [--conform]
```

1. **Venv.** `$DRKG_ROOT/kgctl-venv`, built from the master's `requirements.txt` if missing (system Python lacks
   rdflib and pyyaml; nothing is installed into it).
2. **Temporary master copy.** kgctl refuses graphs that are not in `registry/kgs.yaml`, and it writes run folders
   inside its own tree. The script copies `/srv/medical-device-kg/master/bmedesign-kg` to
   `$DRKG_ROOT/tmp/kgctl-gate/master` and appends the four provisional entries from
   [`scripts/kgctl_registry_provisional.yaml`](../scripts/kgctl_registry_provisional.yaml) (shortnames
   `open-payments-kg`, `hc-device-incidents-kg`, `device-cyber-kg`, `device-hub`; owner and developer `roche`,
   developer `prabhjot`; namespace `https://bmedesign.org/<shortname>/`; status in-development; `current_release`
   v0.0.1; profiles `[organization]` for the three source graphs; build host hofstra-vm only). Nothing else in the copy
   changes: no mapping files, no `check_params` exemptions. The master checkout is only read.
3. **Run discovery.** For each source: `$DRKG_ROOT/<key>/latest` (what Fuseki :3040 serves; `runs/<id>` for sources,
   `out/<id>` for the hub) if `runs/<id>/validation.json` says `passed: true` and the manifest's validate/checks step is
   ok; otherwise the newest run that passed. `--run-id` pins one run.
4. **Release folder.** `data/*.nt` symlinks to `out/<id>/*.nt`, plus `ontology.ttl` and `void.ttl` (no copies).
5. **Full or sample.** kgctl holds the whole graph in rdflib several times over: device_cyber (120k triples) peaked at
   0.6 GB and the hub (2.3M) 6.9 GB. open_payments and hc_incidents (18.8M each)
   cannot be loaded on the 19 GB VM, so `--mode auto` checks them on a **seeded, record-consistent random sample**:
   - record root `<ns>id/<type>/<key>`, the master's own rule (`bmedkg.conform.root_of`, used by its
     `reference/sample_release.py`), so a record keeps its label, provenance and parts;
   - records chosen by `sha1(seed|root) mod rate`, with `rate = triples / target` (default target 250,000, seed
     20261208), lowered automatically if the sample comes out under the target;
   - plus the 5 lowest-hash records of **every class and every predicate**, so no class or predicate is missing
     (`sample_manifest.json` lists full vs sample counts per class and predicate).
   For comparison we also ran the PI's own method (`reference/sample_release.py`, 1 record in 100).
6. **kgctl check** under `flock $DRKG_ROOT/heavy.lock`, `nice`, a memory cap (`prlimit --as`, 11 GB) and
   `/usr/bin/time -v`. Raw outputs (stdout, `summary.md`, `findings.jsonl`, `manifest.json`, suggested mappings, time)
   stay on the VM under `$DRKG_ROOT/tmp/kgctl-gate/raw/<key>/<stamp>/`.
7. **`--conform`** also runs `kgctl conform` on the checked folder and checks the result (what the PI's pipeline would
   upload).
8. **Reports.** `eval/reports/kgctl_<key>.json` (and `.conformed.json`): measured level, per level pass/fail with
   error and warning counts, every check's result, findings grouped by root cause with up to 3 examples. Examples from
   hc_incidents are redacted (no literal values, no record keys): its data stays local. `eval/reports/kgctl.md`
   combines them. Exit 0 only if every graph reached `--level`.

`scripts/run.sh <key> full|update --kgctl` (or `DRKG_KGCTL=1`) runs the gate at L1 right after validate, as an
informational step; `DRKG_KGCTL=strict` makes it block the load. It is off by default until the PI accepts our
namespaces.

Tests: `tests/kgctl/` (run discovery on fixture run trees, sampler determinism and class coverage, registry copy,
report parsing, redaction, and the whole shell script against a stand-in kgctl). No VM needed.

## 3. Results (2026-12-09, provisional registry, master control fingerprint 8f3111fc3816491a)

Measured level per graph. "As built" is our output as Fuseki :3040 serves it; "after conform" is the same folder after
`kgctl conform` (what the family pipeline would upload). Error counts are kgctl findings (one per failing focus node
for SHACL, one per property for COREIDS). Registry findings are not counted here (section 4, R1).

| graph | run checked | checked | as built | L1 | L2 errors | after conform | L2 errors after conform |
|---|---|---|---|---|---|---|---|
| open_payments | 20261208T222611Z | sample 361,438 of 18,766,903 (seed 20261208) | **L1** | pass | 28,742 | **L1** | 6 |
| hc_incidents (local only) | 20261209T011432Z | sample 250,791 of 18,872,172 (seed 20261208) | **L0** | fail (2) | 18,562 | **L0** | 1 (L1: 2) |
| device_cyber | 20261209T044923Z | full, 119,994 | **L1** | pass | 8,853 | **L1** | 1 |
| hub | 20261208T233952Z | full, 2,326,495 | **L0** | fail (1) | 89,580 | **L0** | 0 (L1: 1) |

No graph reaches L2. Two graphs miss L1, each because of one or two typed "meta" nodes without provenance (A3, A4).
After conform the hub has no L2 error left, so fixing A4 alone would put the conformed hub at L2 (the registry
shortname, B2, is reported separately).
Cost: device_cyber 37 s / 0.6 GB; open_payments sample 2 min / 1.8 GB; hc_incidents sample 1.4 min / 1.2 GB;
hub 2.3M triples 11 to 15 min / 6.9 GB. The full open_payments and hc_incidents graphs (18.8M each) would need
roughly 60 to 90 GB in kgctl's in-memory model.

**Do the samples stand for the whole graph?** Every finding below is per class or per property, not per record,
except the SHACL counts, which scale with the sample. The sampler keeps every class and every predicate (none
missing). Cross-checks:

| check | open_payments | hc_incidents |
|---|---|---|
| seed 20261208 (above) | L1; COREIDS 5, SHAPES 28,735 + 1, METADATA 1 | L0; PROV 2, COREIDS 1, SHAPES 18,560, METADATA 1 |
| seed 7, newest build (20261209T060621Z / 20261209T054015Z) | L1; COREIDS 5, SHAPES 28,586 + 1, METADATA 1 | L0; PROV 2, COREIDS 1, SHAPES 18,536, METADATA 1 |
| PI sampler, 1 record in 100 (`reference/sample_release.py`) | L1; COREIDS **4** (no `nctId`), SHAPES 10,393 + 1, METADATA 1 | **L1**; COREIDS 1, SHAPES 13,929, METADATA 1 (**no L1-PROV**) |

The two seeds agree on every check and cause. The PI's 1% sampler misses whatever lives on only a few records: it
never picks hc_incidents' single dataset node or scheme node, so it reports **L1 for a graph that is L0**, and it
misses `nctId` in open_payments. That is why our sampler adds the lowest-hash records of every class and predicate.
We also grepped the newest builds (open_payments 20261209T031501Z, hc_incidents 20261209T054015Z, device_cyber
20261209T044923Z): every defect below is still present.

## 4. Findings and root causes

Classes: **(a)** real defect in our output, **(b)** artifact of the provisional registration, **(c)** kgctl
limitation. Rule ids are in [`eval/reports/kgctl_triage.json`](../eval/reports/kgctl_triage.json).

### (a) Real defects

**A1. `core:retrievedAt` is `xsd:dateTime`; the family rule is `xsd:date`** (L2-SHAPES, all four graphs; every
record fails, one finding per record: open_payments 28,735 in the sample, hc_incidents 18,560 in the sample,
device_cyber 8,851, hub 89,579 = 89,533 product-code-year records + 46 measures).
- Rule: `shapes/core-shapes.ttl` lines 7-10 in bmedesign-kg, `core:ProvenanceDatatypeShape`:
  `sh:targetSubjectsOf core:retrievedAt ; sh:property [ sh:path core:retrievedAt ; sh:datatype xsd:date ;
  sh:maxCount 1 ]`, message "core:retrievedAt must be a single xsd:date". The same datatype is the declared range
  in `core/core.ttl` line 51 (`core:retrievedAt a owl:DatatypeProperty ; rdfs:range xsd:date`), and the master's own
  writer `bmedkg/commons.py` line 71 (`prov()`) writes `xsd:date`.
- Ours: `common/provenance.py` `retrieved_literal()` (line 17-26) writes `"2026-12-08T22:26:12Z"^^xsd:dateTime`;
  `provenance_triples()` (line 44) uses it for every record in all three sources and in
  `hub/category_year/rdf.py`. One more writer does not go through it: `sources/hc_incidents/transform.py` line 121
  writes the dataset node's `core:retrievedAt` as `xsd:dateTime` directly, so a fix in `common/` alone leaves that one.
- Family practice: medical-device-kg on FRINK has no `core:retrievedAt`; it uses its local
  `https://bmedesign.org/medical-device-kg/ns/retrievedAt`, and all 20,000 values we sampled are `xsd:date`
  (e.g. `"2026-10-10"^^xsd:date`). The master maps it with a `date` transform
  (`mappings/medical-device-kg.sssom.tsv` line 8). fda-compliance-kg and fda-substance-kg (v0.0.1) carry no
  retrievedAt yet. So the family uses `xsd:date` everywhere it uses the property.
- Fix (coordinator owns): write `xsd:date` (the UTC day). The exact time stays in `manifest.json`. `kgctl conform`
  truncates to a date, which is why this disappears after conform.

**A2. `void.ttl` is not in the family form** (L2-METADATA; kgctl stops at the first problem, so it reports only
"no dataset with dcterms:title" or "void.ttl is missing"). Rule: `bmedkg/checks/void_metadata.py` lines 4-22.
Expected form is what `bmedkg.commons.void_ttl` (`bmedkg/commons.py` line 78) writes:

```
<https://bmedesign.org/<sn>/id/dataset/<sn>> a void:Dataset ;
    dcterms:title "..." ;
    dcterms:license <https://creativecommons.org/publicdomain/zero/1.0/> ;
    owl:versionInfo "v0.0.1" ;                     # = registry current_release (or next_release)
    dcterms:issued "YYYY-MM-DD"^^xsd:date .        # or dcterms:modified
```

Full list per graph (all checked against the newest builds too):

| graph | rule (void_metadata.py line) | what we have | expected |
|---|---|---|---|
| open_payments | title (10-12) | `rdfs:label` only | `dcterms:title` on the top dataset |
| | licence (13-14) | OK: `<https://creativecommons.org/publicdomain/zero/1.0/>` | same |
| | version (15-20) | none | `owl:versionInfo "v0.0.1"` |
| | date (21-22) | none on the top dataset (subsets have `dcterms:modified`) | `dcterms:issued` or `dcterms:modified`, `xsd:date` |
| | (not checked) | subsets carry `core:retrievedAt` as `xsd:dateTime` | `xsd:date` if kept |
| hc_incidents | title | `rdfs:label` only | `dcterms:title` |
| | licence | literal "Not CC0. Source: Health Canada ..." (on purpose) | CC0 IRI; cannot be met honestly, see B3 |
| | version | none | `owl:versionInfo "v0.0.1"` |
| | date | none | `dcterms:issued` |
| device_cyber | title | `rdfs:label` only | `dcterms:title` |
| | licence | `<http://creativecommons.org/publicdomain/zero/1.0/>` (http, not https) | `<https://creativecommons.org/publicdomain/zero/1.0/>` (kgctl compares the IRI exactly) |
| | version | none | `owl:versionInfo "v0.0.1"` |
| | date | none | `dcterms:issued` |
| hub | missing (8-9) | no `void.ttl` in `out/<id>/` | a file in the form above |

**A3. hc_incidents: two typed nodes without provenance** (L1-PROV; makes the graph L0).
`<ns>id/dataset/<run id>` (typed `void:Dataset`, has `core:retrievedAt`, no `core:sourceDataset`;
`sources/hc_incidents/transform.py` lines 117-125) and `<ns>id/scheme/hc_imdrf_codes` (typed
`skos:ConceptScheme`, neither property; lines 141-143). kgctl treats every typed node whose IRI is a record root as
a record. Fix: give both the provenance block, or describe the build in `void.ttl` only and do not type it in the data.
Note the dataset IRI changes with every build (it embeds the run id).

**A4. hub: the build node has no provenance** (L1-PROV; makes the hub L0). `<https://bmedesign.org/device-hub/id/build/<run id>>`
is typed `hub:HubBuild` (`hub/category_year/rdf.py` line 111) and every record's `core:sourceDataset` points at
it, but it has only `dcterms:created`. Fix: give it `core:sourceDataset` (the source graphs and run ids it merges)
and `core:retrievedAt` (date of the newest input), or move it to `void.ttl`.

**A5. hub: no `void.ttl`** (L2-METADATA) - see A2. (`kgctl conform` writes a fresh one from the registry entry,
so this one disappears after conform.)

**A6. Local `confidence` collides with `core:confidence`** (L2-COREIDS, open_payments, hc_incidents,
device_cyber; one finding per graph, survives conform). Our link nodes carry `<ns>confidence` with a numeric 0-1
score. kgctl requires any local property named like a core provenance property to be mapped, but
`core:confidence` is `high|medium|low` with a `core:extractionMethod` (core-shapes.ttl `core:ConfidenceShape`), so
the suggested `skos:exactMatch` row would be wrong and would then fail that shape. Fix: rename the score (e.g.
`<ns>matchScore`) and, where useful, also emit `core:confidence` high|medium|low with `core:extractionMethod`.

**A7. open_payments: Manufacturer and TeachingHospital nodes are not typed `core:Organization`** (L2-SHAPES,
1 finding: "profile 'organization' expects core:Organization nodes but there are none"). The ontology says
`op:Manufacturer rdfs:subClassOf core:Organization`, but kgctl and FRINK use no inference. hc_incidents and
device_cyber assert `core:Organization` directly and pass. Fix: also emit `rdf:type core:Organization` (or the PI
adds the suggested class mapping and drops the profile until then).

### (b) Provisional-registration artifacts

**B1. Identifier properties need master mapping rows** (L2-COREIDS, open_payments: `nctId`, `pmid`,
`productCode`). Every family graph has a `mappings/<kg>.sssom.tsv` in the master; ours do not exist yet. kgctl wrote
suggested rows (`core:nctId`, `core:pmid`, `core:fdaProductCode`; copies in
[`eval/reports/kgctl_suggested_mappings/`](../eval/reports/kgctl_suggested_mappings/)); those three are correct. The
same files also suggest `confidence` -> `core:confidence` (wrong, see A6) and `reportedTrialIdentifier` ->
`core:fundedBy` (wrong, see C1); do not accept those two. Either the PI adds them at
registration and runs `kgctl align`, or the source emits the core properties natively. Not a data defect.

**B2. `device-hub` does not end in `-kg`** (REG-SCHEMA, reported in every run because the registry is shared).
Our hub IRIs use `https://bmedesign.org/device-hub/`. PI decision (D2).

**B3. hc_incidents licence is not CC0** (L2-METADATA would fail on the licence once A2 is fixed). Honest by design;
the graph is local only. PI decision (D3). **`kgctl conform` rewrote hc_incidents' `void.ttl` to say CC0** (seen in
our conformed copy on the VM, which is local scratch and never uploaded): never use a conformed hc_incidents folder
for anything but local checks.

### (c) kgctl limitations

**C1. `reportedTrialIdentifier` is a false positive** (L2-COREIDS, open_payments). It holds the non-NCT study ids
sponsors typed into Open Payments (e.g. CIMRD followed by 6 digits); some match the NIH project-number pattern, so
kgctl suggests mapping it to `core:fundedBy` (`id:nihProjectNumber`). They are not NIH grants. Fix: the PI rejects
the row (`kgctl accept <run> open-payments-kg --exclude open-payments-kg:reportedTrialIdentifier`).

**C2. `kgctl conform` cannot read our `core:sourceDataset`.** We emit an IRI (our dataset node); core declares
`rdfs:range xsd:string` (`core/core.ttl` line 48) and conform reads only literals, so it logs "provenance not
derivable" (open_payments 6,112 nodes in the sample, device_cyber 4,354, hc_incidents 4,759) and adds nothing.
No check fails on this today, but L2-SHAPES does not check `sourceDataset`'s datatype either. PI decision (D5).

**C3. Record roots are the first two IRI segments after `id/`.** open_payments mints `id/product/di/<di>` and
`id/study/name/<hash>`, so kgctl (and the PI's sampler) sees all products as parts of one record `id/product/di`,
and all studies as parts of `id/study/name`. Harmless for L1/L2 today (parts inherit provenance from the record, and
these nodes carry their own), but a sample that keeps whole records keeps all or none of them. Worth knowing before
the PI samples open_payments.

**C5. A plain 1% record sample can pass a graph that fails** (see section 3): the PI's `reference/sample_release.py`
drops singleton records, and L1-PROV failures often sit exactly there (dataset, scheme and build nodes). Samples
for kgctl should keep at least one record of every class and predicate, as `scripts/kgctl_check.py sample` does.

**C4. Memory.** kgctl loads everything into rdflib (3 to 5 KB of memory per triple at peak). The two 18.8M-triple graphs (60 to 90 GB) can
only be checked on samples on this VM.

## 5. What the PI must decide

- **D1. Register the graphs** (or not) with the entries in
  [`scripts/kgctl_registry_provisional.yaml`](../scripts/kgctl_registry_provisional.yaml): shortnames, namespaces
  `https://bmedesign.org/<shortname>/`, owner/developers, profiles (`organization` for the three sources),
  `current_release` v0.0.1.
- **D2. Hub shortname:** rename `device-hub` to e.g. `device-hub-kg` (every hub IRI changes) or grant an exception.
- **D3. hc_incidents:** register it at all (it is never uploaded)? If so, an L2-METADATA licence exemption, and a rule
  that `kgctl conform` output for it is never uploaded (conform states CC0).
- **D4. Mapping rows** for open_payments (B1), the rejection of `reportedTrialIdentifier` (C1), and whether
  `Manufacturer`/`TeachingHospital` map to `core:Organization` in the master or we type them (A7).
- **D5. `core:sourceDataset` as an IRI** (C2): accept IRIs pointing at a `void:Dataset` node, or we switch to the
  family's string form.

## 6. Re-running

```
scripts/kgctl_check.sh all --level L2 --conform     # on the VM; ~25 min of heavy.lock time in total
```

The script finds the newest validated run itself; reports land in `eval/reports/kgctl_<key>.json`
(`.conformed.json`) and `eval/reports/kgctl.md`.
