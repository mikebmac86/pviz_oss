#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase6b/rehearsal/prepare.sh - lay out a throwaway "droplet" directory for the
# deploy/rollback rehearsal and create its database. Local only.
#
#   BASE/deploy   copy of deploy/ + the rehearsal override and Caddyfile
#   BASE/env      prod.env with the dev stack's dummy values (rehearsal DB / Valkey index)
#   BASE/releases manifests (written by run.sh)
#
# usage: prepare.sh BASE
set -euo pipefail
BASE=${1:?usage: $0 BASE}
REPO="$(cd "$(dirname "$0")/../../.." && pwd)"
HERE="$REPO/dev/phase6b/rehearsal"
mkdir -p "$BASE"/{deploy,env,releases,logs/caddy}
chmod 700 "$BASE/env"
cp -r "$REPO/deploy/." "$BASE/deploy/"
cp "$HERE/rehearsal.override.yml" "$BASE/deploy/"
# The model Caddyfile with local hosts over plain HTTP; everything else unchanged.
mkdir -p "$BASE/deploy/caddy-rehearsal"
sed -e 's#^www\.pvizgenerator\.com {#http://www.localhost {#' \
    -e 's#^pvizgenerator\.com {#http://site.localhost {#' \
    -e 's#^api\.pvizgenerator\.com {#http://api.localhost {#' \
    -e 's#^mcp\.pvizgenerator\.com {#http://mcp.localhost {#' \
    -e 's#redir https://pvizgenerator\.com{uri}#redir http://site.localhost:18080{uri}#' \
    -e 's#^:80, :443 {#:80 {#' \
    -e 's#^{$#{\n\tauto_https off#' \
    "$REPO/deploy/caddy/Caddyfile.model" > "$BASE/deploy/caddy-rehearsal/Caddyfile"
printf '# rehearsal only: documentation ranges (RFC 5737 / RFC 3849), not Cloudflare\ntrusted_proxies static 192.0.2.0/24 2001:db8::/32\n' \
  > "$BASE/deploy/caddy-rehearsal/cloudflare-trusted.caddy"
printf '#!/bin/sh\necho "warm-cache (rehearsal no-op)"\n' > "$BASE/deploy/warm-cache.sh"; chmod +x "$BASE/deploy/warm-cache.sh"

# prod.env: the dev compose's literal dummy backend values, pointed at rehearsal stores.
docker run --rm -v "$REPO/dev:/d:ro" python:3.12-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704 \
  sh -c 'pip -q install pyyaml >/dev/null 2>&1; python - <<PY
import yaml
env = yaml.safe_load(open("/d/docker-compose.local.yml"))["x-backend-env"]
env["DATABASE_URL"] = env["DATABASE_URL"].rsplit("/", 1)[0] + "/pviz_rehearsal"
env["REDIS_URL"] = env["VALKEY_URL"] = env["REDIS_URL"].rsplit("/", 1)[0] + "/1"
env["PVIZ_LLM_QUEUE_PREFIX"] = "pviz-rehearsal:llm"
env["PVIZ_ARTIFACTS_PREFIX"] = "rehearsal-artifacts"
env["PVIZ_LLM_REPORTS_PREFIX"] = "rehearsal-artifacts/llm_reports"
env["PVIZ_API_INTERNAL_URL"] = "http://api:8000"
env["PVIZ_AUTH_MW_FALLBACK_ME"] = "true"
# flags come from the release manifest, not from prod.env (the engine settings were
# removed in P3 and must not reach a container at all)
for k in ("PVIZ_ANALYZER_ENGINE", "PVIZ_SLICER_ENGINE", "PVIZ_RUNNING_SWEEP_ENABLED", "PVIZ_RECONCILER_ENABLED"):
    env.pop(k, None)
print("\n".join(f"{k}={v}" for k, v in env.items()))
PY' > "$BASE/env/prod.env"
chmod 600 "$BASE/env/prod.env"

docker exec pviz-local-db-1 psql -U pviz -d pvizdb -tAc "SELECT 1 FROM pg_database WHERE datname='pviz_rehearsal'" | grep -q 1 \
  || docker exec pviz-local-db-1 psql -U pviz -d pvizdb -qc "CREATE DATABASE pviz_rehearsal"
echo "prepared $BASE"
