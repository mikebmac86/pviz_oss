# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/rust/rust_call_graph.py
"""
Rust function-level call resolver (PVIZ-005 PASS-7 / PVIZ-034).

Consumes the `calls` evidence newly emitted by rustparser_cli (function-body
ExprCall / ExprMethodCall walk, added in this pass) together with the
already-extracted `impls` (type -> method names), `use_statements`
(import aliases) and `module_path` facts to classify every call site.

Resolution scope (conservative, mirrors the Python/Ruby resolvers):
  - same-file free-function calls (PVIZ-184, PASS-73: a bare call from a
    function body first binds to a block-local `fn` declared in that body or
    an enclosing one, innermost first, with identity
    `<file>#{fn <body>}.<name>`; block-local fns are never module functions)
  - same-file associated-function / method calls (`Self::x`, `Type::x`,
    `self.x()`) where the impl is declared in the same file
  - cross-file calls reached through an explicit `use` alias or a fully
    qualified `crate::...` path that resolves to a known module
  - PVIZ-222 (PASS-83): a `Type::m` / `Self::m` / `self.m()` / produced-
    receiver call whose `m` is not declared by any impl of `Type` in its
    file, but is the DEFAULT body of a trait that `Type` implements there
    (trait identity proven by rust_trait_identity) without overriding `m`,
    resolves to the trait's default `<trait file>#Trait.m`
    (`rust_trait_default_method_call`); several such traits, or an unproven
    trait impl beside the candidate, give AMBIGUOUS
    `rust_trait_default_method_ambiguous` with possible callees.
  - PVIZ-242 (PASS-93): impls are indexed by the OWNER IDENTITY of their
    target (PVIZ-185) across all files, so a `Type::m` / `Self::m` /
    `self.m()` / produced-receiver call sees inherent methods
    (`rust_cross_file_impl_method_call`), trait overrides
    (`rust_cross_file_trait_impl_method_call`) and defaults written in any
    file; an unproven trait impl or a blanket `impl<T> Tr for T` providing
    `m` keeps it AMBIGUOUS. UFCS `Trait::m(x)` and calls through generic /
    `dyn` / `impl Trait` parameter receivers, `T::m()` on a type parameter
    and `self.m()` / `Self::m()` inside a trait default body dispatch over
    the trait's implementers: AMBIGUOUS `rust_trait_dispatch_ambiguous`
    with every implementer's override (or the inherited default) as a
    possible callee -- never an edge. `<Type as Trait>::m` is exact
    (`rust_ufcs_trait_impl_method_call` / `rust_ufcs_trait_default_method_call`)
    when `Type` is a proven type with exactly one impl of the trait.
    Paths are resolved from the call site's own scope (rustparser_cli
    `lexical_module_path`, the caller body); older binaries keep the
    PASS-83 same-file rule.
  - anything else (external crate paths, unknown receivers) is left
    UNRESOLVED/AMBIGUOUS/EXTERNAL rather than guessed.
"""
from __future__ import annotations

import dataclasses
import re
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Set, Tuple

from analyzer_store.call_graph_types import CallStatus, ResolvedCall, make_symbol_id
from analyzer_store.producer_chaining import (
    PRODUCER_CHAIN_CONFIDENCE, PRODUCER_CHAIN_EVIDENCE_KIND, UNKNOWN_LEAF, producer_leaf, resolve_producer_chains,
    type_leaf,
)


class _FileSymbols:
    __slots__ = (
        "function_names", "local_functions", "impl_methods", "use_alias_to_path", "crate_name", "type_names",
        "producer_hints", "receiver_binds", "call_sites", "param_names", "fn_use_aliases", "use_alias_conflicts",
        "module_path", "use_module_aliases",
    )

    def __init__(self) -> None:
        # module-scope free functions only
        self.function_names: Set[str] = set()
        # PVIZ-184 (PASS-73): enclosing body label (rustparser_cli fn_scope,
        # "outer", "Store::save", "outer/inner") -> block-local fn names
        self.local_functions: Dict[str, Set[str]] = {}
        self.impl_methods: Dict[str, Set[str]] = {}
        # CR01 (0072): file / inline-module scope `use` aliases only; an alias the
        # file binds to two different paths is removed (use_alias_conflicts).
        self.use_alias_to_path: Dict[str, str] = {}
        # CR01 (0072): `use` inside a function body (rustparser_cli in_fn /
        # fn_scope): body label -> alias -> path, visible only in that body.
        self.fn_use_aliases: Dict[str, Dict[str, str]] = {}
        self.use_alias_conflicts: Set[str] = set()
        # `use a::b::{self}` binds the MODULE `a::b` under `b`. Kept apart from use_alias_to_path, whose
        # entries the call graph reads as items (a function or a type): there a module would be taken for a
        # type whose method is missing. Read by the framework adapters to expand `b::item`.
        self.use_module_aliases: Dict[str, str] = {}
        self.crate_name: Optional[str] = None
        # PVIZ-067: struct/enum simple names declared in this file, used to
        # resolve a producer's returned simple type name to its declaring
        # file.
        self.type_names: Set[str] = set()
        self.producer_hints: List[Any] = []
        # PVIZ-071 (PASS-21): per-call-site receiver-binding evidence (see
        # rustparser_cli's rust_collect_receiver_binds doc comment).
        self.receiver_binds: List[Any] = []
        # PVIZ-242 (PASS-93): (caller name, owner, caller_scope, callee path)
        # -> first `kind == "call"` site, so a producer value site resolves
        # from its call's own scope.
        self.call_sites: Dict[Tuple[str, Optional[str], Optional[str], str], Any] = {}
        # CR01-C: body label (as _caller_body spells it) -> the identifiers
        # its parameters bind. A parameter binding shadows every item of the
        # same name in the value namespace inside that body.
        self.param_names: Dict[str, Set[str]] = {}


_BINDING_IDENT = re.compile(r"(?<![A-Za-z0-9_:])([a-z_][a-z0-9_]*)(?![A-Za-z0-9_]*\s*(?:::|\{|\())")
_PATTERN_KEYWORDS = frozenset({"mut", "ref", "self", "_"})


def _param_bindings(fn: Any) -> Set[str]:
    """CR01-C: identifiers bound by a fn's parameter patterns (`helper`,
    `mut x`, `(a, b)`, `&y`). Rust bindings are lower-case identifiers;
    paths (`Point {..}`, `Some(..)`, `a::b`) and keywords are not bindings."""
    out: Set[str] = set()
    for prm in getattr(fn, "params_rich", None) or ():
        pat = str(getattr(prm, "name", None) or "")
        for m in _BINDING_IDENT.finditer(pat):
            if m.group(1) not in _PATTERN_KEYWORDS:
                out.add(m.group(1))
    return out


def _absolute_use_path(path: str, file_module: Optional[str], use: Any) -> Optional[str]:
    """`super::a::B` written in module `crate::x::y` (file module + the `use`'s inline modules) -> `crate::x::a::B`;
    None when the module is not known (an inline-module `use` from CLI output without lexical scope, or a `use`
    inside a fn body, whose `self` is the enclosing module but is not tracked here) or `super` leaves the crate."""
    if not file_module or bool(getattr(use, "in_fn", False)):
        return None
    lexical = tuple(str(x) for x in getattr(use, "lexical_module_path", None) or ())
    if lexical and not bool(getattr(use, "lexical_scope_known", False)):
        return None
    base = str(file_module).split("::") + list(lexical)
    segs = path.split("::")
    while segs and segs[0] in ("self", "super"):
        if segs.pop(0) == "super":
            if len(base) <= 1:
                return None
            base.pop()
    return "::".join(base + segs) if segs else None


def _collect_file_symbols(parsed: Any, module_path: Optional[str] = None) -> _FileSymbols:
    out = _FileSymbols()

    for fn in getattr(parsed, "functions", None) or ():
        name = getattr(fn, "name", None)
        if not name:
            continue
        if bool(getattr(fn, "in_fn", False)):
            body = str(getattr(fn, "fn_scope", None) or "").strip()
            if body:
                out.local_functions.setdefault(body, set()).add(str(name))
            continue
        out.function_names.add(str(name))

    def _scope_prefix(item: Any) -> str:
        if bool(getattr(item, "in_fn", False)):
            body = str(getattr(item, "fn_scope", None) or "").strip()
            return f"{body}/" if body else ""
        return ""

    for fn in getattr(parsed, "functions", None) or ():
        if getattr(fn, "name", None):
            label = _scope_prefix(fn) + str(fn.name)
            out.param_names.setdefault(label, set()).update(_param_bindings(fn))
    for impl in getattr(parsed, "impls", None) or ():
        target = str(getattr(impl, "target", "") or "").replace(" ", "")
        if not target:
            continue
        for m in getattr(impl, "methods_rich", None) or ():
            if getattr(m, "name", None):
                label = _scope_prefix(impl) + f"{target}::{m.name}"
                out.param_names.setdefault(label, set()).update(_param_bindings(m))

    for st in getattr(parsed, "structs", None) or ():
        name = getattr(st, "name", None)
        if name:
            out.type_names.add(str(name))
    for en in getattr(parsed, "enums", None) or ():
        name = getattr(en, "name", None)
        if name:
            out.type_names.add(str(name))

    out.producer_hints = list(getattr(parsed, "producer_hints", None) or ())
    for call in getattr(parsed, "calls", None) or ():
        if str(getattr(call, "kind", "") or "") != "call":
            continue
        key = (
            str(getattr(call, "caller_name", "") or ""), getattr(call, "caller_owner", None),
            str(getattr(call, "caller_scope", None) or "").strip() or None, str(getattr(call, "callee_path", "") or ""),
        )
        out.call_sites.setdefault(key, call)
    out.receiver_binds = list(getattr(parsed, "receiver_binds", None) or ())

    for impl in getattr(parsed, "impls", None) or ():
        target = str(getattr(impl, "target", "") or "").strip()
        if not target:
            continue
        methods = out.impl_methods.setdefault(target, set())
        for m in getattr(impl, "methods", None) or ():
            if isinstance(m, str) and m:
                methods.add(m)

    file_module = module_path or getattr(parsed, "module_path", None)
    for use in getattr(parsed, "use_statements", None) or ():
        if bool(getattr(use, "is_glob", False)):
            continue
        path = str(getattr(use, "path", "") or "").strip()
        if not path:
            continue
        if path.split("::", 1)[0] in ("self", "super"):
            # `use super::{Semaphore, ..};` / `use self::a::B;`: relative to the module the `use` is written in (the
            # file's module plus any inline `mod` around it), rewritten to the absolute module path every lookup reads
            path = _absolute_use_path(path, file_module, use) or path
        if path.endswith("::self") and not getattr(use, "alias", None) and not bool(getattr(use, "in_fn", False)):
            # `use axum::middleware::{self, Next};`: `middleware` stands for the module `axum::middleware`
            module = path[: -len("::self")]
            if module:
                out.use_module_aliases.setdefault(module.rsplit("::", 1)[-1], module)
        alias = getattr(use, "alias", None)
        local_name = str(alias) if alias else path.rsplit("::", 1)[-1]
        if not local_name:
            continue
        body = str(getattr(use, "fn_scope", None) or "").strip()
        if bool(getattr(use, "in_fn", False)) and body:
            out.fn_use_aliases.setdefault(body, {})[local_name] = path
            continue
        prev = out.use_alias_to_path.get(local_name)
        if prev is not None and prev != path:
            out.use_alias_conflicts.add(local_name)
        out.use_alias_to_path.setdefault(local_name, path)
    for name in out.use_alias_conflicts:
        out.use_alias_to_path.pop(name, None)

    module_path = module_path or getattr(parsed, "module_path", None)
    out.module_path = str(module_path) if module_path else None  # Phase 4 audit G2 (`self::` / `super::`)
    if module_path:
        out.crate_name = str(module_path).split("::", 1)[0]

    return out


_DISPATCH_REASON = "rust_trait_dispatch_ambiguous"
_DECLARED_DISPATCH_REASON = "rust_trait_declared_method_dispatch"  # fork patch 0124

# (status, confidence, reason, callee_file, callee_symbol, possible callees)
_Outcome = Tuple[str, float, str, Optional[str], Optional[str], List[str]]


class _ImplEntry(NamedTuple):
    """One impl block: its file and target spelling (the call-graph owner
    chain `file#<target>.m`), the proven trait it implements (trait file,
    trait name; None for an inherent impl) and its own method names.
    `proven` is False for a trait impl whose trait path is not proven
    internal (external / ambiguous / block-local trait)."""

    file: str
    target: str
    trait: Optional[Tuple[str, str]]
    proven: bool
    methods: frozenset


class _CallScope:
    """Scope object `RustTraitIdentityIndex.resolve_path` reads for a path
    written in a caller's body (`in_fn` + `fn_scope` = the caller body) or
    signature (`fn_scope` = the caller's enclosing body, if any)."""

    __slots__ = ("lexical_module_path", "lexical_scope_known", "in_fn", "fn_scope")

    def __init__(self, lexical: Tuple[str, ...], body: Optional[str]) -> None:
        self.lexical_module_path = tuple(lexical)
        self.lexical_scope_known = True
        self.in_fn = body is not None
        self.fn_scope = body


class _SiteFacts:
    """PVIZ-242 (PASS-93): the scope-dependent facts of one call site
    (rustparser_cli lexical_module_path / caller_trait_default / qself_*).
    `body` scope resolves paths written in the body, `sig` scope paths
    written in the caller's signature (receiver bounds)."""

    __slots__ = (
        "body", "sig", "lexical", "trait_default", "qself_type", "qself_trait", "impl_key",
        "generic_qualifier", "qualifier_bounds", "receiver_bounds",
    )

    def __init__(self, call: Any, file_id: str, caller_body: str) -> None:
        known = bool(getattr(call, "lexical_scope_known", False))
        lexical = tuple(getattr(call, "lexical_module_path", None) or ())
        scope = str(getattr(call, "caller_scope", None) or "").strip() or None
        self.lexical = lexical if known else None
        self.body = _CallScope(lexical, caller_body) if known else None
        self.sig = _CallScope(lexical, scope) if known else None
        self.trait_default = bool(getattr(call, "caller_trait_default", False))
        self.qself_type = str(getattr(call, "qself_type", None) or "").strip() or None
        self.qself_trait = str(getattr(call, "qself_trait", None) or "").strip() or None
        self.generic_qualifier = bool(getattr(call, "generic_qualifier", False))
        self.qualifier_bounds = [str(b) for b in getattr(call, "qualifier_bounds", None) or ()]
        self.receiver_bounds = [str(b) for b in getattr(call, "receiver_bounds", None) or ()]
        owner = str(getattr(call, "caller_owner", None) or "").strip()
        # (file, impl target, lexical scope, enclosing body) of the impl whose
        # method is the caller (rustparser_cli: an impl method's caller_scope
        # is the impl's own fn_scope).
        self.impl_key = (file_id, owner, lexical, scope) if known and owner else None


# ---------------------------------------------------------------------------
# CR02 (D-RS1): typed receivers. A method call whose receiver has a WRITTEN
# concrete type is resolved as the path `<Type>::<method>` through the SAME
# cascade a `Type::f(..)` call uses (_resolve_rust_callee_path), so import /
# module / impl identity and trait-default dispatch are shared:
#   - a never-rebound parameter (rustparser_cli receiver_param_type);
#   - `self.field` / `self.0` of the caller's impl type, from the struct's
#     own field types (same file, one declaration, not a struct type param);
#   - a builder chain link `<recv>.m(..)` whose receiver call resolved to an
#     internal fn returning `Self` / `&Self` / `&mut Self` / its own type.
# Rust method calls on a concrete type are statically dispatched; type
# parameters, `dyn` / `impl` traits and non-path types never get here.
# Outcomes: RESOLVED_INTERNAL `rust_typed_receiver_method_call` (chains:
# `rust_builder_chain_method_call`); an AMBIGUOUS dispatch set from the
# cascade is kept; EXTERNAL `rust_typed_receiver_external_method` only for a
# type no internal declaration is named like and a method no internal trait
# declares (an internal trait may be implemented for an external type);
# anything else leaves the row unchanged. Box / Rc / Arc auto-deref to the
# pointee, except for methods the pointer's own std traits supply.
# ---------------------------------------------------------------------------

# an impl owner as symbols spell it: `Foo` or a generic `JoinSet < T >` / `Wrapper < 'a , W >`
_OWNER_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\s*<.*>)?$")
_REF_PREFIX = re.compile(r"^&\s*(?:'[A-Za-z_][A-Za-z0-9_]*\s+)?(?:mut\s+)?")
# spaces already removed (`&mutSelf`, `&'amutFoo`): `mut` before an upper-case type head
_REF_PREFIX_TIGHT = re.compile(r"^&(?:'[A-Za-z_][A-Za-z0-9_]*?(?=mut[A-Z]|[A-Z(\[]))?(?:mut(?=[A-Z(\[]))?")
_TYPE_PATH = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*::)*[A-Za-z_][A-Za-z0-9_]*$")
_SMART_POINTERS = frozenset({"Box", "Rc", "Arc"})
_DYN_OR_IMPL = re.compile(r"(?:^|[<,&(])(?:dyn|impl)(?:[A-Z<'(]|$)")
_POINTER_TRAIT_METHODS = frozenset({
    "clone", "clone_from", "deref", "deref_mut", "as_ref", "as_mut", "borrow", "borrow_mut", "fmt", "eq", "ne",
    "cmp", "partial_cmp", "lt", "le", "gt", "ge", "hash", "drop", "to_owned", "to_string", "into", "try_into",
    "from", "default", "type_id", "into_iter", "iter", "next", "poll", "call", "call_mut", "call_once",
})


def _strip_refs(text: str) -> str:
    t = str(text or "").strip()
    while t.startswith("&"):
        m = _REF_PREFIX.match(t) if " " in t else _REF_PREFIX_TIGHT.match(t)
        if not m or m.end() == 0:
            break
        t = t[m.end():].lstrip()
    t = t.replace(" ", "")
    while t.startswith("(") and t.endswith(")") and "," not in t:
        t = t[1:-1]
    return t


def _split_generic(t: str) -> Optional[Tuple[str, str]]:
    """(base path, generic argument text) of `a::B<C,D>`; ('a::B', '') without arguments; None otherwise."""
    if "<" not in t:
        return (t, "") if _TYPE_PATH.match(t) else None
    base, _, rest = t.partition("<")
    if not rest.endswith(">") or not _TYPE_PATH.match(base):
        return None
    return base, rest[:-1]


def _typed_receiver_base(text: str) -> Optional[Tuple[str, bool]]:
    """(base type path, through a smart pointer) of a written receiver type, or None."""
    t = _strip_refs(text)
    sp = _split_generic(t)
    if sp is None:
        return None
    base, args = sp
    if base.rsplit("::", 1)[-1] in _SMART_POINTERS and args:
        depth = 0
        for ch in args:
            depth += ch in "<([" and 1 or 0
            depth -= ch in ">)]" and 1 or 0
            if ch == "," and depth == 0:
                return None
        inner = _split_generic(_strip_refs(args))
        if inner is None or args.startswith(("dyn", "impl")):
            return None
        return inner[0], True
    return base, False


class _DeclaringScope:
    """Fork patch 0133: the call-shaped facts `_SiteFacts` reads, for a path written in the signature of a free fn
    declared in the inline module `lexical` (no caller body, no impl, no qualified-self facts)."""

    __slots__ = ("lexical_scope_known", "lexical_module_path", "caller_scope", "caller_owner")

    def __init__(self, lexical: Tuple[str, ...]) -> None:
        self.lexical_scope_known = True
        self.lexical_module_path = tuple(lexical)
        self.caller_scope = None
        self.caller_owner = None


class _RustTypedIndex:
    """CR02 (D-RS1): repository-wide facts the typed-receiver rules need."""

    def __init__(self, parse_cache: Mapping[str, Any], files: Set[str]) -> None:
        self.internal_type_names: Set[str] = set()
        self.trait_method_names: Set[str] = set()
        # (file, owner, method) -> written return types (spaces removed)
        self.returns: Dict[Tuple[str, str, str], Set[str]] = {}
        # Fork patch 0112 (CALLGRAPH-02): type parameters in scope of each impl method (impl + method generics), and the
        # same two tables for module-scope free functions, keyed (file, name)
        self.return_generics: Dict[Tuple[str, str, str], Set[str]] = {}
        self.fn_returns: Dict[Tuple[str, str], Set[str]] = {}
        self.fn_generics: Dict[Tuple[str, str], Set[str]] = {}
        # Fork patch 0133: the inline-module path each module-scope free fn is declared in (None = not known)
        self.fn_lexical: Dict[Tuple[str, str], Set[Optional[Tuple[str, ...]]]] = {}
        # (file, struct name) -> ([(field name or index, type)], struct type params); None when declared twice
        self.structs: Dict[Tuple[str, str], Optional[Tuple[List[Tuple[str, str]], Set[str]]]] = {}
        # (file, enum name) -> ({variant: [(field name or index, type)]}, enum type params); None when declared twice
        self.enums: Dict[Tuple[str, str], Optional[Tuple[Dict[str, List[Tuple[str, str]]], Set[str]]]] = {}
        # (file, CONST / STATIC name) -> its written type; "" when the file declares the name with different types
        self.const_types: Dict[Tuple[str, str], str] = {}
        for file_id, parsed in parse_cache.items():
            if file_id not in files:
                continue
            for item in list(getattr(parsed, "consts", None) or ()) + list(getattr(parsed, "statics", None) or ()):
                # the type text keeps its spaces: `& 'static str` (the reference reader needs them around lifetimes)
                cname, cty = str(getattr(item, "name", "") or ""), " ".join(str(getattr(item, "ty", "") or "").split())
                if cname and cty:
                    prev = self.const_types.get((file_id, cname))
                    self.const_types[(file_id, cname)] = cty if prev in (None, cty) else ""
        for file_id, parsed in parse_cache.items():
            if file_id not in files:
                continue
            for kind in ("structs", "enums", "traits", "type_aliases"):
                for item in getattr(parsed, kind, None) or ():
                    if getattr(item, "name", None):
                        self.internal_type_names.add(str(item.name))
            for tr in getattr(parsed, "traits", None) or ():
                self.trait_method_names.update(str(m) for m in getattr(tr, "methods", None) or () if m)
                self.trait_method_names.update(
                    str(m.name) for m in getattr(tr, "methods_rich", None) or () if getattr(m, "name", None)
                )
            for impl in getattr(parsed, "impls", None) or ():
                target = str(getattr(impl, "target", "") or "").strip()
                for m in getattr(impl, "methods_rich", None) or ():
                    if getattr(m, "name", None):
                        self.returns.setdefault((file_id, target, str(m.name)), set()).add(
                            str(getattr(m, "return_type", None) or "").replace(" ", "")
                        )
                        self.return_generics.setdefault((file_id, target, str(m.name)), set()).update(
                            _generic_param_names(getattr(impl, "generics", None))
                            | _generic_param_names(getattr(m, "generics", None))
                        )
            for fn in getattr(parsed, "functions", None) or ():
                if not getattr(fn, "name", None) or bool(getattr(fn, "in_fn", False)):
                    continue
                self.fn_returns.setdefault((file_id, str(fn.name)), set()).add(
                    str(getattr(fn, "return_type", None) or "").replace(" ", "")
                )
                self.fn_generics.setdefault((file_id, str(fn.name)), set()).update(
                    _generic_param_names(getattr(fn, "generics", None))
                )
                self.fn_lexical.setdefault((file_id, str(fn.name)), set()).add(
                    tuple(str(x) for x in getattr(fn, "lexical_module_path", None) or ())
                    if bool(getattr(fn, "lexical_scope_known", False)) else None
                )
            for en in getattr(parsed, "enums", None) or ():
                if not getattr(en, "name", None) or bool(getattr(en, "in_fn", False)):
                    continue
                ekey = (file_id, str(en.name))
                if ekey in self.enums:
                    self.enums[ekey] = None
                    continue
                variants: Dict[str, List[Tuple[str, str]]] = {}
                for v in getattr(en, "variants_rich", None) or ():
                    if getattr(v, "name", None):
                        variants[str(v.name)] = [
                            (str(f.name) if getattr(f, "name", None) else str(i), str(getattr(f, "ty", None) or ""))
                            for i, f in enumerate(getattr(v, "fields", None) or ())
                        ]
                self.enums[ekey] = (variants, _generic_param_names(getattr(en, "generics", None)))
            for st in getattr(parsed, "structs", None) or ():
                if not getattr(st, "name", None) or bool(getattr(st, "in_fn", False)):
                    continue
                key = (file_id, str(st.name))
                if key in self.structs:
                    self.structs[key] = None
                    continue
                fields = [
                    (str(f.name) if getattr(f, "name", None) else str(i), str(getattr(f, "ty", None) or ""))
                    for i, f in enumerate(getattr(st, "fields_rich", None) or ())
                ]
                self.structs[key] = (fields, _generic_param_names(getattr(st, "generics", None)))
        # Where a repository trait's methods can reach a value of a type the repository does not declare: the trait
        # is implemented for that type (`impl Sink for Vec<u8>`, `impl Foo for [u8]` -> "Vec" / "[]" / "str"), or
        # for every type (`impl<T: AsRef<[u8]>> Foo for T`, a blanket impl).
        trait_methods: Dict[str, Set[str]] = {}
        for file_id, parsed in parse_cache.items():
            if file_id not in files:
                continue
            for tr in getattr(parsed, "traits", None) or ():
                names = {str(m) for m in getattr(tr, "methods", None) or () if m}
                names |= {str(m.name) for m in getattr(tr, "methods_rich", None) or () if getattr(m, "name", None)}
                trait_methods.setdefault(str(getattr(tr, "name", "") or ""), set()).update(names)
        self.blanket_trait_methods: Set[str] = set()
        self.foreign_trait_methods: Dict[str, Set[str]] = {}
        for file_id, parsed in parse_cache.items():
            if file_id not in files:
                continue
            for impl in getattr(parsed, "impls", None) or ():
                tname = str(getattr(impl, "trait_name", "") or "").replace(" ", "")
                if not tname:
                    continue
                tname = tname.split("<", 1)[0].rsplit("::", 1)[-1]
                methods = trait_methods.get(tname) or set(
                    str(m.name) for m in getattr(impl, "methods_rich", None) or () if getattr(m, "name", None))
                key = _foreign_type_key(str(getattr(impl, "target", "") or ""))
                if key is None:
                    continue
                if key in _generic_param_names(getattr(impl, "generics", None)):
                    self.blanket_trait_methods.update(methods)
                elif key not in self.internal_type_names:
                    self.foreign_trait_methods.setdefault(key, set()).update(methods)

    def repo_trait_may_apply(self, type_key: Optional[str], method: str) -> bool:
        """A repository trait method named `method` may be what a value of the non-repository type `type_key`
        ("Vec", "[]", "str", "Duration", ..) calls: a blanket impl declares it, or an impl for that type does. An
        unknown type (None) keeps the strict rule: any repository trait declaring the name."""
        if type_key is None:
            return method in self.trait_method_names
        return method in self.blanket_trait_methods or method in self.foreign_trait_methods.get(type_key, ())

    def declared_value_type(
        self, callee_file: str, callee_symbol: str, *, unwrap: bool, element: Optional[int] = None,
    ) -> Optional[Tuple[str, Optional[str]]]:
        """Fork patch 0112 (CALLGRAPH-02): (written type, impl owner) of the value a resolved internal fn / assoc fn
        returns, from its DECLARED return type (`-> Foo`, `-> Self`, with `unwrap`: the first argument of
        `Result<Foo, _>` / `Option<Foo>`). None unless that type is a concrete named type: generic parameters of the fn or
        its impl, `impl` / `dyn` types, associated types (`Self::Item`), tuples and arrays give no evidence."""
        qual = callee_symbol.split("#", 1)[-1]
        owner, _, name = qual.rpartition(".")
        if not name or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
            return None
        if owner:
            if not _OWNER_KEY.match(owner):  # `Foo`, or a generic impl owner `JoinSet < T >`
                return None
            rets = self.returns.get((callee_file, owner, name))
            generics = self.return_generics.get((callee_file, owner, name), set())
        else:
            rets = self.fn_returns.get((callee_file, name))
            generics = self.fn_generics.get((callee_file, name), set())
        if not rets or len(rets) != 1:
            return None
        ret = _strip_refs(next(iter(rets)))
        if unwrap:
            sp = _split_generic(ret)
            if sp is None or sp[0].rsplit("::", 1)[-1] not in ("Result", "Option") or not sp[1]:
                return None
            depth = 0
            first = []
            for ch in sp[1]:
                depth += ch in "<([" and 1 or 0
                depth -= ch in ">)]" and 1 or 0
                if ch == "," and depth == 0:
                    break
                first.append(ch)
            ret = _strip_refs("".join(first))
        if element is not None:
            # `-> (Sender<T>, Receiver<T>)`: element `element` of the declared tuple
            if not (ret.startswith("(") and ret.endswith(")")):
                return None
            parts, depth, cur = [], 0, []
            for ch in ret[1:-1]:
                if ch == "," and depth == 0:
                    parts.append("".join(cur))
                    cur = []
                    continue
                depth += ch in "<([" and 1 or 0
                depth -= ch in ">)]" and 1 or 0
                cur.append(ch)
            if cur:
                parts.append("".join(cur))
            if element >= len(parts):
                return None
            ret = _strip_refs(parts[element])
        # spaces are already removed: `dyn Foo` is `dynFoo`, `impl Iterator<..>` is `implIterator<..>`
        if not ret or ret.startswith(("(", "[", "*")) or "Self::" in ret or _DYN_OR_IMPL.search(ret):
            return None
        sp = _split_generic(ret)
        if sp is None:
            return None
        base = sp[0]
        if base.split("::", 1)[0] in generics or (base == "Self" and not owner):
            return None
        return ret, (owner or None)

    def fn_declaring_site(self, callee_file: str, callee_symbol: str) -> Optional["_SiteFacts"]:
        """Fork patch 0133: the scope a free fn's signature is written in, when the fn is declared in ONE inline
        module (`mod tests { use crate::tests::TempDir; fn tmpdir() -> TempDir {..} }`): the names of its declared
        return type are that module's `use` names, not the file's. None for a file-scope fn (the file scope is what
        the caller already uses), an impl method, or a name declared in several scopes."""
        qual = callee_symbol.split("#", 1)[-1]
        if not qual or "." in qual:
            return None
        scopes = self.fn_lexical.get((callee_file, qual))
        if not scopes or len(scopes) != 1:
            return None
        lexical = next(iter(scopes))
        if not lexical:
            return None
        return _SiteFacts(_DeclaringScope(lexical), callee_file, "")

    def variant_payload_type(self, enum_file: str, enum_name: str, variant: str, slot: str) -> Optional[str]:
        """The declared type of payload `slot` (tuple index or field name) of `enum_name::variant` in `enum_file`;
        None unless it is a concrete type (not one of the enum's type parameters, not `Self`)."""
        got = self.enums.get((enum_file, enum_name))
        if not got:
            return None
        variants, type_params = got
        hits = [t for n, t in variants.get(variant, ()) if n == slot]
        if len(hits) != 1:
            return None
        base = _typed_receiver_base(hits[0])
        if base is None or base[0].split("::", 1)[0] in type_params or base[0] == "Self":
            return None
        return hits[0]

    def struct_fields(self, scope_file: str, name: str) -> Optional[Tuple[str, List[Tuple[str, str]], Set[str]]]:
        """(declaring file, fields, type params) of the struct `name`: the one `scope_file` declares, else the only
        one the repository declares by that name. None when unknown or ambiguous."""
        name = name.rsplit("::", 1)[-1]
        got = self.structs.get((scope_file, name))
        if got:
            return scope_file, got[0], got[1]
        if self._structs_by_name is None:
            self._structs_by_name = {}
            for (f, n), v in self.structs.items():
                self._structs_by_name.setdefault(n, []).append((f, v))
        hits = [(f, v) for f, v in self._structs_by_name.get(name, ()) if v]
        if len(hits) != 1:
            return None
        return hits[0][0], hits[0][1][0], hits[0][1][1]

    _structs_by_name: Optional[Dict[str, List[Tuple[str, Any]]]] = None

    def self_field_type(self, file_id: str, owner: Optional[str], receiver: str) -> Optional[str]:
        if not owner or not receiver.startswith("self.") or receiver.count(".") != 1:
            return None
        name = receiver[len("self."):]
        got = self.structs.get((file_id, str(owner).replace(" ", "").split("<", 1)[0]))
        if not got:
            return None
        fields, type_params = got
        hits = [t for n, t in fields if n == name]
        if len(hits) != 1:
            return None
        base = _typed_receiver_base(hits[0])
        if base is None or base[0].split("::", 1)[0] in type_params or base[0] == "Self":
            return None
        return hits[0]


def _typed_receiver_outcome(
    tindex: _RustTypedIndex, type_text: str, method: str, *, own: "_FileSymbols", own_file_id: str,
    caller_owner: Optional[str], file_symbols: Mapping[str, "_FileSymbols"], module_index: Mapping[str, str],
    trait_defaults: Optional[_RustTraitDefaults], site: Optional[_SiteFacts], reason_ok: str,
) -> Optional[_Outcome]:
    got = _typed_receiver_base(type_text)
    if got is None:
        # `buf: &[u8]` / `&mut [T]` / `&str` / `[u8; 4]`: a slice, str or array -- its methods are std's, unless a
        # trait of the repository declares the name (it may be implemented for the std type)
        if _is_std_builtin_type(type_text) and not tindex.repo_trait_may_apply(_foreign_type_key(type_text), method):
            return CallStatus.EXTERNAL.value, 0.7, "rust_typed_receiver_external_method", None, None, []
        return None
    base, pointer = got
    if pointer and method in _POINTER_TRAIT_METHODS:
        return None
    if base == "Self" and (not caller_owner or (site is not None and site.trait_default)):
        return None
    possible: List[str] = []
    status, conf, reason, cfile, csym = _resolve_rust_callee_path(
        f"{base}::{method}", own=own, own_file_id=own_file_id, caller_owner=caller_owner,
        file_symbols=file_symbols, module_index=module_index, caller_body=None,
        trait_defaults=trait_defaults, possible_out=possible, site=site,
    )
    if status == CallStatus.RESOLVED_INTERNAL.value and cfile and csym:
        return status, 0.8, reason_ok, cfile, csym, []
    if status == CallStatus.AMBIGUOUS.value and possible:
        return status, conf, reason, None, None, sorted(set(possible))
    if (
        status == CallStatus.EXTERNAL.value and not pointer and base != "Self"
        and not tindex.repo_trait_may_apply(base.rsplit("::", 1)[-1], method)
        and (
            base.rsplit("::", 1)[-1] not in tindex.internal_type_names
            # `cx: &mut Context<'_>` with `use std::task::Context;` in a repository that also declares a `Context`
            or _std_rooted(own, f"{base}::{method}", None, tindex)
        )
    ):
        return CallStatus.EXTERNAL.value, 0.7, "rust_typed_receiver_external_method", None, None, []
    return None


def _producer_type_head(path: str) -> Optional[str]:
    """`Vec::new` / `std::vec::Vec::with_capacity` -> "Vec" (the type an assoc fn is called on, by the Upper-case
    convention); None for a free fn (`thread::spawn`, `mpsc::channel`), whose value type is not known here."""
    segs = [s for s in path.rstrip("?").split("::") if s]
    return segs[-2] if len(segs) >= 2 and segs[-2][:1].isupper() else None


def _foreign_type_key(type_text: str) -> Optional[str]:
    """The key `repo_trait_may_apply` reads for a written type: "[]" for a slice / array, "str", else the last
    segment of the base path (`std::vec::Vec<u8>` -> "Vec", `&'a T` -> "T"); None for anything else (tuples, fn
    pointers, `dyn` / `impl`)."""
    t = _strip_refs(" ".join(str(type_text or "").split()))
    if t == "str":
        return "str"
    if t.startswith("[") and t.endswith("]"):
        return "[]"
    sp = _split_generic(t)
    return sp[0].rsplit("::", 1)[-1] if sp is not None else None


def _is_std_builtin_type(type_text: str) -> bool:
    """A written slice / str / array type: `&[u8]`, `&mut [T]`, `&'a str`, `[u8; 4]`, `Box<[u8]>` is NOT here
    (a path type)."""
    t = _strip_refs(type_text)
    return t == "str" or (t.startswith("[") and t.endswith("]"))


def _chain_return_owner(tindex: _RustTypedIndex, callee_file: str, callee_symbol: str) -> Optional[str]:
    """The impl type a resolved internal method / assoc fn returns ITSELF as (`Self`, `&mut Self`, `Owner`)."""
    qual = callee_symbol.split("#", 1)[-1]
    owner, _, name = qual.rpartition(".")
    if not owner or not _OWNER_KEY.match(owner):
        return None
    rets = tindex.returns.get((callee_file, owner, name))
    if not rets or len(rets) != 1:
        return None
    ret = _strip_refs(next(iter(rets)))
    return owner if ret in ("Self", owner) else None


def _generic_param_names(generics: Any) -> Set[str]:
    """Type-parameter names of an impl's `< T : X , 'a , const N : usize >`
    text (lifetimes and const params excluded)."""
    text = str(generics or "").strip()
    if not text.startswith("<") or not text.endswith(">"):
        return set()
    out: Set[str] = set()
    depth = 0
    cur: List[str] = []
    params: List[str] = []
    for ch in text[1:-1]:
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth -= 1
        if ch == "," and depth == 0:
            params.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    params.append("".join(cur))
    for prm in params:
        words = prm.split()
        if not words or words[0].startswith("'") or words[0] == "const":
            continue
        name = words[0].split(":", 1)[0].split("=", 1)[0]
        if name.isidentifier():
            out.add(name)
    return out


class _RustTraitDefaults:
    """PVIZ-222 (PASS-83): trait default methods (rustparser_cli
    `has_default`) of each proven module-scope trait, and the legacy
    per (file, impl target spelling) trait-impl table.

    PVIZ-242 (PASS-93): every impl block of the scan indexed by the OWNER
    IDENTITY of its target (`RustTraitIdentityIndex.type_owner_identity`,
    PVIZ-185), whatever file declares it, and every trait impl by its proven
    trait -- so `Type::m` / `Self::m` / `self.m()` / produced receivers see
    inherent methods, overrides and defaults from all files
    (`lookup_type`); UFCS `Trait::m(x)`, `<T as Trait>::m(x)` and generic /
    `dyn` / `impl Trait` receivers dispatch over the trait's implementers
    (`dispatch`: AMBIGUOUS `rust_trait_dispatch_ambiguous`, possibles =
    each implementer's override or the default), exact only when the self
    type is a proven type with exactly one impl of that trait."""

    def __init__(self, parse_cache: Mapping[str, Any], file_ids: Set[str]) -> None:
        self.impls: Dict[Tuple[str, str], List[Optional[Tuple[str, str, Set[str]]]]] = {}
        self.defaults: Dict[Tuple[str, str], Set[str]] = {}
        # PVIZ-242 (PASS-93): see the class doc.
        self.ident: Any = None
        self.trait_methods: Dict[Tuple[str, str], Set[str]] = {}
        self.supertraits: Dict[Tuple[str, str], List[Tuple[str, str]]] = {}
        self.type_impls: Dict[str, List[_ImplEntry]] = {}
        self.trait_impls: Dict[Tuple[str, str], List[_ImplEntry]] = {}
        self.impl_scope_ids: Dict[Tuple[str, str, Tuple[str, ...], Optional[str]], Set[str]] = {}
        self.impl_target_ids: Dict[Tuple[str, str], Set[str]] = {}
        self.decl_ids: Dict[Tuple[str, str], Set[str]] = {}
        # method name -> proven traits with a blanket `impl<T> Tr for T`
        self.blanket: Dict[str, Set[Tuple[str, str]]] = {}
        try:
            from analyzer.rust.rust_trait_identity import KIND_TRAIT, KIND_TYPE, build_rust_trait_identity_index

            ident = build_rust_trait_identity_index({f: parse_cache[f] for f in file_ids})
        except Exception:
            return
        self.ident = ident
        self._kind_trait, self._kind_type = KIND_TRAIT, KIND_TYPE
        for file_id in sorted(file_ids):
            parsed = parse_cache[file_id]
            for tr in getattr(parsed, "traits", None) or ():
                if bool(getattr(tr, "in_fn", False)) or not getattr(tr, "name", None):
                    continue
                key = (file_id, str(tr.name))
                defaults = [str(m) for m in (getattr(tr, "default_methods", None) or ()) if m]
                if defaults:
                    self.defaults.setdefault(key, set()).update(defaults)
                names = self.trait_methods.setdefault(key, set())
                for m in getattr(tr, "methods", None) or ():
                    nm = m if isinstance(m, str) else getattr(m, "name", None)
                    if nm:
                        names.add(str(nm))
                for sup in getattr(tr, "supertraits", None) or ():
                    res = ident.resolve_path(file_id, sup, tr, kind=KIND_TRAIT)
                    if res.proven and res.resolution != "function_local" and res.trait_file and res.trait_name:
                        self.supertraits.setdefault(key, []).append((str(res.trait_file), str(res.trait_name)))
            for attr in ("structs", "enums"):
                for decl in getattr(parsed, attr, None) or ():
                    name = str(getattr(decl, "name", "") or "")
                    if not name or bool(getattr(decl, "in_fn", False)):
                        continue
                    tid = ident.type_owner_identity(ident.resolve_path(file_id, name, decl, kind=KIND_TYPE))
                    if tid:
                        self.decl_ids.setdefault((file_id, name), set()).add(tid)
        for file_id in sorted(file_ids):
            parsed = parse_cache[file_id]
            for impl in getattr(parsed, "impls", None) or ():
                target = str(getattr(impl, "target", "") or "").strip()
                if not target:
                    continue
                methods = frozenset(str(m) for m in (getattr(impl, "methods", None) or ()) if m)
                trait: Optional[Tuple[str, str]] = None
                proven = True
                if getattr(impl, "trait_name", None):
                    res = ident.resolve(file_id, impl)
                    if res.proven and res.resolution != "function_local" and res.trait_file and res.trait_name:
                        trait = (str(res.trait_file), str(res.trait_name))
                    else:
                        proven = False
                    if not bool(getattr(impl, "in_fn", False)):
                        self.impls.setdefault((file_id, target), []).append(
                            (trait[0], trait[1], set(methods)) if trait else None
                        )
                entry = _ImplEntry(file_id, target, trait, proven, methods)
                if trait is not None:
                    self.trait_impls.setdefault(trait, []).append(entry)
                tid = ident.type_owner_identity(ident.resolve_path(file_id, target, impl, kind=KIND_TYPE))
                if tid:
                    self.type_impls.setdefault(tid, []).append(entry)
                    lex = tuple(getattr(impl, "lexical_module_path", None) or ())
                    body = str(getattr(impl, "fn_scope", None) or "").strip() or None
                    if bool(getattr(impl, "lexical_scope_known", False)):
                        self.impl_scope_ids.setdefault((file_id, target, lex, body), set()).add(tid)
                    self.impl_target_ids.setdefault((file_id, target), set()).add(tid)
                elif trait is not None and target in _generic_param_names(getattr(impl, "generics", None)):
                    for m in self._trait_closure_methods(trait):
                        self.blanket.setdefault(m, set()).add(trait)

    # -- PVIZ-222 (PASS-83) legacy same-file rule ------------------------------

    def lookup(self, file_id: str, target: str, method: str) -> Optional[_Outcome]:
        """(status, confidence, reason, callee_file, callee_symbol,
        possible callees) for `target::method` when `method` is not an impl
        method of `target` in `file_id`; None when no trait default of a
        trait `target` implements there declares it."""
        entries = self.impls.get((file_id, target))
        if not entries:
            return None
        cands = sorted({
            (e[0], e[1]) for e in entries
            if e is not None and method not in e[2] and method in self.defaults.get((e[0], e[1]), ())
        })
        if not cands:
            return None
        symbols = [make_symbol_id(tf, qualifier_chain=[tn], name=method) for tf, tn in cands]
        if len(cands) == 1 and all(e is not None for e in entries):
            return CallStatus.RESOLVED_INTERNAL.value, 0.8, "rust_trait_default_method_call", cands[0][0], symbols[0], []
        return CallStatus.AMBIGUOUS.value, 0.4, "rust_trait_default_method_ambiguous", None, None, symbols

    # -- PVIZ-242 (PASS-93) owner-identity index -------------------------------

    def _trait_closure_methods(self, trait: Tuple[str, str]) -> Set[str]:
        out: Set[str] = set()
        for t in self._closure(trait):
            out |= self.trait_methods.get(t, set())
        return out

    def _closure(self, trait: Tuple[str, str]) -> List[Tuple[str, str]]:
        """`trait` and its proven supertraits (breadth-first, bounded)."""
        seen: List[Tuple[str, str]] = []
        queue = [trait]
        while queue and len(seen) < 64:
            t = queue.pop(0)
            if t in seen:
                continue
            seen.append(t)
            queue.extend(self.supertraits.get(t, ()))
        return seen

    def impl_identity(self, site: Optional[_SiteFacts], file_id: str, target: str) -> Optional[str]:
        """Owner identity of `Self` inside a method of the impl `target`."""
        ids: Set[str] = set()
        if site is not None and site.impl_key is not None:
            ids = self.impl_scope_ids.get(site.impl_key, set())
        if not ids:
            ids = self.impl_target_ids.get((file_id, target), set())
        return next(iter(ids)) if len(ids) == 1 else None

    def decl_identity(self, file_id: str, type_name: str) -> Optional[str]:
        ids = self.decl_ids.get((file_id, type_name), set())
        return next(iter(ids)) if len(ids) == 1 else None

    def resolve_type(self, file_id: str, path: str, scope: Optional[_CallScope]) -> Optional[str]:
        if self.ident is None or scope is None or not path or path.split("::", 1)[0] == "Self":
            return None
        return self.ident.type_owner_identity(self.ident.resolve_path(file_id, path, scope, kind=self._kind_type))

    def resolve_trait(self, file_id: str, path: str, scope: Optional[_CallScope]) -> Optional[Tuple[str, str]]:
        if self.ident is None or scope is None or not path:
            return None
        res = self.ident.resolve_path(file_id, path, scope, kind=self._kind_trait)
        if not res.proven or res.resolution == "function_local" or not res.trait_file or not res.trait_name:
            return None
        key = (str(res.trait_file), str(res.trait_name))
        return key if key in self.trait_methods else None

    @staticmethod
    def _sym(file_id: str, owner: str, method: str) -> str:
        return make_symbol_id(file_id, qualifier_chain=[owner], name=method)

    def _blanket_possibles(self, method: str) -> Set[str]:
        out: Set[str] = set()
        for trait in self.blanket.get(method, ()):
            for e in self.trait_impls.get(trait, ()):
                if method in e.methods:
                    out.add(self._sym(e.file, e.target, method))
            for t in self._closure(trait):
                if method in self.defaults.get(t, ()):
                    out.add(self._sym(t[0], t[1], method))
        return out

    def lookup_type(self, type_id: str, method: str) -> Optional[_Outcome]:
        """`method` sent to (or through a path of) the type `type_id`:
        an inherent method of any impl of it in any file wins; otherwise the
        proven trait impls of it that override `method` or inherit a
        default for it. Exactly one candidate with no unproven trait impl
        and no blanket impl providing `method` -> RESOLVED; several -> the
        PASS-83 AMBIGUOUS shape; none -> None."""
        entries = self.type_impls.get(type_id)
        if not entries:
            return None
        inherent = sorted({(e.file, self._sym(e.file, e.target, method)) for e in entries
                           if e.trait is None and e.proven and method in e.methods})
        if len(inherent) == 1:
            f, sym = inherent[0]
            return CallStatus.RESOLVED_INTERNAL.value, 0.85, "rust_cross_file_impl_method_call", f, sym, []
        if inherent:
            return CallStatus.AMBIGUOUS.value, 0.4, "rust_impl_method_ambiguous", None, None, [s for _f, s in inherent]
        cands: Set[Tuple[str, str, str]] = set()
        open_ = False
        for e in entries:
            if not e.proven:
                open_ = True  # an unproven (external / ambiguous) trait impl
                continue
            if e.trait is None:
                continue
            if method in e.methods:
                cands.add((e.file, self._sym(e.file, e.target, method), "rust_cross_file_trait_impl_method_call"))
                continue
            for t in self._closure(e.trait):
                if method in self.defaults.get(t, ()):
                    cands.add((t[0], self._sym(t[0], t[1], method), "rust_trait_default_method_call"))
                    break
        blanket = self._blanket_possibles(method)
        if not cands:
            if blanket:
                return CallStatus.AMBIGUOUS.value, 0.4, "rust_trait_default_method_ambiguous", None, None, sorted(blanket)
            return None
        if len(cands) == 1 and not open_ and not blanket:
            f, sym, reason = next(iter(cands))
            return CallStatus.RESOLVED_INTERNAL.value, (0.8 if reason.endswith("default_method_call") else 0.85), reason, f, sym, []
        poss = sorted({c[1] for c in cands} | blanket)
        return CallStatus.AMBIGUOUS.value, 0.4, "rust_trait_default_method_ambiguous", None, None, poss

    def dispatch(self, traits: List[Tuple[str, str]], method: str) -> Optional[_Outcome]:
        """Dispatch-owner ambiguity of `method` through the proven traits
        `traits` (and their supertraits): every implementer's override or
        the inherited default is a possible callee; never an edge."""
        poss: Set[str] = set()
        hit = False
        declaring: Set[Tuple[str, str]] = set()
        for trait in traits:
            for t in self._closure(trait):
                if method not in self.trait_methods.get(t, set()):
                    continue
                hit = True
                declaring.add(t)
                if method in self.defaults.get(t, ()):
                    poss.add(self._sym(t[0], t[1], method))
                for e in self.trait_impls.get(t, ()):
                    if method in e.methods:
                        poss.add(self._sym(e.file, e.target, method))
        if not hit:
            return None
        if len(declaring) == 1:
            # Fork patch 0124 (owner decision 2026-11-11): exactly one proven trait declares the method,
            # so its declaration is the DECLARED target and the edge (marked as dispatch, lower
            # confidence); each implementer's override stays a possible callee. It used to be AMBIGUOUS.
            t = next(iter(declaring))
            sym = self._sym(t[0], t[1], method)
            return (CallStatus.RESOLVED_INTERNAL.value, 0.7, _DECLARED_DISPATCH_REASON, t[0], sym,
                    sorted(poss - {sym}))
        return CallStatus.AMBIGUOUS.value, 0.4, _DISPATCH_REASON, None, None, sorted(poss)

    def ufcs(self, type_id: Optional[str], trait: Tuple[str, str], method: str) -> Optional[_Outcome]:
        """`<T as Trait>::m`: exact when T is a proven type with exactly one
        proven impl of `trait` (its override, else the default); otherwise
        trait dispatch."""
        if type_id is not None:
            impls = [e for e in self.type_impls.get(type_id, ()) if e.trait == trait and e.proven]
            if len(impls) == 1:
                e = impls[0]
                if method in e.methods:
                    return (CallStatus.RESOLVED_INTERNAL.value, 0.85, "rust_ufcs_trait_impl_method_call",
                            e.file, self._sym(e.file, e.target, method), [])
                for t in self._closure(trait):
                    if method in self.defaults.get(t, ()):
                        return (CallStatus.RESOLVED_INTERNAL.value, 0.8, "rust_ufcs_trait_default_method_call",
                                t[0], self._sym(t[0], t[1], method), [])
        return self.dispatch([trait], method)


def _trait_default_outcome(
    trait_defaults: Optional[_RustTraitDefaults], file_id: str, target: str, method: str,
    possible_out: Optional[List[str]], type_id: Optional[str] = None,
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str]]]:
    """PVIZ-242 (PASS-93): with a proven owner identity `type_id` the
    cross-file `lookup_type`; otherwise the PASS-83 same-file rule."""
    if trait_defaults is None:
        return None
    hit = trait_defaults.lookup_type(type_id, method) if type_id else trait_defaults.lookup(file_id, target, method)
    if hit is None:
        return None
    if possible_out is not None:
        possible_out.extend(hit[5])
    return hit[:5]


def _bounds_dispatch(
    bounds: List[str], name: str, *, own_file_id: str, site: _SiteFacts,
    trait_defaults: Optional[_RustTraitDefaults], possible_out: Optional[List[str]],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str]]]:
    """PVIZ-242 (PASS-93): `name` through a type parameter / `dyn` / `impl`
    receiver bounded by `bounds` (written in the caller's signature):
    dispatch-owner AMBIGUOUS over the proven bound traits declaring it."""
    if trait_defaults is None or site.sig is None:
        return None
    traits = [t for t in (trait_defaults.resolve_trait(own_file_id, b, site.sig) for b in bounds) if t is not None]
    hit = trait_defaults.dispatch(traits, name) if traits else None
    if hit is None:
        return None
    if possible_out is not None:
        possible_out.extend(hit[5])
    return hit[:5]


def _qself_tier(
    name: str, *, own_file_id: str, caller_owner: Optional[str], site: _SiteFacts,
    trait_defaults: Optional[_RustTraitDefaults], possible_out: Optional[List[str]],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str]]]:
    """PVIZ-242 (PASS-93): `<Ty as Trait>::name` (exact for a proven type
    with one impl of the trait, else trait dispatch) / `<Ty>::name`."""
    td = trait_defaults
    if td is None or site.body is None or not site.qself_type:
        return None
    tid: Optional[str] = None
    if not site.generic_qualifier:
        if site.qself_type == "Self":
            if caller_owner and not site.trait_default:
                tid = td.impl_identity(site, own_file_id, str(caller_owner))
        else:
            tid = td.resolve_type(own_file_id, site.qself_type, site.body)
    hit: Optional[_Outcome] = None
    if site.qself_trait:
        trait = td.resolve_trait(own_file_id, site.qself_trait, site.body)
        if trait is not None:
            hit = td.ufcs(tid, trait, name)
    elif tid:
        hit = td.lookup_type(tid, name)
    if hit is None:
        return None
    if possible_out is not None:
        possible_out.extend(hit[5])
    return hit[:5]


def _identity_tier(
    qualifier: str, name: str, *, own_file_id: str, site: Optional[_SiteFacts],
    trait_defaults: Optional[_RustTraitDefaults], possible_out: Optional[List[str]],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str]]]:
    """PVIZ-242 (PASS-93): `qualifier::name` where the qualifier is a proven
    internal type (owner-identity lookup across files) or a proven trait
    (UFCS dispatch)."""
    if trait_defaults is None or site is None or site.body is None:
        return None
    hit: Optional[_Outcome] = None
    # traits live in the type namespace too: a proven trait path is UFCS
    trait = trait_defaults.resolve_trait(own_file_id, qualifier, site.body)
    if trait is not None:
        hit = trait_defaults.dispatch([trait], name)
    else:
        tid = trait_defaults.resolve_type(own_file_id, qualifier, site.body)
        if tid:
            hit = trait_defaults.lookup_type(tid, name)
    if hit is None:
        return None
    if possible_out is not None:
        possible_out.extend(hit[5])
    return hit[:5]


def _local_fn_symbol(file_id: str, body: str, name: str) -> str:
    """PVIZ-184 (PASS-73): identity of block-local `fn name` declared in
    `body` -- the same `{fn <body>}` segment rust_trait_identity uses for
    block-local traits."""
    return make_symbol_id(file_id, qualifier_chain=["{fn " + body + "}"], name=name)


def _caller_body(caller_name: str, caller_owner: Optional[str], caller_scope: Optional[str]) -> str:
    """Body label of the calling fn exactly as rustparser_cli spells
    `fn_scope` (body_label: `Owner::name` without spaces, nested bodies
    joined by "/")."""
    label = f"{str(caller_owner).replace(' ', '')}::{caller_name}" if caller_owner else caller_name
    return f"{caller_scope}/{label}" if caller_scope else label


def _local_fn_body(own: "_FileSymbols", body: Optional[str], name: str) -> Optional[str]:
    """Innermost enclosing body (the caller's own body first) declaring a
    block-local fn `name`, else None."""
    if not body or not own.local_functions:
        return None
    parts = body.split("/")
    for i in range(len(parts), 0, -1):
        prefix = "/".join(parts[:i])
        if name in own.local_functions.get(prefix, ()):
            return prefix
    return None


def _use_alias(own: "_FileSymbols", name: str, body: Optional[str]) -> Optional[str]:
    """CR01 (0072): the path a `use` alias names at a call inside `body`: the
    innermost enclosing function body's own `use` first (a body-local `use`
    shadows the file's), then the file / module scope -- never an alias the
    file binds to several paths, never another function's local `use`.
    (Before: one flat table, last `use` of the name won, so four
    `use ... as Separator` in four functions all meant the last one.)"""
    if body and own.fn_use_aliases:
        parts = body.split("/")
        for i in range(len(parts), 0, -1):
            hit = own.fn_use_aliases.get("/".join(parts[:i]), {}).get(name)
            if hit:
                return hit
    return own.use_alias_to_path.get(name)


def _candidate_module_paths(path: str, crate_name: Optional[str]) -> Tuple[str, ...]:
    """
    Produce plausible internal-module-index keys for a `use`/qualifier path
    segment (everything except the final symbol name).

    Handles:
      - literal `crate::...` prefix -> real crate name (module_index is
        keyed by the actual Cargo package name, never the `crate` keyword).
      - Rust 2018+ "uniform paths": `use helper::x;` at the crate root is
        crate-relative even without an explicit `crate::`/`self::` prefix,
        so a bare path is also tried with the crate name prepended.

    `self::`/`super::` relative paths are intentionally not resolved here
    (would require full per-use lexical-scope tracking) -- callers fall
    through to EXTERNAL for those, which is a documented limitation.
    """
    if not path:
        return ()
    candidates = [path]
    if crate_name:
        if path == "crate":
            candidates.append(crate_name)
        elif path.startswith("crate::"):
            candidates.append(crate_name + path[len("crate"):])
        else:
            # PVIZ-072 (PASS-35): compare the leading path SEGMENT, never a
            # string prefix -- crate `foo` must not swallow `foobar::x`.
            head = path.split("::", 1)[0]
            if head not in ("self", "super", crate_name):
                candidates.append(f"{crate_name}::{path}")
    return tuple(candidates)


def _index_module(module_index: Dict[str, str], module_path: Any, file_id: str) -> None:
    """PVIZ-072 (PASS-35): two files can report the same module_path (e.g. a
    package's src/lib.rs and src/main.rs). Keep the lexicographically
    smallest file id so the index is independent of parse_cache order."""
    if not module_path:
        return
    key = str(module_path)
    current = module_index.get(key)
    if current is None or file_id < current:
        module_index[key] = file_id


def _resolve_module(mod_part: str, crate_name: Optional[str], module_index: Mapping[str, str]) -> Optional[str]:
    for candidate in _candidate_module_paths(mod_part, crate_name):
        hit = module_index.get(candidate)
        if hit:
            return hit
    return None


# Fork patch 0127: a crate root (or any module) re-exports items its submodules declare
# (`pub use crate::glob::{Glob, GlobBuilder};` in globset/src/lib.rs). An importer names the item through
# the re-exporting module (`use globset::Glob;`), so the module was found and the item was not: every
# `Glob::new(..)`, every method on a `&Glob` parameter and every builder chain starting there was
# UNRESOLVED `rust_use_target_type_method_missing` / `..._module_found_symbol_missing`.
_MAX_REEXPORT_HOPS = 6


def _impl_owner_key(syms: Optional["_FileSymbols"], type_name: str, method: Optional[str] = None) -> Optional[str]:
    """The `impl_methods` key of `type_name` in one file: the name itself, or the single generic impl
    owner spelled `Name < .. >`. A type with several spellings (`impl<'a> ReadBuf<'a>` beside
    `impl fmt::Debug for ReadBuf<'_>`): the ONE whose impl has `method`, when it is given. None when the file has
    no impl of it, or the spellings cannot be told apart."""
    if syms is None:
        return None
    if type_name in syms.impl_methods and (method is None or method in syms.impl_methods[type_name]):
        return type_name
    hits = sorted(k for k in syms.impl_methods if k.split(" <", 1)[0].strip() == type_name and "<" in k)
    if len(hits) == 1:
        return hits[0]
    if method is not None:
        with_method = [k for k in hits if method in syms.impl_methods[k]]
        if len(with_method) == 1:
            return with_method[0]
        if not with_method and type_name in syms.impl_methods:
            return type_name
    return None


def _declares_impl_type(syms: Optional["_FileSymbols"], type_name: str) -> bool:
    """The file has an impl of `type_name` under any spelling (`Foo`, `Foo < T >`, `Foo < 'a >`)."""
    return syms is not None and (
        type_name in syms.impl_methods
        or any(k.split(" <", 1)[0].strip() == type_name and "<" in k for k in syms.impl_methods)
    )


def _follow_reexport(
    target_file: Optional[str], name: str, *, file_symbols: Mapping[str, "_FileSymbols"],
    module_index: Mapping[str, str], declares: Any,
) -> Optional[Tuple[str, str]]:
    """(file, name) of the module that DECLARES `name` (per `declares(symbols, name)`), reached from
    `target_file` through that module's own file-scope `use` of the name, hop by hop. Only a name the
    module binds to exactly one path is followed (`use_alias_to_path` holds no conflicting alias); a glob
    `use`, a `self::` / `super::` path and an external crate end the walk: None, never a guess."""
    seen: Set[Tuple[str, str]] = set()
    f, n = target_file, name
    for _hop in range(_MAX_REEXPORT_HOPS + 1):
        syms = file_symbols.get(f) if f else None
        if syms is None or (f, n) in seen:
            return None
        seen.add((str(f), n))
        if declares(syms, n):
            return str(f), n
        full = syms.use_alias_to_path.get(n)
        if not full or "::" not in full:
            return None
        mod_part, _, sym_part = full.rpartition("::")
        f, n = _resolve_module_from(syms, mod_part, module_index), sym_part
    return None


def _reexport_reaches_std(
    target_file: Optional[str], name: str, *, file_symbols: Mapping[str, "_FileSymbols"],
    module_index: Mapping[str, str],
) -> bool:
    """`name`, as module `target_file` makes it visible, is a std / core / alloc item: the module's own `use` of the
    name -- or a chain of re-exports through repository modules -- ends at a `std::..` path (`pub use std::time::
    Duration;` in `tokio::time`, `pub(crate) use std::thread;` in `crate::loom`)."""
    seen: Set[Tuple[str, str]] = set()
    f, n = target_file, name
    for _hop in range(_MAX_REEXPORT_HOPS + 1):
        syms = file_symbols.get(f) if f else None
        if syms is None or (f, n) in seen:
            return False
        seen.add((str(f), n))
        full = syms.use_alias_to_path.get(n)
        if not full or "::" not in full:
            return False
        if full.split("::", 1)[0] in _STD_ROOTS:
            return True
        mod_part, _, sym_part = full.rpartition("::")
        f, n = _resolve_module_from(syms, mod_part, module_index), sym_part
    return False


def _resolve_module_from(syms: "_FileSymbols", mod_part: str, module_index: Mapping[str, str]) -> Optional[str]:
    """The file of module `mod_part` as written in a `use` of the module `syms` belongs to: `self::a` / `super::a`
    relative to that module, a bare `a` first as its child module (Rust 2018 uniform paths: `pub use spawn::spawn;`
    in `tokio::task` is `tokio::task::spawn`), then as the crate-relative / external path it was before."""
    here = str(getattr(syms, "module_path", None) or "")
    segs = mod_part.split("::")
    if segs[0] in ("self", "super"):
        if not here:
            return None
        base = here.split("::")
        while segs and segs[0] in ("self", "super"):
            if segs.pop(0) == "super":
                if len(base) <= 1:
                    return None
                base.pop()
        return module_index.get("::".join(base + segs)) if segs else module_index.get("::".join(base))
    if here and segs[0] not in ("crate",):
        hit = module_index.get(f"{here}::{mod_part}")
        if hit:
            return hit
    return _resolve_module(mod_part, syms.crate_name, module_index)


def _variant_enum(
    tindex: "_RustTypedIndex", own: "_FileSymbols", own_file_id: str, caller_owner: Optional[str], path: str,
    file_symbols: Mapping[str, "_FileSymbols"], module_index: Mapping[str, str],
) -> Optional[Tuple[str, str, str]]:
    """(enum file, enum name, variant) a variant pattern path names: `Variant` (the ONE enum of this file with that
    variant), `Self::Variant`, `Enum::Variant` (this file's enum, or one a `use` names, followed through
    re-exports), `module::Enum::Variant`. None otherwise."""
    segs = [s for s in path.split("::") if s]
    if not segs:
        return None
    variant = segs[-1]
    if len(segs) == 1:
        hits = [e for (f, e), v in tindex.enums.items() if f == own_file_id and v and variant in v[0]]
        return (own_file_id, hits[0], variant) if len(hits) == 1 else None
    enum, mod = segs[-2], segs[:-2]
    if enum == "Self":
        enum = str(caller_owner or "").split("<", 1)[0].strip()
        if not enum or mod:
            return None
    if not mod and tindex.enums.get((own_file_id, enum)):
        return own_file_id, enum, variant
    if mod:
        start, sym = _resolve_module("::".join(mod), own.crate_name, module_index), enum
    else:
        full = own.use_alias_to_path.get(enum)
        if not full or "::" not in full:
            return None
        mod_part, _, sym = full.rpartition("::")
        start = _resolve_module(mod_part, own.crate_name, module_index)
    if not start:
        return None
    hop = _follow_reexport(
        start, sym, file_symbols=file_symbols, module_index=module_index, declares=lambda s, n: n in s.type_names,
    )
    if hop is not None and tindex.enums.get((hop[0], hop[1])):
        return hop[0], hop[1], variant
    return None


# Overhaul phase 1: receiver expressions typed without call-site facts (see `_receiver_path_type`).
_FIELD_PATH_RECV = re.compile(r"^self((?:\.(?:[A-Za-z_][A-Za-z0-9_]*|\d+))+)(\[[^\[\]]*\])?$")
_RANGE_RECV = re.compile(r"^\(?-?[A-Za-z0-9_.:]*\.\.=?[A-Za-z0-9_.:()+\-*]*\)?$")
# indexing a std collection: the element's position among the type's arguments
_INDEX_ELEMENT = {
    "[]": 0, "alloc::vec::Vec": 0, "alloc::collections::vec_deque::VecDeque": 0,
    "std::collections::hash::map::HashMap": 1, "alloc::collections::btree::map::BTreeMap": 1,
}

# A producer call outside the repository: a `use` of another crate, a std / crate-qualified path.
_EXTERNAL_PRODUCER_REASONS = frozenset({"rust_external_crate_import", "rust_external_or_std_qualified_call"})
_STD_ROOTS = frozenset({"std", "core", "alloc"})
# std types the prelude (or `alloc`) makes available without a `use`
_STD_PRELUDE_TYPES = frozenset({"Vec", "String", "Box", "Option", "Result"})


def _std_rooted(own: "_FileSymbols", path: str, body: Optional[str], tindex: "_RustTypedIndex") -> bool:
    """The producer path is PROVEN to name a std item: written `std::..` / `core::..` / `alloc::..`, reached through a
    `use` of such a path (`use std::sync::mpsc; mpsc::channel()`), or a prelude type no `use` of the file rebinds and
    the repository does not declare (`Vec::new()`). An unresolvable `use` of a local module (`use support::mpsc;`)
    proves nothing."""
    segs = [s for s in path.split("::") if s]
    if len(segs) < 1:
        return False
    head = segs[0]
    if head in _STD_ROOTS:
        return True
    full = _use_alias(own, head, body)
    if full:
        return full.split("::", 1)[0] in _STD_ROOTS
    return len(segs) >= 2 and head in _STD_PRELUDE_TYPES and head not in tindex.internal_type_names

# The methods of std's `Result` / `Option` (and the traits every value has): a method on a `Result<T, _>` /
# `Option<T>`-typed link that is NOT among them is a method of the unwrapped `T` (the `?` was stripped with the link).
_RESULT_OPTION_METHODS = frozenset({
    "is_ok", "is_err", "is_some", "is_none", "is_ok_and", "is_err_and", "is_some_and", "is_none_or", "ok", "err",
    "unwrap", "expect", "unwrap_err", "expect_err", "unwrap_or", "unwrap_or_else", "unwrap_or_default",
    "unwrap_unchecked", "map", "map_err", "map_or", "map_or_else", "and", "and_then", "or", "or_else", "as_ref",
    "as_mut", "as_deref", "as_deref_mut", "iter", "iter_mut", "into_iter", "ok_or", "ok_or_else", "filter",
    "flatten", "take", "replace", "insert", "get_or_insert", "get_or_insert_with", "zip", "xor", "copied",
    "cloned", "transpose", "inspect", "inspect_err", "contains", "clone", "eq", "ne", "cmp", "partial_cmp", "fmt",
    "hash", "into", "try_into", "to_owned", "to_string", "as_slice", "unzip", "is_some_or",
})


def _strip_turbofish(path: str) -> str:
    """`a::f::<T, Vec<u8>>` -> `a::f`; `Vec::<u8>::new` -> `Vec::new`. "" when the brackets do not balance."""
    out: List[str] = []
    i, n = 0, len(path)
    while i < n:
        if path.startswith("::<", i):
            depth, j = 0, i + 2
            while j < n:
                depth += path[j] == "<"
                depth -= path[j] == ">" and path[j - 1] != "-"  # `Fn() -> T`
                j += 1
                if depth == 0:
                    break
            if depth != 0:
                return ""
            i = j
            continue
        out.append(path[i])
        i += 1
    return "".join(out)


# Fork patch 0099: names the Rust prelude provides without a `use`.
_RUST_PRELUDE_BARE_NAMES = frozenset({"Ok", "Some", "Err", "drop"})


def _resolve_rust_callee_path(
    callee_path: str, *, own: "_FileSymbols", own_file_id: str, caller_owner: Optional[str],
    file_symbols: Mapping[str, "_FileSymbols"], module_index: Mapping[str, str],
    caller_body: Optional[str] = None, trait_defaults: Optional[_RustTraitDefaults] = None,
    possible_out: Optional[List[str]] = None, site: Optional[_SiteFacts] = None,
) -> Tuple[str, float, str, Optional[str], Optional[str]]:
    """The exact `kind == "call"` resolution cascade `build_rust_call_graph`
    uses for an ordinary call site, factored out so the PVIZ-071 (PASS-21)
    receiver-binding join (`producer_callee_path`, the identical string
    shape) can resolve a PRODUCER call through the SAME same-file/`Self`-
    impl/`use`-alias/module-path identity -- never a second, divergent
    resolution scheme. Returns (status, confidence, reason, callee_file,
    callee_symbol); callee_file/callee_symbol are always fully populated
    when status is RESOLVED_INTERNAL."""
    if not callee_path:
        return CallStatus.UNRESOLVED.value, 0.1, "rust_non_path_callee", None, None
    if "::<" in callee_path:
        # turbofish: `mpsc::channel::<i32>(16)`, `Vec::<u8>::new()` name the same item as without the generics
        callee_path = _strip_turbofish(callee_path)
        if not callee_path:
            return CallStatus.UNRESOLVED.value, 0.1, "rust_non_path_callee", None, None
    if "::" not in callee_path:
        name = callee_path
        local_body = _local_fn_body(own, caller_body, name)
        if local_body is not None:
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.95, "rust_block_local_function_call",
                own_file_id, _local_fn_symbol(own_file_id, local_body, name),
            )
        if caller_body and name in own.param_names.get(caller_body, ()):
            # CR01-C: `helper()` where `helper` is a parameter of the caller
            # calls that binding (a closure / fn value), never the item.
            # Accuracy overhaul (owner decision 2026-12-10): whatever the caller passed runs -- DYNAMIC.
            return CallStatus.DYNAMIC.value, 0.8, "rust_call_target_is_local_binding", None, None
        if name in own.function_names:
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.95, "rust_same_file_function_call",
                own_file_id, make_symbol_id(own_file_id, name=name),
            )
        target = _use_alias(own, name, caller_body)
        if target:
            mod_part, _, sym_part = target.rpartition("::")
            target_file = _resolve_module(mod_part, own.crate_name, module_index)
            if target_file and sym_part in (file_symbols.get(target_file).function_names if file_symbols.get(target_file) else ()):
                return (
                    CallStatus.RESOLVED_INTERNAL.value, 0.85, "rust_use_imported_function_call",
                    target_file, make_symbol_id(target_file, name=sym_part),
                )
            if target_file:
                hop = _follow_reexport(  # fork patch 0127
                    target_file, sym_part, file_symbols=file_symbols, module_index=module_index,
                    declares=lambda s, n: n in s.function_names,
                )
                if hop is not None:
                    return (
                        CallStatus.RESOLVED_INTERNAL.value, 0.8, "rust_reexported_function_call",
                        hop[0], make_symbol_id(hop[0], name=hop[1]),
                    )
            if target_file and _reexport_reaches_std(
                target_file, sym_part, file_symbols=file_symbols, module_index=module_index,
            ):
                # `use crate::util::mem::take;` where that module re-exports `std::mem::take`
                return CallStatus.EXTERNAL.value, 0.75, "rust_reexported_std_item", None, None
            if target_file:
                return CallStatus.UNRESOLVED.value, 0.3, "rust_use_target_module_found_symbol_missing", None, None
            return CallStatus.EXTERNAL.value, 0.8, "rust_external_crate_import", None, None
        if name in _RUST_PRELUDE_BARE_NAMES:
            # Fork patch 0099 (CALLGRAPH-01): `Ok(..)`/`Some(..)`/`Err(..)` build a std prelude enum value and `drop(..)` is the
            # prelude function. Nothing in the repository is called; every earlier step (local fn, parameter, same-file fn,
            # `use` alias) already had the chance to claim the name, so only the unclaimed fall-through is reclassified.
            return CallStatus.EXTERNAL.value, 0.9, "rust_std_prelude_item", None, None
        return CallStatus.UNRESOLVED.value, 0.2, "rust_unknown_bare_call", None, None

    qualifier, _, name = callee_path.rpartition("::")
    # Phase 4 audit G2: `self::f()` / `super::f()` / `super::super::m::f()`. The path is relative to the
    # module the call is written in (the file's module, plus any inline `mod` around the call); it was
    # treated as an unknown crate and the call reported EXTERNAL. Rewritten to the absolute module path
    # and resolved like any other qualified call. `super` above the crate root is left as written.
    if qualifier.split("::", 1)[0] in ("self", "super") and getattr(own, "module_path", None):
        _base = str(own.module_path).split("::") + [
            str(x) for x in (getattr(site, "lexical_module_path", None) or ())]
        _segs = qualifier.split("::")
        _ok = True
        while _segs and _segs[0] in ("self", "super"):
            if _segs.pop(0) == "super":
                if len(_base) <= 1:
                    _ok = False
                    break
                _base.pop()
        if _ok:
            qualifier = "::".join(_base + _segs)
    tier_kw = dict(own_file_id=own_file_id, site=site, trait_defaults=trait_defaults, possible_out=possible_out)
    if site is not None and site.qself_type:
        # PVIZ-242 (PASS-93): UFCS `<Ty as Trait>::m` / `<Ty>::m`.
        got = _qself_tier(
            name, own_file_id=own_file_id, caller_owner=caller_owner, site=site,
            trait_defaults=trait_defaults, possible_out=possible_out,
        )
        if got is not None:
            return got
    elif site is not None and site.generic_qualifier:
        # PVIZ-242 (PASS-93): `T::m` on a type parameter: dispatch over its
        # bounds, never a same-named type.
        got = _bounds_dispatch(site.qualifier_bounds, name, **tier_kw)
        if got is not None:
            return got
        return CallStatus.UNRESOLVED.value, 0.2, "rust_type_parameter_assoc_call", None, None
    if qualifier == "Self" and caller_owner:
        if site is not None and site.trait_default:
            # PVIZ-242 (PASS-93): inside a trait default `Self` is any
            # implementer: dispatch over the trait.
            trait = (own_file_id, str(caller_owner))
            if trait_defaults is not None and trait in trait_defaults.trait_methods:
                hit = trait_defaults.dispatch([trait], name)
                if hit is not None:
                    if possible_out is not None:
                        possible_out.extend(hit[5])
                    return hit[:5]
        if name in own.impl_methods.get(caller_owner, ()):
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.9, "rust_self_assoc_fn_call",
                own_file_id, make_symbol_id(own_file_id, qualifier_chain=[caller_owner], name=name),
            )
        type_id = trait_defaults.impl_identity(site, own_file_id, caller_owner) if trait_defaults else None
        got = _trait_default_outcome(trait_defaults, own_file_id, caller_owner, name, possible_out, type_id)
        if got is not None:
            return got
        return CallStatus.AMBIGUOUS.value, 0.4, "rust_self_assoc_fn_not_found_in_same_file_impl", None, None
    if qualifier not in own.impl_methods and "::" not in qualifier:
        # `Sender::send` where the file's impl is generic (`impl<T> Sender<T>`): its methods are keyed, and its
        # symbols spelled, with the impl's own owner text (`Sender < T >`), as the re-export path already does
        _generic_key = _impl_owner_key(own, qualifier, name)
        if _generic_key is not None:
            qualifier = _generic_key
    if qualifier in own.impl_methods:
        if name in own.impl_methods[qualifier]:
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.9, "rust_type_qualified_assoc_fn_call",
                own_file_id, make_symbol_id(own_file_id, qualifier_chain=[qualifier], name=name),
            )
        got = _identity_tier(qualifier, name, **tier_kw)
        if got is None:
            got = _trait_default_outcome(trait_defaults, own_file_id, qualifier, name, possible_out)
        if got is not None:
            return got
        if qualifier.split(" <", 1)[0].strip() in own.type_names or not _use_alias(own, qualifier, caller_body):
            return CallStatus.UNRESOLVED.value, 0.3, "rust_assoc_fn_not_found_in_same_file_impl", None, None
        # `impl AssertSend for Notify {}` in a file that IMPORTS `Notify`: that trait impl is not where `Notify::new`
        # lives -- the imported type is resolved as if the file had no impl of it (below)
    full = _use_alias(own, qualifier, caller_body)
    if full:
        # `use tokio::task; task::spawn(..)`: the alias names a MODULE -- a function of it (or one it re-exports)
        if full.endswith("::self"):
            full = full[: -len("::self")]  # `use tokio_stream::{self as stream};`
        module_file = _resolve_module(full, own.crate_name, module_index)
        module_syms = file_symbols.get(module_file) if module_file else None
        if module_syms is not None:
            if name in module_syms.function_names:
                return (
                    CallStatus.RESOLVED_INTERNAL.value, 0.85, "rust_use_imported_module_function_call",
                    module_file, make_symbol_id(module_file, name=name),
                )
            hop = _follow_reexport(
                module_file, name, file_symbols=file_symbols, module_index=module_index,
                declares=lambda s, n: n in s.function_names,
            )
            if hop is not None:
                return (
                    CallStatus.RESOLVED_INTERNAL.value, 0.8, "rust_reexported_function_call",
                    hop[0], make_symbol_id(hop[0], name=hop[1]),
                )
        mod_part, _, sym_part = full.rpartition("::")
        target_file = _resolve_module(mod_part, own.crate_name, module_index)
        target_syms = file_symbols.get(target_file) if target_file else None
        reexported = False
        if target_file and target_syms and sym_part not in target_syms.impl_methods:
            hop = _follow_reexport(  # fork patch 0127: the module only re-exports the type
                target_file, sym_part, file_symbols=file_symbols, module_index=module_index,
                declares=_declares_impl_type,
            )
            if hop is not None:
                target_file = hop[0]
                target_syms = file_symbols.get(target_file)
                # the impl may be generic (`impl<'b> SinkContext<'b>`): its methods are keyed, and its
                # symbols spelled, with the impl's own owner text (`SinkContext < 'b >`)
                sym_part = _impl_owner_key(target_syms, hop[1], name) or hop[1]
                reexported = True
        if target_file and target_syms and name in target_syms.impl_methods.get(sym_part, ()):
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.8 if reexported else 0.85,
                "rust_reexported_type_assoc_fn_call" if reexported else "rust_use_imported_type_assoc_fn_call",
                target_file, make_symbol_id(target_file, qualifier_chain=[sym_part], name=name),
            )
        got = _identity_tier(qualifier, name, **tier_kw)
        if got is not None:
            return got
        if target_file and target_syms and sym_part in target_syms.impl_methods:
            got = _trait_default_outcome(trait_defaults, target_file, sym_part, name, possible_out)
            if got is not None:
                return got
        if target_file and _reexport_reaches_std(
            target_file, full.rpartition("::")[2], file_symbols=file_symbols, module_index=module_index,
        ):
            # `use tokio::time::Duration; Duration::from_secs(1)` with `pub use std::time::Duration;` in `tokio::time`;
            # `use crate::loom::thread; thread::spawn(..)` with `pub(crate) use std::thread;` there
            return CallStatus.EXTERNAL.value, 0.75, "rust_reexported_std_item", None, None
        if target_file:
            return CallStatus.UNRESOLVED.value, 0.3, "rust_use_target_type_method_missing", None, None
        return CallStatus.EXTERNAL.value, 0.8, "rust_external_crate_import", None, None

    target_file = _resolve_module(qualifier, own.crate_name, module_index)
    if target_file:
        target_syms = file_symbols.get(target_file)
        if target_syms and name in target_syms.function_names:
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.85, "rust_module_qualified_function_call",
                target_file, make_symbol_id(target_file, name=name),
            )
        # `tokio::spawn(..)` where the crate root only re-exports it (`pub use task::spawn;`)
        hop = _follow_reexport(
            target_file, name, file_symbols=file_symbols, module_index=module_index,
            declares=lambda s, n: n in s.function_names,
        )
        if hop is not None:
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.8, "rust_reexported_function_call",
                hop[0], make_symbol_id(hop[0], name=hop[1]),
            )
    if not target_file and "::" in qualifier:
        # `tokio::runtime::Runtime::block_on` / `crate::runtime::Builder::new_multi_thread()`: a module path, then a
        # type of that module (or one it re-exports), then its assoc fn / method
        mod_q, _, type_q = qualifier.rpartition("::")
        type_file = _resolve_module(mod_q, own.crate_name, module_index)
        if type_file and type_q[:1].isupper():
            hop = _follow_reexport(
                type_file, type_q, file_symbols=file_symbols, module_index=module_index,
                declares=_declares_impl_type,
            )
            hop_syms = file_symbols.get(hop[0]) if hop is not None else None
            key = _impl_owner_key(hop_syms, hop[1], name) if hop is not None else None
            if hop is not None and key and name in hop_syms.impl_methods.get(key, ()):
                return (
                    CallStatus.RESOLVED_INTERNAL.value, 0.8, "rust_module_qualified_type_assoc_fn_call",
                    hop[0], make_symbol_id(hop[0], qualifier_chain=[key], name=name),
                )
            if hop is not None:
                target_file = hop[0]  # the type is the repository's: its missing member is not a library's
    got = _identity_tier(qualifier, name, **tier_kw)
    if got is not None:
        return got
    if target_file:
        return CallStatus.UNRESOLVED.value, 0.3, "rust_module_qualified_symbol_not_found", None, None
    return CallStatus.EXTERNAL.value, 0.75, "rust_external_or_std_qualified_call", None, None


def build_rust_call_graph(
    parse_cache: Mapping[str, Any], *, consume_producer_receivers: bool = True,
    module_paths: Optional[Mapping[str, str]] = None,
) -> List[ResolvedCall]:
    """`consume_producer_receivers=False` is the PVIZ-071 (PASS-21) ablation
    switch (section 16): bypasses the receiver-binds join entirely so tests
    can prove the newly-resolved `rust_factory_receiver_call` edges
    disappear when this consumption step is disabled.

    CR01-G: `module_paths` (file -> module path) is the FolderIndex's
    Cargo-target identity (the NodeFacts `module_path`). It wins over the
    parser's directory heuristic, which ignores `[[bin]] path` / `[lib] path`
    target roots (ripgrep's `rg` binary at crates/core/main.rs: every
    `crate::` path was looked up as `ripgrep::crates::core::..` and reported
    EXTERNAL). Files without a canonical identity keep the parser's path."""
    # Pass 1: build module index + per-file symbol tables.
    module_index: Dict[str, str] = {}
    file_symbols: Dict[str, _FileSymbols] = {}

    for file_id, parsed in parse_cache.items():
        if not getattr(parsed, "ok", False):
            continue
        mp = (module_paths or {}).get(file_id) or getattr(parsed, "module_path", None)
        _index_module(module_index, mp, file_id)
        file_symbols[file_id] = _collect_file_symbols(parsed, mp)

    # PVIZ-071 (PASS-21): producer symbol lookup, built once (section 12),
    # keyed EXACTLY like `build_rust_producers`'s own `producer_symbol` so a
    # resolved producer-callee-path can be checked for producer-ness by a
    # single dict lookup -- never a second factory-inference pass.
    # PVIZ-207 (PASS-75): plus proven producer chains (_RustProducerTable).
    # PVIZ-222 (PASS-83): trait default methods of each impl target.
    trait_defaults = _RustTraitDefaults(parse_cache, set(file_symbols))
    # Fork patch 0104 (CALLGRAPH-01): every method / function name the repository declares (inherent and trait impls, trait
    # items and defaults, free and block-local fns).
    repo_method_names: Set[str] = set()
    for own_syms in file_symbols.values():
        for method_set in own_syms.impl_methods.values():
            repo_method_names |= method_set
        repo_method_names |= own_syms.function_names
        for local_set in own_syms.local_functions.values():
            repo_method_names |= local_set
    for parsed_file in parse_cache.values():
        for tr in getattr(parsed_file, "traits", None) or ():
            for m in getattr(tr, "methods", None) or ():
                repo_method_names.add(str(m if isinstance(m, str) else getattr(m, "name", "") or ""))
            repo_method_names.update(str(m) for m in (getattr(tr, "default_methods", None) or ()) if m)
    repo_method_names.discard("")
    producers = _RustProducerTable(
        file_symbols if consume_producer_receivers else {}, module_index, trait_defaults,
    )

    # PVIZ-071 (PASS-21): per-file receiver-bind call-site index, built once.
    # (caller_name, caller_owner, line, receiver_name, method) -> bind
    receiver_bind_index: Dict[str, Dict[Tuple[str, Optional[str], int, str, str], Any]] = {}
    if consume_producer_receivers:
        for file_id, own in file_symbols.items():
            bmap: Dict[Tuple[str, Optional[str], int, str, str], Any] = {}
            for b in own.receiver_binds:
                line_val = getattr(b, "line", None)
                try:
                    bline = int(line_val) if line_val is not None else 0
                except Exception:
                    bline = 0
                bkey = (
                    str(getattr(b, "caller_name", "") or ""),
                    getattr(b, "caller_owner", None),
                    bline,
                    str(getattr(b, "receiver_name", "") or ""),
                    str(getattr(b, "method", "") or ""),
                )
                bmap[bkey] = b
            receiver_bind_index[file_id] = bmap

    out: List[ResolvedCall] = []
    tindex = _RustTypedIndex(parse_cache, set(file_symbols))
    # Overhaul phase 1 (L2 + L4): the std signature pack; values that flow through std calls keep their type
    # (`row_vtype`: row -> (std_pack.Ty of the call's value, file whose names the type uses)).
    from analyzer.rust.std_pack import load_pack_with_deps, render as _render_ty
    from analyzer.rust.rust_std_flow import DEP_METHOD, STD_DEREF, STD_METHOD, StdFlow

    # the std pack, merged with the dependency packs of the repository's fetched crates when there are any
    # (PVIZ_RUST_DEP_PACKS: a directory of `<crate>@<version>.json.gz`, built from the lock file's versions)
    _std_pack = load_pack_with_deps()
    std_flow = StdFlow(_std_pack) if _std_pack is not None else None
    _dep_crates = (
        {tid.split("::", 1)[0] for tid in _std_pack.types} - {"std", "core", "alloc"} if _std_pack is not None else set()
    )
    row_vtype: Dict[int, Tuple[Any, str]] = {}

    def _pack_rooted(own_syms: "_FileSymbols", path: str, body: Optional[str]) -> bool:
        """The path is proven to name a std item (`_std_rooted`) or an item of a dependency crate whose pack is
        loaded (`use regex::Regex;` then `Regex::new(..)`)."""
        if _std_rooted(own_syms, path, body, tindex):
            return True
        head = path.split("::", 1)[0]
        full = _use_alias(own_syms, head, body) or head
        return full.split("::", 1)[0] in _dep_crates

    def _repo_head_test(scope_file: str, body: Optional[str]):
        syms = file_symbols.get(scope_file)

        def is_repo(head: str) -> bool:
            if head.rsplit("::", 1)[-1] not in tindex.internal_type_names:
                return False
            return syms is None or not _std_rooted(syms, head + "::_", body, tindex)
        return is_repo

    def _std_receiver(ty_or_text: Any, method: str, scope_file: str, body: Optional[str], owner: Optional[str]):
        """A method on a value of known type through the std pack: (status, conf, reason, file, symbol, possible,
        result Ty or None), or None when the pack proves nothing. `owner` replaces `Self` in a written type."""
        if std_flow is None:
            return None
        is_repo = _repo_head_test(scope_file, body)
        if isinstance(ty_or_text, str):
            text = re.sub(r"\bSelf\b(?!\s*::)", str(owner), ty_or_text) if owner and _OWNER_KEY.match(str(owner)) else ty_or_text
            ty = std_flow.to_ty(text, is_repo)
        else:
            ty = ty_or_text
        syms = file_symbols.get(scope_file)
        for _ in range(3):
            if ty is None or not std_flow.is_std(ty):
                return None
            got = std_flow.std_method(ty, method, tindex.repo_trait_may_apply)
            if got is not None:
                owner_root = got[1].split("::", 1)[0]
                reason_ = STD_METHOD if owner_root in ("std", "core", "alloc") or "::" not in got[1] else DEP_METHOD
                return CallStatus.EXTERNAL.value, 0.7, reason_, None, None, [], got[0]
            target = std_flow.deref_repo(ty, is_repo)
            if target is None:
                inner = std_flow.unwrapped(ty)  # `x.f()?.g()`: the link's `?` was stripped with it
                if inner is not None and not std_flow.is_std(inner) and is_repo(inner[0]):
                    target = inner
                else:
                    ty = inner
                    continue
            if syms is None:
                return None
            res = _typed_receiver_outcome(
                tindex, _render_ty(target), method, own=syms, own_file_id=scope_file, caller_owner=None,
                file_symbols=file_symbols, module_index=module_index, trait_defaults=trait_defaults, site=None,
                reason_ok=STD_DEREF,
            )
            if res is not None and res[0] in (CallStatus.RESOLVED_INTERNAL.value, CallStatus.AMBIGUOUS.value):
                return tuple(res) + (None,)
            return None
        return None

    def _std_bound_method(bounds: List[str], method: str, scope_file: str, body: Optional[str]) -> bool:
        """Phase 3 (L4 over the L2 pack): a method called on a generic / `impl Trait` parameter whose EVERY bound is a
        std trait, one of which (or a supertrait of it) declares the method -- `p.as_ref()` with `P: AsRef<Path>` --
        is std's. Any bound that is not a std trait (a repository trait, an unknown one), or a repository trait
        declaring the name (a blanket impl may supply it), leaves the call as it was."""
        if std_flow is None or not bounds or tindex.repo_trait_may_apply(None, method):
            return False
        from analyzer.rust.std_pack import parse_type as _parse_ty_text

        is_repo = _repo_head_test(scope_file, body)
        tids: List[str] = []
        for b in bounds:
            ty = _parse_ty_text(b)
            if ty is None or is_repo(ty[0]):
                return False
            sid = std_flow.pack.std_id(ty[0])
            if sid is None or sid not in std_flow.pack.traits:
                return False
            tids.append(sid)
        return any(std_flow.pack.trait_declares(t, method) for t in tids)

    def _struct_of(type_text: str, scope_file: str, body: Optional[str]):
        """The repository struct a value of `type_text` is, or auto-derefs to through std pointers
        (`Arc<Shared>` -> Shared): (file, fields, type params, written type of that struct)."""
        is_repo = _repo_head_test(scope_file, body)
        if std_flow is not None:
            ty = std_flow.to_ty(type_text, is_repo)
            if ty is None:
                return None
            if std_flow.is_std(ty):
                ty = std_flow.deref_repo(ty, is_repo)
                if ty is None:
                    return None
            head = ty[0]
        else:
            base = _typed_receiver_base(type_text)
            if base is None:
                return None
            head = base[0]
        if not is_repo(head):
            return None
        return tindex.struct_fields(scope_file, head)

    def _receiver_path_type(receiver: str, file_id: str, caller_owner: Optional[str],
                            body: Optional[str]) -> Optional[Tuple[str, str]]:
        """Overhaul phase 1: the written type (and the file whose names it uses) of a receiver EXPRESSION the
        call-site facts give no type for: a string / byte-string literal, a range, a field path from `self`
        (`self.shared.tail`, through `Arc` / `Box` fields and structs of other files), optionally indexed
        (`self.levels[i]`: the element of a Vec / slice / VecDeque, the value of a map)."""
        rv = str(receiver or "").replace(" ", "")
        if rv.startswith(('"', 'r"', 'r#"')):
            return "str", file_id
        if rv.startswith('b"'):
            return "[u8]", file_id
        if ".." in rv and _RANGE_RECV.match(rv):
            return ("core::ops::range::RangeInclusive" if "..=" in rv else "core::ops::range::Range"), file_id
        m = _FIELD_PATH_RECV.match(rv)
        if not m or not caller_owner:
            return None
        cur_text, cur_file = str(caller_owner), file_id
        for fname in m.group(1)[1:].split("."):
            st = _struct_of(cur_text, cur_file, body if cur_file == file_id else None)
            if st is None:
                return None
            hits = [t for n, t in st[1] if n == fname]
            if len(hits) != 1:
                return None
            fbase = _typed_receiver_base(hits[0])
            if fbase is not None and fbase[0].split("::", 1)[0] in st[2]:
                return None  # a field of a type parameter's type: unknown here
            cur_text, cur_file = hits[0], st[0]
        if m.group(2):
            if std_flow is None:
                return None
            ty = std_flow.to_ty(cur_text, _repo_head_test(cur_file, None))
            if ty is None:
                return None
            for step in std_flow.pack.deref_chain(ty):
                pos = _INDEX_ELEMENT.get(step[0])
                if pos is not None and len(step[1]) > pos and step[1][pos][0] != "?":
                    return _render_ty(step[1][pos]), cur_file
            return None
        return cur_text, cur_file
    # CR02 (D-RS1): (file, callee-name position) -> row index; chain links (row index, receiver-call position)
    pos_rows: Dict[Tuple[str, Tuple[int, int]], int] = {}
    chain_links: List[Tuple[int, Tuple[int, int]]] = []
    unwrap_inner: Dict[int, Tuple[int, int]] = {}  # row of an unresolved `.unwrap()` / `.expect(..)` -> its receiver call
    unwrap_links: Set[int] = set()  # chain-link rows whose link value is UNWRAPPED (`Some(x)` / `Ok(x)` of a call)
    binding_rows: set = set()  # fork patch 0147

    for file_id, parsed in parse_cache.items():
        if not getattr(parsed, "ok", False):
            continue
        own = file_symbols.get(file_id)
        if own is None:
            continue

        for call in getattr(parsed, "calls", None) or ():
            caller_name = str(getattr(call, "caller_name", "") or "")
            caller_owner = getattr(call, "caller_owner", None)
            if not caller_name:
                continue

            caller_scope = str(getattr(call, "caller_scope", None) or "").strip() or None
            caller_body = _caller_body(caller_name, caller_owner, caller_scope)
            if caller_scope and not caller_owner:
                # PVIZ-184 (PASS-73): a block-local fn caller has the same
                # `{fn <body>}` identity its callers resolve it to.
                caller_symbol = _local_fn_symbol(file_id, caller_scope, caller_name)
            else:
                qualifier_chain = [caller_owner] if caller_owner else []
                caller_symbol = make_symbol_id(file_id, qualifier_chain=qualifier_chain, name=caller_name)
            kind = str(getattr(call, "kind", "") or "")
            site = _SiteFacts(call, file_id, caller_body)
            line = getattr(call, "line", None)
            line_int = int(line) if isinstance(line, (int, float)) else None

            status: str
            callee_file: Optional[str] = None
            callee_symbol: Optional[str] = None
            callee_name: Optional[str] = None
            receiver: Optional[str] = None
            confidence = 0.0
            reason = "rust_unresolved"
            possible: List[str] = []
            # overhaul phase 1: receiver types known for this call (written text, file whose names it uses, `Self`
            # owner), tried against the std pack when the repository rules leave the call open; and the call's
            # resulting value type
            std_cands: List[Tuple[str, str, Optional[str]]] = []
            pending_vtype: Optional[Tuple[Any, str]] = None

            if kind == "method_call":
                method_name = str(getattr(call, "method_name", "") or "")
                receiver = getattr(call, "receiver", None)
                callee_name = method_name
                trait_self = (file_id, str(caller_owner))
                if (
                    receiver in ("self", "Self") and caller_owner and site.trait_default
                    and trait_self in trait_defaults.trait_methods
                    and trait_defaults.dispatch([trait_self], method_name) is not None
                ):
                    # PVIZ-242 (PASS-93): `self.m()` in a trait default body
                    # runs on any implementer.
                    status, confidence, reason, callee_file, callee_symbol, poss = (
                        trait_defaults.dispatch([trait_self], method_name)
                    )
                    possible.extend(poss)
                elif receiver in ("self", "Self") and caller_owner:
                    if method_name in own.impl_methods.get(caller_owner, ()):
                        status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.9
                        reason = "rust_self_method_call"
                        callee_file = file_id
                        callee_symbol = make_symbol_id(file_id, qualifier_chain=[caller_owner], name=method_name)
                    else:
                        status, confidence, reason = (
                            CallStatus.AMBIGUOUS.value, 0.4,
                            "rust_self_method_not_found_in_same_file_impl",
                        )
                        got = _trait_default_outcome(
                            trait_defaults, file_id, caller_owner, method_name, possible,
                            trait_defaults.impl_identity(site, file_id, caller_owner),
                        )
                        if got is not None:
                            status, confidence, reason, callee_file, callee_symbol = got
                else:
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.2,
                        "rust_method_call_unknown_receiver_type",
                    )
                    # PVIZ-071 (PASS-21): `receiver` is not `self`/`Self` --
                    # it may be a local variable statically bound (within
                    # this function/method's own body only, by
                    # rust_collect_receiver_binds) to the result of a
                    # canonical, already-proven producer call. Resolve via
                    # the indexed join ONLY -- never a second, independent
                    # producer guess.
                    bkey = (caller_name, caller_owner, line_int or 0, str(receiver or ""), method_name)
                    bind = receiver_bind_index.get(file_id, {}).get(bkey)
                    if bind is not None:
                        producer_callee_path = str(getattr(bind, "producer_callee_path", "") or "")
                        if producer_callee_path.startswith("^"):
                            # `if let Some(h) = self.slot.take() { h.run() }`: the local is the unwrapped value of the
                            # scrutinee call at <line>:<col> -- resolved like the next link of a chain through `?`
                            _l, _, _c = producer_callee_path[1:].partition(":")
                            if _l.isdigit() and _c.isdigit():
                                chain_links.append((len(out), (int(_l), int(_c))))
                                unwrap_links.add(len(out))
                            producer_callee_path = ""
                        if producer_callee_path.startswith("%"):
                            # `Suffix(ref s) => s.matches_all(..)`: the local is payload `slot` of a variant; the
                            # method resolves on the type the enum declares for it
                            vref = producer_callee_path[1:]
                            vpath, sep, slot = vref.rpartition("#")
                            if not sep:
                                vpath, _, slot = vref.rpartition(".")
                            hit = _variant_enum(
                                tindex, own, file_id, caller_owner, vpath, file_symbols, module_index,
                            ) if vpath and slot else None
                            ptype = tindex.variant_payload_type(hit[0], hit[1], hit[2], slot) if hit else None
                            esyms = file_symbols.get(hit[0]) if hit else None
                            if ptype and esyms is not None:
                                got = _typed_receiver_outcome(
                                    tindex, ptype, method_name, own=esyms, own_file_id=hit[0], caller_owner=None,
                                    file_symbols=file_symbols, module_index=module_index,
                                    trait_defaults=trait_defaults, site=None,
                                    reason_ok="rust_variant_binding_receiver_call",
                                )
                                if got is not None:
                                    status, confidence, reason, callee_file, callee_symbol = got[:5]
                                    possible.extend(got[5])
                            producer_callee_path = ""  # not a callee path: nothing below applies
                        if producer_callee_path.endswith("*"):
                            # `let n = Arc::new(Notify::new());`: through the pointer, the inner value's methods --
                            # except those the pointer's own std traits supply (`n.clone()` clones the `Arc`)
                            producer_callee_path = (
                                "" if method_name in _POINTER_TRAIT_METHODS else producer_callee_path[:-1]
                            )
                        # `let (tx, rx) = mpsc::channel(8);`: `#<i>` marks element i of the tuple the call returns
                        element: Optional[int] = None
                        _path, _hash, _idx = producer_callee_path.rpartition("#")
                        if _hash and _idx.isdigit() and _path:
                            producer_callee_path, element = _path, int(_idx)
                        # Fork patch 0112: a trailing `?` is the helper's mark for `let x = f(..)?` / `.unwrap()` /
                        # `.expect(..)`: the local holds the unwrapped value, which no struct-literal producer proof covers
                        unwrapped = producer_callee_path.endswith("?")
                        if unwrapped:
                            producer_callee_path = producer_callee_path[:-1]
                        # Fork patch 0147: `@Type` is the helper's mark for a local whose type is WRITTEN at its
                        # declaration (`let ws = Workspace {..}`, `let x: Foo = ..`), not a callee path.
                        local_type = producer_callee_path[1:] if producer_callee_path.startswith("@") else ""
                        if local_type:
                            p_status, p_file, p_symbol = CallStatus.UNRESOLVED.value, None, None
                            _p_reason = ""
                        else:
                            p_status, _p_conf, _p_reason, p_file, p_symbol = _resolve_rust_callee_path(
                                producer_callee_path, own=own, own_file_id=file_id, caller_owner=caller_owner,
                                file_symbols=file_symbols, module_index=module_index, caller_body=caller_body,
                                trait_defaults=trait_defaults, site=site,
                            )
                            if (
                                p_status != CallStatus.RESOLVED_INTERNAL.value and not unwrapped and element is None
                                and producer_callee_path.endswith("::default") and "<" not in producer_callee_path
                            ):
                                # `let errs = PartialErrorBuilder::default();` with a derived `Default` (no fn to
                                # resolve): `Default::default() -> Self`, so the value is the type written before it
                                local_type = producer_callee_path[: -len("::default")]
                        if local_type == "Self":
                            local_type = str(caller_owner or "")
                        if local_type:
                            std_cands.append((local_type, file_id, caller_owner))
                            got = _typed_receiver_outcome(
                                tindex, local_type, method_name, own=own, own_file_id=file_id,
                                caller_owner=caller_owner, file_symbols=file_symbols, module_index=module_index,
                                trait_defaults=trait_defaults, site=site,
                                reason_ok="rust_local_typed_receiver_method_call",
                            )
                            if got is not None:
                                status, confidence, reason, callee_file, callee_symbol = got[:5]
                                possible.extend(got[5])
                        if p_status == CallStatus.RESOLVED_INTERNAL.value and p_file and p_symbol:
                            produced = None if unwrapped or element is not None else producers.produced((p_file, p_symbol))
                            if produced is not None:
                                produced_file, produced_type = produced
                                produced_syms = file_symbols.get(produced_file)
                                if produced_syms and method_name in produced_syms.impl_methods.get(produced_type, ()):
                                    # PVIZ-207 (PASS-75): a chained producer
                                    # keeps its own provenance label.
                                    chained = (p_file, p_symbol) in producers.chains
                                    status, confidence, reason = (
                                        CallStatus.RESOLVED_INTERNAL.value, 0.75 if chained else 0.8,
                                        "rust_chained_factory_receiver_call" if chained else "rust_factory_receiver_call",
                                    )
                                    callee_file = produced_file
                                    callee_symbol = make_symbol_id(
                                        produced_file, qualifier_chain=[produced_type], name=method_name,
                                    )
                                else:
                                    # PVIZ-222 (PASS-83): the produced type's
                                    # un-overridden trait default; PVIZ-242
                                    # (PASS-93): any impl of its owner
                                    # identity, in any file.
                                    produced_id = trait_defaults.decl_identity(produced_file, produced_type)
                                    got = None
                                    if produced_id or (produced_syms and produced_type in produced_syms.impl_methods):
                                        got = _trait_default_outcome(
                                            trait_defaults, produced_file, produced_type, method_name, possible,
                                            produced_id,
                                        )
                                    if got is not None and got[0] == CallStatus.RESOLVED_INTERNAL.value:
                                        chained = (p_file, p_symbol) in producers.chains
                                        status, confidence, callee_file, callee_symbol = (
                                            got[0], 0.75 if chained else 0.8, got[3], got[4],
                                        )
                                        is_default = got[2] == "rust_trait_default_method_call"
                                        reason = (
                                            ("rust_chained_factory_receiver_trait_default_call" if chained
                                             else "rust_factory_receiver_trait_default_call") if is_default
                                            else ("rust_chained_factory_receiver_call" if chained
                                                  else "rust_factory_receiver_call")
                                        )
                                    elif got is not None:
                                        status, confidence, reason = got[0], got[1], got[2]
                        if (
                            status == CallStatus.UNRESOLVED.value and p_status == CallStatus.RESOLVED_INTERNAL.value
                            and p_file and p_symbol
                        ):
                            # Fork patch 0112 (CALLGRAPH-02): the local is bound to the result of a resolved internal fn
                            # whose DECLARED return type is a concrete named type: the method resolves on that type through
                            # the same cascade a written receiver type uses (the type's names are scoped to the fn's file).
                            dv = tindex.declared_value_type(str(p_file), str(p_symbol), unwrap=unwrapped, element=element)
                            callee_syms = file_symbols.get(str(p_file))
                            if dv is not None:
                                std_cands.append((dv[0], str(p_file), dv[1]))
                            if dv is not None and callee_syms is not None:
                                # fork patch 0133: a fn of an inline module writes its return type in that scope
                                decl_site = tindex.fn_declaring_site(str(p_file), str(p_symbol)) if dv[1] is None else None
                                got = _typed_receiver_outcome(
                                    tindex, dv[0], method_name, own=callee_syms, own_file_id=str(p_file),
                                    caller_owner=dv[1], file_symbols=file_symbols, module_index=module_index,
                                    trait_defaults=trait_defaults, site=decl_site,
                                    reason_ok="rust_declared_return_receiver_call",
                                )
                                if got is not None:
                                    status, confidence, reason, callee_file, callee_symbol = got[:5]
                                    possible.extend(got[5])
                        if (
                            p_status == CallStatus.EXTERNAL.value and _p_reason in _EXTERNAL_PRODUCER_REASONS
                            and element is None and _producer_type_head(producer_callee_path)
                            and _pack_rooted(own, producer_callee_path.rstrip("?"), caller_body)
                        ):
                            # `let v = Vec::new()` / `let f = File::open(p)?`: a std type's constructor makes that type
                            std_cands.append((str(_producer_type_head(producer_callee_path)), file_id, None))
                        if (
                            status == CallStatus.UNRESOLVED.value and p_status == CallStatus.EXTERNAL.value
                            and _p_reason in _EXTERNAL_PRODUCER_REASONS
                            and not tindex.repo_trait_may_apply(_producer_type_head(producer_callee_path), method_name)
                            and _std_rooted(own, producer_callee_path.rstrip("?"), caller_body, tindex)
                        ):
                            # `let v = Vec::new(); v.push(x)` / `let h = thread::spawn(..); h.join()`: the local
                            # holds what a std / external-crate call made, so its method is that library's -- unless
                            # a trait of the repository declares the name (it may be implemented for the std type)
                            status, confidence, reason = (
                                CallStatus.EXTERNAL.value, 0.6, "rust_external_value_method_call",
                            )
                    if status == CallStatus.UNRESOLVED.value and not site.receiver_bounds:
                        # CR02 (D-RS1): a written concrete receiver type.
                        rtype = str(getattr(call, "receiver_param_type", None) or "") or (
                            tindex.self_field_type(file_id, caller_owner, str(receiver or ""))
                            if not site.trait_default else None
                        ) or (
                            # `SHERLOCK.as_bytes()` / `ONCE.get_or_init(..)`: a CONST / STATIC of this file (by the
                            # naming convention, so no local of the same name is mistaken for it)
                            tindex.const_types.get((file_id, str(receiver)), "")
                            if bind is None and receiver and re.match(r"^[A-Z][A-Z0-9_]*$", str(receiver)) else ""
                        )
                        if rtype:
                            std_cands.append((rtype, file_id, caller_owner))
                            got = _typed_receiver_outcome(
                                tindex, rtype, method_name, own=own, own_file_id=file_id, caller_owner=caller_owner,
                                file_symbols=file_symbols, module_index=module_index, trait_defaults=trait_defaults,
                                site=site, reason_ok="rust_typed_receiver_method_call",
                            )
                            if got is not None:
                                status, confidence, reason, callee_file, callee_symbol = got[:5]
                                possible.extend(got[5])
                        if not rtype and status == CallStatus.UNRESOLVED.value and bind is None:
                            # overhaul phase 1: a literal, range, or `self` field path (through std pointers, into
                            # structs of other files, indexed)
                            rp = _receiver_path_type(str(receiver or ""), file_id, caller_owner, caller_body)
                            rp_syms = file_symbols.get(rp[1]) if rp is not None else None
                            if rp is not None and rp_syms is not None:
                                std_cands.append((rp[0], rp[1], None))
                                got = _typed_receiver_outcome(
                                    tindex, rp[0], method_name, own=rp_syms, own_file_id=rp[1], caller_owner=None,
                                    file_symbols=file_symbols, module_index=module_index,
                                    trait_defaults=trait_defaults, site=site if rp[1] == file_id else None,
                                    reason_ok="rust_field_path_receiver_call",
                                )
                                if got is not None:
                                    status, confidence, reason, callee_file, callee_symbol = got[:5]
                                    possible.extend(got[5])
                    if status == CallStatus.UNRESOLVED.value and site.receiver_bounds:
                        # PVIZ-242 (PASS-93): a generic / dyn / impl-trait
                        # parameter receiver.
                        got = _bounds_dispatch(
                            site.receiver_bounds, method_name, own_file_id=file_id, site=site,
                            trait_defaults=trait_defaults, possible_out=possible,
                        )
                        if got is not None:
                            status, confidence, reason, callee_file, callee_symbol = got
                        elif _std_bound_method(site.receiver_bounds, method_name, file_id, caller_body):
                            status, confidence, reason = CallStatus.EXTERNAL.value, 0.65, "rust_std_bound_method_call"
                    if std_flow is not None and std_cands and (
                        status == CallStatus.UNRESOLVED.value
                        or reason in ("rust_external_value_method_call", "rust_typed_receiver_external_method")
                    ):
                        # overhaul phase 1: the receiver's known type is a std type -- the method is std's (EXTERNAL,
                        # with its result type for the next link), or the type derefs to a repository type that has it
                        for c_text, c_file, c_owner in std_cands:
                            got = _std_receiver(c_text, method_name, c_file,
                                                caller_body if c_file == file_id else None, c_owner)
                            if got is None:
                                continue
                            if got[0] == CallStatus.EXTERNAL.value:
                                if status == CallStatus.UNRESOLVED.value:
                                    status, confidence, reason = got[0], got[1], got[2]
                                if got[6] is not None:
                                    pending_vtype = (got[6], c_file)
                            else:
                                status, confidence, reason, callee_file, callee_symbol = got[:5]
                                possible.extend(got[5])
                            break
                    if (
                        status == CallStatus.UNRESOLVED.value and reason == "rust_method_call_unknown_receiver_type"
                        and method_name not in repo_method_names
                    ):
                        # Fork patch 0104: no impl, trait or function of the repository is named `method_name`, so a call
                        # that compiles can only reach a method of std or of another crate (`opt.unwrap()`, `v.push(x)`).
                        status, confidence, reason = (
                            CallStatus.EXTERNAL.value, 0.6, "rust_method_not_declared_in_repository",
                        )

            elif kind == "call":
                callee_path = str(getattr(call, "callee_path", "") or "")
                callee_name = callee_path
                status, confidence, reason, callee_file, callee_symbol = _resolve_rust_callee_path(
                    callee_path, own=own, own_file_id=file_id, caller_owner=caller_owner,
                    file_symbols=file_symbols, module_index=module_index, caller_body=caller_body,
                    trait_defaults=trait_defaults, possible_out=possible, site=site,
                )
                callee_value = str(getattr(call, "callee_value", "") or "")
                if not callee_path and callee_value in ("field", "container", "call_result"):
                    # accuracy overhaul (DYNAMIC calls): the callee is a value -- `(self.f)(x)`, `fs[i](x)`, `make()(x)`
                    status, confidence, reason = CallStatus.DYNAMIC.value, 0.8, f"rust_{callee_value}_value_call"

            else:
                status, confidence, reason = CallStatus.UNRESOLVED.value, 0.1, "rust_unknown_call_kind"

            pos = getattr(call, "pos", None)
            if pos and len(pos) == 2 and pos[0]:
                pos_rows[(file_id, (int(pos[0]), int(pos[1])))] = len(out)
            rc = getattr(call, "recv_call", None)
            if (
                kind == "method_call" and status != CallStatus.RESOLVED_INTERNAL.value
                and str(getattr(call, "method_name", "") or "") in ("unwrap", "expect")
                and isinstance(rc, dict) and rc.get("line") and rc.get("col")
            ):
                # `<call>.unwrap()` / `.expect(..)`: a chain link through it continues on the unwrapped value
                unwrap_inner[len(out)] = (int(rc["line"]), int(rc["col"]))
            # overhaul phase 1: a method no repository item names (`unwrap`, `lock`) was already marked EXTERNAL by patch
            # 0104, but it still passes its value on to the next link of a chain
            open_receiver = reason in ("rust_method_call_unknown_receiver_type", "rust_method_not_declared_in_repository")
            if (
                kind == "method_call" and open_receiver
                and isinstance(rc, dict) and rc.get("line") and rc.get("col")
            ):
                chain_links.append((len(out), (int(rc["line"]), int(rc["col"]))))
            elif kind == "method_call" and open_receiver:
                # Fork patch 0147: the receiver is a local whose visible `let` is initialized by exactly one call
                # (the helper's `recv_binding`, lexically scoped): `let s = Builder::new().build(); s.run()`. The
                # method resolves on what that call returns, like the next link of a chain.
                rb = getattr(call, "recv_binding", None)
                if rb and len(rb) == 2 and rb[0]:
                    chain_links.append((len(out), (int(rb[0]), int(rb[1]))))
                    binding_rows.add(len(out))

            if pending_vtype is not None:
                row_vtype[len(out)] = pending_vtype
            out.append(
                ResolvedCall(
                    language="rust",
                    caller_file=file_id,
                    caller_symbol=caller_symbol,
                    status=status,
                    confidence=confidence,
                    reason=reason,
                    callee_file=callee_file,
                    callee_symbol=callee_symbol,
                    line=int(line) if isinstance(line, (int, float)) else None,
                    receiver=receiver,
                    callee_name=callee_name,
                    possible_callee_symbols=sorted(set(possible)) if possible and status != CallStatus.RESOLVED_INTERNAL.value else None,
                    # accuracy overhaul: `helper()` with `helper` a parameter (a closure / fn value) -- DYNAMIC
                    dynamic_kind=(
                        (str(getattr(call, "callee_value", "") or "") or "parameter") if status == CallStatus.DYNAMIC.value
                        else None),
                )
            )

    # CR02 (D-RS1): builder chains, innermost link first (bounded rounds).
    for _round in range(8):
        progressed = False
        remaining: List[Tuple[int, Tuple[int, int]]] = []
        for ri, rpos in chain_links:
            row = out[ri]
            inner_i = pos_rows.get((row.caller_file, rpos))
            inner = out[inner_i] if inner_i is not None else None
            unwrapped_link = ri in unwrap_links
            vt = row_vtype.get(inner_i) if inner_i is not None else None
            if inner is not None and vt is not None and std_flow is not None \
                    and inner.status != CallStatus.RESOLVED_INTERNAL.value:
                # overhaul phase 1: the link's value came out of a std call whose result type the pack knows
                vty = std_flow.unwrapped(vt[0]) if unwrapped_link else vt[0]
                got = _std_receiver(vty, str(row.callee_name or ""), vt[1], None, None) if vty is not None else None
                if got is not None:
                    progressed = True
                    if got[0] == CallStatus.EXTERNAL.value:
                        if row.status != CallStatus.EXTERNAL.value:  # an EXTERNAL row keeps its own reason
                            out[ri] = dataclasses.replace(row, status=got[0], confidence=got[1], reason=got[2])
                    else:
                        out[ri] = dataclasses.replace(
                            row, status=got[0], confidence=got[1], reason=got[2], callee_file=got[3],
                            callee_symbol=got[4], possible_callee_symbols=got[5] or None,
                        )
                    if got[6] is not None:
                        row_vtype[ri] = (got[6], vt[1])
                    continue
            if inner is not None and inner.status != CallStatus.RESOLVED_INTERNAL.value and inner_i in unwrap_inner:
                # `Builder::new().build().unwrap().block_on(..)` / `let rt = ...build().unwrap(); rt.block_on(..)`
                inner2_i = pos_rows.get((row.caller_file, unwrap_inner[inner_i]))
                inner = out[inner2_i] if inner2_i is not None else None
                unwrapped_link = True
            if inner is None or inner.status != CallStatus.RESOLVED_INTERNAL.value:
                remaining.append((ri, rpos))
                continue
            owner = None if unwrapped_link else _chain_return_owner(tindex, str(inner.callee_file), str(inner.callee_symbol))
            target_syms = file_symbols.get(str(inner.callee_file))
            if target_syms is None:
                continue
            chain_type, chain_owner = owner, owner
            if unwrapped_link:
                # the unwrapped value: the first argument of the link's declared `Result<T, _>` / `Option<T>`
                dv = tindex.declared_value_type(str(inner.callee_file), str(inner.callee_symbol), unwrap=True)
                if dv is None:
                    continue
                chain_type, chain_owner = dv
            elif owner is None:
                # Fork patch 0127: the link does not return its own type (`Builder::build(&self) -> Searcher`):
                # the next method resolves on the DECLARED return type, when it is a concrete named type (the
                # rule patch 0112 applies to `let x = f(..)`), with that type's names scoped to the link's file.
                dv = tindex.declared_value_type(str(inner.callee_file), str(inner.callee_symbol), unwrap=False)
                method = str(row.callee_name or "")
                if dv is not None and dv[0].split("<", 1)[0].rsplit("::", 1)[-1] in ("Result", "Option") \
                        and method not in _RESULT_OPTION_METHODS:
                    # `let l = TcpListener::bind(a).await?; l.accept()` / `X::open(p)?.read()`: the link's `?` is
                    # stripped with it; a method `Result` / `Option` does not have can only be the unwrapped value's
                    dv = tindex.declared_value_type(str(inner.callee_file), str(inner.callee_symbol), unwrap=True)
                if dv is None:
                    continue
                chain_type, chain_owner = dv
            got = _typed_receiver_outcome(
                tindex, chain_type, str(row.callee_name or ""), own=target_syms, own_file_id=str(inner.callee_file),
                caller_owner=chain_owner, file_symbols=file_symbols, module_index=module_index,
                trait_defaults=trait_defaults, site=None, reason_ok="rust_builder_chain_method_call",
            )
            if (got is None or got[0] == CallStatus.EXTERNAL.value) and std_flow is not None and chain_type:
                # overhaul phase 1: the link returns a std type (`-> MutexGuard<'_, Inner>`, `-> Vec<Task>`)
                sgot = _std_receiver(chain_type, str(row.callee_name or ""), str(inner.callee_file), None, chain_owner)
                if sgot is not None:
                    progressed = True
                    if sgot[0] == CallStatus.EXTERNAL.value:
                        if row.status != CallStatus.EXTERNAL.value:  # an EXTERNAL row keeps its own reason
                            out[ri] = dataclasses.replace(row, status=sgot[0], confidence=sgot[1], reason=sgot[2])
                    else:
                        out[ri] = dataclasses.replace(
                            row, status=sgot[0], confidence=sgot[1], reason=sgot[2], callee_file=sgot[3],
                            callee_symbol=sgot[4], possible_callee_symbols=sgot[5] or None,
                        )
                    if sgot[6] is not None:
                        row_vtype[ri] = (sgot[6], str(inner.callee_file))
                    continue
            if got is None or got[0] == CallStatus.EXTERNAL.value:
                continue
            progressed = True
            out[ri] = dataclasses.replace(
                row, status=got[0], confidence=0.75 if got[0] == CallStatus.RESOLVED_INTERNAL.value else got[1],
                reason=got[2], callee_file=got[3], callee_symbol=got[4],
                possible_callee_symbols=got[5] or None,
            )
        chain_links = remaining
        if not progressed:
            break
    for ri in binding_rows:  # fork patch 0147: own provenance label
        if out[ri].reason == "rust_builder_chain_method_call":
            out[ri] = dataclasses.replace(out[ri], reason="rust_local_call_result_receiver_call")

    out.sort(
        key=lambda c: (c.caller_file, c.line or 0, c.caller_symbol, c.callee_name or "", c.status)
    )
    return out


_PRODUCER_KIND_CONFIDENCE: Dict[str, float] = {
    "direct_return": 0.85,
    "local_constructed_return": 0.8,
    "branch_agreement": 0.75,
}


def _rust_producer_symbol(file_id: str, hint: Any) -> str:
    """The call-graph identity of a producer hint's fn: `file#Owner.f` for
    impl / trait methods, `file#{fn <body>}.f` for a block-local fn
    (PVIZ-184 spelling; PVIZ-207, PASS-75 -- before PASS-75 a block-local
    producer was keyed as the module fn `file#f`), `file#f` otherwise."""
    func_name = str(getattr(hint, "func_name", "") or "")
    caller_owner = getattr(hint, "caller_owner", None)
    if caller_owner:
        return make_symbol_id(file_id, qualifier_chain=[caller_owner], name=func_name)
    scope = str(getattr(hint, "caller_scope", None) or "").strip()
    if scope:
        return _local_fn_symbol(file_id, scope, func_name)
    return make_symbol_id(file_id, name=func_name)


def _rust_produced_type(
    file_id: str, own: _FileSymbols, type_simple: str,
    file_symbols: Mapping[str, _FileSymbols], module_index: Mapping[str, str],
) -> Optional[Tuple[str, str]]:
    """(declaring file, declared type name) of a producer's constructed
    `type_simple`, through the same same-file / `use`-alias / module-path
    identity the call graph uses; None when not an internal type."""
    if type_simple in own.type_names:
        return file_id, type_simple
    if type_simple in own.use_alias_to_path:
        target = own.use_alias_to_path[type_simple]
        mod_part, _, sym_part = target.rpartition("::")
        target_file = _resolve_module(mod_part, own.crate_name, module_index)
        target_syms = file_symbols.get(target_file) if target_file else None
        if target_file and target_syms and sym_part in target_syms.type_names:
            return target_file, sym_part
    return None


class _RustProducerTable:
    """PVIZ-207 (PASS-75): every producer fn's proven type, keyed
    `(file, call-graph symbol)`: direct (PVIZ-067/070 hints) or through
    bounded chaining (analyzer_store.producer_chaining). A chain value-site
    call resolves through `_resolve_rust_callee_path` -- the exact cascade
    ordinary calls use, with the hint fn's own body as the caller body --
    and must reach an internal proven producer. Trait default methods
    (`trait_default`) are producers too; their `Self` is never resolved
    (rustparser_cli emits no `Self::` site for them). PVIZ-222 (PASS-83): a
    value-site call that reaches an un-overridden trait default
    (`_RustTraitDefaults`) links to that default's producer key."""

    def __init__(
        self, file_symbols: Mapping[str, _FileSymbols], module_index: Mapping[str, str],
        trait_defaults: Optional[_RustTraitDefaults] = None,
    ) -> None:
        self.direct: Dict[Tuple[str, str], Optional[Tuple[str, str]]] = {}
        chain_hints: Dict[Tuple[str, str], List[Tuple[str, Any]]] = {}
        for file_id in sorted(file_symbols):
            own = file_symbols[file_id]
            for hint in own.producer_hints:
                func_name = str(getattr(hint, "func_name", "") or "")
                evidence_kind = str(getattr(hint, "evidence_kind", "") or "")
                if not func_name:
                    continue
                key = (file_id, _rust_producer_symbol(file_id, hint))
                if evidence_kind in _PRODUCER_KIND_CONFIDENCE and getattr(hint, "type_simple", ""):
                    produced = _rust_produced_type(
                        file_id, own, str(hint.type_simple), file_symbols, module_index,
                    )
                    if key in self.direct and self.direct[key] != produced:
                        produced = None  # conflicting producer evidence
                    self.direct[key] = produced
                elif evidence_kind == PRODUCER_CHAIN_EVIDENCE_KIND:
                    chain_hints.setdefault(key, []).append((file_id, hint))
        leaves = {}
        for key, hints in chain_hints.items():
            if len(hints) != 1:
                leaves[key] = [UNKNOWN_LEAF]
                continue
            file_id, hint = hints[0]
            leaves[key] = self._leaves(file_id, hint, file_symbols, module_index, trait_defaults)
        self.chains = resolve_producer_chains(self.direct, leaves)

    @staticmethod
    def _leaves(
        file_id: str, hint: Any, file_symbols: Mapping[str, _FileSymbols], module_index: Mapping[str, str],
        trait_defaults: Optional[_RustTraitDefaults] = None,
    ):
        own = file_symbols[file_id]
        caller_owner = getattr(hint, "caller_owner", None)
        body = _caller_body(str(hint.func_name), caller_owner, getattr(hint, "caller_scope", None))
        out = []
        for site in getattr(hint, "value_sites", None) or ():
            if site.get("kind") == "new":
                out.append(type_leaf(_rust_produced_type(
                    file_id, own, str(site.get("type_simple") or ""), file_symbols, module_index,
                )))
                continue
            path = str(site.get("callee_path") or "")
            if bool(getattr(hint, "trait_default", False)) and path.split("::", 1)[0] == "Self":
                out.append(UNKNOWN_LEAF)
                continue
            scope = str(getattr(hint, "caller_scope", None) or "").strip() or None
            call = own.call_sites.get((str(hint.func_name), caller_owner, scope, path))
            status, _conf, _reason, p_file, p_symbol = _resolve_rust_callee_path(
                path, own=own, own_file_id=file_id, caller_owner=caller_owner,
                file_symbols=file_symbols, module_index=module_index, caller_body=body,
                trait_defaults=trait_defaults, site=_SiteFacts(call, file_id, body) if call is not None else None,
            )
            ok = status == CallStatus.RESOLVED_INTERNAL.value and p_file and p_symbol
            out.append(producer_leaf((p_file, p_symbol)) if ok else UNKNOWN_LEAF)
        return out or [UNKNOWN_LEAF]

    def produced(self, key: Tuple[str, str]) -> Optional[Tuple[str, str]]:
        if key in self.direct:
            return self.direct[key]
        hit = self.chains.get(key)
        return hit.produced if hit is not None else None


def build_rust_producers(
    parse_cache: Mapping[str, Any], module_paths: Optional[Mapping[str, str]] = None,
) -> List[Dict[str, Any]]:
    """PVIZ-067 (PASS-19): canonical producer evidence for Rust, normalized
    into the same language-neutral shape Python's `producers[]` already
    uses. The structural proof (every reachable return agrees on one
    constructed struct-literal type) is done in rustparser_cli's
    `rust_infer_producer_hint`; this function only resolves the proven
    bare type name to a concrete owned type, reusing the same same-file/
    `use`-alias/module-path identity index `build_rust_call_graph` already
    builds for call resolution.
    """
    module_index: Dict[str, str] = {}
    file_symbols: Dict[str, _FileSymbols] = {}

    for file_id, parsed in parse_cache.items():
        if not getattr(parsed, "ok", False):
            continue
        mp = (module_paths or {}).get(file_id) or getattr(parsed, "module_path", None)   # CR01-G
        _index_module(module_index, mp, file_id)
        file_symbols[file_id] = _collect_file_symbols(parsed, mp)

    out: List[Dict[str, Any]] = []

    for file_id, own in file_symbols.items():
        for hint in own.producer_hints:
            func_name = str(getattr(hint, "func_name", "") or "")
            type_simple = str(getattr(hint, "type_simple", "") or "")
            evidence_kind = str(getattr(hint, "evidence_kind", "") or "")
            if not func_name or not type_simple or evidence_kind not in _PRODUCER_KIND_CONFIDENCE:
                continue

            produced = _rust_produced_type(file_id, own, type_simple, file_symbols, module_index)
            if produced is None:
                continue

            out.append(
                {
                    "producer_file": file_id,
                    "producer_symbol": _rust_producer_symbol(file_id, hint),
                    "produced_file": produced[0],
                    "produced_class": produced[1],
                    "evidence_kind": evidence_kind,
                    "confidence": _PRODUCER_KIND_CONFIDENCE[evidence_kind],
                }
            )

    # PVIZ-207 (PASS-75): proven producer chains (PVIZ-222, PASS-83: through
    # trait default links too).
    table = _RustProducerTable(file_symbols, module_index, _RustTraitDefaults(parse_cache, set(file_symbols)))
    for key in sorted(table.chains):
        hit = table.chains[key]
        out.append(
            {
                "producer_file": key[0],
                "producer_symbol": key[1],
                "produced_file": hit.produced[0],
                "produced_class": hit.produced[1],
                "evidence_kind": PRODUCER_CHAIN_EVIDENCE_KIND,
                "confidence": PRODUCER_CHAIN_CONFIDENCE,
                "chained_from": [k[1] for k in hit.chained_from],
                "chain_depth": hit.depth,
            }
        )

    out.sort(key=lambda e: (e["producer_file"], e["producer_symbol"], e["produced_file"], e["produced_class"]))
    return out
