#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# fetchers/git.sh OWNER/REPO [REF] -- one repository's files at REF (default: the default branch's head), as a SECOND repository for
# measuring a pack outside the corpus (never added to it). `git fetch --depth 1` + checkout with hooks disabled, then the .git
# directory is removed: nothing of the repository runs, no submodule is fetched, and only the files remain. The commit that was
# fetched is recorded.
set -eu
repo="$1"; ref="${2:-HEAD}"
dest="/out/$(echo "$repo" | tr '/' '_')"
mkdir -p "$dest" && cd "$dest"
git init -q
git remote add origin "https://github.com/$repo.git"
git -c core.hooksPath=/dev/null -c protocol.version=2 fetch -q --depth 1 origin "$ref"
git -c core.hooksPath=/dev/null -c core.fsmonitor=false checkout -q --detach FETCH_HEAD
sha="$(git rev-parse HEAD)"
rm -rf .git
printf '{"ecosystem":"git","name":"%s","version":"%s","commit":"%s","verified":"commit-recorded"}\n' "$repo" "$ref" "$sha" > "$dest.provenance.json"
