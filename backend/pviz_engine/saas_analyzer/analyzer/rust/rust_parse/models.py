# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

"""
Rust parsed file models.

These dataclasses represent the output of rustparser_cli (or any Rust parser backend).

Design goals:
- Backward compatible with previous minimal schema (keeps old fields like is_pub, fields: List[str])
- Additive richness without requiring a compiler (syn-based parsing, token strings, path heuristics)
- Structured visibility, attributes, docs, cfg-gating, and richer symbol shapes
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Shared helpers / types
# ---------------------------------------------------------------------------

VisibilityStr = str
"""
VisibilityStr examples:
- "private"
- "pub"
- "pub(crate)"
- "pub(super)"
- "pub(in path::to::mod)"
"""


@dataclass(frozen=True)
class RustSpan:
    """
    Optional source location info (best-effort).

    Keep this flexible: some parsers provide line/col; others provide byte offsets;
    some provide nothing. Leave None when unknown.
    """
    file: Optional[str] = None  # repo-relative or posix file id
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    col_start: Optional[int] = None
    col_end: Optional[int] = None


@dataclass
class RustAttribute:
    """
    A normalized representation of an attribute.

    name:
      - "derive"
      - "cfg"
      - "cfg_attr"
      - "tokio::main"
      - "serde::Serialize" (if you choose to store paths)
    tokens:
      - raw-ish token string contents, e.g. 'test', 'feature = "foo"', 'Serialize, Deserialize'
    """
    name: str
    tokens: Optional[str] = None


def vis_to_is_pub(vis: Optional[str]) -> bool:
    """Compatibility helper: treat any non-private visibility as "pub" if needed."""
    if not vis:
        return False
    v = vis.strip()
    return v != "private"


# ---------------------------------------------------------------------------
# Dependencies
# ---------------------------------------------------------------------------

@dataclass
class RustUseStatement:
    """Single use statement."""
    path: str  # e.g., "std::collections::HashMap"
    alias: Optional[str] = None  # e.g., "use foo as bar"
    is_glob: bool = False  # e.g., "use foo::*"

    # Compatibility + richer visibility
    is_pub: bool = False  # legacy (pub use)
    visibility: VisibilityStr = "private"  # preferred

    # Inline-module path relative to this file's declared module.
    # An empty tuple means file scope *only when* lexical_scope_known is True.
    # The explicit flag preserves conservative behavior for older CLI output
    # that did not emit lexical scope metadata.
    lexical_module_path: Tuple[str, ...] = field(default_factory=tuple)
    lexical_scope_known: bool = False
    # PVIZ-120 (PASS-53): declared inside a function/method body; visible only
    # there, so module-scope resolution must ignore it.
    in_fn: bool = False
    # PVIZ-174 (PASS-57): enclosing body label when in_fn.
    fn_scope: Optional[str] = None

    attrs: List[RustAttribute] = field(default_factory=list)
    span: Optional[RustSpan] = None


@dataclass
class RustModDeclaration:
    """Module declaration (mod foo;)."""
    name: str

    # Compatibility + richer visibility
    is_pub: bool = False
    visibility: VisibilityStr = "private"

    is_inline: bool = False  # mod foo { } vs mod foo;

    attrs: List[RustAttribute] = field(default_factory=list)
    cfg: List[str] = field(default_factory=list)  # extracted from #[cfg(...)]
    doc: Optional[str] = None
    span: Optional[RustSpan] = None


# ---------------------------------------------------------------------------
# Symbols
# ---------------------------------------------------------------------------

@dataclass
class RustParam:
    """
    A function parameter. Without a compiler, we store best-effort strings.
    Examples:
      name="path", ty="&Path", raw="path: &Path"
      name=None, ty=None, raw="self"
    """
    raw: str
    name: Optional[str] = None
    ty: Optional[str] = None


@dataclass
class RustField:
    """Struct/tuple fields (best-effort)."""
    # name is None for tuple fields (unnamed)
    name: Optional[str] = None
    ty: Optional[str] = None

    # Compatibility + richer visibility
    is_pub: bool = False
    visibility: VisibilityStr = "private"

    attrs: List[RustAttribute] = field(default_factory=list)
    doc: Optional[str] = None
    span: Optional[RustSpan] = None


@dataclass
class RustVariant:
    """Enum variant (best-effort)."""
    name: str
    fields: List[RustField] = field(default_factory=list)
    attrs: List[RustAttribute] = field(default_factory=list)
    doc: Optional[str] = None
    span: Optional[RustSpan] = None


@dataclass
class RustFunction:
    """Function definition."""
    name: str

    # Compatibility + richer visibility
    is_pub: bool = False
    visibility: VisibilityStr = "private"

    is_async: bool = False
    is_unsafe: bool = False
    is_const: bool = False
    is_extern: bool = False  # extern "C" fn ...
    abi: Optional[str] = None  # "C", "system", etc.

    # Backward compatible fields
    params: List[str] = field(default_factory=list)  # legacy: raw token strings
    return_type: Optional[str] = None

    # Preferred rich params (optional)
    params_rich: List[RustParam] = field(default_factory=list)

    generics: Optional[str] = None
    where_clause: Optional[str] = None

    # PVIZ-173 (PASS-57): inline-module scope (see RustTrait); used to
    # resolve type references against the declaring scope.
    lexical_module_path: Tuple[str, ...] = field(default_factory=tuple)
    lexical_scope_known: bool = False
    # PVIZ-174 (PASS-57): declared inside a function/method body or a
    # const/static initializer block (`fn_scope` names that body, e.g.
    # "outer", "Store::save", "{const _}"). Not a module-scope item: it must
    # never satisfy module-scope resolution or be published as one.
    in_fn: bool = False
    fn_scope: Optional[str] = None

    attrs: List[RustAttribute] = field(default_factory=list)
    cfg: List[str] = field(default_factory=list)
    doc: Optional[str] = None
    span: Optional[RustSpan] = None


@dataclass
class RustStruct:
    """Struct definition."""
    name: str

    # Compatibility + richer visibility
    is_pub: bool = False
    visibility: VisibilityStr = "private"

    # Backward compatible field list (names only)
    fields: List[str] = field(default_factory=list)

    # Preferred rich field list
    fields_rich: List[RustField] = field(default_factory=list)

    derives: List[str] = field(default_factory=list)
    generics: Optional[str] = None
    where_clause: Optional[str] = None

    # PVIZ-173 (PASS-57): inline-module scope (see RustTrait); used to
    # resolve type references against the declaring scope.
    lexical_module_path: Tuple[str, ...] = field(default_factory=tuple)
    lexical_scope_known: bool = False
    # PVIZ-174 (PASS-57): declared inside a function/method body or a
    # const/static initializer block (`fn_scope` names that body, e.g.
    # "outer", "Store::save", "{const _}"). Not a module-scope item: it must
    # never satisfy module-scope resolution or be published as one.
    in_fn: bool = False
    fn_scope: Optional[str] = None

    attrs: List[RustAttribute] = field(default_factory=list)
    cfg: List[str] = field(default_factory=list)
    doc: Optional[str] = None
    span: Optional[RustSpan] = None


@dataclass
class RustEnum:
    """Enum definition."""
    name: str

    # Compatibility + richer visibility
    is_pub: bool = False
    visibility: VisibilityStr = "private"

    # Backward compatible variants (names only)
    variants: List[str] = field(default_factory=list)

    # Preferred rich variants
    variants_rich: List[RustVariant] = field(default_factory=list)

    derives: List[str] = field(default_factory=list)
    generics: Optional[str] = None
    where_clause: Optional[str] = None

    # PVIZ-173 (PASS-57): inline-module scope (see RustTrait); used to
    # resolve type references against the declaring scope.
    lexical_module_path: Tuple[str, ...] = field(default_factory=tuple)
    lexical_scope_known: bool = False
    # PVIZ-174 (PASS-57): declared inside a function/method body or a
    # const/static initializer block (`fn_scope` names that body, e.g.
    # "outer", "Store::save", "{const _}"). Not a module-scope item: it must
    # never satisfy module-scope resolution or be published as one.
    in_fn: bool = False
    fn_scope: Optional[str] = None

    attrs: List[RustAttribute] = field(default_factory=list)
    cfg: List[str] = field(default_factory=list)
    doc: Optional[str] = None
    span: Optional[RustSpan] = None


@dataclass
class RustTrait:
    """Trait definition."""
    name: str

    # Compatibility + richer visibility
    is_pub: bool = False
    visibility: VisibilityStr = "private"

    is_unsafe: bool = False

    # Backward compatible methods (names only)
    methods: List[str] = field(default_factory=list)

    # Preferred rich methods
    methods_rich: List[RustFunction] = field(default_factory=list)

    supertraits: List[str] = field(default_factory=list)
    generics: Optional[str] = None
    where_clause: Optional[str] = None

    # PVIZ-222 (PASS-83): methods with a default body (rustparser_cli
    # `has_default`; empty from older binaries).
    default_methods: List[str] = field(default_factory=list)

    # PVIZ-062 (PASS-35): inline-module scope relative to the file's
    # module_path. Empty means file scope only when lexical_scope_known.
    lexical_module_path: Tuple[str, ...] = field(default_factory=tuple)
    lexical_scope_known: bool = False
    # PVIZ-174 (PASS-57): declared inside a function/method body or a
    # const/static initializer block (`fn_scope` names that body, e.g.
    # "outer", "Store::save", "{const _}"). Not a module-scope item: it must
    # never satisfy module-scope resolution or be published as one.
    in_fn: bool = False
    fn_scope: Optional[str] = None

    attrs: List[RustAttribute] = field(default_factory=list)
    cfg: List[str] = field(default_factory=list)
    doc: Optional[str] = None
    span: Optional[RustSpan] = None


@dataclass
class RustImpl:
    """Impl block."""
    target: str  # struct/enum name or type token string
    trait_name: Optional[str] = None  # None for inherent impl
    is_unsafe: bool = False

    # Backward compatible methods (names only)
    methods: List[str] = field(default_factory=list)

    # Preferred rich methods
    methods_rich: List[RustFunction] = field(default_factory=list)

    generics: Optional[str] = None
    where_clause: Optional[str] = None

    # PVIZ-062 (PASS-35): inline-module scope of the impl block (see RustTrait).
    lexical_module_path: Tuple[str, ...] = field(default_factory=tuple)
    lexical_scope_known: bool = False
    # PVIZ-174 (PASS-57): declared inside a function/method body or a
    # const/static initializer block (`fn_scope` names that body, e.g.
    # "outer", "Store::save", "{const _}"). Not a module-scope item: it must
    # never satisfy module-scope resolution or be published as one.
    in_fn: bool = False
    fn_scope: Optional[str] = None

    attrs: List[RustAttribute] = field(default_factory=list)
    cfg: List[str] = field(default_factory=list)
    doc: Optional[str] = None
    span: Optional[RustSpan] = None


@dataclass
class RustCallSite:
    """
    Function-body call-site evidence (PVIZ-005 PASS-7 / PVIZ-034).

    kind: "call" | "method_call"
    caller_name / caller_owner: enclosing fn/method identity (owner is the
        impl target type or trait name, None for free functions).
    caller_scope: PVIZ-184 (PASS-73) -- the caller is a block-local fn;
        the enclosing body it is declared in (its `fn_scope`). None for
        module-scope callers and for older binaries.
    callee_path: for `kind == "call"` with a Path callee (e.g. "foo::bar",
        "Self::new", "HashMap::new"). None for method calls.
    method_name / receiver: for `kind == "method_call"`.
    """
    kind: str
    caller_name: str
    caller_owner: Optional[str] = None
    callee_path: Optional[str] = None
    method_name: Optional[str] = None
    receiver: Optional[str] = None
    line: Optional[int] = None
    # Accuracy overhaul (DYNAMIC calls): for a `kind == "call"` whose callee is a value, not a path -- "field"
    # (`(self.f)(x)`), "container" (`fs[i](x)`) or "call_result" (`make()(x)`). None otherwise.
    callee_value: Optional[str] = None
    caller_scope: Optional[str] = None
    # PVIZ-242 (PASS-93): inline-module scope of the call site
    # (`lexical_scope_known` False for older binaries); `receiver_bounds` --
    # the written trait bounds of a generic / `dyn` / `impl Trait` parameter
    # receiver; `caller_trait_default` -- the caller is a trait default
    # method; `qself_type` / `qself_trait` -- a `<Ty as Trait>::m` callee.
    lexical_module_path: Tuple[str, ...] = field(default_factory=tuple)
    lexical_scope_known: bool = False
    receiver_bounds: List[str] = field(default_factory=list)
    # CR02 (D-RS1): concrete written path type of a never-rebound parameter receiver (rustparser_cli
    # RustCallSite.receiver_param_type), e.g. "Foo", "a::Foo<T>", "Self".
    receiver_param_type: Optional[str] = None
    caller_trait_default: bool = False
    qself_type: Optional[str] = None
    qself_trait: Optional[str] = None
    # PVIZ-242 (PASS-93): the `T` of `T::m` / `<T as Trait>::m` is a type
    # parameter in scope; `qualifier_bounds` are its written trait bounds.
    generic_qualifier: bool = False
    qualifier_bounds: List[str] = field(default_factory=list)
    # FW-08/FW-09/FW-11 (campaign PVIZ-FRAMEWORK-20261020, pass F02):
    # registration evidence (CR02: `pos` / `recv_call` also link builder chains in the call resolver): callee
    # name-token position (line, col), raw argument facts (rustparser
    # RustArg dicts), the call receiver's summary and the receiver's `let`
    # binding site.
    pos: Optional[Tuple[int, int]] = None
    args: List[Dict[str, Any]] = field(default_factory=list)
    args_total: int = 0
    recv_call: Optional[Dict[str, Any]] = None
    recv_binding: Optional[Tuple[int, int]] = None


@dataclass
class RustProducerHint:
    """PVIZ-067 (PASS-19): structurally-proven factory/producer evidence.
    See rustparser_cli's `rust_infer_producer_hint` doc comment for the
    exact (bounded, agree-or-drop) classification rule."""
    func_name: str
    caller_owner: Optional[str] = None
    type_simple: str = ""
    evidence_kind: str = ""  # direct_return | local_constructed_return | branch_agreement | producer_chain
    # PVIZ-207 (PASS-75): "producer_chain" hints have no type_simple; their
    # value sites are {"kind": "new", "type_simple"} / {"kind": "call",
    # "callee_path"} (RustCallSite.callee_path spelling).
    value_sites: List[Dict[str, str]] = field(default_factory=list)
    # Enclosing body label of a block-local fn (RustCallSite.caller_scope
    # spelling); a trait default method (`caller_owner` = the trait).
    caller_scope: Optional[str] = None
    trait_default: bool = False


@dataclass
class RustReceiverBindRef:
    """PVIZ-071 (PASS-21): bounded local receiver-binding evidence. See
    rustparser_cli's `rust_collect_receiver_binds` doc comment for the
    exact (agree-or-drop, shadowing-safe) rules. `producer_callee_path` is
    the same string shape `RustCallSite.callee_path` uses -- resolved
    through the identical cascade `rust_call_graph.py` already builds for
    ordinary `kind == "call"` resolution."""
    caller_name: str
    caller_owner: Optional[str] = None
    line: Optional[int] = None
    receiver_name: str = ""
    method: str = ""
    producer_callee_path: str = ""


@dataclass
class RustTypeAlias:
    """Type alias definition (type Foo = Bar;)."""
    name: str

    # Compatibility + richer visibility
    is_pub: bool = False
    visibility: VisibilityStr = "private"

    target: str = ""  # token string for RHS
    generics: Optional[str] = None
    where_clause: Optional[str] = None

    attrs: List[RustAttribute] = field(default_factory=list)
    cfg: List[str] = field(default_factory=list)
    doc: Optional[str] = None
    span: Optional[RustSpan] = None


@dataclass
class RustConst:
    """Const definition (const NAME: Ty = ...)."""
    name: str

    # Compatibility + richer visibility
    is_pub: bool = False
    visibility: VisibilityStr = "private"

    ty: Optional[str] = None
    value: Optional[str] = None  # token string (optional)

    attrs: List[RustAttribute] = field(default_factory=list)
    cfg: List[str] = field(default_factory=list)
    doc: Optional[str] = None
    span: Optional[RustSpan] = None


@dataclass
class RustStatic:
    """Static definition (static NAME: Ty = ...)."""
    name: str

    # Compatibility + richer visibility
    is_pub: bool = False
    visibility: VisibilityStr = "private"

    is_mut: bool = False
    ty: Optional[str] = None
    value: Optional[str] = None  # token string (optional)

    attrs: List[RustAttribute] = field(default_factory=list)
    cfg: List[str] = field(default_factory=list)
    doc: Optional[str] = None
    span: Optional[RustSpan] = None


# ---------------------------------------------------------------------------
# Parsed file
# ---------------------------------------------------------------------------

@dataclass
class RustParsedFile:
    """
    Parsed Rust file result.

    Notes:
    - `module_path` is intended to be set by either:
        (a) the parser backend (ideal), or
        (b) path-based inference in Python (good fallback)
    - `attributes_raw` is optional: store raw attribute tokens if you want
      LLM-friendly "what knobs exist" context without a compiler.
    """
    file_path: Path
    ok: bool
    parse_status: str  # "ok", "error", "no_cli", etc.

    # Module identity
    module_path: Optional[str] = None  # e.g., "crate::foo::bar"
    crate_name: Optional[str] = None   # optional (if you infer from Cargo layout)
    edition: Optional[str] = None      # optional (if you parse Cargo.toml; not required)

    # Dependencies
    use_statements: List[RustUseStatement] = field(default_factory=list)
    mod_declarations: List[RustModDeclaration] = field(default_factory=list)

    # Symbols
    functions: List[RustFunction] = field(default_factory=list)
    structs: List[RustStruct] = field(default_factory=list)
    enums: List[RustEnum] = field(default_factory=list)
    traits: List[RustTrait] = field(default_factory=list)
    impls: List[RustImpl] = field(default_factory=list)
    type_aliases: List[RustTypeAlias] = field(default_factory=list)
    consts: List[RustConst] = field(default_factory=list)
    statics: List[RustStatic] = field(default_factory=list)
    # Phase 7 (2026-12-02): module-scope const / static string literals: [{name, module (inline mod path), value}]
    string_consts: List[Dict[str, Any]] = field(default_factory=list)
    calls: List[RustCallSite] = field(default_factory=list)
    producer_hints: List[RustProducerHint] = field(default_factory=list)
    receiver_binds: List[RustReceiverBindRef] = field(default_factory=list)

    # File-level metadata & knobs
    has_macro_use: bool = False  # #[macro_use]
    is_lib: bool = False  # lib.rs
    is_main: bool = False  # main.rs
    is_mod: bool = False  # mod.rs

    # Attributes (file-level)
    attrs: List[RustAttribute] = field(default_factory=list)
    cfg: List[str] = field(default_factory=list)
    doc: Optional[str] = None
    attributes_raw: List[str] = field(default_factory=list)  # optional raw strings

    # Error info
    error: Optional[str] = None

    # Optional “quality” / summary hints (no compiler required)
    problems: List[str] = field(default_factory=list)

    loc_code: Optional[int] = None
    sloc_code: Optional[int] = None
    comment_lines: Optional[int] = None
    blank_lines: Optional[int] = None
    comment_pct: Optional[float] = None

    hash: Optional[int] = None
    span: Optional[RustSpan] = None


# ---------------------------------------------------------------------------
# Normalization utilities (optional, safe to use from Python)
# ---------------------------------------------------------------------------

def normalize_visibility(vis: Optional[str]) -> VisibilityStr:
    """
    Normalize visibility strings into a small stable set.
    Keep it permissive — don’t throw.
    """
    if not vis:
        return "private"
    v = vis.strip()
    if not v:
        return "private"
    if v == "pub":
        return "pub"
    if v.startswith("pub(") and v.endswith(")"):
        return v  # keep exact
    if v.startswith("pub "):  # weird formatting
        return "pub"
    if v == "private":
        return "private"
    # fallback: store as-is (still better than losing it)
    return v


def backfill_is_pub_from_visibility() -> None:
    """
    Placeholder for any future migration scripts.
    Keep as no-op for now.
    """
    return
