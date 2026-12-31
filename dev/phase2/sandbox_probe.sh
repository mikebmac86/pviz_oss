#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase2/sandbox_probe.sh - the exit test of REMEDIATION Phase 2: boot the PRODUCTION compose
# file with the analyzer sandbox (deploy/docker-compose.sandbox.yml) and show that an analysis runs
# in a container that can neither read the worker's credentials nor reach the database.
#
#   dev/phase2/sandbox_probe.sh BACKEND_IMAGE [--readonly] [--keep]
#
# What runs: deploy/docker-compose.yml + docker-compose.sandbox.yml (with --readonly also
# docker-compose.readonly.yml), unchanged, in an isolated compose project with throwaway
# PostgreSQL / Valkey / S3 on an internal network and the placeholder secrets of
# tests/backend-test.envfile as env/prod.env. It needs the local Docker socket (the launcher mounts
# it), which is the only thing of the host it touches; sandbox containers are named
# pviz-sandbox-<uuid>-<n> and are removed.
#
# Checks (dev/phase2/sandbox_driver.py runs the worker-side ones inside the worker container):
#   - the worker's start-up guard passed (it starts only if the in-sandbox self-test holds);
#   - the self-test: no credential in the sandbox's environment, no other process visible, no
#     network interface, the worker's database / queue / storage unreachable, read-only root, no
#     capability, no Docker socket; and a NEGATIVE CONTROL: the same probe fails in the worker;
#   - a real analysis in a sandbox gives the same result as the in-process child;
#   - a cancel kills and removes the sandbox; a sandbox past its deadline is removed by the
#     launcher with no worker asking;
#   - the launcher refuses paths outside the scratch volume, foreign container names and unknown
#     operations, and ignores image / command / mount / privilege keys in a request;
#   - the sandbox Docker actually created has no network, a read-only root, no capability, limits,
#     and only scratch-volume mounts; only the launcher mounts the Docker socket; the launcher has
#     no network and no credential in its environment;
#   - a second boot with a 64 MiB sandbox: the analysis is reported as an out-of-memory kill.
# Exit 0 when all of it holds. The project and its volumes are removed afterwards (not with --keep).
set -euo pipefail
IMAGE="${1:?usage: sandbox_probe.sh BACKEND_IMAGE [--readonly] [--keep]}"; shift
READONLY=0; KEEP=0
for a in "$@"; do case "$a" in --readonly) READONLY=1 ;; --keep) KEEP=1 ;; *) echo "unknown option $a" >&2; exit 2 ;; esac; done
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
tmp="$(mktemp -d)"
PROJECT="pviz-sandbox-probe"
VOLUME="pviz_sandbox_probe_scratch"
mkdir -p "$tmp/deploy" "$tmp/env"
cp "$repo"/deploy/docker-compose.yml "$repo"/deploy/docker-compose.readonly.yml "$repo"/deploy/docker-compose.sandbox.yml "$tmp/deploy/"
cp "$repo/tests/backend-test.envfile" "$tmp/env/prod.env"
manifest() {  # extra lines...
  {
    echo "PVIZ_BACKEND_IMAGE=$IMAGE"
    echo "PVIZ_FRONTEND_IMAGE=example.invalid/not-started"
    echo "PVIZ_CADDY_IMAGE=example.invalid/not-started"
    echo "PVIZ_DEPLOYMENT_ENV=test"
    echo "PVIZ_SANDBOX_SCRATCH_VOLUME=$VOLUME"
    printf '%s\n' "$@"
  } > "$tmp/manifest.env"
}
cat > "$tmp/deploy/probe-deps.yml" <<'YAML'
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
FILES+=(-f docker-compose.sandbox.yml -f probe-deps.yml)
dc() { ( cd "$tmp/deploy" && docker compose -p "$PROJECT" --env-file ../manifest.env "${FILES[@]}" "$@" ); }
sandboxes() { docker ps -aq --filter "label=pviz.sandbox=1" --filter "volume=$VOLUME"; }
cleanup() {
  if [ "$KEEP" = 0 ]; then
    dc --profile migrate down -v --remove-orphans >/dev/null 2>&1 || true
    ids="$(sandboxes)"; [ -n "$ids" ] && docker rm -f $ids >/dev/null 2>&1 || true
    docker volume rm -f "$VOLUME" >/dev/null 2>&1 || true
    rm -rf "$tmp"
  fi
}
trap cleanup EXIT
fail=0
say() { echo "SANDBOX_PROBE $*"; }
health() { docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}no-healthcheck{{end}}' "$1" 2>/dev/null || echo missing; }
boot() {  # wait until the launcher and the worker are healthy
  dc --profile migrate down -v --remove-orphans >/dev/null 2>&1 || true
  docker volume rm -f "$VOLUME" >/dev/null 2>&1 || true
  dc up -d --wait pg valkey s3 >/dev/null 2>&1 || { say "FAIL dependencies did not start"; return 1; }
  dc --profile migrate run --rm migrate > "$tmp/migrate.log" 2>&1 || { say "FAIL migrate"; tail -15 "$tmp/migrate.log"; return 1; }
  dc up -d api analyzer_launcher worker >/dev/null 2>&1 || { say "FAIL services did not start"; dc logs --tail 20 analyzer_launcher worker 2>&1 | tail -30; return 1; }
  local deadline=$(( $(date +%s) + 300 ))
  while :; do
    lh="$(health "$(dc ps -q analyzer_launcher | head -1)")"; wh="$(health "$(dc ps -q worker | head -1)")"
    [ "$lh" = healthy ] && [ "$wh" = healthy ] && return 0
    [ "$(date +%s)" -ge "$deadline" ] && { say "FAIL not healthy: launcher=$lh worker=$wh"; dc logs --tail 25 analyzer_launcher worker 2>&1 | tail -40; return 1; }
    sleep 5
  done
}

manifest "PVIZ_SANDBOX_KILL_GRACE_S=2"     # so the deadline check does not wait for the default 30 s
boot || exit 1
say "launcher and worker healthy"
wlogs="$(dc logs worker 2>/dev/null || true)"
case "$wlogs" in *"analyzer sandbox verified"*) guard=1 ;; *) guard=0 ;; esac
if [ "$guard" = 1 ]; then say "worker start-up guard passed"
else say "FAIL the worker did not report its sandbox check"; fail=1; fi

dc exec -T worker python - full < "$here/sandbox_driver.py" > "$tmp/driver.log" 2>&1 || fail=1
grep -E "^SANDBOX_(CHECK|INFO|DRIVER)" "$tmp/driver.log" | sed 's/^/  /' || true
grep -q "^SANDBOX_DRIVER PASS" "$tmp/driver.log" || { say "FAIL driver"; tail -25 "$tmp/driver.log"; fail=1; }

# What Docker actually created for the request that carried image / command / mount / privilege keys
name="$(sed -n 's/^SANDBOX_INSPECT //p' "$tmp/driver.log" | head -1)"
if [ -n "$name" ] && docker inspect "$name" >/dev/null 2>&1; then
  facts="$(docker inspect --format 'net={{.HostConfig.NetworkMode}} ro={{.HostConfig.ReadonlyRootfs}} capdrop={{.HostConfig.CapDrop}} sec={{.HostConfig.SecurityOpt}} priv={{.HostConfig.Privileged}} pids={{.HostConfig.PidsLimit}} mem={{.HostConfig.Memory}} user={{.Config.User}} image={{.Config.Image}} cmd={{index .Config.Cmd 0}}/{{index .Config.Cmd 2}}' "$name")"
  mounts="$(docker inspect --format '{{range .Mounts}}{{.Type}}:{{.Name}}:{{.Destination}} {{end}}' "$name")"
  envs="$(docker inspect --format '{{range .Config.Env}}{{.}} {{end}}' "$name")"
  ok=1
  case "$facts" in *"net=none"*"ro=true"*"capdrop=[ALL]"*"no-new-privileges:true"*"priv=false"*) ;; *) ok=0 ;; esac
  case "$facts" in *"pids=0 "*|*"mem=0 "*) ok=0 ;; esac
  case "$facts" in *"image=$IMAGE "*"cmd=python/services.analyzer_process") ;; *) ok=0 ;; esac
  case "$mounts" in *docker.sock*|*bind:*) ok=0 ;; esac
  for m in $mounts; do case "$m" in "volume:$VOLUME:/tmp"*) ;; *) ok=0 ;; esac; done
  case "$envs" in *LD_PRELOAD*|*DATABASE_URL*|*AWS_SECRET*) ok=0 ;; esac
  case "$envs" in *PVIZ_HARMLESS=1*) ;; *) ok=0 ;; esac
  if [ "$ok" = 1 ]; then say "sandbox container as created: $facts mounts=[$mounts]"
  else say "FAIL sandbox container: $facts mounts=[$mounts] env=[$envs]"; fail=1; fi
  docker rm -f "$name" >/dev/null 2>&1 || true
else
  say "FAIL the sandbox container to inspect was not found ($name)"; fail=1
fi

# Who has the Docker socket, and what the launcher itself can reach
holders=""
for c in $(dc ps -q); do
  # No pipe into grep -q here: under pipefail, grep closing the pipe early can fail the pipeline
  # and hide a holder (seen once as "holders:" empty with the launcher running).
  srcs="$(docker inspect --format '{{range .Mounts}}{{.Source}} {{end}}' "$c")"
  case "$srcs" in *docker.sock*)
    holders="$holders $(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$c")" ;;
  esac
done
[ "$holders" = " analyzer_launcher" ] && say "only the launcher mounts the Docker socket" || { say "FAIL Docker socket holders:$holders"; fail=1; }
lc="$(dc ps -q analyzer_launcher | head -1)"
lfacts="$(docker inspect --format 'net={{.HostConfig.NetworkMode}} ro={{.HostConfig.ReadonlyRootfs}} capdrop={{.HostConfig.CapDrop}}' "$lc")"
lenv="$(docker inspect --format '{{range .Config.Env}}{{.}} {{end}}' "$lc")"
case "$lfacts" in "net=none ro=true capdrop=[ALL]") lok=1 ;; *) lok=0 ;; esac
case "$lenv" in *DATABASE_URL*|*REDIS_URL*|*AWS_*|*JWT_*|*SECRET*) lok=0 ;; esac
[ "$lok" = 1 ] && say "launcher: $lfacts, no credential in its environment" || { say "FAIL launcher: $lfacts env=[$lenv]"; fail=1; }
left="$(sandboxes | wc -l | tr -d ' ')"
[ "$left" = 0 ] && say "no sandbox container left behind" || { say "FAIL $left sandbox container(s) left behind"; fail=1; }

# Out-of-memory: a sandbox too small for the engine. The worker's own start-up probe (stdlib only) still fits.
manifest "PVIZ_SANDBOX_MEM_LIMIT=64m"
if boot; then
  dc exec -T worker python - oom < "$here/sandbox_driver.py" > "$tmp/oom.log" 2>&1 || fail=1
  grep -E "^SANDBOX_CHECK" "$tmp/oom.log" | sed 's/^/  /' || true
  grep -q "^SANDBOX_CHECK PASS an analysis over the sandbox's memory limit" "$tmp/oom.log" || { say "FAIL oom run"; tail -15 "$tmp/oom.log"; fail=1; }
else
  fail=1
fi

[ "$fail" = 0 ] && say "PASS ($([ "$READONLY" = 1 ] && echo 'with read-only roots' || echo 'base + sandbox'))" || say "FAILED"
exit "$fail"
