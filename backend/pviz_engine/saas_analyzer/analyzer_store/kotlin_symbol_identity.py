# SPDX-License-Identifier: AGPL-3.0-only
# analyzer_store/kotlin_symbol_identity.py
"""
Shared Kotlin declaration identity + type-name scope (PVIZ-PASS-26:
PVIZ-043 / PVIZ-044 / PVIZ-061).

One implementation, consumed by:
  - analyzer/kotlin/kotlin_call_graph.py   (caller/callee symbol ids,
    extension-call receiver typing)
  - analyzer_store/method_ownership.py     (owner-qualified method ids,
    OwnerSupertype parent resolution)
  - analyzer/kotlin/kotlin_nodefacts_symbols.py (dead-code function ids)

so caller ids, callee ids, ownership ids and dead-code candidate ids are
always comparable by plain string equality.

Symbol-name conventions (the part after "<file_id>#" in make_symbol_id):

  member / top-level function  "<fq_name>"                 p.Widget.render
  top-level extension          "<pkg>.<Receiver>::<name>"  p.Widget::renderFancy
  overloaded in its file       "<...><signature>"          p.Widget.run(Int)

`::` (Kotlin's own callable-reference notation, `Widget::renderFancy`)
keeps an extension distinct from a same-named member of a class whose
simple name equals the receiver text -- both share the parser fq_name
"p.Widget.render". The signature suffix is appended ONLY when the same
(fq_name, extension-ness) is declared with two or more distinct
signatures in the same file: symbol ids are already file-anchored, so
overloads in different files never collide, and every non-overloaded
identity stays byte-identical to the pre-PASS-26 form.

Type-name scope: `KotlinTypeScope.resolve(file_id, text, context=...)`
resolves a source-level type name (supertype entry, extension receiver,
declared local/parameter/property type, class/object qualifier) to an
internal fully-qualified declaration using only structural evidence, in
Kotlin's own precedence order (PASS-30 / PVIZ-096 contract, see
KOTLIN_TYPE_SCOPE_CONTRACT.md):

  1. fully-qualified text naming an internal declaration
  2. lexical classifier scopes, innermost first: `context` (the classifier
     whose BODY contains the reference) and each lexically enclosing
     classifier. At each level a classifier declared DIRECTLY in it wins
     (`lexical_scope`); a same-named classifier visible only through that
     level's companion object or inherited from one of its internal
     supertypes is not modeled exactly and makes the name `ambiguous`
  3. explicit (non-wildcard) import / alias -- an EXTERNAL explicit import
     wins too: it is never "fallen back" past to a same-package declaration
  4. same-package TOP-LEVEL declaration (any file of the package, unique)
  5. wildcard import of an internal package or classifier (unique across
     all internal wildcard targets)
  6. a small fixed set of Kotlin default-import core types (kotlin.String,
     kotlin.Int, ...)

"Declared somewhere in the same file" is NOT a scope level: a nested
declaration is visible by its bare name only from inside its lexical
outer owners (level 2) or through an import. A supertype entry of
classifier D is resolved in D's OUTER lexical scope (`resolve_supertype`);
a same-named classifier nested in D itself makes it `ambiguous`.

Anything else is `unresolved` / `ambiguous` -- never a repository-wide
simple-name join. Indexes are built once, O(declarations + imports);
every lookup is dict access over the lexical chain and the (memoized,
cycle-safe) supertype closure of each chain level. Supertype resolutions
and closures are pre-computed in sorted fq order, so results never depend
on file discovery order.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Set, Tuple

# How a type name was resolved. INTERNAL_HOWS name an internal declaration.
HOW_FULLY_QUALIFIED = "fully_qualified"
HOW_EXPLICIT_IMPORT = "explicit_import"
# PASS-30 (PVIZ-096): no longer produced -- "same file" is not a Kotlin
# scope level. Kept so consumers can still read pre-PASS-30 artifacts.
HOW_SAME_FILE = "same_file"
HOW_LEXICAL = "lexical_scope"
HOW_SAME_PACKAGE = "same_package"
HOW_WILDCARD_IMPORT = "wildcard_import"
HOW_BUILTIN = "builtin"
HOW_EXTERNAL_IMPORT = "external_import"
HOW_EXTERNAL_QUALIFIED = "external_qualified"
HOW_UNRESOLVED = "unresolved"
HOW_AMBIGUOUS = "ambiguous"

INTERNAL_HOWS: FrozenSet[str] = frozenset({
    HOW_FULLY_QUALIFIED, HOW_LEXICAL, HOW_EXPLICIT_IMPORT, HOW_SAME_FILE, HOW_SAME_PACKAGE,
    HOW_WILDCARD_IMPORT,
})
EXTERNAL_HOWS: FrozenSet[str] = frozenset({HOW_EXTERNAL_IMPORT, HOW_EXTERNAL_QUALIFIED})

# Kotlin default-import core types that a project/java star import cannot
# realistically shadow. Deliberately small: collection/IO names are NOT
# here (java.util.* would shadow List/Map), so they stay unresolved.
KOTLIN_CORE_TYPES: FrozenSet[str] = frozenset({
    "String", "Int", "Long", "Short", "Byte", "Double", "Float", "Boolean", "Char",
    "Any", "Unit", "Nothing", "Number", "CharSequence", "Comparable",
})

# Complete supertype closures for the literal-typed builtins the parser can
# prove from a literal receiver ("abc", 1, 1L, 1.0, 1f, true, 'c').
_BUILTIN_CLOSURES: Dict[str, FrozenSet[str]] = {
    "kotlin.String": frozenset({"kotlin.String", "kotlin.CharSequence", "kotlin.Comparable", "kotlin.Any"}),
    "kotlin.Int": frozenset({"kotlin.Int", "kotlin.Number", "kotlin.Comparable", "kotlin.Any"}),
    "kotlin.Long": frozenset({"kotlin.Long", "kotlin.Number", "kotlin.Comparable", "kotlin.Any"}),
    "kotlin.Double": frozenset({"kotlin.Double", "kotlin.Number", "kotlin.Comparable", "kotlin.Any"}),
    "kotlin.Float": frozenset({"kotlin.Float", "kotlin.Number", "kotlin.Comparable", "kotlin.Any"}),
    "kotlin.Boolean": frozenset({"kotlin.Boolean", "kotlin.Comparable", "kotlin.Any"}),
    "kotlin.Char": frozenset({"kotlin.Char", "kotlin.Comparable", "kotlin.Any"}),
}

TYPEALIAS_KIND = "typealias"


def _s(x: Any) -> str:
    try:
        return str(x).strip() if x is not None else ""
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Symbol-name helpers
# ---------------------------------------------------------------------------

def compact_receiver_text(receiver_type: str) -> str:
    """Receiver text as it appears in an extension symbol name: whitespace
    removed, '#' (the symbol-id file separator) neutralized."""
    return re.sub(r"\s+", "", _s(receiver_type)).replace("#", "_")


def extension_symbol_name(prefix: str, receiver_type: str, simple_name: str) -> str:
    recv = compact_receiver_text(receiver_type)
    head = f"{prefix}.{recv}" if prefix else recv
    return f"{head}::{simple_name}"


def with_signature(name: str, signature: Optional[str], overloaded: bool) -> str:
    return f"{name}{signature}" if overloaded and signature else name


def signature_base(name: str) -> str:
    """'run(Int,String)' -> 'run'; names without a trailing signature are
    returned unchanged (never alters Python/other-language method names)."""
    s = _s(name)
    if s.endswith(")") and "(" in s:
        return s.split("(", 1)[0]
    return s


def arity_compatible(fn: Any, argument_count: Optional[int]) -> bool:
    """True when a call with `argument_count` value arguments can bind to
    `fn` (required <= n <= total, or n >= required with a vararg). Unknown
    arity (None) or a parser record without signature data is always
    compatible -- arity only ever NARROWS a candidate set."""
    if argument_count is None or getattr(fn, "signature", None) is None:
        return True
    try:
        n = int(argument_count)
        required = int(getattr(fn, "required_parameter_count", 0) or 0)
        total = int(getattr(fn, "parameter_count", 0) or 0)
    except Exception:
        return True
    if n < required:
        return False
    return bool(getattr(fn, "has_vararg", False)) or n <= total


def overloaded_groups(functions: Iterable[Any]) -> Set[Tuple[str, bool]]:
    """(fq_name, is_extension) groups declared with >= 2 distinct
    signatures in ONE file's `functions` list."""
    sigs: Dict[Tuple[str, bool], Set[str]] = {}
    for fn in functions or ():
        fq = _s(getattr(fn, "fq_name", None))
        sig = getattr(fn, "signature", None)
        if not fq or sig is None:
            continue
        key = (fq, bool(_s(getattr(fn, "receiver_type", None))))
        sigs.setdefault(key, set()).add(str(sig))
    return {k for k, v in sigs.items() if len(v) >= 2}


def function_symbol_name(fn: Any, package: str, overloaded: Set[Tuple[str, bool]]) -> Optional[str]:
    """Canonical symbol name (without "<file>#") for one parsed Kotlin
    function declaration, or None when it carries no fq identity.
    Top-level extensions use the `::` form; member extensions keep their
    parser fq form (they are never resolved as callees -- see
    KOTLIN_EXTENSION_CALL_MODEL.md)."""
    fq = _s(getattr(fn, "fq_name", None))
    if not fq:
        return None
    recv = _s(getattr(fn, "receiver_type", None))
    is_member = bool(getattr(fn, "is_member", False))
    name = fq
    if recv and not is_member:
        simple = _s(getattr(fn, "simple_name", None)) or _simple_from_display(_s(getattr(fn, "name", "")), recv)
        if simple:
            name = extension_symbol_name(package, recv, simple)
    return with_signature(name, getattr(fn, "signature", None), (fq, bool(recv)) in overloaded)


def _simple_from_display(display: str, receiver_type: str) -> str:
    prefix = f"{receiver_type}."
    return display[len(prefix):] if display.startswith(prefix) else ""


def caller_symbol_name(
    *, caller_fq: str, caller_class_fq: Optional[str], caller_receiver_type: Optional[str],
    caller_signature: Optional[str], package: str, overloaded: Set[Tuple[str, bool]],
) -> str:
    """Caller identity for a call site, using exactly the same rules as
    `function_symbol_name` for the enclosing declaration."""
    recv = _s(caller_receiver_type)
    name = caller_fq
    if recv and not _s(caller_class_fq):
        expected = f"{package}.{recv}." if package else f"{recv}."
        if caller_fq.startswith(expected) and len(caller_fq) > len(expected):
            name = extension_symbol_name(package, recv, caller_fq[len(expected):])
    return with_signature(name, caller_signature, (caller_fq, bool(recv)) in overloaded)


# ---------------------------------------------------------------------------
# Type-name normalization + scope
# ---------------------------------------------------------------------------

def _strip_generic_args(text: str) -> str:
    out: List[str] = []
    depth = 0
    for ch in text:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def normalize_type_text(raw: Any) -> Optional[str]:
    """'p.Box<T>?' -> 'p.Box'. None for function types, annotated types,
    star projections and anything that is not a plain (dotted) name."""
    t = re.sub(r"\s+", "", _s(raw))
    if not t or "->" in t or "@" in t or t.startswith("("):
        return None
    t = _strip_generic_args(t).rstrip("?")
    if t.endswith("()"):
        t = t[:-2]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*", t):
        return None
    return t


@dataclass(frozen=True)
class TypeResolution:
    fq: Optional[str]
    how: str
    kind: Optional[str] = None

    @property
    def internal(self) -> bool:
        return self.how in INTERNAL_HOWS and bool(self.fq)

    @property
    def builtin(self) -> bool:
        return self.how == HOW_BUILTIN and bool(self.fq)

    @property
    def external(self) -> bool:
        return self.how in EXTERNAL_HOWS and bool(self.fq)


_UNRESOLVED = TypeResolution(None, HOW_UNRESOLVED)
_AMBIGUOUS = TypeResolution(None, HOW_AMBIGUOUS)


class KotlinTypeScope:
    """Per-repository, structurally-proven Kotlin type-name resolution over
    an already-parsed `parse_cache` (Dict[file_id, KotlinParsedFile])."""

    def __init__(self, parse_cache: Mapping[str, Any]) -> None:
        self.file_pkg: Dict[str, str] = {}
        self.file_explicit_imports: Dict[str, Dict[str, List[str]]] = {}
        self.file_wildcards: Dict[str, List[str]] = {}
        # simple name -> fqs declared anywhere in the file (incl. nested).
        # NOT a resolution level (PVIZ-096); only used to keep a dotted name
        # whose head is a same-file declaration from being called external.
        self.file_decls: Dict[str, Dict[str, Set[str]]] = {}
        self.pkg_top: Dict[Tuple[str, str], Set[str]] = {}
        self.fq_kind: Dict[str, str] = {}
        self.fq_files: Dict[str, Set[str]] = {}
        self.fq_supertypes_raw: Dict[str, List[Tuple[str, str]]] = {}
        self.internal_packages: Set[str] = set()
        # PVIZ-096 (PASS-30): classifier fq -> fq of the companion object(s)
        # declared directly in it (for the lexical-level ambiguity guard).
        self.companions_of: Dict[str, Set[str]] = {}
        self._super_cache: Dict[str, Tuple[TypeResolution, ...]] = {}
        self._closure_cache: Dict[str, Tuple[FrozenSet[str], bool]] = {}
        self._closure_active: Set[str] = set()

        for file_id, pf in (parse_cache or {}).items():
            if not getattr(pf, "ok", False):
                continue
            pkg = _s(getattr(pf, "package_name", None))
            self.file_pkg[file_id] = pkg
            self.internal_packages.add(pkg)

            explicit: Dict[str, List[str]] = {}
            wildcards: List[str] = []
            for imp in getattr(pf, "imports", None) or ():
                path = _s(getattr(imp, "path", ""))
                if not path:
                    continue
                if getattr(imp, "is_wildcard", False):
                    wildcards.append(path[:-2] if path.endswith(".*") else path)
                    continue
                local = _s(getattr(imp, "alias", None)) or path.rsplit(".", 1)[-1]
                if local:
                    explicit.setdefault(local, []).append(path)
            self.file_explicit_imports[file_id] = explicit
            self.file_wildcards[file_id] = sorted(set(wildcards))

            decls: Dict[str, Set[str]] = {}
            for seq, is_alias in (
                (getattr(pf, "classes", None) or (), False),
                (getattr(pf, "interfaces", None) or (), False),
                (getattr(pf, "objects", None) or (), False),
                (getattr(pf, "enums", None) or (), False),
                (getattr(pf, "annotation_classes", None) or (), False),
                (getattr(pf, "type_aliases", None) or (), True),
            ):
                for d in seq:
                    fq = _s(getattr(d, "fq_name", None))
                    if not fq:
                        continue
                    simple = fq.rsplit(".", 1)[-1]
                    kind = TYPEALIAS_KIND if is_alias else (_s(getattr(d, "kind", None)) or "class")
                    self.fq_kind.setdefault(fq, kind)
                    self.fq_files.setdefault(fq, set()).add(file_id)
                    decls.setdefault(simple, set()).add(fq)
                    if bool(getattr(d, "is_top_level", True)) and not bool(getattr(d, "is_member", False)):
                        self.pkg_top.setdefault((pkg, simple), set()).add(fq)
                    for parent in getattr(d, "super_types", None) or ():
                        ps = _s(parent)
                        if ps:
                            self.fq_supertypes_raw.setdefault(fq, []).append((ps, file_id))
            self.file_decls[file_id] = decls

        for fq, kind in self.fq_kind.items():
            if kind == "companion_object":
                outer = fq.rpartition(".")[0]
                if outer in self.fq_kind:
                    self.companions_of.setdefault(outer, set()).add(fq)
        for fq in self.fq_supertypes_raw:
            self.fq_supertypes_raw[fq].sort()

        # Resolve every supertype list / closure once, in sorted fq order:
        # lexical lookups consult supertype closures, so the (memoized)
        # results must never depend on which consumer asked first.
        for fq in sorted(self.fq_kind):
            self.closure(fq)

    # -- resolution --------------------------------------------------------

    def resolve(self, file_id: str, raw: Any, context: Optional[str] = None) -> TypeResolution:
        """`context`: fq of the innermost classifier whose BODY lexically
        contains the reference (None at file level / unknown)."""
        t = normalize_type_text(raw)
        if not t or file_id not in self.file_pkg:
            return _UNRESOLVED
        if "." in t:
            return self._resolve_dotted(file_id, t, context)
        return self._resolve_simple(file_id, t, context)

    def resolve_supertype(self, file_id: str, raw: Any, owner_fq: str) -> TypeResolution:
        """A supertype entry of classifier `owner_fq`: resolved in the
        owner's OUTER lexical scope. A classifier nested in the owner itself
        under the reference's head name is not modeled -> ambiguous."""
        t = normalize_type_text(raw)
        if t and owner_fq and f"{owner_fq}.{t.split('.', 1)[0]}" in self.fq_kind:
            return _AMBIGUOUS
        return self.resolve(file_id, raw, context=self.lexical_outer(owner_fq))

    def lexical_outer(self, fq: Optional[str]) -> Optional[str]:
        """The classifier lexically enclosing classifier `fq` (None for a
        top-level declaration)."""
        if not fq:
            return None
        outer = fq.rpartition(".")[0]
        return outer if outer and outer in self.fq_kind else None

    def _with_kind(self, fq: str, how: str) -> TypeResolution:
        return TypeResolution(fq, how, self.fq_kind.get(fq))

    def _lexical(self, name: str, context: Optional[str]) -> Optional[TypeResolution]:
        """Level 2: classifiers declared directly in `context` or one of its
        lexical outer classifiers, innermost first. None = no lexical
        candidate (continue with imports/package)."""
        level = context if context and context in self.fq_kind else None
        while level is not None:
            direct = f"{level}.{name}"
            if direct in self.fq_kind:
                return self._with_kind(direct, HOW_LEXICAL)
            for comp in sorted(self.companions_of.get(level, ())):
                if f"{comp}.{name}" in self.fq_kind:
                    return _AMBIGUOUS
            closure, _complete = self.closure(level)
            for sup in closure:
                if sup != level and f"{sup}.{name}" in self.fq_kind:
                    return _AMBIGUOUS  # inherited nested classifier: not modeled
            level = self.lexical_outer(level)
        return None

    def _resolve_dotted(self, file_id: str, t: str, context: Optional[str] = None) -> TypeResolution:
        if t in self.fq_kind:
            return self._with_kind(t, HOW_FULLY_QUALIFIED)
        head, rest = t.split(".", 1)
        first = self._resolve_simple(file_id, head, context)
        if first.internal:
            nested = f"{first.fq}.{rest}"
            if nested in self.fq_kind:
                return self._with_kind(nested, first.how)
            return _UNRESOLVED
        if first.how == HOW_AMBIGUOUS:
            return _AMBIGUOUS
        if first.external:
            return TypeResolution(f"{first.fq}.{rest}", HOW_EXTERNAL_IMPORT)
        pkg_part = t.rpartition(".")[0]
        if pkg_part in self.internal_packages or head in self.file_decls.get(file_id, {}):
            return _UNRESOLVED  # names an internal package/type we cannot see
        if head[:1].islower():
            return TypeResolution(t, HOW_EXTERNAL_QUALIFIED)
        return _UNRESOLVED

    def _resolve_simple(self, file_id: str, name: str, context: Optional[str] = None) -> TypeResolution:
        lexical = self._lexical(name, context)
        if lexical is not None:
            return lexical

        imports = self.file_explicit_imports.get(file_id, {}).get(name)
        if imports:
            fqs = sorted(set(imports))
            if len(fqs) > 1:
                return _AMBIGUOUS
            path = fqs[0]
            if path in self.fq_kind:
                return self._with_kind(path, HOW_EXPLICIT_IMPORT)
            pkg_part = path.rpartition(".")[0]
            if pkg_part in self.internal_packages or pkg_part in self.fq_kind:
                return _UNRESOLVED  # internal package, unknown declaration
            return TypeResolution(path, HOW_EXTERNAL_IMPORT)

        pkg = self.file_pkg.get(file_id, "")
        same_pkg = self.pkg_top.get((pkg, name))
        if same_pkg:
            if len(same_pkg) == 1:
                return self._with_kind(next(iter(same_pkg)), HOW_SAME_PACKAGE)
            return _AMBIGUOUS

        wild: Set[str] = set()
        for w in self.file_wildcards.get(file_id, ()):
            if w in self.internal_packages:
                wild |= self.pkg_top.get((w, name), set())
            nested = f"{w}.{name}"
            if nested in self.fq_kind:
                wild.add(nested)
        if len(wild) == 1:
            return self._with_kind(next(iter(wild)), HOW_WILDCARD_IMPORT)
        if len(wild) > 1:
            return _AMBIGUOUS

        if name in KOTLIN_CORE_TYPES:
            return TypeResolution(f"kotlin.{name}", HOW_BUILTIN)
        return _UNRESOLVED

    def builtin(self, simple: str) -> TypeResolution:
        if simple in KOTLIN_CORE_TYPES:
            return TypeResolution(f"kotlin.{simple}", HOW_BUILTIN)
        return _UNRESOLVED

    def internal(self, fq: Optional[str]) -> TypeResolution:
        if fq and fq in self.fq_kind:
            return self._with_kind(fq, HOW_FULLY_QUALIFIED)
        return _UNRESOLVED

    # -- hierarchy ---------------------------------------------------------

    def supertypes_of(self, fq: str) -> Tuple[TypeResolution, ...]:
        cached = self._super_cache.get(fq)
        if cached is not None:
            return cached
        out = tuple(
            self.resolve_supertype(file_id, raw, fq) for raw, file_id in self.fq_supertypes_raw.get(fq, ())
        )
        self._super_cache[fq] = out
        return out

    def closure(self, fq: str) -> Tuple[FrozenSet[str], bool]:
        """(all supertype fqs incl. `fq` itself and kotlin.Any, complete):
        `complete` is True only when every transitive parent resolved to an
        internal declaration or a core builtin -- i.e. no external or
        unresolved parent could contribute further supertypes/members --
        and the hierarchy is acyclic. Computed recursively over the direct
        parents with a re-entrancy guard: a closure requested while it is
        being computed (an inheritance cycle -- malformed source) is
        reported incomplete, so every cycle member and every type
        inheriting through one is incomplete (PASS-30). Memoized."""
        cached = self._closure_cache.get(fq)
        if cached is not None:
            return cached
        if fq in self._closure_active:
            return frozenset({fq, "kotlin.Any"}), False
        self._closure_active.add(fq)
        try:
            seen: Set[str] = {fq, "kotlin.Any"}
            complete = True
            for res in self.supertypes_of(fq):
                if res.internal:
                    if res.kind == TYPEALIAS_KIND:
                        complete = False
                        continue
                    sub, sub_complete = self.closure(str(res.fq))
                    seen |= sub
                    complete = complete and sub_complete
                elif res.builtin and res.fq in ("kotlin.Any",):
                    continue
                else:
                    complete = False
                    if res.fq:
                        seen.add(res.fq)
        finally:
            self._closure_active.discard(fq)
        result = (frozenset(seen), complete)
        self._closure_cache[fq] = result
        return result

    def builtin_closure(self, fq: str) -> Optional[FrozenSet[str]]:
        return _BUILTIN_CLOSURES.get(fq)
