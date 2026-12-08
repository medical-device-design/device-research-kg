#!/usr/bin/env bash
# One-command local demo: environment check, small real-data build (sample folder next to KG-stuff, or synthetic fixtures),
# validation, statistics. Never downloads PubMed data; never writes into the scraper data or the FDA files.
#   bash scripts/run_in_vitro_demo.sh [python-executable] [--limit N] [--out FOLDER] [--scraper-data FOLDER]
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
py="${1:-}"
if [[ -z "$py" || "$py" == --* ]]; then
    for c in "$here/.venv/bin/python" "$here/.venv-scraperkg/bin/python" python3; do command -v "$c" >/dev/null 2>&1 && { py="$c"; break; }; done
else
    shift
fi
export PYTHONPATH="$here/src${PYTHONPATH:+:$PYTHONPATH}" PYTHONDONTWRITEBYTECODE=1
exec "$py" -m mdkg.scraperkg demo "$@"
