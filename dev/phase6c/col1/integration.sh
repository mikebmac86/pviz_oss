#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase6c/col1/integration.sh - COL-1 end to end, local only.
#
# Stands up a throwaway production-shaped compose project (pviz-col1): a dedicated Postgres
# and Valkey whose real passwords contain "/", ":", "#", "?", "&", "%" and "@" (URL-encoded
# where the client libraries require it, raw elsewhere: in the Valkey argv and the health
# checks), the release-candidate API serving, the other services as stand-ins with the
# production service names, and Caddy on the model Caddyfile. Then it runs the corrected
# collector (deploy/ops/preflight_collect.sh of this checkout) and, as a negative control, an
# older collector if one is given, and checks:
#   - no synthetic secret, user, database name or fragment in any evidence file;
#   - b-datastores.txt holds only the fixed fields;
#   - read-only: database tuple writes unchanged, Valkey commands limited to reads,
#     no container restarted or created, no image pulled, the deploy/ files unchanged.
#
# usage: integration.sh BASE OUT [OLD_DEPLOY_DIR]   (BASE must not exist; the caller removes it afterwards)
set -uo pipefail
BASE=${1:?}; OUT=${2:?}; OLD=${3:-}
[ -e "$BASE" ] && { echo "$BASE exists" >&2; exit 2; }
REPO="$(cd "$(dirname "$0")/../../.." && pwd)"
P=pviz-col1 PORT=18090
mkdir -p "$OUT" "$BASE"/{deploy,env,releases,logs/caddy}; chmod 700 "$BASE/env"
LOG=$OUT/integration.log; : > "$LOG"; RES=$OUT/results.txt; : > "$RES"
nfail=0
result() { printf '%-55s %s\n' "$1" "$2" | tee -a "$RES"; case "$2" in FAIL*) nfail=$((nfail + 1)) ;; esac; }
check() { [ "$2" = "$3" ] && result "$1" "PASS ($2)" || result "$1" "FAIL (got $2, want $3)"; }

# ---- synthetic credentials (random part per run; never real) -------------------------------
R=$(openssl rand -hex 4)
DB_USER=col1_user_$R DB_NAME=col1_db_$R
DB_PASS="Pw/$R:y%z#q?w&v@x"                   # raw
DB_PASS_URL="Pw/$R:y%25z#q?w&v%40x"           # SQLAlchemy URL form ("%" and "@" encoded)
VK_PASS="Vk/$R@a:b#c?d&e%f"                   # raw, used in the valkey argv
VK_PASS_URL="Vk%2F$R%40a%3Ab%23c%3Fd%26e%25f" # fully encoded (redis-py parses with urllib)

# ---- deploy dir: the reviewed tooling of this checkout + a "live" compose and Caddyfile -------
cp -r "$REPO/deploy/." "$BASE/deploy/"
sed -e 's#^www\.pvizgenerator\.com {#http://www.localhost {#' -e 's#^pvizgenerator\.com {#http://site.localhost {#' \
    -e 's#^api\.pvizgenerator\.com {#http://api.localhost {#' -e 's#^mcp\.pvizgenerator\.com {#http://mcp.localhost {#' \
    -e 's#^:80, :443 {#:80 {#' -e 's#^{$#{\n\tauto_https off#' -e '/cloudflare-trusted/d' \
    "$REPO/deploy/caddy/Caddyfile.model" > "$BASE/deploy/Caddyfile"
python3 -I - "$REPO/dev/docker-compose.local.yml" "$BASE/env/prod.env" "$DB_USER" "$DB_PASS_URL" "$DB_NAME" "$VK_PASS_URL" <<'PY'
import sys, yaml
src, dst, user, pw, db, vk = sys.argv[1:]
env = yaml.safe_load(open(src))["x-backend-env"]
env["DATABASE_URL"] = f"postgresql+psycopg://{user}:{pw}@db:5432/{db}"
env["REDIS_URL"] = env["VALKEY_URL"] = f"redis://default:{vk}@valkey:6379/0"
env["PVIZ_S3_ENDPOINT_INTERNAL"] = "http://no-such-object-store:9000"
env["AWS_MAX_ATTEMPTS"] = "1"
env["PVIZ_API_INTERNAL_URL"] = "http://api:8000"
open(dst, "w").write("\n".join(f"{k}={v}" for k, v in env.items()) + "\n")
PY
chmod 600 "$BASE/env/prod.env"
cat > "$BASE/deploy/docker-compose.yml" <<EOF
# COL-1 test stand-in for the live deployment (local only)
x-backend: &backend
  image: pviz-rc/backend:08823e7d7662
  env_file: ../env/prod.env
  restart: unless-stopped
services:
  db:
    image: postgres:16
    environment: {POSTGRES_USER: "$DB_USER", POSTGRES_DB: "$DB_NAME", POSTGRES_PASSWORD: "$DB_PASS"}
    healthcheck: {test: ["CMD-SHELL", "PGPASSWORD='$DB_PASS' psql -U $DB_USER -h localhost -d $DB_NAME -qtAc 'select 1'"], interval: 3s, retries: 20}
  valkey:
    image: valkey/valkey:8.1
    command: ["valkey-server", "--requirepass", "$VK_PASS", "--appendonly", "yes"]
    healthcheck: {test: ["CMD-SHELL", "valkey-cli -u 'redis://default:$VK_PASS_URL@localhost:6379' ping | grep -q PONG"], interval: 3s, retries: 20}
  api:
    <<: *backend
    command: ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
    depends_on: {db: {condition: service_healthy}, valkey: {condition: service_healthy}}
  worker: {<<: *backend, entrypoint: ["sleep", "infinity"]}
  worker_slice: {<<: *backend, entrypoint: ["sleep", "infinity"]}
  worker_llm: {<<: *backend, entrypoint: ["sleep", "infinity"]}
  worker_llm_export: {<<: *backend, entrypoint: ["sleep", "infinity"]}
  frontend: {image: pviz-rc/frontend:08823e7d7662, entrypoint: ["sleep", "infinity"], restart: unless-stopped}
  pviz-mcp-server: {image: pviz-rc/mcp:18e44693cb32, entrypoint: ["sleep", "infinity"], restart: unless-stopped}
  caddy:
    image: caddy:2
    ports: ["127.0.0.1:$PORT:80"]
    volumes: ["./Caddyfile:/etc/caddy/Caddyfile:ro"]
    restart: unless-stopped
EOF
DC=(docker compose -p "$P" -f "$BASE/deploy/docker-compose.yml")
cleanup() { "${DC[@]}" down -v --remove-orphans >> "$LOG" 2>&1; }  # the caller removes BASE
trap cleanup EXIT

"${DC[@]}" up -d >> "$LOG" 2>&1
cid() { docker ps -q --filter "label=com.docker.compose.project=$P" --filter "label=com.docker.compose.service=$1" | head -1; }
for _ in $(seq 1 60); do docker exec "$(cid api)" curl -fsS http://localhost:8000/live >/dev/null 2>&1 && break; sleep 2; done
# The API creates its tables at start-up; record the schema head as production has it.
docker exec "$(cid api)" sh -c 'cd /app && alembic stamp head' >> "$LOG" 2>&1
check api_live "$(docker exec "$(cid api)" curl -s -o /dev/null -w '%{http_code}' http://localhost:8000/live)" "200"
others=$(docker ps --filter label=com.docker.compose.service=api --format '{{.Names}}' | grep -vc "^$P-")
check only_test_stack_has_service_api "$others" "0"

# ---- read-only baselines ------------------------------------------------------------------
psqlq() { docker exec -e PGPASSWORD="$DB_PASS" "$(cid db)" psql -U "$DB_USER" -h localhost -d "$DB_NAME" -qtAc "$1"; }
writes() { psqlq "SELECT coalesce(sum(n_tup_ins + n_tup_upd + n_tup_del), 0) FROM pg_stat_user_tables"; }
vk() { docker exec "$(cid valkey)" valkey-cli --no-auth-warning -a "$VK_PASS" "$@"; }
state() { for s in api worker worker_slice worker_llm worker_llm_export frontend pviz-mcp-server caddy db valkey; do docker inspect -f "$s {{.Id}} {{.State.StartedAt}} {{.RestartCount}}" "$(cid "$s")"; done; }
sleep 2; W0=$(writes); vk CONFIG RESETSTAT >/dev/null; K0=$(vk DBSIZE); S0=$(state); I0=$(docker images -q --no-trunc | sort | sha256sum)
F0=$(cd "$BASE/deploy" && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum)
N0=$(docker ps -a --filter "label=com.docker.compose.project=$P" -q | wc -l)

# ---- the corrected collector --------------------------------------------------------------
RESOLVE="--resolve site.localhost:$PORT:127.0.0.1 --resolve api.localhost:$PORT:127.0.0.1 --resolve mcp.localhost:$PORT:127.0.0.1"
run_collector() {  # deploy-dir out-dir
  ( cd "$BASE/deploy" && PVIZ_DEPLOY_BASE=$BASE PVIZ_SKIP_GHCR_CHECK=1 \
      PVIZ_EDGE_CHECK_ARGS="http://site.localhost:$PORT http://api.localhost:$PORT -- $RESOLVE" \
      bash "$1/ops/preflight_collect.sh" "$2" ) > "$2.out" 2>&1
  echo "rc=$?" >> "$2.out"
}
vcmds() { vk INFO commandstats | grep -oE '^cmdstat_[a-z|_-]+' | sed 's/cmdstat_//' | sort | paste -sd' '; }
READS='llen|zcount|zcard|config\|get|config\|resetstat|info|ping|hello|client\|setinfo|client\|setname|select|auth|dbsize'

# Pass 1: everything the collector does except the public GETs (edge pointed at a closed port).
( cd "$BASE/deploy" && PVIZ_DEPLOY_BASE=$BASE PVIZ_SKIP_GHCR_CHECK=1 PVIZ_EDGE_CHECK_ARGS="http://127.0.0.1:9 http://127.0.0.1:9 http://127.0.0.1:9" \
    bash "$REPO/deploy/ops/preflight_collect.sh" "$OUT/collect-no-edge" ) > "$OUT/collect-no-edge.out" 2>&1
sleep 3
check pass1_db_tuple_writes_unchanged "$(writes)" "$W0"
cmds=$(vcmds); bad=$(printf '%s\n' $cmds | grep -vxE "$READS" | paste -sd' ')
result pass1_valkey_commands_seen "INFO ($cmds)"
check pass1_valkey_only_read_commands "${bad:-none}" "none"
check pass1_valkey_keyspace_unchanged "$(vk DBSIZE)" "$K0"

# Pass 2: the public GETs alone. They reach the API like any anonymous request; what the
# application itself records for them (e.g. rate-limit counters) is reported, not hidden.
vk CONFIG RESETSTAT >/dev/null; K1=$(vk DBSIZE)
bash "$REPO/deploy/ops/public_edge_check.sh" "http://site.localhost:$PORT" "http://api.localhost:$PORT" -- $RESOLVE > "$OUT/edge-alone.txt" 2>&1
sleep 1
result pass2_edge_valkey_commands "INFO ($(vcmds)); keys $K1 -> $(vk DBSIZE); key name patterns: $(vk --scan | sed -E 's/[0-9a-f]{8,}|[0-9]+(\.[0-9]+){3}|[0-9]+/<n>/g' | sort -u | paste -sd' ')"
check pass2_db_tuple_writes_unchanged "$(writes)" "$W0"

# Pass 3: the full collector, as the operator runs it (evidence and sanitization checks).
run_collector "$REPO/deploy" "$OUT/collect-corrected"
sleep 3
check collector_completed "$(tail -1 "$OUT/collect-corrected.out")" "rc=0"
check collector_secret_scan "$(tail -2 "$OUT/collect-corrected.out" | head -1)" "secret-pattern scan: clean"

# ---- read-only checks over all passes -------------------------------------------------------
check db_tuple_writes_unchanged "$(writes)" "$W0"
check no_container_restarted_or_replaced "$([ "$(state)" = "$S0" ] && echo same || echo changed)" "same"
check no_container_left_behind "$(docker ps -a --filter "label=com.docker.compose.project=$P" -q | wc -l)" "$N0"
check no_image_pulled_or_removed "$([ "$(docker images -q --no-trunc | sort | sha256sum)" = "$I0" ] && echo same || echo changed)" "same"
check deploy_files_unchanged "$([ "$(cd "$BASE/deploy" && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum)" = "$F0" ] && echo same || echo changed)" "same"

# ---- evidence sanitization ----------------------------------------------------------------
leaks() {  # dir -> number of files containing any synthetic secret, user or database name, or a fragment
  local n=0 f
  for f in "$1"/*; do
    python3 -I - "$f" "$DB_PASS" "$DB_PASS_URL" "$VK_PASS" "$VK_PASS_URL" "$DB_USER" "$DB_NAME" "$R" <<'PY' || n=$((n + 1))
import re, sys
text = open(sys.argv[1], errors="replace").read()
for s in sys.argv[2:]:
    for frag in {s, *[p for p in re.split(r"[/@:%?#&]", s) if len(p) >= 6]}:
        if frag in text:
            sys.exit(1)
PY
  done
  echo "$n"
}
check corrected_evidence_secret_free "$(leaks "$OUT/collect-corrected") files" "0 files"
check no_edge_evidence_secret_free "$(leaks "$OUT/collect-no-edge") files" "0 files"
check datastores_fixed_fields_only "$(grep -cvE '^(DATABASE_URL|REDIS_URL|VALKEY_URL): (UNSET|SET, not a URL \(format not reported\)|SET, scheme [A-Za-z0-9+.()-]+, credentials in URL: (yes|no), tls: [A-Za-z =:-]+, hosting: [a-zA-Z ()]+)$' "$OUT/collect-corrected/b-datastores.txt")" "0"
check inventory_json_valid "$(python3 -I -c "import json,sys; d=json.load(open(sys.argv[1])); print(len(d['containers']))" "$OUT/collect-corrected/a-live-inventory.json" 2>&1)" "10"
for f in a-legacy-compat a-caddy-config; do result "$f" "$(tail -2 "$OUT/collect-corrected/$f.txt" | head -1)"; done
result a-public-edge "$(tail -2 "$OUT/collect-corrected/a-public-edge.txt" | head -1) (website and mcp are sleep stand-ins here)"
result b-backlog-review "read_only=$(python3 -I -c "import json,sys; print(json.load(open(sys.argv[1]))['read_only'])" "$OUT/collect-corrected/b-backlog-review.json" 2>&1)"
result b-alembic "$(cat "$OUT/collect-corrected/b-alembic.txt")"
result b-datastores "$(tr '\n' '|' < "$OUT/collect-corrected/b-datastores.txt")"

# ---- negative control: the previous collector on the same stack ---------------------------
if [ -n "$OLD" ]; then
  run_collector "$OLD" "$OUT/collect-previous"
  result previous_collector_files_with_synthetic_secrets "$(leaks "$OUT/collect-previous") files (expected > 0: the COL-1 defect)"
fi

result total "$([ "$nfail" = 0 ] && echo PASS || echo "FAIL ($nfail)")"
echo "COL1_INTEGRATION=$([ "$nfail" = 0 ] && echo PASS || echo FAIL)" | tee -a "$RES"
[ "$nfail" = 0 ]
