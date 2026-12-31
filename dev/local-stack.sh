#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/local-stack.sh - wrapper for the isolated pviz-local development stack.
#
# Every docker compose call runs with a scrubbed environment (`env -i`) and an
# empty --env-file, so no shell variable, project .env file or backend/.env*
# value can leak into the resolved configuration. `build` and `up` refuse to
# run unless dev/verify_local_config.py passes on the fully resolved config.
#
# There is deliberately no `down` subcommand: volumes hold the development
# database and baseline evidence and must not be removed (no `down -v`).
set -euo pipefail

DEV_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$DEV_DIR/docker-compose.local.yml"
# Phase 0-5 and phase5-closure evidence are frozen; current runs write under phase6b.
EVIDENCE_DIR="${PVIZ_EVIDENCE_DIR:-/workspace/validation/phase6b}"
EMPTY_ENV="$DEV_DIR/compose-empty.envfile"
DOCKER_BIN="$(command -v docker)"

compose() {
  env -i PATH="/usr/local/bin:/usr/bin:/bin" HOME="$HOME" \
    "$DOCKER_BIN" compose \
      --project-directory "$DEV_DIR" \
      --env-file "$EMPTY_ENV" \
      -f "$COMPOSE_FILE" "$@"
}

verify() {
  mkdir -p "$EVIDENCE_DIR/config"
  # The unmasked resolved model only ever lives in a private temp file.
  local resolved rc=0
  resolved="$(mktemp)"
  chmod 600 "$resolved"
  compose config --format json > "$resolved"
  python3 -I "$DEV_DIR/verify_local_config.py" \
    --resolved "$resolved" \
    --compose-file "$COMPOSE_FILE" \
    --report "$EVIDENCE_DIR/config/config-verification.json" \
    --masked-out "$EVIDENCE_DIR/config/resolved-config.masked.json" || rc=$?
  rm -f "$resolved"
  return "$rc"
}

usage() {
  echo "usage: $0 {verify|build|up|init-volumes|ps|logs [svc...]|stop|exec <svc> <cmd...>}" >&2
  exit 2
}

cmd="${1:-}"; shift || true
case "$cmd" in
  verify) verify ;;
  build)  verify && compose build "$@" ;;
  up)     verify && compose up -d "$@" ;;
  # Named volumes start root-owned (the image has no such directories), but the
  # backend runs as appuser. Hand over the mount points only, never recursively.
  init-volumes)
          compose exec -T -u 0 backend-api sh -c \
            'chown appuser:appuser /tmp/pviz_jobs /tmp/pviz_emails && ls -ldn /tmp/pviz_jobs /tmp/pviz_emails' ;;
  ps)     compose ps "$@" ;;
  logs)   compose logs --no-color "$@" ;;
  stop)   compose stop "$@" ;;
  exec)   compose exec -T "$@" ;;
  down|rm)
    echo "refused: '$cmd' is disabled for pviz-local (preserve dev volumes and evidence); use 'stop'." >&2
    exit 3 ;;
  *) usage ;;
esac
