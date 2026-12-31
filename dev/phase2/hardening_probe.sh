#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase2/hardening_probe.sh - boot the PRODUCTION compose file with its hardening and see
# every backend service become healthy (REMEDIATION Phase 2, item 2).
#
#   dev/phase2/hardening_probe.sh BACKEND_IMAGE [--readonly] [--keep]
#
# What runs: deploy/docker-compose.yml (with --readonly: plus docker-compose.readonly.yml),
# unchanged, in an isolated compose project with throwaway PostgreSQL / Valkey / S3 on an internal
# network (no route to the internet or to production), the placeholder secrets of
# tests/backend-test.envfile as env/prod.env, and BACKEND_IMAGE for the api and the workers.
# Caddy and the frontend are not started (their images are not built here).
#
# It checks, for migrate / api / worker / worker_slice / reconciler:
#   - the migration runs and the four services reach `healthy` (their own health checks);
#   - Docker applied what the compose file asks for (capabilities, no-new-privileges, pid limit,
#     read-only root with --readonly);
#   - with --readonly: a write outside /tmp fails and a write inside /tmp succeeds, in the api
#     and in the worker.
# Exit 0 when all of it holds. The project and its volumes are removed afterwards (not with --keep).
set -euo pipefail
IMAGE="${1:?usage: hardening_probe.sh BACKEND_IMAGE [--readonly] [--keep]}"; shift
READONLY=0; KEEP=0
for a in "$@"; do case "$a" in --readonly) READONLY=1 ;; --keep) KEEP=1 ;; *) echo "unknown option $a" >&2; exit 2 ;; esac; done
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
tmp="$(mktemp -d)"
PROJECT="pviz-hardening-probe"
mkdir -p "$tmp/deploy" "$tmp/env"
cp "$repo/deploy/docker-compose.yml" "$repo/deploy/docker-compose.readonly.yml" "$tmp/deploy/"
cp "$repo/tests/backend-test.envfile" "$tmp/env/prod.env"
{
  echo "PVIZ_BACKEND_IMAGE=$IMAGE"
  echo "PVIZ_FRONTEND_IMAGE=example.invalid/not-started"
  echo "PVIZ_CADDY_IMAGE=example.invalid/not-started"
  echo "PVIZ_DEPLOYMENT_ENV=test"
} > "$tmp/manifest.env"
cat > "$tmp/deploy/probe-deps.yml" <<'YAML'
# Throwaway dependencies for the probe (the same images as tests/compose.test.yml).
networks:
  default:
    internal: true
services:
  pg:
    image: postgres:16
    environment: {POSTGRES_USER: pviz, POSTGRES_PASSWORD: pviz-test-db, POSTGRES_DB: pvizdb}
    tmpfs: [/var/lib/postgresql/data]
    healthcheck: {test: ["CMD-SHELL", "pg_isready -U pviz -d pvizdb"], interval: 2s, timeout: 3s, retries: 30}
  valkey:
    image: valkey/valkey:8.1
    healthcheck: {test: ["CMD-SHELL", "valkey-cli ping | grep -q PONG"], interval: 2s, timeout: 3s, retries: 30}
  s3:
    image: docker.io/pgsty/silo:RELEASE.2026-10-18T00-00-00Z@sha256:2636fc4155d9a7e41ff58cdb65ddd13ba9304e67184e13c25bc5cb34016269d7
    environment: {MINIO_ROOT_USER: pviztestminio, MINIO_ROOT_PASSWORD: pviz-test-minio-secret}
    command: server /data
    tmpfs: [/data]
    healthcheck: {test: ["CMD-SHELL", "mc ready local"], interval: 2s, timeout: 5s, retries: 30}
YAML
FILES=(-f docker-compose.yml)
[ "$READONLY" = 1 ] && FILES+=(-f docker-compose.readonly.yml)
FILES+=(-f probe-deps.yml)
dc() { ( cd "$tmp/deploy" && docker compose -p "$PROJECT" --env-file ../manifest.env "${FILES[@]}" "$@" ); }
cleanup() {
  if [ "$KEEP" = 0 ]; then dc --profile migrate down -v --remove-orphans >/dev/null 2>&1 || true; rm -rf "$tmp"; fi
}
trap cleanup EXIT
fail=0
say() { echo "HARDENING_PROBE $*"; }

dc --profile migrate down -v --remove-orphans >/dev/null 2>&1 || true
dc up -d --wait pg valkey s3 >/dev/null 2>&1 || { say "FAIL dependencies did not start"; exit 1; }
if dc --profile migrate run --rm migrate > "$tmp/migrate.log" 2>&1; then say "migrate ok"; else say "FAIL migrate"; tail -15 "$tmp/migrate.log"; exit 1; fi
dc up -d api worker worker_slice reconciler >/dev/null 2>&1 || { say "FAIL services did not start"; exit 1; }

SERVICES=(api worker worker_slice reconciler)
deadline=$(( $(date +%s) + 300 ))
while :; do
  pending=0
  for s in "${SERVICES[@]}"; do
    cid="$(dc ps -q "$s" 2>/dev/null | head -1)"
    st="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}no-healthcheck{{end}}' "$cid" 2>/dev/null || echo missing)"
    [ "$st" = healthy ] || pending=1
  done
  [ "$pending" = 0 ] && break
  [ "$(date +%s)" -ge "$deadline" ] && break
  sleep 5
done
for s in "${SERVICES[@]}"; do
  cid="$(dc ps -q "$s" 2>/dev/null | head -1)"
  st="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}no-healthcheck{{end}}' "$cid" 2>/dev/null || echo missing)"
  facts="$(docker inspect --format 'readonly={{.HostConfig.ReadonlyRootfs}} cap_drop={{.HostConfig.CapDrop}} security_opt={{.HostConfig.SecurityOpt}} pids={{.HostConfig.PidsLimit}}' "$cid" 2>/dev/null || echo "inspect failed")"
  ok=1
  [ "$st" = healthy ] || ok=0
  case "$facts" in *"cap_drop=[ALL]"*) ;; *) ok=0 ;; esac
  case "$facts" in *"no-new-privileges:true"*) ;; *) ok=0 ;; esac
  case "$facts" in *"pids=0"*|*"pids=<nil>"*) ok=0 ;; esac
  if [ "$READONLY" = 1 ]; then case "$facts" in *"readonly=true"*) ;; *) ok=0 ;; esac
  else case "$facts" in *"readonly=false"*) ;; *) ok=0 ;; esac; fi
  if [ "$ok" = 1 ]; then say "$s ok health=$st $facts"; else say "FAIL $s health=$st $facts"; fail=1
    docker inspect --format '{{range .State.Health.Log}}{{.Output}}{{end}}' "$cid" 2>/dev/null | tail -3
    dc logs --tail 15 "$s" 2>/dev/null | tail -15
  fi
done
if [ "$READONLY" = 1 ]; then
  for s in api worker; do
    if dc exec -T "$s" sh -c 'touch /app/.probe 2>/dev/null' >/dev/null 2>&1; then say "FAIL $s can write to /app"; fail=1; else say "$s cannot write outside /tmp"; fi
    if dc exec -T "$s" sh -c 'touch /tmp/.probe && rm /tmp/.probe' >/dev/null 2>&1; then say "$s can write to /tmp"; else say "FAIL $s cannot write to /tmp"; fail=1; fi
  done
fi
[ "$fail" = 0 ] && say "PASS ($([ "$READONLY" = 1 ] && echo 'base + read-only overlay' || echo base))" || say "FAILED"
exit "$fail"
