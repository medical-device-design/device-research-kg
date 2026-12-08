#!/usr/bin/env bash
# One-command build of the real in_vitro dataset (e.g. on the VM). Nothing is written outside OUT_DIR and FDA_CATALOG_DIR.
#
#   bash scripts/run_in_vitro_vm.sh --scraper-data /home/<you>/mdkg/pubmed-scraper/data --out /data/in_vitro_kg \
#        --fda-catalog /data/fda-catalog [--fda-ttl /path/to/digest_ttl] [--scraper-repo /home/<you>/mdkg/pubmed-scraper] \
#        [--ctgov-dir /path/to/mdkg-data/ctgov] [--python python3.10] [--workers 4] [--smoke-only]
#        [--fda-profile bmedesign-2026-10 --fda-manifest /path/load_list.txt [--fda-sample event_or_udi_SAMPLE.ttl ...]]
#   bmedesign: the FDA catalog is built from the manifest's files (complete datasets); MAUDE only from --fda-sample files, which
#   are recorded as SAMPLES (never totals). Use a NEW --fda-catalog folder per profile.
#
# Steps: write config -> doctor -> inspect (read-only) -> (fda-build/fda-extra if the catalog is missing and --fda-ttl given)
#        -> smoke build of 500 records in a SEPARATE folder -> validate -> full build -> validate -> stats -> graphdb-check
# Exit codes: 0 ok, 1 a step failed (see the printed step), 2 bad arguments.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
data="" out="" catalog="" ttl="" repo="" ctgov="" py="" workers=4 smoke_only=0 profile="" manifest="" samples=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --scraper-data) data="$2"; shift 2 ;; --out) out="$2"; shift 2 ;; --fda-catalog) catalog="$2"; shift 2 ;;
        --fda-ttl) ttl="$2"; shift 2 ;; --scraper-repo) repo="$2"; shift 2 ;; --ctgov-dir) ctgov="$2"; shift 2 ;; --python) py="$2"; shift 2 ;;
        --workers) workers="$2"; shift 2 ;; --smoke-only) smoke_only=1; shift ;;
        --fda-profile) profile="$2"; shift 2 ;; --fda-manifest) manifest="$2"; shift 2 ;; --fda-sample) samples+=("$2"); shift 2 ;;
        -h|--help) sed -n '2,15p' "$0"; exit 0 ;; *) echo "unknown argument $1" >&2; exit 2 ;;
    esac
done
[[ -n "$data" && -n "$out" && -n "$catalog" ]] || { sed -n '2,15p' "$0"; exit 2; }
if [[ -z "$py" ]]; then for c in "$here/.venv-scraperkg/bin/python" "$here/.venv/bin/python" python3; do command -v "$c" >/dev/null 2>&1 && { py="$c"; break; }; done; fi
export PYTHONPATH="$here/src${PYTHONPATH:+:$PYTHONPATH}" PYTHONDONTWRITEBYTECODE=1
mkdir -p "$out"
write_cfg() {  # $1 = config path, $2 = out_dir
    "$py" - "$1" "$2" ${samples[@]+"${samples[@]}"} <<PY
import json, sys
cfg = dict(scraper_data_dir="$data", out_dir=sys.argv[2], fda_catalog_dir="$catalog", topic="in_vitro", workers=int("$workers"),
           reserve_free_gib=5, max_out_gib=20)
if "$ttl": cfg["fda_ttl_dir"] = "$ttl"
if "$repo": cfg["scraper_repo_dir"] = "$repo"
if "$ctgov": cfg["ctgov_dir"] = "$ctgov"
if "$profile": cfg["fda_profile"] = "$profile"
if "$manifest": cfg["fda_manifest"] = "$manifest"
if sys.argv[3:]: cfg["fda_sample_files"] = sys.argv[3:]
open(sys.argv[1], "w").write(json.dumps(cfg, indent=2) + "\n")
PY
}
cfg="$out/scraperkg.json"; smoke_cfg="$out/smoke/scraperkg.json"; mkdir -p "$out/smoke"
write_cfg "$cfg" "$out/graph"; write_cfg "$smoke_cfg" "$out/smoke/graph"
run() { echo; echo "=== $*"; "$py" -m mdkg.scraperkg "$@" || { echo "FAILED: $*"; exit 1; }; }
echo; echo "=== doctor"; "$py" -m mdkg.scraperkg --config "$cfg" doctor || echo "(doctor reported problems; continuing: a missing FDA catalog is built next, other problems stop the later steps)"
run --config "$cfg" inspect
if [[ ! -f "$catalog/catalog.json" ]]; then
    [[ -n "$ttl" || -n "$manifest" ]] || { echo "FDA catalog missing at $catalog and neither --fda-ttl nor --fda-manifest given"; exit 1; }
    run --config "$cfg" fda-build
fi
[[ -f "$catalog/extra/extra.json" || ( -z "$ttl" && -z "$manifest" ) ]] || run --config "$cfg" fda-extra
run --config "$smoke_cfg" build --limit 500
run --config "$smoke_cfg" validate
(( smoke_only )) && { echo "smoke test finished: $out/smoke"; exit 0; }
run --config "$cfg" build
run --config "$cfg" validate
run --config "$cfg" stats
run --config "$cfg" graphdb-check
[[ -n "$ttl" || -n "$manifest" ]] && run --config "$cfg" maude-check
echo; echo "Finished. Graph: $out/graph/rdf/current   Tables: $out/graph/tables   Config: $cfg"
echo "Weekly: bash $here/scripts/scraperkg_weekly.sh $cfg   (calls 'update'; builds only after the scraper reports OK/PARTIAL)"
