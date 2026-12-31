#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/backup_checks.sh - read-only recovery-readiness checks (E4). Prints settings
# only, never credentials or URLs. Reads REDIS_URL / S3 settings from env/prod.env inside
# a subshell, and runs the clients in throwaway containers.
# usage: backup_checks.sh valkey|storage
set -euo pipefail
BASE=${PVIZ_DEPLOY_BASE:-/home/pviz/pviz}
ENVF=$BASE/env/prod.env
case "${1:-}" in
  valkey)
    ( set -a; . "$ENVF"; set +a
      docker run --rm -e REDISCLI_URL="$REDIS_URL" valkey/valkey:8.1 sh -c '
        for k in maxmemory-policy appendonly save; do
          v=$(valkey-cli -u "$REDISCLI_URL" --no-auth-warning CONFIG GET "$k" 2>/dev/null | sed -n 2p)
          echo "$k=${v:-<not readable: check the provider console>}"
        done' )
    ;;
  storage)
    ( set -a; . "$ENVF"; set +a
      docker run --rm -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_DEFAULT_REGION="${AWS_REGION:-us-east-1}" \
        -e EP="$PVIZ_S3_ENDPOINT_INTERNAL" -e B="$PVIZ_ARTIFACTS_BUCKET" amazon/aws-cli sh -c '
          v=$(aws --endpoint-url "$EP" s3api get-bucket-versioning --bucket "$B" --query Status --output text 2>/dev/null)
          echo "versioning=${v:-unknown}"
          r=$(aws --endpoint-url "$EP" s3api get-bucket-lifecycle-configuration --bucket "$B" \
                --query "Rules[].[ID,Status]" --output text 2>/dev/null)
          echo "lifecycle_rules=${r:-none}"' )
    ;;
  *) echo "usage: $0 valkey|storage" >&2; exit 2 ;;
esac
