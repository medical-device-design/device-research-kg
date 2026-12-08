# legacy/

The team's earlier prototype, kept for reference and history. Owner of the import: Session 1;
**Joshua Ishridas reviews**.

- `kg-stuff/` — `JoshuaIshridas/KG-stuff` imported with `git subtree add` (full history preserved:
  `git log -- legacy/kg-stuff`), plus one commit with the code that was changed or added on the VM copy
  (`/srv/medical-device-kg/pubmed-kg-legacy/pubmed-kg-transfer-v3-20261026T010720Z/KG-stuff`) after
  commit 5619559 and never committed. That commit leaves out data, `.venv`, caches, the vocabulary
  dumps under `resources/vocab/`, and the human-review folders under `review/`, which hold blind answer keys.
- Not linted or tested by CI (`ruff` excludes `legacy/`; `pytest` only collects `tests/`).
- To pull later upstream changes: `git subtree pull --prefix=legacy/kg-stuff https://github.com/JoshuaIshridas/KG-stuff.git main`.
