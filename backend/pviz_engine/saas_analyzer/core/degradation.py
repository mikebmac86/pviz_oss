# SPDX-License-Identifier: AGPL-3.0-only
# core/degradation.py
"""
Bundle-visible pipeline degradation reporting.

Several pipeline stages intentionally catch broad exceptions and continue
with a missing/empty result rather than aborting the whole analysis (see
core/build_pipeline/pipeline.py and core/json_export.py). That is a
reasonable robustness choice, but historically the fact that a stage
degraded was only ever written to the internal diagnostics log
(diagnostics.logging.log_event) - never into the exported bundle. A
consuming agent reading current.json had no way to tell "this repo
genuinely has no zones" apart from "zone building crashed this run".

This module defines a small, bounded, deterministic record format for
that signal plus a collector that stages can push into via
BuildContext.record_degradation(...), and helpers to persist/load it as a
sidecar artifact (pipeline_degradations.json) next to nodefacts.json /
edges.json so the LLM-bundle exporter (which only reads artifacts off
disk, not the in-process BuildContext) can pick it up regardless of which
entrypoint ran the pipeline.
"""

from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

ARTIFACT_NAME = "pipeline_degradations.json"

# Keep the bundle-visible reason bounded: no stack traces, no raw repr()
# dumps of arbitrary exception args that might carry filesystem internals.
_MAX_REASON_LEN = 240


def _truncate_reason(exc: BaseException) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    text = " ".join(text.split())
    if len(text) > _MAX_REASON_LEN:
        text = text[: _MAX_REASON_LEN - 1].rstrip() + "…"
    return text


@dataclass(frozen=True)
class DegradationRecord:
    stage: str
    component: str
    affected_outputs: tuple
    exception_type: str
    reason: str
    fallback: str
    continued: bool = True
    severity: str = "medium"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "stage": self.stage,
            "component": self.component,
            "affected_outputs": list(self.affected_outputs),
            "exception_type": self.exception_type,
            "reason": self.reason,
            "fallback": self.fallback,
            "continued": self.continued,
            "severity": self.severity,
        }

    def _dedup_key(self) -> tuple:
        return (
            self.stage,
            self.component,
            self.exception_type,
            self.reason,
            self.fallback,
        )


class DegradationCollector:
    """
    Accumulates degradation records for a single pipeline run.

    Deterministic by construction: records are de-duplicated by
    (stage, component, exception_type, reason, fallback) and always
    emitted in sorted order, independent of the order stages ran in or
    how many times an identical failure was observed.
    """

    def __init__(self) -> None:
        self._records: List[DegradationRecord] = []
        self._seen: set = set()

    def record(
        self,
        *,
        stage: str,
        component: str,
        affected_outputs: Sequence[str],
        exc: BaseException,
        fallback: str,
        severity: str = "medium",
        continued: bool = True,
    ) -> None:
        rec = DegradationRecord(
            stage=stage,
            component=component,
            affected_outputs=tuple(sorted(set(affected_outputs))),
            exception_type=type(exc).__name__,
            reason=_truncate_reason(exc),
            fallback=fallback,
            continued=continued,
            severity=severity,
        )
        key = rec._dedup_key()
        if key in self._seen:
            return
        self._seen.add(key)
        self._records.append(rec)

    def extend_dicts(self, records: Iterable[Dict[str, Any]]) -> None:
        """Merge already-serialized records (e.g. loaded from a sidecar file)."""
        for d in records:
            if not isinstance(d, dict):
                continue
            key = (
                d.get("stage"),
                d.get("component"),
                d.get("exception_type"),
                d.get("reason"),
                d.get("fallback"),
            )
            if key in self._seen:
                continue
            self._seen.add(key)
            self._records.append(
                DegradationRecord(
                    stage=str(d.get("stage") or ""),
                    component=str(d.get("component") or ""),
                    affected_outputs=tuple(sorted(set(d.get("affected_outputs") or ()))),
                    exception_type=str(d.get("exception_type") or ""),
                    reason=str(d.get("reason") or ""),
                    fallback=str(d.get("fallback") or ""),
                    continued=bool(d.get("continued", True)),
                    severity=str(d.get("severity") or "medium"),
                )
            )

    def to_list(self) -> List[Dict[str, Any]]:
        ordered = sorted(
            self._records,
            key=lambda r: (r.stage, r.component, r.exception_type, r.reason),
        )
        return [r.to_dict() for r in ordered]

    def __bool__(self) -> bool:
        return bool(self._records)

    def __len__(self) -> int:
        return len(self._records)


def write_degradations_artifact(
    artifacts_dir: Path,
    records: List[Dict[str, Any]],
    language_coverage: Optional[Dict[str, Dict[str, Any]]] = None,
) -> None:
    """Persist the degradation list as a sidecar artifact next to nodefacts.json.
    PVIZ-RELAUNCH-013 (engine patch 0009): the per-language file coverage of the
    buckets travels in the same sidecar (read_language_coverage)."""
    path = Path(artifacts_dir) / ARTIFACT_NAME
    payload: Dict[str, Any] = {"degradations": records}
    if language_coverage:
        payload["language_coverage"] = language_coverage
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, indent=2, sort_keys=False),
            encoding="utf-8",
        )
    except Exception as _exc:
        swallowed("core/degradation:write_degradations_artifact", _exc)
        # Writing the degradation sidecar must never itself crash the pipeline.
        pass


def read_degradations_artifact(artifacts_dir: Path) -> List[Dict[str, Any]]:
    path = Path(artifacts_dir) / ARTIFACT_NAME
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as _exc:
        swallowed("core/degradation:read_degradations_artifact", _exc)
        return []
    records = data.get("degradations") if isinstance(data, dict) else None
    return [r for r in records if isinstance(r, dict)] if isinstance(records, list) else []


def read_language_coverage(artifacts_dir: Path) -> Dict[str, Dict[str, Any]]:
    """Per-language file coverage written by write_degradations_artifact ({} if none)."""
    path = Path(artifacts_dir) / ARTIFACT_NAME
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as _exc:
        swallowed("core/degradation:read_language_coverage", _exc)
        return {}
    cov = data.get("language_coverage") if isinstance(data, dict) else None
    return {str(k): v for k, v in cov.items() if isinstance(v, dict)} if isinstance(cov, dict) else {}
