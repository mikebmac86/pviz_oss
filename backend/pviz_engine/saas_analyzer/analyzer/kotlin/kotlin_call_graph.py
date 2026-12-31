# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/kotlin/kotlin_call_graph.py
"""
Kotlin function-level call resolver (PVIZ-005 PASS-8 / PVIZ-038).

Consumes the caller-identified call evidence newly emitted by
kotlinparser_cli (`KotlinCallReference.caller_function_fq` /
`caller_class_fq` / `receiver_kind`; see Models.kt's doc comment) together
with the already-extracted `functions`/`classes`/`objects`/`interfaces`
(fq_name-bearing declarations) and `imports` facts to classify every call
site at function granularity. Operates directly on the already-parsed
`parse_cache` (Dict[file_id, KotlinParsedFile]) built by
kotlin_folder_index.build_folder_index() -- no re-parsing.

Resolution scope (conservative, mirrors the Python/Ruby/Rust/Go PASS-7/8
resolvers -- see CALL_GRAPH_ARCHITECTURE.md):
  - same-class method calls, unqualified or `this.`-qualified, including
    recursion
  - same-package top-level function calls, unqualified, including
    recursion
  - explicitly-imported (non-wildcard) top-level function calls
  - qualified calls to a known same-package or explicitly-imported
    class/object member (`SomeObject.method()`)

Any call whose target name resolves to MORE THAN ONE declared symbol in
the same scope (Kotlin supports true overloading, unlike Go) is left
AMBIGUOUS rather than guessing which overload -- see the "overload
ambiguity" false-edge test. `super.foo()` is always AMBIGUOUS (the base
class implementation is not resolved in this pass). Any other receiver
(an arbitrary local variable/parameter, a wildcard-imported symbol, a
complex expression) is left UNRESOLVED -- false edges are worse than
missing edges.

PASS-26 additions (see KOTLIN_EXTENSION_CALL_MODEL.md /
KOTLIN_OVERLOAD_IDENTITY.md):
  - PVIZ-044: caller and callee symbol ids carry the parser signature
    ("p.Widget.run(Int)") exactly when the same declaration name is
    overloaded within its own file (analyzer_store/kotlin_symbol_identity
    is the single source of these rules); an overload set is narrowed by
    call-site arity (`argument_count`) and resolves only when exactly one
    overload can bind.
  - PVIZ-043: a qualified call whose receiver has a structurally proven
    static type (literal, `Type(...)`, typed/constructor-initialized local,
    typed parameter/property, `this`) resolves to a top-level extension
    function (`p.Widget::renderFancy`) only when exactly one candidate in
    the highest Kotlin scope level that has any candidate (explicit import
    > same package > internal wildcard import) matches the receiver type
    exactly, no candidate there is merely possibly-applicable, and no
    member of that name exists anywhere in the receiver's internal
    supertype closure (member dispatch wins). Reason `kotlin_extension_call`.

PASS-29 additions (see KOTLIN_COMPANION_DISPATCH_MODEL.md /
KOTLIN_TYPED_MEMBER_DISPATCH_MODEL.md) -- one shared receiver-qualified
dispatch path (`_qualifier_owner` / `_member_candidates`):
  - PVIZ-081: `C.make()` / `p.C.make()` / `C.Companion.make()` resolve to the
    exact companion declaration `p.C.Companion.make` when the qualifier
    resolves (KotlinTypeScope, never a global simple-name join) to an
    internal class with a companion object defining it. A class qualifier
    never reaches instance members or other nested objects. Reason
    `kotlin_companion_member_call`.
  - PVIZ-082: a qualified call whose receiver type the parser proved
    resolves to the exact member of that internal owner (own, or inherited
    through a COMPLETE internal supertype closure; most-derived per
    signature). A statically-but-not-runtime-exact receiver (declared type,
    `var`, property) whose static type is an interface, or has an internal
    subtype redeclaring the member, stays AMBIGUOUS
    `kotlin_typed_receiver_virtual_dispatch`. Members win over extensions.
    Reasons `kotlin_typed_receiver_member_call` /
    `kotlin_typed_receiver_member_ambiguous`.

PASS-30 additions (see KOTLIN_TYPE_SCOPE_CONTRACT.md /
KOTLIN_INHERITED_DISPATCH_MODEL.md):
  - PVIZ-096: every type name (qualifier, typed receiver, constructor
    receiver, producer return type) is resolved through KotlinTypeScope
    with the caller's lexical classifier context; "same file" is no longer
    a scope level, so a nested type is visible by bare name only inside its
    outer classifiers or through an import. A local class/object shadowing
    the name (parser flag) leaves the receiver unknown.
  - PVIZ-097: an unqualified call in a direct instance member (parser
    `implicit_receiver_source == "this_class"`; never in a lambda, object
    literal, companion, enum, extension, local or top-level function) is
    `this.m()`: after the own class, members inherited through the COMPLETE
    internal supertype closure resolve (arity-narrowed, most-derived),
    before any top-level/imported function or extension. Reasons
    `kotlin_implicit_receiver_member_call` / `..._member_ambiguous` /
    `..._virtual_dispatch` / `..._incomplete_supertypes`. A visible local
    function wins over every member/top-level candidate
    (`kotlin_local_function_call`, unresolved: no local-function identity).

PASS-40 additions:
  - PVIZ-100: `this.m()` resolved to an own-class member (parser proved
    `this` is the enclosing class) gets the same own-vs-inherited overload
    check as the implicit receiver (`_own_member_overload_conflict`): with a
    complete internal closure, an equally arity-applicable inherited
    overload of another signature makes it AMBIGUOUS
    `kotlin_this_receiver_member_ambiguous`.
  - PVIZ-098: `Thing.make()` / `Thing.Companion.make()` whose qualifier head
    is an EXPLICIT (optionally aliased) import of an external class/object
    is EXTERNAL `kotlin_external_import_qualified_call` (no callee identity)
    -- unless a value binding, an internal member property in the caller's
    lexical/inherited scope, or any internal extension named like the
    callee could be involved. Wildcard-only, ambiguous, unknown and
    lowercase fully-qualified (`ext.lib.Thing.make()`) qualifiers keep
    their existing UNRESOLVED status.

PASS-67 additions (parser `local_classifiers`, see Models.kt):
  - PVIZ-168: an object literal / local class between the call and its
    class is resolved against its own evidence first (_local_classifier_
    lookup): an own member name -> UNRESOLVED (no callee identity); a member
    inherited through a COMPLETE internal supertype closure -> the exact
    most-derived declaration (`kotlin_anonymous_object_inherited_member_call`
    / `kotlin_local_class_inherited_member_call`); a provable miss makes the
    classifier transparent; anything else keeps the PASS-50 barrier.
  - PVIZ-169: a receiver/unknown-host lambda also blocks the same-package /
    imported top-level fallback (possible callees only); a call nested in
    transparent lambdas / local functions / local classifiers of a direct
    member (`this_class_nested`) sees the class's inherited members.
  - PVIZ-170: local-class callers carry the canonical `p.C.f.L` class id;
    class-scope lookups use the nearest NON-local class (`context_class_fq`).
"""
from __future__ import annotations

import dataclasses
import json
import re
from functools import lru_cache
from pathlib import Path

from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Tuple

from analyzer_store.call_graph_types import CallStatus, ResolvedCall, make_symbol_id
from analyzer.kotlin.kotlin_semantic import KOTLIN_DYNAMIC_REASONS
from analyzer_store.kotlin_symbol_identity import (
    HOW_EXPLICIT_IMPORT,
    HOW_EXTERNAL_IMPORT,
    HOW_EXTERNAL_QUALIFIED,
    HOW_LEXICAL,
    HOW_SAME_PACKAGE,
    KotlinTypeScope,
    TYPEALIAS_KIND,
    TypeResolution,
    arity_compatible,
    caller_symbol_name,
    extension_symbol_name,
    overloaded_groups,
    with_signature,
)


def _owner_fq_of(fq_name: Optional[str], bare_name: str) -> Optional[str]:
    """Strip the trailing `.bare_name` segment from a function's fq_name to
    recover its enclosing class/package-qualified owner path."""
    if not fq_name or not bare_name:
        return None
    suffix = f".{bare_name}"
    if fq_name.endswith(suffix):
        return fq_name[: -len(suffix)]
    return None


class _Callable:
    """One resolvable function/method/extension declaration (PASS-26)."""

    __slots__ = (
        "file_id", "symbol_name", "signature", "parameter_count",
        "required_parameter_count", "has_vararg", "receiver_type",
        "receiver_is_type_parameter", "function_type_parameters", "parameter_types",
        "value_parameter_names", "value_parameter_types", "type_parameter_names",
    )

    def __init__(self, file_id: str, symbol_name: str, fn: Any) -> None:
        self.file_id = file_id
        self.symbol_name = symbol_name
        self.signature = getattr(fn, "signature", None)
        self.parameter_count = getattr(fn, "parameter_count", 0) or 0
        self.required_parameter_count = getattr(fn, "required_parameter_count", 0) or 0
        self.has_vararg = bool(getattr(fn, "has_vararg", False))
        self.receiver_type = getattr(fn, "receiver_type", None)
        self.receiver_is_type_parameter = bool(getattr(fn, "receiver_is_type_parameter", False))
        # PVIZ-211 (PASS-74): parser "<index>:<receiver>" function-type params.
        self.function_type_parameters = tuple(getattr(fn, "function_type_parameters", None) or ())
        self.parameter_types = tuple(getattr(fn, "parameter_types", None) or ())
        # PVIZ-220 (PASS-82): value parameter names in order (named lambdas).
        self.value_parameter_names = tuple(getattr(fn, "value_parameter_names", None) or ())
        # PVIZ-239 (PASS-92): written value parameter types in order (empty
        # from older parser output) and the type parameter names in scope.
        self.value_parameter_types = tuple(getattr(fn, "value_parameter_types", None) or ())
        self.type_parameter_names = frozenset(getattr(fn, "type_parameter_names", None) or ())


class _Index:
    __slots__ = (
        "package_free_funcs",
        "extensions_by_pkg_name",
        "member_extension_names",
        "overloaded_by_file",
        "file_import_multi",
        "file_wildcards",
        "scope",
        "class_methods",
        "internal_packages",
        "file_pkg",
        "file_imports",
        "decl_file_by_fq",
        "producer_hints_by_file",
        "receiver_binds_by_file",
        "companion_of",
        "subtypes",
        "member_property_names",
        "all_member_extension_names",
        "inner_classes",
        "internal_callable_names",
        "top_level_property_names",
        "local_classifiers",
        "local_members",
        "host_call_arities",
        "qualified_host_receivers",
        "_external_ancestry",
        "_local_closure",
        "type_aliases",
        "member_extensions",
    )

    def __init__(self) -> None:
        # PASS-26: name -> [_Callable] (one entry per declaration/overload).
        self.package_free_funcs: Dict[str, Dict[str, List[_Callable]]] = {}
        self.class_methods: Dict[str, Dict[str, List[_Callable]]] = {}
        # PVIZ-043: (package, simple_name) -> top-level extension declarations.
        self.extensions_by_pkg_name: Dict[Tuple[str, str], List[_Callable]] = {}
        # owner fq -> simple names of MEMBER extensions it declares (these
        # out-rank top-level extensions inside that owner; never resolved).
        self.member_extension_names: Dict[str, set] = {}
        self.overloaded_by_file: Dict[str, set] = {}
        # local name -> every explicit import path with that local name
        # (Kotlin allows importing same-named functions from two packages).
        self.file_import_multi: Dict[str, Dict[str, List[str]]] = {}
        self.file_wildcards: Dict[str, List[str]] = {}
        self.scope: Optional[KotlinTypeScope] = None
        self.internal_packages: set = set()
        self.file_pkg: Dict[str, str] = {}
        self.file_imports: Dict[str, Dict[str, str]] = {}
        # PVIZ-067: fq class/object/interface name -> declaring file_id, used
        # to resolve a producer's returned simple type name to a concrete
        # (produced_file, produced_class) pair.
        self.decl_file_by_fq: Dict[str, str] = {}
        self.producer_hints_by_file: Dict[str, List[Any]] = {}
        # PVIZ-071 (PASS-21): per-call-site receiver-binding evidence (see
        # KotlinExtractor.kt's collectReceiverBinds doc comment).
        self.receiver_binds_by_file: Dict[str, List[Any]] = {}
        # PVIZ-081 (PASS-29): class/interface/enum fq -> fq of the companion
        # object declared DIRECTLY in it (None when the parser reports more
        # than one -- not valid Kotlin, never guessed).
        self.companion_of: Dict[str, Optional[str]] = {}
        # PVIZ-082 (PASS-29): internal type fq -> its proper internal
        # subtypes (reverse of KotlinTypeScope.closure), for virtual-dispatch
        # safety on statically (not runtime-exactly) typed receivers.
        self.subtypes: Dict[str, set] = {}
        # PVIZ-098 (PASS-40): owner fq -> simple names of its member
        # properties, and every member-extension simple name anywhere (a
        # qualifier/callee guard only -- never resolved).
        self.member_property_names: Dict[str, set] = {}
        self.all_member_extension_names: set = set()
        # PVIZ-099 (PASS-50): fqs of `inner class` declarations.
        self.inner_classes: set = set()
        # PVIZ-101 (PASS-50): simple name of every internal function /
        # method / extension (a lambda host named like one is not trusted
        # to be the stdlib function of that name).
        self.internal_callable_names: set = set()
        # PVIZ-145 (PASS-50): package -> simple names of its top-level
        # properties (values that could shadow a package-path head).
        self.top_level_property_names: Dict[str, set] = {}
        # PVIZ-147 (PASS-50): memo for _external_parent_may_participate.
        self._external_ancestry: Dict[str, bool] = {}
        # PVIZ-168/170 (PASS-67): (file_id, local classifier id) -> parser
        # KotlinLocalClassifier, and a memo of their supertype closures.
        self.local_classifiers: Dict[Tuple[str, str], Any] = {}
        self._local_closure: Dict[Tuple[str, str], Tuple[FrozenSet[str], bool]] = {}
        # PVIZ-212 (PASS-74): (file_id, local classifier id) -> own member
        # function name -> [_Callable] (`<id>.<name>[signature]` ids).
        self.local_members: Dict[Tuple[str, str], Dict[str, List[_Callable]]] = {}
        # PVIZ-211 (PASS-74): (file_id, caller_function_fq, line, name) ->
        # [(argument_count, implicit_receiver_barriers, shadowed by a local
        # function)] of the unqualified calls there (lambda-host lookup).
        self.host_call_arities: Dict[Tuple[str, str, int, str], List[Tuple[Optional[int], Tuple[str, ...], bool]]] = {}
        # CR02-K2: (file, caller fq, line, name) -> [(receiver_type, receiver_type_source)] of QUALIFIED calls
        # (`x.apply { }` / `x.run { }` hosts): the parser-proven static type of the host's receiver.
        self.qualified_host_receivers: Dict[Tuple[str, str, int, str], List[Tuple[str, str]]] = {}
        # PVIZ-239 (PASS-92): typealias fq -> [(declaring file_id, parser
        # KotlinTypeAlias)] (several = not one identity, never expanded).
        self.type_aliases: Dict[str, List[Tuple[str, Any]]] = {}
        # Fork patch 0134: (owner fq, simple name) -> the MEMBER extensions that owner declares
        # (`companion object { fun String.encodeUtf8(): ByteString }`), under the symbol their node carries
        # (`<owner>.<Receiver>.<name>`). Read only by the compiler-assisted layer (kotlin_semantic), which names
        # the exact declaration; the PSI rules still never resolve a member extension themselves.
        self.member_extensions: Dict[Tuple[str, str], List[_Callable]] = {}


def _build_index(parse_cache: Mapping[str, Any]) -> _Index:
    idx = _Index()
    idx.scope = KotlinTypeScope(parse_cache)

    for file_id, pf in parse_cache.items():
        if not getattr(pf, "ok", False):
            continue
        pkg = str(getattr(pf, "package_name", None) or "")
        idx.file_pkg[file_id] = pkg
        if pkg:
            idx.internal_packages.add(pkg)

        functions = getattr(pf, "functions", None) or ()
        # PVIZ-212 (PASS-74): local-classifier member functions share the
        # file's overload-identity rules (their callers report the same fqs).
        local_fns = [
            fn for lc in getattr(pf, "local_classifiers", None) or ()
            for fn in getattr(lc, "member_functions", None) or ()
        ]
        overloaded = overloaded_groups(list(functions) + local_fns)
        idx.overloaded_by_file[file_id] = overloaded
        for fn in functions:
            name = str(getattr(fn, "name", "") or "")
            fq_name = getattr(fn, "fq_name", None)
            if not name or not fq_name:
                continue
            receiver_type = str(getattr(fn, "receiver_type", None) or "").strip()
            is_member = bool(getattr(fn, "is_member", False))
            idx.internal_callable_names.add(
                str(getattr(fn, "simple_name", None) or "").strip() or name.rsplit(".", 1)[-1]
            )
            is_overloaded = (str(fq_name), bool(receiver_type)) in overloaded
            sig = getattr(fn, "signature", None)
            if receiver_type:
                simple = str(getattr(fn, "simple_name", None) or "").strip()
                if not simple and name.startswith(f"{receiver_type}."):
                    simple = name[len(receiver_type) + 1:]
                if not simple:
                    continue
                if is_member:
                    owner_fq = _owner_fq_of(fq_name, name)
                    if owner_fq:
                        idx.member_extension_names.setdefault(owner_fq, set()).add(simple)
                        idx.member_extensions.setdefault((owner_fq, simple), []).append(  # fork patch 0134
                            _Callable(file_id, with_signature(f"{owner_fq}.{name}", sig, is_overloaded), fn)
                        )
                    idx.all_member_extension_names.add(simple)
                    continue
                # PVIZ-043: top-level extension -- its own identity space,
                # never a package_free_funcs / class_methods candidate.
                symbol_name = with_signature(
                    extension_symbol_name(pkg, receiver_type, simple), sig, is_overloaded,
                )
                idx.extensions_by_pkg_name.setdefault((pkg, simple), []).append(
                    _Callable(file_id, symbol_name, fn)
                )
                continue

            if is_member:
                owner_fq = _owner_fq_of(fq_name, name)
                if owner_fq:
                    bucket = idx.class_methods.setdefault(owner_fq, {})
                    bucket.setdefault(name, []).append(
                        _Callable(file_id, with_signature(f"{owner_fq}.{name}", sig, is_overloaded), fn)
                    )
            elif getattr(fn, "is_top_level", False) and pkg:
                bucket = idx.package_free_funcs.setdefault(pkg, {})
                bucket.setdefault(name, []).append(
                    _Callable(file_id, with_signature(f"{pkg}.{name}", sig, is_overloaded), fn)
                )

        for prop in getattr(pf, "properties", None) or ():
            pname = str(getattr(prop, "name", "") or "")
            powner = _owner_fq_of(getattr(prop, "fq_name", None), pname)
            if getattr(prop, "is_member", False) and powner:
                idx.member_property_names.setdefault(powner, set()).add(pname)
            elif pname and getattr(prop, "is_top_level", False):
                idx.top_level_property_names.setdefault(pkg, set()).add(pname)

        for decls in (
            getattr(pf, "classes", None) or (),
            getattr(pf, "objects", None) or (),
            getattr(pf, "interfaces", None) or (),
        ):
            for decl in decls:
                dfq = getattr(decl, "fq_name", None)
                if dfq:
                    idx.decl_file_by_fq.setdefault(str(dfq), file_id)
                    if getattr(decl, "is_inner", False):
                        idx.inner_classes.add(str(dfq))

        imap: Dict[str, str] = {}
        imulti: Dict[str, List[str]] = {}
        wildcards: List[str] = []
        for imp in getattr(pf, "imports", None) or ():
            path = str(getattr(imp, "path", "") or "")
            if getattr(imp, "is_wildcard", False):
                if path:
                    wildcards.append(path[:-2] if path.endswith(".*") else path)
                continue
            if not path:
                continue
            alias = getattr(imp, "alias", None)
            local = str(alias) if alias else path.rsplit(".", 1)[-1]
            if local:
                imap[local] = path
                imulti.setdefault(local, []).append(path)
        idx.file_imports[file_id] = imap
        idx.file_import_multi[file_id] = imulti
        idx.file_wildcards[file_id] = sorted(set(wildcards))

        hints = getattr(pf, "producer_hints", None) or ()
        if hints:
            idx.producer_hints_by_file[file_id] = list(hints)

        for rec in getattr(pf, "refs_call", None) or ():
            if (
                str(getattr(rec, "source_kind", "") or "") == "qualified_call"
                and str(getattr(rec, "name", "") or "") in _TYPED_RECEIVER_QUALIFIED_HOSTS
                and isinstance(getattr(rec, "line", None), int)
            ):
                qkey = (file_id, str(getattr(rec, "caller_function_fq", None) or ""), int(rec.line), str(rec.name))
                idx.qualified_host_receivers.setdefault(qkey, []).append((
                    str(getattr(rec, "receiver_type", "") or ""), str(getattr(rec, "receiver_type_source", "") or ""),
                ))
            if str(getattr(rec, "source_kind", "") or "") != "unqualified_direct_call":
                continue
            line = getattr(rec, "line", None)
            if not isinstance(line, int):
                continue
            hkey = (file_id, str(getattr(rec, "caller_function_fq", None) or ""), line, str(getattr(rec, "name", "") or ""))
            idx.host_call_arities.setdefault(hkey, []).append((
                getattr(rec, "argument_count", None),
                tuple(str(b or "") for b in getattr(rec, "implicit_receiver_barriers", None) or ()),
                bool(getattr(rec, "shadowed_by_local_function", False)),
            ))

        binds = getattr(pf, "receiver_binds", None) or ()
        if binds:
            idx.receiver_binds_by_file[file_id] = list(binds)

        for ta in getattr(pf, "type_aliases", None) or ():
            ta_fq = str(getattr(ta, "fq_name", None) or "")
            if ta_fq:
                idx.type_aliases.setdefault(ta_fq, []).append((file_id, ta))

        for lc in getattr(pf, "local_classifiers", None) or ():
            lid = str(getattr(lc, "id", "") or "")
            if lid:
                idx.local_classifiers[(file_id, lid)] = lc
                for fn in getattr(lc, "member_functions", None) or ():
                    fname = str(getattr(fn, "name", "") or "")
                    ffq = str(getattr(fn, "fq_name", "") or "")
                    if not fname or ffq != f"{lid}.{fname}":
                        continue
                    idx.internal_callable_names.add(fname)
                    idx.local_members.setdefault((file_id, lid), {}).setdefault(fname, []).append(_Callable(
                        file_id, with_signature(ffq, getattr(fn, "signature", None), (ffq, False) in overloaded), fn,
                    ))

    # PVIZ-081/082 (PASS-29): owner-identity joins over the shared type
    # scope, built once, O(types x hierarchy depth).
    scope = idx.scope
    for fq in sorted(scope.fq_kind):
        kind = scope.fq_kind[fq]
        if kind == TYPEALIAS_KIND:
            continue
        if kind == "companion_object":
            parent = fq.rpartition(".")[0]
            if parent and parent in scope.fq_kind:
                idx.companion_of[parent] = None if parent in idx.companion_of else fq
        closure, _complete = scope.closure(fq)
        for sup in closure:
            if sup != fq:
                idx.subtypes.setdefault(sup, set()).add(fq)

    return idx


_PRODUCER_KIND_CONFIDENCE: Dict[str, float] = {
    "direct_return": 0.85,
    "local_constructed_return": 0.8,
    "branch_agreement": 0.75,
}


# PVIZ-096 (PASS-30): scope levels a producer's bare return-type name may
# resolve through (wildcard imports stay out, as before PASS-30).
_PRODUCER_TYPE_HOWS = frozenset({HOW_LEXICAL, HOW_EXPLICIT_IMPORT, HOW_SAME_PACKAGE})


def _resolve_producer_type_fq(
    idx: "_Index", *, file_id: str, type_simple: str, function_fq: str = "",
) -> Optional[Tuple[str, str, str]]:
    """Resolve a bare `type_simple` name (from a `producer_hints` entry) to
    `(produced_file, produced_class_simple_name, produced_fq)` through the
    shared KotlinTypeScope, in the lexical scope of the producer function's
    owner (PVIZ-096, PASS-30: a nested type is the produced type only when
    it is visible from there -- never because it is declared somewhere in
    the same file/package). PVIZ-067 section 10: never a repository-global
    simple-name join; ambiguous/unresolved/external fails resolution."""
    scope = idx.scope
    if scope is None or not type_simple:
        return None
    owner = str(function_fq or "").rpartition(".")[0]
    context = owner if owner in scope.fq_kind else None
    res = scope.resolve(file_id, type_simple, context=context)
    if not res.internal or res.how not in _PRODUCER_TYPE_HOWS or res.kind == TYPEALIAS_KIND:
        return None
    fq = str(res.fq)
    produced_file = idx.decl_file_by_fq.get(fq)
    if not produced_file:
        return None
    return produced_file, fq.rsplit(".", 1)[-1], fq


def _resolve_producer_type(
    idx: "_Index", *, file_id: str, type_simple: str, function_fq: str = "",
) -> Optional[Tuple[str, str]]:
    """`(produced_file, produced_class_simple_name)` -- see
    `_resolve_producer_type_fq`."""
    hit = _resolve_producer_type_fq(idx, file_id=file_id, type_simple=type_simple, function_fq=function_fq)
    return None if hit is None else (hit[0], hit[1])


def _build_producer_hint_by_owner_method(
    idx: "_Index",
) -> Dict[Tuple[str, str], Optional[Tuple[str, Any]]]:
    """PVIZ-071 (PASS-21) producer symbol lookup (section 12): indexed
    `(owner_fq_or_package, method_name) -> (declaring_file_id, hint)` join
    built once, O(producers), over the exact same canonical
    `producer_hints` evidence `build_kotlin_producers` already consumes --
    no duplicate factory inference. `owner_fq_or_package` is recovered by
    stripping the trailing `.method_name` segment from the hint's own
    `function_fq` (the SAME convention `_owner_fq_of` uses for call-site
    resolution): a class/object member producer yields its owner class fq;
    a top-level producer yields its declaring package. A method name
    resolving to more than one DIFFERING produced type on the same owner
    maps to None -- ambiguous resolution creates no binding."""
    out: Dict[Tuple[str, str], Optional[Tuple[str, Any]]] = {}
    for file_id in sorted(idx.producer_hints_by_file.keys()):
        for hint in idx.producer_hints_by_file[file_id]:
            function_fq = str(getattr(hint, "function_fq", "") or "")
            if "." not in function_fq:
                continue  # no durable owner/package identity.
            owner, _, method_name = function_fq.rpartition(".")
            if not method_name:
                continue
            key = (owner, method_name)
            if key in out:
                existing = out[key]
                if existing is not None and str(getattr(existing[1], "type_simple", "") or "") == str(getattr(hint, "type_simple", "") or ""):
                    continue
                out[key] = None
            else:
                out[key] = (file_id, hint)
    return out


def _resolve_receiver_owner_candidates(
    idx: "_Index", *, file_id: str, pkg: str, imports: Mapping[str, str], caller_class_fq: Optional[str],
    receiver_kind: str, receiver_name: Optional[str], none_kind_method: Optional[str] = None,
) -> List[str]:
    """PVIZ-071 (PASS-21): candidate owner identities for a PRODUCER call's
    own receiver, in the exact priority order `build_kotlin_call_graph`
    itself already tries for an ordinary `receiver_kind == "none"` call
    (same-class method, then same-package top-level function, then an
    explicitly-imported top-level function) or `receiver_kind ==
    "simple_name"` call (the shared `_qualifier_owner` join: the object
    itself or the class's companion) -- never a repository-global
    simple-name join."""
    if receiver_kind == "none":
        out = []
        if caller_class_fq:
            out.append(caller_class_fq)
        if pkg:
            out.append(pkg)
        if none_kind_method and none_kind_method in imports:
            qualified_path = imports[none_kind_method]
            mod_part, _, _sym = qualified_path.rpartition(".")
            if mod_part:
                out.append(mod_part)
        return out
    if receiver_kind == "this":
        return [caller_class_fq] if caller_class_fq else []
    if receiver_kind == "simple_name" and receiver_name:
        # PVIZ-081 (PASS-29): the SAME qualifier -> owner join ordinary
        # `Q.name()` calls use, so a class-qualified companion factory
        # (`ProducerA.create()`) maps to its companion owner, whose
        # producer_hints carry `...ProducerA.Companion.create`.
        outcome, owner, _q = _qualifier_owner(
            idx, file_id=file_id, text=receiver_name, caller_class_fq=caller_class_fq,
        )
        return [owner] if outcome == _QUALIFIER_OK and owner else []
    return []


def build_kotlin_producers(parse_cache: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """PVIZ-067 (PASS-19): canonical producer evidence for Kotlin,
    normalized into the same language-neutral shape Python's
    `producers[]` already uses. The structural proof is done in
    KotlinExtractor.kt (`inferProducerHint`); this function only resolves
    the proven bare type name to a concrete owned type."""
    idx = _build_index(parse_cache)
    out: List[Dict[str, Any]] = []
    for file_id, hints in idx.producer_hints_by_file.items():
        for hint in hints:
            function_fq = str(getattr(hint, "function_fq", "") or "")
            type_simple = str(getattr(hint, "type_simple", "") or "")
            evidence_kind = str(getattr(hint, "evidence_kind", "") or "")
            if not function_fq or not type_simple or evidence_kind not in _PRODUCER_KIND_CONFIDENCE:
                continue
            resolved = _resolve_producer_type(
                idx, file_id=file_id, type_simple=type_simple, function_fq=function_fq,
            )
            if resolved is None:
                continue
            produced_file, produced_class = resolved
            out.append(
                {
                    "producer_file": file_id,
                    "producer_symbol": make_symbol_id(file_id, name=function_fq),
                    "produced_file": produced_file,
                    "produced_class": produced_class,
                    "evidence_kind": evidence_kind,
                    "confidence": _PRODUCER_KIND_CONFIDENCE[evidence_kind],
                }
            )
    out.sort(key=lambda e: (e["producer_file"], e["producer_symbol"], e["produced_file"], e["produced_class"]))
    return out


def _resolve_candidates(
    candidates: Optional[List[_Callable]], argument_count: Optional[int] = None,
) -> Tuple[Optional[_Callable], bool]:
    """Returns (single_callable_or_None, is_ambiguous_overload).

    PASS-26 (PVIZ-044): candidates are first narrowed by call-site arity
    (only when both the call's argument count and the declarations'
    signature data are known). Exactly one bindable candidate resolves;
    several stay ambiguous; NONE bindable is reported as not-found (an
    arity-incompatible declaration is provably not the callee)."""
    if not candidates:
        return None, False
    bindable = [c for c in candidates if arity_compatible(c, argument_count)]
    if not bindable:
        return None, False
    if len(bindable) > 1:
        return None, True
    return bindable[0], False


# ---------------------------------------------------------------------------
# PASS-29 (PVIZ-081 / PVIZ-082): shared receiver-qualified dispatch.
#
#   qualifier / receiver evidence
#       -> structurally justified owner identity   (_qualifier_owner /
#                                                   _receiver_resolution)
#       -> exact member declaration candidates      (_member_candidates)
#       -> arity / overload narrowing               (_resolve_candidates)
#       -> canonical callee symbol id
#
# One path for class/object/companion qualifiers and typed receivers; no
# bare-name method index detached from owners. See
# KOTLIN_COMPANION_DISPATCH_MODEL.md / KOTLIN_TYPED_MEMBER_DISPATCH_MODEL.md.
# ---------------------------------------------------------------------------

_QUALIFIER_NOT_A_TYPE = "not_a_type"
_QUALIFIER_NO_COMPANION = "no_companion"
_QUALIFIER_OK = "ok"

# Receiver-type sources whose binding fixes the RUNTIME class, not only the
# static type: a direct `Widget()` receiver, or a `val` local initialized
# with one. (`var` locals and class/file properties -- which may be `open`
# and overridden -- prove only the static type.)
_RUNTIME_EXACT_SOURCES = frozenset({"constructor_call", "local_constructor_init"})


def _qualifier_owner(
    idx: _Index, *, file_id: str, text: str, caller_class_fq: Optional[str],
) -> Tuple[str, Optional[str], Optional[str]]:
    """(outcome, owner_fq, qualifier_fq) for a class/object qualifier text
    used as `Q.name(...)` (`Q` simple, aliased or dotted).

    The qualifier is resolved with the shared KotlinTypeScope (Kotlin
    precedence; never a repository-global simple-name join). Kotlin then
    dispatches `Q.name()` to:
      - Q itself when Q is an `object` / companion object;
      - Q's companion object when Q is a class / interface / enum -- never
        to Q's instance members or to any other nested object.
    PVIZ-096 (PASS-30): resolved in the caller's lexical classifier scope
    (`context=caller_class_fq`), so a nested declaration is a qualifier
    only where Kotlin makes its bare name visible."""
    scope = idx.scope
    if scope is None or not text:
        return _QUALIFIER_NOT_A_TYPE, None, None
    res = scope.resolve(file_id, text, context=caller_class_fq)
    if not res.internal or res.kind == TYPEALIAS_KIND:
        return _QUALIFIER_NOT_A_TYPE, None, None
    fq = str(res.fq)
    if res.kind in ("object", "companion_object"):
        return _QUALIFIER_OK, fq, fq
    companion = idx.companion_of.get(fq)
    if not companion:
        return _QUALIFIER_NO_COMPANION, None, fq
    return _QUALIFIER_OK, companion, fq


def _more_derived(idx: _Index, a: str, b: str) -> bool:
    """True when owner `a` is a proper internal subtype of owner `b`."""
    return a != b and a in idx.subtypes.get(b, ())


def _member_candidates(
    idx: _Index, owner_fq: str, name: str,
) -> Tuple[List[_Callable], bool]:
    """(candidates, inherited_only) for member `name` dispatched on owner
    `owner_fq`: the owner's own declarations plus declarations inherited
    through its structurally resolved internal supertype closure
    (KotlinTypeScope.closure / OwnerSupertype evidence). For each parameter
    signature only the most-derived declaration is kept (an override hides
    the overridden one); two unrelated owners keeping the same signature
    (diamond) both stay, so arity narrowing reports them ambiguous.

    Inherited declarations are used ONLY when the owner's closure is
    complete (every transitive parent is internal or a core builtin): an
    external/unresolved parent could supply a more specific member
    (PVIZ-083 territory, out of scope) -- then only the owner's own
    declarations count."""
    scope = idx.scope
    own = list(idx.class_methods.get(owner_fq, {}).get(name) or ())
    closure, complete = scope.closure(owner_fq) if scope is not None else (frozenset(), False)
    declaring = [owner_fq] if own else []
    if complete:
        declaring += [
            fq for fq in sorted(closure)
            if fq != owner_fq and name in idx.class_methods.get(fq, {})
        ]
    if not declaring:
        return [], False
    return _most_derived_candidates(idx, declaring, name), not own


def _most_derived_candidates(idx: _Index, declaring: List[str], name: str) -> List[_Callable]:
    """Declarations `name` of the `declaring` owners; per parameter
    signature only the most-derived one is kept (an override hides the
    overridden one), unrelated owners with the same signature all stay."""
    by_sig: Dict[Any, List[Tuple[str, _Callable]]] = {}
    for owner in declaring:
        for cand in idx.class_methods.get(owner, {}).get(name) or ():
            key = cand.signature if cand.signature is not None else ("<nosig>", owner, cand.symbol_name)
            by_sig.setdefault(key, []).append((owner, cand))
    out: List[_Callable] = []
    for key in sorted(by_sig, key=repr):
        group = by_sig[key]
        out.extend(
            cand for owner, cand in group
            if not any(_more_derived(idx, other, owner) for other, _c in group)
        )
    return out


def _is_virtual_dispatch(idx: _Index, recv_fq: str, name: str) -> bool:
    """A statically typed receiver may hold a subtype at runtime: the call
    is NOT provably bound to one declaration when the static type is an
    interface, or any internal proper subtype of it declares `name`."""
    scope = idx.scope
    if scope is not None and scope.fq_kind.get(recv_fq) == "interface":
        return True
    return any(name in idx.class_methods.get(sub, {}) for sub in idx.subtypes.get(recv_fq, ()))


def _resolve_owner_member(
    idx: _Index, *, owner_fq: str, name: str, argument_count: Optional[int],
    reason_ok: str, reason_ambiguous: str, confidence: float,
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str]]]:
    """Exact member of a structurally resolved owner -> canonical edge
    tuple; AMBIGUOUS when overloads/diamond cannot be narrowed by arity;
    None when the owner has no applicable member (caller decides)."""
    cands, _inherited = _member_candidates(idx, owner_fq, name)
    hit, ambiguous = _resolve_candidates(cands, argument_count)
    if ambiguous:
        return CallStatus.AMBIGUOUS.value, 0.3, reason_ambiguous, None, None
    if hit is None:
        return None
    return (
        CallStatus.RESOLVED_INTERNAL.value, confidence, reason_ok,
        hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
    )


def _resolve_qualified_owner_call(
    idx: _Index, *, outcome: str, owner: Optional[str], qualifier_fq: Optional[str],
    name: str, argument_count: Optional[int],
) -> Tuple[str, float, str, Optional[str], Optional[str]]:
    """PVIZ-081: `Q.name()` once `_qualifier_owner` established Q as an
    internal type. Companion members keep their own canonical identity
    (`p.C.Companion.make`) -- the call syntax `C.make()` is joined to that
    declaration, never collapsed into an instance member of `p.C`."""
    not_found = (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_qualified_target_method_not_found", None, None)
    scope = idx.scope
    enum_kinds = ("enum", "enum_class")
    if outcome == _QUALIFIER_NO_COMPANION and qualifier_fq and scope is not None             and scope.fq_kind.get(qualifier_fq.rpartition(".")[0]) in enum_kinds:
        # Open defect K7: `Shape.SQUARE.half(2)`. A classifier declared directly in an enum and used as a
        # receiver is an enum ENTRY, a value of the enum: the call is the entry's own member or the one it
        # inherits from the enum class, exactly as a call inside the entry's body.
        verdict, entry_outcome, _possible = _enum_entry_lookup(
            idx, entry_fq=qualifier_fq, name=name, argument_count=argument_count)
        if verdict in ("own", "decided") and entry_outcome is not None:
            return entry_outcome
        return not_found
    if outcome != _QUALIFIER_OK or not owner:
        return not_found
    if qualifier_fq and scope is not None and scope.fq_kind.get(qualifier_fq) in enum_kinds             and name in ("valueOf", "values") and name not in idx.class_methods.get(owner, {}):
        # K7: the functions the compiler adds to every enum class; no declaration in the repository
        return (CallStatus.EXTERNAL.value, 0.9, "kotlin_enum_synthetic_function", None, None)
    is_companion = scope is not None and scope.fq_kind.get(owner) == "companion_object"
    hit = _resolve_owner_member(
        idx, owner_fq=owner, name=name, argument_count=argument_count,
        reason_ok="kotlin_companion_member_call" if is_companion else "kotlin_object_or_class_qualified_call",
        reason_ambiguous="kotlin_overload_ambiguous_same_class_method",
        confidence=0.85,
    )
    return hit if hit is not None else not_found


def _resolve_typed_receiver_member(
    idx: _Index, *, file_id: str, rec: Any, name: str,
    caller_class_fq: Optional[str], argument_count: Optional[int],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str]]]:
    """PVIZ-082: member dispatch on a receiver whose static type the parser
    proved (`receiver_type_source`). Only an internal owner's own /
    structurally inherited members are candidates. Returns None (keep the
    existing status; the extension path may still apply) when the type is
    unknown/external or declares no such member."""
    if not name:
        return None
    recv = _receiver_resolution(idx, file_id=file_id, rec=rec, caller_class_fq=caller_class_fq)
    if recv is None or not recv.internal:
        return None
    recv_fq = str(recv.fq)
    cands, _inherited = _member_candidates(idx, recv_fq, name)
    if not cands:
        return None
    source = str(getattr(rec, "receiver_type_source", "") or "")
    runtime_exact = source in _RUNTIME_EXACT_SOURCES and not bool(
        getattr(rec, "receiver_binding_mutable", False)
    )
    if not runtime_exact and _is_virtual_dispatch(idx, recv_fq, name):
        # Fork patch 0124 (owner decision 2026-11-11): the DECLARED member is the edge, marked as virtual
        # dispatch at lower confidence (a subtype may run instead). It used to be AMBIGUOUS, no edge.
        declared = _resolve_owner_member(
            idx, owner_fq=recv_fq, name=name, argument_count=argument_count,
            reason_ok="kotlin_typed_receiver_declared_member_virtual_dispatch",
            reason_ambiguous="kotlin_typed_receiver_member_ambiguous",
            confidence=0.7,
        )
        if declared is not None:
            return declared
        return CallStatus.AMBIGUOUS.value, 0.3, "kotlin_typed_receiver_virtual_dispatch", None, None
    return _resolve_owner_member(
        idx, owner_fq=recv_fq, name=name, argument_count=argument_count,
        reason_ok="kotlin_typed_receiver_member_call",
        reason_ambiguous="kotlin_typed_receiver_member_ambiguous",
        confidence=0.8,
    )


# PVIZ-097 (PASS-30): implicit-receiver owners whose `this` is an ordinary
# instance. Excluded: companion objects (static-like scope) and enums (enum
# entry bodies may override members, but the parser reports entries without
# a supertype link to their enum, so virtual dispatch could not be proven).
_IMPLICIT_RECEIVER_OWNER_KINDS = frozenset({"class", "interface", "object"})


def _resolve_implicit_receiver_member(
    idx: _Index, *, owner_fq: str, name: str, argument_count: Optional[int],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str]]]:
    """PVIZ-097: unqualified `name(...)` in a direct member of `owner_fq`
    (parser `implicit_receiver_source == "this_class"`) whose OWN members
    gave no applicable declaration -- treated exactly like `this.name(...)`:
    the owner's members plus members inherited through its COMPLETE
    internal supertype closure (KotlinTypeScope / OwnerSupertype evidence),
    most-derived per signature, narrowed by arity. Kotlin puts these
    implicit-receiver members before top-level/imported functions and
    before extensions, so any member answer (resolved OR ambiguous) is
    final.

    Returns None -- keep the existing lookup (same-package / imported
    functions) -- when the owner has no applicable member at all. With an
    INCOMPLETE closure (external/unresolved/typealias parent) nothing is
    inferred: if an internal type of the partial closure declares `name`,
    the call is UNRESOLVED (a member may win over any top-level function);
    otherwise None. A call that internal subtypes may dispatch elsewhere
    (an internal proper subtype of the owner declares `name`, or the owner
    is an interface) is AMBIGUOUS, mirroring PASS-29's `this.m()`."""
    scope = idx.scope
    if scope is None or not name:
        return None
    kind = scope.fq_kind.get(owner_fq)
    if kind not in _IMPLICIT_RECEIVER_OWNER_KINDS:
        return None
    closure, complete = scope.closure(owner_fq)
    if not complete:
        if any(name in idx.class_methods.get(fq, {}) for fq in sorted(closure) if fq != owner_fq):
            return CallStatus.UNRESOLVED.value, 0.15, "kotlin_implicit_receiver_incomplete_supertypes", None, None
        return None
    cands, _inherited_only = _member_candidates(idx, owner_fq, name)
    hit, ambiguous = _resolve_candidates(cands, argument_count)
    if hit is None and not ambiguous:
        return None
    if _is_virtual_dispatch(idx, owner_fq, name):
        if hit is not None and not ambiguous:  # fork patch 0124: the declared member is the edge
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.7, "kotlin_implicit_receiver_declared_member_virtual_dispatch",
                hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
            )
        return CallStatus.AMBIGUOUS.value, 0.3, "kotlin_implicit_receiver_virtual_dispatch", None, None
    if ambiguous:
        return CallStatus.AMBIGUOUS.value, 0.3, "kotlin_implicit_receiver_member_ambiguous", None, None
    return (
        CallStatus.RESOLVED_INTERNAL.value, 0.8, "kotlin_implicit_receiver_member_call",
        hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
    )


def _own_member_overload_conflict(
    idx: _Index, *, owner_fq: str, name: str, argument_count: Optional[int], own_symbol: Optional[str],
) -> bool:
    """PVIZ-097: an own-class hit is only final when no INHERITED overload
    of a different signature is equally arity-applicable (inherited members
    share the owner's member scope). Requires a complete closure; with an
    incomplete one the pre-PASS-30 own-class answer is kept."""
    scope = idx.scope
    if scope is None or not own_symbol:
        return False
    _closure, complete = scope.closure(owner_fq)
    if not complete:
        return False
    cands, _inherited_only = _member_candidates(idx, owner_fq, name)
    _hit, ambiguous = _resolve_candidates(cands, argument_count)
    return ambiguous


def _internal_extension_named(idx: _Index, *, file_id: str, pkg: str, name: str) -> bool:
    """True when ANY internal extension named `name` could be visible at a
    call site in `file_id`: a top-level extension imported explicitly from
    an internal package, declared in the same package or reachable through
    an internal wildcard import, or a member extension anywhere."""
    if name in idx.all_member_extension_names:
        return True
    if idx.extensions_by_pkg_name.get((pkg, name)):
        return True
    for path in idx.file_import_multi.get(file_id, {}).get(name, ()):
        mod_part, _, sym = path.rpartition(".")
        if idx.extensions_by_pkg_name.get((mod_part, sym)):
            return True
    return any(
        idx.extensions_by_pkg_name.get((w, name)) for w in idx.file_wildcards.get(file_id, ())
    )


def _external_import_qualifier(
    idx: _Index, *, file_id: str, pkg: str, text: str, name: str, caller_class_fq: Optional[str],
) -> Optional[str]:
    """PVIZ-098: external fq named by qualifier `text` (`Thing`, `T` from
    `import ext.Thing as T`, `Thing.Companion`) when its head resolves
    through an EXPLICIT import of a non-internal declaration
    (KotlinTypeScope `external_import`, which already lets lexical
    classifiers win and turns duplicate local import names / internal
    packages into ambiguous / unresolved). None -- keep the existing status
    -- when an internal member property named like the head is visible
    from the caller's class (own, lexically enclosing or inherited; members
    out-rank imports) or an internal extension named `name` might be the
    callee."""
    scope = idx.scope
    if scope is None or not text or not name:
        return None
    res = scope.resolve(file_id, text, context=caller_class_fq)
    if res.how != HOW_EXTERNAL_IMPORT or not res.fq:
        return None
    head = text.split(".", 1)[0]
    level = caller_class_fq if caller_class_fq in scope.fq_kind else None
    while level is not None:
        closure, _complete = scope.closure(level)
        if any(head in idx.member_property_names.get(fq, ()) for fq in closure):
            return None
        level = scope.lexical_outer(level)
    if _internal_extension_named(idx, file_id=file_id, pkg=pkg, name=name):
        return None
    return str(res.fq)


_EXACT, _SUPER, _POSSIBLE, _INAPPLICABLE = "exact", "super", "possible", "inapplicable"


def _receiver_resolution(
    idx: _Index, *, file_id: str, rec: Any, caller_class_fq: Optional[str],
) -> Optional[TypeResolution]:
    """Structurally proven static receiver type -> resolved identity, or
    None when unknown. Only internal (non-typealias) declarations, core
    builtins and explicitly-imported/fully-qualified external types count
    as known; everything else leaves the call to its existing status.

    PVIZ-096 (PASS-30): the type text is written inside the caller's
    function/class (local, parameter, enclosing-class property) or, for a
    top-level caller, at file level -- resolved with `context =
    caller_class_fq`. A local class/object shadowing the name (parser
    `receiver_shadowed_by_local_classifier`) leaves it unknown."""
    scope = idx.scope
    if scope is None or getattr(rec, "receiver_shadowed_by_local_classifier", False):
        return None
    source = str(getattr(rec, "receiver_type_source", "") or "")
    text = str(getattr(rec, "receiver_type", "") or "").strip()
    if not source:
        return None
    if source == "this_class":
        res = scope.internal(caller_class_fq)
    elif source.endswith("_literal") or source.endswith("_literal_init"):
        res = scope.builtin(text)
    elif source in ("constructor_call", "local_constructor_init", "property_constructor_init"):
        res = scope.resolve(file_id, text, context=caller_class_fq)
        # `Name(...)` constructs only when Name is an internal CLASS (not an
        # object/interface/typealias) and no same-package top-level function
        # of that name could be the callee instead.
        if not res.internal or res.kind in ("interface", "object", "companion_object", TYPEALIAS_KIND):
            return None
        if text in idx.package_free_funcs.get(idx.file_pkg.get(file_id, ""), {}):
            return None
    else:
        res = scope.resolve(file_id, text, context=caller_class_fq)
    if res.internal and res.kind != TYPEALIAS_KIND:
        return res
    if res.builtin or res.external:
        return res
    return None


def _classify_candidate(idx: _Index, recv: TypeResolution, cand: _Callable) -> str:
    scope = idx.scope
    if cand.receiver_is_type_parameter or scope is None:
        return _POSSIBLE
    # Top-level extension declaration: its receiver type is file-level text.
    c = scope.resolve(cand.file_id, cand.receiver_type)
    if not (c.internal or c.builtin or c.external) or c.kind == TYPEALIAS_KIND:
        return _POSSIBLE
    if c.fq == recv.fq:
        return _EXACT
    if recv.internal:
        closure, complete = scope.closure(recv.fq)
        if c.fq in closure:
            return _SUPER
        if c.internal:
            # An internal supertype can only enter the closure through an
            # internal (resolved) parent; unresolved parents keep it possible.
            return _INAPPLICABLE if complete else _POSSIBLE
        return _INAPPLICABLE if complete else _POSSIBLE
    if recv.builtin:
        known = scope.builtin_closure(recv.fq)
        if c.internal:
            return _INAPPLICABLE  # an internal type is never a builtin's supertype
        if known is not None:
            if c.fq in known:
                return _SUPER
            return _POSSIBLE if str(c.fq).startswith("java.lang.") else _INAPPLICABLE
        return _SUPER if c.fq == "kotlin.Any" else _POSSIBLE
    # external receiver
    if c.internal:
        return _INAPPLICABLE  # external types cannot have internal supertypes
    return _SUPER if c.fq == "kotlin.Any" else _POSSIBLE


def _member_shadows(idx: _Index, recv: TypeResolution, name: str) -> bool:
    """Kotlin member dispatch wins over extensions: True when any internal
    type in the receiver's supertype closure declares a member `name`."""
    if not recv.internal or idx.scope is None:
        return False
    closure, _complete = idx.scope.closure(recv.fq)
    return any(name in idx.class_methods.get(fq, {}) for fq in closure)


def _receiver_declared_once(idx: _Index, cand: "_Callable") -> bool:
    """The receiver type of extension `cand` is ONE declaration of the repository, not a typealias: a
    multiplatform `expect class Lock` whose JVM `actual` is `typealias Lock = ReentrantLock` (okio) makes an
    extension of Lock apply to a ReentrantLock, though the expect class is not a supertype of it."""
    scope = idx.scope
    if scope is None:
        return False
    c = scope.resolve(cand.file_id, cand.receiver_type)
    if not c.internal:
        return True       # an outside or builtin receiver type: the classification already settled it
    files = scope.fq_files.get(str(c.fq), set())
    return len(files) == 1 and c.kind != TYPEALIAS_KIND


def _resolve_extension_call(
    idx: _Index, *, file_id: str, pkg: str, name: str, rec: Any,
    caller_class_fq: Optional[str], argument_count: Optional[int],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str]]]:
    if not name:
        return None
    imports_multi = idx.file_import_multi.get(file_id, {})

    # Kotlin scope levels, highest precedence first. An explicit import of
    # this name from a NON-internal package makes the external declaration
    # the winning candidate set -- nothing internal can be proven.
    levels: List[Tuple[str, List[_Callable]]] = []
    explicit: List[_Callable] = []
    for path in sorted(set(imports_multi.get(name, ()))):
        mod_part, _, sym = path.rpartition(".")
        if mod_part not in idx.internal_packages:
            return None
        explicit.extend(idx.extensions_by_pkg_name.get((mod_part, sym), ()))
    if explicit:
        levels.append(("explicit_import", explicit))
    same_pkg = list(idx.extensions_by_pkg_name.get((pkg, name), ()))
    if same_pkg:
        levels.append(("same_package", same_pkg))
    wild: List[_Callable] = []
    external_wildcard = False
    for w in idx.file_wildcards.get(file_id, ()):
        if w in idx.internal_packages:
            wild.extend(idx.extensions_by_pkg_name.get((w, name), ()))
        else:
            external_wildcard = True
    if wild:
        levels.append(("wildcard_import", wild))
    if not levels:
        return None  # no internal extension candidate at all

    if caller_class_fq and name in idx.member_extension_names.get(caller_class_fq, set()):
        return (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_extension_ambiguous", None, None)

    recv = _receiver_resolution(idx, file_id=file_id, rec=rec, caller_class_fq=caller_class_fq)
    if recv is None:
        return None  # unknown receiver type: keep the existing status

    if _member_shadows(idx, recv, name):
        return (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_extension_shadowed_by_member", None, None)

    none_applies = True
    for level_name, cands in levels:
        exact: List[_Callable] = []
        supers: List[_Callable] = []
        blocking = False
        for cand in cands:
            if not arity_compatible(cand, argument_count):
                continue
            kind = _classify_candidate(idx, recv, cand)
            if kind != _INAPPLICABLE or not _receiver_declared_once(idx, cand):
                none_applies = False
            if kind == _EXACT:
                exact.append(cand)
            elif kind == _SUPER:
                supers.append(cand)
            elif kind == _POSSIBLE:
                blocking = True
        if len(supers) == 1 and not exact and not blocking and not (level_name == "wildcard_import" and external_wildcard):
            # The one applicable candidate of this level declares its receiver as a SUPERTYPE of the call's
            # receiver (`fun Doc.summary()` called on a `Memo : Doc`) and has no rival here: it is the callee.
            # This was AMBIGUOUS, as if a supertype receiver always had a competitor.
            hit = supers[0]
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.75 if recv.internal else 0.65, "kotlin_extension_call_supertype_receiver",
                hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
            )
        if supers:
            # Kotlin picks the most specific applicable candidate: an exact
            # receiver beats a supertype receiver ONLY when the parameter
            # signatures are identical (otherwise parameter specificity could
            # make the call ambiguous or pick the supertype candidate).
            if len(exact) != 1 or exact[0].signature is None or any(
                sup.signature != exact[0].signature for sup in supers
            ):
                blocking = True
        if level_name == "wildcard_import" and external_wildcard and exact:
            blocking = True  # an external star import may supply a same-level rival
        if blocking or len(exact) > 1:
            return (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_extension_ambiguous", None, None)
        if len(exact) == 1:
            hit = exact[0]
            confidence = 0.8 if recv.internal else 0.7
            return (
                CallStatus.RESOLVED_INTERNAL.value, confidence, "kotlin_extension_call",
                hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
            )
        # no applicable candidate at this level: fall through to the next.
    if none_applies and not recv.internal and (recv.builtin or recv.external):
        # Open defect K13: the receiver is a type from outside the repository (`name.trim()` on a String) and
        # every extension of this name the file can see is declared for a type it cannot be (`fun Doc.trim()`).
        # The repository has no member of that type either, so the call leaves it. It was UNRESOLVED, as if
        # the look-alike could be the callee.
        return (CallStatus.EXTERNAL.value, 0.7, "kotlin_extension_of_other_type_external_receiver", None, None)
    return None


# ---------------------------------------------------------------------------
# PASS-50: implicit-receiver barriers (PVIZ-101), outer instance receivers
# of inner classes (PVIZ-099), own-member answers with an external parent
# (PVIZ-147) and package-qualified external calls (PVIZ-145).
# ---------------------------------------------------------------------------

# Kotlin stdlib functions whose lambda parameter has NO receiver: inside
# such a lambda the enclosing implicit receivers are unchanged. Matched by
# simple name only when no internal function of that name exists.
_NON_RECEIVER_LAMBDA_HOSTS = frozenset({
    "let", "also", "takeIf", "takeUnless", "forEach", "forEachIndexed",
    "map", "mapNotNull", "mapIndexed", "mapIndexedNotNull", "mapTo", "mapNotNullTo",
    "flatMap", "filter", "filterNot", "filterIndexed", "filterTo", "any", "all",
    "none", "count", "first", "firstOrNull", "last", "lastOrNull", "find",
    "findLast", "single", "singleOrNull", "sortedBy", "sortedByDescending",
    "sortBy", "sortByDescending", "groupBy", "associate", "associateBy",
    "associateWith", "sumOf", "maxByOrNull", "minByOrNull", "maxOf", "minOf",
    "maxOfOrNull", "minOfOrNull", "fold", "foldIndexed", "reduce", "onEach",
    "partition", "distinctBy", "zip", "takeWhile", "dropWhile", "takeLastWhile",
    "dropLastWhile", "indexOfFirst", "indexOfLast", "getOrPut", "getOrElse",
    "computeIfAbsent", "removeIf", "removeAll", "retainAll", "compareBy",
    "compareByDescending", "thenBy", "thenByDescending", "mapValues", "mapKeys",
    "filterKeys", "filterValues", "use", "chunked", "windowed", "joinToString",
    "ifEmpty", "ifBlank",
})
# ...only in their unqualified (top-level) form; `x.run { }` /
# `x.runCatching { }` take a receiver lambda.
_NON_RECEIVER_UNQUALIFIED_HOSTS = frozenset({
    "run", "runCatching", "repeat", "lazy", "synchronized", "require", "check",
    "requireNotNull", "checkNotNull", "measureTimeMillis", "measureNanoTime",
    "thread", "generateSequence",
})
# Hosts whose lambda provably HAS a receiver.
_RECEIVER_LAMBDA_HOSTS = frozenset({
    "with", "apply", "buildString", "buildList", "buildSet", "buildMap",
    "sequence", "iterator",
})
_RECEIVER_QUALIFIED_HOSTS = frozenset({"run", "runCatching", "apply", "with"})

_BARRIER_ANONYMOUS = "anonymous_object"
_BARRIER_RECEIVER_LAMBDA = "receiver_lambda"
_BARRIER_UNKNOWN_LAMBDA = "unknown_lambda"
_BARRIER_EXTENSION = "extension_receiver"
_BARRIER_LOCAL_CLASS = "local_class"

_BARRIER_OUTCOMES: Dict[str, Tuple[str, float, str]] = {
    _BARRIER_ANONYMOUS: (CallStatus.UNRESOLVED.value, 0.15, "kotlin_anonymous_object_implicit_receiver"),
    _BARRIER_RECEIVER_LAMBDA: (CallStatus.UNRESOLVED.value, 0.15, "kotlin_receiver_lambda_implicit_receiver"),
    _BARRIER_EXTENSION: (CallStatus.UNRESOLVED.value, 0.15, "kotlin_extension_implicit_receiver"),
    _BARRIER_UNKNOWN_LAMBDA: (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_lambda_implicit_receiver_ambiguous"),
    _BARRIER_LOCAL_CLASS: (CallStatus.UNRESOLVED.value, 0.15, "kotlin_local_class_implicit_receiver"),
}


class _HostContext:
    """PVIZ-211 (PASS-74): where a lambda's host call is written -- the
    call record's file / package / class context and the constructs
    OUTSIDE the lambda (`outer`, innermost first). The host call itself is
    found as an unqualified call record of the same caller on the host
    line (`_barrier_line`, `_Index.host_call_arities`)."""

    __slots__ = ("file_id", "pkg", "rec", "caller_class_fq", "outer", "line", "slot", "receiver_param")

    def __init__(
        self, file_id: str, pkg: str, rec: Any, caller_class_fq: Optional[str], outer: List[str], line: Optional[int],
        slot: str = "",
    ) -> None:
        self.file_id, self.pkg, self.rec, self.caller_class_fq = file_id, pkg, rec, caller_class_fq
        self.outer, self.line = outer, line
        # PVIZ-220 (PASS-82): the lambda's argument slot ("t" / "<i>" /
        # "n:<name>"; "" = unknown, the position-free PASS-74 verdict).
        self.slot = slot
        # PVIZ-239 (PASS-92): set by _internal_host_lambda when ONE host
        # declaration decides a receiver verdict -- the parameter whose
        # function type supplies the lambda's receiver.
        self.receiver_param: Optional[_FnParam] = None


def _barrier_line(rec: Any, pos: int) -> Optional[int]:
    """Host-call line of barrier entry `pos` (parser
    `implicit_receiver_barrier_lines`); older parser output without it: the
    call's own line (exact for single-line lambdas only)."""
    lines = list(getattr(rec, "implicit_receiver_barrier_lines", None) or ())
    if lines:
        return lines[pos] if pos < len(lines) and lines[pos] > 0 else None
    line = getattr(rec, "line", None)
    return line if isinstance(line, int) else None


def _barrier_slot(rec: Any, pos: int) -> str:
    """PVIZ-220 (PASS-82): lambda argument slot of barrier entry `pos`
    (parser `implicit_receiver_barrier_args`), "" when not reported."""
    slots = list(getattr(rec, "implicit_receiver_barrier_args", None) or ())
    return str(slots[pos] or "") if pos < len(slots) else ""


_HOST_TRANSPARENT, _HOST_RECEIVER, _HOST_NONE, _HOST_UNKNOWN = "transparent", "receiver", "none", "unknown"


def _slot_parameter_index(cand: _Callable, slot: str) -> Optional[int]:
    """PVIZ-220 (PASS-82): the value parameter a lambda in `slot` binds to
    in `cand`, or None (unknown slot, vararg host, unknown name/index): a
    trailing lambda binds the LAST parameter, a positional one parameter i,
    a named one the parameter of that name."""
    n = int(cand.parameter_count or 0)
    if not slot or n <= 0 or cand.has_vararg:
        return None
    if slot == "t":
        return n - 1
    if slot.startswith("n:"):
        names = list(cand.value_parameter_names)
        return names.index(slot[2:]) if len(names) == n and names.count(slot[2:]) == 1 else None
    if slot.isdigit():
        i = int(slot)
        return i if i < n else None
    return None


def _legacy_function_param_verdict(idx: _Index, cand: _Callable, slot: str = "") -> str:
    """How a lambda argument binds to `cand` (position unknown): transparent
    when every function-typed parameter has no receiver, receiver when
    every one has, unknown otherwise (none / mixed, or a parameter type that
    is an internal typealias -- possibly of a function type). The pre-PASS-92
    rule, kept for parser output without `value_parameter_types`."""
    ftp = cand.function_type_parameters
    if not ftp:
        return _HOST_UNKNOWN
    scope = idx.scope
    if scope is not None:
        for text in cand.parameter_types:
            res = scope.resolve(cand.file_id, text)
            if res.internal and res.kind == TYPEALIAS_KIND:
                return _HOST_UNKNOWN
    # PVIZ-220 (PASS-82): a known argument slot selects exactly one
    # parameter -- mixed receiver/non-receiver hosts are decided by it. A
    # non-function-typed parameter there (incl. a typealias) stays unknown.
    pi = _slot_parameter_index(cand, slot)
    if pi is not None:
        by_index = {entry.partition(":")[0]: entry.partition(":")[2] for entry in ftp}
        if str(pi) not in by_index:
            return _HOST_UNKNOWN
        return _HOST_TRANSPARENT if by_index[str(pi)] == "" else _HOST_RECEIVER
    receivers = {entry.partition(":")[2] for entry in ftp}
    if receivers == {""}:
        return _HOST_TRANSPARENT
    if "" not in receivers:
        return _HOST_RECEIVER
    return _HOST_UNKNOWN


# ---------------------------------------------------------------------------
# PVIZ-239 (PASS-92): positional function-type parameters with typealias
# expansion, and the receiver type a receiver lambda binds.
#
# Each value parameter of a host declaration is classified from the parser's
# positional `value_parameter_types`: a function type written in place
# (`function_type_parameters`), or an INTERNAL typealias chain (alias of
# alias ..., bounded, one declaration per alias) ending in a function type
# -- its receiver text is resolved where that function type is written (the
# alias's file); a type parameter receiver (`typealias H<T> = T.() -> Unit`,
# `fun <T> f(b: T.() -> Unit)`) binds a receiver of unknown type. An alias
# chain that cannot be followed (several declarations, depth, an external
# or unresolved target) is UNKNOWN; any other parameter type is NOT a
# function type.
# ---------------------------------------------------------------------------

_FN_NOT, _FN_UNKNOWN = "not_function", "unknown"
_MAX_ALIAS_DEPTH = 8


class _FnParam:
    """A function-typed parameter: `receiver` text ("" = none) written in
    `file_id` under lexical class `context`; `type_params` are the type
    parameter names in scope where it is written."""

    __slots__ = ("receiver", "file_id", "context", "type_params")

    def __init__(self, receiver: str, file_id: str, context: Optional[str], type_params: FrozenSet[str]) -> None:
        self.receiver, self.file_id, self.context, self.type_params = receiver, file_id, context, type_params


def _matching_open(text: str, close: int) -> int:
    depth = 0
    for i in range(close, -1, -1):
        if text[i] == ")":
            depth += 1
        elif text[i] == "(":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _function_type_receiver(text: str) -> Optional[str]:
    """Receiver text of a written function type (`Builder.() -> Unit` ->
    "Builder", `() -> Unit` / `suspend (Int) -> R` -> ""), None when `text`
    is not syntactically a function type (or is annotated: unknown)."""
    t = (text or "").strip()
    for _ in range(8):
        if t.startswith("suspend "):
            t = t[len("suspend "):].strip()
            continue
        if t.startswith("(") and t.endswith("?") and _matching_open(t[:-1], len(t) - 2) == 0:
            t = t[1:-2].strip()
            continue
        if t.startswith("(") and t.endswith(")") and _matching_open(t, len(t) - 1) == 0:
            t = t[1:-1].strip()
            continue
        break
    if not t or "@" in t:
        return None
    depth = 0
    arrow = -1
    i = 0
    while i < len(t):
        if t.startswith("->", i):
            if depth == 0:
                arrow = i
                break
            i += 2
            continue
        ch = t[i]
        if ch in "(<[":
            depth += 1
        elif ch in ")>]":
            depth -= 1
        i += 1
    if arrow < 0:
        return None
    head = t[:arrow].rstrip()
    if not head.endswith(")"):
        return None
    start = _matching_open(head, len(head) - 1)
    if start < 0:
        return None
    recv = head[:start].rstrip()
    if not recv:
        return ""
    return recv[:-1].strip() if recv.endswith(".") and len(recv) > 1 else None


def _owner_context(idx: _Index, symbol_name: str) -> Optional[str]:
    """Lexical class context of a declaration named `symbol_name`."""
    owner = symbol_name.split("(", 1)[0].rpartition(".")[0]
    scope = idx.scope
    return owner if scope is not None and owner in scope.fq_kind else None


def _expand_alias(idx: _Index, file_id: str, text: str, context: Optional[str]) -> Any:
    """_FnParam | _FN_NOT | _FN_UNKNOWN for a written parameter type that
    is not a function type in place (typealias expansion, see above)."""
    scope = idx.scope
    if scope is None or not text:
        return _FN_UNKNOWN
    seen: set = set()
    cur_file, cur_text, cur_ctx = file_id, text, context
    for _ in range(_MAX_ALIAS_DEPTH):
        res = scope.resolve(cur_file, cur_text.rstrip("?").strip(), context=cur_ctx)
        if not res.internal:
            return _FN_NOT
        if res.kind != TYPEALIAS_KIND:
            return _FN_NOT
        fq = str(res.fq)
        decls = idx.type_aliases.get(fq) or []
        if fq in seen or len(decls) != 1:
            return _FN_UNKNOWN
        seen.add(fq)
        alias_file, alias = decls[0]
        target = str(getattr(alias, "target", None) or "")
        if not target:
            return _FN_UNKNOWN
        alias_ctx = fq.rpartition(".")[0]
        alias_ctx = alias_ctx if alias_ctx in scope.fq_kind else None
        recv = _function_type_receiver(target)
        if recv is not None:
            return _FnParam(recv, alias_file, alias_ctx, frozenset(getattr(alias, "type_parameter_names", None) or ()))
        cur_file, cur_text, cur_ctx = alias_file, target, alias_ctx
    return _FN_UNKNOWN


def _positional_function_params(idx: _Index, cand: _Callable) -> Optional[List[Any]]:
    """Per value parameter of `cand`: _FnParam | _FN_NOT | _FN_UNKNOWN;
    None without positional parser evidence (older output)."""
    types = cand.value_parameter_types
    n = int(cand.parameter_count or 0)
    if not types or len(types) != n:
        return None
    direct = {entry.partition(":")[0]: entry.partition(":")[2] for entry in cand.function_type_parameters}
    context = _owner_context(idx, cand.symbol_name)
    out: List[Any] = []
    for i, text in enumerate(types):
        if str(i) in direct:
            out.append(_FnParam(direct[str(i)], cand.file_id, context, cand.type_parameter_names))
        elif not text:
            out.append(_FN_UNKNOWN)
        else:
            out.append(_expand_alias(idx, cand.file_id, text, context))
    return out


def _function_param_binding(idx: _Index, cand: _Callable, slot: str = "") -> Tuple[str, Optional[_FnParam]]:
    """(verdict, receiver parameter) of a lambda argument bound to `cand`:
    the PASS-82 slot rule over positional, typealias-expanded parameters
    (`_positional_function_params`). The receiver parameter is reported for
    a receiver verdict decided by exactly one parameter (known slot, or the
    only function-typed parameter)."""
    entries = _positional_function_params(idx, cand)
    if entries is None:
        return _legacy_function_param_verdict(idx, cand, slot), None
    pi = _slot_parameter_index(cand, slot)
    if pi is not None:
        e = entries[pi]
        if not isinstance(e, _FnParam):
            return _HOST_UNKNOWN, None
        return (_HOST_TRANSPARENT, None) if e.receiver == "" else (_HOST_RECEIVER, e)
    if any(e == _FN_UNKNOWN for e in entries):
        return _HOST_UNKNOWN, None
    fns = [e for e in entries if isinstance(e, _FnParam)]
    if not fns:
        return _HOST_UNKNOWN, None
    receivers = {e.receiver == "" for e in fns}
    if receivers == {True}:
        return _HOST_TRANSPARENT, None
    if receivers == {False}:
        return _HOST_RECEIVER, (fns[0] if len(fns) == 1 else None)
    return _HOST_UNKNOWN, None


def _function_param_verdict(idx: _Index, cand: _Callable, slot: str = "") -> str:
    """How a lambda argument binds to `cand` (see _function_param_binding)."""
    return _function_param_binding(idx, cand, slot)[0]


def _internal_host_lambda(idx: _Index, host: str, ctx: _HostContext) -> str:
    """PVIZ-211 (PASS-74): a lambda passed to an unqualified host call named
    like an internal callable. The host is bound in Kotlin's scope order --
    outer implicit receivers (each must provably lack `host`), the caller's
    class members (complete closure), explicit import, same package; an
    internal extension or wildcard-imported internal function named `host`
    is not modeled. The first level with an arity-applicable declaration
    decides through its function-typed parameters' receiver facts
    (`_function_param_verdict`); none anywhere -> _HOST_NONE (the stdlib
    classification applies)."""
    file_id, pkg = ctx.file_id, ctx.pkg
    for text in ctx.outer:
        if text.startswith("lambda:"):
            if _lambda_barrier(idx, text[len("lambda:"):]) is not None:
                return _HOST_UNKNOWN
            continue
        if text.startswith("extension_function:"):
            if not _extension_receiver_transparent(
                idx, file_id=file_id, pkg=pkg, receiver_text=text[len("extension_function:"):],
                name=host, caller_class_fq=ctx.caller_class_fq,
            ):
                return _HOST_UNKNOWN
            continue
        kind = _BARRIER_ANONYMOUS if text.startswith("anonymous_object:") else (
            _BARRIER_LOCAL_CLASS if text.startswith("local_class:") else None
        )
        lc = idx.local_classifiers.get((file_id, text.partition(":")[2])) if kind else None
        if lc is None:
            return _HOST_UNKNOWN
        verdict, _o, _p = _local_classifier_lookup(
            idx, file_id=file_id, lc=lc, kind=kind, name=host, argument_count=None,
        )
        if verdict != "transparent":
            return _HOST_UNKNOWN
    # The host call sits OUTSIDE the lambda: its own barriers are exactly
    # the constructs outside it (calls inside the lambda on the host line
    # are not hosts).
    hosts = [
        h for h in idx.host_call_arities.get(
            (file_id, str(getattr(ctx.rec, "caller_function_fq", None) or ""), ctx.line if ctx.line else -1, host), (),
        ) if h[1] == tuple(ctx.outer)
    ]
    if not hosts or any(h[2] for h in hosts):
        return _HOST_UNKNOWN
    arities = {h[0] for h in hosts}

    def _applicable(cands: Any) -> List[_Callable]:
        return [c for c in cands or () if any(arity_compatible(c, n) for n in arities)]

    levels: List[List[_Callable]] = []
    caller_class = ctx.caller_class_fq
    if caller_class:
        source = str(getattr(ctx.rec, "implicit_receiver_source", "") or "")
        scope = idx.scope
        complete = scope is not None and scope.closure(str(caller_class))[1]
        if source not in ("this_class", "this_class_nested") or not complete:
            return _HOST_UNKNOWN
        levels.append(_applicable(_member_candidates(idx, str(caller_class), host)[0]))
    imported = idx.file_imports.get(file_id, {}).get(host)
    if imported:
        mod, _, sym = imported.rpartition(".")
        levels.append(_applicable(idx.package_free_funcs.get(mod, {}).get(sym)))
    if pkg:
        levels.append(_applicable(idx.package_free_funcs.get(pkg, {}).get(host)))
    for cands in levels:
        if cands:
            bindings = [_function_param_binding(idx, c, ctx.slot) for c in cands]
            verdicts = {b[0] for b in bindings}
            if len(verdicts) != 1:
                return _HOST_UNKNOWN
            ctx.receiver_param = bindings[0][1] if len(bindings) == 1 else None
            return next(iter(verdicts))
    if _internal_extension_named(idx, file_id=file_id, pkg=pkg, name=host) or any(
        host in idx.package_free_funcs.get(w, {}) for w in idx.file_wildcards.get(file_id, ())
    ):
        return _HOST_UNKNOWN
    return _HOST_NONE


def _lambda_barrier(idx: _Index, host_text: str, host: Optional[_HostContext] = None) -> Optional[str]:
    qualified = host_text.startswith(".")
    host_name = host_text[1:] if qualified else host_text
    if host_name and host_name in idx.internal_callable_names and host is not None and not qualified:
        verdict = _internal_host_lambda(idx, host_name, host)
        if verdict == _HOST_TRANSPARENT:
            return None
        if verdict == _HOST_RECEIVER:
            return _BARRIER_RECEIVER_LAMBDA
        if verdict == _HOST_UNKNOWN:
            return _BARRIER_UNKNOWN_LAMBDA
        # _HOST_NONE: no internal declaration can be the host.
    elif not host_name or host_name in idx.internal_callable_names:
        return _BARRIER_UNKNOWN_LAMBDA
    if host_name in _RECEIVER_LAMBDA_HOSTS or (qualified and host_name in _RECEIVER_QUALIFIED_HOSTS):
        return _BARRIER_RECEIVER_LAMBDA
    if host_name in _NON_RECEIVER_LAMBDA_HOSTS or (not qualified and host_name in _NON_RECEIVER_UNQUALIFIED_HOSTS):
        return None
    return _BARRIER_UNKNOWN_LAMBDA


def _extension_receiver_transparent(
    idx: _Index, *, file_id: str, pkg: str, receiver_text: str, name: str,
    caller_class_fq: Optional[str],
) -> bool:
    """An extension receiver `T` cannot supply `name` for an unqualified
    call: T is an internal type with a COMPLETE closure none of whose types
    declares a member `name`, and no internal extension `name` exists."""
    scope = idx.scope
    if scope is None:
        return False
    res = scope.resolve(file_id, receiver_text, context=caller_class_fq)
    if not res.internal or res.kind == TYPEALIAS_KIND:
        return False
    closure, complete = scope.closure(str(res.fq))
    if not complete:
        return False
    if any(name in idx.class_methods.get(fq, {}) for fq in closure):
        return False
    return not _internal_extension_named(idx, file_id=file_id, pkg=pkg, name=name)


def _implicit_receiver_barrier(
    idx: _Index, *, file_id: str, pkg: str, rec: Any, name: str,
    caller_class_fq: Optional[str], for_this: bool = False,
) -> Optional[str]:
    """PVIZ-101: the innermost parser-reported construct that may supply an
    implicit receiver (or rebind `this`) ahead of the enclosing class, or
    None when every construct between the call and the class is proven
    transparent (a stdlib non-receiver lambda, an extension receiver that
    cannot declare `name`). `for_this`: any extension receiver rebinds
    `this`."""
    for raw in getattr(rec, "implicit_receiver_barriers", None) or ():
        text = str(raw or "")
        if text == "anonymous_object" or text.startswith("anonymous_object:"):
            return _BARRIER_ANONYMOUS
        if text.startswith("local_class:") or text.startswith("enum_entry:"):
            return _BARRIER_LOCAL_CLASS
        if text.startswith("lambda:"):
            verdict = _lambda_barrier(idx, text[len("lambda:"):])
            if verdict is not None:
                return verdict
            continue
        if text.startswith("extension_function:"):
            if for_this or not _extension_receiver_transparent(
                idx, file_id=file_id, pkg=pkg, receiver_text=text[len("extension_function:"):],
                name=name, caller_class_fq=caller_class_fq,
            ):
                return _BARRIER_EXTENSION
            continue
        return _BARRIER_UNKNOWN_LAMBDA  # unknown construct: never transparent
    return None


# ---------------------------------------------------------------------------
# PASS-67: object literals and local classes (PVIZ-168 / PVIZ-169 /
# PVIZ-170). Their own members have no declaration records (no callee
# identity); their INHERITED members are ordinary internal declarations.
# ---------------------------------------------------------------------------

_LOCAL_RESOLVED_REASON = {
    _BARRIER_ANONYMOUS: "kotlin_anonymous_object_inherited_member_call",
    _BARRIER_LOCAL_CLASS: "kotlin_local_class_inherited_member_call",
}


def _class_context(idx: _Index, file_id: str, caller_class_fq: Optional[str]) -> Optional[str]:
    """PVIZ-170: a local-class caller reports its canonical local id; every
    class-scope lookup (own/inherited/outer members, lexical type context)
    uses the nearest enclosing NON-local class instead (None at top level).
    The local classifier itself is decided by the barrier walk first."""
    if not caller_class_fq:
        return caller_class_fq
    lc = idx.local_classifiers.get((file_id, str(caller_class_fq)))
    if lc is None:
        return caller_class_fq
    return getattr(lc, "context_class_fq", None) or None


def _local_supertype_closure(idx: _Index, file_id: str, lc: Any) -> Tuple[FrozenSet[str], bool]:
    """(internal supertype owners, complete) of an object literal / local
    class. Each supertype text is resolved through KotlinTypeScope in the
    classifier's lexical context (`context_class_fq`); complete only when
    every entry is an internal (non-typealias) declaration with a complete
    closure, or kotlin.Any, and none is shadowed by a local classifier."""
    key = (file_id, str(getattr(lc, "id", "")))
    memo = idx._local_closure.get(key)
    if memo is not None:
        return memo
    scope = idx.scope
    owners: set = set()
    complete = scope is not None
    shadowed = set(getattr(lc, "shadowed_super_types", None) or ())
    context = getattr(lc, "context_class_fq", None) or None
    for raw in getattr(lc, "super_types", None) or ():
        if scope is None:
            break
        if raw in shadowed:
            complete = False
            continue
        res = scope.resolve(file_id, raw, context=context)
        if res.internal and res.kind != TYPEALIAS_KIND:
            closure, sub_complete = scope.closure(str(res.fq))
            owners |= {fq for fq in closure if fq in scope.fq_kind}
            complete = complete and sub_complete
        elif res.builtin and res.fq == "kotlin.Any":
            continue
        else:
            complete = False
    result = (frozenset(owners), complete)
    idx._local_closure[key] = result
    return result


def _local_classifier_lookup(
    idx: _Index, *, file_id: str, lc: Any, kind: str, name: str, argument_count: Optional[int],
) -> Tuple[str, Optional[Tuple[str, float, str, Optional[str], Optional[str]]], List[str]]:
    """PVIZ-168: member lookup of `name` on an object literal / local class
    acting as an implicit (or `this`) receiver. Returns (verdict, outcome,
    possible):
      "own"         it declares a member/property `name` itself. PVIZ-212
                    (PASS-74): an own member FUNCTION resolves to its
                    canonical `<id>.<name>` identity (arity-narrowed;
                    AMBIGUOUS when own/inherited overloads compete, an
                    external parent may out-rank it, or an open local class
                    may be overridden); a property/member extension stays
                    UNRESOLVED (never another owner's member); a member
                    function no own overload applies to falls through to
                    the inherited members;
      "decided"     inherited through a COMPLETE internal closure: exact
                    most-derived declaration, or AMBIGUOUS (overloads,
                    delegation, an open local class);
      "transparent" complete closure and no member `name`: provably not this
                    receiver;
      "blocked"     incomplete closure: an external/unresolved parent may
                    supply it (possible = internal partial-closure members).
    """
    owners, complete = _local_supertype_closure(idx, file_id, lc)
    declaring = sorted(o for o in owners if name in idx.class_methods.get(o, {}))
    possible = sorted({
        make_symbol_id(c.file_id, name=c.symbol_name)
        for o in declaring for c in idx.class_methods.get(o, {}).get(name) or ()
        if arity_compatible(c, argument_count)
    })
    own_fns = idx.local_members.get((file_id, str(getattr(lc, "id", ""))), {}).get(name) or []
    if own_fns:
        own = _local_own_member_outcome(
            idx, lc=lc, own_fns=own_fns, declaring=declaring, complete=complete, name=name,
            argument_count=argument_count, inherited_possible=possible,
        )
        if own is not None:
            return "own", own[0], own[1]
    elif name in set(getattr(lc, "member_names", None) or ()):
        return "own", (CallStatus.UNRESOLVED.value, 0.15, "kotlin_local_classifier_own_member_call", None, None), []
    if not complete:
        return "blocked", None, possible
    if not declaring:
        if any(name in idx.member_property_names.get(o, ()) for o in owners):
            return "blocked", None, []  # inherited property (invoke): not modeled
        return "transparent", None, []
    cands = _most_derived_candidates(idx, declaring, name)
    hit, ambiguous = _resolve_candidates(cands, argument_count)
    if getattr(lc, "delegated_super_types", None):
        return "decided", (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_local_classifier_delegated_member", None, None), possible
    if getattr(lc, "is_open", False):
        return "decided", (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_local_class_virtual_dispatch", None, None), possible
    if ambiguous:
        return "decided", (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_local_classifier_member_ambiguous", None, None), possible
    if hit is None:
        return "decided", (CallStatus.UNRESOLVED.value, 0.15, "kotlin_local_classifier_member_not_applicable", None, None), possible
    return "decided", (
        CallStatus.RESOLVED_INTERNAL.value, 0.8, _LOCAL_RESOLVED_REASON[kind],
        hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
    ), []


def _local_own_member_outcome(
    idx: _Index, *, lc: Any, own_fns: List[_Callable], declaring: List[str], complete: bool,
    name: str, argument_count: Optional[int], inherited_possible: List[str],
) -> Optional[Tuple[Tuple[str, float, str, Optional[str], Optional[str]], List[str]]]:
    """PVIZ-212 (PASS-74): (outcome, possible) of an own member-function
    call on a local classifier, or None when no own overload is
    arity-applicable (inherited members then decide)."""
    bindable = [c for c in own_fns if arity_compatible(c, argument_count)]
    if not bindable:
        return None
    own_syms = sorted(make_symbol_id(c.file_id, name=c.symbol_name) for c in bindable)
    own_sigs = {c.signature for c in bindable}
    inherited = [
        c for c in _most_derived_candidates(idx, declaring, name)
        if arity_compatible(c, argument_count) and c.signature not in own_sigs
    ] if declaring else []
    amb = (CallStatus.AMBIGUOUS.value, 0.3)
    if len(bindable) > 1 or inherited:
        possible = sorted(set(own_syms) | {make_symbol_id(c.file_id, name=c.symbol_name) for c in inherited})
        return amb + ("kotlin_local_classifier_member_ambiguous", None, None), possible
    if not complete and argument_count != 0:
        # PVIZ-147 analog: an external/unresolved parent may declare a more
        # specific overload.
        return amb + ("kotlin_own_member_incomplete_supertypes", None, None), sorted(set(own_syms) | set(inherited_possible))
    if getattr(lc, "is_open", False):
        return amb + ("kotlin_local_class_virtual_dispatch", None, None), own_syms
    hit = bindable[0]
    return (
        CallStatus.RESOLVED_INTERNAL.value, 0.8, "kotlin_local_classifier_own_member_call",
        hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
    ), []


_CONSTRUCTED_LOCAL_REASON = "kotlin_constructed_local_class_member_call"


def _constructed_local_receiver_outcome(
    idx: _Index, *, file_id: str, lc_id: str, name: str, argument_count: Optional[int],
) -> Optional[Tuple[Tuple[str, float, str, Optional[str], Optional[str]], List[str]]]:
    """PVIZ-220 (PASS-82): (outcome, possible) of `L().name(...)` where the
    parser proved the receiver constructs the visible LOCAL class `L`
    (`receiver_local_classifier`). The runtime type is exactly L, so an
    open L does not make the call virtual; own/inherited overload
    competition, an incomplete closure and delegation are decided by the
    same local-classifier lookup as implicit receivers. None (leave the
    existing flow -- e.g. extension dispatch) when L provably has no
    member `name` or the classifier evidence is missing."""
    lc = idx.local_classifiers.get((file_id, lc_id))
    if lc is None or str(getattr(lc, "kind", "") or "") == "anonymous_object":
        return None
    if getattr(lc, "is_open", False):
        lc = dataclasses.replace(lc, is_open=False)
    verdict, outcome, possible = _local_classifier_lookup(
        idx, file_id=file_id, lc=lc, kind=_BARRIER_LOCAL_CLASS, name=name, argument_count=argument_count,
    )
    if verdict == "transparent":
        return None
    if verdict == "blocked" or outcome is None:
        return (CallStatus.UNRESOLVED.value, 0.15, "kotlin_constructed_local_class_incomplete_supertypes",
                None, None), list(possible or [])
    if outcome[0] == CallStatus.RESOLVED_INTERNAL.value:
        outcome = (outcome[0], outcome[1], _CONSTRUCTED_LOCAL_REASON, outcome[3], outcome[4])
    return outcome, list(possible or [])


_ENUM_KINDS = frozenset({"enum", "enum_class"})
_Outcome = Tuple[str, float, str, Optional[str], Optional[str]]


# ---------------------------------------------------------------------------
# CR02-K2: lambdas whose receiver type is fixed by a KNOWN signature.
#
# (a) Library hosts whose lambda parameter is `R.() -> T` with R a library
#     type (`runTest { }` -> kotlinx.coroutines.test.TestScope, `withContext`
#     -> CoroutineScope, `flow { }` -> FlowCollector, `sequence { }` ->
#     SequenceScope, `buildString { }` -> StringBuilder). The host counts as
#     the library function only when no internal callable has its name and
#     the file imports it from that package (explicitly or by wildcard; the
#     kotlin.* default imports need none).
# (b) Internal hosts whose function-typed parameter has such a library
#     receiver (ktor's `BaseTest.runTest(block: suspend TestScope.() -> Unit)`).
# (c) `x.apply { }` / `x.run { }` with the parser-proven static type of `x`
#     (receiver_type evidence of the host call itself); an internal type is
#     decided by _receiver_lambda_lookup exactly like (b) for internal types.
# (d) Unqualified `apply { }`: its receiver IS the next implicit receiver
#     outward (the same object), so the lambda is transparent.
# For a library receiver R the call name decides:
#   - a member / extension of R in the curated catalogue -> EXTERNAL
#     `kotlin_library_receiver_member_call` (the receiver supplies it);
#   - otherwise the lambda is transparent ONLY when R's catalogue is closed
#     (`transparent_ok`), the name is no generic stdlib extension that every
#     receiver has, no internal extension of that name is visible, and the
#     file has no explicit external import of the name and no wildcard
#     import of an untrusted external package (which could add an extension
#     on R). Anything else keeps the barrier (unchanged behaviour).
# StringBuilder is classify-only: CharSequence has too many extensions to
# prove absence.
# ---------------------------------------------------------------------------

_CO_SCOPE = frozenset({
    "coroutineContext", "isActive", "launch", "async", "cancel", "ensureActive", "plus", "produce", "actor",
    "broadcast", "future", "promise", "newCoroutineContext",
})
_LIBRARY_RECEIVERS: Dict[str, Tuple[FrozenSet[str], bool]] = {
    "kotlinx.coroutines.CoroutineScope": (_CO_SCOPE, True),
    "kotlinx.coroutines.test.TestScope": (_CO_SCOPE | frozenset({
        "testScheduler", "backgroundScope", "advanceTimeBy", "advanceUntilIdle", "runCurrent", "currentTime",
        "testTimeSource",
    }), True),
    "kotlinx.coroutines.flow.FlowCollector": (frozenset({"emit", "emitAll"}), True),
    "kotlin.sequences.SequenceScope": (frozenset({"yield", "yieldAll"}), True),
    "kotlin.text.StringBuilder": (frozenset({
        "append", "appendLine", "appendRange", "insert", "insertRange", "delete", "deleteAt", "deleteRange",
        "deleteCharAt", "replace", "reverse", "setLength", "setCharAt", "setRange", "clear", "capacity",
        "ensureCapacity", "trimToSize", "indexOf", "lastIndexOf", "substring", "subSequence", "toString", "get",
        "set", "codePointAt", "appendCodePoint",
    }), False),
}
_LIBRARY_RECEIVER_ALIASES = {"java.lang.StringBuilder": "kotlin.text.StringBuilder"}
# simple names of catalogue receiver types that Kotlin imports by default (kotlin.text.*)
_DEFAULT_IMPORTED_LIBRARY_RECEIVERS = {"StringBuilder": "kotlin.text.StringBuilder"}
# host -> (package it must come from, receiver type)
_LIBRARY_HOSTS: Dict[str, Tuple[str, str]] = {
    "runBlocking": ("kotlinx.coroutines", "kotlinx.coroutines.CoroutineScope"),
    "coroutineScope": ("kotlinx.coroutines", "kotlinx.coroutines.CoroutineScope"),
    "supervisorScope": ("kotlinx.coroutines", "kotlinx.coroutines.CoroutineScope"),
    "withContext": ("kotlinx.coroutines", "kotlinx.coroutines.CoroutineScope"),
    "withTimeout": ("kotlinx.coroutines", "kotlinx.coroutines.CoroutineScope"),
    "withTimeoutOrNull": ("kotlinx.coroutines", "kotlinx.coroutines.CoroutineScope"),
    "launch": ("kotlinx.coroutines", "kotlinx.coroutines.CoroutineScope"),
    "async": ("kotlinx.coroutines", "kotlinx.coroutines.CoroutineScope"),
    "runTest": ("kotlinx.coroutines.test", "kotlinx.coroutines.test.TestScope"),
    "flow": ("kotlinx.coroutines.flow", "kotlinx.coroutines.flow.FlowCollector"),
    "sequence": ("kotlin.sequences", "kotlin.sequences.SequenceScope"),
    "iterator": ("kotlin.sequences", "kotlin.sequences.SequenceScope"),
    "buildString": ("kotlin.text", "kotlin.text.StringBuilder"),
}
_DEFAULT_IMPORT_PACKAGES = frozenset({"kotlin", "kotlin.text", "kotlin.sequences", "kotlin.collections", "kotlin.ranges"})
# stdlib extensions on a generic receiver T: every implicit receiver supplies them
_ANY_RECEIVER_EXTENSIONS = frozenset({
    "let", "run", "apply", "also", "takeIf", "takeUnless", "to", "toString", "equals", "hashCode", "javaClass",
    "use", "runCatching",
})
# wildcard imports that cannot add an extension on a catalogue receiver
_TRUSTED_EXTERNAL_WILDCARDS = frozenset({
    "kotlinx.coroutines", "kotlinx.coroutines.flow", "kotlinx.coroutines.test", "kotlinx.coroutines.channels",
    "kotlinx.coroutines.sync",
})
_TRUSTED_EXTERNAL_PREFIXES = ("kotlin.", "java.", "javax.")
_TYPED_RECEIVER_QUALIFIED_HOSTS = frozenset({"apply", "run"})


def _library_host_receiver(idx: "_Index", file_id: str, host_text: str) -> Optional[str]:
    """CR02-K2 (a): the library receiver type of an (un)qualified host, when the host is provably the library
    function (no internal callable of that name; imported from its package or a default import)."""
    name = host_text[1:] if host_text.startswith(".") else host_text
    hit = _LIBRARY_HOSTS.get(name)
    if hit is None or name in idx.internal_callable_names:
        return None
    if host_text.startswith(".") and name not in ("launch", "async"):
        return None
    pkg, recv = hit
    imported = idx.file_import_multi.get(file_id, {}).get(name, ())
    if imported:  # an explicit import (or alias) of the name outranks wildcard / default imports
        return recv if all(path == f"{pkg}.{name}" for path in imported) else None
    wildcards = idx.file_wildcards.get(file_id, ())
    if any(_untrusted_external_wildcard(idx, w) for w in wildcards):
        return None  # another library could supply a same-named host
    if pkg in _DEFAULT_IMPORT_PACKAGES or pkg in wildcards:
        return recv
    return None


def _internal_top_level_visible(idx: "_Index", *, file_id: str, pkg: str, name: str) -> bool:
    if name in idx.package_free_funcs.get(pkg, {}):
        return True
    for path in idx.file_import_multi.get(file_id, {}).get(name, ()):
        mod, _, sym = path.rpartition(".")
        if sym in idx.package_free_funcs.get(mod, {}):
            return True
    return any(name in idx.package_free_funcs.get(w, {}) for w in idx.file_wildcards.get(file_id, ()))


def _untrusted_external_wildcard(idx: "_Index", w: str) -> bool:
    return w not in idx.internal_packages and w not in _TRUSTED_EXTERNAL_WILDCARDS and not (
        (w + ".").startswith(_TRUSTED_EXTERNAL_PREFIXES)
    )


def _library_receiver_decision(
    idx: "_Index", *, recv_fq: str, file_id: str, pkg: str, name: str,
) -> Optional[Tuple[str, Optional[_Outcome]]]:
    """CR02-K2: ("decided", EXTERNAL outcome) / ("transparent", None) / None for a library receiver type."""
    recv_fq = _LIBRARY_RECEIVER_ALIASES.get(recv_fq, recv_fq)
    entry = _LIBRARY_RECEIVERS.get(recv_fq)
    if entry is None:
        return None
    names, transparent_ok = entry
    if _internal_extension_named(idx, file_id=file_id, pkg=pkg, name=name):
        return None
    if name in names:
        # a visible internal top-level function of that name may win at a higher import level (same package
        # over a wildcard / default import): only classify when none is visible.
        if _internal_top_level_visible(idx, file_id=file_id, pkg=pkg, name=name):
            return None
        return "decided", (CallStatus.EXTERNAL.value, 0.75, "kotlin_library_receiver_member_call", None, None)
    if not transparent_ok or name in _ANY_RECEIVER_EXTENSIONS:
        return None
    for path in idx.file_import_multi.get(file_id, {}).get(name, ()):
        if path.rpartition(".")[0] not in idx.internal_packages:
            return None
    if any(_untrusted_external_wildcard(idx, w) for w in idx.file_wildcards.get(file_id, ())):
        return None
    return "transparent", None


def _receiver_lambda_lookup(
    idx: _Index, *, fnp: _FnParam, file_id: str, pkg: str, name: str, argument_count: Optional[int],
) -> Optional[Tuple[str, Optional[_Outcome], List[str]]]:
    """PVIZ-239 (PASS-92): `name(...)` inside a lambda whose host binds it
    to the function type `fnp` with receiver R (`R.() -> Unit`, possibly
    through typealiases). R resolved where the function type is written,
    an internal (non-alias) type with a COMPLETE closure, never a type
    parameter. Returns ("decided", outcome, possible) -- R's applicable
    member: exact `kotlin_receiver_lambda_member_call`, AMBIGUOUS when
    overloads compete or the static receiver type may hold an overriding
    subtype (interface / internal override) -- or ("transparent", None, [])
    when R provably lacks `name` (no member function or property in the
    closure, no internal extension of that name); None when nothing is
    provable (the receiver-lambda barrier stands)."""
    scope = idx.scope
    recv = fnp.receiver
    head = recv.split("<", 1)[0].split(".", 1)[0].strip().rstrip("?")
    if scope is None or not recv or head in fnp.type_params:
        return None
    res = scope.resolve(fnp.file_id, recv.rstrip("?").strip(), context=fnp.context)
    lib_fq = str(res.fq) if (res.external or res.builtin) and res.fq else None
    if lib_fq is None and not res.internal and recv.rstrip("?").strip() in _DEFAULT_IMPORTED_LIBRARY_RECEIVERS:
        # Open defect K10: `block: StringBuilder.() -> Unit` written without an import. The name is the
        # kotlin.text typealias every file sees by default; nothing of the repository answers to it (an
        # internal type of that name would have resolved above).
        lib_fq = _DEFAULT_IMPORTED_LIBRARY_RECEIVERS[recv.rstrip("?").strip()]
    if lib_fq:
        # CR02-K2 (b): a library receiver type (curated catalogue)
        got = _library_receiver_decision(idx, recv_fq=lib_fq, file_id=file_id, pkg=pkg, name=name)
        if got is None:
            return None
        return (got[0], got[1], [])
    if not res.internal or res.kind == TYPEALIAS_KIND:
        return None
    recv_fq = str(res.fq)
    closure, complete = scope.closure(recv_fq)
    if not complete:
        return None
    cands, _inherited = _member_candidates(idx, recv_fq, name)
    hit, ambiguous = _resolve_candidates(cands, argument_count)
    if hit is None and not ambiguous:
        if cands or any(name in idx.member_property_names.get(fq, ()) for fq in closure):
            return None
        if _internal_extension_named(idx, file_id=file_id, pkg=pkg, name=name):
            return None
        return "transparent", None, []
    possible = sorted({make_symbol_id(c.file_id, name=c.symbol_name) for c in cands if arity_compatible(c, argument_count)})
    if _is_virtual_dispatch(idx, recv_fq, name):
        return "decided", (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_receiver_lambda_virtual_dispatch", None, None), possible
    if ambiguous:
        return "decided", (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_receiver_lambda_member_ambiguous", None, None), possible
    return "decided", (
        CallStatus.RESOLVED_INTERNAL.value, 0.8, "kotlin_receiver_lambda_member_call",
        hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
    ), []


def _enum_entry_lookup(
    idx: _Index, *, entry_fq: str, name: str, argument_count: Optional[int],
) -> Tuple[str, Optional[_Outcome], List[str]]:
    """PVIZ-239 (PASS-92): `name(...)` in the body of enum entry `entry_fq`
    (parser barrier `enum_entry:<fq>`), whose implicit receiver is the
    entry -- a final subclass of its enum class E. Verdicts as in
    _local_classifier_lookup: "own" -- the entry body declares a member
    function `name` (`kotlin_enum_entry_own_member_call`; AMBIGUOUS when an
    inherited overload of another signature competes) or property;
    "decided" -- inherited from E's COMPLETE closure (the runtime type is
    exactly the entry: `kotlin_enum_entry_inherited_member_call`);
    "transparent" -- neither declares it; "blocked" -- E is not one known
    enum declaration or its closure is incomplete."""
    scope = idx.scope
    enum_fq = entry_fq.rpartition(".")[0]
    if scope is None or scope.fq_kind.get(enum_fq) not in _ENUM_KINDS or len(scope.fq_files.get(enum_fq, ())) != 1:
        return "blocked", None, []
    own = [c for c in idx.class_methods.get(entry_fq, {}).get(name) or () if arity_compatible(c, argument_count)]
    inherited, _ = _member_candidates(idx, enum_fq, name)
    inherited = [c for c in inherited if arity_compatible(c, argument_count)]
    _closure, complete = scope.closure(enum_fq)
    amb = (CallStatus.AMBIGUOUS.value, 0.3)
    if own:
        own_sigs = {c.signature for c in own}
        rivals = [c for c in inherited if c.signature not in own_sigs]
        possible = sorted({make_symbol_id(c.file_id, name=c.symbol_name) for c in own + rivals})
        if len(own) > 1 or rivals:
            return "own", amb + ("kotlin_enum_entry_member_ambiguous", None, None), possible
        if not complete and argument_count != 0:
            return "own", amb + ("kotlin_own_member_incomplete_supertypes", None, None), possible
        return "own", (
            CallStatus.RESOLVED_INTERNAL.value, 0.8, "kotlin_enum_entry_own_member_call",
            own[0].file_id, make_symbol_id(own[0].file_id, name=own[0].symbol_name),
        ), []
    if name in idx.member_property_names.get(entry_fq, ()) or name in idx.class_methods.get(entry_fq, {}):
        return "own", (CallStatus.UNRESOLVED.value, 0.15, "kotlin_local_classifier_own_member_call", None, None), []
    if not complete:
        return "blocked", None, sorted({make_symbol_id(c.file_id, name=c.symbol_name) for c in inherited})
    if inherited:
        possible = sorted({make_symbol_id(c.file_id, name=c.symbol_name) for c in inherited})
        if len(inherited) > 1:
            return "decided", amb + ("kotlin_enum_entry_member_ambiguous", None, None), possible
        hit = inherited[0]
        return "decided", (
            CallStatus.RESOLVED_INTERNAL.value, 0.8, "kotlin_enum_entry_inherited_member_call",
            hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
        ), []
    if _member_candidates(idx, enum_fq, name)[0] or any(
        name in idx.member_property_names.get(fq, ()) for fq in _closure
    ):
        return "blocked", None, []  # arity-inapplicable member / inherited property: not modeled
    return "transparent", None, []


def _static_scope_outcome(
    idx: _Index, *, cls_fq: str, file_id: str, pkg: str, name: str, argument_count: Optional[int],
) -> Optional[Tuple[_Outcome, List[str]]]:
    """PVIZ-239 (PASS-92): unqualified `name(...)` where no instance
    receiver exists but class `cls_fq`'s static scope applies (primary-
    constructor default values, enum entry arguments, an enum entry body
    that lacks `name`): the companion objects of the class and its
    supertypes (an `object` class: its own members), then of each
    lexically enclosing class, ahead of every top-level function. One
    declaring holder -> its exact member (`kotlin_static_scope_companion_
    member_call`); several, or overloads -> AMBIGUOUS; an incomplete closure
    with a same-named top-level candidate -> AMBIGUOUS (an external parent's
    companion may supply it). None: nothing in the static scope (the
    top-level / import flow decides)."""
    scope = idx.scope
    level: Optional[str] = cls_fq
    for _ in range(_MAX_ALIAS_DEPTH * 2):
        if scope is None or not level or level not in scope.fq_kind:
            return None
        closure, complete = scope.closure(level)
        holders = [level] if scope.fq_kind.get(level) in ("object", "companion_object") else []
        holders += [c for c in (idx.companion_of.get(t) for t in sorted(closure)) if c and c not in holders]
        hits = [(h, _member_candidates(idx, h, name)[0]) for h in holders]
        hits = [(h, c) for h, c in hits if c]
        if hits:
            possible = sorted({
                make_symbol_id(c.file_id, name=c.symbol_name) for _h, cs in hits for c in cs
                if arity_compatible(c, argument_count)
            })
            if len(hits) > 1:
                return (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_static_scope_member_ambiguous", None, None), possible
            hit, ambiguous = _resolve_candidates(hits[0][1], argument_count)
            if hit is None:
                return (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_static_scope_member_ambiguous", None, None), possible
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.8, "kotlin_static_scope_companion_member_call",
                hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
            ), []
        if not complete:
            top = _possible_top_level_symbols(idx, file_id=file_id, pkg=pkg, name=name, argument_count=argument_count)
            if top:
                return (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_static_scope_incomplete_supertypes", None, None), top
            return None
        level = scope.lexical_outer(level)
    return None


class _ScopeWalk:
    """Result of `_implicit_scope_walk`: `outcome` set = decided by a local
    classifier (`receiver` = its id); else `barrier` = innermost
    non-transparent construct (None = every construct is transparent)."""

    __slots__ = ("outcome", "receiver", "barrier", "possible", "unproven", "this_lacks", "static_scope")

    def __init__(self) -> None:
        self.outcome: Optional[Tuple[str, float, str, Optional[str], Optional[str]]] = None
        self.receiver: Optional[str] = None
        self.barrier: Optional[str] = None
        self.possible: List[str] = []
        # PVIZ-211 (PASS-74): the barrier's receiver is not proven to lack
        # `name` (external/unresolved extension receiver, incomplete local
        # closure) -- it must not fall back to a same-named top-level
        # function.
        self.unproven = False
        # `this.name()`: the innermost classifier provably lacks `name`
        # (no enclosing-class member can be `this.name`).
        self.this_lacks = False
        # PVIZ-239 (PASS-92): an enum entry body provably lacking `name`
        # was crossed -- its enum class's static scope (companions) is next.
        self.static_scope: Optional[str] = None


def _implicit_scope_walk(
    idx: _Index, *, file_id: str, pkg: str, rec: Any, name: str,
    caller_class_fq: Optional[str], argument_count: Optional[int], for_this: bool = False,
) -> _ScopeWalk:
    """PVIZ-101 (PASS-50) barrier walk extended by PVIZ-168/170 (PASS-67):
    the parser-reported constructs between the call and its class,
    innermost first. Lambdas and extension receivers are classified as in
    PASS-50; an object literal / local class is looked up on its own
    evidence (_local_classifier_lookup). `for_this`: the innermost receiver
    construct decides `this.name()` (a provable miss is a rebound `this`)."""
    walk = _ScopeWalk()
    barriers = [str(raw or "") for raw in getattr(rec, "implicit_receiver_barriers", None) or ()]
    for pos, text in enumerate(barriers):
        local_kind = None
        if text.startswith("anonymous_object:"):
            local_kind = _BARRIER_ANONYMOUS
        elif text.startswith("local_class:"):
            local_kind = _BARRIER_LOCAL_CLASS
        if local_kind is not None:
            lc = idx.local_classifiers.get((file_id, text.partition(":")[2]))
            if lc is None:
                walk.barrier = local_kind
                return walk
            verdict, outcome, possible = _local_classifier_lookup(
                idx, file_id=file_id, lc=lc, kind=local_kind, name=name, argument_count=argument_count,
            )
            if verdict in ("own", "decided"):
                walk.outcome, walk.receiver, walk.possible = outcome, str(lc.id), possible
                return walk
            if verdict == "blocked" or for_this:
                walk.barrier, walk.possible = local_kind, possible
                walk.unproven = verdict == "blocked"
                walk.this_lacks = verdict == "transparent"
                return walk
            if getattr(lc, "in_class_body", False) and not getattr(lc, "is_inner", False):
                walk.barrier = local_kind  # nested classifier: outer receivers not modeled
                return walk
            continue
        if text == "anonymous_object":  # pre-PASS-67 payload
            walk.barrier = _BARRIER_ANONYMOUS
            return walk
        if text.startswith("lambda:"):
            host = _HostContext(
                file_id, pkg, rec, caller_class_fq, barriers[pos + 1:], _barrier_line(rec, pos),
                _barrier_slot(rec, pos),
            )
            host_text = text[len("lambda:"):]
            verdict = _lambda_barrier(idx, host_text, host=host)
            if verdict is not None and host.receiver_param is None:
                k2 = _k2_lambda_receiver(idx, host_text=host_text, host=host, file_id=file_id, pkg=pkg, name=name,
                                         argument_count=argument_count)
                if k2 is not None and k2[0] == "decided":
                    walk.outcome, walk.receiver, walk.possible = k2[1], k2[3], k2[2]
                    return walk
                if k2 is not None and not for_this:
                    continue  # CR02-K2: the lambda receiver provably lacks `name`
            if verdict == _BARRIER_RECEIVER_LAMBDA and host.receiver_param is not None:
                # PVIZ-239 (PASS-92): the receiver type's own members.
                looked = _receiver_lambda_lookup(
                    idx, fnp=host.receiver_param, file_id=file_id, pkg=pkg, name=name,
                    argument_count=argument_count,
                )
                if looked is not None and looked[0] == "decided":
                    walk.outcome, walk.receiver, walk.possible = looked[1], host.receiver_param.receiver, looked[2]
                    return walk
                if looked is not None and not for_this:
                    continue  # transparent: R provably lacks `name`
            if verdict is not None:
                walk.barrier = verdict
                return walk
            continue
        if text.startswith("enum_entry:"):
            # PVIZ-239 (PASS-92): the enum entry body's own receiver.
            entry_fq = text[len("enum_entry:"):]
            verdict_e, outcome_e, possible_e = _enum_entry_lookup(
                idx, entry_fq=entry_fq, name=name, argument_count=argument_count,
            )
            if verdict_e in ("own", "decided"):
                walk.outcome, walk.receiver, walk.possible = outcome_e, entry_fq, possible_e
                return walk
            if verdict_e == "blocked" or for_this:
                walk.barrier, walk.possible = _BARRIER_LOCAL_CLASS, possible_e
                walk.unproven = verdict_e == "blocked"
                walk.this_lacks = verdict_e == "transparent"
                return walk
            walk.static_scope = entry_fq.rpartition(".")[0]
            continue
        if text.startswith("extension_function:"):
            receiver_text = text[len("extension_function:"):]
            if for_this or not _extension_receiver_transparent(
                idx, file_id=file_id, pkg=pkg, receiver_text=receiver_text,
                name=name, caller_class_fq=caller_class_fq,
            ):
                if not for_this:
                    # PVIZ-211 (PASS-74): the implicit extension receiver's
                    # own / inherited members.
                    member = _extension_receiver_member(
                        idx, file_id=file_id, receiver_text=receiver_text, name=name,
                        caller_class_fq=caller_class_fq, argument_count=argument_count,
                    )
                    if member is not None:
                        walk.outcome, walk.receiver = member
                        if walk.outcome[0] != CallStatus.RESOLVED_INTERNAL.value:
                            walk.possible = _extension_receiver_possible(
                                idx, file_id=file_id, receiver_text=receiver_text, name=name,
                                caller_class_fq=caller_class_fq, argument_count=argument_count,
                            )
                        return walk
                    sibling = _extension_receiver_sibling(
                        idx, file_id=file_id, pkg=pkg, receiver_text=receiver_text, name=name,
                        caller_class_fq=caller_class_fq, argument_count=argument_count,
                    )
                    if sibling is not None:
                        walk.outcome, walk.receiver = sibling
                        return walk
                walk.barrier = _BARRIER_EXTENSION
                walk.unproven = True
                walk.possible = _extension_receiver_possible(
                    idx, file_id=file_id, receiver_text=receiver_text, name=name,
                    caller_class_fq=caller_class_fq, argument_count=argument_count,
                )
                return walk
            continue
        walk.barrier = _BARRIER_UNKNOWN_LAMBDA  # unknown construct: never transparent
        return walk
    return walk


def _k2_lambda_receiver(
    idx: "_Index", *, host_text: str, host: "_HostContext", file_id: str, pkg: str, name: str,
    argument_count: Optional[int],
) -> Optional[Tuple[str, Optional[_Outcome], List[str], Optional[str]]]:
    """CR02-K2 (a) (c) (d) for a lambda barrier the existing rules could not decide. Returns (verdict, outcome,
    possible, receiver) or None (barrier stands)."""
    qualified = host_text.startswith(".")
    hname = host_text[1:] if qualified else host_text
    if not hname or hname in idx.internal_callable_names:
        return None
    if not qualified and hname == "apply":
        return "transparent", None, [], None                      # (d)
    lib = _library_host_receiver(idx, file_id, host_text)          # (a)
    if lib is not None:
        got = _library_receiver_decision(idx, recv_fq=lib, file_id=file_id, pkg=pkg, name=name)
        return None if got is None else (got[0], got[1], [], lib)
    if qualified and hname in _TYPED_RECEIVER_QUALIFIED_HOSTS and host.line is not None:   # (c)
        caller_fq = str(getattr(host.rec, "caller_function_fq", None) or "")
        typed = idx.qualified_host_receivers.get((file_id, caller_fq, int(host.line), hname), [])
        types = {t for t, src in typed if t and src}
        if len(typed) != 1 or len(types) != 1:
            return None                                           # several hosts on the line / no proof
        fnp = _FnParam(next(iter(types)), file_id, host.caller_class_fq, frozenset())
        looked = _receiver_lambda_lookup(idx, fnp=fnp, file_id=file_id, pkg=pkg, name=name, argument_count=argument_count)
        if looked is None:
            return None
        return looked[0], looked[1], looked[2], fnp.receiver
    return None


def _extension_receiver_member(
    idx: _Index, *, file_id: str, receiver_text: str, name: str,
    caller_class_fq: Optional[str], argument_count: Optional[int],
) -> Optional[Tuple[Tuple[str, float, str, Optional[str], Optional[str]], str]]:
    """PVIZ-211 (PASS-74): unqualified `name(...)` inside `fun T.ext()`
    whose receiver T is an internal type with a COMPLETE closure declaring
    an applicable member `name`: members beat every top-level function, so
    the exact most-derived declaration (`kotlin_extension_receiver_member_call`)
    -- AMBIGUOUS when overloads compete or T's static type may hold a
    subtype that redeclares it (interface, internal overriding subtype).
    None otherwise (the caller keeps the barrier). Returns (outcome,
    receiver fq)."""
    scope = idx.scope
    if scope is None:
        return None
    res = scope.resolve(file_id, receiver_text, context=caller_class_fq)
    if not res.internal or res.kind == TYPEALIAS_KIND:
        return None
    recv_fq = str(res.fq)
    _closure, complete = scope.closure(recv_fq)
    if not complete:
        return None
    cands, _inherited = _member_candidates(idx, recv_fq, name)
    hit, ambiguous = _resolve_candidates(cands, argument_count)
    if hit is None and not ambiguous:
        return None
    if _is_virtual_dispatch(idx, recv_fq, name):
        return (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_extension_receiver_virtual_dispatch", None, None), recv_fq
    if ambiguous:
        return (CallStatus.AMBIGUOUS.value, 0.3, "kotlin_extension_receiver_member_ambiguous", None, None), recv_fq
    return (
        CallStatus.RESOLVED_INTERNAL.value, 0.8, "kotlin_extension_receiver_member_call",
        hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
    ), recv_fq


def _extension_receiver_sibling(
    idx: _Index, *, file_id: str, pkg: str, receiver_text: str, name: str,
    caller_class_fq: Optional[str], argument_count: Optional[int],
) -> Optional[Tuple[Tuple[str, float, str, Optional[str], Optional[str]], str]]:
    """Open defect K12: unqualified `name(...)` inside `fun T.ext()` where T (internal, complete closure) has
    no member `name` and exactly one extension of that name visible in the file is declared for T itself:
    the implicit receiver is the extension's receiver, so that extension is the callee
    (`kotlin_extension_receiver_sibling_extension_call`). Nothing is claimed when another applicable
    extension (a supertype receiver, a generic one, a member extension) or an internal top-level function of
    that name is visible."""
    scope = idx.scope
    if scope is None:
        return None
    res = scope.resolve(file_id, receiver_text, context=caller_class_fq)
    if not res.internal or res.kind == TYPEALIAS_KIND:
        return None
    recv_fq = str(res.fq)
    closure, complete = scope.closure(recv_fq)
    if not complete:
        return None
    cands, _inherited = _member_candidates(idx, recv_fq, name)
    if cands or any(name in idx.member_property_names.get(fq, ()) for fq in closure):
        return None
    if name in idx.all_member_extension_names or _internal_top_level_visible(idx, file_id=file_id, pkg=pkg, name=name):
        return None
    visible: List[_Callable] = list(idx.extensions_by_pkg_name.get((pkg, name), ()))
    for path in idx.file_import_multi.get(file_id, {}).get(name, ()):
        mod_part, _, sym = path.rpartition(".")
        if mod_part not in idx.internal_packages:
            return None
        visible.extend(idx.extensions_by_pkg_name.get((mod_part, sym), ()))
    for w in idx.file_wildcards.get(file_id, ()):
        if w in idx.internal_packages:
            visible.extend(idx.extensions_by_pkg_name.get((w, name), ()))
        elif _untrusted_external_wildcard(idx, w):
            return None
    exact: List[_Callable] = []
    for cand in {id(c): c for c in visible}.values():
        if not arity_compatible(cand, argument_count):
            continue
        kind = _classify_candidate(idx, res, cand)
        if kind == _EXACT:
            exact.append(cand)
        elif kind != _INAPPLICABLE:
            return None
    if len(exact) != 1:
        return None
    hit = exact[0]
    return (
        CallStatus.RESOLVED_INTERNAL.value, 0.75, "kotlin_extension_receiver_sibling_extension_call",
        hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
    ), recv_fq


def _extension_receiver_possible(
    idx: _Index, *, file_id: str, receiver_text: str, name: str,
    caller_class_fq: Optional[str], argument_count: Optional[int],
) -> List[str]:
    """Arity-applicable members `name` of an internal extension receiver
    type's (possibly incomplete) closure -- evidence that the receiver may
    supply the call."""
    scope = idx.scope
    if scope is None:
        return []
    res = scope.resolve(file_id, receiver_text, context=caller_class_fq)
    if not res.internal or res.kind == TYPEALIAS_KIND:
        return []
    return _possible_class_scope_symbols(idx, str(res.fq), name, argument_count)


def _class_scope_declares(idx: _Index, owner_fq: str, name: str) -> bool:
    """True when `name` is a member of `owner_fq`, of any type in its
    (possibly incomplete) internal supertype closure, or -- for an inner
    class -- of an outer instance receiver."""
    scope = idx.scope
    level: Optional[str] = owner_fq
    while level:
        if name in idx.class_methods.get(level, {}):
            return True
        if scope is not None:
            closure, _complete = scope.closure(level)
            if any(name in idx.class_methods.get(fq, {}) for fq in closure):
                return True
        if level not in idx.inner_classes or scope is None:
            return False
        level = scope.lexical_outer(level)
    return False


def _resolve_outer_receiver_member(
    idx: _Index, *, owner_fq: str, name: str, argument_count: Optional[int],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str]]]:
    """PVIZ-099: unqualified `name(...)` in a member of `inner class
    owner_fq` that its own member scope did not answer. Kotlin's implicit
    receivers are the inner instance, then each outer instance while the
    chain stays `inner`; members (own or inherited through a COMPLETE
    internal closure, most-derived, arity-narrowed) of the first receiver
    that has an applicable one win over top-level functions.

    Returns None (keep the top-level lookup) when no receiver of the chain
    declares an applicable member. Any receiver with an incomplete closure
    (an external/unresolved parent could declare `name`) or an outer
    classifier that is not a known declaration makes the call UNRESOLVED --
    the chain is never guessed."""
    scope = idx.scope
    if scope is None or not name or owner_fq not in idx.inner_classes:
        return None
    level = owner_fq
    while True:
        _closure, complete = scope.closure(level)
        if not complete:
            return CallStatus.UNRESOLVED.value, 0.15, "kotlin_inner_class_incomplete_receiver_chain", None, None
        cands, _inherited = _member_candidates(idx, level, name)
        hit, ambiguous = _resolve_candidates(cands, argument_count)
        if hit is not None or ambiguous:
            if level == owner_fq:
                # The inner instance itself has an applicable (inherited)
                # member the implicit-receiver lookup did not take (caller
                # is not a direct member): never skip past it.
                return CallStatus.UNRESOLVED.value, 0.15, "kotlin_inner_class_member_unresolved", None, None
            if _is_virtual_dispatch(idx, level, name):
                return CallStatus.AMBIGUOUS.value, 0.3, "kotlin_outer_receiver_virtual_dispatch", None, None
            if ambiguous:
                return CallStatus.AMBIGUOUS.value, 0.3, "kotlin_outer_receiver_member_ambiguous", None, None
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.8, "kotlin_outer_receiver_member_call",
                hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
            )
        if level not in idx.inner_classes:
            return None  # a nested (non-inner) class has no outer instance
        outer = scope.lexical_outer(level)
        if outer is None or scope.fq_kind.get(outer) not in _IMPLICIT_RECEIVER_OWNER_KINDS:
            return CallStatus.UNRESOLVED.value, 0.15, "kotlin_inner_class_unknown_outer_receiver", None, None
        level = outer


def _possible_class_scope_symbols(
    idx: _Index, owner_fq: str, name: str, argument_count: Optional[int],
) -> List[str]:
    """Symbol ids of every arity-applicable member `name` declared by
    `owner_fq`, an internal type of its (possibly incomplete) closure, or --
    for an inner class -- an outer receiver of the chain."""
    scope = idx.scope
    out: set = set()
    level: Optional[str] = owner_fq
    while level:
        owners = {level}
        if scope is not None:
            owners |= set(scope.closure(level)[0])
        for owner in owners:
            for cand in idx.class_methods.get(owner, {}).get(name) or ():
                if arity_compatible(cand, argument_count):
                    out.add(make_symbol_id(cand.file_id, name=cand.symbol_name))
        if scope is None or level not in idx.inner_classes:
            break
        level = scope.lexical_outer(level)
    return sorted(out)


def _possible_top_level_symbols(
    idx: _Index, *, file_id: str, pkg: str, name: str, argument_count: Optional[int],
) -> List[str]:
    """Symbol ids of the arity-applicable same-package and explicitly
    imported internal top-level functions `name`."""
    cands = list(idx.package_free_funcs.get(pkg, {}).get(name) or ()) if pkg else []
    for path in idx.file_import_multi.get(file_id, {}).get(name, ()):
        mod_part, _, sym = path.rpartition(".")
        cands.extend(idx.package_free_funcs.get(mod_part, {}).get(sym) or ())
    return sorted({
        make_symbol_id(c.file_id, name=c.symbol_name) for c in cands if arity_compatible(c, argument_count)
    })


def _external_parent_may_participate(idx: _Index, owner_fq: str) -> bool:
    """PVIZ-147: True when some transitive parent of `owner_fq` is not an
    internal (non-typealias) declaration or kotlin.Any -- an external,
    builtin, typealias or unresolved parent that may declare further
    overloads. Internal-only cycles are not external participation."""
    memo = idx._external_ancestry.get(owner_fq)
    if memo is not None:
        return memo
    scope = idx.scope
    out = False
    if scope is not None:
        seen: set = set()
        stack = [owner_fq]
        while stack and not out:
            fq = stack.pop()
            if fq in seen:
                continue
            seen.add(fq)
            for res in scope.supertypes_of(fq):
                if res.internal and res.kind != TYPEALIAS_KIND:
                    stack.append(str(res.fq))
                elif not (res.builtin and res.fq == "kotlin.Any"):
                    out = True
                    break
    idx._external_ancestry[owner_fq] = out
    return out


def _own_member_external_overload_risk(
    idx: _Index, *, owner_fq: str, argument_count: Optional[int],
) -> bool:
    """PVIZ-147: an own-member answer is not final when an external parent
    may participate and the call passes arguments (or their count is
    unknown): that parent could declare a more specific overload. A
    zero-argument call cannot be out-ranked -- a same-signature parent
    member is overridden by the own declaration."""
    if argument_count == 0:
        return False
    return _external_parent_may_participate(idx, owner_fq)


def _external_package_qualifier(
    idx: _Index, *, file_id: str, pkg: str, rec: Any, text: str, name: str,
    caller_class_fq: Optional[str],
) -> Optional[str]:
    """PVIZ-145: `ext.lib.Thing.make()` / `kotlin.io.println()` -- the
    `external_qualified` label alone only says the text is a lowercase
    dotted name that is not internal. It is accepted as an external
    package path only with:
      - package evidence: no prefix of it is an internal package and it is
        not a prefix of one;
      - value evidence: its head names no value that could be visible -- no
        lexical binding (parser), no explicit import, no top-level property
        of the same package or of an internal wildcard-imported package, no
        external wildcard import (could supply a property), no member
        property of the caller's lexical classes or extension receiver
        (each through a COMPLETE closure), and no implicit-receiver barrier
        (anonymous object / receiver or unknown lambda);
      - no internal extension named like the callee."""
    scope = idx.scope
    if scope is None or not text or not name:
        return None
    if getattr(rec, "receiver_is_value_binding", False) or getattr(
        rec, "receiver_shadowed_by_local_classifier", False,
    ):
        return None
    res = scope.resolve(file_id, text, context=caller_class_fq)
    if res.how != HOW_EXTERNAL_QUALIFIED or not res.fq:
        return None
    segs = text.split(".")
    for i in range(1, len(segs) + 1):
        prefix = ".".join(segs[:i])
        if prefix in idx.internal_packages:
            return None
    if any(p.startswith(text + ".") for p in idx.internal_packages):
        return None
    head = segs[0]
    if head in idx.file_imports.get(file_id, {}) or head in idx.file_import_multi.get(file_id, {}):
        return None
    if head in idx.top_level_property_names.get(pkg, ()):
        return None
    for w in idx.file_wildcards.get(file_id, ()):
        if w not in idx.internal_packages or head in idx.top_level_property_names.get(w, ()):
            return None
    level = caller_class_fq if caller_class_fq in scope.fq_kind else None
    if caller_class_fq and level is None:
        return None  # caller class is not a known declaration (local class)
    while level is not None:
        closure, complete = scope.closure(level)
        if not complete or any(head in idx.member_property_names.get(fq, ()) for fq in closure):
            return None
        level = scope.lexical_outer(level)
    recv_text = str(getattr(rec, "caller_receiver_type", None) or "").strip()
    if recv_text:
        recv = scope.resolve(file_id, recv_text, context=caller_class_fq)
        if not recv.internal or recv.kind == TYPEALIAS_KIND:
            return None
        closure, complete = scope.closure(str(recv.fq))
        if not complete or any(head in idx.member_property_names.get(fq, ()) for fq in closure):
            return None
    if _implicit_receiver_barrier(
        idx, file_id=file_id, pkg=pkg, rec=rec, name=head, caller_class_fq=caller_class_fq, for_this=True,
    ) is not None:
        return None
    if _internal_extension_named(idx, file_id=file_id, pkg=pkg, name=name):
        return None
    return str(res.fq)


# ---------------------------------------------------------------------------
# CR01-C: a call `name()` inside a function, lambda or for loop that binds a
# PARAMETER `name` (parser flag shadowed_by_parameter). Kotlin resolves the
# innermost scope level first, so an INVOCABLE parameter (function type, or
# a type with `operator fun invoke`) wins over every member / top-level /
# imported function `name`; a non-invocable one does not take part. The
# flag carries no type, so:
#   - a direct parameter of the caller whose type is a proven function type
#     (written, or an internal typealias chain): the call invokes the
#     parameter -> UNRESOLVED `kotlin_local_callable_value_call`, no edge;
#   - a direct parameter whose type is proven NOT a function type and whose
#     simple type name declares no internal `invoke` (member, or extension
#     on that receiver): not invocable -> the flag is ignored;
#   - any other binding (lambda / outer function / loop parameter, unknown
#     type): a would-be edge becomes AMBIGUOUS
#     `kotlin_call_possibly_shadowed_by_local_value` that keeps the target as
#     a possible callee. Never a different edge.
# The parser's shadowed_by_local_value flag is NOT used: it is also set when
# the call is the local's own initializer (`val x = x()`, where the local is
# not yet in scope), which is the common case (deferred extractor fix: count
# only declarations that END before the call).
# ---------------------------------------------------------------------------

# CR01-J: Kotlin top-level functions every file sees through the default
# imports (kotlin.*, kotlin.collections.*, kotlin.text.*, kotlin.io.*,
# kotlin.ranges.*, kotlin.sequences.*, kotlin.comparisons.*), and the
# kotlin.test assertions (only with a `kotlin.test.*` wildcard import). An
# unqualified call to such a name that no internal callable, property or
# parameter / local binding supplies cannot reach repository code: EXTERNAL.
_KOTLIN_DEFAULT_TOP_LEVEL = frozenset({
    "listOf", "listOfNotNull", "mutableListOf", "arrayListOf", "emptyList", "setOf", "mutableSetOf",
    "hashSetOf", "linkedSetOf", "emptySet", "mapOf", "mutableMapOf", "hashMapOf", "linkedMapOf", "emptyMap",
    "arrayOf", "arrayOfNulls", "emptyArray", "intArrayOf", "longArrayOf", "byteArrayOf", "charArrayOf",
    "doubleArrayOf", "floatArrayOf", "booleanArrayOf", "shortArrayOf", "sequenceOf", "emptySequence",
    "generateSequence", "sequence", "buildList", "buildSet", "buildMap", "buildString", "lazy", "lazyOf",
    "require", "requireNotNull", "check", "checkNotNull", "error", "TODO", "repeat", "run", "with", "apply",
    "also", "let", "takeIf", "takeUnless", "println", "print", "readLine", "readln", "maxOf", "minOf",
    "compareBy", "compareValues", "compareValuesBy", "naturalOrder", "reverseOrder", "runCatching",
    "synchronized", "suspend", "Pair", "Triple", "assert",
})
_KOTLIN_TEST_ASSERTS = frozenset({
    "assertEquals", "assertNotEquals", "assertTrue", "assertFalse", "assertNull", "assertNotNull",
    "assertFails", "assertFailsWith", "assertIs", "assertIsNot", "assertContains", "assertContentEquals",
    "assertSame", "assertNotSame", "fail", "expect",
})
_KOTLIN_SHADOW_FLAGS = ("shadowed_by_local_function", "shadowed_by_parameter", "shadowed_by_local_value",
                        "shadowed_by_property", "shadowed_by_consumer_declaration")


_SHADOW_CALLABLE, _SHADOW_NONE, _SHADOW_UNKNOWN = "callable", "none", "unknown"
# accuracy overhaul (DYNAMIC): the invoked callable is a function-typed PARAMETER of the caller (not a local value)
_SHADOW_CALLABLE_PARAMETER = "callable_parameter"


def _callables_by_symbol(idx: "_Index") -> Dict[Tuple[str, str], "_Callable"]:
    out: Dict[Tuple[str, str], _Callable] = {}
    for bucket in list(idx.class_methods.values()) + list(idx.package_free_funcs.values()):
        for lst in bucket.values():
            for c in lst:
                out[(c.file_id, c.symbol_name)] = c
    for lst in idx.extensions_by_pkg_name.values():
        for c in lst:
            out[(c.file_id, c.symbol_name)] = c
    return out


def _simple_type_name(text: str) -> str:
    t = str(text or "").strip().rstrip("?").strip()
    t = t.split("<", 1)[0].strip()
    return t.rsplit(".", 1)[-1]


def _invoke_owner_names(idx: "_Index") -> FrozenSet[str]:
    """Simple names of internal types that declare `invoke` (member) or are
    the receiver of an internal top-level `invoke` extension."""
    out = {owner.rsplit(".", 1)[-1] for owner, bucket in idx.class_methods.items() if "invoke" in bucket}
    for (_pkg, simple), lst in idx.extensions_by_pkg_name.items():
        if simple == "invoke":
            out.update(_simple_type_name(c.receiver_type or "") for c in lst)
    return frozenset(n for n in out if n)


_FUNCTION_INTERFACE_NAMES = re.compile(r"^(K?Suspend)?K?Function\d*$")


def _local_value_type_shadow(
    idx: "_Index", file_id: str, caller_class_fq: Optional[str], type_text: Optional[str],
    invoke_owners: FrozenSet[str],
) -> str:
    """CR02-K3: a visible local value `name` (parser flag shadowed_by_local_value, counted only when its
    declaration ENDS before the call). Invocable -> CALLABLE (it wins over every member / top-level function);
    provably not invocable -> NONE (the flag is ignored); else UNKNOWN."""
    t = str(type_text or "").strip()
    if t in ("<lambda>", "<callable_reference>"):
        return _SHADOW_CALLABLE
    if t == "<literal>":
        return _SHADOW_NONE
    if not t or t.startswith("<"):
        return _SHADOW_UNKNOWN
    if _function_type_receiver(t) is not None:
        return _SHADOW_CALLABLE
    simple = _simple_type_name(t)
    if not simple:
        return _SHADOW_UNKNOWN
    if _FUNCTION_INTERFACE_NAMES.match(simple) or simple in invoke_owners:
        return _SHADOW_CALLABLE  # FunctionN / an internal type with an `invoke` operator
    scope = idx.scope
    if scope is None:
        return _SHADOW_UNKNOWN
    res = scope.resolve(file_id, t.rstrip("?").strip(), context=caller_class_fq)
    if res.internal:
        e = _expand_alias(idx, file_id, t, caller_class_fq)
        if isinstance(e, _FnParam):
            return _SHADOW_CALLABLE
        return _SHADOW_NONE if e == _FN_NOT else _SHADOW_UNKNOWN
    if res.builtin or (res.external and str(res.fq or "").startswith(("kotlin.", "java."))):
        return _SHADOW_NONE
    return _SHADOW_UNKNOWN


def _local_value_shadow(
    idx: "_Index", caller: Optional["_Callable"], name: str, rec: Any, invoke_owners: FrozenSet[str],
    file_id: str = "", caller_class_fq: Optional[str] = None, local_types: Optional[Mapping[Any, str]] = None,
) -> Optional[str]:
    local_type = (local_types or {}).get((
        getattr(rec, "caller_function_fq", None), getattr(rec, "line", None), getattr(rec, "column", None),
        str(getattr(rec, "name", "") or ""),
    )) if getattr(rec, "shadowed_by_local_value", False) else None
    if local_type is not None:
        # CR02-K3: the innermost binding is the local value (a block inside the function body). Only a PROVEN
        # invocable local takes the call; a non-invocable or unknown-type local leaves the e1aed36 behaviour
        # (an unknown-type downgrade measured 2/2 valid edges lost on ktor, see KOTLIN_SHADOWING.md).
        local = _local_value_type_shadow(
            idx, file_id, caller_class_fq, local_type, invoke_owners,
        )
        if local == _SHADOW_CALLABLE:
            return _SHADOW_CALLABLE
    if not getattr(rec, "shadowed_by_parameter", False):
        return None
    if caller is not None and name in caller.value_parameter_names:
        entries = _positional_function_params(idx, caller)
        if entries is not None:
            pi = caller.value_parameter_names.index(name)
            e = entries[pi]
            if isinstance(e, _FnParam):
                return _SHADOW_CALLABLE_PARAMETER
            if e == _FN_NOT and _simple_type_name(caller.value_parameter_types[pi]) not in invoke_owners:
                return _SHADOW_NONE
    return _SHADOW_UNKNOWN


def _super_member_outcome(
    idx: "_Index", caller_class_fq: str, name: str, argument_count: Optional[int],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str]]]:
    """`super.name(..)`: the member the caller's supertypes supply, when every direct supertype is a class or
    interface of the repository and exactly one of them has an applicable `name` (its own, or inherited through
    its complete closure: `_member_candidates`). A super call is not virtual, so that declaration is the
    callee. None (the call stays AMBIGUOUS, as every super call was) with an external or unknown supertype,
    with no supplier, or with several."""
    scope = idx.scope
    if scope is None or not caller_class_fq or not name:
        return None
    supers = list(scope.supertypes_of(caller_class_fq))
    if not supers or not all(r.internal and r.kind != TYPEALIAS_KIND for r in supers):
        return None
    hits = []
    for r in supers:
        hit = _resolve_owner_member(
            idx, owner_fq=str(r.fq), name=name, argument_count=argument_count,
            reason_ok="kotlin_super_member_call", reason_ambiguous="kotlin_super_call_ambiguous_base", confidence=0.85,
        )
        if hit is not None:
            hits.append(hit)
    if len(hits) != 1 or hits[0][0] != CallStatus.RESOLVED_INTERNAL.value:
        return None
    return hits[0]


def _labelled_outer_class(idx: "_Index", caller_class_fq: str, label: str) -> Optional[str]:
    """The class `this@label` denotes when `label` is the simple name of a class strictly ENCLOSING the caller's
    class; None for the caller's own class and for a label that is a function or lambda name."""
    parts = caller_class_fq.split(".") if caller_class_fq else []
    for n in range(len(parts) - 1, 0, -1):
        if parts[n - 1] == label:
            fq = ".".join(parts[:n])
            if fq in idx.class_methods or (idx.scope is not None and fq in idx.scope.fq_files):
                return fq
    return None


def _local_class_named(idx: "_Index", file_id: str, name: str, caller_fq: str, line: Optional[int]) -> bool:
    """Whether a local class called `name`, declared in the caller's function or in one enclosing it and
    before the call, is in scope at the call."""
    if not name:
        return False
    for (lfile, lid), lc in idx.local_classifiers.items():
        if lfile != file_id or str(getattr(lc, "name", "") or "") != name:
            continue
        if str(getattr(lc, "kind", "") or "") == "anonymous_object":
            continue
        owner = lid.rsplit(".", 1)[0] if "." in lid else ""
        if not owner or not (caller_fq == owner or caller_fq.startswith(owner + ".")):
            continue
        declared = getattr(lc, "line", None)
        if line is None or not isinstance(declared, int) or declared <= line:
            return True
    return False


@lru_cache(maxsize=None)
def _kotlin_default_import_types() -> frozenset:
    """Simple names of the types of the default imports (kotlin_default_imports.json, built by
    dev/overhaul/build_kotlin_default_pack.py from kotlin-stdlib and java.lang)."""
    from diagnostics.logging import load_pack

    data = load_pack(Path(__file__).parent / "kotlin_default_imports.json", "kotlin_default_imports", language="kotlin")
    if data is None:
        return frozenset()
    return frozenset(str(n) for n in data.get("types") or ())


def _constructor_like_outcome(
    idx: "_Index", *, file_id: str, name: str, receiver_kind: str, receiver_name: Any,
    caller_class_fq: Optional[str],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str]]]:
    """Phase 4 audit G3: `Name(..)` with a capitalised name that is no visible top-level function. The
    parser reports it as `constructor_like_call`; such a call was dropped (in no count). It constructs
    when `Name` is an internal CLASS: the edge goes to the class's constructor, `<file>#<fq>.<init>` (the
    identity `init` blocks and secondary constructors already have as callers). An object or interface
    name is `invoke` or a SAM constructor, an external or builtin type is EXTERNAL, anything else stays
    UNRESOLVED. A class declared in several files (`expect` / `actual`) has no single constructor."""
    scope = idx.scope
    if scope is None or not name:
        return None
    text = name
    if receiver_kind != "none":
        if not receiver_name or not re.fullmatch(r"[A-Za-z_][\w.]*", str(receiver_name)):
            return None
        text = f"{receiver_name}.{name}"
    res = scope.resolve(file_id, text, context=caller_class_fq)
    if res.internal and res.kind != TYPEALIAS_KIND:
        if res.kind in ("interface", "object", "companion_object"):
            return CallStatus.UNRESOLVED.value, 0.2, "kotlin_capitalised_call_on_non_class", None, None
        files = sorted(scope.fq_files.get(str(res.fq)) or ())
        if len(files) > 1:
            # Kotlin Multiplatform: one `expect class` in a common source set and one `actual class` per
            # platform. The static target is the `expect` declaration (the convention of the compiler-backed
            # rows, kotlin_semantic: "the static target of every source set"). It is recognised by its
            # source set: exactly one declaring file under a `common*` source-set directory.
            common = [f for f in files if any(seg.startswith("common") for seg in f.split("/")[:-1])]
            if len(common) == 1:
                return (CallStatus.RESOLVED_INTERNAL.value, 0.8, "kotlin_constructor_call_expect_declaration",
                        common[0], make_symbol_id(common[0], name=f"{res.fq}.<init>"))
        if len(files) != 1:
            return CallStatus.AMBIGUOUS.value, 0.3, "kotlin_constructor_class_declared_in_several_files", None, None
        return (CallStatus.RESOLVED_INTERNAL.value, 0.85, "kotlin_constructor_call", files[0],
                make_symbol_id(files[0], name=f"{res.fq}.<init>"))
    if res.builtin or res.external:
        return CallStatus.EXTERNAL.value, 0.8, "kotlin_external_type_constructor_call", None, None
    if receiver_kind != "none":
        return None  # `value.Name(..)`: a member call the qualified-call rules never saw; not guessed here
    if not res.internal and name in _kotlin_default_import_types():
        # accuracy overhaul L2: a type every Kotlin file sees without an import (kotlin.*, kotlin.collections.*, java.lang.*,
        # ..: `ByteArray(8)`, `IllegalStateException(..)`, `ReplaceWith(..)`) and no declaration of the repository is
        # visible under that name (the scope found none): the constructor is the standard library's.
        return CallStatus.EXTERNAL.value, 0.75, "kotlin_default_import_type_constructor_call", None, None
    return CallStatus.UNRESOLVED.value, 0.15, "kotlin_capitalised_call_unresolved", None, None


def build_kotlin_call_graph(
    parse_cache: Mapping[str, Any], *, consume_producer_receivers: bool = True, semantic: Any = None,
) -> List[ResolvedCall]:
    """`consume_producer_receivers=False` is the PVIZ-071 (PASS-21) ablation
    switch (section 16): bypasses the receiver-binds join entirely so tests
    can prove the newly-resolved `kotlin_factory_receiver_call` edges
    disappear when this consumption step is disabled."""
    idx = _build_index(parse_cache)
    out: List[ResolvedCall] = []
    # Fork patch 0105 (CALLGRAPH-01): every callable or property name the repository declares.
    repo_declared_names: set = set(idx.internal_callable_names) | set(idx.all_member_extension_names)
    for props in idx.member_property_names.values():
        repo_declared_names |= props
    for props in idx.top_level_property_names.values():
        repo_declared_names |= props
    for methods in idx.class_methods.values():
        repo_declared_names |= set(methods)

    # PVIZ-071 (PASS-21): producer symbol lookup, built once (section 12).
    producer_hint_by_owner_method = (
        _build_producer_hint_by_owner_method(idx) if consume_producer_receivers else {}
    )
    # (file_id) -> {(caller_function_fq, line, receiver_name, method): bind}
    receiver_bind_index: Dict[str, Dict[Tuple[str, int, str, str], Any]] = {}
    if consume_producer_receivers:
        for file_id, binds in idx.receiver_binds_by_file.items():
            bmap: Dict[Tuple[str, int, str, str], Any] = {}
            for b in binds:
                line_val = getattr(b, "line", None)
                try:
                    bline = int(line_val) if line_val is not None else 0
                except Exception:
                    bline = 0
                bkey = (
                    str(getattr(b, "caller_function_fq", "") or ""),
                    bline,
                    str(getattr(b, "receiver_name", "") or ""),
                    str(getattr(b, "method", "") or ""),
                )
                bmap[bkey] = b
            receiver_bind_index[file_id] = bmap

    callables_by_symbol = _callables_by_symbol(idx)  # CR01-C
    invoke_owners = _invoke_owner_names(idx)
    for file_id, pf in parse_cache.items():
        if not getattr(pf, "ok", False):
            continue
        pkg = idx.file_pkg.get(file_id, "")
        imports = idx.file_imports.get(file_id, {})
        overloaded_here = idx.overloaded_by_file.get(file_id, set())
        local_member_symbols_by_name: Dict[str, List[Tuple[str, _Callable]]] = {}
        for (lfile, _lid), members in sorted(idx.local_members.items()):
            if lfile != file_id:
                continue
            for mname, cands in members.items():
                local_member_symbols_by_name.setdefault(mname, []).extend(
                    (make_symbol_id(c.file_id, name=c.symbol_name), c) for c in cands
                )

        for rec in getattr(pf, "refs_call", None) or ():
            source_kind = str(getattr(rec, "source_kind", "") or "")
            ctor_like = False
            if source_kind == "constructor_like_call":
                # Phase 4 audit G3: a capitalised FUNCTION (`fun Buffer(): Buffer`) is an ordinary call and
                # takes the rules below; any other capitalised call is a construction (see
                # `_constructor_like_outcome`). Both used to be dropped here.
                if not (
                    str(getattr(rec, "receiver_kind", "none") or "none") == "none"
                    and _internal_top_level_visible(idx, file_id=file_id, pkg=pkg, name=str(getattr(rec, "name", "") or ""))
                ):
                    ctor_like = True
            elif source_kind not in ("unqualified_direct_call", "qualified_call"):
                continue

            caller_fq = getattr(rec, "caller_function_fq", None)
            if not caller_fq:
                continue  # call outside any named function (e.g. property initializer).

            caller_class_raw = getattr(rec, "caller_class_fq", None)
            # PVIZ-170 (PASS-67): class-scope context of a local-class caller
            # is its nearest NON-local class (see _class_context).
            caller_class_fq = _class_context(idx, file_id, caller_class_raw)
            # PVIZ-044 / PVIZ-043 (PASS-26): overload- and extension-exact
            # caller identity (same rules as every callee/ownership id).
            caller_symbol = make_symbol_id(file_id, name=caller_symbol_name(
                caller_fq=str(caller_fq),
                caller_class_fq=caller_class_raw,
                caller_receiver_type=getattr(rec, "caller_receiver_type", None),
                caller_signature=getattr(rec, "caller_signature", None),
                package=pkg,
                overloaded=overloaded_here,
            ))
            argument_count = getattr(rec, "argument_count", None)

            name = str(getattr(rec, "name", "") or "")
            receiver_kind = str(getattr(rec, "receiver_kind", "none") or "none")
            receiver_name = getattr(rec, "receiver_name", None)
            line = getattr(rec, "line", None)
            line_int = int(line) if isinstance(line, (int, float)) else None

            if ctor_like and receiver_kind == "none" and _local_class_named(idx, file_id, name, str(caller_fq), line_int):
                # `Meter()` where a local `class Meter` declared earlier in an enclosing function is in scope:
                # the local class is constructed, whatever class of that name the package also has. A local
                # class constructor has no symbol of its own, so the call names no callee.
                out.append(ResolvedCall(
                    language="kotlin", caller_file=file_id, caller_symbol=caller_symbol,
                    status=CallStatus.UNRESOLVED.value, confidence=0.3, reason="kotlin_local_class_constructor_call",
                    callee_file=None, callee_symbol=None, line=line_int, receiver=None, callee_name=name or None,
                ))
                continue
            if ctor_like:
                row = _constructor_like_outcome(
                    idx, file_id=file_id, name=name, receiver_kind=receiver_kind, receiver_name=receiver_name,
                    caller_class_fq=caller_class_fq,
                )
                if row is not None:
                    out.append(ResolvedCall(
                        language="kotlin", caller_file=file_id, caller_symbol=caller_symbol,
                        status=row[0], confidence=row[1], reason=row[2], callee_file=row[3], callee_symbol=row[4],
                        line=line_int, receiver=str(receiver_name) if receiver_name else None,
                        callee_name=name or None,
                    ))
                continue

            status: str
            callee_file: Optional[str] = None
            callee_symbol: Optional[str] = None
            callee_name: Optional[str] = name or None
            receiver: Optional[str] = receiver_name
            confidence = 0.0
            reason = "kotlin_unresolved"
            # PASS-29: True once member dispatch gave a final answer
            # (resolved or ambiguous) -- Kotlin members always win over
            # extensions, so the extension path must not override it.
            member_dispatch_final = False
            # PVIZ-220 (PASS-82): the receiver's runtime type is an exact
            # local class -- no same-name local members of other classifiers.
            constructed_exact = False
            # PASS-50: see ResolvedCall.possible_callee_symbols.
            possible: Optional[List[str]] = None

            def _resolve_in_class(owner_fq: str, reason_ok: str, reason_ambiguous: str, reason_missing: str):
                methods = idx.class_methods.get(owner_fq, {})
                hit, ambiguous = _resolve_candidates(methods.get(name), argument_count)
                if ambiguous:
                    return CallStatus.AMBIGUOUS.value, 0.3, "kotlin_overload_ambiguous_same_class_method", None, None
                if hit:
                    return (
                        CallStatus.RESOLVED_INTERNAL.value, 0.85, reason_ok,
                        hit.file_id, make_symbol_id(hit.file_id, name=hit.symbol_name),
                    )
                return CallStatus.AMBIGUOUS.value, 0.3, reason_missing, None, None

            if receiver_kind == "none":
                resolved = False
                implicit_source = str(getattr(rec, "implicit_receiver_source", "") or "")
                implicit_this = bool(caller_class_fq) and implicit_source == "this_class"
                if getattr(rec, "shadowed_by_local_function", False):
                    # PASS-30: a visible local function wins over every
                    # member / top-level / imported candidate. Local
                    # functions carry no canonical callee identity
                    # (PVIZ-084), so the call stays unresolved -- never
                    # credited to a same-named member or package function.
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.15, "kotlin_local_function_call",
                    )
                    resolved = True
                local_shadow = None if resolved else _local_value_shadow(
                    idx, callables_by_symbol.get((file_id, caller_symbol.split("#", 1)[-1])), name, rec, invoke_owners,
                    file_id=file_id, caller_class_fq=caller_class_fq,
                    local_types=getattr(pf, "local_value_shadow_types", None),
                )
                if local_shadow == _SHADOW_CALLABLE_PARAMETER:
                    # CR01-C: a function-typed parameter of the caller is invoked. Accuracy overhaul (owner decision
                    # 2026-12-10): whatever the caller passed runs -- DYNAMIC, not an analysis gap.
                    status, confidence, reason = (
                        CallStatus.DYNAMIC.value, 0.8, "kotlin_local_callable_value_call",
                    )
                    resolved = True
                elif local_shadow == _SHADOW_CALLABLE:
                    # CR02-K3: an invocable LOCAL value (a lambda, a function reference: may be known code) -- no edge,
                    # not claimed dynamic
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.15, "kotlin_local_callable_value_call",
                    )
                    resolved = True
                # PVIZ-101 (PASS-50): an anonymous object, receiver lambda,
                # extension receiver or unknown-host lambda between the call
                # and its class may be the innermost implicit receiver --
                # never credit the class's same-named member through it.
                # PVIZ-168/170 (PASS-67): an object literal / local class
                # decides from its own evidence first.
                barrier = None
                static_scope_fq = getattr(rec, "caller_static_scope_fq", None)
                if not resolved:
                    walk = _implicit_scope_walk(
                        idx, file_id=file_id, pkg=pkg, rec=rec, name=name,
                        caller_class_fq=caller_class_fq, argument_count=argument_count,
                    )
                    barrier = walk.barrier
                    static_scope_fq = static_scope_fq or walk.static_scope
                    if walk.outcome is not None:
                        status, confidence, reason, callee_file, callee_symbol = walk.outcome
                        receiver = walk.receiver
                        possible = walk.possible or None
                        resolved = True
                    elif barrier is None:
                        # PVIZ-169 (PASS-67): only transparent constructs
                        # between the call and a direct member function.
                        implicit_this = implicit_this or (
                            bool(caller_class_fq) and implicit_source == "this_class_nested"
                        )
                    else:
                        top_level = _possible_top_level_symbols(
                            idx, file_id=file_id, pkg=pkg, name=name, argument_count=argument_count,
                        )
                        class_declares = bool(caller_class_fq) and _class_scope_declares(
                            idx, str(caller_class_fq), name,
                        )
                        # PVIZ-169 (PASS-67): a receiver/unknown-host lambda
                        # may supply `name` ahead of every top-level function;
                        # other barriers block the top-level fallback on
                        # internal evidence that they declare `name`, and
                        # (PVIZ-211, PASS-74) whenever their receiver is not
                        # proven to lack it (external / unresolved extension
                        # receiver, local classifier with an incomplete
                        # closure) -- never a package-global fallback through
                        # an unresolved receiver scope.
                        blocks_top_level = bool(top_level) and (
                            barrier in (_BARRIER_RECEIVER_LAMBDA, _BARRIER_UNKNOWN_LAMBDA)
                            or bool(walk.possible) or walk.unproven
                        )
                        if class_declares or blocks_top_level:
                            status, confidence, reason = _BARRIER_OUTCOMES[barrier]
                            possible = sorted(set(
                                walk.possible
                                + (_possible_class_scope_symbols(
                                    idx, str(caller_class_fq), name, argument_count,
                                ) if caller_class_fq else [])
                                + (top_level if blocks_top_level else [])
                            )) or None
                            resolved = True
                if not resolved and caller_class_fq:
                    status, confidence, reason, callee_file, callee_symbol = _resolve_in_class(
                        caller_class_fq,
                        "kotlin_self_class_method_call",
                        "kotlin_overload_ambiguous_same_class_method",
                        "kotlin_self_method_not_found_in_class",
                    )
                    if status == CallStatus.RESOLVED_INTERNAL.value:
                        resolved = True
                        if implicit_this and _own_member_overload_conflict(
                            idx, owner_fq=str(caller_class_fq), name=name,
                            argument_count=argument_count, own_symbol=callee_symbol,
                        ):
                            status, confidence, reason, callee_file, callee_symbol = (
                                CallStatus.AMBIGUOUS.value, 0.3,
                                "kotlin_implicit_receiver_member_ambiguous", None, None,
                            )
                        elif _own_member_external_overload_risk(
                            idx, owner_fq=str(caller_class_fq), argument_count=argument_count,
                        ):
                            # PVIZ-147 (PASS-50)
                            possible = [str(callee_symbol)]
                            status, confidence, reason, callee_file, callee_symbol = (
                                CallStatus.AMBIGUOUS.value, 0.3,
                                "kotlin_own_member_incomplete_supertypes", None, None,
                            )
                    elif reason != "kotlin_self_method_not_found_in_class":
                        resolved = True  # ambiguous overload is a final answer too

                # PVIZ-097 (PASS-30): implicit `this` -- inherited members
                # through the complete internal supertype closure, before
                # any top-level/imported function (Kotlin precedence).
                if not resolved and implicit_this:
                    implicit = _resolve_implicit_receiver_member(
                        idx, owner_fq=str(caller_class_fq), name=name, argument_count=argument_count,
                    )
                    if implicit is not None:
                        status, confidence, reason, callee_file, callee_symbol = implicit
                        receiver = str(caller_class_fq)
                        resolved = True

                # PVIZ-099 (PASS-50): outer instance receivers of an inner
                # class, before any top-level/imported function.
                if not resolved and caller_class_fq and barrier is None and str(caller_class_fq) in idx.inner_classes:
                    outer = _resolve_outer_receiver_member(
                        idx, owner_fq=str(caller_class_fq), name=name, argument_count=argument_count,
                    )
                    if outer is not None:
                        status, confidence, reason, callee_file, callee_symbol = outer
                        if status != CallStatus.RESOLVED_INTERNAL.value:
                            possible = sorted(set(
                                _possible_class_scope_symbols(idx, str(caller_class_fq), name, argument_count)
                                + _possible_top_level_symbols(
                                    idx, file_id=file_id, pkg=pkg, name=name, argument_count=argument_count,
                                )
                            )) or None
                        resolved = True

                # PVIZ-239 (PASS-92): constructor defaults / enum entry
                # arguments / an enum entry body lacking `name`: the static
                # scope (companions) precedes every top-level function.
                # The same holds for an ordinary member caller once its instance members (own, inherited,
                # outer) lack `name`: the companions of its class, of its supertypes and of the enclosing
                # classes are in scope before any top-level function. They were not looked at, so a companion
                # member lost to a package function of the same name, and with an external supertype (whose
                # members are unknown here) the package function was taken although the supertype may
                # declare the name (`interrupt()` in a `Thread` subclass): that is now AMBIGUOUS.
                if not resolved and (static_scope_fq or caller_class_fq) and barrier is None:
                    static = _static_scope_outcome(
                        idx, cls_fq=str(static_scope_fq or caller_class_fq), file_id=file_id, pkg=pkg, name=name,
                        argument_count=argument_count,
                    )
                    if static is not None:
                        (status, confidence, reason, callee_file, callee_symbol), static_possible = static
                        possible = static_possible or None
                        resolved = True

                if not resolved and pkg:
                    hit, ambiguous = _resolve_candidates(
                        idx.package_free_funcs.get(pkg, {}).get(name), argument_count,
                    )
                    if ambiguous:
                        status, confidence, reason = (
                            CallStatus.AMBIGUOUS.value, 0.3,
                            "kotlin_overload_ambiguous_same_package_function",
                        )
                        resolved = True
                    elif hit:
                        status, confidence, reason = (
                            CallStatus.RESOLVED_INTERNAL.value, 0.85,
                            "kotlin_same_package_function_call",
                        )
                        callee_file = hit.file_id
                        callee_symbol = make_symbol_id(hit.file_id, name=hit.symbol_name)
                        resolved = True

                if not resolved and name in imports:
                    qualified_path = imports[name]
                    mod_part, _, sym = qualified_path.rpartition(".")
                    if mod_part:
                        hit, ambiguous = _resolve_candidates(
                            idx.package_free_funcs.get(mod_part, {}).get(sym), argument_count,
                        )
                        if ambiguous:
                            status, confidence, reason = (
                                CallStatus.AMBIGUOUS.value, 0.3,
                                "kotlin_overload_ambiguous_imported_function",
                            )
                        elif hit:
                            status, confidence, reason = (
                                CallStatus.RESOLVED_INTERNAL.value, 0.8,
                                "kotlin_imported_top_level_function_call",
                            )
                            callee_file = hit.file_id
                            callee_symbol = make_symbol_id(hit.file_id, name=hit.symbol_name)
                        elif mod_part in idx.internal_packages:
                            status, confidence, reason = (
                                CallStatus.UNRESOLVED.value, 0.3,
                                "kotlin_imported_symbol_not_found_in_target_package",
                            )
                        else:
                            status, confidence, reason = (
                                CallStatus.EXTERNAL.value, 0.8, "kotlin_external_import_call",
                            )
                        resolved = True

                if not resolved and (
                    (name in _KOTLIN_DEFAULT_TOP_LEVEL
                     or (name in _KOTLIN_TEST_ASSERTS and "kotlin.test" in idx.file_wildcards.get(file_id, ())))
                    and name not in idx.internal_callable_names
                    and not any(getattr(rec, f, False) for f in _KOTLIN_SHADOW_FLAGS)
                    and not any(name in props for props in idx.member_property_names.values())
                    and not any(name in props for props in idx.top_level_property_names.values())
                ):
                    # CR01-J: a default-import (or kotlin.test) top-level function.
                    status, confidence, reason = (
                        CallStatus.EXTERNAL.value, 0.75, "kotlin_stdlib_top_level_function_call",
                    )
                    resolved = True
                if not resolved:
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.15, "kotlin_unresolved_unqualified_call",
                    )
                if local_shadow == _SHADOW_UNKNOWN and status == CallStatus.RESOLVED_INTERNAL.value:
                    # CR01-C: a same-named local value may be the invoked callee.
                    possible = [str(callee_symbol)]
                    status, confidence, reason, callee_file, callee_symbol = (
                        CallStatus.AMBIGUOUS.value, 0.3, "kotlin_call_possibly_shadowed_by_local_value", None, None,
                    )

            elif receiver_kind == "this" and receiver_name and _labelled_outer_class(
                    idx, str(caller_class_raw or ""), str(receiver_name)):
                # `this@Outer.m()` from an inner class: the member of the labelled OUTER class, not of the
                # class the call is written in (which may declare a member of the same name).
                status, confidence, reason, callee_file, callee_symbol = _resolve_in_class(
                    str(_labelled_outer_class(idx, str(caller_class_raw or ""), str(receiver_name))),
                    "kotlin_labelled_this_outer_member_call",
                    "kotlin_overload_ambiguous_same_class_method",
                    "kotlin_labelled_this_member_not_found_in_class",
                )
                member_dispatch_final = True
            elif receiver_kind == "this":
                this_walk = _implicit_scope_walk(
                    idx, file_id=file_id, pkg=pkg, rec=rec, name=name,
                    caller_class_fq=caller_class_fq, argument_count=argument_count, for_this=True,
                )
                this_barrier = this_walk.barrier if caller_class_fq else None
                if this_walk.outcome is not None:
                    # PVIZ-168/170 (PASS-67): `this` is the innermost object
                    # literal / local class.
                    status, confidence, reason, callee_file, callee_symbol = this_walk.outcome
                    receiver = this_walk.receiver
                    possible = this_walk.possible or None
                    member_dispatch_final = True
                elif this_barrier is not None:
                    # PVIZ-101 (PASS-50): `this` is rebound (anonymous
                    # object, receiver lambda, extension receiver).
                    status, confidence = _BARRIER_OUTCOMES[this_barrier][:2]
                    reason = "kotlin_this_rebound_by_receiver_scope"
                    member_dispatch_final = True
                    # PVIZ-211 (PASS-74): a classifier provably lacking
                    # `name` is `this` -- no enclosing-class member can be.
                    possible = sorted(set(this_walk.possible + ([] if this_walk.this_lacks else _possible_class_scope_symbols(
                        idx, str(caller_class_fq), name, argument_count,
                    )))) or None
                elif caller_class_fq:
                    status, confidence, reason, callee_file, callee_symbol = _resolve_in_class(
                        caller_class_fq,
                        "kotlin_this_qualified_method_call",
                        "kotlin_overload_ambiguous_same_class_method",
                        "kotlin_this_qualified_method_not_found_in_class",
                    )
                    this_is_class = str(getattr(rec, "receiver_type_source", "") or "") == "this_class"
                    # PVIZ-100 (PASS-40): an own-class hit is final only when
                    # no inherited same-arity overload of another signature
                    # competes (same check as the implicit receiver).
                    if (
                        status == CallStatus.RESOLVED_INTERNAL.value
                        and this_is_class
                        and _own_member_overload_conflict(
                            idx, owner_fq=str(caller_class_fq), name=name,
                            argument_count=argument_count, own_symbol=callee_symbol,
                        )
                    ):
                        status, confidence, reason, callee_file, callee_symbol = (
                            CallStatus.AMBIGUOUS.value, 0.3,
                            "kotlin_this_receiver_member_ambiguous", None, None,
                        )
                        member_dispatch_final = True
                    elif (
                        status == CallStatus.RESOLVED_INTERNAL.value
                        and _own_member_external_overload_risk(
                            idx, owner_fq=str(caller_class_fq), argument_count=argument_count,
                        )
                    ):
                        # PVIZ-147 (PASS-50)
                        possible = [str(callee_symbol)]
                        status, confidence, reason, callee_file, callee_symbol = (
                            CallStatus.AMBIGUOUS.value, 0.3,
                            "kotlin_own_member_incomplete_supertypes", None, None,
                        )
                        member_dispatch_final = True
                    # PVIZ-082 (PASS-29): `this.m()` with m inherited -- only
                    # when the parser proved `this` is the enclosing class
                    # (no lambda/object literal rebinding it).
                    if reason == "kotlin_this_qualified_method_not_found_in_class" and this_is_class:
                        typed = _resolve_typed_receiver_member(
                            idx, file_id=file_id, rec=rec, name=name,
                            caller_class_fq=caller_class_fq, argument_count=argument_count,
                        )
                        if typed is not None:
                            status, confidence, reason, callee_file, callee_symbol = typed
                            member_dispatch_final = True
                else:
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.1, "kotlin_this_call_outside_class",
                    )
                    # PVIZ-082 (PASS-29): `this.m()` inside a top-level
                    # extension -- `this` is the (static) extension receiver.
                    typed = _resolve_typed_receiver_member(
                        idx, file_id=file_id, rec=rec, name=name,
                        caller_class_fq=caller_class_fq, argument_count=argument_count,
                    )
                    if typed is not None:
                        status, confidence, reason, callee_file, callee_symbol = typed
                        member_dispatch_final = True

            elif receiver_kind == "super":
                sup = _super_member_outcome(idx, str(caller_class_raw or caller_class_fq or ""), name, argument_count)
                if sup is not None:
                    status, confidence, reason, callee_file, callee_symbol = sup
                    member_dispatch_final = True
                else:
                    status, confidence, reason = (
                        CallStatus.AMBIGUOUS.value, 0.25, "kotlin_super_call_ambiguous_base",
                    )

            elif receiver_kind == "simple_name" and receiver_name:
                # PVIZ-081 (PASS-29): a name with a visible lexical value
                # binding (local/parameter/property) is a VALUE receiver,
                # never a class/object qualifier.
                if getattr(rec, "receiver_is_value_binding", False) or getattr(
                    rec, "receiver_shadowed_by_local_classifier", False,
                ):
                    q_outcome, q_owner, q_fq = _QUALIFIER_NOT_A_TYPE, None, None
                else:
                    q_outcome, q_owner, q_fq = _qualifier_owner(
                        idx, file_id=file_id, text=str(receiver_name), caller_class_fq=caller_class_fq,
                    )

                if q_outcome != _QUALIFIER_NOT_A_TYPE:
                    qualified = _resolve_qualified_owner_call(
                        idx, outcome=q_outcome, owner=q_owner, qualifier_fq=q_fq,
                        name=name, argument_count=argument_count,
                    )
                    status, confidence, reason, callee_file, callee_symbol = qualified
                    member_dispatch_final = status == CallStatus.RESOLVED_INTERNAL.value
                elif getattr(rec, "receiver_local_classifier", None) and getattr(rec, "receiver_is_value_binding", False) and (
                    _constructed_local_receiver_outcome(
                        idx, file_id=file_id, lc_id=str(rec.receiver_local_classifier), name=name,
                        argument_count=argument_count,
                    ) is not None
                ):
                    # PVIZ-239 (PASS-92): `val x = L(); x.m()` -- the
                    # innermost binding is a block-local val constructed as
                    # the visible local class L (parser fact): same
                    # runtime-exact lookup as `L().m()`.
                    (status, confidence, reason, callee_file, callee_symbol), possible = _constructed_local_receiver_outcome(
                        idx, file_id=file_id, lc_id=str(rec.receiver_local_classifier), name=name,
                        argument_count=argument_count,
                    )
                    if reason == _CONSTRUCTED_LOCAL_REASON:
                        reason = "kotlin_constructed_local_binding_member_call"
                    possible = possible or None
                    member_dispatch_final = constructed_exact = True
                else:
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.15,
                        "kotlin_unknown_receiver_or_local_variable",
                    )
                    # PVIZ-071 (PASS-21): `receiver_name` is not a known
                    # class/object qualifier -- it may be a local variable
                    # statically bound (within this function's own body
                    # only, by collectReceiverBinds) to the result of a
                    # canonical, already-proven producer call. Resolve via
                    # the indexed join ONLY -- never a second, independent
                    # producer guess.
                    bkey = (caller_fq, line_int or 0, receiver_name, name)
                    bind = receiver_bind_index.get(file_id, {}).get(bkey)
                    if bind is not None:
                        prod_recv_kind = str(getattr(bind, "producer_receiver_kind", "") or "")
                        prod_recv_name = getattr(bind, "producer_receiver_name", None)
                        prod_method = str(getattr(bind, "producer_method", "") or "")
                        owner_candidates = _resolve_receiver_owner_candidates(
                            idx, file_id=file_id, pkg=pkg, imports=imports, caller_class_fq=caller_class_fq,
                            receiver_kind=prod_recv_kind,
                            receiver_name=str(prod_recv_name) if prod_recv_name else None,
                            none_kind_method=prod_method or None,
                        )
                        for producer_owner in owner_candidates:
                            if not prod_method:
                                break
                            hit = producer_hint_by_owner_method.get((producer_owner, prod_method))
                            if hit is None:
                                continue
                            hint_file_id, hint = hit
                            type_simple = str(getattr(hint, "type_simple", "") or "")
                            evidence_kind = str(getattr(hint, "evidence_kind", "") or "")
                            if not type_simple or evidence_kind not in _PRODUCER_KIND_CONFIDENCE:
                                continue
                            produced = _resolve_producer_type_fq(
                                idx, file_id=hint_file_id, type_simple=type_simple,
                                function_fq=str(getattr(hint, "function_fq", "") or ""),
                            )
                            if produced is None:
                                continue
                            _produced_file, _produced_simple, produced_fq = produced
                            candidates = idx.class_methods.get(produced_fq, {}).get(name)
                            hit, ambiguous = _resolve_candidates(candidates, argument_count)
                            if ambiguous or not hit:
                                continue
                            status, confidence, reason = (
                                CallStatus.RESOLVED_INTERNAL.value, 0.8,
                                "kotlin_factory_receiver_call",
                            )
                            callee_file = hit.file_id
                            callee_symbol = make_symbol_id(hit.file_id, name=hit.symbol_name)
                            break

                    # PVIZ-082 (PASS-29): typed-receiver member dispatch, after
                    # the (pre-existing) producer-binding join so its edges are
                    # never displaced.
                    if status != CallStatus.RESOLVED_INTERNAL.value:
                        typed = _resolve_typed_receiver_member(
                            idx, file_id=file_id, rec=rec, name=name,
                            caller_class_fq=caller_class_fq, argument_count=argument_count,
                        )
                        if typed is not None:
                            status, confidence, reason, callee_file, callee_symbol = typed
                            member_dispatch_final = True

                    # PVIZ-098 (PASS-40): explicitly imported external
                    # class/object qualifier -> EXTERNAL, no callee identity.
                    if (
                        reason == "kotlin_unknown_receiver_or_local_variable"
                        and not getattr(rec, "receiver_is_value_binding", False)
                        and not getattr(rec, "receiver_shadowed_by_local_classifier", False)
                    ):
                        ext_fq = _external_import_qualifier(
                            idx, file_id=file_id, pkg=pkg, text=str(receiver_name), name=name,
                            caller_class_fq=caller_class_fq,
                        )
                        if ext_fq is not None:
                            status, confidence, reason = (
                                CallStatus.EXTERNAL.value, 0.8, "kotlin_external_import_qualified_call",
                            )

            else:
                status, confidence, reason = (
                    CallStatus.UNRESOLVED.value, 0.1, "kotlin_complex_receiver_expression",
                )
                qualifier_text = getattr(rec, "receiver_qualifier", None)
                if getattr(rec, "receiver_shadowed_by_local_classifier", False):
                    qualifier_text = None  # PVIZ-096: local class/object shadows it
                if qualifier_text:
                    # PVIZ-081 (PASS-29): dotted class/object qualifier
                    # (`p.C.make()`, `C.Companion.make()`, `Outer.Inner.f()`).
                    q_outcome, q_owner, q_fq = _qualifier_owner(
                        idx, file_id=file_id, text=str(qualifier_text), caller_class_fq=caller_class_fq,
                    )
                    if q_outcome != _QUALIFIER_NOT_A_TYPE:
                        receiver = str(qualifier_text)
                        status, confidence, reason, callee_file, callee_symbol = _resolve_qualified_owner_call(
                            idx, outcome=q_outcome, owner=q_owner, qualifier_fq=q_fq,
                            name=name, argument_count=argument_count,
                        )
                    elif _external_import_qualifier(
                        idx, file_id=file_id, pkg=pkg, text=str(qualifier_text), name=name,
                        caller_class_fq=caller_class_fq,
                    ) is not None:
                        # PVIZ-098 (PASS-40): `Thing.Companion.make()` etc.
                        receiver = str(qualifier_text)
                        status, confidence, reason = (
                            CallStatus.EXTERNAL.value, 0.8, "kotlin_external_import_qualified_call",
                        )
                    elif _external_package_qualifier(
                        idx, file_id=file_id, pkg=pkg, rec=rec, text=str(qualifier_text), name=name,
                        caller_class_fq=caller_class_fq,
                    ) is not None:
                        # PVIZ-145 (PASS-50): proven package path.
                        receiver = str(qualifier_text)
                        status, confidence, reason = (
                            CallStatus.EXTERNAL.value, 0.8, "kotlin_external_package_qualified_call",
                        )
                elif getattr(rec, "receiver_local_classifier", None):
                    # PVIZ-220 (PASS-82): `L().m()` on a constructed local class.
                    constructed = _constructed_local_receiver_outcome(
                        idx, file_id=file_id, lc_id=str(rec.receiver_local_classifier), name=name,
                        argument_count=argument_count,
                    )
                    if constructed is not None:
                        (status, confidence, reason, callee_file, callee_symbol), possible = constructed
                        possible = possible or None
                        member_dispatch_final = constructed_exact = True
                else:
                    # PVIZ-082 (PASS-29): `Widget().render()` -- runtime-exact.
                    typed = _resolve_typed_receiver_member(
                        idx, file_id=file_id, rec=rec, name=name,
                        caller_class_fq=caller_class_fq, argument_count=argument_count,
                    )
                    if typed is not None:
                        status, confidence, reason, callee_file, callee_symbol = typed
                        member_dispatch_final = True

            # PVIZ-043 (PASS-26): extension-function dispatch, attempted only
            # for a qualified call the member/qualifier/producer paths above
            # did not resolve, and only with structurally proven receiver
            # type evidence. Returns None (leave the existing answer
            # untouched) whenever there is no internal extension candidate
            # or the receiver type is not provable.
            if (
                status != CallStatus.RESOLVED_INTERNAL.value
                and not member_dispatch_final
                and receiver_kind != "none"
                and receiver_kind != "super"
                and not getattr(rec, "shadowed_by_local_function", False)
            ):
                ext = _resolve_extension_call(
                    idx, file_id=file_id, pkg=pkg, name=name, rec=rec,
                    caller_class_fq=caller_class_fq, argument_count=argument_count,
                )
                if ext is not None and not (
                    ext[2] == "kotlin_extension_of_other_type_external_receiver" and status == CallStatus.EXTERNAL.value
                ):
                    # (K13's external verdict never replaces an external answer already given, e.g. by the
                    # semantic resolver, which names the library call more precisely)
                    status, confidence, reason, callee_file, callee_symbol = ext

            # PVIZ-212 (PASS-74): a qualified call this resolver cannot bind
            # (`L().m()`, `obj.m()` on an object-literal value, ...) may reach
            # a same-file local classifier's own member -- possible callee
            # only, never an edge.
            if (
                status != CallStatus.RESOLVED_INTERNAL.value
                and receiver_kind not in ("none", "this", "super")
                and status != CallStatus.EXTERNAL.value
                and not constructed_exact
            ):
                local_possible = local_member_symbols_by_name.get(name, ())
                local_possible = [
                    sym for sym, c in local_possible if arity_compatible(c, argument_count)
                ]
                if local_possible:
                    possible = sorted(set(possible or ()) | set(local_possible))

            if (
                status == CallStatus.UNRESOLVED.value
                and reason in ("kotlin_complex_receiver_expression", "kotlin_unknown_receiver_or_local_variable")
                and receiver_kind not in ("none", "this", "super")
                and name not in repo_declared_names
                # `nested.init()` where `init` is a function-typed PARAMETER of the caller (`init: Tag.() ->
                # Unit`): a call of a function value, not of a library method that happens to have that name
                and name not in getattr(callables_by_symbol.get((file_id, caller_symbol.split("#", 1)[-1])),
                                        "value_parameter_names", ())
            ):
                # Fork patch 0105: no function, extension, method or property of the repository is named `name`, so a
                # qualified call that compiles can only reach the stdlib or another library (`x.let { }`, `reader.readByte()`).
                status, confidence, reason = (
                    CallStatus.EXTERNAL.value, 0.6, "kotlin_method_not_declared_in_repository",
                )

            out.append(
                ResolvedCall(
                    language="kotlin",
                    caller_file=file_id,
                    caller_symbol=caller_symbol,
                    status=status,
                    confidence=confidence,
                    reason=reason,
                    callee_file=callee_file,
                    callee_symbol=callee_symbol,
                    line=line_int,
                    receiver=receiver,
                    callee_name=callee_name,
                    possible_callee_symbols=(
                        possible if possible and status != CallStatus.RESOLVED_INTERNAL.value else None
                    ),
                    dynamic_kind=KOTLIN_DYNAMIC_REASONS.get(reason) if status == CallStatus.DYNAMIC.value else None,
                )
            )

    # KOTLIN-SEMANTIC-01: compiler-assisted evidence decides the rows it can (kotlin_semantic.refine_rows);
    # the PSI rules above stay the fallback for every other row.
    if semantic is not None:
        from analyzer.kotlin.kotlin_semantic import refine_rows

        out, _semantic_stats = refine_rows(out, idx, semantic)
    out.sort(
        key=lambda c: (c.caller_file, c.line or 0, c.caller_symbol, c.callee_name or "", c.status)
    )
    return out
