#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/preflight_collect.sh - one read-only run on the droplet that collects the
# Phase 6C live evidence into a directory to hand back (sanitized: statuses, names,
# hashes, versions, counts; never a secret value, URL credential or customer identity).
#
# Changes nothing: no pull (registry checks read manifests only), no restart, no reload,
# no write outside OUT_DIR. The database is read in a read-only transaction.
#
# usage (as the deploy user, from the live deploy directory, with the Phase 6C deploy/ops
#        files copied next to it, e.g. into /home/pviz/pviz/preflight-ops/):
#   bash preflight_collect.sh OUT_DIR
set -uo pipefail
OUT=${1:?usage: $0 OUT_DIR}
HERE=$(cd "$(dirname "$0")" && pwd)
BASE=${PVIZ_DEPLOY_BASE:-/home/pviz/pviz}
mkdir -p "$OUT"; chmod 700 "$OUT"
c() { docker ps --filter "label=com.docker.compose.service=$1" --format '{{.Names}}' | head -1; }
API=$(c api) CADDY=$(c caddy) MCP=$(c pviz-mcp-server) EXPORT=$(c worker_llm_export)
run() { local n=$1; shift; { echo "\$ $*"; "$@"; echo "rc=$?"; } > "$OUT/$n.txt" 2>&1; echo "$n: $(tail -2 "$OUT/$n.txt" | head -1)"; }

# A. baseline: services, images, store, host capacity
{
  date -u
  echo "docker $(docker version -f '{{.Server.Version}}'); storage $(docker info -f '{{.Driver}}'); image store: $(docker info -f '{{range .DriverStatus}}{{if eq (index . 0) "driver-type"}}{{index . 1}}{{end}}{{end}}')"
  docker ps --format '{{.Names}}\t{{.Status}}\t{{.Image}}'
  for n in $(docker ps --format '{{.Names}}'); do docker inspect -f "$n image={{.Image}} restarts={{.RestartCount}} oom={{.State.OOMKilled}} started={{.State.StartedAt}}" "$n"; done
  df -h /; free -m; docker system df
} > "$OUT/a-baseline.txt" 2>&1; echo "a-baseline: written"
bash "$HERE/live_inventory.sh" > "$OUT/a-live-inventory.json" 2>"$OUT/a-live-inventory.err"; echo "a-live-inventory: rc=$?"
run a-legacy-compat bash "$HERE/legacy_compat_probe.sh" "$API"
run a-caddy-config bash "$HERE/caddy_config_check.sh" "$CADDY"
# PVIZ_EDGE_CHECK_ARGS overrides the production URLs (local rehearsal only).
read -r -a EDGE_ARGS <<<"${PVIZ_EDGE_CHECK_ARGS:-}"
run a-public-edge bash "$HERE/public_edge_check.sh" "${EDGE_ARGS[@]}"

# B. prerequisites
if [ "${PVIZ_SKIP_GHCR_CHECK:-0}" = 1 ]; then
  echo "skipped (PVIZ_SKIP_GHCR_CHECK=1, local rehearsal)" > "$OUT/b-ghcr-access.txt"; echo "b-ghcr-access: skipped"
else
  run b-ghcr-access bash "$HERE/ghcr_access_check.sh" ghcr.io/mikebmac86/pviz-worker:main ghcr.io/mikebmac86/pviz-api:main \
    ghcr.io/mikebmac86/pviz-frontend:main ghcr.io/mikebmac86/pviz-mcp-server:main
fi
{ echo "credential store entries for this user (names only):"
  python3 -c 'import json,os; d=json.load(open(os.path.expanduser("~/.docker/config.json"))); print("auths:", sorted(d.get("auths", {}))); print("credsStore:", d.get("credsStore", "none")); print("credHelpers:", sorted(d.get("credHelpers", {})))' 2>&1
} > "$OUT/b-ghcr-credentials.txt"; echo "b-ghcr-credentials: written"
{ for v in PVIZ_INTERNAL_API_KEY JWT_SECRET_KEY STRIPE_API_KEY PVIZ_STRIPE_WEBHOOK_SECRET GEMINI_API_KEY PVIZ_SMTP_PASSWORD AWS_SECRET_ACCESS_KEY; do
    if grep -q "^$v=." "$BASE/env/prod.env" 2>/dev/null; then echo "$v=SET"; else echo "$v=UNSET"; fi
  done
  stat -c '%a %U:%G %n' "$BASE/env" "$BASE/env/prod.env" /etc/environment "$BASE/deploy/secrets" "$BASE/deploy/secrets/"* 2>&1
  echo "/etc/environment names: $(cut -d= -f1 /etc/environment | paste -sd' ' -)"
  [ -f "$BASE/env/deploy-cloudflare.env" ] && echo "env/deploy-cloudflare.env present" || echo "env/deploy-cloudflare.env absent"
  [ -n "$MCP" ] && docker exec "$MCP" sh -c 'for v in PVIZ_JWT_TOKEN PVIZ_JWT_TOKEN_FILE PVIZ_MCP_ALLOW_ENV_TOKEN MCP_DEBUG_HTTP; do eval "x=\${$v-}"; [ -n "$x" ] && echo "mcp $v=SET" || echo "mcp $v=UNSET"; done'
  [ -n "$EXPORT" ] && docker exec "$EXPORT" sh -c '[ -n "${PVIZ_INTERNAL_API_KEY:-}" ] && echo "worker_llm_export PVIZ_INTERNAL_API_KEY=SET" || echo "worker_llm_export PVIZ_INTERNAL_API_KEY=UNSET"'
} > "$OUT/b-credential-hygiene.txt" 2>&1; echo "b-credential-hygiene: written"
[ -n "$API" ] && docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$API" python - \
  < "$HERE/backlog_review.py" > "$OUT/b-backlog-review.json" 2>"$OUT/b-backlog-review.err"; echo "b-backlog-review: rc=$?"
[ -n "$API" ] && docker exec "$API" sh -c 'cd /app && alembic current 2>/dev/null | grep -oE "^[0-9a-f]{12}( \(head\))?" || echo "no revision recorded (alembic_version empty or not readable)"' > "$OUT/b-alembic.txt" 2>&1; echo "b-alembic: $(cat "$OUT/b-alembic.txt" 2>/dev/null)"
# Data stores: connection strings are never written. Each URL is parsed in memory and only
# derived, non-secret facts are printed: presence, scheme (driver), whether the URL carries
# credentials, TLS mode, and the hosting type. Host names, users, passwords, ports, database
# names and query values (other than sslmode) are not printed.
datastore_facts() {
  local name=$1 line val rest hp host kind creds tls scheme
  line=$(grep -E "^[[:space:]]*(export[[:space:]]+)?$name=" "$BASE/env/prod.env" 2>/dev/null | tail -1) || true
  val=${line#*=}; val=${val%$'\r'}
  case $val in \"*\") val=${val#\"}; val=${val%\"} ;; \'*\') val=${val#\'}; val=${val%\'} ;; esac
  if [ -z "$line" ] || [ -z "$val" ]; then echo "$name: UNSET"; return; fi
  case $val in *://*) ;; *) echo "$name: SET, not a URL (format not reported)"; return ;; esac
  rest=${val#*://}
  case $rest in *@*) creds=yes; hp=${rest##*@} ;; *) creds=no; hp=$rest ;; esac
  hp=${hp%%/*}; hp=${hp%%\?*}; hp=${hp%%#*}
  case $hp in \[*) host=${hp%%]*}]; ;; *) host=${hp%%:*} ;; esac
  case $host in
    *.ondigitalocean.com) kind="managed (DigitalOcean)" ;;
    "") kind="local socket or default host" ;;
    localhost|127.*|\[::1\]) kind="loopback" ;;
    *.*|\[*) kind="external host" ;;
    *) kind="compose service or bare host name" ;;
  esac
  scheme=${val%%://*}
  case $scheme in *[!A-Za-z0-9+.-]*|"") scheme="(unrecognized)" ;; esac
  tls="not set in URL"
  [ "$scheme" = rediss ] && tls="rediss"
  case $val in *sslmode=*) tls="sslmode=$(printf '%s' "${val##*sslmode=}" | sed -E 's/[^a-z-].*//')" ;; esac
  printf '%s: SET, scheme %s, credentials in URL: %s, tls: %s, hosting: %s\n' "$name" "$scheme" "$creds" "$tls" "$kind"
}
{ for v in DATABASE_URL REDIS_URL VALKEY_URL; do datastore_facts "$v"; done; } > "$OUT/b-datastores.txt" 2>&1
# Fail closed: any line outside the fixed format withholds the whole file.
if grep -qvE '^(DATABASE_URL|REDIS_URL|VALKEY_URL): (UNSET|SET, not a URL \(format not reported\)|SET, scheme [A-Za-z0-9+.()-]+, credentials in URL: (yes|no), tls: [A-Za-z =:-]+, hosting: [a-zA-Z ()]+)$' "$OUT/b-datastores.txt"; then
  echo "withheld: unexpected output format" > "$OUT/b-datastores.txt"
fi
echo "b-datastores: $(head -c 60 "$OUT/b-datastores.txt" | head -1 | cut -d, -f1)"
# Valkey and object storage settings through the api container's own clients (no image
# pulls on the droplet; read-only calls; values printed are settings, not credentials).
[ -n "$API" ] && docker exec "$API" python -c '
from jobs_queue import redis_conn
for k in ("maxmemory-policy", "appendonly", "save"):
    try:
        print(k, "=", redis_conn.config_get(k).get(k))
    except Exception as e:
        print(k, "= not readable here (", type(e).__name__, "): check the provider console")
i = redis_conn.info("persistence")
print("rdb_last_bgsave_status =", i.get("rdb_last_bgsave_status"), "; aof_enabled =", i.get("aof_enabled"))
' > "$OUT/b-valkey.txt" 2>&1; echo "b-valkey: $(head -1 "$OUT/b-valkey.txt")"
[ -n "$API" ] && docker exec "$API" python -c '
import os, boto3
s3 = boto3.client("s3", endpoint_url=os.environ.get("PVIZ_S3_ENDPOINT_INTERNAL") or None)
b = os.environ.get("PVIZ_ARTIFACTS_BUCKET")
try:
    print("versioning =", s3.get_bucket_versioning(Bucket=b).get("Status", "never enabled"))
except Exception as e:
    print("versioning = unknown (", type(e).__name__, ")")
try:
    print("lifecycle rules =", [(r.get("ID"), r.get("Status")) for r in s3.get_bucket_lifecycle_configuration(Bucket=b).get("Rules", [])])
except Exception as e:
    print("lifecycle rules = none or not readable (", type(e).__name__, ")")
' > "$OUT/b-storage.txt" 2>&1; echo "b-storage: $(head -1 "$OUT/b-storage.txt")"

echo
echo "Hand back $OUT (review it first: it should contain no secret values)."
# Final check, fail closed: secret-shaped strings or any URL that still carries user-info.
if grep -rlE "sk_live|sk_test|whsec_|AKIA[0-9A-Z]{12}|eyJ[A-Za-z0-9_-]{10,}\.|[A-Za-z][A-Za-z0-9+.-]*://[^<[:space:]\"']*@" "$OUT" 2>/dev/null; then
  echo "WARNING: a secret-shaped string or URL credential was found in the files above; do not share them"; exit 3
fi
echo "secret-pattern scan: clean"
