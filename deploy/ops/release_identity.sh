#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/release_identity.sh - what is running, and does it match the manifest?
# Read-only. Prints per service: running image ID, the image's revision label, and whether
# the ID matches releases/current.env (expected IDs, "auto" resolved from the manifest's
# digest references). No secrets.
set -uo pipefail
BASE=${PVIZ_DEPLOY_BASE:-/home/pviz/pviz}
MAN=$(readlink -f "$BASE/releases/current.env" 2>/dev/null || true)
[ -n "$MAN" ] && { set -a; . "$MAN"; set +a; }
cd "$BASE/deploy"
DC=(docker compose); [ -n "$MAN" ] && DC+=(--env-file "$MAN")
[ -n "${PVIZ_COMPOSE_PROJECT:-}" ] && DC+=(-p "$PVIZ_COMPOSE_PROJECT")
IFS=: read -r -a CFILES <<<"${PVIZ_COMPOSE_FILES:-docker-compose.yml:docker-compose.sandbox.yml}"  # same default as deploy.sh
for f in "${CFILES[@]}"; do DC+=(-f "$f"); done
echo "manifest: ${MAN:-none} release=${PVIZ_RELEASE_ID:-?} sha=${PVIZ_RELEASE_GIT_SHA:-?}"
for s in api worker worker_slice worker_llm worker_llm_export frontend pviz-mcp-server caddy; do
  c=$("${DC[@]}" ps -q "$s" 2>/dev/null | head -1)
  [ -n "$c" ] || { printf '%-18s not running\n' "$s"; continue; }
  img=$(docker inspect -f '{{.Image}}' "$c")
  rev=$(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$img" 2>/dev/null)
  case "$s" in
    api|worker*) k=BACKEND ;;
    frontend) k=FRONTEND ;;
    pviz-mcp-server) k=MCP ;;
    caddy) k=CADDY ;;
  esac
  # The manifest's expected ID; "auto" (a registry digest) resolves to the ID that digest
  # has on this host.
  id_v=PVIZ_EXPECT_${k}_ID ref_v=PVIZ_${k}_IMAGE
  want=${!id_v:-}
  if [ "$want" = auto ] || { [ -z "$want" ] && [ -n "${!ref_v:-}" ]; }; then
    want=$(docker image inspect -f '{{.Id}}' "${!ref_v:-none}" 2>/dev/null || echo "unresolved")
  fi
  match=$([ -z "$want" ] && echo "-" || { [ "$img" = "$want" ] && echo MATCH || echo MISMATCH; })
  printf '%-18s %s rev=%s %s\n' "$s" "${img:7:12}" "${rev:-none}" "$match"
done
