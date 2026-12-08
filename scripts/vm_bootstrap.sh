#!/usr/bin/env bash
# Usage: scripts/vm_bootstrap.sh [--hub]
# Idempotent VM setup (spec §6): data folders, repo checkout, Python venv, Fuseki :3040 folders.
# Touches ONLY $DRKG_ROOT (/srv/medical-device-kg/work/device-research-kg).
set -euo pipefail
source "$(dirname "$0")/env.sh"
EXTRAS="dev"; [[ "${1:-}" == --hub ]] && EXTRAS="dev,hub"
umask 002
case "$DRKG_ROOT" in /srv/medical-device-kg/work/device-research-kg*|/tmp/*|"$HOME"/*) ;; *)
  echo "refusing: DRKG_ROOT=$DRKG_ROOT is outside the allowed tree" >&2; exit 2 ;; esac

mkdir -p "$DRKG_ROOT"/{logs,tmp} "$DRKG_FUSEKI_ROOT"/{databases,logs,base}
for key in open_payments hc_incidents device_cyber hub; do mkdir -p "$DRKG_ROOT/$key"/{raw,out,runs}; done

REPO_DIR="$DRKG_ROOT/repo"
if [[ ! -d "$REPO_DIR/.git" ]]; then
  git clone https://github.com/medical-device-design/device-research-kg.git "$REPO_DIR"
else
  git -C "$REPO_DIR" pull --ff-only || echo "WARN: $REPO_DIR not fast-forwarded (local changes?)"
fi

if [[ ! -x "$DRKG_ROOT/.venv/bin/python" ]]; then
  python3 -m venv "$DRKG_ROOT/.venv"
fi
"$DRKG_ROOT/.venv/bin/python" -m pip install -q --upgrade pip
"$DRKG_ROOT/.venv/bin/python" -m pip install -q -e "$REPO_DIR[$EXTRAS]"

[[ -x "$JENA_HOME/bin/riot" ]] || echo "WARN: riot not found under $JENA_HOME/bin"
[[ -f "$FUSEKI_HOME/fuseki-server.jar" ]] || echo "WARN: Fuseki jar not found under $FUSEKI_HOME"
FREE_GB=$(df -BG --output=avail /srv | tail -1 | tr -dc 0-9)
echo "free disk on /srv: ${FREE_GB} GB (rule: keep >= 100 GB)"
[[ "$FREE_GB" -ge 100 ]] || echo "WARN: less than 100 GB free"
echo "bootstrap ok: root=$DRKG_ROOT repo=$REPO_DIR venv=$DRKG_ROOT/.venv"
