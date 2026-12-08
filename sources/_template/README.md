# `_template` — copy me

A complete, offline example of the source contract in `../README.md`: `fetch.py` (cursor + nothing-new
exit), `transform.py` (IRIs via `common.iri`, typed literals + guards via `common.rdfio`, provenance),
`validate.py` (riot, SHACL, vocabulary, identifiers, reconciliation, guard queries -> `validation.json`).

Start a source: `cp -r sources/_template sources/<key>` and replace the fixture logic.
`run_all.sh` skips folders starting with `_`. Tested by `tests/common/test_template_source.py`.
