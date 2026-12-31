# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/go/go_call_graph.py
"""
Go function-level call resolver (PVIZ-005 PASS-8 / PVIZ-036).

Consumes the `calls` evidence newly emitted by goextract (CallRef: an
enclosing-function-identified call-site list; see tools/goextract/main.go's
CallRef doc comment) together with the already-extracted `symbols`
(func/method declarations, including receiver type) and `imports` facts to
classify every call site at function granularity.

Resolution scope (conservative, mirrors the Python/Ruby/Rust PASS-7
resolvers -- see CALL_GRAPH_ARCHITECTURE.md):
  - same-package free-function calls, including recursion
  - same-method "self receiver" calls (`r.Other()` inside `func (r *T) M()`,
    the one receiver case that is statically defensible without a type
    checker -- the direct analogue of Rust's `self`/`Self` pattern)
  - imported-package-alias calls to an exported free function
    (`pkg.Func()` / `alias.Func()`)
  - external/stdlib package calls are classified EXTERNAL, never guessed
    as internal
  - PVIZ-217 (PASS-81): a receiver whose static type goextract names
    symbolically (ChainRef: a struct-field selector, a method or function
    declared result, an element/range variable of either, a package-level
    variable initialized by a call, the `:=` producer's declared result kept
    through merges/escape) is typed by go_static_chain.GoChainEvaluator from
    declarations only and classified like any typed receiver.
  - PVIZ-079 (PASS-63): calls on a receiver whose static type (or proven
    producer result) is an imported NON-repository type are classified
    EXTERNAL with the exact `external_symbol` (go/types FullName spelling,
    e.g. `(*go/token.FileSet).Position`) when the offline external-symbol
    provider (go_external_symbols.py: installed GOROOT, vendor, local module
    cache) proves the declaration; an external interface type is AMBIGUOUS
    dispatch (`dispatch_owner` = `ext:<path>.<Iface>`). Repository packages
    always take precedence (the internal import table is consulted first);
    an unproven receiver keeps its UNRESOLVED classification.

Anything else (arbitrary selector calls on unknown-type local variables or
parameters, interface/dynamic dispatch, type conversions, builtins beyond
the EXTERNAL builtin list) is left UNRESOLVED/AMBIGUOUS rather than guessed
-- false edges are worse than missing edges. Go's own uniqueness rules (a
package cannot declare a type and a function with the same identifier, and
two methods on the same receiver type with the same name is a compile
error) make this classification scheme false-edge-safe by construction: see
GO_CALLER_IDENTITY.md / RESOLUTION_AND_FALSE_EDGE_SAFETY.md for the full
case-by-case argument.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer.go.go_build_artifacts import _effective_import_qualifier
from analyzer.go.go_canonical import normalize_import_spec
from analyzer.go.go_module_layout import GoImportResolver
from analyzer.go.go_package_identity import default_import_qualifiers
from analyzer.go.go_static_chain import GoChainEvaluator, chain_from_key, chain_key
from analyzer.go.go_static_types import (
    BUILTIN_ERROR_DISPATCH_OWNER,
    HIT_BUILTIN_ERROR,
    HIT_EXTERNAL_INTERFACE,
    HIT_EXTERNAL_METHOD,
    HIT_METHOD,
    GoPromotionResolver,
    GoStaticTypes,
    results_for_position,
)
from analyzer_store.call_graph_types import CallStatus, ResolvedCall, make_symbol_id

# Go predeclared built-in functions (https://go.dev/ref/spec#Predeclared_identifiers).
# A bare call to one of these is never a same-package function call; classify
# it EXTERNAL (consistent with Python's builtin-call handling) rather than
# leaving it as generic UNRESOLVED noise.
_GO_BUILTINS = frozenset(
    {
        "append", "cap", "clear", "close", "complex", "copy", "delete",
        "imag", "len", "make", "max", "min", "new", "panic", "print",
        "println", "real", "recover",
    }
)


# Fork patch 0100: predeclared types (the spec's universe block); `T(x)` on them is a conversion.
_GO_PREDECLARED_TYPES = frozenset(
    {
        "any", "bool", "byte", "complex64", "complex128", "error", "float32", "float64", "int", "int8", "int16", "int32",
        "int64", "rune", "string", "uint", "uint8", "uint16", "uint32", "uint64", "uintptr",
    }
)



# Accuracy overhaul (DYNAMIC): reasons that name a call of a function VALUE chosen at run time -> its dynamic_kind.
_GO_DYNAMIC_REASONS = {
    "go_function_parameter_call": "parameter",  # `apply(x)` with `apply func(int) int` a parameter
    "go_function_field_call": "field",          # `c.RunE(..)`, `sc.sample(..)`: a func-typed struct field
}

def _iter_go_files(idx: Any) -> List[Any]:
    return list((getattr(idx, "files", None) or {}).values())


class _GoIndex:
    __slots__ = (
        "pkg_declared_name", "pkg_free_funcs", "pkg_methods", "pkg_types",
        "pkg_embeds",
        "file_pkg", "file_qualifiers", "file_external_qualifiers",
        "file_calls", "file_producer_hints", "file_receiver_binds",
        "file_parsed",
    )

    def __init__(self) -> None:
        self.pkg_declared_name: Dict[str, str] = {}
        self.pkg_free_funcs: Dict[str, Dict[str, str]] = {}
        self.pkg_methods: Dict[str, Dict[Tuple[str, str], str]] = {}
        self.pkg_types: Dict[str, Dict[str, str]] = {}
        # PVIZ-063 (PASS-24): (pkg_id) -> {child_simple: parent_simple},
        # one-hop same-package struct embedding (see goextract's
        # EmbedLocalRef doc comment) -- the exact same one-hop-only scope
        # as every other language's OwnerSupertype relation.
        self.pkg_embeds: Dict[str, Dict[str, str]] = {}
        self.file_pkg: Dict[str, str] = {}
        self.file_qualifiers: Dict[str, Dict[str, str]] = {}
        self.file_external_qualifiers: Dict[str, Set[str]] = {}
        self.file_calls: Dict[str, Sequence[Mapping[str, Any]]] = {}
        self.file_producer_hints: Dict[str, Sequence[Mapping[str, Any]]] = {}
        # PVIZ-071 (PASS-21): per-call-site receiver-binding evidence (see
        # goextract's ReceiverBindRef doc comment).
        self.file_receiver_binds: Dict[str, Sequence[Mapping[str, Any]]] = {}
        # PVIZ-077 (PASS-31): the parsed goextract record per file, so the
        # interface-satisfaction model (go_interface_satisfaction.py) reads
        # signatures/type declarations through the SAME file -> package
        # identity as every other Go fact.
        self.file_parsed: Dict[str, Any] = {}


def _build_go_index(*, idx: Any, bp: Any, module_path: Optional[str], repo_root: Path) -> _GoIndex:
    """Pass 1: package-scoped symbol tables + per-file import qualifiers,
    shared by `build_go_call_graph` and `build_go_producers` (PVIZ-067) so
    both reuse exactly the same package/import identity -- never a second,
    parallel resolution scheme."""
    files = _iter_go_files(idx)
    repo_root = Path(repo_root)

    # PVIZ-218 (PASS-81): each file resolves against the internal package
    # ids visible from its own module (go.work `use` / local `replace`).
    import_resolver = GoImportResolver(files, module_path)

    out = _GoIndex()
    pkg_declared_name = out.pkg_declared_name
    pkg_free_funcs = out.pkg_free_funcs
    pkg_methods = out.pkg_methods
    pkg_types = out.pkg_types
    file_pkg = out.file_pkg
    file_qualifiers = out.file_qualifiers
    file_external_qualifiers = out.file_external_qualifiers
    file_calls = out.file_calls
    file_producer_hints = out.file_producer_hints

    pending: List[Tuple[Any, str, str, Any]] = []
    for fe in files:
        pkg_id = normalize_import_spec(getattr(fe, "id", "") or "")
        rel_file = str(getattr(fe, "file", "") or "")
        if not pkg_id or not rel_file:
            continue

        abs_path = (repo_root / rel_file).resolve(strict=False)
        gp = None
        try:
            gp = bp.get(abs_path)
        except Exception as _exc:
            swallowed("analyzer/go/go_call_graph:_build_go_index", _exc)
            gp = None
        if gp is None or str(getattr(gp, "parse_status", "") or "") == "error":
            continue

        file_pkg[rel_file] = pkg_id
        out.file_parsed[rel_file] = gp

        declared_pkg_name = str(getattr(gp, "package", None) or "")
        prev_name = pkg_declared_name.get(pkg_id)
        # accuracy overhaul (Go): the package's own name, not that of an external test package (`package
        # promql_test`) whose file came first in the directory -- importers qualify it by the real name
        if declared_pkg_name and (prev_name is None or (prev_name.endswith("_test") and not declared_pkg_name.endswith("_test"))):
            pkg_declared_name[pkg_id] = declared_pkg_name
        pending.append((fe, pkg_id, rel_file, gp))

    # the import qualifiers need EVERY package's declared name, so they are read once all files are in
    for fe, pkg_id, rel_file, gp in pending:
        free_funcs = pkg_free_funcs.setdefault(pkg_id, {})
        methods = pkg_methods.setdefault(pkg_id, {})
        for sym in getattr(gp, "symbols", None) or ():
            if not isinstance(sym, Mapping):
                continue
            name = str(sym.get("name") or "")
            if not name:
                continue
            kind = str(sym.get("kind") or "")
            if kind == "func":
                free_funcs.setdefault(name, rel_file)
            elif kind == "method":
                recv = str(sym.get("recv") or "")
                if recv:
                    methods.setdefault((recv, name), rel_file)
            elif kind == "type":
                pkg_types.setdefault(pkg_id, {}).setdefault(name, rel_file)

        embeds_map = out.pkg_embeds.setdefault(pkg_id, {})
        for em in getattr(gp, "embeds_local", None) or ():
            if not isinstance(em, Mapping):
                continue
            owner = str(em.get("owner") or "")
            parent = str(em.get("parent_simple") or "")
            if owner and parent:
                embeds_map.setdefault(owner, parent)

        qmap: Dict[str, str] = {}
        ext_qs: Set[str] = set()
        for imp in getattr(gp, "imports", None) or ():
            if not isinstance(imp, Mapping):
                continue
            spec = normalize_import_spec(str(imp.get("path") or ""))
            alias = str(imp.get("name") or "")
            if not spec:
                continue

            rr = import_resolver.resolve(fe, spec)

            if rr.kind == "internal" and rr.resolved:
                resolved = normalize_import_spec(rr.resolved)
                qualifier = _effective_import_qualifier(
                    spec=spec,
                    alias=alias,
                    resolved_internal=resolved,
                    pkg_declared_name=pkg_declared_name,
                )
                if qualifier:
                    qmap[qualifier] = resolved
            else:
                a = alias.strip()
                if a in ("_", "."):
                    a = ""
                # FW-12 (pass F02): `.../echo/v4` is also referenced as `echo`.
                for qualifier in ([a] if a else default_import_qualifiers(spec)):
                    if qualifier:
                        ext_qs.add(qualifier)

        file_qualifiers[rel_file] = qmap
        file_external_qualifiers[rel_file] = ext_qs
        file_calls[rel_file] = list(getattr(gp, "calls", None) or ())
        file_producer_hints[rel_file] = list(getattr(gp, "producer_hints", None) or ())
        out.file_receiver_binds[rel_file] = list(getattr(gp, "receiver_binds", None) or ())

    return out


def _int_or_zero(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _build_producer_type_by_pkg_func(gidx: "_GoIndex") -> Dict[Tuple[str, str], Tuple[str, str]]:
    """PVIZ-071 (PASS-21) join adapter: (declaring_pkg_id, func_name) ->
    (produced_file, produced_class) for every FREE-FUNCTION producer hint
    (recv == "") -- the only producer shape Go's receiver-binding evidence
    currently supports (instance/method producers are out of scope for this
    pass, matching the Go fixture set in PRODUCER_RECEIVER_CONTRACT.md).
    Built once per call-graph pass from the exact same `file_producer_hints`
    / `pkg_types` evidence `build_go_producers` already consumes -- no
    duplicate producer extraction (PVIZ-071 section 3). Deterministic:
    iterates files/hints in sorted order so a genuine same-name producer
    collision across files of the SAME package (should not happen under
    Go's own uniqueness rules) resolves to a stable first entry rather than
    varying by dict iteration order.
    """
    out: Dict[Tuple[str, str], Tuple[str, str]] = {}
    for rel_file in sorted(gidx.file_producer_hints.keys()):
        hints = gidx.file_producer_hints[rel_file]
        pkg_id = gidx.file_pkg.get(rel_file)
        if not pkg_id:
            continue
        qmap = gidx.file_qualifiers.get(rel_file, {})
        for hint in sorted(hints, key=lambda h: str(h.get("func_name") or "") if isinstance(h, Mapping) else ""):
            if not isinstance(hint, Mapping):
                continue
            if str(hint.get("recv") or ""):
                continue  # instance/method producers: out of scope for Go receiver binding.
            func_name = str(hint.get("func_name") or "")
            evidence_kind = str(hint.get("evidence_kind") or "")
            type_simple = str(hint.get("type_simple") or "")
            qualifier = str(hint.get("qualifier") or "")
            if not func_name or not type_simple or evidence_kind not in _PRODUCER_KIND_CONFIDENCE:
                continue
            if qualifier:
                target_pkg = qmap.get(qualifier)
                if not target_pkg:
                    continue
                produced_file = gidx.pkg_types.get(target_pkg, {}).get(type_simple)
            else:
                produced_file = gidx.pkg_types.get(pkg_id, {}).get(type_simple)
            if not produced_file:
                continue
            key = (pkg_id, func_name)
            out.setdefault(key, (produced_file, type_simple))
    return out


def _resolve_method_or_embedded(
    pkg_methods: Mapping[str, Mapping[Tuple[str, str], str]],
    pkg_embeds: Mapping[str, Mapping[str, str]],
    pkg_id: str,
    type_name: str,
    method_name: str,
) -> Tuple[Optional[str], bool]:
    """PVIZ-063: resolve (type_name, method_name) directly on `type_name`
    first; if absent, follow exactly one same-package embedding hop (never
    more -- matching every other language's one-hop OwnerSupertype scope)
    to the embedded parent's own method set. Returns (callee_file,
    used_embedding); callee_file is None if neither resolves."""
    methods = pkg_methods.get(pkg_id, {})
    direct = methods.get((type_name, method_name))
    if direct:
        return direct, False
    parent = pkg_embeds.get(pkg_id, {}).get(type_name)
    if parent:
        via_parent = methods.get((parent, method_name))
        if via_parent:
            return via_parent, True
    return None, False


def _classify_interface_receiver(
    iface_model: Any,
    rel_file: str,
    decl_qualifier: str,
    decl_type_simple: str,
    method: str,
    fallback: Tuple[str, float, str],
) -> Tuple[str, float, str, Optional[str]]:
    """PVIZ-077: a typed receiver whose declared type is an INTERNAL
    interface is a dynamic-dispatch site. The dynamic type is not known
    (the PVIZ-042/PVIZ-071 exact-binding paths above already resolved every
    receiver whose concrete type IS proven), so the call is AMBIGUOUS with
    `dispatch_owner` naming the interface; candidate implementations are
    the interface's `interface_satisfactions` entries, never an edge -- not
    even when exactly one implementation exists in the repository."""
    iset = iface_model.interface_for_reference(rel_file, decl_qualifier, decl_type_simple)
    if iset is None:
        # Not an internal interface: maybe a struct whose method is promoted
        # from an embedded interface field.
        via_iface = iface_model.embedded_interface_provider(rel_file, decl_qualifier, decl_type_simple, method)
        if via_iface:
            return CallStatus.AMBIGUOUS.value, 0.3, "go_interface_method_dispatch", via_iface
        return fallback[0], fallback[1], fallback[2], None
    identity = iface_model.method_identity(iset.package, method)
    if identity in iset.required:
        return CallStatus.AMBIGUOUS.value, 0.3, "go_interface_method_dispatch", iset.owner_qualified
    return (
        CallStatus.UNRESOLVED.value, 0.15,
        "go_interface_dispatch_method_not_in_known_method_set", iset.owner_qualified,
    )


def _external_receiver(
    provider: Any, import_path: Optional[str], type_simple: str, method: str, via_producer: bool,
    ctx_file: Optional[str] = None,
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[str]]]:
    """PVIZ-079: (status, confidence, reason, dispatch_owner, external_symbol,
    external_source) for `x.method()` where x's static type -- or, with
    `via_producer`, the proven result type of an external function -- is
    `import_path.type_simple`; None when the provider proves nothing.
    `ctx_file` selects the importing file's module context (PVIZ-201).
    PVIZ-200: the predeclared `error` interface (import_path "") is
    AMBIGUOUS dispatch through `ext:error` for `Error`."""
    if import_path == "" and type_simple == "error":
        return _builtin_error_dispatch(method)
    if provider is None or not import_path or not type_simple:
        return None
    found = provider.lookup_method(import_path, type_simple, method, ctx_file=ctx_file)
    if found is None:
        return None
    if found.kind == "interface":
        return (
            CallStatus.AMBIGUOUS.value, 0.3, "go_external_interface_method_dispatch",
            found.symbol, None, found.source,
        )
    if via_producer:
        reason = "go_external_factory_receiver_call"
    elif found.promoted:
        reason = "go_external_embedded_receiver_call"
    else:
        reason = "go_external_typed_receiver_call"
    return CallStatus.EXTERNAL.value, 0.85 if not found.promoted else 0.8, reason, None, found.symbol, found.source


def _builtin_error_dispatch(method: str) -> Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[str]]]:
    if method != "Error":
        return None
    return (
        CallStatus.AMBIGUOUS.value, 0.3, "go_external_interface_method_dispatch",
        BUILTIN_ERROR_DISPATCH_OWNER, None, None,
    )


def _promotion_result(
    hit: Any, method: str, root_key: str, self_call: bool, external: Optional[Dict[str, str]],
) -> Tuple[str, float, str, Optional[str], Optional[str], Optional[str]]:
    """(status, confidence, reason, callee_file, callee_symbol,
    dispatch_owner) of a GoPromotionResolver hit (PVIZ-199)."""
    if hit.kind == HIT_METHOD:
        if hit.depth == 0:
            reason, conf = ("go_self_receiver_method_call", 0.9) if self_call else ("go_typed_receiver_call", 0.85)
        elif hit.owner_key == root_key:
            reason, conf = "go_embedded_receiver_call", 0.85 if self_call else 0.8
        else:
            reason, conf = "go_cross_package_embedded_receiver_call", 0.8
        return (
            CallStatus.RESOLVED_INTERNAL.value, conf, reason, hit.file,
            make_symbol_id(hit.file, qualifier_chain=[hit.owner_name], name=method),
            None,
        )
    if hit.kind == HIT_EXTERNAL_METHOD:
        if external is not None:
            external["external_symbol"] = hit.external.symbol
            if hit.external.source:
                external["external_source"] = hit.external.source
        return CallStatus.EXTERNAL.value, 0.8, "go_external_embedded_receiver_call", None, None, None
    if hit.kind == HIT_EXTERNAL_INTERFACE:
        return CallStatus.AMBIGUOUS.value, 0.3, "go_external_interface_method_dispatch", None, None, hit.dispatch_owner
    # HIT_INTERFACE / HIT_BUILTIN_ERROR
    reason = "go_external_interface_method_dispatch" if hit.kind == HIT_BUILTIN_ERROR else "go_interface_method_dispatch"
    return CallStatus.AMBIGUOUS.value, 0.3, reason, None, None, hit.dispatch_owner


def _resolve_typed_receiver(
    gidx: "_GoIndex",
    iface_model: Any,
    rel_file: str,
    pkg_id: str,
    qmap: Mapping[str, str],
    decl_qualifier: str,
    decl_type_simple: str,
    method: str,
    fallback: Tuple[str, float, str],
    provider: Any = None,
    external: Optional[Dict[str, str]] = None,
    promoter: Any = None,
) -> Tuple[str, float, str, Optional[str], Optional[str], Optional[str]]:
    """Classify `x.method()` where x's declared type is exactly
    (decl_qualifier, decl_type_simple), written in `rel_file` (whose package
    and imports give it its meaning). Resolves ONLY via the same
    owner-qualified pkg_methods join every other Go call-graph reason uses;
    a (type, method) miss goes to the package-qualified promotion walk
    (PVIZ-199, `promoter`) when the type is an internal struct, else to the
    conservative interface classification.
    Returns (status, confidence, reason, callee_file, callee_symbol,
    dispatch_owner). A qualifier that is a non-repository import goes to the
    PVIZ-079 external provider; on success `external` receives
    {"external_symbol", "external_source"}."""
    if not decl_type_simple:
        return fallback[0], fallback[1], fallback[2], None, None, None
    decl_pkg = qmap.get(decl_qualifier) if decl_qualifier else pkg_id
    if not decl_qualifier and decl_type_simple == "error" and "error" not in gidx.pkg_types.get(pkg_id, {}):
        # PVIZ-200: the predeclared `error` interface.
        found_err = _builtin_error_dispatch(method)
        if found_err is None:
            return fallback[0], fallback[1], fallback[2], None, None, None
        return found_err[0], found_err[1], found_err[2], None, None, found_err[3]
    if not decl_pkg:
        ext_path = iface_model.identity.external_import_path(rel_file, decl_qualifier) if decl_qualifier else None
        found = _external_receiver(provider, ext_path, decl_type_simple, method, False, ctx_file=rel_file)
        if found is None:
            unindexed = _unindexed_external_type(
                iface_model, ext_path, decl_type_simple, method, external, provider, rel_file)
            return unindexed if unindexed is not None else (fallback[0], fallback[1], fallback[2], None, None, None)
        status, confidence, reason, dispatch_owner, ext_symbol, ext_source = found
        if external is not None and ext_symbol:
            external["external_symbol"] = ext_symbol
        if external is not None and ext_source:
            external["external_source"] = ext_source
        return status, confidence, reason, None, None, dispatch_owner
    direct = gidx.pkg_methods.get(decl_pkg, {}).get((decl_type_simple, method))
    if direct:
        return (
            CallStatus.RESOLVED_INTERNAL.value, 0.85, "go_typed_receiver_call", direct,
            make_symbol_id(direct, qualifier_chain=[decl_type_simple], name=method), None,
        )
    root = promoter.root(rel_file, decl_qualifier, decl_type_simple) if promoter is not None else None
    if root is not None:
        hit = promoter.resolve(root[0], root[1], method)
        if hit is not None:
            return _promotion_result(hit, method, root[0], False, external)
        if promoter.resolve_field(root[0], root[1], method) is not None:
            # accuracy overhaul (Go): `x.f(..)` with f a (func-typed) FIELD of x's struct: whatever function was
            # stored in it runs -- dynamic, named as such
            return CallStatus.UNRESOLVED.value, 0.15, "go_function_field_call", None, None, None
    elif promoter is None or promoter.legacy_allowed(rel_file, decl_qualifier, decl_type_simple):
        resolved_file, via_embed = _resolve_method_or_embedded(
            gidx.pkg_methods, gidx.pkg_embeds, decl_pkg, decl_type_simple, method,
        )
        if resolved_file:
            owner_simple = gidx.pkg_embeds.get(decl_pkg, {}).get(decl_type_simple, decl_type_simple)
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.8, "go_embedded_receiver_call", resolved_file,
                make_symbol_id(resolved_file, qualifier_chain=[owner_simple], name=method), None,
            )
    status, confidence, reason, dispatch_owner = _classify_interface_receiver(
        iface_model, rel_file, decl_qualifier, decl_type_simple, method, fallback,
    )
    return status, confidence, reason, None, None, dispatch_owner


def _typed_in_file(
    gidx: "_GoIndex", iface_model: Any, decl_file: str, ref: Tuple[str, str, bool], method: str,
    fallback: Tuple[str, float, str], provider: Any, external: Dict[str, str], promoter: Any,
) -> Tuple[str, float, str, Optional[str], Optional[str], Optional[str]]:
    """_resolve_typed_receiver for a type reference written in `decl_file`
    (a function result or package-level variable declaration, PVIZ-200)."""
    return _resolve_typed_receiver(
        gidx, iface_model, decl_file, gidx.file_pkg.get(decl_file, ""), gidx.file_qualifiers.get(decl_file, {}),
        ref[0], ref[1], method, fallback, provider, external, promoter,
    )


def _resolve_package_var_receiver(
    gidx: "_GoIndex", iface_model: Any, ident: Any, static_types: GoStaticTypes, rel_file: str,
    var_qualifier: str, var_name: str, method: str, fallback: Tuple[str, float, str],
    provider: Any, external: Dict[str, str], promoter: Any,
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[str]]]:
    """PVIZ-200: `v.method()` with v a package-level variable (own package,
    or `pkg.Var` of an internal or external import) or a `:=` copy of one."""
    if not var_name:
        return None
    key = ident.import_target_key(rel_file, var_qualifier) if var_qualifier else ident.file_pkg_key.get(rel_file)
    if key:
        vt = static_types.var_type(key, var_name)
        if vt is None:
            return None
        decl_file, ref = vt
        return _typed_in_file(gidx, iface_model, decl_file, ref, method, fallback, provider, external, promoter)
    if not var_qualifier or provider is None:
        return None
    ext_path = ident.external_import_path(rel_file, var_qualifier)
    found_type = provider.var_type(ext_path, var_name, ctx_file=rel_file) if ext_path else None
    if found_type is None:
        return None
    return _external_typed(provider, found_type, method, rel_file, external)


def _resolve_type_value(
    gidx: "_GoIndex", iface_model: Any, chains: GoChainEvaluator, tv: Any, rel_file: str, method: str,
    fallback: Tuple[str, float, str], provider: Any, external: Dict[str, str], promoter: Any,
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[str]]]:
    """PVIZ-217: `x.method()` with x's static type the GoChainEvaluator
    TypeVal `tv` (named internal / external type or `error`); None for an
    unknown or container type."""
    if not tv:
        return None
    if tv[0] == "error":
        found = _builtin_error_dispatch(method)
        return None if found is None else (found[0], found[1], found[2], None, None, found[3])
    if tv[0] == "int":
        decl_file = chains.key_file.get(tv[1])
        if not decl_file:
            return None
        return _typed_in_file(gidx, iface_model, decl_file, ("", tv[2], False), method, fallback, provider, external, promoter)
    if tv[0] == "opaque":
        # accuracy overhaul (Go): a value from a package outside the repository whose source the analysis lacks
        return CallStatus.EXTERNAL.value, 0.65, "go_external_value_receiver_call", None, None, None
    if tv[0] == "ext":
        found = _external_typed(provider, (tv[1], tv[2]), method, rel_file, external) if provider is not None else None
        return found if found is not None else _unindexed_external_type(
            iface_model, tv[1], tv[2], method, external, provider, rel_file)
    if tv[0] == "local":
        # PVIZ-234 (PASS-91): a function-local type has no methods of its
        # own -- only those promoted from its embedded fields (a depth-0
        # field of that name is a func-typed field call: no callee).
        rec = chains.local_record(tv)
        if rec is None or rec.get("kind") != "struct":
            return None
        if any(isinstance(f, Mapping) and f.get("name") == method for f in rec.get("fields") or ()):
            return None
        hit = promoter.resolve_from(promoter.embed_entries(tv[1], list(rec.get("embeds") or ())), method)
        root_key = iface_model.identity.file_pkg_key.get(tv[1]) or ""
        return _promotion_result(hit, method, root_key, False, external) if hit is not None else None
    return None


def _unindexed_external_type(
    iface_model: Any, path: Optional[str], type_simple: str, method: str, external: Optional[Dict[str, str]],
    provider: Any = None, ctx_file: Optional[str] = None,
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[str]]]:
    """Accuracy overhaul (Go): `x.method()` where x's static type is the named type `path.type_simple` of a package
    outside the repository whose source the external-symbol provider does not hold (no module cache in the
    analysis): whatever method runs is that package's, so the call is EXTERNAL. None when the path is unknown, is a
    package of the repository, or is a package the provider holds (it then decides, and found no such method)."""
    ident = getattr(iface_model, "identity", None)
    if not path or not type_simple or ident is None or path in ident.pkg_id_target_key:
        return None
    if provider is not None:
        try:
            if provider.package(path, ctx_file):
                return None
        except Exception as _exc:  # an unreadable package is one the provider does not hold
            swallowed("analyzer/go/go_call_graph:_unindexed_external_type", _exc)
    if external is not None and "external_symbol" not in external:
        external["external_symbol"] = f"({path}.{type_simple}).{method}"
    return CallStatus.EXTERNAL.value, 0.75, "go_external_package_type_receiver_call", None, None, None


def _external_typed(
    provider: Any, found_type: Tuple[str, str], method: str, rel_file: str, external: Dict[str, str],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[str]]]:
    found = _external_receiver(provider, found_type[0], found_type[1], method, False, ctx_file=rel_file)
    if found is None:
        return None
    status, confidence, reason, dispatch_owner, ext_symbol, ext_source = found
    if ext_symbol:
        external["external_symbol"] = ext_symbol
    if ext_source:
        external["external_source"] = ext_source
    return status, confidence, reason, None, None, dispatch_owner


def _resolve_declared_result_receiver(
    gidx: "_GoIndex", iface_model: Any, ident: Any, static_types: GoStaticTypes, rel_file: str,
    producer_qualifier: str, producer_func: str, result_index: int, result_count: int, method: str,
    fallback: Tuple[str, float, str], provider: Any, external: Dict[str, str], promoter: Any,
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[str]]]:
    """PVIZ-200: `x` holds result `result_index` of `result_count` (0 = the
    single-value form) of the top-level function `[q.]F`; typed from F's
    declared result list only when it has exactly that many values."""
    key = ident.import_target_key(rel_file, producer_qualifier) if producer_qualifier else ident.file_pkg_key.get(rel_file)
    if key:
        fr = static_types.function_results(key, producer_func)
        if fr is None:
            return None
        decl_file, refs = fr
        ref = results_for_position(refs, result_index, result_count)
        if ref is None:
            return None
        return _typed_in_file(gidx, iface_model, decl_file, ref, method, fallback, provider, external, promoter)
    if not producer_qualifier or provider is None:
        return None
    ext_path = ident.external_import_path(rel_file, producer_qualifier)
    results = provider.function_results(ext_path, producer_func, ctx_file=rel_file) if ext_path else None
    found_type = results_for_position(results or [], result_index, result_count)
    if found_type is None:
        return None
    return _external_typed(provider, found_type, method, rel_file, external)


def build_go_call_graph(
    *,
    idx: Any,
    bp: Any,
    module_path: Optional[str],
    repo_root: Path,
    external_provider: Any = None,
    calls_override: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    receiver_binds_override: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    go_index: Optional[_GoIndex] = None,
) -> List[ResolvedCall]:
    """
    Build the flat list of ResolvedCall records for every Go file in `idx`.

    FW-08 (campaign PVIZ-FRAMEWORK-20261020, pass F02): `calls_override` /
    `receiver_binds_override` classify OTHER site records (synthetic
    CallRef-shaped records of callable references -- function / method
    values passed as arguments -- and their `method_value` receiver binds)
    with exactly the same index, rules and providers, instead of the parsed
    calls. Receiver binds marked `method_value` are never part of the
    ordinary call classification.

    `external_provider` (PVIZ-079): a go_external_symbols.
    GoExternalSymbolProvider, or None to leave non-repository receiver types
    unresolved exactly as before.

    `bp` is the already-populated GoBatchParser cache (see go_parse_dispatch.py)
    -- no re-parsing happens here, matching Rust's "reuse parse_cache" posture.

    `go_index` (fork patch 0028, EL02 Gate E): the _GoIndex go_run.py built once for this
    analysis from the same idx / bp / module_path / repo_root (read-only here); None builds it.
    """
    gidx = go_index if go_index is not None else _build_go_index(idx=idx, bp=bp, module_path=module_path, repo_root=repo_root)
    pkg_free_funcs = gidx.pkg_free_funcs
    pkg_methods = gidx.pkg_methods
    pkg_embeds = gidx.pkg_embeds
    file_pkg = gidx.file_pkg
    file_qualifiers = gidx.file_qualifiers
    file_external_qualifiers = gidx.file_external_qualifiers
    file_calls = gidx.file_calls

    # PVIZ-071 (PASS-21): producer-receiver join adapter, built once.
    producer_type_by_pkg_func = _build_producer_type_by_pkg_func(gidx)

    # PVIZ-077 (PASS-31): package-qualified interface model, used ONLY to
    # classify calls whose receiver is statically an interface value (or a
    # method promoted from an embedded interface field) as AMBIGUOUS
    # dynamic dispatch -- never to pick a concrete implementation.
    from analyzer.go.go_interface_satisfaction import build_interface_model

    iface_model = build_interface_model(gidx)
    ident = iface_model.identity
    # PVIZ-199/PVIZ-200 (PASS-72): declared function results / package-level
    # variable static types, and the package-qualified promotion walk.
    static_types = GoStaticTypes(gidx, ident)
    promoter = GoPromotionResolver(iface_model, external_provider)
    # PVIZ-217 (PASS-81): symbolic static types (ChainRef) of receivers.
    chains = GoChainEvaluator(ident, iface_model, static_types, promoter, external_provider)

    # PVIZ-079: index (once, one helper call) every non-repository package
    # a call site, receiver binding or embedded field of the scan names, in
    # the naming file's module context (PVIZ-201).
    if external_provider is not None:
        wanted: Set[Tuple[str, str]] = set()
        for rel_file, calls in file_calls.items():
            for rec in calls:
                if isinstance(rec, Mapping) and rec.get("kind") == "method_call":
                    path = ident.external_import_path(rel_file, str(rec.get("qualifier") or ""))
                    if path:
                        wanted.add((path, rel_file))
        for rel_file, binds in gidx.file_receiver_binds.items():
            for b in binds:
                if not isinstance(b, Mapping) or b.get("method_value"):
                    continue
                chain_q = b.get("chain", {}).get("qualifier") if isinstance(b.get("chain"), Mapping) else None
                for q in (b.get("decl_qualifier"), b.get("producer_qualifier"), b.get("var_qualifier"), chain_q):
                    path = ident.external_import_path(rel_file, str(q or ""))
                    if path:
                        wanted.add((path, rel_file))
        for rel_file, gp in gidx.file_parsed.items():
            for td in getattr(gp, "type_decls", None) or ():
                for em in (td.get("embeds") or ()) if isinstance(td, Mapping) else ():
                    q = str(em.get("qualifier") or "") if isinstance(em, Mapping) else ""
                    path = ident.external_import_path(rel_file, q) if q else None
                    if path:
                        wanted.add((path, rel_file))
        external_provider.prefetch(wanted)

    # (rel_file) -> {(caller_name, caller_recv, closure, line, qualifier, method): bind}
    # `bind` is a 10-tuple (bind_kind, producer_qualifier, producer_func,
    # decl_qualifier, decl_type_simple, producer_result_index,
    # producer_result_count, var_qualifier, var_name, chain key); the
    # populated fields follow goBinding.kind ("producer" / "typed" /
    # "package_var" / "static_chain").
    file_receiver_bind_index: Dict[str, Dict[Tuple[str, str, str, int, str, str], Tuple[Any, ...]]] = {}
    bind_source = gidx.file_receiver_binds if receiver_binds_override is None else receiver_binds_override
    for rel_file, binds in bind_source.items():
        idx_map: Dict[Tuple[str, str, str, int, str, str], Tuple[Any, ...]] = {}
        conflicting: Set[Tuple[str, str, str, int, str, str]] = set()
        for b in binds:
            if not isinstance(b, Mapping):
                continue
            if bool(b.get("method_value")) != (receiver_binds_override is not None):
                continue
            try:
                bline = int(b.get("line") or 0)
            except Exception as _exc:
                swallowed("analyzer/go/go_call_graph:build_go_call_graph", _exc)
                continue
            bkey = (
                str(b.get("caller_name") or ""),
                str(b.get("caller_recv") or ""),
                str(b.get("closure") or ""),
                bline,
                str(b.get("qualifier") or ""),
                str(b.get("method") or ""),
            )
            bval = (
                str(b.get("bind_kind") or "producer"),
                str(b.get("producer_qualifier") or ""),
                str(b.get("producer_func") or ""),
                str(b.get("decl_qualifier") or ""),
                str(b.get("decl_type_simple") or ""),
                _int_or_zero(b.get("producer_result_index")),
                _int_or_zero(b.get("producer_result_count")),
                str(b.get("var_qualifier") or ""),
                str(b.get("var_name") or ""),
                chain_key(b.get("chain")),
            )
            if bkey in idx_map and idx_map[bkey] != bval:
                # PVIZ-127 (PASS-44): two same-line sites of one receiver
                # with different bindings (`s.m(); s = g(); s.m()` on one
                # line) cannot be told apart by the CallRef key -- bind
                # neither, never guess.
                conflicting.add(bkey)
            idx_map[bkey] = bval
        for bkey in conflicting:
            idx_map.pop(bkey, None)
        file_receiver_bind_index[rel_file] = idx_map

    # ---- Pass 2: classify every call site.
    out: List[ResolvedCall] = []

    for rel_file, calls in (file_calls if calls_override is None else calls_override).items():
        pkg_id = file_pkg.get(rel_file)
        if not pkg_id:
            continue
        qmap = file_qualifiers.get(rel_file, {})
        ext_qs = file_external_qualifiers.get(rel_file, set())
        receiver_binds = file_receiver_bind_index.get(rel_file, {})

        for rec in calls:
            if not isinstance(rec, Mapping):
                continue
            caller_name = str(rec.get("caller_name") or "")
            if not caller_name:
                continue

            caller_recv = str(rec.get("caller_recv") or "") or None
            caller_symbol = make_symbol_id(
                rel_file,
                qualifier_chain=[caller_recv] if caller_recv else [],
                name=caller_name,
            )
            # PVIZ-045 (PASS-58): a call inside a function literal is made by
            # the literal's synthetic closure identity, e.g.
            # `p/a.go#T.Run.<closure#1>.<closure#2>`; the enclosing named
            # function's own id is kept alongside it.
            closure = str(rec.get("closure") or "")
            caller_enclosing_symbol: Optional[str] = None
            if closure:
                caller_enclosing_symbol = caller_symbol
                caller_symbol = f"{caller_symbol}.{closure}"

            kind = str(rec.get("kind") or "")
            name = str(rec.get("name") or "")
            raw_line = rec.get("line")
            line = int(raw_line) if isinstance(raw_line, (int, float)) else None

            status: str
            callee_file: Optional[str] = None
            callee_symbol: Optional[str] = None
            callee_name: Optional[str] = None
            receiver: Optional[str] = None
            confidence = 0.0
            reason = "go_unknown_call_kind"
            dispatch_owner: Optional[str] = None
            possible: Optional[List[str]] = None
            external: Dict[str, str] = {}

            if kind == "call":
                callee_name = name
                local_func = str(rec.get("local_func") or "")
                if local_func:
                    # accuracy overhaul (Go): `f := func(..) {..}; f(..)` runs that literal (a local shadows any
                    # package function of the name)
                    status, confidence, reason = (
                        CallStatus.RESOLVED_INTERNAL.value, 0.9, "go_local_function_literal_call",
                    )
                    callee_file = rel_file
                    callee_symbol = f"{caller_enclosing_symbol or caller_symbol}.{local_func}"
                elif rec.get("local_funcs"):
                    # accuracy overhaul (Go): `for _, f := range map[..]func(){..: func() {..}}` -- one of the literals
                    status, confidence, reason = (
                        CallStatus.AMBIGUOUS.value, 0.3, "go_range_function_literal_call",
                    )
                    possible = sorted(f"{caller_enclosing_symbol or caller_symbol}.{p}"
                                      for p in rec.get("local_funcs") or ())
                elif _external_func_value(
                    receiver_binds.get((caller_name, caller_recv or "", closure, line or 0, name, "")),
                    rel_file, qmap, ident, chains,
                ):
                    # accuracy overhaul (Go): `ctx, cancel := context.WithCancel(..)`; `cancel()` runs the library's
                    # function value
                    status, confidence, reason = (
                        CallStatus.EXTERNAL.value, 0.7, "go_external_function_value_call",
                    )
                elif rec.get("param_func"):
                    # accuracy overhaul (Go): a function-typed parameter: whatever the caller passed runs
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.15, "go_function_parameter_call",
                    )
                elif name in pkg_free_funcs.get(pkg_id, {}):
                    status, confidence, reason = (
                        CallStatus.RESOLVED_INTERNAL.value, 0.9,
                        "go_same_package_function_call",
                    )
                    callee_file = pkg_free_funcs[pkg_id][name]
                    callee_symbol = make_symbol_id(callee_file, name=name)
                elif name in _GO_BUILTINS:
                    status, confidence, reason = (
                        CallStatus.EXTERNAL.value, 0.9, "go_builtin_call",
                    )
                elif name in _GO_PREDECLARED_TYPES:
                    # Fork patch 0100 (CALLGRAPH-01): `string(b)` / `int64(n)` is a conversion to a predeclared type, not a call
                    # of anything in the repository (a same-package function of that name was claimed above).
                    status, confidence, reason = (
                        CallStatus.EXTERNAL.value, 0.9, "go_builtin_type_conversion",
                    )
                else:
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.2, "go_unresolved_bare_call",
                    )

            elif kind == "method_call":
                qualifier = str(rec.get("qualifier") or "")
                callee_name = name
                receiver = qualifier or None
                is_self = bool(rec.get("is_self_receiver"))
                # PVIZ-234 (PASS-91): a receiver that is an expression
                # (`s.f.M()`, `F().M()`, ...): never a package alias or the
                # self receiver -- only its receiver binding types it.
                receiver_expr = bool(rec.get("receiver_expr"))

                if is_self and caller_recv and not receiver_expr:
                    direct = pkg_methods.get(pkg_id, {}).get((caller_recv, name))
                    self_root = None if direct else promoter.root(rel_file, "", caller_recv)
                    hit = promoter.resolve(self_root[0], self_root[1], name) if self_root is not None else None
                    resolved_file, via_embed = (direct, False) if direct else (None, False)
                    if not direct and self_root is None and promoter.legacy_allowed(rel_file, "", caller_recv):
                        resolved_file, via_embed = _resolve_method_or_embedded(
                            pkg_methods, pkg_embeds, pkg_id, caller_recv, name,
                        )
                    if hit is not None:
                        # PVIZ-199: promoted through package-qualified embeds.
                        status, confidence, reason, callee_file, callee_symbol, dispatch_owner = _promotion_result(
                            hit, name, self_root[0], True, external,
                        )
                    elif resolved_file:
                        status, confidence, reason = (
                            CallStatus.RESOLVED_INTERNAL.value,
                            0.85 if via_embed else 0.9,
                            "go_embedded_receiver_call" if via_embed else "go_self_receiver_method_call",
                        )
                        callee_file = resolved_file
                        callee_symbol = make_symbol_id(
                            callee_file,
                            qualifier_chain=[pkg_embeds.get(pkg_id, {}).get(caller_recv, caller_recv) if via_embed else caller_recv],
                            name=name,
                        )
                    else:
                        status, confidence, reason = (
                            CallStatus.AMBIGUOUS.value, 0.35,
                            "go_self_receiver_method_not_found_in_package",
                        )
                        field_root = self_root or promoter.root(rel_file, "", caller_recv)
                        if field_root is not None and promoter.resolve_field(field_root[0], field_root[1], name) is not None:
                            # accuracy overhaul (DYNAMIC): `c.RunE(c, args)` in a method of Command -- a func-typed
                            # FIELD of the receiver's own struct; whatever function was stored in it runs
                            status, confidence, reason = CallStatus.UNRESOLVED.value, 0.15, "go_function_field_call"
                        via_iface = (
                            None if reason == "go_function_field_call"
                            else iface_model.embedded_interface_provider(rel_file, "", caller_recv, name)
                        )
                        if via_iface:
                            status, confidence, reason = (
                                CallStatus.AMBIGUOUS.value, 0.3, "go_interface_method_dispatch",
                            )
                            dispatch_owner = via_iface
                elif qualifier in qmap and not receiver_expr:
                    target_pkg = qmap[qualifier]
                    if name[:1].isupper() and name in pkg_free_funcs.get(target_pkg, {}):
                        status, confidence, reason = (
                            CallStatus.RESOLVED_INTERNAL.value, 0.85,
                            "go_imported_package_function_call",
                        )
                        callee_file = pkg_free_funcs[target_pkg][name]
                        callee_symbol = make_symbol_id(callee_file, name=name)
                    else:
                        status, confidence, reason = (
                            CallStatus.UNRESOLVED.value, 0.3,
                            "go_qualifier_resolved_package_symbol_not_found",
                        )
                elif qualifier in ext_qs and not receiver_expr:
                    status, confidence, reason = (
                        CallStatus.EXTERNAL.value, 0.85, "go_external_package_call",
                    )
                    if external_provider is not None:
                        ext_path = ident.external_import_path(rel_file, qualifier)
                        ext_symbol = external_provider.function_symbol(ext_path, name, ctx_file=rel_file) if ext_path else None
                        if ext_symbol:
                            external["external_symbol"] = ext_symbol
                            external["external_source"] = external_provider.source_of(ext_path, ctx_file=rel_file)
                else:
                    # PVIZ-071 (PASS-21): `qualifier` is not a self-receiver
                    # and not a known package alias -- it may be a local
                    # variable whose value is statically bound (by
                    # extractReceiverBinds, in-file control flow only) to a
                    # canonical producer call. Resolve via the join adapter
                    # ONLY -- never a second, independent producer guess.
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.15,
                        "go_unresolved_expression_receiver" if receiver_expr else "go_unknown_qualifier_or_local_receiver",
                    )
                    bind_key = (caller_name, caller_recv or "", closure, line or 0, qualifier, name)
                    bind = receiver_binds.get(bind_key)
                    if bind is not None:
                        (
                            bind_kind, producer_qualifier, producer_func, decl_qualifier, decl_type_simple,
                            result_index, result_count, var_qualifier, var_name, bind_chain,
                        ) = bind
                        if bind_kind == "static_chain":
                            # PVIZ-217: the receiver's static type is the
                            # chain (field selector, method result, ...).
                            typed = _resolve_type_value(
                                gidx, iface_model, chains, chains.evaluate(rel_file, chain_from_key(bind_chain) or {}),
                                rel_file, name, (status, confidence, reason), external_provider, external, promoter,
                            )
                            if typed is not None:
                                status, confidence, reason, callee_file, callee_symbol, dispatch_owner = typed
                        elif bind_kind == "typed_local":
                            # PVIZ-042: the receiver's statically declared
                            # type is known exactly from its own `var`/
                            # parameter declaration (goBinding "typed"),
                            # independent of any producer call.
                            typed = _resolve_typed_receiver(
                                gidx, iface_model, rel_file, pkg_id, qmap,
                                decl_qualifier, decl_type_simple, name,
                                (status, confidence, reason), external_provider, external, promoter,
                            )
                            status, confidence, reason, callee_file, callee_symbol, dispatch_owner = typed
                        elif bind_kind == "package_var":
                            # PVIZ-200: a package-level variable (or a `:=`
                            # copy of one): typed from that variable's
                            # STATIC type only.
                            typed = _resolve_package_var_receiver(
                                gidx, iface_model, ident, static_types, rel_file, var_qualifier, var_name, name,
                                (status, confidence, reason), external_provider, external, promoter,
                            )
                            if typed is None:
                                # PVIZ-217: a variable initialized by a call,
                                # a field/method result, a container literal.
                                typed = _resolve_type_value(
                                    gidx, iface_model, chains, chains.var_value(rel_file, var_qualifier, var_name, rel_file),
                                    rel_file, name, (status, confidence, reason), external_provider, external, promoter,
                                )
                            if typed is not None:
                                status, confidence, reason, callee_file, callee_symbol, dispatch_owner = typed
                        elif producer_func:
                            if producer_qualifier:
                                producer_pkg = qmap.get(producer_qualifier)
                            else:
                                producer_pkg = pkg_id
                            produced = (
                                producer_type_by_pkg_func.get((producer_pkg, producer_func))
                                if producer_pkg and result_count < 2 else None
                            )
                            if produced is not None:
                                produced_file, produced_class = produced
                                produced_pkg = file_pkg.get(produced_file)
                                method_key = (produced_class, name)
                                if produced_pkg and method_key in pkg_methods.get(produced_pkg, {}):
                                    status, confidence, reason = (
                                        CallStatus.RESOLVED_INTERNAL.value, 0.8,
                                        "go_factory_receiver_call",
                                    )
                                    callee_file = pkg_methods[produced_pkg][method_key]
                                    callee_symbol = make_symbol_id(
                                        callee_file, qualifier_chain=[produced_class], name=name,
                                    )
                            if (
                                producer_pkg is None and producer_qualifier
                                and external_provider is not None and result_count < 2
                            ):
                                # PVIZ-079: `x := pkg.F(...)` with pkg a
                                # non-repository import whose F returns
                                # exactly one named type.
                                ext_path = ident.external_import_path(rel_file, producer_qualifier)
                                result = external_provider.function_result(ext_path, producer_func, ctx_file=rel_file) if ext_path else None
                                found = (
                                    _external_receiver(external_provider, result[0], result[1], name, True, ctx_file=rel_file)
                                    if result else None
                                )
                                if found is not None:
                                    status, confidence, reason, dispatch_owner, ext_symbol, ext_source = found
                                    if ext_symbol:
                                        external["external_symbol"] = ext_symbol
                                    if ext_source:
                                        external["external_source"] = ext_source
                            if status not in (CallStatus.RESOLVED_INTERNAL.value, CallStatus.EXTERNAL.value) and dispatch_owner is None:
                                # PVIZ-200 (PASS-72): the producer's own
                                # DECLARED result type at this position
                                # (`a, err := F()`, or `x := F()` with F not
                                # a proven producer) -- never a guess for a
                                # result list of another length.
                                typed = _resolve_declared_result_receiver(
                                    gidx, iface_model, ident, static_types, rel_file, producer_qualifier,
                                    producer_func, result_index, result_count, name,
                                    (status, confidence, reason), external_provider, external, promoter,
                                )
                                if typed is not None:
                                    status, confidence, reason, callee_file, callee_symbol, dispatch_owner = typed
                            if status not in (CallStatus.RESOLVED_INTERNAL.value, CallStatus.EXTERNAL.value) and dispatch_owner is None:
                                # PVIZ-234 (PASS-91): the evaluator's declared
                                # result -- also of a generic function (a
                                # result naming no type parameter) and of a
                                # call through a func-typed package-level
                                # variable (`hook().M()`).
                                typed = _resolve_type_value(
                                    gidx, iface_model, chains,
                                    chains.result_value(rel_file, producer_qualifier, producer_func, result_index, result_count, rel_file),
                                    rel_file, name, (status, confidence, reason), external_provider, external, promoter,
                                )
                                if typed is not None:
                                    status, confidence, reason, callee_file, callee_symbol, dispatch_owner = typed
                            if (
                                status not in (CallStatus.RESOLVED_INTERNAL.value, CallStatus.EXTERNAL.value)
                                and dispatch_owner is None and decl_type_simple
                            ):
                                # PVIZ-103 (PASS-44): `var r I = f()` with f
                                # not a proven producer -- the variable's
                                # own declared (static) type is still exact
                                # evidence; the producer result is never
                                # fabricated.
                                typed = _resolve_typed_receiver(
                                    gidx, iface_model, rel_file, pkg_id, qmap,
                                    decl_qualifier, decl_type_simple, name,
                                    (status, confidence, reason), external_provider, external, promoter,
                                )
                                status, confidence, reason, callee_file, callee_symbol, dispatch_owner = typed
                        if (
                            bind_kind != "static_chain" and bind_chain
                            and status not in (CallStatus.RESOLVED_INTERNAL.value, CallStatus.EXTERNAL.value)
                            and dispatch_owner is None
                        ):
                            # PVIZ-217: the variable's own symbolic static
                            # type (e.g. the `:=` producer's declared result
                            # after the binding itself was reassigned).
                            typed = _resolve_type_value(
                                gidx, iface_model, chains, chains.evaluate(rel_file, chain_from_key(bind_chain) or {}),
                                rel_file, name, (status, confidence, reason), external_provider, external, promoter,
                            )
                            if typed is not None:
                                status, confidence, reason, callee_file, callee_symbol, dispatch_owner = typed
            else:
                status, confidence, reason = (
                    CallStatus.UNRESOLVED.value, 0.05, "go_unknown_call_kind",
                )

            # accuracy overhaul (owner decision 2026-12-10): a call of a function VALUE -- a func-typed parameter or
            # field -- is decided at run time: DYNAMIC, never an analysis gap
            dynamic_kind = _GO_DYNAMIC_REASONS.get(reason) if status != CallStatus.RESOLVED_INTERNAL.value else None
            if dynamic_kind is not None:
                status, confidence = CallStatus.DYNAMIC.value, 0.8
            out.append(
                ResolvedCall(
                    language="go",
                    caller_file=rel_file,
                    caller_symbol=caller_symbol,
                    caller_enclosing_symbol=caller_enclosing_symbol,
                    status=status,
                    confidence=confidence,
                    reason=reason,
                    callee_file=callee_file,
                    callee_symbol=callee_symbol,
                    line=line,
                    receiver=receiver,
                    callee_name=callee_name,
                    dispatch_owner=dispatch_owner,
                    external_symbol=external.get("external_symbol"),
                    external_source=external.get("external_source"),
                    possible_callee_symbols=possible,
                    dynamic_kind=dynamic_kind,
                )
            )

    # Phase 4 audit G7 (finding M18's mechanism, analyzer_store/candidate_edges.py): a call through an
    # interface value stays AMBIGUOUS `go_interface_method_dispatch`; when the interface has exactly ONE
    # implementing type in the repository (every satisfier listed, none cut by a cap or by package
    # visibility), that type's method is the call's candidate.
    try:
        from analyzer_store.candidate_edges import CANDIDATE_BASIS_SOLE_IMPLEMENTATION

        by_iface: Dict[str, List[Mapping[str, Any]]] = {}
        for rel in iface_model.satisfactions():
            by_iface.setdefault(str((rel.get("interface") or {}).get("owner_qualified") or ""), []).append(rel)
        unlisted = getattr(iface_model, "unlisted", None) or {}
        totals = getattr(iface_model, "satisfier_totals", None) or {}
        for c in out:
            if (c.status != CallStatus.AMBIGUOUS.value or c.reason != "go_interface_method_dispatch"
                    or not c.dispatch_owner or not c.callee_name):
                continue
            rels = by_iface.get(str(c.dispatch_owner)) or []
            if len(rels) != 1 or str(c.dispatch_owner) in unlisted or totals.get(str(c.dispatch_owner)) != 1:
                continue
            method = str(c.callee_name).rsplit(".", 1)[-1]
            hit = next((m for m in rels[0].get("matched_methods") or ()
                        if m.get("method") == method and m.get("provider_symbol")), None)
            if hit is None:
                continue
            c.candidate_callee_symbol = str(hit["provider_symbol"])
            c.candidate_callee_file = str(hit["provider_symbol"]).split("#", 1)[0]
            c.candidate_basis = CANDIDATE_BASIS_SOLE_IMPLEMENTATION
    except Exception as _exc:  # a candidate is never worth a failed call graph
        swallowed("analyzer/go/go_call_graph:build_go_call_graph", _exc)
        pass

    # Accuracy overhaul (Go), owner decision 2026-11-11 (fork patch 0124, which gave it to Java, Kotlin, Rust and
    # Python): a call through an interface value has a known DECLARED target -- the interface's method -- even though
    # the run-time target is an implementation. That declaration is the edge (`go_interface_declared_method_dispatch`,
    # 0.7) and the implementing types' methods stay listed as possible callees; through an interface of another module
    # (`ctx.Err()`, `w.Header()`, `err.Error()`) the declared target is outside the repository: EXTERNAL.
    try:
        _declared_target_dispatch(out, iface_model)
    except Exception as _exc:  # an attribution is never worth a failed call graph
        swallowed("analyzer/go/go_call_graph:build_go_call_graph", _exc)

    # Overhaul phase 3 (the rule fork patches 0104 / 0105 / 0110 gave Rust, Kotlin, PHP and C#): a method call still open
    # on a receiver of unknown type, whose METHOD NAME no declaration of the repository carries -- no method, function,
    # struct field (a func-typed field is called like a method) or interface method -- can only reach code outside it.
    try:
        declared_names: Set[str] = set()
        for _methods in pkg_methods.values():
            declared_names.update(str(m) for (_t, m) in _methods)
        for _funcs in pkg_free_funcs.values():
            declared_names.update(str(f) for f in _funcs)
        for _gp in gidx.file_parsed.values():
            for _td in getattr(_gp, "type_decls", None) or ():
                if not isinstance(_td, Mapping):
                    continue
                declared_names.update(str(f) for f in (_td.get("field_names") or ()))
                for _m in _td.get("iface_methods") or ():
                    declared_names.add(str(_m.get("name") if isinstance(_m, Mapping) else _m))
        for c in out:
            if (
                c.status == CallStatus.UNRESOLVED.value and c.reason in _GO_NAME_NOWHERE_REASONS and c.callee_name
                and str(c.callee_name).rsplit(".", 1)[-1] not in declared_names
            ):
                c.status, c.confidence, c.reason = CallStatus.EXTERNAL.value, 0.6, "go_method_not_declared_in_repository"
    except Exception as _exc:  # an attribution is never worth a failed call graph
        swallowed("analyzer/go/go_call_graph:build_go_call_graph", _exc)
        pass

    out.sort(
        key=lambda c: (c.caller_file, c.line or 0, c.caller_symbol, c.callee_name or "", c.status)
    )
    return out


def _external_func_value(bind: Optional[Tuple[Any, ...]], rel_file: str, qmap: Mapping[str, str], ident: Any,
                         chains: Any) -> bool:
    """Accuracy overhaul (Go): the bare-called local holds a function value produced by code outside the
    repository -- the result of a function of a non-repository import (`context.WithCancel(..)`), or a value of a
    package the analysis has no source for (a ("opaque", path) chain)."""
    if bind is None:
        return False
    bind_kind, producer_qualifier, producer_func, *_rest = bind
    bind_chain = bind[9]
    if bind_kind == "producer" and producer_qualifier and producer_func and not qmap.get(producer_qualifier):
        return bool(ident.external_import_path(rel_file, producer_qualifier))
    if bind_kind == "static_chain":
        tv = chains.evaluate(rel_file, chain_from_key(bind_chain) or {})
        return bool(tv) and tv[0] == "opaque"
    return False


_DECLARED_TARGET_CONFIDENCE = 0.7


def _declared_target_dispatch(out: Sequence[ResolvedCall], iface_model: Any) -> None:
    """See the call in build_go_call_graph (owner decision 2026-11-11, fork patch 0124, for Go)."""
    implementers: Dict[Tuple[str, str], Set[str]] = {}
    for rel in iface_model.satisfactions():
        owner = str((rel.get("interface") or {}).get("owner_qualified") or "")
        for m in rel.get("matched_methods") or ():
            if m.get("provider_symbol"):
                implementers.setdefault((owner, str(m.get("method") or "")), set()).add(str(m["provider_symbol"]))
    declared: Dict[Tuple[str, str], Optional[Tuple[str, str, str]]] = {}
    for c in out:
        if c.status != CallStatus.AMBIGUOUS.value or not c.callee_name or not c.dispatch_owner:
            continue
        method = str(c.callee_name).rsplit(".", 1)[-1]
        owner = str(c.dispatch_owner)
        if c.reason == "go_external_interface_method_dispatch" and owner.startswith("ext:"):
            c.status, c.confidence, c.reason = (
                CallStatus.EXTERNAL.value, _DECLARED_TARGET_CONFIDENCE, "go_external_interface_declared_method_dispatch")
            if not c.external_symbol:
                c.external_symbol = f"({owner[4:]}).{method}"
            continue
        if c.reason != "go_interface_method_dispatch":
            continue
        key = (owner, method)
        if key not in declared:
            declared[key] = iface_model.method_declaration(owner, method)
        hit = declared[key]
        if hit is None:
            continue
        _pkg, iface, decl_file = hit
        c.status, c.confidence, c.reason = (
            CallStatus.RESOLVED_INTERNAL.value, _DECLARED_TARGET_CONFIDENCE, "go_interface_declared_method_dispatch")
        c.callee_file = decl_file
        c.callee_symbol = make_symbol_id(decl_file, qualifier_chain=[iface], name=method)
        # the sole implementation offered as a candidate (G7) is now one of the possible callees of an edge
        c.candidate_callee_file = c.candidate_callee_symbol = c.candidate_basis = None
        possible = sorted(implementers.get(key) or ())
        if possible:
            c.possible_callee_symbols = possible


# Overhaul phase 3: the open-receiver reasons the "method named nowhere in the repository" rule upgrades.
_GO_NAME_NOWHERE_REASONS = frozenset({"go_unresolved_expression_receiver", "go_unknown_qualifier_or_local_receiver"})


_PRODUCER_KIND_CONFIDENCE: Dict[str, float] = {
    "direct_return": 0.85,
    "local_constructed_return": 0.8,
    "branch_agreement": 0.75,
}


def build_go_producers(
    *,
    idx: Any,
    bp: Any,
    module_path: Optional[str],
    repo_root: Path,
    go_index: Optional[_GoIndex] = None,
) -> List[Dict[str, Any]]:
    """PVIZ-067 (PASS-19): canonical producer evidence for Go, normalized
    into the same language-neutral shape Python's `producers[]` already
    uses. The structural proof (every reachable return agrees on one
    constructed composite-literal type) is done in goextract's
    `extractProducerHints`; this function only resolves the proven
    (qualifier, type_simple) pair to a concrete owned type, reusing the
    same package-scoped symbol/import index `build_go_call_graph` already
    builds for call resolution. `go_index`: as for build_go_call_graph (fork patch 0028).
    """
    gidx = go_index if go_index is not None else _build_go_index(idx=idx, bp=bp, module_path=module_path, repo_root=repo_root)
    out: List[Dict[str, Any]] = []

    for rel_file, hints in gidx.file_producer_hints.items():
        pkg_id = gidx.file_pkg.get(rel_file)
        if not pkg_id:
            continue
        qmap = gidx.file_qualifiers.get(rel_file, {})

        for hint in hints:
            if not isinstance(hint, Mapping):
                continue
            func_name = str(hint.get("func_name") or "")
            evidence_kind = str(hint.get("evidence_kind") or "")
            type_simple = str(hint.get("type_simple") or "")
            qualifier = str(hint.get("qualifier") or "")
            if not func_name or not type_simple or evidence_kind not in _PRODUCER_KIND_CONFIDENCE:
                continue

            if qualifier:
                target_pkg = qmap.get(qualifier)
                if not target_pkg:
                    continue  # unresolved/external qualifier -- no guess.
                produced_file = gidx.pkg_types.get(target_pkg, {}).get(type_simple)
            else:
                produced_file = gidx.pkg_types.get(pkg_id, {}).get(type_simple)

            if not produced_file:
                continue

            recv = str(hint.get("recv") or "") or None
            producer_symbol = make_symbol_id(
                rel_file, qualifier_chain=[recv] if recv else [], name=func_name,
            )
            out.append(
                {
                    "producer_file": rel_file,
                    "producer_symbol": producer_symbol,
                    "produced_file": produced_file,
                    "produced_class": type_simple,
                    "evidence_kind": evidence_kind,
                    "confidence": _PRODUCER_KIND_CONFIDENCE[evidence_kind],
                }
            )

    out.sort(key=lambda e: (e["producer_file"], e["producer_symbol"], e["produced_file"], e["produced_class"]))
    return out
