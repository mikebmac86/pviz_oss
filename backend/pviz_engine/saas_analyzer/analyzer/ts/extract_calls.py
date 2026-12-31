# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ts/extract_calls.py
from __future__ import annotations

"""
General call_expression walk for TypeScript/JavaScript (PVIZ-005 PASS-9 /
PVIZ-039).

Builds parallel evidence lists from a single tree-sitter AST: declared
callables (`decls`), call sites with caller identity (`calls`) and, since
PVIZ-049 (PASS-64), the lexical scope of every declaration. This module only
extracts syntax-level facts; resolution happens downstream in
`ts_js_call_graph.py`.

Lexical scope (PVIZ-049, PASS-64): every call carries its byte offset
`pos`; every function/class declaration that is NOT at module scope carries
the byte range of the scope its name is bound in (`scope_start`/
`scope_end`: the enclosing block for function declarations, `let`/`const`
and classes, the enclosing function for `var`, the expression itself for a
named function/class expression). Non-callable local bindings that can
shadow a callable name (parameters, non-function `let`/`const`/`var`
declarators, catch parameters, for-in/of variables) are reported through
`lexical_bindings_out`. Module-scope declarations carry no range (visible
everywhere in the file).

Caller identity rules:
  - function declarations, named function expressions and arrow /
    anonymous function expressions assigned directly to a variable
    (`const f = () => ...`) get a durable name. A declaration nested in
    another durable callable is qualified by that callable's identity
    (`outer.helper`, `C.m.helper`). PVIZ-204 (PASS-75): every
    identity-less callback (anonymous function / arrow / generator
    expression, object-literal or anonymous-class method inside a durable
    callable) is its own qualification scope `<anonymous#N>`, numbered in
    source order among the anonymous scopes of the same enclosing path
    (mirroring Go's `<closure#N>`): two callbacks that each declare
    `helper` give `<anonymous#1>.helper` and `<anonymous#2>.helper`
    (`outer.<anonymous#1>.helper` inside a durable `outer`). The scope only
    qualifies declarations and classes; the callback's own calls are still
    attributed to the enclosing durable callable.
    PVIZ-221 (PASS-83): with no enclosing durable callable, an
    object-literal method / anonymous-class method is its own owner-less
    caller `<object#N>.<name>` / `<class#N>.<name>`, N numbering the
    module-scope object literals / anonymous classes (per prefix) in source
    order, so two module-level objects with a same-named method never share
    a caller or the qualification path of their nested declarations.
    PVIZ-241 (PASS-92), documented trade-off: N is a source-ORDER position,
    so inserting an earlier module-scope object literal / anonymous class
    renumbers every later one (the `<anonymous#N>` rule, P75-OBS-6); a
    content-derived name would survive edits but collide for identical
    bodies. Ids are stable for an unchanged file only.
  - class methods / callable class fields get (method name, enclosing
    class). A class declared inside a durable callable has the
    scope-qualified owner `outer.Local`. Static members carry
    `caller_is_static` / `is_static`; their symbol identity is
    `Class.<static>.m` (PVIZ-113, PASS-64).
  - anything else (object-literal properties, member-expression
    assignment, bare callback arguments, IIFEs) has no durable identity of
    its own: its calls are attributed to the nearest enclosing durable
    callable (Go's documented closure-body simplification, PVIZ-045
    analogue -- the callee is unaffected, only the caller side is
    coarsened). A call with no durable enclosing callable at all
    (top-level script/module code) is dropped.
  - decorator expressions (PVIZ-193, PASS-64) are evaluated where the
    decorated class is defined, so in both grammars their calls belong to
    the class's enclosing durable callable, or, at module scope, to the
    synthetic `<decorator>.<Class>` caller -- never to the decorated
    member.
  - `extends` expressions (PVIZ-206, PASS-75) are evaluated where the class
    is defined too: their calls (`class C extends mixin(f()) {}`) belong to
    the enclosing durable callable or, at module scope, to the synthetic
    `<extends>.<Class>` caller (`<extends>.<anonymous#N>` for an unnamed
    class). The expression itself is never an inheritance proof (the
    class's `extends` spec stays "other").

Receiver kinds captured on each call record mirror the Kotlin/Java
convention for symmetry: none | this | super | simple_name | other.
"""

from typing import Any, Dict, List, Optional, Set, Tuple

from analyzer_store.call_graph_types import ts_js_member_name
from analyzer.ts.extract_call_sites import fill_anonymous, site_record
from analyzer.ts.extract_components import cjs_export_record, default_export_record, fill_default_anonymous, jsx_record, template_record

_ANON_CALLABLE_KINDS = ("arrow_function", "function_expression", "generator_function")
# Fork patch 0137: expression wrappers that do not change the value
_VALUE_WRAPPER_KINDS = ("as_expression", "satisfies_expression", "parenthesized_expression", "non_null_expression")
# PVIZ-049 (PASS-64): synthetic path prefixes (never declarations).
_DECORATOR_SCOPE_PREFIX = "<decorator>"
# PVIZ-206 (PASS-75): module-scope caller of calls in an `extends` clause.
_EXTENDS_SCOPE_PREFIX = "<extends>"
_ANON_CLASS_SCOPE_PREFIX = "<class>"
# Byte range (start, end) of a lexical scope; None = module scope.
_Range = Optional[Tuple[int, int]]


def _text(source: bytes, node: Any) -> str:
    return source[node.start_byte():node.end_byte()].decode("utf-8", errors="replace")


def _children(node: Any) -> List[Any]:
    if node is None:
        return []
    return [node.child(i) for i in range(node.child_count())]


def _field(node: Any, name: str) -> Optional[Any]:
    if node is None or not hasattr(node, "child_by_field_name"):
        return None
    return node.child_by_field_name(name)


def _simple_name_text(source: bytes, node: Optional[Any]) -> Optional[str]:
    if node is None:
        return None
    if node.kind() in ("identifier", "property_identifier", "type_identifier", "private_property_identifier"):
        txt = _text(source, node).strip()
        return txt or None
    return None


def _unwrap_parens(node: Optional[Any]) -> Optional[Any]:
    """`((x))` -> `x`; `await` is NOT unwrapped (`await new C()` is not a C instance in general)."""
    for _ in range(8):
        if node is None or node.kind() != "parenthesized_expression":
            return node
        node = next((c for c in _children(node) if c.is_named() and c.kind() != "comment"), None)
    return node


def _range(node: Any) -> Tuple[int, int]:
    return int(node.start_byte()), int(node.end_byte())


def _same_node(a: Any, b: Any) -> bool:
    """tree-sitter-language-pack returns a fresh wrapper per accessor call,
    so `is` never matches two handles of one node; compare kind + span."""
    if a is None or b is None:
        return False
    return a.kind() == b.kind() and _range(a) == _range(b)


def _join(path: Optional[str], name: str) -> str:
    return f"{path}.{name}" if path else name


def _pattern_names(source: bytes, node: Any) -> List[str]:
    """PVIZ-049 (PASS-64): names bound by one parameter / declarator /
    catch / for-in binding pattern. Default values, keys and type
    annotations are skipped; over-collection only adds shadowing (fewer
    edges), never an edge."""
    if node is None:
        return []
    k = node.kind()
    if k in ("identifier", "shorthand_property_identifier_pattern"):
        nm = _text(source, node).strip()
        return [nm] if nm else []
    if k in ("required_parameter", "optional_parameter"):
        return _pattern_names(source, _field(node, "pattern"))
    if k in ("assignment_pattern", "object_assignment_pattern"):
        return _pattern_names(source, _field(node, "left"))
    if k == "pair_pattern":
        return _pattern_names(source, _field(node, "value"))
    if k in ("object_pattern", "array_pattern", "rest_pattern"):
        out: List[str] = []
        for ch in _children(node):
            out += _pattern_names(source, ch)
        return out
    return []


def _line_of(node: Any) -> Optional[int]:
    try:
        return int(node.start_position().row) + 1
    except Exception:
        return None


def _count_params(node: Any) -> Tuple[int, bool, int]:
    """(declared parameter count, has a rest parameter, required count).

    CR01-A: optional (`p?`), defaulted (`p = v`) and rest parameters are not
    required, so a call may pass fewer arguments than declared. A TS `this`
    parameter is a type annotation, not an argument slot, and comments are not
    parameters. A TS rest parameter is a `required_parameter` whose pattern is
    a `rest_pattern`, so it is recognised through the pattern, not the kind."""
    if node is None:
        return 0, False, 0
    count = 0
    required = 0
    is_vararg = False
    for ch in _children(node):
        k = ch.kind()
        if k in ("(", ")", ",", "comment"):
            continue
        pattern = _field(ch, "pattern") if k in ("required_parameter", "optional_parameter") else None
        pk = pattern.kind() if pattern is not None else ""
        if pk == "this":
            continue
        count += 1
        if "rest" in k or pk == "rest_pattern":
            is_vararg = True
        elif k == "optional_parameter" or k == "assignment_pattern" or (
            k == "required_parameter" and _field(ch, "value") is not None
        ):
            pass
        else:
            required += 1
    return count, is_vararg, required


def _params_of_callable(node: Any) -> Tuple[int, bool, int]:
    params = _field(node, "parameters")
    if params is not None:
        return _count_params(params)
    if _field(node, "parameter") is not None:
        return 1, False, 1
    return 0, False, 0


# Fork patch 0122: the caller of module-scope code (symbol `<file>#<file>`, as in the Python call graph).
MODULE_SCOPE_CALLER = "<file>"


class _Ctx:
    __slots__ = ("caller_name", "owner_class", "is_static", "this_rebound", "path", "deco", "block", "fn")

    def __init__(
        self,
        caller_name: Optional[str],
        owner_class: Optional[str],
        *,
        is_static: bool = False,
        this_rebound: bool = False,
        path: Optional[str] = None,
        deco: Optional["_Ctx"] = None,
        block: _Range = None,
        fn: _Range = None,
    ) -> None:
        self.caller_name = caller_name
        self.owner_class = owner_class
        # PVIZ-064 (PASS-34): True inside a `static` method/field initializer,
        # where `this`/`super` denote the class constructor, not an instance.
        self.is_static = is_static
        # PVIZ-064 (PASS-34): True inside a non-arrow function expression with
        # no durable identity of its own (e.g. `arr.forEach(function () {...})`)
        # -- its `this` is call-site bound, so it is NOT the enclosing class's
        # instance and a `this.m()` there must never resolve against it.
        self.this_rebound = this_rebound
        # PVIZ-049 (PASS-64): qualified identity of the nearest durable
        # callable (the part after '#' in its symbol id); declarations nested
        # in it are qualified by it. None outside any durable callable.
        self.path = path
        # PVIZ-193 (PASS-64): the context decorator expressions written here
        # are evaluated in (set inside class bodies / members).
        self.deco = deco
        # PVIZ-049 (PASS-64): nearest enclosing block scope / function scope
        # (byte ranges); None = module scope.
        self.block = block
        self.fn = fn

    def derive(
        self, caller_name: Optional[str], owner_class: Optional[str], *,
        is_static: bool = False, this_rebound: bool = False,
        path: Optional[str] = None, deco: Optional["_Ctx"] = None,
    ) -> "_Ctx":
        """A new caller identity at the same lexical position."""
        return _Ctx(
            caller_name, owner_class, is_static=is_static, this_rebound=this_rebound,
            path=path, deco=deco, block=self.block, fn=self.fn,
        )

    def scoped(self, *, block: _Range = None, fn: _Range = None) -> "_Ctx":
        """The same caller identity inside a new block / function scope."""
        return _Ctx(
            self.caller_name, self.owner_class, is_static=self.is_static,
            this_rebound=self.this_rebound, path=self.path, deco=self.deco,
            block=block if block is not None else self.block,
            fn=fn if fn is not None else self.fn,
        )


def _has_static_token(member_node: Any) -> bool:
    """PVIZ-064 (PASS-34): True iff a class member carries the grammar's own
    `static` modifier token (tree-sitter exposes it as a direct child of
    method_definition / field_definition / public_field_definition /
    method_signature), never inferred from the member's name text."""
    for ch in _children(member_node):
        k = ch.kind()
        if k == "static":
            return True
        if k in ("property_identifier", "private_property_identifier", "formal_parameters", "statement_block"):
            break
    return False


# PVIZ-048 (PASS-34): class-body member kinds that declare a member name
# WITHOUT producing a callable decl. A child class member of one of these
# kinds shadows a same-named inherited method (an own instance field always
# wins over a prototype method at runtime; an abstract/overload signature
# means the nearest declaration is not a concrete body), so inherited-member
# lookup must stop there rather than skip past it to an ancestor.
_SIGNATURE_MEMBER_KINDS = ("abstract_method_signature", "method_signature")
_FIELD_MEMBER_KINDS = ("field_definition", "public_field_definition")
# PVIZ-115 (PASS-52): caller-name prefix for an object-literal method with no
# enclosing callable. Never a decl / callee identity.
_OBJECT_SCOPE_PREFIX = "<object>"


def _class_extends_spec(class_node: Any, source: bytes) -> Optional[Dict[str, Any]]:
    """PVIZ-048 (PASS-34): the syntactic shape of a class's `extends` target.

    JS grammar: class_heritage -> `extends` <expr>; TS grammar:
    class_heritage -> extends_clause -> `extends` <expr> [type_arguments].
    Returns None when there is no `extends`; otherwise
      {"kind": "identifier", "name": N}            -- `extends Base`
      {"kind": "member", "qualifier": Q, "name": N} -- `extends ns.Base`
      {"kind": "other"}                           -- mixin call, computed, ...
    Only identity-bearing syntax is reported; resolution to a concrete class
    happens in ts_js_call_graph.py against same-file/import evidence."""
    heritage = None
    for ch in _children(class_node):
        if ch.kind() == "class_heritage":
            heritage = ch
            break
    if heritage is None:
        return None
    holder = heritage
    for ch in _children(heritage):
        if ch.kind() == "extends_clause":
            holder = ch
            break
    seen_extends = False
    for ch in _children(holder):
        k = ch.kind()
        if k == "extends":
            seen_extends = True
            continue
        if not seen_extends:
            continue
        if k in ("identifier", "type_identifier"):
            name = _simple_name_text(source, ch)
            return {"kind": "identifier", "name": name} if name else {"kind": "other"}
        if k == "member_expression":
            obj = _field(ch, "object")
            prop = _field(ch, "property")
            qualifier = _simple_name_text(source, obj) if obj is not None and obj.kind() == "identifier" else None
            name = _simple_name_text(source, prop)
            if qualifier and name:
                return {"kind": "member", "qualifier": qualifier, "name": name}
        # PVIZ-205/206 (PASS-75): the raw text, for auditability only.
        return {"kind": "other", "text": " ".join(_text(source, ch).split())[:120]}
    return None


def _heritage_type_spec(node: Any, source: bytes) -> Dict[str, Any]:
    """PVIZ-205 (PASS-75): identity-bearing shape of one `implements`
    entry: `I` / `I<T>` -> identifier, `ns.I` / `ns.I<T>` -> member,
    anything else -> other."""
    k = node.kind()
    if k == "generic_type":
        inner = _field(node, "name")
        if inner is None:
            inner = next((c for c in _children(node) if c.kind() in ("type_identifier", "nested_type_identifier")), None)
        return _heritage_type_spec(inner, source) if inner is not None else {"kind": "other"}
    if k in ("type_identifier", "identifier"):
        name = _simple_name_text(source, node)
        return {"kind": "identifier", "name": name} if name else {"kind": "other"}
    if k == "nested_type_identifier":
        parts = [c for c in _children(node) if c.kind() != "."]
        if len(parts) == 2 and parts[0].kind() == "identifier":
            qualifier = _simple_name_text(source, parts[0])
            name = _simple_name_text(source, parts[1])
            if qualifier and name:
                return {"kind": "member", "qualifier": qualifier, "name": name}
    return {"kind": "other"}


def _type_params_in_scope(node: Any, source: bytes) -> Set[str]:
    """PVIZ-241 (PASS-92): names of the type parameters declared by `node`
    and its ancestors (`<T>` of functions, methods, classes, interfaces,
    type aliases) -- a type written with one of them is no type name."""
    out: Set[str] = set()
    cur = node
    for _ in range(256):
        if cur is None:
            break
        tps = _field(cur, "type_parameters")
        for tp in _children(tps):
            if tp.kind() == "type_parameter":
                nm = _simple_name_text(source, _field(tp, "name"))
                if nm:
                    out.add(nm)
        cur = cur.parent() if hasattr(cur, "parent") else None
    return out


def _annotation_type_spec(annotated: Any, source: bytes) -> Optional[Dict[str, Any]]:
    """PVIZ-241 (PASS-92): the identity-bearing type of a parameter /
    declarator annotation (`x: I`, `x: ns.I<T>`) as a heritage-type spec
    plus `pos` (where the type is written), or None (no annotation, any
    other type shape, or a type parameter in scope)."""
    ann = _field(annotated, "type")
    if ann is None or ann.kind() != "type_annotation":
        return None
    tnode = next((c for c in _children(ann) if c.is_named() and c.kind() != "comment"), None)
    if tnode is None:
        return None
    spec = _heritage_type_spec(tnode, source)
    head = spec.get("qualifier") if spec.get("kind") == "member" else spec.get("name")
    if spec.get("kind") not in ("identifier", "member") or not head:
        return None
    if head in _type_params_in_scope(annotated, source):
        return None
    return dict(spec, pos=int(tnode.start_byte()))


def _array_element_type_spec(annotated: Any, source: bytes) -> Optional[Dict[str, Any]]:
    """Accuracy overhaul (TS, 2026-12-11): the identity-bearing ELEMENT type of an array annotation -- `x: E[]`,
    `x: readonly E[]`, `x: Array<E>` / `ReadonlyArray<E>` -- as a heritage-type spec plus `pos`, like
    _annotation_type_spec; None for any other shape (a union, a tuple, a type parameter in scope)."""
    ann = _field(annotated, "type")
    if ann is None or ann.kind() != "type_annotation":
        return None
    tnode = next((c for c in _children(ann) if c.is_named() and c.kind() != "comment"), None)
    if tnode is not None and tnode.kind() == "readonly_type":
        tnode = next((c for c in _children(tnode) if c.is_named() and c.kind() != "comment"), None)
    elem = None
    if tnode is not None and tnode.kind() == "array_type":
        elem = next((c for c in _children(tnode) if c.is_named() and c.kind() != "comment"), None)
    elif tnode is not None and tnode.kind() == "generic_type":
        head, targs = _field(tnode, "name"), _field(tnode, "type_arguments")
        args = [c for c in _children(targs) if c.is_named() and c.kind() != "comment"] if targs is not None else []
        if head is not None and _text(source, head).strip() in ("Array", "ReadonlyArray") and len(args) == 1:
            elem = args[0]
    if elem is None or elem.kind() not in ("type_identifier", "nested_type_identifier", "generic_type"):
        return None
    spec = _heritage_type_spec(elem, source)
    head = spec.get("qualifier") if spec.get("kind") == "member" else spec.get("name")
    if spec.get("kind") not in ("identifier", "member") or not head:
        return None
    if head in _type_params_in_scope(annotated, source):
        return None
    return dict(spec, pos=int(elem.start_byte()))


_PRIMITIVE_LIB = {"string": "String", "number": "Number", "boolean": "Boolean", "bigint": "BigInt"}


def _lib_annotation_type(annotated: Any, source: bytes) -> Optional[str]:
    """Accuracy overhaul (TS): the TypeScript lib interface a parameter / declarator annotation names when it is not an
    identity-bearing type: `string` -> String, `T[]` / a tuple -> Array, `readonly T[]` -> ReadonlyArray, and the same with
    `| null` / `| undefined` (or `?`) around it; also a lone generic or plain type name inside such a union (`Map<K, V> | undefined`
    -> Map). The resolver keeps it only when the name is a global lib interface. None for any other shape."""
    ann = _field(annotated, "type")
    if ann is None or ann.kind() != "type_annotation":
        return None
    tnode = next((c for c in _children(ann) if c.is_named() and c.kind() != "comment"), None)
    union_member = False
    if tnode is not None and tnode.kind() == "union_type":
        parts: List[Any] = []
        todo = [tnode]
        while todo:
            n = todo.pop()
            for c in _children(n):
                if not c.is_named() or c.kind() == "comment":
                    continue
                if c.kind() == "union_type":
                    todo.append(c)
                elif _text(source, c).strip() not in ("null", "undefined"):
                    parts.append(c)
        tnode, union_member = (parts[0], True) if len(parts) == 1 else (None, False)
    if tnode is None:
        return None
    kind = tnode.kind()
    if kind == "predefined_type":
        return _PRIMITIVE_LIB.get(_text(source, tnode).strip())
    if kind in ("array_type", "tuple_type"):
        return "Array"
    if kind == "readonly_type":
        inner = next((c for c in _children(tnode) if c.is_named()), None)
        return "ReadonlyArray" if inner is not None and inner.kind() in ("array_type", "tuple_type") else None
    if union_member and kind in ("type_identifier", "generic_type"):
        head = _field(tnode, "name") if kind == "generic_type" else tnode
        if head is not None and head.kind() == "type_identifier":
            nm = _text(source, head).strip()
            return None if nm in _type_params_in_scope(annotated, source) else nm
    return None


def _literal_lib_type(value: Any) -> Optional[str]:
    """`[..]` -> Array, `".."` / `` `..` `` -> String (accuracy overhaul, TS)."""
    if value is None:
        return None
    return {"array": "Array", "string": "String", "template_string": "String"}.get(value.kind())


def _return_type_spec(fn_node: Any, source: bytes) -> Any:
    """Fork patch 0141: the DECLARED return type of a function / method / method signature: "this" for `: this`, the
    identity-bearing spec (+ `pos`) for `: T` / `: ns.T<U>`, else None (no annotation, a union / function / literal
    type, a type parameter in scope, `asserts` / type predicates)."""
    ann = _field(fn_node, "return_type")
    if ann is None or ann.kind() != "type_annotation":
        return None
    tnode = next((c for c in _children(ann) if c.is_named() and c.kind() != "comment"), None)
    if tnode is None:
        return None
    if tnode.kind() == "this_type":
        return "this"
    spec = _heritage_type_spec(tnode, source)
    head = spec.get("qualifier") if spec.get("kind") == "member" else spec.get("name")
    if spec.get("kind") not in ("identifier", "member") or not head:
        return None
    if head in _type_params_in_scope(fn_node, source):
        return None
    return dict(spec, pos=int(tnode.start_byte()))


def _same_return_spec(a: Any, b: Any) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return all(a.get(k) == b.get(k) for k in ("kind", "name", "qualifier"))
    return a == b


def _overload_return_spec(fn_node: Any, source: bytes) -> Any:
    """Fork patch 0143: an implementation WITHOUT a return annotation whose overload signatures (the
    `function_signature` / `method_signature` nodes of the same name beside it) all declare ONE return type:

        export function literal<T extends A>(value: T): ZodLiteral<T>;
        export function literal<T extends B>(value: T): ZodLiteral<T[number]>;
        export function literal(value: any) { .. }

    Returns that type ("this" | spec), else None (no signature, one without a type, two different types)."""
    kind = fn_node.kind()
    if kind in ("function_declaration", "generator_function_declaration"):
        sig_kind = "function_signature"
    elif kind == "method_definition":
        sig_kind = "method_signature"
    else:
        return None
    if _field(fn_node, "return_type") is not None:
        return None
    name = _simple_name_text(source, _field(fn_node, "name"))
    container = fn_node.parent()
    if container is not None and container.kind() == "export_statement":
        container = container.parent()
    if not name or container is None:
        return None
    found: List[Any] = []
    for ch in _children(container):
        c = ch
        if c.kind() == "export_statement":
            c = _field(c, "declaration") or next((x for x in _children(c) if x.kind() == sig_kind), None)
            if c is None:
                continue
        if c.kind() != sig_kind or _simple_name_text(source, _field(c, "name")) != name:
            continue
        ret = _return_type_spec(c, source)
        if ret is None:
            return None
        found.append(ret)
    if not found or any(not _same_return_spec(found[0], r) for r in found[1:]):
        return None
    return found[0]


_OWN_SCOPE_BREAKERS = (
    "function_declaration", "generator_function_declaration", "function_expression", "function",
    "generator_function", "arrow_function", "method_definition", "class_declaration", "class",
    "abstract_class_declaration",
)


def _this_return_members(fn_node: Any, source: bytes) -> Optional[List[str]]:
    """Fork patch 0143: a method body in which EVERY `return` of its own scope returns `this` or `this.m(..)`:
    ["this", "m", ..] (sorted, distinct). None when there is no return, a bare `return;`, or any other value. The
    method then returns its receiver, or whatever `m` returns on that receiver."""
    body = _field(fn_node, "body")
    if body is None or body.kind() != "statement_block":
        return None
    out: Set[str] = set()
    stack = [c for c in _children(body)]
    seen_return = False
    while stack:
        node = stack.pop()
        k = node.kind()
        if k in _OWN_SCOPE_BREAKERS:
            continue
        if k == "return_statement":
            seen_return = True
            value = next((c for c in _children(node) if c.is_named() and c.kind() != "comment"), None)
            for _ in range(6):
                if value is None or value.kind() not in _VALUE_WRAPPER_KINDS:
                    break
                value = next((c for c in _children(value) if c.is_named() and c.kind() != "comment"), None)
            if value is None:
                return None
            if value.kind() == "this":
                out.add("this")
                continue
            fn = _field(value, "function") if value.kind() == "call_expression" else None
            obj = _field(fn, "object") if fn is not None and fn.kind() == "member_expression" else None
            prop = _field(fn, "property") if obj is not None else None
            if obj is None or obj.kind() != "this" or prop is None or prop.kind() != "property_identifier":
                return None
            out.add(_text(source, prop).strip())
            continue
        stack.extend(_children(node))
    return sorted(out) if seen_return and out else None


def _returns_of_typeof(source: bytes, generic: Any) -> str:
    """`ReturnType<typeof f>` -> "f"; "" for any other generic type."""
    name = _field(generic, "name")
    if name is None or _text(source, name).strip() != "ReturnType":
        return ""
    args = next((c for c in _children(generic) if c.kind() == "type_arguments"), None)
    targs = [c for c in _children(args) if c.is_named() and c.kind() != "comment"] if args is not None else []
    if len(targs) != 1 or targs[0].kind() != "type_query":
        return ""
    target = next((x for x in _children(targs[0]) if x.is_named() and x.kind() != "comment"), None)
    return _simple_name_text(source, target) or "" if target is not None and target.kind() == "identifier" else ""


def _augmented_module(source: bytes, iface: Any) -> str:
    """The package an interface augments: "fastify" for an interface written directly in the body of
    `declare module 'fastify' {..}` (optionally `export`ed); "" otherwise (a relative module name included)."""
    cur = iface.parent()
    if cur is not None and cur.kind() == "export_statement":
        cur = cur.parent()
    mod = cur.parent() if cur is not None and cur.kind() == "statement_block" else None
    if mod is None or mod.kind() != "module":
        return ""
    name = _field(mod, "name")
    if name is None or name.kind() != "string":
        return ""
    frag = [c for c in _children(name) if c.kind() == "string_fragment"]
    spec = _text(source, frag[0]).strip() if len(frag) == 1 else ""
    return "" if not spec or spec.startswith((".", "/")) else spec


def _interface_member_records(source: bytes, body: Any) -> List[Dict[str, Any]]:
    """The members of an interface body; a method signature carries its declared return type (patch 0141)."""
    out: List[Dict[str, Any]] = []
    for c in _children(body):
        if c.kind() not in ("method_signature", "property_signature"):
            continue
        nm = _simple_name_text(source, _field(c, "name"))
        if not nm:
            continue
        rec: Dict[str, Any] = {"name": nm, "kind": "method" if c.kind() == "method_signature" else "field"}
        if c.kind() == "method_signature":
            ret = _return_type_spec(c, source)
            if ret is not None:
                rec["returns"] = ret
        else:
            # `login: typeof login` -- the member is that value (module augmentation of a package's interface)
            ann = _field(c, "type")
            tnode = next((x for x in _children(ann) if x.is_named() and x.kind() != "comment"), None) \
                if ann is not None and ann.kind() == "type_annotation" else None
            if tnode is not None and tnode.kind() == "function_type":
                # accuracy overhaul (DYNAMIC): `rand: () => number` -- the member holds a function value
                rec["fn_valued"] = True
            if tnode is not None and tnode.kind() == "type_query":
                target = next((x for x in _children(tnode) if x.is_named() and x.kind() != "comment"), None)
                if target is not None and target.kind() == "identifier":
                    rec["typeof"] = _simple_name_text(source, target)
            elif tnode is not None and tnode.kind() == "generic_type" and _returns_of_typeof(source, tnode):
                # `repo: ReturnType<typeof createRepository>` -- what that function returns
                rec["returns_of"] = _returns_of_typeof(source, tnode)
            elif tnode is not None and tnode.kind() in ("type_identifier", "generic_type"):
                # `knex: Knex` -- the member's declared type, by name (a package's type: a library value)
                head = tnode if tnode.kind() == "type_identifier" else _field(tnode, "name")
                if head is not None and head.kind() == "type_identifier":
                    rec["type_name"] = _text(source, head).strip()
        out.append(rec)
    return out


def _class_implements_specs(class_node: Any, source: bytes) -> List[Dict[str, Any]]:
    """PVIZ-205 (PASS-75): the class's OWN `implements` entries (TS
    grammar only; the JS grammar has no implements clause), in source
    order."""
    heritage = next((ch for ch in _children(class_node) if ch.kind() == "class_heritage"), None)
    clause = next((ch for ch in _children(heritage) if ch.kind() == "implements_clause"), None)
    return [
        _heritage_type_spec(ch, source) for ch in _children(clause)
        if ch.is_named() and ch.kind() != "comment"
    ]


_STMT_PUNCTUATION = ("{", "}")


def _stmt_children(block: Any) -> List[Any]:
    if block is None:
        return []
    return [c for c in _children(block) if c.kind() not in _STMT_PUNCTUATION]


def _new_expression_type(node: Any, source: bytes) -> Optional[Tuple[str, Optional[str]]]:
    """`new Foo(...)` -> ("Foo", None); `new ns.Foo(...)` -> ("Foo", "ns").
    Anything else (computed/complex constructor expression) -> None --
    never a guess."""
    if node is None or node.kind() != "new_expression":
        return None
    ctor = _field(node, "constructor")
    if ctor is None:
        return None
    if ctor.kind() == "identifier":
        name = _simple_name_text(source, ctor)
        return (name, None) if name else None
    if ctor.kind() == "member_expression":
        obj = _field(ctor, "object")
        prop = _field(ctor, "property")
        if obj is not None and obj.kind() == "identifier":
            name = _simple_name_text(source, prop)
            qualifier = _simple_name_text(source, obj)
            return (name, qualifier) if name else None
    return None


def _return_expr(return_stmt: Any) -> Optional[Any]:
    for ch in _children(return_stmt):
        if ch.kind() not in ("return", ";"):
            return ch
    return None


def _single_lexical_binding(stmt: Any) -> Optional[Tuple[str, Any]]:
    """`const`/`let x = <expr>;` with exactly one declarator -> (name, expr).
    `var` is accepted too (same bounded shape); anything else (destructuring,
    multiple declarators, no initializer) -> None."""
    if stmt is None or stmt.kind() not in ("lexical_declaration", "variable_declaration"):
        return None
    declarators = [c for c in _children(stmt) if c.kind() == "variable_declarator"]
    if len(declarators) != 1:
        return None
    decl = declarators[0]
    name_node = _field(decl, "name")
    value_node = _field(decl, "value")
    if name_node is None or value_node is None or name_node.kind() != "identifier":
        return None
    return name_node, value_node


# PVIZ-070 (PASS-65): nested function/class bodies are separate return scopes.
_PRODUCER_SCOPE_KINDS = frozenset((
    "function_declaration", "generator_function_declaration", "function_expression", "function",
    "generator_function", "arrow_function", "method_definition", "class_declaration",
    "abstract_class_declaration", "class",
))
_PRODUCER_TRANSPARENT_KINDS = ("as_expression", "satisfies_expression", "non_null_expression")
_PRODUCER_MAX_DEPTH = 64


def _code_children(node: Any) -> List[Any]:
    """Statement children of a block, minus braces and comments."""
    return [c for c in _stmt_children(node) if c.kind() != "comment"]


def _first_value_child(node: Any) -> Optional[Any]:
    for ch in _children(node):
        if ch.is_named() and ch.kind() != "comment":
            return ch
    return None


def _else_inner(alternative: Any) -> Optional[Any]:
    if alternative is not None and alternative.kind() == "else_clause":
        inner = [c for c in _children(alternative) if c.kind() not in ("else", "comment")]
        return inner[0] if len(inner) == 1 else None
    return alternative


class _ProducerFacts:
    """Flow-insensitive facts about one callable body (PVIZ-070)."""

    __slots__ = ("returns", "decls", "rebound", "assigns", "abort")

    def __init__(self) -> None:
        self.returns: List[Any] = []
        # name -> [(value_node, scope_range, decl_end)]; scope_range is the
        # statement_block that directly holds the declaration.
        self.decls: Dict[str, List[Tuple[Optional[Any], _Range, int]]] = {}
        # names bound or written any other way, anywhere in the body
        self.rebound: Set[str] = set()
        # PVIZ-222 (PASS-83): name -> right-hand sides of every plain
        # `name = <expr>` write anywhere in the body (nested callables
        # included): flow-insensitively, a read may see any of them.
        self.assigns: Dict[str, List[Any]] = {}
        self.abort = False


def _collect_producer_facts(callable_node: Any, body: Any, source: bytes) -> _ProducerFacts:
    facts = _ProducerFacts()

    def bind_params(fn: Any) -> None:
        for ch in _children(_field(fn, "parameters")):
            facts.rebound.update(_pattern_names(source, ch))
        facts.rebound.update(_pattern_names(source, _field(fn, "parameter")))

    bind_params(callable_node)
    stack: List[Tuple[Any, bool, Optional[Any]]] = [(body, False, None)]
    while stack:
        node, nested, parent = stack.pop()
        k = node.kind()
        child_nested = nested
        if k in _PRODUCER_SCOPE_KINDS:
            facts.rebound.update(_pattern_names(source, _field(node, "name")))
            bind_params(node)
            child_nested = True
        elif k == "return_statement":
            if not nested:
                facts.returns.append(node)
        elif k == "with_statement":
            facts.abort = True
        elif k == "call_expression":
            fn = _field(node, "function")
            if fn is not None and fn.kind() == "identifier" and _text(source, fn) == "eval":
                facts.abort = True
        elif k in ("lexical_declaration", "variable_declaration"):
            direct = not nested and parent is not None and parent.kind() == "statement_block"
            for decl in _children(node):
                if decl.kind() != "variable_declarator":
                    continue
                name_node = _field(decl, "name")
                if direct and name_node is not None and name_node.kind() == "identifier":
                    facts.decls.setdefault(_text(source, name_node), []).append(
                        (_field(decl, "value"), _range(parent), int(node.end_byte()))
                    )
                else:
                    facts.rebound.update(_pattern_names(source, name_node))
        elif k in ("assignment_expression", "augmented_assignment_expression"):
            left = _field(node, "left")
            if left is not None and left.kind() == "identifier":
                if k == "assignment_expression":
                    # PVIZ-222 (PASS-83): a plain write is a further value
                    # site of the name, not an invalidation.
                    facts.assigns.setdefault(_text(source, left), []).append(_field(node, "right"))
                else:
                    facts.rebound.add(_text(source, left))
            else:
                facts.rebound.update(_pattern_names(source, left))
        elif k == "update_expression":
            arg = _field(node, "argument")
            if arg is not None and arg.kind() == "identifier":
                facts.rebound.add(_text(source, arg))
        elif k == "for_in_statement":
            facts.rebound.update(_pattern_names(source, _field(node, "left")))
        elif k == "catch_clause":
            facts.rebound.update(_pattern_names(source, _field(node, "parameter")))
        for ch in _children(node):
            stack.append((ch, child_nested, node))
    return facts


_LOOP_KINDS = ("for_statement", "for_in_statement", "while_statement", "do_statement")


def _contains_break(node: Any) -> bool:
    """PVIZ-222 (PASS-83): `node` (a switch body / loop body) holds a
    `break` that may leave the construct owning it: any labeled `break`, or
    an unlabeled one that is not inside a nested loop / switch (whose own
    construct it targets). Nested callables are separate scopes. Before
    PASS-83 every `break` below `node` counted."""
    stack = [(c, False) for c in _children(node)]
    while stack:
        cur, inner = stack.pop()
        k = cur.kind()
        if k == "break_statement":
            if _field(cur, "label") is not None or not inner:
                return True
            continue
        if k in _PRODUCER_SCOPE_KINDS:
            continue
        child_inner = inner or k in _LOOP_KINDS or k == "switch_statement"
        stack.extend((c, child_inner) for c in _children(cur))
    return False


def _contains_break_stmt(stmt: Any) -> bool:
    """`stmt` is or holds a `break` that may leave an enclosing construct
    (see `_contains_break`)."""
    if stmt.kind() == "break_statement":
        return True
    if stmt.kind() in _LOOP_KINDS or stmt.kind() == "switch_statement":
        # its own unlabeled breaks target itself; labeled ones may escape
        return _contains_labeled_break(stmt)
    return _contains_break(stmt)


def _contains_labeled_break(node: Any) -> bool:
    stack = list(_children(node))
    while stack:
        cur = stack.pop()
        if cur.kind() == "break_statement" and _field(cur, "label") is not None:
            return True
        if cur.kind() not in _PRODUCER_SCOPE_KINDS:
            stack.extend(_children(cur))
    return False


def _reachable_prefix(stmts: List[Any], depth: int) -> Optional[List[Any]]:
    """PVIZ-222 (PASS-83): the statements up to and including the first
    all-paths-terminal one (everything after it is unreachable), or None
    when no statement is terminal. Before PASS-83 only the LAST statement
    was checked, so `return x; break;` was not terminal."""
    for i, st in enumerate(stmts):
        if _producer_terminal(st, depth + 1):
            return stmts[:i + 1]
    return None


def _infinite_loop(stmt: Any, source: Optional[bytes] = None) -> bool:
    """PVIZ-222 (PASS-83): `while (true)`, `do ... while (true)` or
    `for (;;)` -- the loop itself never completes normally."""
    k = stmt.kind()
    if k in ("while_statement", "do_statement"):
        cond = _field(stmt, "condition")
        inner = _first_value_child(cond) if cond is not None and cond.kind() == "parenthesized_expression" else cond
        return inner is not None and inner.kind() == "true"
    if k == "for_statement":
        cond = _field(stmt, "condition")
        return cond is None or cond.kind() == "empty_statement"
    return False


def _producer_terminal(stmt: Optional[Any], depth: int = 0) -> bool:
    """Every path through `stmt` ends in `return`/`throw` (never falls
    through to an implicit `undefined`)."""
    if stmt is None or depth > _PRODUCER_MAX_DEPTH:
        return False
    k = stmt.kind()
    if k in ("return_statement", "throw_statement"):
        return True
    if k == "statement_block":
        return _reachable_prefix(_code_children(stmt), depth) is not None
    if k in _LOOP_KINDS and _infinite_loop(stmt):
        # PVIZ-222 (PASS-83): an infinite loop that no `break` leaves only
        # exits through return / throw (its returns are value sites).
        return not _contains_break(_field(stmt, "body"))
    if k == "if_statement":
        alternative = _field(stmt, "alternative")
        if alternative is None:
            return False
        return _producer_terminal(_field(stmt, "consequence"), depth + 1) and _producer_terminal(
            _else_inner(alternative), depth + 1
        )
    if k == "try_statement":
        finalizer = _field(stmt, "finalizer")
        if finalizer is not None and _producer_terminal(_field(finalizer, "body"), depth + 1):
            return True
        handler = _field(stmt, "handler")
        return _producer_terminal(_field(stmt, "body"), depth + 1) and (
            handler is None or _producer_terminal(_field(handler, "body"), depth + 1)
        )
    if k == "switch_statement":
        switch_body = _field(stmt, "body")
        clauses = [c for c in _children(switch_body) if c.kind() in ("switch_case", "switch_default")]
        if not clauses or not any(c.kind() == "switch_default" for c in clauses):
            return False
        for i, clause in enumerate(clauses):
            value = _field(clause, "value")
            stmts = [
                c for c in _children(clause)
                if c.is_named() and c.kind() != "comment" and not _same_node(c, value)
            ]
            if not stmts:
                if i == len(clauses) - 1:
                    return False
                continue  # empty clause falls through to the next one
            # PVIZ-222 (PASS-83): only a `break` in the clause's REACHABLE
            # statements that targets this switch rejects it (an inner
            # loop's / switch's own `break` and unreachable `return x;
            # break;` no longer do).
            reachable = _reachable_prefix(stmts, depth)
            if reachable is None or any(_contains_break_stmt(st) for st in reachable):
                return False
        return True
    return False


def _producer_value_leaves(
    node: Optional[Any],
    facts: _ProducerFacts,
    source: bytes,
    via: str,
    out: List[Tuple[Any, ...]],
    following: List[str],
    depth: int,
) -> bool:
    """Append ("new", type_simple, qualifier, via) or (PVIZ-207, PASS-75)
    ("call", qualifier, method, pos, via) for every value `node` can
    evaluate to; False = some value is unknown."""
    if node is None or depth > _PRODUCER_MAX_DEPTH:
        return False
    k = node.kind()
    if k == "new_expression":
        hit = _new_expression_type(node, source)
        if hit is None:
            return False
        out.append(("new", hit[0], hit[1], via))
        return True
    if k == "call_expression":
        # PVIZ-207 (PASS-75): a producer-chain value site -- only the
        # PVIZ-071 resolvable producer-call shapes (`make()`, `Q.make()`),
        # and only when neither name is bound inside this body (a
        # parameter, local or nested declaration is not the callable /
        # class the chain resolver looks up). Whether the callee is a
        # proven producer is decided in ts_js_call_graph.py.
        identity = _producer_call_identity(node, source)
        if identity is None:
            return False
        qualifier, method = identity
        head = qualifier or method
        if head in facts.rebound or head in facts.decls or head in facts.assigns:
            return False
        out.append(("call", qualifier, method, int(node.start_byte()), via))
        return True
    if k == "parenthesized_expression" or k in _PRODUCER_TRANSPARENT_KINDS:
        return _producer_value_leaves(_first_value_child(node), facts, source, via, out, following, depth + 1)
    if k == "ternary_expression":
        return _producer_value_leaves(
            _field(node, "consequence"), facts, source, via, out, following, depth + 1
        ) and _producer_value_leaves(_field(node, "alternative"), facts, source, via, out, following, depth + 1)
    if k == "identifier":
        name = _text(source, node)
        if name in following or name in facts.rebound:
            return False
        sites = facts.decls.get(name) or []
        if len(sites) != 1:
            return False
        value, scope, decl_end = sites[0]
        read_start, read_end = _range(node)
        if value is None or scope is None or not (scope[0] <= read_start and read_end <= scope[1] and decl_end <= read_start):
            return False
        following.append(name)
        ok = _producer_value_leaves(value, facts, source, "local", out, following, depth + 1)
        # PVIZ-222 (PASS-83): every plain re-assignment is a further value
        # site (agree-or-drop downstream); before PASS-83 any write dropped
        # the producer.
        for rhs in facts.assigns.get(name, ()):
            ok = ok and _producer_value_leaves(rhs, facts, source, "local", out, following, depth + 1)
        following.pop()
        return ok
    return False


def _producer_callable_is_deferred(callable_node: Any) -> bool:
    """async functions yield a Promise and generators an iterator -- never
    the constructed object itself."""
    if callable_node.kind() in ("generator_function_declaration", "generator_function"):
        return True
    return any(ch.kind() in ("async", "*") for ch in _children(callable_node))


def _infer_producer_hint(callable_node: Any, source: bytes) -> Optional[Dict[str, Any]]:
    """
    PVIZ-067 (PASS-19) / PVIZ-070 (PASS-65): decide whether
    `callable_node`'s body structurally proves a single, unambiguous
    `new Type(...)` construction across every reachable return.

    A general but syntactic return-flow collector over a body of any
    length (no CFG/SSA):

    * a block body must be all-paths-terminal (`_producer_terminal`: the
      last statement returns/throws, through `if`/`else`, blocks, `try`
      and `switch` with `default` and no `break`), so no path falls
      through to an implicit `undefined`;
    * every `return expr` of the callable's own scope (nested functions
      and classes are skipped) is a value site; a bare `return;` makes it
      unknown. A concise arrow body is the single value site;
    * a value site is `new T(...)` / `new ns.T(...)`, through parentheses,
      `as`/`satisfies`/`!` and both arms of `?:`; or a local identifier
      declared by exactly ONE `const`/`let`/`var` declarator that sits
      directly in a statement block which also contains the read, before
      it, and that is never written or bound any other way anywhere in the
      body (`+=`-style assignment, `++`, destructuring, `for-in/of`,
      `catch`, parameters or same-named declarations in nested functions);
      PVIZ-222 (PASS-83): a plain `x = <expr>` write anywhere in the body
      is one more value site of `x` (all must agree) instead of an
      invalidation;
    * PVIZ-222 (PASS-83): statements after an all-paths-terminal one are
      unreachable (a block is terminal when ANY statement is); a `switch`
      clause is rejected only by a reachable `break` that targets the
      switch itself (not an inner loop's / switch's); `while (true)` /
      `do .. while (true)` / `for (;;)` with no `break` leaving it is
      terminal;
    * `eval(...)` or `with` anywhere makes it unknown; async functions and
      generators never produce the constructed object itself.

    All value sites must agree on one (type, qualifier) (agree-or-drop).
    Never guesses from the callable's own name.

    PVIZ-207 (PASS-75): a value site may also be a producer call
    (`return make()`, `return Factory.create()`, or a local bound to one),
    restricted to the PVIZ-071 producer-call shapes whose callee / qualifier
    name is not bound inside the body. Such a body yields a
    `producer_chain` hint carrying its `value_sites` instead of a type; it
    is proven (or dropped) by ts_js_call_graph's bounded chain resolver,
    which requires every call to resolve to an internal proven producer and
    every site to agree on one class.
    """
    if _producer_callable_is_deferred(callable_node):
        return None
    body = _field(callable_node, "body")
    if body is None:
        return None

    facts = _collect_producer_facts(callable_node, body, source)
    if facts.abort:
        return None
    leaves: List[Tuple[Any, ...]] = []
    if body.kind() == "statement_block":
        if not _producer_terminal(body):
            return None
        for ret in facts.returns:
            if not _producer_value_leaves(_first_value_child(ret), facts, source, "direct", leaves, [], 0):
                return None
    elif not _producer_value_leaves(body, facts, source, "direct", leaves, [], 0):
        return None

    if not leaves:
        return None
    if any(leaf[0] == "call" for leaf in leaves):
        # PVIZ-207 (PASS-75): resolved and agreed (or dropped) downstream.
        sites: List[Dict[str, Any]] = []
        for leaf in leaves:
            if leaf[0] == "new":
                site = {"kind": "new", "type_simple": leaf[1], "qualifier": leaf[2]}
            else:
                site = {"kind": "call", "qualifier": leaf[1], "method": leaf[2], "pos": leaf[3]}
            if site not in sites:
                sites.append(site)
        return {"evidence_kind": "producer_chain", "value_sites": sites}
    if len({(leaf[1], leaf[2]) for leaf in leaves}) != 1:
        return None
    _kind, type_simple, qualifier, via = leaves[0]
    if len(leaves) > 1:
        kind = "branch_agreement"
    elif via == "local":
        kind = "local_constructed_return"
    else:
        kind = "direct_return"
    return {"type_simple": type_simple, "qualifier": qualifier, "evidence_kind": kind}


# Receiver-binding env value: (kind, qualifier_or_None, name) where kind is
# "call" (a PVIZ-071 producer call `q.name()` / `name()`) or "new" (PVIZ-064
# PASS-34: a direct `new name()` / `new q.name()` construction, which proves
# the local's runtime class exactly).
_EnvVal = Tuple[str, Optional[str], str]


def _producer_call_identity(node: Any, source: bytes) -> Optional[Tuple[Optional[str], str]]:
    """PVIZ-071 (PASS-21) bounded local receiver-binding identity: the
    producer-call shape of a single expression, if (and only if) it is a
    direct bare call (`makeStore()`) or a simple-identifier-qualified call
    (`Factory.create()`) -- never `this.*`, a computed/complex member
    expression, or any other receiver shape, matching `_record_call`'s own
    resolvable-receiver set. Returns (qualifier_or_None, method_name)."""
    if node is None or node.kind() != "call_expression":
        return None
    callee = _field(node, "function")
    if callee is None:
        return None
    if callee.kind() == "identifier":
        name = _simple_name_text(source, callee)
        return (None, name) if name else None
    if callee.kind() == "member_expression":
        obj = _field(callee, "object")
        prop = _field(callee, "property")
        name = _simple_name_text(source, prop)
        if obj is not None and obj.kind() == "identifier" and name:
            qualifier = _simple_name_text(source, obj)
            return (qualifier, name) if qualifier else None
    return None


def _emit_receiver_bind_if_matches(
    node: Any, env: Dict[str, _EnvVal], source: bytes,
    caller_name: str, owner_class: Optional[str], out: List[Dict[str, Any]],
) -> None:
    """Emits a bind entry if `node` is itself a direct top-level
    `local.method(...)` call whose receiver is currently bound in `env` --
    bounded exactly like the Go/Java/Kotlin/Rust/Ruby equivalents: only the
    call's OWN receiver is checked, never a recursive descent into nested
    argument sub-expressions."""
    if node is None or node.kind() != "call_expression":
        return
    callee = _field(node, "function")
    if callee is None or callee.kind() != "member_expression":
        return
    obj = _field(callee, "object")
    if obj is None or obj.kind() != "identifier":
        return
    recv_name = _simple_name_text(source, obj)
    if not recv_name or recv_name not in env:
        return
    method = _simple_name_text(source, _field(callee, "property"))
    if not method:
        return
    bind_kind, qualifier, bound_name = env[recv_name]
    rec: Dict[str, Any] = {
        "caller_name": caller_name,
        "owner_class": owner_class,
        "line": _line_of(node),
        # PVIZ-049 (PASS-64): call offset, for lexical class lookup.
        "pos": int(node.start_byte()),
        "receiver_name": recv_name,
        "method": method,
    }
    if bind_kind == "new":
        rec["producer_qualifier"] = None
        rec["producer_method"] = None
        rec["constructed_type"] = bound_name
        rec["constructed_qualifier"] = qualifier
    else:
        rec["producer_qualifier"] = qualifier
        rec["producer_method"] = bound_name
    out.append(rec)


def _update_receiver_env(
    env: Dict[str, _EnvVal], name: Optional[str], rhs: Any, source: bytes,
) -> None:
    if not name:
        return
    identity = _producer_call_identity(rhs, source)
    if identity is not None:
        env[name] = ("call", identity[0], identity[1])
        return
    constructed = _new_expression_type(rhs, source)
    if constructed is not None:
        env[name] = ("new", constructed[1], constructed[0])
        return
    if rhs is not None and rhs.kind() == "identifier":
        alias = _simple_name_text(source, rhs)
        if alias and alias in env:
            env[name] = env[alias]
            return
    env.pop(name, None)


def _else_branch_stmts(alternative: Any) -> List[Any]:
    if alternative is None:
        return []
    if alternative.kind() == "else_clause":
        inner = [c for c in _children(alternative) if c.kind() != "else"]
        alternative = inner[0] if len(inner) == 1 else None
    if alternative is None:
        return []
    return _stmt_children(alternative) if alternative.kind() == "statement_block" else [alternative]


def _scan_receiver_calls_throwaway(
    node: Any, env: Dict[str, _EnvVal], source: bytes,
    caller_name: str, owner_class: Optional[str], out: List[Dict[str, Any]],
) -> None:
    """Loops/switch/try/etc.: throwaway scan only, against a snapshot env,
    never propagating new bindings back to the outer scope. Never descends
    into a nested closure's own independent scope -- no capture."""
    # Fork patch 0023 (Gate A): explicit stack in the same pre-order instead of recursion, so a deeply
    # nested expression cannot raise RecursionError (children pushed in reverse).
    stack = [node]
    while stack:
        node = stack.pop()
        if node is None:
            continue
        kind = node.kind()
        if kind in ("arrow_function", "function_expression", "function_declaration", "generator_function", "method_definition", "class_declaration", "class", "abstract_class_declaration"):
            continue
        if kind == "call_expression":
            _emit_receiver_bind_if_matches(node, env, source, caller_name, owner_class, out)
        stack.extend(reversed(_children(node)))


def _collect_receiver_binds(
    stmts: List[Any], env: Dict[str, _EnvVal], source: bytes,
    caller_name: str, owner_class: Optional[str], out: List[Dict[str, Any]],
) -> None:
    """Fork patch 0023 (Gate A): runs _receiver_binds_steps on an explicit stack. Each nested statement list
    is processed completely before its parent continues (exactly the former recursive order, including the
    then/else environment merge), without Python recursion."""
    stack = [_receiver_binds_steps(stmts, env, source, caller_name, owner_class, out)]
    while stack:
        nxt = next(stack[-1], None)
        if nxt is None:
            stack.pop()
        else:
            stack.append(_receiver_binds_steps(nxt[0], nxt[1], source, caller_name, owner_class, out))


def _receiver_binds_steps(
    stmts: List[Any], env: Dict[str, _EnvVal], source: bytes,
    caller_name: str, owner_class: Optional[str], out: List[Dict[str, Any]],
):
    """PVIZ-071 (PASS-21) entry point: threads a bounded local
    receiver-binding environment through one statement list in source
    order (sections 10/11), mirroring goextract's walkGoBinds /
    javaparser_cli's walkJavaBinds / KotlinExtractor.kt's
    collectReceiverBinds / rustparser_cli's rust_collect_receiver_binds /
    ReceiverBindExtractor.walk. Separate from `_infer_producer_hint` (which
    decides what counts as a PRODUCER, PVIZ-070), this walks an
    arbitrary-length CONSUMING callable body for where a producer's result
    may be consumed."""
    for stmt in stmts:
        kind = stmt.kind()
        if kind in ("lexical_declaration", "variable_declaration"):
            binding = _single_lexical_binding(stmt)
            if binding is not None:
                name_node, value_node = binding
                _emit_receiver_bind_if_matches(value_node, env, source, caller_name, owner_class, out)
                _update_receiver_env(env, _simple_name_text(source, name_node), value_node, source)
            continue

        if kind == "expression_statement":
            # CR01: a trailing comment of a statement without `;` (standard style) is a child of the
            # statement; it is not an expression (the statement was skipped before).
            inner = [c for c in _children(stmt) if c.kind() not in (";", "comment")]
            expr = inner[0] if len(inner) == 1 else None
            if expr is not None and expr.kind() == "assignment_expression":
                left = _field(expr, "left")
                right = _field(expr, "right")
                _emit_receiver_bind_if_matches(right, env, source, caller_name, owner_class, out)
                if left is not None and left.kind() == "identifier":
                    _update_receiver_env(env, _simple_name_text(source, left), right, source)
                continue
            if expr is not None and expr.kind() == "call_expression":
                _emit_receiver_bind_if_matches(expr, env, source, caller_name, owner_class, out)
                continue
            if expr is not None:
                _scan_receiver_calls_throwaway(expr, env, source, caller_name, owner_class, out)
            continue

        if kind == "return_statement":
            expr = _return_expr(stmt)
            if expr is not None:
                _emit_receiver_bind_if_matches(expr, env, source, caller_name, owner_class, out)
            continue

        if kind == "if_statement":
            consequence = _field(stmt, "consequence")
            alternative = _field(stmt, "alternative")
            then_stmts = _stmt_children(consequence) if consequence is not None and consequence.kind() == "statement_block" else ([consequence] if consequence is not None else [])
            else_stmts = _else_branch_stmts(alternative)

            then_env = dict(env)
            yield (then_stmts, then_env)
            else_env = dict(env)
            yield (else_stmts, else_env)

            env.clear()
            for k in (then_env.keys() | else_env.keys()):
                tv = then_env.get(k)
                ev = else_env.get(k)
                if tv is not None and ev is not None and tv == ev:
                    env[k] = tv
            continue

        if kind == "statement_block":
            yield (_stmt_children(stmt), env)
            continue

        # Loops, switch, try/catch, etc.: throwaway scan only.
        snapshot = dict(env)
        _scan_receiver_calls_throwaway(stmt, snapshot, source, caller_name, owner_class, out)


def extract_call_evidence(
    *, tree: Any, source: bytes, class_records_out: Optional[List[Dict[str, Any]]] = None,
    field_decorators_out: Optional[List[Dict[str, Any]]] = None,
    lexical_bindings_out: Optional[List[Dict[str, Any]]] = None,
    call_sites_out: Optional[List[Dict[str, Any]]] = None,
    const_literals_out: Optional[List[Dict[str, Any]]] = None,
    jsx_elements_out: Optional[List[Dict[str, Any]]] = None,
    templates_out: Optional[List[Dict[str, Any]]] = None,
    default_export_out: Optional[Dict[str, Any]] = None,
    object_members_out: Optional[List[Dict[str, Any]]] = None,
    cjs_export_out: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Returns (calls, decls, classes, producer_hints, receiver_binds).

    `object_members_out` (fork patch 0142, optional): one record per function that an object literal in the
    initializer of a module-scope `const X = ..` stores under a plain key and that has an identity of its own:
      {const: "X", member: <key>, symbol: <the function's caller path>}
    -- `m() {..}` (symbol `<object#N>.m`) and `m: function name() {..}` (symbol `name`). The object is the
    initializer itself or an argument of the call(s) that make the value; nothing inside a function body.

    calls:   [{caller_name, owner_class, name, receiver_kind, receiver_name,
               arg_count, line, pos, caller_is_static, this_rebound}, ...]
    decls:   [{name, owner_class, param_count, is_vararg, required_param_count, is_static, path,
               pos, [scope_start, scope_end]}, ...]
             `path` is the declaration's qualified identity (owner-less
             decls: `outer.helper`; members: `C.m` / `C.<static>.m`).
             `scope_start`/`scope_end` (PVIZ-049) bound where an owner-less
             decl's NAME is visible; absent = module scope. Members are
             never lexical bindings and carry no scope.
    classes: [owner, ...] -- every named class declared anywhere in the
             file (scope-qualified for classes declared inside a durable
             callable, e.g. `outer.Local`).
    producer_hints: PVIZ-067 (PASS-19) structurally-proven factory/producer
             evidence -- see `_infer_producer_hint`'s doc comment.
    receiver_binds: PVIZ-071 (PASS-21) bounded local receiver-binding
             evidence -- see `_collect_receiver_binds`'s doc comment.

    `class_records_out` (PVIZ-048 PASS-34, optional): when given, one record
    per NAMED class is appended to it, in source order:
      {name: <owner>, bare_name, pos, [scope_start, scope_end],
       extends: <_class_extends_spec> | None,
       implements: [<_heritage_type_spec>, ...]   (PVIZ-205, PASS-75),
       members: [{name, is_static, kind}, ...]}
    where `members` lists every class-body member name (methods, fields,
    abstract/overload signatures) so inherited-member lookup can stop at
    the nearest declaration of any kind.
    PVIZ-221 (PASS-83): TS type-namespace declarations are appended to the
    same list, marked by `kind` (class records carry no `kind`):
      {kind: "interface", name, bare_name, pos, [scope_start, scope_end],
       extends: [<_heritage_type_spec>, ...], members: [{name, kind}, ...]}
      {kind: "type_alias", name, bare_name, pos, [scope_start, scope_end],
       [target: <_heritage_type_spec>]}   (PVIZ-241, PASS-92: `type A = I`)
    Interfaces are never classes (not in `classes`, never constructible or
    callable); a type alias only shadows an outer interface / class name in
    type positions.

    `field_decorators_out` (PVIZ-066 PASS-52, optional): when given, one
    record per DECORATED class field of a named class is appended to it, in
    source order:
      {owner_class, name, is_static, decorators: [leaf name, ...], line}
    Field decorators are never added to `decls` (a decorated callable field
    keeps an empty `decorators` list there), so they cannot be mistaken for
    method decorator evidence.

    `lexical_bindings_out` (PVIZ-049 PASS-64, optional): one record per
    non-callable local binding below module scope that can shadow a
    callable name: {name, scope_start, scope_end, [type]}. PVIZ-241
    (PASS-92): `type` is the declared type of a plain identifier parameter /
    declarator (`x: I`, `x: ns.I`) as a heritage-type spec plus `pos`; never
    for a type parameter in scope or any other type shape.

    `call_sites_out` (FW-08/FW-09/FW-11, campaign PVIZ-FRAMEWORK-20261020
    pass F02, optional): one registration-evidence record per call / `new`
    expression at ANY scope (extract_call_sites.site_record) -- facts for
    the framework adapters, never `calls` records. `const_literals_out`
    (optional): `const x = '<string>'` bindings {name, value, decl_pos,
    [scope_start, scope_end]} (absent scope = module scope).

    `jsx_elements_out` / `templates_out` / `default_export_out` (FW-19 /
    FW-21, pass F04, optional): JSX element facts and tagged-template facts
    with this walker's caller context, and the module's `export default`
    value facts (extract_components) -- never `calls` records.
    """
    calls: List[Dict[str, Any]] = []
    decls: List[Dict[str, Any]] = []
    ns_ranges: set = set()      # byte ranges of `namespace` bodies (2026-12-03, review)
    classes: List[str] = []
    producer_hints: List[Dict[str, Any]] = []
    receiver_binds: List[Dict[str, Any]] = []

    # PVIZ-204 (PASS-75): enclosing path ("" = module) -> anonymous scopes
    # numbered so far, in source order.
    anon_counts: Dict[str, int] = {}
    # (kind, start, end) of callable values that carry a durable identity
    # (`const f = () => ...`, class-field arrows): never anonymous scopes.
    durable_values: Set[Tuple[str, int, int]] = set()

    def _mark_durable(node: Any) -> None:
        durable_values.add((node.kind(), *_range(node)))

    # FW-08 (pass F02): callback node range -> its `<anonymous#N>` path.
    anon_by_range: Dict[Tuple[int, int], str] = {}

    def _record_site(node: Any, ctx: "_Ctx") -> None:
        if call_sites_out is None:
            return
        rec = site_record(source, node, caller=ctx.caller_name, owner_class=ctx.owner_class,
                          is_static=bool(ctx.is_static), path=ctx.path)
        if rec is not None:
            call_sites_out.append(rec)

    def _is_durable(node: Any) -> bool:
        return (node.kind(), *_range(node)) in durable_values

    def _anon_path(parent: Optional[str]) -> str:
        key = parent or ""
        n = anon_counts.get(key, 0) + 1
        anon_counts[key] = n
        return _join(parent, f"<anonymous#{n}>")

    # PVIZ-221 (PASS-83): module-scope object literals / anonymous classes
    # (owner-less method callers) -> their numbered scope `<object#N>` /
    # `<class#N>`, numbered per prefix in source order of first use.
    module_scope_names: Dict[Tuple[str, int, int], str] = {}
    module_scope_counts: Dict[str, int] = {}

    def _module_scope_name(prefix: str, scope_node: Optional[Any]) -> str:
        if scope_node is None:
            return prefix
        key = (scope_node.kind(), *_range(scope_node))
        got = module_scope_names.get(key)
        if got is None:
            n = module_scope_counts.get(prefix, 0) + 1
            module_scope_counts[prefix] = n
            got = module_scope_names[key] = f"{prefix[:-1]}#{n}>"
        return got

    def _anon_ctx(ctx: "_Ctx", *, this_rebound: bool) -> "_Ctx":
        """PVIZ-204 (PASS-75): an identity-less callback -- the same caller
        identity (calls stay with the enclosing durable callable), its own
        numbered qualification scope for nested declarations/classes."""
        if ctx.caller_name is None:
            return ctx.derive(None, None, path=_anon_path(ctx.path))
        return ctx.derive(
            ctx.caller_name, ctx.owner_class, is_static=ctx.is_static,
            this_rebound=this_rebound or ctx.this_rebound, path=_anon_path(ctx.path), deco=ctx.deco,
        )

    assigned_cache: List[Optional[Set[str]]] = [None]

    def _assigned_names() -> Set[str]:
        if assigned_cache[0] is None:  # one extra walk, only for files that have such a declarator
            assigned_cache[0] = assigned_identifier_names(
                tree.root_node() if callable(getattr(tree, "root_node", None)) else tree.root_node, source,
            )
        return assigned_cache[0]

    def _add_binding(name: Optional[str], scope: _Range, type_spec: Optional[Dict[str, Any]] = None,
                     init: Optional[Dict[str, Any]] = None,
                     callback_of: Optional[Dict[str, Any]] = None,
                     constructed: Optional[Dict[str, Any]] = None,
                     destructured: Optional[Dict[str, Any]] = None,
                     fn_type: Optional[Dict[str, Any]] = None,
                     lib_root: Optional[Dict[str, Any]] = None,
                     lib_type: Optional[str] = None,
                     state_setter: Optional[Dict[str, Any]] = None,
                     param: bool = False,
                     elem_type: Optional[Dict[str, Any]] = None,
                     elem_of: Optional[Dict[str, Any]] = None) -> None:
        if lexical_bindings_out is None or not name or scope is None:
            return
        rec: Dict[str, Any] = {"name": name, "scope_start": scope[0], "scope_end": scope[1]}
        if elem_type is not None:
            rec["elem_type"] = elem_type  # accuracy overhaul (TS): `xs: E[]` / `Array<E>` -- the element's type spec
        if elem_of is not None:
            rec["elem_of"] = elem_of  # `for (const x of xs)`: {"name": "xs", "pos": ..} -- x is one element of xs
        if param:
            # accuracy overhaul (DYNAMIC): a function parameter; `reassigned` when the file assigns the name anywhere
            rec["param"] = True
            if name in _assigned_names():
                rec["reassigned"] = True
        if destructured is not None:
            rec["destructured"] = destructured  # `const { a } = obj`: {"from": "obj", "key": "a", "pos": ..}
        if fn_type is not None:
            # a parameter of a function assigned to a typed constant (`const p: Plugin = async (app) => ..`):
            # {"type": "Plugin", "param": 0}
            rec["fn_type"] = fn_type
        if lib_root is not None:
            # accuracy overhaul L2: `const res = await fetch(u)` / `const r = request(app).get('/')`: the call the local's
            # value hangs off, {pos, name} (any chain, `await` included); only the library-pack pass reads it
            rec["lib_root"] = lib_root
        if constructed is not None:
            rec["constructed"] = constructed  # `const x = new C(..)`: {"name": "C"}
        if callback_of is not None:
            # a parameter of a function passed directly as an argument of the call at `pos` named `name`
            rec["callback_of"] = callback_of
        if state_setter is not None:
            # accuracy overhaul (TS): `const [x, setX] = useState(..)` / `React.useReducer(..)`: {"hook", "qualifier"}
            rec["state_setter"] = state_setter
        if lib_type and type_spec is None:
            rec["lib_type"] = lib_type   # accuracy overhaul (TS): `x: string`, `x: T[]`, `const x = []` (a TypeScript lib interface)
        if type_spec is not None:
            # PVIZ-241 (PASS-92): declared type of a plain identifier binding.
            rec["type"] = type_spec
        elif init is not None:
            # Fork patch 0141: `const x = make().with(1)` -- the call chain the constant is bound to.
            rec["init"] = init
        lexical_bindings_out.append(rec)

    def _single_identifier(annotated: Any) -> Optional[str]:
        pat = _field(annotated, "pattern") if annotated.kind() in ("required_parameter", "optional_parameter") else _field(annotated, "name")
        return _simple_name_text(source, pat) if pat is not None and pat.kind() == "identifier" else None

    def _enter_fn(fn_node: Any, ctx: "_Ctx") -> "_Ctx":
        """Function scope of `fn_node`: its parameters are bound in it."""
        rng = _range(fn_node)
        host = _callback_host(fn_node)
        params = _field(fn_node, "parameters")
        slots = [ch for ch in _children(params) if ch.is_named() and ch.kind() != "comment"]
        fn_type_name = _declared_fn_type(fn_node)
        for i, ch in enumerate(slots):
            names = _pattern_names(source, ch)
            typed = _annotation_type_spec(ch, source) if len(names) == 1 and _single_identifier(ch) == names[0] else None
            # the parameter's slot, for framework handler roles (`(req, res, next)`; `(err, req, res, next)`)
            plain = ch.kind() == "identifier" or _single_identifier(ch) is not None
            slot = dict(host, param=i, nparams=len(slots)) if host is not None and plain else host
            ftype = {"type": fn_type_name, "param": i} if fn_type_name and plain and typed is None else None
            libt = _lib_annotation_type(ch, source) if typed is None and len(names) == 1 and _single_identifier(ch) == names[0] else None
            for nm in names:
                _add_binding(nm, rng, typed, callback_of=slot, fn_type=ftype, lib_type=libt, param=True)
        for nm in _pattern_names(source, _field(fn_node, "parameter")):
            _add_binding(nm, rng, callback_of=dict(host, param=0, nparams=1) if host is not None else None, param=True)
        return ctx.scoped(block=rng, fn=rng)

    def _returned_literal_method(method: Any) -> bool:
        """A plain method (`m() {..}`, not a getter / setter / computed key) of an object literal that is the value of
        a `return` statement."""
        if any(c.kind() in ("get", "set") for c in _children(method)):
            return False
        key = _field(method, "name")
        if key is None or key.kind() != "property_identifier":
            return False
        obj = method.parent()
        ret = obj.parent() if obj is not None and obj.kind() == "object" else None
        while ret is not None and ret.kind() in _VALUE_WRAPPER_KINDS:
            ret = ret.parent()
        return ret is not None and ret.kind() == "return_statement"

    def _declared_fn_type(fn_node: Any) -> str:
        """`const plugin: FastifyPluginAsync = async (fastify) => {..}`: the name of the type the constant holding
        the function is declared with ("FastifyPluginAsync"; the generic's name for `T<..>`); "" otherwise."""
        decl = fn_node.parent()
        while decl is not None and decl.kind() in _VALUE_WRAPPER_KINDS:
            decl = decl.parent()
        if decl is None or decl.kind() != "variable_declarator":
            return ""
        ann = _field(decl, "type")
        tnode = next((c for c in _children(ann) if c.is_named() and c.kind() != "comment"), None) \
            if ann is not None and ann.kind() == "type_annotation" else None
        if tnode is not None and tnode.kind() == "generic_type":
            tnode = _field(tnode, "name")
        return _text(source, tnode).strip() if tnode is not None and tnode.kind() == "type_identifier" else ""

    def _assigned_member_path(fn_node: Any) -> Optional[str]:
        """`A.b.c = function () {..}` (the function is the whole right-hand side of a plain assignment to a dotted
        member path on a name): "A.b.c". None for `module.exports` / `exports` (export evidence covers them), `this`,
        computed members and anything else."""
        parent = fn_node.parent()
        if parent is None or parent.kind() != "assignment_expression":
            return None
        right = _field(parent, "right")
        if right is None or not _same_node(right, fn_node):
            return None
        left = _field(parent, "left")
        parts = _dotted_identifier_path(source, left) if left is not None and left.kind() == "member_expression" else None
        if not parts:
            return None
        if parts[0] in ("module", "exports"):
            # accuracy overhaul (TS, 2026-12-11): `exports.f = function () {..}` / `module.exports.f = ..` -- the anonymous
            # export is a callable named by that path, which the CommonJS export evidence names for `f`
            # (extract_imports._cjs_export_evidence); a deeper `exports.a.b` path stays unnamed
            if parts == ["module", "exports"] or not (
                    (parts[0] == "exports" and len(parts) == 2) or (parts[:2] == ["module", "exports"] and len(parts) == 3)):
                return None
        return ".".join(parts)

    def _callback_host(fn_node: Any) -> Optional[Dict[str, Any]]:
        """`test('x', async t => ..)`: the call a function expression / arrow is passed to directly, as
        {pos, name} in the same form as that call's own record; None for any other function."""
        if fn_node.kind() not in ("arrow_function", "function_expression", "function", "generator_function"):
            return None
        args = fn_node.parent()
        call = args.parent() if args is not None and args.kind() == "arguments" else None
        if call is None or call.kind() != "call_expression":
            return None
        fn = _field(call, "function")
        if fn is None:
            return None
        if fn.kind() == "identifier":
            host_name = _simple_name_text(source, fn)
        elif fn.kind() == "member_expression":
            host_name = _simple_name_text(source, _field(fn, "property"))
        else:
            return None  # `test.each(table)(name, (a, b) => ..)`: the callee is a call; its params are table data
        if not host_name:
            return None
        out: Dict[str, Any] = {"pos": int(call.start_byte()), "name": host_name}
        argv = [a for a in _children(args) if a.is_named() and a.kind() != "comment"]
        idx = next((i for i, a in enumerate(argv) if _same_node(a, fn_node)), None)
        if idx is not None:
            out["arg"], out["nargs"] = idx, len(argv)  # which argument the function is
            first = argv[0]
            if first.kind() == "string":  # `addHook('onRequest', fn)`: the hook name
                frag = [c for c in _children(first) if c.kind() == "string_fragment"]
                if len(frag) == 1:
                    out["first"] = _text(source, frag[0]).strip()[:60]
        return out

    def _register_decl(
        name: str,
        owner_class: Optional[str],
        callable_node: Any,
        *,
        path: str,
        caller_name: str,
        scope: _Range = None,
        decorators: Optional[List[str]] = None,
        accessor_kind: Optional[str] = None,
        is_static: bool = False,
    ) -> None:
        param_count, is_vararg, required_count = _params_of_callable(callable_node)
        decl: Dict[str, Any] = {
            "name": name,
            "owner_class": owner_class,
            "param_count": param_count,
            "is_vararg": is_vararg,
            "required_param_count": required_count,
            "decorators": list(decorators or []),
            "accessor_kind": accessor_kind,
            "is_static": bool(is_static),
            "path": path,
            "pos": int(callable_node.start_byte()),
        }
        if scope is not None and owner_class is None:
            decl["scope_start"], decl["scope_end"] = scope
            if tuple(scope) in ns_ranges:
                decl["namespace_member"] = True
        declared_return = _return_type_spec(callable_node, source)  # fork patch 0141
        if declared_return is None:
            declared_return = _overload_return_spec(callable_node, source)  # fork patch 0143
        if declared_return is not None:
            decl["returns"] = declared_return
        elif owner_class and not is_static:
            via = _this_return_members(callable_node, source)  # fork patch 0143
            if via:
                decl["returns_via"] = via
        decls.append(decl)
        hint = _infer_producer_hint(callable_node, source)
        if hint is not None:
            body_node = _field(callable_node, "body")
            entry: Dict[str, Any] = {
                "name": name,
                "owner_class": owner_class,
                "is_static": bool(is_static),
                "path": path,
                "pos": int(body_node.start_byte()) if body_node is not None else int(callable_node.start_byte()),
            }
            # type_simple / qualifier / evidence_kind, or (PVIZ-207)
            # evidence_kind "producer_chain" + value_sites.
            entry.update(hint)
            producer_hints.append(entry)

        body = _field(callable_node, "body")
        if body is not None and body.kind() == "statement_block":
            _collect_receiver_binds(_stmt_children(body), {}, source, caller_name, owner_class, receiver_binds)

    def _decorator_name(dec_node: Any) -> Optional[str]:
        """Leaf name of a `decorator` node's expression: `@Get(...)` ->
        "Get", `@ns.Get` -> "Get", bare `@observable` -> "observable"."""
        expr: Optional[Any] = None
        for ch in _children(dec_node):
            if ch.kind() != "@":
                expr = ch
                break
        if expr is None:
            return None
        if expr.kind() == "call_expression":
            expr = _field(expr, "function")
        if expr is None:
            return None
        if expr.kind() == "member_expression":
            return _simple_name_text(source, _field(expr, "property"))
        return _simple_name_text(source, expr)

    def _method_accessor_kind(method_node: Any) -> Optional[str]:
        """"get"/"set" when `method_node` is a getter/setter accessor
        (recognized via the grammar's own leading keyword token, not the
        method's name text), else None."""
        for ch in _children(method_node):
            k = ch.kind()
            if k == "get":
                return "get"
            if k == "set":
                return "set"
            if k == "property_identifier":
                break
        return None

    def _class_owner(class_node: Any, ctx: "_Ctx") -> Optional[str]:
        bare = _simple_name_text(source, _field(class_node, "name"))
        return _join(ctx.path, bare) if bare else None

    def _decorator_ctx(owner: Optional[str], ctx: "_Ctx") -> "_Ctx":
        """PVIZ-193 (PASS-64): decorators of a class and of its members are
        evaluated when the class is defined, in the scope enclosing it."""
        if ctx.caller_name is not None or not owner:
            return ctx
        scope_name = f"{_DECORATOR_SCOPE_PREFIX}.{owner}"
        return ctx.derive(scope_name, None, path=scope_name)

    def _heritage_ctx(owner: Optional[str], ctx: "_Ctx") -> "_Ctx":
        """PVIZ-206 (PASS-75): an `extends` expression is evaluated when the
        class is defined, in the scope enclosing it (like decorators)."""
        if ctx.caller_name is not None:
            return ctx
        scope_name = f"{_EXTENDS_SCOPE_PREFIX}.{owner}" if owner else _anon_path(_EXTENDS_SCOPE_PREFIX)
        return ctx.derive(scope_name, None, path=scope_name)

    def _walk_class_body(body: Any, class_ctx: "_Ctx", members: Optional[List[Dict[str, Any]]] = None):
        """Class members, tracked sequentially so a run of `decorator`
        siblings immediately preceding a `method_definition` (the TS
        grammar's shape for decorated methods - decorators are NOT children
        of the member they decorate) is attributed to that exact method. The
        JS grammar instead nests them inside method_definition (PVIZ-171)."""
        pending: List[str] = []
        for ch in _children(body):
            k = ch.kind()
            if k == "decorator":
                nm = _decorator_name(ch)
                if nm:
                    pending.append(nm)
                # PVIZ-193 (PASS-64): calls in the decorator expression run
                # at class definition (class_ctx.deco), as in the JS shape.
                yield (ch, class_ctx)
                continue
            if k == "method_definition":
                # PVIZ-171 (PASS-59): the JS grammar nests a method's
                # decorators INSIDE method_definition (TS: preceding
                # siblings, buffered in `pending`). Only this node's direct
                # `decorator` children count -- never a field's (those are
                # children of the field node) or a nested class's.
                decs = pending + [nm for nm in (
                    _decorator_name(gc) for gc in _children(ch) if gc.kind() == "decorator"
                ) if nm]
                pending = []
                name = _simple_name_text(source, _field(ch, "name"))
                is_static = _has_static_token(ch)
                owner = class_ctx.owner_class
                if name and owner:
                    member_path = ts_js_member_name(owner, name, is_static)
                    _register_decl(
                        name, owner, ch, path=member_path, caller_name=name,
                        decorators=decs, accessor_kind=_method_accessor_kind(ch),
                        is_static=is_static,
                    )
                    new_ctx = class_ctx.derive(
                        name, owner, is_static=is_static, path=member_path, deco=class_ctx.deco,
                    )
                    if members is not None:
                        members.append({"name": name, "is_static": is_static, "kind": "method"})
                elif name and not owner:
                    # PVIZ-049 (PASS-64): a method of an ANONYMOUS class is
                    # no lexical binding (before PASS-64 it was registered
                    # as a free function, so a bare same-named call
                    # resolved to it). Like an object-literal method its
                    # calls stay with the enclosing callable, or get the
                    # owner-less `<class#N>.<name>` caller at module scope.
                    if class_ctx.caller_name is not None:
                        new_ctx = _anon_ctx(class_ctx, this_rebound=True)
                    else:
                        # PVIZ-221 (PASS-83): `<class#N>.<name>`, one
                        # number per module-scope anonymous class.
                        body_node = ch.parent()
                        anon_name = f"{_module_scope_name(_ANON_CLASS_SCOPE_PREFIX, body_node.parent() if body_node is not None else None)}.{name}"
                        new_ctx = class_ctx.derive(anon_name, None, this_rebound=True, path=anon_name, deco=class_ctx.deco)
                else:
                    new_ctx = class_ctx
                new_ctx = _enter_fn(ch, new_ctx)
                for gc in _children(ch):
                    yield (gc, new_ctx)
                continue
            if members is not None and k in _SIGNATURE_MEMBER_KINDS + _FIELD_MEMBER_KINDS:
                nm = _simple_name_text(source, _field(ch, "name") or _field(ch, "property"))
                if nm:
                    members.append({
                        "name": nm, "is_static": _has_static_token(ch),
                        "kind": "signature" if k in _SIGNATURE_MEMBER_KINDS else "field",
                    })
            if k in _FIELD_MEMBER_KINDS and field_decorators_out is not None and class_ctx.owner_class:
                # PVIZ-066 (PASS-52): unlike method_definition, both grammars
                # nest a field's decorators INSIDE the field node, so a field
                # never consumes (or leaks) the sibling `pending` buffer.
                field_decs = [nm for nm in (
                    _decorator_name(gc) for gc in _children(ch) if gc.kind() == "decorator"
                ) if nm]
                fname = _simple_name_text(source, _field(ch, "property") or _field(ch, "name"))
                if field_decs and fname:
                    field_decorators_out.append({
                        "owner_class": class_ctx.owner_class,
                        "name": fname,
                        "is_static": _has_static_token(ch),
                        "decorators": field_decs,
                        "line": _line_of(ch),
                    })
            pending = []
            yield (ch, class_ctx)

    def _record_call(node: Any, ctx: _Ctx) -> None:
        # Fork patch 0122: a call with no durable enclosing callable (module-scope code and the
        # identity-less callbacks in it: `describe(.., function () { it(.., function () { .. }) })`,
        # `app.get('/', function (req, res) { .. })`) used to be DROPPED here. It belongs to the file's
        # synthetic caller `<file>`, the caller the Python call graph gives module-scope code.
        caller_name = ctx.caller_name if ctx.caller_name is not None else MODULE_SCOPE_CALLER

        callee = _field(node, "function")
        if callee is None:
            return

        name: Optional[str] = None
        receiver_kind = "other"
        receiver_name: Optional[str] = None
        # PVIZ-259 (campaign PVIZ-FRAMEWORK-20261020, pass F03): `this.x.m()`
        # keeps receiver_kind "other"; the member name is recorded for the
        # declared-type receiver typing only.
        this_member: Optional[str] = None
        # Fork patch 0131: `z.core.util.f()` -- the receiver written as a plain dotted path of identifiers
        # (`["z", "core", "util"]`); the call graph follows it through namespace imports and re-exports only.
        receiver_path: Optional[List[str]] = None
        receiver_root: Optional[Dict[str, Any]] = None

        ck = callee.kind()
        if ck == "identifier":
            name = _simple_name_text(source, callee)
            receiver_kind = "none"
        elif ck == "member_expression":
            prop = _field(callee, "property")
            name = _simple_name_text(source, prop)
            obj = _field(callee, "object")
            if obj is not None:
                ok = obj.kind()
                if ok == "this":
                    receiver_kind = "this"
                elif ok == "super":
                    receiver_kind = "super"
                elif ok == "identifier":
                    receiver_kind = "simple_name"
                    receiver_name = _simple_name_text(source, obj)
                else:
                    receiver_kind = "other"
                    receiver_root = _receiver_root_call(source, obj)  # fork patch 0139
                    if ok == "member_expression":
                        receiver_path = _dotted_identifier_path(source, obj)
                        inner_obj = _field(obj, "object")
                        inner_prop = _field(obj, "property")
                        if inner_obj is not None and inner_obj.kind() == "this" and inner_prop is not None \
                                and inner_prop.kind() == "property_identifier":
                            this_member = _simple_name_text(source, inner_prop)

        if not name:
            return

        args_node = _field(node, "arguments")
        arg_count = 0
        if args_node is not None:
            for ch in _children(args_node):
                if ch.kind() in ("(", ")", ","):
                    continue
                arg_count += 1

        call_rec = {
            "caller_name": caller_name,
            "owner_class": ctx.owner_class,
            "name": name,
            "receiver_kind": receiver_kind,
            "receiver_name": receiver_name,
            "arg_count": arg_count,
            "line": _line_of(node),
            "pos": int(node.start_byte()),
            "caller_is_static": bool(ctx.is_static),
            "this_rebound": bool(ctx.this_rebound),
        }
        if this_member:
            call_rec["this_member"] = this_member
        if receiver_path:
            call_rec["receiver_path"] = receiver_path
        if receiver_root:
            call_rec["receiver_root"] = receiver_root
        calls.append(call_rec)

    def _walk_declarator(node: Any, ctx: _Ctx, scope: _Range):
        """One variable_declarator whose name is bound in `scope`."""
        name_node = _field(node, "name")
        value_node = _field(node, "value")
        var_name = _simple_name_text(source, name_node) if name_node is not None and name_node.kind() == "identifier" else None

        # Fork patch 0137: `const f = ((..) => {..}) as T` / `(function () {..})` / `.. satisfies T`: the function
        # under the wrappers is the declared value.
        callable_node = value_node
        for _ in range(6):
            if callable_node is None or callable_node.kind() not in _VALUE_WRAPPER_KINDS:
                break
            callable_node = next(
                (c for c in _children(callable_node) if c.is_named() and c.kind() != "comment"), None,
            )
        if var_name and callable_node is not None and callable_node.kind() in _ANON_CALLABLE_KINDS:
            path = _join(ctx.path, var_name)
            _register_decl(var_name, None, callable_node, path=path, caller_name=path, scope=scope)
            _mark_durable(callable_node)
            value_ctx = ctx.derive(path, None, path=path)
            for ch in _children(node):
                yield (ch, value_ctx if _same_node(ch, value_node) else ctx)
            return

        typed = _annotation_type_spec(node, source) if var_name else None
        init_chain: Optional[Dict[str, Any]] = None
        if var_name and typed is None and value_node is not None:
            decl_stmt = node.parent()
            first_tok = decl_stmt.child(0) if decl_stmt is not None else None
            decl_kw = first_tok.kind() if first_tok is not None else ""
            if decl_kw in ("const", "let", "var"):
                init_chain = _receiver_root_call(source, value_node)
                if init_chain is not None and "steps" not in init_chain:
                    init_chain = None
                # fork patch 0145: a `let` / `var` counts when the file never writes the name again
                if init_chain is not None and decl_kw != "const" and var_name in _assigned_names():
                    init_chain = None
        lib_root: Optional[Dict[str, Any]] = None
        if var_name and typed is None and value_node is not None:
            _stmt = node.parent()
            _kw = _stmt.child(0).kind() if _stmt is not None and _stmt.child(0) is not None else ""
            if _kw == "const" or (_kw in ("let", "var") and var_name not in _assigned_names()):
                _lr = _receiver_root_call(source, value_node)
                if _lr is not None:
                    lib_root = {"pos": _lr["pos"], "name": _lr["name"]}
        constructed: Optional[Dict[str, Any]] = None
        new_value = _unwrap_parens(value_node)
        if var_name and typed is None and new_value is not None and new_value.kind() == "new_expression":
            # `const reply = new Reply(..)`: the local holds an instance of exactly that constructor
            ctor = _field(new_value, "constructor")
            decl_stmt = node.parent()
            decl_kw = decl_stmt.child(0).kind() if decl_stmt is not None and decl_stmt.child(0) is not None else ""
            if ctor is not None and ctor.kind() == "identifier" and (
                decl_kw == "const" or (decl_kw in ("let", "var") and var_name not in _assigned_names())
            ):
                constructed = {"name": _text(source, ctor).strip()}
        picked: Dict[str, Dict[str, Any]] = {}
        if name_node is not None and name_node.kind() == "object_pattern" and new_value is not None \
                and new_value.kind() == "identifier":
            # `const { fileManager, repo: r } = fastify`: each name holds that member of the object
            src_name = _simple_name_text(source, new_value)
            for p in _children(name_node):
                if p.kind() == "shorthand_property_identifier_pattern":
                    k = _text(source, p).strip()
                    picked[k] = {"from": src_name, "key": k, "pos": int(node.start_byte())}
                elif p.kind() == "pair_pattern":
                    pk, pv = _field(p, "key"), _field(p, "value")
                    if pk is not None and pv is not None and pk.kind() == "property_identifier" and pv.kind() == "identifier":
                        picked[_text(source, pv).strip()] = {
                            "from": src_name, "key": _text(source, pk).strip(), "pos": int(node.start_byte()),
                        }
        lib_t: Optional[str] = None
        if var_name and typed is None:
            lib_t = _lib_annotation_type(node, source)
            if lib_t is None and _field(node, "type") is None and new_value is not None:
                _st = node.parent()
                _k = _st.child(0).kind() if _st is not None and _st.child(0) is not None else ""
                if _k == "const" or (_k in ("let", "var") and var_name not in _assigned_names()):
                    lib_t = _literal_lib_type(new_value)
        setter: Dict[str, Dict[str, Any]] = {}
        if name_node is not None and name_node.kind() == "array_pattern" and new_value is not None \
                and new_value.kind() == "call_expression":
            fn = _field(new_value, "function")
            hook = qual = None
            if fn is not None and fn.kind() == "identifier":
                hook = _text(source, fn).strip()
            elif fn is not None and fn.kind() == "member_expression":
                obj, prop = _field(fn, "object"), _field(fn, "property")
                if obj is not None and obj.kind() == "identifier" and prop is not None:
                    hook, qual = _text(source, prop).strip(), _text(source, obj).strip()
            elems = [c for c in _children(name_node) if c.is_named() and c.kind() != "comment"]
            if hook in ("useState", "useReducer") and len(elems) >= 2 and elems[1].kind() == "identifier":
                setter[_text(source, elems[1]).strip()] = {"hook": hook, "qualifier": qual}
        for nm in _pattern_names(source, name_node):
            _add_binding(nm, scope, typed, init_chain, constructed=constructed, destructured=picked.get(nm),
                         lib_root=lib_root if nm == var_name else None, lib_type=lib_t if nm == var_name else None,
                         state_setter=setter.get(nm),
                         elem_type=_array_element_type_spec(node, source) if nm == var_name else None)
        if const_literals_out is not None and var_name and value_node is not None and value_node.kind() == "string":
            decl = node.parent()
            first = decl.child(0) if decl is not None else None
            if first is not None and first.kind() == "const":
                lit: Dict[str, Any] = {"name": var_name, "value": (_text(source, value_node)[1:-1])[:256],
                                       "decl_pos": int(node.start_byte())}
                if scope is not None:
                    lit["scope_start"], lit["scope_end"] = scope
                const_literals_out.append(lit)
        for ch in _children(node):
            yield (ch, ctx)

    # Fork patch 0023 (Gate A): the walker is a generator; each `yield (child, ctx)` asks the driver below to
    # walk that subtree completely before this node continues, which is exactly the former recursive
    # order (and the order of every list it fills), without Python recursion: a deeply nested file no
    # longer raises RecursionError and loses its call evidence. The two helpers above are generators
    # too and are entered with `yield from`.
    def _visit(node: Any, ctx: _Ctx):
        if node is None:
            return

        kind = node.kind()

        if jsx_elements_out is not None and kind in ("jsx_opening_element", "jsx_self_closing_element"):
            jrec = jsx_record(source, node, caller=ctx.caller_name, owner_class=ctx.owner_class,
                              is_static=bool(ctx.is_static), path=ctx.path)
            if jrec is not None:
                jsx_elements_out.append(jrec)

        if kind == "call_expression":
            _record_call(node, ctx)
            _record_site(node, ctx)
            if templates_out is not None:
                trec = template_record(source, node, caller=ctx.caller_name, owner_class=ctx.owner_class,
                                       is_static=bool(ctx.is_static), path=ctx.path)
                if trec is not None:
                    templates_out.append(trec)
            for ch in _children(node):
                yield (ch, ctx)
            return

        if kind == "new_expression" and call_sites_out is not None:
            _record_site(node, ctx)

        if kind == "decorator":
            # PVIZ-193 (PASS-64): see _decorator_ctx.
            target = ctx.deco if ctx.deco is not None else ctx
            for ch in _children(node):
                yield (ch, target)
            return

        if kind in ("statement_block", "switch_body", "class_static_block", "for_statement", "catch_clause"):
            sub = ctx.scoped(block=_range(node))
            if kind == "catch_clause":
                for nm in _pattern_names(source, _field(node, "parameter")):
                    _add_binding(nm, sub.block)
            for ch in _children(node):
                yield (ch, sub)
            return

        if kind == "for_in_statement":
            sub = ctx.scoped(block=_range(node))
            decl_kind = _field(node, "kind")
            if decl_kind is not None:
                scope = ctx.fn if decl_kind.kind() == "var" else sub.block
                left, right = _field(node, "left"), _field(node, "right")
                is_of = any(c.kind() == "of" for c in _children(node))
                elem_of = None
                if is_of and left is not None and left.kind() == "identifier" and right is not None \
                        and right.kind() == "identifier" and (
                            decl_kind.kind() == "const" or _text(source, left).strip() not in _assigned_names()):
                    # accuracy overhaul (TS): `for (const e of entries)` -- e is one element of `entries`
                    elem_of = {"name": _text(source, right).strip(), "pos": int(right.start_byte())}
                for nm in _pattern_names(source, left):
                    _add_binding(nm, scope, elem_of=elem_of)
            for ch in _children(node):
                yield (ch, sub)
            return

        if kind in ("lexical_declaration", "variable_declaration"):
            scope = ctx.fn if kind == "variable_declaration" else ctx.block
            for ch in _children(node):
                if ch.kind() == "variable_declarator":
                    yield from _walk_declarator(ch, ctx, scope)
                else:
                    yield (ch, ctx)
            return

        if kind == "variable_declarator":
            yield from _walk_declarator(node, ctx, ctx.block)
            return

        if kind in ("internal_module", "module"):
            # 2026-12-02: `namespace util { export function f() {..} }` (also `module util {..}`, `namespace a.b {..}`):
            # the members are declarations of the namespace path (`util.f`), not locals of a block, so a call
            # `util.f()` has a symbol to resolve to. `declare module "pkg" {..}` (a string name) is a block.
            nm_node = _field(node, "name")
            body = _field(node, "body")
            if nm_node is not None and nm_node.kind() in ("identifier", "nested_identifier") and body is not None:
                ns_path = _join(ctx.path, source[nm_node.start_byte():nm_node.end_byte()].decode("utf-8", "replace"))
                # 2026-12-03 (review): a member's bare name is bound in the namespace body only. At module scope a
                # bare call `validate(x)` bound to `Schema.validate` instead of the imported `validate`, a class in
                # a namespace was a module-scope class, and members counted as the module's exports.
                ns_ranges.add(_range(body))
                ns_ctx = ctx.derive(ctx.caller_name, ctx.owner_class, path=ns_path).scoped(block=_range(body))
                for ch in _children(body):
                    yield (ch, ns_ctx)
                return

        if kind in ("function_declaration", "generator_function_declaration"):
            name = _simple_name_text(source, _field(node, "name"))
            new_ctx = ctx
            if name:
                path = _join(ctx.path, name)
                _register_decl(name, None, node, path=path, caller_name=path, scope=ctx.block)
                new_ctx = ctx.derive(path, None, path=path)
            new_ctx = _enter_fn(node, new_ctx)
            for ch in _children(node):
                yield (ch, new_ctx)
            return

        if kind in ("interface_declaration", "type_alias_declaration") and class_records_out is not None:
            # PVIZ-221 (PASS-83): see the docstring (type namespace only).
            bare = _simple_name_text(source, _field(node, "name"))
            if bare:
                trec: Dict[str, Any] = {
                    "kind": "interface" if kind == "interface_declaration" else "type_alias",
                    "name": _join(ctx.path, bare), "bare_name": bare, "pos": int(node.start_byte()),
                }
                if ctx.block is not None:
                    trec["scope_start"], trec["scope_end"] = ctx.block
                if kind == "type_alias_declaration":
                    # PVIZ-241 (PASS-92): `type A = I` / `type A = ns.I<T>`
                    # -- a reference target the type namespace follows.
                    value = _field(node, "value")
                    tspec = _heritage_type_spec(value, source) if value is not None else {"kind": "other"}
                    if tspec.get("kind") in ("identifier", "member"):
                        trec["target"] = tspec
                if kind == "interface_declaration":
                    ext = next((c for c in _children(node) if c.kind() == "extends_type_clause"), None)
                    trec["extends"] = [
                        _heritage_type_spec(c, source) for c in _children(ext)
                        if c.is_named() and c.kind() != "comment"
                    ]
                    body = _field(node, "body")
                    trec["members"] = _interface_member_records(source, body)
                    augmented = _augmented_module(source, node)
                    if augmented:
                        trec["augments"] = augmented  # `declare module 'fastify' { interface FastifyInstance {..} }`
                class_records_out.append(trec)

        if kind == "export_statement" and default_export_out is not None and not default_export_out \
                and ctx.caller_name is None and ctx.block is None:
            drec = default_export_record(source, node)
            if drec is not None:
                default_export_out.update(drec)

        # `module.exports = <value>` at module scope: the same value facts, kept apart from `export default`
        if kind == "expression_statement" and cjs_export_out is not None and not cjs_export_out \
                and ctx.caller_name is None and ctx.block is None:
            crec = cjs_export_record(source, node)
            if crec is not None:
                cjs_export_out.update(crec)

        if kind == "export_statement":
            # PVIZ-193 (PASS-64): `@dec export class K {}` puts the class
            # decorators on the export statement.
            decl = _field(node, "declaration")
            deco_ctx = ctx
            if decl is not None and decl.kind() in ("class_declaration", "abstract_class_declaration"):
                deco_ctx = _decorator_ctx(_class_owner(decl, ctx), ctx)
            for ch in _children(node):
                yield (ch, deco_ctx if ch.kind() == "decorator" else ctx)
            return

        # PVIZ-048 (PASS-34): TS `abstract class X` is its own grammar node
        # kind; before PASS-34 it fell through to the generic walk, so its
        # methods were recorded as owner-less free functions.
        if kind in ("class_declaration", "class", "abstract_class_declaration"):
            bare = _simple_name_text(source, _field(node, "name"))
            owner = _class_owner(node, ctx)
            members: Optional[List[Dict[str, Any]]] = None
            # PVIZ-049 (PASS-64): a class declaration binds its name in the
            # enclosing block; a class expression's name only inside itself.
            scope = _range(node) if kind == "class" else ctx.block
            if owner:
                classes.append(owner)
                if class_records_out is not None:
                    members = []
                    rec: Dict[str, Any] = {
                        "name": owner,
                        "bare_name": bare,
                        "pos": int(node.start_byte()),
                        "extends": _class_extends_spec(node, source),
                        # PVIZ-205 (PASS-75): own `implements` entries.
                        "implements": _class_implements_specs(node, source),
                        "members": members,
                    }
                    if scope is not None:
                        rec["scope_start"], rec["scope_end"] = scope
                    class_records_out.append(rec)
            deco_ctx = _decorator_ctx(owner, ctx)
            if owner:
                class_ctx = ctx.derive(None, owner, deco=deco_ctx)
            else:
                class_ctx = ctx.derive(
                    ctx.caller_name, ctx.owner_class, is_static=ctx.is_static,
                    this_rebound=ctx.this_rebound, path=ctx.path, deco=deco_ctx,
                )
            for ch in _children(node):
                # Identity comparison against _field(node, "body") is NOT
                # reliable here: tree-sitter-language-pack's node wrappers
                # are not guaranteed to be the same Python object instance
                # across two separate accessor calls for the same
                # underlying node, so a kind() check is used instead.
                if ch.kind() == "class_body":
                    yield from _walk_class_body(ch, class_ctx, members)
                elif ch.kind() == "class_heritage":
                    # PVIZ-206 (PASS-75): see the module docstring.
                    yield (ch, _heritage_ctx(owner, ctx))
                else:
                    yield (ch, class_ctx)
            return

        if kind == "method_definition":
            # Reached only for OBJECT-LITERAL methods (class-body methods go
            # through _walk_class_body above). PVIZ-064 (PASS-34): `this`
            # inside an object-literal method is the object, never the
            # lexically enclosing class's instance.
            # PVIZ-115 (PASS-52): no decl is registered -- the method is
            # neither a member of the enclosing class nor a top-level
            # function, so `this.m()` / bare `m()` must never resolve to it.
            # Its calls stay attributed to the enclosing callable (the same
            # rule as an anonymous callback); with no enclosing callable they
            # get the object-scoped caller `<object#N>.<name>`, owner-less.
            name = _simple_name_text(source, _field(node, "name"))
            if ctx.caller_name is not None and name and _returned_literal_method(node):
                # `function createRepository () { return { async paginate (q) {..} } }`: a method of the object
                # literal the function returns is a callable of its own (`createRepository.paginate`), visible under
                # no bare name (a shorthand method's name is not in scope in its body; it is registered under its
                # path, scoped to itself), so `repo.paginate()` on what the function returned can reach it.
                mpath = _join(ctx.path, name)
                _register_decl(mpath, None, node, path=mpath, caller_name=mpath, scope=_range(node))
                new_ctx = ctx.derive(mpath, None, this_rebound=True, path=mpath)
            elif ctx.caller_name is not None:
                new_ctx = _anon_ctx(ctx, this_rebound=True)
            elif name:
                # PVIZ-221 (PASS-83): `<object#N>.<name>`, one number per
                # module-scope object literal, so two objects with a
                # same-named method no longer share a caller / the
                # qualification path of their nested declarations.
                obj_name = f"{_module_scope_name(_OBJECT_SCOPE_PREFIX, node.parent())}.{name}"
                new_ctx = ctx.derive(obj_name, None, this_rebound=True, path=obj_name)
                if object_members_out is not None and not any(c.kind() in ("get", "set") for c in _children(node)):
                    owner_const = _module_const_of_object(source, node.parent())  # fork patch 0142
                    if owner_const:
                        object_members_out.append({"const": owner_const, "member": name, "symbol": obj_name})
            else:
                new_ctx = ctx
            if new_ctx is not ctx and new_ctx.path:
                # pass F08 (FW-28): the method's scope path for the
                # framework call-site facts (`createSlice({reducers: {m() {}}})`)
                # -- fill_anonymous only; calls / decls are unchanged.
                anon_by_range[_range(node)] = str(new_ctx.path)
            new_ctx = _enter_fn(node, new_ctx)
            body = _field(node, "body")
            if new_ctx.caller_name is not None and body is not None and body.kind() == "statement_block":
                _collect_receiver_binds(
                    _stmt_children(body), {}, source, new_ctx.caller_name, new_ctx.owner_class, receiver_binds,
                )
            for ch in _children(node):
                yield (ch, new_ctx)
            return

        if kind in ("field_definition", "public_field_definition"):
            name_node = _field(node, "property") or _field(node, "name")
            value_node = _field(node, "value")
            field_name = _simple_name_text(source, name_node)

            if field_name and ctx.owner_class and value_node is not None and value_node.kind() in _ANON_CALLABLE_KINDS:
                is_static = _has_static_token(node)
                member_path = ts_js_member_name(ctx.owner_class, field_name, is_static)
                _register_decl(
                    field_name, ctx.owner_class, value_node, path=member_path, caller_name=field_name,
                    is_static=is_static,
                )
                _mark_durable(value_node)
                value_ctx = ctx.derive(
                    field_name, ctx.owner_class, is_static=is_static, path=member_path, deco=ctx.deco,
                )
                for ch in _children(node):
                    yield (ch, value_ctx if _same_node(ch, value_node) else ctx)
                return

            for ch in _children(node):
                yield (ch, ctx)
            return

        if kind == "function_expression":
            # Reached directly (not via variable_declarator/field_definition
            # above) only for a named function expression used inline, e.g.
            # an IIFE: `(function foo() { ... })()`, or for the value node
            # of one of those (already carrying its durable identity).
            own_name = _simple_name_text(source, _field(node, "name"))
            new_ctx = ctx
            if own_name:
                # PVIZ-049 (PASS-64): the name is bound only inside itself.
                path = _join(ctx.path, own_name)
                _register_decl(own_name, None, node, path=path, caller_name=path, scope=_range(node))
                new_ctx = ctx.derive(path, None, path=path)
                pair = node.parent()
                if object_members_out is not None and ctx.caller_name is None and pair is not None \
                        and pair.kind() == "pair":
                    # fork patch 0142: `{ parse: function _parse() {..} }` in a module constant's initializer
                    key = _field(pair, "key")
                    owner_const = _module_const_of_object(source, pair.parent())
                    if owner_const and key is not None and key.kind() == "property_identifier":
                        object_members_out.append(
                            {"const": owner_const, "member": _text(source, key).strip(), "symbol": path},
                        )
            elif _is_durable(node):
                # `const f = function () {...}`: f's own (call-site bound
                # `this`) context.
                new_ctx = ctx.derive(
                    ctx.caller_name, ctx.owner_class, is_static=ctx.is_static, this_rebound=True, path=ctx.path,
                )
            elif ctx.caller_name is None and _assigned_member_path(node) is not None:
                # `Reply.prototype.send = function (payload) {..}` at module scope: an anonymous method stored on an
                # object. It is a callable of its own, named by the member path (`Reply.prototype.send`), visible
                # under no bare name (scoped to itself), and the caller of the calls it makes -- not `<file>`.
                mpath = str(_assigned_member_path(node))
                # an `exports.f` / `module.exports.f` callable is MODULE-scope (the export evidence's `require` bindings look
                # it up there; a dotted path is never a bare name, so nothing else can see it)
                _register_decl(mpath, None, node, path=mpath, caller_name=mpath,
                               scope=None if mpath.split(".", 1)[0] in ("exports", "module") else _range(node))
                new_ctx = ctx.derive(mpath, None, path=mpath)  # `this` is the object it is stored on (as for 0138)
            else:
                # PVIZ-064 (PASS-34): anonymous non-arrow callback -- calls
                # stay attributed to the enclosing callable, but its `this`
                # is no longer the enclosing class's receiver. PVIZ-204:
                # its own `<anonymous#N>` scope.
                new_ctx = _anon_ctx(ctx, this_rebound=True)
                anon_by_range[_range(node)] = str(new_ctx.path)
            new_ctx = _enter_fn(node, new_ctx)
            for ch in _children(node):
                yield (ch, new_ctx)
            return

        if kind in ("generator_function", "arrow_function"):
            # Durable-identity values were re-contextualized by the
            # declarator / field branches; anything else is a callback.
            # generator_function rebinds `this` (same rule as the anonymous
            # function_expression branch); arrows keep the lexical `this`.
            # PVIZ-204 (PASS-75): either way its own `<anonymous#N>` scope.
            if not _is_durable(node):
                new_ctx = _anon_ctx(ctx, this_rebound=kind == "generator_function")
                anon_by_range[_range(node)] = str(new_ctx.path)
            elif kind == "generator_function":
                new_ctx = ctx.derive(
                    ctx.caller_name, ctx.owner_class, is_static=ctx.is_static, this_rebound=True, path=ctx.path,
                )
            else:
                new_ctx = ctx
            new_ctx = _enter_fn(node, new_ctx)
            for ch in _children(node):
                yield (ch, new_ctx)
            return

        for ch in _children(node):
            yield (ch, ctx)

    walkers = [_visit(tree.root_node(), _Ctx(None, None))]
    while walkers:
        nxt = next(walkers[-1], None)
        if nxt is None:
            walkers.pop()
        else:
            walkers.append(_visit(*nxt))
    if call_sites_out is not None:
        fill_anonymous(call_sites_out, anon_by_range)
    if default_export_out:
        fill_default_anonymous(default_export_out, anon_by_range)
    if cjs_export_out:
        fill_default_anonymous(cjs_export_out, anon_by_range)
    return calls, decls, classes, producer_hints, receiver_binds


# Fork patch 0108 (CALLGRAPH-02): every property name this file DECLARES, in any position a later `x.name(...)` could reach:
# object-literal keys and methods, shorthand properties, class and interface members, enum members, TS parameter
# properties, export aliases, and `obj.name = ...` / `obj["name"] = ...` writes. It feeds only the "name never declared in
# the repository" classification in ts_js_call_graph; it registers no declaration and changes no resolution (PVIZ-115: an
# object-literal method is still not a decl). `dynamic` is True when the file creates properties under names it cannot
# read AND callable (`app[m] = function () {}`, `{ [k]() {} }`, `Object.defineProperty(o, expr, ..)`); the repository-wide
# rule is then off. Data writes under computed names (`list[i] = x`, `{ [k]: 1 }`) declare no method and are ignored.
_DECL_MEMBER_KINDS = {
    "method_definition": "name",
    "field_definition": "property",
    "public_field_definition": "name",
    "property_signature": "name",
    "method_signature": "name",
    "abstract_method_signature": "name",
    "enum_assignment": "name",
}
_DEFINE_PROPERTY_NAMES = ("defineProperty", "defineProperties", "__defineGetter__", "__defineSetter__")


def assigned_identifier_names(root: Any, source: bytes) -> Set[str]:
    """Fork patch 0145: every plain name the file writes after its declaration, in any scope: `x = ..`, `x += ..`,
    `[x, y] = ..`, `({x} = ..)`, `x++`, `for (x in ..)` / `for (x of ..)` without a declaration. A `var` / `let`
    whose name is not in this set keeps the value of its initializer wherever it is read (flow-insensitive, and
    name-based: a same-named variable of another scope that is written disqualifies it too)."""
    out: Set[str] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        k = node.kind()
        if k in ("assignment_expression", "augmented_assignment_expression"):
            left = _field(node, "left")
            if left is not None:
                if left.kind() == "identifier":
                    out.add(_text(source, left).strip())
                elif left.kind() in ("array_pattern", "object_pattern"):
                    out.update(_pattern_names(source, left))
        elif k == "update_expression":
            arg = _field(node, "argument")
            if arg is not None and arg.kind() == "identifier":
                out.add(_text(source, arg).strip())
        elif k == "for_in_statement" and _field(node, "kind") is None:
            left = _field(node, "left")
            if left is not None:
                out.update(_pattern_names(source, left))
        stack.extend(_children(node))
    return out


_OBJECT_VALUE_ANCESTORS = (
    "arguments", "call_expression", "as_expression", "satisfies_expression", "parenthesized_expression",
    "non_null_expression",
)


def _module_const_of_object(source: bytes, obj: Any) -> Optional[str]:
    """Fork patch 0142: `X` when the object literal `obj` is the initializer of a module-scope `const X = ..` or an
    argument of the call(s) that produce that value (`const X = make("X", init, {..})`), with nothing but calls and
    value wrappers in between: no function body, no enclosing object or array."""
    if obj is None or obj.kind() != "object":
        return None
    cur = obj.parent()
    for _ in range(12):
        if cur is None:
            return None
        k = cur.kind()
        if k == "variable_declarator":
            name = _field(cur, "name")
            decl = cur.parent()
            first = decl.child(0) if decl is not None else None
            top = decl.parent() if decl is not None else None
            if top is not None and top.kind() == "export_statement":
                top = top.parent()
            if (
                name is None or name.kind() != "identifier" or decl is None or decl.kind() != "lexical_declaration"
                or first is None or first.kind() != "const" or top is None or top.kind() != "program"
            ):
                return None
            return _simple_name_text(source, name)
        if k not in _OBJECT_VALUE_ANCESTORS:
            return None
        cur = cur.parent()
    return None


_MAX_RECEIVER_PATH = 6
_MAX_RECEIVER_STEPS = 12
_RECEIVER_CHAIN_WRAPPERS = ("non_null_expression", "parenthesized_expression", "await_expression")


def _receiver_root_call(source: bytes, node: Any) -> Optional[Dict[str, Any]]:
    """Fork patch 0139: the receiver `expect(x).not` / `request(app).get('/')` / `vi.fn()` is a chain of member
    reads and calls hanging off ONE call `f(..)` or `ns.f(..)`: {pos, name} of that root call, which is a call site of
    its own (same `pos`/`name` as its record). None when the chain starts at anything else (a name, `this`, `new`,
    a subscript, a literal)."""
    cur = node
    # Fork patch 0141: `steps` -- the method calls between the root call and the receiver, outermost last
    # (`make().a(1).b()` as receiver: root `make`, steps ["a", "b"]). Present only for a PURE call chain: a property
    # read or an `await` in the chain has no declared return type to follow.
    steps: List[str] = []
    pure = True

    def _root(call: Any, nm: Optional[str]) -> Optional[Dict[str, Any]]:
        if not nm:
            return None
        out: Dict[str, Any] = {"pos": int(call.start_byte()), "name": nm}
        if pure and len(steps) <= _MAX_RECEIVER_STEPS:
            out["steps"] = steps[::-1]
        return out

    for _ in range(32):
        if cur is None:
            return None
        k = cur.kind()
        if k == "member_expression":
            pure = False
            cur = _field(cur, "object")
        elif k in _RECEIVER_CHAIN_WRAPPERS:
            if k == "await_expression":
                pure = False
            cur = next((c for c in _children(cur) if c.is_named() and c.kind() != "comment"), None)
        elif k == "call_expression":
            fn = _field(cur, "function")
            if fn is None:
                return None
            if fn.kind() == "identifier":
                return _root(cur, _simple_name_text(source, fn))
            if fn.kind() != "member_expression":
                return None
            obj, prop = _field(fn, "object"), _field(fn, "property")
            if obj is None:
                return None
            if obj.kind() == "identifier":
                return _root(cur, _simple_name_text(source, prop))
            if obj.kind() == "member_expression" and _dotted_identifier_path(source, obj) is not None:
                # fork patch 0143: `z.coerce.boolean()` -- a call through a plain dotted path is a root too (the
                # resolver follows the path through namespace imports, patch 0131)
                return _root(cur, _simple_name_text(source, prop))
            step = _simple_name_text(source, prop) if prop is not None and prop.kind() == "property_identifier" else None
            if step:
                steps.append(step)
            else:
                pure = False
            cur = obj
        else:
            return None
    return None


def _dotted_identifier_path(source: bytes, node: Any) -> Optional[List[str]]:
    """Fork patch 0131: `a.b.c` (a member_expression of plain property names on an identifier root, no call,
    subscript, `this` or optional chain in it) as ["a", "b", "c"]; None for anything else or a longer path."""
    parts: List[str] = []
    cur = node
    while cur is not None and cur.kind() == "member_expression":
        prop = _field(cur, "property")
        if prop is None or prop.kind() != "property_identifier":
            return None
        if any(ch.kind() == "optional_chain" for ch in _children(cur)):
            return None
        parts.append(_text(source, prop).strip())
        if len(parts) >= _MAX_RECEIVER_PATH:
            return None
        cur = _field(cur, "object")
    if cur is None or cur.kind() != "identifier" or not parts:
        return None
    parts.append(_text(source, cur).strip())
    parts.reverse()
    return parts if all(parts) else None


_CALLABLE_VALUE_KINDS = ("function_expression", "function", "arrow_function", "generator_function", "class", "class_expression")


def _is_callable_value(node: Optional[Any]) -> bool:
    return node is not None and node.kind() in _CALLABLE_VALUE_KINDS


_CALLABLE_MEMBER_KINDS = frozenset({"method_definition", "method_signature", "abstract_method_signature"})


def _string_items(source: bytes, node: Any) -> Optional[List[str]]:
    """`["a", "b"]` -> ["a", "b"]; `{a: .., "b": ..}` -> its keys (for `for .. in`); None for anything else."""
    if node is None:
        return None
    items: List[str] = []
    if node.kind() == "array":
        for ch in _children(node):
            if not ch.is_named() or ch.kind() == "comment":
                continue
            t = _text(source, ch)
            if ch.kind() != "string" or len(t) < 2 or "${" in t:
                return None
            items.append(t[1:-1])
        return items
    if node.kind() == "object":
        for ch in _children(node):
            if ch.kind() == "pair":
                k = _field(ch, "key")
                t = _text(source, k) if k is not None else ""
                if k is not None and k.kind() == "property_identifier":
                    items.append(t)
                elif k is not None and k.kind() == "string" and len(t) >= 2:
                    items.append(t[1:-1])
                else:
                    return None
            elif ch.kind() == "shorthand_property_identifier":
                items.append(_text(source, ch))
            elif ch.is_named() and ch.kind() != "comment":
                return None
        return items
    return None


def _literal_loop_keys(source: bytes, index: Any) -> Optional[List[str]]:
    """2026-12-02: the names a computed key `obj[k]` can take when `k` runs over a literal list: the variable of an
    enclosing `for (const k of ["a", "b"])` / `for (const k in {a: .., b: ..})`, or the first parameter of the
    callback of `["a", "b"].forEach(k => ..)` / `.map(..)`. None when `k` is anything else."""
    if index is None or index.kind() != "identifier":
        return None
    k = _text(source, index).strip()
    cur = index.parent()
    for _ in range(40):
        if cur is None:
            return None
        kind = cur.kind()
        if kind == "for_in_statement":
            left = _field(cur, "left")
            if left is not None and k in _pattern_names(source, left):
                op = next((c for c in _children(cur) if c.kind() in ("of", "in")), None)
                right = _field(cur, "right")
                if op is None or right is None:
                    return None
                if op.kind() == "of" and right.kind() != "array":
                    return None
                return _string_items(source, right)
        if kind in ("arrow_function", "function_expression", "function"):
            params = _field(cur, "parameters") or _field(cur, "parameter")
            first = None
            if params is not None and params.kind() == "identifier":
                first = _text(source, params).strip()
            elif params is not None:
                named = [c for c in _children(params) if c.is_named() and c.kind() != "comment"]
                first = (_pattern_names(source, named[0]) or [None])[0] if named else None
            if first == k:
                call = cur.parent().parent() if cur.parent() is not None else None
                fn = _field(call, "function") if call is not None and call.kind() == "call_expression" else None
                prop = _field(fn, "property") if fn is not None and fn.kind() == "member_expression" else None
                if prop is not None and _text(source, prop) in ("forEach", "map"):
                    return _string_items(source, _field(fn, "object"))
                return None
            if params is not None and k in _pattern_names(source, params):
                return None
        cur = cur.parent()
    return None


def collect_declared_member_names(
    *, tree: Any, source: bytes, variables_out: Optional[Set[str]] = None,
    callables_out: Optional[Set[str]] = None,
) -> Tuple[List[str], bool, List[str]]:
    """Returns (names, dynamic, computed_idents). A computed key `[NAME]` that is a plain identifier is a symbol or a
    string constant: it is returned in `computed_idents` so the repository-wide classifier can add the string value of
    any `const NAME = "..."` it finds (the resolver reads `const_literals`); `[Symbol.x]` can never be reached as
    `x.name(...)` and `["lit"]` is read as a literal."""
    names: Set[str] = set()
    computed_idents: Set[str] = set()
    dynamic = False

    def _callable(node: Any) -> None:
        """Finding M18: `callables_out` gets the readable name of a member that holds a FUNCTION (a method, a
        property whose value is a function, a shorthand property), as opposed to a data key. The candidate
        pass counts these as definitions of the name."""
        if callables_out is None or node is None:
            return
        k = node.kind()
        if k in ("property_identifier", "private_property_identifier", "identifier",
                 "shorthand_property_identifier", "type_identifier"):
            callables_out.add(_text(source, node).strip())
        elif k == "string":
            t = _text(source, node)
            if len(t) >= 2 and t[0] in "'\"`" and "${" not in t:
                callables_out.add(t[1:-1])

    def _key(node: Any) -> bool:
        """Record one property-name node; False when it is computed/unreadable."""
        if node is None:
            return True
        k = node.kind()
        if k == "computed_property_name":
            inner = next((c for c in _children(node) if c.is_named() and c.kind() != "comment"), None)
            if inner is None:
                return False
            ik = inner.kind()
            if ik == "string":
                return _key(inner)
            if ik == "identifier":
                computed_idents.add(_text(source, inner).strip())
                return True
            if ik == "member_expression":
                obj = _field(inner, "object")
                return obj is not None and _text(source, obj).strip() == "Symbol"
            return False
        if k in ("property_identifier", "private_property_identifier", "identifier", "shorthand_property_identifier",
                 "type_identifier"):
            names.add(_text(source, node).strip())
            return True
        if k == "string":
            t = _text(source, node)
            if len(t) >= 2 and t[0] in "'\"`" and "${" not in t:
                names.add(t[1:-1])
                return True
            return False
        if k in ("number", "decimal_integer_literal"):
            return True
        return False

    stack = [tree.root_node()]
    while stack:
        node = stack.pop()
        kind = node.kind()
        member_field = _DECL_MEMBER_KINDS.get(kind)
        if member_field is not None:
            if not _key(_field(node, member_field)):
                dynamic = True
            if kind in _CALLABLE_MEMBER_KINDS or _is_callable_value(_field(node, "value")):
                _callable(_field(node, member_field))
        elif kind == "pair":
            if not _key(_field(node, "key")) and _is_callable_value(_field(node, "value")):
                dynamic = True
            if _is_callable_value(_field(node, "value")):
                _callable(_field(node, "key"))
        elif kind == "shorthand_property_identifier":
            _key(node)
            _callable(node)
        elif kind == "variable_declarator" and variables_out is not None:
            # fork patch 0144: every name a `var` / `let` / `const` declarator binds, in any scope (module-scope
            # declarators carry no lexical record; a script file may read another file's top-level variable)
            variables_out.update(_pattern_names(source, _field(node, "name")))
        elif kind == "enum_body":
            for ch in _children(node):
                if ch.kind() == "property_identifier":
                    _key(ch)
        elif kind == "export_specifier":
            _key(_field(node, "name"))
            _key(_field(node, "alias"))
        elif kind in ("required_parameter", "optional_parameter"):
            if any(ch.kind() == "accessibility_modifier" for ch in _children(node)):
                for nm in _pattern_names(source, _field(node, "pattern")):
                    names.add(nm)
        elif kind in ("assignment_expression", "augmented_assignment_expression"):
            left = _field(node, "left")
            if left is not None:
                if left.kind() == "member_expression":
                    _key(_field(left, "property"))
                    if _is_callable_value(_field(node, "right")):
                        _callable(_field(left, "property"))
                elif left.kind() == "subscript_expression":
                    index = _field(left, "index")
                    if index is not None and index.kind() == "string":
                        if not _key(index):
                            dynamic = True
                    elif index is None or index.kind() not in ("number", "decimal_integer_literal"):
                        # `list[i] = x` / `table[sym] = x` write data; only a callable stored under an unreadable name
                        # (`app[method] = function () {}`) can be reached later as `x.name(...)`
                        if _is_callable_value(_field(node, "right")):
                            # 2026-12-02: a key that runs over a literal list names its properties
                            listed = _literal_loop_keys(source, index)
                            if listed is None:
                                dynamic = True
                            else:
                                names.update(listed)
                                if callables_out is not None:
                                    callables_out.update(listed)
        elif kind == "call_expression":
            fn = _field(node, "function")
            if fn is not None and fn.kind() == "member_expression":
                prop = _field(fn, "property")
                if prop is not None and _text(source, prop) in _DEFINE_PROPERTY_NAMES:
                    args = _field(node, "arguments")
                    named = [c for c in _children(args) if c.is_named()] if args is not None else []
                    if len(named) >= 2 and named[1].kind() not in ("object", "string"):
                        # defineProperties({..}) literal keys are `pair`s; a string literal key is read below; else opaque
                        dynamic = True
                    elif len(named) >= 2 and named[1].kind() == "string" and not _key(named[1]):
                        dynamic = True
        stack.extend(_children(node))
    return sorted(n for n in names if n), dynamic, sorted(computed_idents)
