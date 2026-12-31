#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Progressive capacity ladder: tiers in order, each only after the previous one was evaluated.
# usage: tests/capacity/ladder.sh IMAGE SOURCES_DIR OUT_ROOT TIER=NAME=URL[,TIER=NAME=URL...]
# Escalation stops (remaining tiers recorded as NOT RUN) when a tier has a failed, OOM-killed or
# watchdog-killed run, or its peak memory reaches 90 % of the analysis cap (CAP_MEM, 3g).
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
IMG=${1:?}; SRC=${2:?}; OUT=${3:?}; LIST=${4:?}
mkdir -p "$OUT"; : > "$OUT/LADDER.txt"
stop=""
IFS=, read -r -a TIERS <<<"$LIST"
for spec in "${TIERS[@]}"; do
  IFS='=' read -r tier name url <<<"$spec"
  d="$OUT/$tier-$name"; mkdir -p "$d"
  commit=$(cat "$SRC/$name.commit")
  printf '{"tier": "%s", "name": "%s", "url": "%s", "commit": "%s", "clone": "git clone --depth 1 --single-branch (default branch)"}\n' \
    "$tier" "$name" "$url" "$commit" > "$d/source.json"
  if [ -n "$stop" ]; then echo "$tier $name NOT RUN: $stop" | tee -a "$OUT/LADDER.txt"; continue; fi
  echo "$(date -u +%FT%TZ) tier $tier $name start" | tee -a "$OUT/LADDER.txt"
  bash "$here/run_tier.sh" "$IMG" "$SRC/$name" "$tier-$name" "$d" 3 > "$d/run_tier.log" 2>&1; rc=$?
  cat "$d/tier.txt" >> "$OUT/LADDER.txt"
  peak=$(python3 -c "
import json,glob
p=[json.load(open(f)).get('memory_peak_bytes',0) for f in glob.glob('$d/run*/run.json')]
print(max(p) if p else 0)")
  if [ "$rc" -ne 0 ]; then stop="tier $tier ($name) had a failed run (see $d)";
  elif [ "$peak" -ge $(( 3 * 1024 * 1024 * 1024 * 9 / 10 )) ]; then stop="tier $tier ($name) peaked at $((peak/1048576)) MiB (>= 90 % of the 3 GiB cap)"; fi
  echo "$(date -u +%FT%TZ) tier $tier $name done rc=$rc peak=$((peak/1048576))MiB ${stop:+STOP: $stop}" | tee -a "$OUT/LADDER.txt"
done
python3 "$here/summarize.py" "$OUT" > /dev/null
echo "LADDER_DONE" >> "$OUT/LADDER.txt"
