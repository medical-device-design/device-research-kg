#!/usr/bin/env bash
# Usage: hub/web/serve.sh start|stop|restart|status
# Serves the hub web app on VM localhost:8090 (laptop: ssh -L 8090:localhost:8090 hofstra-vm,
# then open http://localhost:8090). Reads $DRKG_ROOT/hub/latest; restart after a new build.
set -euo pipefail
: "${DRKG_ROOT:=/srv/medical-device-kg/work/device-research-kg}"
HUB="$DRKG_ROOT/hub"; CODE="$(cd "$(dirname "$0")/../.." && pwd)"
PY="${HUB_PYTHON:-$HUB/venv/bin/python}"; PORT="${HUB_PORT:-8090}"
PIDF="$HUB/web.pid"; LOG="$HUB/web.log"
running() { [[ -f "$PIDF" ]] && kill -0 "$(cat "$PIDF")" 2>/dev/null; }
start() {
  if running; then echo "already running (pid $(cat "$PIDF"))"; return; fi
  cd "$CODE"
  HUB_DATA="$HUB/latest" PYTHONPATH="$CODE" nohup "$PY" -m uvicorn --factory hub.web.app:create_app \
    --host 127.0.0.1 --port "$PORT" --workers 2 >> "$LOG" 2>&1 &
  echo $! > "$PIDF"; sleep 3
  curl -fsS "http://127.0.0.1:$PORT/healthz" && echo " started pid $(cat "$PIDF") on 127.0.0.1:$PORT"
}
stop() {  # wait for the old server to exit, or the restart races it for the port
  if running; then
    kill "$(cat "$PIDF")"
    for _ in $(seq 1 30); do running || break; sleep 0.5; done
  fi
  rm -f "$PIDF"; echo stopped
}
case "${1:-status}" in
  start) start ;; stop) stop ;; restart) stop; start ;;
  status) if running; then echo "running pid $(cat "$PIDF")"; else echo "not running"; fi ;;
  *) echo "usage: $0 start|stop|restart|status" >&2; exit 2 ;;
esac
