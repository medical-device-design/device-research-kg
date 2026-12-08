#!/usr/bin/env bash
#
# scraperkg_weekly.sh -- process the scraper's newest completed run(s) into a new graph release (completion-aware).
#
#   bash scripts/scraperkg_weekly.sh <scraperkg-config.json> [python-executable]
#
# Runs `mdkg-scraperkg update`, which (read-only towards the scraper):
#   * skips while a scraper run is in progress (scraper lock held, or an unfinished run folder modified < 6 h ago)
#   * with scraper_repo_dir configured, builds only when the newest logs/*.status reporting the topic
#     (all.status `<topic>=` line, or the older <topic>.status) says OK or PARTIAL; waits while logs/.pipeline.lock is held
#   * reads only runs whose manifest.json exists and whose files match the manifest (size + sha256)
#   * is a no-op when the same completed runs were already built
#   * validates the new release BEFORE it becomes rdf/current; a failed build never replaces the current graph
# Safe to schedule more often than weekly (e.g. hourly on Sundays). Suggested SEPARATE crontab line (not installed by us):
#   30 * * * 0  bash /path/to/KG-stuff/scripts/scraperkg_weekly.sh /path/to/scraperkg.json >> /path/to/scraperkg-weekly.log 2>&1
set -euo pipefail
cfg="${1:?scraperkg config}"
here="$(cd "$(dirname "$0")/.." && pwd)"
py="${2:-}"
if [[ -z "$py" ]]; then for c in "$here/.venv-scraperkg/bin/python" "$here/.venv/bin/python" python3; do command -v "$c" >/dev/null 2>&1 && { py="$c"; break; }; done; fi
export PYTHONPATH="$here/src${PYTHONPATH:+:$PYTHONPATH}" PYTHONDONTWRITEBYTECODE=1
echo "=== $(date '+%F %T') scraperkg update ($cfg)"
"$py" -m mdkg.scraperkg --config "$cfg" update
