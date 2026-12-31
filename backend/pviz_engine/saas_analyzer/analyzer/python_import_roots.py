# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/python_import_roots.py
"""
Canonical Python import-root resolution contract (PVIZ-085, PASS-27).

One resolver shared by every Python import consumer (folder index / file
graph, function-level call graph, dead-code import crediting) so that a
dotted import string means the same repository file everywhere.

Inputs are purely structural: the set of indexed repository-relative
``.py`` file ids plus the canonical import roots already known to the
analyzer (scan root + folder-index id roots such as ``backend``/``src``).
No filesystem probing, no ``sys.path`` mutation, no basename matching.

Resolution order for an absolute dotted target ``a.b.c`` imported by
consumer file F (see PYTHON_IMPORT_ROOT_CONTRACT.md):

  1. Canonical tier -- every canonical root R (scan root ``""`` and the
     folder-index id roots). Longest-prefix "ascend" lookup, exactly as the
     pre-PASS-27 folder index did: probe ``R/a/b/c.py`` / ``R/a/b/c/__init__.py``,
     then ``a/b``, then ``a``. The first depth with a hit wins; more than one
     distinct file at that depth (across canonical roots) is AMBIGUOUS.
  2. Ancestor-import-root tier -- only when the top-level segment ``a`` is not
     a standard-library module. Candidate roots are the directories that
     contain F (F's own directory up to, but excluding, the scan root and the
     canonical roots, which tier 1 already covered). A root qualifies only if
     ``a`` is structurally present there as a regular package
     (``R/a/__init__.py``) or a module file (``R/a.py``); a PEP-420 namespace
     directory qualifies only through a real module file inside it (depth >= 2). This
     is the Python ``sys.path`` model of a script/test directory or an
     inserted package-parent directory (e.g. ``backend/saas_analyzer`` for
     ``from analyzer_store.x import y``), scoped to the importing file's own
     ancestry -- never repository-wide.
     More than one qualifying ancestor root yielding distinct files is
     AMBIGUOUS.
  3. Inserted-path-root tier (PVIZ-089, PASS-71) -- only for a consumer F
     that itself mutates ``sys.path`` at module scope with a statically
     evaluable, ``__file__``-relative directory (``collect_sys_path_roots``).
     Same structural-presence rule as tier 2, scoped to F alone.
  4. If more than one tier produces a file and they differ: AMBIGUOUS.

AMBIGUOUS and unmatched targets are reported as not-internal; callers keep
their existing external/unresolved handling. Nothing is guessed.

A tier 2 or tier 3 hit on a plain module file ``a.py`` (not a package) is
then checked against what Python itself requires of that file, when the
resolver can read the sources (``for_scan_root``). Those tiers rest on an
assumption (the importing file's directory is on ``sys.path``), so they give
way to what the code says; a canonical-root hit is not judged, and an import
of a name the module no longer binds stays an import of that module:

  * ``a.b.c`` cannot land on ``a.py``: a module has no submodules.
  * ``a.b`` lands on ``a.py`` only if ``a.py`` binds ``b`` at module level.
  * ``a`` itself, when the importing file takes it only through
    ``from a import x, y``, lands on ``a.py`` only if ``a.py`` binds at least
    one of those names.

A hit that fails the check is some other ``a`` (a package another directory
puts on ``sys.path`` at run time) and is reported as not-internal. The check
is skipped when the bindings of ``a.py`` cannot be known (a star import, a
module ``__getattr__``, ``globals()``/``exec``) and for an import inside a
``try`` that catches the import error (``except ImportError``,
``ModuleNotFoundError`` or a bare ``except``): an import that is allowed to
fail says nothing. A ``try`` that catches something else (``except Exception
as e: raise ConfigError(..)`` around a whole block) does not make the import
optional.

Relative imports (``from .x import y``) are resolved physically from F's
directory; a relative import that climbs above the scan root is unresolved.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import ast
import hashlib
import posixpath
import sys
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

STATUS_INTERNAL = "internal"
STATUS_AMBIGUOUS = "ambiguous"
STATUS_EXTERNAL = "external"

TIER_CANONICAL = "canonical_root"
TIER_ANCESTOR = "ancestor_import_root"
TIER_RELATIVE = "relative"
TIER_SYS_PATH = "sys_path_root"

# Directory names the folder index has always treated as candidate id roots
# (monorepo/src layouts). Single source for both the folder index and the
# call graph so their module namespaces agree.
CANONICAL_ROOT_CANDIDATES: Tuple[str, ...] = ("backend", "src", "server", "app", "services", "python")

try:
    _STDLIB: FrozenSet[str] = frozenset(sys.stdlib_module_names) | {"__future__", "__main__"}
except AttributeError:  # pragma: no cover - Python < 3.10
    _STDLIB = frozenset({"__future__", "__main__", "os", "sys", "typing", "json", "re", "ast", "pathlib"})


def is_stdlib_top(name: str) -> bool:
    return name in _STDLIB


@dataclass(frozen=True)
class ImportResolution:
    status: str
    file_id: Optional[str] = None
    tier: Optional[str] = None
    root: Optional[str] = None
    candidates: Tuple[str, ...] = ()

    @property
    def internal(self) -> bool:
        return self.status == STATUS_INTERNAL


_EXTERNAL = ImportResolution(STATUS_EXTERNAL)


def canonical_import_roots(scan_root: Path) -> List[str]:
    """Repo-relative canonical roots: existing top-level candidate id-root
    directories that contain Python files, plus the scan root (``""``).
    Ordered longest-first, then lexicographically (the folder index's id-root
    choice order)."""
    root = Path(scan_root)
    found: List[str] = []
    for name in CANONICAL_ROOT_CANDIDATES:
        p = root / name
        try:
            if p.is_dir() and next(p.rglob("*.py"), None) is not None:
                found.append(name)
        except Exception as _exc:
            swallowed("analyzer/python_import_roots:canonical_import_roots", _exc)
            continue
    found.append("")
    found.sort(key=lambda r: (-(len(r.split("/")) if r else 0), r))
    return found


def _join(root: str, rel: str) -> str:
    return f"{root}/{rel}" if root else rel


def _parent_dir(file_id: str) -> str:
    return file_id.rsplit("/", 1)[0] if "/" in file_id else ""


class PythonImportResolver:
    """Indexed (set-lookup) resolver. Each probe is O(1); a target costs
    O(segments x roots-in-consumer-ancestry). Results are cached per
    (target, consumer directory)."""

    def __init__(
        self,
        file_ids: Iterable[str],
        canonical_roots: Sequence[str] = ("",),
        path_roots: Optional[Mapping[str, Sequence[str]]] = None,
    ) -> None:
        files: Set[str] = set()
        dirs: Set[str] = {""}
        for fid in file_ids:
            if not isinstance(fid, str) or not fid.endswith(".py"):
                continue
            f = fid.replace("\\", "/")
            if f.startswith("./"):
                f = f[2:]
            files.add(f)
            d = _parent_dir(f)
            while d and d not in dirs:
                dirs.add(d)
                d = _parent_dir(d)
        self._files: FrozenSet[str] = frozenset(files)
        self._dirs: FrozenSet[str] = frozenset(dirs)
        canon: List[str] = []
        for r in list(canonical_roots) + [""]:
            r = (r or "").strip("/")
            if r not in canon and (r == "" or r in self._dirs):
                canon.append(r)
        self._canonical: Tuple[str, ...] = tuple(canon)
        self._canonical_set: FrozenSet[str] = frozenset(canon)
        self._cache: Dict[Tuple[str, str, bool], Tuple[ImportResolution, ...]] = {}
        # Source root for the plain-module check (None: structural resolution only).
        self._source_root: Optional[Path] = None
        self._bound: Dict[str, Optional[FrozenSet[str]]] = {}
        self._taken: Dict[str, Optional[Dict[str, Optional[FrozenSet[str]]]]] = {}
        # PVIZ-089: consumer file -> directories its own module-scope
        # `sys.path` mutation proves importable (`collect_sys_path_roots`).
        # Only directories the index knows are kept.
        self._path_roots: Dict[str, Tuple[str, ...]] = {}
        for fid, roots in (path_roots or {}).items():
            kept = tuple(dict.fromkeys(r.strip("/") for r in roots if r.strip("/") in self._dirs))
            if kept:
                self._path_roots[fid.replace("\\", "/")] = kept

    @classmethod
    def for_scan_root(
        cls, file_ids: Iterable[str], scan_root: Path, canonical_roots: Optional[Sequence[str]] = None,
    ) -> "PythonImportResolver":
        """The canonical resolver for `scan_root`: canonical roots plus every
        indexed file's own proven `sys.path` roots (PVIZ-089)."""
        ids = sorted({f for f in file_ids if isinstance(f, str) and f.endswith(".py")})
        roots = canonical_import_roots(scan_root) if canonical_roots is None else canonical_roots
        self = cls(ids, roots, path_roots=sys_path_roots_for_files(scan_root, ids))
        self._source_root = Path(scan_root)
        return self

    @property
    def canonical_roots(self) -> Tuple[str, ...]:
        return self._canonical

    # -- what a plain module can satisfy ------------------------------------

    def _read(self, file_id: str) -> Optional[str]:
        if self._source_root is None:
            return None
        try:
            return (self._source_root / file_id).read_text(encoding="utf-8", errors="replace")
        except OSError as _exc:
            swallowed("analyzer/python_import_roots:_read", _exc)
            return None

    def _bound_names(self, file_id: str) -> Optional[FrozenSet[str]]:
        if file_id not in self._bound:
            text = self._read(file_id)
            self._bound[file_id] = None if text is None else _cached_module_bindings(text)
        return self._bound[file_id]

    def _names_taken(self, consumer: str, dotted: str) -> Optional[FrozenSet[str]]:
        """The names `consumer` takes from module `dotted` when every import of it
        is an unguarded ``from dotted import a, b``; None when that is not known."""
        if consumer not in self._taken:
            text = self._read(consumer)
            self._taken[consumer] = None if text is None else _cached_from_imports(text)
        taken = self._taken[consumer]
        return None if taken is None else taken.get(dotted)

    def _takes_whole(self, consumer: str, dotted: str) -> bool:
        """True when `consumer` imports `dotted` in a way that says nothing about
        its bindings (whole, starred, or inside a ``try``)."""
        self._names_taken(consumer, dotted)
        taken = self._taken.get(consumer)
        return taken is None or (dotted in taken and taken[dotted] is None)

    def _satisfiable(self, res: ImportResolution, parts: Sequence[str], consumer: str) -> bool:
        """False when `res` lands on a plain module file that provably cannot be
        what the import statement names (see the module docstring)."""
        f = res.file_id
        if self._source_root is None or not res.internal or not f or f.endswith("/__init__.py") \
                or f == "__init__.py" or res.tier not in (TIER_ANCESTOR, TIER_SYS_PATH):
            return True
        stem = f[:-3]
        base = (res.root + "/") if res.root else ""
        if not stem.startswith(base):
            return True
        depth = len(stem[len(base):].split("/"))
        rest = list(parts[depth:])
        if len(rest) >= 2:
            return False
        bound = self._bound_names(f)
        if bound is None:
            return True
        module = ".".join(parts[:depth])
        taken = self._names_taken(consumer, module)
        if len(rest) == 1:
            # `from a import b` reaches here as `a.b`. An import of `a` that may fail, or
            # `import a` beside it, still loads a.py whatever it binds.
            return rest[0] in bound or (taken is None and self._takes_whole(consumer, module))
        if not taken:
            return True
        return any(n in bound for n in taken)

    # -- probes -------------------------------------------------------------

    def _file_for(self, root: str, parts: Sequence[str]) -> Optional[str]:
        rel = "/".join(parts)
        mod = _join(root, rel + ".py")
        if mod in self._files:
            return mod
        pkg = _join(root, rel + "/__init__.py")
        if pkg in self._files:
            return pkg
        return None

    def _ascend(self, root: str, parts: Sequence[str], *, allow_ascend: bool, min_depth: int = 1) -> Optional[str]:
        depth = len(parts)
        lowest = depth if not allow_ascend else max(1, min_depth)
        while depth >= lowest:
            hit = self._file_for(root, parts[:depth])
            if hit is not None:
                return hit
            depth -= 1
        return None

    def _canonical_lookup(self, parts: Sequence[str], allow_ascend: bool,
                          consumer_dir: Optional[str] = None) -> ImportResolution:
        depth = len(parts)
        lowest = depth if not allow_ascend else 1
        while depth >= lowest:
            hits = {}
            for r in self._canonical:
                f = self._file_for(r, parts[:depth])
                if f is not None:
                    hits.setdefault(f, r)
            if len(hits) == 1:
                (f, r), = hits.items()
                return ImportResolution(STATUS_INTERNAL, f, TIER_CANONICAL, r, (f,))
            if len(hits) > 1:
                # Fork patch 0118: the name exists under several canonical roots (backend/utils.py and
                # services/utils.py for `import utils`). The importer's own root decides, as it does at
                # run time (a module started inside backend/ has backend/ on sys.path): the hit under the
                # deepest canonical root that contains the importing file. No such root, or two equally
                # deep ones: ambiguous, as before.
                if consumer_dir is not None:
                    own = sorted(((len(r), f, r) for f, r in hits.items()
                                  if not r or consumer_dir == r or consumer_dir.startswith(r + "/")), reverse=True)
                    if own and (len(own) == 1 or own[0][0] > own[1][0]):
                        _depth, f, r = own[0]
                        return ImportResolution(STATUS_INTERNAL, f, TIER_CANONICAL, r, (f,))
                return ImportResolution(STATUS_AMBIGUOUS, None, TIER_CANONICAL, None, tuple(sorted(hits)))
            depth -= 1
        return _EXTERNAL

    def _ancestor_roots(self, consumer_dir: str) -> List[str]:
        out: List[str] = []
        d = consumer_dir
        while d:
            if d not in self._canonical_set:
                out.append(d)
            d = _parent_dir(d)
        return out

    def _ancestor_lookup(
        self, parts: Sequence[str], consumer_dir: str, allow_ascend: bool,
        roots: Optional[Sequence[str]] = None, tier: str = TIER_ANCESTOR,
    ) -> ImportResolution:
        top = parts[0]
        hits: Dict[str, str] = {}
        for r in (self._ancestor_roots(consumer_dir) if roots is None else roots):
            regular = (_join(r, top + "/__init__.py") in self._files) or (_join(r, top + ".py") in self._files)
            if regular:
                f = self._ascend(r, parts, allow_ascend=allow_ascend)
            elif _join(r, top) in self._dirs and len(parts) > 1:
                # PEP-420 namespace top (directory without __init__.py): it
                # owns no file itself, so only a real module file *inside* it
                # (depth >= 2) counts -- `from core.x import y` lands on
                # core/x.py, while `from alembic import context` (no
                # alembic/context.py) stays external.
                f = self._ascend(r, parts, allow_ascend=allow_ascend, min_depth=2)
            else:
                continue
            if f is not None:
                hits.setdefault(f, r)
        if len(hits) == 1:
            (f, r), = hits.items()
            return ImportResolution(STATUS_INTERNAL, f, tier, r, (f,))
        if len(hits) > 1:
            return ImportResolution(STATUS_AMBIGUOUS, None, tier, None, tuple(sorted(hits)))
        return _EXTERNAL

    # -- public API -----------------------------------------------------------

    def resolve(self, dotted: str, consumer_file: str, *, allow_ascend: bool = True) -> ImportResolution:
        """Resolve an absolute dotted module target imported by `consumer_file`
        (repo-relative). `allow_ascend` mirrors the folder index's
        longest-existing-prefix behaviour (``from a.b import name`` lands on
        ``a/b.py``); pass False for exact module identity (call-graph import
        bindings)."""
        t = (dotted or "").strip().strip(".")
        if not t:
            return _EXTERNAL
        consumer = (consumer_file or "").replace("\\", "/")
        consumer_dir = _parent_dir(consumer)
        inserted = self._path_roots.get(consumer)
        # A consumer with its own path roots is cached per file, every other
        # consumer per directory (its result depends only on its ancestry).
        key = (t, consumer if inserted else consumer_dir, allow_ascend)
        parts = [p for p in t.split(".") if p]
        tiers = self._cache.get(key)
        if tiers is None:
            built = [self._canonical_lookup(parts, allow_ascend, consumer_dir)]
            if not is_stdlib_top(parts[0]):
                built.append(self._ancestor_lookup(parts, consumer_dir, allow_ascend))
                if inserted:
                    built.append(self._ancestor_lookup(parts, consumer_dir, allow_ascend,
                                                       roots=inserted, tier=TIER_SYS_PATH))
            tiers = self._cache[key] = tuple(built)
        # The structural tiers depend on the importing directory only; whether a plain module
        # can satisfy the import depends on the importing file, so it is decided per call.
        found = [r for r in tiers if r.status != STATUS_EXTERNAL and self._satisfiable(r, parts, consumer)]
        if not found:
            return _EXTERNAL
        if all(r.status == STATUS_INTERNAL for r in found) and len({r.file_id for r in found}) == 1:
            return found[0]
        if len(found) == 1:
            return found[0]
        cands = tuple(sorted({c for r in found for c in r.candidates}))
        return ImportResolution(STATUS_AMBIGUOUS, None, None, None, cands)

    def resolve_relative(
        self, level: int, module: Optional[str], consumer_file: str, *, allow_ascend: bool = True,
    ) -> ImportResolution:
        """Physically resolve ``from <level dots><module> import ...``. A climb
        above the scan root is unresolved (never clamped)."""
        if level <= 0:
            return self.resolve(module or "", consumer_file, allow_ascend=allow_ascend)
        base = _parent_dir((consumer_file or "").replace("\\", "/"))
        for _ in range(level - 1):
            if not base:
                return _EXTERNAL
            base = _parent_dir(base)
        parts = [p for p in (module or "").split(".") if p]
        if not parts:
            f = _join(base, "__init__.py")
            return ImportResolution(STATUS_INTERNAL, f, TIER_RELATIVE, base, (f,)) if f in self._files else _EXTERNAL
        f = self._ascend(base, parts, allow_ascend=allow_ascend)
        if f is None and allow_ascend:
            pkg = _join(base, "__init__.py")
            f = pkg if pkg in self._files else None
        if f is None:
            return _EXTERNAL
        return ImportResolution(STATUS_INTERNAL, f, TIER_RELATIVE, base, (f,))


# ---------------------------------------------------------------------------
# What a plain module binds, and what a file takes from a module
# ---------------------------------------------------------------------------

_UNKNOWABLE_BINDINGS = ("globals(", "exec(", "__getattr__", "sys.modules", "vars(", "setattr(")
_FACTS_CACHE_MAX = 8192
_BINDINGS_CACHE: "OrderedDict[bytes, Optional[FrozenSet[str]]]" = OrderedDict()
_FROM_CACHE: "OrderedDict[bytes, Optional[Dict[str, Optional[FrozenSet[str]]]]]" = OrderedDict()


def _target_names(node: ast.AST, out: Set[str]) -> None:
    if isinstance(node, ast.Name):
        out.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for e in node.elts:
            _target_names(e, out)
    elif isinstance(node, ast.Starred):
        _target_names(node.value, out)


def module_bindings(tree: ast.Module) -> Optional[FrozenSet[str]]:
    """Names bound at module level (also under `if`/`try`/`for`/`with`, and by a
    `global` statement in a function). None when a star import makes them unknown."""
    out: Set[str] = set()
    stack: List[ast.AST] = list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(node.name)
            for sub in ast.walk(node):
                if isinstance(sub, ast.Global):
                    out.update(sub.names)
            continue
        if isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name == "*":
                    return None
                out.add(a.asname or a.name)
            continue
        if isinstance(node, ast.Import):
            for a in node.names:
                out.add(a.asname or a.name.split(".")[0])
            continue
        for sub in ast.walk(node):
            if isinstance(sub, (ast.Assign, ast.Delete)):
                for t in sub.targets:
                    _target_names(t, out)
            elif isinstance(sub, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr, ast.For, ast.AsyncFor)):
                _target_names(sub.target, out)
            elif isinstance(sub, ast.withitem) and sub.optional_vars is not None:
                _target_names(sub.optional_vars, out)
            elif isinstance(sub, ast.ExceptHandler) and sub.name:
                out.add(sub.name)
        for field in ("body", "orelse", "finalbody", "handlers", "cases"):
            for child in getattr(node, field, None) or ():
                if isinstance(child, ast.AST):
                    stack.append(child)
    return frozenset(out)


_IMPORT_ERRORS = frozenset({"ImportError", "ModuleNotFoundError"})


def _catches_import_error(node: ast.AST) -> bool:
    if not (isinstance(node, ast.Try) or type(node).__name__ == "TryStar"):
        return False
    for handler in getattr(node, "handlers", ()):
        if handler.type is None:
            return True
        caught = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
        for c in caught:
            name = c.id if isinstance(c, ast.Name) else (c.attr if isinstance(c, ast.Attribute) else None)
            if name in _IMPORT_ERRORS:
                return True
    return False


def from_imports(tree: ast.Module) -> Dict[str, Optional[FrozenSet[str]]]:
    """module -> the names the file takes from it with ``from module import a, b``.
    None for a module the file also imports whole (``import module``), with a star,
    or inside a ``try`` that catches the import error (an import that may fail
    proves nothing about the module)."""
    names: Dict[str, Set[str]] = {}
    unknown: Set[str] = set()

    def visit(node: ast.AST, guarded: bool) -> None:
        if isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                if guarded or any(a.name == "*" for a in node.names):
                    unknown.add(node.module)
                else:
                    names.setdefault(node.module, set()).update(a.name for a in node.names)
            return
        if isinstance(node, ast.Import):
            for a in node.names:
                unknown.add(a.name)
            return
        inner = guarded or _catches_import_error(node)
        for child in ast.iter_child_nodes(node):
            visit(child, inner)

    visit(tree, False)
    out: Dict[str, Optional[FrozenSet[str]]] = {m: frozenset(v) for m, v in names.items()}
    out.update((m, None) for m in unknown)
    return out


def _cached_fact(cache: "OrderedDict", text: str, compute):
    key = hashlib.sha1(text.encode("utf-8", "surrogatepass")).digest()
    if key in cache:
        cache.move_to_end(key)
        return cache[key]
    try:
        value = compute(ast.parse(text))
    except (SyntaxError, ValueError, RecursionError) as _exc:
        swallowed("analyzer/python_import_roots:_cached_fact", _exc)
        value = None
    cache[key] = value
    if len(cache) > _FACTS_CACHE_MAX:
        cache.popitem(last=False)
    return value


def _cached_module_bindings(text: str) -> Optional[FrozenSet[str]]:
    if any(marker in text for marker in _UNKNOWABLE_BINDINGS):
        return None
    return _cached_fact(_BINDINGS_CACHE, text, module_bindings)


def _cached_from_imports(text: str) -> Optional[Dict[str, Optional[FrozenSet[str]]]]:
    if "import" not in text:
        return {}
    return _cached_fact(_FROM_CACHE, text, from_imports)


# ---------------------------------------------------------------------------
# PVIZ-089 (PASS-71): file-relative `sys.path` roots
# ---------------------------------------------------------------------------
#
# A consumer F that runs `sys.path.insert(i, X)` / `sys.path.append(X)` at
# module scope makes the directory X importable for F's own later imports.
# Only an X that is statically evaluable from F's repository path counts:
# `__file__`, `Path(__file__)`, `.parent`, `.parents[<int>]`, `/ "<literal>"`,
# `.joinpath("<literal>", ...)`, `.resolve()`/`.absolute()`,
# `os.path.dirname/abspath/realpath/normpath/join(..., "<literal>")`,
# `str()`/`os.fspath()`, and module-scope names assigned exactly once from
# such an expression. Everything else (absolute or CWD-relative literals,
# environment, function results, loops, or behind any condition other than
# `if X not in sys.path`) is not evidence.
#
# A mutation in the body of a function or method counts under the same rules
# (a loader: `def load(): sys.path.insert(0, str(ENGINE_DIR)); from engine
# import run`), with X evaluated from the module-scope names only: the file
# arranges for X to be importable before it imports from it, whichever of
# its functions runs first. Function-local names are not evaluated.
# A non-`str` entry is ignored by the import system, so the inserted value
# must be a `str` (`str(Path(...))`, `os.path.*`, `__file__`-derived).

_PATH_CTORS = frozenset({"Path", "PurePath", "PosixPath", "PurePosixPath"})
_OS_PATH_FNS = frozenset({"dirname", "abspath", "realpath", "normpath", "join"})
_STR, _PATHOBJ = "str", "path"


def _norm(rel: str) -> str:
    return posixpath.normpath(rel or ".")


def _module_stmts_for_sys_path(tree: ast.Module) -> List[ast.stmt]:
    """Module-scope statements that execute unconditionally (try/with bodies
    included) plus bodies of `if <x> not in sys.path:` guards."""
    out: List[ast.stmt] = []
    stack: List[ast.stmt] = list(reversed(tree.body))
    while stack:
        stmt = stack.pop()
        out.append(stmt)
        children: List[ast.stmt] = []
        if isinstance(stmt, (ast.With, ast.AsyncWith)):
            children = list(stmt.body)
        elif isinstance(stmt, ast.Try) or (hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar)):
            children = list(stmt.body) + list(stmt.orelse) + list(stmt.finalbody)
        elif isinstance(stmt, ast.If) and _is_not_in_sys_path_test(stmt.test):
            children = list(stmt.body)
        stack.extend(reversed(children))
    return out


def _is_not_in_sys_path_test(test: ast.AST) -> bool:
    return (
        isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.NotIn)
        and isinstance(test.comparators[0], ast.Attribute) and test.comparators[0].attr == "path"
        and isinstance(test.comparators[0].value, ast.Name)
    )


class _SysPathEvaluator:
    def __init__(self, tree: ast.Module, file_id: str) -> None:
        self.file_id = file_id.replace("\\", "/")
        self.counts: Dict[str, int] = {}
        self.sys_names: Set[str] = set()
        self.os_names: Set[str] = set()
        self.os_path_names: Set[str] = set()
        self.os_path_fns: Dict[str, str] = {}
        self.pathlib_names: Set[str] = set()
        self.path_ctors: Set[str] = set()
        self.consts: Dict[str, Tuple[str, str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self._count(node.name)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    self._count(a.asname or a.name.split(".", 1)[0])
            elif isinstance(node, ast.ImportFrom):
                for a in node.names:
                    self._count(a.asname or a.name)
            elif isinstance(node, (ast.Name,)) and isinstance(node.ctx, (ast.Store, ast.Del)):
                self._count(node.id)
            elif isinstance(node, ast.arg):
                self._count(node.arg)
        for stmt in tree.body:
            self._bind_imports(stmt)

    def _count(self, name: str) -> None:
        self.counts[name] = self.counts.get(name, 0) + 1

    def _bind_imports(self, stmt: ast.stmt) -> None:
        if isinstance(stmt, ast.Import):
            for a in stmt.names:
                if a.name == "sys":
                    self.sys_names.add(a.asname or "sys")
                elif a.name == "os" or (a.name == "os.path" and not a.asname):
                    self.os_names.add(a.asname or "os")
                elif a.name == "os.path":
                    self.os_path_names.add(a.asname)
                elif a.name == "pathlib":
                    self.pathlib_names.add(a.asname or "pathlib")
        elif isinstance(stmt, ast.ImportFrom) and not stmt.level:
            for a in stmt.names:
                local = a.asname or a.name
                if stmt.module == "pathlib" and a.name in _PATH_CTORS:
                    self.path_ctors.add(local)
                elif stmt.module == "os" and a.name == "path":
                    self.os_path_names.add(local)
                elif stmt.module == "os.path" and a.name in _OS_PATH_FNS:
                    self.os_path_fns[local] = a.name

    def _unique(self, name: str) -> bool:
        # Bound exactly once anywhere in the file: no rebinding can change it.
        return self.counts.get(name, 0) == 1

    def _os_path_fn(self, func: ast.AST) -> Optional[str]:
        if isinstance(func, ast.Name) and func.id in self.os_path_fns and self._unique(func.id):
            return self.os_path_fns[func.id]
        if not isinstance(func, ast.Attribute) or func.attr not in _OS_PATH_FNS:
            return None
        v = func.value
        if isinstance(v, ast.Name) and v.id in self.os_path_names and self._unique(v.id):
            return func.attr
        if (isinstance(v, ast.Attribute) and v.attr == "path" and isinstance(v.value, ast.Name)
                and v.value.id in self.os_names and self._unique(v.value.id)):
            return func.attr
        return None

    def _is_path_ctor(self, func: ast.AST) -> bool:
        if isinstance(func, ast.Name):
            return func.id in self.path_ctors and self._unique(func.id)
        return (isinstance(func, ast.Attribute) and func.attr in _PATH_CTORS and isinstance(func.value, ast.Name)
                and func.value.id in self.pathlib_names and self._unique(func.value.id))

    @staticmethod
    def _literal(node: ast.AST) -> Optional[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value \
                and not node.value.startswith(("/", "\\")) and ":" not in node.value:
            return node.value.replace("\\", "/")
        return None

    def _join(self, base: ast.AST, segs: Sequence[ast.AST], kind: str) -> Optional[Tuple[str, str]]:
        b = self.eval(base)
        if b is None:
            return None
        lits = [self._literal(s) for s in segs]
        if any(x is None for x in lits):
            return None
        return kind, _norm(posixpath.join(b[1], *lits))  # type: ignore[arg-type]

    def eval(self, node: ast.AST) -> Optional[Tuple[str, str]]:
        """(kind, normalized scan-root-relative path) or None."""
        if isinstance(node, ast.Name):
            if node.id == "__file__":
                return (_STR, _norm(self.file_id)) if "__file__" not in self.counts else None
            return self.consts.get(node.id)
        if isinstance(node, ast.Attribute):
            if node.attr == "parent":
                v = self.eval(node.value)
                return (_PATHOBJ, _norm(posixpath.join(v[1], ".."))) if v and v[0] == _PATHOBJ else None
            return None
        if isinstance(node, ast.Subscript):
            v = node.value
            idx = node.slice
            if (isinstance(v, ast.Attribute) and v.attr == "parents" and isinstance(idx, ast.Constant)
                    and type(idx.value) is int and 0 <= idx.value < 32):
                base = self.eval(v.value)
                if base and base[0] == _PATHOBJ:
                    return _PATHOBJ, _norm(posixpath.join(base[1], *([".."] * (idx.value + 1))))
            return None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            left = self.eval(node.left)
            if left and left[0] == _PATHOBJ:
                return self._join(node.left, [node.right], _PATHOBJ)
            return None
        if not isinstance(node, ast.Call) or node.keywords:
            return None
        func, args = node.func, node.args
        if any(isinstance(a, ast.Starred) for a in args):
            return None
        if self._is_path_ctor(func) and args:
            v = self.eval(args[0])
            return self._join(args[0], args[1:], _PATHOBJ) if v else None
        fn = self._os_path_fn(func)
        if fn is not None and args:
            if fn == "join":
                return self._join(args[0], args[1:], _STR)
            if len(args) != 1:
                return None
            v = self.eval(args[0])
            if v is None:
                return None
            return (_STR, _norm(posixpath.join(v[1], ".."))) if fn == "dirname" else (_STR, v[1])
        if isinstance(func, ast.Name) and func.id == "str" and "str" not in self.counts and len(args) == 1:
            v = self.eval(args[0])
            return (_STR, v[1]) if v else None
        if (isinstance(func, ast.Attribute) and func.attr == "fspath" and isinstance(func.value, ast.Name)
                and func.value.id in self.os_names and self._unique(func.value.id) and len(args) == 1):
            v = self.eval(args[0])
            return (_STR, v[1]) if v else None
        if isinstance(func, ast.Attribute) and func.attr in ("resolve", "absolute") and not args:
            v = self.eval(func.value)
            return v if v and v[0] == _PATHOBJ else None
        if isinstance(func, ast.Attribute) and func.attr == "joinpath":
            v = self.eval(func.value)
            return self._join(func.value, args, _PATHOBJ) if v and v[0] == _PATHOBJ else None
        return None

    def sys_path_target(self, call: ast.AST) -> Optional[ast.AST]:
        if not isinstance(call, ast.Call) or call.keywords or not isinstance(call.func, ast.Attribute):
            return None
        holder = call.func.value
        if not (isinstance(holder, ast.Attribute) and holder.attr == "path" and isinstance(holder.value, ast.Name)
                and holder.value.id in self.sys_names and self._unique(holder.value.id)):
            return None
        if call.func.attr == "insert" and len(call.args) == 2:
            return call.args[1]
        if call.func.attr == "append" and len(call.args) == 1:
            return call.args[0]
        return None


def collect_sys_path_roots(tree: ast.Module, file_id: str) -> List[str]:
    """Scan-root-relative directories (``""`` = scan root) that `file_id`'s
    own `sys.path.insert/append` (module scope, or a function body with a
    module-scope directory) provably adds (PVIZ-089).
    A path that leaves the scan root is dropped."""
    ev = _SysPathEvaluator(tree, file_id)
    if not ev.sys_names:
        return []
    roots: List[str] = []
    for stmt in _module_stmts_for_sys_path(tree):
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            if (len(targets) == 1 and isinstance(targets[0], ast.Name) and stmt.value is not None
                    and ev._unique(targets[0].id)):
                v = ev.eval(stmt.value)
                if v is not None:
                    ev.consts[targets[0].id] = v
        elif isinstance(stmt, ast.Expr):
            arg = ev.sys_path_target(stmt.value)
            v = ev.eval(arg) if arg is not None else None
            if v is None or v[0] != _STR:
                continue
            rel = v[1]
            if rel == ".":
                rel = ""
            if rel == ".." or rel.startswith("../"):
                continue
            if rel not in roots:
                roots.append(rel)
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for stmt in _module_stmts_for_sys_path(ast.Module(body=list(fn.body), type_ignores=[])):
            if not isinstance(stmt, ast.Expr):
                continue
            arg = ev.sys_path_target(stmt.value)
            v = ev.eval(arg) if arg is not None else None
            if v is None or v[0] != _STR:
                continue
            rel = "" if v[1] == "." else v[1]
            if rel == ".." or rel.startswith("../"):
                continue
            if rel not in roots:
                roots.append(rel)
    return roots


# PVIZ-226 (PASS-84): `for_scan_root` runs once per resolver construction
# (folder index, nodefacts, call graph, edge pass) over the same files. The
# roots depend only on (file id, source text), so they are memoized by that
# key -- bounded LRU, per process -- instead of re-parsing every candidate.
_SYS_PATH_CACHE_MAX = 8192
_SYS_PATH_CACHE: "OrderedDict[Tuple[str, bytes], Tuple[str, ...]]" = OrderedDict()


def _cached_sys_path_roots(fid: str, text: str) -> Tuple[str, ...]:
    key = (fid, hashlib.sha1(text.encode("utf-8", "surrogatepass")).digest())
    hit = _SYS_PATH_CACHE.get(key)
    if hit is not None:
        _SYS_PATH_CACHE.move_to_end(key)
        return hit
    try:
        roots: Tuple[str, ...] = tuple(collect_sys_path_roots(ast.parse(text), fid))
    except (SyntaxError, ValueError) as _exc:
        swallowed("analyzer/python_import_roots:_cached_sys_path_roots", _exc)
        roots = ()
    _SYS_PATH_CACHE[key] = roots
    if len(_SYS_PATH_CACHE) > _SYS_PATH_CACHE_MAX:
        _SYS_PATH_CACHE.popitem(last=False)
    return roots


def sys_path_roots_for_files(scan_root: Path, file_ids: Iterable[str]) -> Dict[str, List[str]]:
    """`collect_sys_path_roots` for every indexed file whose source mentions
    `sys` and `path` (a text pre-filter; only those files are parsed, and
    each distinct (file id, text) only once per process)."""
    root = Path(scan_root)
    out: Dict[str, List[str]] = {}
    for fid in file_ids:
        if not isinstance(fid, str) or not fid.endswith(".py"):
            continue
        try:
            text = (root / fid).read_text(encoding="utf-8", errors="replace")
        except OSError as _exc:
            swallowed("analyzer/python_import_roots:sys_path_roots_for_files", _exc)
            continue
        if "sys" not in text or ".path" not in text or ("insert" not in text and "append" not in text):
            continue
        roots = _cached_sys_path_roots(fid, text)
        if roots:
            out[fid] = list(roots)
    return out
