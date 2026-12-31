#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/public_edge_check.sh - public endpoint protection, from any machine.
#
# GET requests only, no credentials, no request bodies: nothing is submitted to the
# application. For each path prints the status, whether the response came from the edge
# (Caddy's "respond") or the application (the API adds X-Frame-Options to every response),
# the expectation, and PASS/FAIL.
#
#   /health, /health/ready, /health/live, /internal/llm-report,
#   /billing/stripe-webhook/health          404 from the edge (blocked)
#   GET /billing/stripe-webhook             405 from the API: the receiver route is reachable
#                                           (only POST is allowed; a blocking matcher would
#                                           answer 404 from the edge)
#   /auth/me without a token                401 from the API
#   website /                               200
#
# usage: public_edge_check.sh [SITE_URL API_URL] [-- extra curl args]
#   defaults: https://pvizgenerator.com https://api.pvizgenerator.com
set -uo pipefail
SITE=https://pvizgenerator.com API=https://api.pvizgenerator.com
if [ $# -ge 2 ] && [ "$1" != -- ]; then SITE=$1 API=$2; shift 2; fi
[ "${1:-}" = -- ] && shift
EXTRA=("$@")
fails=0

probe() {  # url expected-status expected-origin(edge|app|any) label
  local out code origin
  out=$(curl -sS -o /dev/null -D - --max-time 20 "${EXTRA[@]}" "$1" 2>/dev/null | tr -d '\r')
  code=$(printf '%s\n' "$out" | awk 'toupper($1) ~ /^HTTP\// {c=$2} END {print c}')
  if printf '%s\n' "$out" | grep -qi '^x-frame-options:'; then origin=app; else origin=edge; fi
  local ok=PASS
  [ "$code" = "$2" ] || ok=FAIL
  [ "$3" = any ] || [ "$origin" = "$3" ] || ok=FAIL
  [ "$ok" = PASS ] || fails=$((fails + 1))
  printf '%-4s %-5s %-4s want %s/%-4s %s\n' "$ok" "${code:-ERR}" "$origin" "$2" "$3" "$4"
}

probe "$SITE/" 200 any "website"
probe "$API/health" 404 edge "api /health blocked"
probe "$API/health/ready" 404 edge "api /health/ready blocked"
probe "$API/health/live" 404 edge "api /health/live blocked"
probe "$API/internal/llm-report" 404 edge "api /internal/llm-report blocked"
probe "$API/billing/stripe-webhook/health" 404 edge "api /billing/stripe-webhook/health blocked"
probe "$API/billing/stripe-webhook" 405 app "api webhook receiver reachable (GET -> 405)"
probe "$API/auth/me" 401 app "api /auth/me without a token"
echo "PUBLIC_EDGE=$([ "$fails" = 0 ] && echo PASS || echo FAIL) ($fails failed)"
[ "$fails" = 0 ]
