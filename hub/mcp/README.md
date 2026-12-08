# Hub MCP server (`hub/mcp/`) — Door 2: ask in plain English

An MCP server (Python `mcp` SDK, stdio) that lets Claude Desktop (or any MCP client) answer questions
from the hub: it resolves names, picks a verified query, runs read-only SPARQL and cites its sources.

| Tool | What it does |
|---|---|
| `find_entity(text, type?)` | the search box (FTS5, typo-tolerant): product codes, devices, companies, papers, 510(k)/PMA numbers, studies (by name or NCT), CVEs, CWEs, CISA advisories, IMDRF codes, teaching hospitals |
| `category_summary(product_code)` | the category page as JSON (precomputed table; < 0.1 s) |
| `list_templates(audience?)` | 42 verified SPARQL templates incl. Open Payments and cyber (research / troubleshooting / design / student) |
| `run_verified_query(template_id, params)` | runs a template with validated parameters; returns rows + the exact SPARQL |
| `run_sparql(query, endpoint)` | free SPARQL, read-only: rejects INSERT/DELETE/LOAD/CLEAR/DROP/CREATE/ADD/MOVE/COPY (via `common/sparql.py`), SELECT/ASK only, LIMIT capped at 1000, 60 s timeout, endpoints limited to `frink`, `legacy`, `local:<hub|hc_incidents|open_payments|device_cyber>` |
| `describe_schema(source?)` | classes/properties with labels (FDA, papers, hub, each new source's ontology) |

The server's instructions tell the model to state the caveats (reports ≠ failure rates, candidate paper
links are unverified, empty ≠ 0, 2026 partial).

## Setup for Claude Desktop (recommended: run it on the VM over SSH)
Needs: your Mac can `ssh hofstra-vm` without a password prompt (key in `~/.ssh/config`, key loaded in the
agent or without a passphrase). Nothing to install locally.

1. Claude Desktop → Settings → Developer → Edit Config (opens
   `~/Library/Application Support/Claude/claude_desktop_config.json`), add:

```json
{
  "mcpServers": {
    "medical-device-hub": {
      "command": "ssh",
      "args": ["-T", "-o", "BatchMode=yes", "-o", "ControlPath=none", "hofstra-vm",
               "/srv/medical-device-kg/work/device-research-kg/hub/code/hub/mcp/run_on_vm.sh"]
    }
  }
}
```

   `ControlPath=none` matters: the `hofstra-vm` entry in `~/.ssh/config` uses `ControlMaster auto`, and an
   MCP stdio session sent through a shared SSH connection hangs at start-up (tested 2026-12-08).
   (After the hub PRs are merged and `repo/` is pulled on the VM, the script also exists at
   `/srv/medical-device-kg/work/device-research-kg/repo/hub/mcp/run_on_vm.sh`.)
2. Quit and reopen Claude Desktop. The hammer/tools icon should list `medical-device-hub` with 6 tools.
3. Ask, e.g.: *"What are the most common failure modes of dental implants, and were any recalled for it?"*,
   *"Which insulin pump categories had Class I recalls since 2020 and why?"*, *"Find 510(k)s I could use as
   predicates for digital pathology software"*, *"How was CVE-2019-10964 fixed?"*.

Check it from a terminal first (should print one JSON line with `"serverInfo":{"name":"medical-device-hub"`):

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"check","version":"0"}}}' | ssh -T -o ControlPath=none hofstra-vm /srv/medical-device-kg/work/device-research-kg/hub/code/hub/mcp/run_on_vm.sh
```

Tested end to end from a Mac with the `mcp` Python client over this exact SSH command: start-up ~3 s,
then `find_entity` 0.4 s, `category_summary` 0.02 s, `run_verified_query` 0.07 s, `describe_schema`
0.02 s; `run_sparql("DELETE WHERE {...}")` is refused. Rows returned by the tools have e-mail addresses
removed (FDA recall text contains contact addresses).

## Alternative: run it on the laptop with tunnels
```bash
ssh -N -L 3040:localhost:3040 -L 3031:localhost:3031 hofstra-vm      # SPARQL endpoints
scp -r hofstra-vm:/srv/medical-device-kg/work/device-research-kg/hub/latest/{hub.sqlite,category_year.json,ontology.ttl} ~/hub-data/
pip install -e ".[hub]" "pydantic==2.10.6"
```
and in the Claude Desktop config use `"command": "/path/to/repo/.venv/bin/python", "args": ["-m", "hub.mcp.server"]`,
`"env": {"HUB_DATA": "/Users/<you>/hub-data", "PYTHONPATH": "/path/to/repo"}`. FRINK is public, so FDA
queries work without a tunnel.

`mcp==1.6.0` needs `pydantic<2.11` (newer pydantic removed an internal it imports).

## Without an LLM
Everything the tools return is also on the web app (`/api/search`, `/api/code/<CODE>`, `/sparql/<template>`),
and the benchmark (`eval/run_benchmark.py`) exercises the same functions. An in-app "ask" box needs an API
key (none provided yet); `eval/run_benchmark.py --llm` is the prepared harness for measuring LLM accuracy.
