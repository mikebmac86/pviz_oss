#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Run the S0 schema suite (tests/s0) against an isolated PostgreSQL 16.
# usage: tests/run_s0_tests.sh BACKEND_IMAGE OUT_DIR [pytest args...]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
BACKEND_IMAGE="$1"; OUT="$2"; shift 2
mkdir -p "$OUT"; chmod 0777 "$OUT"
export PVIZ_TEST_IMAGE="pviz-p1/backend-test:$(echo "$BACKEND_IMAGE" | tr '/:@' '___')"
export PVIZ_TEST_OUT="$OUT"
docker build -q -t "$PVIZ_TEST_IMAGE" --build-arg BACKEND_IMAGE="$BACKEND_IMAGE" -f "$here/docker/Dockerfile.backend-test" "$here/docker" >/dev/null
dc() { docker compose -f "$here/compose.s0.yml" "$@"; }
trap 'dc down -v --remove-orphans >/dev/null 2>&1 || true' EXIT
dc up -d --wait pg
rc=0
dc run --rm runner /tests/s0 -c /tests/s0/pytest.ini -o junit_family=xunit2 --junitxml=/out/s0-junit.xml -rA "$@" \
  | tee "$OUT/s0-pytest.log" || rc=$?
dc exec -T pg pg_dump -U pviz -d s0_evidence --schema-only --no-owner --no-privileges > "$OUT/s0_schema.sql" 2>/dev/null || true
exit "$rc"
