# SPDX-License-Identifier: AGPL-3.0-only
"""
Trusted goextract helper resolution (PVIZ-104).

The analyzed repository (scan_root) is DATA, never a source of analyzer
executables. The goextract helper is therefore resolved ONLY from, in order:

  1. explicit trusted configuration (an operator-supplied cfg value);
  2. explicit environment override: PVIZ_GOEXTRACT_BIN, then PVIZ_GOEXTRACT_PATH;
  3. the analyzer-relative deployed helper: <backend>/tools/goextract/<native>;
  4. unavailable (fail-safe: the caller must not execute anything).

There is deliberately no scan_root parameter and no CWD-relative fallback:
a relative "tools/goextract/goextract" would resolve against the process CWD,
which a caller could set to the scanned repository.

Platform-aware native selection (Pass-24): on POSIX only the extension-less
ELF "goextract" is eligible; the cross-compiled Windows PE "goextract.exe"
that ships beside it is never selected implicitly (it fails with
"Exec format error"). On Windows only "goextract.exe" is eligible.

Build identity (PVIZ-158, PASS-85): the analyzer-relative helper is not
selected when its recorded build identity proves it was built from other
source than the current main.go (analyzer/helper_build_identity.py);
engine status reports `analyzer_relative_stale_identity()`.
"""

from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import os
from pathlib import Path
from typing import Any, Optional, Tuple

SOURCE_CONFIG = "config"
SOURCE_ENV_BIN = "env:PVIZ_GOEXTRACT_BIN"
SOURCE_ENV_PATH = "env:PVIZ_GOEXTRACT_PATH"
SOURCE_ANALYZER_RELATIVE = "analyzer_relative"
SOURCE_UNAVAILABLE = "unavailable"


def analyzer_backend_root() -> Path:
    # go_helper_resolution.py -> go/ -> analyzer/ -> saas_analyzer/ -> backend/
    return Path(__file__).resolve().parents[3]


def native_helper_name() -> str:
    return "goextract.exe" if os.name == "nt" else "goextract"


def non_native_helper_name() -> str:
    return "goextract" if os.name == "nt" else "goextract.exe"


def analyzer_relative_helper_path() -> Path:
    """The deployed helper location (may not exist)."""
    return analyzer_backend_root() / "tools" / "goextract" / native_helper_name()


def analyzer_relative_stale_identity():
    """BuildIdentity of the deployed native helper when it exists and is
    proven stale, else None."""
    from analyzer.helper_build_identity import artifact_identity

    candidate = analyzer_relative_helper_path()
    try:
        if not candidate.is_file():
            return None
    except OSError:
        return None
    ident = artifact_identity("goextract", candidate, analyzer_backend_root())
    return ident if ident.stale else None


def unavailable_helper_path() -> Path:
    """The path handed to the Go runner when no trusted helper resolves. It
    never names an existing file, so execution fails safe with
    FileNotFoundError; in particular a stale deployed helper never runs."""
    candidate = analyzer_relative_helper_path()
    try:
        exists = candidate.exists()
    except OSError as _exc:
        swallowed("analyzer/go/go_helper_resolution:unavailable_helper_path", _exc)
        exists = True
    return candidate.with_name(candidate.name + ".stale-build-not-executed") if exists else candidate


def _as_path(value: Any) -> Optional[Path]:
    if value is None:
        return None
    if isinstance(value, Path):
        return value
    if isinstance(value, str):
        s = value.strip()
        return Path(s) if s else None
    return None


def resolve_trusted_goextract_bin(explicit: Any = None) -> Tuple[Optional[Path], str]:
    """
    Return (helper_path, source). helper_path is None only when source is
    SOURCE_UNAVAILABLE. Explicit config/env values are operator actions and
    are returned as given (existence is checked at execution time, where a
    missing helper fails safe with FileNotFoundError); the implicit
    analyzer-relative default is returned only when it exists and its
    build identity is not stale.
    """
    p = _as_path(explicit)
    if p is not None:
        return p, SOURCE_CONFIG

    p = _as_path(os.environ.get("PVIZ_GOEXTRACT_BIN", ""))
    if p is not None:
        return p, SOURCE_ENV_BIN

    p = _as_path(os.environ.get("PVIZ_GOEXTRACT_PATH", ""))
    if p is not None:
        return p, SOURCE_ENV_PATH

    candidate = analyzer_relative_helper_path()
    try:
        if candidate.is_file() and analyzer_relative_stale_identity() is None:
            return candidate, SOURCE_ANALYZER_RELATIVE
    except OSError:
        pass

    return None, SOURCE_UNAVAILABLE
