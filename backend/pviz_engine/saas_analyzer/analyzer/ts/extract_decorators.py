# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ts/extract_decorators.py
"""
TS/JS declarative-registration and declared-type facts (campaign
PVIZ-FRAMEWORK-20261020, pass F03: FW-16 / FW-17 and canonical PVIZ-259).

One payload per file, consumed by the framework declarative / DI adapter
(analyzer/framework/ts_declarative.py) and -- for the declared-type receiver
typing of PVIZ-259 -- by the TS/JS call-graph resolver. Nothing here is a
call record.

  classes        module-scope class declarations (also `export` /
                 `export default` wrapped):
                   {name, pos (byte offset of the class NAME, the same as
                    extract_calls' class_records pos), line, abstract,
                    decorators, members, ctor_params}
                 decorators: [{name, object?, called, args, line, site}] --
                   `@Get(':id')` -> name Get, args (extract_call_sites arg
                   facts); `@common.Get()` -> object "common"
                 members: [{name, kind method|field|accessor, static, line,
                   decorators, type?, inject?}] -- `type` is the declared
                   type spec of a field (extract_calls' annotation spec);
                   `inject` is a field initializer `inject(X)` /
                   `inject(X, ..)` ({callee, object?, args})
                 ctor_params: [{index, name, property, type?, decorators}] --
                   `property` True for a parameter property
                   (`private readonly repo: Repo`)
  module_typed   module-scope `const|let|var x: T = ..` declarators with an
                 identity-bearing declared type: [{name, type, decl_pos}]

A decorator on a class member is a sibling node preceding the member in the
class body (tree-sitter-typescript); a class decorator is a child of the
class node or of its wrapping export statement.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from analyzer.ts.extract_call_sites import MAX_ARGS, MAX_FIELDS, _arg, _children, _field, _string_value, _text
from analyzer.ts.extract_calls import _array_element_type_spec, _receiver_root_call, assigned_identifier_names

_CLASS_KINDS = ("class_declaration", "abstract_class_declaration", "class")
# Decorator arguments are configuration objects (`@Module({ providers: [{
# provide: 'X', useClass: C }] })`): objects / arrays are kept to this depth
# (extract_call_sites keeps depth 1 for call arguments).
MAX_DEPTH = 3


def _deep(source: bytes, node: Any, index: int, depth: int) -> Dict[str, Any]:
    k = node.kind()
    if k in ("parenthesized_expression", "as_expression", "satisfies_expression") and node.named_child_count() >= 1:
        return _deep(source, node.named_child(0), index, depth)
    if k == "array" and depth < MAX_DEPTH:
        items = [c for c in _children(node) if c.is_named() and c.kind() != "comment"]
        out: Dict[str, Any] = {"index": index, "kind": "array",
                               "items": [_deep(source, c, i, depth + 1) for i, c in enumerate(items[:MAX_FIELDS])]}
        if len(items) > MAX_FIELDS:
            out["truncated"] = True
        return out
    if k == "object" and depth < MAX_DEPTH:
        fields: Dict[str, Any] = {}
        for ch in _children(node):
            if len(fields) >= MAX_FIELDS:
                break
            if ch.kind() == "pair":
                key, val = _field(ch, "key"), _field(ch, "value")
                if key is None or val is None or key.kind() not in ("property_identifier", "string", "number"):
                    continue
                kt = _string_value(source, key) if key.kind() == "string" else _text(source, key, 120)
                fields[str(kt)] = _deep(source, val, 0, depth + 1)
            elif ch.kind() == "shorthand_property_identifier":
                nm = _text(source, ch, 120)
                fields[nm] = {"index": 0, "kind": "ident", "name": nm, "pos": int(ch.start_byte())}
        return {"index": index, "kind": "object", "fields": fields}
    return _arg(source, node, index, 1)


def _args(source: bytes, args_node: Optional[Any], depth: int) -> tuple:
    if args_node is None:
        return [], 0
    nodes = [c for c in _children(args_node) if c.is_named() and c.kind() != "comment"]
    return [_deep(source, c, i, depth) for i, c in enumerate(nodes[:MAX_ARGS])], (len(nodes) if len(nodes) > MAX_ARGS else 0)


def _decorator(source: bytes, node: Any) -> Optional[Dict[str, Any]]:
    expr = next((c for c in _children(node) if c.is_named()), None)
    if expr is None:
        return None
    called = expr.kind() == "call_expression"
    fn = _field(expr, "function") if called else expr
    if fn is None:
        return None
    out: Dict[str, Any] = {"called": called, "line": int(node.start_position().row) + 1,
                           "site": int(node.start_byte())}
    if fn.kind() == "identifier":
        out["name"] = _text(source, fn, 120)
    elif fn.kind() == "member_expression":
        obj, prop = _field(fn, "object"), _field(fn, "property")
        if obj is None or prop is None or obj.kind() != "identifier":
            return None
        out["name"] = _text(source, prop, 120)
        out["object"] = _text(source, obj, 120)
    else:
        return None
    if called:
        args, total = _args(source, _field(expr, "arguments"), 0)
        if args:
            out["args"] = args
        if total:
            out["args_total"] = total
    return out


def _type_spec(source: bytes, node: Any) -> Optional[Dict[str, Any]]:
    from analyzer.ts.extract_calls import _annotation_type_spec

    try:
        return _annotation_type_spec(node, source)
    except Exception:
        return None


def _inject_call(source: bytes, value: Optional[Any]) -> Optional[Dict[str, Any]]:
    if value is None or value.kind() != "call_expression":
        return None
    fn = _field(value, "function")
    if fn is None:
        return None
    out: Dict[str, Any] = {}
    if fn.kind() == "identifier":
        out["callee"] = _text(source, fn, 120)
    elif fn.kind() == "member_expression":
        obj, prop = _field(fn, "object"), _field(fn, "property")
        if obj is None or prop is None or obj.kind() != "identifier":
            return None
        out["callee"] = _text(source, prop, 120)
        out["object"] = _text(source, obj, 120)
    else:
        return None
    args, _total = _args(source, _field(value, "arguments"), 0)
    out["args"] = args
    out["line"] = int(value.start_position().row) + 1
    return out


def _member_name(source: bytes, node: Any) -> Optional[str]:
    nm = _field(node, "name") or _field(node, "property")
    if nm is None:
        nm = next((c for c in _children(node) if c.kind() in ("property_identifier", "private_property_identifier")), None)
    return _text(source, nm, 120) if nm is not None else None


def _is_static(node: Any) -> bool:
    return any(c.kind() == "static" for c in _children(node))


def _class_record(source: bytes, cls: Any, outer_decorators: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    name_node = _field(cls, "name")
    if name_node is None:
        return None
    rec: Dict[str, Any] = {
        "name": _text(source, name_node, 120),
        "pos": int(name_node.start_byte()),
        "line": int(cls.start_position().row) + 1,
        "abstract": cls.kind() == "abstract_class_declaration",
        "decorators": list(outer_decorators),
        "members": [],
        "ctor_params": [],
    }
    for ch in _children(cls):
        if ch.kind() == "decorator":
            d = _decorator(source, ch)
            if d is not None:
                rec["decorators"].append(d)
    body = _field(cls, "body")
    pending: List[Dict[str, Any]] = []
    for ch in _children(body) if body is not None else ():
        k = ch.kind()
        if k == "decorator":
            d = _decorator(source, ch)
            if d is not None:
                pending.append(d)
            continue
        if k in ("method_definition", "abstract_method_signature", "method_signature"):
            name = _member_name(source, ch)
            decs = pending + [d for d in (_decorator(source, c) for c in _children(ch) if c.kind() == "decorator") if d]
            pending = []
            if not name:
                continue
            kind = "method"
            if any(c.kind() in ("get", "set") for c in _children(ch)):
                kind = "accessor"
            if name == "constructor":
                params = _field(ch, "parameters")
                idx = 0
                for p in _children(params) if params is not None else ():
                    if p.kind() not in ("required_parameter", "optional_parameter"):
                        continue
                    pat = _field(p, "pattern")
                    pname = _text(source, pat, 120) if pat is not None and pat.kind() == "identifier" else None
                    prop = any(c.kind() in ("accessibility_modifier", "readonly", "override_modifier") for c in _children(p))
                    pdecs = [d for d in (_decorator(source, c) for c in _children(p) if c.kind() == "decorator") if d]
                    entry: Dict[str, Any] = {"index": idx, "name": pname, "property": prop, "decorators": pdecs}
                    spec = _type_spec(source, p)
                    if spec is not None:
                        entry["type"] = spec
                    rec["ctor_params"].append(entry)
                    idx += 1
                continue
            rec["members"].append({"name": name, "kind": kind, "static": _is_static(ch),
                                   "line": int(ch.start_position().row) + 1, "decorators": decs})
            continue
        if k in ("public_field_definition", "field_definition", "property_signature"):
            name = _member_name(source, ch)
            decs = pending + [d for d in (_decorator(source, c) for c in _children(ch) if c.kind() == "decorator") if d]
            pending = []
            if not name:
                continue
            m: Dict[str, Any] = {"name": name, "kind": "field", "static": _is_static(ch),
                                 "line": int(ch.start_position().row) + 1, "decorators": decs}
            spec = _type_spec(source, ch)
            if spec is not None:
                m["type"] = spec
            inj = _inject_call(source, _field(ch, "value"))
            if inj is not None:
                m["inject"] = inj
            rec["members"].append(m)
            continue
        if k not in (";", "{", "}", "comment"):
            pending = []
    return rec


def extract_decorator_facts(*, tree: Any, source: bytes) -> Dict[str, Any]:
    root = tree.root_node() if callable(getattr(tree, "root_node", None)) else tree.root_node
    classes: List[Dict[str, Any]] = []
    module_typed: List[Dict[str, Any]] = []
    module_elem_typed: List[Dict[str, Any]] = []
    module_package_calls: List[Dict[str, Any]] = []
    module_const_aliases: List[Dict[str, Any]] = []
    module_const_calls: List[Dict[str, Any]] = []
    closure_factories: List[str] = []
    closure_returns: Dict[str, str] = {}
    member_functions: List[Dict[str, str]] = []
    module_const_inits: List[Dict[str, Any]] = []
    route_arrays: List[Dict[str, Any]] = []
    assigned: List[Any] = [None]
    # Fork patch 0145: the object variable a CommonJS module exports (`module.exports = res`,
    # `var app = exports = module.exports = {}`), the local names bound to a merge package, the object factories.
    export_objects: List[str] = []
    merge_locals: set = set()
    package_locals: set = set()  # module-scope names bound to `require('<package>')`
    object_factories: List[Dict[str, Any]] = []
    object_consts: List[Dict[str, Any]] = []
    factory_nodes: List[Any] = []
    for st in _children(root):
        k = st.kind()
        outer: List[Dict[str, Any]] = []
        node = st
        if k == "export_statement" and any(c.kind() == "default" for c in _children(st)):
            # `export default [..] satisfies Routes` (a lazily loaded child route file)
            val = next((c for c in _children(st) if c.is_named() and c.kind() not in ("decorator", "comment")), None)
            routes = _route_list(source, val) if val is not None else None
            if routes is not None:
                route_arrays.append({"name": "default", "routes": routes})
        if k == "export_statement":
            outer = [d for d in (_decorator(source, c) for c in _children(st) if c.kind() == "decorator") if d]
            node = _field(st, "declaration") or next((c for c in _children(st) if c.kind() in _CLASS_KINDS + (
                "lexical_declaration", "variable_declaration")), None)
            if node is None:
                continue
        if node.kind() in _CLASS_KINDS:
            rec = _class_record(source, node, outer)
            if rec is not None:
                classes.append(rec)
        elif node.kind() in ("lexical_declaration", "variable_declaration"):
            for decl in _children(node):
                if decl.kind() != "variable_declarator":
                    continue
                nm = _field(decl, "name")
                if nm is None or nm.kind() != "identifier":
                    continue
                spec = _type_spec(source, decl)
                routes = _route_list(source, _field(decl, "value"))
                if routes is not None:
                    route_arrays.append({"name": _text(source, nm, 120), "routes": routes})
                if spec is not None:
                    module_typed.append({"name": _text(source, nm, 120), "type": spec,
                                         "decl_pos": int(nm.start_byte())})
                elem = _array_element_type_spec(decl, source)
                if elem is not None:
                    # accuracy overhaul (TS): `const entries: Entry[] = ..` -- the element type a `for..of` loop
                    # variable over it holds (ts_js_call_graph._apply_loop_element_types)
                    module_elem_typed.append({"name": _text(source, nm, 120), "elem_type": elem})
                _pkg = _required_package(source, _field(decl, "value"))
                if _pkg in _MERGE_PACKAGES:  # fork patch 0145
                    merge_locals.add(_text(source, nm, 120).strip())
                if _pkg and not _pkg.startswith((".", "/")):  # `const Avvio = require('avvio')`: a package
                    package_locals.add(_text(source, nm, 120).strip())
                if any(_is_module_exports(source, l) for l in _assignment_chain(_field(decl, "value"))[0]):
                    export_objects.append(_text(source, nm, 120).strip())
                # Fork patch 0132: `const x = y;` / `const x = Owner.member;` -- a second name for one value.
                first = node.child(0)
                if first is not None and first.kind() in ("let", "var") and spec is None:
                    # Fork patch 0145: a module-scope `var app = make()` the file never writes again
                    chain = _receiver_root_call(source, _field(decl, "value"))
                    if chain is not None and "steps" in chain:
                        if assigned[0] is None:
                            assigned[0] = assigned_identifier_names(root, source)
                        if _text(source, nm, 120) not in assigned[0]:
                            module_const_inits.append({"name": _text(source, nm, 120), "init": chain})
                # accuracy overhaul (TS, 2026-12-11): a module-scope `var` the file never writes again is as stable as a `const`
                # for aliases and calls -- CommonJS code written before `const` (express: `var basename = path.basename`,
                # `var debug = require('debug')('x')`). `let` stays excluded (test_cg14 / test_cg18 decide that).
                _nm_text = _text(source, nm, 120)
                _stable_var = False
                if first is not None and first.kind() == "var":
                    if assigned[0] is None:
                        assigned[0] = assigned_identifier_names(root, source)
                    _stable_var = _nm_text not in assigned[0]
                if _stable_var:
                    _v = _unwrap_value(_field(decl, "value"))
                    _p = _alias_path(source, _v)
                    if _p:
                        module_const_aliases.append({"name": _nm_text, "path": _p})
                    _c = _const_call_path(source, _v)
                    if _c:
                        module_const_calls.append({"name": _nm_text, "path": _c})
                if first is not None and (first.kind() == "const" or _stable_var):
                    _pc = _package_call_spec(source, _unwrap_value(_field(decl, "value")))
                    if _pc:
                        module_package_calls.append({"name": _nm_text, "spec": _pc})
                if first is not None and first.kind() == "const":
                    value = _unwrap_value(_field(decl, "value"))
                    if value is not None and value.kind() == "object" and len(object_consts) < 64 and any(
                        c.kind() == "shorthand_property_identifier" or (
                            c.kind() == "pair" and _unwrap_value(_field(c, "value")) is not None
                            and _unwrap_value(_field(c, "value")).kind() in ("identifier", "function_expression", "function")
                        ) for c in _children(value)
                    ):
                        # `const passwordManager = { hash: scryptHash, compare }`: the functions its members name
                        # (read like an object factory's literal; a later `X.m = ..` at module scope replaces one)
                        cmembers = _literal_factory_members(source, root, _text(source, nm, 120).strip(), value)
                        if cmembers:
                            object_consts.append({"name": _text(source, nm, 120).strip(), "members": cmembers})
                    path = _alias_path(source, value)
                    if path:
                        module_const_aliases.append({"name": _text(source, nm, 120), "path": path})
                    # Fork patch 0136: `const parse = _parse(Err)` / `const parse = core._parse(Err)`.
                    callee = _const_call_path(source, value)
                    if callee:
                        module_const_calls.append({"name": _text(source, nm, 120), "path": callee})
                    # Fork patch 0141: `const schema = make().with(1);` -- the call chain an untyped module constant
                    # is bound to (module-scope declarators carry no lexical record).
                    chain = _receiver_root_call(source, _field(decl, "value")) if spec is None else None
                    if chain is not None and "steps" in chain:
                        module_const_inits.append({"name": _text(source, nm, 120), "init": chain})
                    if value is not None and value.kind() in _FUNCTION_VALUE_KINDS and _returns_closure(source, value):
                        closure_factories.append(_text(source, nm, 120))
                        closure_returns[_text(source, nm, 120)] = _returned_local(source, value)
        elif node.kind() == "expression_statement":
            member_functions.extend(_member_function_assignments(source, node))  # fork patch 0138
            _lefts, _final = _assignment_chain(next((c for c in _children(node) if c.is_named()), None))
            if _final is not None and _final.kind() == "identifier" \
                    and any(_is_module_exports(source, l) for l in _lefts):  # fork patch 0145
                export_objects.append(_text(source, _final, 120).strip())
        elif node.kind() in ("function_declaration", "generator_function_declaration"):
            factory_nodes.append(node)  # fork patch 0145 (after the loop: the merge names may follow)
            fname = _field(node, "name")
            if fname is not None and _returns_closure(source, node):
                closure_factories.append(_text(source, fname, 120))
                closure_returns[_text(source, fname, 120)] = _returned_local(source, node)
    for fnode in factory_nodes:
        fact = _object_factory(source, fnode, merge_locals, package_locals)
        if fact is not None:
            object_factories.append(fact)
    out_extra: Dict[str, Any] = {}
    if len(set(export_objects)) == 1:
        out_extra["cjs_export_object"] = export_objects[0]
    if object_factories:
        out_extra["object_factories"] = object_factories
    if object_consts:
        out_extra["object_consts"] = object_consts
    if route_arrays:
        out_extra["route_arrays"] = route_arrays
    if module_elem_typed:
        out_extra["module_elem_typed"] = module_elem_typed
    if module_package_calls:
        out_extra["module_package_calls"] = module_package_calls
    return {**out_extra,
            "classes": classes, "module_typed": module_typed, "module_const_aliases": module_const_aliases,
            "module_const_calls": module_const_calls, "closure_factories": sorted(set(closure_factories)),
            # fork patch 0137: factory -> the ONE local name every return of it returns ("" when a return is an
            # anonymous function or two names are returned)
            "closure_returns": {k: v for k, v in sorted(closure_returns.items()) if v},
            "member_functions": member_functions, "module_const_inits": module_const_inits}


_ROUTE_KEYS = ("path", "component", "loadComponent", "loadChildren", "children", "redirectTo")


def _lazy_import(source: bytes, value: Any) -> Optional[Dict[str, str]]:
    """`() => import('./x').then(m => m.X)` -> {spec, export: X}; `() => import('./x')` -> export "default"."""
    value = _unwrap_value(value)
    if value is None or value.kind() not in ("arrow_function", "function_expression", "function"):
        return None
    body = _unwrap_value(_field(value, "body"))
    if body is not None and body.kind() == "statement_block":
        ret = next((c for c in _children(body) if c.kind() == "return_statement"), None)
        body = _unwrap_value(next((c for c in _children(ret) if c.is_named()), None)) if ret is not None else None
    export = "default"
    if body is not None and body.kind() == "call_expression":
        fn = _field(body, "function")
        if fn is not None and fn.kind() == "member_expression" and _text(source, _field(fn, "property") or fn, 40) == "then":
            args = [c for c in _children(_field(body, "arguments") or body) if c.is_named()]
            cb = _unwrap_value(args[0]) if args else None
            if cb is None or cb.kind() != "arrow_function":
                return None
            params = _field(cb, "parameters") or _field(cb, "parameter")
            pnames = [_text(source, c, 80) for c in ([params] if params is not None and params.kind() == "identifier"
                                                      else [x for x in _children(params) if x.is_named()] if params is not None else [])]
            pname = pnames[0].split(":")[0].strip() if pnames else ""
            cbody = _unwrap_value(_field(cb, "body"))
            if not pname or cbody is None or cbody.kind() != "member_expression" \
                    or _text(source, _field(cbody, "object") or cbody, 80) != pname:
                return None
            export = _text(source, _field(cbody, "property") or cbody, 120)
            body = _unwrap_value(_field(fn, "object"))
    if body is None or body.kind() != "call_expression":
        return None
    fn = _field(body, "function")
    if fn is None or fn.kind() != "import":
        return None
    args = [c for c in _children(_field(body, "arguments") or body) if c.is_named()]
    spec = _string_value(source, args[0]) if args and args[0].kind() == "string" else None
    return {"spec": spec, "export": export} if spec else None


def _route_list(source: bytes, node: Any, depth: int = 0) -> Optional[List[Dict[str, Any]]]:
    """An Angular route array (`[{ path, component | loadComponent | loadChildren | children }]`), REMEDIATION_PLAN
    Phase 7 / framework gaps (2026-12-02): each route's path, its component (a name and position), its lazy imports
    and its children (a nested array, or a name). None when the value is not an array of route objects."""
    node = _unwrap_value(node)
    if node is None or node.kind() != "array" or depth > 6:
        return None
    out: List[Dict[str, Any]] = []
    routes_like = False
    for item in [c for c in _children(node) if c.is_named() and c.kind() != "comment"][:64]:
        item = _unwrap_value(item)
        if item is None or item.kind() != "object":
            continue
        r: Dict[str, Any] = {"line": int(item.start_position().row) + 1}
        for ch in _children(item):
            if ch.kind() != "pair":
                continue
            key, val = _field(ch, "key"), _field(ch, "value")
            if key is None or val is None:
                continue
            k = _string_value(source, key) if key.kind() == "string" else _text(source, key, 60)
            uval = _unwrap_value(val)
            if k in _ROUTE_KEYS:
                routes_like = True
            if k == "path" and uval is not None and uval.kind() == "string":
                r["path"] = _string_value(source, uval)
            elif k == "component" and uval is not None and uval.kind() == "identifier":
                r["component"] = {"name": _text(source, uval, 120), "pos": int(uval.start_byte())}
            elif k in ("loadComponent", "loadChildren"):
                lazy = _lazy_import(source, uval)
                if lazy is not None:
                    r[k] = lazy
            elif k == "children" and uval is not None:
                if uval.kind() == "identifier":
                    r["children_ref"] = {"name": _text(source, uval, 120), "pos": int(uval.start_byte())}
                else:
                    sub = _route_list(source, uval, depth + 1)
                    if sub is not None:
                        r["children"] = sub
        out.append(r)
    return out if routes_like else None


def _member_function_assignments(source: bytes, stmt: Any) -> List[Dict[str, str]]:
    """Fork patch 0138: a module-scope statement `X.m = function name(..) {..}`, `X.prototype.m = ..` or a chain
    `X.a = X.b = function name(..) {..}`: [{object: "X" | "X.prototype", prop, fn: "name"}] for every member the
    function expression is stored under: "fn" is its own name, or for an ANONYMOUS function the member path it is
    assigned to directly (extract_calls declares it under that path). An arrow function (no own `this`), a computed
    member, a deeper object path or a `module.exports` / `exports` member gives nothing."""
    expr = next((c for c in _children(stmt) if c.is_named() and c.kind() != "comment"), None)
    targets: List[Any] = []
    for _ in range(8):
        if expr is None or expr.kind() != "assignment_expression":
            break
        targets.append(_field(expr, "left"))
        expr = _unwrap_value(_field(expr, "right"))
    if not targets or expr is None or expr.kind() not in ("function_expression", "function", "generator_function"):
        return []
    fname = _field(expr, "name")
    if fname is not None:
        fn = _text(source, fname, 120).strip()
    elif expr.kind() in ("function_expression", "function"):
        # an ANONYMOUS method (`Reply.prototype.send = function (..) {..}`): extract_calls declares it under the
        # member path it is assigned to directly (the innermost target), so that path is its name
        path = _plain_member_path(source, targets[-1])
        if path is None or path.split(".", 1)[0] in ("module", "exports"):
            return []
        fn = path
    else:
        return []
    out: List[Dict[str, str]] = []
    for left in targets:
        if left is None or left.kind() != "member_expression":
            return []
        obj, prop = _field(left, "object"), _field(left, "property")
        if obj is None or prop is None or prop.kind() != "property_identifier":
            return []
        if obj.kind() == "identifier":
            owner = _text(source, obj, 120).strip()
        elif obj.kind() == "member_expression":
            o2, p2 = _field(obj, "object"), _field(obj, "property")
            if o2 is None or p2 is None or o2.kind() != "identifier" or _text(source, p2, 20).strip() != "prototype":
                return []
            owner = _text(source, o2, 120).strip() + ".prototype"
        else:
            return []
        rec = {"object": owner, "prop": _text(source, prop, 120).strip(), "fn": fn}
        if _returns_this(expr):
            rec["this"] = True  # chainable: `res.status(404).json(..)`
        out.append(rec)
    return out if fn else []


def _returns_this(fn: Any) -> bool:
    """Every `return` of the function's own body (nested functions and classes skipped) is `return this`, and there
    is at least one."""
    body = _field(fn, "body")
    if body is None or body.kind() != "statement_block":
        return False
    seen = False
    stack = list(_children(body))
    while stack:
        node = stack.pop()
        k = node.kind()
        if k in _FUNCTION_VALUE_KINDS or k in ("function_declaration", "generator_function_declaration",
                                               "method_definition") or k in _CLASS_KINDS:
            continue
        if k == "return_statement":
            v = _unwrap_value(next((c for c in _children(node) if c.is_named() and c.kind() != "comment"), None))
            if v is None or v.kind() != "this":
                return False
            seen = True
            continue
        stack.extend(_children(node))
    return seen


def _plain_member_path(source: bytes, node: Any) -> Optional[str]:
    """`A.b.c` (property names on a plain name, at most 6 parts, no optional chain) as "A.b.c" -- the form
    extract_calls._dotted_identifier_path gives; None for anything else."""
    parts: List[str] = []
    cur = node
    while cur is not None and cur.kind() == "member_expression":
        prop = _field(cur, "property")
        if prop is None or prop.kind() != "property_identifier" or any(c.kind() == "optional_chain" for c in _children(cur)):
            return None
        parts.append(_text(source, prop, 120).strip())
        if len(parts) >= 6:
            return None
        cur = _field(cur, "object")
    if cur is None or cur.kind() != "identifier" or not parts:
        return None
    parts.append(_text(source, cur, 120).strip())
    return ".".join(reversed(parts))


def _returned_local(source: bytes, fn: Any) -> str:
    """Fork patch 0137: for a function `_returns_closure` accepted, the local name all its returns return
    (`const fn = (..) => ..; return fn;`), or "" when any return is a function expression or the names differ."""
    body = _field(fn, "body")
    if body is None or body.kind() != "statement_block":
        return ""
    names = set()
    stack = list(_children(body))
    while stack:
        node = stack.pop()
        k = node.kind()
        if k in _FUNCTION_VALUE_KINDS or k in ("function_declaration", "generator_function_declaration",
                                               "method_definition") or k in _CLASS_KINDS:
            continue
        if k == "return_statement":
            v = _unwrap_value(next((c for c in _children(node) if c.is_named() and c.kind() != "comment"), None))
            if v is None or v.kind() != "identifier":
                return ""
            names.add(_text(source, v, 120).strip())
            continue
        stack.extend(_children(node))
    return next(iter(names)) if len(names) == 1 else ""


_FUNCTION_VALUE_KINDS = ("arrow_function", "function_expression", "function", "generator_function")
_WRAPPER_KINDS = ("as_expression", "satisfies_expression", "parenthesized_expression", "non_null_expression")
_MAX_CALL_PATH = 4


def _unwrap_value(value: Any) -> Any:
    """`(x)`, `x as T`, `x satisfies T`, `x!` -> x (fork patch 0136)."""
    for _ in range(8):
        if value is None or value.kind() not in _WRAPPER_KINDS:
            break
        value = next((c for c in _children(value) if c.is_named() and c.kind() != "comment"), None)
    return value


def _const_call_path(source: bytes, value: Any) -> Optional[List[str]]:
    """Fork patch 0136: the callee of a declarator value that is a plain call, as a dotted path of identifiers
    (`_parse(x)` -> ["_parse"], `core._parse(x)` -> ["core", "_parse"]); None for `new`, a computed or optional
    callee, a call on a call result, or a longer path."""
    if value is None or value.kind() != "call_expression":
        return None
    if any(c.kind() == "optional_chain" for c in _children(value)):
        return None
    cur = _field(value, "function")
    parts: List[str] = []
    while cur is not None and cur.kind() == "member_expression":
        prop = _field(cur, "property")
        if prop is None or prop.kind() != "property_identifier" or any(c.kind() == "optional_chain" for c in _children(cur)):
            return None
        parts.append(_text(source, prop, 120).strip())
        if len(parts) >= _MAX_CALL_PATH:
            return None
        cur = _field(cur, "object")
    if cur is None or cur.kind() != "identifier":
        return None
    parts.append(_text(source, cur, 120).strip())
    parts.reverse()
    return parts if all(parts) else None


# Fork patch 0145: packages whose export copies the properties of its later arguments onto its FIRST argument.
_MERGE_PACKAGES = frozenset({
    "merge-descriptors", "utils-merge", "object-assign", "extend", "lodash.assign", "lodash.merge",
})
_OBJECT_MERGE_MEMBERS = ("assign", "setPrototypeOf", "defineProperties")
_FUNCTION_SCOPE_KINDS = (
    "function_declaration", "generator_function_declaration", "function_expression", "function",
    "generator_function", "arrow_function", "method_definition", "class_declaration", "class",
)


def _is_module_exports(source: bytes, node: Any) -> bool:
    if node is None or node.kind() != "member_expression":
        return False
    obj, prop = _field(node, "object"), _field(node, "property")
    return obj is not None and prop is not None and _text(source, obj, 20).strip() == "module" \
        and _text(source, prop, 20).strip() == "exports"


def _assignment_chain(expr: Any) -> Any:
    """`a = b = c` -> ([a, b], c)."""
    lefts: List[Any] = []
    for _ in range(8):
        expr = _unwrap_value(expr)
        if expr is None or expr.kind() != "assignment_expression":
            break
        lefts.append(_field(expr, "left"))
        expr = _field(expr, "right")
    return lefts, _unwrap_value(expr)


def _package_call_spec(source: bytes, value: Any) -> Optional[str]:
    """Accuracy overhaul (TS, 2026-12-11): the package of a value that is a CALL of a package's export --
    `require('debug')('express:view')` / `require('pkg').make(x)` -> "debug" / "pkg"; None for a relative or absolute path,
    `new`, an optional call, or any other shape."""
    if value is None or value.kind() != "call_expression" or any(c.kind() == "optional_chain" for c in _children(value)):
        return None
    fn = _unwrap_value(_field(value, "function"))
    if fn is not None and fn.kind() == "member_expression":
        prop = _field(fn, "property")
        if prop is None or prop.kind() != "property_identifier" or any(c.kind() == "optional_chain" for c in _children(fn)):
            return None
        fn = _unwrap_value(_field(fn, "object"))
    spec = _required_package(source, fn)
    return spec if spec and not spec.startswith((".", "/")) else None


def _required_package(source: bytes, value: Any) -> Optional[str]:
    """`require('pkg')` -> "pkg"."""
    value = _unwrap_value(value)
    if value is None or value.kind() != "call_expression":
        return None
    fn = _field(value, "function")
    if fn is None or fn.kind() != "identifier" or _text(source, fn, 20).strip() != "require":
        return None
    args = [c for c in _children(_field(value, "arguments")) if c.is_named() and c.kind() != "comment"]
    if len(args) != 1 or args[0].kind() != "string":
        return None
    return _string_value(source, args[0])


def _object_factory(source: bytes, fn: Any, merge_locals: Any, package_locals: Any = frozenset()) -> Optional[Dict[str, Any]]:
    """Fork patch 0145: a module-scope `function make() { var o = ..; mixin(o, A); Object.assign(o, B); return o; }`
    -> {name: "make", sources: ["A", "B"]}. Every `return` of the function's own scope returns the ONE local `o`
    declared directly in its body; `sources` are the plain names whose properties a statement directly in the body
    copies onto `o`: `Object.assign(o, A, ..)` / `Object.setPrototypeOf(o, A)`, a call of a function required from
    a package of `_MERGE_PACKAGES` with `o` first, or the initializer `Object.create(A)`."""
    fname, body = _field(fn, "name"), _field(fn, "body")
    if fname is None or body is None or body.kind() != "statement_block":
        return None
    returned: set = set()
    returned_literals: List[Any] = []
    stack = list(_children(body))
    while stack:
        node = stack.pop()
        k = node.kind()
        if k in _FUNCTION_SCOPE_KINDS:
            continue
        if k == "return_statement":
            v = _unwrap_value(next((c for c in _children(node) if c.is_named() and c.kind() != "comment"), None))
            if v is not None and v.kind() == "object":
                returned_literals.append(v)
                continue
            if v is None or v.kind() != "identifier":
                return None
            returned.add(_text(source, v, 120).strip())
            continue
        stack.extend(_children(node))
    if returned_literals:
        # `function createServer () { function listen () {..}; return { server, listen } }`: the ONE object literal
        # every return of the function's own scope returns; nothing can write its members before it is returned
        if returned or len(returned_literals) != 1:
            return None
        members = _literal_factory_members(source, body, "", returned_literals[0], package_locals)
        return {"name": _text(source, fname, 120).strip(), "sources": [], "members": members} if members else None
    if len(returned) != 1:
        return None
    local = next(iter(returned))
    sources: List[str] = []
    declared = 0
    literal: Any = None  # the object literal the returned local is initialized with, if it is one

    def _merge_call(call: Any) -> bool:
        f = _field(call, "function")
        if f is None:
            return False
        if f.kind() == "identifier":
            return _text(source, f, 120).strip() in merge_locals
        if f.kind() == "member_expression":
            o, p = _field(f, "object"), _field(f, "property")
            return o is not None and p is not None and o.kind() == "identifier" \
                and _text(source, o, 20).strip() == "Object" and _text(source, p, 30).strip() in _OBJECT_MERGE_MEMBERS
        return False

    for st in _children(body):
        k = st.kind()
        if k in ("lexical_declaration", "variable_declaration"):
            for d in _children(st):
                nm = _field(d, "name") if d.kind() == "variable_declarator" else None
                if nm is None or nm.kind() != "identifier" or _text(source, nm, 120).strip() != local:
                    continue
                declared += 1
                v = _unwrap_value(_field(d, "value"))
                if v is not None and v.kind() == "object":
                    literal = v
                f = _field(v, "function") if v is not None and v.kind() == "call_expression" else None
                if f is not None and f.kind() == "member_expression" and _text(source, f, 40).strip() == "Object.create":
                    args = [c for c in _children(_field(v, "arguments")) if c.is_named() and c.kind() != "comment"]
                    if args and args[0].kind() == "identifier":
                        sources.append(_text(source, args[0], 120).strip())
        elif k == "expression_statement":
            call = _unwrap_value(next((c for c in _children(st) if c.is_named() and c.kind() != "comment"), None))
            if call is None or call.kind() != "call_expression" or not _merge_call(call):
                continue
            args = [c for c in _children(_field(call, "arguments")) if c.is_named() and c.kind() != "comment"]
            if not args or args[0].kind() != "identifier" or _text(source, args[0], 120).strip() != local:
                continue
            sources.extend(_text(source, a, 120).strip() for a in args[1:] if a.kind() == "identifier")
    if declared != 1:
        return None
    members = _literal_factory_members(source, body, local, literal, package_locals) if literal is not None else {}
    if not sources and not members:
        return None
    fact: Dict[str, Any] = {"name": _text(source, fname, 120).strip(), "sources": sources}
    if members:
        fact["members"] = members
    return fact


def _literal_factory_members(
    source: bytes, body: Any, local: str, literal: Any, package_locals: Any = frozenset(),
) -> Dict[str, Dict[str, Any]]:
    """`function fastify () { const fastify = { get: function _get () {..}, addHook, inject }; ..; return fastify }`
    -> the members whose function the object literal itself names: {member: {"fn": name, "pos": start}} for a named
    function written as the value (its declaration is scoped to its own range, starting at `pos`), {member: {"ref":
    name, "at": pos}} for a shorthand or plain identifier value (the function that name denotes at `pos`), {member:
    {"path": [binding, name], "at": pos}} for `binding.name` (a member of what an import binds). A top-level
    `o.m = <value>` statement of the factory after the literal replaces the member's value, in order
    (`fastify.ready = ready`); a `null` slot still empty when a top-level statement hands `o` to a function required
    from a package (`Avvio(fastify, ..)`) is {"library": True}: that library fills it. A member written anywhere else
    in the factory (inside a nested function, `o["m"] = ..`, `Object.defineProperty(o, "m", ..)` or a key of
    `Object.defineProperties(o, {..})`) is left out. So are computed keys, other `null` slots, anonymous functions
    and any other value."""
    out: Dict[str, Optional[Dict[str, Any]]] = {}
    nulls: set = set()
    for ch in _children(literal):
        k = ch.kind()
        if k == "shorthand_property_identifier":
            nm = _text(source, ch, 120).strip()
            out[nm] = {"ref": nm, "at": int(literal.start_byte())}
        elif k == "pair":
            key, val = _field(ch, "key"), _unwrap_value(_field(ch, "value"))
            if key is None or key.kind() != "property_identifier" or val is None:
                continue
            nm = _text(source, key, 120).strip()
            if val.kind() == "null":
                nulls.add(nm)
            else:
                out[nm] = _member_value_spec(source, val, int(literal.start_byte()))
        elif k == "method_definition" and not local:
            # `return { async paginate (q) {..} }`: extract_calls declares the method as `<factory>.paginate`,
            # scoped to its own range starting at `pos`
            key = _field(ch, "name")
            if key is not None and key.kind() == "property_identifier" \
                    and not any(c.kind() in ("get", "set") for c in _children(ch)):
                out[_text(source, key, 120).strip()] = {"method": _text(source, key, 120).strip(),
                                                         "pos": int(ch.start_byte())}
    # In order, the factory's own top-level statements after the literal: `o.m = <function>` gives the member a new
    # function; a `null` slot still empty when `o` is handed to a function required from a PACKAGE
    # (`Avvio(fastify, ..)`) is filled by that library.
    sequential: set = set()
    library: set = set()
    after_literal = False
    for st in _children(body):
        if not after_literal:
            after_literal = int(st.start_byte()) <= int(literal.start_byte()) < int(st.end_byte())
            continue
        expr = _unwrap_value(next((c for c in _children(st) if c.is_named() and c.kind() != "comment"), None)) \
            if st.kind() == "expression_statement" else None
        if expr is not None and expr.kind() == "assignment_expression":
            left = _field(expr, "left")
            obj = _field(left, "object") if left is not None and left.kind() == "member_expression" else None
            prop = _field(left, "property") if obj is not None else None
            if obj is not None and obj.kind() == "identifier" and _text(source, obj, 120).strip() == local \
                    and prop is not None and prop.kind() == "property_identifier":
                nm = _text(source, prop, 120).strip()
                out[nm] = _member_value_spec(source, _unwrap_value(_field(expr, "right")), int(st.start_byte()))
                nulls.discard(nm)
                library.discard(nm)
                sequential.add(_range_key(expr))
                continue
        if nulls and package_locals and _hands_to_package(source, st, local, package_locals):
            library |= nulls
            nulls = set()
    if not out and not library:
        return {}
    rewritten: set = set()
    stack = list(_children(body))
    while stack:  # nested functions too: a method may write a member of the object later
        node = stack.pop()
        k = node.kind()
        if k in ("assignment_expression", "augmented_assignment_expression") and _range_key(node) in sequential:
            stack.extend(_children(node))
            continue
        if k in ("assignment_expression", "augmented_assignment_expression"):
            left = _field(node, "left")
            obj = _field(left, "object") if left is not None and left.kind() in ("member_expression", "subscript_expression") else None
            if obj is not None and obj.kind() == "identifier" and _text(source, obj, 120).strip() == local:
                if left.kind() == "member_expression":
                    prop = _field(left, "property")
                    if prop is not None:
                        rewritten.add(_text(source, prop, 120).strip())
                else:
                    idx = _field(left, "index")
                    if idx is not None and idx.kind() == "string":
                        rewritten.add(_text(source, idx, 120).strip()[1:-1])
                    else:
                        right = _unwrap_value(_field(node, "right"))
                        well_known = idx is not None and idx.kind() == "member_expression" \
                            and _text(source, _field(idx, "object"), 20).strip() == "Symbol"
                        if right is not None and right.kind() in _FUNCTION_VALUE_KINDS and not well_known:
                            # `o[name] = fn`: a function under a name we cannot read, maybe any member
                            # (`o[Symbol.asyncDispose] = fn` cannot be called as `o.member()`)
                            return {}
        elif k == "call_expression":
            f = _field(node, "function")
            args = [c for c in _children(_field(node, "arguments")) if c.is_named() and c.kind() != "comment"]
            if f is not None and f.kind() == "member_expression" and args and args[0].kind() == "identifier" \
                    and _text(source, args[0], 120).strip() == local:
                what = _text(source, f, 40).strip()
                if what == "Object.defineProperty" and len(args) > 1:
                    if args[1].kind() == "string":
                        rewritten.add(_text(source, args[1], 120).strip()[1:-1])
                    else:
                        return {}  # a name we cannot read may be any member
                elif what == "Object.defineProperties" and len(args) > 1:
                    if args[1].kind() != "object":
                        return {}
                    for p in _children(args[1]):
                        pk = _field(p, "key") if p.kind() in ("pair", "method_definition") else None
                        if p.kind() == "shorthand_property_identifier":
                            rewritten.add(_text(source, p, 120).strip())
                        elif pk is not None and pk.kind() == "property_identifier":
                            rewritten.add(_text(source, pk, 120).strip())
                        elif pk is not None:
                            return {}
        stack.extend(_children(node))
    result: Dict[str, Dict[str, Any]] = {m: v for m, v in out.items() if v is not None and m not in rewritten}
    result.update({m: {"library": True} for m in library if m not in rewritten and m not in out})
    # `const { listen } = createServer(..)` directly in the factory: `listen` is what that call returned under `listen`
    destructured = _destructured_from_calls(source, body)
    for m, v in list(result.items()):
        got = destructured.get(str(v.get("ref") or ""))
        if got is not None:
            result[m] = {"returned": {"callee": got[0], "key": got[1]}, "at": v["at"]}
    return result


def _destructured_from_calls(source: bytes, body: Any) -> Dict[str, Tuple[str, str]]:
    """Names a top-level `const { a, b: c } = f(..)` of `body` binds -> (f, the key they were taken from); `f` a plain
    name. A name destructured twice, or also declared otherwise at the top level, is left out."""
    out: Dict[str, Tuple[str, str]] = {}
    seen: Dict[str, int] = {}
    for st in _children(body):
        if st.kind() not in ("lexical_declaration", "variable_declaration"):
            continue
        for d in _children(st):
            if d.kind() != "variable_declarator":
                continue
            pat, val = _field(d, "name"), _unwrap_value(_field(d, "value"))
            if pat is not None and pat.kind() == "identifier":
                nm = _text(source, pat, 120).strip()
                seen[nm] = seen.get(nm, 0) + 1
                continue
            fn = _field(val, "function") if val is not None and val.kind() == "call_expression" else None
            if pat is None or pat.kind() != "object_pattern" or fn is None or fn.kind() != "identifier":
                continue
            callee = _text(source, fn, 120).strip()
            for p in _children(pat):
                if p.kind() == "shorthand_property_identifier_pattern":
                    nm = _text(source, p, 120).strip()
                    out[nm] = (callee, nm)
                elif p.kind() == "pair_pattern":
                    key, value = _field(p, "key"), _field(p, "value")
                    if key is None or value is None or key.kind() != "property_identifier" or value.kind() != "identifier":
                        continue
                    nm = _text(source, value, 120).strip()
                    out[nm] = (callee, _text(source, key, 120).strip())
                else:
                    continue
                seen[nm] = seen.get(nm, 0) + 1
    return {nm: v for nm, v in out.items() if seen.get(nm) == 1}


def _member_value_spec(source: bytes, val: Any, at: int) -> Optional[Dict[str, Any]]:
    """What an object member's value names: {"fn", "pos"} for a named function written there, {"ref", "at"} for an
    identifier (the function it denotes at `at`), {"path", "at"} for `binding.name`; None for anything else."""
    if val is None:
        return None
    k = val.kind()
    if k == "identifier":
        return {"ref": _text(source, val, 120).strip(), "at": at}
    if k == "member_expression":
        # `decorate: decorator.add`: a member of what an import binds (resolved like `decorator.add()`)
        obj, prop = _field(val, "object"), _field(val, "property")
        if obj is not None and obj.kind() == "identifier" and prop is not None and prop.kind() == "property_identifier":
            return {"path": [_text(source, obj, 120).strip(), _text(source, prop, 120).strip()], "at": at}
        return None
    if k in ("function_expression", "function"):
        fn_name = _field(val, "name")
        if fn_name is not None:
            return {"fn": _text(source, fn_name, 120).strip(), "pos": int(val.start_byte())}
    return None


def _range_key(node: Any) -> Tuple[int, int, str]:
    return int(node.start_byte()), int(node.end_byte()), node.kind()


def _hands_to_package(source: bytes, st: Any, local: str, package_locals: Any) -> bool:
    """A call or `new` in statement `st` (not inside a nested function) of a name required from a package, with the
    plain local `local` among its arguments: `const avvio = Avvio(fastify, {..})`."""
    stack = [st]
    while stack:
        node = stack.pop()
        k = node.kind()
        if k in _FUNCTION_SCOPE_KINDS:
            continue
        if k in ("call_expression", "new_expression"):
            f = _field(node, "function") if k == "call_expression" else _field(node, "constructor")
            args = [c for c in _children(_field(node, "arguments")) if c.is_named() and c.kind() != "comment"]
            if f is not None and f.kind() == "identifier" and _text(source, f, 120).strip() in package_locals \
                    and any(a.kind() == "identifier" and _text(source, a, 120).strip() == local for a in args):
                return True
        stack.extend(_children(node))
    return False


def _returns_closure(source: bytes, fn: Any) -> bool:
    """Fork patch 0136: every value `fn` returns is a function created in `fn`: an arrow / function expression, or
    a name its own body binds to one (`const inner = (..) => ..; return inner;`, a nested `function inner`). An
    expression-bodied arrow counts when that expression is a function. No return, a bare `return`, or any other
    returned value: False."""
    body = _field(fn, "body")
    if body is None:
        return False
    if body.kind() != "statement_block":
        v = _unwrap_value(body)
        return v is not None and v.kind() in _FUNCTION_VALUE_KINDS
    local_fns = set()
    for st in _children(body):
        k = st.kind()
        if k in ("function_declaration", "generator_function_declaration"):
            n = _field(st, "name")
            if n is not None:
                local_fns.add(_text(source, n, 120).strip())
        elif k == "lexical_declaration":
            first = st.child(0)
            if first is None or first.kind() != "const":
                continue
            for d in _children(st):
                if d.kind() != "variable_declarator":
                    continue
                n, v = _field(d, "name"), _unwrap_value(_field(d, "value"))
                if n is not None and n.kind() == "identifier" and v is not None and v.kind() in _FUNCTION_VALUE_KINDS:
                    local_fns.add(_text(source, n, 120).strip())
    returns = []
    stack = list(_children(body))
    while stack:
        node = stack.pop()
        k = node.kind()
        if k in _FUNCTION_VALUE_KINDS or k in ("function_declaration", "generator_function_declaration",
                                               "method_definition") or k in _CLASS_KINDS:
            continue
        if k == "return_statement":
            returns.append(node)
            continue
        stack.extend(_children(node))
    if not returns:
        return False
    for r in returns:
        v = _unwrap_value(next((c for c in _children(r) if c.is_named() and c.kind() != "comment"), None))
        if v is None:
            return False
        if v.kind() in _FUNCTION_VALUE_KINDS:
            continue
        if v.kind() == "identifier" and _text(source, v, 120).strip() in local_fns:
            continue
        return False
    return True


def _alias_path(source: bytes, value: Any) -> Optional[List[str]]:
    """Fork patch 0132: the value of a declarator when it is a plain identifier (`["y"]`) or one property of an
    identifier (`["Owner", "member"]`); None for anything else (a call, a literal, a longer path, `a?.b`)."""
    if value is None:
        return None
    if value.kind() == "identifier":
        t = _text(source, value, 120).strip()
        return [t] if t else None
    if value.kind() == "member_expression":
        obj, prop = _field(value, "object"), _field(value, "property")
        if (obj is None or prop is None or obj.kind() != "identifier" or prop.kind() != "property_identifier"
                or any(c.kind() == "optional_chain" for c in _children(value))):
            return None
        a, b = _text(source, obj, 120).strip(), _text(source, prop, 120).strip()
        return [a, b] if a and b else None
    return None
