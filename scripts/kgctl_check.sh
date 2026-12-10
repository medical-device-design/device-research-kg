#!/usr/bin/env bash
# Usage: scripts/kgctl_check.sh <source-key>|all [--level L1|L2] [--mode auto|full|sample] [--run-id ID]
#                               [--seed N] [--target N] [--conform] [--no-report]
#
# Runs the PI's master-control gate (bmedesign-kg `kgctl check <graph> --path <folder>`) on the latest
# validated output of our graphs and writes eval/reports/kgctl_<key>.json and eval/reports/kgctl.md.
#   --level    gate to judge against: L1 (lakeFS develop) or L2 (main; default). kgctl always runs both.
#   --mode     full = the whole validated output; sample = seeded record-consistent sample (>= --target
#              triples, every class and predicate represented); auto (default) = full when the output has at
#              most KGCTL_FULL_MAX_TRIPLES triples (kgctl loads everything into rdflib, ~4 KB RAM per triple).
#   --run-id   check this run instead of the latest validated one (used by scripts/run.sh --kgctl).
#   --conform  also run `kgctl conform` (the family's mandatory last build step) on the checked folder and
#              check its output; written as eval/reports/kgctl_<key>.conformed.json.
# Never edits /srv/medical-device-kg/master/: kgctl runs from a temporary copy with the provisional registry
# entries in scripts/kgctl_registry_provisional.yaml. Heavy steps take $DRKG_ROOT/heavy.lock.
# Exit: 0 every checked graph reached --level, 1 a graph is below it (or kgctl failed), 2 usage.
# Details: docs/CONFORMANCE.md
set -euo pipefail
source "$(dirname "$0")/env.sh"

usage() { sed -n '2,3p' "$0" >&2; exit 2; }
[[ $# -ge 1 ]] || usage
TARGET_KEY="$1"; shift
LEVEL=L2; MODE=auto; RUN_ID=""; SEED=20261208; TARGET=250000; CONFORM=0; REPORT=1
while [[ $# -gt 0 ]]; do
  case "$1" in
    --level) LEVEL="${2:-}"; shift 2 ;;
    --mode) MODE="${2:-}"; shift 2 ;;
    --run-id) RUN_ID="${2:-}"; shift 2 ;;
    --seed) SEED="${2:-}"; shift 2 ;;
    --target) TARGET="${2:-}"; shift 2 ;;
    --conform) CONFORM=1; shift ;;
    --no-report) REPORT=0; shift ;;
    *) usage ;;
  esac
done
[[ "$LEVEL" == L1 || "$LEVEL" == L2 ]] || usage
[[ "$MODE" == auto || "$MODE" == full || "$MODE" == sample ]] || usage
[[ "$SEED" =~ ^[0-9]+$ && "$TARGET" =~ ^[0-9]+$ ]] || usage
if [[ "$TARGET_KEY" == all ]]; then KEYS=(open_payments hc_incidents device_cyber crm_performance hub)
else KEYS=("$TARGET_KEY"); fi
[[ -z "$RUN_ID" || ${#KEYS[@]} -eq 1 ]] || { echo "--run-id needs a single source key" >&2; exit 2; }

: "${KGCTL_MASTER:=/srv/medical-device-kg/master/bmedesign-kg}"
: "${KGCTL_VENV:=$DRKG_ROOT/kgctl-venv}"
: "${KGCTL_WORK:=$DRKG_ROOT/tmp/kgctl-gate}"
: "${KGCTL_FULL_MAX_TRIPLES:=3000000}"  # hub 2.3M triples: 6.8 GB peak, 15 min
: "${KGCTL_MEM_LIMIT_GB:=11}"
: "${KGCTL_LOCK:=$DRKG_ROOT/heavy.lock}"
: "${KGCTL_REPORTS:=$DRKG_REPO/eval/reports}"
HELPER="$DRKG_REPO/scripts/kgctl_check.py"
FRAGMENT="$DRKG_REPO/scripts/kgctl_registry_provisional.yaml"
TRIAGE="$KGCTL_REPORTS/kgctl_triage.json"
[[ -f "$KGCTL_MASTER/kgctl" ]] || { echo "master control not found: $KGCTL_MASTER/kgctl" >&2; exit 1; }

# 1. dedicated venv from the master's requirements.txt (system Python lacks rdflib/pyyaml; never pip into it).
#    KGCTL_PYTHON overrides it (tests use a stand-in kgctl).
if [[ -n "${KGCTL_PYTHON:-}" ]]; then
  PY="$KGCTL_PYTHON"
else
  if [[ ! -x "$KGCTL_VENV/bin/python" ]] || ! "$KGCTL_VENV/bin/python" -c 'import rdflib, pyshacl, yaml' 2>/dev/null; then
    echo "[kgctl] building venv $KGCTL_VENV"
    python3 -m venv "$KGCTL_VENV"
    "$KGCTL_VENV/bin/pip" install -q --upgrade pip
    "$KGCTL_VENV/bin/pip" install -q -r "$KGCTL_MASTER/requirements.txt"
    "$KGCTL_VENV/bin/pip" freeze > "$KGCTL_VENV/requirements.lock"
  fi
  PY="$KGCTL_VENV/bin/python"
fi

# 2. temporary master copy with the provisional registry entries (the master checkout is only read)
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
MASTER_COPY="$KGCTL_WORK/master"
mkdir -p "$KGCTL_WORK/raw" "$KGCTL_REPORTS"
"$PY" "$HELPER" master --src "$KGCTL_MASTER" --dest "$MASTER_COPY" --fragment "$FRAGMENT" > "$KGCTL_WORK/master.json"

limited() {  # heavy, memory-capped, niced; records peak RSS and wall time (GNU time/prlimit when present)
  local timef="$1"; shift
  local cmd=("$@")
  [[ -x /usr/bin/time ]] && cmd=(/usr/bin/time -v -o "$timef" "${cmd[@]}")
  command -v prlimit >/dev/null && cmd=(prlimit --as=$((KGCTL_MEM_LIMIT_GB * 1024 * 1024 * 1024)) "${cmd[@]}")
  flock "$KGCTL_LOCK" nice -n 10 "${cmd[@]}"
}

run_check() {  # key label folder rawdir -> writes report json; returns kgctl's exit code
  local key="$1" label="$2" folder="$3" raw="$4" sn rc run_folder
  sn="$("$PY" -c "import sys; sys.path.insert(0, '$DRKG_REPO/scripts'); import kgctl_check as k; print(k.SHORTNAMES['$key'])")"
  mkdir -p "$raw"
  echo "[kgctl] $key ($label): kgctl check $sn --path $folder"
  set +e
  (cd "$MASTER_COPY" && limited "$raw/time.txt" "$PY" kgctl check "$sn" --path "$folder" \
      --reason "device-research-kg gate test ($label, provisional registry)") > "$raw/stdout.txt" 2> "$raw/stderr.txt"
  rc=$?
  set -e
  run_folder="$(sed -n 's/^run folder: //p' "$raw/stdout.txt" | tail -1)"
  if [[ -z "$run_folder" || ! -f "$run_folder/manifest.json" ]]; then
    echo "[kgctl] $key: kgctl produced no run folder (exit $rc); see $raw/stderr.txt" >&2; tail -5 "$raw/stderr.txt" >&2
    return 1
  fi
  cp "$run_folder"/{manifest.json,findings.jsonl,summary.md} "$raw/"
  cp "$run_folder"/suggested_mappings.*.tsv "$raw/" 2>/dev/null || true
  echo "$rc" > "$raw/exit_code"
  return 0
}

meta_json() {  # key label mode folder raw info.json -> meta.json
  "$PY" - "$@" <<'PY'
import json, re, sys
from pathlib import Path
key, label, mode, folder, raw, info, level, seed = sys.argv[1:9]
raw = Path(raw); info = json.loads(Path(info).read_text())
t = (raw / "time.txt").read_text() if (raw / "time.txt").exists() else ""
g = lambda rx: (re.search(rx, t) or [None, None])[1]
el = g(r"Elapsed \(wall clock\) time.*: ([0-9:.]+)")
secs = None
if el:
    parts = [float(x) for x in el.split(":")]
    secs = round(sum(v * 60 ** i for i, v in enumerate(reversed(parts))), 1)
rss = g(r"Maximum resident set size \(kbytes\): (\d+)")
meta = {"variant": label, "mode": mode, "run_id": info["run_id"], "out_dir": info["out_dir"], "selected_by": info["selected_by"],
        "checked_folder": folder, "level_requested": level, "exit_code": int((raw / "exit_code").read_text()),
        "seconds": secs, "peak_rss_mb": round(int(rss) / 1024) if rss else None, "raw_outputs": str(raw),
        "triples": info.get("triples")}
sm = Path(folder) / "sample_manifest.json"
if mode == "sample" and sm.exists():
    s = json.loads(sm.read_text())
    meta["sample"] = {k: s[k] for k in ("seed", "rate", "target_triples", "triples_in", "triples_out", "records_by_hash",
                                         "records_topup_only", "classes_missing", "predicates_missing")}
    meta["sample"]["classes"] = len(s["classes"]); meta["sample"]["predicates"] = len(s["predicates"])
cr = Path(folder) / "conform_report.json"
if cr.exists():
    meta["conform_report"] = json.loads(cr.read_text())
print(json.dumps(meta, indent=1))
PY
}

FAILED=0
for KEY in "${KEYS[@]}"; do
  RAW="$KGCTL_WORK/raw/$KEY/$STAMP"
  mkdir -p "$RAW"
  if [[ -n "$RUN_ID" ]]; then DISC=(--run-id "$RUN_ID"); else DISC=(); fi
  if ! "$PY" "$HELPER" stage "$KEY" --root "$DRKG_ROOT" --dest "$KGCTL_WORK/release/$KEY/full" "${DISC[@]}" > "$RAW/info.json"; then
    echo "[kgctl] $KEY: no validated run found; skipped" >&2; FAILED=1; continue
  fi
  TRIPLES="$("$PY" "$HELPER" count "$KEY" --info "$RAW/info.json")"
  M="$MODE"
  if [[ "$M" == auto ]]; then
    if [[ "$TRIPLES" -le "$KGCTL_FULL_MAX_TRIPLES" ]]; then M=full; else M=sample; fi
  fi
  FOLDER="$KGCTL_WORK/release/$KEY/full"
  if [[ "$M" == sample ]]; then
    FOLDER="$KGCTL_WORK/release/$KEY/sample-$SEED"
    SN_BASE="$("$PY" -c "import json; print('https://bmedesign.org/' + json.load(open('$RAW/info.json'))['shortname'] + '/')")"
    echo "[kgctl] $KEY: sampling $TRIPLES triples -> >= $TARGET (seed $SEED)"
    flock "$KGCTL_LOCK" nice -n 10 "$PY" "$HELPER" sample --src "$KGCTL_WORK/release/$KEY/full" --dest "$FOLDER" \
      --base "$SN_BASE" --target "$TARGET" --seed "$SEED" > "$RAW/sample.json"
  fi
  if run_check "$KEY" as-built "$FOLDER" "$RAW/as-built"; then
    meta_json "$KEY" as-built "$M" "$FOLDER" "$RAW/as-built" "$RAW/info.json" "$LEVEL" "$SEED" > "$RAW/as-built/meta.json"
    "$PY" "$HELPER" parse "$KEY" --run-folder "$RAW/as-built" --checks "$MASTER_COPY/conformance/checks.yaml" \
      --meta "$RAW/as-built/meta.json" --triage "$TRIAGE" --out "$KGCTL_REPORTS/kgctl_$KEY.json" --level "$LEVEL" || FAILED=1
    SUGG="$KGCTL_REPORTS/kgctl_suggested_mappings"  # kgctl's suggested SSSOM rows (IRIs only, no data)
    mkdir -p "$SUGG"
    # Drop this graph's previous suggestions first: a graph that no longer gets any must not keep stale rows.
    rm -f "$SUGG/suggested_mappings.$("$PY" -c "import json; print(json.load(open('$RAW/info.json'))['shortname'])").sssom.tsv"
    cp "$RAW/as-built"/suggested_mappings.*.tsv "$SUGG/" 2>/dev/null || true
  else
    FAILED=1; continue
  fi
  if [[ "$CONFORM" == 1 ]]; then
    CF="$KGCTL_WORK/conformed/$KEY"; rm -rf "$CF" "$CF.work"; mkdir -p "$CF"
    SN="$("$PY" -c "import json; print(json.load(open('$RAW/info.json'))['shortname'])")"
    echo "[kgctl] $KEY: kgctl conform $SN"
    if (cd "$MASTER_COPY" && limited "$RAW/conform_time.txt" "$PY" kgctl conform "$SN" --path "$FOLDER" --out "$CF" --work "$CF.work") \
        > "$RAW/conform_stdout.txt" 2> "$RAW/conform_stderr.txt"; then
      cp "$FOLDER/sample_manifest.json" "$CF/" 2>/dev/null || true
      if [[ "$KEY" == hc_incidents ]]; then  # local only; conform's void.ttl claims CC0
        printf '%s\n' "LOCAL CHECK OUTPUT ONLY. kgctl conform rewrote void.ttl to state CC0, which is wrong for" \
          "Health Canada data. Never upload this folder (lakeFS, FRINK or anywhere else)." > "$CF/DO_NOT_UPLOAD.txt"
      fi
      if run_check "$KEY" conformed "$CF" "$RAW/conformed"; then
        meta_json "$KEY" conformed "$M" "$CF" "$RAW/conformed" "$RAW/info.json" "$LEVEL" "$SEED" > "$RAW/conformed/meta.json"
        "$PY" "$HELPER" parse "$KEY" --run-folder "$RAW/conformed" --checks "$MASTER_COPY/conformance/checks.yaml" \
          --meta "$RAW/conformed/meta.json" --triage "$TRIAGE" --out "$KGCTL_REPORTS/kgctl_$KEY.conformed.json" --level "$LEVEL" || true
      fi
    else
      echo "[kgctl] $KEY: kgctl conform failed; see $RAW/conform_stderr.txt" >&2; tail -3 "$RAW/conform_stderr.txt" >&2
    fi
    rm -rf "$CF.work"
  fi
  "$PY" -c "import json,sys; r=json.load(open('$KGCTL_REPORTS/kgctl_$KEY.json')); print(f\"[kgctl] $KEY: measured {r['measured_level']}, gate $LEVEL {r['per_level']['$LEVEL']['result']}\"); sys.exit(0 if r['per_level']['$LEVEL']['result']=='pass' else 1)" || FAILED=1
done

if [[ "$REPORT" == 1 ]]; then
  "$PY" "$HELPER" report --reports "$KGCTL_REPORTS" --out "$KGCTL_REPORTS/kgctl.md"
  echo "[kgctl] wrote $KGCTL_REPORTS/kgctl.md (raw outputs: $KGCTL_WORK/raw)"
fi
exit "$FAILED"
