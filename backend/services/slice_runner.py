# SPDX-License-Identifier: AGPL-3.0-only
# backend/services/slice_runner.py

from __future__ import annotations

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from pydantic import ValidationError

from schemas.slices import FLAG_PARAM_MODELS, SliceRequest
from services.child_env import child_env
from services.engine_identity import engine_version
from services.slicer_engine import slicer_root as engine_slicer_root


class SliceRunnerError(RuntimeError):
    code = "SLICE_FAILED"


class SliceBudgetExceeded(SliceRunnerError):
    """A slice command ran past its time budget and was stopped (P7 finding F-3). The job fails
    explicitly; no partial output of the command is published."""
    code = "SLICE_BUDGET_EXCEEDED"

    def __init__(self, slice_id: str, seconds: float, which: str):
        self.slice_id, self.seconds, self.which = slice_id, seconds, which
        hint = (" Narrow the query (an exact or longer target, a smaller depth or maxPaths)."
                if slice_id in QUERY_SLICES else "")
        super().__init__(f"The slice '{slice_id}' exceeded its {which} time budget of {seconds:.0f} seconds "
                         f"and was stopped.{hint}")


def command_for_slice(slice_id: str) -> str:
    if slice_id == "directory-tree":
        return "directory-structure"
    if slice_id == "entrypoint-candidates":
        return "entry-candidates"
    return slice_id

def output_stem_for_slice(
    *,
    source_job_id: str,
    mode: str,
    slice_id: str,
) -> str:
    """
    Name generated slice files after the source analysis bundle/job.

      <job_id>__<mode>__<slice_id>.json

    Including slice_id prevents collisions for modes that produce multiple files.
    """
    safe_job_id = str(source_job_id).replace("/", "_").replace("\\", "_")
    safe_mode = str(mode).replace("/", "_").replace("\\", "_")
    safe_slice_id = str(slice_id).replace("/", "_").replace("\\", "_")

    return f"{safe_job_id}__{safe_mode}__{safe_slice_id}"

def _bool_flag(argv: List[str], enabled: bool, true_flag: str, false_flag: str | None = None) -> None:
    if enabled:
        argv.append(true_flag)
    elif false_flag:
        argv.append(false_flag)


# FLAG_PARAM_MODELS params -> pviz_slice.py options. Values are passed as
# `--option=value`, so a query that starts with "-" is never read as an option;
# lists are comma-separated (the CLI accepts "a,b").
_FLAG_PARAM_FLAGS = {
    "kind": "--kind",
    "framework": "--framework",
    "language": "--language",
    "status": "--status",
    "reason": "--reason",
    "symbol": "--symbol",
    "file": "--file",
    "target": "--target",
    "match": "--match",
    "depth": "--depth",
    "testDepth": "--test-depth",
    "maxNodes": "--max-nodes",
    "maxPaths": "--max-paths",
    "maxRows": "--max-rows",
    # REMEDIATION Phase 5 item 4: dead-code, duplicates, shortest-path, external-deps
    "findingType": "--finding-type",
    "minConfidence": "--min-confidence",
    "pathPrefix": "--path-prefix",
    "minLines": "--min-lines",
    "minSimilarity": "--min-similarity",
    "fromNode": "--from",
    "toNode": "--to",
    "direction": "--direction",
    "package": "--package",
    "topN": "--top-n",
    "sampleFiles": "--sample-files",
}
# Boolean params: the option is passed only when the value is true.
_FLAG_PARAM_SWITCHES = {
    "identityOnly": "--identity-only",
    "includeTests": "--include-tests",
    "crossZoneOnly": "--cross-zone-only",
    "includeCandidates": "--include-candidates",
}


def _flag_slice_args(slice_id: str, params: Mapping[str, Any]) -> List[str]:
    try:
        model = FLAG_PARAM_MODELS[slice_id].model_validate(dict(params or {}))
    except ValidationError as exc:
        raise SliceRunnerError(f"Invalid params for {slice_id}: {exc.errors()}") from None

    args: List[str] = []
    for name, value in model.model_dump().items():
        if name in _FLAG_PARAM_SWITCHES:
            if value:
                args.append(_FLAG_PARAM_SWITCHES[name])
            continue
        if value is None or value == []:
            continue
        if isinstance(value, list):
            value = ",".join(str(v) for v in value)
        args.append(f"{_FLAG_PARAM_FLAGS[name]}={value}")
    return args

def build_slice_argv(
    *,
    python_executable: str,
    cli_path: Path,
    bundle_path: Path,
    output_dir: Path,
    source_job_id: str,
    mode: str,
    slice_id: str,
    params: Mapping[str, Any],
    quiet: bool = True,
) -> List[str]:
    command = command_for_slice(slice_id)
    output_path = output_dir / (
        output_stem_for_slice(
            source_job_id=source_job_id,
            mode=mode,
            slice_id=slice_id,
        )
        + ".json"
    )

    argv: List[str] = [
        python_executable,
        str(cli_path),
        str(bundle_path),
        command,
        "-o",
        str(output_path),
    ]

    if quiet:
        argv.append("--quiet")

    if slice_id == "blast-radius":
        target = str(params.get("targetNodeId") or "").strip()
        if not target:
            raise SliceRunnerError("blast-radius requires targetNodeId.")

        argv.extend(["--target", target])
        argv.extend(["--direction", str(params.get("direction", "both"))])
        argv.extend(["--depth", str(params.get("depth", 2))])
        argv.extend(["--max-nodes", str(params.get("maxNodes", 500))])
        argv.extend(["--max-edges", str(params.get("maxEdges", 2000))])

    elif slice_id == "hub-summary":
        argv.extend(["--top-n", str(params.get("topN", 25))])
        argv.extend(["--top-reason-n", str(params.get("topReasonN", 8))])

    elif slice_id == "scc-graph":
        argv.extend(["--top-n", str(params.get("topN", 25))])
        argv.extend(["--top-reason-n", str(params.get("topReasonN", 8))])
        argv.extend(["--top-directory-n", str(params.get("topDirectoryN", 8))])

    elif slice_id in {"directory-tree", "directory-metrics"}:
        argv.extend(["--min-nodes", str(params.get("minNodes", 1))])
        max_depth = params.get("maxDepth")
        if max_depth is not None:
            argv.extend(["--max-depth", str(max_depth)])

    elif slice_id == "entrypoint-candidates":
        argv.extend(["--top-n", str(params.get("topN", 100))])
        argv.extend(["--low-incoming-max", str(params.get("lowIncomingMax", 1))])
        argv.extend(["--high-outgoing-min", str(params.get("highOutgoingMin", 10))])

    elif slice_id == "test-summary":
        argv.extend(["--top-n", str(params.get("topN", 100))])

        include_fixtures = bool(params.get("includeFixturesAsTests", True))
        _bool_flag(
            argv,
            include_fixtures,
            "--include-fixtures-as-tests",
            "--no-include-fixtures-as-tests",
        )

        include_test_edges = bool(params.get("includeTestToTestEdges", False))
        if include_test_edges:
            argv.append("--include-test-to-test-edges")

        argv.extend(
            [
                "--untouched-directory-top-n",
                str(params.get("untouchedDirectoryTopN", 50)),
            ]
        )

    elif slice_id == "test-list":
        include_fixtures = bool(params.get("includeFixturesAsTests", True))
        _bool_flag(
            argv,
            include_fixtures,
            "--include-fixtures-as-tests",
            "--no-include-fixtures-as-tests",
        )

        include_test_edges = bool(params.get("includeTestToTestEdges", False))
        if include_test_edges:
            argv.append("--include-test-to-test-edges")

        argv.extend(["--max-edges", str(params.get("maxEdges", 0))])

    elif slice_id == "language-facts":
        include_empty = bool(params.get("includeEmpty", False))
        if include_empty:
            argv.append("--include-empty")

    elif slice_id == "language-facts-summary":
        argv.extend(["--top-n", str(params.get("topN", 25))])

    elif slice_id == "symbol-list":
        language = str(params.get("language") or "").strip()
        kind = str(params.get("kind") or "").strip()
        framework_role = str(params.get("frameworkRole") or "").strip()
        max_rows = params.get("maxRows", 0)

        if language:
            argv.extend(["--language", language])
        if kind:
            argv.extend(["--kind", kind])
        if framework_role:
            argv.extend(["--framework-role", framework_role])

        argv.extend(["--max-rows", str(max_rows)])

    elif slice_id == "symbol-detail":
        symbol = str(params.get("symbol") or "").strip()
        if not symbol:
            raise SliceRunnerError("symbol-detail requires symbol.")

        match = str(params.get("match") or "exact").strip()
        if match not in {"exact", "suffix", "contains"}:
            raise SliceRunnerError(
                "symbol-detail match must be one of: exact, suffix, contains."
            )

        include_neighbors = bool(params.get("includeNeighbors", True))

        argv.extend(["--symbol", symbol])
        argv.extend(["--match", match])
        _bool_flag(
            argv,
            include_neighbors,
            "--include-neighbors",
            "--no-include-neighbors",
        )
        argv.extend(["--max-edges", str(params.get("maxEdges", 500))])

    elif slice_id in FLAG_PARAM_MODELS:
        argv.extend(_flag_slice_args(slice_id, params))

    return argv

# Time budgets (P7-optimize Gate F; validation/P7-optimize/SLICER_BOUNDS.md). Measured on bundles of
# 1.3-3.7x the public limit: every slice id but framework-path runs in <= 7.5 s (process start and
# bundle load included); a broad framework-path query 28 s on Ktor; a whole 25-slice job 47-110 s.
# Wall-clock bound of each slicer subprocess:
SLICE_TIMEOUT_SECONDS = int(os.getenv("PVIZ_SLICE_TIMEOUT_SECONDS", "120"))
# Graph queries whose cost grows with a user-supplied target / match / depth:
QUERY_SLICES = frozenset({"framework-path", "framework-detail", "affected-tests", "blast-radius",
                          "symbol-detail", "call-diagnostics", "shortest-path"})
SLICE_QUERY_TIMEOUT_SECONDS = int(os.getenv("PVIZ_SLICE_QUERY_TIMEOUT_SECONDS", "90"))
# All commands of one slice job together (the job's run lease is this plus a grace):
SLICE_JOB_BUDGET_SECONDS = int(os.getenv("PVIZ_SLICE_JOB_BUDGET_SECONDS", "480"))


def command_budget(slice_id: str, remaining: float) -> tuple[float, str]:
    """(seconds, which budget binds) for one command with `remaining` seconds of the job left."""
    own = float(SLICE_QUERY_TIMEOUT_SECONDS if slice_id in QUERY_SLICES else SLICE_TIMEOUT_SECONDS)
    return (own, "per-operation") if own <= remaining else (max(remaining, 0.0), "per-job")


def _run_bounded(argv: List[str], cwd: str, seconds: float) -> tuple[Optional[int], str, str, float]:
    """Run one slicer command in its own process group; on the deadline the whole group is
    killed and reaped. Returns (returncode or None on timeout, stdout, stderr, elapsed)."""
    t0 = time.monotonic()
    # The slicer reads a bundle and writes files; like the analyzer child it gets none of the service's
    # credentials (database, queue, storage, mail, signing keys).
    proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            shell=False, start_new_session=True, env=child_env(os.environ))
    try:
        out, err = proc.communicate(timeout=max(seconds, 0.1))
        return proc.returncode, out, err, time.monotonic() - t0
    except subprocess.TimeoutExpired as _exc:
        swallowed("services/slice_runner:_run_bounded", _exc)
        try:
            os.killpg(proc.pid, signal.SIGKILL)         # the leader is unreaped: its group id is ours
        except ProcessLookupError:
            pass
        out, err = proc.communicate()
        return None, out, err, time.monotonic() - t0
    finally:
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()


def run_slice_request(
    *,
    request: SliceRequest,
    bundle_path: Path,
    output_dir: Path,
    backend_root: Path,
    budget_seconds: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Run the request's slice commands in order, within SLICE_JOB_BUDGET_SECONDS (or
    budget_seconds) altogether and each within its own budget (command_budget). A command
    that runs out of time raises SliceBudgetExceeded."""
    # backend/pviz_engine/slicer: the only slicer (no selection, no fallback).
    slicer_root = engine_slicer_root(backend_root)
    version = engine_version()
    cli_path = slicer_root / "pviz_slice.py"
    slicer_pkg = slicer_root / "pviz_slicer"
    tools_pkg = slicer_pkg / "tools"

    if not slicer_root.exists() or not slicer_root.is_dir():
        raise SliceRunnerError(f"slicer directory not found at {slicer_root}")

    if not cli_path.exists():
        raise SliceRunnerError(f"pviz_slice.py not found at {cli_path}")

    if not slicer_pkg.exists() or not slicer_pkg.is_dir():
        raise SliceRunnerError(f"pviz_slicer package not found at {slicer_pkg}")

    if not (slicer_pkg / "__init__.py").exists():
        raise SliceRunnerError(f"pviz_slicer is missing __init__.py at {slicer_pkg}")

    if not tools_pkg.exists() or not tools_pkg.is_dir():
        raise SliceRunnerError(f"pviz_slicer tools package not found at {tools_pkg}")

    if not (tools_pkg / "__init__.py").exists():
        raise SliceRunnerError(f"pviz_slicer.tools is missing __init__.py at {tools_pkg}")

    if not bundle_path.exists():
        raise SliceRunnerError(f"Source bundle not found at {bundle_path}")

    output_dir.mkdir(parents=True, exist_ok=True)

    executed: List[Dict[str, Any]] = []
    job_deadline = time.monotonic() + float(SLICE_JOB_BUDGET_SECONDS if budget_seconds is None else budget_seconds)

    for slice_id in request.slices:
        raw_params = request.paramsBySlice.get(slice_id, {})
        if hasattr(raw_params, "model_dump"):
            params = raw_params.model_dump()
        elif isinstance(raw_params, dict):
            params = raw_params
        else:
            params = {}

        argv = build_slice_argv(
            python_executable=sys.executable,
            cli_path=cli_path,
            bundle_path=bundle_path,
            output_dir=output_dir,
            source_job_id=request.bundleJobId,
            mode=request.mode,
            slice_id=slice_id,
            params=params,
            quiet=True,
        )

        seconds, which = command_budget(slice_id, job_deadline - time.monotonic())
        if seconds <= 0:
            raise SliceBudgetExceeded(slice_id, float(SLICE_JOB_BUDGET_SECONDS if budget_seconds is None
                                                      else budget_seconds), "per-job")
        returncode, stdout, stderr, elapsed = _run_bounded(argv, str(slicer_root), seconds)
        print(f"[SLICE_RUNNER] {slice_id}: rc={returncode} {elapsed:.1f}s (budget {seconds:.0f}s {which})")
        if returncode is None:
            raise SliceBudgetExceeded(slice_id, seconds if which == "per-operation" else float(
                SLICE_JOB_BUDGET_SECONDS if budget_seconds is None else budget_seconds), which)

        executed.append(
            {
                "slice_id": slice_id,
                "engine_version": version,
                "argv": argv,
                "returncode": returncode,
                "stdout": stdout,
                "stderr": stderr,
                "seconds": round(elapsed, 3),
            }
        )

        if returncode != 0:
            raise SliceRunnerError(
                "\n".join(
                    [
                        f"Slice command failed for {slice_id}.",
                        f"Return code: {returncode}",
                        f"Command: {' '.join(argv)}",
                        f"STDOUT: {stdout.strip()}",
                        f"STDERR: {stderr.strip()}",
                    ]
                )
            )

    return executed