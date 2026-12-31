#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase6b/run_mcp_acceptance.sh - MCP hosted-auth acceptance against the dev stack.
#
# 1. Creates throwaway users and real per-user MCP tokens on the dev API
#    (dev/phase6b/mcp_fixture_tokens.py, backend image). The tokens go to a private
#    0700 temp directory that is deleted on exit; they are never printed.
# 2. Runs pviz-mcp-server's tests/hosted_auth_acceptance.py in the MCP image on the
#    dev network, with the token file mounted read-only.
#
# usage: dev/phase6b/run_mcp_acceptance.sh OUT_DIR
#   MCP_REPO   (default /workspace/pviz-mcp-server-6b)  source of tests/ and tools/
#   MCP_IMAGE  (default pviz-6b/mcp:dev)                image under test
#   MCP_API    (default http://backend-api:8000)        API the MCP server forwards to
set -euo pipefail

OUT="${1:?usage: $0 OUT_DIR}"
case "$OUT" in
  /workspace/validation/phase6b/*) ;;
  *) echo "OUT must be under /workspace/validation/phase6b/" >&2; exit 2 ;;
esac
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
MCP_REPO="${MCP_REPO:-/workspace/pviz-mcp-server-6b}"
MCP_IMAGE="${MCP_IMAGE:-pviz-6b/mcp:dev}"
MCP_API="${MCP_API:-http://backend-api:8000}"
SECRET="$(mktemp -d)"
chmod 700 "$SECRET"
trap 'rm -rf -- "${SECRET:?}"' EXIT
mkdir -p "$OUT"

( umask 077
  bash "$REPO/dev/phase6b/run_in_image.sh" internal "$OUT/fixture" -- \
    python /devtools/phase6b/mcp_fixture_tokens.py --short-seconds 150 \
    > "$SECRET/tokens.json" 2> "$OUT/fixture.log" )
python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); assert set(d["users"])=={"A","B","C"}' \
  "$SECRET/tokens.json" || { echo "fixture step did not produce tokens (see $OUT/fixture.log)" >&2; exit 1; }

docker run --rm --network pviz-local_pviz-internal --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$SECRET:/secrets:ro" \
  -v "$MCP_REPO/tests:/tests:ro" \
  -v "$MCP_REPO/tools:/tools:ro" \
  -v "$OUT:/out" \
  "$MCP_IMAGE" python /tests/hosted_auth_acceptance.py \
    --tokens /secrets/tokens.json --api "$MCP_API" --out /out --tools-dir /tools
