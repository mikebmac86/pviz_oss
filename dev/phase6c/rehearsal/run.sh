#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase6c/rehearsal/run.sh - Phase 6C deployment rehearsal (Stage D), local only.
#
# Stands up a "current production" from the live-model compose file with images built from
# main (the code production runs: backend/frontend ae96c66, MCP 3801610), pulled by mutable
# :main tags from a throwaway registry, then runs the operator procedure against it:
#   preflight probes (inventory, compare, Caddy config incl. a stale bind mount, public
#   edge, legacy compatibility, backlog review) -> preserve the running images -> refusals
#   (missing internal key, reference engine, unreviewed replay, tag, wrong image ID) ->
#   upgrade to the release candidate over the live topology -> registry outage AND the old
#   images deleted -> rollback from the archives -> roll forward -> MCP-only release and
#   its rollback. Counts Cloudflare purge / warm calls through a curl shim (no network).
#
# usage: run.sh BASE OUT_DIR   (BASE must not exist; removed by the caller afterwards)
set -uo pipefail
BASE=${1:?}; OUT=${2:?}
[ -e "$BASE" ] && { echo "$BASE exists" >&2; exit 2; }
REPO="$(cd "$(dirname "$0")/../../.." && pwd)"
HERE="$REPO/dev/phase6c/rehearsal"
export REG=127.0.0.1:5005
RC_SHA=08823e7d766243691ee7148df039acaf2d4ced1f
OLD_B=pviz-standin/backend:ae96c66 OLD_F=pviz-standin/frontend:ae96c66 OLD_M=pviz-standin/mcp:3801610
RC_B=pviz-rc/backend:08823e7d7662 RC_F=pviz-rc/frontend:08823e7d7662 RC_M=pviz-rc/mcp:18e44693cb32
mkdir -p "$OUT"
LOG=$OUT/rehearsal.log; : > "$LOG"
RESULTS=$OUT/results.txt; : > "$RESULTS"
say() { echo "[$(date -u +%T)] $*" | tee -a "$LOG"; }
nfail=0
result() { printf '%-50s %s\n' "$1" "$2" | tee -a "$RESULTS"; case "$2" in FAIL*) nfail=$((nfail + 1)) ;; esac; }
check() { [ "$2" = "$3" ] && result "$1" "PASS ($2)" || result "$1" "FAIL (got $2, want $3)"; }
id() { docker image inspect -f '{{.Id}}' "$1" 2>/dev/null; }

bash "$REPO/dev/phase6b/rehearsal/prepare.sh" "$BASE" >> "$LOG" 2>&1 || { say "prepare failed"; exit 1; }
D_DIR=$BASE/deploy R=$BASE/releases
# A fresh rehearsal-only internal key (48 hex), never printed.
sed -i '/^PVIZ_INTERNAL_API_KEY=/d' "$BASE/env/prod.env"
echo "PVIZ_INTERNAL_API_KEY=$(openssl rand -hex 24)" >> "$BASE/env/prod.env"
cp -p "$BASE/env/prod.env" "$BASE/env/prod.env.with-key"
# Live Caddyfile: the model without the PROPOSED trusted-proxy block (not live yet).
mkdir -p "$D_DIR/caddy-live" "$D_DIR/Caddyfile.mcp"
sed '/^\tservers {/,/^\t}/d' "$D_DIR/caddy-rehearsal/Caddyfile" > "$D_DIR/caddy-live/Caddyfile"
cp "$HERE/live-model.yml" "$D_DIR/"
# Cloudflare: a dummy credential file and a curl shim that records purge calls (no network).
printf 'CF_TOKEN=rehearsal-not-a-token\nCF_ZONE_ID=rehearsal-zone\n' > "$BASE/env/deploy-cloudflare.env"; chmod 600 "$BASE/env/deploy-cloudflare.env"
mkdir -p "$BASE/shim"; REAL_CURL=$(command -v curl)
cat > "$BASE/shim/curl" <<EOF
#!/bin/sh
for a in "\$@"; do case "\$a" in https://api.cloudflare.com/*) echo "PURGE \$a" >> "$BASE/cdn-calls.log"; exit 0 ;; esac; done
exec $REAL_CURL "\$@"
EOF
chmod +x "$BASE/shim/curl"
printf '#!/bin/sh\necho WARM >> "%s/cdn-calls.log"\n' "$BASE" > "$D_DIR/warm-cache.sh"; chmod +x "$D_DIR/warm-cache.sh"
: > "$BASE/cdn-calls.log"
purges() { grep -c '^PURGE' "$BASE/cdn-calls.log"; }
warms() { grep -c '^WARM' "$BASE/cdn-calls.log"; }

# ---- throwaway registry; "production" images by mutable tags, release images by digest ----
docker run -d --name pviz-rehearsal-registry -p 127.0.0.1:5005:5000 registry:2 >> "$LOG" 2>&1; sleep 3
printf 'FROM caddy:2\n' | docker build -q -t pviz-rehearsal/caddy:local - >> "$LOG" 2>&1
pushtag() { docker tag "$1" "$REG/$2" && docker push -q "$REG/$2" >/dev/null; }
digest() { docker image inspect -f '{{range .RepoDigests}}{{println .}}{{end}}' "$REG/$1" | grep "^$REG/${1%%:*}@" | head -1; }
pushtag "$OLD_B" pviz-api:main; pushtag "$OLD_B" pviz-worker:main; pushtag "$OLD_F" pviz-frontend:main
pushtag "$OLD_M" pviz-mcp-server:main; pushtag pviz-rehearsal/caddy:local caddy:2
pushtag "$RC_B" pviz-api:rc; pushtag "$RC_F" pviz-frontend:rc; pushtag "$RC_M" pviz-mcp-server:rc
RCB_REF=$(digest pviz-api:rc) RCF_REF=$(digest pviz-frontend:rc) RCM_REF=$(digest pviz-mcp-server:rc)
OLD_B_ID=$(id "$OLD_B") OLD_F_ID=$(id "$OLD_F") OLD_M_ID=$(id "$OLD_M") CADDY_ID=$(id pviz-rehearsal/caddy:local)
say "release refs: $RCB_REF $RCF_REF $RCM_REF"
say "old ids: backend=$OLD_B_ID frontend=$OLD_F_ID mcp=$OLD_M_ID caddy=$CADDY_ID"

DC_LIVE=(docker compose -p pviz-rehearsal -f "$D_DIR/live-model.yml")
DC=(docker compose -p pviz-rehearsal --env-file "$R/rehearsal-r2.env" -f "$D_DIR/docker-compose.yml" -f "$D_DIR/rehearsal.override.yml")
export PVIZ_DEPLOY_BASE=$BASE PVIZ_COMPOSE_FILES=docker-compose.yml:rehearsal.override.yml PVIZ_COMPOSE_PROJECT=pviz-rehearsal
export MIN_FREE_GB=4 DRAIN_TIMEOUT_S=120 PRESERVE_MARGIN_GB=1
export PVIZ_SMOKE_SITE_URL=http://site.localhost:18080/
export PVIZ_SMOKE_API_URL=http://api.localhost:18080/api/slices/capabilities
export PVIZ_SMOKE_MCP_URL=http://mcp.localhost:18080/health
RESOLVE="--resolve site.localhost:18080:127.0.0.1 --resolve api.localhost:18080:127.0.0.1 --resolve mcp.localhost:18080:127.0.0.1"
export PVIZ_SMOKE_CURL_ARGS=$RESOLVE
unset PVIZ_SKIP_CDN
D=(env PATH="$BASE/shim:$PATH" bash "$D_DIR/deploy.sh")
step() {  # name expected-rc command...
  local n=$1 want=$2; shift 2
  local t0=$SECONDS
  "$@" >> "$LOG" 2>&1; local rc=$?
  check "$n" "rc=$rc" "rc=$want"
  say "$n took $((SECONDS - t0)) s"
}
cid_of() { docker ps -q --filter label=com.docker.compose.project=pviz-rehearsal --filter "label=com.docker.compose.service=$1" | head -1; }
img_of() { docker inspect -f '{{.Image}}' "$(cid_of "$1")" 2>/dev/null; }
containers() { for s in caddy api worker worker_slice worker_llm worker_llm_export frontend pviz-mcp-server; do printf '%s=%s ' "$s" "$(cid_of "$s")"; done; }
edge() { bash "$D_DIR/ops/public_edge_check.sh" http://site.localhost:18080 http://api.localhost:18080 -- $RESOLVE; }

# ---- 1. "current production": the live model, images by :main tag ------------------------
"${DC_LIVE[@]}" up -d >> "$LOG" 2>&1
for _ in $(seq 1 40); do docker exec "$(cid_of api)" curl -fsS http://localhost:8000/live >/dev/null 2>&1 && break; sleep 3; done
sleep 15
result live_model_images "$(for s in api worker worker_slice worker_llm worker_llm_export frontend pviz-mcp-server caddy; do img_of "$s" | cut -c8-19; done | sort | uniq -c | tr -s ' \n' ' ')"
check live_model_backend_is_main_build "$(img_of api)" "$OLD_B_ID"

# ---- 2. operator preflight probes against it ------------------------------------------------
bash "$D_DIR/ops/legacy_compat_probe.sh" "$(cid_of api)" > "$OUT/legacy-compat.txt" 2>&1
check legacy_compat_probe "$(tail -1 "$OUT/legacy-compat.txt" | cut -d' ' -f1)" "LEGACY_COMPAT=PASS"
docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$(cid_of api)" python - \
  < "$D_DIR/ops/backlog_review.py" > "$OUT/backlog-review-live.json" 2>>"$LOG"
check backlog_review_on_live_image "$(python3 -c "import json; print(json.load(open('$OUT/backlog-review-live.json'))['read_only'])" 2>/dev/null)" "on"
bash "$D_DIR/ops/caddy_config_check.sh" "$(cid_of caddy)" > "$OUT/caddy-config-1.txt" 2>&1
check caddy_config_initial "$(tail -1 "$OUT/caddy-config-1.txt" | cut -d' ' -f1)" "CADDY_CONFIG=PASS"
# An editor that replaces the file (new inode): the container keeps the old file.
cp "$D_DIR/caddy-live/Caddyfile" "$BASE/Caddyfile.orig"
cp "$D_DIR/caddy-live/Caddyfile" "$D_DIR/caddy-live/Caddyfile.new"; echo "# edited" >> "$D_DIR/caddy-live/Caddyfile.new"
mv "$D_DIR/caddy-live/Caddyfile.new" "$D_DIR/caddy-live/Caddyfile"
bash "$D_DIR/ops/caddy_config_check.sh" "$(cid_of caddy)" > "$OUT/caddy-config-2-stale.txt" 2>&1
check caddy_config_detects_stale_bind_mount "$(tail -1 "$OUT/caddy-config-2-stale.txt" | cut -d' ' -f1)" "CADDY_CONFIG=FAIL"
cp "$BASE/Caddyfile.orig" "$D_DIR/caddy-live/Caddyfile"
"${DC_LIVE[@]}" up -d --no-deps --force-recreate caddy >> "$LOG" 2>&1; sleep 3
bash "$D_DIR/ops/caddy_config_check.sh" "$(cid_of caddy)" > "$OUT/caddy-config-3.txt" 2>&1
check caddy_config_after_recreate "$(tail -1 "$OUT/caddy-config-3.txt" | cut -d' ' -f1)" "CADDY_CONFIG=PASS"
edge > "$OUT/edge-live.txt" 2>&1
check public_edge_live_model "$(tail -1 "$OUT/edge-live.txt" | cut -d' ' -f1)" "PUBLIC_EDGE=PASS"
# legacy dependency probe: an unreachable database fails the gate, without details
probe_out=$(docker run --rm --network pviz-local_pviz-internal -e DATABASE_URL=postgresql+psycopg://nouser:nopass@db:5432/no_such_db \
  -e REDIS_URL=redis://valkey:6379/0 --entrypoint timeout "$OLD_B_ID" 30 python -c '
import sys
try:
    from sqlalchemy import text
    from db import engine
    with engine.connect() as c:
        c.execute(text("SELECT 1"))
except Exception as e:
    print("dependency check failed:", type(e).__name__); sys.exit(1)
print("ok")' 2>/dev/null | tail -1)
check legacy_probe_fails_closed "$probe_out" "dependency check failed: OperationalError"

bash "$D_DIR/ops/live_inventory.sh" > "$OUT/live-inventory.json" 2>>"$LOG"
check live_inventory_json "$(python3 -c "import json; d=json.load(open('$OUT/live-inventory.json')); print(len(d['containers']))" 2>&1)" "8"
check live_inventory_no_values "$(grep -c -E "$(grep -E '^PVIZ_INTERNAL_API_KEY=' "$BASE/env/prod.env" | cut -d= -f2)|rehearsal-not-a-token" "$OUT/live-inventory.json")" "0"

# The consolidated read-only collector (D1), local URLs, no registry contact.
PVIZ_EDGE_CHECK_ARGS="http://site.localhost:18080 http://api.localhost:18080 -- $RESOLVE" PVIZ_SKIP_GHCR_CHECK=1 \
  bash "$D_DIR/ops/preflight_collect.sh" "$OUT/preflight-collect" > "$OUT/preflight-collect.out" 2>&1
check preflight_collect_secret_scan "$(tail -1 "$OUT/preflight-collect.out")" "secret-pattern scan: clean"
check preflight_collect_no_key_value "$(grep -rc "$(grep -E '^PVIZ_INTERNAL_API_KEY=' "$BASE/env/prod.env" | cut -d= -f2)" "$OUT/preflight-collect" | awk -F: '{s+=$NF} END {print s+0}')" "0"
check preflight_collect_internal_key_set "$(grep -c '^PVIZ_INTERNAL_API_KEY=SET' "$OUT/preflight-collect/b-credential-hygiene.txt")" "1"

# ---- 3. preserve the running images (operator procedure) -----------------------------------
step preserve_running_images 0 bash "$D_DIR/ops/preserve_running_images.sh" --register-current
R0=$(readlink -f "$R/current.env")
cp "$R0" "$OUT/"; cp "$BASE"/images/inventory-*.txt "$OUT/" 2>/dev/null
result preserved_manifest "$(basename "$R0")"
check preserved_backend_id "$(sed -n 's/^PVIZ_EXPECT_BACKEND_ID=//p' "$R0")" "$OLD_B_ID"
check preserved_mcp_id "$(sed -n 's/^PVIZ_EXPECT_MCP_ID=//p' "$R0")" "$OLD_M_ID"
result archives "$(cd "$BASE/images" && ls -1 *.tar.gz | while read -r a; do printf '%s(%s) ' "$a" "$(du -h "$a" | cut -f1)"; done)"

# ---- 4. release manifests ----------------------------------------------------------------------
manifest() {  # file id backend-ref frontend-ref [extra lines]
  local f=$1 i=$2 b=$3 fr=$4; shift 4
  { echo "PVIZ_RELEASE_ID=$i"; echo "PVIZ_RELEASE_GIT_SHA=$RC_SHA"
    echo "PVIZ_BACKEND_IMAGE=$b"; echo "PVIZ_FRONTEND_IMAGE=$fr"
    echo "PVIZ_EXPECT_BACKEND_ID=auto"; echo "PVIZ_EXPECT_FRONTEND_ID=auto"
    # MCP and Caddy stay on the preserved running images in the application release.
    grep -E '^PVIZ_(MCP|CADDY)_(IMAGE|ARCHIVE)=|^PVIZ_EXPECT_(MCP|CADDY)_ID=' "$R0"
    echo "PVIZ_RUNNING_SWEEP_ENABLED=1"; echo "PVIZ_RECONCILER_ENABLED=0"
    echo "PVIZ_API_HEALTH_PATH=/health/ready"; echo "PVIZ_SKIP_REVISION_CHECK=0"
    for l in "$@"; do echo "$l"; done; } > "$f"
}
manifest "$R/rehearsal-r2.env" rehearsal-r2 "$RCB_REF" "$RCF_REF"
manifest "$R/rehearsal-replay.env" rehearsal-replay "$RCB_REF" "$RCF_REF"
sed -i 's/^PVIZ_RECONCILER_ENABLED=0$/PVIZ_RECONCILER_ENABLED=1/' "$R/rehearsal-replay.env"
manifest "$R/rehearsal-tag.env" rehearsal-tag "$REG/pviz-api:rc" "$RCF_REF"
manifest "$R/rehearsal-bad-id.env" rehearsal-bad-id "$RCB_REF" "$RCF_REF"
sed -i "s/^PVIZ_EXPECT_BACKEND_ID=auto$/PVIZ_EXPECT_BACKEND_ID=$OLD_B_ID/" "$R/rehearsal-bad-id.env"
manifest "$R/rehearsal-r3-mcp.env" rehearsal-r3-mcp "$RCB_REF" "$RCF_REF"
sed -i "/^PVIZ_MCP_ARCHIVE=/d; s#^PVIZ_MCP_IMAGE=.*#PVIZ_MCP_IMAGE=$RCM_REF#; s#^PVIZ_EXPECT_MCP_ID=.*#PVIZ_EXPECT_MCP_ID=auto#" "$R/rehearsal-r3-mcp.env"
cp "$R"/rehearsal-*.env "$OUT/"

python3 "$D_DIR/ops/compare_live.py" "$OUT/live-inventory.json" --render "$D_DIR" "$R/rehearsal-r2.env" docker-compose.yml:rehearsal.override.yml \
  > "$OUT/compare-live.md" 2>>"$LOG"
result compare_live "$(tail -1 "$OUT/compare-live.md")"

# ---- 5. check mode and refusals: nothing may change -------------------------------------------
before=$(containers)
step check_r2 0 "${D[@]}" --check "$R/rehearsal-r2.env"
cp -p "$BASE/env/prod.env" "$BASE/env/prod.env.keep"; sed -i '/^PVIZ_INTERNAL_API_KEY=/d' "$BASE/env/prod.env"
step check_refuses_missing_internal_key 1 "${D[@]}" --check "$R/rehearsal-r2.env"
PVIZ_BACKUP_CONFIRMED=rehearsal-r2 step deploy_refuses_missing_internal_key 1 "${D[@]}" "$R/rehearsal-r2.env"
cp -p "$BASE/env/prod.env.keep" "$BASE/env/prod.env"
PVIZ_BACKUP_CONFIRMED=rehearsal-replay step refuse_unreviewed_backlog_replay 1 "${D[@]}" "$R/rehearsal-replay.env"
step refuse_tag_not_digest 2 "${D[@]}" "$R/rehearsal-tag.env"
step refuse_missing_backup_confirmation 1 "${D[@]}" "$R/rehearsal-r2.env"
PVIZ_BACKUP_CONFIRMED=rehearsal-bad-id step refuse_wrong_image_id 1 "${D[@]}" "$R/rehearsal-bad-id.env"
check refusals_changed_nothing "$(containers)" "$before"
check cdn_calls_after_check_and_refusals "$(purges)/$(warms)" "0/0"

# ---- 6. upgrade to the release candidate over the live topology --------------------------------
live_caddy=$(cid_of caddy) live_mcp=$(cid_of pviz-mcp-server)
PVIZ_BACKUP_CONFIRMED=rehearsal-r2 step deploy_r2_over_live_topology 0 "${D[@]}" "$R/rehearsal-r2.env"
check r2_backend_image "$(img_of api)" "$(id "$RC_B")"
check r2_frontend_image "$(img_of frontend)" "$(id "$RC_F")"
check r2_all_backend_same_image "$(for s in api worker worker_slice worker_llm worker_llm_export; do img_of "$s"; done | sort -u | wc -l)" "1"
check r2_caddy_not_recreated "$(cid_of caddy)" "$live_caddy"
check r2_mcp_not_recreated "$(cid_of pviz-mcp-server)" "$live_mcp"
check r2_container_count "$(docker ps -q --filter label=com.docker.compose.project=pviz-rehearsal | wc -l)" "8"
check r2_engines "$(docker exec "$(cid_of worker)" printenv PVIZ_ANALYZER_ENGINE)/$(docker exec "$(cid_of api)" printenv PVIZ_SLICER_ENGINE)/$(docker exec "$(cid_of worker_slice)" printenv PVIZ_SLICER_ENGINE)" "legacy/legacy/legacy"
check r2_worker_recovery "$(docker logs "$(cid_of worker)" 2>&1 | grep -m1 -o 'running-job sweep [a-z]*.*queued pass [a-z]*' | sed -E 's/ \(grace[^)]*\)//')" "running-job sweep on; queued pass off"
check r2_internal_key_gate_logged "$(grep -c 'internal API key: enforced by api and accepted from worker_llm_export' "$R"/rehearsal-r2.*.deploy.log | awk -F: '{s+=$NF} END {print (s>0)?"yes":"no"}')" "yes"
check r2_ready_internal "$(docker exec "$(cid_of api)" curl -s -o /dev/null -w '%{http_code}' http://localhost:8000/health/ready)" "200"
edge > "$OUT/edge-r2.txt" 2>&1
check r2_public_edge "$(tail -1 "$OUT/edge-r2.txt" | cut -d' ' -f1)" "PUBLIC_EDGE=PASS"
bash "$D_DIR/ops/caddy_config_check.sh" "$(cid_of caddy)" > "$OUT/caddy-config-r2.txt" 2>&1
check r2_caddy_config "$(tail -1 "$OUT/caddy-config-r2.txt" | cut -d' ' -f1)" "CADDY_CONFIG=PASS"
check r2_manifests "$(basename "$(readlink -f "$R/current.env")") previous=$(basename "$(readlink -f "$R/previous.env")")" "rehearsal-r2.env previous=$(basename "$R0")"
check cdn_calls_after_r2 "$(purges)/$(warms)" "1/1"
bash "$D_DIR/ops/release_identity.sh" > "$OUT/identity-r2.txt" 2>&1
check r2_release_identity "$(grep -c MISMATCH "$OUT/identity-r2.txt")/$(grep -c MATCH "$OUT/identity-r2.txt")" "0/8"

# ---- 7. registry outage, old images deleted; rollback from the archives ------------------------
docker stop pviz-rehearsal-registry >> "$LOG" 2>&1
for t in "$REG/pviz-api:main" "$REG/pviz-worker:main" "$REG/pviz-frontend:main" "$REG/pviz-mcp-server:main" "$REG/caddy:2" \
         "$OLD_B" "$OLD_F" "$OLD_M" pviz-rehearsal/caddy:local \
         $(docker images --format '{{.Repository}}:{{.Tag}}' | grep '^pviz-preserved/'); do
  docker rmi "$t" >> "$LOG" 2>&1 || true
done
docker rmi -f "$OLD_B_ID" "$OLD_F_ID" >> "$LOG" 2>&1 || true   # not in use any more: gone entirely
check old_backend_image_deleted "$(id "$OLD_B_ID" >/dev/null && echo present || echo absent)" "absent"
check old_frontend_image_deleted "$(id "$OLD_F_ID" >/dev/null && echo present || echo absent)" "absent"
check registry_unreachable "$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://$REG/v2/ || true)" "000"
step check_rollback_target_from_archives 0 "${D[@]}" --check "$R0"
step rollback_registry_down 0 "${D[@]}" --rollback
check rollback_backend_image "$(img_of api)" "$OLD_B_ID"
check rollback_frontend_image "$(img_of frontend)" "$OLD_F_ID"
check rollback_all_backend_same_image "$(for s in api worker worker_slice worker_llm worker_llm_export; do img_of "$s"; done | sort -u | wc -l)" "1"
check rollback_loaded_from_archive "$(grep -c 'loaded from the verified archive' "$(ls "$R"/prod-preserved-*.deploy.log | sort | tail -1)")" "2"
check rollback_legacy_gate "$(grep -c 'api ready (/live; database and Valkey reachable)' "$(ls "$R"/prod-preserved-*.deploy.log | sort | tail -1)")" "1"
check rollback_caddy_not_recreated "$(cid_of caddy)" "$live_caddy"
check rollback_mcp_not_recreated "$(cid_of pviz-mcp-server)" "$live_mcp"
edge > "$OUT/edge-rollback.txt" 2>&1
check rollback_public_edge "$(tail -1 "$OUT/edge-rollback.txt" | cut -d' ' -f1)" "PUBLIC_EDGE=PASS"
check rollback_manifests "$(basename "$(readlink -f "$R/current.env")") previous=$(basename "$(readlink -f "$R/previous.env")")" "$(basename "$R0") previous=rehearsal-r2.env"
check cdn_calls_after_rollback "$(purges)/$(warms)" "2/2"
bash "$D_DIR/ops/release_identity.sh" > "$OUT/identity-rollback.txt" 2>&1
check rollback_release_identity "$(grep -c MISMATCH "$OUT/identity-rollback.txt")/$(grep -c MATCH "$OUT/identity-rollback.txt")" "0/8"

# ---- 8. roll forward with the registry still down ------------------------------------------------
PVIZ_BACKUP_CONFIRMED=rehearsal-r2 step roll_forward_registry_down 0 "${D[@]}" "$R/rehearsal-r2.env"
check roll_forward_backend_image "$(img_of api)" "$(id "$RC_B")"
check cdn_calls_after_roll_forward "$(purges)/$(warms)" "3/3"

# ---- 9. MCP release in its own window, and its rollback ----------------------------------------
app_before=$(for s in caddy api worker worker_slice worker_llm worker_llm_export frontend; do cid_of "$s"; done | tr '\n' ' ')
step check_mcp_only 0 "${D[@]}" --check --mcp-only "$R/rehearsal-r3-mcp.env"
step deploy_mcp_only 0 "${D[@]}" --mcp-only "$R/rehearsal-r3-mcp.env"
check mcp_only_mcp_image "$(img_of pviz-mcp-server)" "$(id "$RC_M")"
check mcp_only_app_untouched "$(for s in caddy api worker worker_slice worker_llm worker_llm_export frontend; do cid_of "$s"; done | tr '\n' ' ')" "$app_before"
check cdn_calls_after_mcp_only "$(purges)/$(warms)" "3/3"
docker rmi -f "$OLD_M_ID" >> "$LOG" 2>&1 || true    # no longer in use: the MCP rollback must load the archive
check old_mcp_image_deleted "$(id "$OLD_M_ID" >/dev/null && echo present || echo absent)" "absent"
step rollback_mcp_only 0 "${D[@]}" --rollback --mcp-only
check mcp_rollback_image "$(img_of pviz-mcp-server)" "$OLD_M_ID"
check mcp_rollback_app_untouched "$(for s in caddy api worker worker_slice worker_llm worker_llm_export frontend; do cid_of "$s"; done | tr '\n' ' ')" "$app_before"
check mcp_rollback_loaded_from_archive "$(grep -c 'PVIZ_MCP_IMAGE: loaded from the verified archive' "$(ls "$R"/rehearsal-r2.*.deploy.log | sort | tail -1)")" "1"
edge > "$OUT/edge-final.txt" 2>&1
check final_public_edge "$(tail -1 "$OUT/edge-final.txt" | cut -d' ' -f1)" "PUBLIC_EDGE=PASS"
bash "$D_DIR/ops/release_identity.sh" > "$OUT/identity-final.txt" 2>&1
check final_release_identity "$(grep -c MISMATCH "$OUT/identity-final.txt")/$(grep -c MATCH "$OUT/identity-final.txt")" "0/8"

# ---- records; teardown (rehearsal resources only) ---------------------------------------------------
cp -p "$R"/*.log "$R"/*.json "$R"/*.txt "$OUT/" 2>/dev/null || true
cp "$BASE/cdn-calls.log" "$OUT/"
"${DC[@]}" down >> "$LOG" 2>&1
docker volume rm pviz-rehearsal_caddy_data pviz-rehearsal_caddy_config >> "$LOG" 2>&1 || true
docker rm -f pviz-rehearsal-registry >> "$LOG" 2>&1
docker exec pviz-local-db-1 psql -U pviz -d pvizdb -qc "DROP DATABASE IF EXISTS pviz_rehearsal" >> "$LOG" 2>&1
docker exec pviz-local-valkey-1 valkey-cli -a pviz-local-valkey-password --no-auth-warning -n 1 FLUSHDB >> "$LOG" 2>&1
for t in $(docker images --format '{{.Repository}}:{{.Tag}}' | grep -E "^(pviz-preserved/|$REG/)"); do docker rmi "$t" >> "$LOG" 2>&1 || true; done
echo "PHASE6C_REHEARSAL=$([ "$nfail" = 0 ] && echo PASS || echo FAIL) ($nfail failed)" | tee -a "$RESULTS"
say "rehearsal finished; teardown done (remove $BASE)"
