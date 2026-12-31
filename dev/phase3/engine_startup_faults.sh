#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase3/engine_startup_faults.sh - the analysis worker's engine guard.
#
# Runs the real entrypoint (python worker_analysis.py) from the backend image
# with --network none, once per case. A fault must exit 78 with an explicit
# message before the worker connects to Redis. A passing case must get past the
# engine check (the worker then fails only because Redis is unreachable offline).
#
# P3: backend/pviz_engine is the only analyzer. There is no engine selection: the
# former PVIZ_ANALYZER_ENGINE / PVIZ_SLICER_ENGINE / PVIZ_ENGINE_CHANGE_APPROVED
# settings are refused, and no fault falls back to another analyzer.
#
# usage: dev/phase3/engine_startup_faults.sh <out-dir> [image]
set -uo pipefail

OUT="${1:?usage: $0 <out-dir> [image]}"
IMAGE="${2:-pviz-local/backend:phase0}"
mkdir -p "$OUT"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
REF=/app/pviz_engine/tools

# Fault material, made from the image's own files.
cid=$(docker create "$IMAGE")
docker cp "$cid:$REF/goextract/goextract" "$WORK/goextract.tampered" >/dev/null
docker cp "$cid:$REF/goextract/main.go" "$WORK/main.go.changed" >/dev/null
docker rm "$cid" >/dev/null
printf 'x' >> "$WORK/goextract.tampered"          # artifact no longer matches its recorded digest
printf '\n// changed\n' >> "$WORK/main.go.changed" # source no longer matches the recorded build
mkdir -p "$WORK/shadow" && printf 'SHADOW = True\n' > "$WORK/shadow/core.py"
chmod -R a+rX "$WORK"

results="$OUT/engine-startup-faults.jsonl"
: > "$results"
fail=0
run_case() {   # name, expect (pass|fault), pattern expected in the log, extra docker args...
  local name="$1" expect="$2" pattern="$3"; shift 3
  local log="$OUT/$name.log" rc ok=false
  docker run --rm --network none "$@" "$IMAGE" timeout 120 python worker_analysis.py > "$log" 2>&1
  rc=$?
  if [ "$expect" = fault ]; then
    [ "$rc" -eq 78 ] && grep -q -- "$pattern" "$log" && ok=true
  else
    [ "$rc" -ne 78 ] && grep -q -- "$pattern" "$log" && ok=true
  fi
  $ok || fail=1
  local first; first=$(grep -m1 -E '^\[worker_analysis\]   - |analyzer: |FATAL' "$log" | tr -d '"\\' | cut -c1-220)
  printf '{"case":"%s","expect":"%s","rc":%s,"ok":%s,"detail":"%s"}\n' "$name" "$expect" "$rc" "$ok" "$first" | tee -a "$results"
}

run_case engine_ok              pass  'analyzer: pviz_engine@.*preflight OK'
# Helper-path overrides are removed for the run: the engine's own helpers are still used.
run_case helper_override_ignored pass 'analyzer: pviz_engine@.*preflight OK' -e PVIZ_GOEXTRACT_BIN=/bogus/goextract \
                                   -e PVIZ_JAVAPARSER_JAR=/bogus.jar
run_case removed_engine_legacy    fault 'PVIZ_ANALYZER_ENGINE is no longer supported' -e PVIZ_ANALYZER_ENGINE=legacy
run_case removed_engine_reference fault 'PVIZ_ANALYZER_ENGINE is no longer supported' -e PVIZ_ANALYZER_ENGINE=reference
run_case removed_slicer_setting   fault 'PVIZ_SLICER_ENGINE is no longer supported'   -e PVIZ_SLICER_ENGINE=legacy
run_case removed_change_approval  fault 'PVIZ_ENGINE_CHANGE_APPROVED is no longer supported' -e PVIZ_ENGINE_CHANGE_APPROVED=r1
run_case old_prism         fault 'ruby_prism_version'          -e PVIZ_ENGINE_GEM_HOME=/nonexistent
run_case no_go_src         fault 'go_stdlib_source'            --tmpfs /usr/local/go/src
run_case missing_helper    fault 'helper'                      --tmpfs "$REF/rustparser_cli/target/release"
run_case tampered_helper   fault 'helper_build_identity_fresh' -v "$WORK/goextract.tampered:$REF/goextract/goextract:ro"
run_case stale_helper      fault 'helper_build_identity_fresh' -v "$WORK/main.go.changed:$REF/goextract/main.go:ro"
run_case shadowed_module   fault 'engine_import'               -e PYTHONPATH=/shadow -v "$WORK/shadow:/shadow:ro"

echo "ENGINE_STARTUP_FAULTS=$([ $fail -eq 0 ] && echo PASS || echo FAIL)"
exit $fail
