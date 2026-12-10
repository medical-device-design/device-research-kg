#!/usr/bin/env bash
# Usage: scripts/run.sh <source-key> full|update [--no-load] [--kgctl]
#
# Spec §7: fetch (full, or delta from the stored cursor) -> EDA refresh -> transform -> validate
#          -> load into :3040 ONLY if validation passed -> commit cursor -> manifest.
# Layout:  $DRKG_ROOT/<key>/{raw,out,runs}/<run-id>/   (run-id = UTC YYYYMMDDTHHMMSSZ)
# Exit:    0 ok (or nothing new), 1 failure, 2 usage. Contract: sources/README.md
# --kgctl (or DRKG_KGCTL=1): after validate, run the PI's master-control gate on this run
#          (scripts/kgctl_check.sh <key> --run-id <run> --level L1). Off by default until the PI accepts our
#          namespaces; informational (recorded as step "kgctl"), never blocks the load. DRKG_KGCTL=strict blocks.
set -euo pipefail
source "$(dirname "$0")/env.sh"

usage() { echo "usage: $0 <source-key> full|update [--no-load] [--kgctl]" >&2; exit 2; }
[[ $# -ge 2 ]] || usage
KEY="$1"; MODE="$2"; shift 2
NO_LOAD="${DRKG_NO_LOAD:-0}"
KGCTL="${DRKG_KGCTL:-0}"
for a in "$@"; do case "$a" in --no-load) NO_LOAD=1 ;; --kgctl) [[ "$KGCTL" == strict ]] || KGCTL=1 ;; *) usage ;; esac; done
[[ "$KEY" =~ ^_?[a-z][a-z0-9_]{1,40}$ ]] || { echo "bad source key: $KEY" >&2; exit 2; }
[[ "$MODE" == full || "$MODE" == update ]] || usage
SRC="${DRKG_SOURCES_DIR:-$DRKG_REPO/sources}/$KEY"
for f in fetch.py transform.py validate.py; do
  [[ -f "$SRC/$f" ]] || { echo "missing $SRC/$f (see sources/README.md)" >&2; exit 2; }
done

SOURCE_DIR="$DRKG_ROOT/$KEY"
RUN_ID="$("$DRKG_PYTHON" -m common.manifest run-id)"
RUN_DIR="$SOURCE_DIR/runs/$RUN_ID"; RAW_DIR="$SOURCE_DIR/raw/$RUN_ID"; OUT_DIR="$SOURCE_DIR/out/$RUN_ID"
mkdir -p "$RUN_DIR" "$RAW_DIR" "$OUT_DIR"
LOG="$RUN_DIR/run.log"
exec > >(tee -a "$LOG") 2>&1

# one run per source at a time
exec 9>"$SOURCE_DIR/run.lock"
flock -n 9 || { echo "another $KEY run is in progress"; exit 1; }

PREV_RUN_ID=""
[[ -L "$SOURCE_DIR/latest" ]] && PREV_RUN_ID="$(basename "$(readlink "$SOURCE_DIR/latest")")"
ARGS=(--run-dir "$RUN_DIR" --mode "$MODE" --source-dir "$SOURCE_DIR" --raw-dir "$RAW_DIR" --out-dir "$OUT_DIR")
[[ -n "$PREV_RUN_ID" ]] && ARGS+=(--prev-run-id "$PREV_RUN_ID")

step() { "$DRKG_PYTHON" -m common.manifest step --run-dir "$RUN_DIR" --source "$KEY" --mode "$MODE" --name "$1" --status "$2" ${3:+"--note=$3"}; }
fail() { step "$1" failed "${2:-}"; echo "[$KEY $RUN_ID] FAILED at $1 ${2:-}"; exit 1; }

echo "[$KEY $RUN_ID] mode=$MODE prev=${PREV_RUN_ID:-none} git=$(git -C "$DRKG_REPO" rev-parse --short HEAD 2>/dev/null || echo n/a)"
cd "$DRKG_REPO"

set +e
"$DRKG_PYTHON" "$SRC/fetch.py" "${ARGS[@]}"; rc=$?
set -e
if [[ $rc -eq 3 ]]; then
  step fetch nothing_new; echo "[$KEY $RUN_ID] nothing new upstream; done"; exit 0
elif [[ $rc -ne 0 ]]; then fail fetch "exit $rc"; fi
step fetch ok

if [[ -f "$SRC/eda/run_eda.py" ]]; then
  if "$DRKG_PYTHON" "$SRC/eda/run_eda.py" "${ARGS[@]}"; then step eda ok; else step eda failed "non-fatal"; fi
fi

"$DRKG_PYTHON" "$SRC/transform.py" "${ARGS[@]}" || fail transform
step transform ok

set +e
"$DRKG_PYTHON" "$SRC/validate.py" "${ARGS[@]}"; rc=$?
set -e
[[ -f "$RUN_DIR/validation.json" ]] || fail validate "no validation.json written"
[[ $rc -eq 0 ]] || fail validate "validation did not pass (see $RUN_DIR/validation.json); not loaded"
step validate ok

if [[ "$KGCTL" == 1 || "$KGCTL" == strict ]]; then
  if "$DRKG_REPO/scripts/kgctl_check.sh" "$KEY" --run-id "$RUN_ID" --level L1 --no-report; then
    step kgctl ok "L1 reached (eval/reports/kgctl_$KEY.json)"
  elif [[ "$KGCTL" == strict ]]; then
    fail kgctl "kgctl gate below L1 (eval/reports/kgctl_$KEY.json)"
  else
    step kgctl failed "non-fatal: below L1 or kgctl error (eval/reports/kgctl_$KEY.json)"
  fi
fi

if [[ "$NO_LOAD" == 1 ]]; then
  step load skipped "no-load flag"
else
  # a report that used a drill-only override (top-level "drill_override", e.g. a faked upstream count) is never loaded
  "$DRKG_PYTHON" -c 'import json, sys; sys.exit(1 if json.load(open(sys.argv[1])).get("drill_override") else 0)' \
    "$RUN_DIR/validation.json" || fail load "validation.json carries a drill_override (drill only); not loaded"
  "$DRKG_PYTHON" -m common.fuseki load --name "$KEY" --nt-dir "$OUT_DIR" --run-id "$RUN_ID" || fail load
  step load ok
fi

"$DRKG_PYTHON" -m common.manifest commit-cursor --source-dir "$SOURCE_DIR" >/dev/null
ln -sfn "runs/$RUN_ID" "$SOURCE_DIR/latest.tmp" && mv -Tf "$SOURCE_DIR/latest.tmp" "$SOURCE_DIR/latest"
step done ok
echo "[$KEY $RUN_ID] OK -> $RUN_DIR"
