# SPDX-License-Identifier: AGPL-3.0-only
"""
Bounded per-run Python AST cache (PVIZ-245, PASS-90).

The Python stage used to parse every file three times: call-graph pass 1,
call-graph pass 2, and again in PythonBaseResolver (edge_pass inherit /
construct / import-binding evidence). Each of those also walked the whole
tree once more per consumer to find the import statements. This module
lets them share one tree per source text and one import-statement list per
tree.

Keying (content-safe): sha256 of the exact source text the tree is parsed
from. Any change to the text is a different key, so a cached tree is always
`ast.parse(source)` of that text; there is nothing to invalidate. A
SyntaxError is never cached (it is raised again on every call).

Memory bound: the cache admits trees until the total length of their
source texts reaches the cap (PVIZ_PY_AST_CACHE_CHARS, default
DEFAULT_MAX_SOURCE_CHARS; a parsed tree costs about 35 bytes of memory per
source character on CPython 3.12). Once full it stops admitting instead of
evicting: the stage reads the files in the same order in every pass, so an
LRU smaller than the working set would evict every tree before its next use,
while admission-until-full keeps a hit rate of cap / working set. A cap of 0
disables the cache. `clear()` drops everything; the CLASSIC stage clears it
when it starts and when it ends, so trees never outlive one run.

Trees are shared: consumers must treat them as read-only (no node
attributes are assigned and no node lists are changed anywhere in the
Python stage -- PASS-90 audit; tests/test_pass90_python_ast_cache.py checks
that a full call-graph + edge-pass run leaves every cached tree equal to a
fresh parse).
"""

from __future__ import annotations

import ast
import hashlib
import os
import threading
from typing import Dict, List, Optional, Tuple

# Fork patch 0041 (ENGINE-CORE-03 P1): off by default (was 8_000_000). At 1,792 MiB the trees it holds sit on
# top of the classic stage's peak (sympy 430k: -97 MiB anon without it, the run below the cgroup limit), while
# the time it saves is within run-to-run variance (sympy, django). PVIZ_PY_AST_CACHE_CHARS still enables it.
DEFAULT_MAX_SOURCE_CHARS = 0
CAP_ENV = "PVIZ_PY_AST_CACHE_CHARS"

_LOCK = threading.Lock()
# key -> [tree, source_chars, import_nodes or None]
_ENTRIES: Dict[bytes, list] = {}
# id(tree) -> key, for trees held in _ENTRIES (identity checked on lookup).
_KEY_BY_TREE: Dict[int, bytes] = {}
_STATE = {"chars": 0, "hits": 0, "misses": 0, "rejected": 0}


def max_source_chars() -> int:
    raw = os.environ.get(CAP_ENV, "").strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return DEFAULT_MAX_SOURCE_CHARS


def _key(source: str) -> bytes:
    return hashlib.sha256(source.encode("utf-8", "surrogatepass")).digest()


def parse(source: str) -> ast.Module:
    """`ast.parse(source)`, shared per source text within the cap."""
    cap = max_source_chars()
    if cap <= 0:
        return ast.parse(source)
    key = _key(source)
    with _LOCK:
        entry = _ENTRIES.get(key)
        if entry is not None:
            _STATE["hits"] += 1
            return entry[0]
        _STATE["misses"] += 1
    tree = ast.parse(source)
    size = len(source)
    with _LOCK:
        entry = _ENTRIES.get(key)
        if entry is not None:
            return entry[0]
        if _STATE["chars"] + size > cap:
            _STATE["rejected"] += 1
            return tree
        _ENTRIES[key] = [tree, size, None]
        _KEY_BY_TREE[id(tree)] = key
        _STATE["chars"] += size
    return tree


def import_nodes(tree: ast.AST) -> List[ast.AST]:
    """Every `import` / `from ... import` statement of `tree` in `ast.walk`
    order; computed once per cached tree. Returns a new list each call."""
    with _LOCK:
        key = _KEY_BY_TREE.get(id(tree))
        entry = _ENTRIES.get(key) if key is not None else None
        if entry is not None and entry[0] is tree and entry[2] is not None:
            return list(entry[2])
    nodes = tuple(n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)))
    if entry is not None and entry[0] is tree:
        with _LOCK:
            entry[2] = nodes
    return list(nodes)


def clear() -> None:
    with _LOCK:
        _ENTRIES.clear()
        _KEY_BY_TREE.clear()
        for k in _STATE:
            _STATE[k] = 0


def stats() -> Dict[str, int]:
    with _LOCK:
        return dict(_STATE, entries=len(_ENTRIES), cap=max_source_chars())


def cached_tree(source: str) -> Optional[ast.Module]:
    """The cached tree of `source`, if any (tests / diagnostics)."""
    with _LOCK:
        entry = _ENTRIES.get(_key(source))
        return entry[0] if entry is not None else None


def cached_items() -> List[Tuple[bytes, ast.Module]]:
    with _LOCK:
        return [(k, e[0]) for k, e in _ENTRIES.items()]
