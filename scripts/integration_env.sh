# Shared settings for scripts/integration_*.sh (cross-dataset integration suite).
# The combined dataset lives in its OWN Fuseki (default localhost:3041, root $DRKG_ROOT/integration/fuseki),
# so the per-source :3040 datasets are never restarted or modified by the integration suite.
: "${DRKG_ROOT:=/srv/medical-device-kg/work/device-research-kg}"
: "${DRKG_INTEGRATION_ROOT:=$DRKG_ROOT/integration}"
: "${DRKG_INTEGRATION_PORT:=3041}"
: "${DRKG_HEAVY_LOCK:=$DRKG_ROOT/heavy.lock}"
: "${INTEGRATION_INPUTS:=hub}"   # hub = hub run + the source runs it was built from; latest = newest of each
DRKG_FUSEKI_ROOT="$DRKG_INTEGRATION_ROOT/fuseki"
DRKG_FUSEKI_PORT="$DRKG_INTEGRATION_PORT"
INTEGRATION_DATASET="integration_all"
export DRKG_ROOT DRKG_INTEGRATION_ROOT DRKG_INTEGRATION_PORT DRKG_HEAVY_LOCK INTEGRATION_INPUTS DRKG_FUSEKI_ROOT DRKG_FUSEKI_PORT INTEGRATION_DATASET
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
mkdir -p "$DRKG_FUSEKI_ROOT"
[[ -f "$DRKG_FUSEKI_ROOT/datasets.txt" ]] || echo "$INTEGRATION_DATASET" > "$DRKG_FUSEKI_ROOT/datasets.txt"
INTEGRATION_ENDPOINT="http://localhost:$DRKG_INTEGRATION_PORT/$INTEGRATION_DATASET/sparql"
export INTEGRATION_ENDPOINT
