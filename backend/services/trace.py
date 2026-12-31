# SPDX-License-Identifier: AGPL-3.0-only
"""Application-side counterpart of the engine's trace component (backend/pviz_engine/saas_analyzer/diagnostics/logging.py).

The engine records through its own module (it runs inside the analysis process); the API, the workers and the sandbox plumbing use the
standard `logging` module, so this is a few lines on top of it, following the conventions of services/security_events.py (logger
`pviz.*`, `key=value` fields). See docs/DEBUGGING.md.

  swallowed(site, exc, level=...)   a handler absorbs `exc` and carries on. DEBUG by default (quiet); pass level=logging.WARNING when an
                                    operator should know (a container that could not be removed, a configuration entry that was skipped).
  counts()                          how many times each site swallowed an exception in this process (for health output and tests)

PVIZ_TRACE=full raises the `pviz.trace` logger to DEBUG so every swallowed exception is printed; otherwise only WARNING and above are.
"""
from __future__ import annotations

import logging
import os
import threading
from collections import Counter
from typing import Any, Dict

log = logging.getLogger("pviz.trace")
_LOCK = threading.Lock()
_COUNTS: Counter = Counter()
_MAX_SITES = 500   # a bound on memory: sites are code locations, so this is never reached in practice


def _ensure_output() -> None:
    """One stderr handler on the `pviz` logger (the same format as security_events), and DEBUG for `pviz.trace` under PVIZ_TRACE=full."""
    pviz = logging.getLogger("pviz")
    if not pviz.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
        pviz.addHandler(handler)
        pviz.setLevel(logging.INFO)
    if (os.environ.get("PVIZ_TRACE") or "").strip().lower() in ("full", "1", "true", "on", "all", "debug"):
        log.setLevel(logging.DEBUG)


def swallowed(site: str, exc: BaseException | None = None, *, level: int = logging.DEBUG, **fields: Any) -> None:
    """Record that the handler at `site` ("<module path>:<function>") absorbed `exc`. Never raises."""
    try:
        with _LOCK:
            if site in _COUNTS or len(_COUNTS) < _MAX_SITES:
                _COUNTS[site] += 1
        if not log.isEnabledFor(level) and level >= logging.WARNING:
            return
        _ensure_output()
        extra = " ".join(f"{k}={v!r}" for k, v in fields.items())
        err = f"{type(exc).__name__}: {str(exc)[:200]}" if exc is not None else ""
        log.log(level, "swallowed site=%s error=%r%s", site, err, (" " + extra) if extra else "")
    except Exception:  # pragma: no cover - tracing must never break the caller
        pass


def counts() -> Dict[str, int]:
    with _LOCK:
        return dict(_COUNTS)


def reset() -> None:
    with _LOCK:
        _COUNTS.clear()


def warn_swallowed(site: str, exc: BaseException | None = None, **fields: Any) -> None:
    """swallowed() at WARNING: the exception is absorbed, but an operator should know (leaked container, skipped configuration, ...)."""
    swallowed(site, exc, level=logging.WARNING, **fields)
