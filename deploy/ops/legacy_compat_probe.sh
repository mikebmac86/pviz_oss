#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/legacy_compat_probe.sh - can deploy.sh gate and roll back to the image that
# runs today? Read-only, inside the running api container; prints statuses, versions,
# file presence and the database URL scheme only (no hosts, users or passwords).
#
# Expected for a pre-Phase-6B image: /live 200 and /ready 200 (no database access);
# database SELECT 1 and Valkey PING ok through the image's db / jobs_queue modules (the
# same probe deploy.sh runs); curl and timeout present; the four entrypoint modules
# present. /health is NOT called: on these images it opens a raw connection with the
# wrong driver and its body can include connection details (SEC-12).
#
# usage: legacy_compat_probe.sh [API_CONTAINER]
set -uo pipefail
C=${1:-$(docker ps --filter label=com.docker.compose.service=api --format '{{.Names}}' | head -1)}
[ -n "$C" ] || { echo "no api container"; exit 1; }
fails=0
res() { printf '%-4s %s\n' "$1" "$2"; [ "$1" != FAIL ] || fails=$((fails + 1)); }

for p in /live /ready; do
  code=$(docker exec "$C" curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://localhost:8000$p" 2>/dev/null)
  [ "$code" = 200 ] && res PASS "GET $p -> 200" || res FAIL "GET $p -> ${code:-error}"
done
out=$(docker exec -i "$C" timeout 30 python - <<'PY' 2>&1 | tail -1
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
print("ok")
PY
)
[ "$out" = ok ] && res PASS "database SELECT 1 and Valkey PING via db/jobs_queue" || res FAIL "dependency probe: $out"
docker exec "$C" sh -c 'command -v curl >/dev/null && command -v timeout >/dev/null' \
  && res PASS "curl and timeout present" || res FAIL "curl or timeout missing in the image"
for f in worker_analysis.py worker_slice.py db.py jobs_queue.py ai_wrapper/llm_worker.py ai_wrapper/llm_export_worker.py; do
  docker exec "$C" test -f "/app/$f" && res PASS "/app/$f present" || res FAIL "/app/$f missing"
done
res INFO "versions: $(docker exec "$C" python -c "
import importlib.util as u, sys
def v(m):
    try:
        mod = __import__(m); return getattr(mod, 'VERSION', None) or getattr(mod, '__version__', '?')
    except Exception as e:
        return 'absent'
print('python', sys.version.split()[0], 'stripe', v('stripe'), 'sqlalchemy', v('sqlalchemy'), 'rq', v('rq'),
      'redis', v('redis'), 'fastapi', v('fastapi'), 'psycopg', v('psycopg') if u.find_spec('psycopg') else 'absent',
      'psycopg2', v('psycopg2') if u.find_spec('psycopg2') else 'absent')" 2>&1 | tail -1)"
res INFO "stripe pinned API version: $(docker exec "$C" python -c "import stripe; print(getattr(stripe, 'api_version', None))" 2>&1 | tail -1)"
res INFO "DATABASE_URL scheme: $(docker exec "$C" sh -c 'printf %s "${DATABASE_URL%%://*}"')"
res INFO "image $(docker inspect -f '{{.Image}}' "$C" | cut -c1-19); revision label: $(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$(docker inspect -f '{{.Image}}' "$C")" 2>/dev/null || true)"
res INFO "source hashes (E-I2, matched against Git locally): $(docker exec "$C" sh -c 'cd /app && sha256sum main.py api/jobs.py db.py jobs_queue.py worker_slice.py requirements.txt 2>/dev/null' | awk '{printf "%s=%s ", $2, substr($1, 1, 12)}')"
echo "LEGACY_COMPAT=$([ "$fails" = 0 ] && echo PASS || echo FAIL) ($fails failed)"
[ "$fails" = 0 ]
