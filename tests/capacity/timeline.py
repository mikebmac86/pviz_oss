# SPDX-License-Identifier: AGPL-3.0-only
"""Stage-attributed memory timeline of one profiled run (P7, PVIZ-RELAUNCH-010). Standard library only.

usage: python3 timeline.py RUN_DIR [TITLE]
Reads RUN_DIR/mem.jsonl (memsampler.py), RUN_DIR/container.log (docker logs -t: the engine's stage
markers), RUN_DIR/host.json and RUN_DIR/run.json. Writes:
  RUN_DIR/stages.json   one row per stage: start/end (s from container start), duration, cgroup memory
                        max / at end (current, anon, file), max PSS per process label, memory.max events
  RUN_DIR/stages.md     the same as a table
  RUN_DIR/timeline.svg  memory over time: cgroup total, anon, page cache, PSS per process label, stage
                        boundaries, the container limit

Stages are cut at the engine's own markers (BUILDPIPE / BUCKETS / EXPORT / [ANALYZER] / [VALIDATION]);
the markers have one-second resolution. Labelled process memory is PSS summed per label within one
sample (simultaneous), then the maximum over the stage.
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

MIB = 1024 * 1024
TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+)Z (.*)$")
CUTS = [  # (regex on the log text, stage that starts there; {0} = first group)
    (re.compile(r"\[HARNESS\] scope_measured"), "engine startup + discovery"),
    (re.compile(r"BUILDPIPE:init_ctx_begin"), "pipeline init + Python analysis (classic)"),
    (re.compile(r"BUCKETS:begin\b"), "bucket classification"),
    (re.compile(r"BUCKETS:(\w+)_start\b"), "{0} analyzer"),
    (re.compile(r"BUCKETS:(\w+)_done\b"), "after {0} analyzer"),
    (re.compile(r"BUILDPIPE:publish_canonical_begin"), "publish canonical graph"),
    (re.compile(r"BUILDPIPE:prepare_zones_mode_begin"), "zones"),
    (re.compile(r"BUILDPIPE:cleanup_temp_begin"), "cleanup + normalize"),
    (re.compile(r"EXPORT:nodefacts_loaded"), "export pass {n}"),
    (re.compile(r"EXPORT:dual_format_generated"), "write bundles"),
    (re.compile(r"\[ANALYZER\] Bundle health"), "analyzer finalize (START_HERE, side files)"),
    (re.compile(r"\[VALIDATION\]"), "artifact validation"),
    (re.compile(r"\[WORKER\] Recompressed"), "inject + recompress done"),
    (re.compile(r"CAPACITY_RUN"), "end"),
]
PALETTE = {"cgroup": "#111827", "anon": "#2563eb", "file": "#9ca3af", "parent": "#059669", "engine-child": "#0d9488", "py-worker": "#d97706",
           "goextract": "#dc2626", "javaparser": "#7c3aed", "kotlinparser": "#db2777", "rubyextract": "#b91c1c",
           "rustparser": "#0891b2"}


def parse_ts(s):
    return datetime.fromisoformat(s[:26]).timestamp() + 0  # UTC (Docker timestamps are Z)


def load(run):
    samples = [json.loads(l) for l in (run / "mem.jsonl").read_text().splitlines() if l.strip()]
    lines = []
    for raw in (run / "container.log").read_text(errors="replace").splitlines():
        m = TS.match(raw)
        if m:
            lines.append((datetime.fromisoformat(m.group(1)[:26] + "+00:00").timestamp(), m.group(2)))
    return samples, lines


def cuts(lines, t0):
    out, seen_export, used = [(t0, "start (scope measurement, worker pre-check)")], 0, set()
    for t, text in lines:
        for rx, name in CUTS:
            m = rx.search(text)
            if not m:
                continue
            if name == "export pass {n}":
                seen_export += 1
                name = f"export pass {seen_export}"
            elif "{0}" in name:
                name = name.format(m.group(1))
            if name in used and not name.startswith("export"):
                break
            used.add(name)
            out.append((t, name))
            break
    out.sort(key=lambda x: x[0])
    return out


def label_sums(sample):
    sums = {}
    for p in sample["procs"]:
        if p["label"] in ("sampler", "shell", "sleep"):
            continue
        sums[p["label"]] = sums.get(p["label"], 0) + (p.get("pss") or p.get("rss") or 0) * 1024
    return sums


def stages(samples, cut_list, t_end):
    rows = []
    t0 = samples[0]["t"]
    bounds = cut_list + [(t_end, "_end")]
    for (ta, name), (tb, _n) in zip(bounds, bounds[1:]):
        if name == "end":
            continue
        inside = [s for s in samples if ta <= s["t"] < tb] or [min(samples, key=lambda s: abs(s["t"] - ta))]
        last = inside[-1]
        lab = {}
        for s in inside:
            for k, v in label_sums(s).items():
                lab[k] = max(lab.get(k, 0), v)
        ev0 = inside[0]["cg"]["events"].get("max", 0)
        rows.append({"stage": name, "start_s": round(ta - t0, 1), "end_s": round(tb - t0, 1),
                     "duration_s": round(tb - ta, 1),
                     "cgroup_max_mib": round(max(s["cg"]["current"] for s in inside) / MIB),
                     "anon_max_mib": round(max(s["cg"]["anon"] or 0 for s in inside) / MIB),
                     "file_max_mib": round(max(s["cg"]["file"] or 0 for s in inside) / MIB),
                     "cgroup_end_mib": round(last["cg"]["current"] / MIB),
                     "anon_end_mib": round((last["cg"]["anon"] or 0) / MIB),
                     "pss_max_mib_by_label": {k: round(v / MIB) for k, v in sorted(lab.items(), key=lambda x: -x[1])},
                     "memory_max_events": last["cg"]["events"].get("max", 0) - ev0, "samples": len(inside)})
    return rows


def svg(samples, cut_list, limit, title, path):
    W, H, L, R, T, B = 1200, 520, 70, 220, 40, 110
    t0, t1 = samples[0]["t"], samples[-1]["t"]
    ymax = max([limit or 0] + [s["cg"]["current"] for s in samples]) / MIB * 1.08
    X = lambda t: L + (t - t0) / max(t1 - t0, 1) * (W - L - R)
    Y = lambda mib: T + (1 - mib / ymax) * (H - T - B)
    series = {"cgroup": [], "anon": [], "file": []}
    labels = sorted({p["label"] for s in samples for p in s["procs"]} - {"sampler", "shell", "sleep"})
    for k in labels:
        series[k] = []
    for s in samples:
        series["cgroup"].append((s["t"], s["cg"]["current"] / MIB))
        series["anon"].append((s["t"], (s["cg"]["anon"] or 0) / MIB))
        series["file"].append((s["t"], (s["cg"]["file"] or 0) / MIB))
        sums = label_sums(s)
        for k in labels:
            series[k].append((s["t"], sums.get(k, 0) / MIB))
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="sans-serif" font-size="11">',
           f'<rect width="{W}" height="{H}" fill="white"/>', f'<text x="{L}" y="22" font-size="14" font-weight="bold">{title}</text>']
    for i in range(6):
        v = ymax / 1.08 * i / 5
        out.append(f'<line x1="{L}" x2="{W-R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" stroke="#e5e7eb"/>'
                   f'<text x="{L-6}" y="{Y(v)+4:.1f}" text-anchor="end">{v:,.0f}</text>')
    out.append(f'<text x="14" y="{T+(H-T-B)/2}" transform="rotate(-90 14 {T+(H-T-B)/2})">MiB</text>')
    span = t1 - t0
    step = max(10, round(span / 10 / 10) * 10)
    tt = 0
    while tt <= span:
        out.append(f'<text x="{X(t0+tt):.1f}" y="{H-B+16}" text-anchor="middle">{tt:.0f}s</text>')
        tt += step
    if limit:
        out.append(f'<line x1="{L}" x2="{W-R}" y1="{Y(limit/MIB):.1f}" y2="{Y(limit/MIB):.1f}" stroke="#ef4444" stroke-dasharray="6 4"/>'
                   f'<text x="{W-R+4}" y="{Y(limit/MIB)+4:.1f}" fill="#ef4444">limit {limit/MIB:,.0f} MiB</text>')
    for i, (t, name) in enumerate(cut_list):
        x = X(t)
        out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{T}" y2="{H-B}" stroke="#cbd5e1" stroke-dasharray="2 3"/>'
                   f'<text x="{x+2:.1f}" y="{H-B+30 + (i % 4) * 14}" fill="#475569">{i+1}</text>')
    for k, pts in series.items():
        if not pts or max(v for _t, v in pts) < 5:
            continue
        color = PALETTE.get(k, "#6b7280")
        dash = ' stroke-dasharray="4 3"' if k in ("anon", "file") else ""
        width = 2.2 if k == "cgroup" else 1.4
        d = " ".join(f"{X(t):.1f},{Y(v):.1f}" for t, v in pts)
        out.append(f'<polyline fill="none" stroke="{color}" stroke-width="{width}"{dash} points="{d}"/>')
    ly = T
    for k in series:
        if not series[k] or max(v for _t, v in series[k]) < 5:
            continue
        name = {"cgroup": "cgroup total (memory.current)", "anon": "cgroup anon", "file": "cgroup page cache"}.get(k, f"{k} (PSS)")
        out.append(f'<line x1="{W-R+8}" x2="{W-R+28}" y1="{ly}" y2="{ly}" stroke="{PALETTE.get(k, "#6b7280")}" stroke-width="2"/>'
                   f'<text x="{W-R+32}" y="{ly+4}">{name}</text>')
        ly += 16
    ly += 10
    for i, (t, name) in enumerate(cut_list):
        if ly > H - 10:
            break
        out.append(f'<text x="{W-R+8}" y="{ly}" fill="#475569">{i+1} {name[:34]}</text>')
        ly += 13
    out.append("</svg>")
    path.write_text("\n".join(out))


def main():
    run = Path(sys.argv[1])
    title = sys.argv[2] if len(sys.argv) > 2 else run.name
    samples, lines = load(run)
    t0 = samples[0]["t"]
    cut_list = cuts(lines, t0)
    rows = stages(samples, cut_list, samples[-1]["t"])
    host = json.loads((run / "host.json").read_text()) if (run / "host.json").exists() else {}
    rj = json.loads((run / "run.json").read_text()) if (run / "run.json").exists() else {}
    limit = None
    try:
        limit = int((rj.get("cgroup_limits") or {}).get("memory.max"))
    except (TypeError, ValueError):
        pass
    peak = max(s["cg"]["peak"] for s in samples)
    # memory.peak is monotonic: the first sample showing (within 1 MiB of) the final peak bounds when it happened
    first = next(s for s in samples if s["cg"]["peak"] >= peak - MIB)
    idx = samples.index(first)
    prev_t = samples[idx - 1]["t"] if idx else first["t"]
    peak_stage = next((r["stage"] for r in rows if r["start_s"] <= prev_t - t0 + 0.25 and prev_t - t0 < r["end_s"]), None)
    summary = {"run": run.name, "ok": rj.get("ok"), "exit_code": host.get("exit_code"), "oom_killed": host.get("oom_killed"),
               "wall_s": rj.get("wall_s") or host.get("host_wall_s"), "memory_peak_mib": round(peak / MIB),
               "memory_max_events": samples[-1]["cg"]["events"].get("max", 0),
               "oom_kill_events": samples[-1]["cg"]["events"].get("oom_kill", 0),
               "cpu_s": round((samples[-1]["cg"].get("cpu_usec") or 0) / 1e6, 1),
               "limit_mib": round(limit / MIB) if limit else None,
               "peak_reached_between_s": [round(prev_t - t0, 1), round(first["t"] - t0, 1)], "peak_stage": peak_stage,
               "process_hwm_mib": {}, "stages": rows}
    for s in samples:
        for p in s["procs"]:
            if p["label"] in ("sampler", "shell", "sleep"):
                continue
            summary["process_hwm_mib"][p["label"]] = max(summary["process_hwm_mib"].get(p["label"], 0), round((p.get("hwm") or 0) / 1024))
    (run / "stages.json").write_text(json.dumps(summary, indent=1))
    md = [f"# {title}", "", f"ok={summary['ok']} wall={summary['wall_s']} s cpu={summary['cpu_s']} s "
          f"cgroup peak={summary['memory_peak_mib']} MiB limit={summary['limit_mib']} MiB memory.max events={summary['memory_max_events']} "
          f"oom_kill={summary['oom_kill_events']}", "",
          f"memory.peak reached between {summary['peak_reached_between_s'][0]} s and {summary['peak_reached_between_s'][1]} s "
          f"(stage: {summary['peak_stage']})", "",
          f"Per-process high-water marks (VmHWM, not simultaneous): {summary['process_hwm_mib']}", "",
          "| # | Stage | Start s | Duration s | cgroup max MiB | anon max | page cache max | cgroup at end | PSS max by process (MiB) | memory.max events |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        md.append(f"| {i} | {r['stage']} | {r['start_s']} | {r['duration_s']} | {r['cgroup_max_mib']} | {r['anon_max_mib']} | "
                  f"{r['file_max_mib']} | {r['cgroup_end_mib']} | {', '.join(f'{k} {v}' for k, v in r['pss_max_mib_by_label'].items())} | "
                  f"{r['memory_max_events']} |")
    (run / "stages.md").write_text("\n".join(md) + "\n")
    svg(samples, cut_list, limit, title, run / "timeline.svg")
    print(json.dumps({k: summary[k] for k in ("run", "ok", "wall_s", "memory_peak_mib", "peak_stage", "memory_max_events",
                                              "process_hwm_mib")}))


if __name__ == "__main__":
    main()
