# SPDX-License-Identifier: AGPL-3.0-only
"""One slice of a capacity bundle through services.slice_runner (the slice worker's call), in a capped
container. usage: python slice_capped.py BUNDLE SLICE_ID OUT_DIR [PARAMS_JSON]; writes OUT_DIR/<slice>.json.
SLICE_KEEP_OUTPUT=1 also copies the slice output files to OUT_DIR/<slice>/ (output comparisons)."""
import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, "/app")
bundle, sid, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
params = json.loads(sys.argv[4]) if len(sys.argv) > 4 else {}
CG = Path("/sys/fs/cgroup")
rec = {"slice": sid, "ok": False}
t = time.time()
try:
    from schemas.slices import SliceRequest
    from services.slice_runner import run_slice_request
    req = SliceRequest(bundleJobId="capacity", mode="full", slices=[sid], outputFormat="standard",
                       paramsBySlice={sid: params} if params else {})
    work = Path("/tmp/slice-out")
    import inspect
    if "budget_seconds" in inspect.signature(run_slice_request).parameters:
        # P7-optimize: the production budgets (services.slice_runner), as the slice worker runs them
        ex = run_slice_request(request=req, bundle_path=bundle, output_dir=work, backend_root=Path("/app"))
        rec["budget"] = "production"
    else:
        ex = run_slice_request(request=req, bundle_path=bundle, output_dir=work, backend_root=Path("/app"),
                               timeout_seconds=900)
        rec["budget"] = "900s"
    rec["ok"] = ex[0]["returncode"] == 0
    rec["output_bytes"] = sum(p.stat().st_size for p in work.glob("*.json"))
    if os.environ.get("SLICE_KEEP_OUTPUT") == "1":
        keep = out / sid
        keep.mkdir(parents=True, exist_ok=True)
        for p in work.glob("*.json"):
            shutil.copy(p, keep / p.name)
except BaseException as e:  # noqa: BLE001
    rec["error"] = f"{type(e).__name__}: {str(e)[-800:]}"
    rec["error_code"] = getattr(e, "code", None)
rec["wall_s"] = round(time.time() - t, 2)
rec["memory_peak_bytes"] = int((CG / "memory.peak").read_text().strip())
out.mkdir(parents=True, exist_ok=True)
(out / f"{sid}.json").write_text(json.dumps(rec, indent=2))
print("SLICE_RUN " + json.dumps(rec))
