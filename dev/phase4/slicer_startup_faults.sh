#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase4/slicer_startup_faults.sh - the slice worker's slicer guard.
#
# Runs the real entrypoint (python worker_slice.py) from the backend image with
# --network none, once per case. A fault must exit 78 with an explicit message
# before the worker connects to Redis; a passing case must get past the slicer
# check (the worker then fails only because Redis is unreachable offline).
#
# P3: backend/pviz_engine/slicer is the only slicer; the removed engine-selection
# settings are refused and no fault falls back to another slicer.
#
# usage: dev/phase4/slicer_startup_faults.sh <out-dir> [image]
set -uo pipefail

OUT="${1:?usage: $0 <out-dir> [image]}"
IMAGE="${2:-pviz-local/backend:phase0}"
mkdir -p "$OUT"
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK:?}"' EXIT
REF=/app/pviz_engine/slicer

# A slicer CLI whose command table lacks one public slice id's command.
cid=$(docker create "$IMAGE")
docker cp "$cid:$REF/pviz_slice.py" "$WORK/pviz_slice.py" >/dev/null
docker rm "$cid" >/dev/null
printf '\nCOMMAND_HANDLERS.pop("node-summary", None)\n' >> "$WORK/pviz_slice.py"
mkdir -p "$WORK/empty"
chmod -R a+rX "$WORK"

results="$OUT/slicer-startup-faults.jsonl"
: > "$results"
fail=0
run_case() {   # name, expect (pass|fault), pattern, extra docker args...
  local name="$1" expect="$2" pattern="$3"; shift 3
  local log="$OUT/$name.log" rc ok=false
  docker run --rm --network none "$@" "$IMAGE" timeout 60 python worker_slice.py > "$log" 2>&1
  rc=$?
  if [ "$expect" = fault ]; then
    [ "$rc" -eq 78 ] && grep -q -- "$pattern" "$log" && ok=true
  else
    [ "$rc" -ne 78 ] && grep -q -- "$pattern" "$log" && ok=true
  fi
  $ok || fail=1
  local first; first=$(grep -m1 -E '^\[worker_slice\]   - |slicer: |FATAL' "$log" | tr -d '"\\' | cut -c1-220)
  printf '{"case":"%s","expect":"%s","rc":%s,"ok":%s,"detail":"%s"}\n' "$name" "$expect" "$rc" "$ok" "$first" | tee -a "$results"
}

run_case slicer_ok                pass  'slicer: pviz_engine@.*29 public slice ids available'
run_case removed_slicer_legacy    fault 'PVIZ_SLICER_ENGINE is no longer supported'   -e PVIZ_SLICER_ENGINE=legacy
run_case removed_slicer_reference fault 'PVIZ_SLICER_ENGINE is no longer supported'   -e 'PVIZ_SLICER_ENGINE= Reference '
run_case removed_analyzer_setting fault 'PVIZ_ANALYZER_ENGINE is no longer supported' -e PVIZ_ANALYZER_ENGINE=reference
run_case missing_command          fault 'public_slice_commands' -v "$WORK/pviz_slice.py:$REF/pviz_slice.py:ro"
run_case missing_slicer           fault 'slicer_files'          -v "$WORK/empty:$REF:ro"

echo "SLICER_STARTUP_FAULTS=$([ $fail -eq 0 ] && echo PASS || echo FAIL)"
exit $fail
