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
   0.6 GB and the hub (2.3M) at the figure in `eval/reports/kgctl.md`. open_payments and hc_incidents (18.8M each)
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

## 3. Results

See [`eval/reports/kgctl.md`](../eval/reports/kgctl.md) for the generated tables. Summary and triage: section 4.

## 4. Findings and root causes

Classes: **(a)** real defect in our output, **(b)** provisional-registration artifact, **(c)** kgctl limitation.

_Filled in from the 2026-12-08/09 runs below._

## 5. What the PI must decide

_See section 5 of the generated summary below._
