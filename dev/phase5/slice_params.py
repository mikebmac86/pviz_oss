#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase5/slice_params.py - slice params are validated by their own slice id's model.

Runs INSIDE the backend image, offline. Compares the pre-change schema module
(git HEAD copy, --old-schemas) with the current one:

  valid_params_same_argv    for every original slice id that takes params: the
                            frontend's defaults, the params recorded by the Phase 3
                            runs and non-default sets parse under both schemas and
                            build exactly the same pviz_slice.py argv
  invalid_params_rejected   values the old union silently reinterpreted as another
                            slice's params (out-of-range numbers, wrong enum values)
                            are now rejected; under the old schema they were accepted
  no_model_ids_unchanged    params for ids without a model still parse as before

Writes <out>/slice-params.json.

usage: slice_params.py --old-schemas FILE --out DIR
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, "/app")

VALID = {
    "blast-radius": [{"targetNodeId": "a.py"}, {"targetNodeId": "a.py", "direction": "incoming", "depth": 3,
                                                 "maxNodes": 50, "maxEdges": 60}],
    "hub-summary": [{}, {"topN": 25, "topReasonN": 8}, {"topN": 7}],
    "scc-graph": [{}, {"topN": 25, "topReasonN": 8, "topDirectoryN": 8}, {"topN": 7, "topDirectoryN": 3}],
    "directory-tree": [{"minNodes": 1, "maxDepth": None}, {"minNodes": 2, "maxDepth": 3}],
    "directory-metrics": [{"minNodes": 1, "maxDepth": None}, {"minNodes": 4}],
    "entrypoint-candidates": [{"topN": 25, "lowIncomingMax": 1, "highOutgoingMin": 10}, {"topN": 9}],
    "test-summary": [{"topN": 100, "includeFixturesAsTests": True, "includeTestToTestEdges": False,
                      "untouchedDirectoryTopN": 50},
                     {"topN": 9, "includeFixturesAsTests": False, "includeTestToTestEdges": True,
                      "untouchedDirectoryTopN": 7}],
    "test-list": [{"includeFixturesAsTests": True, "includeTestToTestEdges": False, "maxEdges": 0},
                  {"includeFixturesAsTests": False, "maxEdges": 9}],
    "language-facts": [{}, {"includeEmpty": True}],
    "language-facts-summary": [{"topN": 25}, {"topN": 9}],
    "symbol-list": [{"maxRows": 0}, {"language": "ruby", "kind": "method", "frameworkRole": "controller", "maxRows": 9}],
    "symbol-detail": [{"symbol": "X", "match": "suffix", "includeNeighbors": True, "maxEdges": 500},
                      {"symbol": "X", "includeNeighbors": False}],
}
INVALID = {
    "hub-summary": {"topN": 0},
    "scc-graph": {"topN": 0, "topDirectoryN": 3},
    "entrypoint-candidates": {"topN": 0},
    "language-facts-summary": {"topN": 0},
    "test-summary": {"topN": 0},
    "directory-tree": {"minNodes": 0},
    "blast-radius": {"targetNodeId": "a.py", "direction": "sideways"},
    "symbol-detail": {"symbol": "X", "match": "fuzzy"},
    "test-list": {"maxEdges": -1},
}
NO_MODEL = {"node-summary": {"topN": 5}, "edge-list": {}}


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old-schemas", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    old = load(Path(a.old_schemas), "old_slice_schemas")
    from schemas import slices as new
    from services.slice_runner import build_slice_argv

    def parse(mod, sid, params):
        r = mod.SliceRequest(bundleJobId="j", mode="full", slices=[sid], paramsBySlice={sid: params})
        v = r.paramsBySlice.get(sid, {})
        return v.model_dump() if hasattr(v, "model_dump") else dict(v)

    def argv(sid, params):
        return build_slice_argv(python_executable="python", cli_path=Path("/s/pviz_slice.py"), bundle_path=Path("/b.json"),
                                output_dir=Path("/o"), source_job_id="j", mode="full", slice_id=sid,
                                output_format="both", params=params)

    recorded = {}
    for fx in ("polyglot-mini", "pviz-app-snapshot", "sentinel"):
        for sid in VALID:
            rj = Path(f"/p3/reference-fixtures-20261025T161006Z/slicer/{fx}/{sid}/_run.json")
            if rj.exists() and json.loads(rj.read_text()).get("params"):
                recorded.setdefault(sid, []).append(json.loads(rj.read_text())["params"])

    results, failures = {}, []

    def record(name, ok, detail):
        results[name] = {"ok": bool(ok), **detail}
        if not ok:
            failures.append(name)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}", flush=True)

    compared, diffs = 0, []
    for sid, sets in VALID.items():
        for params in sets + recorded.get(sid, []):
            o, n = argv(sid, parse(old, sid, params)), argv(sid, parse(new, sid, params))
            compared += 1
            if o != n:
                diffs.append({"slice": sid, "params": params, "old": o[3:], "new": n[3:]})
    record("valid_params_same_argv", compared and not diffs, {"comparisons": compared, "differences": diffs})

    inv = {}
    for sid, params in INVALID.items():
        try:
            parse(old, sid, params)
            old_result = "accepted"
        except Exception:
            old_result = "rejected"
        try:
            parse(new, sid, params)
            new_result = "accepted"
        except Exception as e:
            new_result = "rejected: " + str(e).splitlines()[1].strip()[:140] if len(str(e).splitlines()) > 1 else "rejected"
        inv[sid] = {"params": params, "old": old_result, "new": new_result}
    record("invalid_params_rejected", all(v["new"].startswith("rejected") for v in inv.values())
           and sum(v["old"] == "accepted" for v in inv.values()) > 0, {"cases": inv})

    nm = {sid: [parse(old, sid, p), parse(new, sid, p)] for sid, p in NO_MODEL.items()}
    record("no_model_ids_unchanged", all(o == n for o, n in nm.values()), {"cases": nm})

    (out / "slice-params.json").write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    print(f"SLICE_PARAMS={'PASS' if not failures else 'FAIL'} ({len(results) - len(failures)}/{len(results)})"
          + (f" failed: {failures}" if failures else ""))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
