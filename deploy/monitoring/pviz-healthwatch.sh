#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/monitoring/pviz-healthwatch.sh - read-only host and application watchdog.
# Every 5 minutes (pviz-healthwatch.timer). Alerts through a webhook URL kept in
# /home/pviz/pviz/env/alert.env (0600; ALERT_WEBHOOK_URL=...). Prints no secrets.
# Complements DigitalOcean Monitoring alert policies (CPU, memory, disk) and an external
# uptime check on https://pvizgenerator.com. (S2, PVIZ-RELAUNCH-007: the retired LLM workers
# and MCP server are no longer watched here; the MCP service's own monitoring, if it keeps
# running, is outside this deployment.)
set -uo pipefail
BASE=${PVIZ_DEPLOY_BASE:-/home/pviz/pviz}
cd "$BASE/deploy"
DC=(docker compose --env-file "$BASE/releases/current.env")
msgs=()
add() { msgs+=("$*"); }

# Host: disk, memory, memory pressure, OOM kills (docker events: no journal access needed)
used=$(df --output=pcent / | tail -1 | tr -dc 0-9);            [ "$used" -lt 80 ] || add "disk / at ${used}%"
avail=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo); [ "$avail" -gt 400 ] || add "MemAvailable ${avail} MiB"
some=$(awk '/^some/ {split($2,a,"="); print int(a[2])}' /proc/pressure/memory 2>/dev/null || echo 0)
[ "$some" -lt 20 ] || add "memory pressure avg10=${some}%"
oom=$(timeout 5 docker events --since 6m --until 0s --filter event=oom --format '{{.Actor.Attributes.name}}' 2>/dev/null | sort -u | tr '\n' ' ')
[ -z "$oom" ] || add "OOM kill in: $oom"

# Containers: running, healthy, not restarting
for s in caddy api worker worker_slice reconciler frontend; do
  c=$("${DC[@]}" ps -q "$s" | head -1)
  [ -n "$c" ] || { add "$s: no container"; continue; }
  read -r run health rc <<<"$(docker inspect -f '{{.State.Running}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} {{.RestartCount}}' "$c")"
  [ "$run" = true ] || add "$s not running"
  [ "$health" = unhealthy ] && add "$s unhealthy"
  state=/run/user/$(id -u)/pviz-healthwatch.$s.restarts
  prev=$(cat "$state" 2>/dev/null || echo "$rc"); echo "$rc" > "$state" 2>/dev/null
  [ "$rc" -le "$prev" ] || add "$s restarted ($prev -> $rc)"
done

# API readiness (database + Valkey), internal only
"${DC[@]}" exec -T api curl -fsS --max-time 10 -o /dev/null http://localhost:8000/health/ready 2>/dev/null \
  || add "api not ready (database or Valkey)"

# Application (S0): admission slots held past their lease (the reconciler should have recovered
# them within one pass), jobs RUNNING > 45 min (beyond the 30 min job timeout), queued jobs
# older than the queue lease, and the queue backlog.
app=$("${DC[@]}" exec -T api python - <<'PY' 2>/dev/null
from sqlalchemy import text
from db import SessionLocal
from jobs_queue import redis_conn
from rq import Queue
s = SessionLocal()
running = s.execute(text("select count(*) from jobs where status in ('running','cancel_requested') "
                         "and started_at < now() - interval '45 minutes'")).scalar()
queued = s.execute(text("select count(*) from jobs where status='queued' "
                        "and created_at < now() - interval '2 hours'")).scalar()
expired = s.execute(text("select count(*) from admission_slots where leased_until < now() - interval '10 minutes'")).scalar()
print(f"running_over_45m={running} queued_over_2h={queued} expired_slot_leases={expired} "
      f"analysis_q={len(Queue('analysis', connection=redis_conn))} slices_q={len(Queue('slices', connection=redis_conn))}")
PY
)
case "$app" in
  running_over_45m=0\ *) ;;
  running_over_45m=*) add "jobs RUNNING > 45 min: $app" ;;
  *) add "app check failed (api, database or Valkey unreachable?)" ;;
esac
stale=$(sed -nE 's/.*queued_over_2h=([0-9]+).*/\1/p' <<<"$app"); [ "${stale:-0}" = 0 ] || add "queued jobs older than 2 h: $stale"
lease=$(sed -nE 's/.*expired_slot_leases=([0-9]+).*/\1/p' <<<"$app"); [ "${lease:-0}" = 0 ] || add "admission slots held past their lease (reconciler not running?): $lease"
qlen=$(sed -nE 's/.*analysis_q=([0-9]+).*/\1/p' <<<"$app");      [ "${qlen:-0}" -lt 10 ] || add "analysis backlog $qlen"

if [ "${#msgs[@]}" -gt 0 ]; then
  text="pviz-generator $(hostname): $(printf '%s; ' "${msgs[@]}")"
  logger -t pviz-healthwatch "$text"
  if [ -r "$BASE/env/alert.env" ]; then
    ( set -a; . "$BASE/env/alert.env"; set +a
      curl -fsS --max-time 10 -H 'Content-Type: application/json' \
           --data "$(printf '{"text":"%s"}' "${text//\"/\'}")" "$ALERT_WEBHOOK_URL" >/dev/null ) \
      || logger -t pviz-healthwatch "alert delivery failed"
  fi
fi
exit 0
