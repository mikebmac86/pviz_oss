#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Visual capture of a frontend image in isolation (internal Docker network: no internet, no production).
# usage: e2e/visual/run_visual.sh <FRONTEND_IMAGE> <OUT_DIR> [capture.py args, e.g. --only home,login --viewports-only desktop]
# The image must be built with NEXT_PUBLIC_API_BASE_URL=http://api.mock.test (requests to it are mocked in-browser).
# PVIZ_VIS_SCHEME=light captures with the system colour scheme light (default dark; the theme follows the system).
# PVIZ_VIS_PAGES=/abs/path/pages.json overrides config/pages.json (e.g. a subset, or another mock_host for older images).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
IMG="$1"; OUT="$2"; shift 2
TOOL=pviz-tools/playwright:1.48.0
TAG="pviz-vis-$$"
docker image inspect "$TOOL" >/dev/null 2>&1 || docker build -q -t "$TOOL" -f "$here/Dockerfile.playwright" "$here" >/dev/null
mkdir -p "$OUT"
cleanup() { docker rm -f "$TAG-fe" >/dev/null 2>&1 || true; docker network rm "$TAG-net" >/dev/null 2>&1 || true; }
trap cleanup EXIT
docker network create --internal "$TAG-net" >/dev/null
docker run -d --name "$TAG-fe" --network "$TAG-net" --network-alias pviz-fe -e HOSTNAME=0.0.0.0 --memory 768m "$IMG" >/dev/null
for i in $(seq 1 60); do docker logs "$TAG-fe" 2>&1 | grep -q "Ready" && break; sleep 1; done
PAGES=/h/config/pages.json; CFGMOUNT=()
if [ -n "${PVIZ_VIS_PAGES:-}" ]; then CFGMOUNT=(-v "$(dirname "$PVIZ_VIS_PAGES"):/cfg:ro"); PAGES="/cfg/$(basename "$PVIZ_VIS_PAGES")"; fi
AXEMOUNT=()
if [ -n "${PVIZ_VIS_AXE:-}" ]; then AXEMOUNT=(-v "$PVIZ_VIS_AXE:/axe.js:ro"); set -- "$@" --axe /axe.js; fi
PW=(docker run --rm --network "$TAG-net" -e PVIZ_VIS_SCHEME="${PVIZ_VIS_SCHEME:-dark}" --user "$(id -u):$(id -g)" --memory 2g -v "$here:/h:ro" "${CFGMOUNT[@]}" "${AXEMOUNT[@]}" -v "$OUT:/o" -w /o "$TOOL")
"${PW[@]}" python /h/harness/capture.py "$PAGES" /h/config/viewports.json /o "$@" | tee "$OUT/capture.log"
if [ "${PVIZ_VIS_KEYBOARD:-0}" = 1 ]; then "${PW[@]}" python /h/harness/keyboard_checks.py "$PAGES" /o/keyboard | tee -a "$OUT/capture.log"; fi
"${PW[@]}" python /h/harness/crawl_links.py /o/findings.json http://pviz-fe:3000 /o/links.json | tee -a "$OUT/capture.log"
"${PW[@]}" python /h/harness/summarize.py /o /o/AUTOMATED_CHECKS.md "Automated checks: $(basename "$OUT")"
mkdir -p "$OUT/contact-sheets"
for vp in $(ls -d "$OUT"/*/ | xargs -n1 basename | grep -v contact-sheets); do
  "${PW[@]}" python /h/harness/contact_sheet.py /o "$vp" "/o/contact-sheets/$vp.png" 1600 260 >/dev/null
done
docker logs "$TAG-fe" > "$OUT/frontend-container.log" 2>&1 || true
echo "VISUAL_CAPTURE_DONE $OUT"
