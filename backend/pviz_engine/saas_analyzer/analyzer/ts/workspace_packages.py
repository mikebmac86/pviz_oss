# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ts/workspace_packages.py
"""
Fork patch 0123: packages of the repository itself, imported by name.

In a monorepo (npm / yarn / pnpm workspaces) one package imports another by its package name
(`import * as z from "zod"` inside `packages/docs`, where `packages/zod/package.json` is named
"zod"), and a package may import itself by name. Such a specifier is not relative and is no
tsconfig alias, so the resolver returned None and the import, and every call through it, was
treated as an external dependency.

This module maps package names to the package directories found in the repository and resolves
`<name>` / `<name>/<subpath>` to a source file of that package:

  1. the package's `exports` entry for the subpath (string, condition object, `./*` pattern),
  2. for the package root: `source`, `module`, `main`, `types`,
  3. conventional sources: `src/index`, `index`, `src/<subpath>`, `<subpath>`.

A target that points at build output which is not in the repository (`./dist/index.js`,
`./lib/index.d.ts`) is retried as the source it is built from (`src/index`). Only files that
exist in the repository are returned; nothing is guessed.

package.json files are data: they are parsed as JSON, never executed. Directories that hold
dependencies or build output are not searched.
"""

from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import os
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

_SKIP_DIRS = {"node_modules", ".git", ".hg", ".svn", "dist", "build", "out", "coverage", ".next", ".turbo",
              ".cache", "vendor", "target", "__pycache__", ".venv", "venv"}
_MAX_PACKAGE_JSON = 2000          # bound for very large monorepos; the nearest-to-root ones win
_MAX_PACKAGE_JSON_BYTES = 1_000_000
_BUILD_DIRS = ("dist", "lib", "build", "out", "esm", "cjs", "es")
_STRIP_EXTS = (".d.mts", ".d.cts", ".d.ts", ".mjs", ".cjs", ".js", ".jsx", ".mts", ".cts", ".ts", ".tsx")

_CACHE: Dict[str, Dict[str, Tuple[str, Dict[str, Any]]]] = {}


def clear_cache() -> None:
    _CACHE.clear()


def _load(path: Path) -> Optional[Dict[str, Any]]:
    try:
        if path.stat().st_size > _MAX_PACKAGE_JSON_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as _exc:
        swallowed("analyzer/ts/workspace_packages:_load", _exc)
        return None
    return data if isinstance(data, dict) else None


def workspace_index(repo_root: Path) -> Dict[str, Tuple[str, Dict[str, Any]]]:
    """package name -> (package directory, repo-relative POSIX, "" for the root; parsed package.json).
    Deterministic: directories are walked in sorted order and the package nearest to the root keeps a name."""
    key = str(repo_root)
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    found: List[Tuple[int, str, Dict[str, Any]]] = []
    root = str(repo_root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        if "package.json" in filenames:
            data = _load(Path(dirpath) / "package.json")
            name = data.get("name") if data else None
            if isinstance(name, str) and name.strip():
                rel = os.path.relpath(dirpath, root).replace("\\", "/")
                rel = "" if rel == "." else rel
                found.append((rel.count("/") + (1 if rel else 0), rel, data))
        if len(found) >= _MAX_PACKAGE_JSON:
            break
    index: Dict[str, Tuple[str, Dict[str, Any]]] = {}
    for _depth, rel, data in sorted(found, key=lambda t: (t[0], t[1])):
        index.setdefault(str(data["name"]).strip(), (rel, data))
    _CACHE[key] = index
    return index


def _split(spec: str, names: Iterable[str]) -> Optional[Tuple[str, str]]:
    """(package name, subpath) for the longest package name that is `spec` or a `/`-prefix of it."""
    best: Optional[str] = None
    for n in names:
        if (spec == n or spec.startswith(n + "/")) and (best is None or len(n) > len(best)):
            best = n
    if best is None:
        return None
    return best, spec[len(best):].lstrip("/")


def _leaves(node: Any) -> List[str]:
    """Every string target of an `exports` value, in declaration order (conditions are not evaluated:
    whichever of them names a file of the repository is a source of the package)."""
    if isinstance(node, str):
        return [node]
    out: List[str] = []
    if isinstance(node, dict):
        for v in node.values():
            out.extend(_leaves(v))
    elif isinstance(node, list):
        for v in node:
            out.extend(_leaves(v))
    return out


def _export_targets(exports: Any, sub: str) -> List[str]:
    key = "." if not sub else "./" + sub
    if isinstance(exports, (str, list)):
        return _leaves(exports) if key == "." else []
    if not isinstance(exports, dict):
        return []
    if not any(str(k).startswith(".") for k in exports):
        return _leaves(exports) if key == "." else []       # a bare condition object describes "."
    if key in exports:
        return _leaves(exports[key])
    out: List[str] = []
    for pat, val in exports.items():                         # "./*": "./src/*.ts"
        pat = str(pat)
        if pat.count("*") != 1:
            continue
        head, tail = pat.split("*")
        if key.startswith(head) and key.endswith(tail) and len(key) >= len(head) + len(tail):
            star = key[len(head):len(key) - len(tail)] if tail else key[len(head):]
            out.extend(t.replace("*", star) for t in _leaves(val))
    return out


def _strip_ext(p: str) -> str:
    for ext in _STRIP_EXTS:
        if p.endswith(ext):
            return p[: -len(ext)]
    return p


def _candidates(data: Dict[str, Any], sub: str) -> List[str]:
    """Package-relative candidate paths, most specific first; extension-less so the disk resolver
    tries the source extensions."""
    raw: List[str] = list(_export_targets(data.get("exports"), sub))
    if not sub:
        raw.extend(str(data[k]) for k in ("source", "module", "main", "types", "typings") if isinstance(data.get(k), str))
    out: List[str] = []

    def add(p: str) -> None:
        p = p.replace("\\", "/")
        while p.startswith("./"):
            p = p[2:]
        p = p.strip("/")
        if p and ".." not in p.split("/") and p not in out:
            out.append(p)

    for t in raw:
        bare = _strip_ext(t.replace("\\", "/"))
        add(bare)
        parts = bare.lstrip("./").split("/")
        if len(parts) > 1 and parts[0] in _BUILD_DIRS:      # build output -> the source it is built from
            add("/".join(["src"] + parts[1:]))
            add("/".join(parts[1:]))
    if not sub:
        add("src/index")
        add("index")
    else:
        bare_sub = _strip_ext(sub)
        add("src/" + bare_sub)
        add(bare_sub)
    return out


def resolve_workspace_spec(repo_root: Path, spec: str, resolve_repo_path: Callable[[str], Optional[str]]) -> Optional[str]:
    """The repository file a bare specifier names when it is a package of this repository, else None.
    `resolve_repo_path(repo_relative_posix_without_extension)` is the caller's disk resolver."""
    index = workspace_index(repo_root)
    if not index:
        return None
    hit = _split(spec, index.keys())
    if hit is None:
        return None
    name, sub = hit
    pkg_dir, data = index[name]
    for cand in _candidates(data, sub):
        rel = f"{pkg_dir}/{cand}" if pkg_dir else cand
        dst = resolve_repo_path(rel)
        if dst:
            return dst
    return None
