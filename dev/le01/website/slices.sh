#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Focused slices of each demo bundle with the product's slice runner (current image, offline, capped).
# usage: slices.sh IMAGE RUNS NAME...   (RUNS/NAME/slice-plan.json from slice_plans.py)
set -uo pipefail
img=$1 runs=$2; shift 2
tools=$(cd "$(dirname "$0")" && pwd)
for n in "$@"; do
  rd=$runs/$n
  mkdir -p "$rd/slices"; chmod 0777 "$rd/slices"
  python3 -I -c "import json,sys;json.dump(json.load(open(sys.argv[1]))['plan'],open(sys.argv[2],'w'))" "$rd/slice-plan.json" "$rd/slices/plan.json"
  docker run --rm --network none --memory 1792m --memory-swap 1792m --cpus 2 -e PYTHONPATH=/app \
    -v "$rd":/b:ro -v "$rd/slices":/out -v "$tools":/tools:ro --entrypoint python -w /app "$img" \
    -B /tools/make_slices.py /b/bundle.json /out /out/plan.json > "$rd/slices/console.log" 2>&1
  echo "== $n rc=$?"; cut -c1-200 "$rd/slices/console.log"
done
