#!/usr/bin/env bash
# Create a Python virtual environment for the pipeline on any Linux/macOS machine (e.g. the VM).
#   bash scripts/setup_scraperkg_env.sh [python-executable] [venv-folder] [graph|full]
# Defaults: python3, KG-stuff/.venv-scraperkg, graph.
#   graph  only the graph builder (mdkg.scraperkg) + local KG loader (mdkg.localkg): lxml pyarrow pyoxigraph pyshacl rdflib
#   full   also the bulk NLM/E-utilities engine (mdkg ingest/update/fetch/...): + duckdb requests jsonschema
# Both install pytest so the test suite can be run on the new machine. PINNED=1 uses the exact versions that passed the tests
# on Python 3.10 (requirements-scraperkg-tested.txt). Needs Python 3.10+ and access to PyPI (or a local wheel mirror).
# No API keys or configs are written; NCBI_API_KEY is read from the environment at run time only.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
py="${1:-python3}"; venv="${2:-$here/.venv-scraperkg}"; mode="${3:-graph}"
[[ "$mode" == graph || "$mode" == full ]] || { echo "mode must be graph or full" >&2; exit 2; }
"$py" -c 'import sys; assert sys.version_info >= (3, 10), "Python 3.10+ required, found " + sys.version.split()[0]'
"$py" -m venv "$venv"
"$venv/bin/python" -m pip install --upgrade pip >/dev/null
req="$here/requirements-scraperkg.txt"; [[ "${PINNED:-0}" == 1 ]] && req="$here/requirements-scraperkg-tested.txt"
"$venv/bin/python" -m pip install -r "$req" "pytest>=8"
[[ "$mode" == full ]] && "$venv/bin/python" -m pip install "duckdb>=1.1" "requests>=2.32" "jsonschema>=4.23"
"$venv/bin/python" -m pip freeze > "$venv/installed-versions.txt"
echo "Environment ready ($mode): $venv   (versions: $venv/installed-versions.txt)"
echo "Check: cd $here && PYTHONPATH=src $venv/bin/python -m pytest -q -p no:cacheprovider tests/test_scraperkg.py tests/test_localkg.py"
echo "Next:  bash $here/scripts/run_in_vitro_demo.sh $venv/bin/python"
