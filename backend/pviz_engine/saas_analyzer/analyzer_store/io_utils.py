# SPDX-License-Identifier: AGPL-3.0-only
# analyzer_store/io_utils.py
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None
"""
Small, shared utilities for the analyzer_store package.

Keep this module dependency-light and focused on JSON persistence and timestamps.
"""

from datetime import datetime, timezone
from hashlib import blake2s
from pathlib import Path
from typing import Any, Mapping

# Prefer orjson when available; fall back to stdlib json.
try:
    import orjson  # type: ignore
except Exception:  # pragma: no cover
    orjson = None  # type: ignore

import json
import os

__all__ = [
    "iso_utc",
    "blake2s_short",
    "_dumps_bytes",
    "read_json",
    "load_json_bytes",
    "atomic_write_json",
    "effective_cpu_count",
]

# ---------------------------------------------------------------------------
# Time / hashing
# ---------------------------------------------------------------------------

def iso_utc(dt: datetime | float | int | None = None) -> str:
    """Return an ISO-8601 UTC string with seconds precision and trailing 'Z'.

    Accepts:
      • datetime (any tz) -> converted to UTC
      • unix timestamp (float|int) -> interpreted as seconds since epoch
      • None -> now()
    """
    if dt is None:
        dt = datetime.now(timezone.utc)
    elif isinstance(dt, (float, int)):
        dt = datetime.fromtimestamp(float(dt), tz=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def blake2s_short(data: bytes, *, prefix: str = "b2s:", n_hex: int = 8) -> str:
    """Short, stable content id for files/blobs (hex slice)."""
    if n_hex < 2:
        n_hex = 2
    return f"{prefix}{blake2s(data).hexdigest()[:n_hex]}"

# ---------------------------------------------------------------------------
# JSON encode/decode helpers (bytes-oriented, fast paths)
# ---------------------------------------------------------------------------

def _dumps_bytes(obj: Any, *, pretty: bool = True) -> bytes:
    """
    Return serialized JSON as bytes.
    - Uses orjson with pretty+sorted keys when available
    - Falls back to json.dumps + UTF-8 encode
    - Ensures trailing newline in pretty mode for friendlier diffs
    """
    if orjson is not None:
        opt = 0
        if pretty:
            # 2-space indent, sorted keys, and newline at EOF
            opt |= (
                orjson.OPT_INDENT_2
                | orjson.OPT_SORT_KEYS
                | orjson.OPT_APPEND_NEWLINE
            )
        return orjson.dumps(obj, option=opt)
    # Fallback: stdlib json
    text = json.dumps(obj, indent=2 if pretty else None, sort_keys=pretty)
    if pretty and not text.endswith("\n"):
        text += "\n"
    return text.encode("utf-8")


def read_json(path: Path) -> Any:
    """
    Strict JSON load from disk (raises on read/parse errors).
    - Reads raw bytes
    - orjson.loads when available, else json.loads
    """
    p = Path(path)
    data = p.read_bytes()
    if orjson is not None:
        return orjson.loads(data)
    return json.loads(data.decode("utf-8", errors="ignore"))


def load_json_bytes(path: Path) -> Any:
    """
    Tolerant JSON load from disk (never raises; returns {} on failure).
    - Reads raw bytes
    - orjson.loads when available; else json.loads with UTF-8 + errors='ignore'
    """
    try:
        data = Path(path).read_bytes()
    except Exception as _exc:
        swallowed("analyzer_store/io_utils:load_json_bytes", _exc)
        return {}
    try:
        if orjson is not None:
            return orjson.loads(data)
        return json.loads(data.decode("utf-8", errors="ignore"))
    except Exception as _exc:
        swallowed("analyzer_store/io_utils:load_json_bytes", _exc)
        return {}

# ---------------------------------------------------------------------------
# Process-pool sizing
# ---------------------------------------------------------------------------

def _cgroup_cpu_quota() -> int:
    """CPUs granted by the cgroup v2 CPU quota (cpu.max), rounded up; 0 when unlimited or unknown."""
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()[:2]
        if quota == "max":
            return 0
        q, p = int(quota), int(period)
        return max(1, -(-q // p)) if q > 0 and p > 0 else 0
    except (OSError, ValueError) as _exc:
        swallowed("analyzer_store/io_utils:_cgroup_cpu_quota", _exc)
        return 0


def effective_cpu_count() -> int:
    """
    Fork patch 0017: how many worker processes an engine process pool may use (at least 1).

    The CPUs this process may run on (sched affinity, i.e. a container's cpuset), bounded by the
    cgroup v2 CPU quota (a container's --cpus); os.cpu_count() alone reports the host's CPUs inside a
    container. PVIZ_ENGINE_MAX_WORKERS (a positive integer) lowers it further; it never raises it, and
    a malformed value is ignored. Explicit per-language settings (cfg.max_workers, ...) keep their
    precedence at the call sites.
    """
    try:
        n = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        n = os.cpu_count() or 1
    quota = _cgroup_cpu_quota()
    if quota:
        n = min(n, quota)
    raw = os.environ.get("PVIZ_ENGINE_MAX_WORKERS", "").strip()
    if raw:
        try:
            cap = int(raw)
        except ValueError:
            cap = 0
        if cap > 0:
            n = min(n, cap)
    return max(1, n)


# ---------------------------------------------------------------------------
# JSON persistence (atomic write)
# ---------------------------------------------------------------------------

def atomic_write_json(payload: Mapping[str, Any], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    tmp = path.with_suffix(path.suffix + ".tmp")
    if orjson is not None:
        tmp.write_bytes(_dumps_bytes(payload, pretty=True))
    else:
        # Fork patch 0014: without orjson, stream the stdlib encoder's chunks to the temporary file instead
        # of building the whole text first. Same output as _dumps_bytes(pretty=True): indent 2, sorted keys,
        # newline at EOF. No temporary file is left behind if encoding fails, as before.
        try:
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, sort_keys=True)
                f.write("\n")
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    os.replace(tmp, path)

