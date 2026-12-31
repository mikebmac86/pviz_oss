#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/make_frontend_env.sh - create env/frontend.env from env/prod.env, with only the variables the frontend needs.
#
# Why: the frontend container used to read all of prod.env (database URL, storage keys, OAuth, SMTP and token-key
# secrets), none of which it uses. See ops/frontend_env_check.sh for the allowed list and the reason.
#
# What it does: copies the allowed variables that prod.env defines, byte for byte (carriage returns removed), into
# env/frontend.env with mode 0600, then runs the check on the result. It prints variable names, never values. It
# refuses to overwrite an existing file without --force. It changes nothing else: running containers keep their
# environment until the next deploy recreates them.
#
# usage: make_frontend_env.sh [--force]        env: PVIZ_DEPLOY_BASE (default /home/pviz/pviz)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=frontend_env_check.sh
. "$here/frontend_env_check.sh"
BASE=${PVIZ_DEPLOY_BASE:-/home/pviz/pviz}
SRC=${PVIZ_PROD_ENV:-$BASE/env/prod.env}
DST=${PVIZ_FRONTEND_ENV_OUT:-$BASE/env/frontend.env}
FORCE=0; [ "${1:-}" = --force ] && FORCE=1
[ -f "$SRC" ] || { echo "no $SRC" >&2; exit 2; }
if [ -e "$DST" ] && [ "$FORCE" = 0 ]; then echo "$DST exists; use --force to replace it" >&2; exit 2; fi

umask 077
tmp=$(mktemp "$DST.XXXXXX")
trap 'rm -f "$tmp"' EXIT
copied=""
for name in $FRONTEND_ENV_ALLOWED; do
  line=$(tr -d '\r' < "$SRC" | grep -E "^[[:space:]]*${name}=" | tail -1 || true)
  [ -n "$line" ] || continue
  printf '%s\n' "${line#"${line%%[![:space:]]*}"}" >> "$tmp"
  copied="$copied $name"
done
frontend_env_check "$tmp" || { echo "not written: $DST" >&2; exit 1; }
chmod 600 "$tmp"
mv -f "$tmp" "$DST"; trap - EXIT
echo "wrote $DST (mode 600) with:$copied"
missing=""
for n in $FRONTEND_ENV_ALLOWED; do case " $copied " in *" $n "*) ;; *) missing="$missing $n" ;; esac; done
echo "not in prod.env, so not copied:$missing"
echo "next: nothing to configure (frontend.env is the compose default); the next deploy recreates the frontend with it"
