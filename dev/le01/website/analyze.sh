#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Analyze one pinned source tree with the current backend image, offline, with the worker's limits.
# usage: analyze.sh IMAGE SRC_TREE NAME OUT_DIR [MEMORY (default 1792m)] [CPUS (default 2)] [TIMEOUT_S (default 5400)]
set -euo pipefail
img=$1 src=$(readlink -f "$2") name=$3 out=$4 mem=${5:-1792m} cpus=${6:-2} tmo=${7:-5400}
tools=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$out"; chmod 0777 "$out"
# host scratch (a tmpfs would be charged to the container's memory cgroup); emptied by run_analysis.py
scratch=${LE01_DEMO_SCRATCH:-/workspace/pviz-relaunch/le01-demo-scratch}/$name
mkdir -p "$scratch"; chmod 0777 "$scratch"
cname="le01-demo-$(echo "$name" | tr -c 'a-zA-Z0-9_.-' '-' | cut -c1-50)"
set +e
timeout --kill-after=30 "$tmo" docker run --rm --name "$cname" --network none --memory "$mem" --memory-swap "$mem" --cpus "$cpus" \
  -e PYTHONPATH=/app -e PVIZ_WORK_DIR=/scratch/work \
  -v "$scratch":/scratch -v "$src":/src:ro -v "$tools":/tools:ro -v "$out":/out \
  --entrypoint python -w /app "$img" -B /tools/run_analysis.py /src "$name" "demo-$name" /out > "$out/console.log" 2>&1
rc=$?
set -e
if [ "$rc" -eq 124 ] || [ "$rc" -eq 137 ]; then docker kill "$cname" >/dev/null 2>&1 || true; fi
echo "$rc" > "$out/exit_code"
docker image inspect --format '{{.Id}}' "$img" > "$out/image_id"; echo "$img" > "$out/image_ref"
echo "analyze $name rc=$rc"
