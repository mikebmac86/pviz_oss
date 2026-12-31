#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase6b/release_candidate.sh - release-candidate regression (gate G4), in-image suites.
#
# Runs the accepted Phase 2-5 in-image suites and the Phase 6B suites on ONE backend image
# (the release candidate), against the dev stack, which must already run that same image
# in every backend container (checked first). Writes one log per suite and a summary
# (suite, rc, final result line) under OUT.
#
# P3 (single engine): the dual-engine suites (financial-legacy/-reference, engine and slicer
# selection, the legacy/reference matrix, legacy_unchanged, engine pairing, contract checks
# against pre-Phase-5 copies) were removed with the legacy engine. Their single-engine
# assertions now run in the regression suites invoked below: tests/run_engine_tests.sh
# (engine contract + tests/engine/test_single_engine_runtime.py), tests/run_backend_tests.sh
# (incl. test_p3_worker_paths.py: worker artifacts, side files, START_HERE, scratch cleanup,
# refunds, slice storage and the versioned slice cache, all 25 slices) and tests/edge.
#
# Not covered here (run separately): the MCP acceptance runs and the local deploy /
# rollback rehearsal.
#
# usage: dev/phase6b/release_candidate.sh RC_IMAGE OUT_DIR
set -uo pipefail
IMG=${1:?usage: $0 RC_IMAGE OUT_DIR}
O=${2:?usage: $0 RC_IMAGE OUT_DIR}
case "$O" in /workspace/validation/phase6b/*) ;; *) echo "OUT must be under /workspace/validation/phase6b/" >&2; exit 2 ;; esac
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$REPO"
export PVIZ_TEST_IMAGE=$IMG
R="bash dev/phase6b/run_in_image.sh"
STACK="bash dev/local-stack.sh"
mkdir -p "$O"
SUMMARY=$O/summary.txt
: > "$SUMMARY"

want=$(docker image inspect -f '{{.Id}}' "$IMG")
for c in backend-api backend-worker backend-slice-worker backend-llm-worker backend-llm-export-worker; do
  got=$(docker inspect -f '{{.Image}}' "pviz-local-$c-1")
  [ "$got" = "$want" ] || { echo "dev stack $c does not run $IMG" | tee -a "$SUMMARY"; exit 1; }
done
echo "image $IMG $want" | tee -a "$SUMMARY"

run() {  # name command...
  local n=$1; shift
  local t0=$SECONDS
  "$@" > "$O/$n.log" 2>&1
  local rc=$?
  printf '%-34s rc=%-3s %4ss  %s\n' "$n" "$rc" "$((SECONDS - t0))" \
    "$(grep -E '^[A-Z0-9_]+=(PASS|FAIL)' "$O/$n.log" | tail -1)" | tee -a "$SUMMARY"
}

# The dev stack's own analysis worker must not race the suites that create jobs.
$STACK stop backend-worker > /dev/null 2>&1

# ---- Phase 2B (billing integrity on the real stack) ----
run financial $R internal "$O/financial" -- python /devtools/phase2b/financial_integrity.py --out /out

# ---- P1-P3 regression suites (isolated services of their own; see tests/README.md) ----
run engine-suite bash tests/run_engine_tests.sh "$IMG" "$O/engine-suite" 3 -q
run backend-suite bash tests/run_backend_tests.sh "$IMG" "$O/backend-suite" -q
run edge-suite bash tests/edge/run_edge_tests.sh "$IMG" "$O/edge-suite"

# ---- Phase 6B suites that need the stack's worker stopped ----
run rel-recovery $R internal "$O/rel-recovery" PVIZ_RUNNING_SWEEP_GRACE_SECONDS=5 PVIZ_RECONCILE_GRACE_SECONDS=5 -- python /devtools/phase6b/rel_recovery.py --out /out

$STACK up --no-build --no-deps --wait backend-worker > /dev/null 2>&1; echo "worker-restart rc=$?" | tee -a "$SUMMARY"

run queue-isolation $R none "$O/queue-isolation" -- python /devtools/phase2/queue_isolation.py
run grammar-faults bash dev/phase2/grammar_startup_faults.sh "$O/startup/grammar-faults" "$IMG"
run engine-faults bash dev/phase3/engine_startup_faults.sh "$O/startup/engine-faults" "$IMG"
run slicer-faults bash dev/phase4/slicer_startup_faults.sh "$O/startup/slicer-faults" "$IMG"
mkdir -p "$O/slice-params/head-src" && git show 2c5fb43:backend/schemas/slices.py > "$O/slice-params/head-src/slices.py"
run slice-params $R none "$O/slice-params" -- python /devtools/phase5/slice_params.py --old-schemas /out/head-src/slices.py --out /out
run backend-fixes $R none "$O/backend-fixes" -- python /devtools/phase5/backend_fixes.py
run exclusion-probe $R none "$O/exclusions" -- python /devtools/phase4/exclusion_probe.py /out --expect /devtools/phase4/exclusion_probe.expected.json

# ---- Phase 6B suites ----
run redaction-unit $R none "$O/redaction" -- python /devtools/phase6b/redaction_unit.py --out /out
run ruby-extract-check $R none "$O/ruby-extract" -- python /devtools/phase6b/ruby_extract_check.py --out /out
run internal-api-auth $R internal "$O/internal-api-auth" -- python /devtools/phase6b/internal_api_auth.py --out /out
run health-checks $R internal "$O/health" -- python /devtools/phase6b/health_checks.py --out /out
run mcp-token-scope-off $R internal "$O/mcp-token-scope" -- python /devtools/phase6b/mcp_token_scope.py --mode off --out /out
run mcp-token-scope-on $R internal "$O/mcp-token-scope" PVIZ_MCP_TOKEN_SCOPE_ENFORCED=1 -- python /devtools/phase6b/mcp_token_scope.py --mode on --out /out
run rate-limit-identity $R internal "$O/rate-limit-identity" -- python /devtools/phase6b/rate_limit_identity.py --out /out
run size-cap $R internal "$O/size-cap" -- python /devtools/phase6b/size_cap.py --out /out
run job-idempotency $R internal "$O/job-idempotency" -- python /devtools/phase6b/job_idempotency.py --out /out
echo "done" | tee -a "$SUMMARY"
