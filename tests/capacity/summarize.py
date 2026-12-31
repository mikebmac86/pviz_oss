# SPDX-License-Identifier: AGPL-3.0-only
"""Tabulate a capacity ladder: python3 summarize.py OUT_ROOT  ->  OUT_ROOT/CAPACITY.json, CAPACITY.md.

OUT_ROOT/<tier>/ is a run_tier.sh output directory; OUT_ROOT/<tier>/source.json describes the
repository (name, url, commit, tier label, target SLOC). Standard library only (runs on the host).
"""
import json
import statistics
import sys
from pathlib import Path

root = Path(sys.argv[1])
MiB = 1024 * 1024
tiers = []
for d in sorted(p for p in root.iterdir() if p.is_dir() and (p / "prescan.json").is_file()):
    src = json.loads((d / "source.json").read_text()) if (d / "source.json").is_file() else {}
    pre = json.loads((d / "prescan.json").read_text())
    runs = []
    # A run killed by the OOM killer or the watchdog has host.json but no run.json: still report it.
    for r in sorted(p / "run.json" for p in d.glob("run*") if (p / "run.json").is_file() or (p / "host.json").is_file()):
        rec = json.loads(r.read_text()) if r.is_file() else {"ok": False, "error": "no run.json (container killed)"}
        host = json.loads((r.parent / "host.json").read_text()) if (r.parent / "host.json").is_file() else {}
        samples = [ln.split("\t") for ln in (r.parent / "samples.tsv").read_text().splitlines()] \
            if (r.parent / "samples.tsv").is_file() else []
        runs.append({
            "run": r.parent.name, "ok": rec.get("ok"), "exit_code": host.get("exit_code"),
            "oom_killed": host.get("oom_killed"), "killed_by_watchdog": host.get("killed_by_watchdog") or None,
            "wall_s": rec.get("wall_s"), "stages": rec.get("stages"),
            "cpu_s": round((rec.get("cpu") or {}).get("usage_usec", 0) / 1e6, 1),
            "cpu_throttled_s": round((rec.get("cpu") or {}).get("throttled_usec", 0) / 1e6, 1),
            "memory_peak_mib": round((rec.get("memory_peak_bytes") or 0) / MiB),
            "memory_peak_after_analyze_mib": round((rec.get("memory_peak_after_analyze") or 0) / MiB),
            "children_maxrss_mib": round((rec.get("children_maxrss_kib") or 0) / 1024),
            "bundle_mib": round((rec.get("bundle_bytes") or 0) / MiB, 1),
            "compressed_mib": round((rec.get("compressed_bytes") or 0) / MiB, 1),
            "side_files_mib": round(sum((rec.get("side_files_bytes") or {}).values()) / MiB, 1),
            "scratch_mib": round(max(rec.get("scratch_bytes") or 0, host.get("scratch_peak_bytes_sampled") or 0) / MiB),
            "analysis_health": rec.get("analysis_health"),
            "pipeline_degradations": len(rec.get("pipeline_degradations") or []),
            "degraded_languages": sorted(x["language"] for x in (rec.get("language_analysis") or []) if x.get("degraded")),
            "language_fidelity": {x["language"]: x.get("fidelity") for x in (rec.get("language_analysis") or [])},
            "validation_ok": (rec.get("validation") or {}).get("ok"),
            "error": rec.get("error"), "samples": len(samples),
        })
    slices = []
    for s in sorted((d / "slices").glob("*.json")) if (d / "slices").is_dir() else []:
        x = json.loads(s.read_text())
        slices.append({"slice": x["slice"], "ok": x.get("ok"), "wall_s": x.get("wall_s"),
                       "memory_peak_mib": round((x.get("memory_peak_bytes") or 0) / MiB),
                       "error": (x.get("error") or "")[:200] or None})
    ok = [r for r in runs if r["ok"]]

    def stat(key):
        vals = [r[key] for r in ok if isinstance(r.get(key), (int, float))]
        if not vals:
            return None
        return {"min": min(vals), "median": statistics.median(vals), "max": max(vals)}
    tiers.append({"tier": src.get("tier", d.name), "dir": d.name, "source": src, "prescan": pre, "runs": runs,
                  "summary": {k: stat(k) for k in ("wall_s", "cpu_s", "memory_peak_mib", "scratch_mib", "bundle_mib",
                                                   "compressed_mib", "side_files_mib")},
                  "runs_ok": len(ok), "runs_total": len(runs), "slices": slices})

(root / "CAPACITY.json").write_text(json.dumps(tiers, indent=2))
md = ["# Capacity ladder results", "",
      "Limits per analysis run: 2 vCPU, 3 GiB RAM, no swap, 1024 pids, no network; slices: 2 vCPU, 1 GiB.", "",
      "| Tier | Repository @ commit | Eligible SLOC | Files | Languages (SLOC) | Runs ok | Wall s (min/med/max) | CPU s (med) | Peak MiB (min/med/max) | Scratch MiB (max) | Bundle MiB | Compressed MiB | Side files MiB | Health | Degradations |",
      "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
for t in tiers:
    s, src, pre = t["summary"], t["source"], t["prescan"]
    langs = ", ".join(f"{k} {v:,}" for k, v in sorted(pre["language_breakdown_sloc"].items(), key=lambda kv: -kv[1])[:3])
    f = lambda k, x="median": (s[k][x] if s.get(k) else "-")
    health = sorted({r["analysis_health"] for r in t["runs"] if r["ok"]})
    md.append(f"| {t['tier']} | {src.get('name', t['dir'])} @ {str(src.get('commit', ''))[:10]} | {pre['eligible_sloc']:,} | "
              f"{pre['eligible_files']:,} | {langs} | {t['runs_ok']}/{t['runs_total']} | "
              f"{f('wall_s', 'min')}/{f('wall_s')}/{f('wall_s', 'max')} | {f('cpu_s')} | "
              f"{f('memory_peak_mib', 'min')}/{f('memory_peak_mib')}/{f('memory_peak_mib', 'max')} | {f('scratch_mib', 'max')} | "
              f"{f('bundle_mib')} | {f('compressed_mib')} | {f('side_files_mib')} | {','.join(health) or '-'} | "
              f"{max((r['pipeline_degradations'] for r in t['runs'] if r['ok']), default='-')} |")
md += ["", "## Failed or stopped runs", ""]
for t in tiers:
    for r in t["runs"]:
        if not r["ok"]:
            md.append(f"- {t['tier']} {r['run']}: exit={r['exit_code']} oom={r['oom_killed']} "
                      f"watchdog={r['killed_by_watchdog']} error={(r['error'] or '')[:200]}")
md += ["", "## Slices (bundle of run 1, one container per slice, 1 GiB)", "",
       "| Tier | " + " | ".join(x["slice"] for x in (tiers[0]["slices"] if tiers else [])) + " |",
       "|---|" + "---|" * len(tiers[0]["slices"] if tiers else [])]
for t in tiers:
    md.append(f"| {t['tier']} | " + " | ".join(
        (f"{x['wall_s']} s / {x['memory_peak_mib']} MiB" if x["ok"] else f"FAIL ({x['memory_peak_mib']} MiB)")
        for x in t["slices"]) + " |")
(root / "CAPACITY.md").write_text("\n".join(md) + "\n")
print("\n".join(md))
