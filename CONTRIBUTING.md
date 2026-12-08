# Contributing

Everyone on the team (and our faculty advisor) has push access. `main` is protected: all changes go through a
pull request with green CI.

## Workflow
1. `git switch main && git pull`
2. Branch per task: `feat/<source-key>-<what>`, `fix/<what>`, `chore/<what>`, `docs/<what>`.
3. Commit small, focused changes. Message: imperative summary line (≤ 72 chars), blank line, why.
4. `ruff check . && pytest` locally (CI runs the same).
5. Push and open a PR into `main`; fill in the template (ladder steps covered, which of
   the advisor feedback items it addresses, how you tested it).
6. Another team member reviews; the coordinator (Prabhjot) merges. Squash or merge commits are both fine.

## Rules
- **Code only.** Never commit data, downloads, abstracts, `.nt/.ttl.gz` outputs, `.env`, keys or tokens.
  `.gitignore` blocks the common cases; check `git status` before committing.
- **No personal data** in code, fixtures or outputs (names/e-mails/phones/NPIs of individuals).
  Fixtures are tiny and synthetic or scrubbed.
- **IRIs are minted only through `common/iri.py`** (or `sources/<key>/iri.py` built on it).
- **Own your folders** (see docs/PLAN.md §11). Need a change in `common/`? Open a small separate PR.
- Commits are authored by the human who made them. No AI-tool attribution lines in commits or PRs.
- On the VM work only under `/srv/medical-device-kg/work/device-research-kg/`; JVM ≤ 4 GB per process;
  never touch other graphs' `/srv/*` trees or other people's files.

## Tests
```bash
pip install -e ".[dev]"
pytest                        # unit tests, no network
ruff check . && ruff format --check .
```
Tests that need the network or the VM are marked `@pytest.mark.network` / `@pytest.mark.vm` and are
skipped by default (`pytest -m network` to run them).

Remember: passing tests tell us the code does what we specified (formats, identifiers, counts reconcile,
links resolve). They do not tell us the source data is correct or that a link is semantically right —
that is what the human spot-checks (`eval/review/`) and competency queries are for.
