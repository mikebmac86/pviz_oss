# SPDX-License-Identifier: AGPL-3.0-only
# services/analyzer.py
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Union, Optional

from services.analyzer_engine import bundle_health, load_engine
from services.engine_identity import engine_version
from services.side_files import side_files_beside

# Go extraction in bounded file batches (P7-optimize Gate B): goextract parses at most this
# many files per invocation instead of the whole repository at once. The Go bucket reads the
# setting from the AnalyzerCfg with getattr (go_config.GoConfig.goextract_batch_size);
# 0 = one batch for all files (the engine default).
GOEXTRACT_BATCH_SIZE = int(os.getenv("PVIZ_GOEXTRACT_BATCH_SIZE", "250"))
# There is one bundle, the standard (readable) one. The schema-encoded "compressed" copy was retired on 2026-12-12: it saved
# 16% over gzip on the demo bundles, and even encoded no bundle of a real repository fits a model's context window.


@dataclass
class AnalyzerFailure(RuntimeError):
    """Rich failure for pviz analyzer runs."""
    returncode: int
    message: str

    def __str__(self) -> str:
        return f"PViz analyzer failed (rc={self.returncode}): {self.message}"


@dataclass
class AnalyzerResult:
    """Result from pviz analyzer: the bundle and the files beside it."""
    standard_json: str
    artifacts_root: str
    # Version of the engine that produced the bundles (services.engine_identity).
    engine_version: str = field(default_factory=engine_version)
    # Side files the bundle references by name ({suffix: path}), uploaded next to it.
    side_files: Dict[str, str] = field(default_factory=dict)


def job_work_root(job_id: str) -> Path:
    """The analyzer's per-job scratch directory: $PVIZ_WORK_DIR/<job_id>
    (or $PVIZ_JOB_ROOT, else <tmp>/pviz-jobs)."""
    raw = (os.environ.get("PVIZ_WORK_DIR") or "").strip()
    if not raw:
        raw = (os.environ.get("PVIZ_JOB_ROOT") or "").strip()
    base = Path(raw).expanduser() if raw else (Path(tempfile.gettempdir()) / "pviz-jobs")
    return (base / job_id).resolve()


def analyzer_cfg(engine):
    """The AnalyzerCfg of an application run (engine defaults + GOEXTRACT_BATCH_SIZE)."""
    cfg = engine.AnalyzerCfg()
    if GOEXTRACT_BATCH_SIZE > 0:
        # not an AnalyzerCfg field: the bucket stage copies it to the Go config with getattr
        object.__setattr__(cfg, "goextract_batch_size", GOEXTRACT_BATCH_SIZE)
    return cfg


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except Exception:
        return False


def _trace_begin(job_id: str) -> None:
    """Start this run's trace: zero the event counts; open the per-job JSONL file when PVIZ_TRACE_DIR is set (PVIZ_TRACE_FILE is read by
    the trace module itself). Never raises: tracing must not fail an analysis."""
    try:
        from diagnostics.logging import open_trace, reset_counts
        reset_counts()
        d = (os.environ.get("PVIZ_TRACE_DIR") or "").strip()
        if d:
            safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in str(job_id))[:80]
            path = open_trace(str(Path(d) / f"{safe}.trace.jsonl"))
            if path:
                print(f"[ANALYZER] Trace file: {path}")
    except Exception as e:
        print(f"[ANALYZER] Trace unavailable ({type(e).__name__}: {e})")


def _trace_end(job_root: Path) -> None:
    """One summary line of the run's events, and trace_summary.json beside the bundle (mode, sink, count of every event kind)."""
    try:
        from diagnostics.logging import open_trace, snapshot
        snap = snapshot()
        kinds = snap["kinds"]
        degraded = sorted(k for k in kinds if k.startswith("DEGRADED:"))
        swallowed = {k[10:]: n for k, n in kinds.items() if k.startswith("SWALLOWED:")}
        absent = sum(n for k, n in kinds.items() if k.startswith("ABSENT:"))   # expected absences: missing optional files / modules
        top = ",".join(f"{k}x{n}" for k, n in sorted(swallowed.items(), key=lambda kv: -kv[1])[:3])
        print(f"[ANALYZER] Trace: mode={snap['mode']} events={sum(kinds.values())} kinds={len(kinds)} "
              f"degraded_components={','.join(k[9:] for k in degraded) or 'none'} "
              f"swallowed={sum(swallowed.values())}" + (f" (top: {top})" if top else "") + f" expected_absences={absent}"
              + (f" file={snap['sink']}" if snap["sink"] else ""))
        (job_root / "trace_summary.json").write_text(json.dumps(snap, indent=1, sort_keys=True), encoding="utf-8")
        open_trace(None)
    except Exception as e:
        print(f"[ANALYZER] Trace summary unavailable ({type(e).__name__}: {e})")


def run_pviz_analyzer(
    *,
    repo_path: Union[str, Path],
    job_id: str,
    mode: str = "zones",
) -> AnalyzerResult:
    """
    Run pviz analyzer on a repository.

    Returns:
        AnalyzerResult with the path of the bundle and the side files beside it.
    """
    repo_dir = Path(repo_path).resolve()
    if not repo_dir.is_dir():
        raise ValueError(f"repo_path is not a directory: {repo_dir}")

    job_root = job_work_root(job_id)
    job_root.mkdir(parents=True, exist_ok=True)

    store_root = (job_root / ".pviz_store").resolve()
    store_root.mkdir(parents=True, exist_ok=True)

    output_json = (job_root / "bundle.json").resolve()
    artifacts_root = (store_root / ".pviz" / "artifacts").resolve()

    if _is_within(output_json, repo_dir) or _is_within(store_root, repo_dir):
        raise RuntimeError(
            f"Invalid paths: output/store_root must be outside scan_root\n"
            f"scan_root={repo_dir}\noutput={output_json}\nstore_root={store_root}"
        )

    try:
        # backend/pviz_engine/saas_analyzer: the only analyzer (no selection, no fallback)
        engine = load_engine()
        print(f"[ANALYZER] Engine: {engine.version}")
        with engine.runtime():
            _trace_begin(job_id)
            bundle_path, _result = engine.build_llm_bundle_headless(
                scan_root=repo_dir,
                store_root=store_root,
                cfg=analyzer_cfg(engine),
                clean=True,
                files=[],
                home_id=repo_dir.name,
                bundle_output=output_json,
                mode=mode,
                use_bucket_analyzers=(mode == "zones"),
            )
    except Exception as e:
        raise AnalyzerFailure(returncode=1, message=str(e)) from e

    print(f"[ANALYZER] Bundle health: {bundle_health(bundle_path)}")
    with engine.runtime():
        _trace_end(job_root)
    side_files: Dict[str, str] = side_files_beside(Path(bundle_path))
    print(f"[ANALYZER] Side files: {sorted(side_files) or 'none'}")

    return AnalyzerResult(
        standard_json=str(bundle_path),
        artifacts_root=str(artifacts_root),
        engine_version=engine.version,
        side_files=side_files,
    )

