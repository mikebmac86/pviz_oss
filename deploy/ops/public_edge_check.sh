#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/public_edge_check.sh - public endpoint protection, from any machine.
#
# GET requests only, no credentials, no request bodies: nothing is submitted to the
# application. For each path prints the status, whether the response came from the edge
# (Caddy's "respond") or the application (the API adds X-Frame-Options to every response),
# the expectation, and PASS/FAIL.
#
#   website /                               200
#   api /                                   200
#   /health, /health/ready, /health/live,
#   /internal/llm-report, /billing/*        404 from the edge or the API: these routes are retired or
#                                           never public (billing was removed with the S2 backend), so
#                                           anything but 404 means something is exposed
#   /auth/me without a token                401 from the API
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
probe "$API/" 200 app "api root"
probe "$API/health" 404 any "api /health not served"
probe "$API/health/ready" 404 any "api /health/ready not served"
probe "$API/health/live" 404 any "api /health/live not served"
probe "$API/internal/llm-report" 404 any "api /internal/llm-report not served"
probe "$API/billing/stripe-webhook" 404 any "api /billing/stripe-webhook retired"
probe "$API/billing/stripe-webhook/health" 404 any "api /billing/stripe-webhook/health retired"
probe "$API/auth/me" 401 app "api /auth/me without a token"
echo "PUBLIC_EDGE=$([ "$fails" = 0 ] && echo PASS || echo FAIL) ($fails failed)"
[ "$fails" = 0 ]
