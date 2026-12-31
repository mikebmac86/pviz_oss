# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ts/extract_components.py
"""
TS/JS component and file-convention facts (campaign PVIZ-FRAMEWORK-20261020,
pass F04: FW-19 / FW-21).

Facts for the framework adapters only -- never `calls` records, so the TS/JS
call graph is unchanged by them. The JSX / tagged-template / default-export
records are emitted by extract_calls' walker (it owns the caller context, so
the enclosing caller of an element is named exactly like a call's caller);
the decorator templates come from a separate bounded walk.

  jsx element   {tag, kind ident|member|namespace, name, [object, member],
                 pos (byte offset of the tag NAME), line, col, caller,
                 owner_class, is_static, path}
                 `name` is the binding the tag reads: the identifier for
                 `<UserCard/>`, the left-most object for `<UI.Badge/>`
                 (`member` = the property chain after it).
  template      tagged template literal `tag`...`` (Lit `html`):
                 {tag, text, pos (byte offset of the template's first
                 character after the backtick), line, col, caller,
                 owner_class, is_static, path}
  default export  module-scope `export default <value>`:
                 {kind ident|call|arrow|function|class|object|other, pos,
                  line, [name], [site (callee name token of a call value),
                  callee], [range], [anon (filled after the walk)],
                  [value (object facts, depth 3, for object values and a
                  call's first object argument)]}
  decorator templates  `@Component({template: `...`})`:
                 {class, decorator, text, pos, line} (full text, the
                 decorator-args facts of extract_decorators are capped)

Text is kept up to MAX_TEMPLATE_TEXT characters (truncated flag beyond).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

MAX_TEMPLATE_TEXT = 200_000


def _text(source: bytes, node: Any) -> str:
    return source[node.start_byte():node.end_byte()].decode("utf-8", errors="replace")


def _children(node: Any) -> List[Any]:
    return [node.child(i) for i in range(node.child_count())]


def _field(node: Any, name: str) -> Optional[Any]:
    try:
        return node.child_by_field_name(name)
    except Exception:
        return None


def _where(node: Any) -> Dict[str, int]:
    p = node.start_position()
    return {"pos": int(node.start_byte()), "line": int(p.row) + 1, "col": int(p.column)}


def jsx_record(source: bytes, node: Any, *, caller: Optional[str], owner_class: Optional[str],
               is_static: bool, path: Optional[str]) -> Optional[Dict[str, Any]]:
    """One record for a jsx_opening_element / jsx_self_closing_element
    (None for a fragment `<>`)."""
    name = _field(node, "name")
    if name is None:
        return None
    k = name.kind()
    rec: Dict[str, Any] = {"tag": _text(source, name)[:200], **_where(name), "caller": caller,
                           "owner_class": owner_class, "is_static": bool(is_static), "path": path}
    if k == "identifier":
        rec.update(kind="ident", name=rec["tag"])
    elif k in ("member_expression", "nested_identifier"):
        head = name
        while head is not None and head.kind() in ("member_expression", "nested_identifier"):
            head = _field(head, "object") or (head.child(0) if head.child_count() else None)
        if head is None or head.kind() != "identifier":
            rec.update(kind="other")
        else:
            rec.update(kind="member", name=_text(source, head), object=_text(source, head),
                       member=rec["tag"][len(_text(source, head)) + 1:])
            rec["pos"] = int(head.start_byte())
    elif k == "jsx_namespace_name":
        rec.update(kind="namespace")
    else:
        rec.update(kind="other")
    return rec


def template_record(source: bytes, node: Any, *, caller: Optional[str], owner_class: Optional[str],
                    is_static: bool, path: Optional[str]) -> Optional[Dict[str, Any]]:
    """A tagged template call `tag`...`` (call_expression whose arguments
    are a template_string); None for any other call."""
    fn = _field(node, "function")
    args = _field(node, "arguments")
    if fn is None or args is None or args.kind() != "template_string":
        return None
    if fn.kind() == "identifier":
        tag = _text(source, fn)
    elif fn.kind() == "member_expression":
        tag = _text(source, fn)[:200]
    else:
        return None
    raw = _text(source, args)
    body = raw[1:-1] if len(raw) >= 2 else ""
    inner = args.start_position()
    rec: Dict[str, Any] = {"tag": tag, "text": body[:MAX_TEMPLATE_TEXT], "pos": int(args.start_byte()) + 1,
                           "line": int(inner.row) + 1, "col": int(inner.column) + 1, "caller": caller,
                           "owner_class": owner_class, "is_static": bool(is_static), "path": path}
    if len(body) > MAX_TEMPLATE_TEXT:
        rec["truncated"] = True
    return rec


def default_export_record(source: bytes, stmt: Any) -> Optional[Dict[str, Any]]:
    """`export default <value>` / `export default function|class ...` at
    module scope (statement node), else None."""
    if stmt.kind() != "export_statement" or _field(stmt, "source") is not None:
        return None
    if not any(c.kind() == "default" for c in _children(stmt)):
        return None
    decl = _field(stmt, "declaration")
    value = decl if decl is not None else _field(stmt, "value")
    if value is None:
        return None
    return _exported_value_record(source, value)


def cjs_export_record(source: bytes, stmt: Any) -> Optional[Dict[str, Any]]:
    """`module.exports = <value>` at module scope (an expression statement), in the shape of
    default_export_record, else None. CommonJS's whole-module export: what a Strapi JavaScript project writes
    where a TypeScript one writes `export default`."""
    if stmt.kind() != "expression_statement" or stmt.named_child_count() < 1:
        return None
    expr = stmt.named_child(0)
    if expr.kind() != "assignment_expression":
        return None
    left, value = _field(expr, "left"), _field(expr, "right")
    if left is None or value is None or left.kind() != "member_expression":
        return None
    obj, prop = _field(left, "object"), _field(left, "property")
    if obj is None or prop is None or _text(source, obj).strip() != "module" or _text(source, prop).strip() != "exports":
        return None
    return _exported_value_record(source, value)


def _exported_value_record(source: bytes, value: Any) -> Dict[str, Any]:
    while value.kind() in ("parenthesized_expression", "as_expression", "satisfies_expression") \
            and value.named_child_count() >= 1:
        value = value.named_child(0)
    k = value.kind()
    rec: Dict[str, Any] = {**_where(value)}
    if k == "identifier":
        rec.update(kind="ident", name=_text(source, value))
    elif k in ("function_declaration", "generator_function_declaration", "function_expression", "function",
               "generator_function", "arrow_function"):
        nm = _field(value, "name")
        rec.update(kind="arrow" if k == "arrow_function" else "function",
                   range=[int(value.start_byte()), int(value.end_byte())])
        if nm is not None:
            rec["name"] = _text(source, nm)
    elif k in ("class_declaration", "class", "abstract_class_declaration"):
        nm = _field(value, "name")
        rec["kind"] = "class"
        if nm is not None:
            rec["name"] = _text(source, nm)
    elif k == "call_expression":
        from analyzer.ts.extract_call_sites import callee_name_node
        from analyzer.ts.extract_decorators import _deep

        rec["kind"] = "call"
        nn = callee_name_node(value)
        if nn is not None:
            rec["site"] = int(nn.start_byte())
            rec["callee"] = _text(source, nn)[:120]
        args = _field(value, "arguments")
        first = next((c for c in _children(args) if c.is_named() and c.kind() != "comment"), None) \
            if args is not None else None
        if first is not None and first.kind() == "object":
            rec["value"] = _deep(source, first, 0, 0)
    elif k == "object":
        from analyzer.ts.extract_decorators import _deep

        rec.update(kind="object", value=_deep(source, value, 0, 0))
    else:
        rec["kind"] = "other"
    return rec


def fill_default_anonymous(rec: Optional[Dict[str, Any]], anon_by_range: Dict[Any, str]) -> None:
    if rec and isinstance(rec.get("range"), list):
        anon = anon_by_range.get(tuple(rec["range"]))
        if anon:
            rec["anon"] = anon


def _string_text(source: bytes, node: Any) -> Optional[str]:
    k = node.kind()
    raw = _text(source, node)
    if k == "string" and len(raw) >= 2:
        return raw[1:-1]
    if k == "template_string" and len(raw) >= 2:
        return raw[1:-1]
    return None


def decorator_templates(tree: Any, source: bytes) -> List[Dict[str, Any]]:
    """`@<Decorator>({template: '...' | `...`})` on a named class (Angular
    `@Component` inline templates; the adapter decides the registrar)."""
    out: List[Dict[str, Any]] = []

    def class_of(dec: Any) -> Optional[str]:
        par = dec.parent()
        if par is None:
            return None
        if par.kind() == "export_statement":
            par = _field(par, "declaration")
        if par is None or par.kind() not in ("class_declaration", "abstract_class_declaration", "class"):
            return None
        nm = _field(par, "name")
        return _text(source, nm) if nm is not None else None

    def visit(node: Any) -> None:
        if node.kind() == "decorator":
            call = next((c for c in _children(node) if c.kind() == "call_expression"), None)
            fn = _field(call, "function") if call is not None else None
            args = _field(call, "arguments") if call is not None else None
            cls = class_of(node) if call is not None else None
            if fn is not None and args is not None and cls:
                deco = _text(source, fn)[:120]
                obj = next((c for c in _children(args) if c.kind() == "object"), None)
                for pair in _children(obj) if obj is not None else ():
                    if pair.kind() != "pair":
                        continue
                    key, val = _field(pair, "key"), _field(pair, "value")
                    if key is None or val is None or _text(source, key).strip("'\"") != "template":
                        continue
                    text = _string_text(source, val)
                    if text is None:
                        continue
                    p = val.start_position()
                    rec = {"class": cls, "decorator": deco, "text": text[:MAX_TEMPLATE_TEXT],
                           "pos": int(val.start_byte()) + 1, "line": int(p.row) + 1, "col": int(p.column) + 1}
                    if len(text) > MAX_TEMPLATE_TEXT:
                        rec["truncated"] = True
                    out.append(rec)
            return

    # Fork patch 0023 (Gate A): explicit stack, same pre-order (a decorator's subtree is not entered, as
    # before), instead of one recursion per tree level.
    stack = [tree.root_node()]
    while stack:
        node = stack.pop()
        visit(node)
        if node.kind() != "decorator":
            stack.extend(reversed(_children(node)))
    return out
