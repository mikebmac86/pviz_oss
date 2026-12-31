#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/ops/verify_ci_release.sh - is the CI-published release the accepted candidate?
#
# The release candidate was validated as images built locally from 08823e7. CI builds the
# merged commit on main (a fast-forward of release/phase6b gives b3869b4 or later; a merge
# commit gives a new SHA), with its own base-layer fetches, and labels the images with THAT
# commit. Local acceptance therefore does not carry over automatically. This script checks,
# for the published images (already pulled by digest on the machine that runs it):
#
#   source   the commit exists locally, descends from the accepted candidate, and its
#            backend/ and frontend/ trees are IDENTICAL to the candidate's (git tree hashes)
#   identity each image is present under the given repo@sha256 reference (content-addressed),
#            its org.opencontainers.image.revision label and PVIZ_GIT_SHA equal the commit
#   content  every Python file in the backend image's /app equals the commit's blob
#            (sha256), the installed packages equal backend/constraints.txt, pip check passes;
#            the frontend image's build targets the production API URL and not a dev URL
#
# Then run the acceptance gates on these exact images (deploy/ops/CI_RELEASE_VALIDATION.md).
# Read-only apart from throwaway containers (no network). Prints hashes and verdicts only.
#
# usage: verify_ci_release.sh COMMIT BACKEND_REF@sha256:... FRONTEND_REF@sha256:... [ACCEPTED_SHA]
set -uo pipefail
export LC_ALL=C      # one collation for sort, comm and join
SHA=${1:?commit}; BREF=${2:?backend ref}; FREF=${3:?frontend ref}
ACCEPTED=${4:-08823e7d766243691ee7148df039acaf2d4ced1f}
API_URL=https://api.pvizgenerator.com
REPO=${PVIZ_REPO:-$(cd "$(dirname "$0")/../.." && pwd)}
fails=0
res() { printf '%-4s %s\n' "$1" "$2"; [ "$1" != FAIL ] || fails=$((fails + 1)); }
G() { git -C "$REPO" "$@"; }

# ---- source -------------------------------------------------------------------------------
SHA=$(G rev-parse --verify -q "$SHA^{commit}") || { res FAIL "commit $1 not in $REPO (fetch it first)"; echo "CI_RELEASE=FAIL"; exit 1; }
res INFO "commit $SHA, accepted candidate $ACCEPTED"
G merge-base --is-ancestor "$ACCEPTED" "$SHA" && res PASS "descends from the accepted candidate" \
  || res FAIL "does not descend from the accepted candidate"
for d in backend frontend; do
  a=$(G rev-parse "$ACCEPTED:$d") b=$(G rev-parse "$SHA:$d")
  if [ "$a" = "$b" ]; then
    res PASS "$d/ tree identical to the candidate ($a)"
  else
    res FAIL "$d/ differs from the candidate: re-acceptance needed for: $(G diff --name-only "$ACCEPTED" "$SHA" -- "$d" | head -20 | paste -sd' ' -)"
  fi
done

# ---- identity --------------------------------------------------------------------------------
for pair in "backend $BREF" "frontend $FREF"; do
  set -- $pair; kind=$1 ref=$2
  [[ "$ref" == *@sha256:* ]] || { res FAIL "$kind: $ref is not a digest reference"; continue; }
  if ! docker image inspect "$ref" >/dev/null 2>&1; then
    res FAIL "$kind: $ref not present locally (pull it by digest first)"; continue
  fi
  res PASS "$kind: present as $ref (image ID $(docker image inspect -f '{{.Id}}' "$ref" | cut -c1-19))"
  rev=$(docker image inspect -f '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$ref")
  [ "$rev" = "$SHA" ] && res PASS "$kind: revision label = commit" || res FAIL "$kind: revision label '$rev' != $SHA"
  env_sha=$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$ref" | sed -n 's/^PVIZ_GIT_SHA=//p')
  [ "$env_sha" = "$SHA" ] && res PASS "$kind: PVIZ_GIT_SHA = commit" || res FAIL "$kind: PVIZ_GIT_SHA '$env_sha' != $SHA"
done

# ---- content ---------------------------------------------------------------------------------
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
if docker image inspect "$BREF" >/dev/null 2>&1; then
  docker run --rm --network none --entrypoint sh "$BREF" -c \
    'cd /app && find . -name "*.py" -type f -not -path "./venv/*" -not -path "*/__pycache__/*" -exec sha256sum {} + | sed "s# \./# #" | sort -k2,2' > "$T/image.txt"
  G ls-tree -r "$SHA" -- backend | awk '$4 ~ /\.py$/ {print $3, $4}' | while read -r blob path; do
    printf '%s  %s\n' "$(G cat-file blob "$blob" | sha256sum | cut -c1-64)" "${path#backend/}"
  done | sort -k2,2 > "$T/git.txt"
  only_img=$(comm -23 <(awk '{print $2}' "$T/image.txt" | sort) <(awk '{print $2}' "$T/git.txt" | sort) | wc -l)
  only_git=$(comm -13 <(awk '{print $2}' "$T/image.txt" | sort) <(awk '{print $2}' "$T/git.txt" | sort) | wc -l)
  diff_n=$(join -j 2 "$T/image.txt" "$T/git.txt" | awk '$2 != $3' | wc -l)
  total=$(wc -l < "$T/git.txt")
  [ "$diff_n" = 0 ] && [ "$only_git" = 0 ] \
    && res PASS "backend: all $total Python files equal the commit's blobs ($only_img extra generated files in the image)" \
    || res FAIL "backend: $diff_n Python files differ, $only_git missing from the image"
  docker run --rm --network none --entrypoint pip "$BREF" freeze 2>/dev/null | grep -v '^-e ' | tr 'A-Z_' 'a-z-' | sort > "$T/freeze.txt"
  G show "$SHA:backend/constraints.txt" | grep -E '^[A-Za-z0-9]' | tr 'A-Z_' 'a-z-' | sed 's/ *#.*//' | sort > "$T/constraints.txt"
  if diff -q "$T/freeze.txt" "$T/constraints.txt" >/dev/null; then
    res PASS "backend: installed packages == constraints.txt ($(wc -l < "$T/freeze.txt") packages)"
  else
    res FAIL "backend: installed packages differ from constraints.txt: $(diff "$T/freeze.txt" "$T/constraints.txt" | grep '^[<>]' | head -6 | paste -sd' ' -)"
  fi
  docker run --rm --network none --entrypoint pip "$BREF" check >/dev/null 2>&1 && res PASS "backend: pip check" || res FAIL "backend: pip check"
fi
if docker image inspect "$FREF" >/dev/null 2>&1; then
  n=$(docker run --rm --network none --entrypoint sh "$FREF" -c "grep -rl '$API_URL' /app/.next 2>/dev/null | wc -l")
  [ "${n:-0}" -gt 0 ] && res PASS "frontend: built for $API_URL ($n files)" || res FAIL "frontend: $API_URL not found in the build"
  n=$(docker run --rm --network none --entrypoint sh "$FREF" -c "grep -rlE 'localhost:8000|api\.localhost' /app/.next/static 2>/dev/null | wc -l")
  [ "${n:-0}" = 0 ] && res PASS "frontend: no development API URL in client assets" || res FAIL "frontend: development API URL in $n client assets"
fi
echo "CI_RELEASE=$([ "$fails" = 0 ] && echo PASS || echo FAIL) ($fails failed)"
[ "$fails" = 0 ]
