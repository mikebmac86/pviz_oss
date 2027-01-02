#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# dev/ci/warm_cache_test.sh - deploy/warm-cache.sh builds its address list from the sitemap and from the files the
# deployed image serves, not from a list written by hand. It runs against a made-up app directory and a made-up
# sitemap, with --list, so nothing is requested and no Docker is needed. usage: (no arguments)
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
warm="$repo/deploy/warm-cache.sh"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
fails=0
check() { local label=$1; shift; if "$@"; then echo "PASS  $label"; else echo "FAIL  $label"; fails=$((fails + 1)); fi; }

app="$tmp/app"
mkdir -p "$app/public/demos/2026-12-12/flask" "$app/public/demos/old dir" "$app/public/samples/slice-viewer" \
         "$app/public/showcases/2026-01-a/snapshots" "$app/public/images" "$app/.next/static/chunks"
printf 'x' > "$app/public/demos/2026-12-12/flask/flask-full.zip"
printf 'x' > "$app/public/demos/old dir/with space.json"
printf 'x' > "$app/public/samples/slice-viewer/index.json"
printf 'x' > "$app/public/samples/slice-viewer/flask-map.json"
printf 'x' > "$app/public/showcases/2026-01-a/report.pdf"
printf 'x' > "$app/public/showcases/2026-01-a/snapshots/metrics.json"
printf 'x' > "$app/public/showcases/2026-01-a/notes.md"              # a transcript-like file: not a download
printf 'x' > "$app/public/showcases/2026-01-a/run.jsonl"
head -c 2097152 /dev/zero > "$app/public/showcases/2026-01-a/huge.json"  # 2 MB: over the limit set below
printf 'x' > "$app/public/images/logo.png"                           # not a directory the list covers
printf 'x' > "$app/.next/static/chunks/abc123.js"
cat > "$tmp/sitemap.xml" <<'X'
<?xml version="1.0"?><urlset>
<url><loc>https://site.test/</loc></url><url><loc>https://site.test/slice-viewer</loc></url><url><loc>https://site.test/explorer</loc></url>
</urlset>
X

export PVIZ_SITE_URL=https://site.test PVIZ_WARM_APP_DIR="$app" PVIZ_WARM_SITEMAP_FILE="$tmp/sitemap.xml" PVIZ_WARM_MAX_MB=1
bash "$warm" --list > "$tmp/list.txt" 2> "$tmp/err.txt"; rc=$?
check "--list succeeds" test "$rc" = 0
want_pages="https://site.test/
https://site.test/slice-viewer
https://site.test/explorer"
check "every sitemap page is listed, in sitemap order, first" test "$(head -3 "$tmp/list.txt")" = "$want_pages"
has() { grep -qxF "$1" "$tmp/list.txt"; }
lacks() { ! grep -qF "$1" "$tmp/list.txt"; }
check "a demo asset is listed"                        has "https://site.test/demos/2026-12-12/flask/flask-full.zip"
check "a path with a space is percent-encoded"        has "https://site.test/demos/old%20dir/with%20space.json"
check "the viewer's samples are listed"               has "https://site.test/samples/slice-viewer/index.json"
check "  and every one of them"                       has "https://site.test/samples/slice-viewer/flask-map.json"
check "a showcase PDF and JSON are listed"            bash -c "grep -qxF 'https://site.test/showcases/2026-01-a/report.pdf' '$tmp/list.txt' && grep -qxF 'https://site.test/showcases/2026-01-a/snapshots/metrics.json' '$tmp/list.txt'"
check "a JavaScript chunk is listed under /_next"     has "https://site.test/_next/static/chunks/abc123.js"
check "showcase Markdown and JSONL are left out"      bash -c "! grep -qE 'notes.md|run.jsonl' '$tmp/list.txt'"
check "a file over the size limit is left out"        lacks "huge.json"
check "a directory the list does not cover is left out" lacks "logo.png"
check "no address twice"                              test "$(sort "$tmp/list.txt" | uniq -d | wc -l)" = 0
check "a new file is picked up with no list to edit"  bash -c "printf x > '$app/public/samples/slice-viewer/new-one.json'; bash '$warm' --list | grep -qxF 'https://site.test/samples/slice-viewer/new-one.json'"
check "a removed file drops out"                      bash -c "rm '$app/public/demos/2026-12-12/flask/flask-full.zip'; ! bash '$warm' --list | grep -q flask-full.zip"

# when the assets cannot be listed the pages are still listed and the exit code says so
out=$(PVIZ_WARM_APP_DIR="$tmp/nowhere" bash "$warm" --list 2>/dev/null); rc=$?
check "an unreadable app directory: exit 1, pages still listed" bash -c "test $rc = 1 && printf '%s' '$out' | grep -q 'slice-viewer'"
out=$(PVIZ_WARM_SITEMAP_FILE="$tmp/none.xml" bash "$warm" --list 2>/dev/null); rc=$?
check "an unreadable sitemap: exit 1, assets still listed"      bash -c "test $rc = 1 && printf '%s' '$out' | grep -q 'samples/slice-viewer'"

# the old hand-written list is gone, and deploy.sh still runs the script from the deploy directory
check "no hand-written address list in the script"    bash -c "! grep -q 'compressed.json\|fastapi_compressed\|EXTRA_URLS' '$warm'"
check "deploy.sh runs it from the deploy directory"   grep -q '"\$DEPLOY_DIR/warm-cache.sh"' "$repo/deploy/deploy.sh"

echo; [ "$fails" = 0 ] && echo "warm_cache_test: all passed" || echo "warm_cache_test: $fails FAILED"
exit "$fails"
