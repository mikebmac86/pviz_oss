#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# One profiled, resource-capped analysis run (P7 memory assessment, PVIZ-RELAUNCH-010).
# usage: tests/capacity/profile_run.sh IMAGE SRC_DIR NAME OUT_DIR
#
# Same analysis path and isolation as run_tier.sh (analyze_capped.py: the worker's analyze ->
# validate -> inject -> recompress; --network none, read-only source, --pids-limit 1024, no swap),
# plus:
#   * memsampler.py inside the container (cgroup memory.current / peak / stat / events and per-process
#     RSS / PSS every PROF_INTERVAL s, default 0.5) -> OUT/mem.jsonl
#   * the engine's stdout with Docker timestamps (stage markers) -> OUT/container.log
#   * PROF_CPU_VIEW (default 2): the container sees that many online CPUs, so os.cpu_count() and the
#     engine's process pools match a 2 vCPU production host (this VM has 4); 0 = the host's view
#   * PROF_GC_LOG=1: JVM GC logs (-Xlog:gc) per helper JVM -> OUT/gc-<pid>.log
# Settings: CAP_MEM (default 3g), CAP_CPUS (2), CAP_CPUSET (P8: pin to host CPUs, e.g. 0-1; unset = any),
# CAP_PREFIX (container name prefix, default pviz-p7), CAP_JOB_ID (default p7-NAME), CAP_WALL_S (2700), CAP_DISK_GB (8), CAP_JAVA_OPTS
# (JAVA_TOOL_OPTIONS), PROF_ENV ("K=V K=V" extra environment), and the experiment switches of
# experiment_hooks.py (PROF_HOOKS, ...), forwarded into the container when set.
# Container name pviz-p7-<NAME>; removed after the run; scratch removed after the run.
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
IMG=${1:?image}; SRC=${2:?src}; NAME=${3:?name}; OUT=${4:?out}
MEM=${CAP_MEM:-3g}; CPUS=${CAP_CPUS:-2}; WALL=${CAP_WALL_S:-2700}; DISK_GB=${CAP_DISK_GB:-8}
VIEW=${PROF_CPU_VIEW:-2}; INTERVAL=${PROF_INTERVAL:-0.5}; PFX=${CAP_PREFIX:-pviz-p7}
mkdir -p "$OUT"; chmod 0777 "$OUT"
envf="$repo/tests/backend-test.envfile"
EXTRA=()
[ -n "${CAP_CPUSET:-}" ] && EXTRA+=(--cpuset-cpus "$CAP_CPUSET")
if [ "$VIEW" != 0 ]; then
  echo "0-$((VIEW - 1))" > "$OUT/cpu_online"; EXTRA+=(-v "$OUT/cpu_online:/sys/devices/system/cpu/online:ro")
fi
JOPTS=${CAP_JAVA_OPTS:-}
[ "${PROF_GC_LOG:-0}" = 1 ] && JOPTS="$JOPTS -Xlog:gc*:file=/out/gc-%p.log:uptime,time,level,tags"
[ -n "$JOPTS" ] && EXTRA+=(-e "JAVA_TOOL_OPTIONS=$JOPTS")
for kvp in ${PROF_ENV:-}; do EXTRA+=(-e "$kvp"); done
# experiment switches (experiment_hooks.py) and harness options are forwarded when set on the host
FWD=""
for v in PROF_HOOKS PROF_STREAM_JSON PROF_GC_BETWEEN_STAGES PROF_ENGINE_SUBPROCESS PROF_TRACEMALLOC PROF_CPROFILE_EXPORT PROF_CFG_ATTRS CAP_PRESCAN_BASIS CAP_ANALYZER PVIZ_GOEXTRACT_BATCH_SIZE PVIZ_ENGINE_SINGLE_EXPORT; do
  if [ -n "${!v:-}" ]; then EXTRA+=(-e "$v=${!v}"); FWD="$FWD $v=${!v}"; fi
done
pre="$OUT/prescan.json"
if [ ! -s "$pre" ]; then
  docker run --rm --name "$PFX-$NAME-prescan" --network none --cpus 2 --memory 3g ${CAP_CPUSET:+--cpuset-cpus $CAP_CPUSET} -v "$SRC:/src:ro" \
    -v "$here:/cap:ro" --env-file "$envf" --entrypoint python "$IMG" /cap/prescan.py /src > "$pre.tmp" 2>"$OUT/prescan.err" \
    && tail -1 "$pre.tmp" > "$pre"; rm -f "$pre.tmp"
fi
PRE_FILES=$(python3 -c "import json;print(json.load(open('$pre'))['eligible_files'])")
PRE_SLOC=$(python3 -c "import json;print(json.load(open('$pre'))['eligible_sloc'])")
W="$OUT/work"; mkdir -p "$W"; chmod 0777 "$W"
C="$PFX-$NAME"; docker rm -f "$C" >/dev/null 2>&1 || true
start=$(date +%s)
docker run -d --name "$C" --network none --cpus "$CPUS" --memory "$MEM" --memory-swap "$MEM" --pids-limit 1024 \
  --env-file "$envf" -e PVIZ_WORK_DIR=/work -e PRE_FILES="$PRE_FILES" -e PRE_SLOC="$PRE_SLOC" "${EXTRA[@]}" \
  -v "$SRC:/src:ro" -v "$W:/work" -v "$OUT:/out" -v "$here:/cap:ro" --entrypoint sh "$IMG" -c \
  "python /cap/memsampler.py /out/mem.jsonl /out/.stop $INTERVAL & python /cap/analyze_capped.py /src ${CAP_JOB_ID:-p7-$NAME} /out; rc=\$?; touch /out/.stop; sleep 1; exit \$rc" >/dev/null
peak_disk=0; killed=""
while [ "$(docker inspect -f '{{.State.Running}}' "$C" 2>/dev/null)" = true ]; do
  el=$(( $(date +%s) - start ))
  d=$(du -sb "$W" 2>/dev/null | cut -f1); d=${d:-0}; [ "$d" -gt "$peak_disk" ] && peak_disk=$d
  printf '%s\t%s\n' "$(date +%s)" "$d" >> "$OUT/disk.tsv"
  if [ "$el" -gt "$WALL" ]; then killed="wall_clock>${WALL}s"; docker kill "$C" >/dev/null 2>&1; break; fi
  if [ "$d" -gt $(( DISK_GB * 1024 * 1024 * 1024 )) ]; then killed="scratch_disk>${DISK_GB}GB"; docker kill "$C" >/dev/null 2>&1; break; fi
  sleep 2
done
rc=$(docker wait "$C" 2>/dev/null); oom=$(docker inspect -f '{{.State.OOMKilled}}' "$C" 2>/dev/null)
docker logs -t "$C" > "$OUT/container.log" 2>&1; docker rm -f "$C" >/dev/null 2>&1
printf '{"name":"%s","image":"%s","mem":"%s","cpus":"%s","cpu_view":"%s","java_tool_options":"%s","prof_env":"%s","exit_code":%s,"oom_killed":%s,"killed_by_watchdog":"%s","host_start":%s,"host_wall_s":%s,"scratch_peak_bytes_sampled":%s}\n' \
  "$NAME" "$IMG" "$MEM" "$CPUS" "$VIEW" "$JOPTS" "$(echo "${PROF_ENV:-}$FWD" | sed 's/"/\\"/g')" "${rc:-null}" "${oom:-null}" "$killed" "$start" "$(( $(date +%s) - start ))" "$peak_disk" > "$OUT/host.json"
echo "$NAME rc=$rc oom=$oom killed=${killed:-no} wall=$(( $(date +%s) - start ))s $(grep -o 'CAPACITY_RUN.*' "$OUT/container.log" | tail -1 | cut -c1-220)"
# EE01: CAP_HASH_ARTIFACTS=1 digests every intermediate artifact of the scratch store (hash_artifacts.py), in a separate
# container after the measured one has exited, before the scratch is removed -> OUT/artifact_hashes.json
if [ "${CAP_HASH_ARTIFACTS:-0}" = 1 ] && [ -d "$W" ]; then
  docker run --rm --name "$PFX-$NAME-hash" --network none --cpus 2 ${CAP_CPUSET:+--cpuset-cpus $CAP_CPUSET} \
    --memory "${CAP_INSPECT_MEM:-4g}" --memory-swap "${CAP_INSPECT_MEM:-4g}" -v "$W:/work:ro" -v "$OUT:/out" -v "$here:/cap:ro" \
    --entrypoint python "$IMG" /cap/hash_artifacts.py /work /out/artifact_hashes.json > "$OUT/hash.log" 2>&1 \
    || echo "hash failed rc=$?" >> "$OUT/hash.log"
fi
tc=$(date +%s.%N)
docker run --rm --name "$PFX-$NAME-clean" --network none -v "$W:/work" --entrypoint sh "$IMG" -c 'rm -rf /work/* /work/.[!.]* 2>/dev/null; true'
python3 -c "import json,sys,time;p=sys.argv[1];d=json.load(open(p));d['scratch_cleanup_s']=round(time.time()-float(sys.argv[2]),2);d['cpuset']=sys.argv[3];json.dump(d,open(p,'w'))" "$OUT/host.json" "$tc" "${CAP_CPUSET:-}"
rmdir "$W" 2>/dev/null || true
# P8: the bundle's contents are read in a separate container (inspect_bundle.py -> OUT/bundle_info.json), never in the
# measured one; CAP_INSPECT_MEM (default 4g) bounds it.
if [ -s "$OUT/bundle/bundle.json" ] && [ "${CAP_INSPECT:-1}" = 1 ]; then
  docker run --rm --name "$PFX-$NAME-inspect" --network none --cpus 2 ${CAP_CPUSET:+--cpuset-cpus $CAP_CPUSET} \
    --memory "${CAP_INSPECT_MEM:-4g}" --memory-swap "${CAP_INSPECT_MEM:-4g}" -v "$OUT:/out" -v "$here:/cap:ro" \
    --entrypoint python "$IMG" /cap/inspect_bundle.py /out/bundle /out/bundle_info.json > "$OUT/inspect.log" 2>&1 \
    || echo "inspect failed rc=$?" >> "$OUT/inspect.log"
fi
# analyze_capped keeps the bundle; kept only with PROF_KEEP_BUNDLE=1 (output comparisons), else the sizes in run.json suffice
[ "${PROF_KEEP_BUNDLE:-0}" = 1 ] || rm -rf "$OUT/bundle"
