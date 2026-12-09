# sources/hc_incidents/

Owner: Session 3 — Canadian incidents (see docs/PLAN.md §11). Contract: ../README.md.

Builds the **Health Canada Medical Device Incident (MDI) extract** into RDF under
`https://bmedesign.org/hc-device-incidents-kg/`, and links Health Canada preferred-name codes to FDA
product codes in the FRINK medical-device KG.

> **Local only.** The publisher's terms ask only that the data be "appropriately referenced", but the team
> has not cleared redistribution. Do not upload this graph to FRINK or lakeFS. `void.ttl` carries the
> attribution and interpretation caveats; it is not CC0.

## Run it

On the VM (data lives in `$DRKG_ROOT/hc_incidents/{raw,out,runs,eda}/<run-id>/`):

```bash
scripts/run.sh hc_incidents full
scripts/run.sh hc_incidents update
scripts/run.sh hc_incidents full --no-load
```

`update` sends a HEAD request first, and exits with "nothing new" (exit 3 from `fetch.py`) when Last-Modified and ETag match the stored cursor,
or when the downloaded zip has the same sha256 and extract-folder date. Health Canada republishes the whole
extract each time, so an update is a full rebuild.

Steps, one script each (all take the standard flags from `common_args.py`):

| Step | Script | Writes |
|---|---|---|
| fetch | `fetch.py` | `raw/<run>/extract.zip`, `extract/*.dsv` (read-only), `frink/product_codes.tsv` (snapshot of FRINK FDA codes), `fetch_info.json`, pending cursor |
| EDA refresh (non-fatal) | `eda/run_eda.py` | `eda/<run>/eda.json`, figures, `pref_code_match.csv` |
| transform | `transform.py` | `out/<run>/*.nt`, `ontology.ttl`, `void.ttl`, `pref_code_links.csv`, `category_year.csv`, `transform_stats.json` |
| validate | `validate.py` | `runs/<run>/validation.json`, `competency_results.json` (ladder steps 1–4 and 6; step 5 is FRINK-side and skipped) |

The validator loads the N-Triples into a throw-away TDB2 store (`runs/<run>/tdb_validate`, JVM capped by
`DRKG_JVM_ARGS`, default `-Xmx4g`), then deletes it. Jena tools come from `scripts/env.sh`.

Manual pieces:

```bash
python -m sources.hc_incidents.eda.eda --extract <raw>/extract --fda-codes <raw>/frink/product_codes.tsv --out <dir>
python eval/review/hc_incidents_sheet.py --extract <raw>/extract --links <out>/pref_code_links.csv
python eval/review/hc_incidents_score.py --sheet eval/review/hc_incidents.csv --key eval/review/hc_incidents_key.csv
pytest tests/hc_incidents
```

## Hardening checks (`checks/`)

Results and limits: `eval/reports/hc_incidents_hardening.md`. Each check reads the raw files with
`checks/rawread.py`, a standard-library reader that shares no code with `extract.py` or `transform.py`.

| Check | Where it runs | Command |
|---|---|---|
| Record-level trace: 200 seeded, stratified incidents, field by field | `validate.py` step 3; CLI against :3040 | `python -m sources.hc_incidents.checks.trace --extract <raw>/extract --endpoint http://localhost:3040/hc_incidents/sparql` |
| `category_year.csv` exact recount, zero-vs-absent, flags | `validate.py` step 3; CLI | `python -m sources.hc_incidents.checks.recount --extract <raw>/extract --out-dir <out>` |
| Determinism: two transforms with different `PYTHONHASHSEED` give the same sorted N-Triples hash | CI (fixture); CLI at full scale | `flock $DRKG_ROOT/heavy.lock python -m sources.hc_incidents.checks.determinism --extract <raw>/extract --fda <raw>/frink/product_codes.tsv --work <dir>` |
| Update path through `run.sh` (unchanged, same bytes, changed, corrupted, truncated) | CI (fixture); `vm-corrupted` at full scale | `python -m sources.hc_incidents.checks.update_path vm-corrupted --extract ... --fda ... --cursor ... --work <dir>` |
| Validator mutation suite (35 defect kinds) | CI | `pytest tests/hc_incidents/test_hardening.py` |
| Raw side of the reconciliation, recounted at validation time | `validate.py` step 3 | `checks/rawcounts.py` (library) |
| Competency snapshot: every answer must equal `queries/expected.json` on the snapshot's extract | `validate.py` step 6 | refresh after review: `python -m sources.hc_incidents.checks.snapshot --run-dir <runs/ID> --extract <raw/ID>/extract` |

A skipped riot, FRINK-now or competency check **fails** validation unless it is named in
`HC_ALLOW_SKIP` (for example `HC_ALLOW_SKIP=frink_now` when FRINK is down); allowed skips are recorded in
`validation.json`.

`checks/runs.py` picks the latest run by run id or the `latest` link, so hand-made folders such as
`runs/devtest` (now moved to `hc_incidents/dev/`) are never taken for the newest run.

## What is in the graph

The design is described in `DECISIONS.md`, and `ontology.ttl` holds every class and property.

- `hci:Incident`: receipt, awareness and incident dates; incident type; hazard severity; region of occurrence;
  recall and batch flags. Coded problems hang directly off the incident (`hci:deviceProblem`,
  `hci:healthEffect`, `hci:investigationConclusion`, and so on).
- `hci:IncidentDevice`: one per (incident, device). It holds the trade name, the preferred-name code and the
  risk class recorded for that report.
- `hci:IncidentCompanyRole`: one per (incident, company). Roles are merged into one node, and `hci:manufacturer`
  is a shortcut property.
- `hci:ImdrfCode` (also `skos:Concept`): the Health Canada code table. IMDRF codes form a hierarchy
  (`skos:broader`), and retired codes point to their replacement. Codes that are missing from the table get
  stub concepts.
- `hci:PreferredNameCode` → `hci:ProductCodeLink` → FDA product code (`common.iri.ref_product_code`, `.../medical-device-kg/id/product-code/<code>`):
  each link carries a confidence, the evidence and `hci:linkStatus` (Accepted or Rejected). Only Accepted
  links have confidence ≥ 0.6. The graph never uses `owl:sameAs`.
- `out/<run>/category_year.csv`: one row per linked FDA product code × year, giving incidents, deaths,
  injuries, recall-linked reports and investigation-conclusion mix, with zero-filled years. Session 5 uses it.

Example SPARQL queries are in `queries/` (q01–q20). q17 crosses into FRINK, so the local validator skips it.

## Caveats for anyone querying it

- **Under-reporting and duplicates.** These are reports, not incidence rates. About 40k incidents look like
  near-duplicates, and they are kept as published (see `eda/EDA.md`).
- **The May 2025 regime break.** Monthly receipts drop about threefold from May 2025. That is a reporting change,
  not a safety signal. `category_year.csv` flags it (`regime_break`).
- **Coding systems changed.** IMDRF coding covers more than 90% of reports only from 2018. Earlier years use
  legacy codes, which are mapped where Health Canada gives a replacement.
- **Product-code links are inferred.** The method checks that the code suffix matches and that the names
  agree. The code's first two digits give an FDA review panel, which is checked against the FDA specialty.
  Codes in Health Canada's own letter range (Q–Z, ZZZ) are never linked. On a hand-check of 70 links, 70 were
  correct; `eval/review/hc_incidents.csv` holds a 150-item blind review sheet.
- **Missing data stays missing.** Blank severities, invalid dates and risk class 0 are left out of the graph
  rather than guessed; `transform_stats.json` counts them.
- **No narrative text, licence numbers or personal data** are in the extract we use or in the graph.
