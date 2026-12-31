# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/dependency_gate.py
"""Is a library the repository's own? (accuracy overhaul L1 consumed by L2).

A signature pack (PHPUnit's API, RSpec's DSL, supertest's chain members, ...) says what a library's names mean. It should
only speak for a repository that uses that library: the repository's manifests and lock files (dependency_map) say which
libraries that is. `declares(ecosystem, packages)`:

  * True when any of `packages` is declared by a manifest or pinned by a lock file of that ecosystem;
  * True when the repository has NO manifest of that ecosystem at all (an analysed subfolder, a loose snippet): nothing can
    be judged, so the pack keeps speaking (this can only restore the answer the engine gave before the pack existed);
  * False when manifests of that ecosystem exist and none of them names any of `packages`;
  * True outside an analysis (`scan_root_context` not entered), so unit-level callers are unaffected.

The scan root is set once per analysis by the export entry point; the dependency map is read from text (nothing is fetched or run).
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Dict, Iterable, Iterator, Optional, Set

_STATE: ContextVar[Optional["_Gate"]] = ContextVar("pviz_dependency_gate", default=None)


class _Gate:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._names: Optional[Dict[str, Set[str]]] = None

    def names(self) -> Dict[str, Set[str]]:
        if self._names is None:
            self._names = {}
            try:
                from analyzer.dependency_map import build_dependency_map

                build_dependency_map(self.root, names_out=self._names)
            except Exception:  # a manifest that cannot be read leaves the ecosystem unjudged
                self._names = {}
        return self._names


@contextmanager
def scan_root_context(root: Path) -> Iterator[None]:
    token = _STATE.set(_Gate(Path(root)))
    try:
        yield
    finally:
        _STATE.reset(token)


def scan_root() -> Optional[Path]:
    """The repository root of the analysis in progress; None outside one."""
    gate = _STATE.get()
    return gate.root if gate is not None else None


def declared_names(ecosystem: str) -> Optional[Set[str]]:
    """Every package name (lower-cased) the repository's manifests declare or lock files pin for `ecosystem`; None outside an
    analysis or when the repository has no manifest of that ecosystem (nothing can be judged)."""
    gate = _STATE.get()
    if gate is None:
        return None
    known = gate.names().get(ecosystem)
    return set(known) if known else None


def declares(ecosystem: str, packages: Iterable[str]) -> bool:
    gate = _STATE.get()
    if gate is None:
        return True
    known = gate.names().get(ecosystem)
    if not known:
        return True
    return any(str(p).lower() in known for p in packages)
