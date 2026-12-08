#!/usr/bin/env bash
#
# local_kg.sh -- one workflow for the local PubMed medical-device knowledge graph (see LOCAL_KG_WORKFLOW.md).
#
#   bash scripts/local_kg.sh graphdb-up                         start local GraphDB 10.8.14 Free (docker), http://localhost:7200
#   bash scripts/local_kg.sh scraper <scraperkg-config.json>    Raham's scraper outputs -> validated release -> GraphDB
#   bash scripts/local_kg.sh bulk <mdkg-config.json> [N] [ESEARCH]
#                                                               NLM daily update files (N, default 1) + optional E-utilities top-up
#                                                               (NCBI_API_KEY used if set) -> link/CT.gov/PubTator -> RDF -> GraphDB
#   bash scripts/local_kg.sh fda <fda-ttl-dir> <rdf-dir>...     FDA/MAUDE subset referenced by the releases -> GraphDB
#   bash scripts/local_kg.sh load <rdf-dir>                     (re)load one release/export; each file replaces its named graph
#   bash scripts/local_kg.sh check [report.json]                requirement queries (metadata, entities, trials, FDA, MAUDE, no abstracts)
#   bash scripts/local_kg.sh query <file.rq>                    any SPARQL query, CSV output
#
# Environment: STORE (default graphdb:http://localhost:7200/mdkg-local; or oxigraph:/path for a server-less store),
#              PY (python with the project dependencies; default: .venv, then .venv-scraperkg, then python3), LOAD_CANDIDATES=1 to also load review-only candidate graphs,
#              NCBI_API_KEY (never printed; `mdkg ncbi-check` reports only set/not set and the rate limit NCBI grants).
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
py="${PY:-}"
if [[ -z "$py" ]]; then for c in "$here/.venv/bin/python" "$here/.venv-scraperkg/bin/python" python3; do command -v "$c" >/dev/null 2>&1 && { py="$c"; break; }; done; fi
store="${STORE:-graphdb:http://localhost:7200/mdkg-local}"
export PYTHONPATH="$here/src${PYTHONPATH:+:$PYTHONPATH}" PYTHONDONTWRITEBYTECODE=1
kg() { "$py" -m mdkg.localkg --store "$store" "$@"; }
cand=(); [[ "${LOAD_CANDIDATES:-0}" == 1 ]] && cand=(--candidates)
cmd="${1:-}"; shift || true
case "$cmd" in
  graphdb-up)
    "$py" -m mdkg.localkg graphdb-up --home "${GRAPHDB_HOME:-$here/../graphdb-home}" ;;
  scraper)
    cfg="${1:?scraperkg config}"
    # `update` honours Raham's logs/*.status + .pipeline.lock gate; a skipped update loads nothing new.
    res="$("$py" -m mdkg.scraperkg --config "$cfg" update)"; echo "$res"
    st="$(printf '%s' "$res" | "$py" -c 'import json,sys; print(json.load(sys.stdin).get("status"))')"
    [[ "$st" == skipped || "$st" == unchanged ]] && { echo "no new release ($st); GraphDB left as is (first load: local_kg.sh load $(dirname "$cfg")/<out>/rdf/current)"; exit 0; }
    "$py" -m mdkg.scraperkg --config "$cfg" validate > /dev/null && echo "release valid"
    out="$("$py" -c "from mdkg.scraperkg import config; print(config.load('$cfg').out)")"
    kg load "$out/rdf/current" ${cand[@]+"${cand[@]}"} ;;
  bulk)
    cfg="${1:?mdkg config}"; n="${2:-1}"; q="${3:-}"
    m=("$py" -m mdkg.cli --config "$cfg")
    "${m[@]}" ncbi-check
    "${m[@]}" update --max-files "$n"
    [[ -z "$q" ]] || "${m[@]}" fetch --esearch "$q" --retmax 500
    "${m[@]}" link
    "${m[@]}" ctgov
    "${m[@]}" pubtator --limit 5000
    out="$(dirname "$cfg")/bulk-rdf"; rm -rf "$out"
    "${m[@]}" export-rdf --out "$out"
    "${m[@]}" validate-rdf --rdf-dir "$out" | grep -q '"valid": true' || { echo "bulk RDF failed validation; not loaded" >&2; exit 1; }
    kg load "$out" ;;
  fda)
    ttl="${1:?FDA digest_ttl folder}"; shift
    kg load-fda --fda-ttl "$ttl" --subset-file "${FDA_SUBSET_FILE:-fda-subset.nt.gz}" "$@" ;;
  load)
    kg load "${1:?rdf dir (a release rdf/current or a bulk export)}" ${cand[@]+"${cand[@]}"} ;;
  check)
    kg requirements --out "${1:-requirements-report.json}" ;;
  query)
    kg query "${1:?query file}" ;;
  *)
    sed -n '2,21p' "$0"; exit 2 ;;
esac
