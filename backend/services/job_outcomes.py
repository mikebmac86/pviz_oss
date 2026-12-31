# SPDX-License-Identifier: AGPL-3.0-only
"""What each way an analysis can fail means for the person who submitted it (2026-12).

The browser used to decide this from the error code alone. The server now says it, in one place, so every client reads the
same meaning and a new code cannot be forgotten: tests/backend/test_failure_detail.py fails if the worker, the reconciler
or the lifecycle can end a job with a code that is not in OUTCOMES.

For a failed job the API returns `failure`:
  category    whose side the problem is on: repository, access, limits, service or canceled
  retryable   whether submitting the same repository again, unchanged, could succeed
  next_step   a stable key for what to do (the wording and the button belong to the client)
  measured    the numbers behind a size failure, as measured when the job failed (jobs.error_detail), or None
"""
from __future__ import annotations

from typing import Any, Optional

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

CATEGORIES = ("repository", "access", "limits", "service", "canceled")
NEXT_STEPS = ("check_address", "add_token", "see_limits", "reduce_scope", "try_again", "try_later", "send_feedback")

# code -> (category, retryable, next_step)
OUTCOMES: dict[str, tuple[str, bool, str]] = {
    # the repository is not something the analyzer can use
    "INVALID_REPOSITORY": ("repository", False, "check_address"),
    "ANALYZER_ERROR": ("repository", False, "send_feedback"),
    "ANALYSIS_INCOMPLETE": ("repository", False, "send_feedback"),
    "ARTIFACT_INVALID": ("repository", False, "send_feedback"),
    # PViz could not read it
    "REPO_NOT_FOUND": ("access", False, "check_address"),
    "TOKEN_EXPIRED": ("access", False, "add_token"),
    "PRIVATE_ACCESS_UNAVAILABLE": ("access", True, "try_later"),
    # over a limit of the service
    "REPO_TOO_MANY_SLOC": ("limits", False, "see_limits"),
    "REPO_TOO_MANY_FILES": ("limits", False, "see_limits"),
    "REPO_TOO_LARGE_BYTES": ("limits", False, "see_limits"),
    "BUNDLE_TOO_LARGE": ("limits", False, "reduce_scope"),
    "ANALYSIS_TIMEOUT": ("limits", False, "reduce_scope"),
    "ANALYSIS_MEMORY_LIMIT": ("limits", False, "reduce_scope"),
    # on our side; trying again usually works
    "CLONE_TIMEOUT": ("service", True, "try_again"),
    "CLONE_FAILED": ("service", True, "try_again"),
    "ARTIFACT_SAVE_FAILED": ("service", True, "try_again"),
    "WORKER_EXCEPTION": ("service", True, "try_again"),
    "WORKER_LOST": ("service", True, "try_again"),
    "QUEUE_TIMEOUT": ("service", True, "try_later"),
    # ended by the user
    "CANCELED": ("canceled", True, "try_again"),
}

# What a client is told about a code this table does not know (a code added without an entry above): it is not
# presumed to be the user's doing and not presumed retryable.
UNKNOWN: tuple[str, bool, str] = ("service", False, "send_feedback")

MEASURED_KINDS = ("sloc", "files", "bytes")


def _measured(detail: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """The stored numbers in the shape the API returns, or None if there are none or they are malformed
    (a bad row must never make the job unreadable)."""
    if not isinstance(detail, dict):
        return None
    m = detail.get("measured")
    if not isinstance(m, dict) or m.get("kind") not in MEASURED_KINDS:
        return None
    try:
        out: dict[str, Any] = {"kind": m["kind"], "value": int(m["value"]), "limit": int(m["limit"]),
                               "unit": str(m.get("unit") or m["kind"])}
    except (KeyError, TypeError, ValueError) as e:
        swallowed("services/job_outcomes.py:_measured", e)  # a bad stored row leaves the numbers out, not the job unreadable
        return None
    mix = m.get("language_mix")
    if isinstance(mix, dict) and mix:
        out["language_mix"] = {str(k): float(v) for k, v in mix.items() if isinstance(v, (int, float))}
    if isinstance(m.get("rule"), str):
        out["rule"] = m["rule"]
    return out


def describe(code: Optional[str], detail: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
    """The `failure` object of a job that ended with `code`, or None when there is no code."""
    if not code:
        return None
    category, retryable, next_step = OUTCOMES.get(code, UNKNOWN)
    return {"category": category, "retryable": retryable, "next_step": next_step, "measured": _measured(detail)}


def size_detail(kind: str, value: int, limit: int, unit: str, **extra: Any) -> dict[str, Any]:
    """The `error_detail` the worker stores for a size failure."""
    assert kind in MEASURED_KINDS
    return {"measured": {"kind": kind, "value": int(value), "limit": int(limit), "unit": unit, **extra}}
