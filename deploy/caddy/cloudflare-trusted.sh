#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/caddy/cloudflare-trusted.sh - write cloudflare-trusted.caddy from Cloudflare's
# published edge ranges (https://www.cloudflare.com/ips-v4, /ips-v6). Run by the operator
# when adopting the SEC-5 edge change, and again whenever Cloudflare updates its list.
# Review the diff before reloading Caddy; nothing here is hard-coded.
#
# usage: cloudflare-trusted.sh [OUT_FILE]   (default: ./cloudflare-trusted.caddy)
set -euo pipefail
OUT=${1:-cloudflare-trusted.caddy}
v4=$(curl -fsS --max-time 20 https://www.cloudflare.com/ips-v4)
v6=$(curl -fsS --max-time 20 https://www.cloudflare.com/ips-v6)
ranges=$(printf '%s\n%s\n' "$v4" "$v6" | grep -E '^[0-9a-fA-F:.]+/[0-9]+$' | tr '\n' ' ')
[ -n "$ranges" ] || { echo "no ranges fetched" >&2; exit 1; }
tmp=$(mktemp)
printf '# generated %s from https://www.cloudflare.com/ips-v4 and ips-v6 - do not edit\ntrusted_proxies static %s\n' \
  "$(date -u +%FT%TZ)" "$ranges" > "$tmp"
mv "$tmp" "$OUT"
echo "wrote $OUT ($(wc -w <<<"$ranges") ranges)"
