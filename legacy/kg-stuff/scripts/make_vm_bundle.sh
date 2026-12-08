#!/usr/bin/env bash
# Package the project for another machine (e.g. the VM). Writes archives locally; transfers nothing.
#
#   bash scripts/make_vm_bundle.sh OUT_DIR [--list] [--with-support-data MDKG_DATA_DIR] [--with-fda-ttl DIGEST_TTL_DIR]
#
#   kg-stuff-code.tar.gz   always: code, tests + fixtures, scripts, queries, resources, docs, config templates, .git
#                          (excludes virtual environments, caches, egg-info, generated reports and audit outputs)
#   support-data.tar.gz    --with-support-data: the prebuilt FDA catalog (mdkg-data/fda, required unless the VM builds it
#                          from the FDA Turtle files) and the ClinicalTrials.gov cache (mdkg-data/ctgov, optional)
#   fda-ttl.tar.gz         --with-fda-ttl: only the 9 FDA Turtle files the pipeline reads (MAUDE check, GraphDB FDA subset)
#   SHA256SUMS, MANIFEST.txt
# --list prints what would be packed (with sizes) and writes nothing. The script refuses to pack anything that looks like an
# API key or a .env file.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:?OUT_DIR}"; shift
list=0 support="" ttl=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --list) list=1; shift ;; --with-support-data) support="$2"; shift 2 ;; --with-fda-ttl) ttl="$2"; shift 2 ;;
        *) echo "unknown argument $1" >&2; exit 2 ;;
    esac
done
excludes=(--exclude='.venv' --exclude='.venv-*' --exclude='__pycache__' --exclude='*.pyc' --exclude='.pytest_cache'
          --exclude='*.egg-info' --exclude='.DS_Store' --exclude='._*' --exclude='.env' --exclude='.env.*'
          --exclude='KG-stuff/reports' --exclude='KG-stuff/audit-2026-10-22' --exclude='mdkg-data' --exclude='state')
fda_files=(maude.ttl product_classification.ttl de_novo.ttl hde.ttl ivd_home_use_tests.ttl clia_waived_analytes.ttl
           k510.ttl pma.ttl pma_design_changes.ttl)
parent="$(dirname "$here")"; name="$(basename "$here")"
# no macOS extended attributes / resource forks (GNU tar on Linux would warn about unknown LIBARCHIVE.xattr headers)
nometa=(); tar --no-xattrs --no-mac-metadata -cf /dev/null /dev/null 2>/dev/null && nometa=(--no-xattrs --no-mac-metadata)

# secrets: real-looking NCBI keys (36 hex chars) or KEY=value assignments in anything that would be packed
hits="$(cd "$parent" && grep -rIlE "(NCBI_API_KEY|api_key)[\"' ]*[=:][\"' ]*[0-9a-f]{30,}" "$name" \
        --exclude-dir=.venv --exclude-dir='.venv-*' --exclude-dir=reports --exclude-dir=audit-2026-10-22 --exclude-dir=.git || true)"
envs="$(find "$here" -name '.env' -o -name '.env.*' | grep -v '/.venv' || true)"
[[ -z "$hits$envs" ]] || { echo "refusing: possible secrets in: $hits $envs" >&2; exit 1; }

if (( list )); then
    echo "== kg-stuff-code.tar.gz"
    (cd "$parent" && COPYFILE_DISABLE=1 tar -cf - "${excludes[@]}" "$name" | tar -tvf - | awk '{s+=$5; n++} END {printf "   %d entries, %.1f MB uncompressed\n", n, s/1e6}')
    (cd "$parent" && COPYFILE_DISABLE=1 tar -cf - "${excludes[@]}" "$name" | tar -tf - | awk -F/ 'NF>1 && $2!="" {print "   " $1 "/" $2}' | sort -u)
    [[ -n "$support" ]] && { echo "== support-data.tar.gz"; du -sh "$support/fda" "$support/ctgov"; }
    [[ -n "$ttl" ]] && { echo "== fda-ttl.tar.gz"; (cd "$ttl" && du -ch "${fda_files[@]}" | tail -1); }
    exit 0
fi
mkdir -p "$out"
(cd "$parent" && COPYFILE_DISABLE=1 tar -czf "$out/kg-stuff-code.tar.gz" ${nometa[@]+"${nometa[@]}"} "${excludes[@]}" "$name")
[[ -n "$support" ]] && (cd "$support/.." && COPYFILE_DISABLE=1 tar -czf "$out/support-data.tar.gz" ${nometa[@]+"${nometa[@]}"} --exclude='._*' \
    "$(basename "$support")/fda" "$(basename "$support")/ctgov")
[[ -n "$ttl" ]] && (cd "$ttl" && COPYFILE_DISABLE=1 tar -czf "$out/fda-ttl.tar.gz" ${nometa[@]+"${nometa[@]}"} "${fda_files[@]}")
(cd "$out" && shasum -a 256 *.tar.gz > SHA256SUMS)
{
    echo "made: $(date -u +%Y-%m-%dT%H:%M:%SZ)  git: $(git -C "$here" rev-parse --short HEAD 2>/dev/null) (+ uncommitted working tree)"
    for f in "$out"/*.tar.gz; do echo "$(basename "$f")  $(du -h "$f" | cut -f1)  $(tar -tzf "$f" | wc -l | tr -d ' ') entries"; done
    echo "Unpack on the VM:  tar -xzf kg-stuff-code.tar.gz -C <project dir>   (creates <project dir>/KG-stuff)"
    echo "                   tar -xzf support-data.tar.gz  -C <project dir>   (creates <project dir>/mdkg-data/{fda,ctgov})"
    echo "                   mkdir -p <fda ttl dir> && tar -xzf fda-ttl.tar.gz -C <fda ttl dir>"
    echo "Verify:            shasum -a 256 -c SHA256SUMS   (or sha256sum -c SHA256SUMS)"
} > "$out/MANIFEST.txt"
cat "$out/MANIFEST.txt"
