# Conformance to the master control (`kgctl check`)

The PI's master control repository (bmedesign-kg, private) has one gate before any lakeFS upload:
`python kgctl check <graph> --path <release folder or sample>`. A graph must measure **L1** for lakeFS
`develop` and **L2** for `main`. This page says what those levels check, how we run the gate on our five
graphs without touching the master control, what it found, what we fixed, and what the PI has to decide.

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
   `$DRKG_ROOT/tmp/kgctl-gate/master` and appends the five provisional entries from
   [`scripts/kgctl_registry_provisional.yaml`](../scripts/kgctl_registry_provisional.yaml) (shortnames
   `open-payments-kg`, `hc-device-incidents-kg`, `device-cyber-kg`, `device-reliability-kg` (crm_performance),
   `device-hub`; owner and developer `roche`, developer `prabhjot`; namespace `https://bmedesign.org/<shortname>/`;
   status in-development; `current_release` v0.0.1; profiles `[organization]` for open_payments, hc_incidents and
   device_cyber, none for crm_performance; build host hofstra-vm only). Nothing else in the copy
   changes: no mapping files, no `check_params` exemptions. The master checkout is only read.
3. **Run discovery.** For each source: `$DRKG_ROOT/<key>/latest` (what Fuseki :3040 serves; `runs/<id>` for sources,
   `out/<id>` for the hub) if `runs/<id>/validation.json` says `passed: true` and the manifest's validate/checks step is
   ok; otherwise the newest run that passed. `--run-id` pins one run.
4. **Release folder.** `data/*.nt` symlinks to `out/<id>/*.nt`, plus `ontology.ttl` and `void.ttl` (no copies).
5. **Full or sample.** kgctl holds the whole graph in rdflib several times over: device_cyber (120k triples) peaked at
   0.5 GB, crm_performance (2.2M) 7.9 GB and the hub (2.5M) 7.6 GB. open_payments (18.8M) and hc_incidents (19.7M)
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
namespaces. Checked end to end on 2026-12-09 (`run.sh device_cyber full --no-load --kgctl` in a scratch root: exit 0,
manifest step `kgctl` ok, measured L2).

Tests: `tests/kgctl/` (run discovery on fixture run trees, sampler determinism and class coverage, registry copy,
report parsing, redaction, and the whole shell script against a stand-in kgctl). No VM needed.

## 3. Results

Measured level per graph. "As built" is our output as Fuseki :3040 serves it; "after conform" is the same folder after
`kgctl conform` (what the family pipeline would upload). Error counts are kgctl findings (one per failing focus node
for SHACL, one per property for COREIDS). Registry findings are not counted here (only `device-hub`'s name, B2).

### After the fixes on `fix/conformance` (2026-12-09/10, master control fingerprint 7f9761f9ccd25c50)

| graph | run checked | checked | as built | L2 errors as built | after conform | L2 errors after conform | kgctl cost (one check) |
|---|---|---|---|---|---|---|---|
| device_cyber | 20261209T214619Z | full, 119,746 triples | **L2** | 0 | **L2** | 0 | 32 s, 0.5 GB |
| crm_performance | 20261210T000811Z | full, 2,166,640 | **L1** | 1: licence (PI decision, B4) | **L2** | 0 | 10 min, 7.9 GB |
| hub | 20261209T221659Z | full, 2,459,328 | **L1** | 1: licence (PI decision, B5) | **L2** | 0 | 10.6 min, 7.6 GB |
| hc_incidents (local only) | 20261209T215405Z | sample 255,567 of 19,742,836 (seed 20261208) | **L1** | 2: `hci:confidence`, void form (A6, A2; on S3's branch) | **L1** | 1: `hci:confidence` | 69 s, 1.0 GB |
| open_payments | 20261208T222611Z (**not rebuilt**, old fingerprint 8f3111fc3816491a) | sample 361,438 of 18,766,903 | **L1** | 28,742 | **L1** | 6 | 2 min, 1.8 GB |

open_payments was not rebuilt for this branch on purpose: its remaining items (A2, A6, A7) and its rebuild are done
together with its last privacy fix, after this branch merges. Its row is the old run, kept so that `kgctl.md` shows
all five graphs. Its A1 (`retrievedAt` datatype) is fixed in `common/provenance.py` and its shapes on this branch
and disappears with that rebuild.

Every run checked here passed our own validation first and is the run :3040 serves (`latest`). On :3040 every
`core:retrievedAt` is now `xsd:date` (device_cyber 8,821 values, hc_incidents 1,392,093, hub 89,585);
device_cyber has 1,234 `cyber:matchScore` and 0 `cyber:confidence`; crm_performance's `void.ttl` has exactly one
top dataset (`<https://bmedesign.org/device-reliability-kg/id/dataset/crm_performance>`, with title, description,
rights and 20 subsets).

### Before (PR #20, 2026-12-09, master control fingerprint 8f3111fc3816491a)

| graph | run checked | checked | as built | L1 | L2 errors | after conform | L2 errors after conform |
|---|---|---|---|---|---|---|---|
| open_payments | 20261208T222611Z | sample 361,438 of 18,766,903 (seed 20261208) | **L1** | pass | 28,742 | **L1** | 6 |
| hc_incidents (local only) | 20261209T011432Z | sample 250,791 of 18,872,172 (seed 20261208) | **L0** | fail (2) | 18,562 | **L0** | 1 (L1: 2) |
| device_cyber | 20261209T044923Z | full, 119,994 | **L1** | pass | 8,853 | **L1** | 1 |
| hub | 20261208T233952Z | full, 2,326,495 | **L0** | fail (1) | 89,580 | **L0** | 0 (L1: 1) |

crm_performance was not in the gate then. Summary of the change: device_cyber L1 → **L2**; hub L0 → L1 as built
(only the licence) and L0 → **L2** after conform; hc_incidents L0 → L1; crm_performance new, L1 as built (only the
licence) and **L2** after conform.

**Do the samples stand for the whole graph?** Every finding below is per class or per property, not per record,
except the SHACL counts, which scale with the sample. The sampler keeps every class and every predicate (none
missing; hc_incidents now 12 classes and 66 predicates). Cross-checks from the earlier runs:

| check | open_payments | hc_incidents |
|---|---|---|
| seed 20261208 | L1; COREIDS 5, SHAPES 28,735 + 1, METADATA 1 | L0; PROV 2, COREIDS 1, SHAPES 18,560, METADATA 1 |
| seed 7, newer build (20261209T060621Z / 20261209T054015Z) | L1; COREIDS 5, SHAPES 28,586 + 1, METADATA 1 | L0; PROV 2, COREIDS 1, SHAPES 18,536, METADATA 1 |
| PI sampler, 1 record in 100 (`reference/sample_release.py`) | L1; COREIDS **4** (no `nctId`), SHAPES 10,393 + 1, METADATA 1 | **L1**; COREIDS 1, SHAPES 13,929, METADATA 1 (**no L1-PROV**) |

The two seeds agree on every check and cause. The PI's 1% sampler misses whatever lives on only a few records (C5).

## 4. Findings, split by who acts

Rule ids are in [`eval/reports/kgctl_triage.json`](../eval/reports/kgctl_triage.json); the report classes are
**(a)** our bug, **(b)** PI decision (or a provisional-registration artifact), **(c)** kgctl limitation.

**Count of open "our bug" findings in this branch's scope (device_cyber, crm_performance, hub): 0.** The two left in
hc_incidents (A2, A6) are on S3's branch; the ones left in open_payments (A2, A6, A7) are done with its next
rebuild after this branch merges. Both are listed below so nothing is lost.

### 4.1 Our bugs

| id | finding (check) | device_cyber | crm_performance | hub | hc_incidents | open_payments |
|---|---|---|---|---|---|---|
| A1 | `core:retrievedAt` was `xsd:dateTime`; the family rule is a single `xsd:date` (L2-SHAPES) | fixed | fixed | fixed | fixed | fixed in code; needs rebuild |
| A2 | `void.ttl` not in the family form (L2-METADATA) | fixed (`common/void.py`) | fixed (`common/void.py`) | fixed (A5) | **open (S3)** | **open (S2)** |
| A3 | typed dataset and scheme nodes without provenance (L1-PROV) | - | - | - | fixed (#22) | - |
| A4 | hub build node without provenance (L1-PROV) | - | - | fixed | - | - |
| A5 | hub had no `void.ttl` (L2-METADATA) | - | - | fixed | - | - |
| A6 | local `confidence` (numeric score) collides with `core:confidence` (L2-COREIDS) | fixed: `cyber:matchScore` | fixed: `rel:matchScore` | - | **open (S3)** | **open (S2)** |
| A7 | Manufacturer/TeachingHospital not typed `core:Organization` (L2-SHAPES, profile) | - | - | - | - | **open (S2)** |

What changed:
- **A1.** `common/provenance.py` `retrieved_literal()` writes the UTC day as `xsd:date`; the exact time stays in
  `manifest.json`. All shapes files now require `xsd:date`. Rule: master `shapes/core-shapes.ttl`
  `core:ProvenanceDatatypeShape` ("core:retrievedAt must be a single xsd:date"), the range in `core/core.ttl`, and
  what the master's own `bmedkg/commons.py` `prov()` writes. medical-device-kg on FRINK also uses `xsd:date`.
- **A2/A5.** `common/void.py` `void_graph()` writes the top dataset the way `bmedkg.commons.void_ttl` does:
  `<ns>id/dataset/<key>` with `dcterms:title`, `dcterms:license`, `owl:versionInfo "v0.0.1"` and `dcterms:issued`.
  A static `void.ttl` in a source is merged in as `extra`, and `void_graph()` refuses an `extra` that describes a
  second top dataset (this caught crm's hyphen/underscore split, where the titled dataset lost its description and
  rights to an orphan node). A test checks, for every source with a static `void.ttl`, that its top dataset is the
  transform's dataset IRI (`tests/common/test_void.py`).
- **A4.** The hub build node carries `core:sourceDataset` (the inputs it merged, one string, core range
  `xsd:string`) and `core:retrievedAt`.
- **A6.** The 0-1 link score is renamed `matchScore` (device_cyber DECISIONS D27, crm_performance D24). It is not
  mapped to `core:confidence`, which is `high|medium|low` with `core:extractionMethod`. Readers updated:
  `eval/audit/export_audit.py` and the D14 gold query in `eval/questions.jsonl` read
  `(cyber:matchScore|cyber:confidence)`, so they work on old and new builds (9 rows on :3040, same as the gold
  answer). The hub's readers (`hub/details.py`, `hub/queries/cyber_advisories_for_code.rq`) already read both
  names. Grep: no other reader of a `<prefix>:confidence` score exists outside the open_payments and hc_incidents
  sources themselves (their renames come with A6 there).

### 4.2 PI decisions

| id | finding (check) | graphs | what the PI decides |
|---|---|---|---|
| B1 | identifier properties need master mapping rows (L2-COREIDS) | open_payments: `nctId`, `pmid`, `productCode` | add the suggested rows (`core:nctId`, `core:pmid`, `core:fdaProductCode`; copies in [`eval/reports/kgctl_suggested_mappings/`](../eval/reports/kgctl_suggested_mappings/)) and run `kgctl align`, or we emit the core properties natively. Do not accept the suggested `confidence` → `core:confidence` (A6) or `reportedTrialIdentifier` → `core:fundedBy` (C1) rows. |
| B2 | `device-hub` does not end in `-kg` (REG-SCHEMA, in every run because the registry is shared) | hub | rename (every hub IRI changes) or grant an exception |
| B3 | hc_incidents licence is not CC0 (L2-METADATA once A2 is fixed) | hc_incidents | register it at all (never uploaded)? If so, a licence exemption |
| B4 | crm_performance licence is not CC0 (L2-METADATA; its only finding) | crm_performance | whether facts extracted from an "All Rights Reserved" manufacturer report may be published as CC0. Our `void.ttl` says "Not CC0 (pending PI decision)" and keeps the rights statement on the top dataset |
| B5 | hub licence is not CC0 (L2-METADATA; its only data finding) | hub | the hub table has counts derived from Health Canada data (`ca_*` columns). Follows B3: drop those columns from a published hub, or an exemption |
| B6 | `kgctl conform` always rewrites `void.ttl` as CC0 | hc_incidents, crm_performance, hub | this is why all three reach L2 (hub, crm) or lose the licence finding after conform. A conformed folder of non-CC0 data must never be uploaded; our conformed copies are local scratch on the VM |
| B7 | registration itself | all five | accept (or change) the entries in [`scripts/kgctl_registry_provisional.yaml`](../scripts/kgctl_registry_provisional.yaml): shortnames, namespaces `https://bmedesign.org/<shortname>/`, owner and developers, profiles, `current_release` v0.0.1 |

### 4.3 kgctl limitations (with minimal reproductions)

[`scripts/kgctl_repro.py`](../scripts/kgctl_repro.py) builds tiny synthetic release folders (no data from any of our
sources) under a temporary copy of the master with one provisional entry `kgctl-repro-kg`, and runs the master's
own `kgctl check`, `kgctl conform`, `reference/sample_release.py` and `bmedkg.conform.root_of` on them. Observed on
2026-12-10, fingerprint 7f9761f9ccd25c50:

**C1. Value-pattern false positive for NIH project numbers** (L2-COREIDS, open_payments
`reportedTrialIdentifier`). The property holds study ids sponsors typed into Open Payments; some look like
`CIMRD` + 6 digits, which matches the `nihProjectNumber` pattern `^[A-Z][A-Z0-9]{2}[A-Z]{2}\d{6}$`. They are not NIH
grants. Repro: three such values on a local property → **L1**, "local property carries a shared identifier
(nihProjectNumber) but has no core mapping; suggested row core:fundedBy". Control (same property, non-matching
values) → **L2**. The PI rejects the row (`kgctl accept <run> open-payments-kg --exclude
open-payments-kg:reportedTrialIdentifier`).

**C2. `kgctl conform` reads only literal `core:sourceDataset` values.** Ours are IRIs of a `void:Dataset` node (core
declares `rdfs:range xsd:string`). Repro:
- `kgctl check` accepts the IRIs: **L2**.
- conform on an all-IRI release adds nothing: "data.nt: no record provenance and no file_defaults", "provenance
  not derivable for 3 nodes of Study / 1 of void:Dataset" (`provenance_unresolved` 4). Harmless: our records
  already carry provenance (device_cyber 4,354 nodes, crm_performance 579, hc_incidents sample 4,692 reported the
  same way; all still pass after conform).
- conform on a mixed release (one literal in the file) adds that literal to every record that has an IRI, so
  those records end with **two** `core:sourceDataset` values (repro: 3 of 3). **This happens to the conformed
  hub:** its build node's `core:sourceDataset` is a literal, so conform added it to the 50 `id/measure/*` nodes
  (`sourceDataset_added` 50). No check fails on it, but it is wrong data. The as-built hub is correct. If the PI
  keeps IRIs (D5) conform should leave IRI values alone; otherwise we switch to strings.

**C3. Record roots are the first two IRI segments after `id/`** (`root_of`). Repro: `id/product/di/<di>` →
root `id/product/di` for every product; `id/study/s1` → itself. open_payments mints `id/product/di/<di>` and
`id/study/name/<hash>`, so kgctl and the PI's sampler treat all products as parts of one record. Harmless for L1/L2
today (each node carries its own provenance), but a whole-record sample keeps all of them or none.

**C4. Memory.** kgctl holds the graph in rdflib several times over (3 to 5 KB per triple at peak: crm_performance
2.2M triples 7.9 GB, hub 2.5M 7.6 GB). open_payments and hc_incidents (19M each) need 60 to 90 GB, so they are
checked on samples on this VM.

**C5. A plain 1% record sample can pass a graph that fails.** Repro: a release of 300 good records plus one
singleton record without provenance measures **L0** ("record has no sourceDataset, retrievedAt");
`reference/sample_release.py` keeps 15 of 1,502 triples (1 record in 100), drops the singleton, and the sample
measures **L2**. On real data it reported hc_incidents as L1 when it was L0 (section 3). Our sampler adds the
lowest-hash records of every class and predicate.

## 5. What the PI must decide

- **D1. Register the graphs** (B7).
- **D2. Hub shortname** (B2).
- **D3. Licences:** hc_incidents (B3), crm_performance (B4), and the hub's `ca_*` columns (B5); and a rule that
  conformed folders of non-CC0 data are never uploaded (B6).
- **D4. Mapping rows** for open_payments (B1), the rejection of `reportedTrialIdentifier` (C1), and whether
  `Manufacturer`/`TeachingHospital` map to `core:Organization` in the master or we type them (A7, we plan to type them).
- **D5. `core:sourceDataset` as an IRI** (C2): accept IRIs pointing at a `void:Dataset` node (and conform leaves
  them alone), or we switch to the family's string form.

## 6. Re-running

On the VM (`kgctl_check.sh` takes `heavy.lock` itself for each heavy step: do not wrap it in another `flock`):

```
scripts/kgctl_check.sh all --level L2 --conform     # ~1 h of heavy.lock time in total (crm and hub ~10 min per check)
scripts/kgctl_check.sh crm_performance --level L2 --conform
$DRKG_ROOT/kgctl-venv/bin/python scripts/kgctl_repro.py --master /srv/medical-device-kg/master/bmedesign-kg
```

The script finds the newest validated run itself; reports land in `eval/reports/kgctl_<key>.json`
(`.conformed.json`) and `eval/reports/kgctl.md`. `KGCTL_WORK` and `KGCTL_REPORTS` move its scratch and report
folders, so two people can run it at once without overwriting each other.
