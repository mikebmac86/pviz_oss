# SPDX-License-Identifier: AGPL-3.0-only
# services/local_analysis.py
"""Local analysis inside the backend image (2026-12-02): the engine of the hosted service on a directory of the
user's machine, with no account, no database and no network. The host side is cli/pviz.py.

    python -m services.local_analysis SRC OUT [--name NAME]

1. Copies SRC (read-only mount; `.git` left out) to a scratch directory and runs `git init` there, as the worker
   analyzes a fresh clone.
2. services.analyzer.run_pviz_analyzer: the worker's analysis call. PVIZ_INCREMENTAL_CACHE (set by the CLI's
   --cache) reuses unchanged language buckets (core/build_pipeline/bucket_cache.py).
3. The worker's publication step: the engine identity is added to the bundle.
4. Writes OUT/bundle.json and OUT/run.json (no compressed bundle: 2026-12-12), and prints one `PVIZ_LOCAL {json}` line.
"""
from __future__ import annotations

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="services.local_analysis")
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--name", default=None)
    a = ap.parse_args(argv)
    src, out = Path(a.src), Path(a.out)
    name = a.name or src.resolve().name or "repo"
    out.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="pviz-local-"))
    work = scratch / name
    os.environ.setdefault("PVIZ_WORK_DIR", str(scratch / "work"))
    t0 = time.time()
    status, error = "ok", None
    try:
        from services.git_safe import run_git

        shutil.copytree(src, work, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        run_git(["init", "-q", str(work)], timeout=60)   # git runs only through services.git_safe
        from services.analyzer import run_pviz_analyzer
        from services.engine_identity import engine_identity

        r = run_pviz_analyzer(repo_path=str(work), job_id=f"local-{name}")
        data = json.loads(Path(r.standard_json).read_text(encoding="utf-8"))
        data["job_id"] = f"local-{name}"
        data["pviz_engine"] = engine_identity()
        (out / "bundle.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        summary = (data.get("call_graph") or {}).get("summary") or {}
        rec = {"status": status, "name": name, "engine": engine_identity()["version"],
               "seconds": round(time.time() - t0, 1), "files": len(data.get("nodes") or {}),
               "health": (data.get("meta") or {}).get("analysis_health"),
               "resolved_call_edges": summary.get("resolved_internal_edges_total"),
               "outputs": ["bundle.json"]}
    except Exception as e:   # reported, never a traceback only
        swallowed("services/local_analysis:main", e)
        status, error = "error", f"{type(e).__name__}: {str(e)[:2000]}"
        rec = {"status": status, "name": name, "error": error, "seconds": round(time.time() - t0, 1)}
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    (out / "run.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    print("PVIZ_LOCAL " + json.dumps(rec), flush=True)
    return 0 if status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
