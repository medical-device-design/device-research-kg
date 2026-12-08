# Moving the pipeline from the Mac to the VM

Status (2026-10-25): prepared, **nothing transferred**, and the full pipeline has **not** been run on the VM. Every path on
the VM below is a placeholder until the open questions in §5 are answered.

## 1. What to copy

`bash KG-stuff/scripts/make_vm_bundle.sh <out-dir> [--with-support-data <mdkg-data>] [--with-fda-ttl <digest_ttl>]` builds
the archives below on the Mac. It writes archives only and transfers nothing. It refuses to run if it finds anything that
looks like an API key or a `.env` file. Run it with `--list` first to see the contents.

| Archive | Contents | Size | Needed? |
|---|---|---|---|
| `kg-stuff-code.tar.gz` | `KG-stuff/`: see the include list below | 2.2 MB (4.3 MB unpacked, 328 entries) | **Required** |
| `support-data.tar.gz` | `mdkg-data/fda/`: prebuilt FDA catalog (510(k)/PMA/HDE/De Novo records, product codes, brands, MAUDE devices/reports, IVD, CLIA) | 82 MB unpacked | **Required**, unless the VM rebuilds it from the FDA Turtle files (`fda-build` + `fda-extra`) |
| | `mdkg-data/ctgov/`: ClinicalTrials.gov cache (studies, interventions, conditions, references) | 24 MB unpacked | Optional. Without it, NCT links are still written but are not registry-verified until `ctgov-fetch` runs on the VM, which needs internet |
| `fda-ttl.tar.gz` | 9 FDA Turtle files from `KG-Pipelines/FDA_Parse_TPLC_Pipeline/output/digest_ttl`: `maude`, `product_classification`, `de_novo`, `hde`, `ivd_home_use_tests`, `clia_waived_analytes`, `k510`, `pma`, `pma_design_changes` | 430 MB unpacked | Optional. Needed for `maude-check`, for loading the FDA/MAUDE subset into a graph store (`local_kg.sh fda`), and for rebuilding the catalog. Skip it if the VM already has the FDA repository; then point `--fda-ttl` at that copy |

**Include list for `kg-stuff-code.tar.gz`:**

- **Code:** `src/` (`mdkg`, `mdkg.scraperkg`, legacy `pubmed_kg`) and `scripts/`.
- **Dependency files:** `pyproject.toml` and `requirements*.txt`.
- **Queries and vocabularies:** `queries/` (scraperkg, localkg, walkthrough), `resources/` (MeSH vocabularies, pmx ontology and
  shapes) and `integration/fda/` (FDA ontology).
- **Configuration templates:** `scraperkg.example.json`, `mdkg.example.json`, `config.example.json`,
  `pipeline*.json` and `manifest.example.json`.
- **Schema files:** `ontology.ttl`, `shapes.ttl`, `record.schema.json` and `schema-contract.json`.
- **Tests:** `tests/` plus the fixtures the tests need, `fixtures/` and `verification-example/`.
- **Docs and review:** all `*.md`, `docs/`, and `review/` (the human-review packages; they are harmless on the VM, but
  reviewers must not see the `*_HIDDEN_*` keys).
- **History:** `.git` (700 KB), so the VM copy keeps the commit history. The uncommitted work is in the working tree.

## 2. What not to copy

| Excluded | Why |
|---|---|
| `KG-stuff/.venv/` (269 MB) and any `.venv-*` | Mac (arm64, Python 3.14) binaries; recreate on the VM (§3) |
| `__pycache__/`, `*.pyc`, `.pytest_cache/`, `src/*.egg-info/`, `.DS_Store`, `._*` | Caches and generated metadata |
| `KG-stuff/reports/`, `KG-stuff/audit-2026-10-22/` | Mac evidence and outputs containing Mac paths. Keep them on the Mac as the record |
| `mdkg-data/index`, `rdf`, `tmp`, `state`, `pubtator`, `derived`, `eval`, `vocab` | Bulk-engine outputs from the Mac test slice (about 570 MB). The VM regenerates its own |
| `localkg-work/`, `known-positives-*`, `invitro-out`, `scraperkg-*`, `realtest/`, `scraper-stage/` | Mac builds, demos and configs with Mac-relative paths |
| `scraper-data-sample/` | Our emulated 7,032-record sample. Not Raham's data, and not needed on the VM |
| `graphdb-home/` | The Mac GraphDB database. The VM builds its own graph from the release files |
| `external-readonly/pubmed-scraper` | Raham's own checkout already exists on the VM |
| `.env`, any `NCBI_API_KEY` value, the NCBI contact email | Secrets and personal data. On the VM, set `export NCBI_API_KEY=...` in the shell or the VM's own environment; never put it in a file in the bundle |

There are no Mac paths in the code or the run scripts. Everything resolves relative to `KG-stuff/` or comes from command
arguments and configs, which the VM run script writes itself (§4). The Mac paths that remain are in Mac-specific docs and
in the excluded reports.

## 3. Recreate the Python environment on the VM

You need Python 3.10 or newer. On Ubuntu, `python3 -m venv` needs the `python3-venv` package; if it is missing and
there is no sudo, ask the admin or use a user-level Python such as `uv`.

```bash
cd <project dir>/KG-stuff
PINNED=1 bash scripts/setup_scraperkg_env.sh python3 .venv-scraperkg graph    # graph builder + local KG loader
# or, to also run the NLM bulk/E-utilities engine:
PINNED=1 bash scripts/setup_scraperkg_env.sh python3 .venv-scraperkg full
PYTHONPATH=src .venv-scraperkg/bin/python -m pytest -q -p no:cacheprovider      # 212 tests with `full`
```

`PINNED=1` installs the exact versions that passed on Python 3.10 (`requirements-scraperkg-tested.txt`; pyarrow 25.0.1,
because pyarrow 26 needs Python 3.11 or newer). This was checked on the Mac: a fresh Python 3.10.22 environment built this
way passed all 212 tests. The scripts find `.venv`, then `.venv-scraperkg`, then `python3`, or use `PY=...`.

If the VM has no PyPI access, download Linux wheels on the Mac (matching the VM's architecture and Python version) and
install from that folder:
`pip download --only-binary=:all: --platform manylinux2014_x86_64 --python-version 3.10 -r requirements-scraperkg-tested.txt pytest -d wheels/`,
then `pip install --no-index --find-links wheels/ ...`.

## 4. Run on the VM (after the questions in §5 are answered)

```bash
P=<project dir>                       # e.g. a folder in your home directory, outside Raham's checkout
R=<Raham's scraper checkout>          # the folder that contains data/raw/in_vitro and logs/
bash $P/KG-stuff/scripts/run_in_vitro_vm.sh --scraper-data $R/data --scraper-repo $R --out $P/in_vitro_kg \
     --fda-catalog $P/mdkg-data/fda --ctgov-dir $P/mdkg-data/ctgov --smoke-only        # 500-record test first
# then the same command without --smoke-only (add --fda-ttl <digest_ttl> for maude-check)
```

The script only reads Raham's folders and writes everything under `--out`. The same command was run on the Mac from an
unpacked copy of the bundle, in a separate folder; it finished with exit 0 and a valid smoke release. Graph store options on
the VM, depending on the answers in §5:

- GraphDB, via Docker (`local_kg.sh graphdb-up`) or an existing server (`STORE=graphdb:http://<host>:7200/<new repo>`);
- or no server at all: `STORE=oxigraph:$P/oxigraph`.

## 5. Still needed before transfer (not documented anywhere in the project)

**Confirmed by the user on 2026-10-25:**

- **VM:** Ubuntu 22.04, x86_64, Python 3.10.12, 790 GB free, SSH `admin@10.22.12.83`.
- **Raham's scraper:** `/srv/medical-device-kg/pubmed-scraper`. `data/raw/in_vitro` is 1.2 GB with three run folders, and
  `logs/all.status` reports `in_vitro=OK`.
- **Existing directories:** `/srv/medical-device-kg/repo/` and `/srv/medical-device-kg/pubmed-scraper/` exist and must not
  be overwritten. Stage the bundle in a new, uniquely named folder under `/srv/medical-device-kg`.

Still open: PyPI access from the VM, whether `python3-venv` is installed and whether there is sudo, whether Docker or
GraphDB is available, what `repo/` contains, and whether `KG-Pipelines` is on the VM. These are not needed for the
transfer, because the FDA Turtle files are in the bundle.

The original questions:

| Question | What the project already says |
|---|---|
| VM hostname/IP and how you reach it (SSH user, VPN) | Nothing. SSH from this session was denied earlier |
| OS, version and CPU architecture (x86_64 or arm64) | Unconfirmed hint only: Raham's commit `5200fed` ("Changed libraries to use the VM version") says "Ubuntu 22.04's built-in Python 3.10 works" and mentions working "without sudo" |
| Python version, whether `python3-venv` is installed, and whether you have sudo | Same hint (Python 3.10, maybe no sudo). Not verified |
| PyPI/internet access from the VM (pip, NCBI, ClinicalTrials.gov) | Raham's scraper reaches NCBI from the VM, so outbound HTTPS probably works. PyPI access is unverified |
| Project destination folder on the VM, and free disk there | Nothing (docs use `~/KG-stuff` and `~/in_vitro_kg` as examples only). Plan for about 1 GB (code + support data + output) plus the graph store; GraphDB needs more than 5% of its disk free |
| Raham's data path | Raham said `~/mdkg/pubmed-scraper/data/in_vitro`, but his scraper writes `data/raw/in_vitro/<run>/` and `logs/all.status`. Ask him for the exact absolute paths of `data/` and `logs/` |
| Read access to Raham's folders from your VM account | Unknown |
| Whether the FDA repository (`KG-Pipelines`) already exists on the VM, and where | Unknown. It decides whether `fda-ttl.tar.gz` is needed |
| Graph store on the VM: Docker available? An existing GraphDB? | Unknown. Never load into an existing production repository; use a new repository name |
| Whether an NCBI API key will be set on the VM (only for bulk/E-utilities top-ups) | It is optional and is never copied |

## 6. Upgrading the VM to pmx 2.0.0 / extractor 2.5 (code-only bundle)

See `MIGRATION_PMX_2.md` for what changed. Python dependencies are unchanged, so the existing VM environment
(`<first staging folder>/KG-stuff/.venv-scraperkg`) can run the new code. Use the new copy's `src` on `PYTHONPATH`, or pass
`--python` to the scripts.

1. Unpack the new code into its **own** staging folder; never over the first copy.
2. Run the read-only FDA identifier audit against the existing v1 build first.
3. Build v2 into a **new** output folder. It re-extracts from Raham's raw files, which are only read, so the v1 build stays
   as it is.
4. Validate, then load into a **new** GraphDB repository or replace the graphs.

## 7. Code update for the bmedesign FDA release and Fuseki (graph builder 0.4.0)

See `FDA_BMEDESIGN_PROFILE.md`. Again a code-only bundle in a new staging folder. The commands are in
`UPGRADE_FDA_BMEDESIGN_ON_VM.md` next to the bundle. Builds go into new catalog, output and TDB2 folders. The running
Fuseki server (port 3030, `/srv/medical-device-kg/out/pubmed-fuseki-v2/database`), `/srv/medical-device-kg/tdb2` and
`work/tdb-v006` are protected by the workflow and never written.

