# Shared environment for scripts/*.sh. Override any variable before calling.
: "${DRKG_ROOT:=/srv/medical-device-kg/work/device-research-kg}"
: "${DRKG_FUSEKI_ROOT:=$DRKG_ROOT/fuseki}"
: "${DRKG_FUSEKI_PORT:=3040}"
: "${DRKG_JVM_ARGS:=-Xmx4g}"
: "${JENA_HOME:=/srv/medical-device-kg/tools/apache-jena-5.2.0}"
: "${FUSEKI_HOME:=/srv/medical-device-kg/tools/apache-jena-fuseki-5.2.0}"
DRKG_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -x "$DRKG_ROOT/.venv/bin/python" ]]; then
  : "${DRKG_PYTHON:=$DRKG_ROOT/.venv/bin/python}"
elif [[ -x "$DRKG_REPO/.venv/bin/python" ]]; then
  : "${DRKG_PYTHON:=$DRKG_REPO/.venv/bin/python}"
else
  : "${DRKG_PYTHON:=python3}"
fi
[[ -d "$JENA_HOME/bin" ]] && PATH="$JENA_HOME/bin:$PATH"
DRKG_DATASETS_DEFAULT="open_payments hc_incidents device_cyber hub"
export DRKG_ROOT DRKG_FUSEKI_ROOT DRKG_FUSEKI_PORT DRKG_JVM_ARGS JENA_HOME FUSEKI_HOME DRKG_REPO DRKG_PYTHON PATH
export PYTHONPATH="$DRKG_REPO${PYTHONPATH:+:$PYTHONPATH}"
