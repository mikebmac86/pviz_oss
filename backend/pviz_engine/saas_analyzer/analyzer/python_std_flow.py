# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/python_std_flow.py
"""Values that flow through standard-library calls (accuracy overhaul phase 1: L4 rules on top of the L2 pack).

`call_graph_python` leaves a call such as `logger.setLevel(..)`, `line.startswith(..)` or
`Path(p).read_text().splitlines()` AMBIGUOUS / UNRESOLVED when its receiver is a local variable or a chain: the
repository may declare a method of that name. This module types the receiver from sources that PROVE a std type --
a literal, a std class constructor or function reached through an import that no repository module shadows, a
parameter / variable annotated with a std type, a `for` / `with` target over a typed value, a comprehension target --
and asks the standard-library pack (`python_std_pack`, from typeshed) whether that type's methods include the call.

A name has ONE type or none: every binding of it in the scope must give the same type (the flow-insensitive rule the
builtin-container table, fork patches 0101 / 0113, already uses). Without a pack nothing here applies.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import ast
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from analyzer.python_std_pack import PyStdPack, Ty, args_of, head_of

_STR, _INT, _FLOAT, _BOOL, _BYTES = "builtins.str", "builtins.int", "builtins.float", "builtins.bool", "builtins.bytes"
# builtins whose value is NOT an instance of the builtin class they name in a call: `super()` is the repository's parent
# class, `type(x)(..)` / `getattr(..)` / `vars(..)` / `globals()` give values of other types
_NOT_A_TYPE_SOURCE = frozenset({"super", "type", "getattr", "vars", "globals", "locals", "eval", "exec", "__import__"})
_COMPS = (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)
_NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def _walk_scope(root: ast.AST) -> Iterable[ast.AST]:
    """The nodes of one scope: never entering nested function / class / lambda bodies."""
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, _NESTED):
                stack.append(child)


class PyStdFlow:
    def __init__(self, pack: PyStdPack) -> None:
        self.pack = pack

    # -- names ------------------------------------------------------------------------------------------------------

    def _entry(self, name: str, bindings: Mapping[str, Any], module_index: Mapping[str, str], own: Any,
               shadow: Set[str]) -> Optional[list]:
        """The std entry a bare name stands for: ["c", cls] | ["f", fn] | ["m", module] | ["v", Ty] | ["t", Ty]."""
        if name in shadow:
            return None
        b = bindings.get(name)
        if b is not None:
            mod = getattr(b, "module", "") or ""
            if mod in module_index or not (self.pack.has_module(mod) or self.pack.has_module(mod.split(".")[0])):
                return None  # an internal module, or one the pack does not know
            if b.kind == "module":
                return ["m", mod] if self.pack.has_module(mod) else None
            if b.kind == "from":
                got = self.pack.lookup(mod, b.original_name or name)
                if got is None and self.pack.has_module(f"{mod}.{b.original_name or name}"):
                    return ["m", f"{mod}.{b.original_name or name}"]
                return got
            return None
        if own is not None and (
            name in getattr(own, "functions", ()) or name in getattr(own, "classes", ())
            or name in getattr(own, "module_assigned", ())
        ):
            return None
        if name in _NOT_A_TYPE_SOURCE:
            return None
        return self.pack.builtin(name)

    def _module_of(self, e: ast.AST, ctx: "_Ctx") -> Optional[str]:
        """The std module an expression names (`logging`, `os.path`)."""
        if isinstance(e, ast.Name):
            ent = self._entry(e.id, ctx.bindings, ctx.module_index, ctx.own, ctx.shadow | ctx.bound(e.id))
            return ent[1] if ent and ent[0] == "m" else None
        if isinstance(e, ast.Attribute):
            base = self._module_of(e.value, ctx)
            if base is not None:
                ent = self.pack.lookup(base, e.attr)
                if ent and ent[0] == "m":
                    return ent[1]
        return None

    # -- expressions ------------------------------------------------------------------------------------------------

    def expr_type(self, e: ast.AST, ctx: "_Ctx", depth: int = 0) -> Optional[Ty]:
        if depth > 12:
            return None
        if isinstance(e, ast.Constant):
            v = e.value
            if isinstance(v, bool):
                return _BOOL
            return {str: _STR, bytes: _BYTES, int: _INT, float: _FLOAT}.get(type(v))
        if isinstance(e, ast.JoinedStr):
            return _STR
        if isinstance(e, (ast.List, ast.ListComp)):
            return ["builtins.list", [self._elt_type(e, ctx, depth)]]
        if isinstance(e, (ast.Set, ast.SetComp)):
            return ["builtins.set", [self._elt_type(e, ctx, depth)]]
        if isinstance(e, (ast.Dict, ast.DictComp)):
            return ["builtins.dict", ["?", "?"]]
        if isinstance(e, ast.Tuple):
            return "builtins.tuple"
        if isinstance(e, ast.Name):
            if e.id in ctx.env:
                return ctx.env[e.id]
            if e.id in ctx.bound_all:
                return None
            ent = self._entry(e.id, ctx.bindings, ctx.module_index, ctx.own, ctx.shadow)
            if ent and ent[0] in ("v", "t"):
                return ent[1]
            return ctx.module_env.get(e.id)
        if isinstance(e, ast.Attribute):
            mod = self._module_of(e.value, ctx)
            if mod is not None:
                ent = self.pack.lookup(mod, e.attr)
                return ent[1] if ent and ent[0] in ("v", "t") else None
            base = self.expr_type(e.value, ctx, depth + 1)
            if base is not None:
                declared, t = self.pack.attr(base, e.attr)
                return t if declared else None
            return None
        if isinstance(e, ast.Subscript):
            base = self.expr_type(e.value, ctx, depth + 1)
            h = head_of(base)
            if base is not None and not isinstance(e.slice, ast.Slice):
                a = args_of(base)
                if h == "builtins.list" and a and a[0] != "?":
                    return a[0] if self._index_like(e.slice) else None
                if h == "builtins.dict" and len(a) > 1 and a[1] != "?":
                    return a[1]
            return None
        if isinstance(e, ast.Call):
            return self._call_type(e, ctx, depth)
        if isinstance(e, ast.Await):
            return None
        return None

    @staticmethod
    def _index_like(sl: ast.AST) -> bool:
        return isinstance(sl, ast.Constant) and isinstance(sl.value, int) or isinstance(sl, (ast.Name, ast.UnaryOp, ast.BinOp))

    def _elt_type(self, e: ast.AST, ctx: "_Ctx", depth: int) -> Ty:
        """The element type of a list / set display when every element has the same type, else unknown."""
        elts = getattr(e, "elts", None)
        if not elts:
            return "?"
        types = {self._flat(self.expr_type(x, ctx, depth + 1)) for x in elts}
        return types.pop() if len(types) == 1 and "?" not in types else "?"  # type: ignore[return-value]

    @staticmethod
    def _flat(t: Optional[Ty]) -> Any:
        return "?" if t is None else (t if isinstance(t, str) else tuple([t[0]] + [str(x) for x in t[1]]))

    def _call_type(self, call: ast.Call, ctx: "_Ctx", depth: int) -> Optional[Ty]:
        f = call.func
        if isinstance(f, ast.Name):
            ent = self._entry(f.id, ctx.bindings, ctx.module_index, ctx.own, ctx.shadow | ctx.bound(f.id))
            return self._call_entry(ent, call, ctx)
        if isinstance(f, ast.Attribute):
            mod = self._module_of(f.value, ctx)
            if mod is not None:
                return self._call_entry(self.pack.lookup(mod, f.attr), call, ctx)
            # a class object: `Path.cwd()`, `datetime.now()`
            cls_ty: Optional[Ty] = None
            if isinstance(f.value, ast.Name):
                ent = self._entry(f.value.id, ctx.bindings, ctx.module_index, ctx.own,
                                  ctx.shadow | ctx.bound(f.value.id))
                if ent and ent[0] == "c":
                    cls_ty = ent[1]
            if cls_ty is None and isinstance(f.value, ast.Attribute):
                m2 = self._module_of(f.value.value, ctx)
                ent = self.pack.lookup(m2, f.value.attr) if m2 else None
                if ent and ent[0] == "c":
                    cls_ty = ent[1]
            recv = cls_ty if cls_ty is not None else self.expr_type(f.value, ctx, depth + 1)
            if recv is None:
                return None
            got = self.pack.method(recv, f.attr)
            return got[1] if got else None
        return None

    def _call_entry(self, ent: Optional[list], call: ast.Call, ctx: "_Ctx") -> Optional[Ty]:
        if not ent:
            return None
        kind, target = ent[0], ent[1]
        if kind == "c":
            return target
        if kind == "f":
            if target == "builtins.open":
                return self._open_type(call)
            ret = self.pack.func_ret(target)
            return ret if ret is not None and not (isinstance(ret, str) and ret.startswith("~")) else None
        return None

    @staticmethod
    def _open_type(call: ast.Call) -> Optional[Ty]:
        mode: Any = "r"
        if len(call.args) > 1 and isinstance(call.args[1], ast.Constant):
            mode = call.args[1].value
        for kw in call.keywords:
            if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                mode = kw.value.value
        if not isinstance(mode, str) or len(call.args) > 1 and not isinstance(call.args[1], ast.Constant):
            return None
        return "typing.BinaryIO" if "b" in mode else "io.TextIOWrapper"

    # -- annotations ------------------------------------------------------------------------------------------------

    def ann_type(self, ann: Optional[ast.AST], ctx: "_Ctx") -> Optional[Ty]:
        """A std type an annotation names (`str`, `list[str]`, `Path`, `Optional[logging.Logger]`); None for anything
        the repository could rebind or the pack does not know."""
        if ann is None:
            return None
        if isinstance(ann, ast.Constant) and isinstance(ann.value, str):
            try:
                return self.ann_type(ast.parse(ann.value, mode="eval").body, ctx)
            except Exception as _exc:
                swallowed("analyzer/python_std_flow:ann_type", _exc)
                return None
        if isinstance(ann, ast.Name):
            ent = self._entry(ann.id, ctx.bindings, ctx.module_index, ctx.own, ctx.shadow)
            if ent and ent[0] == "c":
                return ent[1]
            if ent and ent[0] == "t":
                return ent[1]
            return None
        if isinstance(ann, ast.Attribute):
            mod = self._module_of(ann.value, ctx)
            ent = self.pack.lookup(mod, ann.attr) if mod else None
            return ent[1] if ent and ent[0] in ("c", "t") else None
        if isinstance(ann, ast.Subscript):
            leaf = ann.value.id if isinstance(ann.value, ast.Name) else (ann.value.attr if isinstance(ann.value, ast.Attribute) else "")
            sl = ann.slice
            elts = list(sl.elts) if isinstance(sl, ast.Tuple) else [sl]
            if leaf == "Optional":
                return self.ann_type(elts[0], ctx)
            head = self.ann_type(ann.value, ctx)
            if head is None:
                return None
            h = head if isinstance(head, str) else head[0]
            return [h, [self.ann_type(x, ctx) or "?" for x in elts]]
        if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
            l, r = ann.left, ann.right
            if isinstance(r, ast.Constant) and r.value is None:
                return self.ann_type(l, ctx)
            if isinstance(l, ast.Constant) and l.value is None:
                return self.ann_type(r, ctx)
        return None

    # -- the call ---------------------------------------------------------------------------------------------------

    def method_call(self, func: ast.Attribute, ctx: "_Ctx", call_node: Optional[ast.AST] = None) -> Optional[str]:
        """The std class that declares `func.attr` when the receiver's type is a std type (None = not proven)."""
        ctx.current = call_node
        recv = self.expr_type(func.value, ctx)
        if recv is None:
            return None
        got = self.pack.method(recv, func.attr)
        return got[0] if got else None


class _Ctx:
    """Everything `expr_type` reads for one function scope."""

    def __init__(self, bindings: Mapping[str, Any], module_index: Mapping[str, str], own: Any,
                 shadow: Set[str]) -> None:
        self.bindings, self.module_index, self.own, self.shadow = bindings, module_index, own, shadow
        self.env: Dict[str, Ty] = {}
        self.bound_all: Set[str] = set()
        self.module_env: Dict[str, Ty] = {}
        self.comp_env: Dict[int, Dict[str, Ty]] = {}   # id(call node) -> comprehension targets visible to it
        self.current: Optional[ast.AST] = None
        self._comp_ids: Dict[int, Dict[str, Ty]] = {}

    def bound(self, name: str) -> Set[str]:
        return {name} if name in self.bound_all and name not in self.env else set()


def scope_env(flow: PyStdFlow, func_node: ast.AST, *, bindings: Mapping[str, Any], module_index: Mapping[str, str],
              own: Any, shadow: Set[str], module_env: Optional[Mapping[str, Ty]] = None) -> _Ctx:
    """Types of this scope's names: every binding of a name must give the same std type (two passes, so a name can
    be typed from an earlier typed one)."""
    ctx = _Ctx(bindings, module_index, own, set(shadow))
    ctx.module_env = dict(module_env or {})
    types: Dict[str, Set[Any]] = {}
    bad: Set[str] = set()
    bound: Set[str] = set()
    if isinstance(func_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        a = func_node.args
        for arg in list(a.posonlyargs) + list(a.args) + list(a.kwonlyargs) + ([a.vararg] if a.vararg else []) + ([a.kwarg] if a.kwarg else []):
            bound.add(arg.arg)
    # source order, so a name is typed before the statements that use it; the second pass starts from the first's types
    nodes = sorted(_walk_scope(func_node), key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0)))
    for _ in range(2):
        types.clear()
        bad.clear()
        if isinstance(func_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = func_node.args
            for arg in list(a.posonlyargs) + list(a.args) + list(a.kwonlyargs):
                t = flow.ann_type(arg.annotation, ctx)
                if t is None:
                    bad.add(arg.arg)
                else:
                    types.setdefault(arg.arg, set()).add(_key(t))
                    ctx.env[arg.arg] = t
            for extra in ([a.vararg] if a.vararg else []) + ([a.kwarg] if a.kwarg else []):
                bad.add(extra.arg)
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node is not func_node:
                bad.add(node.name)
                bound.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for al in node.names:
                    nm = (al.asname or al.name).split(".")[0]
                    bad.add(nm)
                    bound.add(nm)
            elif isinstance(node, ast.Assign):
                for tgt in node.targets:
                    _bind_target(flow, tgt, ctx, flow.expr_type(node.value, ctx) if isinstance(tgt, ast.Name) else None,
                                 types, bad, bound)
            elif isinstance(node, ast.AnnAssign):
                t = flow.ann_type(node.annotation, ctx) or (flow.expr_type(node.value, ctx) if node.value else None)
                _bind_target(flow, node.target, ctx, t if isinstance(node.target, ast.Name) else None, types, bad, bound)
            elif isinstance(node, ast.AugAssign):
                bound.update(_names(node.target))
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                it_ty = flow.expr_type(node.iter, ctx)
                item = flow.pack.iter_item(it_ty) if it_ty is not None else None
                _bind_loop(flow, node.target, ctx, item, types, bad, bound)
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for it in node.items:
                    if it.optional_vars is None:
                        continue
                    ct = flow.expr_type(it.context_expr, ctx)
                    got = flow.pack.method(ct, "__enter__") if ct is not None else None
                    t = got[1] if got and got[1] is not None else None
                    _bind_target(flow, it.optional_vars, ctx, t if isinstance(it.optional_vars, ast.Name) else None,
                                 types, bad, bound)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                bad.add(node.name)
                bound.add(node.name)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                bad.update(node.names)
                bound.update(node.names)
            elif isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
                bad.add(node.target.id)
                bound.add(node.target.id)
            elif isinstance(node, ast.Delete):
                for t in node.targets:
                    bad.update(_names(t))
            elif isinstance(node, ast.MatchAs if hasattr(ast, "MatchAs") else ()):  # pragma: no cover
                if getattr(node, "name", None):
                    bad.add(node.name)
        ctx.bound_all = bound | bad
        ctx.env = {n: _unkey(next(iter(ts))) for n, ts in types.items() if n not in bad and len(ts) == 1}
    # comprehension targets: visible to every call inside the comprehension (inner comprehensions win)
    for comp in nodes:
        if not isinstance(comp, _COMPS):
            continue
        local: Dict[str, Ty] = {}
        for gen in comp.generators:
            scratch = _Ctx(bindings, module_index, own, set(shadow))
            scratch.env = {**ctx.env, **local}
            scratch.bound_all = ctx.bound_all
            scratch.module_env = ctx.module_env
            it_ty = flow.expr_type(gen.iter, scratch)
            item = flow.pack.iter_item(it_ty) if it_ty is not None else None
            _bind_comp_target(flow, gen.target, item, local)
        names_in = set()
        for gen in comp.generators:
            names_in.update(_names(gen.target))
        for sub in ast.walk(comp):
            if isinstance(sub, ast.Call):
                prev = ctx.comp_env.get(id(sub), {})
                ctx.comp_env[id(sub)] = {**prev, **local, **{n: None for n in names_in if n not in local}}  # type: ignore[dict-item]
        ctx.bound_all |= names_in
    return ctx


def _key(t: Ty) -> Any:
    return t if isinstance(t, str) else (t[0], tuple(_key(x) if not isinstance(x, str) else x for x in t[1]))


def _unkey(k: Any) -> Ty:
    return k if isinstance(k, str) else [k[0], [_unkey(x) for x in k[1]]]


def _names(t: ast.AST) -> Set[str]:
    return {n.id for n in ast.walk(t) if isinstance(n, ast.Name)}


def _bind_target(flow: PyStdFlow, tgt: ast.AST, ctx: _Ctx, t: Optional[Ty], types: Dict[str, Set[Any]],
                 bad: Set[str], bound: Set[str]) -> None:
    for nm in _names(tgt):
        bound.add(nm)
    if isinstance(tgt, ast.Name):
        if t is None:
            bad.add(tgt.id)
        else:
            types.setdefault(tgt.id, set()).add(_key(t))
            ctx.env.setdefault(tgt.id, t)
    else:
        bad.update(_names(tgt))


def _bind_loop(flow: PyStdFlow, tgt: ast.AST, ctx: _Ctx, item: Optional[Ty], types: Dict[str, Set[Any]],
               bad: Set[str], bound: Set[str]) -> None:
    for nm in _names(tgt):
        bound.add(nm)
    if isinstance(tgt, ast.Name):
        _bind_target(flow, tgt, ctx, item, types, bad, bound)
    elif isinstance(tgt, ast.Tuple) and item is not None and head_of(item) == "builtins.tuple" \
            and len(args_of(item)) == len(tgt.elts):
        for el, a in zip(tgt.elts, args_of(item)):
            if isinstance(el, ast.Name):
                _bind_target(flow, el, ctx, None if a == "?" else a, types, bad, bound)
            else:
                bad.update(_names(el))
    else:
        bad.update(_names(tgt))


def _bind_comp_target(flow: PyStdFlow, tgt: ast.AST, item: Optional[Ty], local: Dict[str, Ty]) -> None:
    if isinstance(tgt, ast.Name):
        if item is not None:
            local[tgt.id] = item
    elif isinstance(tgt, ast.Tuple) and item is not None and head_of(item) == "builtins.tuple" \
            and len(args_of(item)) == len(tgt.elts):
        for el, a in zip(tgt.elts, args_of(item)):
            if isinstance(el, ast.Name) and a != "?":
                local[el.id] = a


def call_receiver_ctx(ctx: _Ctx, call: ast.AST) -> _Ctx:
    """`ctx` as seen from one call: the comprehension targets in scope there (None = bound but untyped)."""
    extra = ctx.comp_env.get(id(call))
    if not extra:
        return ctx
    seen = _Ctx(ctx.bindings, ctx.module_index, ctx.own, ctx.shadow)
    seen.env = {**ctx.env, **{k: v for k, v in extra.items() if v is not None}}
    for k, v in extra.items():
        if v is None:
            seen.env.pop(k, None)
    seen.bound_all = ctx.bound_all | set(extra)
    seen.module_env = ctx.module_env
    return seen
