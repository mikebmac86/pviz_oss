# SPDX-License-Identifier: AGPL-3.0-only
"""Generate focused slices of one bundle with the product's slice runner (inside the backend image).

usage (cwd /app, PYTHONPATH=/app):
  python /tools/make_slices.py BUNDLE_JSON OUT_DIR PLAN_JSON
PLAN_JSON: [{"slice": id, "mode": mode, "params": {...}}, ...]. Each slice runs as its own
request through services.slice_runner.run_slice_request (the slice worker's call), output
format "standard" (2026-12-12: the compressed encoding is retired). Writes OUT_DIR/slices.json with argv, status, files and sizes.
"""
import json, sys, time
from pathlib import Path
from schemas.slices import SliceRequest
from services.slice_runner import run_slice_request
from services.engine_identity import engine_version as _slicer_id

bundle, out, plan = Path(sys.argv[1]), Path(sys.argv[2]), json.load(open(sys.argv[3]))
out.mkdir(parents=True, exist_ok=True)
rec = {"slicer": _slicer_id(), "bundle": bundle.name, "slices": []}
for item in plan:
    sid = item["slice"]
    req = SliceRequest(bundleJobId=item.get("job", "demo"), mode=item["mode"], slices=[sid], outputFormat="standard",
                       paramsBySlice={sid: item["params"]} if item.get("params") else {})
    before = {p.name for p in out.glob("*.json")}
    t0 = time.time()
    try:
        ex = run_slice_request(request=req, bundle_path=bundle, output_dir=out, backend_root=Path("/app"), budget_seconds=int(__import__("os").environ.get("SLICE_TIMEOUT", "900")))
        files = sorted({p.name for p in out.glob("*.json")} - before - {"slices.json"})
        rec["slices"].append({"slice": sid, "params": item.get("params") or {}, "ok": True, "seconds": round(time.time() - t0, 1),
                              "files": {f: (out / f).stat().st_size for f in files}, "argv": ex[0]["argv"][2:]})
    except Exception as e:
        rec["slices"].append({"slice": sid, "params": item.get("params") or {}, "ok": False, "error": f"{type(e).__name__}: {str(e)[:600]}"})
    print(sid, rec["slices"][-1].get("ok"), rec["slices"][-1].get("files") or rec["slices"][-1].get("error"), flush=True)
json.dump(rec, open(out / "slices.json", "w"), indent=1)
