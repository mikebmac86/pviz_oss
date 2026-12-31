#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/pg_backup_check.sh - logical backup of the production database, verified
# (self-managed Postgres, or as an extra copy next to a provider backup). Operator-run,
# approval required: it READS the whole database. Never prints the connection URL.
#
#   pg_backup_check.sh                     dump to $BASE/backups/pviz-<ts>.dump (0600) and
#                                          verify the archive (pg_restore --list), row counts
#   pg_backup_check.sh --restore-into F    also restore into the scratch database whose URL
#                                          is the single line of file F (created by you for
#                                          this test; dropped by you afterwards) and compare
#                                          the row counts
set -euo pipefail
BASE=${PVIZ_DEPLOY_BASE:-/home/pviz/pviz}
OUT=$BASE/backups
mkdir -p "$OUT"; chmod 700 "$OUT"
TS=$(date -u +%Y%m%dT%H%M%SZ)
DUMP=pviz-$TS.dump
COUNTS="select 'users', count(*) from users union all select 'jobs', count(*) from jobs union all select 'token_transactions', count(*) from token_transactions union all select 'orders', count(*) from orders union all select 'slice_jobs', count(*) from slice_jobs order by 1"
SRC=$( set -a; . "$BASE/env/prod.env"; set +a; printf '%s' "$DATABASE_URL" | sed -E 's#^postgresql\+[a-z0-9]+://#postgresql://#' )
docker run --rm -e PGURL="$SRC" -e COUNTS="$COUNTS" -v "$OUT:/backup" --user "$(id -u):$(id -g)" postgres:16 sh -c "
  set -e
  pg_dump --format=custom --no-owner --file=/backup/$DUMP \"\$PGURL\"
  pg_restore --list /backup/$DUMP > /dev/null && echo 'archive: readable'
  echo 'source row counts:'; psql \"\$PGURL\" -Atc \"\$COUNTS\""
chmod 600 "$OUT/$DUMP"
echo "dump: $OUT/$DUMP ($(du -h "$OUT/$DUMP" | cut -f1))"
if [ "${1:-}" = "--restore-into" ]; then
  DST=$(head -1 "${2:?file with the scratch database URL}")
  docker run --rm -e PGURL="$DST" -e COUNTS="$COUNTS" -v "$OUT:/backup:ro" postgres:16 sh -c "
    set -e
    pg_restore --no-owner --exit-on-error --dbname=\"\$PGURL\" /backup/$DUMP
    echo 'restored row counts:'; psql \"\$PGURL\" -Atc \"\$COUNTS\""
fi
