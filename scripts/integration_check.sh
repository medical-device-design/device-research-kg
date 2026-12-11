#!/usr/bin/env bash
# Usage: scripts/integration_check.sh [--force-load] [--benchmark] [eval.integration.run options...]
# Cross-dataset integration suite, end to end, in one command (on the VM):
#   0. python -m eval.integration.hubbuild: when the deployed hub was built from other source runs than :3040
#      serves, build the hub code of this checkout over exactly the served runs into a private root (no load,
#      hub/latest untouched; reported as D.hub_deployed_current);
#   1. scripts/integration_load.sh: (re)load the served open_payments + hc_incidents + device_cyber +
#      crm_performance runs + that hub into the separate `integration_all` dataset on :$DRKG_INTEGRATION_PORT
#      (skipped when it already holds those runs; heavy work under flock $DRKG_HEAVY_LOCK);
#   2. python -m eval.integration.run: parts A (union, collisions, provenance), B (reference integrity on
#      FRINK / :3032 / :3031, product-code spelling), C (cross-dataset questions vs independent answers) and
#      the hub consistency check; writes eval/reports/integration.md + integration.json;
#   3. with --benchmark: refresh the cross-dataset rows of eval/questions.jsonl (gold = verified answers) and
#      re-run eval/run_benchmark.py over all questions (report: eval/reports/benchmark_cross_dataset.md).
# Exit status 1 when any check fails. Read-only on :3030/:3031/:3032 and FRINK; nothing is uploaded.
set -euo pipefail
source "$(dirname "$0")/integration_env.sh"
LOAD_ARGS=(); BENCH=0; ARGS=()
for a in "$@"; do
  case "$a" in
    --force-load) LOAD_ARGS=(--force) ;;
    --benchmark) BENCH=1 ;;
    *) ARGS+=("$a") ;;
  esac
done
cd "$DRKG_REPO"
HUBPY="$DRKG_ROOT/hub/venv/bin/python"; [[ -x "$HUBPY" ]] || HUBPY="$DRKG_PYTHON"
if [[ "$INTEGRATION_INPUTS" == served ]]; then
  HUB_PYTHON="$HUBPY" "$DRKG_PYTHON" -m eval.integration.hubbuild
fi
"$DRKG_REPO/scripts/integration_load.sh" "${LOAD_ARGS[@]}"
RC=0
"$DRKG_PYTHON" -m eval.integration.run --lock "$DRKG_HEAVY_LOCK" --work "$DRKG_INTEGRATION_ROOT/work" \
  --endpoint "$INTEGRATION_ENDPOINT" "${ARGS[@]}" || RC=$?
if [[ $BENCH -eq 1 ]]; then
  "$DRKG_PYTHON" -m eval.integration.benchmark_ext --work "$DRKG_INTEGRATION_ROOT/work" --endpoint "$INTEGRATION_ENDPOINT"
  # own report file: the hub's eval/reports/benchmark.md is left as the hub session wrote it
  "$HUBPY" eval/run_benchmark.py --skip-raw --web "" --out eval/reports/benchmark_cross_dataset.md || RC=1
fi
exit $RC
