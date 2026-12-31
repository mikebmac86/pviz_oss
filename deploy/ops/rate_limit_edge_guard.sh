#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/rate_limit_edge_guard.sh - do the release's rate-limit identity settings match the
# edge that will serve it? (REMEDIATION Phase 2, item 3.) Read-only; reads two files, prints
# PASS / WARN / FAIL lines, exits 1 on FAIL. deploy.sh runs it in its pre-flight.
#
#   rate_limit_edge_guard.sh RELEASE_MANIFEST DEPLOY_DIR      (DEPLOY_DIR holds the Caddyfile)
#
# Why it exists. The API keys its rate limits by client address. Behind Cloudflare -> Caddy the
# address arrives in X-Forwarded-For, and the two halves must agree:
#
#   edge   deploy/caddy/api_edge.caddy REPLACES X-Forwarded-For with the one address Caddy
#          vouches for (`header_up X-Forwarded-For {client_ip}`), where {client_ip} is the visitor
#          (CF-Connecting-IP) because Caddy trusts Cloudflare's ranges (`trusted_proxies`,
#          `client_ip_headers CF-Connecting-IP`).
#   API    PVIZ_RATE_LIMIT_CLIENT_IP=xff-last takes the LAST X-Forwarded-For entry.
#
# xff-last WITHOUT the edge overwrite is the dangerous combination: a stock Caddy appends its
# peer, so the last entry is a Cloudflare edge address shared by thousands of visitors, and one
# abusive client exhausts everybody's signup, login and job limits. The reverse (overwrite at the
# edge, API still on xff-first) is safe: the header then has exactly one entry. So the order of the
# two changes is fixed: the edge first, the API setting in a later (or the same) release.
#
#   PVIZ_RATE_LIMIT_CLIENT_IP   edge overwrites XFF   result
#   xff-first (compose default)  no                   WARN  today's state: the identity is client-chosen
#   xff-first                    yes                  PASS  safe; switch the API next
#   xff-last                     yes + trusts CF      PASS  the intended end state
#   xff-last                     yes, no trusted_proxies  WARN  correct only if Cloudflare does not proxy the API host
#   xff-last                     no                   FAIL
set -uo pipefail
MANIFEST="${1:?usage: rate_limit_edge_guard.sh RELEASE_MANIFEST DEPLOY_DIR}"
DIR="${2:?usage: rate_limit_edge_guard.sh RELEASE_MANIFEST DEPLOY_DIR}"
[ -f "$MANIFEST" ] || { echo "FAIL rate-limit guard: manifest $MANIFEST not found"; exit 1; }
CADDYFILE="$DIR/Caddyfile"

val() {  # last assignment of a variable in the manifest, quotes removed; empty if absent
  sed -n "s/^$1=//p" "$MANIFEST" | tail -1 | tr -d '"'
}
mode="$(val PVIZ_RATE_LIMIT_CLIENT_IP)"; mode="${mode:-xff-first}"     # the compose default
keys="$(val PVIZ_RATE_LIMIT_ROUTE_KEYS)"; keys="${keys:-1}"  # the compose default
cidrs="$(val PVIZ_TRUSTED_PROXY_CIDRS)"
case "$mode" in xff-first|xff-last) ;; *) echo "FAIL rate-limit guard: PVIZ_RATE_LIMIT_CLIENT_IP=$mode (xff-first or xff-last)"; exit 1 ;; esac

if [ ! -f "$CADDYFILE" ]; then
  if [ "$mode" = xff-last ]; then
    echo "FAIL rate-limit guard: PVIZ_RATE_LIMIT_CLIENT_IP=xff-last but $CADDYFILE is not there to check"
    exit 1
  fi
  echo "WARN rate-limit guard: $CADDYFILE not found; nothing to check for xff-first"
  exit 0
fi

# The Caddyfile plus the files it imports from its own directory (one level), comments removed.
config="$(
  {
    cat "$CADDYFILE"
    sed -n 's/^[[:space:]]*import[[:space:]]\{1,\}\([A-Za-z0-9_.-]\{1,\}\.caddy\)[[:space:]]*$/\1/p' "$CADDYFILE" | sort -u |
      while read -r f; do [ -f "$DIR/$f" ] && cat "$DIR/$f"; done
  } | sed 's/^[[:space:]]*#.*$//'
)"
has() { printf '%s\n' "$config" | grep -Eq "$1"; }
overwrite=0; trusted=0
has 'header_up[[:space:]]+X-Forwarded-For[[:space:]]+\{client_ip\}' && overwrite=1
if has 'client_ip_headers[[:space:]]+CF-Connecting-IP' && has 'trusted_proxies[[:space:]]+'; then trusted=1; fi

rc=0
if [ "$mode" = xff-last ] && [ "$overwrite" = 0 ]; then
  echo "FAIL rate-limit guard: PVIZ_RATE_LIMIT_CLIENT_IP=xff-last, but $CADDYFILE does not replace X-Forwarded-For"
  echo "     (no 'header_up X-Forwarded-For {client_ip}'). Every visitor would be counted under the proxy's"
  echo "     address. Adopt deploy/caddy/Caddyfile.model + api_edge.caddy first (deploy.sh --with-edge), or keep xff-first."
  rc=1
elif [ "$mode" = xff-last ] && [ "$trusted" = 0 ]; then
  echo "WARN rate-limit guard: xff-last with an edge that replaces X-Forwarded-For but does not trust Cloudflare"
  echo "     (no trusted_proxies + client_ip_headers CF-Connecting-IP): right only if Cloudflare does not proxy the API host."
elif [ "$mode" = xff-last ]; then
  echo "PASS rate-limit guard: xff-last; the edge replaces X-Forwarded-For with the visitor Cloudflare reports"
elif [ "$overwrite" = 1 ]; then
  echo "PASS rate-limit guard: xff-first with an edge that replaces X-Forwarded-For (one entry: safe)."
  echo "     Next release: PVIZ_RATE_LIMIT_CLIENT_IP=xff-last, PVIZ_RATE_LIMIT_ROUTE_KEYS=1, a narrowed PVIZ_TRUSTED_PROXY_CIDRS."
else
  echo "WARN rate-limit guard: xff-first and the edge does not replace X-Forwarded-For: a client chooses the"
  echo "     address its rate limits are counted under. See deploy/README.md \"Rate-limit identity\"."
fi
if [ "$rc" = 0 ] && [ "$mode" = xff-last ]; then
  [ "$keys" = 1 ] || echo "WARN rate-limit guard: PVIZ_RATE_LIMIT_ROUTE_KEYS=$keys with xff-last: stacked limiters still share one counter (set 1)"
  [ -n "$cidrs" ] || echo "WARN rate-limit guard: PVIZ_TRUSTED_PROXY_CIDRS is not set: the API believes X-Forwarded-For from every private address, not only Caddy"
fi
exit "$rc"
