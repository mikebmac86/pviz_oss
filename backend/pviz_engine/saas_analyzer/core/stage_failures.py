# SPDX-License-Identifier: AGPL-3.0-only
# core/stage_failures.py
"""
Fork patch 0119: failures of best-effort stages that have no BuildContext.

Several stages run deep inside a language's analysis (the framework stage and its adapters,
the Python call graph) and are best-effort: a failure must not stop the language run. They
have no BuildContext, so a failure was a log line only: the bundle then had no framework
facts (or no Python call graph) and nothing in it said that this was a failure rather than
"this repository has none".

Such a stage calls record(); the build pipeline drains the list once the language stages are
done and turns each entry into a canonical ctx.record_degradation(...) record, so it reaches
meta.pipeline_degradations / meta.analysis_health like every other degradation.

Process-local and bounded. The pipeline drains it at its start as well, so a failure recorded
by an earlier run in the same process (tests, a desktop session) never leaks into the next.
"""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Sequence

_MAX = 200
_LOCK = threading.Lock()
_FAILURES: List[Dict[str, Any]] = []


def record(*, stage: str, component: str, language: str, exc: BaseException,
           affected_outputs: Sequence[str], fallback: str, severity: str = "low") -> None:
    """Never raises: recording a failure must not become one."""
    try:
        entry = {
            "stage": str(stage), "component": str(component), "language": str(language or ""),
            "error": f"{type(exc).__name__}: {str(exc)[:300]}",
            "affected_outputs": [str(x) for x in affected_outputs],
            "fallback": str(fallback), "severity": str(severity),
        }
        with _LOCK:
            if len(_FAILURES) < _MAX:
                _FAILURES.append(entry)
    except Exception:
        pass


def drain() -> List[Dict[str, Any]]:
    """The recorded failures, in a deterministic order; the list is emptied."""
    with _LOCK:
        out = list(_FAILURES)
        _FAILURES.clear()
    return sorted(out, key=lambda e: (e["stage"], e["language"], e["component"], e["error"]))
