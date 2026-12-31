#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Engine contract suite: N consecutive runs inside the backend image, offline (--network none).
# usage: tests/run_engine_tests.sh [BACKEND_IMAGE] [OUT_DIR] [RUNS] [pytest args...]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
BACKEND_IMAGE="${1:-pviz-p1/backend:1cece2c}"; OUT="${2:-$PWD/engine-out}"; RUNS="${3:-3}"; shift $(( $# > 3 ? 3 : $# )) || true
IMG="pviz-p1/backend-test:$(echo "$BACKEND_IMAGE" | tr '/:@' '___')"
docker build -q -t "$IMG" --build-arg BACKEND_IMAGE="$BACKEND_IMAGE" -f "$here/docker/Dockerfile.backend-test" "$here/docker" >/dev/null
mkdir -p "$OUT"; chmod 0777 "$OUT"; rc=0
# PVIZ_TEST_COVERAGE=1 (CI): a line-coverage report of /app for the run, /out/coverage.xml. Report only.
cov=(); if [ "${PVIZ_TEST_COVERAGE:-0}" = 1 ]; then cov=(--cov=/app --cov-report=xml:/out/coverage.xml --cov-report=); fi
# PVIZ_TEST_COVERAGE_CONTEXTS=1 (with the above): record which test executed each line, for the trace matrix
# (dev/trace/trace_matrix.py). About three times slower.
if [ "${PVIZ_TEST_COVERAGE:-0}" = 1 ] && [ "${PVIZ_TEST_COVERAGE_CONTEXTS:-0}" = 1 ]; then cov+=(--cov-context=test); fi
# PVIZ_TEST_WORKERS: parallel pytest-xdist workers (default auto: one per CPU, at most 12); 1 runs in one
# process. --dist loadscope keeps each test file on one worker, so a module fixture's analysis runs once.
W="${PVIZ_TEST_WORKERS:-auto}"
if [ "$W" = auto ]; then W="$(docker run --rm --entrypoint nproc "$IMG")"; [ "$W" -gt 12 ] && W=12; fi
# --timeout: a test that hangs (the slowest takes about 30 s) fails after 10 minutes instead of holding the
# run, and a CI runner, for hours.
par=(--timeout 600); if [ "$W" != 1 ]; then par+=(-n "$W" --dist loadscope); fi
for i in $(seq 1 "$RUNS"); do
  mkdir -p "$OUT/run$i"; chmod 0777 "$OUT/run$i"
  start=$(date +%s); rm -f "$OUT/run$i"/*.part.json   # parts of an interrupted earlier run
  docker run --rm --network none --name "pviz-engine-test-run$i" --env-file "$here/backend-test.envfile" \
    -e PYTHONDONTWRITEBYTECODE=1 -e PYTEST_ADDOPTS="-p no:cacheprovider" -e PVIZ_ENGINE_OUT=/out \
    -e PVIZ_ENGINE_GOLDEN_WRITE="${PVIZ_ENGINE_GOLDEN_WRITE:-0}" \
    -e COVERAGE_FILE=/out/.coverage -e COVERAGE_CORE=sysmon \
    -v "$here:/tests:ro" -v "$OUT/run$i:/out" -w /app --entrypoint python "$IMG" \
    -m pytest /tests/engine -o junit_family=xunit2 --junitxml=/out/engine-junit.xml -rA "${par[@]}" "${cov[@]}" "$@" > "$OUT/run$i/pytest.log" 2>&1 || rc=$?
  echo "run$i rc=$rc seconds=$(( $(date +%s) - start ))" | tee -a "$OUT/runs.txt"
  tail -1 "$OUT/run$i/pytest.log" | tee -a "$OUT/runs.txt"
done
exit "$rc"
