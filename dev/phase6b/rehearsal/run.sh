#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase6b/rehearsal/run.sh - rehearse deploy/deploy.sh locally: first deployment of the
# "current production" release, upgrade to the release candidate, rollback, roll forward,
# and the refusals (wrong image ID, tag instead of digest, unreviewed backlog replay,
# missing backup confirmation, unreachable image). Local only: a throwaway registry on
# 127.0.0.1:5005 serves the images so deploy.sh pulls by digest exactly as on the droplet.
#
# BASE is the throwaway "droplet" directory (must not exist yet); remove it afterwards.
#
# usage: run.sh BASE OUT_DIR PREV_BACKEND PREV_FRONTEND RC_BACKEND RC_FRONTEND MCP_IMAGE RC_SHA
set -uo pipefail
BASE=${1:?}; OUT=${2:?}; PREV_B=${3:?}; PREV_F=${4:?}; RC_B=${5:?}; RC_F=${6:?}; MCP=${7:?}; RC_SHA=${8:?}
[ -e "$BASE" ] && { echo "$BASE exists" >&2; exit 2; }
REPO="$(cd "$(dirname "$0")/../../.." && pwd)"
HERE="$REPO/dev/phase6b/rehearsal"
REG=127.0.0.1:5005
mkdir -p "$OUT"
LOG=$OUT/rehearsal.log
: > "$LOG"
RESULTS=$OUT/results.txt
: > "$RESULTS"
say() { echo "[$(date -u +%T)] $*" | tee -a "$LOG"; }
result() { printf '%-46s %s\n' "$1" "$2" | tee -a "$RESULTS"; }

bash "$HERE/prepare.sh" "$BASE" >> "$LOG" 2>&1 || { say "prepare failed"; exit 1; }

# ---- throwaway local registry; push the images, read their digests ----------------------
docker run -d --name pviz-rehearsal-registry -p 127.0.0.1:5005:5000 registry:2 >> "$LOG" 2>&1 || true
sleep 3
push() {  # source-image repo-name -> prints repo@digest
  docker tag "$1" "$REG/$2:rehearsal" && docker push -q "$REG/$2:rehearsal" > /dev/null \
    && docker image inspect -f '{{range .RepoDigests}}{{println .}}{{end}}' "$REG/$2:rehearsal" | grep "^$REG/$2@" | head -1
}
P_B=$(push "$PREV_B" pviz-api-prev); P_F=$(push "$PREV_F" pviz-frontend-prev)
R_B=$(push "$RC_B" pviz-api); R_F=$(push "$RC_F" pviz-frontend)
M=$(push "$MCP" pviz-mcp-server)
# caddy:2 is a multi-platform index whose other platforms are not local: push a
# single-platform copy so its digest resolves in the throwaway registry.
printf 'FROM caddy:2\n' | docker build -q -t pviz-rehearsal/caddy:local - >> "$LOG" 2>&1
C=$(push pviz-rehearsal/caddy:local caddy)
id() { docker image inspect -f '{{.Id}}' "$1"; }
say "digests: prev=$P_B rc=$R_B mcp=$M caddy=$C"

manifest() {  # file id backend frontend backend-src frontend-src health skiprev sha [extra lines]
  local f=$1; shift
  { echo "PVIZ_RELEASE_ID=$1"; echo "PVIZ_RELEASE_GIT_SHA=$8"
    echo "PVIZ_BACKEND_IMAGE=$2"; echo "PVIZ_FRONTEND_IMAGE=$3"; echo "PVIZ_MCP_IMAGE=$M"; echo "PVIZ_CADDY_IMAGE=$C"
    echo "PVIZ_EXPECT_BACKEND_ID=$(id "$4")"; echo "PVIZ_EXPECT_FRONTEND_ID=$(id "$5")"
    echo "PVIZ_RUNNING_SWEEP_ENABLED=1"; echo "PVIZ_RECONCILER_ENABLED=0"
    echo "PVIZ_API_HEALTH_PATH=$6"; echo "PVIZ_SKIP_REVISION_CHECK=$7"
    shift 8; for l in "$@"; do echo "$l"; done; } > "$f"
}
R=$BASE/releases
manifest "$R/r1.env" rehearsal-r1 "$P_B" "$P_F" "$PREV_B" "$PREV_F" /live 1 unknown
manifest "$R/r2.env" rehearsal-r2 "$R_B" "$R_F" "$RC_B" "$RC_F" /health/ready 0 "$RC_SHA"
manifest "$R/bad-id.env" rehearsal-bad-id "$R_B" "$R_F" "$PREV_B" "$RC_F" /health/ready 0 "$RC_SHA"
manifest "$R/bad-tag.env" rehearsal-bad-tag "$REG/pviz-api:rehearsal" "$R_F" "$RC_B" "$RC_F" /health/ready 0 "$RC_SHA"
manifest "$R/replay.env" rehearsal-replay "$R_B" "$R_F" "$RC_B" "$RC_F" /health/ready 0 "$RC_SHA"
sed -i 's/^PVIZ_RECONCILER_ENABLED=0$/PVIZ_RECONCILER_ENABLED=1/' "$R/replay.env"
manifest "$R/missing.env" rehearsal-missing "$REG/pviz-api@sha256:$(printf '0%.0s' {1..64})" "$R_F" "$RC_B" "$RC_F" /health/ready 0 "$RC_SHA"
cp "$R"/*.env "$OUT/"

export PVIZ_DEPLOY_BASE=$BASE PVIZ_COMPOSE_FILES=docker-compose.yml:rehearsal.override.yml
export PVIZ_COMPOSE_PROJECT=pviz-rehearsal PVIZ_SKIP_CDN=1 MIN_FREE_GB=5 DRAIN_TIMEOUT_S=120
export PVIZ_SMOKE_SITE_URL=http://site.localhost:18080/
export PVIZ_SMOKE_API_URL=http://api.localhost:18080/api/slices/capabilities
export PVIZ_SMOKE_MCP_URL=http://mcp.localhost:18080/health
export PVIZ_SMOKE_CURL_ARGS="--resolve site.localhost:18080:127.0.0.1 --resolve api.localhost:18080:127.0.0.1 --resolve mcp.localhost:18080:127.0.0.1"
D="bash $BASE/deploy/deploy.sh"
DC=(docker compose -p pviz-rehearsal --env-file "$R/current.env" -f "$BASE/deploy/docker-compose.yml" -f "$BASE/deploy/rehearsal.override.yml")
edge() { curl -s -o /dev/null -w '%{http_code}' --max-time 10 --resolve "$1:18080:127.0.0.1" "http://$1:18080$2"; }
running_ids() { for s in api worker worker_slice worker_llm worker_llm_export frontend; do docker inspect -f '{{.Image}}' "$("${DC[@]}" ps -q "$s" | head -1)" 2>/dev/null; done | sort -u | tr '\n' ' '; }
step() {  # name expected-rc command...
  local n=$1 want=$2; shift 2
  "$@" >> "$LOG" 2>&1; local rc=$?
  result "$n" "rc=$rc expected=$want $([ "$rc" = "$want" ] && echo PASS || echo FAIL)"
}

# ---- 0. pre-flight check mode ----
step check_rc_registry_access 0 $D --check "$R/r2.env"
step check_missing_image_denied 1 $D --check "$R/missing.env"

# ---- 1. first deployment: "current production" (with MCP and edge) ----
PVIZ_BACKUP_CONFIRMED=rehearsal-r1 step deploy_r1_first 0 $D --with-mcp --with-edge "$R/r1.env"
result r1_running_images "$(running_ids)"
result r1_edge_internal_404 "$(edge api.localhost /internal/llm-report)"
result r1_edge_health_404 "$(edge api.localhost /health)/$(edge api.localhost /health/ready)"

# ---- 2. upgrade to the release candidate ----
step deploy_r2_missing_backup_refused 1 $D "$R/r2.env"
PVIZ_BACKUP_CONFIRMED=rehearsal-r2 step deploy_r2_upgrade 0 $D "$R/r2.env"
result r2_running_images "$(running_ids)"
result r2_ready_internal "$("${DC[@]}" exec -T api curl -s -o /dev/null -w '%{http_code}' http://localhost:8000/health/ready)"
result r2_edge_internal_404 "$(edge api.localhost /internal/llm-report)"
result r2_edge_health_404 "$(edge api.localhost /health)/$(edge api.localhost /health/ready)"
result r2_git_sha_env "$("${DC[@]}" exec -T api printenv PVIZ_GIT_SHA)"
result r2_worker_recovery_line "$("${DC[@]}" logs worker 2>&1 | grep -m1 -o 'running-job sweep [a-z]*.*queued pass [a-z]*')"
PVIZ_DEPLOY_BASE=$BASE bash "$BASE/deploy/ops/release_identity.sh" > "$OUT/identity-r2.txt" 2>&1 || true

# ---- 3. refusals (nothing may change) ----
before=$(running_ids)
PVIZ_BACKUP_CONFIRMED=rehearsal-bad-id step refuse_wrong_image_id 1 $D "$R/bad-id.env"
step refuse_tag_not_digest 2 $D "$R/bad-tag.env"
PVIZ_BACKUP_CONFIRMED=rehearsal-replay step refuse_unreviewed_backlog_replay 1 $D "$R/replay.env"
result refusals_changed_nothing "$([ "$(running_ids)" = "$before" ] && echo PASS || echo FAIL)"

# ---- 4. rollback to r1, then roll forward to r2 ----
step rollback_to_r1 0 $D --rollback
result after_rollback_images "$(running_ids)"
result after_rollback_current "$(basename "$(readlink -f "$R/current.env")") previous=$(basename "$(readlink -f "$R/previous.env")")"
PVIZ_DEPLOY_BASE=$BASE bash "$BASE/deploy/ops/release_identity.sh" > "$OUT/identity-after-rollback.txt" 2>&1 || true
PVIZ_BACKUP_CONFIRMED=rehearsal-r2 step roll_forward_r2 0 $D "$R/r2.env"
result after_roll_forward_images "$(running_ids)"
result after_roll_forward_current "$(basename "$(readlink -f "$R/current.env")") previous=$(basename "$(readlink -f "$R/previous.env")")"
PVIZ_DEPLOY_BASE=$BASE bash "$BASE/deploy/ops/release_identity.sh" > "$OUT/identity-final.txt" 2>&1 || true
result expected_ids "prev_backend=$(id "$PREV_B") rc_backend=$(id "$RC_B")"

# ---- records, then teardown (rehearsal resources only) ----
cp "$R"/*.log "$R"/*.json "$OUT/" 2>/dev/null || true
"${DC[@]}" down >> "$LOG" 2>&1
docker volume rm pviz-rehearsal_caddy_data pviz-rehearsal_caddy_config >> "$LOG" 2>&1 || true
docker rm -f pviz-rehearsal-registry >> "$LOG" 2>&1
docker exec pviz-local-db-1 psql -U pviz -d pvizdb -qc "DROP DATABASE IF EXISTS pviz_rehearsal" >> "$LOG" 2>&1
docker exec pviz-local-valkey-1 valkey-cli -a pviz-local-valkey-password --no-auth-warning -n 1 FLUSHDB >> "$LOG" 2>&1
say "rehearsal finished; teardown done (remove $BASE)"
