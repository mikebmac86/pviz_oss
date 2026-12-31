# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/helper_isolation.py
"""Failure isolation for helper processes (fork patch 0148, REMEDIATION Phase 3 item 4).

A helper that crashes or hangs on ONE file used to cost the whole language: Go, Ruby, C# and PHP
each hand all their files to one helper process, and a non-zero exit or a timeout made the bucket
fail. Java already splits and retries (javaparser_engine._run_batches_bounded). This module gives
the other four the same property, in the two shapes their helpers need:

  run_bisecting      for a helper whose output is PER FILE and independent of the other files in
                     the request (Go: goextract). The failed request is split in halves, each half
                     is run again, and so on; the results of the halves that worked are merged, and
                     a file that fails alone is reported as failed.

  exclude_offenders  for a helper whose output is ONE document for the whole request (Ruby, C#,
                     PHP: cross-file resolution happens inside the helper, so the halves' outputs
                     cannot be merged). The halves are run only to FIND the file that fails alone;
                     the whole request is then run again without it, so every remaining file is
                     analysed exactly as it would have been had the offending file not existed.

What is NOT isolated, on purpose (the first failure is reported as before):
  - a failure that is not one file's: each half works alone (a size-driven timeout or memory
    limit), or the helper is broken. A broken helper is recognised before any search: after the
    first failure the helper is run on the last file alone and, if that fails, on the first file
    alone; when both fail nothing else is tried (two more runs, not a search);
  - more than PVIZ_HELPER_ISOLATION_MAX_FILES offending files (5), more than
    PVIZ_HELPER_ISOLATION_MAX_RUNS helper runs (48), more than PVIZ_HELPER_ISOLATION_BUDGET_S
    seconds (600) spent, or less than 30 s left before the analysis deadline;
  - PVIZ_HELPER_ISOLATION=0.

A file set aside is never silent: the caller records it as a failed file with ISOLATED_MARKER in
its reason, and the bucket's coverage counts it.
"""

from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import os
import subprocess
import time
from collections import deque
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Type

ISOLATED_MARKER = "helper_failure_isolated:"
DEADLINE_ENV = "PVIZ_ANALYSIS_DEADLINE_EPOCH"
DEADLINE_MARGIN_S = 60
MIN_TIME_LEFT_S = 30


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


def isolation_enabled() -> bool:
    return os.environ.get("PVIZ_HELPER_ISOLATION", "1").strip() != "0"


def time_left() -> Optional[float]:
    """Seconds before the analysis deadline minus a margin for the rest of the pipeline; None
    when the analysis has no deadline."""
    raw = os.environ.get(DEADLINE_ENV, "").strip()
    if not raw:
        return None
    try:
        return float(raw) - time.time() - DEADLINE_MARGIN_S
    except ValueError:
        return None


def failure_kind(exc: BaseException) -> str:
    kind = getattr(exc, "kind", None)
    if kind == "timeout" or isinstance(exc, subprocess.TimeoutExpired):
        return "timed out"
    return "crashed the helper"


class _Budget:
    def __init__(self, runs: int = 0) -> None:
        self.runs = runs
        self.t0 = time.time()
        self.max_runs = _env_int("PVIZ_HELPER_ISOLATION_MAX_RUNS", 48)
        self.budget_s = _env_int("PVIZ_HELPER_ISOLATION_BUDGET_S", 600)

    def allow(self) -> bool:
        """May one more helper run start? The first run of a request is always allowed."""
        if self.runs == 0:
            return True
        if not isolation_enabled() or self.runs >= self.max_runs:
            return False
        if time.time() - self.t0 >= self.budget_s:
            return False
        left = time_left()
        return left is None or left >= MIN_TIME_LEFT_S

    def stats(self) -> Dict[str, Any]:
        return {"helper_runs": self.runs, "seconds": round(time.time() - self.t0, 1)}


def _log(label: str, event: str, **k: Any) -> None:
    try:
        from diagnostics.logging import log_event

        log_event(f"HELPER_ISOLATION:{event}", helper=label, **k)
    except Exception:
        pass


def _helper_is_broken(items: Sequence[Any], run: Callable[[List[Any]], Any],
                      failures: Tuple[Type[BaseException], ...], budget: _Budget) -> bool:
    """After a failed request: does the helper fail on single files too? (Two files, so that one
    offending file that happens to be the probe is not mistaken for a broken helper.)"""
    if len(items) < 3:
        return False
    for probe in (items[-1], items[0]):
        if not budget.allow():
            return True
        budget.runs += 1
        try:
            run([probe])
            return False
        except failures as _exc:
            swallowed("analyzer/helper_isolation:_helper_is_broken", _exc)
            continue
    return True


def run_bisecting(
    items: Sequence[Any],
    run: Callable[[List[Any]], Any],
    failures: Tuple[Type[BaseException], ...],
    *,
    label: str,
) -> Tuple[List[Any], Dict[Any, str], Dict[str, Any]]:
    """(results of the runs that worked, {item: reason} for the items that did not, stats).
    `run(subset)` raises one of `failures` when the helper crashed or timed out on the subset.
    Re-raises the first failure when no run worked at all."""
    budget = _Budget()
    queue: "deque[List[Any]]" = deque([list(items)])
    results: List[Any] = []
    failed: Dict[Any, str] = {}
    first: Optional[BaseException] = None
    while queue:
        chunk = queue.popleft()
        if not chunk:
            continue
        if not budget.allow():
            for it in chunk:
                failed[it] = f"{ISOLATED_MARKER} not run again after a helper failure (isolation limit reached)"
            continue
        budget.runs += 1
        try:
            results.append(run(chunk))
        except failures as e:
            if first is None:
                first = e
                if _helper_is_broken(chunk, run, failures, budget):
                    raise first
            if len(chunk) == 1:
                failed[chunk[0]] = f"{ISOLATED_MARKER} this file {failure_kind(e)}"
            else:
                half = (len(chunk) + 1) // 2
                queue.appendleft(chunk[half:])
                queue.appendleft(chunk[:half])
    if first is not None and not results:
        raise first
    stats = budget.stats()
    if first is not None:
        _log(label, "bisected", files=len(items), failed=len(failed), **stats)
    return results, failed, stats


class _NotIsolable(Exception):
    pass


def exclude_offenders(
    items: Sequence[Any],
    run: Callable[[List[Any]], Any],
    first_error: BaseException,
    failures: Tuple[Type[BaseException], ...],
    *,
    label: str,
) -> Tuple[Any, Dict[Any, str], Dict[str, Any]]:
    """Call after `run(list(items))` raised `first_error`. Returns (result of a run over the items
    without the offending ones, {offending item: reason}, stats), or re-raises `first_error` when
    the failure cannot be pinned on at most PVIZ_HELPER_ISOLATION_MAX_FILES single files."""
    budget = _Budget(runs=1)
    max_files = _env_int("PVIZ_HELPER_ISOLATION_MAX_FILES", 5)
    excluded: Dict[Any, str] = {}
    current = list(items)
    last: BaseException = first_error

    def attempt(subset: List[Any]) -> Tuple[bool, Any]:
        if not budget.allow():
            raise _NotIsolable("limit")
        budget.runs += 1
        try:
            return True, run(subset)
        except failures as e:
            swallowed("analyzer/helper_isolation:attempt", e)
            return False, e

    try:
        if _helper_is_broken(current, run, failures, budget):
            raise _NotIsolable("the helper fails on single files")
        while True:
            s = current                       # known: the helper fails on s
            while len(s) > 1:
                half = (len(s) + 1) // 2
                ok, out = attempt(s[:half])
                if not ok:
                    s, last = s[:half], out
                    continue
                ok, out = attempt(s[half:])
                if not ok:
                    s, last = s[half:], out
                    continue
                raise _NotIsolable("each half works alone")
            if len(excluded) >= max_files:
                raise _NotIsolable("too many offending files")
            excluded[s[0]] = f"{ISOLATED_MARKER} this file {failure_kind(last)}"
            current = [x for x in current if x != s[0]]
            if not current:
                raise _NotIsolable("nothing left")
            ok, out = attempt(current)
            if ok:
                stats = budget.stats()
                _log(label, "excluded", files=len(items), excluded=len(excluded), **stats)
                return out, excluded, stats
            last = out
    except _NotIsolable as why:
        _log(label, "not_isolable", files=len(items), why=str(why), **budget.stats())
        raise first_error
