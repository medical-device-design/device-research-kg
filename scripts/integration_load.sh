#!/usr/bin/env bash
# Usage: scripts/integration_load.sh [--force] [start|stop|status]
# Load the tested snapshot - by default the source runs :3040 serves (open_payments, hc_incidents,
# device_cyber, crm_performance) plus a hub built from exactly those runs (the deployed hub, or the suite's own
# build when the deployed one is stale; see eval/integration/inputs.py) - with the exact files each per-source
# :3040 load used, into ONE separate TDB2 dataset `integration_all`, served read-only by its own
# Fuseki on localhost:$DRKG_INTEGRATION_PORT (3041). The :3040 datasets are not touched.
# Skips the load when the database already holds exactly these run ids (use --force to rebuild).
# The bulk load runs under `flock $DRKG_HEAVY_LOCK` (shared with other sessions' heavy jobs).
set -euo pipefail
source "$(dirname "$0")/integration_env.sh"
FUSEKI="$DRKG_REPO/scripts/fuseki_3040.sh"   # generic: honours DRKG_FUSEKI_ROOT / DRKG_FUSEKI_PORT
case "${1:-}" in
  start|stop|status|restart) exec "$FUSEKI" "$1" ;;
esac
FORCE=0; [[ "${1:-}" == "--force" ]] && FORCE=1

DB="$DRKG_FUSEKI_ROOT/databases"; mkdir -p "$DB" "$DRKG_INTEGRATION_ROOT/runs"
INPUTS_JSON="$(mktemp)"; trap 'rm -f "$INPUTS_JSON"' EXIT
"$DRKG_PYTHON" -m eval.integration.inputs > "$INPUTS_JSON" || { cat "$INPUTS_JSON"; echo "inputs not all validated" >&2; exit 1; }
SIG="$("$DRKG_PYTHON" -c 'import json,sys;d=json.load(open(sys.argv[1]));print("+".join(k+"="+v["run_id"] for k,v in d.items()))' "$INPUTS_JSON")"
CUR=""; [[ -f "$DB/$INTEGRATION_DATASET.signature" ]] && CUR="$(cat "$DB/$INTEGRATION_DATASET.signature")"
if [[ $FORCE -eq 0 && "$SIG" == "$CUR" && -e "$DB/$INTEGRATION_DATASET" ]]; then
  echo "integration_all already holds $SIG (use --force to reload)"
  "$FUSEKI" start >/dev/null; exit 0
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"; RUN="$DRKG_INTEGRATION_ROOT/runs/load-$STAMP"; mkdir -p "$RUN"
cp "$INPUTS_JSON" "$RUN/inputs.json"
mapfile -t FILES < <("$DRKG_PYTHON" -c 'import json,sys;d=json.load(open(sys.argv[1]));[print(f) for v in d.values() for f in v["files"]]' "$INPUTS_JSON")
NEW="$DB/$INTEGRATION_DATASET.$STAMP"
echo "loading ${#FILES[@]} files ($SIG) into $NEW (waiting for $DRKG_HEAVY_LOCK)"
T0=$(date +%s)
flock "$DRKG_HEAVY_LOCK" env JVM_ARGS="$DRKG_JVM_ARGS" "$JENA_HOME/bin/tdb2.tdbloader" --loc "$NEW" "${FILES[@]}" \
  > "$RUN/tdbloader.log" 2>&1
T1=$(date +%s)
ln -sfn "$(basename "$NEW")" "$DB/$INTEGRATION_DATASET.swap" && mv -T "$DB/$INTEGRATION_DATASET.swap" "$DB/$INTEGRATION_DATASET"
echo "$SIG" > "$DB/$INTEGRATION_DATASET.signature"
"$FUSEKI" restart
# keep the new database and the previous one; drop older ones (GNU head)
ls -d "$DB/$INTEGRATION_DATASET".2* 2>/dev/null | sort | head -n -2 | xargs -r rm -rf
N=$(curl -fsS "$INTEGRATION_ENDPOINT" --data-urlencode 'query=SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o }' -H 'Accept: text/csv' | tail -1 | tr -d '\r')
printf '{"signature": "%s", "loc": "%s", "load_seconds": %d, "union_triples": %s, "endpoint": "%s"}\n' \
  "$SIG" "$NEW" "$((T1 - T0))" "$N" "$INTEGRATION_ENDPOINT" | tee "$RUN/load.json"
ln -sfn "$RUN" "$DRKG_INTEGRATION_ROOT/runs/latest-load"
