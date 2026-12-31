#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/overhaul/demo_counts.py - call coverage of the demo runs against the published demo data.

    python dev/overhaul/demo_counts.py RUNS_DIR [frontend/lib/demoData.generated.ts]

Figures as the demo pages define them (dev/le01/website/facts.py call_facts): call sites, resolved in the repository, external,
ambiguous, unresolved; "in-repo rate" = resolved / (resolved + ambiguous + unresolved), the calls that can reach repository code.
DYNAMIC calls (decided at run time; accuracy overhaul) are outside that rate -- it is the RESOLUTION rate, of the calls the
source could settle -- and shown in their own column; COVERAGE = resolved / (resolved + ambiguous + unresolved + dynamic)
is the share of the calls that may reach repository code whose target is known.
"""
import json
import sys
from pathlib import Path

runs = Path(sys.argv[1])
ts = Path(sys.argv[2] if len(sys.argv) > 2 else "frontend/lib/demoData.generated.ts")
s = ts.read_text(encoding="utf-8")
i = s.index("export const DEMOS: Demo[] = ") + len("export const DEMOS: Demo[] = ")
old = {d["id"]: d["headline"] for d in json.loads(s[i:s.rindex(";")])}


def now(run: Path):
    b = json.loads((run / "bundle.json").read_text(encoding="utf-8"))
    tot = {"call_sites_total": 0, "RESOLVED_INTERNAL": 0, "EXTERNAL": 0, "AMBIGUOUS": 0, "UNRESOLVED": 0, "DYNAMIC": 0}
    for v in b["call_graph"]["summary"]["by_language"].values():
        for k in tot:
            tot[k] += int(v.get(k) or 0)
    return tot


def rate(r, a, u, d=0):
    return round(100 * r / (r + a + u + d)) if (r + a + u + d) else 0


print("| demo | call sites (was -> now) | resolved in repo | external | ambiguous | unresolved | dynamic (now) | resolution rate | coverage (now) |")
print("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
tot_old = {"s": 0, "r": 0, "e": 0, "a": 0, "u": 0, "d": 0}
tot_new = dict(tot_old)
for did in old:
    run = runs / did
    if not (run / "bundle.json").is_file():
        print(f"| {did} | (no run) | | | | | | | |")
        continue
    h = old[did]
    cb = h.get("callBreakdown") or {}
    o = {"s": h.get("callSites", 0), "r": cb.get("resolved", 0), "e": cb.get("external", 0), "a": cb.get("ambiguous", 0), "u": cb.get("unresolved", 0), "d": cb.get("dynamic", 0)}
    n = now(run)
    nn = {"s": n["call_sites_total"], "r": n["RESOLVED_INTERNAL"], "e": n["EXTERNAL"], "a": n["AMBIGUOUS"], "u": n["UNRESOLVED"], "d": n["DYNAMIC"]}
    for k in o:
        tot_old[k] += o[k]
        tot_new[k] += nn[k]
    print(f"| {did} | {o['s']:,} -> {nn['s']:,} | {o['r']:,} -> {nn['r']:,} | {o['e']:,} -> {nn['e']:,} | {o['a']:,} -> {nn['a']:,} | "
          f"{o['u']:,} -> {nn['u']:,} | {nn['d']:,} | {rate(o['r'], o['a'], o['u'])}% -> {rate(nn['r'], nn['a'], nn['u'])}% | {rate(nn['r'], nn['a'], nn['u'], nn['d'])}% |")
print(f"| **all** | {tot_old['s']:,} -> {tot_new['s']:,} | {tot_old['r']:,} -> {tot_new['r']:,} | {tot_old['e']:,} -> {tot_new['e']:,} | "
      f"{tot_old['a']:,} -> {tot_new['a']:,} | {tot_old['u']:,} -> {tot_new['u']:,} | {tot_new['d']:,} | "
      f"{rate(tot_old['r'], tot_old['a'], tot_old['u'])}% -> {rate(tot_new['r'], tot_new['a'], tot_new['u'])}% | "
      f"{rate(tot_new['r'], tot_new['a'], tot_new['u'], tot_new['d'])}% |")
