#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/ci/rate_limit_edge_guard_test.sh - every row of the table in
# deploy/ops/rate_limit_edge_guard.sh, against small Caddyfiles and against the repository's own
# edge model (deploy/caddy/Caddyfile.model + api_edge.caddy). No Docker. usage: (no arguments)
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
guard="$repo/deploy/ops/rate_limit_edge_guard.sh"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
fails=0

manifest() {  # name lines...
  local f="$tmp/$1.env"; shift; printf '%s\n' "$@" > "$f"; echo "$f"
}
edge() {      # name -> directory with a Caddyfile
  mkdir -p "$tmp/$1"; cat > "$tmp/$1/Caddyfile"; echo "$tmp/$1"
}
expect() {    # label want_rc want_first_word manifest dir
  local out rc
  out="$(bash "$guard" "$4" "$5" 2>&1)"; rc=$?
  if [ "$rc" = "$2" ] && [ "$(printf '%s' "$out" | head -1 | cut -d' ' -f1)" = "$3" ]; then
    echo "PASS  $1"
  else
    echo "FAIL  $1: rc=$rc (want $2), output: $(printf '%s' "$out" | head -2 | tr '\n' ' ')"; fails=$((fails + 1))
  fi
}

STOCK="$(edge stock <<'EOF'
api.example.test {
	reverse_proxy api:8000
}
EOF
)"
OVERWRITE="$(edge overwrite <<'EOF'
api.example.test {
	reverse_proxy api:8000 {
		header_up X-Forwarded-For {client_ip}
	}
}
EOF
)"
COMMENTED="$(edge commented <<'EOF'
api.example.test {
	reverse_proxy api:8000 {
		# header_up X-Forwarded-For {client_ip}
	}
}
EOF
)"
# the repository's own model, with the generated Cloudflare ranges file it imports
MODEL="$tmp/model"; mkdir -p "$MODEL"
cp "$repo/deploy/caddy/Caddyfile.model" "$MODEL/Caddyfile"
cp "$repo/deploy/caddy/api_edge.caddy" "$MODEL/"
echo "trusted_proxies static 173.245.48.0/20" > "$MODEL/cloudflare-trusted.caddy"

FIRST="$(manifest first PVIZ_RATE_LIMIT_CLIENT_IP=xff-first PVIZ_RATE_LIMIT_ROUTE_KEYS=0)"
LAST="$(manifest last PVIZ_RATE_LIMIT_CLIENT_IP=xff-last PVIZ_RATE_LIMIT_ROUTE_KEYS=1 PVIZ_TRUSTED_PROXY_CIDRS=172.20.0.0/16)"
UNSET="$(manifest unset PVIZ_RELEASE_ID=x)"
BOGUS="$(manifest bogus PVIZ_RATE_LIMIT_CLIENT_IP=first)"

expect "xff-first, stock edge: today's state is a warning, not a refusal"   0 WARN "$FIRST" "$STOCK"
expect "no setting in the manifest is the compose default (xff-first)"      0 WARN "$UNSET" "$STOCK"
expect "xff-first, edge replaces the header: safe"                          0 PASS "$FIRST" "$OVERWRITE"
expect "xff-last, stock edge: refused"                                      1 FAIL "$LAST" "$STOCK"
expect "xff-last, the overwrite only in a comment: refused"                 1 FAIL "$LAST" "$COMMENTED"
expect "xff-last, overwrite without trusted Cloudflare ranges: warning"     0 WARN "$LAST" "$OVERWRITE"
expect "xff-last with the repository's edge model: the end state"           0 PASS "$LAST" "$MODEL"
expect "xff-first with the repository's edge model: the first step"         0 PASS "$FIRST" "$MODEL"
expect "xff-last and no Caddyfile to check: refused"                        1 FAIL "$LAST" "$tmp/nowhere"
expect "an unknown value: refused"                                          1 FAIL "$BOGUS" "$STOCK"

# the shipped example manifest must not be refused against the shipped model or a stock edge
EX="$tmp/example.env"; grep -E '^PVIZ_(RATE_LIMIT|TRUSTED_PROXY)' "$repo/deploy/releases/release.env.example" > "$EX" || true
expect "release.env.example against a stock edge"                           0 WARN "$EX" "$STOCK"
expect "release.env.example against the edge model"                         0 PASS "$EX" "$MODEL"

echo "RATE_LIMIT_EDGE_GUARD_TEST: $([ "$fails" = 0 ] && echo PASS || echo "FAIL ($fails)")"
[ "$fails" = 0 ]
