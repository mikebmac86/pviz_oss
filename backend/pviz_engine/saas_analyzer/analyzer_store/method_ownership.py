# SPDX-License-Identifier: AGPL-3.0-only
# analyzer_store/method_ownership.py
"""
Cross-language method ownership join (PVIZ-051 / PASS-16).

Problem this module solves
---------------------------
Python has class-qualified method identity end to end: NodeFacts carries a
per-class ``methods`` list (``classes_detailed``), and dead_code.py groups
method candidates by ``(class_name, method_name)`` before deciding whether a
method is used. Every other supported language (Java, Kotlin, Go, Rust,
Ruby, TypeScript/JavaScript) only carries FLAT function/method name lists at
file granularity in NodeFacts -- there is no "which type declared this
method" fact available to dead_code.py for those languages. That forces
polymorphic/override suppression to operate at file granularity: if file A
is linked to file B by any inherit/extends/implements edge, ANY method name
declared in A protects a same-named method in B, even if the two methods
belong to unrelated classes that happen to live in the same two files.

This module does NOT re-parse source. Every per-language parser already
emits enough raw structure to recover "declaring type -> method" for that
language (see OWNERSHIP_EVIDENCE_BASELINE.md for the inventory); this module
is a thin, language-specific ADAPTER layer that reads the already-parsed
per-language cache (the same `parse_cache` / decl-evidence structures each
language's own call-graph builder already consumes) and emits one shared,
language-neutral contract:

    MethodOwnership: (language, file, owner_kind, owner_id, method_name,
                       method_symbol_id)

plus a best-effort, one-hop OwnerSupertype relation (child owner -> parent
owner) wherever the parser exposes extends/implements/trait-impl/receiver
evidence.

`method_symbol_id` is built with the SAME `make_symbol_id` helper used by
every per-language call-graph resolver (analyzer_store/call_graph_types.py),
so ownership identities and call-graph callee identities are always
comparable by plain string equality -- never joined by bare method name.

Unresolved ownership stays unresolved: if a parser does not expose enough
structure to name an owner (e.g. a Python-style module-level function, or a
TS/JS function that isn't a class member), no MethodOwnership record is
emitted for it. No name-only guessing, no filename-based owner inference.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer_store.call_graph_types import TS_JS_STATIC_SEGMENT, make_symbol_id, ts_js_member_name
from analyzer_store.parent_resolution import OWNER_IDENTITY_RESOLUTIONS

METHOD_OWNERSHIP_SCHEMA_VERSION = "method_ownership@v1"

# Owner kinds (language-neutral; see METHOD_OWNERSHIP_CONTRACT.md).
OWNER_KIND_CLASS = "class"
OWNER_KIND_INTERFACE = "interface"
OWNER_KIND_OBJECT = "object"
OWNER_KIND_RECEIVER_TYPE = "receiver_type"
OWNER_KIND_IMPL_TARGET = "impl_target"
OWNER_KIND_TRAIT = "trait"
OWNER_KIND_SINGLETON_CLASS = "singleton_class"
OWNER_KIND_MODULE = "module"
# PVIZ-118 (PASS-57): a Rust trait DECLARATION (owner_id = module-qualified
# trait identity). Peer evidence only: OwnershipIndex lets its method names
# feed polymorphic_peer_methods() of the proven trait-impl owners, but never
# lists it as a dead-code method-candidate owner -- trait methods are a
# contract whose dynamic/generic call sites the Rust resolver cannot see.
OWNER_KIND_TRAIT_DECLARATION = "trait_declaration"
# PVIZ-221 (PASS-83): a TS interface DECLARATION (owner_identity
# `<file>#<Interface>`). Peer evidence only, like a Rust trait declaration:
# its member names feed polymorphic_peer_methods() of the classes proven to
# implement it (and of interfaces extending it), never dead-code candidates.
OWNER_KIND_INTERFACE_DECLARATION = "interface_declaration"
_PEER_EVIDENCE_ONLY_OWNER_KINDS = frozenset({OWNER_KIND_TRAIT_DECLARATION, OWNER_KIND_INTERFACE_DECLARATION})


@dataclass(frozen=True)
class MethodOwnership:
    language: str
    file: str
    owner_kind: str
    owner_id: str
    method_name: str
    method_symbol_id: str
    is_static: Optional[bool] = None
    # PVIZ-050 (PASS-17): raw per-declaration runtime-hook metadata leaf
    # names (Java/Kotlin annotation simple names, Rust attribute names,
    # TS/JS decorator names) when the per-language parser exposes them at
    # declaration granularity. Empty when the language/parser has no such
    # evidence -- never guessed from the method name or file content.
    raw_metadata: Tuple[str, ...] = ()
    # Language-neutral metadata kind for `raw_metadata` (see
    # RUNTIME_HOOK_EVIDENCE_CONTRACT.md): "annotation" | "attribute" |
    # "decorator" | "". Empty iff raw_metadata is empty.
    metadata_kind: str = ""
    # PVIZ-083 (PASS-40, Kotlin) / PVIZ-153 (PASS-51, Java: the `@Override`
    # annotation): the declaration carries an explicit override marker. Two SEPARATE facts: `is_override` (syntactic,
    # always exact) and `override_parent_evidence` -- whether the analyzed
    # internal hierarchy contains an overridden declaration at all
    # ("internal_member" | "incomplete_ancestry" | "no_internal_member").
    # Neither names the overridden declaration: no parent identity is ever
    # inferred from the modifier. Both are omitted unless is_override.
    is_override: bool = False
    override_parent_evidence: str = ""
    # PVIZ-138 (PASS-42, Ruby only): the exact owner-qualified method
    # identity when `owner.method_name` is not enough to tell same-name
    # methods of one owner apart -- Ruby `Owner#m` (instance) vs `Owner.m`
    # (singleton), the same spelling the Ruby call graph uses. Omitted
    # when empty.
    qualified_name: str = ""
    # PVIZ-078 (PASS-63, Go first): collision-safe owner identity parallel to
    # the display/join name `owner_id` -- `<package key>.<Type>`
    # (go_package_identity). When present, OwnershipIndex keys every
    # cross-file owner table (method union, supertype parents/children) by
    # it instead of `owner_id`, so same-named types in two packages never
    # share polymorphic peers. Omitted when empty. Rust (PASS-73) and, since
    # PVIZ-205 (PASS-75), TypeScript/JavaScript (`<file>#<Owner>`) too.
    owner_identity: str = ""
    # PVIZ-191 (PASS-74, Java only): when method_symbol_id is a
    # signature-qualified overload identity (`file#p.C.m(String)`,
    # method_name `m(String)`), the pre-PASS-74 per-(owner, name) id
    # (`file#p.C.m`) all overloads of that name shared -- a join alias for
    # older consumers, never a separate method. Omitted when empty.
    legacy_symbol_id: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "language": self.language,
            "file": self.file,
            "owner_kind": self.owner_kind,
            "owner_id": self.owner_id,
            "method_name": self.method_name,
            "method_symbol_id": self.method_symbol_id,
        }
        if self.owner_identity:
            d["owner_identity"] = self.owner_identity
        if self.is_static is not None:
            d["is_static"] = self.is_static
        if self.raw_metadata:
            d["raw_metadata"] = list(self.raw_metadata)
            d["metadata_kind"] = self.metadata_kind
        if self.is_override:
            d["is_override"] = True
            d["override_parent_evidence"] = self.override_parent_evidence
        if self.qualified_name:
            d["qualified_name"] = self.qualified_name
        if self.legacy_symbol_id:
            d["legacy_symbol_id"] = self.legacy_symbol_id
        return d


@dataclass(frozen=True)
class FieldMetadata:
    """PVIZ-066 (PASS-52, TS/JS only): raw decorator leaf names on one class
    FIELD, owner-qualified exactly like a MethodOwnership record
    (`field_symbol_id` = `file#Owner.field`). Kept in its own artifact list,
    never in `records`, so field decorators are never read as method
    runtime-hook evidence."""

    language: str
    file: str
    owner_kind: str
    owner_id: str
    field_name: str
    field_symbol_id: str
    raw_metadata: Tuple[str, ...]
    metadata_kind: str
    is_static: Optional[bool] = None

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "language": self.language,
            "file": self.file,
            "owner_kind": self.owner_kind,
            "owner_id": self.owner_id,
            "field_name": self.field_name,
            "field_symbol_id": self.field_symbol_id,
            "raw_metadata": list(self.raw_metadata),
            "metadata_kind": self.metadata_kind,
        }
        if self.is_static is not None:
            d["is_static"] = self.is_static
        return d


@dataclass(frozen=True)
class OwnerSupertype:
    """One-hop child-owner -> parent-owner relation (extends/implements/
    trait-impl/receiver-via-embedding). `file` anchors the relation to the
    file that declared the child owner, for languages where owner_id alone
    is not globally unique (e.g. same class name in two unrelated packages)."""

    language: str
    file: str
    owner_id: str
    parent_owner_id: str
    # PVIZ-061 (PASS-26): how `parent_owner_id` was proven. Populated by:
    #   - Kotlin (PASS-26): analyzer_store/kotlin_symbol_identity.py
    #     resolution order, plus "cycle_rejected";
    #   - Rust (PASS-35): trait-impl proofs from
    #     analyzer/rust/rust_trait_identity.py (only proven impls emit a
    #     relation, so every Rust value is an internal-identity proof);
    #   - Java (PASS-43): every relation, via
    #     java_call_graph.java_superclass_resolver ("unresolved" fallback);
    #     since PASS-59 (PVIZ-167) also superinterface relations via
    #     java_superinterface_resolver.
    #   - Go (PASS-63, PVIZ-078): struct embedding -- "same_package" /
    #     "explicit_import" (owner ids are then package-qualified
    #     identities), "external_import" (parent is
    #     `ext:<import path>.<Type>`) or "unresolved" (raw text).
    #   - Ruby (PASS-75, PVIZ-205): RubyAncestry.parent_relations, i.e.
    #     rubyextract's statement-exact `ancestry` facts -- superclass /
    #     include / prepend resolved by the exact lexical constant lookup
    #     ("lexical_constant"), else "external_constant" / "ambiguous" /
    #     "dynamic" / "unresolved" with the raw spelling;
    #   - TypeScript/JavaScript (PASS-75, PVIZ-205): every relation, via
    #     ts_js_call_graph.ts_js_parent_resolver (the call graph's own
    #     `extends` resolution): "same_file" / "lexical_scope" /
    #     "explicit_import" / "default_import" / "reexport" with the
    #     parent's `<file>#<Class>` owner identity, else "external_import" /
    #     "external_global" / "dynamic_expression" / "unresolved" /
    #     "ambiguous" with the raw spelling.
    # Since PASS-75 every language populates it (the empty value is kept
    # only for pre-PASS-75 artifacts). The vocabulary is shared
    # (analyzer_store/parent_resolution.py). A relation whose resolution is
    # NOT an internal-identity proof ("unresolved", "ambiguous",
    # "external_import", "external_qualified", "cycle_rejected", ...) is
    # still emitted for auditability, but OwnershipIndex never joins on it
    # (its parent id is raw text, not an owner identity).
    parent_resolution: str = ""
    # PVIZ-167 / PVIZ-172 (PASS-59): which source clause declared the
    # relation, kept structurally distinct: "extends" (a class's
    # superclass), "implements" (a class/enum/record superinterface) or
    # "interface_extends" (Java: an interface's own `extends` clause).
    # Reported by Java and TypeScript/JavaScript, and "embeds" by Go (PASS-63:
    # struct embedding); empty (and omitted) elsewhere.
    # Informational -- OwnershipIndex joins every kind alike.
    relation_kind: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "language": self.language,
            "file": self.file,
            "owner_id": self.owner_id,
            "parent_owner_id": self.parent_owner_id,
        }
        if self.parent_resolution:
            d["parent_resolution"] = self.parent_resolution
        if self.relation_kind:
            d["relation_kind"] = self.relation_kind
        return d


@dataclass
class MethodOwnershipArtifact:
    schema_version: str
    language: str
    records: List[MethodOwnership] = field(default_factory=list)
    supertypes: List[OwnerSupertype] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)
    # PVIZ-066 (PASS-52): omitted from to_dict when empty.
    field_metadata: List[FieldMetadata] = field(default_factory=list)
    # PVIZ-251 (campaign PVIZ-FRAMEWORK-20261020, pass F03): Java
    # constructors and local / anonymous-class methods -- declarations with a
    # call-graph identity but no ownership record (never a `records` entry,
    # so OwnershipIndex / dead code are unchanged). Navigation rows only
    # (builders_method_symbols); omitted from to_dict when empty.
    declaration_rows: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "schema_version": self.schema_version,
            "language": self.language,
            "records": [r.to_dict() for r in self.records],
            "supertypes": [s.to_dict() for s in self.supertypes],
            "meta": dict(self.meta),
        }
        if self.field_metadata:
            d["field_metadata"] = [f.to_dict() for f in self.field_metadata]
        if self.declaration_rows:
            d["declaration_rows"] = [dict(r) for r in self.declaration_rows]
        return d


def _safe_str(x: Any) -> str:
    try:
        return str(x).strip()
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Java
# ---------------------------------------------------------------------------

# PVIZ-153: most to least permissive for dead-code credit (see
# analyzer/java/java_dead_code_override.py).
_JAVA_OVERRIDE_EVIDENCE_ORDER = ("incomplete_ancestry", "no_internal_member", "internal_member")


def build_java_method_ownership(parse_cache: Mapping[str, Any]) -> MethodOwnershipArtifact:
    """Owner identity source: JavaParsedFile.method_decls (owner_fq, name)
    and .class_supertypes (owner_fq, extends_fq/extends_raw) -- the exact
    same raw facts analyzer/java/java_call_graph.py._build_index() already
    consumes. owner_id is the fully-qualified class/interface name, so
    `package.a.Store.save` and `package.b.Store.save` never collide.

    PVIZ-111 (PASS-43): the superclass is resolved by the Java call graph's
    own `_superclass_of` (via `java_superclass_resolver`) -- type-solver fq,
    else Java scoping of the raw name (enclosing member types > single-type
    import > same package > on-demand imports > qualified name), exact
    internal identity only. Every relation carries `parent_resolution`; one
    that is not an exact internal identity (external/unresolved/ambiguous
    superclass, inexact owner) keeps the written/solver name for audit and
    is never joined by OwnershipIndex.

    PVIZ-167 (PASS-59): `implements` (and an interface's `extends`)
    clauses become relations too (`relation_kind` "implements" /
    "interface_extends"; the superclass relation is "extends"), via
    `java_superinterface_resolver` -- the same per-entry rules as the call
    graph's interface walk. JDK marker and other external/unresolved/
    ambiguous interfaces keep their written name with a non-identity
    `parent_resolution`, so OwnershipIndex never joins them.

    PVIZ-153 (PASS-51): a non-static method annotated `@Override` gets
    `is_override` plus `override_parent_evidence`
    (java_call_graph.java_override_evidence_resolver); no OwnerSupertype /
    parent identity is ever derived from the annotation.

    PVIZ-191 (PASS-74): one record per signature of an overloaded method
    (method_name `m(String)`, id `file#p.C.m(String)`, `legacy_symbol_id`
    `file#p.C.m`) -- the java_call_graph identity rules
    (JavaMemberNamer, PVIZ-219: written-signature collisions use the
    solver-fq signature); non-overloaded methods keep
    `m` / `file#p.C.m`. Annotations and override facts are per
    declaration."""
    from analyzer.java.java_call_graph import (
        JavaMemberNamer, java_file_decls,
        java_override_evidence_resolver, java_superclass_resolver, java_superinterface_resolver,
    )

    records: List[MethodOwnership] = []
    supertypes: List[OwnerSupertype] = []
    declaration_rows: Dict[str, Dict[str, Any]] = {}
    resolve_superclass = java_superclass_resolver(parse_cache or {})
    override_evidence = java_override_evidence_resolver(parse_cache or {})
    resolve_superinterfaces = java_superinterface_resolver(parse_cache or {})

    for file_id, pf in (parse_cache or {}).items():
        if _safe_str(getattr(pf, "parse_status", "")) not in ("ok", "warn"):
            continue

        # PVIZ-191 (PASS-74): records are per (owner, member name) -- one
        # per overload signature -- so the override facts aggregate only over
        # declarations sharing that member name (duplicate signatures): the
        # most permissive evidence class of any `@Override` among them.
        decls_all = list(getattr(pf, "method_decls", None) or ())
        # PVIZ-219 (PASS-82): the call graph's own namer (constructor
        # overloads and fq-disambiguated written-signature collisions).
        namer = JavaMemberNamer(java_file_decls(pf))

        def _member(decl: Mapping[str, Any], owner_fq: str, name: str) -> str:
            return namer.member(owner_fq, name, decl.get("param_types"), decl.get("param_types_fq"))

        override_by_key: Dict[Tuple[str, str], str] = {}
        for decl in decls_all:
            if not isinstance(decl, Mapping) or bool(decl.get("is_static")):
                continue
            if not any(_safe_str(a) in ("Override", "java.lang.Override") for a in (decl.get("annotations") or ())):
                continue
            owner_fq = _safe_str(decl.get("owner_fq"))
            name = _safe_str(decl.get("name"))
            if not owner_fq or not name:
                continue
            pc = decl.get("param_count")
            ev = override_evidence(owner_fq, name, int(pc) if isinstance(pc, (int, float)) else 0)
            okey = (owner_fq, _member(decl, owner_fq, name))
            prev = override_by_key.get(okey)
            if prev is None or _JAVA_OVERRIDE_EVIDENCE_ORDER.index(ev) < _JAVA_OVERRIDE_EVIDENCE_ORDER.index(prev):
                override_by_key[okey] = ev

        seen: Set[Tuple[str, str]] = set()
        for decl in decls_all:
            if not isinstance(decl, Mapping):
                continue
            owner_fq = _safe_str(decl.get("owner_fq"))
            name = _safe_str(decl.get("name"))
            if not owner_fq or not name:
                continue
            member = _member(decl, owner_fq, name)
            key = (owner_fq, member)
            if key in seen:
                continue
            seen.add(key)
            symbol_id = make_symbol_id(file_id, name=f"{owner_fq}.{member}")
            legacy_id = make_symbol_id(file_id, name=f"{owner_fq}.{name}")
            annos = tuple(
                _safe_str(a) for a in (decl.get("annotations") or ()) if _safe_str(a)
            )
            records.append(MethodOwnership(
                language="java", file=file_id, owner_kind=OWNER_KIND_CLASS,
                owner_id=owner_fq, method_name=member, method_symbol_id=symbol_id,
                raw_metadata=annos, metadata_kind=("annotation" if annos else ""),
                is_override=key in override_by_key,
                override_parent_evidence=override_by_key.get(key, ""),
                legacy_symbol_id=legacy_id if legacy_id != symbol_id else "",
            ))

        # PVIZ-251 (pass F03): constructor_decls + local_method_decls rows,
        # named by the same JavaMemberNamer as the call graph.
        for kind, decls in (("constructor", getattr(pf, "constructor_decls", None) or ()),
                            ("local_class", getattr(pf, "local_method_decls", None) or ())):
            for decl in decls:
                if not isinstance(decl, Mapping):
                    continue
                owner_fq = _safe_str(decl.get("owner_fq"))
                name = _safe_str(decl.get("name"))
                if not owner_fq or not name:
                    continue
                member = _member(decl, owner_fq, name)
                sid = make_symbol_id(file_id, name=f"{owner_fq}.{member}")
                row: Dict[str, Any] = {"file": file_id, "owner_id": owner_fq, "owner_kind": kind,
                                       "method_name": member, "method_symbol_id": sid}
                legacy_id = make_symbol_id(file_id, name=f"{owner_fq}.{name}")
                if legacy_id != sid:
                    row["legacy_symbol_id"] = legacy_id
                declaration_rows.setdefault(sid, row)

        for sup in getattr(pf, "class_supertypes", None) or ():
            if not isinstance(sup, Mapping):
                continue
            owner_fq = _safe_str(sup.get("owner_fq"))
            if not owner_fq:
                continue
            parent, resolution, written = resolve_superclass(owner_fq)
            if parent is None and (resolution in ("object", "no_extends") or not written):
                continue
            supertypes.append(OwnerSupertype(
                language="java", file=file_id, owner_id=owner_fq, parent_owner_id=parent or written,
                parent_resolution=resolution or "unresolved", relation_kind="extends",
            ))

        # PVIZ-167 (PASS-59): one relation per written superinterface of a
        # member class/interface/enum/record, resolved by the call graph's
        # own interface rules. An exact internal interface gets its fq and
        # an internal-identity resolution; anything else keeps the written
        # text with a non-identity resolution (never joined).
        seen_iface: Set[Tuple[str, str, str]] = set()
        for rec in getattr(pf, "type_interfaces", None) or ():
            if not isinstance(rec, Mapping) or _safe_str(rec.get("owner_kind") or "member") != "member":
                continue
            owner_fq = _safe_str(rec.get("owner_fq") or "")
            if not owner_fq:
                continue
            for kind, parent, resolution, written in resolve_superinterfaces(owner_fq):
                parent_id = parent or written
                if not parent_id or (owner_fq, parent_id, kind) in seen_iface:
                    continue
                seen_iface.add((owner_fq, parent_id, kind))
                supertypes.append(OwnerSupertype(
                    language="java", file=file_id, owner_id=owner_fq, parent_owner_id=parent_id,
                    parent_resolution=resolution or "unresolved", relation_kind=kind,
                ))

    owned = {r.method_symbol_id for r in records}
    return MethodOwnershipArtifact(
        schema_version=METHOD_OWNERSHIP_SCHEMA_VERSION, language="java",
        records=records, supertypes=supertypes,
        meta={"owners": len({r.owner_id for r in records}), "methods": len(records)},
        declaration_rows=[declaration_rows[k] for k in sorted(declaration_rows) if k not in owned],
    )


# ---------------------------------------------------------------------------
# Kotlin
# ---------------------------------------------------------------------------

def _kotlin_owner_fq_of(fq_name: Optional[str], bare_name: str) -> Optional[str]:
    """Mirrors analyzer/kotlin/kotlin_call_graph.py::_owner_fq_of exactly:
    a member function's fq_name is "<owner_fq>.<name>"; stripping the last
    dotted segment recovers the owner. Re-implemented here (not imported)
    because kotlin_call_graph is a leaf consumer module and importing it
    back would invert the existing dependency direction; the two must stay
    behaviorally identical, which the shared docstring/test coverage below
    enforces."""
    fq = _safe_str(fq_name)
    if not fq or not bare_name:
        return None
    suffix = f".{bare_name}"
    if fq.endswith(suffix) and len(fq) > len(suffix):
        return fq[: -len(suffix)]
    return None


def build_kotlin_method_ownership(parse_cache: Mapping[str, Any]) -> MethodOwnershipArtifact:
    """Owner identity source: KotlinParsedFile.functions (fq_name, is_member)
    for methods, and .classes/.interfaces/.objects (fq_name, super_types) for
    owner declarations and their one-hop supertypes.

    PVIZ-044 (PASS-26): a member name declared with >= 2 distinct parser
    signatures on the same owner in the same file gets one record PER
    overload, `method_name` carrying the signature ("run(Int)") -- the exact
    form kotlin_call_graph.py uses for callee/caller ids -- so one used
    overload can never stand in for an unused sibling. Non-overloaded
    members are byte-identical to the pre-PASS-26 records.

    PVIZ-061 (PASS-26): `super_types` text is resolved through the shared
    KotlinTypeScope (PASS-30 / PVIZ-096 order: fully-qualified > lexical
    outer classifiers of the owner (`lexical_scope`) > explicit import >
    same-package top-level (`same_package`, any file) > internal wildcard
    import), never by a repository-wide simple-name join and never by a
    same-file nested-name match. Unresolvable parents keep
    their raw text with an explicit non-internal `parent_resolution` so the
    OwnershipIndex never treats them as an owner identity; relations that
    form a cycle among internal owners are rejected the same way.

    PVIZ-083 (PASS-40): a member with the explicit `override` modifier gets
    `is_override` plus `override_parent_evidence` (see MethodOwnership);
    no OwnerSupertype / parent identity is ever derived from it."""
    from analyzer_store.kotlin_symbol_identity import (
        INTERNAL_HOWS, KotlinTypeScope, overloaded_groups, with_signature,
    )

    records: List[MethodOwnership] = []
    supertypes: List[OwnerSupertype] = []
    scope = KotlinTypeScope(parse_cache or {})
    member_arities = _kotlin_member_arities(parse_cache or {})

    for file_id, pf in (parse_cache or {}).items():
        if not getattr(pf, "ok", False) and _safe_str(getattr(pf, "parse_status", "")) == "error":
            continue

        local_classifiers = list(getattr(pf, "local_classifiers", None) or ())
        overloaded = overloaded_groups(
            list(getattr(pf, "functions", None) or ())
            + [fn for lc in local_classifiers for fn in getattr(lc, "member_functions", None) or ()]
        )
        seen: Set[Tuple[str, str]] = set()
        for fn in getattr(pf, "functions", None) or ():
            is_member = bool(getattr(fn, "is_member", False))
            if not is_member:
                continue
            name = _safe_str(getattr(fn, "name", ""))
            fq_name = getattr(fn, "fq_name", None)
            owner_fq = _kotlin_owner_fq_of(fq_name, name)
            if not owner_fq or not name:
                continue
            is_ext = bool(_safe_str(getattr(fn, "receiver_type", None) or ""))
            method_name = with_signature(
                name, getattr(fn, "signature", None), (_safe_str(fq_name), is_ext) in overloaded,
            )
            key = (owner_fq, method_name)
            if key in seen:
                continue
            seen.add(key)
            symbol_id = make_symbol_id(file_id, name=f"{owner_fq}.{method_name}")
            annos = tuple(
                _safe_str(a) for a in (getattr(fn, "annotations", None) or ()) if _safe_str(a)
            )
            is_override = bool(getattr(fn, "is_override", False)) and not is_ext
            records.append(MethodOwnership(
                language="kotlin", file=file_id, owner_kind=OWNER_KIND_CLASS,
                owner_id=owner_fq, method_name=method_name, method_symbol_id=symbol_id,
                raw_metadata=annos, metadata_kind=("annotation" if annos else ""),
                is_override=is_override,
                override_parent_evidence=(
                    _kotlin_override_parent_evidence(
                        scope, member_arities, owner_fq, name,
                        int(getattr(fn, "parameter_count", 0) or 0),
                    ) if is_override else ""
                ),
            ))

        # PVIZ-212 (PASS-74): own member functions of object literals / local
        # classes under their canonical chain id (`p.C.f.L.m`,
        # `p.C.f.<anonymous#1>.m`) -- the call graph's caller/callee ids --
        # and their supertypes, resolved in the classifier's lexical context
        # (`context_class_fq`; a locally shadowed entry never resolves).
        for lc in local_classifiers:
            lid = _safe_str(getattr(lc, "id", ""))
            if not lid:
                continue
            shadowed = set(getattr(lc, "shadowed_super_types", None) or ())
            context = _safe_str(getattr(lc, "context_class_fq", None)) or None
            parents: List[str] = []
            complete = True
            for raw in getattr(lc, "super_types", None) or ():
                parent_s = _safe_str(raw)
                if not parent_s:
                    continue
                res = None if parent_s in shadowed else scope.resolve(file_id, parent_s, context=context)
                if res is not None and res.how in INTERNAL_HOWS and res.fq and res.kind != "typealias":
                    parent_id, how = res.fq, res.how
                    parents.append(res.fq)
                    complete = complete and scope.closure(res.fq)[1]
                elif res is not None and res.builtin and res.fq == "kotlin.Any":
                    continue
                else:
                    complete = False
                    parent_id = res.fq if res is not None and res.fq and res.how in ("external_import", "external_qualified") else parent_s
                    how = res.how if res is not None else "local_type_shadowed"
                supertypes.append(OwnerSupertype(
                    language="kotlin", file=file_id, owner_id=lid,
                    parent_owner_id=parent_id, parent_resolution=how,
                ))
            kind = OWNER_KIND_OBJECT if _safe_str(getattr(lc, "kind", "")) in ("anonymous_object", "object") else (
                OWNER_KIND_INTERFACE if _safe_str(getattr(lc, "kind", "")) == "interface" else OWNER_KIND_CLASS
            )
            for fn in getattr(lc, "member_functions", None) or ():
                name = _safe_str(getattr(fn, "name", ""))
                fq_name = _safe_str(getattr(fn, "fq_name", None))
                if not name or fq_name != f"{lid}.{name}":
                    continue
                method_name = with_signature(name, getattr(fn, "signature", None), (fq_name, False) in overloaded)
                if (lid, method_name) in seen:
                    continue
                seen.add((lid, method_name))
                annos = tuple(_safe_str(a) for a in (getattr(fn, "annotations", None) or ()) if _safe_str(a))
                is_override = bool(getattr(fn, "is_override", False))
                evidence = ""
                if is_override:
                    pc = int(getattr(fn, "parameter_count", 0) or 0)
                    evidence = "no_internal_member" if complete else "incomplete_ancestry"
                    for par in parents:
                        closure, _c = scope.closure(par)
                        if any(pc in member_arities.get((anc, name), ()) for anc in sorted(closure | {par})):
                            evidence = "internal_member"
                            break
                records.append(MethodOwnership(
                    language="kotlin", file=file_id, owner_kind=kind,
                    owner_id=lid, method_name=method_name,
                    method_symbol_id=make_symbol_id(file_id, name=f"{lid}.{method_name}"),
                    raw_metadata=annos, metadata_kind=("annotation" if annos else ""),
                    is_override=is_override, override_parent_evidence=evidence,
                ))

        owner_decl_lists = (
            (getattr(pf, "classes", None) or (), OWNER_KIND_CLASS),
            (getattr(pf, "interfaces", None) or (), OWNER_KIND_INTERFACE),
            (getattr(pf, "objects", None) or (), OWNER_KIND_OBJECT),
        )

        for decls, _kind in owner_decl_lists:
            for d in decls:
                owner_fq = _safe_str(getattr(d, "fq_name", None)) or _safe_str(getattr(d, "name", ""))
                if not owner_fq:
                    continue
                for parent in getattr(d, "super_types", None) or ():
                    parent_s = _safe_str(parent)
                    if not parent_s:
                        continue
                    # PVIZ-096 (PASS-30): resolved in the owner's OUTER
                    # lexical scope -- never a same-file nested match.
                    res = scope.resolve_supertype(file_id, parent_s, owner_fq)
                    if res.how in INTERNAL_HOWS and res.fq:
                        parent_id, how = res.fq, res.how
                    elif res.fq and res.how in ("external_import", "external_qualified"):
                        parent_id, how = res.fq, res.how
                    else:
                        parent_id, how = parent_s, res.how
                    supertypes.append(OwnerSupertype(
                        language="kotlin", file=file_id, owner_id=owner_fq,
                        parent_owner_id=parent_id, parent_resolution=how,
                    ))

    supertypes = _reject_kotlin_supertype_cycles(supertypes, INTERNAL_HOWS)

    return MethodOwnershipArtifact(
        schema_version=METHOD_OWNERSHIP_SCHEMA_VERSION, language="kotlin",
        records=records, supertypes=supertypes,
        meta={"owners": len({r.owner_id for r in records}), "methods": len(records)},
    )


def _kotlin_member_arities(parse_cache: Mapping[str, Any]) -> Dict[Tuple[str, str], Set[int]]:
    """(owner_fq, member name) -> parameter counts of its non-extension
    member functions, across every parsed file."""
    out: Dict[Tuple[str, str], Set[int]] = {}
    for _file_id, pf in parse_cache.items():
        if not getattr(pf, "ok", False) and _safe_str(getattr(pf, "parse_status", "")) == "error":
            continue
        for fn in getattr(pf, "functions", None) or ():
            if not getattr(fn, "is_member", False) or _safe_str(getattr(fn, "receiver_type", None) or ""):
                continue
            name = _safe_str(getattr(fn, "name", ""))
            owner_fq = _kotlin_owner_fq_of(getattr(fn, "fq_name", None), name)
            if owner_fq and name:
                out.setdefault((owner_fq, name), set()).add(int(getattr(fn, "parameter_count", 0) or 0))
    return out


def _kotlin_override_parent_evidence(
    scope: Any, member_arities: Mapping[Tuple[str, str], Set[int]],
    owner_fq: str, name: str, parameter_count: int,
) -> str:
    """PVIZ-083: does the analyzed INTERNAL ancestry of `owner_fq` declare
    a member this `override` can override (same name and parameter count;
    parameter TYPES are not compared -- a generic parent `f(x: T)` is
    overridden by `f(x: String)`)? Evidence class only -- the matching
    declaration is deliberately not reported.

      internal_member     -- an internal ancestor declares a candidate
      incomplete_ancestry -- none found and some ancestor is external,
                             unresolved, a typealias or part of a cycle
      no_internal_member  -- none found in a complete internal ancestry
                             (e.g. kotlin.Any's toString/equals/hashCode)"""
    closure, complete = scope.closure(owner_fq)
    for anc in sorted(closure):
        if anc == owner_fq or owner_fq in scope.closure(anc)[0]:
            continue  # self, or a member of an inheritance cycle with it
        if parameter_count in member_arities.get((anc, name), ()):
            return "internal_member"
    return "no_internal_member" if complete else "incomplete_ancestry"


def _reject_kotlin_supertype_cycles(
    supertypes: List[OwnerSupertype], internal_hows: Any,
) -> List[OwnerSupertype]:
    """Mark every internally-resolved relation whose child and parent sit in
    the same strongly-connected component (an impossible inheritance cycle,
    e.g. malformed source) as `cycle_rejected`. Iterative Tarjan, O(V+E)."""
    graph: Dict[str, Set[str]] = {}
    for st in supertypes:
        if st.parent_resolution in internal_hows:
            graph.setdefault(st.owner_id, set()).add(st.parent_owner_id)
            graph.setdefault(st.parent_owner_id, set())
    if not graph:
        return supertypes

    index: Dict[str, int] = {}
    low: Dict[str, int] = {}
    on_stack: Set[str] = set()
    stack: List[str] = []
    comp: Dict[str, int] = {}
    counter = 0
    comp_id = 0
    for root in sorted(graph):
        if root in index:
            continue
        work: List[Tuple[str, List[str]]] = [(root, sorted(graph[root]))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            if children:
                child = children.pop()
                if child not in index:
                    index[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, sorted(graph.get(child, ()))))
                elif child in on_stack:
                    low[node] = min(low[node], index[child])
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                members: List[str] = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    members.append(w)
                    if w == node:
                        break
                for m in members:
                    comp[m] = comp_id if len(members) > 1 else -1
                comp_id += 1

    out: List[OwnerSupertype] = []
    for st in supertypes:
        c = comp.get(st.owner_id, -1)
        if (
            st.parent_resolution in internal_hows
            and c != -1
            and comp.get(st.parent_owner_id, -2) == c
        ):
            out.append(OwnerSupertype(
                language=st.language, file=st.file, owner_id=st.owner_id,
                parent_owner_id=st.parent_owner_id, parent_resolution="cycle_rejected",
            ))
        else:
            out.append(st)
    return out


# ---------------------------------------------------------------------------
# Go
# ---------------------------------------------------------------------------

def build_go_method_ownership(
    parse_cache: Mapping[str, Any], *, package_identity: Any = None,
) -> MethodOwnershipArtifact:
    """Owner identity source: GoParsedFile.symbols entries with
    kind == "method" (name, recv) -- the same raw facts
    analyzer/go/go_call_graph.py._build_index() consumes to build
    `pkg_methods[(recv, name)]`. Go has no classes/inheritance: owner_kind
    is always receiver_type, and a receiver is canonicalized by stripping
    the leading "*" so `func (s *Store) Save` and `func (s Store) Save`
    (which Go itself would never allow to coexist as two different methods
    of the same name) share one owner_id.

    PVIZ-063 (PASS-24) adds two more owner-qualified, structurally-proven
    facts, both newly emitted by goextract (main.go's
    extractEmbedsAndInterfaceMethods), previously entirely absent:

      - struct embedding: GoParsedFile.embeds_local (same-package anonymous
        struct field) becomes a one-hop OwnerSupertype(child, parent),
        exactly like Java `extends`/Rust trait-impl -- the child struct's
        method set is understood to include the parent's promoted methods.
        Cross-package embedding (RefsEmbed's package-qualified form) is
        deliberately NOT modeled here yet: this adapter's owner_id scheme
        is bare-type-name-only (see OwnershipIndex's global-union doc
        comment), so a qualified `pkg.Base` parent has no safe same-scheme
        identity to join against without guessing which of possibly many
        same-named types across the whole corpus it means.
      - interface declaration: GoParsedFile.interface_methods becomes its
        own owner_kind=OWNER_KIND_INTERFACE MethodOwnership records (the
        interface's declared method set, not an implementation). This is
        declaration-only ownership -- Go interface SATISFACTION is
        implicit/structural, not a declared extends/implements edge, and
        inventing a "type X implements interface Y" edge from name-only
        method-set overlap would be a guess, not evidence (tracked
        separately, see NEW_BACKLOG_FINDINGS.md for this pass).

    PVIZ-078 (PASS-63): every record also carries `owner_identity`
    (`<package key>.<Type>`, analyzer/go/go_package_identity.py) and every
    embedding supertype is keyed by those identities, so two packages that
    declare the same type name never share ancestry. Embedding sources:

      - same-package `T` / `*T` (embeds_local): parent_resolution
        "same_package" when the package declares T exactly once;
      - `pkg.T` / `*pkg.T` / `alias.T` (type_decls embeds): resolved through
        the declaring file's own import table -- "explicit_import" when the
        import is an internal package that declares T exactly once;
        "external_import" (parent `ext:<import path>.T`) for a non-internal
        import; "unresolved" otherwise. Only the first two are owner-
        identity proofs OwnershipIndex joins on.

    `package_identity` is a GoPackageIdentity built from the same index as
    the call graph (go_run.py); without one (direct callers/tests) the
    package key is the file's directory and no import is internal, so
    qualified embeds stay unresolved/external -- never guessed."""
    from analyzer.go.go_package_identity import (
        REF_EXTERNAL, REF_INTERNAL, fallback_go_package_identity,
    )

    ident = package_identity if package_identity is not None else fallback_go_package_identity(parse_cache or {})
    records: List[MethodOwnership] = []
    supertypes: List[OwnerSupertype] = []

    for file_id, pf in (parse_cache or {}).items():
        if _safe_str(getattr(pf, "parse_status", "")) == "error":
            continue

        def _identity(name: str) -> str:
            return _safe_str(ident.owner_identity(file_id, name))

        seen: Set[Tuple[str, str]] = set()
        for sym in getattr(pf, "symbols", None) or ():
            if not isinstance(sym, Mapping):
                continue
            if _safe_str(sym.get("kind")) != "method":
                continue
            name = _safe_str(sym.get("name"))
            recv_raw = _safe_str(sym.get("recv"))
            if not name or not recv_raw:
                continue
            owner_id = recv_raw.lstrip("*").strip()
            if not owner_id:
                continue
            key = (owner_id, name)
            if key in seen:
                continue
            seen.add(key)
            symbol_id = make_symbol_id(file_id, qualifier_chain=[owner_id], name=name)
            records.append(MethodOwnership(
                language="go", file=file_id, owner_kind=OWNER_KIND_RECEIVER_TYPE,
                owner_id=owner_id, method_name=name, method_symbol_id=symbol_id,
                is_static=False, owner_identity=_identity(owner_id),
            ))

        iface_seen: Set[Tuple[str, str]] = set()
        for im in getattr(pf, "interface_methods", None) or ():
            if not isinstance(im, Mapping):
                continue
            owner_id = _safe_str(im.get("interface"))
            name = _safe_str(im.get("method"))
            if not owner_id or not name:
                continue
            key = (owner_id, name)
            if key in iface_seen:
                continue
            iface_seen.add(key)
            symbol_id = make_symbol_id(file_id, qualifier_chain=[owner_id], name=name)
            records.append(MethodOwnership(
                language="go", file=file_id, owner_kind=OWNER_KIND_INTERFACE,
                owner_id=owner_id, method_name=name, method_symbol_id=symbol_id,
                owner_identity=_identity(owner_id),
            ))

        embed_seen: Set[Tuple[str, str, str]] = set()

        def _embed(owner: str, qualifier: str, parent: str) -> None:
            child = _identity(owner)
            if not owner or not parent or not child:
                return
            ref = ident.resolve_type_ref(file_id, qualifier, parent)
            raw = f"{qualifier}.{parent}" if qualifier else parent
            if ref is not None and ref[0] == REF_INTERNAL:
                parent_id = ref[1]
                how = "explicit_import" if qualifier else "same_package"
            elif ref is not None and ref[0] == REF_EXTERNAL:
                parent_id, how = f"ext:{ref[1]}.{parent}", "external_import"
            else:
                parent_id, how = raw, "unresolved"
            if parent_id == child or (owner, raw, how) in embed_seen:
                return
            embed_seen.add((owner, raw, how))
            supertypes.append(OwnerSupertype(
                language="go", file=file_id, owner_id=child, parent_owner_id=parent_id,
                parent_resolution=how, relation_kind="embeds",
            ))

        for em in getattr(pf, "embeds_local", None) or ():
            if isinstance(em, Mapping):
                _embed(_safe_str(em.get("owner") or ""), "", _safe_str(em.get("parent_simple") or ""))
        # Package-qualified embeds (`pkg.T`, `*pkg.T`, `alias.T`) come from
        # the PVIZ-077 type declarations; generic instantiations (ok=false)
        # are never resolved.
        for td in getattr(pf, "type_decls", None) or ():
            if not isinstance(td, Mapping) or _safe_str(td.get("kind") or "") != "struct":
                continue
            for er in td.get("embeds") or ():
                qualifier = _safe_str(er.get("qualifier") or "") if isinstance(er, Mapping) else ""
                if qualifier and er.get("ok"):
                    _embed(_safe_str(td.get("name") or ""), qualifier, _safe_str(er.get("name") or ""))

    return MethodOwnershipArtifact(
        schema_version=METHOD_OWNERSHIP_SCHEMA_VERSION, language="go",
        records=records, supertypes=supertypes,
        meta={"owners": len({r.owner_id for r in records}), "methods": len(records)},
    )


# ---------------------------------------------------------------------------
# Rust
# ---------------------------------------------------------------------------

def build_rust_method_ownership(parse_cache: Mapping[str, Any]) -> MethodOwnershipArtifact:
    """Owner identity source: RustParsedFile.impls (target, trait_name,
    methods_rich) -- the same `impl_methods` facts
    analyzer/rust/rust_call_graph.py consumes for `self`/`Self` resolution.
    Inherent (`impl Store { .. }`) and trait (`impl Trait for Store { .. }`)
    methods are both owned by owner_id == target (so `Store.save` is one
    coherent method-owner identity regardless of which impl block declares
    it); owner_kind distinguishes impl_target from trait context, and the
    trait itself -- when module layout and the impl scope's `use`
    statements structurally prove which RustTrait declaration the impl's
    trait path denotes (PVIZ-062, PASS-35: same file/inline module, explicit
    or glob import, or crate/self/super/child-qualified path, possibly in
    another file) -- is recorded as a one-hop supertype of the impl target,
    letting a trait-declared method name credit a trait-impl override
    without crediting unrelated inherent methods. Unproven trait paths
    (external, ambiguous, unresolved) get no supertype edge.

    PVIZ-118 (PASS-57): every scope-known trait declaration emits
    OWNER_KIND_TRAIT_DECLARATION records keyed by its module-qualified
    identity (`shop::traits::Persist`, rust_trait_identity.owner_identity),
    and a proven trait impl's supertype names that SAME identity -- so the
    trait-impl owner's polymorphic peers are exactly the proven trait's
    declared methods, and two distinct same-named traits never share
    children. Generic trait paths are normalized before lookup (PVIZ-173).

    PVIZ-185 (PASS-73): `owner_id` stays the impl's target text (the
    display/join name the call graph and dead-code `Owner.method` spellings
    use), but every impl record also carries `owner_identity` -- the target
    resolved as a type path from the impl's own scope
    (rust_trait_identity.type_owner_identity: `shop::a::Store`, generic
    arguments normalized away) -- and the trait-impl supertype is keyed by
    that identity, so two same-named types in different modules never share
    one OwnershipIndex owner or parent set. A target that is not proven
    internal (external/primitive/generic-parameter/ambiguous, reference
    types) gets the file-scoped identity `<normalized label>@<file>`: never
    joined across files by its simple name."""
    from analyzer.rust.rust_trait_identity import KIND_TYPE, build_rust_trait_identity_index, rust_path_label

    records: List[MethodOwnership] = []
    supertypes: List[OwnerSupertype] = []
    trait_identity = build_rust_trait_identity_index(parse_cache or {})

    trait_seen: Set[Tuple[str, str, str]] = set()
    for file_id, trait, owner_id in trait_identity.trait_declarations():
        for m in getattr(trait, "methods", None) or ():
            name = _safe_str(getattr(m, "name", None) if not isinstance(m, str) else m)
            if not name or (file_id, owner_id, name) in trait_seen:
                continue
            trait_seen.add((file_id, owner_id, name))
            records.append(MethodOwnership(
                language="rust", file=file_id, owner_kind=OWNER_KIND_TRAIT_DECLARATION,
                owner_id=owner_id, method_name=name,
                method_symbol_id=make_symbol_id(file_id, qualifier_chain=[owner_id], name=name),
            ))

    for file_id, pf in (parse_cache or {}).items():
        if _safe_str(getattr(pf, "parse_status", "")) == "error":
            continue

        seen: Set[Tuple[str, str, Optional[str]]] = set()
        for impl in getattr(pf, "impls", None) or ():
            target = _safe_str(getattr(impl, "target", ""))
            if not target:
                continue
            trait_name = getattr(impl, "trait_name", None)
            trait_name_s = _safe_str(trait_name) if trait_name else None
            owner_kind = OWNER_KIND_IMPL_TARGET if not trait_name_s else OWNER_KIND_TRAIT
            target_identity = trait_identity.type_owner_identity(
                trait_identity.resolve_path(file_id, target, impl, kind=KIND_TYPE)
            ) or f"{rust_path_label(target)}@{file_id}"

            method_names: List[str] = []
            attrs_by_name: Dict[str, Tuple[str, ...]] = {}
            for fn in getattr(impl, "methods_rich", None) or ():
                nm = _safe_str(getattr(fn, "name", ""))
                if nm:
                    method_names.append(nm)
                    attrs_by_name[nm] = tuple(
                        _safe_str(getattr(a, "name", "")) for a in (getattr(fn, "attrs", None) or ())
                        if _safe_str(getattr(a, "name", ""))
                    )
            if not method_names:
                method_names = [_safe_str(m) for m in (getattr(impl, "methods", None) or ()) if _safe_str(m)]

            for name in method_names:
                key = (target, name, trait_name_s)
                if key in seen:
                    continue
                seen.add(key)
                qualifier = f"{trait_name_s}::{target}" if trait_name_s else target
                symbol_id = make_symbol_id(file_id, qualifier_chain=[qualifier], name=name)
                attrs = attrs_by_name.get(name, ())
                records.append(MethodOwnership(
                    language="rust", file=file_id, owner_kind=owner_kind,
                    owner_id=target, method_name=name, method_symbol_id=symbol_id,
                    raw_metadata=attrs, metadata_kind=("attribute" if attrs else ""),
                    owner_identity=target_identity,
                ))

            if trait_name_s:
                proof = trait_identity.resolve(file_id, impl)
                # legacy scope-unknown proofs have no module key -> simple name
                parent_id = trait_identity.owner_identity(proof) or proof.trait_name
                if proof.proven and parent_id:
                    supertypes.append(OwnerSupertype(
                        language="rust", file=file_id, owner_id=target_identity,
                        parent_owner_id=parent_id,
                        parent_resolution=proof.resolution,
                    ))

    impl_records = [r for r in records if r.owner_kind != OWNER_KIND_TRAIT_DECLARATION]
    return MethodOwnershipArtifact(
        schema_version=METHOD_OWNERSHIP_SCHEMA_VERSION, language="rust",
        records=records, supertypes=supertypes,
        meta={
            "owners": len({r.owner_id for r in impl_records}), "methods": len(impl_records),
            "trait_declaration_methods": len(records) - len(impl_records),
        },
    )


# ---------------------------------------------------------------------------
# Ruby
# ---------------------------------------------------------------------------

def build_ruby_method_ownership(
    parse_cache: Mapping[str, Any], rails_events: Optional[List[Dict[str, Any]]] = None,
) -> MethodOwnershipArtifact:
    """Owner identity source: RubyParsedFile.methods (name, owner, kind) --
    already structured by rubyextract/the Prism-based parser, directly
    mirroring the Python reference model's class-qualified method identity.
    `kind` distinguishes instance methods from singleton/class methods
    (owner_kind=singleton_class) where the extractor reports it.
    PVIZ-205 (PASS-75): one-hop supertype relations come from the
    statement-exact `ancestry` facts (RubyAncestry.parent_relations:
    superclass / include / prepend, each with `parent_resolution` and
    `relation_kind`); a payload without them falls back to the legacy
    DeclarationExtractor lists as raw "unresolved" relations. Metaprogramming (define_method,
    method_missing, dynamically opened classes) is not represented here and
    remains explicit uncertainty, not a guessed owner.

    PVIZ-138 (PASS-42): one record per (owner, name, instance-vs-singleton).
    The symbol id and `qualified_name` use the Ruby call-graph spelling,
    `Owner#m` for instance and `Owner.m` for singleton methods, so a same-
    name instance/singleton pair stays two distinct records. A method owner
    that already is a declared fq is used as is (only a bare owner name is
    mapped through the file's declarations)."""
    records: List[MethodOwnership] = []
    supertypes: List[OwnerSupertype] = []

    # PVIZ-065 (PASS-66): Rails DSL registrations (`before_action :x`,
    # `validate :y`, unscoped `get ..., to: "c#a"` routes) resolved to exact
    # method identities through the PVIZ-143 ancestry; never by bare name.
    try:
        from analyzer.ruby.ruby_ancestry import RAILS_HOOK_METADATA_KIND, ruby_rails_hook_metadata
        # FW-04 (pass F01): `rails_events` (when given) receives the credits
        # this very call makes; the Rails framework facts are built from them.
        rails_hooks = ruby_rails_hook_metadata(parse_cache or {}, events=rails_events)
    except Exception:
        RAILS_HOOK_METADATA_KIND, rails_hooks = "", {}

    for file_id, pf in (parse_cache or {}).items():
        if not getattr(pf, "ok", False):
            continue

        decl_fq_by_name: Dict[str, str] = {}
        decl_fqs: Set[str] = set()
        for d in getattr(pf, "declarations", None) or ():
            name = _safe_str(getattr(d, "name", None) or "")
            fq = _safe_str(getattr(d, "fq_name", None) or "") or name
            if name:
                decl_fq_by_name[name] = fq
            if fq:
                decl_fqs.add(fq)

        seen: Set[Tuple[str, str, bool]] = set()
        for m in getattr(pf, "methods", None) or ():
            # PVIZ-181 (PASS-56): `_safe_str(None)` is "None"; a top-level
            # def (owner None, fq = bare name) has no owner and gets no
            # ownership record -- its symbol stays the `file#name` function.
            owner_raw = _safe_str(getattr(m, "owner", None) or "")
            name = _safe_str(getattr(m, "name", None) or "")
            if not owner_raw or not name:
                continue
            owner_fq = owner_raw if owner_raw in decl_fqs else decl_fq_by_name.get(owner_raw, owner_raw)
            kind = _safe_str(getattr(m, "kind", "instance_method"))
            owner_kind = OWNER_KIND_SINGLETON_CLASS if kind in (
                "singleton_method", "class_method", "module_function",
            ) else OWNER_KIND_CLASS
            is_static = owner_kind == OWNER_KIND_SINGLETON_CLASS
            key = (owner_fq, name, is_static)
            if key in seen:
                continue
            seen.add(key)
            qualified = f"{owner_fq}{'.' if is_static else '#'}{name}"
            symbol_id = make_symbol_id(file_id, name=qualified)
            hook_leaves = rails_hooks.get((file_id, qualified), ())
            records.append(MethodOwnership(
                language="ruby", file=file_id, owner_kind=owner_kind,
                owner_id=owner_fq, method_name=name, method_symbol_id=symbol_id,
                is_static=is_static, qualified_name=qualified,
                raw_metadata=tuple(hook_leaves),
                metadata_kind=RAILS_HOOK_METADATA_KIND if hook_leaves else "",
            ))

        if isinstance(getattr(pf, "ancestry", None), Mapping):
            continue  # relations come from RubyAncestry below (PVIZ-205)
        # PVIZ-205 (PASS-75): a payload without statement-exact `ancestry`
        # facts only has the legacy DeclarationExtractor lists, which also
        # collect nested bodies' mixins -- kept for auditability as raw,
        # never-joined relations.
        for d in getattr(pf, "declarations", None) or ():
            owner_fq = decl_fq_by_name.get(_safe_str(getattr(d, "name", "")), "")
            if not owner_fq:
                continue
            # PVIZ-181 (PASS-56): no superclass is None, not a "None" parent.
            superclass = _safe_str(getattr(d, "superclass", None) or "")
            parents = [(superclass, "extends")] if superclass else []
            parents += [(_safe_str(x or ""), "include") for x in (getattr(d, "includes", None) or ())]
            parents += [(_safe_str(x or ""), "prepend") for x in (getattr(d, "prepends", None) or ())]
            for parent, kind in parents:
                if parent:
                    supertypes.append(OwnerSupertype(
                        language="ruby", file=file_id, owner_id=owner_fq,
                        parent_owner_id=parent, parent_resolution="unresolved", relation_kind=kind,
                    ))

    # PVIZ-205 (PASS-75): identity-resolved parents from the PASS-66
    # statement-exact ancestry facts (RubyAncestry.parent_relations).
    try:
        from analyzer.ruby.ruby_ancestry import RubyAncestry
        relations = RubyAncestry(parse_cache or {}).parent_relations()
    except Exception:
        relations = []
    for file_id, owner_fq, parent, how, kind in relations:
        supertypes.append(OwnerSupertype(
            language="ruby", file=file_id, owner_id=owner_fq,
            parent_owner_id=parent, parent_resolution=how, relation_kind=kind,
        ))

    return MethodOwnershipArtifact(
        schema_version=METHOD_OWNERSHIP_SCHEMA_VERSION, language="ruby",
        records=records, supertypes=supertypes,
        meta={"owners": len({r.owner_id for r in records}), "methods": len(records)},
    )


# ---------------------------------------------------------------------------
# TypeScript / JavaScript
# ---------------------------------------------------------------------------

def build_ts_js_method_ownership(
    decls_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    class_details_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    field_decorators_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    superclass_resolver: Optional[Any] = None,
    parent_resolver: Optional[Any] = None,
) -> MethodOwnershipArtifact:
    """Owner identity source: the SAME `decls` (name, owner_class) and class
    richness facts (`name`, `extends`, `implements`) analyzer/ts/extract_calls.py
    and analyzer/ts/symbols_js.py already produce and
    analyzer/ts/ts_js_call_graph.py already consumes -- not a new
    extraction. owner_id is the plain class name (TS/JS has no package
    system; `A.save` vs `B.save` are distinguished per-file via `file`).
    PVIZ-064 (PASS-34): `is_static` comes from the decl's own parser-backed
    `is_static` flag (the grammar's `static` modifier token); a static and
    an instance member of the same name on one owner yield two distinct
    records. Decl evidence without the flag (pre-PASS-34 producers) keeps
    `is_static` unknown (None) rather than guessed.
    Constructors are excluded (decls records a `constructor` name like any
    other method; downstream polymorphic matching on "constructor" would be
    meaningless noise, so it is filtered out here).
    PVIZ-066 (PASS-52): `field_decorators_by_file` (extract_calls.py's
    `field_decorators_out`) becomes `field_metadata`, never `records`.
    PVIZ-113 (PASS-64): a static member's symbol id is
    `file#Owner.<static>.m` (call_graph_types.ts_js_member_name, the same
    spelling the call graph uses) and its record carries that
    owner-qualified `qualified_name`, so dead code keeps a same-named
    static/instance pair as two candidates; instance members keep
    `file#Owner.m` and no qualified_name. Static fields likewise.
    PASS-64: `superclass_resolver(file, owner) -> Optional[parent owner]`
    (ts_js_call_graph.ts_js_superclass_resolver) replaces an `extends`
    parent spelled through an import alias / default import / barrel with
    the proven declaring class name.
    PVIZ-205 (PASS-75): owner names are only unique per file, so every
    record carries `owner_identity` `<file>#<Owner>` (make_symbol_id, the
    file-anchored class identity) and supertypes are keyed by it.
    `parent_resolver` (ts_js_call_graph.ts_js_parent_resolver) supplies, per
    file, the call graph's own `extends` / `implements` resolution: a proven
    parent is the declaring class's identity with an identity
    `parent_resolution` ("same_file", "lexical_scope", "explicit_import",
    "default_import", "reexport"), so OwnershipIndex joins exactly and may
    chain transitive credit through it; anything else (external, global,
    mixin / computed expression, unproven) keeps the raw spelling with a
    raw-text resolution and is never joined. Without class records for a
    file (or without a resolver) the symbols_js class facts are kept as raw
    "unresolved" relations.
    PVIZ-221 (PASS-83): the resolver's `interfaces(file)` become peer-only
    OWNER_KIND_INTERFACE_DECLARATION records (one per member signature,
    owner_identity `<file>#<Interface>`), and `implements` /
    `interface_extends` relations to an exact internal interface carry its
    identity, so interface-based polymorphism joins exactly."""
    records: List[MethodOwnership] = []
    supertypes: List[OwnerSupertype] = []
    field_metadata: List[FieldMetadata] = []

    # PVIZ-123 (PASS-47): canonical file order, never set iteration order, so
    # method_ownership_ts_js.json is byte-identical across PYTHONHASHSEEDs.
    field_decorators_by_file = field_decorators_by_file or {}
    all_files = sorted(
        set(decls_by_file.keys()) | set(class_details_by_file.keys()) | set(field_decorators_by_file.keys()),
        key=str,
    )
    for file_id in all_files:
        seen: Set[Tuple[str, str, Optional[bool]]] = set()
        for decl in decls_by_file.get(file_id, ()) or ():
            if not isinstance(decl, Mapping):
                continue
            owner_class = decl.get("owner_class")
            owner_id = _safe_str(owner_class) if owner_class else ""
            name = _safe_str(decl.get("name"))
            if not owner_id or not name or name == "constructor":
                continue
            static_raw = decl.get("is_static")
            is_static = bool(static_raw) if isinstance(static_raw, bool) else None
            key = (owner_id, name, is_static)
            if key in seen:
                continue
            seen.add(key)
            symbol_id = make_symbol_id(
                file_id, qualifier_chain=[owner_id, TS_JS_STATIC_SEGMENT] if is_static else [owner_id], name=name,
            )
            decorators = tuple(
                _safe_str(d) for d in (decl.get("decorators") or ()) if _safe_str(d)
            )
            accessor_kind_raw = decl.get("accessor_kind")
            accessor_kind = _safe_str(accessor_kind_raw) if accessor_kind_raw else ""
            if decorators:
                raw_metadata, metadata_kind = decorators, "decorator"
            elif accessor_kind:
                raw_metadata, metadata_kind = (accessor_kind,), "accessor"
            else:
                raw_metadata, metadata_kind = (), ""
            records.append(MethodOwnership(
                language="typescript_javascript", file=file_id, owner_kind=OWNER_KIND_CLASS,
                owner_id=owner_id, method_name=name, method_symbol_id=symbol_id,
                is_static=is_static,
                raw_metadata=raw_metadata, metadata_kind=metadata_kind,
                qualified_name=ts_js_member_name(owner_id, name, True) if is_static else "",
                owner_identity=make_symbol_id(file_id, name=owner_id),
            ))

        interfaces = getattr(parent_resolver, "interfaces", None) if parent_resolver is not None else None
        for iface, members in (interfaces(file_id) if interfaces is not None else ()):
            iface_id = _safe_str(iface)
            for name in members:
                name = _safe_str(name)
                if not iface_id or not name:
                    continue
                records.append(MethodOwnership(
                    language="typescript_javascript", file=file_id, owner_kind=OWNER_KIND_INTERFACE_DECLARATION,
                    owner_id=iface_id, method_name=name,
                    method_symbol_id=make_symbol_id(file_id, qualifier_chain=[iface_id], name=name),
                    is_static=False, owner_identity=make_symbol_id(file_id, name=iface_id),
                ))

        relations = parent_resolver.relations(file_id) if parent_resolver is not None else None
        if relations is None:
            relations = []
            for cls in class_details_by_file.get(file_id, ()) or ():
                if not isinstance(cls, Mapping):
                    continue
                owner_id = _safe_str(cls.get("name"))
                if not owner_id or owner_id == "<anonymous>":
                    continue
                # PVIZ-172 (PASS-59): one relation per declared clause entry,
                # tagged with its clause; an implements-only class has no
                # extends (symbols_js reads only the extends_clause).
                ext = cls.get("extends")
                if ext:
                    resolved_parent = superclass_resolver(file_id, owner_id) if superclass_resolver is not None else None
                    relations.append((owner_id, _safe_str(resolved_parent or ext), "unresolved", "extends"))
                relations += [(owner_id, _safe_str(x or ""), "unresolved", "implements") for x in (cls.get("implements") or ())]
        emitted: Set[Tuple[str, str, str]] = set()
        for owner_id, parent, how, kind in relations:
            if parent and (owner_id, parent, kind) not in emitted:
                emitted.add((owner_id, parent, kind))
                supertypes.append(OwnerSupertype(
                    language="typescript_javascript", file=file_id,
                    owner_id=make_symbol_id(file_id, name=owner_id), parent_owner_id=parent,
                    parent_resolution=how, relation_kind=kind,
                ))

        for fd in field_decorators_by_file.get(file_id, ()) or ():
            if not isinstance(fd, Mapping):
                continue
            owner_id = _safe_str(fd.get("owner_class") or "")
            name = _safe_str(fd.get("name") or "")
            decorators = tuple(_safe_str(d) for d in (fd.get("decorators") or ()) if _safe_str(d))
            if not owner_id or not name or not decorators:
                continue
            static_raw = fd.get("is_static")
            field_static = static_raw is True
            field_metadata.append(FieldMetadata(
                language="typescript_javascript", file=file_id, owner_kind=OWNER_KIND_CLASS,
                owner_id=owner_id, field_name=name,
                field_symbol_id=make_symbol_id(
                    file_id, qualifier_chain=[owner_id, TS_JS_STATIC_SEGMENT] if field_static else [owner_id], name=name,
                ),
                raw_metadata=decorators, metadata_kind="decorator",
                is_static=bool(static_raw) if isinstance(static_raw, bool) else None,
            ))

    class_records = [r for r in records if r.owner_kind != OWNER_KIND_INTERFACE_DECLARATION]
    return MethodOwnershipArtifact(
        schema_version=METHOD_OWNERSHIP_SCHEMA_VERSION, language="typescript_javascript",
        records=records, supertypes=supertypes,
        meta={
            "owners": len({r.owner_id for r in class_records}), "methods": len(class_records),
            "interface_declaration_methods": len(records) - len(class_records),
        },
        field_metadata=field_metadata,
    )


# ---------------------------------------------------------------------------
# Normalized cross-language index (consumed by analyzer/dead_code.py)
# ---------------------------------------------------------------------------

# PVIZ-205 (PASS-75): the vocabulary lives in analyzer_store/parent_resolution.py.
_OWNER_IDENTITY_RESOLUTIONS = OWNER_IDENTITY_RESOLUTIONS


class OwnershipIndex:
    """Normalized, read-only join over one or more per-language
    MethodOwnershipArtifact payloads (dict form, as persisted to
    method_ownership_<language>.json and threaded through export.py exactly
    like call_graph_<language>.json already is).

    All lookups are keyed by (language, file, owner_id) or
    (language, owner_id) so two files/packages that happen to declare a
    same-named owner never collide (METHOD_OWNERSHIP_CONTRACT.md section 2
    requirement). Construction is O(records + supertypes); every lookup
    below is O(1) dict access -- no per-method repository scans.
    """

    def __init__(self, artifacts: Optional[Mapping[str, Any]] = None) -> None:
        # (language, file, owner_id) -> [(method_name, qualified_name), ...]
        # in first-seen order; qualified_name is "" unless the record carries
        # an exact one (PVIZ-138, Ruby instance vs singleton).
        self._file_owner_methods: Dict[Tuple[str, str, str], List[Tuple[str, str]]] = {}
        # (language, file) -> [owner_id, ...] in first-seen order
        self._file_owners: Dict[Tuple[str, str], List[str]] = {}
        # (language, owner_id) -> set of method names, unioned across all files
        # declaring that owner_id (distinct files with the same owner_id are
        # legitimately different types unless the language guarantees global
        # uniqueness; this union is only used for the best-effort global
        # polymorphic-peer lookup, never for file-scoped identity).
        self._owner_methods_global: Dict[Tuple[str, str], Set[str]] = {}
        # (language, owner_id) -> set of parent owner_ids (one hop)
        self._parents: Dict[Tuple[str, str], Set[str]] = {}
        # (language, owner_id) -> set of child owner_ids (one hop, reverse of above)
        self._children: Dict[Tuple[str, str], Set[str]] = {}
        # PVIZ-146 (PASS-50): the subset of the relations above whose record
        # carries an explicit internal-identity `parent_resolution` (an
        # exact structural join, not raw text) -- the only links transitive
        # polymorphic credit may chain through.
        self._exact_parents: Dict[Tuple[str, str], Set[str]] = {}
        self._exact_children: Dict[Tuple[str, str], Set[str]] = {}
        self._has_ownership_language: Set[str] = set()
        # PVIZ-050 (PASS-17): (language, file, owner_id, method_name) ->
        # (raw_metadata, metadata_kind), the exact-owner-qualified runtime-
        # hook evidence a per-language builder attached to its
        # MethodOwnership record. Keyed the same way as
        # `_file_owner_methods` so metadata for ClassA.foo can never leak
        # onto ClassB.foo even when both share a file/method name.
        self._metadata: Dict[Tuple[str, str, str, str], Tuple[Tuple[str, ...], str]] = {}
        # PVIZ-078 (PASS-63): (language, file, owner_id) -> collision-safe
        # `owner_identity` values its records carry (Go). The global owner
        # tables above are keyed by that identity when present, so
        # dead_code must look relations up by it (classes_detailed_for_file
        # exposes it as "owner_identity").
        self._file_owner_identities: Dict[Tuple[str, str, str], Set[str]] = {}

        for language, artifact in (artifacts or {}).items():
            if not isinstance(artifact, Mapping):
                continue
            self._ingest(str(language), artifact)

    def _ingest(self, language_hint: str, artifact: Mapping[str, Any]) -> None:
        records = artifact.get("records") or ()
        supertypes = artifact.get("supertypes") or ()
        if not records and not supertypes:
            return

        for rec in records:
            if not isinstance(rec, Mapping):
                continue
            language = _safe_str(rec.get("language")) or language_hint
            file_id = _safe_str(rec.get("file"))
            owner_id = _safe_str(rec.get("owner_id"))
            method_name = _safe_str(rec.get("method_name"))
            if not language or not file_id or not owner_id or not method_name:
                continue
            self._has_ownership_language.add(language)
            owner_identity = _safe_str(rec.get("owner_identity") or "")
            global_key = owner_identity or owner_id

            if _safe_str(rec.get("owner_kind") or "") in _PEER_EVIDENCE_ONLY_OWNER_KINDS:
                # PVIZ-118: methods of a related owner, never candidates.
                self._owner_methods_global.setdefault((language, global_key), set()).add(method_name)
                continue

            fo_key = (language, file_id, owner_id)
            methods = self._file_owner_methods.setdefault(fo_key, [])
            entry = (method_name, _safe_str(rec.get("qualified_name") or ""))
            if entry not in methods:
                methods.append(entry)

            f_key = (language, file_id)
            owners = self._file_owners.setdefault(f_key, [])
            if owner_id not in owners:
                owners.append(owner_id)
            if owner_identity:
                self._file_owner_identities.setdefault(fo_key, set()).add(owner_identity)

            self._owner_methods_global.setdefault((language, global_key), set()).add(method_name)

            raw_metadata = rec.get("raw_metadata")
            if raw_metadata:
                # PVIZ-113 (PASS-64): an exact qualified_name (TS/JS static
                # `C.<static>.m`, Ruby `Owner#m`) keeps a same-named
                # static/instance pair's metadata apart.
                m_key = (language, file_id, owner_id, _safe_str(rec.get("qualified_name") or "") or method_name)
                if m_key not in self._metadata:
                    self._metadata[m_key] = (
                        tuple(_safe_str(x) for x in raw_metadata if _safe_str(x)),
                        _safe_str(rec.get("metadata_kind")),
                    )

        for sup in supertypes:
            if not isinstance(sup, Mapping):
                continue
            language = _safe_str(sup.get("language")) or language_hint
            owner_id = _safe_str(sup.get("owner_id"))
            parent_id = _safe_str(sup.get("parent_owner_id"))
            if not language or not owner_id or not parent_id or owner_id == parent_id:
                continue
            # PVIZ-061 (PASS-26): a relation that explicitly reports a
            # non-internal-identity resolution carries raw text, not an
            # owner id -- never join on it (it could otherwise collide with
            # an unrelated package-less owner of the same simple name).
            resolution = _safe_str(sup.get("parent_resolution") or "")
            if resolution and resolution not in _OWNER_IDENTITY_RESOLUTIONS:
                continue
            self._parents.setdefault((language, owner_id), set()).add(parent_id)
            self._children.setdefault((language, parent_id), set()).add(owner_id)
            if resolution:
                self._exact_parents.setdefault((language, owner_id), set()).add(parent_id)
                self._exact_children.setdefault((language, parent_id), set()).add(owner_id)

    def has_ownership_evidence(self, language: Optional[str]) -> bool:
        return bool(language) and language in self._has_ownership_language

    def owner_has_relations(self, language: str, owner_id: str) -> bool:
        key = (language, owner_id)
        return key in self._parents or key in self._children

    def polymorphic_peer_methods(self, language: str, owner_id: str) -> Set[str]:
        """Union of method names declared by every one-hop parent and child
        owner of `owner_id`, plus (PVIZ-146, PASS-50) every ancestor and
        descendant reachable through a chain of EXACT relations only (each
        hop carries an explicit internal-identity `parent_resolution`;
        unannotated, raw-text or rejected links never extend a chain).
        Empty if `owner_id` has no recorded supertype relation (callers
        should fall back to the legacy file-level peer check in that case,
        not treat an empty set as "definitely dead")."""
        peers: Set[str] = set()
        key = (language, owner_id)
        for parent_id in self._parents.get(key, ()):
            peers |= self._owner_methods_global.get((language, parent_id), set())
        for child_id in self._children.get(key, ()):
            peers |= self._owner_methods_global.get((language, child_id), set())
        for links in (self._exact_parents, self._exact_children):
            for related in self._exact_reachable(links, language, owner_id):
                peers |= self._owner_methods_global.get((language, related), set())
        return peers

    @staticmethod
    def _exact_reachable(
        links: Mapping[Tuple[str, str], Set[str]], language: str, owner_id: str,
    ) -> Set[str]:
        """Owners reachable from `owner_id` through `links` (cycle-safe;
        `owner_id` itself excluded)."""
        seen: Set[str] = {owner_id}
        stack = sorted(links.get((language, owner_id), ()))
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(sorted(links.get((language, cur), ())))
        seen.discard(owner_id)
        return seen

    def metadata_for(
        self, language: Optional[str], file_id: str, owner_id: str, method_name: str,
        qualified_name: str = "",
    ) -> Tuple[Tuple[str, ...], str]:
        """Raw runtime-hook metadata (annotation/attribute/decorator leaf
        names, metadata_kind) recorded for this EXACT (file, owner, method)
        triple, or `((), "")` if the parser/builder exposed none. Never
        falls back to a bare-name lookup across files/owners.
        `qualified_name`: the record's exact qualified_name, when it has
        one (PVIZ-113 / PVIZ-138)."""
        if not language:
            return (), ""
        return self._metadata.get((language, file_id, owner_id, qualified_name or method_name), ((), ""))

    def classes_detailed_for_file(self, language: Optional[str], file_id: str) -> List[Dict[str, Any]]:
        """Synthesize a `classes_detailed`-shaped list (the same shape
        Python's NodeFacts already carries: [{"name", "lineno", "methods":
        [{"name", "lineno", "decorators"}, ...]}, ...]) for one file, so
        analyzer/dead_code.py's existing method-candidate loop can run
        unmodified for non-Python languages too. `lineno`/`decorators` are
        always empty/zero here: this module carries IDENTITY evidence only,
        never source positions (those remain the per-language parser's
        job if/when a caller needs them).

        PVIZ-078: an owner whose records carry exactly one
        `owner_identity` in this file also gets "owner_identity" -- the key
        owner_has_relations / polymorphic_peer_methods must be queried
        with. Several identities under one (file, owner name) (a Go
        directory holding `foo` and `foo_test` types of the same name,
        re-keyed onto one package node) get none: the bare name then
        matches no identity-keyed relation, the conservative side."""
        if not language:
            return []
        owners = self._file_owners.get((language, file_id), ())
        out: List[Dict[str, Any]] = []
        for owner_id in owners:
            methods = self._file_owner_methods.get((language, file_id, owner_id), ())
            entry: Dict[str, Any] = {
                "name": owner_id,
                "lineno": 0,
                "methods": [
                    dict({"name": m, "lineno": 0, "decorators": []}, **({"qualified_name": q} if q else {}))
                    for m, q in methods
                ],
            }
            identities = self._file_owner_identities.get((language, file_id, owner_id), set())
            if len(identities) == 1:
                entry["owner_identity"] = next(iter(identities))
            out.append(entry)
        return out


def build_ownership_index(artifacts: Optional[Mapping[str, Any]]) -> OwnershipIndex:
    return OwnershipIndex(artifacts)
