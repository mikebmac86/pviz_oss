# SPDX-License-Identifier: AGPL-3.0-only
"""Memory sampler for one capped analysis container (P7 memory assessment, PVIZ-RELAUNCH-010).

Runs as a second process inside the analysis container and appends one JSON line per sample to
OUT_JSONL until STOP_FILE exists (or the container ends). Nothing in the application imports it.

Per sample:
  t                 wall-clock epoch seconds
  cg                cgroup v2 of the container: memory.current, memory.peak, and from memory.stat
                    anon, file, kernel, slab, shmem, file_mapped, active_file, inactive_file,
                    sock, anon_thp; memory.events (max / oom / oom_kill); cpu usage_usec
  procs             every process of the container (its own PID namespace): pid, ppid, label,
                    rss and hwm (VmRSS / VmHWM), anon (RssAnon), pss and pss_anon (smaps_rollup:
                    proportional, so forked children sharing pages are not double-counted), threads

Labels: "parent" (the analysis Python process; the supervisor when the analyzer runs isolated),
"engine-child" (the isolated analyzer process, services.analyzer_process child, P7-optimize),
"py-worker" (forked ProcessPool children of either),
"goextract", "javaparser" / "kotlinparser" (JVM helpers), "rubyextract", "rustparser",
"sampler" (this process), "shell", or the command's basename.

RSS of different processes at different times must not be added up as a simultaneous peak:
the cgroup's memory.current / memory.peak is the simultaneous total (it also includes page cache
and kernel memory); per-process PSS at one sample adds up to that sample's process memory.

usage: python memsampler.py OUT_JSONL STOP_FILE [INTERVAL_S=0.5]
"""
import json
import os
import sys
import time
from pathlib import Path

CG = Path("/sys/fs/cgroup")
STAT_KEYS = ("anon", "file", "kernel", "slab", "shmem", "file_mapped", "active_file", "inactive_file", "sock",
             "anon_thp", "pagetables")
SELF = os.getpid()


def read(p):
    try:
        return Path(p).read_text()
    except OSError:
        return None


def kv(text):
    out = {}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            try:
                out[parts[0].rstrip(":")] = int(parts[1])
            except ValueError:
                pass
    return out


def label(pid, argv, ppid, analysis_pids, engine_pids=frozenset()):
    joined = " ".join(argv)
    base = os.path.basename(argv[0]) if argv else ""
    if pid == SELF:
        return "sampler"
    if "javaparser" in joined:
        return "javaparser"
    if "kotlinparser" in joined:
        return "kotlinparser"
    if "goextract" in joined:
        return "goextract"
    if "rubyextract" in joined or base.startswith("ruby"):
        return "rubyextract"
    if "rustparser" in joined:
        return "rustparser"
    if base.startswith("python"):
        if "start_here" in joined or "pviz_slice" in joined:
            return "start-here"
        if "services.analyzer_process" in joined:
            return "py-worker" if ppid in engine_pids else "engine-child"
        if "analyze_capped" in joined:
            # forked ProcessPool children inherit the command line: the parent is the one whose own
            # parent is not an analysis process
            return "py-worker" if ppid in analysis_pids else "parent"
        return base
    if base in ("sh", "bash", "dash"):
        return "shell"
    return base or "unknown"


def sample():
    st = kv(read(CG / "memory.stat"))
    cg = {"current": int((read(CG / "memory.current") or "0").strip() or 0),
          "peak": int((read(CG / "memory.peak") or "0").strip() or 0),
          **{k: st.get(k) for k in STAT_KEYS},
          "events": kv(read(CG / "memory.events")),
          "cpu_usec": kv(read(CG / "cpu.stat")).get("usage_usec")}
    raw = []
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        pid = int(d.name)
        status = read(d / "status")
        if status is None:
            continue
        argv = [a for a in (read(d / "cmdline") or "").split("\0") if a]
        if not argv:
            continue                                   # kernel threads / zombies
        raw.append((pid, argv, kv(status), kv(read(d / "smaps_rollup"))))
    analysis_pids = {pid for pid, argv, _s, _r in raw
                     if os.path.basename(argv[0]).startswith("python")
                     and ("analyze_capped" in " ".join(argv) or "services.analyzer_process" in " ".join(argv))}
    engine_pids = {pid for pid, argv, _s, _r in raw if "services.analyzer_process" in " ".join(argv)}
    procs = [{"pid": pid, "ppid": s.get("PPid"), "label": label(pid, argv, s.get("PPid"), analysis_pids, engine_pids),
              "rss": s.get("VmRSS"), "hwm": s.get("VmHWM"), "anon": s.get("RssAnon"),
              "pss": r.get("Pss"), "pss_anon": r.get("Pss_Anon"), "threads": s.get("Threads")}
             for pid, argv, s, r in raw]
    return {"t": round(time.time(), 3), "cg": cg, "procs": procs}


def main():
    out, stop = Path(sys.argv[1]), Path(sys.argv[2])
    interval = float(sys.argv[3]) if len(sys.argv) > 3 else 0.5
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a") as f:
        while not stop.exists():
            f.write(json.dumps(sample()) + "\n")
            f.flush()
            time.sleep(interval)
        f.write(json.dumps(sample()) + "\n")


if __name__ == "__main__":
    main()
