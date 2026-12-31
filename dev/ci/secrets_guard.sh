#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/ci/secrets_guard.sh - fail if the repository TRACKS an env or secret-like file.
# Prints only file names. Run in CI on every change, or locally: bash dev/ci/secrets_guard.sh
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
bad=$(git ls-files | grep -E '(^|/)\.env($|\.)|(^|/)[^/]*\.env$|\.(pem|key|p12)$|(^|/)secrets?/' \
      | grep -vE '(^|/)\.env\.example$' || true)
if [ -n "$bad" ]; then
  echo "tracked env/secret files (remove from the index; rotate their contents):"
  echo "$bad"
  exit 1
fi
echo "SECRETS_GUARD=PASS (no tracked env or secret files)"
