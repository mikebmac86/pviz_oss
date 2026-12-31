#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# One capacity tier: N resource-capped analysis runs of one pre-cloned source tree, then the slice set.
# usage: tests/capacity/run_tier.sh IMAGE SRC_DIR NAME OUT_DIR [RUNS=3]
#
# Limits (representative of the production host, 2 vCPU / 3.8 GiB, worker mem_limit 1792m):
#   analysis container: --cpus CAP_CPUS (default 2), --memory CAP_MEM (default 3g) with no swap, --pids-limit 1024,
#                       --network none, read-only source; wall clock CAP_WALL_S (default 2700 s;
#                       the production RQ job timeout is 1800 s); scratch disk CAP_DISK_GB
#                       (default 8) enforced by a watchdog that kills the container.
#                       CAP_JAVA_OPTS, when set, is passed as JAVA_TOOL_OPTIONS (JVM heap probes; unset by default).
#   slice containers:   --cpus 2, --memory 1g (production slice-worker mem_limit), one per slice.
# Every container is named pviz-cap-*, removed after use; scratch is removed between runs.
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
IMG=${1:?image}; SRC=${2:?src}; NAME=${3:?name}; OUT=${4:?out}; RUNS=${5:-3}
CAP_WALL_S=${CAP_WALL_S:-2700}; CAP_DISK_GB=${CAP_DISK_GB:-8}; MEM=${CAP_MEM:-3g}; CPUS=${CAP_CPUS:-2}
JAVA_ENV=(); [ -n "${CAP_JAVA_OPTS:-}" ] && JAVA_ENV=(-e "JAVA_TOOL_OPTIONS=$CAP_JAVA_OPTS")
SLICES=${CAP_SLICES:-"node-summary edge-summary scc-summary hub-summary directory-metrics entrypoint-candidates test-summary language-facts-summary symbol-list framework-summary framework-inventory call-diagnostics blast-radius"}
mkdir -p "$OUT"; chmod 0777 "$OUT"
envf="$repo/tests/backend-test.envfile"
pre="$OUT/prescan.json"
if [ ! -s "$pre" ]; then
  docker run --rm --name "pviz-cap-$NAME-prescan" --network none --cpus 2 --memory 3g -v "$SRC:/src:ro" \
    -v "$here:/cap:ro" --env-file "$envf" --entrypoint python "$IMG" /cap/prescan.py /src > "$pre.tmp" 2>"$OUT/prescan.err" \
    && tail -1 "$pre.tmp" > "$pre"; rm -f "$pre.tmp"
fi
PRE_FILES=$(python3 -c "import json;print(json.load(open('$pre'))['eligible_files'])")
PRE_SLOC=$(python3 -c "import json;print(json.load(open('$pre'))['eligible_sloc'])")
echo "tier $NAME: eligible_files=$PRE_FILES eligible_sloc=$PRE_SLOC" | tee "$OUT/tier.txt"
fail=0
for i in $(seq 1 "$RUNS"); do
  R="$OUT/run$i"; W="$OUT/work-run$i"; mkdir -p "$R" "$W"; chmod 0777 "$R" "$W"
  C="pviz-cap-$NAME-run$i"
  docker rm -f "$C" >/dev/null 2>&1 || true
  start=$(date +%s)
  docker run -d --name "$C" --network none --cpus "$CPUS" --memory "$MEM" --memory-swap "$MEM" --pids-limit 1024 \
    --env-file "$envf" -e PVIZ_WORK_DIR=/work -e PRE_FILES="$PRE_FILES" -e PRE_SLOC="$PRE_SLOC" "${JAVA_ENV[@]}" \
    -v "$SRC:/src:ro" -v "$W:/work" -v "$R:/out" -v "$here:/cap:ro" --entrypoint python "$IMG" \
    /cap/analyze_capped.py /src "cap-$NAME-$i" /out >/dev/null
  peak_disk=0; killed=""
  : > "$R/samples.tsv"
  while [ "$(docker inspect -f '{{.State.Running}}' "$C" 2>/dev/null)" = true ]; do
    el=$(( $(date +%s) - start ))
    mem=$(docker stats --no-stream --format '{{.MemUsage}}' "$C" 2>/dev/null | cut -d/ -f1 | tr -d ' ')
    d=$(du -sb "$W" 2>/dev/null | cut -f1); d=${d:-0}; [ "$d" -gt "$peak_disk" ] && peak_disk=$d
    printf '%s\t%s\t%s\n' "$el" "$mem" "$d" >> "$R/samples.tsv"
    if [ "$el" -gt "$CAP_WALL_S" ]; then killed="wall_clock>${CAP_WALL_S}s"; docker kill "$C" >/dev/null 2>&1; break; fi
    if [ "$d" -gt $(( CAP_DISK_GB * 1024 * 1024 * 1024 )) ]; then killed="scratch_disk>${CAP_DISK_GB}GB"; docker kill "$C" >/dev/null 2>&1; break; fi
    sleep 3
  done
  rc=$(docker wait "$C" 2>/dev/null); oom=$(docker inspect -f '{{.State.OOMKilled}}' "$C" 2>/dev/null)
  docker logs "$C" > "$R/container.log" 2>&1; docker rm -f "$C" >/dev/null 2>&1
  printf '{"run":%s,"exit_code":%s,"oom_killed":%s,"killed_by_watchdog":"%s","host_wall_s":%s,"scratch_peak_bytes_sampled":%s}\n' \
    "$i" "${rc:-null}" "${oom:-null}" "$killed" "$(( $(date +%s) - start ))" "$peak_disk" > "$R/host.json"
  echo "run$i rc=$rc oom=$oom killed=${killed:-no} wall=$(( $(date +%s) - start ))s $(grep -o 'CAPACITY_RUN.*' "$R/container.log" | tail -1 | cut -c1-200)" | tee -a "$OUT/tier.txt"
  # scratch belongs to the container user: remove it with the image itself
  docker run --rm --name "pviz-cap-$NAME-clean$i" --network none -v "$W:/work" --entrypoint sh "$IMG" -c 'rm -rf /work/* /work/.[!.]* 2>/dev/null; true'
  rmdir "$W" 2>/dev/null || true
  { [ "$rc" = 0 ] && [ -s "$R/bundle/bundle.json" ]; } || { fail=1; break; }
done
# Slices on the bundle of run 1 (one capped container per slice).
B="$OUT/run1/bundle"
if [ -s "$B/bundle.json" ]; then
  S="$OUT/slices"; mkdir -p "$S"; chmod 0777 "$S"
  node=$(python3 -c "
import json;b=json.load(open('$B/bundle.json'));n=b.get('nodes') or {}
it=n.values() if isinstance(n,dict) else n
x=next(iter(it),{});print(x.get('id') or x.get('node_id') or (list(n)[0] if isinstance(n,dict) and n else ''))")
  for sid in $SLICES; do
    params='{}'; [ "$sid" = blast-radius ] && params="{\"targetNodeId\": \"$node\"}"
    docker run --rm --name "pviz-cap-$NAME-slice-$sid" --network none --cpus 2 --memory 1g --memory-swap 1g \
      --pids-limit 512 --env-file "$envf" -v "$B:/b:ro" -v "$S:/out" -v "$here:/cap:ro" --entrypoint python "$IMG" \
      /cap/slice_capped.py /b/bundle.json "$sid" /out "$params" > "$S/$sid.log" 2>&1
    echo "slice $sid rc=$? $(grep -o 'SLICE_RUN.*' "$S/$sid.log" | cut -c1-160)" | tee -a "$OUT/tier.txt"
  done
fi
exit $fail
