# SPDX-License-Identifier: AGPL-3.0-only
"""Build the focused-slice plan of each demo from its reference bundle (read-only).

usage: python3 -I slice_plans.py RUNS NAME... ; writes RUNS/NAME/slice-plan.json
Target = the production file/package with the most distinct structural importers
(test-only edges and non-structural edges excluded; paths with a test/spec segment skipped).
"""
import json, re, sys
from collections import Counter
from pathlib import Path

runs = Path(sys.argv[1])
# Lobsters: the top-ranked node, config/initializers/console_methods.rb, is a resolution artifact
# (it reopens `module Rails`, so every Rails.* call is attributed to it); see source-verification/.
OVERRIDE = {"lobsters": "app/models/user.rb"}
sys.path.insert(0, str(Path(__file__).parent))
from facts import TESTY  # noqa: E402
for name in sys.argv[2:]:
    rd = runs / name
    B = json.load(open(rd / "bundle.json"))
    nodes = set(B["nodes"])
    fin = Counter()
    seen = set()
    for e in B["edges"]:
        sc = e.get("scope")
        if e["dst"] not in nodes or e["src"] == e["dst"] or e.get("structural") is False:
            continue
        if isinstance(sc, dict) and sc.get("production") is False and sc.get("test") is True:
            continue
        if (e["src"], e["dst"]) in seen:
            continue
        seen.add((e["src"], e["dst"]))
        fin[e["dst"]] += 1
    target = OVERRIDE.get(name) or next(k for k, _ in fin.most_common() if not TESTY.search(k))
    fw = B["framework"]["summary"]
    plan = [
        {"slice": "scc-summary", "mode": "cycles"},
        {"slice": "hub-summary", "mode": "hubs", "params": {"topN": 15, "topReasonN": 5}},
        {"slice": "blast-radius", "mode": "blast-radius", "params": {"targetNodeId": target, "direction": "incoming", "depth": 2, "maxNodes": 300, "maxEdges": 1500}},
    ]
    if fw.get("frameworks_detected"):
        plan.append({"slice": "framework-summary", "mode": "frameworks"})
        if any(k in (fw.get("registrations_by_kind") or {}) for k in ("ROUTE_HANDLER", "FILE_ROUTE", "RPC_IMPLEMENTATION")):
            plan.append({"slice": "framework-inventory", "mode": "frameworks", "params": {"kind": "endpoints", "maxRows": 200}})
    # call-diagnostics: the symbol with the most distinct calling files (resolved internal calls)
    callers = {}
    for e in B["call_graph"]["edges"]:
        callers.setdefault(e["callee_symbol"], set()).add(e["caller_file"])
    # Lobsters artifacts: files that reopen framework constants (`module Rails`, `module RSpec`) receive every
    # `Rails.*` / `RSpec.*` call (see the demo's limitations)
    callers = {s: f for s, f in callers.items()
               if not s.startswith(("config/initializers/console_methods.rb#", "lib/tasks/build.rake#RSpec"))}
    top_symbol = max(callers, key=lambda s: (len(callers[s]), s)) if callers else target
    plan.insert(3, {"slice": "affected-tests", "mode": "affected-tests", "params": {"symbol": top_symbol, "match": "exact", "maxRows": 100}})
    plan.append({"slice": "call-diagnostics", "mode": "call-diagnostics", "params": {"status": ["RESOLVED_INTERNAL"], "symbol": top_symbol, "match": "exact", "maxRows": 200}})
    for p in plan:
        p["job"] = f"demo-{name}"
    json.dump({"target": target, "target_fan_in": fin[target], "top_called_symbol": top_symbol, "plan": plan}, open(rd / "slice-plan.json", "w"), indent=1)
    print(name, target, fin[target], top_symbol, len(callers.get(top_symbol, ())))
