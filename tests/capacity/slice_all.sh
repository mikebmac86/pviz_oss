#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# All 25 public slice ids on one kept bundle (P7 memory assessment, PVIZ-RELAUNCH-010).
# usage: tests/capacity/slice_all.sh IMAGE BUNDLE_DIR OUT_DIR
# One container per slice through services.slice_runner (the slice worker's call): --cpus 2,
# --memory SLICE_MEM (default 1024m, the production worker_slice mem_limit), no swap, no network.
# Each container's memory.peak is that slice's peak. Outputs are kept under OUT_DIR/<slice>/ so two
# bundles' slices can be compared with compare_slices.py. Parameters as in
# tests/backend/test_p3_worker_paths.py::test_all_25_public_slices_run_through_the_slice_worker.
# SLICE_SKIP="id ..." skips ids (P7-optimize: the unpatched framework-path on Terraform, measured separately).
# SLICE_MOUNT="host:container" adds one bind mount (P7-optimize: the unpatched slicer file over the patched one).
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
IMG=${1:?image}; B=${2:?bundle dir}; OUT=${3:?out}; MEM=${SLICE_MEM:-1024m}
envf="$repo/tests/backend-test.envfile"
mkdir -p "$OUT"; chmod 0777 "$OUT"
node=$(python3 -c "
import json;b=json.load(open('$B/bundle.json'));n=b.get('nodes') or {}
it=n.values() if isinstance(n,dict) else n
x=next(iter(it),{});print(x.get('id') or x.get('node_id') or '')")
IDS=$(docker run --rm --network none --entrypoint python "$IMG" -c \
  "import sys,typing;sys.path.insert(0,'/app');from schemas.slices import SliceId;print(' '.join(typing.get_args(SliceId)))")
n=0
for sid in $IDS; do
  case " ${SLICE_SKIP:-} " in *" $sid "*) echo "slice $sid skipped (SLICE_SKIP)"; continue;; esac
  case $sid in
    blast-radius) params="{\"targetNodeId\": \"$node\"}";;
    symbol-detail) params='{"symbol": "main", "match": "contains"}';;
    framework-detail|framework-path) params='{"target": "x", "match": "contains"}';;
    affected-tests) params="{\"file\": \"$node\"}";;
    *) params='{}';;
  esac
  docker run --rm --name "pviz-p7-slice-$sid" --network none --cpus 2 --memory "$MEM" --memory-swap "$MEM" \
    --pids-limit 512 ${SLICE_MOUNT:+-v $SLICE_MOUNT:ro} --env-file "$envf" -e SLICE_KEEP_OUTPUT=1 -v "$B:/b:ro" -v "$OUT:/out" -v "$here:/cap:ro" \
    --entrypoint python "$IMG" /cap/slice_capped.py /b/bundle.json "$sid" /out "$params" > "$OUT/$sid.log" 2>&1
  echo "slice $sid rc=$? $(grep -o 'SLICE_RUN.*' "$OUT/$sid.log" | cut -c1-200)"; n=$((n + 1))
done
echo "SLICES_DONE count=$n"
