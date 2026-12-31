# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ts/extract_imports.py
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from .model import RawImport

# Integration: keep crosstalk extraction in its own module, but make it easy
# for callers to pull both results from one place.
try:
    from .extract_crosstalk import extract_crosstalk_candidates_ts_v1  # type: ignore
except Exception:  # pragma: no cover
    extract_crosstalk_candidates_ts_v1 = None  # type: ignore


def _node_text(source: bytes, node) -> str:
    return source[node.start_byte():node.end_byte()].decode("utf-8", errors="replace")


def _string_literal_value(source: bytes, node) -> Optional[str]:
    """
    Extract a plain quoted string literal value.

    Accepted:
      "foo"
      'foo'

    Rejected:
      template strings
      identifiers
      arbitrary expression text
    """
    txt = _node_text(source, node).strip()
    if len(txt) >= 2 and ((txt[0] == txt[-1] == '"') or (txt[0] == txt[-1] == "'")):
        return txt[1:-1]
    return None


def _loc(node) -> Optional[Tuple[int, int]]:
    try:
        pos = node.start_position()
        return (pos[0], pos[1])
    except Exception:
        return None


def _children(node) -> List:
    """
    Return all children of a node.

    tree-sitter-language-pack >= 1.x removed the .children property.
    Children must be accessed via .child(i) and .child_count().
    """
    count = node.child_count()
    return [node.child(i) for i in range(count)]


def _first_string_descendant(node):
    """
    Find the first plain string descendant.

    This is intentionally used only for call-expression arguments, where the
    search is scoped to require(...) / import(...) arguments.

    Do not use this as a fallback for import/export declarations; those should
    rely on the grammar's source field to avoid capturing arbitrary string
    literals from large statement nodes.
    """
    stack = _children(node)
    while stack:
        cur = stack.pop()
        if cur.kind() == "string":
            return cur
        stack.extend(_children(cur))
    return None


def _module_spec_from_source_field(source: bytes, n) -> Optional[str]:
    """
    Extract module specifier from the canonical tree-sitter 'source' field.

    This is intentionally strict. If the grammar does not expose a source field,
    return None rather than scanning arbitrary string descendants.
    """
    src = n.child_by_field_name("source")
    if src is None:
        return None

    if src.kind() == "string":
        return _string_literal_value(source, src)

    # Some grammar variants may wrap the source string. Search only inside the
    # source field, not the whole import/export statement.
    s2 = _first_string_descendant(src)
    if s2 is not None:
        return _string_literal_value(source, s2)

    return None


def _call_arg_string_spec(source: bytes, args) -> Optional[str]:
    """
    Extract the first plain string argument from require("x") or import("x").

    This stays scoped to the argument node, so it does not produce the broad
    overcapture that happened when scanning entire import/export statements.
    """
    s = _first_string_descendant(args)
    if s is None:
        return None
    return _string_literal_value(source, s)



_IMPORT_IDENT_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")


def _dedupe_names(names: List[str]) -> List[str]:
    out: List[str] = []
    seen = set()
    for raw in names:
        name = str(raw or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def _esm_local_bindings_from_text(statement_text: str) -> List[str]:
    """Return local bindings introduced by one static ESM import statement."""
    text = str(statement_text or "")

    # Remove comments only for binding extraction. The dependency specifier is
    # obtained independently from the AST source field.
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\r\n]*", " ", text)

    m = re.match(r"^\s*import\b(.*)$", text, flags=re.S)
    if not m:
        return []

    rest = m.group(1).strip()

    # Side-effect import or dynamic import expression.
    if not rest or rest.startswith(("'", '"', "(")):
        return []

    # Find the static `from "..."` boundary. The module specifier itself
    # remains AST-derived; this helper only interprets the import clause.
    fm = re.search(r"\bfrom\s*['\"]", rest)
    if not fm:
        return []

    clause = rest[: fm.start()].strip().rstrip(",").strip()
    if clause.startswith("type "):
        clause = clause[len("type ") :].lstrip()

    names: List[str] = []

    # Default binding, optionally followed by a named or namespace clause.
    if clause and not clause.startswith(("{", "*")):
        first, sep, remainder = clause.partition(",")
        first = first.strip()
        if _IMPORT_IDENT_RE.fullmatch(first):
            names.append(first)
        clause = remainder.strip() if sep else ""

    # Namespace import: * as localName
    ns = re.search(r"\*\s+as\s+([A-Za-z_$][A-Za-z0-9_$]*)", clause)
    if ns:
        names.append(ns.group(1))

    # Named imports. For aliases, consumption occurs through the local name.
    left = clause.find("{")
    right = clause.rfind("}")
    if left >= 0 and right > left:
        body = clause[left + 1 : right]
        for raw_part in body.split(","):
            part = raw_part.strip()
            if not part:
                continue
            if part.startswith("type "):
                part = part[len("type ") :].lstrip()

            alias = re.search(
                r"\bas\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*$",
                part,
            )
            if alias:
                names.append(alias.group(1))
                continue

            direct = re.match(r"([A-Za-z_$][A-Za-z0-9_$]*)", part)
            if direct:
                names.append(direct.group(1))

    return _dedupe_names(names)


def _esm_local_bindings(source: bytes, node) -> List[str]:
    return _esm_local_bindings_from_text(_node_text(source, node))


def _esm_structured_bindings_from_text(statement_text: str) -> List[dict]:
    """
    Structured counterpart to _esm_local_bindings_from_text (PVIZ-005 PASS-9
    / PVIZ-039). Returns one entry per local binding introduced by a single
    static ESM import statement:

        {"local": str, "imported": Optional[str], "kind": "default"|"namespace"|"named"}

    `imported` carries the original (pre-alias) exported name for "named"
    bindings only; it is None for "default" and "namespace" bindings, since
    those do not name a remote export by this mechanism.
    """
    text = str(statement_text or "")
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\r\n]*", " ", text)

    m = re.match(r"^\s*import\b(.*)$", text, flags=re.S)
    if not m:
        return []

    rest = m.group(1).strip()
    if not rest or rest.startswith(("'", '"', "(")):
        return []

    fm = re.search(r"\bfrom\s*['\"]", rest)
    if not fm:
        return []

    clause = rest[: fm.start()].strip().rstrip(",").strip()
    if clause.startswith("type "):
        clause = clause[len("type ") :].lstrip()

    out: List[dict] = []

    if clause and not clause.startswith(("{", "*")):
        first, sep, remainder = clause.partition(",")
        first = first.strip()
        if _IMPORT_IDENT_RE.fullmatch(first):
            out.append({"local": first, "imported": None, "kind": "default"})
        clause = remainder.strip() if sep else ""

    ns = re.search(r"\*\s+as\s+([A-Za-z_$][A-Za-z0-9_$]*)", clause)
    if ns:
        out.append({"local": ns.group(1), "imported": None, "kind": "namespace"})

    left = clause.find("{")
    right = clause.rfind("}")
    if left >= 0 and right > left:
        body = clause[left + 1 : right]
        for raw_part in body.split(","):
            part = raw_part.strip()
            if not part:
                continue
            if part.startswith("type "):
                part = part[len("type ") :].lstrip()

            alias = re.search(r"\bas\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*$", part)
            if alias:
                original = re.match(r"([A-Za-z_$][A-Za-z0-9_$]*)", part)
                if original:
                    out.append(
                        {"local": alias.group(1), "imported": original.group(1), "kind": "named"}
                    )
                continue

            direct = re.match(r"([A-Za-z_$][A-Za-z0-9_$]*)", part)
            if direct:
                out.append({"local": direct.group(1), "imported": direct.group(1), "kind": "named"})

    return out


_TYPE_ONLY_IMPORT_RE = re.compile(
    r"^\s*import\s+type\s+(?:\{|\*|[A-Za-z_$][A-Za-z0-9_$]*\s*(?:,|\bfrom\b))", re.S)
_TYPE_ONLY_EXPORT_RE = re.compile(r"^\s*export\s+type\s*(?:\{|\*)", re.S)
_INLINE_TYPE_SPECIFIER_RE = re.compile(r"^type\s+(?!as\s+[A-Za-z_$][A-Za-z0-9_$]*\s*$)\S", re.S)


def _statement_is_type_only(statement_text: str, keyword: str) -> bool:
    """True for an import / re-export statement the TypeScript compiler erases:

        import type { A } from "./a"        import type D from "./d"        import type * as N from "./n"
        export type { A } from "./a"        export type * from "./a"
        import { type A, type B } from "./a"   (every specifier is `type X`, no default / namespace binding)

    `import type from "./x"` imports a default binding named `type`, and `import { type as T }` imports
    the export named `type`: neither is type-only. A side-effect import (`import "./x"`) has no binding
    and always runs."""
    text = re.sub(r"/\*.*?\*/", " ", str(statement_text or ""), flags=re.S)
    text = re.sub(r"//[^\r\n]*", " ", text)
    if (_TYPE_ONLY_IMPORT_RE if keyword == "import" else _TYPE_ONLY_EXPORT_RE).match(text):
        return True
    m = re.match(r"^\s*%s\s*\{(.*?)\}\s*from\b" % keyword, text, flags=re.S)
    if not m:
        return False
    parts = [p.strip() for p in m.group(1).split(",") if p.strip()]
    return bool(parts) and all(_INLINE_TYPE_SPECIFIER_RE.match(p) for p in parts)


def _esm_structured_bindings(source: bytes, node) -> List[dict]:
    ast_bindings = _esm_import_bindings_ast(source, node)
    if ast_bindings is not None:
        return ast_bindings
    return _esm_structured_bindings_from_text(_node_text(source, node))


# ---------------------------------------------------------------------------
# PVIZ-117 (PASS-64): parser-backed import / re-export / default-export
# evidence. Every name below is read from the grammar's own import_clause /
# export_clause / namespace_export / `default` nodes -- never from a file
# name or naming convention.
# ---------------------------------------------------------------------------

_DECL_EXPORT_KINDS = (
    "function_declaration", "generator_function_declaration",
    "class_declaration", "abstract_class_declaration",
    "interface_declaration", "type_alias_declaration", "enum_declaration",
)


def _module_export_name(source: bytes, node) -> Optional[str]:
    """Name of an import/export specifier part: an identifier, the
    `default` keyword (its own node kind in the JS grammar, an identifier
    in TS) or an ES2022 string name (`export { x as "a-b" }`)."""
    if node is None:
        return None
    if node.kind() == "string":
        return _string_literal_value(source, node)
    txt = _node_text(source, node).strip()
    return txt if _IMPORT_IDENT_RE.fullmatch(txt) else None


def _esm_import_bindings_ast(source: bytes, node) -> Optional[List[dict]]:
    """Import-clause bindings from the AST, same shape as
    `_esm_structured_bindings_from_text`. `import { default as X }` is a
    default binding. Returns None when the statement has no import_clause
    node (side-effect import, or a parse the grammar could not structure),
    so the caller keeps the text fallback for those."""
    clause = next((c for c in _children(node) if c.kind() == "import_clause"), None)
    if clause is None:
        return None
    out: List[dict] = []
    for ch in _children(clause):
        k = ch.kind()
        if k == "identifier":
            local = _module_export_name(source, ch)
            if local:
                out.append({"local": local, "imported": None, "kind": "default"})
        elif k == "namespace_import":
            idents = [c for c in _children(ch) if c.kind() == "identifier"]
            local = _module_export_name(source, idents[-1]) if idents else None
            if local:
                out.append({"local": local, "imported": None, "kind": "namespace"})
        elif k == "named_imports":
            for spec in _children(ch):
                if spec.kind() != "import_specifier":
                    continue
                imported = _module_export_name(source, spec.child_by_field_name("name"))
                local = _module_export_name(source, spec.child_by_field_name("alias")) or imported
                if not imported or not local:
                    continue
                if imported == "default":
                    out.append({"local": local, "imported": None, "kind": "default"})
                else:
                    out.append({"local": local, "imported": imported, "kind": "named"})
    return out


def _reexport_bindings_ast(source: bytes, node) -> List[dict]:
    """Bindings of one `export ... from "m"` statement:
      {"exported": E, "imported": I, "kind": "named"}   export { I as E } from
      {"exported": E, "imported": None, "kind": "namespace"}  export * as E from
      {"exported": None, "imported": None, "kind": "star"}    export * from
    `I` may be "default" (`export { default as E } from`)."""
    out: List[dict] = []
    for ch in _children(node):
        k = ch.kind()
        if k == "export_clause":
            for spec in _children(ch):
                if spec.kind() != "export_specifier":
                    continue
                imported = _module_export_name(source, spec.child_by_field_name("name"))
                exported = _module_export_name(source, spec.child_by_field_name("alias")) or imported
                if imported and exported:
                    out.append({"exported": exported, "imported": imported, "kind": "named"})
        elif k == "namespace_export":
            idents = [c for c in _children(ch) if c.kind() in ("identifier", "string")]
            exported = _module_export_name(source, idents[-1]) if idents else None
            if exported:
                out.append({"exported": exported, "imported": None, "kind": "namespace"})
        elif k == "*":
            out.append({"exported": None, "imported": None, "kind": "star"})
    return out


def extract_export_evidence(*, tree, source: bytes) -> dict:
    """PVIZ-117 (PASS-64): a module's own (non-`from`) export evidence.

      {"default": {"kind": "class"|"function", "name": N}  -- export default class/function N
                | {"kind": "interface", "name": N}        -- export default interface N (PVIZ-241)
                | {"kind": "local", "name": N}            -- export default N; / export { N as default }
                | {"kind": "other"}                       -- anonymous / arbitrary expression
       "local_exports": {exported_name: local_name, ...}   -- export { a as b } (no source)
       "declared_exports": [name, ...]}                    -- export function/class/const ... N

    Keys are omitted when empty. Re-exports (`export ... from`) are
    RawImport(kind="reexport") bindings instead."""
    default: Optional[dict] = None
    local_exports: dict = {}
    declared: List[str] = []

    for stmt in _children(tree.root_node()):
        if stmt.kind() != "export_statement" or stmt.child_by_field_name("source") is not None:
            continue
        is_default = any(c.kind() == "default" for c in _children(stmt))
        decl = stmt.child_by_field_name("declaration")
        if decl is not None:
            dk = decl.kind()
            names: List[str] = []
            if dk in _DECL_EXPORT_KINDS:
                nm = _module_export_name(source, decl.child_by_field_name("name"))
                if nm:
                    names.append(nm)
            elif dk in ("lexical_declaration", "variable_declaration"):
                for d in _children(decl):
                    if d.kind() == "variable_declarator":
                        name_node = d.child_by_field_name("name")
                        if name_node is not None and name_node.kind() == "identifier":
                            nm = _module_export_name(source, name_node)
                            if nm:
                                names.append(nm)
            if is_default:
                if default is None:
                    if names and dk in ("class_declaration", "abstract_class_declaration"):
                        default = {"kind": "class", "name": names[0]}
                    elif names and dk in ("function_declaration", "generator_function_declaration"):
                        default = {"kind": "function", "name": names[0]}
                    elif names and dk == "interface_declaration":
                        # PVIZ-241 (PASS-92): type namespace only.
                        default = {"kind": "interface", "name": names[0]}
                    else:
                        default = {"kind": "other"}
            else:
                declared.extend(names)
            continue
        if is_default:
            value = stmt.child_by_field_name("value")
            if default is None:
                nm = _module_export_name(source, value) if value is not None and value.kind() == "identifier" else None
                default = {"kind": "local", "name": nm} if nm else {"kind": "other"}
            continue
        for ch in _children(stmt):
            if ch.kind() != "export_clause":
                continue
            for spec in _children(ch):
                if spec.kind() != "export_specifier":
                    continue
                local = _module_export_name(source, spec.child_by_field_name("name"))
                exported = _module_export_name(source, spec.child_by_field_name("alias")) or local
                if not local or not exported:
                    continue
                if exported == "default":
                    if default is None:
                        default = {"kind": "local", "name": local}
                else:
                    local_exports.setdefault(exported, local)

    out: dict = {}
    if default is not None:
        out["default"] = default
    if local_exports:
        out["local_exports"] = local_exports
    if declared:
        out["declared_exports"] = sorted(set(declared))
    cjs = _cjs_export_evidence(tree, source)   # CR01-H
    if cjs is not None:
        out["cjs"] = cjs
    return out

# ---------------------------------------------------------------------------
# CR01-H: CommonJS bindings and export evidence.
#
# Bindings (module scope only, `const` only -- a `let`/`var` binding can be
# reassigned, a nested one is not a module binding):
#   const X = require("s")            {"local": X, "imported": None, "kind": "cjs_module"}
#   const { a, b: c } = require("s")  {"local": a, "imported": a, "kind": "cjs_named"}, (c <- b)
#   const X = require("s").p          {"local": X, "imported": p, "kind": "cjs_named"}
# Anything else (defaults / rest / nested patterns, computed members) binds
# nothing. The call graph decides from the TARGET's evidence what a binding
# denotes (ts_js_call_graph._normalize_cjs_bindings).
#
# Export evidence ("cjs" key of extract_export_evidence, separate from the ESM
# keys other consumers read), module-scope expression statements only:
#   module.exports = N                 default -> local N
#   module.exports = { a, b: n }       named a -> a, b -> n (identifier values)
#   module.exports.a = n / exports.a = n
#                                      named a -> n
#   module.exports = require("s")      the module re-exports s (followed by
#                                      the call graph, bounded)
# A named member whose value is not an identifier (inline function, method)
# exists but names no declaration: it is recorded as unresolvable. Any other
# write to module.exports / exports (another expression, a spread, a computed
# key, a second `module.exports =`, a write that is not a module-scope
# statement) makes the evidence OPAQUE: no binding into the module resolves.
# ---------------------------------------------------------------------------

def _cjs_require_bindings(source: bytes, call) -> Optional[List[dict]]:
    node = call
    member: Optional[str] = None
    parent = node.parent()
    if parent is not None and parent.kind() == "member_expression" and _same(parent.child_by_field_name("object"), node):
        prop = parent.child_by_field_name("property")
        if prop is None or prop.kind() != "property_identifier":
            return None
        member = _node_text(source, prop)
        node, parent = parent, parent.parent()
    if parent is None or parent.kind() != "variable_declarator" or not _same(parent.child_by_field_name("value"), node):
        return None
    decl = parent.parent()
    if decl is None or decl.kind() not in ("lexical_declaration", "variable_declaration"):
        return None
    top = decl.parent()
    if top is None or top.kind() != "program":
        return None
    name = parent.child_by_field_name("name")
    if name is None:
        return None
    if not _node_text(source, decl).lstrip().startswith("const"):
        # Fork patch 0128: `var x = require(..)` / `let x = require(..)` is the same binding as the `const`
        # form when nothing rebinds the name: one declarator of it in the file and no assignment to it.
        # (CommonJS code written before `const` is all `var`: every express test file, most of its lib.)
        bound = [_node_text(source, name)] if name.kind() == "identifier" else [
            _node_text(source, ch if ch.kind() == "shorthand_property_identifier_pattern" else ch.child_by_field_name("value"))
            for ch in _children(name)
            if ch.kind() == "shorthand_property_identifier_pattern"
            or (ch.kind() == "pair_pattern" and ch.child_by_field_name("value") is not None)
        ]
        if not bound or not _bound_once(top, source, set(bound)):
            return None
    if name.kind() == "identifier":
        local = _node_text(source, name)
        if member is not None:
            return [{"local": local, "imported": member, "kind": "cjs_named"}]
        return [{"local": local, "imported": None, "kind": "cjs_module"}]
    if name.kind() != "object_pattern" or member is not None:
        return None
    out: List[dict] = []
    for ch in _children(name):
        k = ch.kind()
        if k == "shorthand_property_identifier_pattern":
            nm = _node_text(source, ch)
            out.append({"local": nm, "imported": nm, "kind": "cjs_named"})
        elif k == "pair_pattern":
            key, val = ch.child_by_field_name("key"), ch.child_by_field_name("value")
            if key is not None and val is not None and key.kind() == "property_identifier" and val.kind() == "identifier":
                out.append({"local": _node_text(source, val), "imported": _node_text(source, key), "kind": "cjs_named"})
    return out or None


def _bound_once(root, source: bytes, names: set) -> bool:
    """Fork patch 0128: every name of `names` has exactly one declarator in the file (any scope) and is
    never the target of an assignment or an update expression. Iterative walk; a destructuring or
    member target is not a rebinding of the plain name."""
    declared = {n: 0 for n in names}
    stack = [root]
    while stack:
        node = stack.pop()
        k = node.kind()
        if k == "variable_declarator":
            nm = node.child_by_field_name("name")
            if nm is not None and nm.kind() == "identifier":
                t = _node_text(source, nm)
                if t in declared:
                    declared[t] += 1
            elif nm is not None:
                for ch in _children(nm):
                    target = ch if ch.kind() == "shorthand_property_identifier_pattern" else (
                        ch.child_by_field_name("value") if ch.kind() == "pair_pattern" else None)
                    if target is not None and _node_text(source, target) in declared:
                        declared[_node_text(source, target)] += 1
        elif k in ("assignment_expression", "augmented_assignment_expression"):
            left = node.child_by_field_name("left")
            if left is not None and left.kind() == "identifier" and _node_text(source, left) in declared:
                return False
        elif k == "update_expression":
            arg = node.child_by_field_name("argument")
            if arg is not None and arg.kind() == "identifier" and _node_text(source, arg) in declared:
                return False
        elif k in ("function_declaration", "class_declaration"):
            nm = node.child_by_field_name("name")
            if nm is not None and _node_text(source, nm) in declared:
                return False
        stack.extend(_children(node))
    return all(c == 1 for c in declared.values())


def _same(a, b) -> bool:
    return a is not None and b is not None and a.start_byte() == b.start_byte() and a.end_byte() == b.end_byte()


def _cjs_target(source: bytes, left) -> Optional[Tuple[str, Optional[str]]]:
    """("module", None) for `module.exports`, ("member", name) for
    `module.exports.name` / `exports.name`, None otherwise."""
    if left is None or left.kind() != "member_expression":
        return None
    obj, prop = left.child_by_field_name("object"), left.child_by_field_name("property")
    if obj is None or prop is None or prop.kind() != "property_identifier":
        return None
    pname = _node_text(source, prop)
    otext = _node_text(source, obj)
    if otext == "module" and pname == "exports":
        return "module", None
    if otext in ("exports", "module.exports"):
        return "member", pname
    return None


# template strings stay: their `${..}` substitutions are code (a write there must still be counted)
_NON_CODE_KINDS = ("comment", "string", "regex")


def _code_text(tree, source: bytes) -> bytes:
    """`source` with every comment, string and regex literal blanked (same length, newlines kept)."""
    buf = bytearray(source)
    stack = [tree.root_node()]
    while stack:
        node = stack.pop()
        if node.kind() in _NON_CODE_KINDS:
            for i in range(node.start_byte(), node.end_byte()):
                if buf[i] not in (10, 13):
                    buf[i] = 32
            continue
        stack.extend(_children(node))
    return bytes(buf)


def _export_member_reads(tree, source: bytes) -> int:
    """How many `exports.x` / `module.exports.x` member expressions are READS: the member chain they head (`exports.x`,
    `exports.x.y`, ..) is not the left side of an assignment / augmented assignment and not an update operand. Each is one
    textual `exports.` occurrence the write count must not take for a write."""
    reads = 0
    stack = [tree.root_node()]
    while stack:
        node = stack.pop()
        if node.kind() == "member_expression":
            obj = node.child_by_field_name("object")
            otext = _node_text(source, obj).replace(" ", "") if obj is not None else ""
            if otext in ("exports", "module.exports") and _node_text(source, node).replace(" ", "") != "module.exports":
                top = node
                while top.parent() is not None and top.parent().kind() == "member_expression" \
                        and _same(top.parent().child_by_field_name("object"), top):
                    top = top.parent()
                par = top.parent()
                written = par is not None and (
                    (par.kind() in ("assignment_expression", "augmented_assignment_expression")
                     and _same(par.child_by_field_name("left"), top))
                    or par.kind() == "update_expression")
                if not written:
                    reads += 1
        stack.extend(_children(node))
    return reads


def _cjs_export_evidence(tree, source: bytes) -> Optional[dict]:
    if b"exports" not in source:
        return None
    default: Optional[dict] = None
    named: dict = {}
    unresolvable: List[str] = []
    reexport: Optional[str] = None
    opaque = False
    module_writes = 0
    handled = 0
    for stmt in _children(tree.root_node()):
        if stmt.kind() != "expression_statement":
            continue
        expr = stmt.child(0) if stmt.child_count() else None
        if expr is None or expr.kind() != "assignment_expression":
            continue
        left = expr.child_by_field_name("left")
        right = expr.child_by_field_name("right")
        if right is not None and right.kind() == "assignment_expression" and left is not None:
            # Fork patch 0128: `exports = module.exports = X` (and `module.exports = exports = X`), the usual
            # way to keep the `exports` alias pointing at a replaced export object (express, debug, ...). It
            # is one write of module.exports with value X; the statement used to be unrecognised, which made
            # the whole module's exports opaque and every `require` binding of it unknown.
            inner_left = right.child_by_field_name("left")
            pair = {_node_text(source, left).strip(),
                    _node_text(source, inner_left).strip() if inner_left is not None else ""}
            if pair == {"exports", "module.exports"}:
                left = inner_left if _node_text(source, left).strip() == "exports" else left
                right = right.child_by_field_name("right")
        tgt = _cjs_target(source, left)
        if tgt is None:
            continue
        handled += 1
        rk = right.kind() if right is not None else ""
        if tgt[0] == "module":
            module_writes += 1
            if rk == "identifier":
                default = {"kind": "local", "name": _node_text(source, right)}
            elif rk == "call_expression" and _node_text(source, right.child_by_field_name("function")).strip() == "require":
                spec = _call_arg_string_spec(source, right.child_by_field_name("arguments"))
                if spec:
                    reexport = spec              # module.exports = require("s"): the module IS s's exports
                else:
                    opaque = True
            elif rk == "object":
                for ch in _children(right):
                    k = ch.kind()
                    if k == "shorthand_property_identifier":
                        nm = _node_text(source, ch)
                        named[nm] = nm
                    elif k == "pair":
                        key, val = ch.child_by_field_name("key"), ch.child_by_field_name("value")
                        if key is None or key.kind() not in ("property_identifier", "string"):
                            opaque = True
                            continue
                        kn = _node_text(source, key).strip("'\"")
                        if val is not None and val.kind() == "identifier":
                            named[kn] = _node_text(source, val)
                        else:
                            unresolvable.append(kn)
                    elif k == "method_definition":
                        nm_node = ch.child_by_field_name("name")
                        if nm_node is not None:
                            unresolvable.append(_node_text(source, nm_node))
                    elif k in ("{", "}", ",", "comment"):
                        continue
                    else:
                        opaque = True            # spread / computed / unknown member
            else:
                opaque = True
        else:
            if rk == "identifier":
                named[str(tgt[1])] = _node_text(source, right)
            elif rk in ("function_expression", "function") and right.child_by_field_name("name") is None:
                # accuracy overhaul (TS, 2026-12-11): `exports.f = function (..) {..}` -- extract_calls declares the anonymous
                # function under the member path it is assigned to (`exports.f` / `module.exports.f`)
                named[str(tgt[1])] = _node_text(source, left).replace(" ", "")
            else:
                unresolvable.append(str(tgt[1]))
    # every textual write must be one of the statements handled above -- counted in code only: a doc comment ("Module exports.",
    # express's file headers) or a string mentioning `exports.` is no write (2026-12-11: it made such modules opaque)
    code = _code_text(tree, source)
    writes = code.count(b"module.exports") + code.count(b"exports.") - code.count(b"module.exports.")
    # ... and a READ of an export (`types.map(exports.normalizeType)`, `fn = exports.wetag`: express's lib/utils.js) is no
    # write either: a member `exports.x` / `module.exports.x` whose member chain does not end as an assignment target
    writes -= _export_member_reads(tree, source)
    if module_writes > 1 or writes > handled or (reexport is not None and (named or unresolvable)):
        opaque = True
    if not handled:
        return None        # no recognised module-scope write: bindings into this module stay unknown
    out: dict = {"opaque": opaque}
    if not opaque:
        if default is not None:
            out["default"] = default
        if named:
            out["named"] = named
        if unresolvable:
            out["unresolvable"] = sorted(set(unresolvable) - set(named))
        if reexport is not None:
            out["reexport"] = reexport
    return out


def extract_imports(*, tree, source: bytes) -> List[RawImport]:
    """
    Import extraction ONLY.

    Captures:
      - ESM imports: import ... from "x"; import "x"
      - Re-exports: export ... from "x"; export * from "x"
      - CommonJS: require("x")
      - Dynamic import: import("x")

    Does NOT capture:
      - arbitrary string literals
      - fetch URLs
      - DOM event names
      - CSS classes
      - error messages
      - crosstalk evidence strings
    """
    out: List[RawImport] = []
    root = tree.root_node()

    def visit(n):
        # ESM import declarations.
        #
        # Strictly use the grammar source field. Do not fallback to arbitrary
        # descendant strings, because some statement nodes can contain unrelated
        # string literals.
        if n.kind() in ("import_statement", "import_declaration"):
            spec = _module_spec_from_source_field(source, n)
            if spec:
                out.append(
                    RawImport(
                        spec=spec,
                        kind="import",
                        symbols=_esm_local_bindings(source, n),
                        loc=_loc(n),
                        bindings=_esm_structured_bindings(source, n) or None,
                        type_only=_statement_is_type_only(_node_text(source, n), "import"),
                    )
                )

        # Re-export declarations.
        #
        # Only export statements with an explicit source field are imports.
        # Plain `export const x = "..."` must not become a reexport import.
        elif n.kind() in ("export_statement", "export_clause", "export_declaration"):
            spec = _module_spec_from_source_field(source, n)
            if spec:
                out.append(RawImport(
                    spec=spec, kind="reexport", symbols=[], loc=_loc(n),
                    bindings=_reexport_bindings_ast(source, n) or None,
                    type_only=_statement_is_type_only(_node_text(source, n), "export"),
                ))

        # CommonJS: require("x") or dynamic import("x").
        #
        # Here descendant-string scanning is allowed, but only inside the
        # arguments node.
        elif n.kind() == "call_expression":
            callee = n.child_by_field_name("function")
            args = n.child_by_field_name("arguments")

            if callee is not None and args is not None:
                callee_txt = _node_text(source, callee).strip()

                if callee_txt in ("require", "import"):
                    spec = _call_arg_string_spec(source, args)
                    if spec:
                        kind = "require" if callee_txt == "require" else "dynamic_import"
                        out.append(RawImport(
                            spec=spec, kind=kind, symbols=[], loc=_loc(n),
                            bindings=(_cjs_require_bindings(source, n) if kind == "require" else None),  # CR01-H
                        ))

    # Fork patch 0021 (B-TS4): pre-order traversal with an explicit stack instead of recursion. A recursive walk
    # raised RecursionError on deeply nested syntax (long operator chains, deeply nested literals), and the
    # caller then marked the whole file parse_error. Children are pushed in reverse, so nodes are visited (and
    # imports appended) in the same order as before.
    stack = [root]
    while stack:
        n = stack.pop()
        visit(n)
        stack.extend(reversed(_children(n)))
    return out


def extract_imports_and_crosstalk(*, tree, source: bytes):
    """
    Convenience integration helper:
      - Always returns imports from extract_imports()
      - Returns crosstalk candidates if extract_crosstalk_candidates_ts_v1 is available
        otherwise returns an empty list.

    Return:
      (imports: List[RawImport], candidates: List[CandidateV1])
    """
    imports = extract_imports(tree=tree, source=source)

    if extract_crosstalk_candidates_ts_v1 is None:
        return imports, []

    try:
        candidates = extract_crosstalk_candidates_ts_v1(tree=tree, source=source)
    except Exception:
        # Never allow crosstalk extraction to break import extraction.
        candidates = []

    return imports, candidates