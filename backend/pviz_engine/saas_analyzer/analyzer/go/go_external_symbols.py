# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/go/go_external_symbols.py
"""
Go external-symbol provider (PVIZ-079, PASS-63).

Answers "what is method M of type T declared in import path P" for packages
OUTSIDE the scanned tree, from local, offline sources only, so a call on a
receiver whose static type is an imported non-repository type
(`fset *token.FileSet; fset.Position(p)`) is classified with an exact
external identity instead of being left UNRESOLVED.

Sources (backends), in precedence order
---------------------------------------
Repository packages always win: the call resolver consults the provider only
for a qualifier that the repository's own import resolution did NOT bind to
an internal package (go_call_graph `qmap` is checked first).

Every lookup runs in the MODULE CONTEXT of the importing file (PVIZ-201,
PASS-72): the nearest go.mod at or above the file inside the scan root (the
analysis' selected go.mod otherwise), or -- when a go.work at or above that
module inside the scan root lists it in `use` (and GOWORK is not `off`) --
the whole workspace. Go builds every package of one build with the main
module's (workspace's) build list, so transitive lookups (aliases, embeds,
results) stay in that context.

  1. workspace     -- a module of the context's go.work `use` list (longest
                      module-path prefix), from its local directory;
  2. vendor        -- `<module or workspace root>/vendor/<path>` when
                      `vendor/modules.txt` lists the package (Go's vendor
                      mode: replacements and the module cache are then never
                      consulted);
     replace       -- a `replace M [v] => ./local/dir` directive (go.work
                      replacements override go.mod ones) applying to the
                      required version of M: the local directory, only if
                      it holds a go.mod;
  3. module_cache  -- `$GOMODCACHE/<escaped module>@<escaped version>/<sub>`
                      for the longest required module prefixing the path,
                      or for the target of a module replacement `M => N v`;
                      only when that directory already exists locally.
                      Pseudo-versions (`v0.0.0-<time>-<rev>`) and
                      `+incompatible` versions name their directory
                      literally; only upper-case letters are escaped (`!x`).
  4. goroot        -- installed standard library `$GOROOT/src/<path>` for a
                      path whose first element has no dot and contains no
                      `internal`/`vendor` element.

Nothing is ever downloaded and the go command is never run: the trusted
goextract helper indexes the located directories (`index_packages` request:
go/build constraint filtering for the helper's GOOS/GOARCH with cgo off,
_test.go excluded, go/parser declarations). Packages are indexed once per
analysis; output is sorted/deterministic for a given GOROOT/module cache.

Identity
--------
Keyed only by canonical import path + declared name -- there is no global
simple-name lookup. External symbols use the go/types `FullName` spelling:

  method, pointer receiver : `(*go/token.FileSet).Position`
  method, value receiver   : `(go/token.Pos).IsValid`
  package-level function   : `strings.Split`

A method found only through promotion (embedded field, depth <= 3, Go's
shallowest-depth-wins rule; ambiguity at the winning depth or any unknown
embed/field at a shallower depth => no answer) names its DECLARING type.
Interface types answer `interface` (dynamic dispatch, never a callee).
Aliases (`type FileMode = fs.FileMode`) are followed. Generic types,
multiply-declared names, field selectors and anything unindexed answer
nothing: the caller keeps its conservative classification.

PVIZ-217 (PASS-81): declared field types (`field_type`, same selector rule),
method / interface-method / function result types (`method_result_texts`,
`function_result_texts`) and package-level variable records (`var_record`)
are exposed as goextract-rendered type texts (`{T}` = the declaring
package, `{=import/path.T}`) for go_static_chain.GoChainEvaluator.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

GO_EXTERNAL_SYMBOLS_SCHEMA = "go_external_symbols@v1"

SOURCE_GOROOT = "goroot"
SOURCE_VENDOR = "vendor"
SOURCE_MODULE_CACHE = "module_cache"
SOURCE_WORKSPACE = "workspace"
SOURCE_REPLACE = "replace"

KIND_METHOD = "method"
KIND_INTERFACE = "interface"

_MAX_PROMOTION_DEPTH = 3
_MAX_ALIAS_HOPS = 4
_MAX_PACKAGES = 1024

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# A module-cache path element / version: no separators, no `..`.
_SAFE_VERSION_RE = re.compile(r"^v[0-9A-Za-z.+\-]+$")


def _exported(name: str) -> bool:
    return bool(name) and name[0].isupper()


def escape_module_path(path: str) -> str:
    """Go module cache case-encoding: each upper-case letter -> '!' + lower."""
    return "".join("!" + c.lower() if "A" <= c <= "Z" else c for c in path)


def is_std_candidate(import_path: str) -> bool:
    parts = [p for p in import_path.split("/") if p]
    if not parts or "." in parts[0]:
        return False
    return not any(p in ("internal", "vendor", "testdata") for p in parts)


@dataclass(frozen=True)
class ExternalLookup:
    kind: str  # KIND_METHOD | KIND_INTERFACE
    import_path: str
    type_name: str  # declaring type (method) / interface name
    source: str
    method: str = ""
    pointer_receiver: bool = False
    promoted: bool = False

    @property
    def symbol(self) -> str:
        if self.kind == KIND_INTERFACE:
            return f"ext:{self.import_path}.{self.type_name}"
        recv = f"*{self.import_path}.{self.type_name}" if self.pointer_receiver else f"{self.import_path}.{self.type_name}"
        return f"({recv}).{self.method}"


def _read_goroot_version(goroot: Path) -> str:
    try:
        first = (goroot / "VERSION").read_text(encoding="utf-8", errors="ignore").splitlines()
        return first[0].strip() if first else ""
    except OSError as _exc:
        swallowed("analyzer/go/go_external_symbols:_read_goroot_version", _exc)
        return ""


def _valid_goroot(p: Optional[Path]) -> bool:
    try:
        return p is not None and p.is_absolute() and (p / "src" / "runtime").is_dir()
    except OSError:
        return False


def _go_mod_directives(text: str) -> Iterable[Tuple[str, List[str]]]:
    """(verb, tokens) for every go.mod / go.work directive, block form
    included; `//` comments stripped, quoted tokens unquoted."""
    block = ""
    for raw in text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if not line:
            continue
        toks = [x.strip('"`') for x in line.split()]
        if block:
            if toks == [")"]:
                block = ""
                continue
            yield block, toks
            continue
        if len(toks) == 2 and toks[1] == "(":
            block = toks[0]
            continue
        if toks[-1:] == ["("]:
            block = toks[0]
            continue
        yield toks[0], toks[1:]


@dataclass(frozen=True)
class GoReplace:
    old: str
    old_version: str  # "" = every version
    new: str
    new_version: str  # "" = local directory replacement

    @property
    def is_local(self) -> bool:
        return not self.new_version


def _parse_replace(toks: List[str]) -> Optional[GoReplace]:
    if "=>" not in toks:
        return None
    i = toks.index("=>")
    lhs, rhs = toks[:i], toks[i + 1:]
    if len(lhs) not in (1, 2) or len(rhs) not in (1, 2):
        return None
    return GoReplace(lhs[0], lhs[1] if len(lhs) == 2 else "", rhs[0], rhs[1] if len(rhs) == 2 else "")


@dataclass
class GoModFile:
    module: str = ""
    requires: Dict[str, str] = field(default_factory=dict)
    replaces: List[GoReplace] = field(default_factory=list)


def parse_go_mod(text: str) -> GoModFile:
    out = GoModFile()
    for verb, toks in _go_mod_directives(text):
        if verb == "module" and toks:
            out.module = toks[0]
        elif verb == "require" and len(toks) >= 2:
            out.requires.setdefault(toks[0], toks[1])
        elif verb == "replace":
            r = _parse_replace(toks)
            if r is not None:
                out.replaces.append(r)
    return out


def parse_go_work(text: str) -> Tuple[List[str], List[GoReplace]]:
    """(`use` directory paths, `replace` directives) of a go.work file."""
    uses: List[str] = []
    replaces: List[GoReplace] = []
    for verb, toks in _go_mod_directives(text):
        if verb == "use" and toks:
            uses.append(toks[0])
        elif verb == "replace":
            r = _parse_replace(toks)
            if r is not None:
                replaces.append(r)
    return uses, replaces


def parse_go_mod_requirements(text: str) -> Tuple[Dict[str, str], Set[str]]:
    """(require module -> version, modules with a replace directive)."""
    gm = parse_go_mod(text)
    return dict(gm.requires), {r.old for r in gm.replaces}


def _semver_key(v: str) -> Optional[Tuple[Any, ...]]:
    m = re.match(r"^v(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.\-]+))?(?:\+[0-9A-Za-z.\-]+)?$", v or "")
    if not m:
        return None
    pre = m.group(4)
    # a release sorts after every pre-release (pseudo-versions included)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 1 if pre is None else 0, pre or "")


def _is_local_path(p: str) -> bool:
    return p.startswith(("./", "../", "/")) or p in (".", "..")


def _safe_module_path(p: str) -> bool:
    return bool(p) and ".." not in p.split("/") and not p.startswith("/") and "\\" not in p


@dataclass
class _ModuleContext:
    """One main module (or workspace) build list."""

    key: str  # "default" | "module:<rel dir>" | "workspace:<rel dir>"
    kind: str  # "module" | "workspace"
    requires: Dict[str, str] = field(default_factory=dict)
    replaces: Dict[str, List[GoReplace]] = field(default_factory=dict)
    replace_base: Dict[GoReplace, Path] = field(default_factory=dict)
    workspace_modules: Dict[str, Path] = field(default_factory=dict)
    vendor_dir: Optional[Path] = None
    vendor_packages: Set[str] = field(default_factory=set)


def _read_text(p: Path) -> Optional[str]:
    try:
        return p.read_text(encoding="utf-8", errors="ignore") if p.is_file() else None
    except OSError as _exc:
        swallowed("analyzer/go/go_external_symbols:_read_text", _exc)
        return None


def _load_vendor(ctx: _ModuleContext, root: Path) -> None:
    text = _read_text(root / "vendor" / "modules.txt")
    if text is None:
        return
    ctx.vendor_dir = root / "vendor"
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            ctx.vendor_packages.add(s)


def _module_context(key: str, root: Path) -> _ModuleContext:
    ctx = _ModuleContext(key=key, kind="module")
    gm = parse_go_mod(_read_text(root / "go.mod") or "")
    ctx.requires = dict(gm.requires)
    for r in gm.replaces:
        ctx.replaces.setdefault(r.old, []).append(r)
        ctx.replace_base[r] = root
    _load_vendor(ctx, root)
    return ctx


def _replace_target(r: GoReplace, base: Path) -> Tuple[str, str]:
    if r.is_local:
        return ("dir", str((base / r.new).resolve(strict=False)) if not Path(r.new).is_absolute() else r.new)
    return (r.new, r.new_version)


def _workspace_context(key: str, work_dir: Path, uses: List[str], work_replaces: List[GoReplace]) -> _ModuleContext:
    """Workspace build list: every `use` module is a main module (local
    directory); requirements are merged with the highest version (Go's MVS
    selects the maximum); go.mod replacements of the workspace modules
    apply unless two disagree (then none), go.work replacements override."""
    ctx = _ModuleContext(key=key, kind="workspace")
    conflicted: Set[str] = set()
    mod_replaces: Dict[str, List[GoReplace]] = {}
    for use in uses:
        d = (work_dir / use).resolve(strict=False) if not Path(use).is_absolute() else Path(use)
        gm = parse_go_mod(_read_text(d / "go.mod") or "")
        if not gm.module:
            continue
        ctx.workspace_modules.setdefault(gm.module, d)
        for mod, ver in gm.requires.items():
            prev = ctx.requires.get(mod)
            if prev is None:
                ctx.requires[mod] = ver
                continue
            a, b = _semver_key(prev), _semver_key(ver)
            if a is None or b is None:
                if prev != ver:
                    conflicted.add(mod)
            elif b > a:
                ctx.requires[mod] = ver
        for r in gm.replaces:
            target = _replace_target(r, d)
            prev = mod_replaces.get(r.old)
            if prev and any(_replace_target(x, ctx.replace_base[x]) != target or x.old_version != r.old_version for x in prev):
                conflicted.add("replace:" + r.old)
            if r not in ctx.replace_base:
                mod_replaces.setdefault(r.old, []).append(r)
                ctx.replace_base[r] = d
    for mod in conflicted:
        if not mod.startswith("replace:"):
            ctx.requires.pop(mod, None)
    for old, rs in mod_replaces.items():
        if "replace:" + old not in conflicted:
            ctx.replaces[old] = rs
    for r in work_replaces:
        ctx.replaces[r.old] = [x for x in ctx.replaces.get(r.old, []) if x in work_replaces] + [r]
        ctx.replace_base[r] = work_dir
    _load_vendor(ctx, work_dir)
    return ctx


class GoExternalSymbolProvider:
    def __init__(
        self,
        *,
        helper_bin: Optional[Path],
        goroot: Optional[Path] = None,
        goroot_source: str = "",
        module_root: Optional[Path] = None,
        gomodcache: Optional[Path] = None,
        gomodcache_source: str = "",
        timeout_s: int = 120,
        repo_root: Optional[Path] = None,
    ) -> None:
        self.helper_bin = helper_bin
        self.goroot = goroot if _valid_goroot(goroot) else None
        self.goroot_source = goroot_source if self.goroot else ""
        self.goroot_version = _read_goroot_version(self.goroot) if self.goroot else ""
        self.timeout_s = int(timeout_s or 120)
        self.gomodcache = gomodcache if gomodcache is not None and gomodcache.is_dir() else None
        self.gomodcache_source = gomodcache_source if self.gomodcache else ""
        self.repo_root = Path(repo_root).resolve(strict=False) if repo_root is not None else None
        self._default = (
            _module_context("default", Path(module_root)) if module_root is not None
            else _ModuleContext(key="default", kind="module")
        )
        self._contexts: Dict[str, _ModuleContext] = {"default": self._default}
        self._file_ctx: Dict[str, str] = {}
        self._dir_ctx: Dict[str, str] = {}
        # (context key, import path) -> package record | None
        self._packages: Dict[Tuple[str, str], Optional[Dict[str, Any]]] = {}
        self._located: Dict[Tuple[str, str], Optional[Tuple[str, Path]]] = {}
        self._by_dir: Dict[str, Optional[Dict[str, Any]]] = {}
        self.helper_calls = 0
        self.helper_errors: List[str] = []

    # PASS-63 compatibility views of the default (selected go.mod) context.
    @property
    def requires(self) -> Dict[str, str]:
        return self._default.requires

    @property
    def replaced(self) -> Set[str]:
        return set(self._default.replaces)

    @property
    def vendor_dir(self) -> Optional[Path]:
        return self._default.vendor_dir

    # ------------------------------------------------------------------ contexts

    def _context_for_file(self, ctx_file: Optional[str]) -> _ModuleContext:
        """Module context of a repository file (see module docstring)."""
        if not ctx_file or self.repo_root is None:
            return self._default
        rel = str(ctx_file).replace("\\", "/")
        if rel in self._file_ctx:
            return self._contexts[self._file_ctx[rel]]
        parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
        key = self._dir_ctx.get(parent)
        if key is None:
            key = self._resolve_dir_context(parent)
            self._dir_ctx[parent] = key
        self._file_ctx[rel] = key
        return self._contexts[key]

    def _resolve_dir_context(self, rel_dir: str) -> str:
        assert self.repo_root is not None
        return resolve_dir_module_context(self.repo_root, rel_dir, self._contexts)

    # ------------------------------------------------------------------ location

    def _module_cache_dir(self, module: str, version: str, rest: str) -> Optional[Path]:
        if self.gomodcache is None or not _safe_module_path(module) or not _SAFE_VERSION_RE.match(version or ""):
            return None
        d = self.gomodcache / f"{escape_module_path(module)}@{escape_module_path(version)}"
        return d / rest if rest else d

    def _locate_in(self, ctx: _ModuleContext, import_path: str) -> Optional[Tuple[str, Path]]:
        def longest(mods: Iterable[str]) -> str:
            best = ""
            for mod in mods:
                if (import_path == mod or import_path.startswith(mod + "/")) and len(mod) > len(best):
                    best = mod
            return best

        def existing(src: str, d: Optional[Path]) -> Optional[Tuple[str, Path]]:
            try:
                return (src, d) if d is not None and d.is_dir() else None
            except OSError:
                return None

        ws = longest(ctx.workspace_modules)
        if ws:
            rest = import_path[len(ws):].lstrip("/")
            d = ctx.workspace_modules[ws]
            return existing(SOURCE_WORKSPACE, d / rest if rest else d)
        if ctx.vendor_dir is not None:
            if import_path in ctx.vendor_packages:
                return existing(SOURCE_VENDOR, ctx.vendor_dir / import_path)
        else:
            mod = longest(ctx.requires)
            if mod:
                rest = import_path[len(mod):].lstrip("/")
                version = ctx.requires[mod]
                applicable = [r for r in ctx.replaces.get(mod, ()) if r.old_version in ("", version)]
                exact = [r for r in applicable if r.old_version == version]
                rep = (exact or applicable or [None])[-1]
                if rep is not None and rep.is_local:
                    if not _is_local_path(rep.new):
                        return None
                    base = ctx.replace_base.get(rep)
                    if base is None:
                        return None
                    d = (base / rep.new).resolve(strict=False) if not Path(rep.new).is_absolute() else Path(rep.new)
                    if not (d / "go.mod").is_file():
                        return None  # Go requires a go.mod in a directory replacement
                    return existing(SOURCE_REPLACE, d / rest if rest else d)
                if rep is not None:
                    return existing(SOURCE_MODULE_CACHE, self._module_cache_dir(rep.new, rep.new_version, rest))
                return existing(SOURCE_MODULE_CACHE, self._module_cache_dir(mod, version, rest))
        if is_std_candidate(import_path) and self.goroot is not None:
            return existing(SOURCE_GOROOT, self.goroot / "src" / import_path)
        return None

    def locate(self, import_path: str, ctx_file: Optional[str] = None) -> Optional[Tuple[str, Path]]:
        ctx = self._context_for_file(ctx_file)
        k = (ctx.key, import_path)
        if k not in self._located:
            self._located[k] = self._locate_in(ctx, import_path)
        return self._located[k]

    # ------------------------------------------------------------------ indexing

    def prefetch(self, import_paths: Iterable[Any]) -> None:
        """Index every named package in one helper call. Items are import
        paths (default context) or (import path, ctx_file) pairs."""
        todo: Dict[str, Tuple[str, Path]] = {}
        pending: List[Tuple[Tuple[str, str], str]] = []
        for item in sorted({(x, None) if isinstance(x, str) else (str(x[0]), x[1]) for x in import_paths if x}, key=lambda z: (z[0], z[1] or "")):
            p, ctx_file = item
            if not p:
                continue
            ctx = self._context_for_file(ctx_file)
            k = (ctx.key, p)
            if k in self._packages:
                continue
            loc = self.locate(p, ctx_file)
            if loc is None:
                self._packages[k] = None
                continue
            dkey = str(loc[1])
            if dkey in self._by_dir:
                rec = self._by_dir[dkey]
                self._packages[k] = dict(rec, _source=loc[0], _import_path=p) if rec else None
                continue
            if len(self._by_dir) + len(todo) >= _MAX_PACKAGES and dkey not in todo:
                self._packages[k] = None
                continue
            todo[dkey] = loc
            pending.append((k, dkey))
        if not todo:
            return
        if self.helper_bin is None or not Path(self.helper_bin).exists():
            for k, _d in pending:
                self._packages[k] = None
            for d in todo:
                self._by_dir[d] = None
            self.helper_errors.append("helper_unavailable")
            return
        req = {
            "files": [],
            "index_packages": [{"key": d, "dir": d} for d in sorted(todo)],
        }
        self.helper_calls += 1
        try:
            proc = subprocess.run(
                [str(self.helper_bin)],
                input=json.dumps(req).encode("utf-8"),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=self.timeout_s, check=False,
            )
            out = json.loads((proc.stdout or b"{}").decode("utf-8", errors="ignore") or "{}")
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            swallowed("analyzer/go/go_external_symbols:prefetch", e)
            self.helper_errors.append(f"{type(e).__name__}")
            out = {}
        packages = out.get("packages") if isinstance(out, dict) else None
        if not isinstance(packages, dict):
            if isinstance(out, dict) and out.get("fatal"):
                self.helper_errors.append(str(out.get("fatal"))[:120])
            packages = {}
        for d in todo:
            rec = packages.get(d)
            self._by_dir[d] = rec if isinstance(rec, dict) and rec.get("status") == "ok" else None
        for k, d in pending:
            rec = self._by_dir.get(d)
            self._packages[k] = dict(rec, _source=todo[d][0], _import_path=k[1]) if rec else None

    def package(self, import_path: str, ctx_file: Optional[str] = None) -> Optional[Dict[str, Any]]:
        k = (self._context_for_file(ctx_file).key, import_path)
        if k not in self._packages:
            self.prefetch([(import_path, ctx_file)])
        return self._packages.get(k)

    # ------------------------------------------------------------------ lookups

    def _type(self, import_path: str, name: str, hops: int = 0, ctx_file: Optional[str] = None) -> Optional[Tuple[str, str, Mapping[str, Any], Dict[str, Any]]]:
        """(import path, name, type record, package) after following aliases;
        None when unknown, generic or multiply declared."""
        pkg = self.package(import_path, ctx_file)
        if pkg is None:
            return None
        ti = (pkg.get("types") or {}).get(name)
        if not isinstance(ti, Mapping) or int(ti.get("decls") or 0) != 1 or ti.get("generic"):
            return None
        if ti.get("kind") == "alias":
            target = ti.get("alias_of")
            if hops >= _MAX_ALIAS_HOPS or not isinstance(target, Mapping) or not target.get("ok"):
                return None
            if target.get("is_pointer"):
                return None
            tpath = str(target.get("import_path") or "") or import_path
            return self._type(tpath, str(target.get("name") or ""), hops + 1, ctx_file)
        return import_path, name, ti, pkg

    @staticmethod
    def _direct_methods(pkg: Mapping[str, Any], type_name: str, method: str) -> List[Mapping[str, Any]]:
        return [
            m for m in (pkg.get("methods") or ())
            if isinstance(m, Mapping) and m.get("recv") == type_name and m.get("name") == method
        ]

    def _iface_has_method(self, path: str, ti: Mapping[str, Any], method: str, ctx_file: Optional[str], depth: int = 0) -> Optional[bool]:
        """Whether interface `ti` (declared in `path`) has `method` in its
        method set, expanding embedded interfaces (PVIZ-200 bound); None
        when not decidable (unknown/non-interface embed, type terms)."""
        if method in (ti.get("iface_methods") or ()):
            return True
        unknown = False
        for em in ti.get("iface_embeds") or ():
            if depth >= _MAX_PROMOTION_DEPTH or not isinstance(em, Mapping) or not em.get("ok"):
                unknown = True
                continue
            epath = str(em.get("import_path") or "") or path
            ename = str(em.get("name") or "")
            if not em.get("import_path") and ename == "error" and ename not in (self.package(path, ctx_file) or {}).get("types", {}):
                if method == "Error":
                    return True
                continue
            resolved = self._type(epath, ename, ctx_file=ctx_file)
            if resolved is None or resolved[2].get("kind") != "interface":
                unknown = True
                continue
            sub = self._iface_has_method(resolved[0], resolved[2], method, ctx_file, depth + 1)
            if sub:
                return True
            if sub is None:
                unknown = True
        return None if unknown else False

    def _iface_method_results(self, path: str, ti: Mapping[str, Any], method: str, ctx_file: Optional[str],
                              depth: int = 0) -> Optional[Tuple[str, List[str]]]:
        """(declaring import path, rendered results) of `method` in the
        method set of interface `ti` declared in `path`: an explicitly listed
        method, else (PVIZ-234, PASS-91) the one embedded interface that
        declares it -- None when not found, undecidable or declared by more
        than one embedded interface."""
        for m in ti.get("iface_method_sigs") or ():
            if isinstance(m, Mapping) and m.get("name") == method:
                return path, [str(r or "") for r in (m.get("results") or ())]
        found: Set[Tuple[str, Tuple[str, ...]]] = set()
        for em in ti.get("iface_embeds") or ():
            if depth >= _MAX_PROMOTION_DEPTH or not isinstance(em, Mapping) or not em.get("ok"):
                return None
            epath = str(em.get("import_path") or "") or path
            resolved = self._type(epath, str(em.get("name") or ""), ctx_file=ctx_file)
            if resolved is None or resolved[2].get("kind") != "interface":
                continue  # `error` / unknown element: no result evidence here
            sub = self._iface_method_results(resolved[0], resolved[2], method, ctx_file, depth + 1)
            if sub is not None:
                found.add((sub[0], tuple(sub[1])))
        if len(found) != 1:
            return None
        one = next(iter(found))
        return one[0], list(one[1])

    def lookup_method(self, import_path: str, type_name: str, method: str, ctx_file: Optional[str] = None) -> Optional[ExternalLookup]:
        """Exact declaration of `x.method` for x of static type
        `import_path.type_name` (or a pointer to it); None when not proven."""
        if not import_path or not _IDENT_RE.match(type_name or "") or not _exported(method):
            return None
        resolved = self._type(import_path, type_name, ctx_file=ctx_file)
        if resolved is None:
            return None
        path, name, ti, pkg = resolved
        if ti.get("kind") == "interface":
            return ExternalLookup(KIND_INTERFACE, path, name, str(pkg.get("_source") or ""), method=method)
        direct = self._direct_methods(pkg, name, method)
        if len(direct) == 1 and not direct[0].get("recv_generic"):
            return ExternalLookup(
                KIND_METHOD, path, name, str(pkg.get("_source") or ""), method=method,
                pointer_receiver=bool(direct[0].get("recv_ptr")),
            )
        if direct or method in (ti.get("field_names") or ()):
            return None
        if ti.get("kind") != "struct":
            return None
        return self._promoted(path, ti, method, ctx_file)

    def direct_member(self, import_path: str, type_name: str, method: str, ctx_file: Optional[str] = None) -> Optional[Tuple[str, Optional[ExternalLookup]]]:
        """Depth-0 member `method` of external type import_path.type_name for
        the internal promotion walk (go_static_types.GoPromotionResolver):
        ("method", lookup) | ("interface", lookup) | ("field", None) |
        ("absent", None) -- no such member and no embeds to search |
        ("absent_deeper", None) -- not at depth 0, embeds not expanded here;
        None when the type is not proven (unknown embed member)."""
        if not import_path or not _IDENT_RE.match(type_name or "") or not _exported(method):
            return None
        resolved = self._type(import_path, type_name, ctx_file=ctx_file)
        if resolved is None:
            return None
        path, name, ti, pkg = resolved
        source = str(pkg.get("_source") or "")
        if ti.get("kind") == "interface":
            has = self._iface_has_method(path, ti, method, ctx_file)
            if has is None:
                return None
            return ("interface", ExternalLookup(KIND_INTERFACE, path, name, source, method=method)) if has else ("absent", None)
        direct = self._direct_methods(pkg, name, method)
        if len(direct) > 1 or any(m.get("recv_generic") for m in direct):
            return None
        if direct:
            return ("method", ExternalLookup(KIND_METHOD, path, name, source, method=method,
                                             pointer_receiver=bool(direct[0].get("recv_ptr"))))
        if method in (ti.get("field_names") or ()):
            ftext = self._field_text(ti, method)
            return ("field", (path, ftext) if ftext else None)
        if ti.get("kind") == "struct" and ti.get("embeds"):
            return ("absent_deeper", None)
        if ti.get("kind") not in ("struct",):
            return None  # defined non-struct type: underlying members not modeled
        return ("absent", None)

    def _promoted(self, path: str, root: Mapping[str, Any], method: str, ctx_file: Optional[str] = None) -> Optional[ExternalLookup]:
        """Go selector rule over embedded fields: the shallowest depth with a
        `method` member wins, and must hold exactly one; any unknown embed
        before that depth makes the answer unknown."""
        frontier: List[Tuple[str, Mapping[str, Any]]] = [(path, root)]
        for _depth in range(1, _MAX_PROMOTION_DEPTH + 1):
            hits: List[ExternalLookup] = []
            nxt: List[Tuple[str, Mapping[str, Any]]] = []
            for cur_path, ti in frontier:
                for em in ti.get("embeds") or ():
                    if not isinstance(em, Mapping) or not em.get("ok"):
                        return None
                    epath = str(em.get("import_path") or "") or cur_path
                    resolved = self._type(epath, str(em.get("name") or ""), ctx_file=ctx_file)
                    if resolved is None:
                        return None
                    rpath, rname, rti, rpkg = resolved
                    source = str(rpkg.get("_source") or "")
                    if rti.get("kind") == "interface":
                        has = self._iface_has_method(rpath, rti, method, ctx_file)
                        if has is None:
                            return None  # embedded interface's method set not decidable
                        if has:
                            hits.append(ExternalLookup(KIND_INTERFACE, rpath, rname, source, method=method, promoted=True))
                        continue
                    direct = self._direct_methods(rpkg, rname, method)
                    if len(direct) > 1 or any(m.get("recv_generic") for m in direct):
                        return None
                    if direct:
                        hits.append(ExternalLookup(
                            KIND_METHOD, rpath, rname, source, method=method,
                            pointer_receiver=bool(direct[0].get("recv_ptr")), promoted=True,
                        ))
                    elif method in (rti.get("field_names") or ()):
                        return None  # a field of that name at this depth
                    elif rti.get("kind") == "struct":
                        nxt.append((rpath, rti))
            if hits:
                return hits[0] if len(hits) == 1 else None
            if not nxt:
                return None
            frontier = nxt
        return None

    @staticmethod
    def _field_text(ti: Mapping[str, Any], field_name: str) -> Optional[str]:
        for f in ti.get("fields") or ():
            if isinstance(f, Mapping) and f.get("name") == field_name:
                return str(f.get("type") or "") or None
        return None

    def field_type(self, import_path: str, type_name: str, field_name: str, ctx_file: Optional[str] = None) -> Optional[Tuple[str, str]]:
        """PVIZ-217: (declaring import path, rendered type) of the exported
        field `field_name` of `import_path.type_name` under Go's selector
        rule (shallowest depth, depth <= 3): a method of that name, two
        candidates or any unknown embed at or before the winning depth ->
        None."""
        if not _exported(field_name):
            return None
        resolved = self._type(import_path, type_name, ctx_file=ctx_file)
        if resolved is None:
            return None
        frontier = [resolved]
        for _depth in range(0, _MAX_PROMOTION_DEPTH + 1):
            hits: List[Tuple[str, str]] = []
            nxt: List[Tuple[str, str, Mapping[str, Any], Dict[str, Any]]] = []
            for path, name, ti, pkg in frontier:
                if ti.get("kind") != "struct":
                    return None  # interface / defined non-struct: no fields modeled
                if self._direct_methods(pkg, name, field_name):
                    return None
                if field_name in (ti.get("field_names") or ()):
                    text = self._field_text(ti, field_name)
                    if not text:
                        return None
                    hits.append((path, text))
                    continue
                for em in ti.get("embeds") or ():
                    if not isinstance(em, Mapping) or not em.get("ok"):
                        return None
                    epath = str(em.get("import_path") or "") or path
                    sub = self._type(epath, str(em.get("name") or ""), ctx_file=ctx_file)
                    if sub is None:
                        return None
                    nxt.append(sub)
            if hits:
                return hits[0] if len(hits) == 1 else None
            if not nxt:
                return None
            frontier = nxt
        return None

    def method_result_texts(self, lookup: Any, ctx_file: Optional[str] = None) -> Optional[Tuple[str, List[str]]]:
        """PVIZ-217: (declaring import path, rendered declared results) of the
        method an ExternalLookup names (method: its declaring type's single
        declaration; interface: an explicitly listed method of that
        interface); None otherwise."""
        if lookup is None:
            return None
        pkg = self.package(lookup.import_path, ctx_file)
        if pkg is None:
            return None
        if lookup.kind == KIND_INTERFACE:
            ti = (pkg.get("types") or {}).get(lookup.type_name)
            return self._iface_method_results(lookup.import_path, ti or {}, lookup.method, ctx_file)
        direct = self._direct_methods(pkg, lookup.type_name, lookup.method)
        if len(direct) != 1 or direct[0].get("recv_generic"):
            return None
        return lookup.import_path, [str(r or "") for r in (direct[0].get("results") or ())]

    def function_result_texts(self, import_path: str, func: str, ctx_file: Optional[str] = None) -> Optional[List[str]]:
        """PVIZ-217: rendered declared results of exported non-generic
        `import_path.func`; None when not indexed."""
        if not _exported(func):
            return None
        pkg = self.package(import_path, ctx_file)
        fi = (pkg.get("funcs") or {}).get(func) if pkg is not None else None
        texts = fi.get("result_types") if isinstance(fi, Mapping) else None
        return [str(t or "") for t in texts] if isinstance(texts, list) else None

    def var_record(self, import_path: str, name: str, ctx_file: Optional[str] = None) -> Optional[Mapping[str, Any]]:
        """PVIZ-217: the index record of exported package-level variable
        `import_path.name` when declared exactly once."""
        if not _exported(name):
            return None
        pkg = self.package(import_path, ctx_file)
        vi = (pkg.get("vars") or {}).get(name) if pkg is not None else None
        if not isinstance(vi, Mapping) or int(vi.get("decls") or 0) != 1:
            return None
        return vi

    def type_record(self, import_path: str, name: str, ctx_file: Optional[str] = None) -> Optional[Tuple[str, str, Mapping[str, Any]]]:
        """PVIZ-217: (import path, name, record) after aliases; None when
        unknown, generic or multiply declared."""
        resolved = self._type(import_path, name, ctx_file=ctx_file)
        return None if resolved is None else (resolved[0], resolved[1], resolved[2])

    def _result_ref(self, import_path: str, ref: Any, ctx_file: Optional[str]) -> Optional[Tuple[str, str]]:
        """(import path, type name) of one indexed result/var type ref;
        ("", "error") for the predeclared error interface."""
        if not isinstance(ref, Mapping) or not ref.get("ok"):
            return None
        name = str(ref.get("name") or "")
        rpath = str(ref.get("import_path") or "")
        if not name:
            return None
        if not rpath:
            pkg = self.package(import_path, ctx_file)
            types = (pkg or {}).get("types") or {}
            if name not in types:
                # predeclared (`error`, `int`) or type parameter
                return ("", "error") if name == "error" else None
            rpath = import_path
        return rpath, name

    def function_result(self, import_path: str, func: str, ctx_file: Optional[str] = None) -> Optional[Tuple[str, str]]:
        """(import path, type name) of the single named result type of the
        exported package-level function `import_path.func`, else None."""
        if not _exported(func):
            return None
        pkg = self.package(import_path, ctx_file)
        fi = (pkg.get("funcs") or {}).get(func) if pkg is not None else None
        res = fi.get("result") if isinstance(fi, Mapping) else None
        found = self._result_ref(import_path, res, ctx_file)
        return None if found is None or not found[0] else found

    def function_results(self, import_path: str, func: str, ctx_file: Optional[str] = None) -> Optional[List[Optional[Tuple[str, str]]]]:
        """Per-value result types of the exported non-generic function
        `import_path.func` (PVIZ-200); None when not indexed."""
        if not _exported(func):
            return None
        pkg = self.package(import_path, ctx_file)
        fi = (pkg.get("funcs") or {}).get(func) if pkg is not None else None
        results = fi.get("results") if isinstance(fi, Mapping) else None
        if not isinstance(results, list) or not results:
            return None
        return [self._result_ref(import_path, r, ctx_file) for r in results]

    def var_type(self, import_path: str, name: str, ctx_file: Optional[str] = None) -> Optional[Tuple[str, str]]:
        """Static type of the exported package-level variable
        `import_path.name` (PVIZ-200): explicit type or composite-literal
        initializer type, declared once; else None."""
        if not _exported(name):
            return None
        pkg = self.package(import_path, ctx_file)
        vi = (pkg.get("vars") or {}).get(name) if pkg is not None else None
        if not isinstance(vi, Mapping) or int(vi.get("decls") or 0) != 1:
            return None
        return self._result_ref(import_path, vi.get("type"), ctx_file)

    def function_symbol(self, import_path: str, func: str, ctx_file: Optional[str] = None) -> Optional[str]:
        if not _exported(func):
            return None
        pkg = self.package(import_path, ctx_file)
        if pkg is None or func not in (pkg.get("funcs") or {}):
            return None
        return f"{import_path}.{func}"

    def source_of(self, import_path: str, ctx_file: Optional[str] = None) -> str:
        pkg = self._packages.get((self._context_for_file(ctx_file).key, import_path))
        return str(pkg.get("_source") or "") if pkg else ""

    # ------------------------------------------------------------------ meta

    def meta(self) -> Dict[str, Any]:
        by_source: Dict[str, int] = {}
        unavailable = 0
        for p in sorted(self._packages):
            rec = self._packages[p]
            if rec is None:
                unavailable += 1
            else:
                s = str(rec.get("_source") or "")
                by_source[s] = by_source.get(s, 0) + 1
        contexts: Dict[str, int] = {}
        for key in sorted(set(self._file_ctx.values()) | {"default"}):
            kind = self._contexts[key].kind if key != "default" else "default"
            contexts[kind] = contexts.get(kind, 0) + 1
        return {
            "schema_version": GO_EXTERNAL_SYMBOLS_SCHEMA,
            "enabled": True,
            "goroot": str(self.goroot) if self.goroot else "",
            "goroot_source": self.goroot_source,
            "goroot_version": self.goroot_version,
            "vendor_mode": self.vendor_dir is not None,
            "gomodcache": str(self.gomodcache) if self.gomodcache else "",
            "gomodcache_source": self.gomodcache_source,
            "packages_indexed": by_source,
            "packages_unavailable": unavailable,
            "module_contexts": dict(sorted(contexts.items())),
            "helper_calls": self.helper_calls,
            "helper_errors": sorted(set(self.helper_errors)),
            "network": False,
        }


def _env_path(name: str) -> Optional[Path]:
    v = os.environ.get(name, "").strip()
    return Path(v) if v else None


def _helper_reported_goroot(helper_bin: Optional[Path], timeout_s: int) -> Optional[Path]:
    if helper_bin is None or not Path(helper_bin).exists():
        return None
    try:
        proc = subprocess.run(
            [str(helper_bin)], input=b'{"files":[],"report_env":true}',
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout_s, check=False,
        )
        env = json.loads(proc.stdout.decode("utf-8", errors="ignore") or "{}").get("env") or {}
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError) as _exc:
        try:
            from diagnostics.logging import degraded
            degraded("go_goroot_probe", f"the Go helper could not report its GOROOT ({type(_exc).__name__})",
                     fallback="GOROOT unknown: standard-library calls may stay unclassified", stage="go", language="go",
                     affected_outputs=["call_graph"], severity="medium", exc=_exc)
        except ImportError:  # outside the engine process
            pass
        return None
    g = str(env.get("goroot") or "").strip()
    return Path(g) if g else None


def resolve_goroot(explicit: Any, helper_bin: Optional[Path], timeout_s: int = 30) -> Tuple[Optional[Path], str]:
    """Installed GOROOT: config, then PVIZ_GOROOT, then GOROOT, then the
    trusted helper's own runtime GOROOT. Never the scanned repository,
    never the go command."""
    candidates: List[Tuple[Optional[Path], str]] = [
        (Path(str(explicit)) if explicit else None, "config"),
        (_env_path("PVIZ_GOROOT"), "env:PVIZ_GOROOT"),
        (_env_path("GOROOT"), "env:GOROOT"),
    ]
    for p, src in candidates:
        if _valid_goroot(p):
            return p, src
    p = _helper_reported_goroot(helper_bin, timeout_s)
    if _valid_goroot(p):
        return p, "helper_runtime"
    return None, "unavailable"


def resolve_gomodcache(explicit: Any) -> Tuple[Optional[Path], str]:
    candidates: List[Tuple[Optional[Path], str]] = [
        (Path(str(explicit)) if explicit else None, "config"),
        (_env_path("PVIZ_GOMODCACHE"), "env:PVIZ_GOMODCACHE"),
        (_env_path("GOMODCACHE"), "env:GOMODCACHE"),
    ]
    gopath = os.environ.get("GOPATH", "").split(os.pathsep)[0].strip()
    if gopath:
        candidates.append((Path(gopath) / "pkg" / "mod", "env:GOPATH"))
    home = os.environ.get("HOME", "").strip()
    if home:
        candidates.append((Path(home) / "go" / "pkg" / "mod", "default:$HOME/go"))
    for p, src in candidates:
        try:
            if p is not None and p.is_absolute() and p.is_dir():
                return p, src
        except OSError:
            continue
    return None, "unavailable"


def nearest_go_mod_rel(root: Path, rel_dir: str) -> Optional[str]:
    """Scan-root-relative directory of the nearest go.mod at or above
    `rel_dir` inside `root` ("" = the root itself), or None."""
    parts = [p for p in rel_dir.replace("\\", "/").split("/") if p and p != "."]
    for i in range(len(parts), -1, -1):
        if (root.joinpath(*parts[:i]) / "go.mod").is_file():
            return "/".join(parts[:i])
    return None


def resolve_dir_module_context(root: Path, rel_dir: str, contexts: Dict[str, _ModuleContext]) -> str:
    """Key of the module context of scan-root directory `rel_dir` (PVIZ-201;
    shared with the PVIZ-218 module layout): the nearest go.mod at or above
    it inside `root`, or -- when the nearest go.work at or above that module
    (inside `root`, GOWORK not `off`) lists it in `use` -- the workspace;
    "default" without a go.mod. New contexts are added to `contexts`."""
    mod_rel = nearest_go_mod_rel(root, rel_dir)
    if mod_rel is None:
        return "default"
    mod_dir = root.joinpath(*[p for p in mod_rel.split("/") if p])
    if os.environ.get("GOWORK", "").strip() != "off":
        mparts = [p for p in mod_rel.split("/") if p]
        for i in range(len(mparts), -1, -1):
            wdir = root.joinpath(*mparts[:i])
            text = _read_text(wdir / "go.work")
            if text is None:
                continue
            uses, wrep = parse_go_work(text)
            used = {(wdir / u).resolve(strict=False) for u in uses}
            if mod_dir.resolve(strict=False) in used:
                key = "workspace:" + "/".join(mparts[:i])
                if key not in contexts:
                    contexts[key] = _workspace_context(key, wdir, uses, wrep)
                return key
            break  # nearest go.work does not use this module
    key = "module:" + mod_rel
    if key not in contexts:
        contexts[key] = _module_context(key, mod_dir)
    return key


def build_go_external_symbol_provider(
    *, cfg: Any, helper_bin: Optional[Path], repo_root: Path, go_mod_rel: str = "",
) -> Optional[GoExternalSymbolProvider]:
    """The provider for one analysis, or None when disabled
    (cfg.external_symbols False or PVIZ_GO_EXTERNAL_SYMBOLS=0)."""
    if not bool(getattr(cfg, "external_symbols", True)):
        return None
    if os.environ.get("PVIZ_GO_EXTERNAL_SYMBOLS", "").strip() in ("0", "false", "off"):
        return None
    timeout = int(getattr(cfg, "goextract_timeout_s", 120) or 120)
    goroot, goroot_src = resolve_goroot(getattr(cfg, "goroot", None), helper_bin)
    modcache, modcache_src = resolve_gomodcache(getattr(cfg, "gomodcache", None))
    module_root: Optional[Path] = None
    if go_mod_rel:
        module_root = (Path(repo_root) / go_mod_rel).parent
    return GoExternalSymbolProvider(
        helper_bin=helper_bin, goroot=goroot, goroot_source=goroot_src,
        module_root=module_root, gomodcache=modcache, gomodcache_source=modcache_src,
        timeout_s=timeout, repo_root=Path(repo_root),
    )
