#!/usr/bin/env bash
# Usage: scripts/run_all.sh update|full [--no-load]
# Batch entry point (spec §6–7): runs every source that implements the contract, one after another,
# keeps going if one fails, then rebuilds the hub if hub/build.py exists. Exit 1 if any source failed.
# No cron yet — the schedule needs PI approval (quarterly + on-demand).
set -uo pipefail
source "$(dirname "$0")/env.sh"
MODE="${1:-update}"; shift || true
[[ "$MODE" == full || "$MODE" == update ]] || { echo "usage: $0 update|full [--no-load]" >&2; exit 2; }
declare -A RESULT; FAILED=0
for dir in "${DRKG_SOURCES_DIR:-$DRKG_REPO/sources}"/*/; do
  key="$(basename "$dir")"; [[ "$key" == _* ]] && continue
  [[ -f "$dir/fetch.py" && -f "$dir/transform.py" && -f "$dir/validate.py" ]] || continue
  echo "=== $key ($MODE) ==="
  if "$DRKG_REPO/scripts/run.sh" "$key" "$MODE" "$@"; then RESULT[$key]=ok; else RESULT[$key]=FAILED; FAILED=1; fi
done
if [[ -f "$DRKG_REPO/hub/build.py" ]]; then
  echo "=== hub ==="
  if (cd "$DRKG_REPO" && "$DRKG_PYTHON" hub/build.py --mode "$MODE"); then RESULT[hub]=ok; else RESULT[hub]=FAILED; FAILED=1; fi
fi
echo "=== summary ==="
for k in "${!RESULT[@]}"; do printf '%-16s %s\n' "$k" "${RESULT[$k]}"; done
exit $FAILED
