# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class KotlinImport:
    path: str
    alias: Optional[str] = None
    is_wildcard: bool = False


@dataclass(frozen=True)
class KotlinReferenceEvidence:
    raw: str
    base_name: Optional[str] = None
    qualified_name: Optional[str] = None
    source_kind: str = "type_reference"
    reference_role: str = "primary_type"
    parent_reference: Optional[str] = None
    type_argument_depth: int = 0

    # "type_reference" or "type_parameter"
    symbol_role: str = "type_reference"

    # Null for ordinary references. For generic variables, identifies the
    # declaration that introduced the parameter.
    type_parameter_owner: Optional[str] = None

    type_arguments: List[str] = field(default_factory=list)

    # True only when the parser observed a simple, unqualified symbol form.
    # Qualified and nested/member references remain out of scope for the
    # initial same-package / wildcard type resolver.
    is_unqualified: bool = True

    # True only for source positions deliberately approved for conservative
    # symbol resolution. This is parser-derived evidence, not a resolution
    # result.
    is_eligible_for_symbol_resolution: bool = False

    # Optional PSI-backed source location retained for diagnostics and
    # source-backed precision review.
    line: Optional[int] = None
    column: Optional[int] = None


@dataclass(frozen=True)
class KotlinCallReference:
    # Simple source-level callee name, e.g. "combine" in combine(a, b).
    name: str

    # v1 emits only "unqualified_direct_call".
    source_kind: str = "unqualified_direct_call"

    # Reserved for future qualified-call support.
    qualified_name: Optional[str] = None

    # True only for a syntactically simple call such as combine(...).
    is_unqualified_direct_call: bool = True

    # Consumer-side ownership and lexical-shadowing guards. Any true value
    # must suppress wildcard-package callable resolution.
    shadowed_by_local_function: bool = False
    shadowed_by_parameter: bool = False
    shadowed_by_local_value: bool = False
    shadowed_by_property: bool = False
    shadowed_by_consumer_declaration: bool = False

    # PViz Pass 8 (PVIZ-038) caller-identity + qualified-call evidence.
    # See Models.kt's KotlinCallReference doc comment for exact semantics.
    caller_function_fq: Optional[str] = None
    caller_class_fq: Optional[str] = None
    receiver_kind: str = "none"
    receiver_name: Optional[str] = None
    line: Optional[int] = None

    # PASS-26 (PVIZ-043/PVIZ-044) caller-signature, arity and static
    # receiver-type evidence. See Models.kt's KotlinCallReference doc
    # comment for exact semantics; all are None when not provable.
    caller_signature: Optional[str] = None
    caller_receiver_type: Optional[str] = None
    argument_count: Optional[int] = None
    receiver_type: Optional[str] = None
    receiver_type_source: Optional[str] = None
    # PASS-29 (PVIZ-081/082): dotted qualifier text and lexical-binding
    # facts for the receiver (see Models.kt).
    receiver_qualifier: Optional[str] = None
    receiver_is_value_binding: bool = False
    receiver_binding_mutable: bool = False
    # PVIZ-097 / PVIZ-096 (PASS-30): see Models.kt.
    implicit_receiver_source: Optional[str] = None
    receiver_shadowed_by_local_classifier: bool = False
    # PVIZ-101 (PASS-50): see Models.kt.
    implicit_receiver_barriers: List[str] = field(default_factory=list)
    # PVIZ-211 (PASS-74): host-call line per barrier entry (0 = none).
    implicit_receiver_barrier_lines: List[int] = field(default_factory=list)
    # PVIZ-220 (PASS-82): lambda argument slot per barrier entry ("t" /
    # "<i>" / "n:<name>" / ""); see Models.kt.
    implicit_receiver_barrier_args: List[str] = field(default_factory=list)
    # PVIZ-220 (PASS-82): `L().m()` -- id of the constructed local class.
    # PVIZ-239 (PASS-92): also `val x = L(); x.m()`; see Models.kt.
    receiver_local_classifier: Optional[str] = None
    # PVIZ-239 (PASS-92): constructor-default / enum-entry-argument caller's
    # static-scope class fq; see Models.kt.
    caller_static_scope_fq: Optional[str] = None


@dataclass(frozen=True)
class KotlinProducerHint:
    """PVIZ-067 (PASS-19): structurally-proven factory/producer evidence.
    See Models.kt's KotlinProducerHint doc comment for exact semantics."""

    function_fq: str
    type_simple: str
    evidence_kind: str


@dataclass(frozen=True)
class KotlinReceiverBindRef:
    """PVIZ-071 (PASS-21): bounded local receiver-binding evidence. See
    Models.kt's KotlinReceiverBindRef doc comment for exact semantics."""

    caller_function_fq: str
    receiver_name: str
    method: str
    producer_method: str
    caller_class_fq: Optional[str] = None
    line: Optional[int] = None
    producer_receiver_kind: str = ""
    producer_receiver_name: Optional[str] = None


@dataclass(frozen=True)
class KotlinLocalClassifier:
    """PVIZ-168 / PVIZ-170 (PASS-67): an object literal or local named
    classifier (no KotlinDeclaration record). See Models.kt's
    KotlinLocalClassifier doc comment for exact semantics."""

    id: str
    kind: str
    name: Optional[str] = None
    line: Optional[int] = None
    super_types: List[str] = field(default_factory=list)
    shadowed_super_types: List[str] = field(default_factory=list)
    delegated_super_types: List[str] = field(default_factory=list)
    member_names: List[str] = field(default_factory=list)
    is_open: bool = False
    is_inner: bool = False
    in_class_body: bool = False
    context_class_fq: Optional[str] = None
    # PVIZ-212 (PASS-74): own member functions (KotlinFunction records with
    # fq_name "<id>.<name>"); empty for older parser output.
    member_functions: List["KotlinFunction"] = field(default_factory=list)


@dataclass(frozen=True)
class KotlinDeclaration:
    name: str
    visibility: str = "public"
    kind: Optional[str] = None
    fq_name: Optional[str] = None
    annotations: List[str] = field(default_factory=list)
    super_types: List[str] = field(default_factory=list)

    # Provider-candidate eligibility facts. They are intentionally parser
    # local: source-set compatibility is resolved later from repository
    # layout/index context.
    is_top_level: bool = True
    is_member: bool = False
    is_local: bool = False
    # PVIZ-099 (PASS-50): `inner class` (see Models.kt).
    is_inner: bool = False


@dataclass(frozen=True)
class KotlinFunction:
    name: str
    visibility: str = "public"
    fq_name: Optional[str] = None
    receiver_type: Optional[str] = None
    return_type: Optional[str] = None
    parameter_types: List[str] = field(default_factory=list)
    is_top_level: bool = True
    is_member: bool = False
    is_extension: bool = False
    is_suspend: bool = False
    is_operator: bool = False
    is_infix: bool = False
    annotations: List[str] = field(default_factory=list)

    # PASS-26 (PVIZ-043/PVIZ-044) declaration signature identity. See
    # Models.kt's KotlinFunction doc comment. `signature` is None for
    # parser output that predates PASS-26 (consumers must then fall back
    # to bare, non-signature identity).
    signature: Optional[str] = None
    simple_name: Optional[str] = None
    parameter_count: int = 0
    required_parameter_count: int = 0
    has_vararg: bool = False
    receiver_is_type_parameter: bool = False
    # PVIZ-083 (PASS-40): explicit `override` modifier (syntactic fact; the
    # overridden declaration itself is NOT identified by the parser).
    is_override: bool = False
    # PVIZ-211 (PASS-74): "<index>:<receiver text>" per function-typed value
    # parameter ("" receiver = none); see Models.kt.
    function_type_parameters: List[str] = field(default_factory=list)
    # PVIZ-220 (PASS-82): value parameter names in order; see Models.kt.
    value_parameter_names: List[str] = field(default_factory=list)
    # PVIZ-239 (PASS-92): written value parameter types in order ("" =
    # absent); empty from older parser output.
    value_parameter_types: List[str] = field(default_factory=list)
    # PVIZ-239 (PASS-92): type parameter names in scope; see Models.kt.
    type_parameter_names: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class KotlinTypeAlias:
    name: str
    visibility: str = "public"
    fq_name: Optional[str] = None
    target: Optional[str] = None
    annotations: List[str] = field(default_factory=list)

    # Provider-candidate eligibility facts for conservative type resolution.
    is_top_level: bool = True
    is_member: bool = False
    is_local: bool = False
    # PVIZ-239 (PASS-92): the alias's own type parameter names.
    type_parameter_names: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class KotlinProperty:
    name: str
    visibility: str = "public"
    fq_name: Optional[str] = None
    type_ref: Optional[str] = None
    is_top_level: bool = True
    is_member: bool = False
    is_var: bool = False
    annotations: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class KotlinParsedFile:
    ok: bool
    parse_status: str
    file_path: Path
    package_name: Optional[str] = None

    imports: List[KotlinImport] = field(default_factory=list)
    imports_internal_specs: List[str] = field(default_factory=list)
    imports_external: List[str] = field(default_factory=list)
    imports_all_raw: List[str] = field(default_factory=list)

    classes: List[KotlinDeclaration] = field(default_factory=list)
    interfaces: List[KotlinDeclaration] = field(default_factory=list)
    objects: List[KotlinDeclaration] = field(default_factory=list)
    enums: List[KotlinDeclaration] = field(default_factory=list)

    # Annotation declarations are provider candidates and must remain
    # distinct from `annotations`, which contains annotation usages.
    annotation_classes: List[KotlinDeclaration] = field(default_factory=list)

    functions: List[KotlinFunction] = field(default_factory=list)
    type_aliases: List[KotlinTypeAlias] = field(default_factory=list)
    properties: List[KotlinProperty] = field(default_factory=list)

    annotations: List[str] = field(default_factory=list)

    # Java-parser parity fields.
    declared_types: List[str] = field(default_factory=list)
    declared_types_fq: List[str] = field(default_factory=list)
    extends: List[str] = field(default_factory=list)
    implements: List[str] = field(default_factory=list)
    refs_type: List[KotlinReferenceEvidence] = field(default_factory=list)
    refs_supertype: List[KotlinReferenceEvidence] = field(default_factory=list)
    refs_annotation: List[KotlinReferenceEvidence] = field(default_factory=list)
    refs_qualified: List[KotlinReferenceEvidence] = field(default_factory=list)

    # Narrow callable evidence for wildcard-gated package resolution.
    refs_call: List[KotlinCallReference] = field(default_factory=list)
    # CR02-K3 (0074 / 0079): extractor local_value_shadow_type of the call references that carry one, keyed by
    # (caller_function_fq, line, column, name). Kept OUT of KotlinCallReference: a 30th field moves every
    # reference instance off CPython 3.12's inline attribute values (321 -> 1,641 bytes; +150 MiB on ktor).
    local_value_shadow_types: Dict[Tuple[Optional[str], Optional[int], Optional[int], str], str] = field(default_factory=dict)

    # PVIZ-067 (PASS-19): structurally-proven factory/producer evidence.
    producer_hints: List[KotlinProducerHint] = field(default_factory=list)

    # PVIZ-071 (PASS-21): bounded local receiver-binding evidence.
    receiver_binds: List[KotlinReceiverBindRef] = field(default_factory=list)

    # PVIZ-168 / PVIZ-170 (PASS-67): object literals and local classifiers.
    local_classifiers: List[KotlinLocalClassifier] = field(default_factory=list)

    exports: List[str] = field(default_factory=list)

    problems: List[str] = field(default_factory=list)
    loc_code: Optional[int] = None
    error: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict)


_RAW_KEYS_READ = ("annotation_facts", "call_sites",  # fork patch 0027 (EL02 Gate D)
                  "string_consts")  # Phase 7 (2026-12-02): URLs built from constants


def _list_of_dicts(value: Any) -> List[Dict[str, Any]]:
    return [item for item in (value or []) if isinstance(item, dict)]


def _string_list(value: Any) -> List[str]:
    return [str(item).strip() for item in (value or []) if str(item).strip()]


def _str_or_none(value: Any) -> Optional[str]:
    if value is None:
        return None

    text = str(value).strip()
    return text or None


def _bool(value: Any, default: bool = False) -> bool:
    """Decode booleans conservatively while tolerating old CLI payloads."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)

    normalized = str(value).strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no", ""}:
        return False
    return default


def _int_or_none(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _evidence_from_dict(data: Dict[str, Any]) -> KotlinReferenceEvidence:
    type_argument_depth = _int_or_none(data.get("type_argument_depth")) or 0

    return KotlinReferenceEvidence(
        raw=str(data.get("raw") or "").strip(),
        base_name=_str_or_none(data.get("base_name")),
        qualified_name=_str_or_none(data.get("qualified_name")),
        source_kind=(
            str(data.get("source_kind") or "type_reference").strip()
            or "type_reference"
        ),
        reference_role=(
            str(data.get("reference_role") or "primary_type").strip()
            or "primary_type"
        ),
        parent_reference=_str_or_none(data.get("parent_reference")),
        type_argument_depth=max(0, type_argument_depth),
        symbol_role=(
            str(data.get("symbol_role") or "type_reference").strip()
            or "type_reference"
        ),
        type_parameter_owner=_str_or_none(data.get("type_parameter_owner")),
        type_arguments=_string_list(data.get("type_arguments")),
        is_unqualified=_bool(data.get("is_unqualified"), default=True),
        is_eligible_for_symbol_resolution=_bool(
            data.get("is_eligible_for_symbol_resolution"),
            default=False,
        ),
        line=_int_or_none(data.get("line")),
        column=_int_or_none(data.get("column")),
    )


def _producer_hint_from_dict(data: Dict[str, Any]) -> KotlinProducerHint:
    return KotlinProducerHint(
        function_fq=str(data.get("function_fq") or "").strip(),
        type_simple=str(data.get("type_simple") or "").strip(),
        evidence_kind=str(data.get("evidence_kind") or "").strip(),
    )


def _receiver_bind_from_dict(data: Dict[str, Any]) -> KotlinReceiverBindRef:
    return KotlinReceiverBindRef(
        caller_function_fq=str(data.get("caller_function_fq") or "").strip(),
        caller_class_fq=_str_or_none(data.get("caller_class_fq")),
        line=_int_or_none(data.get("line")),
        receiver_name=str(data.get("receiver_name") or "").strip(),
        method=str(data.get("method") or "").strip(),
        producer_receiver_kind=str(data.get("producer_receiver_kind") or "").strip(),
        producer_receiver_name=_str_or_none(data.get("producer_receiver_name")),
        producer_method=str(data.get("producer_method") or "").strip(),
    )


def _local_classifier_from_dict(data: Dict[str, Any]) -> KotlinLocalClassifier:
    return KotlinLocalClassifier(
        id=str(data.get("id") or "").strip(),
        kind=str(data.get("kind") or "").strip(),
        name=_str_or_none(data.get("name")),
        line=_int_or_none(data.get("line")),
        super_types=_string_list(data.get("super_types")),
        shadowed_super_types=_string_list(data.get("shadowed_super_types")),
        delegated_super_types=_string_list(data.get("delegated_super_types")),
        member_names=_string_list(data.get("member_names")),
        is_open=_bool(data.get("is_open")),
        is_inner=_bool(data.get("is_inner")),
        in_class_body=_bool(data.get("in_class_body")),
        context_class_fq=_str_or_none(data.get("context_class_fq")),
        member_functions=[
            _func_from_dict(item) for item in _list_of_dicts(data.get("member_functions"))
            if str(item.get("name") or "").strip()
        ],
    )


def _call_reference_from_dict(data: Dict[str, Any]) -> KotlinCallReference:
    return KotlinCallReference(
        name=str(data.get("name") or "").strip(),
        source_kind=(
            str(data.get("source_kind") or "unqualified_direct_call").strip()
            or "unqualified_direct_call"
        ),
        qualified_name=_str_or_none(data.get("qualified_name")),
        is_unqualified_direct_call=_bool(
            data.get("is_unqualified_direct_call"),
            default=True,
        ),
        shadowed_by_local_function=_bool(
            data.get("shadowed_by_local_function"),
        ),
        shadowed_by_parameter=_bool(data.get("shadowed_by_parameter")),
        shadowed_by_local_value=_bool(data.get("shadowed_by_local_value")),
        shadowed_by_property=_bool(data.get("shadowed_by_property")),
        shadowed_by_consumer_declaration=_bool(
            data.get("shadowed_by_consumer_declaration"),
        ),
        caller_function_fq=_str_or_none(data.get("caller_function_fq")),
        caller_class_fq=_str_or_none(data.get("caller_class_fq")),
        receiver_kind=(str(data.get("receiver_kind") or "none").strip() or "none"),
        receiver_name=_str_or_none(data.get("receiver_name")),
        line=_int_or_none(data.get("line")),
        caller_signature=_str_or_none(data.get("caller_signature")),
        caller_receiver_type=_str_or_none(data.get("caller_receiver_type")),
        argument_count=_int_or_none(data.get("argument_count")),
        receiver_type=_str_or_none(data.get("receiver_type")),
        receiver_type_source=_str_or_none(data.get("receiver_type_source")),
        receiver_qualifier=_str_or_none(data.get("receiver_qualifier")),
        receiver_is_value_binding=_bool(data.get("receiver_is_value_binding")),
        receiver_binding_mutable=_bool(data.get("receiver_binding_mutable")),
        implicit_receiver_source=_str_or_none(data.get("implicit_receiver_source")),
        receiver_shadowed_by_local_classifier=_bool(data.get("receiver_shadowed_by_local_classifier")),
        implicit_receiver_barriers=_string_list(data.get("implicit_receiver_barriers")),
        implicit_receiver_barrier_lines=[
            int(x) if isinstance(x, int) else 0 for x in (data.get("implicit_receiver_barrier_lines") or ())
        ],
        implicit_receiver_barrier_args=[
            x if isinstance(x, str) else "" for x in (data.get("implicit_receiver_barrier_args") or ())
        ],
        receiver_local_classifier=_str_or_none(data.get("receiver_local_classifier")),
        caller_static_scope_fq=_str_or_none(data.get("caller_static_scope_fq")),
    )


def _decl_from_dict(data: Dict[str, Any]) -> KotlinDeclaration:
    return KotlinDeclaration(
        name=str(data.get("name") or "").strip(),
        visibility=str(data.get("visibility") or "public").strip() or "public",
        kind=_str_or_none(data.get("kind")),
        fq_name=_str_or_none(data.get("fq_name")),
        annotations=_string_list(data.get("annotations")),
        super_types=_string_list(data.get("super_types")),
        is_top_level=_bool(data.get("is_top_level"), default=True),
        is_member=_bool(data.get("is_member"), default=False),
        is_local=_bool(data.get("is_local"), default=False),
        is_inner=_bool(data.get("is_inner"), default=False),
    )


def _func_from_dict(data: Dict[str, Any]) -> KotlinFunction:
    return KotlinFunction(
        name=str(data.get("name") or "").strip(),
        visibility=str(data.get("visibility") or "public").strip() or "public",
        fq_name=_str_or_none(data.get("fq_name")),
        receiver_type=_str_or_none(data.get("receiver_type")),
        return_type=_str_or_none(data.get("return_type")),
        parameter_types=_string_list(data.get("parameter_types")),
        is_top_level=_bool(data.get("is_top_level"), default=True),
        is_member=_bool(data.get("is_member"), default=False),
        is_extension=_bool(data.get("is_extension"), default=False),
        is_suspend=_bool(data.get("is_suspend"), default=False),
        is_operator=_bool(data.get("is_operator"), default=False),
        is_infix=_bool(data.get("is_infix"), default=False),
        annotations=_string_list(data.get("annotations")),
        signature=_str_or_none(data.get("signature")),
        simple_name=_str_or_none(data.get("simple_name")),
        parameter_count=_int_or_none(data.get("parameter_count")) or 0,
        required_parameter_count=_int_or_none(data.get("required_parameter_count")) or 0,
        has_vararg=_bool(data.get("has_vararg"), default=False),
        receiver_is_type_parameter=_bool(data.get("receiver_is_type_parameter"), default=False),
        is_override=_bool(data.get("is_override"), default=False),
        function_type_parameters=[
            str(x) for x in (data.get("function_type_parameters") or ()) if isinstance(x, str) and ":" in x
        ],
        value_parameter_names=[
            x if isinstance(x, str) else "" for x in (data.get("value_parameter_names") or ())
        ],
        value_parameter_types=[
            x if isinstance(x, str) else "" for x in (data.get("value_parameter_types") or ())
        ],
        type_parameter_names=_string_list(data.get("type_parameter_names")),
    )


def _typealias_from_dict(data: Dict[str, Any]) -> KotlinTypeAlias:
    return KotlinTypeAlias(
        name=str(data.get("name") or "").strip(),
        visibility=str(data.get("visibility") or "public").strip() or "public",
        fq_name=_str_or_none(data.get("fq_name")),
        target=_str_or_none(data.get("target")),
        annotations=_string_list(data.get("annotations")),
        is_top_level=_bool(data.get("is_top_level"), default=True),
        is_member=_bool(data.get("is_member"), default=False),
        is_local=_bool(data.get("is_local"), default=False),
        type_parameter_names=_string_list(data.get("type_parameter_names")),
    )


def _property_from_dict(data: Dict[str, Any]) -> KotlinProperty:
    return KotlinProperty(
        name=str(data.get("name") or "").strip(),
        visibility=str(data.get("visibility") or "public").strip() or "public",
        fq_name=_str_or_none(data.get("fq_name")),
        type_ref=_str_or_none(data.get("type_ref")),
        is_top_level=_bool(data.get("is_top_level"), default=True),
        is_member=_bool(data.get("is_member"), default=False),
        is_var=_bool(data.get("is_var"), default=False),
        annotations=_string_list(data.get("annotations")),
    )


def kotlin_parsed_file_from_json(data: Dict[str, Any]) -> KotlinParsedFile:
    imports: List[KotlinImport] = []
    for imported in _list_of_dicts(data.get("imports")):
        path = str(imported.get("path") or "").strip()
        if not path:
            continue

        imports.append(
            KotlinImport(
                path=path,
                alias=_str_or_none(imported.get("alias")),
                is_wildcard=_bool(imported.get("is_wildcard")),
            )
        )

    return KotlinParsedFile(
        ok=_bool(data.get("ok")),
        parse_status=(
            str(data.get("parse_status") or ("ok" if data.get("ok") else "error"))
            .strip()
            or ("ok" if data.get("ok") else "error")
        ),
        file_path=Path(str(data.get("file_path") or "")),
        package_name=_str_or_none(data.get("package_name")),
        imports=imports,
        imports_internal_specs=_string_list(data.get("imports_internal_specs")),
        imports_external=_string_list(data.get("imports_external")),
        imports_all_raw=_string_list(data.get("imports_all_raw")),
        classes=[
            _decl_from_dict(item)
            for item in _list_of_dicts(data.get("classes"))
            if str(item.get("name") or "").strip()
        ],
        interfaces=[
            _decl_from_dict(item)
            for item in _list_of_dicts(data.get("interfaces"))
            if str(item.get("name") or "").strip()
        ],
        objects=[
            _decl_from_dict(item)
            for item in _list_of_dicts(data.get("objects"))
            if str(item.get("name") or "").strip()
        ],
        enums=[
            _decl_from_dict(item)
            for item in _list_of_dicts(data.get("enums"))
            if str(item.get("name") or "").strip()
        ],
        annotation_classes=[
            _decl_from_dict(item)
            for item in _list_of_dicts(data.get("annotation_classes"))
            if str(item.get("name") or "").strip()
        ],
        functions=[
            _func_from_dict(item)
            for item in _list_of_dicts(data.get("functions"))
            if str(item.get("name") or "").strip()
        ],
        type_aliases=[
            _typealias_from_dict(item)
            for item in _list_of_dicts(data.get("type_aliases"))
            if str(item.get("name") or "").strip()
        ],
        properties=[
            _property_from_dict(item)
            for item in _list_of_dicts(data.get("properties"))
            if str(item.get("name") or "").strip()
        ],
        annotations=_string_list(data.get("annotations")),
        declared_types=_string_list(data.get("declared_types")),
        declared_types_fq=_string_list(data.get("declared_types_fq")),
        extends=_string_list(data.get("extends")),
        implements=_string_list(data.get("implements")),
        refs_type=[
            _evidence_from_dict(item)
            for item in _list_of_dicts(data.get("refs_type"))
            if str(item.get("raw") or "").strip()
        ],
        refs_supertype=[
            _evidence_from_dict(item)
            for item in _list_of_dicts(data.get("refs_supertype"))
            if str(item.get("raw") or "").strip()
        ],
        refs_annotation=[
            _evidence_from_dict(item)
            for item in _list_of_dicts(data.get("refs_annotation"))
            if str(item.get("raw") or "").strip()
        ],
        refs_qualified=[
            _evidence_from_dict(item)
            for item in _list_of_dicts(data.get("refs_qualified"))
            if str(item.get("raw") or "").strip()
        ],
        refs_call=[
            _call_reference_from_dict(item)
            for item in _list_of_dicts(data.get("refs_call"))
            if str(item.get("name") or "").strip()
        ],
        local_value_shadow_types={
            (_str_or_none(item.get("caller_function_fq")), _int_or_none(item.get("line")),
             _int_or_none(item.get("column")), str(item.get("name") or "").strip()): str(item.get("local_value_shadow_type")).strip()
            for item in _list_of_dicts(data.get("refs_call"))
            if str(item.get("name") or "").strip() and str(item.get("local_value_shadow_type") or "").strip()
        },
        producer_hints=[
            _producer_hint_from_dict(item)
            for item in _list_of_dicts(data.get("producer_hints"))
            if str(item.get("function_fq") or "").strip() and str(item.get("type_simple") or "").strip()
        ],
        receiver_binds=[
            _receiver_bind_from_dict(item)
            for item in _list_of_dicts(data.get("receiver_binds"))
            if str(item.get("caller_function_fq") or "").strip()
            and str(item.get("receiver_name") or "").strip()
            and str(item.get("method") or "").strip()
        ],
        local_classifiers=[
            _local_classifier_from_dict(item)
            for item in _list_of_dicts(data.get("local_classifiers"))
            if str(item.get("id") or "").strip()
        ],
        exports=_string_list(data.get("exports")),
        problems=_string_list(data.get("problems")),
        loc_code=_int_or_none(data.get("loc_code")),
        error=_str_or_none(data.get("error")),
        # Fork patch 0027 (EL02 Gate D, KT-D1): only the helper keys no field above parses are kept; every
        # reader of KotlinParsedFile.raw (framework/jvm_adapter, jvm_declarative, jvm_persistence,
        # jvm_runtime_hooks) reads exactly these. The full dict(data) kept the original classes / functions /
        # refs lists alive beside their parsed dataclasses for the whole run.
        raw={k: data[k] for k in _RAW_KEYS_READ if k in data},
    )
