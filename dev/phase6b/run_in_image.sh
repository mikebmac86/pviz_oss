#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase6b/run_in_image.sh - run a dev script inside the backend image (Phase 6B).
#
# The container gets the backend-api container's environment (literal dummy
# values from the dev compose file) through a private env file that is deleted
# on exit, and these read-only mounts: dev/ at /devtools, the Phase 0 fixtures
# at /fixtures, the Phase 0 baseline run that Phase 1 used at /p0, Phase 1 at /phase1 (its slicer runs also at /p1), Phase 2B
# evidence at /p2b, Phase 3 evidence at /p3, Phase 4 at /p4, Phase 5 at /p5
# and Phase 5 closure at /p5c (all frozen). OUT (under phase6b/) is mounted
# read-write at /out.
# PVIZ_TEST_IMAGE selects the image (default pviz-local/backend:phase6b).
#
# usage: dev/phase6b/run_in_image.sh internal|none OUT_DIR [KEY=VALUE ...] -- python /devtools/... args
set -euo pipefail

NET="${1:?usage: $0 internal|none OUT_DIR [KEY=VALUE ...] -- cmd...}"
OUT="${2:?usage: $0 internal|none OUT_DIR [KEY=VALUE ...] -- cmd...}"
shift 2
case "$NET" in
  internal) NET=pviz-local_pviz-internal ;;
  none) ;;
  *) echo "network must be internal or none" >&2; exit 2 ;;
esac
case "$OUT" in
  /workspace/validation/phase6b/*) ;;
  *) echo "OUT must be under /workspace/validation/phase6b/" >&2; exit 2 ;;
esac
EXTRA_ENV=()
while [ $# -gt 0 ] && [ "$1" != "--" ]; do EXTRA_ENV+=(-e "$1"); shift; done
[ "${1:-}" = "--" ] && shift
[ $# -gt 0 ] || { echo "missing command" >&2; exit 2; }

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
IMAGE="${PVIZ_TEST_IMAGE:-pviz-local/backend:phase6b}"
SCRATCH="$(mktemp -d)"
chmod 700 "$SCRATCH"
trap 'rm -rf -- "${SCRATCH:?}"' EXIT
ENVF="$SCRATCH/backend.env"
( umask 077; docker inspect pviz-local-backend-api-1 --format '{{range .Config.Env}}{{println .}}{{end}}' \
    | grep -v '^$' > "$ENVF" )
mkdir -p "$OUT"

docker run --rm --network "$NET" --env-file "$ENVF" "${EXTRA_ENV[@]}" \
  -v "$REPO/dev:/devtools:ro" \
  -v /workspace/validation/phase0/fixtures:/fixtures:ro \
  -v /workspace/validation/phase0/evidence/run-20261025T060025Z:/p0:ro \
  -v /workspace/validation/phase1:/phase1:ro \
  -v /workspace/validation/phase1/slicer:/p1:ro \
  -v /workspace/validation/phase2b/evidence:/p2b:ro \
  -v /workspace/validation/phase3/evidence:/p3:ro \
  -v /workspace/validation/phase4:/p4:ro \
  -v /workspace/validation/phase5:/p5:ro \
  -v /workspace/validation/phase5-closure:/p5c:ro \
  -v "$OUT:/out" \
  -w /app "$IMAGE" "$@"
