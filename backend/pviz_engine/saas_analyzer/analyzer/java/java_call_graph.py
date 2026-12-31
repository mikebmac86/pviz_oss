# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/java/java_call_graph.py
"""
Java function-level call resolver (PVIZ-005 PASS-9 / PVIZ-037).

Consumes the caller-identified call evidence newly emitted by javaparser_cli
(`JavaParsedFile.method_calls` / `method_decls` / `class_supertypes`; see
Main.java's `recordMethodCall`/`recordMethodDecl` doc comments) together with
the already-extracted `imports`/`classes_fq` facts to classify every call
site at method granularity. Operates directly on the already-parsed
`parse_cache` (Dict[file_id, JavaParsedFile]) built by
java_folder_index.build_folder_index() -- no re-parsing.

Resolution scope (conservative, mirrors the Python/Ruby/Rust/Go/Kotlin
PASS-7/8/9 resolvers -- see CALL_GRAPH_ARCHITECTURE.md):
  - same-class unqualified method calls, including recursion
  - `this.method(...)` / unqualified -- member lookup over the caller's
    structurally-known internal SUPERCLASS CHAIN (PVIZ-046, PASS-33):
    nearest declaration of a signature wins (current class > nearer
    superclass > farther superclass); the walk is cycle-guarded and stops at
    the first external/unresolved/ambiguous superclass (see
    `_superclass_of`). Interfaces are walked only after a complete chain
    misses (PVIZ-121, below).
  - `super.method(...)` resolved over the same chain starting at the
    superclass
  - callers inside named local classes and anonymous class bodies (PVIZ-047,
    PASS-33) carry their own synthetic owner identity from javaparser_cli
    (`<enclosing>$<k><Name>` / `<enclosing>$<k>`), never the enclosing
    class's; their own/inherited members resolve the same way, but a miss is
    never retried against the lexically enclosing class or a static import.
  - interface default methods (PVIZ-121, PASS-38): only when the name is not
    a member anywhere on a COMPLETE superclass chain (class methods, incl.
    inherited concrete/abstract superclass methods, always win), the
    superinterfaces of every chain class (and of an interface caller) are
    walked transitively; every interface must be an exact internal
    declaration with parser evidence, otherwise inference is blocked. Static
    and private interface methods are never inherited. Among the remaining
    same-signature declarations only the maximally specific ones (not a
    superinterface of another candidate's owner) count: exactly one default
    resolves; abstract-only stays UNRESOLVED (dynamic dispatch); anything
    else is AMBIGUOUS. See `_resolve_interface_member`.
  - anonymous `new I() {...}` bodies (PVIZ-132, PASS-43): when the creation
    type is exactly one internal interface it is the body's single
    superinterface (superclass java.lang.Object), so the default-method walk
    above applies; external/unsolved creation types still stop inference.
  - `I.super.m()` (PVIZ-133, PASS-43): only for a named DIRECT
    superinterface I of the caller and only when the member chosen in I is
    one known default; `Outer.super.m()` is never modeled.
  - unqualified calls in MEMBER (nested/inner) classes whose name is not a
    member of the caller's own exactly-known type (PVIZ-108, PASS-43): the
    lexically enclosing types are searched innermost first, each with its
    own chain and interfaces; an incomplete enclosing ancestry stops the
    search (UNRESOLVED).
  - `ClassName.staticMethod(...)` where ClassName is an explicitly-imported
    type or a known same-package top-level class
  - `import static pkg.Class.method;` unqualified calls to that method -- only
    after the caller's own type and every enclosing type are exactly known
    not to have a member of that name. An incomplete superclass chain or
    blocked interface ancestry of the caller makes such a call AMBIGUOUS
    (PVIZ-109 / PVIZ-136, PASS-43).

Java's overloading is the dominant false-edge risk. Every resolution step
filters candidates by argument count (accounting for varargs) before
accepting a match; if more than one declared method in the resolvable scope
still matches, or the candidate name exists there but no arity matches, the
call is left AMBIGUOUS rather than guessing -- never the first same-name
method found. PVIZ-134 (PASS-59): same-arity candidates are narrowed by
argument types ONLY where javaparser_cli reports them as syntactically
evident (literals, `new T(...)`, casts) and the parameter types resolve
exactly (see `_select_by_argument_types`); a class-chain match also competes
with distinct same-arity overloads its exactly-known interfaces declare
(`_class_interface_overload_tuple`). Anything not provable stays AMBIGUOUS. Any other receiver (an arbitrary local variable/parameter/
field, a chained/complex expression, anonymous-class or lambda bodies
without a durable owner identity) is left UNRESOLVED -- false edges are
worse than missing edges.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer_store.call_graph_types import CallStatus, ResolvedCall, make_symbol_id

# A method declaration candidate:
# (file_id, param_count, is_vararg, param_types or None, is_private).
_Decl = Tuple[str, int, bool, Optional[Tuple[str, ...]], bool]

# Superclass-step outcomes (PVIZ-046).
_SUPER_NONE = "none"          # no extends clause -> implicit java.lang.Object; chain complete
_SUPER_INTERNAL = "internal"  # exactly one internal declared class
_SUPER_STOP = "stop"          # external / unresolved / ambiguous: inference stops here

_MAX_CHAIN_DEPTH = 64


def _arg_count_matches(decl: _Decl, arg_count: int) -> bool:
    if arg_count < 0:
        # A method reference (`Type::m`): its arity is the functional interface's, not written at the site.
        return True
    param_count, is_vararg = decl[1], decl[2]
    if is_vararg:
        return arg_count >= max(0, param_count - 1)
    return arg_count == param_count


def _strip_type_args(raw: str) -> str:
    depth = 0
    out = []
    for ch in raw:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        elif depth == 0 and not ch.isspace():
            out.append(ch)
    return "".join(out)


# ---------------------------------------------------------------------------
# PVIZ-191 (PASS-74): signature-qualified Java method identity.
#
# A method declared with two or more distinct signatures under one
# (file, owner) is an overload set: each member's symbol name carries its
# written parameter types, `p.C.m(String)` / `p.C.m(int)` /
# `p.C.m(List,Object...)` (type arguments and annotations dropped, varargs
# as `T...`) -- the Kotlin PVIZ-044 convention
# (analyzer_store/kotlin_symbol_identity.with_signature). Every
# non-overloaded method keeps its pre-PASS-74 `p.C.m`, which is also the
# legacy alias (`caller_legacy_symbol` / `callee_legacy_symbol` /
# ownership `legacy_symbol_id`) published next to a signature-qualified id.
#
# PVIZ-219 (PASS-82): constructors are named `<init>` and, when overloaded
# (javaparser_cli `constructor_decls`), `<init>(int)` / `<init>(String)` --
# caller identity only (constructors are never callees or ownership
# records here). Two declarations of one owner whose WRITTEN signatures
# coincide (`m(T)` next to `<T> m(T)`, P74-OBS-7) are named by their
# solver-fq signatures instead (`m(g.W.T)` / `m(T)`), from the parser's
# `param_types_fq` / `caller_param_types_fq`, emitted only for such
# collisions; with any position unknown they stay one duplicate group.
# ---------------------------------------------------------------------------

_ANNOTATION_RX = re.compile(r"@[\w.$]+(?:\([^()]*\))?")


def java_signature(param_types: Any) -> Optional[str]:
    """`(T1,T2,...)` of javaparser_cli written parameter types, else None."""
    if not isinstance(param_types, (list, tuple)):
        return None
    toks = []
    for t in param_types:
        tok = _strip_type_args(_ANNOTATION_RX.sub(" ", str(t or "")))
        if not tok:
            return None
        toks.append(tok)
    return "(" + ",".join(toks) + ")"


def _fq_signature(param_types_fq: Any) -> Optional[str]:
    """PVIZ-219: `(fq1,fq2,...)` of a complete `param_types_fq`, else None."""
    if not isinstance(param_types_fq, (list, tuple)) or any(not t for t in param_types_fq):
        return None
    return java_signature(param_types_fq)


def _mixed_param_types(param_types: Any, param_types_fq: Any) -> Optional[List[str]]:
    """PVIZ-238 (PASS-92): per position the solver-fq type when known, else
    the written type -- the identity of a written-signature collision whose
    fq list has unknown (JSON null) positions. None without fq evidence."""
    if not isinstance(param_types, (list, tuple)) or not isinstance(param_types_fq, (list, tuple)):
        return None
    if len(param_types) != len(param_types_fq):
        return None
    return [str(f) if f else str(w) for w, f in zip(param_types, param_types_fq)]


class JavaMemberNamer:
    """PVIZ-191/219: member names (the part after `<owner>.`) of ONE file's
    method_decls + local_method_decls + constructor_decls.

    An (owner, name) declared with >= 2 distinct signatures is overloaded
    and every member is signature-qualified. A written signature shared by
    several declarations whose complete solver-fq signatures differ is a
    collision: those members (and their callers) use the fq signature.

    PVIZ-238 (PASS-92, P82-RES-1): a collision whose fq lists have unknown
    positions is named by the MIXED signature (fq where known, written
    elsewhere) when that still separates every member (`m(g.W.T)` next to
    an unsolved `m(T)`); a collision no evidence separates (coinciding
    mixed signatures, e.g. two `<T extends ..> m(T)`) stays one duplicate
    group -- `duplicates` -- whose members share one name and therefore
    never prove a lexical scope of their own."""

    def __init__(self, decls: Any) -> None:
        by_written: Dict[Tuple[str, str, str], List[Optional[str]]] = {}
        for d in decls or ():
            if not isinstance(d, Mapping):
                continue
            owner_fq, name = str(d.get("owner_fq") or ""), str(d.get("name") or "")
            sig = java_signature(d.get("param_types"))
            if owner_fq and name and sig is not None:
                mixed = _mixed_param_types(d.get("param_types"), d.get("param_types_fq"))
                by_written.setdefault((owner_fq, name, sig), []).append(
                    java_signature(mixed) if mixed is not None else None
                )
        self.colliding = set()
        self.duplicates = set()
        for k, mixed_sigs in by_written.items():
            if len(mixed_sigs) < 2:
                continue
            if None not in mixed_sigs and len(set(mixed_sigs)) == len(mixed_sigs):
                self.colliding.add(k)
            else:
                self.duplicates.add(k)
        sigs: Dict[Tuple[str, str], set] = {}
        for (owner_fq, name, sig), mixed_sigs in by_written.items():
            effective = set(mixed_sigs) if (owner_fq, name, sig) in self.colliding else {sig}
            sigs.setdefault((owner_fq, name), set()).update(effective)
        self.overloaded = {k for k, v in sigs.items() if len(v) >= 2}

    def effective_param_types(self, owner_fq: str, name: str, param_types: Any, param_types_fq: Any) -> Any:
        """The parameter types identity uses: the (mixed) fq list for a collision."""
        sig = java_signature(param_types)
        if sig is not None and (owner_fq, name, sig) in self.colliding:
            mixed = _mixed_param_types(param_types, param_types_fq)
            if mixed is not None:
                return mixed
        return param_types

    def is_duplicate(self, owner_fq: str, name: str, param_types: Any) -> bool:
        """PVIZ-238: the declaration is in a written-signature collision no
        evidence separates (its member name is shared)."""
        sig = java_signature(param_types)
        return sig is not None and (owner_fq, name, sig) in self.duplicates

    def member(self, owner_fq: str, name: str, param_types: Any, param_types_fq: Any = None) -> str:
        return java_member_name(
            name, self.effective_param_types(owner_fq, name, param_types, param_types_fq),
            (owner_fq, name) in self.overloaded,
        )


def java_file_decls(pf: Any) -> List[Any]:
    """PVIZ-219: one parsed file's declarations that take part in naming."""
    return (
        list(getattr(pf, "method_decls", None) or ())
        + list(getattr(pf, "local_method_decls", None) or ())
        + list(getattr(pf, "constructor_decls", None) or ())
    )


def java_overloaded_names(decls: Any) -> set:
    """(owner_fq, name) pairs declared with >= 2 distinct signatures in ONE
    file's method_decls (+ local_method_decls, + constructor_decls)."""
    return JavaMemberNamer(decls).overloaded


def java_member_name(name: str, param_types: Any, overloaded: bool) -> str:
    """The part after `<owner>.` of a method symbol name."""
    sig = java_signature(param_types) if overloaded else None
    return f"{name}{sig}" if sig else name


def _callable_key(name: Optional[str], param_types: Any) -> Optional[str]:
    """PVIZ-191 (PASS-74, P64-OBS-3): lexical-scope key of a callable --
    its name plus full written signature when the parser reports one (so
    overloads never share local-class visibility; internal only, never a
    symbol id). Older parser output without signatures keys by name on
    both sides."""
    if not name:
        return None
    sig = java_signature(param_types)
    return f"{name}{sig}" if sig is not None else name


def _scope_callable_key(
    namer: Optional["JavaMemberNamer"], owner_fq: str, name: Optional[str], param_types: Any, param_types_fq: Any,
) -> Tuple[Optional[str], bool]:
    """PVIZ-238 (PASS-92, P82-RES-1): (lexical-scope key, duplicate?) of a
    callable of `owner_fq` -- the namer's FINAL member name (`m`,
    `m(String)`, fq-named collisions `m(g.W.T)`), so a local-name scope is
    keyed exactly like the callable's identity. Without a namer (no decls)
    the PASS-74 written key. `duplicate`: the callable shares its member
    name with an inseparable written-signature collision, so its scope is
    never exact."""
    if not name:
        return None, False
    if namer is None:
        return _callable_key(name, param_types), False
    return (
        namer.member(owner_fq, name, param_types, param_types_fq),
        namer.is_duplicate(owner_fq, name, param_types),
    )


# Overhaul phase 3: the open-receiver reasons the "method named nowhere in the repository" rule upgrades.
_JAVA_NAME_NOWHERE_REASONS = frozenset({
    "java_complex_receiver_expression", "java_unknown_receiver_or_local_variable",
    "java_unresolved_local_or_anonymous_scope_call",
})


class _Index:
    __slots__ = (
        "jdk_methods",
        "class_methods",
        "class_supertype",
        "decl_fq_by_top_level_simple_name",
        "internal_packages",
        "file_pkg",
        "file_type_imports",
        "file_static_imports",
        "file_static_wildcards",
        "type_file_by_fq",
        "producer_hints_by_file",
        "receiver_binds_by_file",
        "type_files",
        "super_evidence",
        "file_wildcard_imports",
        "local_types",
        "local_qualname_fqs",
        "local_simple_names_by_file",
        "local_names_by_scope",
        "super_memo",
        "chain_memo",
        "real_type_fqs",
        "iface_decls",
        "type_iface_records",
        "file_record_components",
        "iface_closure_memo",
        "anon_iface_memo",
        "decl_type_params",
        "decl_member_names",
        "namers",
        "member_type_names",
        "member_type_simple_names",
        "inherited_member_memo",
        "duplicate_scope_keys",
        "subclass_memo",
        "ctor_decls",
        "returns_by_symbol",
        "generated_members",
        "symbol_override",
        "foreign_members",
        "foreign_types",
        "foreign_instances",
    )

    def __init__(self) -> None:
        # Phase 4 audit G1: declared constructors per class (kept apart from `class_methods`: `<init>` is
        # never inherited and never a member lookup), and the written return type of each declared method
        # by its symbol id: (return type, declaring owner fq, declaring file).
        self.ctor_decls: Dict[str, List[_Decl]] = {}
        self.returns_by_symbol: Dict[str, Tuple[str, str, str]] = {}
        # Recorded gap (Lombok): symbol ids of members that exist only after annotation processing
        # (`_lombok_generated`), so a call resolved to one says so in its reason.
        self.generated_members: set = set()
        # Recorded gap (Java <-> Kotlin): Kotlin declarations as Java sees them (`_add_foreign_declarations`).
        # A foreign declaration keeps the symbol id its own call graph gives it (`symbol_override`, by the
        # same key as `decl_member_names`); `foreign_instances` maps (type fq, static field) to the type
        # of the instance held there (`Registry.INSTANCE`, `Greeter.Companion`).
        self.symbol_override: Dict[Tuple[Any, ...], str] = {}
        self.foreign_members: set = set()
        self.foreign_types: set = set()
        self.foreign_instances: Dict[Tuple[str, str], str] = {}
        self.class_methods: Dict[str, Dict[str, List[_Decl]]] = {}
        self.class_supertype: Dict[str, Optional[str]] = {}
        self.decl_fq_by_top_level_simple_name: Dict[Tuple[str, str], str] = {}
        # PVIZ-067: fq class/interface name -> declaring file_id, used to
        # resolve a producer's returned simple type name to a concrete
        # (produced_file, produced_class) pair the same way Python's
        # `_resolve_constructor_target` resolves a direct constructor call.
        self.type_file_by_fq: Dict[str, str] = {}
        self.producer_hints_by_file: Dict[str, List[Mapping[str, Any]]] = {}
        # PVIZ-071 (PASS-21): per-call-site receiver-binding evidence (see
        # Main.java's recordReceiverBinds doc comment).
        self.receiver_binds_by_file: Dict[str, List[Mapping[str, Any]]] = {}
        self.internal_packages: set = set()
        self.file_pkg: Dict[str, str] = {}
        self.file_type_imports: Dict[str, Dict[str, str]] = {}
        self.file_static_imports: Dict[str, Dict[str, str]] = {}
        # Fork patch 0102: owners of `import static pkg.Owner.*;` per file.
        self.file_static_wildcards: Dict[str, List[str]] = {}
        # PVIZ-046 (PASS-33): every declared type fq (member types from
        # classes_fq, plus synthetic local/anonymous owners) -> declaring
        # files; >1 file means the identity is not exact.
        self.type_files: Dict[str, set] = {}
        # owner_fq -> [(file_id, record)] per-class extends evidence
        # (class_supertypes + local_class_supertypes).
        self.super_evidence: Dict[str, List[Tuple[str, Mapping[str, Any]]]] = {}
        self.jdk_methods: Dict[str, set] = {}   # 2026-12-02: JDK class fq -> method names (helper reflection)
        self.file_wildcard_imports: Dict[str, List[str]] = {}
        # PVIZ-047 (PASS-33): synthetic owner fq -> local_types record.
        self.local_types: Dict[str, Mapping[str, Any]] = {}
        # local_types qualname_fq: the member-LOOKING name `pkg.Outer.L` of a
        # local class L in Outer.m(). Since PVIZ-110 (PASS-51) the parser no
        # longer lists it in classes_fq; it is kept here only so a
        # same-named member type stays non-exact (`_exact_declared`).
        self.local_qualname_fqs: set = set()
        self.local_simple_names_by_file: Dict[str, set] = {}
        # PVIZ-049 (PASS-64): (file_id, lexical_enclosing_fq,
        # lexical_enclosing_callable) -> simple name -> local type fqs
        # declared in that callable of that type. A local class is visible
        # only inside its enclosing callable (and types nested there), so
        # shadowing is decided per scope chain, not per file.
        self.local_names_by_scope: Dict[Tuple[str, str, str], Dict[str, set]] = {}
        self.super_memo: Dict[str, Tuple[str, Optional[str], str]] = {}
        self.chain_memo: Dict[str, Tuple[List[str], str]] = {}
        self.real_type_fqs: set = set()
        # PVIZ-121 (PASS-38): owner_fq -> name -> [(file_id, param_count,
        # is_vararg, param_types, is_private, is_static, is_default,
        # is_abstract)]; flags are None when the parser did not emit them.
        self.iface_decls: Dict[str, Dict[str, List[Tuple[Any, ...]]]] = {}
        # owner_fq -> [(file_id, type_interfaces record)].
        self.type_iface_records: Dict[str, List[Tuple[str, Mapping[str, Any]]]] = {}
        self.file_record_components: Dict[str, set] = {}
        self.iface_closure_memo: Dict[Tuple[str, ...], Tuple[str, Dict[str, List[str]]]] = {}
        # PVIZ-132 (PASS-43): anonymous owner fq -> (creation interface fq or
        # None, detail).
        self.anon_iface_memo: Dict[str, Tuple[Optional[str], str]] = {}
        # PVIZ-134 (PASS-59): (owner_fq, name, file_id, param_types,
        # is_vararg) -> type-variable names in scope of that declaration
        # (javaparser_cli `type_params`); absent = parser did not emit it.
        self.decl_type_params: Dict[Tuple[Any, ...], frozenset] = {}
        # PVIZ-191 (PASS-74): (owner_fq, name, file_id, param_types,
        # is_vararg) -> member symbol name (`m` or `m(String)`), and the
        # (file_id, owner_fq, name) overload sets.
        self.decl_member_names: Dict[Tuple[Any, ...], str] = {}
        # PVIZ-219 (PASS-82): file_id -> JavaMemberNamer.
        self.namers: Dict[str, JavaMemberNamer] = {}
        # PVIZ-203 (PASS-74): real type fq -> simple names of its member
        # types; every simple name some real type has a member type of.
        self.member_type_names: Dict[str, set] = {}
        self.member_type_simple_names: set = set()
        self.inherited_member_memo: Dict[str, Optional[frozenset]] = {}
        # PVIZ-238 (PASS-92): local_names_by_scope keys of callables in an
        # inseparable duplicate group -- their local classes are never an
        # exact ("local") decision.
        self.duplicate_scope_keys: set = set()
        # CR01-D: owner fq -> every internal (transitive) subclass fq, built once on first use.
        self.subclass_memo: Optional[Dict[str, set]] = None


_LOMBOK_CTOR_ANNOTATIONS = ("NoArgsConstructor", "AllArgsConstructor", "RequiredArgsConstructor")


def _lombok_generated(pf: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    """Recorded gap (Lombok): the members Lombok's annotation processor adds to the types of one file,
    as (method_decls, constructor_decls, builder type fqs) in the parser's own record shapes, each marked
    `generated: "lombok"`. They are in no source file, so a call of `user.getName()` on a `@Data` class
    was UNRESOLVED (`java_typed_receiver_method_not_found`).

    From the helper's `lombok_types` facts (annotations that are Lombok's by import, and every field):

      @Getter / @Data / @Value    `getX()` per non-static field (`isX()` for a `boolean`; a field already
                                  named `isX` keeps its name); on a field: that field
      @Setter / @Data             `setX(T)` per non-static, non-final field; on a field: that field
      @NoArgsConstructor, @AllArgsConstructor, @RequiredArgsConstructor
                                  the constructor each names; @Data adds the required-args one and
                                  @Value / @Builder the all-args one when the class declares no
                                  constructor and names none
      @Builder (on the class)     static `builder()`, the nested `<Name>Builder` with one method per
                                  field and `build()`

    As Lombok does, nothing is generated over a declared method of the same name, for
    `AccessLevel.NONE`, or for a renamed builder (`builderMethodName` ..: its names are not derived here)."""
    methods: List[Dict[str, Any]] = []
    ctors: List[Dict[str, Any]] = []
    types: List[str] = []
    records = getattr(pf, "lombok_types", None) or ()
    if not records:
        return methods, ctors, types
    declared: Dict[str, set] = {}
    for d in list(getattr(pf, "method_decls", None) or ()):
        if isinstance(d, Mapping):
            declared.setdefault(str(d.get("owner_fq") or ""), set()).add(str(d.get("name") or ""))
    has_ctor = {str(d.get("owner_fq") or "") for d in (getattr(pf, "constructor_decls", None) or ())
                if isinstance(d, Mapping)}
    declared_types = {str(fq) for fq in (getattr(pf, "classes_fq", None) or ())}

    def method(owner: str, name: str, params: List[str], returns: str, static: bool = False) -> None:
        if not name or name in declared.get(owner, ()):
            return
        declared.setdefault(owner, set()).add(name)
        methods.append({
            "owner_fq": owner, "name": name, "param_count": len(params), "is_vararg": False,
            "is_static": static, "is_private": False, "is_default": False, "is_abstract": False,
            "param_types": list(params), "type_params": [], "return_type": returns, "annotations": [],
            "generated": "lombok",
        })

    def cap(name: str) -> str:
        return name[:1].upper() + name[1:]

    for rec in records:
        if not isinstance(rec, Mapping):
            continue
        owner = str(rec.get("owner_fq") or "")
        simple = str(rec.get("simple_name") or owner.rsplit(".", 1)[-1])
        if not owner:
            continue
        anns = {str(a) for a in (rec.get("annotations") or [])}
        fields = [f for f in (rec.get("fields") or []) if isinstance(f, Mapping) and f.get("name")]
        instance = [f for f in fields if not f.get("is_static")]

        for f in instance:
            name, ftype = str(f["name"]), str(f.get("type") or "")
            fanns = {str(a) for a in (f.get("annotations") or [])}
            is_bool = ftype == "boolean"
            stem = name[2:] if is_bool and len(name) > 2 and name.startswith("is") and name[2].isupper() else name
            if "Getter:NONE" not in fanns and ("Getter" in fanns or anns & {"Getter", "Data", "Value"}):
                method(owner, ("is" if is_bool else "get") + cap(stem), [], ftype)
            if "Setter:NONE" not in fanns and not f.get("is_final") and (
                    "Setter" in fanns or (anns & {"Setter", "Data"} and "Value" not in anns)):
                method(owner, "set" + cap(stem), [ftype], "void")

        all_args = [str(f.get("type") or "") for f in instance if not (f.get("is_final") and f.get("has_init"))]
        required = [str(f.get("type") or "") for f in instance
                    if not f.get("has_init") and (f.get("is_final") or "NonNull" in (f.get("annotations") or []))]
        wanted: List[List[str]] = []
        if "NoArgsConstructor" in anns:
            wanted.append([])
        if "AllArgsConstructor" in anns:
            wanted.append(all_args)
        if "RequiredArgsConstructor" in anns:
            wanted.append(required)
        if owner not in has_ctor and not any(a in anns for a in _LOMBOK_CTOR_ANNOTATIONS):
            if anns & {"Builder", "Value"}:
                wanted.append(all_args)
            elif "Data" in anns:
                wanted.append(required)
        seen: set = set()
        for params in wanted:
            if tuple(params) in seen:
                continue
            seen.add(tuple(params))
            ctors.append({
                "owner_fq": owner, "name": "<init>", "param_count": len(params), "is_vararg": False,
                "is_private": False, "param_types": list(params), "type_params": [], "generated": "lombok",
            })

        if "Builder" in anns:
            builder_simple = simple + "Builder"
            builder_fq = owner + "." + builder_simple
            method(owner, "builder", [], builder_simple, static=True)
            if builder_fq not in declared_types:
                types.append(builder_fq)
            for f in instance:
                if not (f.get("is_final") and f.get("has_init")):
                    method(builder_fq, str(f["name"]), [str(f.get("type") or "")], builder_simple)
            method(builder_fq, "build", [], simple)
    return methods, ctors, types


def _add_foreign_declarations(idx: _Index, view: Any) -> None:
    """Recorded gap (Java <-> Kotlin): register the Kotlin declarations Java can see
    (analyzer/kotlin/kotlin_jvm_view.py) as types, methods and constructors of this index, so a Java call
    of one resolves by the ordinary rules. Each keeps its Kotlin symbol id and `.kt` file.

    A Kotlin method's parameter types are Kotlin's and are not compared with Java argument types: its
    signature key is one `?` per parameter, so same-arity overloads stay AMBIGUOUS instead of being picked
    by a type that cannot be compared. A name declared in both languages is not one identity
    (`type_files` holds both files), as for any type declared twice."""
    if not isinstance(view, Mapping):
        return
    for file_id, info in (view.get("files") or {}).items():
        if not isinstance(info, Mapping):
            continue
        idx.file_pkg.setdefault(str(file_id), str(info.get("package") or ""))
        idx.file_type_imports.setdefault(str(file_id), {str(k): str(v) for k, v in (info.get("imports") or {}).items()})
        idx.file_static_imports.setdefault(str(file_id), {})
        idx.file_wildcard_imports.setdefault(str(file_id), [])
        idx.file_static_wildcards.setdefault(str(file_id), [])
    for t in view.get("types") or ():
        if not isinstance(t, Mapping):
            continue
        fq, file_id = str(t.get("fq") or ""), str(t.get("file") or "")
        if not fq or not file_id:
            continue
        idx.type_files.setdefault(fq, set()).add(file_id)
        idx.type_file_by_fq.setdefault(fq, file_id)
        idx.real_type_fqs.add(fq)
        idx.foreign_types.add(fq)
        pkg, _, simple = fq.rpartition(".")
        if pkg and pkg == idx.file_pkg.get(file_id, ""):
            idx.internal_packages.add(pkg)
            idx.decl_fq_by_top_level_simple_name.setdefault((pkg, simple), fq)
    for m in view.get("methods") or ():
        if not isinstance(m, Mapping):
            continue
        owner, name, file_id, symbol = (str(m.get(k) or "") for k in ("owner_fq", "name", "file", "symbol"))
        if not owner or not name or not file_id or not symbol or owner not in idx.foreign_types:
            continue
        n = int(m.get("param_count") or 0)
        is_vararg = bool(m.get("is_vararg"))
        param_types = tuple("?" for _ in range(n))
        key = (owner, name, file_id, param_types, is_vararg)
        if key in idx.symbol_override:
            continue
        idx.symbol_override[key] = symbol
        idx.foreign_members.add(symbol)
        idx.class_methods.setdefault(owner, {}).setdefault(name, []).append((file_id, n, is_vararg, param_types, False))
        idx.iface_decls.setdefault(owner, {}).setdefault(name, []).append(
            (file_id, n, is_vararg, param_types, False, bool(m.get("is_static")), None, None))
        ret = str(m.get("return_type") or "").strip().rstrip("?")
        if ret and ret not in ("Unit", "Nothing"):
            idx.returns_by_symbol.setdefault(symbol, (ret, owner, file_id))
    for c in view.get("constructors") or ():
        if not isinstance(c, Mapping):
            continue
        owner, file_id, symbol = (str(c.get(k) or "") for k in ("owner_fq", "file", "symbol"))
        if not owner or not file_id or not symbol or owner not in idx.foreign_types:
            continue
        key = (owner, "<init>", file_id, None, True)
        if key in idx.symbol_override:
            continue
        idx.symbol_override[key] = symbol
        idx.foreign_members.add(symbol)
        # the Kotlin facts do not list constructor parameters: one constructor of any arity
        idx.ctor_decls.setdefault(owner, []).append((file_id, 0, True, None, False))
    for i in view.get("instances") or ():
        if isinstance(i, Mapping) and i.get("owner_fq") and i.get("field") and str(i.get("type_fq") or "") in idx.foreign_types:
            idx.foreign_instances[(str(i["owner_fq"]), str(i["field"]))] = str(i["type_fq"])


def _build_index(parse_cache: Mapping[str, Any], jvm_view: Any = None) -> _Index:
    idx = _Index()

    for file_id, pf in parse_cache.items():
        if str(getattr(pf, "parse_status", "") or "") not in ("ok", "warn"):
            continue

        pkg = str(getattr(pf, "package", None) or "")
        idx.file_pkg[file_id] = pkg
        if pkg:
            idx.internal_packages.add(pkg)

        decls = list(getattr(pf, "method_decls", None) or ())
        decls += list(getattr(pf, "local_method_decls", None) or ())
        lombok_methods, lombok_ctors, lombok_types = _lombok_generated(pf)
        decls += lombok_methods
        ctor_decls = list(getattr(pf, "constructor_decls", None) or ()) + lombok_ctors
        namer = JavaMemberNamer(decls + ctor_decls)
        idx.namers[file_id] = namer
        for decl in decls:
            if not isinstance(decl, Mapping):
                continue
            owner_fq = str(decl.get("owner_fq") or "")
            name = str(decl.get("name") or "")
            if not owner_fq or not name:
                continue
            param_count = decl.get("param_count")
            param_count = int(param_count) if isinstance(param_count, (int, float)) else 0
            is_vararg = bool(decl.get("is_vararg"))
            # PVIZ-219: a written-signature collision indexes its solver-fq
            # types, so the colliding declarations keep distinct keys.
            raw_types = namer.effective_param_types(owner_fq, name, decl.get("param_types"), decl.get("param_types_fq"))
            param_types = (
                tuple(_strip_type_args(str(t)) for t in raw_types)
                if isinstance(raw_types, list) and len(raw_types) == param_count
                else None
            )

            tps = decl.get("type_params")
            if isinstance(tps, list):
                idx.decl_type_params[(owner_fq, name, file_id, param_types, is_vararg)] = frozenset(
                    str(t) for t in tps if t
                )

            idx.decl_member_names.setdefault(
                (owner_fq, name, file_id, param_types, is_vararg),
                namer.member(owner_fq, name, decl.get("param_types"), decl.get("param_types_fq")),
            )

            bucket = idx.class_methods.setdefault(owner_fq, {})
            bucket.setdefault(name, []).append(
                (file_id, param_count, is_vararg, param_types, bool(decl.get("is_private")))
            )
            _ret = decl.get("return_type")
            if isinstance(_ret, str) and _ret and _ret != "void":
                idx.returns_by_symbol.setdefault(
                    _member_symbol(idx, owner_fq, name, file_id, param_types, is_vararg), (_ret, owner_fq, file_id))
            if decl.get("generated"):
                idx.generated_members.add(_member_symbol(idx, owner_fq, name, file_id, param_types, is_vararg))
            has_flags = "is_default" in decl and "is_abstract" in decl
            idx.iface_decls.setdefault(owner_fq, {}).setdefault(name, []).append((
                file_id, param_count, is_vararg, param_types, bool(decl.get("is_private")),
                bool(decl.get("is_static")),
                bool(decl.get("is_default")) if has_flags else None,
                bool(decl.get("is_abstract")) if has_flags else None,
            ))

        # Phase 4 audit G1: declared constructors, indexed like methods (same signature keys and names).
        for decl in ctor_decls:
            if not isinstance(decl, Mapping) or not str(decl.get("owner_fq") or ""):
                continue
            owner_fq = str(decl.get("owner_fq"))
            param_count = decl.get("param_count")
            param_count = int(param_count) if isinstance(param_count, (int, float)) else 0
            is_vararg = bool(decl.get("is_vararg"))
            raw_types = namer.effective_param_types(owner_fq, "<init>", decl.get("param_types"), decl.get("param_types_fq"))
            param_types = (
                tuple(_strip_type_args(str(t)) for t in raw_types)
                if isinstance(raw_types, list) and len(raw_types) == param_count
                else None
            )
            tps = decl.get("type_params")
            if isinstance(tps, list):
                idx.decl_type_params[(owner_fq, "<init>", file_id, param_types, is_vararg)] = frozenset(
                    str(t) for t in tps if t
                )
            idx.decl_member_names.setdefault(
                (owner_fq, "<init>", file_id, param_types, is_vararg),
                namer.member(owner_fq, "<init>", decl.get("param_types"), decl.get("param_types_fq")),
            )
            idx.ctor_decls.setdefault(owner_fq, []).append(
                (file_id, param_count, is_vararg, param_types, bool(decl.get("is_private")))
            )
            if decl.get("generated"):
                idx.generated_members.add(_member_symbol(idx, owner_fq, "<init>", file_id, param_types, is_vararg))

        for rec in getattr(pf, "type_interfaces", None) or ():
            if isinstance(rec, Mapping) and str(rec.get("owner_fq") or ""):
                idx.type_iface_records.setdefault(str(rec.get("owner_fq")), []).append((file_id, rec))
        comps = getattr(pf, "record_components", None) or ()
        if comps:
            idx.file_record_components[file_id] = {str(c) for c in comps}

        for lt in getattr(pf, "local_types", None) or ():
            if not isinstance(lt, Mapping):
                continue
            fq = str(lt.get("fq") or "")
            if not fq:
                continue
            idx.local_types.setdefault(fq, lt)
            idx.type_files.setdefault(fq, set()).add(file_id)
            qn = str(lt.get("qualname_fq") or "")
            if qn:
                idx.local_qualname_fqs.add(qn)
            simple = str(lt.get("simple_name") or "")
            if simple and str(lt.get("owner_kind") or "") == "local":
                idx.local_simple_names_by_file.setdefault(file_id, set()).add(simple)
                encl_fq = str(lt.get("lexical_enclosing_fq") or "")
                ckey, dup = _scope_callable_key(
                    namer, encl_fq, str(lt.get("lexical_enclosing_callable") or ""),
                    lt.get("lexical_enclosing_callable_param_types"),
                    lt.get("lexical_enclosing_callable_param_types_fq"),
                )
                scope_key = (file_id, encl_fq, ckey or "")
                if dup:
                    idx.duplicate_scope_keys.add(scope_key)
                idx.local_names_by_scope.setdefault(scope_key, {}).setdefault(simple, set()).add(fq)

        for jt in getattr(pf, "jdk_type_methods", None) or ():
            if isinstance(jt, Mapping) and jt.get("fq"):
                idx.jdk_methods[str(jt["fq"])] = {str(m) for m in jt.get("methods") or ()}
        sups = list(getattr(pf, "class_supertypes", None) or ())
        sups += list(getattr(pf, "local_class_supertypes", None) or ())
        for sup in sups:
            if not isinstance(sup, Mapping):
                continue
            owner_fq = str(sup.get("owner_fq") or "")
            if not owner_fq:
                continue
            idx.super_evidence.setdefault(owner_fq, []).append((file_id, sup))

            # Legacy one-hop view (kept for compatibility; resolution uses
            # _superclass_of).
            ext_fq = [str(x) for x in (sup.get("extends_fq") or []) if str(x)]
            if ext_fq:
                idx.class_supertype.setdefault(owner_fq, ext_fq[0])

        # Top-level declared classes (no "." in the simple name) are indexed
        # for ClassName.staticMethod()-style same-package resolution. Nested
        # classes are intentionally excluded: a bare simple_name receiver
        # cannot durably disambiguate between two different outer classes'
        # same-named inner classes in the same package.
        classes = getattr(pf, "classes", None) or ()
        classes_fq = list(getattr(pf, "classes_fq", None) or ()) + lombok_types
        fq_by_simple: Dict[str, str] = {}
        for fq in classes_fq:
            fq_s = str(fq)
            simple = fq_s.rsplit(".", 1)[-1]
            fq_by_simple.setdefault(simple, fq_s)

        for c in classes:
            c_s = str(c)
            if "." in c_s or not c_s:
                continue
            fq = fq_by_simple.get(c_s) or (f"{pkg}.{c_s}" if pkg else None)
            if fq and pkg:
                idx.decl_fq_by_top_level_simple_name.setdefault((pkg, c_s), fq)

        for fq in classes_fq:
            fq_s = str(fq)
            if fq_s:
                idx.type_file_by_fq.setdefault(fq_s, file_id)
                idx.type_files.setdefault(fq_s, set()).add(file_id)
                idx.real_type_fqs.add(fq_s)

        hints = getattr(pf, "producer_hints", None) or ()
        if hints:
            idx.producer_hints_by_file[file_id] = [h for h in hints if isinstance(h, Mapping)]

        binds = getattr(pf, "receiver_binds", None) or ()
        if binds:
            idx.receiver_binds_by_file[file_id] = [b for b in binds if isinstance(b, Mapping)]

        type_imap: Dict[str, str] = {}
        static_imap: Dict[str, str] = {}
        wildcards: List[str] = []
        static_wildcards: List[str] = []
        for imp in getattr(pf, "imports", None) or ():
            target = str(getattr(imp, "target", "") or "")
            is_wildcard = bool(getattr(imp, "is_wildcard", False))
            is_static = bool(getattr(imp, "is_static", False))
            if target and is_wildcard and not is_static:
                wildcards.append(target[:-2] if target.endswith(".*") else target)
            if target and is_wildcard and is_static:
                static_wildcards.append(target[:-2] if target.endswith(".*") else target)
            if not target or is_wildcard:
                continue

            if is_static:
                owner_fq, _, bare_name = target.rpartition(".")
                if owner_fq and bare_name:
                    static_imap[bare_name] = owner_fq
            else:
                simple = target.rsplit(".", 1)[-1]
                if simple:
                    type_imap[simple] = target

        idx.file_type_imports[file_id] = type_imap
        idx.file_static_imports[file_id] = static_imap
        idx.file_wildcard_imports[file_id] = wildcards
        idx.file_static_wildcards[file_id] = static_wildcards

    _add_foreign_declarations(idx, jvm_view)

    # PVIZ-203 (PASS-74): member types per real enclosing type.
    for fq in idx.real_type_fqs:
        outer, _, simple = fq.rpartition(".")
        if outer in idx.real_type_fqs and simple:
            idx.member_type_names.setdefault(outer, set()).add(simple)
            idx.member_type_simple_names.add(simple)
    return idx


def _member_symbol(idx: _Index, owner_fq: str, name: str, file_id: str, param_types: Any, is_vararg: bool) -> str:
    """PVIZ-191 (PASS-74): symbol id of one indexed declaration
    (`class_methods` / `iface_decls` entry)."""
    foreign = idx.symbol_override.get((owner_fq, name, file_id, param_types, is_vararg))
    if foreign:
        return foreign      # a Kotlin declaration: the id the Kotlin call graph gives it
    member = idx.decl_member_names.get((owner_fq, name, file_id, param_types, is_vararg), name)
    return make_symbol_id(file_id, name=f"{owner_fq}.{member}")


def _decl_symbol(idx: _Index, owner_fq: str, name: str, decl: Sequence[Any]) -> str:
    return _member_symbol(idx, owner_fq, name, decl[0], decl[3], decl[2])


def _caller_member_name(idx: _Index, file_id: str, rec: Mapping[str, Any]) -> str:
    """PVIZ-191 (PASS-74): symbol name of a call record's caller (after
    `<owner>.`): signature-qualified when the caller is overloaded."""
    owner_fq = str(rec.get("caller_owner_fq") or "")
    name = str(rec.get("caller_name") or "")
    namer = idx.namers.get(file_id)
    if namer is None:
        return name
    return namer.member(owner_fq, name, rec.get("caller_param_types"), rec.get("caller_param_types_fq"))


def _legacy_symbol(symbol: Optional[str]) -> Optional[str]:
    """PVIZ-191 (PASS-74): `<file>#p.C.m(String)` -> `<file>#p.C.m`."""
    if not symbol or not symbol.endswith(")"):
        return symbol
    head, sep, member = symbol.rpartition("#")
    return f"{head}{sep}{member.split('(', 1)[0]}" if "(" in member else symbol


def _rec_callable_key(idx: "_Index", file_id: str, rec: Mapping[str, Any]) -> Optional[str]:
    """PVIZ-238 (PASS-92): the call record's caller scope key (see
    `_scope_callable_key`)."""
    return _scope_callable_key(
        idx.namers.get(file_id), str(rec.get("caller_owner_fq") or ""), str(rec.get("caller_name") or "") or None,
        rec.get("caller_param_types"), rec.get("caller_param_types_fq"),
    )[0]


# ---------------------------------------------------------------------------
# PVIZ-046 (PASS-33): structurally-known internal superclass chain.
# ---------------------------------------------------------------------------

def _is_synthetic_owner(idx: _Index, owner_fq: str) -> bool:
    return owner_fq in idx.local_types


def _exact_declared(idx: _Index, fq: str, *, locals_invisible: bool = False) -> Optional[bool]:
    """True: exactly one internal declaration; False: not declared
    internally; None: declared but identity not exact (several files, or
    collides with a local class's misleading `Outer.L` qualname).
    `locals_invisible` (PVIZ-049, PASS-64): the caller proved no local
    class of that simple name is visible at the reference site, so a
    local's qualname cannot make a real member type non-exact there."""
    files = idx.type_files.get(fq)
    if fq in idx.local_qualname_fqs and not _is_synthetic_owner(idx, fq) and not locals_invisible:
        return None
    if _is_synthetic_owner(idx, fq) and fq in idx.real_type_fqs:
        return None  # e.g. a real class literally named `Outer$1`
    if not files:
        return False
    return True if len(files) == 1 else None


def _lexical_scopes(idx: _Index, file_id: str, owner_fq: str) -> List[str]:
    """Type fqs whose member types are in scope where `owner_fq`'s extends
    clause is written, innermost first: the types lexically enclosing it
    (NOT the owner itself). Synthetic owners follow their recorded lexical
    enclosing owner; member owners strip trailing nested-name segments
    (never past the package)."""
    out: List[str] = []
    pkg = idx.file_pkg.get(file_id, "")
    cur = owner_fq
    for _ in range(_MAX_CHAIN_DEPTH):
        lt = idx.local_types.get(cur)
        if lt is not None:
            cur = str(lt.get("lexical_enclosing_fq") or "")
            if not cur:
                break
            out.append(cur)
            continue
        rel = cur[len(pkg) + 1:] if pkg and cur.startswith(pkg + ".") else cur
        if "." not in rel:
            break
        cur = cur.rsplit(".", 1)[0]
        out.append(cur)
    return out


def _local_scope_chain(idx: _Index, file_id: str, owner_fq: str, callable_name: Optional[str]) -> List[Tuple[str, str, str]]:
    """PVIZ-049 (PASS-64): `local_names_by_scope` keys whose local classes
    are lexically visible from inside `callable_name` of `owner_fq`
    (callable None: from `owner_fq`'s own body, outside any of its
    callables), innermost first. A local/anonymous owner continues at its
    recorded enclosing callable; a member type continues at its enclosing
    type (outside any callable). `callable_name` is a `_scope_callable_key`
    (PVIZ-191, PASS-74: name + written signature), so overloads no longer
    share one scope."""
    out: List[Tuple[str, str, str]] = []
    if callable_name:
        out.append((file_id, owner_fq, callable_name))
    pkg = idx.file_pkg.get(file_id, "")
    cur = owner_fq
    for _ in range(_MAX_CHAIN_DEPTH):
        lt = idx.local_types.get(cur)
        if lt is not None:
            encl = str(lt.get("lexical_enclosing_fq") or "")
            if not encl:
                break
            out.append((
                file_id, encl,
                _scope_callable_key(
                    idx.namers.get(file_id), encl, str(lt.get("lexical_enclosing_callable") or ""),
                    lt.get("lexical_enclosing_callable_param_types"),
                    lt.get("lexical_enclosing_callable_param_types_fq"),
                )[0] or "",
            ))
            cur = encl
            continue
        rel = cur[len(pkg) + 1:] if pkg and cur.startswith(pkg + ".") else cur
        if "." not in rel:
            break
        cur = cur.rsplit(".", 1)[0]
    return out


def _outer_type_candidate(idx: _Index, file_id: str, owner_fq: str, simple: str) -> bool:
    """`simple` could also name a non-local type at a site inside
    `owner_fq` (member type of an enclosing/super type, import, same
    package, on-demand import, java.lang)."""
    if simple in idx.file_type_imports.get(file_id, {}) or idx.file_wildcard_imports.get(file_id):
        return True
    pkg = idx.file_pkg.get(file_id, "")
    if pkg and (pkg, simple) in idx.decl_fq_by_top_level_simple_name:
        return True
    if (f"{pkg}.{simple}" if pkg else simple) in idx.type_files or simple in _JAVA_LANG_NAMES:
        return True
    # Member types of the owner and its lexically enclosing types, declared
    # or (PVIZ-203, PASS-74) inherited from their internal supertypes.
    for scope in [owner_fq] + _lexical_scopes(idx, file_id, owner_fq):
        if f"{scope}.{simple}" in idx.type_files:
            return True
        if simple in idx.member_type_simple_names:
            inherited = _inherited_member_type_names(idx, scope)
            if inherited is None or simple in inherited:
                return True
    return False


def _structural_parents(idx: _Index, fq: str) -> Tuple[List[str], bool]:
    """PVIZ-203 (PASS-74): direct internal supertypes of `fq` from parser
    evidence ONLY -- the type solver's (uncontradicted) extends / creation /
    superinterface fqs, never `_resolve_type_name`, whose local-type check
    calls back here. Returns (exact internal parents, complete): complete is
    False when some written supertype has no usable solver fq (it may be an
    internal type with member types). External solver fqs contribute no
    internal member types."""
    parents: List[str] = []
    complete = True

    def _take(fq_s: str, raw: str, file_id: str) -> None:
        nonlocal complete
        raw = _strip_type_args(raw)
        if fq_s and raw and _solver_fq_contradicted(idx, file_id, fq, raw, fq_s):
            fq_s = ""
        if fq_s:
            if fq_s in idx.local_qualname_fqs or _exact_declared(idx, fq_s) is None:
                complete = False
            elif fq_s in idx.type_files:
                parents.append(fq_s)
        elif raw and raw not in ("Object", "java.lang.Object") and not _written_type_is_external(idx, file_id, raw):
            complete = False

    sups = idx.super_evidence.get(fq) or []
    if len(sups) > 1:
        return [], False
    for file_id, sup in sups:
        if bool(sup.get("shadowed_by_local_type")):
            complete = False
            continue
        ext_fq = [str(x) for x in (sup.get("extends_fq") or []) if str(x)]
        ext_raw = [str(x) for x in (sup.get("extends_raw") or []) if str(x)]
        if _is_synthetic_owner(idx, fq) and str(sup.get("creation_kind") or "") not in ("", "class"):
            _take(str(sup.get("creation_fq") or ""), ext_raw[0] if ext_raw else "", file_id)
        elif ext_fq or ext_raw:
            _take(ext_fq[0] if ext_fq else "", ext_raw[0] if ext_raw else "", file_id)
    recs = idx.type_iface_records.get(fq) or []
    if len(recs) > 1:
        return parents, False
    for file_id, rec in recs:
        for ent in rec.get("superinterfaces") or ():
            if isinstance(ent, Mapping):
                _take(str(ent.get("fq") or ""), str(ent.get("raw") or ""), file_id)
            else:
                complete = False
    return parents, complete


def _written_type_is_external(idx: _Index, file_id: str, raw: str) -> bool:
    """A written supertype name provably denotes a type outside the
    analyzed tree: its first segment is single-type-imported from (or it is
    fully qualified in) a non-internal package and no internal declaration
    has that name. (An external supertype's own member types are not
    modeled.)"""
    first, _, rest = raw.partition(".")
    imported = idx.file_type_imports.get(file_id, {}).get(first)
    target = (f"{imported}.{rest}" if rest else imported) if imported else (raw if rest and first[:1].islower() else "")
    if not target or _exact_declared(idx, target) is not False:
        return False
    pkg = (imported or raw).rpartition(".")[0]
    return pkg not in idx.internal_packages


def _inherited_member_type_names(idx: _Index, fq: str) -> Optional[frozenset]:
    """PVIZ-203 (PASS-74): simple names of member types `fq` inherits from
    its internal supertypes (transitively, cycle-safe, memoized), or None
    when some ancestor is not structurally known -- the caller then treats
    any name that is a member type somewhere as a competitor."""
    if fq in idx.inherited_member_memo:
        return idx.inherited_member_memo[fq]
    names: set = set()
    complete = True
    seen = {fq}
    stack = [fq]
    while stack:
        cur = stack.pop()
        parents, ok = _structural_parents(idx, cur)
        complete = complete and ok
        for par in parents:
            if par in seen:
                continue
            seen.add(par)
            names |= idx.member_type_names.get(par, set())
            stack.append(par)
        if len(seen) > _MAX_INTERFACES:
            complete = False
            break
    result = frozenset(names) if complete else None
    idx.inherited_member_memo[fq] = result
    return result


def _local_type_decision(
    idx: _Index, file_id: str, owner_fq: str, callable_name: Optional[str], simple: str,
) -> Tuple[str, Optional[str]]:
    """PVIZ-049 (PASS-64): how a simple type name written inside
    `callable_name` of `owner_fq` relates to LOCAL classes:
      ("none", None)    -- no local class of that name is visible here
      ("local", fq)     -- exactly one visible local class and no other
                           type the name could denote (so declaration order,
                           which the parser does not report, cannot matter)
      ("blocked", None) -- a visible local class may shadow another type,
                           or several visible locals share the name
    Before PASS-64 any local class of that name ANYWHERE in the file
    blocked the name file-wide."""
    if simple not in idx.local_simple_names_by_file.get(file_id, ()):
        return "none", None
    visible: set = set()
    duplicate = False
    for key in _local_scope_chain(idx, file_id, owner_fq, callable_name):
        hit = idx.local_names_by_scope.get(key, {}).get(simple, set())
        visible |= hit
        duplicate = duplicate or (bool(hit) and key in idx.duplicate_scope_keys)
    if not visible:
        return "none", None
    if len(visible) == 1 and not duplicate:
        fq = next(iter(visible))
        if _exact_declared(idx, fq) is True and not _outer_type_candidate(idx, file_id, owner_fq, simple):
            return "local", fq
    return "blocked", None


def _resolve_type_name(
    idx: _Index, file_id: str, owner_fq: str, raw: str, callable_name: Optional[str] = None,
    *, in_body: bool = False,
) -> Tuple[str, Optional[str], str]:
    """Resolve an unsolved `extends` type name written in `file_id` using
    Java's scoping order: enclosing member types > single-type import >
    same package > on-demand imports. The first tier with any candidate
    decides; anything not exactly one internal declared class stops.

    `in_body`: the name is written INSIDE `owner_fq` (a return type, a field or variable type), where
    the owner's own member types are in scope too and come first. They are not in scope in its
    `extends` clause, which is what this function was written for; without them a method returning its
    own nested type (`Builder builder()`) had an unknown result type and broke every chained call."""
    first, _, rest = raw.partition(".")

    def _qualify(base: str) -> str:
        return f"{base}.{rest}" if rest else base

    # 0. PVIZ-049 (PASS-64): local classes visible where the reference is
    # written (the owner's own declaration site).
    local_state, local_fq = _local_type_decision(idx, file_id, owner_fq, callable_name, first)
    if local_state == "local" and local_fq and not rest:
        return _SUPER_INTERNAL, local_fq, "lexical_scope"
    if local_state != "none":
        return _SUPER_STOP, None, "ambiguous_superclass_identity"
    locals_invisible = True

    def _decide(fq: str, detail: str) -> Tuple[str, Optional[str], str]:
        exact = _exact_declared(idx, fq, locals_invisible=locals_invisible)
        if exact is True:
            return _SUPER_INTERNAL, fq, detail
        if exact is None:
            return _SUPER_STOP, None, "ambiguous_superclass_identity"
        return _SUPER_STOP, None, "unresolved_superclass"

    # 1. member types of lexically enclosing types (a local class's
    # member-looking qualname is no candidate: none is visible here).
    for scope in ([owner_fq] if in_body and owner_fq else []) + _lexical_scopes(idx, file_id, owner_fq):
        cand = f"{scope}.{first}"
        if cand in idx.type_files:
            return _decide(_qualify(cand), "enclosing_member_type")
        if in_body:
            # a member type the class INHERITS is in scope in its body like its own (`Node` in
            # `Tree extends Graph`, where Graph declares `static class Node`): nearest superclass first
            for anc in _superclass_chain(idx, scope)[0][1:]:
                cand = f"{anc}.{first}"
                if cand in idx.type_files:
                    return _decide(_qualify(cand), "inherited_member_type")

    # 2. single-type import.
    imported = idx.file_type_imports.get(file_id, {}).get(first)
    if imported:
        if imported.rpartition(".")[0] not in idx.internal_packages and _exact_declared(idx, imported) is False:
            return _SUPER_STOP, None, "external_superclass"
        return _decide(_qualify(imported), "single_type_import")

    # 3. same package.
    pkg = idx.file_pkg.get(file_id, "")
    same_pkg = f"{pkg}.{first}" if pkg else first
    if same_pkg in idx.type_files:
        return _decide(_qualify(same_pkg), "same_package")

    # 4. on-demand imports (java.lang.* is implicit and never internal).
    cands = sorted({
        f"{w}.{first}" for w in idx.file_wildcard_imports.get(file_id, ()) if f"{w}.{first}" in idx.type_files
    })
    if len(cands) == 1:
        return _decide(_qualify(cands[0]), "on_demand_import")
    if len(cands) > 1:
        return _SUPER_STOP, None, "ambiguous_superclass_identity"

    # 5. a fully-qualified name written in source.
    if rest and raw in idx.type_files:
        return _decide(raw, "fully_qualified")
    return _SUPER_STOP, None, "unresolved_superclass"


def _solver_fq_contradicted(idx: _Index, file_id: str, owner_fq: str, raw: str, fq: str) -> bool:
    """PASS-43: the JavaParser solver binds a simple name whose single-type
    import it cannot resolve (an external library type) to a same-package
    type of that simple name. A solver fq is rejected when the written name
    is decided by a higher Java scoping tier that names something else: an
    enclosing member type, else a single-type import."""
    raw = _strip_type_args(raw)
    if not raw:
        return False
    first, _, rest = raw.partition(".")
    for scope in _lexical_scopes(idx, file_id, owner_fq):
        cand = f"{scope}.{first}"
        if cand in idx.type_files or cand in idx.local_qualname_fqs:
            return fq != (f"{cand}.{rest}" if rest else cand)
    imported = idx.file_type_imports.get(file_id, {}).get(first)
    if imported:
        return fq != (f"{imported}.{rest}" if rest else imported)
    return False


def _superclass_of(idx: _Index, owner_fq: str) -> Tuple[str, Optional[str], str]:
    """One superclass step: (status, parent_fq, detail)."""
    memo = idx.super_memo.get(owner_fq)
    if memo is not None:
        return memo

    def _done(r: Tuple[str, Optional[str], str]) -> Tuple[str, Optional[str], str]:
        idx.super_memo[owner_fq] = r
        return r

    if _exact_declared(idx, owner_fq) is not True:
        return _done((_SUPER_STOP, None, "owner_identity_not_exact"))

    evidence = idx.super_evidence.get(owner_fq) or []
    if not evidence:
        return _done((_SUPER_NONE, None, "no_extends"))
    if len(evidence) > 1:
        return _done((_SUPER_STOP, None, "ambiguous_superclass_identity"))
    file_id, sup = evidence[0]

    if _is_synthetic_owner(idx, owner_fq):
        if bool(sup.get("shadowed_by_local_type")):
            # PVIZ-049 (PASS-64): the written name denotes a local class.
            # Accept it only when the lexical scope chain proves exactly
            # one visible local class (no competing type) and the solver,
            # if it bound the name, agrees.
            raw0 = _strip_type_args(str((sup.get("extends_raw") or [""])[0] or ""))
            fq0 = str((sup.get("extends_fq") or [""])[0] or "")
            state, local_fq = _local_type_decision(idx, file_id, owner_fq, None, raw0) if raw0 else ("none", None)
            if state == "local" and local_fq and (not fq0 or fq0 == local_fq):
                return _done((_SUPER_INTERNAL, local_fq, "lexical_scope"))
            return _done((_SUPER_STOP, None, "local_type_superclass"))
        if str(sup.get("creation_kind") or "") != "class":
            # `new Iface() {...}`: the superclass is java.lang.Object when the
            # creation type is exactly an internal interface (PVIZ-132, which
            # then becomes the body's single superinterface); anything else
            # (external/unsolved/non-interface) stops inference.
            iface, _detail = _anonymous_creation_interface(idx, owner_fq)
            if iface:
                return _done((_SUPER_NONE, None, "anonymous_interface_creation"))
            return _done((_SUPER_STOP, None, "anonymous_supertype_not_a_known_class"))

    ext_fq = [str(x) for x in (sup.get("extends_fq") or []) if str(x)]
    ext_raw = [str(x) for x in (sup.get("extends_raw") or []) if str(x)]
    if not ext_fq and not ext_raw:
        return _done((_SUPER_NONE, None, "no_extends"))

    if ext_fq and ext_raw and _solver_fq_contradicted(idx, file_id, owner_fq, ext_raw[0], ext_fq[0]):
        if _is_synthetic_owner(idx, owner_fq):
            # the solver's creation kind is not trustworthy either
            return _done((_SUPER_STOP, None, "anonymous_supertype_not_a_known_class"))
        ext_fq = []  # decided by the written name's scoping below
    if ext_fq:
        fq = ext_fq[0]
        if fq == "java.lang.Object":
            return _done((_SUPER_NONE, None, "object"))
        exact = _exact_declared(idx, fq)
        if exact is True:
            return _done((_SUPER_INTERNAL, fq, "type_solver"))
        if exact is None:
            return _done((_SUPER_STOP, None, "ambiguous_superclass_identity"))
        return _done((_SUPER_STOP, None, "external_superclass"))

    raw = _strip_type_args(ext_raw[0])
    if raw in ("Object", "java.lang.Object"):
        return _done((_SUPER_NONE, None, "object"))
    return _done(_resolve_type_name(idx, file_id, owner_fq, raw))


def java_superclass_resolver(parse_cache: Mapping[str, Any]):
    """PVIZ-111 (PASS-43): the call graph's one-step superclass resolution
    (`_superclass_of`: type-solver fq, else Java scoping of the raw name;
    exact internal identity only) for other Java consumers -- the
    method-ownership adapter must not keep a second, divergent rule set.
    Returns `resolve(owner_fq) -> (parent_fq or None, detail, written)`:
    parent_fq is set only for an exactly-known internal superclass; detail
    is the resolution ("type_solver", "single_type_import", ...) or why
    there is none ("object"/"no_extends" = implicit Object; anything else =
    the superclass is external/unresolved/ambiguous); written is parent_fq,
    else the uncontradicted solver fq, else the name as written (audit
    text only, never an identity)."""
    idx = _build_index(parse_cache)

    def resolve(owner_fq: str) -> Tuple[Optional[str], str, str]:
        status, parent, detail = _superclass_of(idx, owner_fq)
        if status == _SUPER_INTERNAL and parent:
            return parent, detail, parent
        written = ""
        evidence = idx.super_evidence.get(owner_fq) or []
        if evidence:
            file_id, sup = evidence[0]
            ext_fq = [str(x) for x in (sup.get("extends_fq") or []) if str(x)]
            ext_raw = [str(x) for x in (sup.get("extends_raw") or []) if str(x)]
            if ext_fq and not (ext_raw and _solver_fq_contradicted(idx, file_id, owner_fq, ext_raw[0], ext_fq[0])):
                written = ext_fq[0]
            elif ext_raw:
                written = _strip_type_args(ext_raw[0])
        return None, detail, written

    return resolve


def java_override_evidence_resolver(parse_cache: Mapping[str, Any]):
    """PVIZ-153 (PASS-51): evidence class for an `@Override` method --
    does the analyzed INTERNAL ancestry of its owner (the exact superclass
    chain plus the exact internal superinterface closure, the same walks
    the call graph uses) declare a same-name member with a compatible
    parameter count? Returns `evidence(owner_fq, name, param_count)`:

      internal_member     -- an internal ancestor declares a candidate
      incomplete_ancestry -- none found and the ancestry is not fully
                             known (external / unresolved / ambiguous
                             superclass or superinterface, inexact owner)
      no_internal_member  -- none found in a complete internal ancestry
                             (the overridden member is java.lang.Object's)

    Evidence class only: the overridden declaration is never named, so no
    parent symbol id can be fabricated from it."""
    idx = _build_index(parse_cache)

    def evidence(owner_fq: str, name: str, param_count: int) -> str:
        chain, end = _superclass_chain(idx, owner_fq)
        iface_detail, direct = _interface_closure(idx, chain)
        for anc in list(chain[1:]) + sorted(direct):
            for decl in idx.class_methods.get(anc, {}).get(name, ()):
                if decl[1] == param_count or (decl[2] and param_count >= decl[1] - 1):
                    return "internal_member"
        if end != "complete" or iface_detail:
            return "incomplete_ancestry"
        return "no_internal_member"

    return evidence


def _jdk_super_methods(idx: _Index, owner_fq: str) -> Optional[set]:
    """2026-12-02: the method names of `owner_fq`'s external superclass when it is a JDK class the Java helper read by
    reflection (`jdk_type_methods`), else None."""
    table = getattr(idx, "jdk_methods", None)
    if not table:
        return None
    for _fid, sup in idx.super_evidence.get(owner_fq) or ():
        ext = [str(x) for x in (sup.get("extends_fq") or []) if str(x)]
        if ext and ext[0] in table:
            return table[ext[0]]
    return None


def _jdk_creation_methods(idx: _Index, owner_fq: str) -> Optional[set]:
    """2026-12-02: the method names of the JDK interface an anonymous class `owner_fq` is created from, when the Java
    helper read it by reflection, else None."""
    table = getattr(idx, "jdk_methods", None)
    if not table:
        return None
    for _fid, sup in idx.super_evidence.get(owner_fq) or ():
        fq = str(sup.get("creation_fq") or "")
        if sup.get("creation_kind") == "interface" and fq in table:
            return table[fq]
    return None


def _superclass_chain(idx: _Index, owner_fq: str) -> Tuple[List[str], str]:
    """[owner, superclass, super-superclass, ...] plus how the walk ended:
    "complete" (reached java.lang.Object), "cycle", or a stop detail."""
    memo = idx.chain_memo.get(owner_fq)
    if memo is not None:
        return memo
    chain = [owner_fq]
    seen = {owner_fq}
    cur = owner_fq
    end = "depth_limit"
    for _ in range(_MAX_CHAIN_DEPTH):
        status, parent, detail = _superclass_of(idx, cur)
        if status == _SUPER_NONE:
            end = "complete"
            break
        if status == _SUPER_STOP or not parent:
            end = detail
            break
        if parent in seen:
            end = "cycle"
            break
        chain.append(parent)
        seen.add(parent)
        cur = parent
    if end == "cycle":
        # Corrupt (non-compiling) hierarchy: no inherited inference at all.
        chain = chain[:1]
    idx.chain_memo[owner_fq] = (chain, end)
    return chain, end


# ---------------------------------------------------------------------------
# PVIZ-134 (PASS-59): bounded argument-type overload selection.
#
# Not a type-inference engine: argument types come only from javaparser_cli's
# syntactically evident `arg_types` (literals, `new T(...)`, casts) and
# parameter types only from the written declaration types, resolved with the
# same Java scoping as supertypes. A type is a token: a primitive name,
# "null", a fully-qualified reference name (optionally with "[]" suffixes),
# or None (unknown -- a type variable, an unresolvable/ambiguous name, ...).
# ---------------------------------------------------------------------------

_PRIMITIVES = frozenset({"byte", "short", "char", "int", "long", "float", "double", "boolean"})
# Widening primitive conversion targets (JLS 5.1.2) == primitive subtyping (JLS 4.10.1).
_PRIM_WIDENING: Dict[str, frozenset] = {
    "byte": frozenset({"short", "int", "long", "float", "double"}),
    "short": frozenset({"int", "long", "float", "double"}),
    "char": frozenset({"int", "long", "float", "double"}),
    "int": frozenset({"long", "float", "double"}),
    "long": frozenset({"float", "double"}),
    "float": frozenset({"double"}),
    "double": frozenset(),
    "boolean": frozenset(),
}
_BOX: Dict[str, str] = {
    "byte": "java.lang.Byte", "short": "java.lang.Short", "char": "java.lang.Character",
    "int": "java.lang.Integer", "long": "java.lang.Long", "float": "java.lang.Float",
    "double": "java.lang.Double", "boolean": "java.lang.Boolean",
}
_UNBOX: Dict[str, str] = {v: k for k, v in _BOX.items()}
_OBJECT = "java.lang.Object"
# 2026-12-02: the members every class has from java.lang.Object (an interface's reflected methods do not list them)
_OBJECT_METHODS = frozenset({"clone", "equals", "finalize", "getClass", "hashCode", "notify", "notifyAll",
                             "toString", "wait"})
_ARRAY_SUPERTYPES = frozenset({_OBJECT, "java.lang.Cloneable", "java.io.Serializable"})
_SER, _CMP = "java.io.Serializable", "java.lang.Comparable"
_CONST, _CDESC = "java.lang.constant.Constable", "java.lang.constant.ConstantDesc"
# Complete supertype sets of the (final or fixed) JDK types that argument
# evidence or boxing can produce.
_JDK_SUPERTYPES: Dict[str, frozenset] = {
    _OBJECT: frozenset(),
    "java.lang.String": frozenset({_OBJECT, _SER, _CMP, "java.lang.CharSequence", _CONST, _CDESC}),
    "java.lang.Integer": frozenset({_OBJECT, "java.lang.Number", _SER, _CMP, _CONST, _CDESC}),
    "java.lang.Long": frozenset({_OBJECT, "java.lang.Number", _SER, _CMP, _CONST, _CDESC}),
    "java.lang.Float": frozenset({_OBJECT, "java.lang.Number", _SER, _CMP, _CONST, _CDESC}),
    "java.lang.Double": frozenset({_OBJECT, "java.lang.Number", _SER, _CMP, _CONST, _CDESC}),
    "java.lang.Short": frozenset({_OBJECT, "java.lang.Number", _SER, _CMP, _CONST}),
    "java.lang.Byte": frozenset({_OBJECT, "java.lang.Number", _SER, _CMP, _CONST}),
    "java.lang.Character": frozenset({_OBJECT, _SER, _CMP, _CONST}),
    "java.lang.Boolean": frozenset({_OBJECT, _SER, _CMP, _CONST}),
    # Fork patch 0129: the type of a class literal argument (`gson.fromJson(json, Foo.class)`): it is a
    # java.lang.reflect.Type, which is how `fromJson(String, Class)` is more specific than `(String, Type)`.
    "java.lang.Class": frozenset({
        _OBJECT, _SER, "java.lang.reflect.Type", "java.lang.reflect.GenericDeclaration",
        "java.lang.reflect.AnnotatedElement", "java.lang.invoke.TypeDescriptor",
        "java.lang.invoke.TypeDescriptor.OfField", _CONST,
    }),
}
# Fork patch 0129: every class of the table but Object is final.
_JDK_FINAL_TYPES = frozenset(_JDK_SUPERTYPES) - {_OBJECT}
# Fork patch 0146: complete supertype sets of JDK types that are NOT final (other types may be subtypes of them, so
# they stay out of `_JDK_FINAL_TYPES`): what a `Type t` / `Reader in` / `Writer out` argument can be passed as.
_CLOSEABLE, _AUTOCLOSEABLE = "java.io.Closeable", "java.lang.AutoCloseable"
_JDK_OPEN_SUPERTYPES: Dict[str, frozenset] = {
    "java.lang.reflect.Type": frozenset({_OBJECT}),
    "java.lang.CharSequence": frozenset({_OBJECT}),
    "java.lang.Appendable": frozenset({_OBJECT}),
    "java.lang.Number": frozenset({_OBJECT, _SER}),
    "java.io.Reader": frozenset({_OBJECT, "java.lang.Readable", _CLOSEABLE, _AUTOCLOSEABLE}),
    "java.io.StringReader": frozenset({_OBJECT, "java.io.Reader", "java.lang.Readable", _CLOSEABLE, _AUTOCLOSEABLE}),
    "java.io.Writer": frozenset({_OBJECT, "java.lang.Appendable", _CLOSEABLE, "java.io.Flushable", _AUTOCLOSEABLE}),
    "java.io.StringWriter": frozenset({
        _OBJECT, "java.io.Writer", "java.lang.Appendable", _CLOSEABLE, "java.io.Flushable", _AUTOCLOSEABLE,
    }),
}
# Implicitly imported java.lang names a written parameter type may use. Fork patch 0146: the public java.lang
# types a signature commonly names (`toJson(Object src, Appendable writer)` had an unknown second parameter).
_JAVA_LANG_NAMES = frozenset(
    fq.rsplit(".", 1)[1] for fq in list(_JDK_SUPERTYPES) + ["java.lang.Number", "java.lang.CharSequence", _CMP]
) | frozenset({
    "Appendable", "AutoCloseable", "Cloneable", "Iterable", "Readable", "Runnable", "Enum", "Record", "Void",
    "StringBuilder", "StringBuffer", "Thread", "ClassLoader", "Throwable", "Exception", "RuntimeException", "Error",
    "IllegalArgumentException", "IllegalStateException", "Process", "Package", "Module", "StackTraceElement",
})


# Open defect D9: the public types of the JDK packages a source file usually imports on demand
# (`import java.util.*;`). A simple name that nothing of the repository, no single-type import and java.lang
# explain is one of these when exactly ONE on-demand import of the file is a package of this table that
# declares it. A table, not a guess: a name it does not hold stays unknown.
_JDK_ON_DEMAND_TYPES: Dict[str, frozenset] = {
    "java.util": frozenset("""AbstractCollection AbstractList AbstractMap AbstractQueue AbstractSet ArrayDeque ArrayList
        Arrays Base64 BitSet Calendar Collection Collections Comparator Currency Date Deque Dictionary EnumMap EnumSet
        Enumeration EventListener EventObject Formatter GregorianCalendar HashMap HashSet Hashtable IdentityHashMap
        Iterator LinkedHashMap LinkedHashSet LinkedList List ListIterator Locale Map NavigableMap NavigableSet
        NoSuchElementException Objects Optional OptionalDouble OptionalInt OptionalLong PriorityQueue Properties Queue
        Random ResourceBundle Scanner ServiceLoader Set SortedMap SortedSet Spliterator Stack StringJoiner
        StringTokenizer TimeZone Timer TimerTask TreeMap TreeSet UUID Vector WeakHashMap
        ConcurrentModificationException MissingResourceException""".split()),
    "java.io": frozenset("""BufferedInputStream BufferedOutputStream BufferedReader BufferedWriter ByteArrayInputStream
        ByteArrayOutputStream CharArrayReader CharArrayWriter Closeable Console DataInput DataInputStream DataOutput
        DataOutputStream EOFException Externalizable File FileFilter FileInputStream FileNotFoundException
        FileOutputStream FileReader FileWriter FilenameFilter FilterInputStream FilterOutputStream FilterReader
        FilterWriter Flushable IOException InputStream InputStreamReader InterruptedIOException LineNumberReader
        ObjectInput ObjectInputStream ObjectOutput ObjectOutputStream OutputStream OutputStreamWriter PipedInputStream
        PipedOutputStream PrintStream PrintWriter PushbackInputStream PushbackReader RandomAccessFile Reader
        Serializable StringReader StringWriter UncheckedIOException UnsupportedEncodingException Writer""".split()),
    "java.util.function": frozenset("""BiConsumer BiFunction BiPredicate BinaryOperator BooleanSupplier Consumer
        DoubleFunction DoubleSupplier Function IntBinaryOperator IntConsumer IntFunction IntPredicate IntSupplier
        IntUnaryOperator LongFunction LongSupplier Predicate Supplier ToDoubleFunction ToIntFunction ToLongFunction
        UnaryOperator""".split()),
    "java.util.concurrent": frozenset("""BlockingQueue Callable CompletableFuture CompletionStage ConcurrentHashMap
        ConcurrentLinkedQueue ConcurrentMap CopyOnWriteArrayList CountDownLatch ExecutionException Executor
        ExecutorService Executors Future LinkedBlockingQueue ScheduledExecutorService ScheduledFuture Semaphore
        ThreadLocalRandom ThreadPoolExecutor TimeUnit TimeoutException""".split()),
    "java.util.stream": frozenset("Collector Collectors DoubleStream IntStream LongStream Stream StreamSupport".split()),
    "java.nio.file": frozenset("""FileSystem FileSystems FileVisitResult Files LinkOption NoSuchFileException OpenOption
        Path Paths SimpleFileVisitor StandardCopyOption StandardOpenOption""".split()),
    "java.time": frozenset("""Clock DayOfWeek Duration Instant LocalDate LocalDateTime LocalTime Month OffsetDateTime
        Period Year YearMonth ZoneId ZoneOffset ZonedDateTime""".split()),
    "java.net": frozenset("""HttpURLConnection InetAddress InetSocketAddress MalformedURLException ServerSocket Socket
        URI URISyntaxException URL URLConnection URLDecoder URLEncoder""".split()),
    "java.util.regex": frozenset("MatchResult Matcher Pattern PatternSyntaxException".split()),
    "java.math": frozenset("BigDecimal BigInteger MathContext RoundingMode".split()),
}


def _jdk_on_demand_type(idx: "_Index", file_id: str, simple: str) -> Optional[str]:
    """`<package>.<simple>` when exactly one on-demand import of the file is a JDK package known to declare it."""
    hits = [w for w in idx.file_wildcard_imports.get(file_id, ()) if simple in _JDK_ON_DEMAND_TYPES.get(w, ())]
    return f"{hits[0]}.{simple}" if len(hits) == 1 else None


def _type_name_token(
    idx: _Index, file_id: str, owner_fq: str, type_params: frozenset, raw: str,
    callable_name: Optional[str] = None,
) -> Optional[str]:
    """Token of a type written inside `owner_fq`'s body in `file_id`."""
    raw = (raw or "").strip()
    if not raw or "@" in raw or "?" in raw:
        return None
    raw = _strip_type_args(raw)
    dims = 0
    if raw.endswith("..."):
        raw, dims = raw[:-3], 1
    while raw.endswith("[]"):
        raw, dims = raw[:-2], dims + 1
    suffix = "[]" * dims
    if raw in _PRIMITIVES:
        return raw + suffix
    first, _, rest = raw.partition(".")
    if not first or first in type_params:
        return None
    # PVIZ-049 (PASS-64): only a local class visible at this site matters.
    local_state, local_fq = _local_type_decision(idx, file_id, owner_fq, callable_name, first)
    if local_state == "local" and local_fq and not rest:
        return local_fq + suffix
    if local_state != "none":
        return None
    # Member types of the owner (and, unmodeled, inherited ones) are in scope
    # inside its body before anything else.
    chain, _end = _superclass_chain(idx, owner_fq)
    for i, t in enumerate(chain):
        cand = f"{t}.{first}"
        if cand in idx.type_files:
            fq = f"{cand}.{rest}" if rest else cand
            return fq + suffix if i == 0 and _exact_declared(idx, fq, locals_invisible=True) is True else None
    status, fq_opt, detail = _resolve_type_name(idx, file_id, owner_fq, raw, callable_name)
    if status == _SUPER_INTERNAL and fq_opt:
        return fq_opt + suffix
    if detail == "ambiguous_superclass_identity":
        return None
    imported = idx.file_type_imports.get(file_id, {}).get(first)
    if imported:
        return (f"{imported}.{rest}" if rest else imported) + suffix
    if not rest and first in _JAVA_LANG_NAMES:
        return f"java.lang.{first}" + suffix
    if rest and first[:1].islower():
        return raw + suffix  # fully-qualified name as written
    if not rest:
        # D9: `List` under `import java.util.*;` (no type of the repository answers to the name: every
        # internal source was tried above)
        jdk = _jdk_on_demand_type(idx, file_id, first)
        if jdk and not any(f"{w}.{first}" in idx.type_files for w in idx.file_wildcard_imports.get(file_id, ())):
            return jdk + suffix
    return None


def _arg_type_tokens(
    idx: _Index, file_id: str, caller_owner_fq: str, rec: Mapping[str, Any], arg_count: int,
) -> Optional[List[Optional[str]]]:
    """Tokens of a call's javaparser_cli `arg_types` (None when absent)."""
    raw_list = rec.get("arg_types")
    if not isinstance(raw_list, list) or len(raw_list) != arg_count:
        return None
    out: List[Optional[str]] = []
    for ent in raw_list:
        if not isinstance(ent, Mapping):
            out.append(None)
            continue
        fq = str(ent.get("fq") or "")
        if str(ent.get("kind") or "") == "literal":
            out.append(fq if fq in _PRIMITIVES or fq in ("null", "java.lang.String") else None)
        elif fq:
            internal = fq in idx.type_files
            out.append(fq if not internal or _exact_declared(idx, fq) is True else None)
        else:
            out.append(_type_name_token(
                idx, file_id, caller_owner_fq, frozenset(), str(ent.get("raw") or ""),
                _rec_callable_key(idx, file_id, rec),
            ))
    return out if any(t is not None for t in out) else None


def _known_supertypes(idx: _Index, t: str) -> Tuple[frozenset, bool]:
    """(supertypes of reference token `t`, complete?)."""
    if t in _JDK_SUPERTYPES:
        return _JDK_SUPERTYPES[t], True
    if t in _JDK_OPEN_SUPERTYPES and t not in idx.type_files:
        return _JDK_OPEN_SUPERTYPES[t], True  # fork patch 0146
    if _exact_declared(idx, t) is not True:
        return frozenset(), False
    chain, end = _superclass_chain(idx, t)
    detail, direct = _interface_closure(idx, chain)
    sup = frozenset(chain[1:]) | frozenset(direct) | {_OBJECT}
    return sup, end == "complete" and not detail


def _is_subtype(idx: _Index, a: str, p: str) -> Optional[bool]:
    """a <: p (JLS 4.10) for two tokens: True / False / None (unknown)."""
    if a == p:
        return True
    if a in _PRIMITIVES or p in _PRIMITIVES:
        return a in _PRIMITIVES and p in _PRIMITIVES and p in _PRIM_WIDENING[a]
    if a == "null":
        return True
    if p == _OBJECT:
        return True
    if p in _JDK_FINAL_TYPES:
        # Fork patch 0129: String, the box types and Class are final: no other type is a subtype of
        # them, whatever is (un)known about `a` (`Reader r` can never be passed where a String is taken).
        return False
    if (
        p in idx.type_files and a not in idx.type_files and a.startswith(("java.", "javax."))
        and not p.startswith(("java.", "javax."))
    ):
        # Fork patch 0146: the JDK does not depend on this repository: a `java.*` / `javax.*` type (a `Type`, a
        # `Date`, a `List`) is never a subtype of a class or interface the repository declares.
        return False
    a_arr, p_arr = a.endswith("[]"), p.endswith("[]")
    if a_arr and p_arr:
        ea, ep = a[:-2], p[:-2]
        if ea in _PRIMITIVES or ep in _PRIMITIVES:
            return False
        return _is_subtype(idx, ea, ep)
    if a_arr:
        return p in _ARRAY_SUPERTYPES
    if p_arr:
        return False
    sup, complete = _known_supertypes(idx, a)
    if p in sup:
        return True
    if p in _JDK_MARKER_INTERFACES and a in idx.type_files:
        return None  # marker superinterfaces are not part of the closure
    return False if complete else None


def _arg_compatible(idx: _Index, a: Optional[str], p: Optional[str], loose: bool) -> Optional[bool]:
    """Method invocation conversion of argument token `a` to parameter
    token `p`: strict (JLS 15.12.2.2, no boxing) or loose (15.12.2.3)."""
    if a is None or p is None:
        return None
    if a == "null":
        return p not in _PRIMITIVES
    if loose and a in _PRIMITIVES and p not in _PRIMITIVES:
        return _is_subtype(idx, _BOX[a], p)
    if loose and a not in _PRIMITIVES and p in _PRIMITIVES:
        prim = _UNBOX.get(a)
        if prim is None:
            return False  # only the (final) box types unbox
        return p == prim or p in _PRIM_WIDENING[prim]
    return _is_subtype(idx, a, p)


def _select_by_argument_types(
    idx: _Index, cands: Sequence[Tuple[Optional[Sequence[Optional[str]]], bool]],
    args: Optional[Sequence[Optional[str]]],
) -> Optional[int]:
    """Index of the one candidate Java would choose, else None. `cands` are
    distinct same-arity signatures as (parameter tokens or None if the
    signature is unknown, is_vararg). Sound only under "the call compiles
    and `cands` is the complete candidate set" -- the same assumption every
    arity-only resolution here already makes:
      1. a candidate definitely inapplicable by strict AND loose invocation
         (fixed-arity view) is out, unless it is variable-arity (phase 3 is
         not modeled); exactly one survivor wins;
      2. else the first phase (strict, then loose) with any applicable
         survivor decides, but only if EVERY survivor's applicability in it
         is known, and one applicable signature is strictly more specific
         (parameter-wise subtype) than all others.
    Unknown argument/parameter types never exclude anything."""
    if not args or all(a is None for a in args) or len(cands) < 2:
        return None
    if any(params is None or (len(params) != len(args) and not va) for params, va in cands):
        return None

    def _applicable(params: Sequence[Optional[str]], loose: bool) -> Optional[bool]:
        if len(params) != len(args):
            return False  # variable-arity call form: phase 3 only
        res: Optional[bool] = True
        for a, p in zip(args, params):
            r = _arg_compatible(idx, a, p, loose)
            if r is False:
                return False
            if r is None:
                res = None
        return res

    strict = [_applicable(c[0], False) for c in cands]
    loose = [_applicable(c[0], True) for c in cands]
    survivors = [
        i for i in range(len(cands))
        if not (strict[i] is False and loose[i] is False and not cands[i][1])
    ]
    if len(survivors) == 1:
        return survivors[0]
    if not survivors:
        return None
    for phase in (strict, loose):
        vals = [phase[i] for i in survivors]
        if all(v is False for v in vals):
            continue
        if any(v is None for v in vals):
            return None
        app = [i for i in survivors if phase[i]]

        def _more_specific(i: int, j: int) -> bool:
            return all(
                ci is not None and cj is not None and _is_subtype(idx, ci, cj) is True
                for ci, cj in zip(cands[i][0], cands[j][0])  # type: ignore[arg-type]
            )

        best = [i for i in app if all(i == j or _more_specific(i, j) for j in app)]
        return best[0] if len(best) == 1 else None
    return None


def _decl_param_tokens(
    idx: _Index, owner_fq: str, name: str, decl: Sequence[Any],
) -> Optional[List[Optional[str]]]:
    """Parameter tokens of one `class_methods`/`iface_decls` entry (None when
    its signature or type-parameter evidence is unavailable)."""
    file_id, _pc, is_vararg, param_types = decl[0], decl[1], decl[2], decl[3]
    if param_types is None:
        return None
    tps = idx.decl_type_params.get((owner_fq, name, file_id, param_types, is_vararg))
    if tps is None:
        return None
    return [_type_name_token(idx, file_id, owner_fq, tps, t) for t in param_types]


def _resolve_member(
    idx: _Index, owners: Sequence[str], caller_owner_fq: str, name: str, arg_count: int,
    args: Optional[Sequence[Optional[str]]] = None,
) -> Tuple[str, Optional[str], Optional[str], bool, Optional[str]]:
    """Member lookup over `owners` (nearest first). Returns
    (outcome, owner_fq, file_id, involves_superclass, callee_symbol) --
    callee_symbol (PVIZ-191) is the chosen declaration's symbol id:
      "resolved"  -- exactly one arity-matching SIGNATURE across the chain;
                     the nearest owner declaring it wins (override)
      "resolved_by_types" -- several arity-matching signatures, exactly one
                     chosen by `_select_by_argument_types` (PVIZ-134)
      "ambiguous" -- the name exists but not exactly one arity-matching
                     signature (overload collision, unknown signatures, or a
                     duplicate declaration of the same owner/signature)
      "not_found" -- the name is not a (non-private) member anywhere
    Private methods of superclasses are not inherited and are skipped."""
    found: Dict[Any, Tuple[int, str, str, Any]] = {}
    name_depths: List[int] = []
    conflict = False
    for depth, owner in enumerate(owners):
        for decl in idx.class_methods.get(owner, {}).get(name, ()):
            file_id, param_count, is_vararg, param_types, is_private = decl
            if is_private and owner != caller_owner_fq:
                continue
            name_depths.append(depth)
            if not _arg_count_matches(decl, arg_count):
                continue
            key: Any = (param_types, is_vararg) if param_types is not None else ("?", owner, file_id, param_count, len(found))
            if key in found:
                if found[key][0] == depth:
                    conflict = True
                continue
            found[key] = (depth, owner, file_id, decl)
    if len(found) == 1 and not conflict:
        depth, owner, file_id, decl = next(iter(found.values()))
        return "resolved", owner, file_id, depth > 0, _decl_symbol(idx, owner, name, decl)
    if len(found) > 1 and not conflict and args:
        keys = list(found)
        cands = []
        for key in keys:
            _d, owner, file_id, _decl = found[key]
            if key[0] == "?":
                cands.append((None, False))
                continue
            param_types, is_vararg = key
            decl = (file_id, len(param_types), is_vararg, param_types)
            cands.append((_decl_param_tokens(idx, owner, name, decl), is_vararg))
        pick = _select_by_argument_types(idx, cands, args)
        if pick is not None:
            depth, owner, file_id, decl = found[keys[pick]]
            return "resolved_by_types", owner, file_id, depth > 0, _decl_symbol(idx, owner, name, decl)
    if found or name_depths:
        depths = [v[0] for v in found.values()] + name_depths
        return "ambiguous", None, None, any(d > 0 for d in depths), None
    return "not_found", None, None, False, None


def _no_class_overload_takes(idx: _Index, owners: Sequence[str], caller_owner_fq: str, name: str, arg_count: int) -> bool:
    """The class chain declares `name`, but with no parameter list of this many arguments: the call is to
    another member of that name, which only a superinterface can supply."""
    declared = False
    for owner in owners:
        for decl in idx.class_methods.get(owner, {}).get(name, ()):
            if decl[4] and owner != caller_owner_fq:
                continue
            declared = True
            if _arg_count_matches(decl, arg_count):
                return False
    return declared


def _resolve_in_owner(
    idx: _Index, owner_fq: str, name: str, arg_count: int,
    args: Optional[Sequence[Optional[str]]] = None,
) -> Tuple[str, Optional[str], Optional[str]]:
    """
    Returns (outcome, file_id, callee_symbol) where outcome is one of:
      "resolved"   -- exactly one arity-matching candidate; file_id is set
      "resolved_by_types" -- several, exactly one chosen by argument types
                      (PVIZ-134)
      "ambiguous"  -- the name exists here but not exactly one arity match
      "not_found"  -- the name does not exist in this owner at all
    """
    candidates = idx.class_methods.get(owner_fq, {}).get(name)
    if not candidates:
        return "not_found", None, None
    if len(idx.type_files.get(owner_fq) or ()) > 1:
        return "ambiguous", None, None

    filtered = [c for c in candidates if _arg_count_matches(c, arg_count)]
    if len(filtered) == 1:
        return "resolved", filtered[0][0], _decl_symbol(idx, owner_fq, name, filtered[0])
    sigs = {(c[3], c[2]) for c in filtered}
    if len(filtered) > 1 and args and len(sigs) == len(filtered) and None not in {c[3] for c in filtered}:
        pick = _select_by_argument_types(
            idx, [(_decl_param_tokens(idx, owner_fq, name, c), c[2]) for c in filtered], args,
        )
        if pick is not None:
            return "resolved_by_types", filtered[pick][0], _decl_symbol(idx, owner_fq, name, filtered[pick])
    return "ambiguous", None, None


# Phase 4 audit G1: the public classes of java.lang that code constructs or names without an import
# (implicitly imported; a same-package or member class of the same simple name is looked up first).
_JAVA_LANG_CLASSES = frozenset("""
Object String StringBuilder StringBuffer Thread ThreadLocal InheritableThreadLocal Throwable Exception
RuntimeException Error AssertionError ArithmeticException ArrayIndexOutOfBoundsException ArrayStoreException
ClassCastException ClassNotFoundException CloneNotSupportedException IllegalArgumentException
IllegalMonitorStateException IllegalStateException IllegalThreadStateException IndexOutOfBoundsException
InstantiationException InterruptedException NegativeArraySizeException NoSuchFieldException NoSuchMethodException
NullPointerException NumberFormatException ReflectiveOperationException SecurityException
StringIndexOutOfBoundsException UnsupportedOperationException LinkageError NoClassDefFoundError OutOfMemoryError
StackOverflowError VirtualMachineError InternalError UnknownError ExceptionInInitializerError
IllegalAccessException IllegalAccessError NoSuchFieldError NoSuchMethodError AbstractMethodError
UnsatisfiedLinkError VerifyError ClassFormatError TypeNotPresentException EnumConstantNotPresentException
Integer Long Short Byte Character Boolean Double Float Number Void Math StrictMath Runtime Process ProcessBuilder
ClassLoader Class Package SecurityManager StackTraceElement ThreadGroup Enum Record
""".split())


def _constructed_type(
    idx: "_Index", file_id: str, caller_owner_fq: str, rec: Mapping[str, Any], written: Any,
) -> Tuple[str, Optional[str]]:
    """Phase 4 audit G1: the class `new <written>(..)` constructs: ("internal", fq) | ("external", fq or
    None) | ("unknown", None). Beyond `_typed_receiver_owner`: a member class of the caller's own class or
    of one of its superclasses (`new Node()` inside the class that declares `Node`), a fully qualified
    JDK name (`new java.sql.Date(..)`), and the implicitly imported java.lang classes."""
    kind, fq = _typed_receiver_owner(idx, file_id, caller_owner_fq, rec, written)
    if kind != "unknown":
        return kind, fq
    raw = _strip_type_args(re.sub(r"@[\w.]+(\([^()]*\))?\s*", "", str(written or "")).strip())
    if not raw or raw.endswith("[]") or "?" in raw:
        return "unknown", None
    tps = _caller_type_params(idx, file_id, rec)
    first = raw.partition(".")[0]
    if (tps is not None and first in tps) or (tps is None and re.fullmatch(r"[A-Z][A-Z0-9]?", first)):
        return "unknown", None
    token = _type_name_token(idx, file_id, caller_owner_fq, tps or frozenset(), raw, _rec_callable_key(idx, file_id, rec))
    if token:
        if token in idx.type_files or token in idx.real_type_fqs:
            return "internal", token
        if token.startswith(("java.", "javax.", "jdk.", "sun.")):
            return "external", token
        if token.rpartition(".")[0] and token.rpartition(".")[0] not in idx.internal_packages and token[:1].islower():
            return "external", token
    if "." not in raw and raw in _JAVA_LANG_CLASSES:
        return "external", f"java.lang.{raw}"
    return "unknown", None


def _constructor_tuple(
    idx: _Index, owner_fq: str, arg_count: int, args: Optional[Sequence[Optional[str]]],
) -> Tuple[str, float, str, Optional[str], Optional[str]]:
    """Phase 4 audit G1: `new C(..)` / `this(..)` / `super(..)` on the internal class `owner_fq`.
    One arity-matching declared constructor (or the one the argument types select) is the target. A class
    that declares no constructor has only the implicit default one, which has no declaration and so no
    symbol: UNRESOLVED `java_implicit_default_constructor`, as the C# analyzer reports it."""
    candidates = idx.ctor_decls.get(owner_fq)
    if not candidates:
        # accuracy overhaul: the class is the repository's (the same resolution that gives a declared constructor its target)
        # and declares none, so the implicit default constructor runs: the call is to the class's own, which has no
        # declaration, hence the `<init>` identity of the class. Against javac on gson (main + test, 307 sites) the class was the
        # repository's every time; the one miss was a local record whose explicit constructor the index does not see.
        files = sorted(idx.type_files.get(owner_fq) or ())
        if len(files) == 1:
            return (CallStatus.RESOLVED_INTERNAL.value, 0.8, "java_implicit_default_constructor_call", files[0],
                    make_symbol_id(files[0], name=f"{owner_fq}.<init>"))
        return CallStatus.UNRESOLVED.value, 0.2, "java_implicit_default_constructor", None, None
    if len(idx.type_files.get(owner_fq) or ()) > 1:
        return CallStatus.AMBIGUOUS.value, 0.3, "java_constructor_type_declared_in_several_files", None, None
    filtered = [c for c in candidates if _arg_count_matches(c, arg_count)]
    if len(filtered) == 1:
        return (CallStatus.RESOLVED_INTERNAL.value, 0.85, "java_constructor_call", filtered[0][0],
                _decl_symbol(idx, owner_fq, "<init>", filtered[0]))
    sigs = {(c[3], c[2]) for c in filtered}
    if len(filtered) > 1 and args and len(sigs) == len(filtered) and None not in {c[3] for c in filtered}:
        pick = _select_by_argument_types(
            idx, [(_decl_param_tokens(idx, owner_fq, "<init>", c), c[2]) for c in filtered], args,
        )
        if pick is not None:
            return (CallStatus.RESOLVED_INTERNAL.value, 0.85, "java_constructor_call_selected_by_argument_types",
                    filtered[pick][0], _decl_symbol(idx, owner_fq, "<init>", filtered[pick]))
    if not filtered:
        return CallStatus.UNRESOLVED.value, 0.2, "java_constructor_not_found_for_argument_count", None, None
    return CallStatus.AMBIGUOUS.value, 0.3, "java_overload_ambiguous_constructor", None, None


# ---------------------------------------------------------------------------
# PVIZ-121 (PASS-38): interface default methods.
# ---------------------------------------------------------------------------

# A default method can never be override-equivalent with a public
# java.lang.Object method, and the final/protected ones are class members:
# calls to these names are never interface-default calls.
_OBJECT_METHOD_NAMES = frozenset({
    "equals", "hashCode", "toString", "getClass", "notify", "notifyAll", "wait", "clone", "finalize",
})
# java.lang.Enum (an external implicit superclass) members and the implicit
# static enum methods: a class member of these names would beat a default.
_ENUM_METHOD_NAMES = frozenset({
    "name", "ordinal", "compareTo", "getDeclaringClass", "describeConstable", "values", "valueOf",
})
# JDK interfaces that declare no methods at all: exact, contribute nothing.
_JDK_MARKER_INTERFACES = frozenset({
    "java.io.Serializable", "java.lang.Cloneable", "java.util.RandomAccess", "java.util.EventListener",
})
_MAX_INTERFACES = 256


def _type_iface_record(idx: _Index, fq: str) -> Optional[Tuple[str, Mapping[str, Any]]]:
    recs = idx.type_iface_records.get(fq) or []
    if len(recs) != 1 or _exact_declared(idx, fq) is not True:
        return None
    return recs[0]


def _is_anonymous_owner(idx: _Index, owner_fq: str) -> bool:
    lt = idx.local_types.get(owner_fq)
    return lt is not None and str(lt.get("owner_kind") or "") == "anonymous"


def _anonymous_creation_interface(idx: _Index, owner_fq: str) -> Tuple[Optional[str], str]:
    """PVIZ-132 (PASS-43): the creation type of an anonymous `new I() {...}`
    body when it is EXACTLY one internal interface declaration -- the type
    solver's `creation_fq` when present, otherwise the raw name under the
    same Java scoping as superclass/superinterface names
    (`_resolve_type_name`). (None, detail) for a class creation, an
    external/unresolved/ambiguous name, a local-type-shadowed name, or a
    solver/scoping disagreement on the kind."""
    memo = idx.anon_iface_memo.get(owner_fq)
    if memo is not None:
        return memo

    def _done(r: Tuple[Optional[str], str]) -> Tuple[Optional[str], str]:
        idx.anon_iface_memo[owner_fq] = r
        return r

    if not _is_anonymous_owner(idx, owner_fq) or _exact_declared(idx, owner_fq) is not True:
        return _done((None, "owner_identity_not_exact"))
    evidence = idx.super_evidence.get(owner_fq) or []
    if len(evidence) != 1:
        return _done((None, "anonymous_creation_evidence_unavailable"))
    file_id, sup = evidence[0]
    if bool(sup.get("shadowed_by_local_type")):
        return _done((None, "local_type_superclass"))
    if str(sup.get("creation_kind") or "") not in ("", "interface"):
        return _done((None, "anonymous_creation_not_an_interface"))
    fq = str(sup.get("creation_fq") or "")
    raws = [str(x) for x in (sup.get("extends_raw") or []) if str(x)]
    if fq and raws and _solver_fq_contradicted(idx, file_id, owner_fq, raws[0], fq):
        fq = ""
    if fq:
        exact = _exact_declared(idx, fq)
        if exact is not True:
            return _done((None, "ambiguous_interface_identity" if exact is None else "external_interface"))
    else:
        if len(raws) != 1:
            return _done((None, "unresolved_interface"))
        status, parent, detail = _resolve_type_name(idx, file_id, owner_fq, _strip_type_args(raws[0]))
        if status != _SUPER_INTERNAL or not parent:
            return _done((None, detail.replace("superclass", "interface")))
        fq = parent
    hit = _type_iface_record(idx, fq)
    if hit is None or str(hit[1].get("type_kind") or "") != "interface":
        return _done((None, "anonymous_creation_not_an_interface"))
    return _done((fq, ""))


def _resolve_superinterface_entry(
    idx: _Index, file_id: str, owner_fq: str, ent: Any,
) -> Tuple[str, Optional[str], str, str]:
    """One `type_interfaces` superinterface entry of `owner_fq` (declared in
    `file_id`): (status, parent_fq, detail, written) with status
      "internal" -- exactly one internal INTERFACE declaration with parser
                    evidence; detail = how it was proven ("type_solver",
                    "single_type_import", "same_package", ...)
      "marker"   -- an external JDK marker interface (no methods)
      "stop"     -- external / unresolved / ambiguous / not an exact
                    internal interface; detail says which
    `written` is the uncontradicted solver fq, else the name as written
    (audit text only, never an identity). Shared by the call graph's
    interface walk and (PVIZ-167, PASS-59) the method-ownership adapter."""
    if not isinstance(ent, Mapping):
        return "stop", None, "interface_evidence_unavailable", ""
    fq_s = str(ent.get("fq") or "")
    if fq_s and _solver_fq_contradicted(idx, file_id, owner_fq, str(ent.get("raw") or ""), fq_s):
        fq_s = ""
    raw = _strip_type_args(str(ent.get("raw") or ""))
    written = fq_s or raw
    if fq_s in _JDK_MARKER_INTERFACES:
        return "marker", None, "external_interface", written
    if fq_s:
        exact = _exact_declared(idx, fq_s)
        if exact is None:
            return "stop", None, "ambiguous_interface_identity", written
        if exact is False:
            return "stop", None, "external_interface", written
        parent, detail = fq_s, "type_solver"
    else:
        if not raw:
            return "stop", None, "unresolved_interface", written
        marker = raw if "." in raw else idx.file_type_imports.get(file_id, {}).get(raw, "")
        if marker in _JDK_MARKER_INTERFACES and _exact_declared(idx, marker) is False:
            return "marker", None, "external_interface", marker
        status, parent_opt, detail = _resolve_type_name(idx, file_id, owner_fq, raw)
        if status != _SUPER_INTERNAL or not parent_opt:
            return "stop", None, detail.replace("superclass", "interface"), written
        parent = parent_opt
    parent_hit = _type_iface_record(idx, parent)
    if parent_hit is None:
        return "stop", None, "interface_evidence_unavailable", parent
    if str(parent_hit[1].get("type_kind") or "") != "interface":
        return "stop", None, "superinterface_not_an_interface", parent
    return "internal", parent, detail, parent


def _direct_superinterfaces(
    idx: _Index, fq: str,
) -> Tuple[Optional[List[str]], str]:
    """Exact internal direct superinterfaces of `fq` (None + detail when any
    of them is external / unresolved / not an exact internal interface)."""
    if _is_anonymous_owner(idx, fq):
        # An anonymous body has no implements clause: its only possible
        # direct superinterface is its creation type (PVIZ-132).
        iface, detail = _anonymous_creation_interface(idx, fq)
        if iface:
            return [iface], ""
        status, _parent, _d = _superclass_of(idx, fq)
        if status == _SUPER_INTERNAL:
            return [], ""  # `new InternalClass() {...}`
        return None, detail or "interface_evidence_unavailable"
    hit = _type_iface_record(idx, fq)
    if hit is None:
        return None, "interface_evidence_unavailable"
    file_id, rec = hit
    out: List[str] = []
    for ent in rec.get("superinterfaces") or ():
        status, parent, detail, _written = _resolve_superinterface_entry(idx, file_id, fq, ent)
        if status == "marker":
            continue
        if status != "internal" or not parent:
            return None, detail
        out.append(parent)
    return out, ""


def java_superinterface_resolver(parse_cache: Mapping[str, Any]):
    """PVIZ-167 (PASS-59): the call graph's per-entry superinterface
    resolution (`_resolve_superinterface_entry`, the same rules its
    interface walk uses) for the method-ownership adapter. Returns
    `resolve(owner_fq) -> [(relation_kind, parent_fq or None, detail,
    written), ...]` in declaration order -- one entry per written
    superinterface ("implements" for a class/enum/record,
    "interface_extends" for an interface's `extends` clause). parent_fq is set only for an exact internal interface;
    otherwise detail says why (external_interface, unresolved_interface,
    ambiguous_interface_identity, ...) and written is audit text. Empty when
    the owner's identity or type_interfaces evidence is not exact."""
    idx = _build_index(parse_cache)

    def resolve(owner_fq: str) -> List[Tuple[str, Optional[str], str, str]]:
        hit = _type_iface_record(idx, owner_fq)
        if hit is None:
            return []
        file_id, rec = hit
        kind = "interface_extends" if str(rec.get("type_kind") or "") == "interface" else "implements"
        out: List[Tuple[str, Optional[str], str, str]] = []
        for ent in rec.get("superinterfaces") or ():
            status, parent, detail, written = _resolve_superinterface_entry(idx, file_id, owner_fq, ent)
            out.append((kind, parent if status == "internal" else None, detail, written))
        return out

    return resolve


def _interface_closure(idx: _Index, chain: Sequence[str]) -> Tuple[str, Dict[str, List[str]]]:
    """Superinterface closure of every chain type (and of the caller itself
    when it is an interface -- chain[0]): ("", {iface: direct supers}) or
    (blocking detail, {}). Memoized per chain."""
    key = tuple(chain)
    memo = idx.iface_closure_memo.get(key)
    if memo is not None:
        return memo

    def _done(r: Tuple[str, Dict[str, List[str]]]) -> Tuple[str, Dict[str, List[str]]]:
        idx.iface_closure_memo[key] = r
        return r

    roots: List[str] = []
    for owner in chain:
        supers, detail = _direct_superinterfaces(idx, owner)
        if supers is None:
            return _done((detail, {}))
        roots.extend(supers)
    direct: Dict[str, List[str]] = {}
    stack = list(roots)
    while stack:
        cur = stack.pop()
        if cur in direct or cur in chain:
            continue
        if len(direct) >= _MAX_INTERFACES:
            return _done(("interface_limit", {}))
        supers, detail = _direct_superinterfaces(idx, cur)
        if supers is None:
            return _done((detail, {}))
        direct[cur] = supers
        stack.extend(supers)
    return _done(("", direct))


def _resolve_interface_member(
    idx: _Index, chain: Sequence[str], name: str, arg_count: int,
    args: Optional[Sequence[Optional[str]]] = None,
) -> Tuple[str, Optional[str], Optional[str], str, Optional[str]]:
    """Interface member lookup for a name that is NOT a member of the
    (complete) superclass `chain`. Returns (outcome, owner_fq, file_id,
    detail, callee_symbol) with outcome one of:
      "resolved"  -- exactly one maximally-specific declaration of the one
                     arity-matching signature, and it is a default method
      "abstract"  -- the maximally-specific declarations are all abstract:
                     the executable target is chosen by dynamic dispatch
      "ambiguous" -- competing defaults (or default + abstract), overloads,
                     unknown signatures
      "blocked"   -- the interface ancestry is not exactly known internally
      "not_found" -- no inherited interface member of this name
    """
    if name in _OBJECT_METHOD_NAMES:
        return "not_found", None, None, "", None

    for owner in chain:
        if _is_anonymous_owner(idx, owner):
            continue  # never an enum/record; supers via _direct_superinterfaces
        hit = _type_iface_record(idx, owner)
        if hit is None:
            return "blocked", None, None, "interface_evidence_unavailable", None
        file_id, rec = hit
        kind = str(rec.get("type_kind") or "")
        if kind == "enum" and name in _ENUM_METHOD_NAMES:
            return "blocked", None, None, "enum_implicit_member", None
        if kind == "record" and name in idx.file_record_components.get(file_id, ()):
            return "blocked", None, None, "record_implicit_accessor", None
    detail, direct = _interface_closure(idx, chain)
    if detail:
        return "blocked", None, None, detail, None
    return _select_interface_decl(idx, direct, name, arg_count, args)


def _select_interface_decl(
    idx: _Index, direct: Mapping[str, Sequence[str]], name: str, arg_count: int,
    args: Optional[Sequence[Optional[str]]] = None, only_sig: Any = None,
) -> Tuple[str, Optional[str], Optional[str], str, Optional[str]]:
    """The PVIZ-121 declaration choice over the interfaces in `direct`
    ({iface: its direct superinterfaces}, closed under ancestry): see
    `_resolve_interface_member` for the outcomes. PVIZ-134 (PASS-59):
    several arity-matching signatures are narrowed to one by `args`
    (detail "by_types" on success); `only_sig` restricts the choice to one
    already-selected signature."""
    def _ancestors(fq: str) -> set:
        out: set = set()
        todo = list(direct.get(fq, ()))
        while todo:
            x = todo.pop()
            if x not in out:
                out.add(x)
                todo.extend(direct.get(x, ()))
        return out

    # Inherited (non-static, non-private) declarations of `name`.
    by_sig: Dict[Any, List[Tuple[str, Tuple[Any, ...]]]] = {}
    name_present = False
    for iface in sorted(direct):
        for decl in idx.iface_decls.get(iface, {}).get(name, ()):
            is_private, is_static, is_default, is_abstract = decl[4], decl[5], decl[6], decl[7]
            if is_default is None or is_abstract is None:
                return "blocked", None, None, "interface_method_flags_unavailable", None
            if is_static or is_private:
                continue
            name_present = True
            if not _arg_count_matches(decl[:5], arg_count):
                continue
            if decl[3] is None:
                return "ambiguous", None, None, "unknown_signature", None
            by_sig.setdefault((decl[3], decl[2]), []).append((iface, decl))
    if not name_present:
        return "not_found", None, None, "", None
    by_types = False
    if only_sig is not None:
        by_sig = {only_sig: by_sig[only_sig]} if only_sig in by_sig else {}
        by_types = True
    elif len(by_sig) > 1 and args:
        keys = sorted(by_sig, key=repr)
        pick = _select_by_argument_types(
            idx,
            [(_decl_param_tokens(idx, by_sig[k][0][0], name, by_sig[k][0][1]), k[1]) for k in keys],
            args,
        )
        if pick is not None:
            by_sig = {keys[pick]: by_sig[keys[pick]]}
            by_types = True
    if len(by_sig) != 1:
        return "ambiguous", None, None, "overload", None

    cands = next(iter(by_sig.values()))
    owners = {o for o, _d in cands}
    anc = {o: _ancestors(o) for o in owners}
    maximal = [(o, d) for o, d in cands if not any(o in anc[other] for other in owners if other != o)]
    if all(d[7] for _o, d in maximal):
        if len(maximal) == 1:
            # Fork patch 0124: one abstract declaration is the DECLARED target of the call.
            owner, decl = maximal[0]
            return "abstract", owner, decl[0], "abstract", _decl_symbol(idx, owner, name, decl)
        return "abstract", None, None, "abstract", None
    if len(maximal) == 1 and maximal[0][1][6] and not maximal[0][1][7]:
        owner, decl = maximal[0]
        return "resolved", owner, decl[0], "by_types" if by_types else "", _decl_symbol(idx, owner, name, decl)
    return "ambiguous", None, None, "conflict", None


_PRODUCER_KIND_CONFIDENCE: Dict[str, float] = {
    "direct_return": 0.85,
    "local_constructed_return": 0.8,
    "branch_agreement": 0.75,
}


def _resolve_producer_type(
    idx: _Index, *, file_id: str, owner_fq: str, type_simple: str,
) -> Optional[Tuple[str, str]]:
    """Resolve a bare `type_simple` name (from a `producer_hints` entry) to
    a concrete `(produced_file, produced_class_simple_name)` pair, reusing
    the same import/same-package identity indexes `build_java_call_graph`
    already builds for method-call resolution (PVIZ-067 section 10: never a
    repository-global simple-name join). If more than one candidate
    resolves (e.g. a same-package top-level class AND a nested class on the
    declaring owner share the simple name), or none do, resolution fails --
    agree-or-drop, never a guess.
    """
    pkg = idx.file_pkg.get(file_id, "")
    type_imports = idx.file_type_imports.get(file_id, {})

    candidates: set = set()

    if type_simple in type_imports:
        imported_fq = type_imports[type_simple]
        imported_pkg = imported_fq.rpartition(".")[0]
        if imported_pkg in idx.internal_packages:
            candidates.add(imported_fq)
        # else: resolves to an external/unknown import -- contributes no
        # internal candidate (negative control: external factory result).

    if pkg:
        same_pkg_fq = idx.decl_fq_by_top_level_simple_name.get((pkg, type_simple))
        if same_pkg_fq:
            candidates.add(same_pkg_fq)

    nested_fq = f"{owner_fq}.{type_simple}"
    if nested_fq in idx.type_file_by_fq:
        candidates.add(nested_fq)

    if len(candidates) != 1:
        return None
    fq = next(iter(candidates))
    produced_file = idx.type_file_by_fq.get(fq)
    if not produced_file:
        return None
    return produced_file, fq.rsplit(".", 1)[-1]


def _resolve_producer_type_fq(
    idx: _Index, *, file_id: str, owner_fq: str, type_simple: str,
) -> Optional[Tuple[str, str, str]]:
    """Same resolution as `_resolve_producer_type`, but also returns the
    produced type's fully-qualified name -- needed by the PVIZ-071
    (PASS-21) receiver-binding join to look up `idx.class_methods` (keyed by
    fq), which the public `(produced_file, produced_class_simple)` shape
    does not carry."""
    pkg = idx.file_pkg.get(file_id, "")
    type_imports = idx.file_type_imports.get(file_id, {})

    candidates: set = set()
    if type_simple in type_imports:
        imported_fq = type_imports[type_simple]
        imported_pkg = imported_fq.rpartition(".")[0]
        if imported_pkg in idx.internal_packages:
            candidates.add(imported_fq)
    if pkg:
        same_pkg_fq = idx.decl_fq_by_top_level_simple_name.get((pkg, type_simple))
        if same_pkg_fq:
            candidates.add(same_pkg_fq)
    nested_fq = f"{owner_fq}.{type_simple}"
    if nested_fq in idx.type_file_by_fq:
        candidates.add(nested_fq)

    if len(candidates) != 1:
        return None
    fq = next(iter(candidates))
    produced_file = idx.type_file_by_fq.get(fq)
    if not produced_file:
        return None
    return produced_file, fq.rsplit(".", 1)[-1], fq


def _resolve_receiver_owner_fq(
    idx: _Index, *, file_id: str, pkg: str, caller_owner_fq: str,
    receiver_kind: str, receiver_name: Optional[str],
) -> Optional[str]:
    """PVIZ-071 (PASS-21): resolve the owner_fq of a PRODUCER call's own
    receiver (none|this|simple_name -- the exact same shape `recordMethodCall`
    captures), reusing the identical import/same-package identity used
    everywhere else in this module. Returns None for any ambiguous/unknown/
    external case -- never a guess."""
    if receiver_kind in ("none", "this"):
        return caller_owner_fq
    if receiver_kind == "simple_name" and receiver_name:
        type_imports = idx.file_type_imports.get(file_id, {})
        rn = receiver_name
        if rn in type_imports:
            candidate = type_imports[rn]
            candidate_pkg = candidate.rpartition(".")[0]
            if candidate_pkg in idx.internal_packages:
                return candidate
            return None  # external import -- no guess.
        if pkg and (pkg, rn) in idx.decl_fq_by_top_level_simple_name:
            return idx.decl_fq_by_top_level_simple_name[(pkg, rn)]
        return None
    return None


def _build_producer_hint_by_owner_method(
    idx: _Index,
) -> Dict[Tuple[str, str], Optional[Tuple[str, Mapping[str, Any]]]]:
    """PVIZ-071 (PASS-21) producer symbol lookup (section 12): indexed
    `(owner_fq, method_name) -> (declaring_file_id, hint)` join built once,
    O(producers), over the exact same canonical `producer_hints` evidence
    `build_java_producers` already consumes -- no duplicate factory
    inference. A method name that resolves to more than one DIFFERING
    produced type on the same owner (a theoretical overload-driven
    ambiguity the raw hint shape cannot distinguish by arity) maps to None
    -- ambiguous resolution creates no binding (section 2 invariant 9)."""
    out: Dict[Tuple[str, str], Optional[Tuple[str, Mapping[str, Any]]]] = {}
    for file_id in sorted(idx.producer_hints_by_file.keys()):
        for hint in idx.producer_hints_by_file[file_id]:
            owner_fq = str(hint.get("owner_fq") or "")
            name = str(hint.get("name") or "")
            if not owner_fq or not name:
                continue
            key = (owner_fq, name)
            if key in out:
                existing = out[key]
                if existing is not None and str(existing[1].get("type_simple") or "") == str(hint.get("type_simple") or ""):
                    continue
                out[key] = None  # conflicting producer evidence -- ambiguous.
            else:
                out[key] = (file_id, hint)
    return out


def build_java_producers(parse_cache: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """PVIZ-067 (PASS-19): canonical producer evidence for Java, normalized
    into the same language-neutral shape Python's `producers[]` already
    uses (FACTORY_CONSTRUCTION_CONTRACT.md) -- `producer_file`,
    `producer_symbol`, `produced_file`, `produced_class`, `evidence_kind`,
    `confidence`. The structural proof (every reachable return agrees on
    one constructed type) is done in Main.java (`recordProducerEvidence`);
    this function only resolves the proven bare type name to a concrete
    owned type using the existing import/same-package identity index.
    """
    idx = _build_index(parse_cache)
    out: List[Dict[str, Any]] = []
    for file_id, hints in idx.producer_hints_by_file.items():
        for hint in hints:
            owner_fq = str(hint.get("owner_fq") or "")
            name = str(hint.get("name") or "")
            type_simple = str(hint.get("type_simple") or "")
            evidence_kind = str(hint.get("evidence_kind") or "")
            if not owner_fq or not name or not type_simple or evidence_kind not in _PRODUCER_KIND_CONFIDENCE:
                continue
            resolved = _resolve_producer_type(idx, file_id=file_id, owner_fq=owner_fq, type_simple=type_simple)
            if resolved is None:
                continue
            produced_file, produced_class = resolved
            namer = idx.namers.get(file_id)
            member = namer.member(owner_fq, name, hint.get("param_types"), hint.get("param_types_fq")) if namer else name
            out.append(
                {
                    "producer_file": file_id,
                    "producer_symbol": make_symbol_id(file_id, name=f"{owner_fq}.{member}"),
                    "produced_file": produced_file,
                    "produced_class": produced_class,
                    "evidence_kind": evidence_kind,
                    "confidence": _PRODUCER_KIND_CONFIDENCE[evidence_kind],
                }
            )
    out.sort(key=lambda e: (e["producer_file"], e["producer_symbol"], e["produced_file"], e["produced_class"]))
    return out


_REASON_BY_TYPES = "java_overload_resolved_by_argument_types"
_REASON_IFACE_BY_TYPES = "java_interface_default_resolved_by_argument_types"
_REASON_CLASS_IFACE_AMBIGUOUS = "java_overload_ambiguous_class_interface_method"


def _known_direct_superinterfaces(idx: _Index, fq: str) -> List[str]:
    """PVIZ-192 (PASS-74): the exactly-known internal direct
    superinterfaces of `fq`, skipping (not failing on) external /
    unresolved / ambiguous entries."""
    if _is_anonymous_owner(idx, fq):
        iface, _d = _anonymous_creation_interface(idx, fq)
        return [iface] if iface else []
    hit = _type_iface_record(idx, fq)
    if hit is None:
        return []
    file_id, rec = hit
    out: List[str] = []
    for ent in rec.get("superinterfaces") or ():
        status, parent, _d, _w = _resolve_superinterface_entry(idx, file_id, fq, ent)
        if status == "internal" and parent:
            out.append(parent)
    return out


def _known_interface_closure(idx: _Index, chain: Sequence[str]) -> Tuple[bool, Dict[str, List[str]]]:
    """(complete, {iface: direct supers}): `_interface_closure` when it is
    not blocked; otherwise (PVIZ-192, PASS-74) the part of the closure that
    IS exactly known (complete=False) -- enough to prove that some
    interface overload exists, never enough to choose among interfaces."""
    detail, direct = _interface_closure(idx, chain)
    if not detail:
        return True, direct
    known: Dict[str, List[str]] = {}
    stack: List[str] = []
    for owner in chain:
        stack.extend(_known_direct_superinterfaces(idx, owner))
    while stack and len(known) < _MAX_INTERFACES:
        cur = stack.pop()
        if cur in known or cur in chain:
            continue
        known[cur] = _known_direct_superinterfaces(idx, cur)
        stack.extend(known[cur])
    return False, known


def _provably_distinct(a: Sequence[Optional[str]], b: Sequence[Optional[str]]) -> bool:
    """Some parameter position has two KNOWN, different types: the
    signatures cannot be override-equivalent (whatever a type variable in
    another position is instantiated to)."""
    return len(a) != len(b) or any(x is not None and y is not None and x != y for x, y in zip(a, b))


def _written_type_denotes(idx: _Index, file_id: str, owner_fq: str, written: Any, fq: str) -> bool:
    """PVIZ-238 (PASS-92, P82-RES-2): the type `written` inside `owner_fq`'s
    body in `file_id` provably denotes the type token `fq`, by Java's
    scoping order on import/solver evidence only: no visible local class
    and no (possibly inherited) member type of that name; then a
    single-type import, a same-package type, a fully-qualified spelling,
    an on-demand import of exactly `fq`'s package (a second on-demand
    source of the name would not compile) or java.lang. A matching simple
    name alone is never evidence (`T` under `import ext.*` is not `a.T`)."""
    raw = _strip_type_args(_ANNOTATION_RX.sub(" ", str(written or "")))
    want = str(fq or "")
    for suffix in ("...", "[]"):
        while raw.endswith(suffix) or want.endswith(suffix):
            if not (raw.endswith(suffix) and want.endswith(suffix)):
                return False
            raw, want = raw[: -len(suffix)], want[: -len(suffix)]
    if not raw or not want:
        return False
    if raw in _PRIMITIVES or want in _PRIMITIVES:
        return raw == want
    first, _, rest = raw.partition(".")

    def _qualify(base: str) -> str:
        return f"{base}.{rest}" if rest else base

    if _local_type_decision(idx, file_id, owner_fq, None, first)[0] != "none":
        return False
    for scope in [owner_fq] + _lexical_scopes(idx, file_id, owner_fq):
        if f"{scope}.{first}" in idx.type_files:
            return _qualify(f"{scope}.{first}") == want
        if first in idx.member_type_simple_names:
            inherited = _inherited_member_type_names(idx, scope)
            if inherited is None or first in inherited:
                return False
    imported = idx.file_type_imports.get(file_id, {}).get(first)
    if imported:
        return _qualify(imported) == want
    pkg = idx.file_pkg.get(file_id, "")
    same_pkg = f"{pkg}.{first}" if pkg else first
    if same_pkg in idx.type_files:
        return _qualify(same_pkg) == want
    if rest:
        return raw == want
    if any(f"{w}.{first}" == want for w in idx.file_wildcard_imports.get(file_id, ())):
        return True
    return first in _JAVA_LANG_NAMES and want == f"java.lang.{first}"


def _may_implement(
    class_tokens: Sequence[Optional[str]], class_written: Any,
    iface_tokens: Sequence[Optional[str]], iface_written: Any,
    denotes: Optional[Any] = None,
) -> bool:
    """PVIZ-219 (PASS-82): a class signature with UNKNOWN tokens may be the
    implementation of an interface signature only when every position with
    both tokens known agrees and every unknown class position is written
    with the interface's simple name (`q(Event)` under a wildcard import
    next to `K.q(u.Event)`). Anything else -- e.g. the class type variable
    in `m(X)` vs `I.m(String)` -- is a competing overload: the unknown token
    is non-distinct, never a proof of the class match.
    PVIZ-238 (PASS-92, P82-RES-2): `denotes(written, iface_token)` must
    also confirm, from the class file's import/solver evidence
    (`_written_type_denotes`), that the written class type IS the
    interface's type -- the `a.T` / `b.T` shape (same simple name, other
    package) is a competing overload (AMBIGUOUS), never a class match."""
    if None not in class_tokens or len(class_tokens) != len(iface_tokens):
        return False
    cw = list(class_written or ())
    iw = list(iface_written or ())
    if len(cw) != len(class_tokens) or len(iw) != len(iface_tokens):
        return False
    for ct, cwr, it, iwr in zip(class_tokens, cw, iface_tokens, iw):
        if ct is not None and it is not None:
            if ct != it:
                return False
        elif ct is None and it is not None:
            if str(cwr).rsplit(".", 1)[-1] != str(iwr).rsplit(".", 1)[-1]:
                return False
            if denotes is not None and not denotes(cwr, it):
                return False
    return True


def _class_interface_overload_tuple(
    idx: _Index, chain: Sequence[str], caller_owner_fq: str, name: str, arg_count: int,
    args: Optional[Sequence[Optional[str]]],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[List[str]]]]:
    """PVIZ-134 (PASS-59): a name found on the caller's COMPLETE superclass
    `chain` also competes with same-arity overloads declared by the chain's
    exactly-known interface closure (JLS 15.12.2: inherited interface
    members are candidates too; `m("x")` picks an interface default
    `m(String)` over a class `m(Object)`). Returns None when no interface
    signature provably differs from every class-chain signature (or the
    flags/class signatures are not exactly known) -- the class-chain
    outcome then stands as before. Otherwise the argument types choose:
    a class signature -> its nearest declaration; an interface signature
    -> the PVIZ-121 default choice for exactly that signature; nothing
    provable -> AMBIGUOUS, naming every candidate declaration as
    `possible_callee_symbols` (never an edge).

    PVIZ-192 (PASS-74): used on the unqualified/this., enclosing-scope and
    super. paths. A blocked closure (external/unresolved interface) still
    contributes its exactly-known part, and an interface parameter that is
    a type variable no longer hides a signature that some KNOWN position
    proves distinct: such cases become AMBIGUOUS unless the argument types
    exclude every interface competitor (an interface pick in a blocked
    closure stays AMBIGUOUS -- the maximally specific default cannot be
    chosen from part of the closure).
    Returns (status, confidence, reason, callee_file, callee_symbol,
    possible_callee_symbols)."""
    if name in _OBJECT_METHOD_NAMES:
        return None
    class_sigs: Dict[Any, Tuple[str, str, Sequence[Any]]] = {}
    for owner in chain:
        for decl in idx.class_methods.get(owner, {}).get(name, ()):
            file_id, _pc, is_vararg, param_types, is_private = decl
            if is_private and owner != caller_owner_fq:
                continue
            if not _arg_count_matches(decl, arg_count):
                continue
            tokens = _decl_param_tokens(idx, owner, name, decl)
            if tokens is None:
                return None  # no signature evidence at all
            # PVIZ-219 (PASS-82, P74-OBS-3): unknown class tokens (a type
            # variable, an unresolvable name) are kept as None -- never a
            # proof that the class signature is THE match; see below.
            sig = (tuple(tokens), is_vararg)
            class_sigs.setdefault(sig, (owner, file_id, decl))
    if not class_sigs:
        return None
    complete, direct = _known_interface_closure(idx, chain)
    iface_sigs: Dict[Any, Tuple[Any, Tuple[Optional[str], ...]]] = {}
    for iface in sorted(direct):
        for decl in idx.iface_decls.get(iface, {}).get(name, ()):
            if decl[6] is None or decl[7] is None:
                return None
            if decl[4] or decl[5]:  # private / static: not inherited
                continue
            if not _arg_count_matches(decl[:5], arg_count):
                continue
            tokens = _decl_param_tokens(idx, iface, name, decl)
            if tokens is None:
                continue  # no signature evidence
            if any(t is None for t in tokens) and not all(
                _provably_distinct(tokens, csig[0]) for csig in class_sigs
            ):
                continue  # e.g. `z(T)`: may be implemented by a class signature
            sig = (tuple(tokens), decl[2])
            if sig in class_sigs:
                continue  # implemented / overridden on the class chain
            if any(
                _may_implement(
                    csig[0], cval[2][3], tokens, decl[3],
                    denotes=lambda w, f, _o=cval[0], _f=cval[1]: _written_type_denotes(idx, _f, _o, w, f),
                )
                for csig, cval in class_sigs.items() if csig[1] == decl[2]
            ):
                continue  # an unknown class token may be this very signature
            iface_sigs.setdefault(sig, ((decl[3], decl[2]), tuple(tokens)))
    if not iface_sigs:
        return None

    class_keys = sorted(class_sigs, key=repr)
    iface_keys = sorted(iface_sigs, key=repr)
    cands = [(list(k[0]), k[1]) for k in class_keys] + [(list(k[0]), k[1]) for k in iface_keys]
    pick = _select_by_argument_types(idx, cands, args)
    if pick is not None and pick < len(class_keys):
        owner, file_id, decl = class_sigs[class_keys[pick]]
        return (
            CallStatus.RESOLVED_INTERNAL.value, 0.85, _REASON_BY_TYPES,
            file_id, _decl_symbol(idx, owner, name, decl), None,
        )
    if pick is not None and complete:
        raw_sig = iface_sigs[iface_keys[pick - len(class_keys)]][0]
        outcome, owner, fid, _d, sym = _select_interface_decl(idx, direct, name, arg_count, only_sig=raw_sig)
        if outcome == "resolved" and owner and fid:
            return (
                CallStatus.RESOLVED_INTERNAL.value, 0.85, _REASON_IFACE_BY_TYPES, fid, sym, None,
            )
        if outcome == "abstract":
            if owner and fid and sym:  # fork patch 0124
                return (CallStatus.RESOLVED_INTERNAL.value, _DECLARED_TARGET_CONFIDENCE,
                        _REASON_IFACE_DECLARED_TARGET, fid, sym, None)
            return (
                CallStatus.UNRESOLVED.value, 0.15, "java_interface_abstract_method_dynamic_dispatch",
                None, None, None,
            )
    iface_raw_sigs = {v[0] for v in iface_sigs.values()}
    possible = sorted(
        {_decl_symbol(idx, owner, name, decl) for owner, _fid, decl in class_sigs.values()}
        | {
            _decl_symbol(idx, iface, name, decl)
            for iface in sorted(direct)
            for decl in idx.iface_decls.get(iface, {}).get(name, ())
            if not (decl[4] or decl[5]) and _arg_count_matches(decl[:5], arg_count)
            and (decl[3], decl[2]) in iface_raw_sigs
        }
    )
    return CallStatus.AMBIGUOUS.value, 0.3, _REASON_CLASS_IFACE_AMBIGUOUS, None, None, possible


def _interface_tuple(
    idx: _Index, chain: Sequence[str], name: str, arg_count: int, reason_ok: str,
    args: Optional[Sequence[Optional[str]]] = None,
) -> Tuple[Optional[Tuple[str, float, str, Optional[str], Optional[str]]], bool]:
    """(status tuple or None, blocked) for `_resolve_interface_member`."""
    outcome, owner, fid, detail, sym = _resolve_interface_member(idx, chain, name, arg_count, args)
    if outcome == "resolved" and owner and fid:
        return (
            CallStatus.RESOLVED_INTERNAL.value, 0.85,
            _REASON_IFACE_BY_TYPES if detail == "by_types" else reason_ok,
            fid, sym,
        ), False
    if outcome == "abstract":
        if owner and fid and sym:  # fork patch 0124
            return (CallStatus.RESOLVED_INTERNAL.value, _DECLARED_TARGET_CONFIDENCE,
                    _REASON_IFACE_DECLARED_TARGET, fid, sym), False
        return (
            CallStatus.UNRESOLVED.value, 0.15, "java_interface_abstract_method_dynamic_dispatch", None, None,
        ), False
    if outcome == "ambiguous":
        reason = (
            "java_interface_default_conflict_ambiguous" if detail == "conflict"
            else "java_overload_ambiguous_interface_method"
        )
        return (CallStatus.AMBIGUOUS.value, 0.3, reason, None, None), False
    return None, outcome == "blocked"


# ---------------------------------------------------------------------------
# CR01-D: variable receivers typed by their declaration.
#
# javaparser_cli reports, for a `x.m()` receiver that is a local / parameter /
# lambda parameter / field (`declOf`, `this.x` via fieldDeclOf), the written
# declared type (`receiver_decl_type`) and the declaration kind
# (`receiver_decl`). The framework adapters already used it; the call graph
# discarded it. JLS 6.5.2: a name that is a variable in scope is an
# expression name, never a type name, so a declared variable receiver is
# typed by its declaration before any type-name tier. The member lookup runs
# on the declared type's superclass chain; the hit is an edge only when no
# internal subclass of the declared type overrides it (otherwise AMBIGUOUS
# java_typed_receiver_virtual_dispatch with the declaration and the overrides
# as possible callees, like TS PVIZ-259 / Go interface dispatch), and a hit
# on an abstract declaration is AMBIGUOUS dynamic dispatch -- never an edge. Arrays, primitives, `var`,
# type variables and unresolvable types stay unknown.
# ---------------------------------------------------------------------------

# Accuracy overhaul (DYNAMIC): Java's function types -- the functional interfaces that exist to hold a lambda or method
# reference -- by simple name, with the single abstract method a call through them names.
_JAVA_FUNCTIONAL_SAM = {
    "Function": "apply", "BiFunction": "apply", "UnaryOperator": "apply", "BinaryOperator": "apply",
    "IntFunction": "apply", "LongFunction": "apply", "DoubleFunction": "apply",
    "ToIntFunction": "applyAsInt", "ToLongFunction": "applyAsLong", "ToDoubleFunction": "applyAsDouble",
    "IntUnaryOperator": "applyAsInt", "LongUnaryOperator": "applyAsLong", "DoubleUnaryOperator": "applyAsDouble",
    "IntBinaryOperator": "applyAsInt", "LongBinaryOperator": "applyAsLong", "DoubleBinaryOperator": "applyAsDouble",
    "Supplier": "get", "IntSupplier": "getAsInt", "LongSupplier": "getAsLong", "DoubleSupplier": "getAsDouble",
    "BooleanSupplier": "getAsBoolean",
    "Consumer": "accept", "BiConsumer": "accept", "IntConsumer": "accept", "LongConsumer": "accept",
    "DoubleConsumer": "accept",
    "Predicate": "test", "BiPredicate": "test", "IntPredicate": "test", "LongPredicate": "test", "DoublePredicate": "test",
    "Runnable": "run", "Callable": "call",
}
_JAVA_FUNCTIONAL_PACKAGES = ("java.util.function.", "java.lang.", "java.util.concurrent.")


def _java_function_value_kind(type_fq: Optional[str], method: str, decl: Any) -> Optional[str]:
    """Accuracy overhaul (DYNAMIC): the `dynamic_kind` of `x.m()` when `x` is a parameter (lambda parameter included)
    or a field declared with a JDK functional interface and `m` is its single abstract method -- the call runs the
    function value `x` holds. A local is left alone (it may hold `this::foo`, known code)."""
    if not type_fq or decl not in ("param", "lambda_param", "field"):
        return None
    base = str(type_fq).split("<", 1)[0].strip()
    simple = base.rsplit(".", 1)[-1]
    if "." in base and not base.startswith(_JAVA_FUNCTIONAL_PACKAGES):
        return None
    if _JAVA_FUNCTIONAL_SAM.get(simple) != method:
        return None
    return "field" if decl == "field" else "parameter"


_JAVA_LANG_TYPES = frozenset({
    "Object", "String", "StringBuilder", "StringBuffer", "CharSequence", "Integer", "Long", "Short", "Byte",
    "Double", "Float", "Boolean", "Character", "Number", "Math", "System", "Thread", "Runnable", "Class",
    "ClassLoader", "Throwable", "Exception", "RuntimeException", "Error", "Iterable", "Comparable", "Enum",
    "AutoCloseable", "Process", "ProcessBuilder", "Runtime", "StackTraceElement", "ThreadLocal", "Void",
})


def _caller_type_params(idx: "_Index", file_id: str, rec: Mapping[str, Any]) -> Optional[frozenset]:
    owner = str(rec.get("caller_owner_fq") or "")
    name = str(rec.get("caller_name") or "")
    raw = rec.get("caller_param_types")
    pts = tuple(_strip_type_args(str(t)) for t in raw) if isinstance(raw, list) else None
    for va in (False, True):
        tps = idx.decl_type_params.get((owner, name, file_id, pts, va))
        if tps is not None:
            return tps
    return None


def _typed_receiver_owner(
    idx: "_Index", file_id: str, caller_owner_fq: str, rec: Mapping[str, Any], type_text: Any,
) -> Tuple[str, Optional[str]]:
    """("internal", fq) | ("external", fq or None) | ("unknown", None)."""
    raw = re.sub(r"@[\w.]+(\([^()]*\))?\s*", "", str(type_text or "")).strip()
    raw = re.sub(r"^final\s+", "", raw)
    if not raw or "?" in raw or "&" in raw or "|" in raw:
        return "unknown", None
    t = _strip_type_args(raw)
    if not t or t.endswith("[]") or t.endswith("...") or t in _PRIMITIVES or t == "var":
        return "unknown", None
    first = t.partition(".")[0]
    tps = _caller_type_params(idx, file_id, rec)
    if (tps is not None and first in tps) or (tps is None and re.fullmatch(r"[A-Z][A-Z0-9]?", first)):
        return "unknown", None
    status, fq, detail = _resolve_type_name(
        idx, file_id, caller_owner_fq, t, _rec_callable_key(idx, file_id, rec), in_body=True)
    if status == _SUPER_INTERNAL and fq:
        return "internal", fq
    if detail == "external_superclass":
        return "external", idx.file_type_imports.get(file_id, {}).get(first)
    if detail == "unresolved_superclass" and "." not in t and t in _JAVA_LANG_TYPES:
        return "external", f"java.lang.{t}"
    if t.startswith(("java.", "javax.", "jdk.")) and t not in idx.type_files and t not in idx.real_type_fqs:
        # a type written with its full JDK name (`java.util.ArrayList<String> items`), as for `new`
        return "external", t
    return "unknown", None


def _abstract_decl(idx: "_Index", owner_fq: Optional[str], name: str, sym: Optional[str]) -> bool:
    for d in idx.iface_decls.get(owner_fq or "", {}).get(name, ()):
        if d[7] and _decl_symbol(idx, str(owner_fq), name, tuple(d[:5])) == sym:
            return True
    return False


def _subclass_overrides(idx: "_Index", typed_fq: str, name: str, arg_count: int) -> List[str]:
    """CR01-D: declarations of `name` (arity-compatible, not private) in the internal transitive
    subclasses of `typed_fq` -- the overrides a virtual call on a `typed_fq` variable may run."""
    if idx.subclass_memo is None:
        subs: Dict[str, set] = {}
        for owner in list(idx.class_methods) + list(idx.class_supertype):
            chain, _end = _superclass_chain(idx, owner)
            for anc in chain[1:]:
                subs.setdefault(anc, set()).add(owner)
        idx.subclass_memo = subs
    out = []
    for sub in sorted(idx.subclass_memo.get(typed_fq, ())):
        for decl in idx.class_methods.get(sub, {}).get(name, ()):
            if not decl[4] and _arg_count_matches(decl, arg_count):
                out.append(_decl_symbol(idx, sub, name, decl))
    return out


# Fork patch 0124: a call whose DECLARED target is known but whose run-time target may be an override.
_DECLARED_TARGET_CONFIDENCE = 0.7
_REASON_TYPED_DECLARED_TARGET = "java_typed_receiver_declared_method_virtual_dispatch"
_REASON_IFACE_DECLARED_TARGET = "java_interface_declared_method_virtual_dispatch"


def _typed_member_tuple(
    idx: "_Index", typed_fq: str, caller_owner_fq: str, name: str, arg_count: int,
    args: Optional[Sequence[Optional[str]]],
) -> Tuple[Tuple[str, float, str, Optional[str], Optional[str]], Optional[List[str]]]:
    chain, chain_end = _superclass_chain(idx, typed_fq)
    outcome, owner_found, fid, _inherited, msym = _resolve_member(idx, chain, caller_owner_fq, name, arg_count, args)
    if outcome in ("resolved", "resolved_by_types"):
        # Fork patch 0124 (owner decision 2026-11-11): the DECLARED target is the edge. The declared
        # type may not be the run-time class (the member is abstract, or an internal subclass overrides
        # it), so the edge says so (reason `..._declared_method_virtual_dispatch`, lower confidence)
        # and the overrides that may run instead stay listed as possible callees. Such a call used to
        # be AMBIGUOUS with no edge (java_typed_receiver_abstract_method_dynamic_dispatch /
        # java_typed_receiver_virtual_dispatch).
        overrides = _subclass_overrides(idx, typed_fq, name, arg_count)
        if (overrides or _abstract_decl(idx, owner_found, name, msym)) and fid and msym:
            return (CallStatus.RESOLVED_INTERNAL.value, _DECLARED_TARGET_CONFIDENCE,
                    _REASON_TYPED_DECLARED_TARGET, fid, msym), (sorted(set(overrides)) or None)
        tup = (CallStatus.RESOLVED_INTERNAL.value, 0.85,
               _REASON_BY_TYPES if outcome == "resolved_by_types" else "java_typed_receiver_method_call", fid, msym)
        if chain_end == "complete":
            joint = _class_interface_overload_tuple(idx, chain, caller_owner_fq, name, arg_count, args)
            if joint is not None:
                return joint[:5], joint[5]
        return tup, None
    if outcome == "ambiguous":
        return (CallStatus.AMBIGUOUS.value, 0.3, "java_overload_ambiguous_typed_receiver_method", None, None), None
    if chain_end == "complete":
        tup, blocked = _interface_tuple(idx, chain, name, arg_count, "java_typed_receiver_interface_default_call", args)
        if tup is not None:
            return tup, None
        if not blocked:
            if name in _OBJECT_METHOD_NAMES:
                return (CallStatus.EXTERNAL.value, 0.8, "java_typed_receiver_object_method", None, None), None
            return (CallStatus.UNRESOLVED.value, 0.2, "java_typed_receiver_method_not_found", None, None), None
    return (CallStatus.UNRESOLVED.value, 0.2, "java_typed_receiver_member_possibly_inherited_from_external_type",
            None, None), None


def _qualified_this_tuple(
    idx: "_Index", file_id: str, caller_owner_fq: str, qualifier: str, name: str, arg_count: int,
    args: Optional[Sequence[Optional[str]]],
) -> Tuple[Tuple[str, float, str, Optional[str], Optional[str]], Optional[List[str]]]:
    """CR01-D: `Q.this.m()` -- Q names the caller's own class or a lexically
    enclosing one; m is looked up on THAT class's chain."""
    q = _strip_type_args(qualifier)
    scopes = [caller_owner_fq] + _lexical_scopes(idx, file_id, caller_owner_fq)
    hits = [sc for sc in scopes if sc == q or sc.endswith("." + q)]
    if not hits:
        return (CallStatus.UNRESOLVED.value, 0.15, "java_qualified_this_unknown_scope", None, None), None
    target = hits[0]
    chain, chain_end = _superclass_chain(idx, target)
    outcome, _owner, fid, _inh, msym = _resolve_member(idx, chain, target, name, arg_count, args)
    if outcome in ("resolved", "resolved_by_types"):
        tup = (CallStatus.RESOLVED_INTERNAL.value, 0.85,
               _REASON_BY_TYPES if outcome == "resolved_by_types" else "java_qualified_this_method_call", fid, msym)
        if chain_end == "complete":
            joint = _class_interface_overload_tuple(idx, chain, target, name, arg_count, args)
            if joint is not None:
                return joint[:5], joint[5]
        return tup, None
    if outcome == "ambiguous":
        return (CallStatus.AMBIGUOUS.value, 0.3, "java_overload_ambiguous_qualified_this_method", None, None), None
    if chain_end == "complete":
        tup, _blocked = _interface_tuple(idx, chain, name, arg_count, "java_qualified_this_interface_default_call", args)
        if tup is not None:
            return tup, None
        if not _blocked and name in _OBJECT_METHOD_NAMES:
            # `Panel.this.toString()` with no declaration in a fully known chain: java.lang.Object's method,
            # as for a typed receiver
            return (CallStatus.EXTERNAL.value, 0.8, "java_typed_receiver_object_method", None, None), None
    return (CallStatus.UNRESOLVED.value, 0.2, "java_qualified_this_method_not_found", None, None), None


def _enclosing_scope_tuple(
    idx: _Index, file_id: str, caller_owner_fq: str, name: str, arg_count: int,
    args: Optional[Sequence[Optional[str]]] = None,
) -> Tuple[Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[List[str]]]], bool]:
    """PVIZ-108 (PASS-43): an unqualified name that is not a member of the
    caller's own (complete) type is looked up on the lexically enclosing
    types of a MEMBER caller, innermost first, each with its own superclass
    chain and then its interfaces (JLS 15.12.1: the innermost type that has
    a member of that name decides; that also shadows single-static-imports).
    PVIZ-192 (PASS-74): a class-chain hit there competes with the enclosing
    type's interface overloads exactly like the caller's own chain
    (`_class_interface_overload_tuple`).
    Returns (status tuple incl. possible_callee_symbols, or None,
    incomplete): `incomplete` means an enclosing type's ancestry is not
    exactly known before the name was found, so nothing farther out (incl.
    a static import) may be used."""
    for scope in _lexical_scopes(idx, file_id, caller_owner_fq):
        chain, chain_end = _superclass_chain(idx, scope)
        outcome, owner, fid, inherited, sym = _resolve_member(idx, chain, scope, name, arg_count, args)
        tup: Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[List[str]]]] = None
        if outcome in ("resolved", "resolved_by_types") and owner and fid:
            tup = (
                CallStatus.RESOLVED_INTERNAL.value, 0.85,
                _REASON_BY_TYPES if outcome == "resolved_by_types"
                else "java_enclosing_inherited_method_call" if inherited else "java_enclosing_class_method_call",
                fid, sym, None,
            )
        elif outcome == "ambiguous":
            tup = (
                CallStatus.AMBIGUOUS.value, 0.3, "java_overload_ambiguous_enclosing_class_method", None, None, None,
            )
        if tup is not None:
            if chain_end == "complete":
                joint = _class_interface_overload_tuple(idx, chain, scope, name, arg_count, args)
                if joint is not None:
                    tup = joint
            return tup, False
        if chain_end != "complete":
            return None, True
        itup, blocked = _interface_tuple(
            idx, chain, name, arg_count, "java_enclosing_inherited_interface_default_method_call", args,
        )
        if itup is not None:
            return itup + (None,), False
        if blocked:
            return None, True
    return None, False


def _qualified_super_tuple(
    idx: _Index, caller_owner_fq: str, qualifier: str, name: str, arg_count: int,
    args: Optional[Sequence[Optional[str]]] = None,
) -> Tuple[str, float, str, Optional[str], Optional[str]]:
    """PVIZ-133 (PASS-43): `I.super.m()` resolves only when I is exactly one
    of the caller's DIRECT superinterfaces (matched as written in the
    implements/extends clause, or by its resolved fq) and the member chosen
    in I (I's own declarations plus its inherited ones, PVIZ-121 rules) is
    one known default. `Outer.super.m()` (an enclosing class's superclass)
    and every unknown case stay UNRESOLVED -- never the caller's own
    superclass chain."""
    def _unresolved(reason: str) -> Tuple[str, float, str, Optional[str], Optional[str]]:
        return CallStatus.UNRESOLVED.value, 0.15, reason, None, None

    q = _strip_type_args(qualifier)
    if not q:
        return _unresolved("java_qualified_super_not_modeled")
    if _is_anonymous_owner(idx, caller_owner_fq):
        lt = idx.super_evidence.get(caller_owner_fq) or []
        raws = [str(x) for x in ((lt[0][1].get("extends_raw") or []) if len(lt) == 1 else [])]
        iface, _d = _anonymous_creation_interface(idx, caller_owner_fq)
        entries: List[Tuple[str, Optional[str]]] = [(_strip_type_args(r), iface) for r in raws[:1]]
    else:
        hit = _type_iface_record(idx, caller_owner_fq)
        if hit is None:
            return _unresolved("java_qualified_super_not_modeled")
        rec_file, rec = hit
        entries = []
        for ent in rec.get("superinterfaces") or ():
            if not isinstance(ent, Mapping):
                continue
            raw = _strip_type_args(str(ent.get("raw") or ""))
            fq_s = str(ent.get("fq") or "")
            if fq_s and _solver_fq_contradicted(idx, rec_file, caller_owner_fq, raw, fq_s):
                fq_s = ""
            if fq_s:
                resolved: Optional[str] = fq_s if _exact_declared(idx, fq_s) is True else None
            elif raw:
                status, parent, _d = _resolve_type_name(idx, rec_file, caller_owner_fq, raw)
                resolved = parent if status == _SUPER_INTERNAL else None
            else:
                resolved = None
            entries.append((raw, resolved))
    matched = {resolved for raw, resolved in entries if q == raw or (resolved is not None and q == resolved)}
    if not matched:
        # Open defect D4: `Outer.super.m()` in an inner class: the member Outer's SUPERCLASS chain supplies,
        # on the enclosing instance. Outer is an enclosing class of the caller, named as written.
        cur = caller_owner_fq
        while "." in cur:
            cur = cur.rsplit(".", 1)[0]
            if cur in idx.type_files and (cur == q or cur.rsplit(".", 1)[-1] == q):
                chain, _end = _superclass_chain(idx, cur)
                if len(chain) > 1:
                    outcome, _owner, fid, _inh, msym = _resolve_member(idx, chain[1:], cur, name, arg_count, args)
                    if outcome in ("resolved", "resolved_by_types") and fid and msym:
                        return (CallStatus.RESOLVED_INTERNAL.value, 0.8, "java_enclosing_class_super_method_call",
                                fid, msym)
                break
        return _unresolved("java_qualified_super_not_modeled")
    if len(matched) != 1 or None in matched:
        return _unresolved("java_interface_super_target_unresolved")
    iface = next(iter(matched))
    assert iface is not None
    iface_hit = _type_iface_record(idx, iface)
    if iface_hit is None or str(iface_hit[1].get("type_kind") or "") != "interface":
        return _unresolved("java_interface_super_target_unresolved")
    if name in _OBJECT_METHOD_NAMES:
        return _unresolved("java_interface_qualified_super_method_not_found")

    # A default the interface declares ITSELF overrides whatever it inherits, so it decides even when the
    # interface also extends a type whose members are unknown here (`Stream extends Iterable<String>`).
    own_outcome, own_owner, own_fid, _own_detail, own_sym = _select_interface_decl(idx, {iface: []}, name, arg_count, args)
    if own_outcome == "resolved" and own_owner == iface and own_fid:
        return (
            CallStatus.RESOLVED_INTERNAL.value, 0.85, "java_interface_qualified_super_default_call",
            own_fid, own_sym,
        )

    detail, direct = _interface_closure(idx, [iface])
    if detail:
        return _unresolved("java_interface_super_ancestry_incomplete")
    own_supers, detail = _direct_superinterfaces(idx, iface)
    if own_supers is None:
        return _unresolved("java_interface_super_ancestry_incomplete")
    scope = dict(direct)
    scope[iface] = own_supers
    # the argument types choose among overloads of one arity (`Greeter.super.sign("note")`)
    outcome, owner, fid, detail, sym = _select_interface_decl(idx, scope, name, arg_count, args)
    if outcome == "resolved" and owner and fid:
        return (
            CallStatus.RESOLVED_INTERNAL.value, 0.85, "java_interface_qualified_super_default_call",
            fid, sym,
        )
    if outcome == "ambiguous":
        reason = (
            "java_interface_default_conflict_ambiguous" if detail == "conflict"
            else "java_overload_ambiguous_interface_method"
        )
        return CallStatus.AMBIGUOUS.value, 0.3, reason, None, None
    if outcome == "abstract":
        return _unresolved("java_interface_qualified_super_abstract_method")
    if outcome == "blocked":
        return _unresolved("java_interface_super_ancestry_incomplete")
    return _unresolved("java_interface_qualified_super_method_not_found")


def settle_kotlin_calls_into_java(parse_cache: Mapping[str, Any], jvm_view: Any, kotlin_rows: List[Dict[str, Any]]) -> int:
    """Recorded gap (Java <-> Kotlin), the other direction. The Kotlin compiler names the Java method a
    Kotlin call reaches, but the Kotlin analyzer cannot see Java overriders or count Java overloads, so it
    left such a call AMBIGUOUS with the method as its one possible callee
    (`kotlin_semantic_java_virtual_dispatch`, `kotlin_semantic_java_overload_unmapped`). With the Java index
    the question has an answer: the call is RESOLVED_INTERNAL (`kotlin_semantic_java_call`) when the method
    is the only declaration of its name in that class and no Java or Kotlin subclass declares it again.
    A Kotlin constructor call of a Java class (`JavaService()`, reported `kotlin_capitalised_call_unresolved`)
    resolves to the class's one declared constructor; several constructors are its possible callees.

    Rows are the call-graph artifact's dicts, changed in place. Returns how many were settled."""
    idx = _build_index(parse_cache, jvm_view)
    view = jvm_view if isinstance(jvm_view, Mapping) else {}
    kotlin_subtype_methods: Dict[str, set] = {}       # simple name of a supertype -> method names of Kotlin subtypes
    methods_by_owner: Dict[str, set] = {}
    for m in view.get("methods") or ():
        if isinstance(m, Mapping):
            methods_by_owner.setdefault(str(m.get("owner_fq") or ""), set()).add(str(m.get("name") or ""))
    for t in view.get("types") or ():
        if isinstance(t, Mapping):
            for sup in t.get("super_types") or ():
                simple = re.sub(r"[<(].*$", "", str(sup)).strip().rsplit(".", 1)[-1]
                if simple:
                    kotlin_subtype_methods.setdefault(simple, set()).update(methods_by_owner.get(str(t.get("fq") or ""), ()))
    files = view.get("files") or {}
    settled = 0
    for row in kotlin_rows:
        if not isinstance(row, dict):
            continue
        reason = str(row.get("reason") or "")
        if reason in ("kotlin_semantic_java_virtual_dispatch", "kotlin_semantic_java_overload_unmapped"):
            possible = row.get("possible_callee_symbols") or []
            if len(possible) != 1 or ".java#" not in str(possible[0]):
                continue
            java_file, _, member = str(possible[0]).partition("#")
            owner_fq, _, name = member.rpartition(".")
            decls = [d for d in idx.class_methods.get(owner_fq, {}).get(name, ()) if d[0] == java_file]
            if len(decls) != 1 or len(idx.type_files.get(owner_fq) or ()) != 1:
                continue
            if _subclass_overrides(idx, owner_fq, name, decls[0][1]):
                continue
            if name in kotlin_subtype_methods.get(owner_fq.rsplit(".", 1)[-1], ()):
                continue
            row.update(status=CallStatus.RESOLVED_INTERNAL.value, confidence=0.85, reason="kotlin_semantic_java_call",
                       callee_file=java_file, callee_symbol=_decl_symbol(idx, owner_fq, name, decls[0]),
                       possible_callee_symbols=None)
            settled += 1
        elif reason == "kotlin_capitalised_call_unresolved":
            info = files.get(str(row.get("caller_file") or ""))
            simple = str(row.get("callee_name") or "")
            if not isinstance(info, Mapping) or not simple or "." in simple:
                continue
            fq = (info.get("imports") or {}).get(simple) or (f"{info.get('package')}.{simple}" if info.get("package") else "")
            if not fq or fq in idx.foreign_types or fq not in idx.real_type_fqs or len(idx.type_files.get(fq) or ()) != 1:
                continue
            ctors = idx.ctor_decls.get(fq) or []
            if len(ctors) == 1:
                row.update(status=CallStatus.RESOLVED_INTERNAL.value, confidence=0.8,
                           reason="kotlin_java_constructor_call", callee_file=ctors[0][0],
                           callee_symbol=_decl_symbol(idx, fq, "<init>", ctors[0]), possible_callee_symbols=None)
                settled += 1
            elif len(ctors) > 1:
                row.update(status=CallStatus.AMBIGUOUS.value, confidence=0.4,
                           reason="kotlin_java_constructor_overload_unmapped", callee_file=None, callee_symbol=None,
                           possible_callee_symbols=sorted({_decl_symbol(idx, fq, "<init>", c) for c in ctors}))
                settled += 1
            else:
                # the Java class declares no constructor: the implicit default one runs; it has no declaration, so the call is
                # to the class's own `<init>` identity, as the Java analyzer reports its own such calls
                _only_file = sorted(idx.type_files.get(fq) or ())[0]
                row.update(status=CallStatus.RESOLVED_INTERNAL.value, confidence=0.8,
                           reason="kotlin_java_implicit_default_constructor_call", callee_file=_only_file,
                           callee_symbol=make_symbol_id(_only_file, name=f"{fq}.<init>"), possible_callee_symbols=None)
                settled += 1
    return settled


def build_java_call_graph(
    parse_cache: Mapping[str, Any], *, consume_producer_receivers: bool = True, jvm_view: Any = None,
) -> List[ResolvedCall]:
    """`consume_producer_receivers=False` is the PVIZ-071 (PASS-21) ablation
    switch (section 16): bypasses the receiver-binds join entirely so tests
    can prove the newly-resolved `java_factory_receiver_call` edges disappear
    when this consumption step is disabled, with no other behavior change.
    `jvm_view`: the Kotlin declarations Java code can see (Java <-> Kotlin calls)."""
    idx = _build_index(parse_cache, jvm_view)
    out: List[ResolvedCall] = []
    # Phase 4 audit G1 (chained receivers): the callee of every resolved call by the position of its name,
    # and the calls whose receiver is the result of another call, to be resolved once that call is.
    callee_at: Dict[Tuple[str, int, int], str] = {}
    chained: List[Tuple[int, str, str, Mapping[str, Any], int, Any]] = []
    # Open defect D8: calls on a `var` local that nothing typed. The variable is what its initializer call
    # returns (javaparser gives the initializer's position when the variable is never re-assigned), so these
    # are settled with the chained receivers below, by the declared return type of that call.
    var_bound: List[Tuple[int, str, str, Mapping[str, Any], int, Any]] = []

    # PVIZ-071 (PASS-21): producer symbol lookup, built once (section 12).
    producer_hint_by_owner_method = (
        _build_producer_hint_by_owner_method(idx) if consume_producer_receivers else {}
    )
    # (file_id) -> {(caller_owner_fq, caller_name, line, receiver_name, method): bind}
    receiver_bind_index: Dict[str, Dict[Tuple[str, str, int, str, str], Mapping[str, Any]]] = {}
    if consume_producer_receivers:
        for file_id, binds in idx.receiver_binds_by_file.items():
            bmap: Dict[Tuple[str, str, int, str, str], Mapping[str, Any]] = {}
            for b in binds:
                try:
                    bline = int(b.get("line") or 0)
                except Exception as _exc:
                    swallowed("analyzer/java/java_call_graph:build_java_call_graph", _exc)
                    continue
                bkey = (
                    str(b.get("caller_owner_fq") or ""),
                    str(b.get("caller_name") or ""),
                    bline,
                    str(b.get("receiver_name") or ""),
                    str(b.get("method") or ""),
                )
                bmap[bkey] = b
            receiver_bind_index[file_id] = bmap

    for file_id, pf in parse_cache.items():
        if str(getattr(pf, "parse_status", "") or "") not in ("ok", "warn"):
            continue

        pkg = idx.file_pkg.get(file_id, "")
        type_imports = idx.file_type_imports.get(file_id, {})
        static_imports = idx.file_static_imports.get(file_id, {})

        for rec in getattr(pf, "method_calls", None) or ():
            if not isinstance(rec, Mapping):
                continue

            caller_owner_fq = str(rec.get("caller_owner_fq") or "")
            caller_name = str(rec.get("caller_name") or "")
            if not caller_owner_fq or not caller_name:
                continue

            caller_is_synthetic = str(rec.get("caller_owner_kind") or "member") != "member"
            if caller_is_synthetic and (
                caller_owner_fq not in idx.local_types or _exact_declared(idx, caller_owner_fq) is not True
            ):
                # Synthetic owner colliding with a real declared type (or not
                # backed by local_types evidence): no exact caller identity.
                continue

            if rec.get("caller_kind") == "initializer":
                # Recorded gap: a call in a field initializer or an initializer block runs when the class
                # (static) or an instance is initialized. The caller is the class.
                caller_symbol = make_symbol_id(file_id, name=caller_owner_fq)
            else:
                caller_symbol = make_symbol_id(file_id, name=f"{caller_owner_fq}.{_caller_member_name(idx, file_id, rec)}")

            name = str(rec.get("name") or "")
            receiver_kind = str(rec.get("receiver_kind") or "other")
            receiver_name = rec.get("receiver_name")
            arg_count_raw = rec.get("arg_count")
            arg_count = int(arg_count_raw) if isinstance(arg_count_raw, (int, float)) else 0
            if rec.get("reference"):
                arg_count = -1
            line = rec.get("line")
            line_int = int(line) if isinstance(line, (int, float)) else None

            status: str
            callee_file: Optional[str] = None
            callee_symbol: Optional[str] = None
            callee_name: Optional[str] = name or None
            receiver: Optional[str] = str(receiver_name) if receiver_name else None
            confidence = 0.0
            reason = "java_unresolved"
            possible_callees: Optional[List[str]] = None
            dynamic_kind: Optional[str] = None
            # PVIZ-134 (PASS-59): syntactically evident argument types.
            args = _arg_type_tokens(idx, file_id, caller_owner_fq, rec, arg_count)

            def _accept(outcome: str, file_id_found: Optional[str], sym: Optional[str], reason_ok: str, reason_ambiguous: str):
                if outcome in ("resolved", "resolved_by_types"):
                    return (
                        CallStatus.RESOLVED_INTERNAL.value, 0.85,
                        _REASON_BY_TYPES if outcome == "resolved_by_types" else reason_ok,
                        file_id_found, sym,
                    )
                if outcome == "ambiguous":
                    return CallStatus.AMBIGUOUS.value, 0.3, reason_ambiguous, None, None
                return None

            if receiver_kind == "none" or receiver_kind == "this":
                resolved_tuple = None

                chain, chain_end = _superclass_chain(idx, caller_owner_fq)
                outcome, owner_found, fid, inherited, msym = _resolve_member(
                    idx, chain, caller_owner_fq, name, arg_count, args,
                )
                if outcome in ("resolved", "resolved_by_types"):
                    resolved_tuple = _accept(
                        outcome, fid, msym,
                        "java_inherited_superclass_method_call" if inherited else "java_self_class_method_call",
                        "",
                    )
                elif outcome == "ambiguous":
                    resolved_tuple = _accept(
                        outcome, None, None, "",
                        "java_overload_ambiguous_superclass_method" if inherited
                        else "java_overload_ambiguous_same_class_method",
                    )

                # PVIZ-134: a class-chain match competes with distinct
                # same-arity overloads of the exactly-known interfaces.
                if resolved_tuple is not None and chain_end == "complete":
                    joint = _class_interface_overload_tuple(idx, chain, caller_owner_fq, name, arg_count, args)
                    if joint is not None:
                        resolved_tuple, possible_callees = joint[:5], joint[5]

                # The class declares the name with other argument counts only (`write(Object)` beside an
                # inherited default `write(String, int)`): none of them can take this call, so an interface
                # member decides. It was reported as an ambiguous class overload and went no further.
                no_class_overload = (
                    outcome == "ambiguous" and chain_end == "complete"
                    and _no_class_overload_takes(idx, chain, caller_owner_fq, name, arg_count)
                )
                class_tuple = resolved_tuple
                if no_class_overload:
                    resolved_tuple = None

                # PVIZ-121: class members (incl. the whole complete superclass
                # chain) were not hit -- inherited interface members.
                iface_blocked = False
                if resolved_tuple is None and chain_end == "complete":
                    resolved_tuple, iface_blocked = _interface_tuple(
                        idx, chain, name, arg_count, "java_inherited_interface_default_method_call", args,
                    )
                if no_class_overload and resolved_tuple is None:
                    resolved_tuple = class_tuple  # no interface member either: the earlier answer stands

                # The caller's own type is exactly known only with a complete
                # superclass chain AND unblocked interface ancestry; otherwise
                # an external/unresolved supertype may declare `name`, which
                # would shadow enclosing members and static imports alike.
                # 2026-12-02: an anonymous class of a JDK interface (`new Runnable() {..}`) whose members the helper
                # read: a name the interface has is its member; a name it lacks is not blocked by it
                # (its supertypes are then that interface and Object, both fully known, whatever the chain walk said)
                jdk_iface = _jdk_creation_methods(idx, caller_owner_fq) if caller_is_synthetic else None
                jdk_iface_miss = False
                if jdk_iface is not None and resolved_tuple is None and receiver_kind == "none":
                    if name in jdk_iface or name in _OBJECT_METHODS:
                        resolved_tuple = (CallStatus.EXTERNAL.value, 0.75, "java_external_interface_method_call",
                                          None, None)
                    else:
                        iface_blocked = False
                        jdk_iface_miss = True
                own_complete = (chain_end == "complete" or jdk_iface_miss) and not iface_blocked
                # 2026-12-02: the chain stops at a JDK superclass whose members the helper read by reflection:
                # a name it has is its member (EXTERNAL); a name it lacks continues to the enclosing classes
                jdk_names = _jdk_super_methods(idx, chain[-1]) if chain_end == "external_superclass" else None
                if resolved_tuple is None and receiver_kind == "none" and jdk_names is not None and not iface_blocked:
                    if name in jdk_names:
                        resolved_tuple = (CallStatus.EXTERNAL.value, 0.75, "java_external_superclass_method_call",
                                          None, None)
                    else:
                        # 2026-12-03 (review): the interfaces of the chain's classes come before the enclosing
                        # classes. `class Watchdog extends Thread implements Closer { void run() { close(); } }`
                        # inside `Server` bound to `Server.close`; an interface the repository does not declare
                        # may have the name, so the caller's own type is then not completely known.
                        resolved_tuple, iface_blocked = _interface_tuple(
                            idx, chain, name, arg_count, "java_inherited_interface_default_method_call", args,
                        )
                        own_complete = resolved_tuple is None and not iface_blocked

                if resolved_tuple is None and caller_is_synthetic and receiver_kind == "none" and own_complete:
                    # A miss inside a local / anonymous class whose own supertypes are all known (a local class
                    # without supertypes, an anonymous class of a repository interface): the name is a member
                    # of a lexically enclosing class, looked up as for a member class. This was never tried,
                    # so `new Greeter() { public String greet() { return prefix(); } }` did not reach `prefix`.
                    enc_tuple, _enc_incomplete = _enclosing_scope_tuple(
                        idx, file_id, caller_owner_fq, name, arg_count, args,
                    )
                    if enc_tuple is not None:
                        resolved_tuple, possible_callees = enc_tuple[:5], enc_tuple[5]

                if resolved_tuple is None and caller_is_synthetic:
                    # PVIZ-047: a miss inside a local/anonymous class may be a
                    # lexically-enclosing class member (which would also
                    # shadow static imports) -- not guessed when the class has
                    # a supertype whose members are unknown.
                    resolved_tuple = (
                        CallStatus.UNRESOLVED.value, 0.15, "java_unresolved_local_or_anonymous_scope_call",
                        None, None,
                    )

                # PVIZ-108: lexically enclosing types (member callers) beat a
                # static import.
                enclosing_incomplete = False
                if resolved_tuple is None and receiver_kind == "none" and own_complete:
                    enc_tuple, enclosing_incomplete = _enclosing_scope_tuple(
                        idx, file_id, caller_owner_fq, name, arg_count, args,
                    )
                    if enc_tuple is not None:
                        resolved_tuple, possible_callees = enc_tuple[:5], enc_tuple[5]

                if resolved_tuple is None and receiver_kind == "none" and name in static_imports and not own_complete:
                    # PVIZ-109 / PVIZ-136: the static import is only one of
                    # the candidates -- absence of an inherited member is not
                    # proven.
                    resolved_tuple = (
                        CallStatus.AMBIGUOUS.value, 0.3,
                        "java_static_import_vs_incomplete_superclass_chain" if chain_end != "complete"
                        else "java_static_import_vs_incomplete_interface_ancestry",
                        None, None,
                    )

                if (
                    resolved_tuple is None and receiver_kind == "none" and name in static_imports
                    and not enclosing_incomplete
                ):
                    owner_fq = static_imports[name]
                    outcome3, fid3, sym3 = _resolve_in_owner(idx, owner_fq, name, arg_count, args)
                    resolved_tuple = _accept(
                        outcome3, fid3, sym3,
                        "java_static_imported_method_call",
                        "java_overload_ambiguous_static_imported_method",
                    )
                    if resolved_tuple is None:
                        owner_pkg = owner_fq.rpartition(".")[0]
                        if owner_pkg not in idx.internal_packages:
                            resolved_tuple = (
                                CallStatus.EXTERNAL.value, 0.75, "java_external_static_import_call",
                                None, None,
                            )

                if resolved_tuple is None:
                    if chain_end == "cycle":
                        unresolved_reason = "java_inheritance_cycle_unresolved"
                    elif chain_end != "complete":
                        unresolved_reason = "java_unresolved_inherited_chain_incomplete"
                    elif iface_blocked:
                        unresolved_reason = "java_unresolved_interface_ancestry_incomplete"
                    elif enclosing_incomplete:
                        unresolved_reason = "java_unresolved_enclosing_scope_incomplete"
                    else:
                        unresolved_reason = "java_unresolved_unqualified_call"
                    resolved_tuple = (
                        CallStatus.UNRESOLVED.value, 0.15, unresolved_reason,
                        None, None,
                    )
                    if unresolved_reason == "java_unresolved_unqualified_call":
                        # Fork patch 0102 (CALLGRAPH-01): the caller's own class chain and enclosing scopes are exactly known and
                        # do not declare `name`, and every `import static pkg.Owner.*;` of the file names a class outside the
                        # repository -- so a call that compiles can only come from one of those external owners
                        # (`assertEquals` under `import static org.junit.Assert.*;`). An internal wildcard owner could supply
                        # the name and is never modeled here, so its presence keeps the call UNRESOLVED.
                        wild = idx.file_static_wildcards.get(file_id, ())
                        if wild and all(w not in idx.type_files and w not in idx.real_type_fqs for w in wild):
                            resolved_tuple = (
                                CallStatus.EXTERNAL.value, 0.6, "java_external_static_wildcard_import_call",
                                None, None,
                            )

                status, confidence, reason, callee_file, callee_symbol = resolved_tuple

            elif receiver_kind == "super":
                chain, _chain_end = _superclass_chain(idx, caller_owner_fq)
                if len(chain) > 1:
                    outcome, owner_found, fid, _inh, msym = _resolve_member(
                        idx, chain[1:], caller_owner_fq, name, arg_count, args,
                    )
                    resolved_tuple = _accept(
                        outcome, fid, msym,
                        "java_super_qualified_method_call",
                        "java_overload_ambiguous_super_method",
                    )
                    # PVIZ-192 (PASS-74): the superclass chain's hit competes
                    # with the interface overloads the SUPERCLASS inherits.
                    if resolved_tuple is not None and _chain_end == "complete":
                        joint = _class_interface_overload_tuple(
                            idx, chain[1:], caller_owner_fq, name, arg_count, args,
                        )
                        if joint is not None:
                            resolved_tuple, possible_callees = joint[:5], joint[5]
                    if resolved_tuple is None and _chain_end == "complete":
                        # PVIZ-121: a default inherited by the superclass.
                        resolved_tuple, _blocked = _interface_tuple(
                            idx, chain[1:], name, arg_count, "java_super_inherited_interface_default_call", args,
                        )
                    if resolved_tuple is not None:
                        status, confidence, reason, callee_file, callee_symbol = resolved_tuple
                    elif (_chain_end == "external_superclass"
                          and not any(name in idx.class_methods.get(c, {}) for c in chain[1:])):
                        # Open defect M5: no superclass of the repository declares a method of this name and
                        # the chain ends in a class from outside it: that class supplies the method.
                        status, confidence, reason = (
                            CallStatus.EXTERNAL.value, 0.75, "java_super_external_superclass_method_call",
                        )
                    else:
                        status, confidence, reason = (
                            CallStatus.AMBIGUOUS.value, 0.25, "java_super_method_not_found_in_superclass",
                        )
                elif _chain_end == "external_superclass":
                    # M5: the direct superclass is from outside the repository
                    status, confidence, reason = (
                        CallStatus.EXTERNAL.value, 0.75, "java_super_external_superclass_method_call",
                    )
                else:
                    status, confidence, reason = (
                        CallStatus.AMBIGUOUS.value, 0.25, "java_super_call_unknown_superclass",
                    )

            elif receiver_kind == "qualified_super":
                status, confidence, reason, callee_file, callee_symbol = _qualified_super_tuple(
                    idx, caller_owner_fq, str(receiver_name or ""), name, arg_count, args,
                )

            elif receiver_kind == "qualified_this" and receiver_name:
                (status, confidence, reason, callee_file, callee_symbol), possible_callees = _qualified_this_tuple(
                    idx, file_id, caller_owner_fq, str(receiver_name), name, arg_count, args,
                )

            elif (receiver_kind == "simple_name" and receiver_name and rec.get("receiver_decl")
                  and _typed_receiver_owner(idx, file_id, caller_owner_fq, rec, rec.get("receiver_decl_type"))[0] != "unknown"):
                # CR01-D: a declared variable receiver (JLS 6.5.2: never a type name here).
                tkind, tfq = _typed_receiver_owner(idx, file_id, caller_owner_fq, rec, rec.get("receiver_decl_type"))
                if tkind == "internal" and tfq:
                    (status, confidence, reason, callee_file, callee_symbol), possible_callees = _typed_member_tuple(
                        idx, tfq, caller_owner_fq, name, arg_count, args,
                    )
                else:
                    status, confidence, reason = (
                        CallStatus.EXTERNAL.value, 0.8, "java_typed_receiver_external_type",
                    )
                    _dyn = _java_function_value_kind(tfq, name, rec.get("receiver_decl"))
                    if _dyn is not None:
                        # accuracy overhaul (owner decision 2026-12-10): `parse.apply(s)` with `parse` a Function
                        # parameter / field runs whatever lambda or method reference it holds -- DYNAMIC, not the JDK
                        status, confidence, reason = CallStatus.DYNAMIC.value, 0.8, "java_functional_value_call"
                        dynamic_kind = _dyn

            elif receiver_kind == "simple_name" and receiver_name:
                rn = str(receiver_name)
                owner_fq: Optional[str] = None
                is_external = False

                local_state, local_fq = _local_type_decision(idx, file_id, caller_owner_fq, _rec_callable_key(idx, file_id, rec), rn)
                if local_state == "local" and local_fq:
                    # PVIZ-049 (PASS-64): the one local class visible here
                    # (`L.staticM()`, Java 16+ static members of locals).
                    owner_fq = local_fq
                elif local_state == "blocked":
                    # PVIZ-047: a visible local class of this name may shadow
                    # the import/same-package type at this call site.
                    pass
                elif rn in type_imports:
                    candidate = type_imports[rn]
                    candidate_pkg = candidate.rpartition(".")[0]
                    if candidate_pkg in idx.internal_packages:
                        owner_fq = candidate
                    else:
                        is_external = True
                elif pkg and (pkg, rn) in idx.decl_fq_by_top_level_simple_name:
                    owner_fq = idx.decl_fq_by_top_level_simple_name[(pkg, rn)]

                if is_external:
                    status, confidence, reason = (
                        CallStatus.EXTERNAL.value, 0.8, "java_external_import_qualified_call",
                    )
                elif owner_fq:
                    outcome, fid, osym = _resolve_in_owner(idx, owner_fq, name, arg_count, args)
                    if outcome == "not_found":
                        # A static method is inherited: `RoundShapes.square()` is `Shapes.square()` when
                        # RoundShapes declares no `square`. The named class alone was looked at. The nearest
                        # superclass of the repository that declares the name decides.
                        for _anc in _superclass_chain(idx, owner_fq)[0][1:]:
                            outcome, fid, osym = _resolve_in_owner(idx, _anc, name, arg_count, args)
                            if outcome != "not_found":
                                break
                    resolved_tuple = _accept(
                        outcome, fid, osym,
                        "java_class_qualified_method_call",
                        "java_overload_ambiguous_class_qualified_method",
                    )
                    if resolved_tuple is not None:
                        status, confidence, reason, callee_file, callee_symbol = resolved_tuple
                    else:
                        status, confidence, reason = (
                            CallStatus.UNRESOLVED.value, 0.2, "java_qualified_target_method_not_found",
                        )
                else:
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.15, "java_unknown_receiver_or_local_variable",
                    )
                    # PVIZ-071 (PASS-21): `rn` is not a static-class qualifier
                    # -- it may be a local variable statically bound (within
                    # this method's own body only, by recordReceiverBinds) to
                    # the result of a canonical, already-proven producer
                    # call. Resolve via the indexed join ONLY -- never a
                    # second, independent producer guess.
                    bkey = (caller_owner_fq, caller_name, line_int or 0, rn, name)
                    bind = receiver_bind_index.get(file_id, {}).get(bkey)
                    if bind is not None:
                        prod_recv_kind = str(bind.get("producer_receiver_kind") or "")
                        prod_recv_name = bind.get("producer_receiver_name")
                        prod_method = str(bind.get("producer_method") or "")
                        producer_owner_fq = _resolve_receiver_owner_fq(
                            idx, file_id=file_id, pkg=pkg, caller_owner_fq=caller_owner_fq,
                            receiver_kind=prod_recv_kind,
                            receiver_name=str(prod_recv_name) if prod_recv_name else None,
                        )
                        if producer_owner_fq and prod_method:
                            hit = producer_hint_by_owner_method.get((producer_owner_fq, prod_method))
                            if hit is not None:
                                hint_file_id, hint = hit
                                type_simple = str(hint.get("type_simple") or "")
                                evidence_kind = str(hint.get("evidence_kind") or "")
                                if type_simple and evidence_kind in _PRODUCER_KIND_CONFIDENCE:
                                    produced = _resolve_producer_type_fq(
                                        idx, file_id=hint_file_id, owner_fq=producer_owner_fq,
                                        type_simple=type_simple,
                                    )
                                    if produced is not None:
                                        produced_file, _produced_simple, produced_fq = produced
                                        outcome4, fid4, sym4 = _resolve_in_owner(idx, produced_fq, name, arg_count)
                                        if outcome4 == "resolved" and fid4:
                                            status, confidence, reason = (
                                                CallStatus.RESOLVED_INTERNAL.value, 0.8,
                                                "java_factory_receiver_call",
                                            )
                                            callee_file = fid4
                                            callee_symbol = sym4

            elif receiver_kind in ("new", "this_ctor", "super_ctor"):
                # Phase 4 audit G1: constructor calls (never recorded before).
                receiver = str(receiver_name) if receiver_name else receiver_kind.split("_", 1)[0]
                if receiver_kind == "new":
                    tkind, tfq = _constructed_type(idx, file_id, caller_owner_fq, rec, receiver_name)
                elif receiver_kind == "this_ctor":
                    tkind, tfq = "internal", caller_owner_fq
                else:
                    chain, _chain_end = _superclass_chain(idx, caller_owner_fq)
                    tkind, tfq = ("internal", chain[1]) if len(chain) > 1 else (
                        ("external", None) if _chain_end != "complete" else ("object", None))
                if tkind == "internal" and tfq:
                    status, confidence, reason, callee_file, callee_symbol = _constructor_tuple(idx, tfq, arg_count, args)
                elif tkind == "external":
                    status, confidence, reason = (
                        CallStatus.EXTERNAL.value, 0.8, "java_external_type_constructor_call",
                    )
                elif tkind == "object":
                    # `super()` of a class without an `extends` clause: java.lang.Object
                    status, confidence, reason = (
                        CallStatus.EXTERNAL.value, 0.9, "java_external_type_constructor_call",
                    )
                else:
                    status, confidence, reason = (
                        CallStatus.UNRESOLVED.value, 0.1, "java_constructor_type_unresolved",
                    )

            elif (rec.get("receiver_decl") == "field"
                  and _typed_receiver_owner(idx, file_id, caller_owner_fq, rec, rec.get("receiver_decl_type"))[0] != "unknown"):
                # CR01-D: `this.f.m()` -- f typed by its field declaration.
                tkind, tfq = _typed_receiver_owner(idx, file_id, caller_owner_fq, rec, rec.get("receiver_decl_type"))
                if tkind == "internal" and tfq:
                    (status, confidence, reason, callee_file, callee_symbol), possible_callees = _typed_member_tuple(
                        idx, tfq, caller_owner_fq, name, arg_count, args,
                    )
                else:
                    status, confidence, reason = (
                        CallStatus.EXTERNAL.value, 0.8, "java_typed_receiver_external_type",
                    )
                    _dyn = _java_function_value_kind(tfq, name, rec.get("receiver_decl"))
                    if _dyn is not None:
                        # accuracy overhaul (owner decision 2026-12-10): `parse.apply(s)` with `parse` a Function
                        # parameter / field runs whatever lambda or method reference it holds -- DYNAMIC, not the JDK
                        status, confidence, reason = CallStatus.DYNAMIC.value, 0.8, "java_functional_value_call"
                        dynamic_kind = _dyn

            else:
                status, confidence, reason = (
                    CallStatus.UNRESOLVED.value, 0.1, "java_complex_receiver_expression",
                )
                # Phase 4 audit G1: `new T(..).m()` -- the receiver's type is written at the call.
                if rec.get("recv_new"):
                    tkind, tfq = _constructed_type(idx, file_id, caller_owner_fq, rec, rec.get("recv_new"))
                    if tkind == "internal" and tfq:
                        (status, confidence, reason, callee_file, callee_symbol), possible_callees = _typed_member_tuple(
                            idx, tfq, caller_owner_fq, name, arg_count, args,
                        )
                        reason = reason.replace("java_typed_receiver", "java_constructed_receiver", 1)
                    elif tkind == "external":
                        status, confidence, reason = (
                            CallStatus.EXTERNAL.value, 0.8, "java_constructed_receiver_external_type",
                        )
                elif isinstance(rec.get("recv_call"), Mapping):
                    chained.append((len(out), file_id, caller_owner_fq, rec, arg_count, args))
                elif isinstance(rec.get("recv_field"), Mapping) and idx.foreign_instances:
                    # Java <-> Kotlin: `Registry.INSTANCE.lookup(..)` / `Greeter.Companion.create()`.
                    rf = rec["recv_field"]
                    tkind, tfq = _typed_receiver_owner(idx, file_id, caller_owner_fq, rec, rf.get("scope"))
                    held = idx.foreign_instances.get((tfq, str(rf.get("name") or ""))) if tkind == "internal" and tfq else None
                    if held:
                        (status, confidence, reason, callee_file, callee_symbol), possible_callees = _typed_member_tuple(
                            idx, held, caller_owner_fq, name, arg_count, args,
                        )

            if callee_symbol and status == CallStatus.RESOLVED_INTERNAL.value:
                if callee_symbol in idx.generated_members:
                    # The target exists only after annotation processing: it has an identity, no source.
                    reason = "java_lombok_generated_member"
                elif callee_symbol in idx.foreign_members:
                    reason = "java_kotlin_declaration_call"

            _pos = rec.get("pos")
            if (callee_symbol and status == CallStatus.RESOLVED_INTERNAL.value
                    and isinstance(_pos, list) and len(_pos) == 2):
                callee_at[(file_id, int(_pos[0]), int(_pos[1]))] = callee_symbol
            # 2026-12-02: a reassigned `var` has no binding, but `receiver_var_init` (its initializer call) still
            # gives its static type (JLS 14.4.1); only the declared return type is used from it, below.
            _rb = rec.get("receiver_binding") or rec.get("receiver_var_init")
            # a local without a written type is a `var` (javaparser gives no type for it)
            if (status == CallStatus.UNRESOLVED.value and str(rec.get("receiver_decl_type") or "var").strip() == "var"
                    and rec.get("receiver_decl") == "local" and isinstance(_rb, list) and len(_rb) == 2):
                var_bound.append((len(out), file_id, caller_owner_fq, rec, arg_count, args))

            # PVIZ-191 (PASS-74): legacy per-(owner, name) aliases, only
            # where the signature-qualified id differs.
            caller_legacy = make_symbol_id(file_id, name=f"{caller_owner_fq}.{caller_name}")
            callee_legacy = _legacy_symbol(callee_symbol)
            out.append(
                ResolvedCall(
                    language="java",
                    caller_file=file_id,
                    caller_symbol=caller_symbol,
                    caller_legacy_symbol=caller_legacy if caller_legacy != caller_symbol else None,
                    callee_legacy_symbol=callee_legacy if callee_legacy != callee_symbol else None,
                    status=status,
                    confidence=confidence,
                    reason=reason,
                    callee_file=callee_file,
                    callee_symbol=callee_symbol,
                    line=line_int,
                    receiver=receiver,
                    callee_name=callee_name,
                    possible_callee_symbols=possible_callees,
                    dynamic_kind=dynamic_kind if status == CallStatus.DYNAMIC.value else None,
                )
            )

    # Phase 4 audit G1: `a.b().c()`. The receiver of `c` is what `b` returns; when `b` is resolved to a
    # declared method, its WRITTEN return type (read where it is declared) types the receiver, and `c`
    # resolves like a call on a typed variable. A generic or external return type decides nothing (a type
    # variable) or makes the call external. Repeated so that chains of any length resolve link by link.
    for _round in range(8):
        progressed = False
        for at, file_id, caller_owner_fq, rec, arg_count, args in chained + var_bound:
            c = out[at]
            is_var = not isinstance(rec.get("recv_call"), Mapping)
            if is_var:
                if c.status != CallStatus.UNRESOLVED.value:
                    continue
                rb = rec.get("receiver_binding") or rec["receiver_var_init"]
                inner = callee_at.get((file_id, int(rb[0]), int(rb[1])))
            else:
                if c.reason != "java_complex_receiver_expression":
                    continue
                rc = rec["recv_call"]
                try:
                    inner = callee_at.get((file_id, int(rc.get("line")), int(rc.get("col"))))
                except (TypeError, ValueError) as _exc:
                    swallowed("analyzer/java/java_call_graph:build_java_call_graph", _exc)
                    inner = None
            ret = idx.returns_by_symbol.get(inner) if inner else None
            if ret is None:
                continue
            ret_type, decl_owner, decl_file = ret
            tkind, tfq = _typed_receiver_owner(idx, decl_file, decl_owner, {}, ret_type)
            if tkind == "internal" and tfq:
                (status, confidence, reason, callee_file, callee_symbol), possible = _typed_member_tuple(
                    idx, tfq, caller_owner_fq, str(rec.get("name") or ""), arg_count, args,
                )
                reason = reason.replace("java_typed_receiver", "java_call_result_receiver", 1)
                if is_var and status == CallStatus.UNRESOLVED.value:
                    continue      # still undecided: the record keeps the reason it had
            elif tkind == "external":
                status, confidence, reason, callee_file, callee_symbol, possible = (
                    CallStatus.EXTERNAL.value, 0.75, "java_call_result_receiver_external_type", None, None, None,
                )
            else:
                continue
            if callee_symbol and status == CallStatus.RESOLVED_INTERNAL.value:
                if callee_symbol in idx.generated_members:
                    reason = "java_lombok_generated_member"
                elif callee_symbol in idx.foreign_members:
                    reason = "java_kotlin_declaration_call"
            c.status, c.confidence, c.reason = status, confidence, reason
            c.callee_file, c.callee_symbol, c.possible_callee_symbols = callee_file, callee_symbol, possible
            callee_legacy = _legacy_symbol(callee_symbol)
            c.callee_legacy_symbol = callee_legacy if callee_legacy != callee_symbol else None
            _pos = rec.get("pos")
            if (callee_symbol and status == CallStatus.RESOLVED_INTERNAL.value
                    and isinstance(_pos, list) and len(_pos) == 2):
                callee_at[(file_id, int(_pos[0]), int(_pos[1]))] = callee_symbol
            progressed = True
        if not progressed:
            break

    # Overhaul phase 3 (the rule fork patches 0104 / 0105 / 0110 gave Rust, Kotlin, PHP and C#): a call still open on an
    # untyped receiver whose METHOD NAME no declaration of the repository carries can only reach code outside it
    # (`assertThat(x).isEqualTo(y)`, `builder.hasMessageThat()`). Not applied where names can exist without a
    # declaration: Lombok (generated members), Kotlin declarations seen from Java, record components.
    if not (idx.generated_members or idx.foreign_members or idx.foreign_types) and not any(
        imp.startswith("lombok.") for imps in idx.file_type_imports.values() for imp in imps.values()
    ):
        declared_names: set = set()
        for methods in idx.class_methods.values():
            declared_names.update(methods.keys())
        for comps in idx.file_record_components.values():
            declared_names.update(comps)
        for c in out:
            if (
                c.status == CallStatus.UNRESOLVED.value and c.callee_name
                and c.reason in _JAVA_NAME_NOWHERE_REASONS
                and c.callee_name not in declared_names and c.callee_name != "<init>"
            ):
                c.status, c.confidence, c.reason = CallStatus.EXTERNAL.value, 0.6, "java_method_not_declared_in_repository"

    out.sort(
        key=lambda c: (c.caller_file, c.line or 0, c.caller_symbol, c.callee_name or "", c.status)
    )
    return out
