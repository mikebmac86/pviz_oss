#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Run the backend regression suite against isolated Postgres 16 / Valkey 8.1 / S3 (silo).
# usage: tests/run_backend_tests.sh [BACKEND_IMAGE] [OUT_DIR] [pytest args...]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
BACKEND_IMAGE="${1:-pviz-p1/backend:1cece2c}"; OUT="${2:-$PWD/test-out}"; shift $(( $# > 2 ? 2 : $# )) || true
mkdir -p "$OUT"; chmod 0777 "$OUT"
export PVIZ_TEST_IMAGE="pviz-p1/backend-test:$(echo "$BACKEND_IMAGE" | tr '/:@' '___')"
export PVIZ_TEST_OUT="$OUT"
docker build -q -t "$PVIZ_TEST_IMAGE" --build-arg BACKEND_IMAGE="$BACKEND_IMAGE" -f "$here/docker/Dockerfile.backend-test" "$here/docker" >/dev/null
dc() { docker compose -f "$here/compose.test.yml" "$@"; }
trap 'dc down -v --remove-orphans >/dev/null 2>&1 || true' EXIT
dc up -d --wait pg valkey s3
rc=0
# PVIZ_TEST_COVERAGE=1 (CI): a line-coverage report of /app for the run, /out/coverage.xml. Report only.
cov=(); if [ "${PVIZ_TEST_COVERAGE:-0}" = 1 ]; then cov=(--cov=/app --cov-report=xml:/out/coverage.xml --cov-report=); fi
# PVIZ_TEST_COVERAGE_CONTEXTS=1 (with the above): record which test executed each line, for the trace matrix
# (dev/trace/trace_matrix.py). About three times slower.
if [ "${PVIZ_TEST_COVERAGE:-0}" = 1 ] && [ "${PVIZ_TEST_COVERAGE_CONTEXTS:-0}" = 1 ]; then cov+=(--cov-context=test); fi
# PVIZ_TEST_WORKERS: parallel pytest-xdist workers (default auto: one per CPU, at most 12; 1 runs in one
# process). Each worker has its own database, Valkey database, bucket and scratch (backend/conftest.py).
# --dist loadscope keeps a test file on one worker (its replayed engine runs are reused within the file).
# --timeout: a hung test fails after 10 minutes instead of holding the run (the slowest takes about 22 s).
W="${PVIZ_TEST_WORKERS:-auto}"
if [ "$W" = auto ]; then W="$(docker run --rm --entrypoint nproc "$PVIZ_TEST_IMAGE")"; [ "$W" -gt 12 ] && W=12; fi
par=(--timeout 600); if [ "$W" != 1 ]; then par+=(-n "$W" --dist loadscope); fi
dc run --rm -e COVERAGE_FILE=/out/.coverage -e COVERAGE_CORE=sysmon runner /tests/backend -o junit_family=xunit2 --junitxml=/out/backend-junit.xml -rA "${par[@]}" "${cov[@]}" "$@" | tee "$OUT/backend-pytest.log" || rc=$?
exit "$rc"
