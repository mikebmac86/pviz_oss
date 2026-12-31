#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# tests/helpers/rubyextract/run.sh <backend image> - the Ruby extractor's native tests (Minitest), in the backend
# image: its Ruby, its pinned prism gem (GEM_HOME) and Ruby's bundled gems (Minitest) on the gem path, the
# extractor's sources from this checkout. No network. PVIZ_RUBY_COVERAGE=1: one process with line coverage
# (line_coverage.rb) instead of one per test file.
set -euo pipefail
IMG=${1:?usage: run.sh <backend image>}
HERE=$(cd "$(dirname "$0")" && (pwd -W 2>/dev/null || pwd))
REPO=$(cd "$(dirname "$0")/../../.." && (pwd -W 2>/dev/null || pwd))
DOCKER=${DOCKER:-docker}
MSYS_NO_PATHCONV=1 "$DOCKER" run --rm --network none \
  -v "$REPO/backend/pviz_engine/tools/rubyextract:/rubyextract:ro" -v "$HERE:/t:ro" \
  -e PVIZ_RUBY_EXTRACT_LIB=/rubyextract/lib -e PVIZ_RUBY_COVERAGE="${PVIZ_RUBY_COVERAGE:-0}" --entrypoint sh "$IMG" -c '
    export GEM_PATH="$GEM_HOME:$(env -u GEM_PATH -u GEM_HOME gem env gempath)"
    if [ "$PVIZ_RUBY_COVERAGE" = 1 ]; then exec ruby -I/t /t/line_coverage.rb; fi
    status=0
    for f in /t/test_*.rb; do ruby -I/t "$f" || status=1; done
    exit $status'
