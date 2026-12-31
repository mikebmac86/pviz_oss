# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ts/extract_call_sites.py
"""
TS/JS registration-evidence call sites (FW-08 / FW-09 / FW-11, campaign
PVIZ-FRAMEWORK-20261020 pass F02).

One record per call / `new` expression ANYWHERE in the file -- module scope
included (`app.get('/x', h)` at the top level of an Express module) -- with
bounded argument facts and chain links. These records are facts for the
framework registration adapters only: they are never `calls` records, so the
TS/JS call graph is unchanged by them.

Record:
  site        byte offset of the callee NAME token (the property of a member
              callee, the identifier of a plain callee, the constructor of a
              `new`): unique per call even inside a fluent chain
  line, col   1-based line / 0-based column of that token
  caller      enclosing durable caller (extract_calls' caller_name; None at
              module scope), owner_class, is_static, path (qualification
              path, `<anonymous#N>` scopes included)
  new         True for `new C(...)`
  callee      {kind: ident|member|other, name, object?}
  object      member callee object: {kind: ident|this|call|new|member|other,
              name?, site? (the object call's own site), text}
  args        first MAX_ARGS arguments (args_total when more), see `_arg`
  assigned    `const|let|var x = <this call>` (also `await <call>`):
              {name, decl, scope_start, scope_end}, or an object pattern
              `const {a, b: c} = <call>`: {pattern: {imported: local}, ...}

Argument kinds: string (value) | template (value with `{?}` per
substitution; partial) | number | bool | null | undefined | ident (name,
pos) | member (object text + name; this_member for `this.x`) | arrow |
function (params, range [start, end], anon filled by the walker: the
callback's `<anonymous#N>` qualification path) | call / new (name, site,
object, args depth 1) | object (fields: key -> arg, depth 1; pass F08: also
the fields of an object nested one level, `createSlice({reducers: {..}})`)
| array (items; pass F08: also an array nested one level, `useQuery({
queryKey: [..]})`) | other (text).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

MAX_ARGS = 6
MAX_TEXT = 256
MAX_FIELDS = 16


def _text(source: bytes, node: Any, cap: int = MAX_TEXT) -> str:
    s = source[node.start_byte():node.end_byte()].decode("utf-8", errors="replace")
    return s if len(s) <= cap else s[:cap]


def _children(node: Any) -> List[Any]:
    return [node.child(i) for i in range(node.child_count())]


def _field(node: Any, name: str) -> Optional[Any]:
    try:
        return node.child_by_field_name(name)
    except Exception:
        return None


def _pos(node: Any) -> Dict[str, int]:
    p = node.start_position()
    return {"site": int(node.start_byte()), "line": int(p.row) + 1, "col": int(p.column)}


def _string_value(source: bytes, node: Any) -> Optional[str]:
    raw = _text(source, node, 10 ** 6)
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        body = raw[1:-1]
        if "\\" in body:
            body = body.replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\")
        return body
    return None


def _sub_ref(source: bytes, expr: Optional[Any]) -> Dict[str, Any]:
    """What one `{?}` stands for: a plain identifier (name and byte position, so a consumer can look up a string
    constant of that name in scope) or anything else (name None)."""
    if expr is not None and expr.kind() == "identifier":
        return {"name": _text(source, expr, 128), "pos": int(expr.start_byte())}
    return {"name": None}


def _template(source: bytes, node: Any) -> Dict[str, Any]:
    parts: List[str] = []
    subs: List[Dict[str, Any]] = []
    partial = False
    for ch in _children(node):
        k = ch.kind()
        if k == "string_fragment":
            parts.append(_text(source, ch, 10 ** 6))
        elif k == "template_substitution":
            parts.append("{?}")
            inner = [c for c in _children(ch) if c.kind() not in ("${", "}")]
            subs.append(_sub_ref(source, inner[0] if len(inner) == 1 else None))
            partial = True
        elif k == "escape_sequence":
            parts.append(_text(source, ch))
    v = "".join(parts)
    out: Dict[str, Any] = {"kind": "template", "value": v[:MAX_TEXT]}
    if partial:
        out["partial"] = True
        out["subs"] = subs      # one per `{?}`, in order (consumers may fill in string constants)
    if len(v) > MAX_TEXT:
        out["truncated"] = True
    return out


def _params(source: bytes, fn: Any) -> List[str]:
    out: List[str] = []
    params = _field(fn, "parameters")
    single = _field(fn, "parameter")
    if single is not None:
        return [_text(source, single, 64)]
    for ch in _children(params) if params is not None else ():
        if ch.kind() in ("(", ")", ","):
            continue
        pat = _field(ch, "pattern") if ch.kind() in ("required_parameter", "optional_parameter") else ch
        if pat is not None and pat.kind() == "identifier":
            out.append(_text(source, pat, 64))
        else:
            out.append("_")
    return out


def callee_name_node(node: Any) -> Optional[Any]:
    """The callee name token of a call / new expression (its site)."""
    fn = _field(node, "function") if node.kind() == "call_expression" else _field(node, "constructor")
    if fn is None:
        return None
    k = fn.kind()
    if k == "identifier":
        return fn
    if k == "member_expression":
        return _field(fn, "property")
    return None


def _object(source: bytes, obj: Any) -> Dict[str, Any]:
    # Fork patch 0023 (Gate A): follows a member-expression chain in a loop (each level's record gets its
    # inner `object` after its own fields, as before) instead of one recursion per level.
    root: Optional[Dict[str, Any]] = None
    parent: Optional[Dict[str, Any]] = None
    while True:
        k = obj.kind()
        while k == "parenthesized_expression" and obj.named_child_count() == 1:
            obj = obj.named_child(0)
            k = obj.kind()
        out: Dict[str, Any] = {"text": _text(source, obj, 120)}
        if parent is None:
            root = out
        else:
            parent["object"] = out
        inner = None
        if k == "identifier":
            out.update(kind="ident", name=_text(source, obj, 120), pos=int(obj.start_byte()))
        elif k == "this":
            out["kind"] = "this"
        elif k in ("call_expression", "new_expression"):
            nn = callee_name_node(obj)
            out["kind"] = "call" if k == "call_expression" else "new"
            if nn is not None:
                out["site"] = int(nn.start_byte())
                out["name"] = _text(source, nn, 120)
        elif k == "member_expression":
            out["kind"] = "member"
            prop = _field(obj, "property")
            if prop is not None:
                out["name"] = _text(source, prop, 120)
            inner = _field(obj, "object")
        else:
            out["kind"] = "other"
        if inner is None:
            return root
        parent, obj = out, inner


def _arg(source: bytes, node: Any, index: int, depth: int) -> Dict[str, Any]:
    k = node.kind()
    # Fork patch 0023 (Gate A): `await x` / `(x)` are unwrapped in a loop (formerly one recursion per level,
    # with the same index and depth); no earlier branch below matches these two kinds.
    while k in ("await_expression", "parenthesized_expression") and node.named_child_count() == 1:
        node = node.named_child(0)
        k = node.kind()
    a: Dict[str, Any] = {"index": index}
    if k == "string":
        v = _string_value(source, node)
        a.update(kind="string", value=(v or "")[:MAX_TEXT])
        if v is not None and len(v) > MAX_TEXT:
            a["truncated"] = True
    elif k == "template_string":
        a.update(_template(source, node))
    elif k == "number":
        a.update(kind="number", value=_text(source, node, 64))
    elif k in ("true", "false"):
        a.update(kind="bool", value=k)
    elif k in ("null", "undefined"):
        a["kind"] = k
    elif k == "identifier":
        a.update(kind="ident", name=_text(source, node, 120), pos=int(node.start_byte()))
    elif k == "member_expression":
        prop = _field(node, "property")
        obj = _field(node, "object")
        a.update(kind="member", name=_text(source, prop, 120) if prop is not None else None,
                 pos=int(prop.start_byte()) if prop is not None else int(node.start_byte()))
        if obj is not None:
            a["object"] = _object(source, obj)
    elif k in ("arrow_function", "function_expression", "function", "generator_function"):
        a.update(kind="arrow" if k == "arrow_function" else "function", params=_params(source, node),
                 range=[int(node.start_byte()), int(node.end_byte())])
        if k == "arrow_function":
            # An expression body that is a string, template, `+` chain or object literal is kept as `returns`
            # (RTK Query endpoints: `query: () => "/orders"`, `query: (b) => ({ url: "/orders", method: "POST" })`).
            # Other bodies stay unrecorded: arrows are everywhere and only these kinds are cheap and useful.
            body = _field(node, "body")
            inner = body
            while inner is not None and inner.kind() == "parenthesized_expression" and inner.named_child_count() == 1:
                inner = inner.named_child(0)
            if inner is not None and depth <= 2 and inner.kind() in (
                    "string", "template_string", "object", "binary_expression"):
                a["returns"] = _arg(source, inner, 0, 1)
    elif k in ("call_expression", "new_expression"):
        a["kind"] = "call" if k == "call_expression" else "new"
        nn = callee_name_node(node)
        if nn is not None:
            a["site"] = int(nn.start_byte())
            a["name"] = _text(source, nn, 120)
        fn = _field(node, "function") if k == "call_expression" else _field(node, "constructor")
        if fn is not None and fn.kind() == "member_expression":
            obj = _field(fn, "object")
            if obj is not None:
                a["object"] = _object(source, obj)
        if depth == 0:
            args, total = _args(source, _field(node, "arguments"), depth + 1)
            if args:
                a["args"] = args
            if total:
                a["args_total"] = total
    elif k == "object":
        a["kind"] = "object"
        # 2026-12-02: one more level (was depth <= 1): Redux Toolkit's `reducers: { renamed: { reducer, prepare } }`
        # sits one object deeper than an option object's own fields, and its reducer was never seen.
        if depth <= 2:
            fields: Dict[str, Any] = {}
            for ch in _children(node):
                ck = ch.kind()
                if len(fields) >= MAX_FIELDS:
                    a["truncated"] = True
                    break
                if ck == "pair":
                    key = _field(ch, "key")
                    val = _field(ch, "value")
                    if key is None or val is None:
                        continue
                    kt = _string_value(source, key) if key.kind() == "string" else _text(source, key, 120)
                    if key.kind() in ("property_identifier", "string", "number"):
                        fields[kt] = _arg(source, val, 0, depth + 1)
                elif ck == "shorthand_property_identifier":
                    nm = _text(source, ch, 120)
                    fields[nm] = {"index": 0, "kind": "ident", "name": nm, "pos": int(ch.start_byte())}
                elif ck == "method_definition":
                    nm_node = _field(ch, "name")
                    if nm_node is not None:
                        fields[_text(source, nm_node, 120)] = {
                            "index": 0, "kind": "function", "params": _params(source, ch),
                            "range": [int(ch.start_byte()), int(ch.end_byte())], "method": True}
            if fields:
                a["fields"] = fields
    elif k == "array":
        a["kind"] = "array"
        if depth <= 1:
            items = [ch for ch in _children(node) if ch.kind() not in ("[", "]", ",")]
            a["items"] = [_arg(source, ch, i, depth + 1) for i, ch in enumerate(items[:MAX_ARGS])]
    elif k == "await_expression" and node.named_child_count() == 1:
        return _arg(source, node.named_child(0), index, depth)
    elif k == "parenthesized_expression" and node.named_child_count() == 1:
        return _arg(source, node.named_child(0), index, depth)
    elif k == "binary_expression":
        a.update(_concat(source, node))
    else:
        a.update(kind="other", value=_text(source, node, 120))
    return a


def _concat(source: bytes, node: Any) -> Dict[str, Any]:
    """`'a' + b + 'c'`: string pieces kept, other operands `{?}`."""
    op = _field(node, "operator")
    if op is None or _text(source, op, 4) != "+":
        return {"kind": "other", "value": _text(source, node, 120)}
    parts: List[str] = []
    subs: List[Dict[str, Any]] = []
    partial = False
    any_string = False

    def walk(n: Any) -> None:
        # Fork patch 0023 (Gate A): an explicit stack (right operand pushed first) visits the operands of a
        # `+` chain left to right, as the former recursion did, for chains of any length.
        nonlocal partial, any_string
        stack = [n]
        while stack:
            n = stack.pop()
            if n.kind() == "binary_expression" and _field(n, "operator") is not None and _text(source, _field(n, "operator"), 4) == "+":
                stack.append(_field(n, "right"))
                stack.append(_field(n, "left"))
            elif n.kind() == "string":
                parts.append(_string_value(source, n) or "")
                any_string = True
            elif n.kind() == "template_string":
                t = _template(source, n)
                parts.append(t["value"])
                subs.extend(t.get("subs") or [])
                partial = partial or bool(t.get("partial"))
                any_string = True
            else:
                parts.append("{?}")
                subs.append(_sub_ref(source, n))
                partial = True

    walk(node)
    if not any_string:
        return {"kind": "other", "value": _text(source, node, 120)}
    out: Dict[str, Any] = {"kind": "concat", "value": "".join(parts)[:MAX_TEXT]}
    if partial:
        out["partial"] = True
        out["subs"] = subs
    return out


def _args(source: bytes, args_node: Optional[Any], depth: int) -> tuple:
    if args_node is None:
        return [], 0
    items = [ch for ch in _children(args_node) if ch.kind() not in ("(", ")", ",", "comment")]
    out = [_arg(source, ch, i, depth) for i, ch in enumerate(items[:MAX_ARGS])]
    return out, (len(items) if len(items) > MAX_ARGS else 0)


def _assigned(source: bytes, node: Any) -> Optional[Dict[str, Any]]:
    """`const|let|var <x | {..}> = <node>` (optionally through `await`)."""
    cur = node
    parent = cur.parent()
    if parent is not None and parent.kind() == "await_expression":
        cur, parent = parent, parent.parent()
    if parent is None or parent.kind() != "variable_declarator":
        return None
    value = _field(parent, "value")
    if value is None or value.start_byte() != cur.start_byte() or value.end_byte() != cur.end_byte():
        return None
    decl = parent.parent()
    decl_kind = None
    if decl is not None and decl.kind() in ("lexical_declaration", "variable_declaration"):
        first = decl.child(0)
        decl_kind = _text(source, first, 8) if first is not None else None
    name_node = _field(parent, "name")
    if name_node is None:
        return None
    out: Dict[str, Any] = {"decl": decl_kind or "var", "decl_pos": int(parent.start_byte())}
    if name_node.kind() == "identifier":
        out["name"] = _text(source, name_node, 120)
    elif name_node.kind() == "object_pattern":
        pattern: Dict[str, str] = {}
        for ch in _children(name_node):
            if ch.kind() == "shorthand_property_identifier_pattern":
                nm = _text(source, ch, 120)
                pattern[nm] = nm
            elif ch.kind() == "pair_pattern":
                k, v = _field(ch, "key"), _field(ch, "value")
                if k is not None and v is not None and v.kind() == "identifier":
                    pattern[_text(source, k, 120)] = _text(source, v, 120)
        if not pattern:
            return None
        out["pattern"] = pattern
    else:
        return None
    return out


def site_record(source: bytes, node: Any, *, caller: Optional[str], owner_class: Optional[str],
                is_static: bool, path: Optional[str]) -> Optional[Dict[str, Any]]:
    k = node.kind()
    if k not in ("call_expression", "new_expression"):
        return None
    nn = callee_name_node(node)
    fn = _field(node, "function") if k == "call_expression" else _field(node, "constructor")
    if fn is None:
        return None
    rec: Dict[str, Any] = _pos(nn if nn is not None else node)
    rec.update(caller=caller, owner_class=owner_class, is_static=bool(is_static), path=path)
    if k == "new_expression":
        rec["new"] = True
    if fn.kind() == "identifier":
        rec["callee"] = {"kind": "ident", "name": _text(source, fn, 120), "pos": int(fn.start_byte())}
    elif fn.kind() == "member_expression":
        prop = _field(fn, "property")
        obj = _field(fn, "object")
        rec["callee"] = {"kind": "member", "name": _text(source, prop, 120) if prop is not None else None}
        if obj is not None:
            rec["object"] = _object(source, obj)
    else:
        rec["callee"] = {"kind": "other", "text": _text(source, fn, 120)}
    args, total = _args(source, _field(node, "arguments"), 0)
    if args:
        rec["args"] = args
    if total:
        rec["args_total"] = total
    asg = _assigned(source, node)
    if asg is not None:
        rec["assigned"] = asg
    return rec


def fill_anonymous(records: List[Dict[str, Any]], anon_by_range: Dict[tuple, str]) -> None:
    """Attach each callback argument's `<anonymous#N>` path (assigned by the
    extract_calls walker when it entered the callback)."""
    def fill(a: Dict[str, Any]) -> None:
        rng = a.get("range")
        if a.get("kind") in ("arrow", "function") and isinstance(rng, list):
            p = anon_by_range.get((rng[0], rng[1]))
            if p:
                a["anon"] = p
        for sub in a.get("args") or ():
            fill(sub)
        for sub in (a.get("fields") or {}).values():
            fill(sub)
        for sub in a.get("items") or ():
            fill(sub)

    for rec in records:
        for a in rec.get("args") or ():
            fill(a)
