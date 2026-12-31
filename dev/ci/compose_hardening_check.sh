#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/ci/compose_hardening_check.sh - resolve deploy/docker-compose.yml (alone, and with the
# read-only overlay) and check the hardening contract (compose_hardening_check.py).
#
# Needs `docker compose` (no daemon work: `config` only) and python. It never reads a real
# manifest or env file: it resolves a COPY of deploy/ with placeholder images and marker env files.
# usage: dev/ci/compose_hardening_check.sh
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/deploy" "$tmp/env"
cp "$repo/deploy/docker-compose.yml" "$repo/deploy/docker-compose.readonly.yml" "$repo/deploy/docker-compose.sandbox.yml" "$tmp/deploy/"
# `config` inlines env files into `environment`: a marker says which file a service read
echo "PVIZ_CHECK_ENV_FILE=prod" > "$tmp/env/prod.env"
echo "PVIZ_CHECK_ENV_FILE=frontend" > "$tmp/env/frontend.env"
{
  echo "PVIZ_BACKEND_IMAGE=example.invalid/pviz-api@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  echo "PVIZ_FRONTEND_IMAGE=example.invalid/pviz-frontend@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  echo "PVIZ_CADDY_IMAGE=example.invalid/caddy@sha256:0000000000000000000000000000000000000000000000000000000000000000"
} > "$tmp/manifest.env"
PY=""
for c in python3 python; do  # on Windows `python3` may be a stub that only prints a hint
  if command -v "$c" >/dev/null 2>&1 && "$c" -c "" >/dev/null 2>&1; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "python not found" >&2; exit 2; }
resolve() { ( cd "$tmp/deploy" && docker compose --env-file ../manifest.env --profile migrate "$@" config --format json ); }
rc=0
resolve -f docker-compose.yml > "$tmp/base.json"
"$PY" "$here/compose_hardening_check.py" "$tmp/base.json" || rc=1
resolve -f docker-compose.yml -f docker-compose.readonly.yml > "$tmp/readonly.json"
"$PY" "$here/compose_hardening_check.py" "$tmp/readonly.json" --readonly || rc=1
# Phase 2 item 1: the analyzer sandbox overlay, alone and with read-only roots
resolve -f docker-compose.yml -f docker-compose.sandbox.yml > "$tmp/sandbox.json"
"$PY" "$here/compose_hardening_check.py" "$tmp/sandbox.json" --sandbox || rc=1
resolve -f docker-compose.yml -f docker-compose.readonly.yml -f docker-compose.sandbox.yml > "$tmp/all.json"
"$PY" "$here/compose_hardening_check.py" "$tmp/all.json" --readonly --sandbox || rc=1
# the frontend env file is chosen by the manifest; the default is the small frontend.env, never prod.env
PVIZ_FRONTEND_ENV_FILE=../env/frontend.env resolve -f docker-compose.yml > "$tmp/fe.json"
"$PY" "$here/compose_hardening_check.py" --frontend-env "$tmp/fe.json" "$tmp/base.json" || rc=1
exit "$rc"
