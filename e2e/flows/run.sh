#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# e2e/flows/run.sh <BACKEND_IMAGE> <FRONTEND_IMAGE> <OUT_DIR> [flow names...]
#
# End-to-end browser flows against a throwaway PViz stack (e2e/flows/compose.e2e.yml): starts the stack, runs
# e2e/flows/flows.py in the Playwright tool image inside the edge proxy's network namespace, and removes the
# stack and its volumes afterwards, whatever happened. Screenshots of failed flows and the service logs go to
# OUT_DIR. The frontend image must be built with NEXT_PUBLIC_API_BASE_URL=http://localhost:8000:
#
#   docker build -t pviz-e2e/frontend --build-arg NEXT_PUBLIC_API_BASE_URL=http://localhost:8000 frontend
#
# Needs no network beyond pulling the service images once.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$1"; FRONTEND="$2"; OUT="$3"; shift 3
DOCKER=${DOCKER:-docker}
TOOL=pviz-tools/playwright:1.48.0
export MSYS_NO_PATHCONV=1
mkdir -p "$OUT"
OUT_ABS="$(cd "$OUT" && (pwd -W 2>/dev/null || pwd))"
HERE_ABS="$(cd "$here" && (pwd -W 2>/dev/null || pwd))"

"$DOCKER" image inspect "$TOOL" >/dev/null 2>&1 || \
  "$DOCKER" build -q -t "$TOOL" -f "$here/../visual/Dockerfile.playwright" "$here/../visual" >/dev/null

compose() { PVIZ_E2E_BACKEND="$BACKEND" PVIZ_E2E_FRONTEND="$FRONTEND" "$DOCKER" compose -f "$HERE_ABS/compose.e2e.yml" "$@"; }
cleanup() {
  compose logs --no-color > "$OUT/stack.log" 2>&1 || true
  compose down -v --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT

compose up -d --wait >/dev/null
# the API runs as appuser; the emails volume starts root-owned
compose exec -T -u 0 api sh -c 'chown appuser /tmp/pviz_emails' 2>/dev/null || true
EDGE="$(compose ps -q edge)"
EMAILS_VOL="pviz-e2e_emails"

status=0
"$DOCKER" run --rm --network "container:$EDGE" -v "$EMAILS_VOL:/emails:ro" -v "$HERE_ABS:/flows:ro" -v "$OUT_ABS:/out" \
  "$TOOL" python /flows/flows.py "$@" | tee "$OUT/flows.log" || status=$?
exit $status
