#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/frontend_env_check.sh - is this file fit to be the frontend container's environment?
#
# The frontend (Next.js) server holds no application secrets except the key it verifies session cookies with. This
# file may therefore name only the variables below (and NEXT_PUBLIC_*, which are public by definition); anything else,
# in particular DATABASE_URL, storage, OAuth, SMTP or token-key secrets, makes the check fail, because every variable
# in the file is readable by anyone who finds a way into that process.
#
# usage: frontend_env_check.sh FILE        exit 0 fit; 1 names a forbidden variable or lacks JWT_SECRET_KEY;
#                                          2 missing or unreadable. Prints variable NAMES only, never values.
# Also sourced by make_frontend_env.sh for the list (FRONTEND_ENV_ALLOWED).
set -uo pipefail

FRONTEND_ENV_ALLOWED="JWT_SECRET_KEY PVIZ_API_INTERNAL_URL PVIZ_API_URL_INTERNAL PVIZ_AUTH_MW_FALLBACK_ME PVIZ_AUTH_MW_ENFORCE_VERIFIED NEXT_PUBLIC_SITE_URL NODE_ENV PORT HOSTNAME"
FRONTEND_ENV_REQUIRED="JWT_SECRET_KEY"

frontend_env_names() { tr -d '\r' < "$1" | grep -oE '^[[:space:]]*(export[[:space:]]+)?[A-Za-z_][A-Za-z0-9_]*=' | sed -E 's/^[[:space:]]*(export[[:space:]]+)?//; s/=$//'; }

frontend_env_check() {
  local f=$1 name ok bad="" have
  [ -f "$f" ] && [ -r "$f" ] || { echo "frontend env file not found or not readable: $f" >&2; return 2; }
  have=$(frontend_env_names "$f")
  for name in $have; do
    ok=0
    for a in $FRONTEND_ENV_ALLOWED; do [ "$name" = "$a" ] && ok=1; done
    case "$name" in NEXT_PUBLIC_*) ok=1 ;; esac
    [ "$ok" = 1 ] || bad="$bad $name"
  done
  if [ -n "$bad" ]; then
    echo "frontend env file $f names variables the frontend must not hold:$bad" >&2
    echo "  (allowed: $FRONTEND_ENV_ALLOWED and NEXT_PUBLIC_*; create it with deploy/ops/make_frontend_env.sh)" >&2
    return 1
  fi
  for name in $FRONTEND_ENV_REQUIRED; do
    grep -qx "$name" <<<"$have" || { echo "frontend env file $f lacks $name" >&2; return 1; }
  done
  return 0
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  [ $# -eq 1 ] || { echo "usage: $0 FILE" >&2; exit 2; }
  frontend_env_check "$1"
fi
