#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/phase2/grammar_startup_faults.sh - prove the analysis worker refuses to
# start without its verified tree-sitter grammars.
#
# Copies /opt/pviz-grammars out of the backend image, then runs the real
# entrypoint (python worker_analysis.py) with --network none against one
# faulty copy at a time. Every fault must exit 78 with an explicit message
# before the worker connects to Redis; the intact copy must pass the check
# (the worker then fails only because Redis is unreachable offline).
#
# usage: dev/phase2/grammar_startup_faults.sh <out-dir> [image]
set -uo pipefail

OUT="${1:?usage: $0 <out-dir> [image]}"
IMAGE="${2:-pviz-local/backend:phase0}"
mkdir -p "$OUT"
WORK="$(mktemp -d)"
trap 'chmod -R u+w "$WORK" 2>/dev/null; rm -rf "$WORK"' EXIT

cid=$(docker create "$IMAGE")
docker cp "$cid:/opt/pviz-grammars" "$WORK/good" >/dev/null
docker rm "$cid" >/dev/null
LIBS="tree-sitter-language-pack/v1.8.1/libs"

mk() { rm -rf "$WORK/$1"; cp -a "$WORK/good" "$WORK/$1"; }
mk missing_proto;   rm "$WORK/missing_proto/$LIBS/libtree_sitter_proto.so"
mk missing_prisma;  rm "$WORK/missing_prisma/$LIBS/libtree_sitter_prisma.so"
mk tampered_ts;     printf 'x' >> "$WORK/tampered_ts/$LIBS/libtree_sitter_typescript.so"
mk extra_grammar;   cp "$WORK/extra_grammar/$LIBS/libtree_sitter_go.so" "$WORK/extra_grammar/$LIBS/libtree_sitter_lua.so"
mk no_manifest;     rm "$WORK/no_manifest/tree-sitter-language-pack/v1.8.1/manifest.json"
mkdir -p "$WORK/empty"

results="$OUT/grammar-startup-faults.jsonl"
: > "$results"
fail=0
run_case() {   # name, expected (pass|fault), extra docker args...
  local name="$1" expect="$2"; shift 2
  local log="$OUT/$name.log" rc
  docker run --rm --network none "$@" "$IMAGE" python worker_analysis.py > "$log" 2>&1
  rc=$?
  local ok=false
  if [ "$expect" = fault ]; then
    [ "$rc" -eq 78 ] && grep -q 'FATAL: tree-sitter grammars unavailable' "$log" && ok=true
  else
    grep -q 'tree-sitter grammars OK: 18 verified' "$log" && [ "$rc" -ne 78 ] && ok=true
  fi
  $ok || fail=1
  local first; first=$(grep -m1 -E '^\[worker_analysis\]   - |grammars OK' "$log" | tr -d '"' | cut -c1-200)
  printf '{"case":"%s","expect":"%s","rc":%s,"ok":%s,"detail":"%s"}\n' "$name" "$expect" "$rc" "$ok" "$first" | tee -a "$results"
}

run_case intact          pass  -v "$WORK/good:/g:ro" -e XDG_CACHE_HOME=/g
run_case image_default   pass
for c in missing_proto missing_prisma tampered_ts extra_grammar no_manifest empty; do
  run_case "$c" fault -v "$WORK/$c:/g:ro" -e XDG_CACHE_HOME=/g
done
run_case xdg_unset_home_cache fault -e XDG_CACHE_HOME=

echo "GRAMMAR_STARTUP_FAULTS=$([ $fail -eq 0 ] && echo PASS || echo FAIL)"
exit $fail
