# tests/

Owner: Session 1 for `tests/common/`; each source session owns `tests/<key>/` (docs/PLAN.md §11).

- `pytest` runs everything offline. Mark network tests `@pytest.mark.network` and VM tests
  `@pytest.mark.vm`; they are skipped unless selected (`pytest -m network`).
- Fixtures go under `tests/fixtures/<key>/`: tiny, synthetic or scrubbed, never personal data.
  CI runs `riot --validate` on every `*.ttl` under `tests/fixtures/`, `sources/` and `hub/`.
- `tests/common/test_template_source.py` exercises the whole source contract with `sources/_template`.
