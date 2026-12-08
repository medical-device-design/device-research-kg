#!/usr/bin/env bash
# Start the hub MCP server on the VM over stdio (Claude Desktop runs: ssh -T hofstra-vm <this script>).
set -euo pipefail
: "${DRKG_ROOT:=/srv/medical-device-kg/work/device-research-kg}"
CODE="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$CODE"
export HUB_DATA="${HUB_DATA:-$DRKG_ROOT/hub/latest}" PYTHONPATH="$CODE"
exec "${HUB_PYTHON:-$DRKG_ROOT/hub/venv/bin/python}" -m hub.mcp.server
