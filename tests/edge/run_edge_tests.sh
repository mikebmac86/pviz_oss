#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Isolated edge test: Cloudflare (simulated) -> Caddy -> FastAPI, on an internal Docker network.
# usage: tests/edge/run_edge_tests.sh <BACKEND_IMAGE> <OUT_DIR>
#
# Topology (172.31.250.0/24, internal: nothing leaves the host):
#   .10 caddy-p2a  -> api      (deploy/caddy/api_edge.caddy, trusted "Cloudflare" = .48/28)
#   .12 caddy-p2a  -> echo     (same rules, upstream echoes what it receives)
#   .11 caddy-pre  -> echo     (the pre-P2a model: LIVE blocks only)
#   .20 api (PVIZ_TRUSTED_PROXY_CIDRS=172.31.250.10/32), .21 echo, .30 postgres, .31 valkey
#   clients: .50 "Cloudflare edge" (trusted), .100 untrusted client, .101 client reaching the API directly
# Every container and the network are removed on exit.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
BACKEND_IMAGE="${1:?backend image}"; OUT="${2:?out dir}"
CADDY_IMAGE="${PVIZ_EDGE_CADDY_IMAGE:-caddy@sha256:504a44d7d74bd2bc28a66afc4774912fc21223ca8a67734af1c54ab2f999b489}"
P="pviz-edge-$$"; NET="$P-net"; SUB=172.31.250
mkdir -p "$OUT"; chmod 0777 "$OUT"
cleanup() {
  docker rm -f "$P-caddy" "$P-caddy-echo" "$P-caddy-pre" "$P-api" "$P-echo" "$P-pg" "$P-valkey" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
}
trap cleanup EXIT
cfg="$OUT/caddy-config"; mkdir -p "$cfg"
cp "$repo/deploy/caddy/api_edge.caddy" "$here/Caddyfile.p2a" "$here/Caddyfile.pre-p2a" "$cfg/"
printf 'trusted_proxies static %s.48/28\n' "$SUB" > "$cfg/cloudflare-trusted.caddy"

docker network create --internal --subnet "$SUB.0/24" "$NET" >/dev/null
docker run -d --name "$P-pg" --network "$NET" --ip "$SUB.30" --network-alias pg --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_USER=pviz -e POSTGRES_PASSWORD=pviz-test-db -e POSTGRES_DB=pvizdb postgres:16 >/dev/null
docker run -d --name "$P-valkey" --network "$NET" --ip "$SUB.31" --network-alias valkey valkey/valkey:8.1 >/dev/null
docker run -d --name "$P-echo" --network "$NET" --ip "$SUB.21" -v "$here:/edge:ro" --entrypoint python \
  "$BACKEND_IMAGE" /edge/echo_upstream.py >/dev/null
for i in $(seq 60); do docker exec "$P-pg" pg_isready -U pviz -d pvizdb >/dev/null 2>&1 && break; sleep 1; done
# P4b/S2: the API refuses a database below the migration head; migrate first, as a deploy does.
for i in $(seq 10); do
  docker run --rm --network "$NET" --env-file "$repo/tests/backend-test.envfile" --entrypoint python \
    "$BACKEND_IMAGE" -m s0.migrate > "$OUT/migrate.log" 2>&1 && break; sleep 2
done
docker run -d --name "$P-api" --network "$NET" --ip "$SUB.20" --env-file "$repo/tests/backend-test.envfile" \
  -e PVIZ_TRUSTED_PROXY_CIDRS="$SUB.10/32" "$BACKEND_IMAGE" >/dev/null
caddy_run() {  # name ip config upstream
  docker run -d --name "$1" --network "$NET" --ip "$2" -v "$cfg:/etc/caddy:ro" -e PVIZ_EDGE_UPSTREAM="$4" \
    "$CADDY_IMAGE" caddy run --config "/etc/caddy/$3" --adapter caddyfile >/dev/null
}
docker run --rm -v "$cfg:/etc/caddy:ro" -e PVIZ_EDGE_UPSTREAM=api:8000 "$CADDY_IMAGE" \
  caddy validate --config /etc/caddy/Caddyfile.p2a --adapter caddyfile > "$OUT/caddy-validate.log" 2>&1
# The production model itself must also validate with the snippet (same image).
mdl="$OUT/model-config"; mkdir -p "$mdl"
cp "$repo/deploy/caddy/Caddyfile.model" "$mdl/Caddyfile"; cp "$repo/deploy/caddy/api_edge.caddy" "$cfg/cloudflare-trusted.caddy" "$mdl/"
docker run --rm --network none -v "$mdl:/etc/caddy:ro" "$CADDY_IMAGE" \
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile > "$OUT/caddy-validate-model.log" 2>&1
caddy_run "$P-caddy" "$SUB.10" Caddyfile.p2a "$SUB.20:8000"
caddy_run "$P-caddy-echo" "$SUB.12" Caddyfile.p2a "$SUB.21:8000"
caddy_run "$P-caddy-pre" "$SUB.11" Caddyfile.pre-p2a "$SUB.21:8000"
docker run --rm --network none "$CADDY_IMAGE" caddy version > "$OUT/caddy-version.txt"
for i in $(seq 90); do
  docker run --rm --network "$NET" --entrypoint python "$BACKEND_IMAGE" -c \
    "import urllib.request;urllib.request.urlopen('http://$SUB.20:8000/live',timeout=2)" >/dev/null 2>&1 && break; sleep 1
done

probe() {  # ip scenario base args...
  local ip=$1; shift
  docker run --rm --network "$NET" --ip "$ip" -v "$here:/edge:ro" --entrypoint python "$BACKEND_IMAGE" /edge/probe.py "$@"
}
R="$OUT/results.jsonl"; : > "$R"
E_PRE="http://$SUB.11:8080"; E_ECHO="http://$SUB.12:8080"; EDGE="http://$SUB.10:8080"; API="http://$SUB.20:8000"
# A: what the upstream receives (pre-P2a edge vs P2a edge)
probe "$SUB.100" echo "$E_PRE" 7.7.7.7 >> "$R"
probe "$SUB.50" echo "$E_PRE" 198.51.100.1 >> "$R"
probe "$SUB.100" echo "$E_ECHO" 7.7.7.7 >> "$R"
probe "$SUB.50" echo "$E_ECHO" 198.51.100.1 >> "$R"
# B: rate-limit identity through the P2a edge and directly
probe "$SUB.100" signups "$EDGE" >> "$R"
probe "$SUB.50" signups "$EDGE" 198.51.100.1 >> "$R"
probe "$SUB.50" one-signup "$EDGE" 198.51.100.2 >> "$R"
probe "$SUB.101" signups "$API" >> "$R"
probe "$SUB.50" login-after-signups "$EDGE" 198.51.100.1 >> "$R"
# C/D/E: body limits, exposed paths, origin check
probe "$SUB.50" bodies "$EDGE" >> "$R"
probe "$SUB.50" paths "$EDGE" >> "$R"
probe "$SUB.101" paths "$API" >> "$R"
probe "$SUB.50" origin "$EDGE" >> "$R"
docker exec "$P-valkey" valkey-cli --scan --pattern 'fastapi-limiter:*' | sort > "$OUT/limiter-keys.txt"
docker logs "$P-api" > "$OUT/api.log" 2>&1 || true
docker logs "$P-caddy" > "$OUT/caddy.log" 2>&1 || true
docker run --rm -v "$here:/edge:ro" -v "$OUT:/out" --entrypoint python "$BACKEND_IMAGE" /edge/check_edge.py /out \
  | tee "$OUT/CHECK.txt"
