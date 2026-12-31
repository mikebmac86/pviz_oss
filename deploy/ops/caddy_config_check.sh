#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/caddy_config_check.sh - is Caddy running the intended configuration, and will
# a container recreation keep it? Read-only (no reload, restart or edit). On the droplet.
#
# Checks:
#   1. the Caddyfile mount of the running caddy container (type, source);
#   2. stale single-file bind mount: the host file and the file the container sees must be
#      the same file (inode) with the same content (sha256). An editor that replaces the
#      file leaves the container on the old inode until it is recreated;
#   3. the running configuration (admin API, localhost:2019 inside the container) equals
#      the configuration adapted from the mounted Caddyfile;
#   4. the running configuration AND the host file contain the required restrictions
#      (/internal, /health, /health/*, /billing/stripe-webhook/health): present in the
#      running config = effective now; present in the host file = kept on recreation;
#   5. the compose file the container came from mounts that same host file.
# Prints hashes, inode numbers, paths and PASS/FAIL only.
#
# usage: caddy_config_check.sh [CADDY_CONTAINER]
set -uo pipefail
C=${1:-$(docker ps --filter label=com.docker.compose.service=caddy --format '{{.Names}}' | head -1)}
[ -n "$C" ] || { echo "no caddy container"; exit 1; }
fails=0
res() { printf '%-4s %s\n' "$1" "$2"; [ "$1" = PASS ] || [ "$1" = INFO ] || fails=$((fails + 1)); }

mount=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/etc/caddy/Caddyfile"}}{{.Type}} {{.Source}}{{end}}{{end}}' "$C")
dmount=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/etc/caddy"}}{{.Type}} {{.Source}}{{end}}{{end}}' "$C")
if [ -n "$mount" ]; then
  type=${mount%% *} src=${mount#* }
  res INFO "mount: single file ($type) $src -> /etc/caddy/Caddyfile"
elif [ -n "$dmount" ]; then
  type=${dmount%% *} src="${dmount#* }/Caddyfile"
  res INFO "mount: directory ($type) ${dmount#* } -> /etc/caddy"
else
  res FAIL "no Caddyfile bind mount found on $C"; echo "CADDY_CONFIG=FAIL"; exit 1
fi

h_sha=$(sha256sum "$src" 2>/dev/null | cut -c1-64)
c_sha=$(docker exec "$C" sha256sum /etc/caddy/Caddyfile 2>/dev/null | cut -c1-64)
h_ino=$(stat -c %i "$src" 2>/dev/null)
c_ino=$(docker exec "$C" stat -c %i /etc/caddy/Caddyfile 2>/dev/null)
[ -n "$h_sha" ] && [ "$h_sha" = "$c_sha" ] && res PASS "host file and container view identical (sha256 ${h_sha:0:16})" \
  || res FAIL "host file sha256 ${h_sha:0:16} != container view ${c_sha:0:16} (stale bind mount or unreadable)"
[ -n "$h_ino" ] && [ "$h_ino" = "$c_ino" ] && res PASS "same inode ($h_ino)" \
  || res FAIL "inode host $h_ino != container $c_ino: the host file was replaced after the container started"

T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
docker exec "$C" caddy adapt --config /etc/caddy/Caddyfile --adapter caddyfile > "$T/adapted.json" 2>/dev/null
docker exec "$C" wget -qO- http://localhost:2019/config/ > "$T/running.json" 2>/dev/null
norm() { python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])), sort_keys=True))' "$1" 2>/dev/null; }
if [ -s "$T/running.json" ]; then
  [ "$(norm "$T/adapted.json")" = "$(norm "$T/running.json")" ] && [ -n "$(norm "$T/running.json")" ] \
    && res PASS "running configuration == configuration adapted from the mounted Caddyfile" \
    || res FAIL "running configuration differs from the mounted Caddyfile (not reloaded since the last edit?)"
  running_src="$T/running.json"
else
  res INFO "admin API not reachable (admin off?): checking the adapted configuration only"
  running_src="$T/adapted.json"
fi

for p in /internal /internal/* /health /health/* /billing/stripe-webhook/health; do
  q=$(printf '%s' "$p" | sed 's#[*]#\\*#g')
  grep -q "\"$q\"" "$running_src" && res PASS "effective now: path matcher $p" || res FAIL "NOT in the running configuration: $p"
done
# Host file (what a recreation mounts): adapt it in a one-off container of the same image.
img=$(docker inspect -f '{{.Image}}' "$C")
docker run --rm --network none -v "$(dirname "$src"):/etc/caddy:ro" "$img" \
  caddy adapt --config "/etc/caddy/$(basename "$src")" --adapter caddyfile > "$T/host.json" 2>/dev/null
for p in /internal /internal/* /health /health/* /billing/stripe-webhook/health; do
  q=$(printf '%s' "$p" | sed 's#[*]#\\*#g')
  grep -q "\"$q\"" "$T/host.json" && res PASS "kept on recreation (host file): $p" || res FAIL "NOT in the host file: $p"
done

cf=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project.config_files" }}' "$C")
wd=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' "$C")
res INFO "created from compose file(s): $cf (working dir $wd)"
if [ -n "$cf" ] && grep -Eq "Caddyfile:/etc/caddy/Caddyfile|[ ./a-z-]+:/etc/caddy(:ro)?\$|/etc/caddy:ro" ${cf//,/ } 2>/dev/null; then
  res PASS "the compose file mounts the Caddyfile (a recreation mounts $src again)"
else
  res FAIL "could not find the Caddyfile mount in $cf"
fi
echo "CADDY_CONFIG=$([ "$fails" = 0 ] && echo PASS || echo FAIL) ($fails failed)"
[ "$fails" = 0 ]
