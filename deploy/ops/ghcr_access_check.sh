#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/ghcr_access_check.sh - can this user's Docker credentials read these images?
# Prints OK or DENIED per image reference; never prints credentials. Read-only (no layers
# are pulled: it reads the manifest only).
# usage: ghcr_access_check.sh IMAGE_REF [IMAGE_REF...]
set -uo pipefail
rc=0
for ref in "$@"; do
  if docker manifest inspect "$ref" >/dev/null 2>&1 || docker buildx imagetools inspect "$ref" >/dev/null 2>&1; then
    echo "OK      $ref"
  else
    echo "DENIED  $ref   (or not found)"; rc=1
  fi
done
exit $rc
