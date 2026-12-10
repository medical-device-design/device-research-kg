# common/

Owner: Session 1 — Foundation (see docs/PLAN.md §11).

Shared helpers used by every source. Change via a small separate PR.

## Family conformance (master control `kgctl`)

What the shared helpers write so a graph can reach L2 in the PI's checker (bmedesign-kg). Background and
results: `docs/CONFORMANCE.md` (PR #20).

- `provenance.retrieved_literal()` writes `core:retrievedAt` as **`xsd:date`** (the UTC day). The family rule is
  a single `xsd:date` (bmedesign-kg `shapes/core-shapes.ttl` lines 7-10, `core/core.ttl` line 51); FRINK's
  medical-device-kg uses `xsd:date`. The exact retrieval time stays in the run manifest.
- `void.void_ttl()` writes `void.ttl` in the family form: one top dataset with `dcterms:title`,
  `dcterms:license <https://creativecommons.org/publicdomain/zero/1.0/>`, `owl:versionInfo` = the registry
  release (`void.RELEASE`), `dcterms:issued`; subsets (the downloads `core:sourceDataset` points at) get
  `rdfs:label`, never `dcterms:title`. A graph that is not CC0 passes its licence text and stays honest.
  `void.problems()` lists every L2-METADATA problem (kgctl reports only the first).
- Every typed node needs `core:sourceDataset` and `core:retrievedAt`, build and dataset nodes included.

## Renamed properties

| old | new | why | mapping note |
|---|---|---|---|
| `<ns>confidence` (link nodes, decimal 0-1) | `<ns>matchScore` (`iri.LINK_SCORE`) | kgctl treats a local property named `confidence` as `core:confidence`, which is `high`/`medium`/`low` with a `core:extractionMethod`; a 0-1 score is what `core:matchScore` means | `<ns>matchScore skos:exactMatch core:matchScore` (suggested row for the master's `mappings/<kg>.sssom.tsv`); readers accept both names until every source is rebuilt (`hub/details.py`) |
