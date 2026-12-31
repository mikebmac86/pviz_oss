# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class JavaImport:
    """
    Normalized representation of a Java import statement.

    Examples:
      import foo.bar.Baz;        -> target="foo.bar.Baz", is_wildcard=False, is_static=False
      import foo.bar.*;          -> target="foo.bar",     is_wildcard=True,  is_static=False
      import static foo.Baz.*;   -> target="foo.Baz",     is_wildcard=True,  is_static=True
    """

    target: str
    is_wildcard: bool
    is_static: bool


@dataclass(frozen=True)
class JavaParsedFile:
    """
    Normalized per-file Java parse result.

    The original compatibility surface remains intentionally small:
      - classes
      - functions
      - globals
      - all_exports
      - loc_code

    Richer JavaParser-derived evidence is carried in additive fields below so
    FolderIndex and artifact construction can make conservative, evidence-based
    dependency decisions without requiring all existing callers to change.
    """

    # ---------------------------------------------------------------------
    # Existing compatibility surface
    # ---------------------------------------------------------------------

    path: Path
    parse_status: str                 # "ok" | "warn" | "partial" | "error"
    error_snippet: Optional[str]

    package: Optional[str]

    classes: List[str]                # top-level or nested types; simple names or "Outer.Inner"
    functions: List[str]              # methods + constructors, compatibility aggregate
    globals: List[str]                # fields/constants/enum constants/record components aggregate
    all_exports: List[str]            # public surface, best effort

    loc_code: Optional[int]           # nonblank, non-comment LOC

    # ---------------------------------------------------------------------
    # Import declarations
    # ---------------------------------------------------------------------

    # Structured import declarations. Preserve target + wildcard + static
    # together so downstream edge policy does not have to reconstruct them.
    imports: Optional[List[JavaImport]] = None

    # Raw import targets as observed by the parser, primarily diagnostics and
    # compatibility for older consumers.
    imports_raw: Optional[List[str]] = None

    # Convenience projections derived from imports.
    imports_static: Optional[List[str]] = None          # targets from static imports
    imports_wildcard: Optional[List[str]] = None        # targets from wildcard imports

    # ---------------------------------------------------------------------
    # Declaration and member detail
    # ---------------------------------------------------------------------

    # Fully-qualified declared type names when known. Member types only
    # (top-level and nested-in-member): since PVIZ-110 (PASS-51) a local
    # class/record (and any type inside a local, anonymous or enum-constant
    # body) is never listed here or in `classes` -- it would masquerade as a
    # member type `pkg.Outer.L`.
    classes_fq: Optional[List[str]] = None

    # PVIZ-110 (PASS-51): the non-member declared types above, under their
    # synthetic owner identity (`pkg.Outer$1L`, `pkg.Outer$1L.Inner`,
    # `pkg.E$X$1N`, ... -- the same ids local_types/local_method_decls use).
    local_declared_types_fq: Optional[List[str]] = None

    # Preserve separate member categories from the CLI rather than requiring
    # downstream consumers to reverse-engineer the compatibility aggregates.
    methods: Optional[List[str]] = None
    constructors: Optional[List[str]] = None
    fields: Optional[List[str]] = None
    enum_constants: Optional[List[str]] = None
    record_components: Optional[List[str]] = None

    # ---------------------------------------------------------------------
    # Resolution-derived source evidence
    # ---------------------------------------------------------------------

    # Raw and resolved type/reference observations. refs_fq is the key
    # evidence needed to convert a package wildcard import into a concrete,
    # non-speculative internal dependency when resolution succeeds.
    refs_raw: Optional[List[str]] = None
    refs_fq: Optional[List[str]] = None

    # Raw and resolved object-construction (`new Foo(...)`) type evidence.
    # Tracked separately from refs_* so construction/instantiation edges do
    # not get conflated with field/param/cast/method-call-scope type usage.
    constructs_raw: Optional[List[str]] = None
    constructs_fq: Optional[List[str]] = None

    # Raw and resolved inheritance relationships.
    extends: Optional[List[str]] = None
    extends_fq: Optional[List[str]] = None
    implements: Optional[List[str]] = None
    implements_fq: Optional[List[str]] = None

    # Annotation inventory. Existing fields remain compatible with current
    # callers; annotations_fq preserves JavaParser resolution when available.
    annotations: Optional[Dict[str, int]] = None
    annotations_fq: Optional[List[str]] = None
    decl_annotations: Optional[Dict[str, List[str]]] = None

    # ---------------------------------------------------------------------
    # Java module-system metadata
    # ---------------------------------------------------------------------

    is_module_info: bool = False
    module_requires: Optional[List[str]] = None
    module_exports: Optional[List[str]] = None
    module_opens: Optional[List[str]] = None
    module_uses: Optional[List[str]] = None
    module_provides: Optional[List[str]] = None

    # ---------------------------------------------------------------------
    # Parse diagnostics and primary declaration metadata
    # ---------------------------------------------------------------------

    primary_type: Optional[str] = None
    primary_type_fq: Optional[str] = None
    problems: Optional[List[str]] = None

    # ---------------------------------------------------------------------
    # Function-level call-graph evidence (PVIZ-005 PASS-9 / PVIZ-037)
    # ---------------------------------------------------------------------

    # One entry per MethodCallExpr inside a method/constructor body with an
    # exact caller owner identity (see Main.java's callerContextOf/
    # scopeIdentity). Each entry:
    #   {caller_owner_fq, caller_name, name, receiver_kind, receiver_name,
    #    arg_count, caller_owner_kind, line}
    # PVIZ-047 (PASS-33): caller_owner_kind is member | local | anonymous |
    # local_member. Non-member owners use a synthetic owner fq
    # (`<enclosing>$<k><Name>` for a named local class, `<enclosing>$<k>` for
    # an anonymous class body, structural source-order ordinal) and also
    # carry caller_lexical_enclosing_fq / caller_lexical_enclosing_callable
    # as metadata only. Calls in field initializers/initializer blocks have
    # no caller and are not emitted. PVIZ-112 (PASS-51): methods of an
    # enum-constant class body have caller_owner_kind enum_constant and the
    # synthetic owner `<enum fq>$<CONSTANT>` (an anonymous subclass of the
    # enum; local_class_supertypes records the enum as its superclass).
    # receiver_kind is one of: none | this | super | qualified_super |
    # simple_name | other. qualified_super (PASS-43) is `T.super.m()` with
    # receiver_name = T as written.
    method_calls: Optional[List[Dict[str, Any]]] = None

    # Phase 7 (2026-12-02): `static final String` fields of member types (any field of an interface):
    # {owner_fq, name, init (an argument fact of the initializer)}, for URLs built from constants.
    string_consts: Optional[List[Dict[str, Any]]] = None

    # 2026-12-02: JDK superclasses of the file's classes with every method name they have: [{fq, methods}]
    jdk_type_methods: Optional[List[Dict[str, Any]]] = None

    # One entry per method declaration with a durable owner identity. Each
    # entry: {owner_fq, name, param_count, is_vararg, is_static}. Used for
    # callee-side overload-safe resolution (argument-count matching).
    method_decls: Optional[List[Dict[str, Any]]] = None

    # One entry per class (not interface) with a durable owner identity that
    # declares an `extends` clause. Each entry:
    #   {owner_fq, extends_fq: [...], extends_raw: [...]}
    # extends_fq is the JavaParser-resolved fully-qualified supertype name
    # when symbol solving succeeded; extends_raw is the unresolved source
    # text, used as a same-package fallback when resolution is unavailable.
    # Needed for `super.foo()` call-graph resolution.
    class_supertypes: Optional[List[Dict[str, Any]]] = None

    # PVIZ-067 (PASS-19): one entry per method declaration whose body
    # structurally proves it constructs and returns exactly one concrete
    # type on every reachable return (agree-or-drop; see Main.java's
    # recordProducerEvidence doc comment). Each entry:
    #   {owner_fq, name, type_simple, evidence_kind}
    # `type_simple` is the bare simple name of the constructed type --
    # resolution to a concrete (file, class) happens in Python
    # (java_call_graph.py), reusing the same import/same-package index used
    # for method-call resolution. evidence_kind is one of: direct_return,
    # local_constructed_return, branch_agreement.
    producer_hints: Optional[List[Dict[str, Any]]] = None

    # PVIZ-071 (PASS-21): one entry per `local.method(...)` call site whose
    # receiver, at that point in the enclosing method body, is unambiguously
    # bound (direct assignment, simple alias, or agreeing if/else branches --
    # never a parameter/field/container) to the result of exactly one
    # top-level call expression. Each entry:
    #   {caller_owner_fq, caller_name, line, receiver_name, method,
    #    producer_receiver_kind, producer_receiver_name, producer_method}
    # `producer_receiver_kind`/`producer_receiver_name` describe how the
    # PRODUCER call itself was invoked (none|this|simple_name, same encoding
    # as method_calls' receiver_kind/receiver_name) so Python can resolve the
    # producer's owner_fq with the exact same import/same-package index used
    # everywhere else -- never a second identity scheme. Resolution of
    # `producer_method` to a canonical `producer_hints` entry (and from there
    # to a produced type) happens entirely in java_call_graph.py.
    receiver_binds: Optional[List[Dict[str, Any]]] = None

    # PVIZ-047 (PASS-33): local/anonymous type evidence, deliberately kept
    # OUT of method_decls/class_supertypes (whose consumers -- method
    # ownership / dead-code candidates -- only model durable member owners).
    #   local_types:            {fq, owner_kind, lexical_enclosing_fq,
    #                            simple_name, qualname_fq,
    #                            lexical_enclosing_callable}
    #   local_method_decls:     method_decls shape + owner_kind,
    #                            lexical_enclosing_fq
    #   local_class_supertypes: {owner_fq, owner_kind, lexical_enclosing_fq,
    #                            extends_fq, extends_raw, creation_kind,
    #                            [creation_fq (PASS-43, anonymous bodies,
    #                            only when solved)], shadowed_by_local_type}
    local_types: Optional[List[Dict[str, Any]]] = None
    local_method_decls: Optional[List[Dict[str, Any]]] = None
    local_class_supertypes: Optional[List[Dict[str, Any]]] = None

    # PVIZ-219 (PASS-82): constructor declarations (member and local owners;
    # method_decls shape without is_static/is_default/is_abstract/annotations,
    # name "<init>"). Only the `<init>(...)` caller identity of overloaded
    # constructors reads them -- never method ownership / callee resolution.
    # method_decls / local_method_decls / constructor_decls / producer_hints
    # carry `param_types_fq` (and method_calls `caller_param_types_fq`) only
    # when the written signature collides with a sibling's (`m(T)` next to
    # `<T> m(T)`): positional solver identities, null where unknown.
    constructor_decls: Optional[List[Dict[str, Any]]] = None
    # Recorded gap (Lombok): per type with a Lombok annotation on itself or a field:
    # {owner_fq, simple_name, annotations, fields: [{name, type, is_static, is_final, has_init,
    # annotations}]}. The call graph derives the generated accessors, constructors and builder.
    lombok_types: Optional[List[Dict[str, Any]]] = None
    # FW-10 (campaign PVIZ-FRAMEWORK-20261020, pass F02): per-declaration
    # annotation facts {target_kind, owner_fq, name, [param_types,
    # param_index, param_name | field_type], line, annotations: [{name, fq,
    # fq_source, members}]}; framework adapters only (the leaf
    # `annotations` lists and file-wide sets are unchanged).
    annotation_facts: Optional[List[Dict[str, Any]]] = None

    # PVIZ-121 (PASS-38): per-type direct superinterface evidence, one entry
    # per class/interface/enum/record with an exact (member or local) owner:
    #   {owner_fq, owner_kind, type_kind, superinterfaces: [{raw, fq}]}
    # Only java_call_graph.py's interface default-method resolution reads it.
    type_interfaces: Optional[List[Dict[str, Any]]] = None

    # PVIZ-152 (PASS-51): type-solver bindings the CLI rejected because a
    # single-type import names a different type than the same-package type
    # the solver picked (see Main.java uncontradictedFq). Audit only, at most
    # 32 per file: {context, written, solver_fq, import}.
    solver_rejected_bindings: Optional[List[Dict[str, Any]]] = None