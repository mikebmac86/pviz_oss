#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/ci/python_quality.sh - lint and type gates for the Python code (REMEDIATION Phase 3, item 3).
#
#   dev/ci/python_quality.sh            run in a pinned python:3.12-slim container (needs Docker and
#                                       network access to PyPI for the two pinned tools)
#   dev/ci/python_quality.sh --here     run with the ruff / mypy already on PATH (CI installs the pins)
#
# 1. ruff baseline (ruff.toml) over backend, tests and dev: syntax errors, undefined names, misused
#    comparisons / asserts. Every file, the engine fork included.
# 2. ruff E + F (line length aside) on the files of dev/ci/new_code.txt.
# 3. mypy on the same files (each file on its own: imports are not followed, so a finding is about
#    the listed file, not about older code it imports).
# Exit 0 when all three pass.
set -euo pipefail
RUFF_VERSION=0.8.4
MYPY_VERSION=1.13.0
IMAGE="python:3.12-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704"   # = backend/Dockerfile base
root="$(cd "$(dirname "$0")/../.." && pwd)"

if [ "${1:-}" != "--here" ]; then
  exec docker run --rm -v "$root:/src:ro" -w /src "$IMAGE" sh -c \
    "pip install -q --disable-pip-version-check --root-user-action=ignore ruff==$RUFF_VERSION mypy==$MYPY_VERSION >/dev/null \
     && sh dev/ci/python_quality.sh --here"
fi

cd "$root"
test "$(ruff --version)" = "ruff $RUFF_VERSION" || { echo "PY_QUALITY FAIL: ruff $RUFF_VERSION expected, found $(ruff --version)"; exit 2; }
mypy --version | grep -q "^mypy $MYPY_VERSION " || { echo "PY_QUALITY FAIL: mypy $MYPY_VERSION expected, found $(mypy --version)"; exit 2; }

new_code="$(grep -v '^[[:space:]]*#' dev/ci/new_code.txt | grep -v '^[[:space:]]*$')"
for f in $new_code; do
  test -f "$f" || { echo "PY_QUALITY FAIL: dev/ci/new_code.txt lists a file that does not exist: $f"; exit 2; }
done

fail=0
echo "PY_QUALITY ruff baseline (ruff.toml): backend tests dev"
ruff check --no-cache --output-format concise backend tests dev || fail=1
echo "PY_QUALITY ruff E,F on new code ($(echo "$new_code" | wc -l) files)"
# shellcheck disable=SC2086
ruff check --no-cache --isolated --target-version py312 --select E,F --ignore E501 --output-format concise $new_code || fail=1
echo "PY_QUALITY mypy on new code"
# shellcheck disable=SC2086
mypy --no-incremental --cache-dir=/dev/null --python-version 3.12 --ignore-missing-imports --follow-imports=skip \
     --disable-error-code import-untyped --no-error-summary $new_code || fail=1
if [ "$fail" = 0 ]; then echo "PY_QUALITY PASS"; else echo "PY_QUALITY FAILED"; fi
exit "$fail"
