# SPDX-License-Identifier: AGPL-3.0-only
"""Run the worker's analysis call on one pinned source tree (inside the backend image, offline).

usage (cwd /app, PYTHONPATH=/app):  python -I /tools/run_analysis.py /src NAME JOB_ID /out
1. Copies /src (read-only mount, without .git) to /scratch/analysis/NAME and runs `git init`
   there, as the worker analyzes a fresh clone.
2. Pre-scan with the product's discovery and SLOC counter (services.repo_scan).
3. services.analyzer.run_pviz_analyzer(repo_path, job_id): the worker's analysis call.
4. The worker's publication step (workers.analysis_task._publish_ready_bundles: job id and engine
   identity; no compressed bundle is produced any more).
5. Copies the readable bundle and every side file to /out and writes run.json
   (wall time, the container's cgroup memory peak and limit, engine identity, pre-scan figures).
"""
import json, os, shutil, subprocess, sys, time
from pathlib import Path

from services.repo_scan import _discover_all_code_files, _count_sloc_parallel_cached
from services.analyzer import run_pviz_analyzer
from services.engine_identity import engine_version

src, name, job_id, out = sys.argv[1], sys.argv[2], sys.argv[3], Path(sys.argv[4])
work = Path("/scratch/analysis") / name


def _clean_scratch():
    """the run's own scratch mount: leave it empty for the host (its files are owned by the container user)"""
    for child in Path("/scratch").iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink()


import atexit  # noqa: E402
atexit.register(_clean_scratch)
shutil.copytree(src, work, symlinks=True, ignore=shutil.ignore_patterns(".git"))
subprocess.run(["git", "init", "-q", str(work)], check=True)


t0 = time.time()
eligible, other = _discover_all_code_files(work)
sloc = _count_sloc_parallel_cached(eligible + other, max_workers=2)
pre = {"eligible_files": len(eligible), "eligible_sloc": sum(sloc.get(p, 0) for p in eligible),
       "other_code_files": len(other), "other_sloc": sum(sloc.get(p, 0) for p in other),
       "seconds": round(time.time() - t0, 1)}
print("PRESCAN", json.dumps(pre), flush=True)

t0 = time.time()
status, error, r = "ok", None, None
try:
    r = run_pviz_analyzer(repo_path=str(work), job_id=job_id)
except Exception as e:  # recorded in run.json
    status, error = "error", f"{type(e).__name__}: {str(e)[:2000]}"
wall = round(time.time() - t0, 1)

files = {}
out.mkdir(parents=True, exist_ok=True)
if r is not None and status == "ok":
    # the worker's publication step: job id and engine identity added, as
    # workers.analysis_task._publish_ready_bundles does (that module needs the database, so the step is
    # repeated here with the same functions)
    from services.engine_identity import engine_identity
    t1 = time.time()
    with open(r.standard_json, encoding="utf-8") as fh:
        _data = json.load(fh)
    _data["job_id"] = str(job_id)
    _data["pviz_engine"] = engine_identity()
    with open(r.standard_json, "w", encoding="utf-8") as fh:
        json.dump(_data, fh, ensure_ascii=False, indent=2)
    del _data
    publish_seconds = round(time.time() - t1, 1)
else:
    publish_seconds = None
if r is not None:
    shutil.copyfile(r.standard_json, out / "bundle.json")
    files["readable"] = "bundle.json"
    for suffix, p in sorted(r.side_files.items()):
        shutil.copyfile(p, out / Path(p).name)
        files[suffix] = Path(p).name


def _cg(fn):
    try:
        return int(Path(f"/sys/fs/cgroup/{fn}").read_text().split()[0])
    except Exception:
        return None


rec = {"name": name, "job_id": job_id, "engine": engine_version(), "status": status, "error": error,
       "wall_seconds": wall, "publish_seconds": publish_seconds, "prescan": pre, "memory_peak_bytes": _cg("memory.peak"),
       "memory_limit_bytes": _cg("memory.max"), "image_git_sha": os.environ.get("PVIZ_GIT_SHA"),
       "files": files, "compression_ratio": getattr(r, "compression_ratio", None)}
json.dump(rec, open(out / "run.json", "w"), indent=1)
print("RUN", json.dumps(rec), flush=True)

sys.exit(0 if status == "ok" else 1)
