# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/structural/bucket.py
"""Generic bucket runner for structural languages (fork patch 0043).

run_structural_bucket() is what a registered language's runner calls: it runs the language's
trusted helper on the bucket's files (request file in, fact document out, bounded time and
output), builds the StructuralModel and writes the artifact set. The returned fragment follows
the bucket contract (analyzer/bucket_languages.py):

  meta.error                 helper unavailable / failed / unusable output -> hard failure
  meta.coverage              files_requested, files_failed (parse errors), files_with_warnings
                             (parsed with syntax recovery), plus helper analysis counts
  meta.partial_extraction    {"files", "components", "examples"} when files were analyzed without
                             part of their structure (e.g. C# without semantic resolution)

The helper is executed with an argument vector (no shell), a minimal environment, the work
directory as cwd and HOME, and a wall-clock limit; it reads the repository read-only and writes
only its output file. The analysis job's process group (services/analyzer_process.py) bounds
memory, cancellation and cleanup for it like for every other helper.
"""

from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from . import FACTS_SCHEMA
from .artifacts import build_artifacts
from .model import StructuralModel

MAX_FACTS_BYTES = 768 * 1024 * 1024


class _HelperRunFailed(RuntimeError):
    """The helper timed out or exited non-zero on a request (fork patch 0148): the kind of failure
    one file can cause, so analyzer/helper_isolation.py may look for that file."""

    def __init__(self, message: str, kind: str) -> None:
        super().__init__(message)
        self.kind = kind


class _HelperUnusable(RuntimeError):
    """Not a per-file failure: the helper cannot start or its output cannot be used."""


# A memory limit is size-driven, and C# has its own answer to it (csharp_run: one syntax-only retry).
_MEMORY_MARKERS = ("OutOfMemory", "Out of memory", "Allowed memory size")


def _log(name: str, **k: Any) -> None:
    try:
        from diagnostics.logging import log_event

        log_event(name, **k)
    except Exception:
        pass


def _rel_paths(scan_root: Path, files: Sequence[Path]) -> Dict[str, Path]:
    root = scan_root.resolve()
    out: Dict[str, Path] = {}
    for p in files:
        rp = Path(p).resolve()
        try:
            rel = rp.relative_to(root).as_posix()
        except ValueError:
            continue
        if rp.is_file():
            out[rel] = rp
    return dict(sorted(out.items()))


def helper_timeout_s(n_files: int, n_bytes: int, *, env_var: str, base: float = 120.0, cap: float = 1500.0) -> float:
    raw = os.environ.get(env_var, "").strip()
    if raw:
        try:
            return max(10.0, float(raw))
        except ValueError:
            pass
    return min(cap, base + 0.25 * n_files + n_bytes / (256 * 1024))


def _empty_artifacts(artifact_dir: Path, bucket: str, language: str) -> None:
    from .artifacts import _write_json

    _write_json(artifact_dir / "nodefacts.json", {"schema_version": "nodefacts@v1.9", "language": language,
                                                  "nodes": {}, "meta": {"nodes": 0}})
    _write_json(artifact_dir / "edges.json", {"schema_version": "edges@v1", "language": language, "edges": [],
                                              "meta": {"total": 0}})


def run_structural_bucket(
    *,
    language: str,
    bucket: str,
    helper_key: str,
    scan_root: Path,
    artifact_dir: Path,
    files: Sequence[Path],
    command_prefix: Callable[[Path], Optional[List[str]]],
    comment_syntax: Tuple[Sequence[str], Optional[Tuple[str, str]]],
    options: Optional[Mapping[str, Any]] = None,
    timeout_env: str,
    framework_adapters: Sequence[Callable[..., Mapping[str, Any]]] = (),
    partial_extraction: Optional[Callable[[StructuralModel], Optional[Dict[str, Any]]]] = None,
    extra_env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """`command_prefix(helper_path)` -> argv prefix (e.g. [php, script] or [binary]), or None when
    a required interpreter is unavailable (reported as the hard failure)."""
    from analyzer.helper_resolution import HELPER_SPECS, record_executed, resolve_helper, trusted_search_path

    t0 = time.time()
    artifact_dir = Path(artifact_dir)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    sources = _rel_paths(Path(scan_root), files)
    n_bytes = 0
    for p in sources.values():
        try:
            n_bytes += p.stat().st_size
        except OSError as _exc:
            swallowed("analyzer/structural/bucket:run_structural_bucket", _exc)
            pass

    def fail(msg: str) -> Dict[str, Any]:
        _empty_artifacts(artifact_dir, bucket, language)
        _log(f"{bucket.upper()}:bucket_failed", error=msg[:400], files=len(sources))
        return {"meta": {"error": msg[:400], "files_requested": len(sources)}}

    if not sources:
        _empty_artifacts(artifact_dir, bucket, language)
        return {"meta": {"files_requested": 0}}

    res = resolve_helper(HELPER_SPECS[helper_key], None)
    if not res.available or res.path is None:
        return fail(f"{helper_key} unavailable: {res.reason}")
    prefix = command_prefix(Path(res.path))
    if not prefix:
        return fail(f"{helper_key}: required interpreter unavailable")

    work = artifact_dir / f".{bucket}_work"
    work.mkdir(parents=True, exist_ok=True)
    request = work / "request.json"
    out = work / "facts.json"
    env = {"PATH": trusted_search_path(), "HOME": str(work), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "TMPDIR": str(work), **dict(extra_env or {})}
    cmd = [*prefix, "--request", str(request), "--out", str(out)]

    def invoke(rels: Sequence[str]) -> Dict[str, Any]:
        """One helper run over `rels` (all the bucket's files, or a subset while a failure is isolated)."""
        from analyzer.helper_isolation import time_left

        if out.exists():
            out.unlink()
        request.write_text(json.dumps({"repo_root": str(Path(scan_root).resolve()), "files": list(rels),
                                       "options": dict(options or {})}), encoding="utf-8")
        whole = len(rels) == len(sources)
        size_in = n_bytes
        if not whole:
            size_in = 0
            for rel in rels:
                try:
                    size_in += sources[rel].stat().st_size
                except OSError as _exc:
                    swallowed("analyzer/structural/bucket:invoke", _exc)
                    pass
        timeout = helper_timeout_s(len(rels), size_in, env_var=timeout_env)
        if not whole:
            left = time_left()
            if left is not None:
                timeout = max(10.0, min(timeout, left))
        _log(f"{bucket.upper()}:helper_start", files=len(rels), bytes=size_in, timeout_s=round(timeout, 1),
             helper=res.source)
        try:
            proc = subprocess.run(cmd, cwd=str(work), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            raise _HelperRunFailed(f"{helper_key} timed out after {round(timeout)} s on {len(rels)} file(s)",
                                   "timeout") from None
        except OSError as e:
            raise _HelperUnusable(f"{helper_key} could not be executed: {type(e).__name__}: {e}") from None
        record_executed(res, scope=bucket)
        stderr = (proc.stderr or b"")[-2000:].decode("utf-8", "replace")
        if proc.returncode != 0:
            msg = f"{helper_key} exited {proc.returncode}: {stderr.strip()[-300:]}"
            if any(m in stderr for m in _MEMORY_MARKERS):
                raise _HelperUnusable(msg)
            raise _HelperRunFailed(msg, "crash")
        try:
            size = out.stat().st_size
        except OSError:
            raise _HelperUnusable(f"{helper_key} wrote no fact document") from None
        if size > MAX_FACTS_BYTES:
            raise _HelperUnusable(f"{helper_key} fact document too large ({size} bytes)")
        try:
            with open(out, "r", encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError) as e:
            raise _HelperUnusable(
                f"{helper_key} fact document unreadable: {type(e).__name__}: {str(e)[:200]}") from None
        finally:
            try:
                out.unlink()
            except OSError as _exc:
                swallowed("analyzer/structural/bucket:invoke", _exc)
                pass
        if not isinstance(doc, dict) or doc.get("schema") != FACTS_SCHEMA or doc.get("language") != language:
            raise _HelperUnusable(f"{helper_key} fact document has an unexpected schema/language")
        return doc

    # Fork patch 0148: a file that crashes or hangs the helper is found, set aside and reported; the other
    # files are analysed in one run without it (analyzer/helper_isolation.py). Before, the bucket failed.
    isolated: Dict[str, str] = {}
    isolation: Dict[str, Any] = {}
    try:
        facts = invoke(list(sources))
    except _HelperUnusable as e:
        return fail(str(e))
    except _HelperRunFailed as e:
        from analyzer.helper_isolation import exclude_offenders

        try:
            facts, isolated, isolation = exclude_offenders(
                list(sources), invoke, e, (_HelperRunFailed,), label=helper_key)
        except (_HelperRunFailed, _HelperUnusable):
            return fail(str(e))
    t_helper = time.time() - t0

    model = StructuralModel.from_facts(facts, language=language, in_scope=sources)
    del facts
    missing = sorted(set(sources) - set(model.files))
    counts = build_artifacts(model, scan_root=Path(scan_root), artifact_dir=artifact_dir, bucket=bucket,
                             sources=sources, comment_syntax=comment_syntax,
                             framework_adapters=framework_adapters)
    failed = counts["parse"]["error"] + len(missing)
    coverage = {
        "files_requested": len(sources),
        "files_failed": failed,
        "files_with_warnings": counts["parse"]["recovered"],
        "analysis_mode": model.mode,
        **{k: v for k, v in model.analysis.items() if k != "mode" and isinstance(v, (int, str, bool))},
    }
    if missing:
        coverage["files_missing_from_helper_output"] = len(missing)
    if isolated:
        coverage["files_isolated_after_helper_failure"] = len(isolated)
    meta: Dict[str, Any] = {"coverage": coverage, "counts": counts,
                            "helper": model.helper, "helper_s": round(t_helper, 2),
                            "total_s": round(time.time() - t0, 2)}
    if isolated:
        meta["helper_failure_isolation"] = {"files": dict(sorted(isolated.items())[:50]), **isolation}
    part = partial_extraction(model) if partial_extraction else None
    if part and int(part.get("files") or 0) > 0:
        meta["partial_extraction"] = part
    _log(f"{bucket.upper()}:bucket_done", files=len(sources), failed=failed, mode=model.mode,
         call_status=counts["call_status"], edges=counts["edges"], helper_s=round(t_helper, 2),
         total_s=meta["total_s"])
    return {"meta": meta}
