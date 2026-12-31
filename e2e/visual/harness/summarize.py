# SPDX-License-Identifier: AGPL-3.0-only
"""Automated findings table from findings.json (+ links.json). usage: summarize.py <capture_dir> <out.md> <title>
Lists technical rendering failures independently of any design judgement."""
import json, sys
from collections import defaultdict
from pathlib import Path

d = Path(sys.argv[1]); f = json.load(open(d / "findings.json")); links = json.load(open(d / "links.json")) if (d / "links.json").exists() else None
ALLOW_CONSOLE = ("status of 401",)  # anonymous /auth/me probes on public and auth pages are expected
rows = defaultdict(list)
for r in f["results"]:
    flags = []
    if r.get("nav_error"): flags.append("NAV_ERROR")
    if r.get("status") and r["status"] >= 400 and "notfound" not in r["slug"]: flags.append(f"HTTP_{r['status']}")
    if r.get("hydration_errors"): flags.append("HYDRATION")
    if r.get("page_errors"): flags.append("PAGE_ERROR")
    ce = [c for c in r["console_errors"] if not any(a in c for a in ALLOW_CONSOLE) and "not mocked" not in c]
    if ce: flags.append(f"CONSOLE({len(ce)})")
    if r.get("missing_assets"): flags.append(f"MISSING_ASSET({len(r['missing_assets'])})")
    if r.get("broken_images"): flags.append(f"BROKEN_IMG({len(r['broken_images'])})")
    if r.get("horizontal_overflow"): flags.append(f"H_OVERFLOW({r['scrollWidth']}px)")
    elif r.get("unclipped_overflow_count"): flags.append(f"CLIPPED_ELEMENTS({r['unclipped_overflow_count']})")
    if (r.get("cls") or 0) > 0.1: flags.append(f"CLS({r['cls']})")
    if r.get("action_errors"): flags.append("ACTION_FAILED")
    if r.get("unmocked_api"): flags.append(f"UNMOCKED({len(r['unmocked_api'])})")
    rows[r["slug"]].append((r["viewport"], flags, r))
with open(sys.argv[2], "w") as o:
    o.write(f"# {sys.argv[3]}\n\nAutomated technical checks only. Design quality is judged by human review (see FINDINGS.md).\n\n")
    o.write(f"Captured {f['captured_at']} · browser {f['browser']} · fixed clock {f.get('fixed_time')} · {len(f['results'])} captures\n\n")
    o.write("| page/state | viewport flags |\n|---|---|\n")
    for slug, items in rows.items():
        cells = "; ".join(f"**{vp}**: {', '.join(fl) if fl else 'ok'}" for vp, fl, _ in items)
        o.write(f"| `{slug}` | {cells} |\n")
    if links:
        o.write(f"\n## Links\n\nInternal links checked: {links['internal_checked']}; broken: {len(links['broken'])}; external (not fetched, offline): {len(links['external_not_checked'])}\n\n")
        for b in links["broken"]:
            o.write(f"- `{b['url']}` → {b.get('status')} (from {', '.join(b['linked_from'])})\n")
    o.write("\n## Details of flagged captures\n\n")
    for slug, items in rows.items():
        for vp, fl, r in items:
            if fl:
                o.write(f"- `{slug}` @ {vp}: {', '.join(fl)}")
                extra = (r.get("page_errors") or []) + r.get("hydration_errors", []) + r.get("missing_assets", []) + r.get("action_errors", []) + r.get("unmocked_api", [])
                if r.get("horizontal_overflow"): extra += r.get("unclipped_overflow_elements", [])[:3]
                if extra: o.write(" — " + " | ".join(dict.fromkeys(x[:160] for x in extra)))
                o.write("\n")
print("wrote", sys.argv[2])
