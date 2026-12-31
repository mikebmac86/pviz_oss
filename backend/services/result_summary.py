# SPDX-License-Identifier: AGPL-3.0-only
"""A small summary of a finished analysis, kept on the job (jobs.result_summary) so its page can say what was found
without opening a bundle that can be tens of megabytes.

It is read from the bundle the worker has just validated, with the same definitions the demo pages use
(dev/le01/website/facts.py): calls are the production scope when it has any call sites (else all code), and the
percentage is resolved / (resolved + ambiguous + unresolved), the calls that could reach the repository's own code.
Libraries and calls decided at run time are listed but are not part of it.

A summary is a convenience: if the bundle lacks a section, that part is left out; it never raises, and a job never
fails because its summary could not be made.
"""
from __future__ import annotations

from typing import Any, Optional

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

COUNT_KEYS = (("resolved", "RESOLVED_INTERNAL"), ("external", "EXTERNAL"), ("ambiguous", "AMBIGUOUS"),
              ("unresolved", "UNRESOLVED"), ("dynamic", "DYNAMIC"), ("macro", "MACRO"))


def _int(v: Any) -> int:
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def _cycles(bundle: dict) -> Optional[dict[str, int]]:
    c = ((bundle.get("summary") or {}).get("cycles") or {})
    scc = c.get("scc_conceptual") if isinstance(c.get("scc_conceptual"), dict) else c
    if not isinstance(scc, dict) or ("scc_count" not in scc and "largest_scc_size" not in scc):
        return None
    return {"groups": _int(scc.get("scc_count")), "largest": _int(scc.get("largest_scc_size"))}


def _calls(bundle: dict) -> Optional[dict[str, Any]]:
    by_scope = (((bundle.get("call_graph") or {}).get("metrics") or {}).get("by_scope") or {})
    scope = "production" if _int((by_scope.get("production") or {}).get("sites")) > 0 else "combined"
    row = by_scope.get(scope)
    if not isinstance(row, dict) or _int(row.get("sites")) <= 0:
        return None
    out: dict[str, Any] = {"scope": scope, "sites": _int(row.get("sites"))}
    for key, source in COUNT_KEYS:
        out[key] = _int(row.get(source))
    denominator = out["resolved"] + out["ambiguous"] + out["unresolved"]
    out["in_repo_pct"] = round(100 * out["resolved"] / denominator) if denominator else None
    return out


def summarize_bundle(bundle: Any) -> Optional[dict[str, Any]]:
    """{"cycles": {groups, largest}, "calls": {scope, sites, resolved, external, ambiguous, unresolved, dynamic, macro,
    in_repo_pct}} (either part left out when the bundle has none), or None when neither could be read."""
    try:
        if not isinstance(bundle, dict):
            return None
        out: dict[str, Any] = {}
        cycles, calls = _cycles(bundle), _calls(bundle)
        if cycles is not None:
            out["cycles"] = cycles
        if calls is not None:
            out["calls"] = calls
        return out or None
    except Exception as e:  # a summary must never break a job
        swallowed("services/result_summary.py:summarize_bundle", e)
        return None
