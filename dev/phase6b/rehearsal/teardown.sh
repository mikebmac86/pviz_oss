#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase6b/rehearsal/teardown.sh - remove every rehearsal resource (project
# pviz-rehearsal, its registry, database pviz_rehearsal, Valkey DB index 1). Never touches
# the pviz-local dev stack's containers, database pvizdb or Valkey DB index 0.
set -uo pipefail
for c in $(docker ps -a --filter label=com.docker.compose.project=pviz-rehearsal --format '{{.Names}}'); do
  docker rm -f "$c" >/dev/null && echo "removed $c"
done
docker rm -f pviz-rehearsal-registry >/dev/null 2>&1 && echo "removed registry"
for n in pviz-rehearsal_default pviz-rehearsal_edge; do docker network rm "$n" >/dev/null 2>&1 && echo "removed network $n"; done
for v in pviz-rehearsal_caddy_data pviz-rehearsal_caddy_config; do docker volume rm "$v" >/dev/null 2>&1 && echo "removed volume $v"; done
docker exec pviz-local-db-1 psql -U pviz -d pvizdb -qc "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='pviz_rehearsal'" >/dev/null
docker exec pviz-local-db-1 psql -U pviz -d pvizdb -qc "DROP DATABASE IF EXISTS pviz_rehearsal" && echo "dropped pviz_rehearsal"
docker exec pviz-local-valkey-1 valkey-cli -a pviz-local-valkey-password --no-auth-warning -n 1 FLUSHDB >/dev/null && echo "flushed valkey db 1"
