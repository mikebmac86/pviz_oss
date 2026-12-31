#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# tests/helpers/phpextract/run.sh <backend image> - the PHP extractor's native tests, in the backend image: its PHP
# and the pinned php-parser (vendor/) of the image, this checkout's extractor script mounted over the image's.
# No network. PVIZ_PHP_COVERAGE=1: line coverage instead (line_coverage.php); that run needs the network once, to
# install Debian's php8.4-pcov package (pinned) in the throwaway container, as root.
set -euo pipefail
IMG=${1:?usage: run.sh <backend image>}
HERE=$(cd "$(dirname "$0")" && (pwd -W 2>/dev/null || pwd))
REPO=$(cd "$(dirname "$0")/../../.." && (pwd -W 2>/dev/null || pwd))
DOCKER=${DOCKER:-docker}
MOUNTS=(-v "$REPO/backend/pviz_engine/tools/phpextract/bin:/app/pviz_engine/tools/phpextract/bin:ro" -v "$HERE:/t:ro")
if [ "${PVIZ_PHP_COVERAGE:-0}" = 1 ]; then
  MSYS_NO_PATHCONV=1 "$DOCKER" run --rm -u 0 "${MOUNTS[@]}" --entrypoint sh "$IMG" -c '
    set -e
    apt-get update -qq >/dev/null && apt-get install -y -qq --no-install-recommends php8.4-pcov=1.0.12-1 >/dev/null
    export PVIZ_PHP_COVERAGE_DIR=$(mktemp -d)
    printf "%s\n" "pcov.enabled=1" "pcov.directory=/app/pviz_engine/tools/phpextract/bin" \
      "auto_prepend_file=/t/line_coverage.php" > /etc/php/8.4/cli/conf.d/99-pviz-coverage.ini
    status=0
    php /t/ExtractorTest.php || status=1
    php -d auto_prepend_file= /t/line_coverage.php --report
    exit $status'
  exit
fi
MSYS_NO_PATHCONV=1 "$DOCKER" run --rm --network none "${MOUNTS[@]}" --entrypoint php "$IMG" /t/ExtractorTest.php
