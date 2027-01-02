#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# deploy/warm-cache.sh - fill the Cloudflare cache after the purge that deploy.sh does.
#
# Pages come from the sitemap, so a new page is warmed without anyone editing a list. Assets (the demos, the viewer's
# samples, the showcases' PDFs, zips and JSON, the JavaScript chunks) come from the files the DEPLOYED frontend image
# really serves: they are read from the running container. An asset that is added, moved or retired is therefore
# warmed, or dropped, by the release that changes it. (The list this replaces was written by hand in June 2026 and
# had gone stale: it warmed 16 addresses that now only redirect and missed half the showcases, the current demos and
# the viewer's samples.)
#
# usage: warm-cache.sh [delay_seconds]     warm everything (the delay is between requests; default 0.2)
#        warm-cache.sh --list              print the addresses it would warm and request nothing
# env:   PVIZ_SITE_URL             the site (default https://pvizgenerator.com)
#        PVIZ_FRONTEND_CONTAINER   the frontend container to read assets from (default deploy-frontend-1)
#        PVIZ_WARM_PARALLEL        requests at a time (default 3)
#        PVIZ_WARM_MAX_MB          leave out files larger than this (default 20)
#        PVIZ_WARM_APP_DIR         read assets from this directory (laid out like the image's /app) instead of the
#                                  container; PVIZ_WARM_SITEMAP_FILE reads the sitemap from a file. Both are for tests.
# Exit:  0 done (an address that does not answer 200 is listed and counted, not fatal); 1 the sitemap or the asset list
#        could not be read (what could be read was still warmed).
set -uo pipefail

LIST_ONLY=0
if [ "${1:-}" = "--list" ]; then LIST_ONLY=1; shift; fi
DELAY=${1:-0.2}
SITE=${PVIZ_SITE_URL:-https://pvizgenerator.com}
CONTAINER=${PVIZ_FRONTEND_CONTAINER:-deploy-frontend-1}
PARALLEL=${PVIZ_WARM_PARALLEL:-3}
MAX_BYTES=$(( ${PVIZ_WARM_MAX_MB:-20} * 1024 * 1024 ))
rc=0

# ---- the addresses ---------------------------------------------------------------------------------------------------

# Percent-encode a path (keep letters, digits and - _ . ~ /).
urlencode() {
  local LC_ALL=C s=$1 out="" c i   # bytes, so a multi-byte character is encoded byte by byte
  for (( i = 0; i < ${#s}; i++ )); do
    c=${s:i:1}
    case $c in
      [A-Za-z0-9._~/-]) out+=$c ;;
      *) out+=$(printf '%%%02X' "'$c") ;;
    esac
  done
  printf '%s' "$out"
}

pages() {
  local xml
  if [ -n "${PVIZ_WARM_SITEMAP_FILE:-}" ]; then xml=$(cat "$PVIZ_WARM_SITEMAP_FILE" 2>/dev/null)
  else xml=$(curl -s --max-time 15 "$SITE/sitemap.xml"); fi
  local urls
  urls=$(printf '%s' "$xml" | grep -o '<loc>[^<]*</loc>' | sed -e 's/^<loc>//' -e 's/<\/loc>$//')
  [ -n "$urls" ] || return 1
  printf '%s\n' "$urls"
}

# "<size in bytes> <path>" for every file under the directories the site serves, paths relative to the app directory.
files() {
  local cmd='find public/demos public/samples public/showcases .next/static -type f -exec stat -c "%s %n" {} + 2>/dev/null'
  if [ -n "${PVIZ_WARM_APP_DIR:-}" ]; then ( cd "$PVIZ_WARM_APP_DIR" && eval "$cmd" )
  else docker exec "$CONTAINER" sh -c "cd /app && $cmd"; fi
}

# The addresses of the assets worth warming: all of demos and samples, the JavaScript chunks, and from the showcases the
# downloads (PDF, zip, JSON; not the Markdown and transcripts that only the showcase pages link to one by one).
assets() {
  local listing size path rel
  listing=$(files) || return 1
  [ -n "$listing" ] || return 1
  while read -r size path; do
    [ -n "$path" ] || continue
    [ "$size" -le "$MAX_BYTES" ] || continue
    case $path in
      public/showcases/*) case $path in *.pdf|*.zip|*.json) ;; *) continue ;; esac; rel=${path#public} ;;
      public/*)           rel=${path#public} ;;
      .next/static/*)     rel=/_next/static/${path#.next/static/} ;;
      *) continue ;;
    esac
    printf '%s%s\n' "$SITE" "$(urlencode "$rel")"
  done <<< "$listing" | sort -u
}

page_urls=$(pages) || { echo "ERROR: could not read the sitemap" >&2; page_urls=""; rc=1; }
asset_urls=$(assets) || { echo "ERROR: could not list the assets from ${PVIZ_WARM_APP_DIR:-container $CONTAINER}" >&2; asset_urls=""; rc=1; }

if [ "$LIST_ONLY" = 1 ]; then
  [ -z "$page_urls" ] || printf '%s\n' "$page_urls"
  [ -z "$asset_urls" ] || printf '%s\n' "$asset_urls"
  exit "$rc"
fi

# ---- the requests ----------------------------------------------------------------------------------------------------
# A HEAD request fills Cloudflare's cache for the GET that follows (checked against the live site).
warm_url() {
  local url=$1 hdr code cf
  hdr=$(curl -sI --max-time 25 "$url" | tr -d '\r')
  code=$(printf '%s\n' "$hdr" | awk 'NR==1{print $2}')
  cf=$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="cf-cache-status"{print $2}')
  printf '  %-4s %-8s %s\n' "${code:-???}" "${cf:-???}" "$url"
  sleep "$2"
}
export -f warm_url

run() {  # run <urls>: warm them PARALLEL at a time, print one line each
  printf '%s\n' "$1" | xargs -P "$PARALLEL" -I{} bash -c 'warm_url "$1" "$2"' _ {} "$DELAY"
}

echo "================================================"
echo " PViz Cache Warmer   $(date)"
echo "================================================"
out=$(mktemp); trap 'rm -f "$out"' EXIT

echo; echo "--- Pages (sitemap): $(printf '%s\n' "$page_urls" | grep -c .) ---"
[ -z "$page_urls" ] || run "$page_urls" | tee -a "$out"

echo; echo "--- Assets (from the deployed image): $(printf '%s\n' "$asset_urls" | grep -c .) ---"
[ -z "$asset_urls" ] || run "$asset_urls" | tee -a "$out"

echo; echo "--- Summary ---"
awk '{ total++; if ($1 == "200") ok++; else bad++; cf[$2]++ }
     END { printf "  %d addresses, %d answered 200, %d did not\n", total, ok, bad; for (k in cf) printf "  cache status %-8s %d\n", k, cf[k] }' "$out"
bad=$(awk '$1 != "200"' "$out")
if [ -n "$bad" ]; then echo "  WARN: these did not answer 200 (a retired address, or a file the image no longer has):"; printf '%s\n' "$bad"; fi
echo "================================================"
echo " Cache warm complete"
echo "================================================"
exit "$rc"
