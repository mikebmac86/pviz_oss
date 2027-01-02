#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/deploy.sh - deploy one immutable release manifest; roll back to the previous one.
#
# Keeps the live sequence (pull -> up -> Cloudflare purge -> warm-cache.sh) and adds:
# manifest validation (registry images by digest; preserved local images only with a
# checksummed archive and their exact image ID), a single-deployer lock, stack-identity and
# orphan-service checks, a disk check, a pre-deploy state record, an operator backup
# confirmation, per-image acquisition (present locally -> pull by digest -> load the
# preserved archive) with image-ID and revision checks, a drain of running jobs, the
# explicit S0 schema migration (a one-off `migrate` container) BEFORE any application
# service starts, ordered recreation with health gates (HTTP, plus database and Valkey
# through the image's own modules), per-container image-ID verification, a check that
# services outside this run were not recreated, external smoke checks, the purge and warm
# with an honest exit status, a deployment record and current/previous manifests.
#
# S2 cutover (PVIZ-RELAUNCH-007; the first release with PVIZ_SCHEMA=s0): the free-service
# backend runs on a NEW, empty S0 database (validation/P4a: no production data migration).
# Before that release env/prod.env must point DATABASE_URL at the new database; the first
# run creates the schema with `migrate`. It also refuses to start while legacy RQ work is
# queued or running (that work belongs to the retired commercial system and cannot run on
# S0), and it stops the retired worker_llm / worker_llm_export containers. The MCP server
# container, if still running, is NOT touched (its retirement, DNS and edge route are a
# separately approved change); this script only reports it.
# This script deploys S0 releases only. Going back across that boundary (a manifest without
# PVIZ_SCHEMA=s0) is a separate, manual procedure (deploy/README.md "S2 cutover rollback"):
# restore the pre-S0 DATABASE_URL in env/prod.env, check out the pre-S2 deploy/ directory
# (its compose file still defines the retired services) and run ITS deploy.sh --rollback.
#
# usage: deploy.sh [--check] [--with-edge] [--retire-mcp] RELEASE_MANIFEST
#        deploy.sh --rollback [--with-edge]
#   --check      validate the manifest, compose file, stack identity and that every needed
#                image is present locally, readable in its registry (manifest only) or
#                restorable from its verified archive; then stop. Changes nothing, pulls
#                nothing, migrates nothing.
#   --rollback   re-deploy releases/previous.env (no backup gate). Needs no registry access
#                when the previous images are still local or archived. It runs NO migration:
#                it only checks (`s0.migrate --check`) that the database is at the previous
#                release's schema head and refuses otherwise (restore the pre-deploy backup
#                first; a rollback never reverses data).
#   --with-edge  also recreate caddy (separately approved edge change; OPS-EDGE-1).
#   --retire-mcp also stop and remove the pviz-mcp-server container (the image stays) and
#                require mcp.pvizgenerator.com to stop answering 200. Opt-in: the MCP
#                retirement is a separately approved change. Without it the container is
#                left running and the script says so.
#
# Environment (defaults are the droplet's):
#   PVIZ_DEPLOY_BASE=/home/pviz/pviz       deploy/, releases/, env/, images/ live under it
#   PVIZ_COMPOSE_FILES=docker-compose.yml:docker-compose.sandbox.yml
#                                          colon-separated, relative to deploy/; the analyzer
#                                          sandbox is on by default (live since 2026-12-09). Turning
#                                          it off takes an explicit PVIZ_COMPOSE_FILES=docker-compose.yml
#   PVIZ_COMPOSE_PROJECT                   compose project name (default: compose's own)
#   PVIZ_SMOKE_SITE_URL / PVIZ_SMOKE_API_URL, PVIZ_SMOKE_CURL_ARGS
#   PVIZ_SKIP_CDN=1                        skip the Cloudflare purge and cache warm
#   PVIZ_BACKUP_CONFIRMED=<release id>     required for a forward deploy
# Exit: 0 deployed; 1 failed (run --rollback); 2 bad input; 3 deployed but CDN purge failed.
set -euo pipefail

BASE=${PVIZ_DEPLOY_BASE:-/home/pviz/pviz}
DEPLOY_DIR=$BASE/deploy
RELEASES=$BASE/releases
PROD_ENV=$BASE/env/prod.env
CF_ENV=$BASE/env/deploy-cloudflare.env        # 0600 pviz:pviz; CF_TOKEN, CF_ZONE_ID only
DRAIN_TIMEOUT_S=${DRAIN_TIMEOUT_S:-2400}      # > the 1,800 s analysis job timeout
MIN_FREE_GB=${MIN_FREE_GB:-8}                 # a backend image is ~2.3 GB
SITE_URL=${PVIZ_SMOKE_SITE_URL:-https://pvizgenerator.com/}
API_URL=${PVIZ_SMOKE_API_URL:-https://api.pvizgenerator.com/api/slices/capabilities}
MCP_URL=${PVIZ_SMOKE_MCP_URL:-https://mcp.pvizgenerator.com/health}
read -r -a SMOKE_ARGS <<<"${PVIZ_SMOKE_CURL_ARGS:-}"
TS=$(date -u +%Y%m%dT%H%M%SZ)

CHECK=0 ROLLBACK=0 WITH_EDGE=0 RETIRE_MCP=0 REL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --check) CHECK=1 ;;
    --rollback) ROLLBACK=1 ;;
    --with-edge) WITH_EDGE=1 ;;
    --retire-mcp) RETIRE_MCP=1 ;;
    --with-mcp|--mcp-only) echo "$1: the MCP server is no longer part of this deployment (retired in PVIZ-RELAUNCH-007)" >&2; exit 2 ;;
    -*) echo "unknown option $1" >&2; exit 2 ;;
    *) REL=$1 ;;
  esac
  shift
done
if [ "$ROLLBACK" = 1 ]; then
  REL=$(readlink -f "$RELEASES/previous.env" 2>/dev/null || true)
fi
[ -n "$REL" ] && REL=$(readlink -f "$REL")
[ "$ROLLBACK" = 1 ] && [ "$RETIRE_MCP" = 1 ] && { echo "--retire-mcp is a forward-deploy option; it cannot be combined with --rollback" >&2; exit 2; }
[ -n "$REL" ] && [ -f "$REL" ] || { echo "usage: $0 [--check] [--with-edge] [--retire-mcp] MANIFEST | --rollback [--with-edge]" >&2; exit 2; }

cd "$DEPLOY_DIR"
exec 9>"$DEPLOY_DIR/.deploy.lock"
flock -n 9 || { echo "another deployment is running" >&2; exit 1; }

# ---- manifest (non-secret) --------------------------------------------------------------
# bash (here) and compose (--env-file) must read every line the same way: only comments,
# blank lines and KEY=value with a plain value or a double-quoted value without $ ` " \.
# Refused: inline comments (compose keeps "KEY=   # note" as the value "# note"), spaces,
# single quotes, placeholders like <digest>.
bad=$(grep -nvE '^[[:space:]]*(#.*)?$|^[A-Za-z_][A-Za-z0-9_]*=([A-Za-z0-9_@:/.,+=~%-]*|"[^"$`\\]*")$' "$REL" || true)
[ -z "$bad" ] || { echo "manifest $REL: lines that bash and compose would read differently (inline comment, space, quote or placeholder):" >&2; echo "$bad" | cut -c1-120 >&2; exit 2; }
set -a; . "$REL"; set +a
for v in PVIZ_RELEASE_ID PVIZ_RELEASE_GIT_SHA PVIZ_BACKEND_IMAGE PVIZ_FRONTEND_IMAGE \
         PVIZ_CADDY_IMAGE PVIZ_EXPECT_BACKEND_ID PVIZ_EXPECT_FRONTEND_ID; do
  [ -n "${!v:-}" ] || { echo "manifest missing $v" >&2; exit 2; }
done
# An image is either a registry reference pinned by digest, or an image preserved from a
# running deployment (deploy/ops/preserve_running_images.sh): a pviz-preserved/* tag with
# its checksummed archive and the exact image ID it must have.
for k in BACKEND FRONTEND CADDY; do
  ref_v=PVIZ_${k}_IMAGE arc_v=PVIZ_${k}_ARCHIVE id_v=PVIZ_EXPECT_${k}_ID
  ref=${!ref_v}
  if [[ "$ref" == *@sha256:* ]]; then
    :
  elif [[ "$ref" == pviz-preserved/*:* ]]; then
    [ -n "${!arc_v:-}" ] || { echo "$ref_v is a preserved local image: $arc_v is required" >&2; exit 2; }
    [[ "${!id_v:-}" == sha256:* ]] || { echo "$ref_v is a preserved local image: $id_v=sha256:... is required" >&2; exit 2; }
  else
    echo "$ref_v must be pinned by digest (@sha256:...) or be a pviz-preserved/* image with an archive" >&2; exit 2
  fi
  if [ "${!id_v:-}" = auto ] && [[ "$ref" != *@sha256:* ]]; then
    echo "$id_v=auto is only allowed for a registry digest reference" >&2; exit 2
  fi
done
# P3 (single engine): backend/pviz_engine is the only analyzer and slicer. The former
# PVIZ_ANALYZER_ENGINE / PVIZ_SLICER_ENGINE / PVIZ_ENGINE_CHANGE_APPROVED settings are not
# passed to any container (docker-compose.yml); a P3 worker refuses to start if one reaches
# it. Manifests of preserved pre-P3 images may still carry them: ignored here, so a rollback
# keeps working (a pre-P3 image with the variables unset runs its default, legacy).
# The same for the settings retired with the S2 backend (MCP, LLM, recovery switches).
for v in PVIZ_ANALYZER_ENGINE PVIZ_SLICER_ENGINE PVIZ_ENGINE_CHANGE_APPROVED PVIZ_MCP_IMAGE \
         PVIZ_MCP_TOKEN_SCOPE_ENFORCED PVIZ_RUNNING_SWEEP_ENABLED PVIZ_RECONCILER_ENABLED \
         PVIZ_JOB_IDEMPOTENCY_ENABLED PVIZ_MAX_ANALYSIS_SLOC PVIZ_REQUIRE_INTERNAL_API_KEY; do
  [ -z "${!v+x}" ] || echo "note: manifest sets $v, which is no longer used (ignored)" >&2
done
# S0: the free-service backend's schema. A manifest for an S0 image says PVIZ_SCHEMA=s0.
[ "${PVIZ_SCHEMA:-}" = s0 ] || {
  echo "refused: $REL is not an S0 release (PVIZ_SCHEMA=s0). A pre-S0 release is deployed (or rolled back to)" >&2
  echo "only with the pre-S2 deploy/ directory and its own deploy.sh, after restoring its DATABASE_URL (deploy/README.md)." >&2
  exit 2; }
# The running release is pre-S0 (or there is none): this run is the S2 cutover.
CUTOVER=1
cur_rel=$(readlink -f "$RELEASES/current.env" 2>/dev/null || true)
[ -n "$cur_rel" ] && grep -qx 'PVIZ_SCHEMA=s0' "$cur_rel" && CUTOVER=0

DC=(docker compose --env-file "$REL")
[ -n "${PVIZ_COMPOSE_PROJECT:-}" ] && DC+=(-p "$PVIZ_COMPOSE_PROJECT")
IFS=: read -r -a CFILES <<<"${PVIZ_COMPOSE_FILES:-docker-compose.yml:docker-compose.sandbox.yml}"
for f in "${CFILES[@]}"; do DC+=(-f "$f"); done
BACKEND_SERVICES=(api worker worker_slice reconciler)
# REMEDIATION Phase 2 item 1 (the default): with docker-compose.sandbox.yml in PVIZ_COMPOSE_FILES the analysis
# worker runs every analysis in its own container through the analyzer_launcher service (the only
# one with the Docker socket). It runs the backend image, starts before the worker (which refuses
# to start until the sandbox self-test passes) and is removed again by a release without the overlay.
HAS_LAUNCHER=0
for f in "${CFILES[@]}"; do
  if [ -f "$DEPLOY_DIR/$f" ] && grep -Eq '^  analyzer_launcher:' "$DEPLOY_DIR/$f"; then HAS_LAUNCHER=1; fi
done
[ "$HAS_LAUNCHER" = 1 ] && BACKEND_SERVICES+=(analyzer_launcher)
# Services of the pre-S2 stack that the S2 compose file no longer defines. The LLM workers
# are stopped by the cutover; the MCP server is left as it is (separate approval).
RETIRED_STOP=(worker_llm worker_llm_export)
RETIRED_KEEP=(pviz-mcp-server)
if [ "$RETIRE_MCP" = 1 ]; then RETIRED_STOP+=(pviz-mcp-server); RETIRED_KEEP=(); fi

mkdir -p "$RELEASES"
LOG="$RELEASES/$PVIZ_RELEASE_ID.$TS.$([ "$CHECK" = 1 ] && echo check || echo deploy).log"
touch "$LOG"; chmod 640 "$LOG"
say() { echo "[$(date -u +%T)] $*" | tee -a "$LOG"; }
fail() {
  say "FAILED: $*"
  [ "$CHECK" = 1 ] || say "Roll back with: $0 --rollback   (current: $(readlink -f "$RELEASES/current.env" 2>/dev/null || echo none))"
  exit 1
}
# The project's running container of a service (by label, so it also finds services the
# compose file no longer defines). PROJECT is set by the stack identity check below.
cid() { docker ps -q --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=$1" | head -1; }
label() { docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$1" 2>/dev/null || true; }
abs() { case "$1" in /*) echo "$1" ;; *) echo "$BASE/$1" ;; esac; }

say "release=$PVIZ_RELEASE_ID sha=$PVIZ_RELEASE_GIT_SHA check=$CHECK rollback=$ROLLBACK edge=$WITH_EDGE retire_mcp=$RETIRE_MCP s2_cutover=$CUTOVER"

# ---- 1. pre-flight (changes nothing) ------------------------------------------------------
# REMEDIATION Phase 2 item 3: the release's rate-limit identity must match the edge that serves it
# (xff-last without an edge that replaces X-Forwarded-For would count every visitor under the
# proxy's address). Never on a rollback: a rollback must not be refused.
if [ "$ROLLBACK" = 0 ] && [ -f "$DEPLOY_DIR/ops/rate_limit_edge_guard.sh" ]; then
  guard_rc=0
  guard_out=$(bash "$DEPLOY_DIR/ops/rate_limit_edge_guard.sh" "$REL" "$DEPLOY_DIR" 2>&1) || guard_rc=$?
  while IFS= read -r line; do say "$line"; done <<<"$guard_out"
  [ "$guard_rc" = 0 ] || fail "the rate-limit identity settings do not match the edge (deploy/README.md \"Rate-limit identity\")"
fi
"${DC[@]}" config -q || fail "the compose file does not validate with this manifest"
free_gb=$(df -BG --output=avail / | tail -1 | tr -dc 0-9)
[ "$free_gb" -ge "$MIN_FREE_GB" ] || fail "only ${free_gb} GB free on / (need $MIN_FREE_GB)"

# Same stack as the running one: the compose project must own the running api (another
# project name would start a second set of workers next to the live ones), and every
# running service of the project must exist in this compose file.
PROJECT=$("${DC[@]}" config 2>/dev/null | sed -n '1s/^name: //p')     # piped, never printed
[ -n "$PROJECT" ] || fail "cannot determine the compose project name"
SERVICES=$("${DC[@]}" config --services | sort)
for c in $(docker ps --filter label=com.docker.compose.service=api --format '{{.Names}}'); do
  p=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' "$c")
  [ "$p" = "$PROJECT" ] || fail "running api container $c belongs to compose project '$p', not '$PROJECT' (run from the live deploy directory or set PVIZ_COMPOSE_PROJECT)"
done
RETIRED_RUNNING=()
for c in $(docker ps --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Names}}'); do
  s=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.service" }}' "$c")
  grep -qx -- "$s" <<<"$SERVICES" && continue
  if [[ " ${RETIRED_STOP[*]} ${RETIRED_KEEP[*]} " == *" $s "* ]]; then
    RETIRED_RUNNING+=("$s"); continue
  fi
  fail "running service '$s' ($c) is not in the compose file: reconcile service names first (deploy/ops/compare_live.py)"
done
say "stack identity: project '$PROJECT'${RETIRED_RUNNING[*]:+; retired services still running: ${RETIRED_RUNNING[*]}}"
if true; then
  # Secrets of retired features must not linger in the environment every container gets.
  # Names only; values are never read into this script.
  left=$(grep -oE '^(STRIPE_[A-Z_]+|PVIZ_STRIPE_[A-Z_]+|GEMINI_API_KEY|PVIZ_INTERNAL_API_KEY|PVIZ_MCP_[A-Z_]+)=' "$PROD_ENV" 2>/dev/null | tr -d = | tr '\n' ' ' || true)
  [ -z "$left" ] || say "WARN: env/prod.env still defines retired settings (unused by S0 images; remove and revoke per deploy/ops/CREDENTIAL_ROTATION.md): $left"
fi

# The images this run needs.
NEED=(BACKEND FRONTEND)
[ "$WITH_EDGE" = 1 ] && NEED+=(CADDY)

archive_ok() {  # archive path: exists and matches its .sha256 file
  local a; a=$(abs "$1")
  [ -f "$a" ] && [ -f "$a.sha256" ] && (cd "$(dirname "$a")" && sha256sum --quiet -c "$(basename "$a").sha256" >/dev/null 2>&1)
}

# ---- the frontend container's environment file -------------------------------------------------------------------
# The frontend holds no application secrets except its session-verification key; compose reads
# ${PVIZ_FRONTEND_ENV_FILE:-../env/frontend.env} for it. A missing file, or one that names the backend's secrets,
# stops the run here (also under --check), before anything is changed. Create it with ops/make_frontend_env.sh.
FE_ENV=${PVIZ_FRONTEND_ENV_FILE:-../env/frontend.env}
case "$FE_ENV" in /*) ;; *) FE_ENV="$DEPLOY_DIR/$FE_ENV" ;; esac
if [ -f "$DEPLOY_DIR/ops/frontend_env_check.sh" ]; then
  if [ "$(readlink -f "$FE_ENV" 2>/dev/null || echo "$FE_ENV")" = "$(readlink -f "$PROD_ENV" 2>/dev/null || echo "$PROD_ENV")" ]; then
    fail "the frontend env file is prod.env: the frontend would hold every backend secret (deploy/ops/make_frontend_env.sh creates env/frontend.env)"
  fi
  bash "$DEPLOY_DIR/ops/frontend_env_check.sh" "$FE_ENV" >> "$LOG" 2>&1 \
    || { tail -3 "$LOG" >&2; fail "frontend env file $FE_ENV is missing or holds more than the frontend may (see above; deploy/ops/make_frontend_env.sh)"; }
  say "frontend env file: $FE_ENV holds only the allowed variables"
else
  say "WARN: $DEPLOY_DIR/ops/frontend_env_check.sh is not present; the frontend env file was not checked"
fi

if [ "$CHECK" = 1 ]; then
  # Without pulling: present locally, readable in the registry (manifest only), or a
  # verified archive. Uses the deploy user's docker credentials; prints no credentials.
  ok=1
  for k in BACKEND FRONTEND CADDY; do
    ref_v=PVIZ_${k}_IMAGE arc_v=PVIZ_${k}_ARCHIVE id_v=PVIZ_EXPECT_${k}_ID
    ref=${!ref_v} want=${!id_v:-}
    have=$(docker image inspect -f '{{.Id}}' "$ref" 2>/dev/null || true)
    if [ -n "$have" ] && { [ -z "$want" ] || [ "$want" = auto ] || [ "$have" = "$want" ]; }; then
      say "image $ref_v: present locally"
    elif [[ "$ref" == *@sha256:* ]] && { docker buildx imagetools inspect "$ref" >/dev/null 2>&1 || docker manifest inspect "$ref" >/dev/null 2>&1; }; then
      say "image $ref_v: registry access OK"
    elif [ -n "${!arc_v:-}" ] && archive_ok "${!arc_v}"; then
      say "image $ref_v: archive verified"
    elif [[ " ${NEED[*]} " == *" $k "* ]]; then
      say "image $ref_v: NOT AVAILABLE (registry denied or not found, no verified archive)"; ok=0
    else
      say "image $ref_v: not available (not needed by this run)"
    fi
  done
  [ "$ok" = 1 ] || fail "image availability (deploy/ops/GHCR_ACCESS.md, deploy/ops/IMAGE_PRESERVATION.md)"
  say "check passed: manifest, compose file, stack identity, disk and images"
  exit 0
fi

{ echo "# pre-deploy state $TS"
  for c in $(docker ps --format '{{.Names}}'); do docker inspect -f "$c {{.Id}} {{.Image}} {{.Config.Image}} restarts={{.RestartCount}}" "$c"; done
} > "$RELEASES/$PVIZ_RELEASE_ID.$TS.pre-state.txt"
UNTOUCHED=()   # services this run must not recreate (or stop)
[ "$WITH_EDGE" = 1 ] || UNTOUCHED+=(caddy)
for s in "${RETIRED_KEEP[@]}"; do [ -z "$(cid "$s")" ] || UNTOUCHED+=("$s"); done
declare -A BEFORE=()
for s in "${UNTOUCHED[@]}"; do BEFORE[$s]=$(cid "$s"); done

if [ "$ROLLBACK" = 0 ]; then
  # A restorable database backup / droplet snapshot from the last hour, confirmed per release
  # (deploy/ops/BACKUPS.md). An S0 release migrates its database before starting.
  [ "${PVIZ_BACKUP_CONFIRMED:-}" = "$PVIZ_RELEASE_ID" ] || fail "confirm backups, then set PVIZ_BACKUP_CONFIRMED=$PVIZ_RELEASE_ID"
fi

# ---- 2. acquire every needed image; verify image IDs and release identity -----------------
ensure_image() {  # BACKEND|FRONTEND|CADDY: present locally -> pull by digest -> load archive
  local ref_v=PVIZ_${1}_IMAGE arc_v=PVIZ_${1}_ARCHIVE id_v=PVIZ_EXPECT_${1}_ID
  local ref=${!ref_v} want=${!id_v:-} have arc
  have=$(docker image inspect -f '{{.Id}}' "$ref" 2>/dev/null || true)
  if [ -n "$have" ] && { [ -z "$want" ] || [ "$want" = auto ] || [ "$have" = "$want" ]; }; then
    say "$ref_v: present locally"
  elif [[ "$ref" == *@sha256:* ]] && docker pull -q "$ref" >/dev/null 2>&1; then
    say "$ref_v: pulled by digest"
  elif [ -n "${!arc_v:-}" ]; then
    arc=$(abs "${!arc_v}")
    archive_ok "$arc" || fail "$ref_v: archive $arc missing or fails its checksum"
    docker load -q -i "$arc" >/dev/null || fail "$ref_v: docker load of $arc failed"
    say "$ref_v: loaded from the verified archive $arc"
  else
    fail "$ref_v: not present, not pullable (deploy/ops/GHCR_ACCESS.md) and no archive"
  fi
  have=$(docker image inspect -f '{{.Id}}' "$ref" 2>/dev/null || true)
  [ -n "$have" ] || fail "$ref_v: $ref still not available after acquisition"
  if [ -z "$want" ] || [ "$want" = auto ]; then
    printf -v "$id_v" '%s' "$have"          # the digest pins the content; record its local ID
  elif [ "$have" != "$want" ]; then
    fail "$ref_v: image ID $have differs from the manifest ($want)"
  fi
}
for k in "${NEED[@]}"; do ensure_image "$k"; done
if [ "${PVIZ_SKIP_REVISION_CHECK:-0}" != 1 ]; then
  for v in PVIZ_BACKEND_IMAGE PVIZ_FRONTEND_IMAGE; do
    [ "$(label "${!v}")" = "$PVIZ_RELEASE_GIT_SHA" ] || fail "$v revision label is not $PVIZ_RELEASE_GIT_SHA"
  done
fi
say "images available; IDs$([ "${PVIZ_SKIP_REVISION_CHECK:-0}" = 1 ] || echo ' and revision labels') match the manifest"

# ---- 3. drain: wait for running analysis / slice jobs (new ones keep queuing in Valkey) --
drained=0
if [ -z "$(cid api)" ]; then
  drained=1
  say "drain: no api container yet (first deployment); nothing to drain"
fi
for _ in $( [ "$drained" = 1 ] || seq 1 $((DRAIN_TIMEOUT_S / 30)) ); do
  # Read-only: ZCOUNT of unexpired started-registry entries (len() on an RQ registry runs
  # its cleanup, which fails abandoned jobs - that is the workers' and the sweep's job).
  n=$("${DC[@]}" exec -T api python -c "import time; from jobs_queue import redis_conn; from rq.registry import StartedJobRegistry as S; print(sum(redis_conn.zcount(S(q, connection=redis_conn).key, time.time(), '+inf') for q in ('analysis','slices')))" 2>/dev/null || echo "?")
  say "drain: running analysis+slice jobs = $n"
  [ "$n" = "0" ] && { drained=1; break; }
  sleep 30
done
[ "$drained" = 1 ] || say "WARN: drain timeout; in-flight jobs rely on stop_grace_period (RQ warm shutdown) and the reconciler's lease recovery"

# ---- 3b. S2 cutover guard: no legacy work may cross into the S0 system -------------------
# Queued RQ entries of the pre-S0 release reference jobs of the retired database; an S0
# worker would find no such job and drop them silently. Refuse until they are drained or
# resolved under the pre-S0 release (deploy/README.md "S2 cutover").
if [ "$CUTOVER" = 1 ] && [ -n "$(cid api)" ]; then
  q=$("${DC[@]}" exec -T api python -c "import time; from jobs_queue import redis_conn; from rq import Queue; from rq.registry import StartedJobRegistry as S; print(sum(len(Queue(q, connection=redis_conn)) + redis_conn.zcount(S(q, connection=redis_conn).key, time.time(), '+inf') for q in ('analysis','slices')))" 2>/dev/null || echo "?")
  [ "$q" = 0 ] || fail "S2 cutover: $q legacy analysis/slice jobs are still queued or running in Valkey (drain them under the current release first)"
  say "S2 cutover: no legacy queued or running work"
fi

# ---- 3c. schema: migrate the S0 database to head BEFORE any application service starts ----
# The API and the workers never create tables; they refuse to start below the head. The
# migration also syncs the admission slot rows to PVIZ_ADMISSION_SLOTS_*.
if [ "$ROLLBACK" = 1 ]; then
  # Never `upgrade` from the previous release's image: if the database is ahead of it (a
  # later release migrated it), alembic cannot locate the revision. Check only; a database
  # that is not at the previous head needs the pre-deploy backup restored first.
  "${DC[@]}" run --rm --no-deps -T migrate python -m s0.migrate --check >> "$LOG" 2>&1 \
    || fail "rollback: the database is not at the previous release's schema head (nothing was recreated; restore the pre-deploy backup, deploy/ops/BACKUPS.md; see $LOG)"
  say "rollback: database schema matches the previous release; no migration run"
else
  "${DC[@]}" run --rm --no-deps -T migrate >> "$LOG" 2>&1 || fail "S0 migration failed (nothing was recreated; see $LOG)"
  say "S0 schema at head; admission slots synced"
fi

# ---- 4. ordered recreation with gates -------------------------------------------------------
wait_for() {  # description, command...
  local what=$1; shift
  for _ in $(seq 1 40); do "$@" >/dev/null 2>&1 && return 0; sleep 3; done
  fail "$what"
}
# Database (SELECT 1) and Valkey (PING) through the image's own db / jobs_queue modules,
# present in every image since the first release: the gate also covers images whose only
# usable HTTP probe is /live (their /health has the driver defect). Prints ok or the
# exception class only, never a URL.
deps_ready() {
  "${DC[@]}" exec -T api timeout 30 python -c '
import sys
try:
    from sqlalchemy import text
    from db import engine
    with engine.connect() as c:
        c.execute(text("SELECT 1"))
    from jobs_queue import redis_conn
    redis_conn.ping()
except Exception as e:
    print("dependency check failed:", type(e).__name__); sys.exit(1)
print("ok")'
}
"${DC[@]}" up -d --no-deps api
wait_for "api not ready (${PVIZ_API_HEALTH_PATH:-/health/ready})" \
  "${DC[@]}" exec -T api curl -fsS --max-time 10 "http://localhost:8000${PVIZ_API_HEALTH_PATH:-/health/ready}"
wait_for "api cannot reach the database or Valkey" deps_ready
say "api ready (${PVIZ_API_HEALTH_PATH:-/health/ready}; database and Valkey reachable)"
# Cutover: the retired LLM workers stop with the old API (their queue and endpoints are gone).
for s in "${RETIRED_STOP[@]}"; do
  c=$(cid "$s")
  [ -n "$c" ] || continue
  { docker stop -t 30 "$c" >/dev/null && docker rm "$c" >/dev/null; } || fail "could not stop retired service $s ($c)"
  say "retired service $s stopped and removed"
done
if [ "$HAS_LAUNCHER" = 1 ]; then
  "${DC[@]}" up -d --no-deps analyzer_launcher
  wait_for "analyzer_launcher not healthy (Docker socket, sandbox image)" \
    "${DC[@]}" exec -T analyzer_launcher python -m services.sandbox_launcher --ping
  say "analyzer_launcher running (one container per analysis)"
elif [ -n "$(cid analyzer_launcher)" ]; then
  # this release has no sandbox overlay: nothing may keep the Docker socket
  c=$(cid analyzer_launcher)
  { docker stop -t 15 "$c" >/dev/null && docker rm "$c" >/dev/null; } || fail "could not remove the analyzer_launcher of the previous release ($c)"
  say "analyzer_launcher of the previous release stopped and removed (this release runs the analyzer in the worker)"
fi
for s in worker_slice worker reconciler; do
  "${DC[@]}" up -d --no-deps "$s"          # stop_grace_period lets an in-flight job finish
  sleep 20
  [ "$(docker inspect -f '{{.State.Running}} {{.RestartCount}}' "$(cid "$s")")" = "true 0" ] \
    || fail "$s is not running cleanly (a preflight or schema refusal exits non-zero)"
  say "$s running"
done
"${DC[@]}" up -d --no-deps frontend
# Next.js standalone listens on $HOSTNAME (the container id unless set to 0.0.0.0).
wait_for "frontend not serving" "${DC[@]}" exec -T frontend sh -c 'curl -fsS -o /dev/null --max-time 10 "http://${HOSTNAME:-127.0.0.1}:3000/"'
say "frontend serving"
if [ "$WITH_EDGE" = 1 ]; then
  # A one-off container with the service's own mounts: works before the first caddy exists.
  "${DC[@]}" run --rm --no-deps -T caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 \
    || fail "the Caddyfile does not validate (caddy unchanged)"
  "${DC[@]}" up -d --no-deps caddy
  say "caddy recreated"
fi

# ---- 5. verify every recreated container, and that nothing else was recreated -------------
for s in "${BACKEND_SERVICES[@]}"; do
  got=$(docker inspect -f '{{.Image}}' "$(cid "$s")")
  [ "$got" = "$PVIZ_EXPECT_BACKEND_ID" ] || fail "$s runs $got, not the manifest's backend image"
done
[ "$(docker inspect -f '{{.Image}}' "$(cid frontend)")" = "$PVIZ_EXPECT_FRONTEND_ID" ] || fail "frontend image mismatch"
for s in api worker worker_slice; do
  for v in PVIZ_ANALYZER_ENGINE PVIZ_SLICER_ENGINE PVIZ_ENGINE_CHANGE_APPROVED; do
    ! "${DC[@]}" exec -T "$s" printenv "$v" >/dev/null 2>&1 || fail "$s has $v set (engine selection was removed; remove it from env/prod.env)"
  done
done
say "image IDs and the absence of engine-selection settings verified on every recreated container"
for s in "${UNTOUCHED[@]}"; do
  [ "$(cid "$s")" = "${BEFORE[$s]}" ] || fail "$s was recreated although this run does not include it"
done
say "services outside this run unchanged: ${UNTOUCHED[*]}"

# ---- 6. external smoke (through the edge) -----------------------------------------------------
code() { curl -s -o /dev/null -w '%{http_code}' --max-time 20 "${SMOKE_ARGS[@]}" "$@"; }
expect() {  # url status: a few tries (a just-recreated upstream may need seconds)
  local got=""
  for _ in 1 2 3 4 5 6; do got=$(code "$1"); [ "$got" = "$2" ] && return 0; sleep 5; done
  echo "$got"; return 1
}
expect "$SITE_URL" 200 >/dev/null || fail "website ($SITE_URL)"
expect "$API_URL" 401 >/dev/null || fail "api routing/auth ($API_URL should answer 401 without a token)"
if [ "$RETIRE_MCP" = 1 ]; then
  # The old MCP endpoint must be gone: any answer but 200 (404, 502, 503, no route, no DNS).
  mcp_code=$(code "$MCP_URL" || true)
  [ "$mcp_code" != 200 ] || fail "mcp ($MCP_URL) still answers 200 after --retire-mcp (stop the container / remove the edge route)"
  say "mcp retired: $MCP_URL answers ${mcp_code:-none}"
elif [ -n "$(cid pviz-mcp-server)" ]; then
  say "WARN: pviz-mcp-server is still running (not part of this deployment); retire it with --retire-mcp once approved"
fi
say "smoke checks passed"

# ---- 7. cache: purge, then warm (warm runs even if the purge fails, as today) -------------------
purge_rc=0
if [ "${PVIZ_SKIP_CDN:-0}" = 1 ]; then
  say "CDN purge and warm skipped (PVIZ_SKIP_CDN=1)"
else
  ( set +x; set -a; . "$CF_ENV"; set +a
    curl -fsS -X POST "https://api.cloudflare.com/client/v4/zones/${CF_ZONE_ID}/purge_cache" \
         -H "Authorization: Bearer ${CF_TOKEN}" -H "Content-Type: application/json" \
         --data '{"purge_everything":true}' -o /dev/null ) || purge_rc=$?
  [ "$purge_rc" = 0 ] && say "cloudflare purge ok" || say "WARN: cloudflare purge failed (rc=$purge_rc)"
  if [ -x "$DEPLOY_DIR/warm-cache.sh" ]; then
    "$DEPLOY_DIR/warm-cache.sh" >> "$LOG" 2>&1 || say "WARN: warm-cache.sh failed"
  else
    say "cache warm skipped: $DEPLOY_DIR/warm-cache.sh is not present or not executable"   # deploy/warm-cache.sh, copied next to this script on the host (see deploy/README.md)
  fi
fi

# ---- 8. record; rotate manifests --------------------------------------------------------------
{ echo "{\"release\":\"$PVIZ_RELEASE_ID\",\"sha\":\"$PVIZ_RELEASE_GIT_SHA\",\"ts\":\"$TS\",\"rollback\":$ROLLBACK,\"s2_cutover\":$CUTOVER,\"cdn_purge_rc\":$purge_rc,\"containers\":{"
  first=1
  for s in caddy "${BACKEND_SERVICES[@]}" frontend; do
    c=$(cid "$s"); [ -n "$c" ] || continue
    [ $first = 1 ] || echo ","; first=0
    printf '"%s":"%s"' "$s" "$(docker inspect -f '{{.Image}}' "$c")"
  done
  echo "}}"; } > "$RELEASES/$PVIZ_RELEASE_ID.$TS.deployed.json"
if [ "$ROLLBACK" = 0 ]; then
  cur=$(readlink -f "$RELEASES/current.env" 2>/dev/null || true)
  if [ -n "$cur" ] && [ "$cur" != "$REL" ]; then ln -sfn "$cur" "$RELEASES/previous.env"; fi
  ln -sfn "$REL" "$RELEASES/current.env"
else
  # After a rollback the rolled-back release stays available as previous.env (roll forward).
  cur=$(readlink -f "$RELEASES/current.env" 2>/dev/null || true)
  ln -sfn "$REL" "$RELEASES/current.env"
  [ -n "$cur" ] && ln -sfn "$cur" "$RELEASES/previous.env"
fi
say "deployment complete: current=$(basename "$(readlink -f "$RELEASES/current.env")") previous=$(basename "$(readlink -f "$RELEASES/previous.env" 2>/dev/null || echo none)")"
[ "$purge_rc" = 0 ] || exit 3      # deployed; the CDN may serve stale assets until purged
