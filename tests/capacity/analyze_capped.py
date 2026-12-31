# SPDX-License-Identifier: AGPL-3.0-only
"""One capacity run: the analysis worker's CPU path on one source tree, inside a resource-capped container.

Stages, with the worker's own functions and in the worker's order (P7): _analysis_scope (before the
analysis, as the worker measures repository limits) -> run_pviz_analyzer -> validate_artifact (that
scope) -> _inject_job_id_into_bundle -> START_HERE rendering (P8;
services.start_here, without the upload). memory_peak_worker_path / memory_events_worker_path are read at
the end of the worker's path. The bundle's contents are read after the run by inspect_bundle.py in a
separate container (profile_run.sh), so no harness-only reading adds to this container's memory. CAP_PRESCAN_BASIS=1 adds the
P3-era second validation against the whole-repository pre-scan (reference only; not worker behaviour) (clone and upload excluded: the
tree is a pre-cloned, read-only mount and there is no network). Writes /out/run.json:
stage wall times, cgroup v2 memory.peak / memory.max / cpu.stat (whole container, so every
helper subprocess is included), the children's max RSS, bundle and side-file sizes, scratch
disk usage (health, degradations and fidelity: bundle_info.json, or here with CAP_INSPECT_OUTSIDE=0).

usage (in the backend image): python analyze_capped.py /src JOB_ID /out
CAP_ANALYZER=inline|isolated (default isolated where the image has services.analyzer_process)
"""
import json
import os
import resource
import shutil
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, "/app")
src, job_id, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
CG = Path("/sys/fs/cgroup")


def cg(name):
    try:
        return (CG / name).read_text().strip()
    except OSError:
        return None


def cpu_usec():
    st = dict(line.split() for line in (cg("cpu.stat") or "").splitlines() if line)
    return {k: int(v) for k, v in st.items() if k in ("usage_usec", "user_usec", "system_usec", "nr_throttled",
                                                       "throttled_usec")}


def du(p):
    total = 0
    for root, _d, files in os.walk(p):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


if os.environ.get("PROF_HOOKS") == "1":            # P7 experiments only (experiment_hooks.py); off by default
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import experiment_hooks
    experiment_hooks.install()

rec = {"job_id": job_id, "src": str(src), "stages": {}, "ok": False,
       "cgroup_limits": {"memory.max": cg("memory.max"), "cpu.max": cg("cpu.max"), "pids.max": cg("pids.max")}}
t0 = time.time()
try:
    from services.analyzer import job_work_root, run_pviz_analyzer
    from services.engine_identity import engine_version
    from services.validation import validate_artifact
    from workers.analysis_task import _analysis_scope, _inject_job_id_into_bundle
    try:  # EE01 A4: the worker parses the standard bundle once for validate -> inject
        from workers.analysis_task import _load_standard_bundle, _publish_ready_bundles
    except ImportError:
        _load_standard_bundle = _publish_ready_bundles = None
    rec["worker_single_parse"] = _load_standard_bundle is not None
    rec["engine_version"] = engine_version()
    t = time.time()
    scope = _analysis_scope(str(src))                # the worker measures the scope before analysing
    rec["stages"]["scope_s"] = round(time.time() - t, 1)
    rec["scope"] = scope.as_dict()
    print(f"[HARNESS] scope_measured files={scope.files} sloc={scope.sloc}", flush=True)
    t = time.time()
    # P7-optimize: the worker runs the engine in a supervised child (services.analyzer_process).
    # CAP_ANALYZER=inline calls run_pviz_analyzer in this process instead (component comparison;
    # the only path on images without services.analyzer_process).
    try:
        from services.analyzer_process import run_analyzer_isolated
    except ImportError:
        run_analyzer_isolated = None
    if run_analyzer_isolated is not None and os.environ.get("CAP_ANALYZER", "isolated") != "inline":
        rec["analyzer_mode"] = "isolated"
        # P9: CAP_ANALYZER_DEADLINE_S gives the child the worker's analyzer deadline (the supervisor stops it
        # there and the engine bounds its helper timeouts by it, PVIZ_ANALYSIS_DEADLINE_EPOCH); unset = no deadline.
        deadline = float(os.environ.get("CAP_ANALYZER_DEADLINE_S", "0") or 0) or None
        rec["analyzer_deadline_s"] = deadline
        r = run_analyzer_isolated(repo_path=src, job_id=job_id, timeout_s=deadline)
    else:
        rec["analyzer_mode"] = "inline"
        r = run_pviz_analyzer(repo_path=src, job_id=job_id)
    rec["stages"]["analyze_s"] = round(time.time() - t, 1)
    rec["memory_peak_after_analyze"] = int(cg("memory.peak") or 0)
    t = time.time()
    # As the worker does: against the analysis scope measured on the tree (_analysis_scope).
    bundle_data = _load_standard_bundle(r.standard_json) if _load_standard_bundle else None
    v = validate_artifact(json_path=r.standard_json, artifacts_root=r.artifacts_root,
                          expected_file_count=int(os.environ.get("PRE_FILES", "0")),
                          expected_sloc=int(os.environ.get("PRE_SLOC", "0")),
                          scope=scope, **({"bundle_data": bundle_data} if _load_standard_bundle else {}))
    rec["stages"]["validate_s"] = round(time.time() - t, 1)
    rec["validation"] = {"ok": v.ok, "reason": (v.reason or "")[:300], "details": v.details}
    # The pre-P4a comparison with the whole-repository pre-scan, kept for reference.
    if os.environ.get("CAP_PRESCAN_BASIS") == "1":
        v0 = validate_artifact(json_path=r.standard_json, artifacts_root=r.artifacts_root,
                               expected_file_count=int(os.environ.get("PRE_FILES", "0")),
                               expected_sloc=int(os.environ.get("PRE_SLOC", "0")))
        rec["validation_prescan_basis"] = {"ok": v0.ok, "reason": (v0.reason or "")[:300]}
    t = time.time()
    if bundle_data is not None:   # the worker's single-parse path (inject + write, one object)
        _publish_ready_bundles(data=bundle_data, bundle_path=r.standard_json, job_id=job_id)
        bundle_data = None
        rec["stages"]["inject_s"] = None
    else:
        _inject_job_id_into_bundle(bundle_path=r.standard_json, job_id=job_id)
        rec["stages"]["inject_s"] = round(time.time() - t, 1)
    rec["stages"]["inject_recompress_s"] = round(time.time() - t, 1)
    # P8: the worker renders START_HERE after publishing (services.start_here, a slicer subprocess); same call
    # here, without the upload. It fails open in the worker, so a failure is recorded, not raised.
    t = time.time()
    try:
        from services.start_here import display_bundle_path, render_start_here_text
        sh = render_start_here_text(bundle_path=r.standard_json, display_path=display_bundle_path(job_id))
        rec["start_here"] = {"ok": True, "bytes": len(sh.encode("utf-8"))}
        (out / "START_HERE.txt").write_text(sh, encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        rec["start_here"] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:500]}"}
    rec["stages"]["start_here_s"] = round(time.time() - t, 1)
    # Everything above is the worker's path. The bundle's contents (health, fidelity, graph counts,
    # normalized digests) are read by inspect_bundle.py in a separate container after this run (P8), so
    # no harness-only reading adds to this container's memory or OOM events.
    rec["memory_peak_worker_path"] = int(cg("memory.peak") or 0)
    rec["memory_events_worker_path"] = cg("memory.events")
    rec["cpu_worker_path"] = cpu_usec()
    meta = {} if os.environ.get("CAP_INSPECT_OUTSIDE", "1") == "1" else \
        ((json.loads(Path(r.standard_json).read_text(encoding="utf-8")) or {}).get("meta") or {})
    rec["bundle_bytes"] = Path(r.standard_json).stat().st_size
    rec["side_files_bytes"] = {k: Path(p).stat().st_size for k, p in r.side_files.items()}
    rec["counts"] = {k: (len(meta.get(k)) if isinstance(meta.get(k), (list, dict)) else meta.get(k))
                     for k in ("sloc_code", "sloc_code_files")}
    rec["scratch_bytes"] = du(job_work_root(job_id))
    # Keep the bundle for the slice runs, drop the rest of the scratch.
    keep = out / "bundle"
    keep.mkdir(parents=True, exist_ok=True)
    shutil.copy2(r.standard_json, keep / "bundle.json")
    for p in r.side_files.values():
        shutil.copy2(p, keep / Path(p).name.replace(Path(r.standard_json).stem, "bundle"))
    rec["ok"] = True
except BaseException as e:  # noqa: BLE001 - recorded, never hidden
    rec["error"] = f"{type(e).__name__}: {str(e)[:2000]}"
    rec["traceback"] = traceback.format_exc()[-4000:]
finally:
    rec["wall_s"] = round(time.time() - t0, 1)
    rec["memory_peak_bytes"] = int(cg("memory.peak") or 0)
    rec["memory_events"] = cg("memory.events")
    rec["cpu"] = cpu_usec()
    rec["children_maxrss_kib"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    rec["self_maxrss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    out.mkdir(parents=True, exist_ok=True)
    (out / "run.json").write_text(json.dumps(rec, indent=2, default=str))
    print("CAPACITY_RUN " + json.dumps({k: rec.get(k) for k in ("ok", "wall_s", "memory_peak_bytes", "analysis_health",
                                                                 "bundle_bytes", "error")}))
