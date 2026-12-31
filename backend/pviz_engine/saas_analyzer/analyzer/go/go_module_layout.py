# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/go/go_module_layout.py
"""
Per-directory Go module identity inside one scan root (PVIZ-218, PASS-81).

Go assigns every package directory to the module of the NEAREST go.mod at or
above it, and nested module directories are excluded from the enclosing
module. The folder index used to derive every internal package id from one
selected go.mod, so a sibling module of the same repository (a go.work `use`
module, a local `replace` target) got a bogus id under the selected module's
path and imports of its real path were classified EXTERNAL.

GoModuleLayout
--------------
  * Module of a directory: the nearest go.mod at or above it inside the
    scan root -- the SAME rule (go_external_symbols.nearest_go_mod_rel /
    resolve_dir_module_context) the PVIZ-201 external-symbol provider uses
    for a file's module context.
  * A module other than the selected (primary) one gets its OWN identity:
    package id = `<its module path>[/<dir under its go.mod>]`.
  * PVIZ-235 (PASS-91): the primary module follows the SAME rule. Inside the
    scan root its ids already were `<path>/<dir under its go.mod>` (the
    legacy derivation, unchanged: single-module identity invariance); a
    primary go.mod ABOVE the scan root (the nearest go.mod of every
    directory without one of its own) now gives `<path>/<scan root under
    the go.mod dir>/<dir>` instead of root-relative dirs. A directory in NO
    module (no go.mod at or above it while the scan has one elsewhere) gets
    the no-module id the analyzer uses for a repository without go.mod --
    its scan-root-relative directory ("." for the root), `_/<dir>` should
    that collide with another directory's id -- with module identity "",
    no module path and the fact `outside_module`. `go_mod_rel` is each
    directory's own nearest go.mod (scan-root-relative; `../`-relative
    above the root; "" without one). A repository with no go.mod at all is
    unchanged.
  * Exact module/package identity is never collapsed: a module path declared
    by the primary and another go.mod, or by two go.mod files, and a module
    whose ids would collide with another module's ids, keep the legacy ids
    (`<primary path>/<dir>`), which are distinct per directory.
  * Visibility: a file sees the packages of its own module plus those of
    every module its module context maps to that module's directory inside
    the scan root -- a go.work `use` entry, or a local `replace` directive
    (go.mod or go.work). A module required only by version resolves from
    the module cache in Go, so its import stays EXTERNAL.

GoImportResolver
----------------
`resolve(fe, spec)` -- go_canonical.resolve_go_import against the internal
package ids VISIBLE from the importing file. A spec under a known module
path (longest prefix) resolves only within that module's ids, and is
non-internal when that module is not visible: prefix collapse never crosses
into another module. Files without layout facts (older folder indexes, no
go.mod) form one group: the legacy behaviour.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer.go.go_canonical import (
    GoResolveResult,
    classify_go_import,
    normalize_import_spec,
    normalize_module_path,
    resolve_go_import,
)
from analyzer.go.go_external_symbols import (
    _ModuleContext,
    _read_text,
    nearest_go_mod_rel,
    parse_go_mod,
    resolve_dir_module_context,
)

FACT_MODULE_IDENTITY = "module_identity"
FACT_LINKED_MODULES = "linked_modules"
FACT_OUTSIDE_MODULE = "outside_module"

_OWN, _PRIMARY_ABOVE, _NONE, _LEGACY = "own", "primary_above", "none", "legacy"


def _posix_rel(p: Path, root: Path) -> Optional[str]:
    try:
        rel = p.resolve(strict=False).relative_to(root)
    except ValueError:
        return None
    s = rel.as_posix()
    return "" if s == "." else s


@dataclass(frozen=True)
class _Module:
    rel_dir: str  # scan-root-relative go.mod directory ("" = root)
    path: str  # module path


class GoModuleLayout:
    def __init__(self, root: Path, primary_go_mod: Optional[Path], primary_path: Optional[str],
                 file_dirs: Iterable[str], legacy_id: Optional[Callable[[str], str]] = None) -> None:
        self.root = Path(root).resolve()
        self.primary_path = normalize_module_path(primary_path) or ""
        self.primary_rel = _posix_rel(primary_go_mod.parent, self.root) if primary_go_mod is not None else None
        # PVIZ-235: a primary go.mod at/above the scan root's parent chain:
        # the scan root's path under its directory ("" = the go.mod dir).
        self.primary_above: Optional[str] = None
        self.primary_go_mod_rel = ""
        if primary_go_mod is not None:
            gm = Path(primary_go_mod).resolve(strict=False)
            if self.primary_rel is None:
                try:
                    up = self.root.relative_to(gm.parent).as_posix()
                    self.primary_above = "" if up == "." else up
                except ValueError:
                    self.primary_above = None
            self.primary_go_mod_rel = Path(os.path.relpath(gm, self.root)).as_posix()
        self._nearest: Dict[str, Optional[str]] = {}
        self._legacy_id = legacy_id or (lambda d: "legacy:" + d)
        dirs = sorted({d for d in file_dirs})
        found: Dict[str, str] = {}
        for d in dirs:
            m = self.nearest(d)
            if m is not None and m not in found:
                found[m] = normalize_module_path(parse_go_mod(_read_text(self.root.joinpath(*m.split("/")) / "go.mod") or "").module) or ""
        claims: Dict[str, List[str]] = {}
        for rel, path in found.items():
            if path:
                claims.setdefault(path, []).append(rel)
        # Own identity: a non-primary module whose path nobody else claims.
        own: Dict[str, _Module] = {}
        for rel, path in sorted(found.items()):
            if not path or rel == self.primary_rel or path == self.primary_path or len(claims[path]) != 1:
                continue
            own[rel] = _Module(rel, path)
        # Never collapse identity: demote modules whose ids collide.
        while True:
            ids: Dict[str, Set[str]] = {}
            for d in dirs:
                ids.setdefault(self._id_for(d, own), set()).add(self._group_for(d, own))
            clash = {g for groups in ids.values() if len(groups) > 1 for g in groups if g in {m.path for m in own.values()}}
            if not clash:
                break
            own = {rel: m for rel, m in own.items() if m.path not in clash}
        self.own = own
        # PVIZ-235: no-module directory ids that collide with another id.
        base_ids: Dict[str, List[str]] = {}
        for d in dirs:
            base_ids.setdefault(self._id_for(d, own), []).append(d)
        self._none_collide: Set[str] = {
            d for ds in base_ids.values() if len(ds) > 1 for d in ds if self._kind(d, own) == _NONE
        }
        self.groups: Dict[str, _Module] = {m.path: m for m in own.values()}
        self._links: Dict[str, Tuple[str, ...]] = {}
        self._contexts: Dict[str, _ModuleContext] = {}

    # ------------------------------------------------------------- identity

    def nearest(self, rel_dir: str) -> Optional[str]:
        if rel_dir not in self._nearest:
            self._nearest[rel_dir] = nearest_go_mod_rel(self.root, rel_dir)
        return self._nearest[rel_dir]

    def _own_module(self, rel_dir: str, own: Mapping[str, _Module]) -> Optional[_Module]:
        m = self.nearest(rel_dir)
        return own.get(m) if m is not None else None

    def _kind(self, rel_dir: str, own: Mapping[str, _Module]) -> str:
        """How a directory's id is derived: its own module, the primary
        module above the scan root, no module, or the legacy derivation (the
        primary module inside the root -- identical to the rule -- a module
        demoted for a duplicate/colliding path, or no go.mod anywhere)."""
        if self._own_module(rel_dir, own) is not None:
            return _OWN
        if self.nearest(rel_dir) is not None or not self.primary_path:
            return _LEGACY
        if self.primary_above is not None:
            return _PRIMARY_ABOVE
        return _NONE

    def _id_for(self, rel_dir: str, own: Mapping[str, _Module]) -> str:
        kind = self._kind(rel_dir, own)
        if kind == _PRIMARY_ABOVE:
            parts = [p for p in (self.primary_path, self.primary_above, rel_dir) if p]
            return normalize_import_spec("/".join(parts))
        if kind == _NONE:
            if rel_dir in getattr(self, "_none_collide", ()):
                return "_/" + rel_dir if rel_dir else "_/."
            return normalize_import_spec(rel_dir) if rel_dir else "."
        mod = self._own_module(rel_dir, own)
        if mod is None:
            return self._legacy_id(rel_dir)
        sub = rel_dir[len(mod.rel_dir):].strip("/") if mod.rel_dir else rel_dir
        return normalize_import_spec(f"{mod.path}/{sub}" if sub else mod.path)

    def _group_for(self, rel_dir: str, own: Mapping[str, _Module]) -> str:
        mod = self._own_module(rel_dir, own)
        if mod is not None:
            return mod.path
        return "" if self._kind(rel_dir, own) == _NONE else self.primary_path

    def package_id(self, rel_dir: str) -> Optional[str]:
        """Package id of a directory by the nearest-go.mod rule; None -> the
        legacy (primary module inside the scan root) derivation applies,
        which yields the same ids."""
        if self._kind(rel_dir, self.own) == _LEGACY:
            return None
        return self._id_for(rel_dir, self.own)

    def module_identity(self, rel_dir: str) -> str:
        """Identity group of a directory: its own module path, else the
        primary module path ("" without one, or outside every module)."""
        return self._group_for(rel_dir, self.own)

    def outside_module(self, rel_dir: str) -> bool:
        """PVIZ-235: the directory lies in no module although the scan has
        one (no go.mod at or above it)."""
        return self._kind(rel_dir, self.own) == _NONE

    def go_mod_rel(self, rel_dir: str) -> str:
        """PVIZ-235: the directory's own nearest go.mod, scan-root-relative
        posix (`../go.mod` above the root), "" in no module."""
        near = self.nearest(rel_dir)
        if near is not None:
            return f"{near}/go.mod" if near else "go.mod"
        if self.primary_above is not None:
            return self.primary_go_mod_rel
        return ""

    # ------------------------------------------------------------- visibility

    def _module_dir_ctx(self, group: str) -> Optional[Tuple[_ModuleContext, Path]]:
        if group in self.groups:
            rel = self.groups[group].rel_dir
        elif group == self.primary_path and self.primary_rel is not None:
            rel = self.primary_rel
        else:
            return None
        key = resolve_dir_module_context(self.root, rel, self._contexts)
        ctx = self._contexts.get(key)
        return (ctx, self.root.joinpath(*[p for p in rel.split("/") if p])) if ctx is not None else None

    def linked_modules(self, group: str) -> Tuple[str, ...]:
        """Other identity groups whose packages `group` imports from their
        directory inside the scan root (go.work `use` / local `replace`)."""
        if group in self._links:
            return self._links[group]
        out: Set[str] = set()
        found = self._module_dir_ctx(group)
        if found is not None:
            ctx, _own_dir = found
            targets: List[Tuple[str, str]] = [(m.path, m.rel_dir) for m in self.groups.values()]
            if self.primary_path and self.primary_rel is not None:
                targets.append((self.primary_path, self.primary_rel))
            for path, rel in targets:
                if path == group:
                    continue
                tdir = self.root.joinpath(*[p for p in rel.split("/") if p]).resolve(strict=False)
                ws = ctx.workspace_modules.get(path)
                if ws is not None and Path(ws).resolve(strict=False) == tdir:
                    out.add(path)
                    continue
                for r in ctx.replaces.get(path, ()):
                    base = ctx.replace_base.get(r)
                    if not r.is_local or base is None:
                        continue
                    d = Path(r.new) if Path(r.new).is_absolute() else (base / r.new)
                    if d.resolve(strict=False) == tdir:
                        out.add(path)
        self._links[group] = tuple(sorted(out))
        return self._links[group]


def build_go_module_layout(root: Path, primary_go_mod: Optional[Path], primary_path: Optional[str],
                           go_files: Sequence[Path], legacy_id: Optional[Callable[[str], str]] = None) -> GoModuleLayout:
    root = Path(root).resolve()
    dirs: Set[str] = set()
    for p in go_files:
        rel = _posix_rel(Path(p).parent, root)
        if rel is not None:
            dirs.add(rel)
    return GoModuleLayout(root, primary_go_mod, primary_path, dirs, legacy_id)


def _go_facts(fe: Any) -> Mapping[str, Any]:
    facts = (getattr(fe, "language_facts", None) or {}).get("go") if not isinstance(fe, Mapping) else fe
    return facts if isinstance(facts, Mapping) else {}


class GoImportResolver:
    """Import resolution per importing file's module visibility (see the
    module docstring). Built once from the folder index files."""

    def __init__(self, files: Iterable[Any], module_path: Optional[str] = None) -> None:
        self.module_path = module_path
        self.ids_by_group: Dict[str, Set[str]] = {}
        for fe in files:
            pid = normalize_import_spec(str(getattr(fe, "id", "") or ""))
            if pid:
                group = str(_go_facts(fe).get(FACT_MODULE_IDENTITY) or "")
                self.ids_by_group.setdefault(group, set()).add(pid)
        self._owners = sorted((g for g in self.ids_by_group if g), key=lambda g: (-len(g), g))
        self._visible_cache: Dict[Tuple[str, Tuple[str, ...]], Set[str]] = {}

    def _visible(self, fe: Any) -> Tuple[str, Tuple[str, ...]]:
        facts = _go_facts(fe)
        own = str(facts.get(FACT_MODULE_IDENTITY) or "")
        linked = tuple(sorted(str(x) for x in (facts.get(FACT_LINKED_MODULES) or ()) if x))
        return own, linked

    def visible_ids(self, fe: Any) -> Set[str]:
        key = self._visible(fe)
        if key not in self._visible_cache:
            if len(self.ids_by_group) <= 1:
                ids: Set[str] = set().union(*self.ids_by_group.values()) if self.ids_by_group else set()
            else:
                ids = set(self.ids_by_group.get(key[0], set()))
                for g in key[1]:
                    ids |= self.ids_by_group.get(g, set())
            self._visible_cache[key] = ids
        return self._visible_cache[key]

    def resolve(self, fe: Any, spec: str) -> GoResolveResult:
        own, linked = self._visible(fe)
        # PVIZ-235: a file outside every module has no module path.
        own_mp = None if _go_facts(fe).get(FACT_OUTSIDE_MODULE) else (own or self.module_path)
        if len(self.ids_by_group) > 1:
            s = normalize_import_spec(spec or "")
            owner = next((g for g in self._owners if s == g or s.startswith(g + "/")), None)
            if owner is not None:
                if owner != own and owner not in linked:
                    return GoResolveResult(
                        kind=classify_go_import(s, module_path=own_mp), spec=spec, resolved=None, tried=(s,),
                    )
                return resolve_go_import(
                    spec, module_path=own_mp, internal_pkg_ids=self.ids_by_group[owner], allow_prefix_collapse=True,
                )
        return resolve_go_import(
            spec, module_path=own_mp, internal_pkg_ids=self.visible_ids(fe), allow_prefix_collapse=True,
        )
