# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/rust/rust_trait_identity.py
"""
Rust trait-impl -> trait identity resolution (PVIZ-062, PASS-35).

`impl Path for Target` names its trait through an ordinary Rust path. This
module proves which trait DECLARATION that path denotes using only module
layout (`module_path` from rustparser_cli, plus the inline-module
`lexical_module_path` of each trait/impl/use) and the `use` statements of the
impl's own scope. It never matches a bare trait name repository-wide.

Module identity is a tuple of path segments (`("shop", "shapes")`), compared
whole-segment, never by string prefix/suffix.

Resolution kinds (the proven ones are a subset of
analyzer_store.method_ownership._OWNER_IDENTITY_RESOLUTIONS):

  same_file        trait declared at file scope of the impl's own file/scope
  lexical_scope    trait declared in the same inline module of the same file
  explicit_import  `use path::Trait [as Alias];` in the impl's scope
  wildcard_import  `use path::*;` in the impl's scope, exactly one candidate
  fully_qualified  `impl crate::a::Trait` / `super::Trait` / `self::m::Trait`
                   / `a::Trait` (child module) path

Unproven outcomes (no supertype edge is emitted for them):

  unsupported      generic/associated/non-path trait syntax (`From<T>`,
                   `Fn(u8)`) -- outside current parser capability, not guessed
  ambiguous        more than one declaration/import candidate (e.g. a
                   package's lib.rs and main.rs both at the crate-root key)
  external         path leaves the known module set (std, serde, ...)
  unresolved       internal-looking path whose trait is not declared there,
                   prelude/macro-provided names, re-export chains
  scope_unknown    parser emitted no lexical scope (pre-PASS-35 binary);
                   only the legacy same-file rule applies

A `use` inside a function/method body (`in_fn`, PVIZ-120 / PASS-53) is
visible only in that block and never takes part in module-scope resolution:
`mod m { fn f() { use crate::t::T; } impl T for X {} }` does not import T for
the module-level impl.

PASS-57 extensions:

  PVIZ-174  items (traits/structs/enums) declared inside a function body or a
            const/static initializer block (`in_fn` + `fn_scope` from
            rustparser_cli) are never module-scope declarations. A path seen
            from inside such a block is first resolved against that block's
            own items and `use`s (innermost body first), then -- Rust blocks
            see their enclosing module -- against module scope. A trait
            declared in a block resolves as `function_local` with the
            pseudo-module segment `{fn <scope>}`.
  PVIZ-173  the same resolver answers type-namespace lookups (structs, enums,
            traits) for `rust:type_ref` and trait lookups for
            `rust:trait:supertrait`, from the declaring item's own scope.
            Generic/sugar/HRTB syntax is normalized before lookup
            (`Visit<'ast>` -> `Visit`, `Fn(u8) -> u8` -> `Fn`,
            `for<'a> Tr<'a>` -> `Tr`); `?Sized` and lifetimes are not trait
            relations. A leading `::` names an external crate.
  PVIZ-118  `owner_identity()` gives each proven trait a module-qualified
            owner id (`shop::traits::Persist`; `@<file>` appended only when
            two files declare the same module-qualified name), used for
            trait-declaration ownership records and trait-impl supertypes.

PASS-73 extension:

  PVIZ-185  `type_owner_identity()` gives a proven type-namespace resolution
            (struct/enum/trait, module-scope or block-local) the same
            module-qualified spelling (`shop::a::Store`, `@<file>` only on a
            cross-file module-key collision), used as the owner identity of
            Rust impl targets.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Mapping, Optional, Set, Tuple

ModuleKey = Tuple[str, ...]

PROVEN_RESOLUTIONS = frozenset({
    "same_file", "lexical_scope", "explicit_import", "wildcard_import", "fully_qualified",
    "function_local",  # PVIZ-174 (PASS-57): declared in the same function body
})

KIND_TRAIT = "trait"
KIND_TYPE = "type"  # type namespace: structs, enums and traits

_IDENT = re.compile(r"^(?:r#)?[A-Za-z_][A-Za-z0-9_]*$")
_PATH_SEP = re.compile(r"\s*::\s*")
_BODY_SEP = "/"


@dataclass(frozen=True)
class TraitResolution:
    """Outcome of one trait (or, PASS-57, type-namespace) path lookup. The
    `trait_*` fields name the proven declaration whatever its kind."""

    resolution: str
    trait_name: Optional[str] = None       # simple name of the proven declaration
    trait_module: Optional[ModuleKey] = None
    trait_file: Optional[str] = None

    @property
    def proven(self) -> bool:
        return self.resolution in PROVEN_RESOLUTIONS


def _safe_str(x: Any) -> str:
    return str(x).strip() if x is not None else ""


def split_rust_path(raw: Any) -> Optional[List[str]]:
    """`"crate :: a :: Shape"` -> ["crate", "a", "Shape"]; None when the text
    is not a plain identifier path (generic args, Fn sugar, leading `::`)."""
    s = _safe_str(raw)
    if not s:
        return None
    segs = _PATH_SEP.split(s)
    if not all(_IDENT.match(seg) for seg in segs):
        return None
    return [seg[2:] if seg.startswith("r#") else seg for seg in segs]


def _strip_args(s: str) -> Optional[str]:
    """Drop balanced `<...>` / `(...)` groups and an Fn-sugar `-> Ret` tail;
    None on unbalanced text."""
    out: List[str] = []
    depth = 0
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "-" and s[i + 1:i + 2] == ">":
            if depth == 0:
                break  # `Fn(u8) -> u8`: the return type is not part of the path
            i += 2
            continue
        if ch in "<(":
            depth += 1
        elif ch in ">)":
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0:
            out.append(ch)
        i += 1
    if depth != 0:
        return None
    return "".join(out)


def normalize_rust_path(raw: Any) -> Optional[Tuple[List[str], bool]]:
    """PVIZ-173 (PASS-57): the trait/type PATH named by `raw` with generic
    arguments, Fn sugar, `for<'a>` binders and `dyn`/`~const` qualifiers
    removed -> (segments, leading_global). None for text that names no path
    (lifetimes, `?Sized`, tuples, closures, unbalanced tokens)."""
    s = " ".join(_safe_str(raw).split())
    if not s:
        return None
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    if s.startswith("for <") or s.startswith("for<"):
        rest = _strip_args(s[3:].lstrip())
        if rest is None:
            return None
        s = rest.strip()
    for prefix in ("dyn ", "~const ", "const "):
        if s.startswith(prefix):
            s = s[len(prefix):].strip()
    if not s or s[0] in "'?&*[(!":
        return None
    stripped = _strip_args(s)
    if stripped is None:
        return None
    s = stripped.strip()
    is_global = False
    if s.startswith("::"):
        is_global = True
        s = s[2:].strip()
    segs = [seg.strip() for seg in _PATH_SEP.split(s)] if s else []
    if not segs or not all(_IDENT.match(seg) for seg in segs):
        return None
    return [seg[2:] if seg.startswith("r#") else seg for seg in segs], is_global


def rust_path_label(raw: Any) -> str:
    """Stable label for an external/unresolved path: the normalized path
    (`ext::Visit < 'ast >` -> `ext::Visit`), else the whitespace-collapsed
    raw text."""
    norm = normalize_rust_path(raw)
    if norm is None:
        return " ".join(_safe_str(raw).split())
    segs, is_global = norm
    return ("::" if is_global else "") + "::".join(segs)


def _scope(obj: Any) -> Tuple[ModuleKey, bool]:
    raw = getattr(obj, "lexical_module_path", None) or ()
    if isinstance(raw, str):
        raw = [p for p in raw.split("::")]
    return tuple(_safe_str(p) for p in raw if _safe_str(p)), bool(getattr(obj, "lexical_scope_known", False))


def _body(obj: Any) -> Optional[str]:
    """PVIZ-174: the enclosing body label of a block-local item, else None."""
    if not bool(getattr(obj, "in_fn", False)):
        return None
    return _safe_str(getattr(obj, "fn_scope", None)) or "<fn>"


def _body_prefixes(body: str) -> List[str]:
    """`"outer/inner"` -> ["outer/inner", "outer"] (innermost first)."""
    parts = body.split(_BODY_SEP)
    return [_BODY_SEP.join(parts[:i]) for i in range(len(parts), 0, -1)]


def _body_segment(body: str) -> str:
    return "{fn " + body + "}"


def _file_key(file_id: str, module_path: Any) -> Tuple[ModuleKey, Optional[str]]:
    """File module key and crate name. Without a parser module_path the file
    gets a private pseudo-key: same-file resolution still works, nothing
    cross-file can ever land on it."""
    segs = split_rust_path(module_path)
    if not segs:
        return ("<file>", file_id), None
    return tuple(segs), segs[0]


_LocalKey = Tuple[ModuleKey, str]  # (lexical scope, body label)


class _FileCtx:
    __slots__ = ("file_id", "key", "crate", "uses", "globs", "local_uses", "local_globs", "local_decls")

    def __init__(self, file_id: str, key: ModuleKey, crate: Optional[str]) -> None:
        self.file_id = file_id
        self.key = key
        self.crate = crate
        # lexical scope -> local name -> set of imported path tuples
        self.uses: Dict[ModuleKey, Dict[str, Set[Tuple[str, ...]]]] = {}
        # lexical scope -> set of glob module path tuples
        self.globs: Dict[ModuleKey, Set[Tuple[str, ...]]] = {}
        # PVIZ-174: the same, for `use`s inside one function body
        self.local_uses: Dict[_LocalKey, Dict[str, Set[Tuple[str, ...]]]] = {}
        self.local_globs: Dict[_LocalKey, Set[Tuple[str, ...]]] = {}
        # PVIZ-174: kind -> (lexical scope, body) -> name -> declaration count
        self.local_decls: Dict[str, Dict[_LocalKey, Dict[str, int]]] = {KIND_TRAIT: {}, KIND_TYPE: {}}


def _add_use(uses: Dict[str, Set[Tuple[str, ...]]], globs: Set[Tuple[str, ...]], use: Any) -> None:
    segs = split_rust_path(getattr(use, "path", None))
    if not segs:
        return
    if bool(getattr(use, "is_glob", False)):
        globs.add(tuple(segs))
        return
    if segs[-1] == "self":  # `use a::b::{self}` imports module `b`
        segs = segs[:-1]
        if not segs:
            return
    alias = _safe_str(getattr(use, "alias", None))
    local = alias or segs[-1]
    if not local or local == "_":
        return
    uses.setdefault(local, set()).add(tuple(segs))


class RustTraitIdentityIndex:
    """Built once per parse_cache; `resolve(file_id, impl)` is O(path length
    + imports in that one scope). PASS-57: `resolve_path()` answers the same
    question for any trait/type path seen from any scoped item."""

    def __init__(self, parse_cache: Mapping[str, Any]) -> None:
        # kind -> module key -> simple name -> declaring file ids
        # (module-scope declarations only; block-local items live in
        # _FileCtx.local_decls)
        self._decls: Dict[str, Dict[ModuleKey, Dict[str, Set[str]]]] = {KIND_TRAIT: {}, KIND_TYPE: {}}
        self._traits = self._decls[KIND_TRAIT]
        self._known_modules: Set[ModuleKey] = set()
        self._ctx: Dict[str, _FileCtx] = {}
        # legacy (scope-unknown) fallback: file -> trait names
        self._file_trait_names: Dict[str, Set[str]] = {}
        # PVIZ-118: (trait module key, name) -> declaring files, module-scope
        # AND block-local, to disambiguate owner ids
        self._trait_identity_files: Dict[Tuple[ModuleKey, str], Set[str]] = {}
        # PVIZ-118: (file, trait obj, module key) per scope-known trait decl
        self._trait_decls: List[Tuple[str, Any, ModuleKey]] = []
        # PVIZ-185 (PASS-73): (type module key, name) -> declaring files for
        # every scope-known struct/enum/trait (module-scope and block-local)
        self._type_identity_files: Dict[Tuple[ModuleKey, str], Set[str]] = {}

        for file_id in sorted(parse_cache or {}):
            pf = parse_cache[file_id]
            if _safe_str(getattr(pf, "parse_status", "")) == "error":
                continue
            key, crate = _file_key(file_id, getattr(pf, "module_path", None))
            ctx = _FileCtx(file_id, key, crate)
            self._ctx[file_id] = ctx
            self._add_known(key)

            names: Set[str] = set()
            for attr, kinds in (
                ("traits", (KIND_TRAIT, KIND_TYPE)),
                ("structs", (KIND_TYPE,)),
                ("enums", (KIND_TYPE,)),
            ):
                for item in getattr(pf, attr, None) or ():
                    name = _safe_str(getattr(item, "name", ""))
                    if not name:
                        continue
                    lex, known = _scope(item)
                    body = _body(item)
                    if attr == "traits":
                        names.add(name)
                    if body is not None:
                        for kind in kinds:
                            table = ctx.local_decls[kind].setdefault((lex, body), {})
                            table[name] = table.get(name, 0) + 1
                        if known:
                            tmod = key + lex + (_body_segment(body),)
                            self._type_identity_files.setdefault((tmod, name), set()).add(file_id)
                        if attr == "traits" and known:
                            tmod = key + lex + (_body_segment(body),)
                            self._trait_identity_files.setdefault((tmod, name), set()).add(file_id)
                            self._trait_decls.append((file_id, item, tmod))
                        continue
                    if attr != "traits" and not known:
                        # pre-PASS-57 binary: struct/enum scope unknown -> never
                        # a scoped declaration (only the exact-fq fallback).
                        continue
                    tkey = key + lex
                    self._add_known(tkey)
                    if known:
                        self._type_identity_files.setdefault((tkey, name), set()).add(file_id)
                    for kind in kinds:
                        self._decls[kind].setdefault(tkey, {}).setdefault(name, set()).add(file_id)
                    if attr == "traits":
                        self._trait_identity_files.setdefault((tkey, name), set()).add(file_id)
                        if known:
                            self._trait_decls.append((file_id, item, tkey))
            self._file_trait_names[file_id] = names

            for use in getattr(pf, "use_statements", None) or ():
                lex, known = _scope(use)
                if not known:
                    continue
                body = _body(use)
                if body is not None:
                    lk = (lex, body)
                    _add_use(ctx.local_uses.setdefault(lk, {}), ctx.local_globs.setdefault(lk, set()), use)
                    continue
                _add_use(ctx.uses.setdefault(lex, {}), ctx.globs.setdefault(lex, set()), use)

    def _add_known(self, key: ModuleKey) -> None:
        for i in range(1, len(key) + 1):
            self._known_modules.add(key[:i])

    # -- path resolution ---------------------------------------------------

    def _module_of(
        self, ctx: _FileCtx, scope: ModuleKey, segs: List[str], *, allow_alias: bool,
    ) -> Tuple[Optional[ModuleKey], str]:
        """Resolve a module path (all segments are modules) seen from `scope`.
        Returns (module key, how) or (None, failure kind)."""
        lex = scope[len(ctx.key):]
        if not segs:
            return scope, "fully_qualified"
        head, rest = segs[0], segs[1:]
        if head == "crate":
            if ctx.crate is None:
                return None, "unresolved"
            return (ctx.crate, *rest), "fully_qualified"
        if head in ("self", "super"):
            base = list(scope)
            i = 0
            if segs[0] == "self":
                i = 1
            while i < len(segs) and segs[i] == "super":
                # never climb above the crate root (or a pseudo file key)
                floor = 1 if ctx.crate is not None else 2
                if len(base) <= floor:
                    return None, "unresolved"
                base.pop()
                i += 1
            return tuple(base) + tuple(segs[i:]), "fully_qualified"
        if allow_alias:
            aliased = ctx.uses.get(lex, {}).get(head)
            if aliased:
                if len(aliased) != 1:
                    return None, "ambiguous"
                (target,) = tuple(aliased)
                base, how = self._module_of(ctx, scope, list(target), allow_alias=False)
                if base is None:
                    return None, how
                return base + tuple(rest), "explicit_import"
        child = scope + tuple(segs)
        if child in self._known_modules:
            return child, "fully_qualified"
        if ctx.crate is not None and head == ctx.crate:
            # `crate_name::...` -- e.g. a package's main.rs naming its lib crate.
            return tuple(segs), "crate_name_qualified"
        return None, "external"

    def _lookup(
        self, module: ModuleKey, name: str, how: str, *, own_file: str, own_scope: ModuleKey,
        kind: str = KIND_TRAIT,
    ) -> TraitResolution:
        files = self._decls[kind].get(module, {}).get(name)
        if not files:
            internal = module in self._known_modules or module[:1] == own_scope[:1]
            return TraitResolution("unresolved" if internal else "external")
        if how == "crate_name_qualified":
            how = "fully_qualified"
        elif module == own_scope and own_file in files:
            # `self::T` / `crate::T` at the crate root: the impl's own file is
            # that module, whatever other file shares the key.
            return TraitResolution(how, name, module, own_file)
        if len(files) != 1:
            return TraitResolution("ambiguous")
        (fid,) = tuple(files)
        return TraitResolution(how, name, module, fid)

    def _resolve_import(
        self, ctx: _FileCtx, scope: ModuleKey, target: Tuple[str, ...], rest: List[str], kind: str,
    ) -> TraitResolution:
        """`use target;` binds the local head of a path `head::rest..`."""
        full = list(target) + list(rest)
        module, how = self._module_of(ctx, scope, full[:-1], allow_alias=False)
        if module is None:
            return TraitResolution(how)
        # trait_name is the DECLARED name; an `as` alias is local only
        return self._lookup(
            module, full[-1], "explicit_import", own_file=ctx.file_id, own_scope=scope, kind=kind,
        )

    def _glob_hits(
        self, ctx: _FileCtx, scope: ModuleKey, globs: Set[Tuple[str, ...]], name: str, kind: str,
    ) -> Tuple[Set[Tuple[ModuleKey, str]], bool]:
        """(internal declarations reached through `globs`, any glob left the
        known module set)."""
        hits: Set[Tuple[ModuleKey, str]] = set()
        opaque = False
        for glob in sorted(globs):
            module, _how = self._module_of(ctx, scope, list(glob), allow_alias=False)
            if module is None or module not in self._known_modules:
                opaque = True
                continue
            for fid in self._decls[kind].get(module, {}).get(name) or ():
                hits.add((module, fid))
        return hits, opaque

    def _resolve_in_body(
        self, ctx: _FileCtx, scope: ModuleKey, lex: ModuleKey, body: str, segs: List[str], kind: str,
    ) -> Tuple[Optional[TraitResolution], bool]:
        """PVIZ-174: resolve against the enclosing function bodies, innermost
        first. Returns (resolution or None to continue at module scope,
        shadow_risk: an opaque/external glob in a body could shadow a
        module-scope name)."""
        head = segs[0]
        if head in ("crate", "self", "super"):
            return None, False
        shadow_risk = False
        for b in _body_prefixes(body):
            lk = (lex, b)
            if len(segs) == 1:
                n = ctx.local_decls[kind].get(lk, {}).get(head, 0)
                if n == 1:
                    return TraitResolution("function_local", head, scope + (_body_segment(b),), ctx.file_id), False
                if n > 1:
                    return TraitResolution("ambiguous"), False
                if kind == KIND_TRAIT and ctx.local_decls[KIND_TYPE].get(lk, {}).get(head, 0):
                    # a block-local struct/enum of that name: not a trait
                    return TraitResolution("unresolved"), False
            bound = ctx.local_uses.get(lk, {}).get(head)
            if bound:
                if len(bound) != 1:
                    return TraitResolution("ambiguous"), False
                (target,) = tuple(bound)
                return self._resolve_import(ctx, scope, target, segs[1:], kind), False
            if len(segs) == 1 and ctx.local_globs.get(lk):
                hits, opaque = self._glob_hits(ctx, scope, ctx.local_globs[lk], head, kind)
                if len(hits) == 1:
                    ((module, fid),) = tuple(hits)
                    return TraitResolution("wildcard_import", head, module, fid), False
                if len(hits) > 1:
                    return TraitResolution("ambiguous"), False
                shadow_risk = shadow_risk or opaque
        return None, shadow_risk

    def resolve(self, file_id: str, impl: Any) -> TraitResolution:
        raw = getattr(impl, "trait_name", None)
        if not _safe_str(raw):
            return TraitResolution("inherent")
        return self.resolve_path(file_id, raw, impl, kind=KIND_TRAIT)

    def resolve_path(self, file_id: str, raw: Any, scope_obj: Any, *, kind: str = KIND_TRAIT) -> TraitResolution:
        """Resolve the trait (kind=trait) or type-namespace (kind=type) path
        `raw` as seen from `scope_obj` (an impl, trait, struct, enum or
        function carrying lexical_module_path / in_fn / fn_scope)."""
        norm = normalize_rust_path(raw)
        if norm is None:
            return TraitResolution("unsupported")
        segs, is_global = norm
        if is_global:
            return TraitResolution("external")  # `::serde::Serialize`: an extern crate
        ctx = self._ctx.get(file_id)
        if ctx is None:
            return TraitResolution("unresolved")

        lex, known = _scope(scope_obj)
        if not known:
            # Pre-PASS-35 parser output: keep exactly the legacy rule.
            if kind == KIND_TRAIT and len(segs) == 1 and segs[0] in self._file_trait_names.get(file_id, ()):
                return TraitResolution("same_file", segs[0], None, file_id)
            return TraitResolution("scope_unknown")
        scope = ctx.key + lex

        shadow_risk = False
        body = _body(scope_obj)
        if body is not None:
            local, shadow_risk = self._resolve_in_body(ctx, scope, lex, body, segs, kind)
            if local is not None:
                return local
        res = self._resolve_module_scope(ctx, file_id, scope, lex, segs, kind)
        if shadow_risk and res.proven:
            return TraitResolution("ambiguous")
        return res

    def _resolve_module_scope(
        self, ctx: _FileCtx, file_id: str, scope: ModuleKey, lex: ModuleKey, segs: List[str], kind: str,
    ) -> TraitResolution:
        if len(segs) > 1:
            module, how = self._module_of(ctx, scope, segs[:-1], allow_alias=True)
            if module is None:
                return TraitResolution(how)
            return self._lookup(module, segs[-1], how, own_file=file_id, own_scope=scope, kind=kind)

        name = segs[0]
        # 1. declared in this very scope of this very file. A file is one
        # module, so this is definitive even if another file reports the same
        # module key (a package's lib.rs and main.rs are different crates).
        declared = self._decls[kind].get(scope, {}).get(name)
        if declared and file_id in declared:
            return TraitResolution("lexical_scope" if lex else "same_file", name, scope, file_id)

        # 2. explicit `use` in this scope
        imported = ctx.uses.get(lex, {}).get(name)
        if imported:
            if len(imported) != 1:
                return TraitResolution("ambiguous")
            (target,) = tuple(imported)
            return self._resolve_import(ctx, scope, target, [], kind)

        # 3. glob imports in this scope
        hits, _opaque = self._glob_hits(ctx, scope, ctx.globs.get(lex, set()), name, kind)
        if len(hits) == 1:
            ((module, fid),) = tuple(hits)
            return TraitResolution("wildcard_import", name, module, fid)
        if len(hits) > 1:
            return TraitResolution("ambiguous")
        # prelude/std glob/macro-provided or otherwise unseen name
        return TraitResolution("unresolved")

    # -- PVIZ-118: module-qualified trait owner identity ---------------------

    def _identity(
        self, module: ModuleKey, name: str, file_id: str,
        files: Optional[Mapping[Tuple[ModuleKey, str], Set[str]]] = None,
    ) -> str:
        if module[:1] == ("<file>",):
            parts = [f"<file:{module[1]}>", *module[2:]]
        else:
            parts = list(module)
        ident = "::".join([*parts, name])
        table = self._trait_identity_files if files is None else files
        if len(table.get((module, name), ())) > 1:
            ident += f"@{file_id}"
        return ident

    def type_owner_identity(self, res: TraitResolution) -> Optional[str]:
        """PVIZ-185 (PASS-73): module-qualified identity of a PROVEN
        type-namespace resolution (`resolve_path(.., kind=KIND_TYPE)`), else
        None. Never a simple-name guess."""
        if not res.proven or not res.trait_name or res.trait_module is None or not res.trait_file:
            return None
        return self._identity(res.trait_module, res.trait_name, res.trait_file, self._type_identity_files)

    def owner_identity(self, res: TraitResolution) -> Optional[str]:
        """Module-qualified owner id of a PROVEN trait resolution, else None
        (unproven, or a legacy scope-unknown proof with no module key)."""
        if not res.proven or not res.trait_name or res.trait_module is None or not res.trait_file:
            return None
        return self._identity(res.trait_module, res.trait_name, res.trait_file)

    def glob_type_candidates(self, file_id: str, use: Any) -> List[str]:
        """PVIZ-229 (PASS-89): simple names of the internal types declared
        in the module a glob `use m::*;` item of `file_id` names, resolved
        from the use's own scope. Only candidates: a consumer still proves
        each name with `resolve_path(.., kind=KIND_TYPE)` from the same
        scope (own declarations, explicit uses and competing globs win)."""
        ctx = self._ctx.get(file_id)
        if ctx is None or not bool(getattr(use, "is_glob", False)):
            return []
        lex, known = _scope(use)
        if not known:
            return []
        segs = split_rust_path(getattr(use, "path", None))
        if segs and segs[-1] == "*":
            segs = segs[:-1]
        if not segs:
            return []
        module, _how = self._module_of(ctx, ctx.key + lex, list(segs), allow_alias=False)
        if module is None or module not in self._known_modules:
            return []
        return sorted(self._decls[KIND_TYPE].get(module, {}))

    def trait_declarations(self) -> Iterator[Tuple[str, Any, str]]:
        """(file id, RustTrait, module-qualified owner id) for every trait
        declaration whose scope is known, in deterministic file order."""
        for file_id, trait, module in self._trait_decls:
            yield file_id, trait, self._identity(module, _safe_str(getattr(trait, "name", "")), file_id)


def build_rust_trait_identity_index(parse_cache: Mapping[str, Any]) -> RustTraitIdentityIndex:
    return RustTraitIdentityIndex(parse_cache)
