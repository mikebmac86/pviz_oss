# SPDX-License-Identifier: AGPL-3.0-only
# analyzer_store/call_graph_python.py
"""
Python function-level call resolver (PVIZ-005 PASS-7).

Builds the `call_graph_python.json` artifact: a flat list of ResolvedCall
records covering every statically-defensible call site in every Python
NodeFacts file. This module re-parses each Python file's AST directly
(Python's `ast` is the real, mature parser already used elsewhere in this
analyzer); it does not reuse the transient ParsedModule objects built during
nodefacts construction because those discard function-body call evidence by
design (see CALL_GRAPH_ARCHITECTURE.md).

Resolution scope (deliberately conservative — see PASS-7 charter section 4):
  - same-module (same-file) function/class calls
  - imported-function calls (`from pkg.mod import func` / `import pkg.mod as m`)
  - module-qualified calls (`m.func()`)
  - constructor calls to locally-defined / imported classes
  - `self.method()` / `cls.method()` where the enclosing class is statically
    known and the method is defined in that class (or a same-file base class)

Anything else (arbitrary attribute calls on unknown receivers, dynamic
dispatch, decorated redirection, metaprogramming) is left UNRESOLVED or
AMBIGUOUS rather than guessed — false edges are worse than missing edges.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import ast
import builtins
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from adapters.canonical import moduleish_for_path, to_posix
from analyzer import python_ast_cache
from analyzer.python_lexical_scopes import head_name, is_shadowed_at, scope_facts, shadowed_positions
from analyzer.python_import_roots import (
    STATUS_AMBIGUOUS,
    PythonImportResolver,
)
from analyzer_store.call_graph_types import (
    CALL_GRAPH_SCHEMA_VERSION,
    CallStatus,
    ResolvedCall,
    make_symbol_id,
)

_BUILTIN_NAMES = frozenset(dir(builtins))
# PVIZ-228: a string constant spelling `pkg.mod.attr` (mock.patch target).
_DOTTED_MODULE_STRING = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+$")
# PVIZ-228: `# noqa` (bare) or `# noqa: ...F401...` -- an explicit
# intentional-import declaration.
_NOQA_UNUSED_IMPORT = re.compile(r"#\s*noqa(?![:\w])|#\s*noqa\s*:[^#\n]*\bF401\b", re.I)


# ---------------------------------------------------------------------------
# Per-file symbol table
# ---------------------------------------------------------------------------

class _ClassTable:
    """`bases` holds each written base as its exact dotted spelling (PVIZ-166):
    `Base` for a bare name, `mod.Base` / `pkg.mod.Base` for an attribute
    chain (never reduced to the bare `Base`), and `_DYNAMIC_BASE` for an
    attribute base on a non-name expression (`f().Base`). Resolve entries
    only through `_resolve_base_class`."""

    __slots__ = ("name", "bases", "methods", "stubs", "fields", "returns", "properties", "assigned", "callable_fields")

    def __init__(self, name: str) -> None:
        self.name = name
        # methods read as attributes (`@property`, `@cached_property`): with `returns`, a member's declared type
        self.properties: frozenset = frozenset()
        self.bases: List[str] = []
        self.methods: Dict[str, ast.AST] = {}
        # Fork patch 0150: method -> the return annotations (source text) of EVERY definition of it in the
        # class body, typing.overload signatures included. See `_note_return_annotation`.
        self.returns: Dict[str, Tuple[str, ...]] = {}
        # Fork patch 0130: instance field -> its ONE written annotation (source text), None when the class
        # writes several different ones. See `_class_field_annotations`.
        self.fields: Dict[str, Optional[str]] = {}
        # Every instance field the class itself binds (`self.x = ..` in a method, `x: T` / `x = ..` in the body),
        # typed or not. See `_class_assigned_fields`.
        self.assigned: frozenset = frozenset()
        # Accuracy overhaul (DYNAMIC): instance fields that hold a function VALUE chosen at run time -- every
        # `self.x = ..` stores a parameter, a subscript or a `.get(..)` (`self.func = func`). See `_class_callable_fields`.
        self.callable_fields: frozenset = frozenset()
        # CR02 (D-PY1): abstract / NotImplementedError / `...`-only methods (kept after the AST values are freed)
        self.stubs: frozenset = frozenset()


class _FileSymbols:
    """Top-level functions/classes declared in one Python file.

    PVIZ-160 (PASS-49): `module_name_counts` counts every module-scope
    binding statement per name (def/class/import/assignment/loop/with
    target, including those nested in module-level if/try/with blocks), and
    `has_star_import` records a module-scope `from x import *`. `reexports`
    holds the module-scope import bindings that are the ONLY binding of their
    name (filled in by `build_python_call_graph`, which owns the import
    resolver) -- the structural re-export evidence `_resolve_exported`
    follows.

    PVIZ-246 (PASS-89): `shadow_positions` are the file's shadowed name-load
    positions (`shadow_def_only`: those bound only by a nested def/class)
    and `module_assigned` its module-scope names with a
    non-import, non-def/class binding (`python_lexical_scopes.scope_facts`),
    so every pass -- call sites and producer/value-flow inference alike --
    consults one positional shadow model."""

    __slots__ = ("functions", "classes", "module_name_counts", "has_star_import", "reexports",
                 "shadow_positions", "shadow_def_only", "module_assigned", "class_defs", "returns", "decorated",
                 "all_names", "star_modules", "factories")

    def __init__(self) -> None:
        self.functions: Dict[str, ast.AST] = {}
        # Accuracy overhaul (DYNAMIC): names of the file's functions and methods that return one of their own nested
        # functions or a lambda (decorator factories). Computed in pass 1, before the tables drop their trees.
        self.factories: frozenset = frozenset()
        # Fork patch 0150: top-level function -> the return annotations (source text) of every definition
        # of it, typing.overload signatures included.
        self.returns: Dict[str, Tuple[str, ...]] = {}
        # Fork patch 0150: module-level decorated function -> the (file, class, "decorated", None) its name
        # is bound to; only names with ONE module-scope binding. Filled by `_collect_calls_for_file`.
        self.decorated: Dict[str, Tuple[str, str, str, Any]] = {}
        self.classes: Dict[str, _ClassTable] = {}
        self.module_name_counts: Dict[str, int] = {}
        self.has_star_import = False
        # Star imports (recorded gap): `all_names` is the module's literal `__all__` (None: it has none;
        # False: it has one that is not a single literal list of strings, so its exports are unknown).
        # `star_modules` are the canonical module keys of its module-scope `from M import *`, in order.
        self.all_names: Any = None
        self.star_modules: Tuple[str, ...] = ()
        self.reexports: Dict[str, "_ImportBinding"] = {}
        self.shadow_positions: frozenset = frozenset()
        self.shadow_def_only: frozenset = frozenset()
        self.module_assigned: frozenset = frozenset()
        # CR02 (D-PY1): EVERY class statement of the file at any nesting (test-local classes included):
        # (name, written base leaf names, method names) -- the name-level override guard's input.
        self.class_defs: Tuple[Tuple[str, frozenset, frozenset], ...] = ()


_COMPOUND_MODULE_STMTS = (ast.If, ast.Try, ast.With, ast.AsyncWith, ast.For, ast.AsyncFor, ast.While) + (
    (ast.TryStar,) if hasattr(ast, "TryStar") else ()
)


def _module_scope_statements(tree: ast.Module) -> List[ast.stmt]:
    """Every statement executed in module scope: `tree.body` plus the bodies
    of module-level if/try/with/for/while blocks, never the bodies of
    function/class definitions (PVIZ-160)."""
    out: List[ast.stmt] = []
    stack: List[ast.stmt] = list(reversed(tree.body))
    while stack:
        stmt = stack.pop()
        out.append(stmt)
        if isinstance(stmt, _COMPOUND_MODULE_STMTS):
            children: List[ast.stmt] = []
            for attr in ("body", "orelse", "finalbody"):
                children.extend(getattr(stmt, attr, None) or [])
            for handler in getattr(stmt, "handlers", None) or []:
                children.extend(handler.body)
            stack.extend(reversed(children))
    return out


def _target_names(target: ast.AST) -> List[str]:
    return [n.id for n in ast.walk(target) if isinstance(n, ast.Name)]


def _is_overload_stub(node: ast.AST) -> bool:
    """Fork patch 0121: a function decorated with typing.overload (`@overload`, `@typing.overload`,
    `@t.overload`, `@typing_extensions.overload`). Such a definition is a signature for the type checker;
    at run time the name is bound by the implementation that follows the stubs."""
    for dec in getattr(node, "decorator_list", None) or []:
        if isinstance(dec, ast.Name) and dec.id == "overload":
            return True
        if isinstance(dec, ast.Attribute) and dec.attr == "overload" and isinstance(dec.value, ast.Name):
            return True
    return False


def _count_module_bindings(tree: ast.Module, out: _FileSymbols) -> None:
    counts = out.module_name_counts
    for stmt in _module_scope_statements(tree):
        names: List[str] = []
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and _is_overload_stub(stmt):
            # Fork patch 0121: not a binding of its own. Counting the stubs made every overloaded
            # function look multiply bound (`def command` x4 in click/decorators.py), so a call through
            # a package re-export (`click.command(..)`) was never followed to it
            # (python_module_qualified_symbol_not_found).
            continue
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(stmt.name)
        elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for alias in stmt.names:
                if alias.name == "*":
                    out.has_star_import = True
                    continue
                names.append(alias.asname or alias.name.split(".", 1)[0])
        elif isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                names.extend(_target_names(t))
        elif isinstance(stmt, (ast.AnnAssign, ast.AugAssign)):
            names.extend(_target_names(stmt.target))
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            names.extend(_target_names(stmt.target))
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                if item.optional_vars is not None:
                    names.extend(_target_names(item.optional_vars))
        elif isinstance(stmt, ast.Delete):
            for t in stmt.targets:
                names.extend(_target_names(t))
        elif isinstance(stmt, ast.Try) or (hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar)):
            names.extend(h.name for h in stmt.handlers if h.name)
        if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # walrus targets inside module-scope expressions
            for node in ast.walk(stmt):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                    continue
                if isinstance(node, ast.NamedExpr):
                    names.extend(_target_names(node.target))
        for name in names:
            counts[name] = counts.get(name, 0) + 1


# PVIZ-166: placeholder for an attribute base on a non-name expression; it
# never resolves, so such a class's chain stays open.
_DYNAMIC_BASE = "<dynamic>"


def _dotted_name(expr: ast.AST) -> Optional[str]:
    """`a` / `a.b.c` for a pure Name/Attribute chain, else None."""
    parts: List[str] = []
    node = expr
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


_MAX_RETURN_ANNOTATION = 300
_MAX_RETURN_ANNOTATIONS = 12


def _note_return_annotation(table: Dict[str, Tuple[str, ...]], node: ast.AST) -> None:
    """Fork patch 0150: remember the written return annotation of one function definition, as text (the
    tables hold no syntax tree, patch 0032). An overloaded function has one per signature; all are kept
    (bounded), because which signature applies depends on the call."""
    ann = getattr(node, "returns", None)
    if ann is None:
        return
    try:
        text = ast.unparse(ann)
    except Exception:
        return
    if not text or len(text) > _MAX_RETURN_ANNOTATION:
        return
    have = table.get(node.name, ())
    if text not in have and len(have) < _MAX_RETURN_ANNOTATIONS:
        table[node.name] = have + (text,)


def _class_table(node: ast.ClassDef) -> _ClassTable:
    ct = _ClassTable(node.name)
    for base in node.bases:
        if isinstance(base, ast.Subscript):
            # Phase 4 audit G6: `class Sub(Boxed[int])` extends `Boxed`. A subscripted base was skipped, so
            # the class looked as if it had no such parent and an inherited method was "not found".
            # `Generic[T]` itself contributes no members and stays out (as before).
            head = _dotted_name(base.value) if isinstance(base.value, (ast.Name, ast.Attribute)) else None
            if head and head.rsplit(".", 1)[-1] != "Generic":
                ct.bases.append(head)
            continue
        if isinstance(base, (ast.Name, ast.Attribute)):
            ct.bases.append(_dotted_name(base) or _DYNAMIC_BASE)
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            ct.methods[item.name] = item
            _note_return_annotation(ct.returns, item)
    ct.stubs = frozenset(n for n, item in ct.methods.items() if _is_stub_method(item))
    ct.properties = frozenset(
        n for n, item in ct.methods.items()
        if any((_dotted_name(d) or "").rsplit(".", 1)[-1] in ("property", "cached_property")
               for d in item.decorator_list)
    )
    ct.fields = _class_field_annotations(node)
    ct.assigned = _class_assigned_fields(node)
    ct.callable_fields = _class_callable_fields(node)
    return ct


_MAX_FIELD_ANNOTATION = 200


def _class_assigned_fields(node: ast.ClassDef) -> frozenset:
    """Names the class binds as fields, with or without a type: a class-body `x = ..` / `x: T`, and any
    `self.x` that a method stores to. A class that binds a field itself decides what the field holds; the
    classes that inherit it are then not asked (`_self_field_dispatch`)."""
    out: Set[str] = set()
    for item in node.body:
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            out.add(item.target.id)
        elif isinstance(item, ast.Assign):
            out.update(t.id for t in item.targets if isinstance(t, ast.Name))
        elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            params = list(item.args.posonlyargs) + list(item.args.args)
            if not params:
                continue
            self_name = params[0].arg
            for sub in ast.walk(item):
                if (isinstance(sub, ast.Attribute) and isinstance(sub.ctx, ast.Store)
                        and isinstance(sub.value, ast.Name) and sub.value.id == self_name):
                    out.add(sub.attr)
    return frozenset(out)


def _runtime_value_source(value: ast.AST, params: Set[str]) -> Optional[str]:
    """Accuracy overhaul (DYNAMIC): the `dynamic_kind` of a value that can only be known at run time, when `value`
    provably is one -- a parameter (`params`), a subscript (`d[k]`), a `.get(..)` lookup, or `getattr(o, <non-literal>)`.
    None for anything else (a known function, a lambda, a bound method, a constructor, any other call)."""
    if isinstance(value, ast.Name):
        return "parameter" if value.id in params else None
    if isinstance(value, ast.Subscript):
        return "container"
    if isinstance(value, ast.Call):
        f = value.func
        if isinstance(f, ast.Attribute) and f.attr == "get" and value.args:
            return "container"
        if (isinstance(f, ast.Name) and f.id == "getattr" and len(value.args) >= 2
                and not isinstance(value.args[1], ast.Constant)):
            return "computed_name"
    return None


def _class_callable_fields(node: ast.ClassDef) -> frozenset:
    """Accuracy overhaul (DYNAMIC): instance fields of the class that hold a function value chosen at run time:
    every store `self.x = v` in its methods stores a runtime value (`_runtime_value_source`: a parameter of that
    method, a subscript, a `.get(..)`), and the class body neither defines nor assigns `x`. `self.func = func` in
    `__init__`, then `self.func(..)`: the caller decides what runs. A class-body annotation without a value
    (`func: Callable[..]`) declares the field; in a class whose constructor takes its body fields (a dataclass, an
    attrs class, a NamedTuple) a field typed `Callable` is filled by the caller, so it is one such field itself.
    Elsewhere a bare annotation says nothing: subclasses may set it as a class attribute (`_number_class = int`)."""
    field_class = any(
        any(k in (_dotted_name(d.func if isinstance(d, ast.Call) else d) or "") for k in ("dataclass", "attr.s", "define"))
        for d in node.decorator_list
    ) or any((_dotted_name(b) or "").rsplit(".", 1)[-1] == "NamedTuple" for b in node.bases)
    body_names: Set[str] = set()
    good: Set[str] = set()
    bad: Set[str] = set()
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body_names.add(item.name)
        elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            if item.value is not None:
                body_names.add(item.target.id)
            elif field_class and "Callable" in (_dotted_name(item.annotation.value if isinstance(
                    item.annotation, ast.Subscript) else item.annotation) or ""):
                good.add(item.target.id)
        elif isinstance(item, ast.Assign):
            body_names.update(t.id for t in item.targets if isinstance(t, ast.Name))
    for item in node.body:
        if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        a = item.args
        pos = list(a.posonlyargs) + list(a.args)
        if not pos:
            continue
        self_name = pos[0].arg
        params = {p.arg for p in pos[1:] + list(a.kwonlyargs)} | {p.arg for p in (a.vararg, a.kwarg) if p is not None}
        for sub in ast.walk(item):
            targets: List[ast.AST] = []
            value: Optional[ast.AST] = None
            if isinstance(sub, ast.Assign):
                targets, value = list(sub.targets), sub.value
            elif isinstance(sub, ast.AnnAssign) and sub.value is not None:
                targets, value = [sub.target], sub.value
            elif isinstance(sub, (ast.AugAssign, ast.Delete)):
                targets = list(sub.targets) if isinstance(sub, ast.Delete) else [sub.target]
            for t in targets:
                if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == self_name:
                    if value is not None and _runtime_value_source(value, params) is not None:
                        good.add(t.attr)
                    else:
                        bad.add(t.attr)
                elif isinstance(t, (ast.Tuple, ast.List)):
                    bad.update(e.attr for e in t.elts if isinstance(e, ast.Attribute))
    return frozenset(good - bad - body_names)


def _class_field_annotations(node: ast.ClassDef) -> Dict[str, Optional[str]]:
    """Fork patch 0130: the DECLARED type of each instance field of a class, as annotation source text:
      - `name: T` in the class body (dataclass fields, typed attributes);
      - `self.name: T = ...` in a method;
      - `self.name = param` in a method whose parameter `param` is annotated `T`.
    A field with two different annotations gets None (no declared type); an unannotated assignment says
    nothing either way. Kept as text so the table holds no syntax tree (patch 0032)."""
    out: Dict[str, Optional[str]] = {}

    def note(name: str, ann: Optional[ast.AST]) -> None:
        if ann is None:
            return
        try:
            text = ast.unparse(ann)
        except Exception:
            return
        if not text or len(text) > _MAX_FIELD_ANNOTATION:
            return
        if name in out and out[name] != text:
            out[name] = None
        elif name not in out:
            out[name] = text

    for item in node.body:
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            note(item.target.id, item.annotation)
        elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any((_dotted_name(d) or "").rsplit(".", 1)[-1] in ("staticmethod", "classmethod") for d in item.decorator_list):
                continue
            params = list(item.args.posonlyargs) + list(item.args.args)
            if not params:
                continue
            self_name = params[0].arg
            annotated = {a.arg: a.annotation for a in params[1:] + list(item.args.kwonlyargs) if a.annotation is not None}
            for stmt in _walk_without_nested_scopes(item):
                if isinstance(stmt, ast.AnnAssign):
                    t = stmt.target
                    if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == self_name:
                        note(t.attr, stmt.annotation)
                elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.value, ast.Name):
                    t = stmt.targets[0]
                    if (isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == self_name
                            and stmt.value.id in annotated):
                        note(t.attr, annotated[stmt.value.id])
                elif (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.value, ast.Call)
                      and isinstance(stmt.value.func, (ast.Name, ast.Attribute))):
                    # Phase 4 audit G6: `self.store = Store()`. The callee is recorded as the field's type
                    # text; it becomes a type only if it resolves to a CLASS where the field is used (a
                    # factory function resolves to nothing and decides nothing). Two different callees for
                    # one field leave it untyped, like two different annotations.
                    t = stmt.targets[0]
                    if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == self_name:
                        note(t.attr, stmt.value.func)
    return out


def _literal_all(tree: ast.Module) -> Any:
    """The module's `__all__`: a tuple of names when it is bound exactly once, at module scope, to a literal
    list / tuple of strings and never changed; None when the module has no `__all__`; False otherwise
    (`__all__ += ..`, `__all__.append(..)`, a computed value, two assignments): the exports are unknown."""
    found: Any = None
    for stmt in _module_scope_statements(tree):
        targets: List[ast.AST] = []
        value: Optional[ast.AST] = None
        if isinstance(stmt, ast.Assign):
            targets, value = list(stmt.targets), stmt.value
        elif isinstance(stmt, ast.AnnAssign):
            targets, value = [stmt.target], stmt.value
        elif isinstance(stmt, ast.AugAssign):
            if isinstance(stmt.target, ast.Name) and stmt.target.id == "__all__":
                return False
            continue
        elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            f = stmt.value.func
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "__all__":
                return False
            continue
        else:
            continue
        if not any("__all__" in _target_names(t) for t in targets):
            continue
        if found is not None or len(targets) != 1 or not isinstance(targets[0], ast.Name):
            return False
        if not isinstance(value, (ast.List, ast.Tuple)) or not all(
            isinstance(e, ast.Constant) and isinstance(e.value, str) for e in value.elts
        ):
            return False
        found = tuple(e.value for e in value.elts)
    return found


def _collect_file_symbols(tree: ast.Module) -> _FileSymbols:
    out = _FileSymbols()
    _count_module_bindings(tree, out)
    if "__all__" in out.module_name_counts or out.has_star_import:
        out.all_names = _literal_all(tree)
    top_level = set()
    for node in tree.body:
        top_level.add(id(node))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.functions[node.name] = node
            _note_return_annotation(out.returns, node)
        elif isinstance(node, ast.ClassDef):
            out.classes[node.name] = _class_table(node)
    # PVIZ-213 (PASS-71): a class defined inside a module-level if/try/with
    # block is a module class too, but only when that class statement is the
    # name's ONLY module-scope binding (no top-level twin, no `else` branch
    # or `except ImportError` import of the same name): the name can then
    # denote nothing else.
    for node in _module_scope_statements(tree):
        if (isinstance(node, ast.ClassDef) and id(node) not in top_level
                and node.name not in out.classes and out.module_name_counts.get(node.name, 0) == 1):
            out.classes[node.name] = _class_table(node)
    # Phase 4 audit G6: a function defined in every branch of a module-level `if` / `try`
    # (`if WIN: def f(): .. else: def f(): ..`). Each branch binds the same name to a function, and the
    # symbol id is the same for all of them (`<file>#f`), so a call of `f` has one target. Only when EVERY
    # module-scope binding of the name is such a `def`: an import or an assignment of the name elsewhere
    # keeps it unknown.
    nested_defs: Dict[str, List[ast.AST]] = {}
    for node in _module_scope_statements(tree):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and id(node) not in top_level
                and not _is_overload_stub(node)):
            nested_defs.setdefault(node.name, []).append(node)
    for name, defs in nested_defs.items():
        if name not in out.functions and name not in out.classes and out.module_name_counts.get(name, 0) == len(defs):
            out.functions[name] = defs[-1]
            for d in defs:
                _note_return_annotation(out.returns, d)
    defs = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            leafs = set()
            for base in node.bases:
                b = base.value if isinstance(base, ast.Subscript) else base
                name = _dotted_name(b) if isinstance(b, (ast.Name, ast.Attribute)) else None
                if name:
                    leafs.add(name.rsplit(".", 1)[-1])
            methods = frozenset(
                item.name for item in node.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            )
            defs.append((node.name, frozenset(leafs), methods))
    out.class_defs = tuple(defs)
    return out


def _resolve_method_in_class(
    class_table: _ClassTable,
    method_name: str,
    *,
    all_classes: Mapping[str, _ClassTable],
    seen: Optional[set] = None,
) -> bool:
    """Same-file class or same-file base-class method lookup (one level deep,
    recursively through same-file bases only)."""
    if method_name in class_table.methods:
        return True
    seen = seen or set()
    if class_table.name in seen:
        return False
    seen.add(class_table.name)
    for base in class_table.bases:
        base_table = all_classes.get(base)
        if base_table is not None and _resolve_method_in_class(
            base_table, method_name, all_classes=all_classes, seen=seen
        ):
            return True
    return False


def _resolve_method_cross_file(
    file_id: str,
    class_name: str,
    method_name: str,
    *,
    file_cache: Mapping[str, "_FileSymbols"],
    bindings_cache: Mapping[str, Dict[str, "_ImportBinding"]],
    module_index: Mapping[str, str],
    seen: Optional[set] = None,
) -> Optional[Tuple[str, str]]:
    """Resolve `method_name` against `class_name` declared in `file_id`,
    walking same-file AND cross-file bases (PVIZ-056).

    Bases are searched left-to-right, depth-first -- the same order
    `_resolve_method_in_class` already uses for same-file bases, and a
    reasonable Python-MRO-compatible approximation for the non-diamond
    multiple-inheritance case (deterministic, not a guess; see
    MIXIN_RESOLUTION_CONTRACT.md). A base that cannot be structurally
    resolved (dynamic expression, unresolved import, wildcard import)
    contributes nothing and is skipped -- it never produces a false edge,
    only a possible miss.

    Returns (owning_file, owning_class) or None (no evidence / ambiguous
    base chain only).
    """
    seen = seen if seen is not None else set()
    key = (file_id, class_name)
    if key in seen:
        return None
    seen.add(key)

    symbols = file_cache.get(file_id)
    if symbols is None:
        return None
    class_table = symbols.classes.get(class_name)
    if class_table is None:
        return None
    if method_name in class_table.methods:
        return (file_id, class_name)

    own_bindings = bindings_cache.get(file_id) or {}
    for base in class_table.bases:
        target = _resolve_base_class(
            file_id, class_name, base,
            symbols=symbols, own_bindings=own_bindings,
            file_cache=file_cache, module_index=module_index,
        )
        if target is None:
            # Unresolved/dynamic/external base: no structural evidence,
            # skip rather than guess.
            continue
        target_file, origin_name = target
        hit = _resolve_method_cross_file(
            target_file, origin_name, method_name,
            file_cache=file_cache, bindings_cache=bindings_cache,
            module_index=module_index, seen=seen,
        )
        if hit:
            return hit
    return None


# ---------------------------------------------------------------------------
# Import bindings
# ---------------------------------------------------------------------------

class _ImportBinding:
    """One import binding of a local name.

    `submodule` (PVIZ-160): for `from pkg import name`, the canonical
    `module_index` key of `pkg.name` when that dotted path is itself an
    internal module (`from . import b`, `from pkg import d`) -- the imported
    name may then be a module object. `submodules` (PVIZ-160): for a
    plain `import a.b.c` (no `as`), the local name is the top package `a`;
    this maps each dotted remainder ("b", "b.c") to its canonical internal
    module key, so `a.b.c.f()` resolves exactly."""

    __slots__ = ("kind", "module", "original_name", "submodule", "submodules")

    def __init__(
        self,
        kind: str,
        module: str,
        original_name: Optional[str] = None,
        submodule: Optional[str] = None,
        submodules: Optional[Dict[str, str]] = None,
    ) -> None:
        self.kind = kind  # "module" | "from"
        self.module = module
        self.original_name = original_name
        self.submodule = submodule
        self.submodules: Dict[str, str] = dict(submodules or {})


def _package_for_file(module_dotted: str, file_id: str) -> str:
    if file_id.endswith("/__init__.py") or file_id == "__init__.py":
        return module_dotted
    if "." in module_dotted:
        return module_dotted.rsplit(".", 1)[0]
    return ""


def _resolve_relative(level: int, module: Optional[str], package: str) -> Optional[str]:
    """Legacy (resolver-less) relative absolutizer. level=1 is the current
    package; each extra dot climbs one package. PVIZ-090 (PASS-46): a climb
    past the top-level package (or a relative import with no package at all)
    returns None instead of being clamped into an absolute import."""
    parts = [p for p in (package or "").split(".") if p]
    keep = len(parts) - (max(1, level) - 1)
    if keep < 1:
        return None
    base = parts[:keep] + ([p for p in module.split(".") if p] if module else [])
    return ".".join(base)


# Prefix for an import whose module the canonical resolver proved is NOT a
# single internal file (ambiguous candidates, or a relative import that
# cannot be anchored). Never a `module_index` key, so every consumer falls
# through to its existing external/unresolved handling instead of a guess.
_NOT_INTERNAL_PREFIX = "<not-internal>:"


def _canonical_binding_module(
    raw_module: str,
    *,
    level: int,
    rel_module: Optional[str],
    file_id: str,
    resolver: Optional[PythonImportResolver],
    module_index: Optional[Mapping[str, str]],
) -> str:
    """PVIZ-085: map an import's module to the call graph's canonical
    `module_index` key (scan-root dotted path of the resolved file) using the
    shared Python import-root contract. Exact module identity only -- no
    ascend: a binding to a module that does not exist is not internal."""
    if resolver is None or module_index is None:
        return raw_module
    if level > 0:
        res = resolver.resolve_relative(level, rel_module, file_id, allow_ascend=False)
    else:
        res = resolver.resolve(raw_module, file_id, allow_ascend=False)
    if res.internal and res.file_id:
        key = moduleish_for_path(res.file_id)
        if module_index.get(key) == res.file_id:
            return key
        return _NOT_INTERNAL_PREFIX + raw_module
    if level > 0 or res.status == STATUS_AMBIGUOUS:
        return _NOT_INTERNAL_PREFIX + raw_module
    return raw_module


def _internal_module_key(
    dotted: str,
    *,
    level: int,
    file_id: str,
    resolver: Optional[PythonImportResolver],
    module_index: Optional[Mapping[str, str]],
) -> Optional[str]:
    """Canonical `module_index` key when `dotted` (relative when level>0)
    is exactly one internal module file, else None (PVIZ-160)."""
    if resolver is None or module_index is None or not dotted:
        return None
    if level > 0:
        res = resolver.resolve_relative(level, dotted, file_id, allow_ascend=False)
    else:
        res = resolver.resolve(dotted, file_id, allow_ascend=False)
    if res.internal and res.file_id:
        key = moduleish_for_path(res.file_id)
        if module_index.get(key) == res.file_id:
            return key
    return None


def _bindings_from_import_node(
    node: ast.AST,
    *,
    package: str,
    file_id: str,
    resolver: Optional[PythonImportResolver],
    module_index: Optional[Mapping[str, str]],
    previous: Mapping[str, _ImportBinding],
) -> List[Tuple[str, _ImportBinding]]:
    out: List[Tuple[str, _ImportBinding]] = []
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.asname or "." not in alias.name:
                local = alias.asname or alias.name
                module = _canonical_binding_module(
                    alias.name, level=0, rel_module=None, file_id=file_id,
                    resolver=resolver, module_index=module_index,
                )
                out.append((local, _ImportBinding("module", module)))
                continue
            # PVIZ-160: `import a.b.c` binds the TOP package `a` (never
            # `a.b.c`); the dotted submodules stay reachable as `a.b.c.x`.
            top, rest = alias.name.split(".", 1)
            module = _canonical_binding_module(
                top, level=0, rel_module=None, file_id=file_id,
                resolver=resolver, module_index=module_index,
            )
            prev = previous.get(top)
            submodules: Dict[str, str] = (
                dict(prev.submodules) if prev is not None and prev.kind == "module" and prev.module == module else {}
            )
            parts = rest.split(".")
            for i in range(1, len(parts) + 1):
                tail = ".".join(parts[:i])
                key = _internal_module_key(
                    top + "." + tail, level=0, file_id=file_id, resolver=resolver, module_index=module_index,
                )
                if key is not None:
                    submodules[tail] = key
            out.append((top, _ImportBinding("module", module, submodules=submodules)))
    elif isinstance(node, ast.ImportFrom):
        level = node.level or 0
        rel_escaped = False
        if level > 0:
            rel = _resolve_relative(level, node.module, package)
            rel_escaped = rel is None
            target_module = rel if rel is not None else "." * level + (node.module or "")
        else:
            target_module = node.module or ""
        target_module = _canonical_binding_module(
            target_module, level=level, rel_module=node.module, file_id=file_id,
            resolver=resolver, module_index=module_index,
        )
        if rel_escaped and not target_module.startswith(_NOT_INTERNAL_PREFIX):
            # PVIZ-090: an escaping relative import is never internal.
            target_module = _NOT_INTERNAL_PREFIX + target_module
        for alias in node.names:
            if alias.name == "*":
                continue
            local = alias.asname or alias.name
            submodule = None
            if not rel_escaped:
                dotted = f"{node.module}.{alias.name}" if node.module else alias.name
                submodule = _internal_module_key(
                    dotted, level=level, file_id=file_id, resolver=resolver, module_index=module_index,
                )
            out.append((local, _ImportBinding("from", target_module, alias.name, submodule=submodule)))
    return out


def _import_nodes(tree: ast.AST) -> List[ast.AST]:
    """Every `import` / `from ... import` statement, in `ast.walk` order
    (PVIZ-226: walked once and shared by the binding tables; PVIZ-245: once
    per tree held in the per-run AST cache)."""
    return python_ast_cache.import_nodes(tree)


def _collect_import_bindings(
    tree: ast.Module,
    *,
    module_dotted: str,
    file_id: str,
    resolver: Optional[PythonImportResolver] = None,
    module_index: Optional[Mapping[str, str]] = None,
    import_nodes: Optional[List[ast.AST]] = None,
) -> Dict[str, _ImportBinding]:
    bindings: Dict[str, _ImportBinding] = {}
    package = _package_for_file(module_dotted, file_id)

    for node in (import_nodes if import_nodes is not None else _import_nodes(tree)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for local, binding in _bindings_from_import_node(
                node, package=package, file_id=file_id, resolver=resolver,
                module_index=module_index, previous=bindings,
            ):
                bindings[local] = binding
    return bindings


def _collect_binding_multimap(
    tree: ast.Module,
    *,
    module_dotted: str,
    file_id: str,
    resolver: Optional[PythonImportResolver] = None,
    module_index: Optional[Mapping[str, str]] = None,
    import_nodes: Optional[List[ast.AST]] = None,
) -> Tuple[Dict[str, List[_ImportBinding]], Tuple[str, ...]]:
    """PVIZ-213: every import binding of each local name anywhere in the
    file (where `_collect_import_bindings` keeps only the last), and the
    canonical module keys of module-scope `from M import *` statements."""
    package = _package_for_file(module_dotted, file_id)
    multi: Dict[str, List[_ImportBinding]] = {}
    for node in (import_nodes if import_nodes is not None else _import_nodes(tree)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for local, binding in _bindings_from_import_node(
                node, package=package, file_id=file_id, resolver=resolver,
                module_index=module_index, previous={},
            ):
                multi.setdefault(local, []).append(binding)
    return multi, _star_module_keys(
        tree, package=package, file_id=file_id, resolver=resolver, module_index=module_index,
    )


def _star_module_keys(
    tree: ast.Module,
    *,
    package: str,
    file_id: str,
    resolver: Optional[PythonImportResolver],
    module_index: Optional[Mapping[str, str]],
) -> Tuple[str, ...]:
    """The canonical module keys of the module-scope `from M import *` statements, in source order."""
    stars: List[str] = []
    for stmt in _module_scope_statements(tree):
        if isinstance(stmt, ast.ImportFrom) and any(a.name == "*" for a in stmt.names):
            # A star import binds no name; probe it with a placeholder alias
            # to get the same canonical module key a named import would.
            probe = ast.ImportFrom(module=stmt.module, names=[ast.alias(name="_", asname=None)], level=stmt.level)
            for _local, binding in _bindings_from_import_node(
                probe, package=package, file_id=file_id, resolver=resolver,
                module_index=module_index, previous={},
            ):
                if binding.module not in stars:
                    stars.append(binding.module)
    return tuple(stars)


def _expand_star_imports(
    *,
    file_cache: Dict[str, _FileSymbols],
    bindings_cache: Dict[str, Dict[str, _ImportBinding]],
    module_index: Mapping[str, str],
    pending_reexports: Mapping[str, Dict[str, _ImportBinding]],
) -> None:
    """Recorded gap: `from M import *`.

    A star import bound no name, so a call of a starred name was UNRESOLVED and a file with a star import
    re-exported nothing (`pkg/__init__.py: from .core import *` hid all of `core` from `from pkg import f`).

    When EVERY star import of a file names an internal module whose exports are statically known, the
    star is the list of names it binds: the module's literal `__all__`, or without one every public
    (no leading underscore) module-scope name, its own expanded stars included. Each such name becomes an
    ordinary `from M import name` binding of the importing file (and a re-export of it), unless the file
    binds the name itself. A later star wins over an earlier one, as at run time.

    A file keeps today's behaviour (no binding, no re-export) when one of its stars is external or
    ambiguous, reaches a module whose `__all__` is computed, or is part of an import cycle: the names
    are then not known, and nothing is guessed."""
    exported: Dict[str, Optional[frozenset]] = {}
    visiting: Set[str] = set()

    def exports(file_id: str) -> Optional[frozenset]:
        if file_id in exported:
            return exported[file_id]
        symbols = file_cache.get(file_id)
        if symbols is None or file_id in visiting:
            return None
        visiting.add(file_id)
        try:
            starred: Dict[str, str] = {}
            known = symbols.all_names is not False
            for key in symbols.star_modules:
                target = module_index.get(key)
                names = exports(target) if target and target != file_id else None
                if names is None:
                    known = False
                    break
                for name in names:
                    starred[name] = key
            if not known:
                exported[file_id] = None
                return None
            if symbols.star_modules:
                bindings = bindings_cache.setdefault(file_id, {})
                reexports = dict(pending_reexports.get(file_id) or {})
                for name in sorted(starred):
                    if symbols.module_name_counts.get(name, 0) or name in bindings:
                        continue
                    binding = _ImportBinding("from", starred[name], name)
                    bindings[name] = binding
                    reexports[name] = binding
                symbols.reexports = reexports
                symbols.has_star_import = False
            if symbols.all_names is not None:
                result = frozenset(symbols.all_names)
            else:
                result = frozenset(
                    n for n in set(symbols.module_name_counts) | set(starred) if not n.startswith("_")
                )
            exported[file_id] = result
            return result
        finally:
            visiting.discard(file_id)

    for file_id in sorted(file_cache):
        if file_cache[file_id].star_modules:
            exports(file_id)


def _collect_module_reexports(
    tree: ast.Module,
    *,
    module_dotted: str,
    file_id: str,
    symbols: _FileSymbols,
    resolver: Optional[PythonImportResolver],
    module_index: Optional[Mapping[str, str]],
    ignore_star: bool = False,
) -> Dict[str, _ImportBinding]:
    """PVIZ-160/PVIZ-091: module-scope import bindings that are the only
    module-scope binding of their name in this file (no def/class/assignment/
    second import of it, no star import in the file). Only these are followed
    as re-exports -- a name rebound anywhere at module scope is not.
    `ignore_star`: compute them for a file with a star import too (used once its stars are expanded,
    `_expand_star_imports`)."""
    if symbols.has_star_import and not ignore_star:
        return {}
    package = _package_for_file(module_dotted, file_id)
    out: Dict[str, _ImportBinding] = {}
    for stmt in _module_scope_statements(tree):
        if not isinstance(stmt, (ast.Import, ast.ImportFrom)):
            continue
        for local, binding in _bindings_from_import_node(
            stmt, package=package, file_id=file_id, resolver=resolver,
            module_index=module_index, previous={},
        ):
            if symbols.module_name_counts.get(local, 0) == 1:
                out[local] = binding
    return out


_MAX_REEXPORT_HOPS = 8


def _resolve_exported(
    target_file: Optional[str],
    name: str,
    *,
    module_index: Mapping[str, str],
    file_cache: Mapping[str, _FileSymbols],
    trail: Optional[List[str]] = None,
) -> Optional[Tuple[str, str, bool]]:
    """`name` as seen from module `target_file`: the declaring
    (file_id, name, followed_reexport) for a top-level function/class,
    following structural `from x import name` re-exports (package
    `__init__` facades) hop by hop (PVIZ-160/PVIZ-091). Never a guess: only
    the unique module-scope binding of the name is followed; anything else
    (assignment, star import, module object, external module) is None.
    `trail`, when given, receives each re-exporting file that was followed."""
    seen: set = set()
    followed = False
    while target_file and len(seen) <= _MAX_REEXPORT_HOPS:
        if (target_file, name) in seen:
            return None
        seen.add((target_file, name))
        symbols = file_cache.get(target_file)
        if symbols is None:
            return None
        if name in symbols.functions or name in symbols.classes:
            if symbols.module_name_counts.get(name, 1) != 1 and followed:
                return None
            return target_file, name, followed
        b = symbols.reexports.get(name)
        if b is None or b.kind != "from":
            return None
        if trail is not None:
            trail.append(target_file)
        target_file = module_index.get(b.module)
        name = b.original_name or name
        followed = True
    return None


# ---------------------------------------------------------------------------
# Call-site visitor
# ---------------------------------------------------------------------------

class _EnclosingScope:
    __slots__ = ("kind", "name", "class_name")

    def __init__(self, kind: str, name: str, class_name: Optional[str]) -> None:
        self.kind = kind  # "function" | "method"
        self.name = name
        self.class_name = class_name


def _build_module_index(nodes: Mapping[str, Any]) -> Dict[str, str]:
    """dotted module name -> file_id, for every known Python NodeFacts node."""
    index: Dict[str, str] = {}
    for nid, node in nodes.items():
        file_id = _node_file_id(node, nid)
        if not file_id or not file_id.endswith(".py"):
            continue
        mod = moduleish_for_path(file_id)
        if mod and mod not in index:
            index[mod] = file_id
    return index


def _node_file_id(node: Any, nid: str) -> str:
    if isinstance(node, Mapping):
        return str(node.get("file") or node.get("id") or nid)
    return str(getattr(node, "file", None) or getattr(node, "id", None) or nid)


def _top_level_target(
    name: str,
    *,
    own_symbols: _FileSymbols,
    own_file_id: str,
) -> Optional[Tuple[str, str]]:
    """Resolve a bare name against this file's own top-level symbols."""
    if name in own_symbols.functions:
        return own_file_id, make_symbol_id(own_file_id, name=name)
    if name in own_symbols.classes:
        return own_file_id, make_symbol_id(own_file_id, name=name)
    return None


def _resolve_module_qualified(
    module_token: str,
    attr_name: str,
    *,
    module_index: Mapping[str, str],
    file_cache: Mapping[str, _FileSymbols],
) -> Tuple[str, Optional[str], Optional[str], float, str]:
    """
    Resolve `<module_token>.<attr_name>(...)`.

    Returns (status, callee_file, callee_symbol, confidence, reason).
    """
    target_file = module_index.get(module_token)
    if not target_file:
        return CallStatus.EXTERNAL.value, None, None, 0.9, "python_external_module"

    target_symbols = file_cache.get(target_file)
    if target_symbols is None:
        return CallStatus.UNRESOLVED.value, None, None, 0.3, "python_target_module_not_parsed"

    exported = _resolve_exported(target_file, attr_name, module_index=module_index, file_cache=file_cache)
    if exported is not None:
        decl_file, decl_name, followed = exported
        return (
            CallStatus.RESOLVED_INTERNAL.value,
            decl_file,
            make_symbol_id(decl_file, name=decl_name),
            0.85 if followed else 0.9,
            # PVIZ-160: reached through a structural package re-export.
            "python_reexported_symbol_call" if followed else "python_module_qualified_call",
        )

    return CallStatus.UNRESOLVED.value, None, None, 0.4, "python_module_qualified_symbol_not_found"


def _site_shadowed(
    head: Optional[ast.Name],
    lexical_shadowed: frozenset,
    shadowed: set,
    *,
    own_symbols: "_FileSymbols",
    bindings: Mapping[str, Any],
) -> set:
    """PVIZ-216/PVIZ-246: the shadowed-name set for ONE site whose head name
    load is `head`: the scope-wide base `shadowed` (empty in function bodies;
    the module-assigned names for module-scope code) plus `head` itself when
    its position is a shadowed load (`python_lexical_scopes`: nearest
    binding is a local non-import one, or a module-scope import rebound at
    module scope). Positional, so a binding in a nested scope never
    suppresses a load in the enclosing body. A load whose local binding is
    only a nested def/class name is shadowed only when the name could
    otherwise resolve (an import, a module-scope binding, a builtin, a star
    import): a purely local helper keeps its status (PVIZ-216)."""
    if not is_shadowed_at(lexical_shadowed, head) or head.id in shadowed:
        return shadowed
    if is_shadowed_at(own_symbols.shadow_def_only, head) and not (
        head.id in bindings or head.id in own_symbols.module_name_counts
        or head.id in _BUILTIN_NAMES or own_symbols.has_star_import
    ):
        return shadowed
    return shadowed | {head.id}


def _resolve_constructor_target(
    func_expr: ast.AST,
    *,
    own_symbols: _FileSymbols,
    bindings: Dict[str, _ImportBinding],
    module_index: Mapping[str, str],
    file_cache: Mapping[str, _FileSymbols],
    own_file_id: str,
    shadowed: set,
) -> Optional[Tuple[str, str]]:
    """Resolve a constructor-call callee (`Class(...)` / `mod.Class(...)`) to
    a structurally-proven (file_id, class_name), or None.

    Never guesses: a bare name only resolves if it is this file's own class,
    or an import binding whose origin is a class actually declared in the
    target file. A name that is itself reassigned anywhere in the enclosing
    function (`shadowed`) is never treated as a class reference, even if it
    happens to also be an import/class name at module scope (PVIZ-057
    "constructor name shadowed locally" negative fixture).
    """
    if isinstance(func_expr, ast.Name):
        name = func_expr.id
        if name in shadowed:
            return None
        if name in own_symbols.classes:
            return (own_file_id, name)
        b = bindings.get(name)
        if b is not None and b.kind == "from":
            return _exported_class(module_index.get(b.module), b.original_name or name,
                                   module_index=module_index, file_cache=file_cache)
        return None
    if isinstance(func_expr, ast.Attribute):
        module_key = _module_object_key(func_expr.value, bindings=bindings, shadowed=shadowed, file_cache=file_cache,
                                        module_index=module_index)
        if module_key is not None:
            return _exported_class(module_index.get(module_key), func_expr.attr,
                                   module_index=module_index, file_cache=file_cache)
        return None
    return None


def _exported_class(
    target_file: Optional[str],
    name: str,
    *,
    module_index: Mapping[str, str],
    file_cache: Mapping[str, _FileSymbols],
    trail: Optional[List[str]] = None,
) -> Optional[Tuple[str, str]]:
    """(declaring file, class name) of class `name` as seen from module
    `target_file`, following structural re-exports; None otherwise."""
    exported = _resolve_exported(target_file, name, module_index=module_index, file_cache=file_cache, trail=trail)
    if exported is None:
        return None
    decl_file, decl_name, _followed = exported
    decl_symbols = file_cache.get(decl_file)
    if decl_symbols is None or decl_name not in decl_symbols.classes:
        return None
    return decl_file, decl_name


def _resolve_base_class(
    file_id: str,
    class_name: str,
    base: str,
    *,
    symbols: _FileSymbols,
    own_bindings: Mapping[str, _ImportBinding],
    file_cache: Mapping[str, _FileSymbols],
    module_index: Mapping[str, str],
    trail: Optional[List[str]] = None,
) -> Optional[Tuple[str, str]]:
    """(declaring file, class name) of one `_ClassTable.bases` entry of
    `class_name` in `file_id`, or None. The single base-resolution rule
    shared by the method resolver, the subclass index and the chain-closure
    check:
      - bare `Base`: a same-file class (other than the class itself), else
        a `from` import binding of a class (re-exports followed);
      - dotted `mod.Base` (PVIZ-166): the head must be an exact module
        object (`_module_object_key`; a head rebound at module scope is
        not) and `Base` a class of that module. The bare `Base` is never
        looked up for a dotted base, so a same-file or imported `Base`
        cannot capture it.
    Anything else (dynamic, external, unresolved) is None."""
    head, dot, attr = base.rpartition(".")
    if not dot:
        if base in symbols.classes and base != class_name:
            return (file_id, base)
        b = own_bindings.get(base)
        if b is None or b.kind != "from":
            return None
        return _exported_class(module_index.get(b.module), b.original_name or base,
                               module_index=module_index, file_cache=file_cache, trail=trail)
    parts = head.split(".")
    expr: ast.AST = ast.Name(id=parts[0], ctx=ast.Load())
    for part in parts[1:]:
        expr = ast.Attribute(value=expr, attr=part, ctx=ast.Load())
    shadowed = {parts[0]} if symbols.module_name_counts.get(parts[0], 0) > 1 else set()
    module_key = _module_object_key(expr, bindings=own_bindings, shadowed=shadowed,
                                    file_cache=file_cache, module_index=module_index)
    if module_key is None:
        return None
    return _exported_class(module_index.get(module_key), attr,
                           module_index=module_index, file_cache=file_cache, trail=trail)


_INTERNAL_TOP_PACKAGES: Dict[int, frozenset] = {}


def _external_import_root(
    expr: ast.AST, *, bindings: Mapping[str, _ImportBinding], shadowed: set, module_index: Mapping[str, str],
) -> bool:
    """Fork patch 0130: `expr` is an attribute chain (`a.b`, `a.b.c`) whose root name is bound, and not
    rebound, by an import from a module OUTSIDE the repository: neither that module nor any module of
    its top-level package is in `module_index`. A relative import, an internal package and a locally
    rebound name are never external here."""
    node = expr
    hops = 0
    while isinstance(node, ast.Attribute):
        node = node.value
        hops += 1
    if hops == 0 or not isinstance(node, ast.Name) or node.id in shadowed:
        return False
    b = bindings.get(node.id)
    module = str(getattr(b, "module", "") or "") if b is not None else ""
    if not module or module.startswith("."):
        return False
    tops = _INTERNAL_TOP_PACKAGES.get(id(module_index))
    if tops is None:
        if len(_INTERNAL_TOP_PACKAGES) > 8:
            _INTERNAL_TOP_PACKAGES.clear()
        tops = _INTERNAL_TOP_PACKAGES[id(module_index)] = frozenset(str(k).split(".", 1)[0] for k in module_index)
    return module not in module_index and module.split(".", 1)[0] not in tops


def _module_object_key(
    expr: ast.AST,
    *,
    bindings: Mapping[str, _ImportBinding],
    shadowed: set,
    file_cache: Mapping[str, _FileSymbols],
    module_index: Mapping[str, str],
) -> Optional[str]:
    """Canonical `module_index` key of the module object `expr` denotes, or
    None (PVIZ-160). Exact forms only:
      - `m` bound by `import pkg.mod as m` / `import mod`;
      - `pkg.mod[.sub]` under a plain `import pkg.mod[.sub]` (top-package
        binding with the dotted submodule recorded at import time);
      - `b` bound by `from pkg import b` where `pkg.b` is itself an internal
        module and `pkg/__init__` binds no other `b` at module scope (an
        attribute of the package would shadow the submodule).
    A locally rebound name is never a module object here."""
    chain: List[str] = []
    node = expr
    while isinstance(node, ast.Attribute):
        chain.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name) or node.id in shadowed:
        return None
    b = bindings.get(node.id)
    if b is None:
        return None
    chain.reverse()
    if b.kind == "module":
        if not chain:
            return b.module
        return b.submodules.get(".".join(chain))
    if chain or not b.submodule:
        return None
    package_file = module_index.get(b.module)
    package_symbols = file_cache.get(package_file) if package_file else None
    origin = b.original_name or node.id
    if package_symbols is not None and package_symbols.module_name_counts.get(origin, 0):
        pkg_binding = package_symbols.reexports.get(origin)
        if pkg_binding is None or pkg_binding.submodule != b.submodule:
            return None
    return b.submodule


class _DictShape:
    """A structurally-proven literal-key -> value-provenance dict shape
    (PVIZ-068). `items` maps a literal string key to a `(file_id, class_name,
    evidence_kind)` TYPE triple -- the same shape already used for plain
    local-variable bindings, so a value extracted from a `_DictShape` via a
    literal-key subscript slots directly back into the regular `env` dict
    with no new downstream machinery. A key with no provable value is simply
    absent from `items` (per-key granularity -- one unresolvable key never
    poisons its siblings)."""

    __slots__ = ("items",)

    def __init__(self, items: Dict[str, Tuple[str, str, str]]) -> None:
        self.items = items

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _DictShape) and self.items == other.items

    def __hash__(self) -> int:
        return hash(tuple(sorted(self.items.items())))


class _TupleShape(_DictShape):
    """A structurally-proven returned tuple: `return journal, manager` where the elements are proven
    instances. `items` maps a position (`"#0"`, `"#1"`, ..) to its TYPE triple; a position with no provable
    value is absent, as a dict key is. `size` is the written length, so only an unpacking of exactly that many
    names binds anything. The keys cannot be written as a literal string subscript by accident (`t["#0"]` on a
    tuple is not valid Python), so the dict-shape extraction rules never read a tuple shape."""

    __slots__ = ("size",)

    def __init__(self, items: Dict[str, Tuple[str, str, str]], size: int) -> None:
        super().__init__(items)
        self.size = size

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _TupleShape) and self.size == other.size and self.items == other.items

    def __hash__(self) -> int:
        return hash((self.size, tuple(sorted(self.items.items()))))


_MUTATING_DICT_METHODS = frozenset({"update", "pop", "popitem", "clear", "setdefault"})


def _resolve_producer_call_target(
    func_expr: ast.AST,
    *,
    own_file_id: str,
    own_symbols: _FileSymbols,
    bindings: Dict[str, _ImportBinding],
    module_index: Mapping[str, str],
    producer_index: Mapping[Tuple[str, Optional[str], str], Tuple[str, str, str, float]],
    shadowed: set,
) -> Optional[Tuple[str, str, str, float]]:
    """Resolve a call target that is itself a known producer (PVIZ-017):
    a plain function or a classmethod factory already proven, elsewhere in
    `producer_index`, to construct a single concrete class. Never guesses --
    only a structurally-bound name/attribute (same-file, imported, aliased,
    module-qualified, or `ClassName.method()`) is considered.

    `producer_index` keys are `(file_id, owner_class_or_None, func_name)`;
    values are `(produced_file, produced_class, evidence_kind, confidence)`.
    """
    if isinstance(func_expr, ast.Name):
        name = func_expr.id
        if name in shadowed:
            return None
        hit = producer_index.get((own_file_id, None, name))
        if hit is not None:
            return hit
        b = bindings.get(name)
        if b is not None and b.kind == "from":
            target_file = module_index.get(b.module)
            if target_file:
                origin_name = b.original_name or name
                hit = producer_index.get((target_file, None, origin_name))
                if hit is not None:
                    return hit
        return None
    if isinstance(func_expr, ast.Attribute):
        if isinstance(func_expr.value, ast.Name):
            base = func_expr.value.id
            if base in shadowed:
                return None
            if base in own_symbols.classes:
                hit = producer_index.get((own_file_id, base, func_expr.attr))
                if hit is not None:
                    return hit
                return None
            b = bindings.get(base)
            if b is not None:
                if b.kind == "module":
                    target_file = module_index.get(b.module)
                    if target_file:
                        hit = producer_index.get((target_file, None, func_expr.attr))
                        if hit is not None:
                            return hit
                elif b.kind == "from":
                    target_file = module_index.get(b.module)
                    if target_file:
                        origin_name = b.original_name or base
                        hit = producer_index.get((target_file, origin_name, func_expr.attr))
                        if hit is not None:
                            return hit
        return None
    return None


class _ConstructorBinder:
    """Tracks `name = Class(...)` / `name = factory(...)` /
    `name = other_bound_name` local bindings across one function body
    (PVIZ-057, extended by PVIZ-017/PVIZ-060 for factory/fixture producer
    evidence), branch-aware so that control-flow ambiguity never produces a
    false edge.

    Design (see CROSS_FILE_INSTANCE_BINDING_CONTRACT.md and
    FACTORY_CONSTRUCTION_CONTRACT.md):
      - Straight-line reassignment: last write wins, and a write to an
        unresolvable RHS explicitly clears any prior binding (so
        `x = Store(); x = unknown()` ends with `x` unbound, not stale).
      - `if/else`: each branch is evaluated from a snapshot of the
        pre-if environment; after the construct, a name only keeps a
        binding if both branches agree on the exact same (file, class) --
        otherwise it is dropped (ambiguous). Branches that agree on
        (file, class) but reached it via different evidence kinds (e.g. one
        direct constructor, one factory) still agree on "what" the receiver
        holds and are kept, with the kind downgraded to "factory" (the more
        conservative label) rather than dropped.
      - `for`/`while`: the loop body may run zero or more times, so the
        post-loop environment is the merge of "didn't run" (pre-loop state)
        and "ran the body once" -- same agree-or-drop merge rule.
      - `try`: the body is treated as the straight-line path; each handler
        is merged against the post-body state with the same agree-or-drop
        rule (an exception may interrupt the body at any point).
      - Nested function/class scopes are not descended into: a name bound
        inside a nested scope is a different variable, not a continuation
        of the enclosing function's binding.

    Environment values are either `(file_id, class_name, evidence_kind)` TYPE
    triples or `_DictShape` instances (PVIZ-068). `evidence_kind` for a TYPE
    triple is one of "direct_constructor" (PVIZ-057, unchanged), "factory"
    (PVIZ-017: bound via a call to a proven producer function/classmethod),
    "pytest_fixture" (PVIZ-060: seeded from a parameter name that
    structurally resolves to exactly one visible pytest fixture), "container"
    (PVIZ-068: extracted via a literal-key subscript from a known
    `_DictShape`), "param_direct" (PVIZ-068: seeded parameter value whose
    originating call-site argument was itself fresh construction/container
    evidence -- a single hop from real evidence into a parameter), or
    "param_forwarded" (PVIZ-068: seeded parameter value whose originating
    call-site argument was itself a plain forwarded parameter in the
    caller -- two or more hops of pass-through).

    When `collect_returns=True`, `self.returns` accumulates one entry per
    `return <expr>` statement encountered (in the same block-structured,
    branch-aware traversal), used by `_infer_producer` to decide whether
    this function body itself is a provable producer. Each entry is either
    `None` (unresolved/ambiguous/bare-`return None` -- kills agreement) or
    `((file_id, class_name), kind_tag)` where `kind_tag` is one of
    "direct_constructor", "local_constructed", "chain", "classmethod", or
    "fixture_chain". In parallel, `self.dict_returns` accumulates one entry
    per return statement too (PVIZ-068): `None`, or a `_DictShape` -- used by
    `_infer_dict_return_shape` to decide whether this function body proves a
    single, unambiguous returned dict shape (section 11).
    """

    __slots__ = (
        "own_symbols", "bindings", "module_index", "file_cache", "own_file_id", "shadowed",
        "collect_returns", "collect_yields", "enclosing_class", "cls_param", "producer_index",
        "param_names", "fixture_param_lookup", "returns", "dict_return_index", "dict_returns",
        "call_seed_sink", "lexical_shadowed", "bindings_cache",
    )

    def __init__(
        self,
        *,
        own_symbols: _FileSymbols,
        bindings: Dict[str, _ImportBinding],
        module_index: Mapping[str, str],
        file_cache: Mapping[str, _FileSymbols],
        own_file_id: str,
        shadowed: set,
        collect_returns: bool = False,
        enclosing_class: Optional[str] = None,
        cls_param: Optional[str] = None,
        producer_index: Optional[Mapping[Tuple[str, Optional[str], str], Tuple[str, str, str, float]]] = None,
        param_names: Optional[set] = None,
        fixture_param_lookup: Optional[Any] = None,
        dict_return_index: Optional[Mapping[Tuple[str, Optional[str], str], "_DictShape"]] = None,
        call_seed_sink: Optional[Any] = None,
        lexical_shadowed: frozenset = frozenset(),
        bindings_cache: Optional[Mapping[str, Dict[str, _ImportBinding]]] = None,
    ) -> None:
        self.lexical_shadowed = lexical_shadowed
        # Fork patch 0150: given only by the call-site pass; with it, a decorated `def` binds its name
        # to the class its decorator declares (`_decorated_name_class`).
        self.bindings_cache = bindings_cache
        self.own_symbols = own_symbols
        self.bindings = bindings
        self.module_index = module_index
        self.file_cache = file_cache
        self.own_file_id = own_file_id
        self.shadowed = shadowed
        self.collect_returns = collect_returns
        self.collect_yields = False
        self.enclosing_class = enclosing_class
        self.cls_param = cls_param
        self.producer_index = producer_index
        self.param_names = param_names or set()
        self.fixture_param_lookup = fixture_param_lookup
        self.dict_return_index = dict_return_index
        # PVIZ-068 section 5/6/7: optional `(call_node, env) -> None`
        # callback invoked for every `ast.Call` this binder resolves a
        # value for (assignment RHS, return value, bare-statement call) --
        # used only by `_build_value_flow_seeds` to observe argument
        # provenance at real call sites without a second AST walk.
        self.call_seed_sink = call_seed_sink
        self.returns: List[Optional[Tuple[Tuple[str, str], str]]] = []
        self.dict_returns: List[Optional["_DictShape"]] = []

    def run(
        self, func_node: ast.AST, *, initial_env: Optional[Dict[str, Tuple[str, str, str]]] = None
    ) -> Dict[str, Tuple[str, str, str]]:
        env: Dict[str, Tuple[str, str, str]] = dict(initial_env) if initial_env else {}
        body = getattr(func_node, "body", None)
        if isinstance(body, list):
            self._process_block(body, env)
        return env

    def _process_block(self, stmts: List[ast.stmt], env: Dict[str, Tuple[str, str, str]]) -> None:
        for stmt in stmts:
            self._process_stmt(stmt, env)

    def _process_stmt(self, stmt: ast.AST, env: Dict[str, Tuple[str, str, str]]) -> None:
        if isinstance(stmt, ast.Assign):
            self._process_assign(stmt.targets, stmt.value, env)
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            self._process_assign([stmt.target], stmt.value, env)
        elif isinstance(stmt, ast.AugAssign):
            if isinstance(stmt.target, ast.Name):
                env.pop(stmt.target.id, None)
        elif isinstance(stmt, ast.Return):
            if self.collect_returns:
                self.returns.append(self._resolve_return(stmt.value, env))
                self.dict_returns.append(self._resolve_dict_return(stmt.value, env))
        elif isinstance(stmt, ast.Expr):
            if self.collect_returns and self.collect_yields and isinstance(stmt.value, ast.Yield)                     and stmt.value.value is not None:
                # accuracy overhaul (Python): a generator fixture's one `yield app` is its value
                self.returns.append(self._resolve_return(stmt.value.value, env))
            self._process_expr_stmt(stmt.value, env)
        elif isinstance(stmt, ast.If):
            env_body = dict(env)
            self._process_block(stmt.body, env_body)
            env_else = dict(env)
            self._process_block(stmt.orelse, env_else)
            self._merge_into(env, [env_body, env_else])
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            if isinstance(stmt.target, ast.Name):
                env.pop(stmt.target.id, None)
            env_loop = dict(env)
            self._process_block(stmt.body, env_loop)
            self._merge_into(env, [env, env_loop])
            self._process_block(stmt.orelse, env)
        elif isinstance(stmt, ast.While):
            env_loop = dict(env)
            self._process_block(stmt.body, env_loop)
            self._merge_into(env, [env, env_loop])
            self._process_block(stmt.orelse, env)
        elif isinstance(stmt, ast.Try):
            self._process_block(stmt.body, env)
            env_after_body = dict(env)
            handler_envs = []
            for handler in stmt.handlers:
                env_h = dict(env_after_body)
                self._process_block(handler.body, env_h)
                handler_envs.append(env_h)
            if handler_envs:
                self._merge_into(env, [env_after_body] + handler_envs)
            self._process_block(stmt.orelse, env)
            self._process_block(stmt.finalbody, env)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            self._process_block(stmt.body, env)
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and self.bindings_cache is not None:
            # Fork patch 0150: `@click.group()` / `def cli(): ..` binds `cli` to what the decorator
            # returns, not to a function. The body stays a distinct scope (not descended into).
            hit = self._decorated_name_class(stmt, env)
            if hit is not None:
                env[stmt.name] = (hit[0], hit[1], "decorated", None)
            else:
                env.pop(stmt.name, None)
        # FunctionDef/AsyncFunctionDef/ClassDef/Lambda: distinct scope, not
        # descended into.

    def _decorated_name_class(self, stmt: ast.AST, env: Dict[str, Any]) -> Optional[Tuple[str, str]]:
        """Fork patch 0150: the internal class a decorated function's NAME is bound to, read from the
        declared return type of its outermost decorator (the last one applied):

            @group()            def group(..) -> Callable[[F], Group]       `cli` is a Group
            def cli(): ..
            @cli.command()      def command(self, ..) -> Callable[[F], Command]   (method of cli's class)
            @register           def register(f) -> Handler                  bare decorator: the type itself

        The decorator must resolve structurally (same file, an import, a module attribute, a package
        re-export, or a method of a name this binder has already typed), and its return annotations - all
        signatures of an overloaded function - must name exactly ONE internal class in the position that
        matches the use (the result of the returned callable for `@d(..)`, the return type for `@d`).
        A type variable or an external type names no class; two classes are no answer. None otherwise."""
        decs = getattr(stmt, "decorator_list", None) or []
        if not decs or self.bindings_cache is None:
            return None
        dec = decs[0]
        called = isinstance(dec, ast.Call)
        target = dec.func if called else dec
        where = self._function_returns(target, env)
        if where is None:
            return None
        decl_file, texts = where
        symbols = self.file_cache.get(decl_file)
        if symbols is None or not texts:
            return None
        return _declared_result_class(
            texts, called=called, symbols=symbols, bindings=self.bindings_cache.get(decl_file) or {},
            module_index=self.module_index, file_cache=self.file_cache, file_id=decl_file,
        )

    def _annotated_call_result(self, func: ast.AST, env: Dict[str, Any]) -> Optional[Tuple[str, str]]:
        """Accuracy overhaul (Python): `return recv.method(..)` (or `return helper(..)`) -- the ONE internal class
        the callee's written return annotation names (`def test_client(self) -> FlaskClient`). The receiver is a
        name this binder has typed, or a parameter that is a visible pytest fixture with a proven type. A
        declared type, not one proven by construction: its own lower-confidence producer kind."""
        if self.bindings_cache is None:
            return None
        probe = env
        if (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id not in env
                and self.fixture_param_lookup is not None and func.value.id in self.param_names):
            fx = self.fixture_param_lookup(func.value.id)
            if fx is not None:
                probe = dict(env)
                probe[func.value.id] = (fx[0], fx[1], "pytest_fixture")
        where = self._function_returns(func, probe)
        if where is None:
            return None
        decl_file, texts = where
        symbols = self.file_cache.get(decl_file)
        if symbols is None or not texts:
            return None
        return _declared_result_class(
            texts, called=False, symbols=symbols, bindings=self.bindings_cache.get(decl_file) or {},
            module_index=self.module_index, file_cache=self.file_cache, file_id=decl_file,
        )

    def _function_returns(self, expr: ast.AST, env: Dict[str, Any]) -> Optional[Tuple[str, Tuple[str, ...]]]:
        """(declaring file, return annotation texts) of the function or method `expr` names, or None."""
        site_shadowed = self._shadowed_for(expr)
        if isinstance(expr, ast.Name):
            name = expr.id
            if name in env or name in site_shadowed:
                return None
            if name in self.own_symbols.functions:
                return self.own_file_id, self.own_symbols.returns.get(name, ())
            b = self.bindings.get(name)
            if b is not None and b.kind == "from":
                return self._exported_returns(self.module_index.get(b.module), b.original_name or name)
            return None
        if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
            base = expr.value.id
            bound = env.get(base)
            if isinstance(bound, tuple):
                owner = _resolve_method_cross_file(
                    bound[0], bound[1], expr.attr, file_cache=self.file_cache,
                    bindings_cache=self.bindings_cache or {}, module_index=self.module_index,
                )
                if not owner:
                    return None
                symbols = self.file_cache.get(owner[0])
                table = symbols.classes.get(owner[1]) if symbols is not None else None
                return (owner[0], table.returns.get(expr.attr, ())) if table is not None else None
            if base in env or base in site_shadowed:
                return None
            b = self.bindings.get(base)
            if b is not None and b.kind == "module":
                return self._exported_returns(self.module_index.get(b.module), expr.attr)
        return None

    def _exported_returns(self, target_file: Optional[str], name: str) -> Optional[Tuple[str, Tuple[str, ...]]]:
        exported = _resolve_exported(target_file, name, module_index=self.module_index, file_cache=self.file_cache)
        if exported is None:
            return None
        symbols = self.file_cache.get(exported[0])
        if symbols is None or exported[1] not in symbols.functions:
            return None
        return exported[0], symbols.returns.get(exported[1], ())

    @staticmethod
    def _merge_into(
        env: Dict[str, Any], branches: List[Dict[str, Any]]
    ) -> None:
        keys: set = set()
        for b in branches:
            keys |= set(b)
        merged: Dict[str, Any] = {}
        for k in keys:
            vals = [b.get(k) for b in branches]
            if any(v is None for v in vals):
                continue
            if any(isinstance(v, _DictShape) for v in vals):
                # PVIZ-068: a dict-shape only survives a branch merge if
                # EVERY branch agrees on the exact same shape (same keys,
                # same per-key TYPE triple) -- ambiguous shapes are dropped,
                # never guessed (section 9).
                if all(isinstance(v, _DictShape) for v in vals) and len({v for v in vals}) == 1:
                    merged[k] = vals[0]
                continue
            base_vals = {(v[0], v[1]) for v in vals}
            if len(base_vals) != 1:
                continue
            file_, class_ = next(iter(base_vals))
            kinds = {v[2] for v in vals}
            kind = next(iter(kinds)) if len(kinds) == 1 else "factory"
            # PVIZ-068: the container-key side-channel does not survive a
            # branch merge even when every other field agrees -- it is
            # best-effort evidence enrichment, not load-bearing, and two
            # branches reaching the same (file, class, kind) via different
            # dict keys have no single correct key to report.
            merged[k] = (file_, class_, kind, None)
        env.clear()
        env.update(merged)

    def _shadowed_for(self, func_expr: ast.AST) -> set:
        """PVIZ-246: the positional shadowed-name set for one callee."""
        return _site_shadowed(head_name(func_expr), self.lexical_shadowed, self.shadowed,
                              own_symbols=self.own_symbols, bindings=self.bindings)

    def _resolve_call_target(self, func_expr: ast.AST) -> Optional[Tuple[str, str, str]]:
        """Resolve a Call's callee to `(file, class, kind)` where `kind` is
        "direct_constructor" or "factory" -- shared by `_process_assign`
        (PVIZ-057/PVIZ-017 local receiver binding) and `_resolve_return`
        (producer inference). PVIZ-216/PVIZ-246: a callee whose head name
        load is shadowed at its position (`lexical_shadowed`) is never a
        constructor/factory reference."""
        site_shadowed = self._shadowed_for(func_expr)
        ctor_hit = _resolve_constructor_target(
            func_expr,
            own_symbols=self.own_symbols, bindings=self.bindings,
            module_index=self.module_index, file_cache=self.file_cache,
            own_file_id=self.own_file_id, shadowed=site_shadowed,
        )
        if ctor_hit is not None:
            return (ctor_hit[0], ctor_hit[1], "direct_constructor", None)
        if self.producer_index is not None:
            prod_hit = _resolve_producer_call_target(
                func_expr,
                own_file_id=self.own_file_id, own_symbols=self.own_symbols,
                bindings=self.bindings, module_index=self.module_index,
                producer_index=self.producer_index, shadowed=site_shadowed,
            )
            if prod_hit is not None:
                return (prod_hit[0], prod_hit[1], "factory", None)
        return None

    def _resolve_dict_literal(self, node: ast.Dict, env: Dict[str, Any]) -> Optional["_DictShape"]:
        """PVIZ-068: resolve a `{"key": expr, ...}` literal. A `**unpack`
        entry (`key_expr is None`) makes the ENTIRE literal unresolved (it
        could silently inject/override any key, including ones we would
        otherwise trust). A non-literal-string key is skipped -- that one
        key simply never becomes trackable, but it does not poison its
        literal-key siblings (section 3 negative control: dynamic key)."""
        items: Dict[str, Tuple[str, str, str]] = {}
        for k_expr, v_expr in zip(node.keys, node.values):
            if k_expr is None:
                return None
            if not (isinstance(k_expr, ast.Constant) and isinstance(k_expr.value, str)):
                continue
            val = self._resolve_value_expr(v_expr, env)
            if isinstance(val, tuple):
                items[k_expr.value] = val
        return _DictShape(items) if items else None

    def _resolve_dict_call(self, node: ast.Call, env: Dict[str, Any]) -> Optional["_DictShape"]:
        """PVIZ-068: resolve a `dict(key=expr, ...)` construction. Positional
        args (`dict(mapping)`) and `**unpack` (`dict(**x)`) are both
        structurally unsafe to trust and make the whole call unresolved
        (section 3 negative controls)."""
        func = node.func
        if not (isinstance(func, ast.Name) and func.id == "dict"):
            return None
        if func.id in self._shadowed_for(func) or func.id in self.own_symbols.functions or func.id in self.own_symbols.classes:
            return None
        if node.args:
            return None
        items: Dict[str, Tuple[str, str, str]] = {}
        for kw in node.keywords:
            if kw.arg is None:
                return None
            val = self._resolve_value_expr(kw.value, env)
            if isinstance(val, tuple):
                items[kw.arg] = val
        return _DictShape(items) if items else None

    def _resolve_subscript(self, node: ast.Subscript, env: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
        """PVIZ-068: resolve `name["literal_key"]` against a known
        `_DictShape` binding. A dynamic key, or a receiver that is not a
        known dict shape, is left unresolved (section 4 negative controls:
        `payload[key]`, `payload.get(dynamic_key)`)."""
        if not isinstance(node.value, ast.Name):
            return None
        base = env.get(node.value.id)
        if not isinstance(base, _DictShape):
            return None
        key_node = node.slice
        if isinstance(key_node, ast.Index):  # pragma: no cover - py<3.9 compat
            key_node = key_node.value
        if not (isinstance(key_node, ast.Constant) and isinstance(key_node.value, str)):
            return None
        key = key_node.value
        hit = base.items.get(key)
        if hit is None:
            return None
        # PVIZ-068: extraction is the newsworthy fact at this point in the
        # chain -- retag kind "container" regardless of how the value got
        # into the dict shape, and carry the literal key forward as
        # evidence (section 14).
        return (hit[0], hit[1], "container", key)

    def _resolve_value_expr(self, expr: ast.expr, env: Dict[str, Any]) -> Optional[Any]:
        """PVIZ-068: the single generic "what does this expression
        structurally prove" resolver, shared by assignment RHS, dict-literal/
        dict(...) values, and return-value resolution. Returns a TYPE triple,
        a `_DictShape`, or `None` -- never guesses."""
        if isinstance(expr, ast.Call):
            if self.call_seed_sink is not None:
                self.call_seed_sink(expr, env)
            hit = self._resolve_call_target(expr.func)
            if hit is not None:
                return hit
            dict_hit = self._resolve_dict_call(expr, env)
            if dict_hit is not None:
                return dict_hit
            if self.dict_return_index is not None:
                shape_hit = _resolve_producer_call_target(
                    expr.func,
                    own_file_id=self.own_file_id, own_symbols=self.own_symbols,
                    bindings=self.bindings, module_index=self.module_index,
                    producer_index=self.dict_return_index, shadowed=self._shadowed_for(expr.func),
                )
                if shape_hit is not None:
                    return shape_hit
            declared = self._annotated_call_result(expr.func, env)
            if declared is not None:
                # accuracy overhaul (Python): `c = app.test_client()` -- the method's declared return type
                return (declared[0], declared[1], "annotated_result")
            return None
        if isinstance(expr, ast.Name):
            return env.get(expr.id)
        if isinstance(expr, ast.Dict):
            return self._resolve_dict_literal(expr, env)
        if isinstance(expr, ast.Subscript):
            return self._resolve_subscript(expr, env)
        return None

    def _resolve_return(
        self, value: Optional[ast.expr], env: Dict[str, Any]
    ) -> Optional[Tuple[Tuple[str, str], str]]:
        if value is None:
            return None
        if isinstance(value, ast.Call):
            func = value.func
            if self.call_seed_sink is not None:
                self.call_seed_sink(value, env)
            if (
                self.cls_param
                and self.enclosing_class
                and isinstance(func, ast.Name)
                and func.id == self.cls_param
            ):
                return ((self.own_file_id, self.enclosing_class), "classmethod")
            hit = self._resolve_call_target(func)
            if hit is not None:
                file_, class_, kind = hit[0], hit[1], hit[2]
                tag = "direct_constructor" if kind == "direct_constructor" else "chain"
                return ((file_, class_), tag)
            declared = self._annotated_call_result(func, env)
            if declared is not None:
                return (declared, "annotated_result")
            return None
        if isinstance(value, ast.Name):
            env_hit = env.get(value.id)
            if isinstance(env_hit, tuple):
                if len(env_hit) > 2 and env_hit[2] == "annotated_result":
                    return ((env_hit[0], env_hit[1]), "annotated_result")
                return ((env_hit[0], env_hit[1]), "local_constructed")
            if self.fixture_param_lookup is not None and value.id in self.param_names:
                hit = self.fixture_param_lookup(value.id)
                if hit is not None:
                    pf, pc, _kind, _conf = hit
                    return ((pf, pc), "fixture_chain")
            return None
        return None

    def _resolve_dict_return(
        self, value: Optional[ast.expr], env: Dict[str, Any]
    ) -> Optional["_DictShape"]:
        """PVIZ-068 (section 11): resolve a `return {...}` / `return
        dict(...)` statement to a `_DictShape`, using the live environment at
        the point of the return -- the same mechanism `_resolve_return`
        already uses for TYPE producer inference, one level up."""
        if value is None:
            return None
        if isinstance(value, ast.Dict):
            return self._resolve_dict_literal(value, env)
        if isinstance(value, ast.Call):
            return self._resolve_dict_call(value, env)
        if isinstance(value, ast.Tuple):
            return self._resolve_tuple_literal(value, env)
        return None

    def _resolve_tuple_literal(self, node: ast.Tuple, env: Dict[str, Any]) -> Optional["_TupleShape"]:
        """`return a, b, c`: the positions whose value is a proven instance. A starred element makes the
        positions unknown, so the whole tuple is unresolved."""
        if any(isinstance(e, ast.Starred) for e in node.elts):
            return None
        items: Dict[str, Tuple[str, str, str]] = {}
        for i, elt in enumerate(node.elts):
            val = self._resolve_value_expr(elt, env)
            if isinstance(val, tuple):
                items[f"#{i}"] = val
        return _TupleShape(items, len(node.elts)) if items else None

    def _process_expr_stmt(self, value: ast.expr, env: Dict[str, Any]) -> None:
        """PVIZ-068 (section 3): a standalone-statement mutating-method call
        on a tracked dict name (`payload.update(...)`, `.pop(...)`, ...)
        invalidates that dict shape outright -- no optimistic mutation
        handling."""
        if not isinstance(value, ast.Call):
            return
        if self.call_seed_sink is not None:
            self.call_seed_sink(value, env)
        func = value.func
        if (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.attr in _MUTATING_DICT_METHODS
            and isinstance(env.get(func.value.id), _DictShape)
        ):
            env.pop(func.value.id, None)

    def _process_assign(
        self, targets: List[ast.expr], rhs: ast.expr, env: Dict[str, Any]
    ) -> None:
        resolved: Optional[Any] = self._resolve_value_expr(rhs, env)
        for t in targets:
            if isinstance(t, ast.Name):
                if resolved is not None:
                    env[t.id] = resolved
                else:
                    env.pop(t.id, None)
            elif isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name):
                # PVIZ-068 (section 3): `payload["k"] = v` mutation -- the
                # whole shape is invalidated rather than optimistically
                # patched (no exact aliasing/overwrite semantics are proven
                # safe here).
                env.pop(t.value.id, None)
            elif (isinstance(t, (ast.Tuple, ast.List)) and isinstance(resolved, _TupleShape)
                  and len(t.elts) == resolved.size and all(isinstance(e, ast.Name) for e in t.elts)):
                # `journal, manager = make()`: each name takes the instance the helper's every
                # `return` proves at that position; a position without one says nothing about the name.
                for i, e in enumerate(t.elts):
                    hit = resolved.items.get(f"#{i}")
                    if hit is not None:
                        env[e.id] = (hit[0], hit[1], "unpacked")
                    else:
                        env.pop(e.id, None)
            # ast.Attribute/ast.Starred targets and any other tuple target are out of scope --
            # no binding tracked for them either way.


def _bind_constructor_locals(
    func_node: ast.AST,
    *,
    own_symbols: _FileSymbols,
    bindings: Dict[str, _ImportBinding],
    module_index: Mapping[str, str],
    file_cache: Mapping[str, _FileSymbols],
    own_file_id: str,
    shadowed: set,
    producer_index: Optional[Mapping[Tuple[str, Optional[str], str], Tuple[str, str, str, float]]] = None,
    dict_return_index: Optional[Mapping[Tuple[str, Optional[str], str], "_DictShape"]] = None,
    initial_env: Optional[Dict[str, Any]] = None,
    lexical_shadowed: frozenset = frozenset(),
    bindings_cache: Optional[Mapping[str, Dict[str, _ImportBinding]]] = None,
) -> Dict[str, Any]:
    binder = _ConstructorBinder(
        own_symbols=own_symbols, bindings=bindings, module_index=module_index,
        file_cache=file_cache, own_file_id=own_file_id, shadowed=shadowed,
        producer_index=producer_index, dict_return_index=dict_return_index,
        lexical_shadowed=lexical_shadowed, bindings_cache=bindings_cache,
    )
    return binder.run(func_node, initial_env=initial_env)


# ---------------------------------------------------------------------------
# PVIZ-017 / PVIZ-060: factory/provider/pytest-fixture producer inference
#
# See FACTORY_CONSTRUCTION_CONTRACT.md for the full design rationale. In
# summary: a "producer" is a function or classmethod factory whose body
# structurally proves -- via the exact same evidence primitives as PVIZ-057
# (`_resolve_constructor_target`, now extended with `_resolve_producer_call_target`
# for bounded factory-calls-factory chains) -- that every reachable `return`
# statement yields an instance of the SAME concrete class. Any disagreement,
# any unresolvable return, any bare `return`/implicit fall-through, or any
# non-Call/non-Name return expression kills the evidence for that function
# entirely (agree-or-drop, never a guess).
# ---------------------------------------------------------------------------

_MAX_FIXED_POINT_ITERATIONS = 4

# (produced_file, produced_class, evidence_kind, confidence)
_ProducerHit = Tuple[str, str, str, float]
# (file_id, owner_class_or_None, func_name) -> producer hit
_ProducerIndex = Dict[Tuple[str, Optional[str], str], _ProducerHit]

_PRODUCER_KIND_CONFIDENCE: Dict[str, float] = {
    "direct_return": 0.85,
    "classmethod_cls_factory": 0.85,
    "local_constructed_return": 0.8,
    "branch_agreement": 0.75,
    "factory_chain": 0.7,
    "fixture_chain": 0.7,
    # accuracy overhaul (Python): `return app.test_client()` -- the method's DECLARED return annotation names the
    # class; declared, not proven by construction
    "annotated_method_result": 0.65,
}

_RETURN_KIND_TO_PRODUCER_KIND: Dict[str, str] = {
    "direct_constructor": "direct_return",
    "local_constructed": "local_constructed_return",
    "chain": "factory_chain",
    "classmethod": "classmethod_cls_factory",
    "fixture_chain": "fixture_chain",
    "annotated_result": "annotated_method_result",
}


def _all_paths_terminate(stmts: List[ast.stmt]) -> bool:
    """True only if the given statement list is structurally guaranteed to
    end in a `return` on every reachable path (bounded, syntactic check --
    no exception-flow or loop-trip-count reasoning). Used as a gate before
    trusting return-agreement as "this function never falls through to an
    implicit `return None`" -- a function this cannot prove true for never
    becomes producer evidence (PVIZ-017 section 4 negative control: "one
    branch returns None" / implicit fall-through)."""
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, ast.Return):
        return True
    if isinstance(last, ast.If):
        return bool(last.orelse) and _all_paths_terminate(last.body) and _all_paths_terminate(last.orelse)
    if isinstance(last, (ast.With, ast.AsyncWith)):
        return _all_paths_terminate(last.body)
    return False


def _param_names(node: ast.AST) -> set:
    names: set = set()
    args = getattr(node, "args", None)
    if args is None:
        return names
    for arg_list in (args.args, args.posonlyargs, args.kwonlyargs):
        for a in arg_list:
            names.add(a.arg)
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)
    return names


def _is_classmethod_decorated(node: ast.AST) -> bool:
    for dec in getattr(node, "decorator_list", ()):
        if isinstance(dec, ast.Name) and dec.id == "classmethod":
            return True
        if isinstance(dec, ast.Attribute) and dec.attr == "classmethod":
            return True
    return False


_AMBIGUOUS_FIXTURE_NAME = "__pviz_ambiguous_fixture_name__"


def _decorator_is_pytest_fixture(dec: ast.expr, bindings: Mapping[str, _ImportBinding]) -> bool:
    target = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(target, ast.Attribute) and target.attr == "fixture":
        if isinstance(target.value, ast.Name):
            mod_name = target.value.id
            if mod_name == "pytest":
                return True
            b = bindings.get(mod_name)
            if b is not None and b.kind == "module" and b.module == "pytest":
                return True
        return False
    if isinstance(target, ast.Name) and target.id == "fixture":
        b = bindings.get("fixture")
        return bool(b is not None and b.kind == "from" and b.module == "pytest" and (b.original_name or "fixture") == "fixture")
    return False


def _fixture_literal_name(dec: ast.expr) -> Optional[str]:
    """`None` means "use the function's own name" (bare `@pytest.fixture` /
    `@pytest.fixture()`). `_AMBIGUOUS_FIXTURE_NAME` means a `name=` kwarg is
    present but not a literal string constant -- the fixture is real but its
    exposed name cannot be statically proven, so it must not be registered
    under any name at all (PVIZ-060 negative control: "dynamically generated
    fixture name")."""
    if isinstance(dec, ast.Call):
        for kw in dec.keywords:
            if kw.arg == "name":
                if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    return kw.value.value
                return _AMBIGUOUS_FIXTURE_NAME
    return None


class _FuncRecord:
    __slots__ = ("file_id", "class_name", "func_name", "node", "cls_param", "is_fixture", "fixture_name", "param_names")

    def __init__(
        self, *, file_id: str, class_name: Optional[str], func_name: str, node: ast.AST,
        cls_param: Optional[str], is_fixture: bool, fixture_name: Optional[str], param_names: set,
    ) -> None:
        self.file_id = file_id
        self.class_name = class_name
        self.func_name = func_name
        self.node = node
        self.cls_param = cls_param
        self.is_fixture = is_fixture
        self.fixture_name = fixture_name
        self.param_names = param_names


def _make_func_record(
    node: ast.AST, *, file_id: str, class_name: Optional[str], bindings: Mapping[str, _ImportBinding],
    is_classmethod: bool,
) -> _FuncRecord:
    cls_param: Optional[str] = None
    if is_classmethod:
        args = getattr(node, "args", None)
        if args is not None and args.args:
            cls_param = args.args[0].arg

    is_fixture = False
    fixture_name: Optional[str] = None
    if class_name is None:
        for dec in getattr(node, "decorator_list", ()):
            if _decorator_is_pytest_fixture(dec, bindings):
                literal = _fixture_literal_name(dec)
                if literal == _AMBIGUOUS_FIXTURE_NAME:
                    is_fixture, fixture_name = False, None
                else:
                    is_fixture = True
                    fixture_name = literal or node.name
                break

    return _FuncRecord(
        file_id=file_id, class_name=class_name, func_name=node.name, node=node,
        cls_param=cls_param, is_fixture=is_fixture, fixture_name=fixture_name,
        param_names=_param_names(node),
    )


def _collect_function_records(
    tree: ast.Module, *, file_id: str, bindings: Mapping[str, _ImportBinding], own_symbols: _FileSymbols,
) -> List[_FuncRecord]:
    """Top-level functions and `@classmethod`-decorated methods in one file,
    deduplicated against `own_symbols` (identity check) so a shadowed
    re-`def` of the same name is only ever represented once, consistently
    with every other symbol table in this module."""
    records: List[_FuncRecord] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if own_symbols.functions.get(node.name) is node:
                records.append(_make_func_record(node, file_id=file_id, class_name=None, bindings=bindings, is_classmethod=False))
        elif isinstance(node, ast.ClassDef):
            ct = own_symbols.classes.get(node.name)
            if ct is None:
                continue
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and _is_classmethod_decorated(item):
                    if ct.methods.get(item.name) is item:
                        records.append(
                            _make_func_record(item, file_id=file_id, class_name=node.name, bindings=bindings, is_classmethod=True)
                        )
                elif (node.name.startswith("Test") and isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                      and item.name.startswith("test_") and ct.methods.get(item.name) is item):
                    # accuracy overhaul (Python): a test method of a pytest-collected class takes fixtures by
                    # parameter name too; a name the class itself defines (a class-level fixture) is left out
                    rec = _make_func_record(item, file_id=file_id, class_name=node.name, bindings=bindings,
                                            is_classmethod=False)
                    rec.param_names = set(rec.param_names) - set(ct.methods) - {"self"}
                    records.append(rec)
    return records


def _single_value_yield(func_node: ast.AST) -> bool:
    """Accuracy overhaul (Python): a generator fixture -- exactly one `yield <value>` statement in the function's
    own body (nested functions, lambdas and classes excluded), no `yield from` and no `return <value>`."""
    yields = 0
    stack = list(getattr(func_node, "body", None) or [])
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(node, ast.YieldFrom) or (isinstance(node, ast.Return) and node.value is not None):
            return False
        if isinstance(node, ast.Yield):
            yields += 1
        stack.extend(ast.iter_child_nodes(node))
    if yields != 1:
        return False
    return any(isinstance(n, ast.Expr) and isinstance(n.value, ast.Yield) and n.value.value is not None
               for n in ast.walk(func_node))


def _infer_producer(
    func_node: ast.AST,
    *,
    own_file_id: str,
    own_symbols: _FileSymbols,
    bindings: Mapping[str, _ImportBinding],
    module_index: Mapping[str, str],
    file_cache: Mapping[str, _FileSymbols],
    enclosing_class: Optional[str],
    cls_param: Optional[str],
    producer_index: Optional[_ProducerIndex] = None,
    fixture_param_lookup: Optional[Any] = None,
    param_names: Optional[set] = None,
    dict_return_index: Optional[Mapping[Tuple[str, Optional[str], str], "_DictShape"]] = None,
    bindings_cache: Optional[Mapping[str, Dict[str, _ImportBinding]]] = None,
) -> Optional[_ProducerHit]:
    """Decide whether `func_node`'s body structurally proves a single,
    unambiguous produced (file, class) across every reachable `return`
    (see module docstring above). Returns `(produced_file, produced_class,
    evidence_kind, confidence)` or `None`."""
    body = getattr(func_node, "body", None)
    yields = fixture_param_lookup is not None and _single_value_yield(func_node)
    if not isinstance(body, list) or not (yields or _all_paths_terminate(body)):
        return None

    # PVIZ-246: producer inference consults the same positional shadow model.
    binder = _ConstructorBinder(
        own_symbols=own_symbols, bindings=bindings, module_index=module_index,
        file_cache=file_cache, own_file_id=own_file_id, shadowed=set(),
        collect_returns=True, enclosing_class=enclosing_class, cls_param=cls_param,
        producer_index=producer_index, param_names=param_names or _param_names(func_node),
        fixture_param_lookup=fixture_param_lookup, dict_return_index=dict_return_index,
        lexical_shadowed=own_symbols.shadow_positions, bindings_cache=bindings_cache,
    )
    binder.collect_yields = yields
    binder.run(func_node)
    returns = binder.returns
    if not returns or any(r is None for r in returns):
        return None

    base_values = {r[0] for r in returns}
    if len(base_values) != 1:
        return None
    produced_file, produced_class = next(iter(base_values))

    if len(returns) > 1:
        kind = "branch_agreement"
    else:
        kind = _RETURN_KIND_TO_PRODUCER_KIND[returns[0][1]]
    confidence = _PRODUCER_KIND_CONFIDENCE[kind]
    return (produced_file, produced_class, kind, confidence)


# ---------------------------------------------------------------------------
# PVIZ-068 (PASS-20): bounded Python container/parameter value-flow.
#
# See VALUE_PROVENANCE_CONTRACT.md / BOUNDED_INTERPROCEDURAL_FLOW.md for the
# full design rationale. In summary, this extends the PVIZ-017/PVIZ-060
# producer/fixture machinery above with three additional, bounded
# relationships:
#   1. a function's RETURNED dict shape (`_infer_dict_return_shape` /
#      `_build_dict_return_index`), the dict-shape analogue of a TYPE
#      producer;
#   2. plain-parameter / dict-parameter seeding across resolved internal
#      Python calls (`_build_value_flow_seeds`), the callsite-sensitive
#      analogue of the existing pytest-fixture parameter seed; and
#   3. the receiver-call emission wiring in `_visit_function_body` that
#      turns a seeded parameter/container binding into canonical call-graph
#      evidence (`python_parameter_receiver_call` /
#      `python_container_receiver_call` /
#      `python_interprocedural_receiver_call`).
# ---------------------------------------------------------------------------

_DictReturnIndex = Dict[Tuple[str, Optional[str], str], _DictShape]


def _infer_dict_return_shape(
    func_node: ast.AST,
    *,
    own_file_id: str,
    own_symbols: _FileSymbols,
    bindings: Mapping[str, _ImportBinding],
    module_index: Mapping[str, str],
    file_cache: Mapping[str, _FileSymbols],
    producer_index: Optional[_ProducerIndex],
    dict_return_index: Optional[_DictReturnIndex],
) -> Optional[_DictShape]:
    """PVIZ-068 section 11: decide whether `func_node`'s body structurally
    proves a single, unambiguous returned dict shape across every reachable
    `return` -- the dict-shape analogue of `_infer_producer`, reusing the
    exact same `_all_paths_terminate` gate and the same branch-aware
    traversal (so a return inside an `if`/`else` sees the live local
    environment at that point, including locally-constructed values)."""
    body = getattr(func_node, "body", None)
    if not isinstance(body, list) or not _all_paths_terminate(body):
        return None
    binder = _ConstructorBinder(
        own_symbols=own_symbols, bindings=bindings, module_index=module_index,
        file_cache=file_cache, own_file_id=own_file_id, shadowed=set(),
        collect_returns=True, producer_index=producer_index, dict_return_index=dict_return_index,
        lexical_shadowed=own_symbols.shadow_positions,
    )
    binder.run(func_node)
    shapes = binder.dict_returns
    if not shapes or any(s is None for s in shapes):
        return None
    first = shapes[0]
    if any(s != first for s in shapes[1:]):
        return None
    return first


def _build_dict_return_index(
    records: List[_FuncRecord],
    *,
    file_cache: Mapping[str, _FileSymbols],
    bindings_cache: Mapping[str, Dict[str, _ImportBinding]],
    module_index: Mapping[str, str],
    producer_index: _ProducerIndex,
) -> _DictReturnIndex:
    """Fixed-point construction of the canonical dict-return-shape index
    (PVIZ-068 section 11), the dict-shape analogue of `_build_producer_index`
    -- bounded the same way, same early-exit-on-no-progress safety for
    cyclic chains."""
    dict_return_index: _DictReturnIndex = {}
    pending = list(records)
    for _ in range(_MAX_FIXED_POINT_ITERATIONS):
        changed = False
        still: List[_FuncRecord] = []
        for rec in pending:
            own_symbols = file_cache.get(rec.file_id)
            if own_symbols is None:
                continue
            bindings = bindings_cache.get(rec.file_id) or {}
            result = _infer_dict_return_shape(
                rec.node, own_file_id=rec.file_id, own_symbols=own_symbols, bindings=bindings,
                module_index=module_index, file_cache=file_cache,
                producer_index=producer_index, dict_return_index=dict_return_index,
            )
            if result is not None:
                dict_return_index[(rec.file_id, rec.class_name, rec.func_name)] = result
                changed = True
            else:
                still.append(rec)
        pending = still
        if not changed:
            break
    return dict_return_index


_MAX_VALUE_FLOW_SEED_VALUES = 8  # bounded fan-out cap, section 8/21


def _build_function_index(records: List[_FuncRecord]) -> Dict[Tuple[str, Optional[str], str], _FuncRecord]:
    """PVIZ-068 section 5: every top-level plain function, keyed exactly
    like `producer_index`/`dict_return_index` (file, owner_class_or_None,
    func_name) -- `owner_class_or_None` is always `None` here because this
    pass deliberately only propagates values across PLAIN FUNCTION calls
    (section 5's own examples), never classmethods/self-methods (collision
    safety: a same-named classmethod on two different classes could not be
    disambiguated through this index's key shape alone without extra
    machinery this pass does not need)."""
    return {(r.file_id, None, r.func_name): r for r in records if r.class_name is None}


def _has_unsupported_call_args(call_node: ast.Call) -> bool:
    """`*args` / `**kwargs` at a call site make positional/keyword mapping
    structurally unsafe -- skip seeding for the whole call (section 5/18
    negative controls #8/#9), never guess a partial mapping."""
    if any(isinstance(a, ast.Starred) for a in call_node.args):
        return True
    if any(kw.arg is None for kw in call_node.keywords):
        return True
    return False


def _map_call_args_to_params(
    call_node: ast.Call, func_def_node: ast.AST
) -> Dict[str, ast.expr]:
    """PVIZ-068 section 5: map a call site's arguments onto the callee's
    parameter names -- positional, then keyword, then (only for parameters
    still unsupplied) the callee's own default expression. Never considers
    `*args`/`**kwargs` on the CALLEE side either (a param whose own name is
    `vararg`/`kwarg` never receives a single-value seed)."""
    args_node = getattr(func_def_node, "args", None)
    if args_node is None:
        return {}
    positional_params = [p.arg for p in list(args_node.posonlyargs) + list(args_node.args)]
    mapping: Dict[str, ast.expr] = {}
    for i, call_arg in enumerate(call_node.args):
        if i < len(positional_params):
            mapping[positional_params[i]] = call_arg
    for kw in call_node.keywords:
        if kw.arg is not None:
            mapping[kw.arg] = kw.value
    n_defaults = len(args_node.defaults)
    default_start = len(positional_params) - n_defaults
    for idx, pname in enumerate(positional_params):
        if pname not in mapping and idx >= default_start >= 0:
            mapping[pname] = args_node.defaults[idx - default_start]
    for kwarg_node, default_expr in zip(args_node.kwonlyargs, args_node.kw_defaults):
        if kwarg_node.arg not in mapping and default_expr is not None:
            mapping[kwarg_node.arg] = default_expr
    return mapping


def _seed_value_kind_tag(value: Any) -> Any:
    """PVIZ-068 section 5/7: tag a resolved argument value for storage as a
    parameter seed. A TYPE triple whose own kind is already a parameter seed
    kind ("param_direct"/"param_forwarded") is itself being forwarded
    unchanged by the caller -- promote to "param_forwarded" (>=2 hops of
    plain pass-through). Any other TYPE kind (fresh local construction/
    factory/pytest_fixture/container evidence within the caller) is the
    first hop into a parameter -- tag "param_direct". A `_DictShape` is
    threaded through unchanged: its own per-key kinds already carry whatever
    distinction matters, and extraction retags to "container" regardless of
    hop count (see `_resolve_subscript`)."""
    if isinstance(value, _DictShape):
        return value
    if isinstance(value, tuple):
        file_, class_, kind = value[0], value[1], value[2]
        container_key = value[3] if len(value) > 3 else None
        new_kind = "param_forwarded" if kind in ("param_direct", "param_forwarded") else "param_direct"
        return (file_, class_, new_kind, container_key)
    return None


def _build_value_flow_seeds(
    records: List[_FuncRecord],
    *,
    file_cache: Mapping[str, _FileSymbols],
    bindings_cache: Mapping[str, Dict[str, _ImportBinding]],
    module_index: Mapping[str, str],
    producer_index: _ProducerIndex,
    dict_return_index: _DictReturnIndex,
) -> Dict[Tuple[str, Optional[str], str], Dict[str, List[Any]]]:
    """PVIZ-068 sections 5-8: bounded fixed-point construction of the
    canonical plain-parameter / dict-parameter value-flow seed index.

    For every resolved internal call from one plain function to another
    (same-file, cross-file-imported, or module-qualified -- `*args`/
    `**kwargs` calls are skipped outright), map the call's arguments onto
    the callee's parameters and record the caller-side provenance (if any)
    as a candidate seed for that (callee, parameter). A parameter accumulates
    the FULL SET of distinct seeds across every structurally-proven call
    site (callsite-sensitivity, section 8) -- never collapsed into one
    guess.

    Bounded exactly like `_build_producer_index`/`_build_dict_return_index`:
    each outer iteration rebuilds every caller's local value-flow
    environment from the CURRENT seed index (only unambiguous,
    exactly-one-distinct-value parameters are fed back in as seeds for the
    next iteration -- a parameter with multiple distinct seeds is NOT
    forwarded further by this pass; it is still fully resolved at the final
    receiver-call emission step in `_visit_function_body` via a bounded
    per-value replay, just not propagated past that one hop here). This
    keeps the fixed point itself simple, deterministic, and free of
    combinatorial blow-up, at the documented cost of not chaining a
    genuinely-ambiguous parameter through a third hop.
    """
    function_index = _build_function_index(records)
    seeds: Dict[Tuple[str, Optional[str], str], Dict[str, set]] = {}

    def _single_valued_seed_env(rec: _FuncRecord) -> Dict[str, Any]:
        per_param = seeds.get((rec.file_id, rec.class_name, rec.func_name)) or {}
        return {p: next(iter(v)) for p, v in per_param.items() if len(v) == 1}

    for _ in range(_MAX_FIXED_POINT_ITERATIONS):
        changed = False
        for rec in records:
            if rec.class_name is not None:
                continue
            own_symbols = file_cache.get(rec.file_id)
            if own_symbols is None:
                continue
            bindings = bindings_cache.get(rec.file_id) or {}
            shadowed: set = set()
            binder = _ConstructorBinder(
                own_symbols=own_symbols, bindings=bindings, module_index=module_index,
                file_cache=file_cache, own_file_id=rec.file_id, shadowed=shadowed,
                producer_index=producer_index, dict_return_index=dict_return_index,
                lexical_shadowed=own_symbols.shadow_positions,
            )

            def _sink(call_node: ast.Call, env: Dict[str, Any], _binder: "_ConstructorBinder" = binder) -> None:
                nonlocal changed
                if _has_unsupported_call_args(call_node):
                    return
                target_rec = _resolve_producer_call_target(
                    call_node.func,
                    own_file_id=rec.file_id, own_symbols=own_symbols, bindings=bindings,
                    module_index=module_index, producer_index=function_index,
                    shadowed=_site_shadowed(head_name(call_node.func), own_symbols.shadow_positions, shadowed,
                                            own_symbols=own_symbols, bindings=bindings),
                )
                if target_rec is None:
                    return
                arg_map = _map_call_args_to_params(call_node, target_rec.node)
                if not arg_map:
                    return
                callee_key = (target_rec.file_id, None, target_rec.func_name)
                for pname, arg_expr in arg_map.items():
                    if pname not in target_rec.param_names:
                        continue
                    value = _binder._resolve_value_expr(arg_expr, env)
                    if value is None:
                        continue
                    tagged = _seed_value_kind_tag(value)
                    if tagged is None:
                        continue
                    bucket = seeds.setdefault(callee_key, {}).setdefault(pname, set())
                    if tagged not in bucket and len(bucket) < _MAX_VALUE_FLOW_SEED_VALUES:
                        bucket.add(tagged)
                        changed = True

            binder.call_seed_sink = _sink
            binder.run(rec.node, initial_env=_single_valued_seed_env(rec))
        if not changed:
            break

    return {key: {p: list(v) for p, v in per_param.items()} for key, per_param in seeds.items()}


def _build_producer_index(
    records: List[_FuncRecord],
    *,
    file_cache: Mapping[str, _FileSymbols],
    bindings_cache: Mapping[str, Dict[str, _ImportBinding]],
    module_index: Mapping[str, str],
) -> _ProducerIndex:
    """Fixed-point construction of the canonical producer index (PVIZ-017).

    Pass 1 of each iteration resolves functions whose return(s) are direct
    constructor calls / classmethod `cls(...)` / branch-agreeing variants of
    either -- these never depend on any other producer. Later iterations
    additionally resolve "factory chains" (`def provider(): return
    make_store()`) once `make_store` itself is already in the index.
    Bounded to `_MAX_FIXED_POINT_ITERATIONS` passes: a cyclic chain
    (A calls B, B calls A) simply never resolves either side and the loop
    exits early once an iteration makes no progress -- safe, deterministic,
    near-linear (each function is re-attempted at most once per iteration
    until it resolves or the cap is hit).
    """
    producer_index: _ProducerIndex = {}
    pending = list(records)
    for _ in range(_MAX_FIXED_POINT_ITERATIONS):
        changed = False
        still: List[_FuncRecord] = []
        for rec in pending:
            own_symbols = file_cache.get(rec.file_id)
            if own_symbols is None:
                continue
            bindings = bindings_cache.get(rec.file_id) or {}
            result = _infer_producer(
                rec.node, own_file_id=rec.file_id, own_symbols=own_symbols, bindings=bindings,
                module_index=module_index, file_cache=file_cache, enclosing_class=rec.class_name,
                cls_param=rec.cls_param, producer_index=producer_index, param_names=rec.param_names,
                bindings_cache=bindings_cache,
            )
            if result is not None:
                producer_index[(rec.file_id, rec.class_name, rec.func_name)] = result
                changed = True
            else:
                still.append(rec)
        pending = still
        if not changed:
            break
    return producer_index


def _ancestor_dirs(file_id: str) -> List[str]:
    """Directory of `file_id`, then each parent, nearest first, ending at
    the repo root (`""`). Used to implement real pytest conftest.py
    nearest-scope-wins fixture visibility (PVIZ-060 section 7/13) -- never a
    repository-global name join."""
    parts = file_id.split("/")[:-1]
    return ["/".join(parts[:i]) for i in range(len(parts), -1, -1)]


def _file_dir(file_id: str) -> str:
    return "/".join(file_id.split("/")[:-1])


def _is_conftest_file(file_id: str) -> bool:
    return file_id.rsplit("/", 1)[-1] == "conftest.py"


def _lookup_visible_fixture(
    file_id: str,
    name: str,
    *,
    all_fixtures_by_name: Mapping[str, List[_FuncRecord]],
    conftest_fixtures_by_dir: Mapping[str, Dict[str, _FuncRecord]],
    produced_map: Mapping[Tuple[str, str], _ProducerHit],
) -> Optional[_ProducerHit]:
    """Resolve fixture `name` as visible from `file_id`: a same-file fixture
    definition wins outright; otherwise the nearest ancestor `conftest.py`
    that defines it wins (real pytest scoping). If more than one same-file
    candidate exists (impossible -- same-name defs collapse to the last one
    already) or no candidate is found at any scope, resolution fails --
    never falls back to a repository-wide same-name scan (PVIZ-060 negative
    controls: "same factory name in two modules", "unrelated parameter
    sharing fixture name")."""
    candidates = [r for r in all_fixtures_by_name.get(name, ()) if r.file_id == file_id]
    if not candidates:
        for d in _ancestor_dirs(file_id):
            conf = conftest_fixtures_by_dir.get(d)
            if conf and name in conf:
                candidates = [conf[name]]
                break
    if len(candidates) != 1:
        return None
    rec = candidates[0]
    return produced_map.get((rec.file_id, rec.func_name))


def _build_fixture_index(
    records: List[_FuncRecord],
    *,
    producer_index: _ProducerIndex,
    file_cache: Mapping[str, _FileSymbols],
    bindings_cache: Mapping[str, Dict[str, _ImportBinding]],
    module_index: Mapping[str, str],
) -> Tuple[Dict[Tuple[str, str], _ProducerHit], Dict[str, List[_FuncRecord]], Dict[str, Dict[str, _FuncRecord]]]:
    """Fixed-point construction of the pytest-fixture produced-type index
    (PVIZ-060), reusing `_infer_producer` with a `fixture_param_lookup` hook
    so a fixture that merely returns another fixture's injected parameter
    (fixture-to-fixture chaining, section 8) can resolve once that other
    fixture is itself in the index. Bounded the same way as
    `_build_producer_index`."""
    fixture_records = [r for r in records if r.class_name is None and r.is_fixture]
    all_fixtures_by_name: Dict[str, List[_FuncRecord]] = {}
    conftest_fixtures_by_dir: Dict[str, Dict[str, _FuncRecord]] = {}
    for r in fixture_records:
        all_fixtures_by_name.setdefault(r.fixture_name, []).append(r)
        if _is_conftest_file(r.file_id):
            conftest_fixtures_by_dir.setdefault(_file_dir(r.file_id), {})[r.fixture_name] = r

    fixture_produced: Dict[Tuple[str, str], _ProducerHit] = {}
    pending = list(fixture_records)
    for _ in range(_MAX_FIXED_POINT_ITERATIONS):
        changed = False
        still: List[_FuncRecord] = []
        for rec in pending:
            own_symbols = file_cache.get(rec.file_id)
            if own_symbols is None:
                continue
            bindings = bindings_cache.get(rec.file_id) or {}

            def _lookup(pname: str, _rec: _FuncRecord = rec) -> Optional[_ProducerHit]:
                return _lookup_visible_fixture(
                    _rec.file_id, pname,
                    all_fixtures_by_name=all_fixtures_by_name,
                    conftest_fixtures_by_dir=conftest_fixtures_by_dir,
                    produced_map=fixture_produced,
                )

            result = _infer_producer(
                rec.node, own_file_id=rec.file_id, own_symbols=own_symbols, bindings=bindings,
                module_index=module_index, file_cache=file_cache, enclosing_class=None, cls_param=None,
                producer_index=producer_index, fixture_param_lookup=_lookup, param_names=rec.param_names,
                bindings_cache=bindings_cache,
            )
            if result is not None:
                produced_file, produced_class, kind, confidence = result
                fixture_produced[(rec.file_id, rec.func_name)] = (
                    produced_file, produced_class, f"pytest_fixture_{kind}", confidence,
                )
                changed = True
            else:
                still.append(rec)
        pending = still
        if not changed:
            break
    return fixture_produced, all_fixtures_by_name, conftest_fixtures_by_dir


def _build_fixture_seed_targets(
    records: List[_FuncRecord],
    *,
    fixture_produced: Mapping[Tuple[str, str], _ProducerHit],
    all_fixtures_by_name: Mapping[str, List[_FuncRecord]],
    conftest_fixtures_by_dir: Mapping[str, Dict[str, _FuncRecord]],
) -> Dict[Tuple[str, Optional[str], str], Dict[str, Tuple[str, str, str]]]:
    """For every pytest fixture function and every function/method whose
    own bare name starts with `test_` (the real pytest default collection
    convention -- not a name-only guess about what a PARAMETER binds to,
    only about which functions pytest itself would call with fixtures
    injected), compute a parameter-name -> `(file, class, "pytest_fixture")`
    seed map consumed by `_visit_function_body` to make the receiver
    visible to the existing PVIZ-057 attribute-call resolver. A plain
    helper function with an identically-named parameter never gets a seed
    here (PVIZ-060 negative control: "ordinary parameter named store")."""
    seeds: Dict[Tuple[str, Optional[str], str], Dict[str, Tuple[str, str, str]]] = {}
    for rec in records:
        if not (rec.is_fixture or rec.func_name.startswith("test_")):
            continue
        param_seed: Dict[str, Tuple[str, str, str]] = {}
        for pname in rec.param_names:
            hit = _lookup_visible_fixture(
                rec.file_id, pname,
                all_fixtures_by_name=all_fixtures_by_name,
                conftest_fixtures_by_dir=conftest_fixtures_by_dir,
                produced_map=fixture_produced,
            )
            if hit is not None:
                param_seed[pname] = (hit[0], hit[1], "pytest_fixture", None)
        if param_seed:
            seeds[(rec.file_id, rec.class_name, rec.func_name)] = param_seed
    return seeds


# Fork patch 0140: the fixtures pytest itself provides (no plugin). A parameter of a collected test function or of a
# fixture that carries one of these names, when the repository declares no fixture of that name, is pytest's object.
_PYTEST_BUILTIN_FIXTURES = frozenset({
    "monkeypatch", "capsys", "capsysbinary", "capfd", "capfdbinary", "caplog", "tmp_path", "tmp_path_factory",
    "tmpdir", "tmpdir_factory", "request", "recwarn", "pytestconfig", "cache", "doctest_namespace",
    "record_property", "record_testsuite_property", "record_xml_attribute", "pytester", "testdir",
})


def _is_pytest_collected_file(file_id: str) -> bool:
    base = file_id.rsplit("/", 1)[-1]
    return base == "conftest.py" or (base.endswith(".py") and (base.startswith("test_") or base.endswith("_test.py")))


def _build_builtin_fixture_params(
    records: List[_FuncRecord], *, all_fixtures_by_name: Mapping[str, List[_FuncRecord]],
) -> Dict[str, frozenset]:
    """Fork patch 0140: caller symbol id -> the parameters pytest fills with one of ITS OWN fixtures. The function is
    a module-level fixture or a module-level `test_*` function of a file pytest collects; the name is a pytest
    builtin fixture, no fixture of the repository has that name, no decorator of the function mentions it in a
    string (`@pytest.mark.parametrize("request", ..)`), and the body never rebinds it. Must run while the records
    still hold their AST nodes."""
    out: Dict[str, frozenset] = {}
    for rec in records:
        if rec.class_name is not None or rec.node is None:
            continue
        if not (rec.is_fixture or (rec.func_name.startswith("test_") and _is_pytest_collected_file(rec.file_id))):
            continue
        names = {p for p in rec.param_names if p in _PYTEST_BUILTIN_FIXTURES and p not in all_fixtures_by_name}
        if not names:
            continue
        for dec in getattr(rec.node, "decorator_list", ()):
            for sub_node in ast.walk(dec):
                if isinstance(sub_node, ast.Constant) and isinstance(sub_node.value, str):
                    names.difference_update(t.strip() for t in sub_node.value.split(","))
        for sub_node in ast.walk(rec.node):
            if isinstance(sub_node, ast.Name) and isinstance(sub_node.ctx, (ast.Store, ast.Del)):
                names.discard(sub_node.id)
            elif isinstance(sub_node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and sub_node is not rec.node:
                names.difference_update(_param_names(sub_node))
        if names:
            out[make_symbol_id(rec.file_id, name=rec.func_name)] = frozenset(names)
    return out


_SubclassIndex = Dict[Tuple[str, str], List[Tuple[str, str]]]


class _SubclassMap(dict):
    """The structural subclass index plus CR02's name-level child map: written base LEAF name -> [(class name,
    method names, number of written bases)] over every class statement of the repository (any nesting)."""

    __slots__ = ("name_children",)

    def __init__(self) -> None:
        super().__init__()
        self.name_children: Dict[str, List[Tuple[str, frozenset, int]]] = {}


_MAX_NAME_CLOSURE = 512


def _name_level_descendants(subclass_index: Any, cls_name: str) -> Optional[List[Tuple[str, frozenset, int]]]:
    """Every class statement whose written base chain reaches `cls_name` BY NAME (over-approximate: any class
    whose base leaf is the name, transitively); None when the map is unavailable or the closure is too large."""
    children = getattr(subclass_index, "name_children", None)
    if children is None:
        return None
    out: List[Tuple[str, frozenset, int]] = []
    names = {cls_name}
    frontier = [cls_name]
    while frontier:
        for entry in children.get(frontier.pop(), ()):
            out.append(entry)
            if len(out) > _MAX_NAME_CLOSURE:
                return None
            if entry[0] not in names:
                names.add(entry[0])
                frontier.append(entry[0])
    return out
_MAX_COMPOSITION_DESCENDANTS = 64
_NESTED_SCOPE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def _build_subclass_index(
    *,
    file_cache: Mapping[str, _FileSymbols],
    bindings_cache: Mapping[str, Dict[str, _ImportBinding]],
    module_index: Mapping[str, str],
) -> _SubclassIndex:
    """(base_file, base_class) -> sorted direct subclasses (file, class),
    using exactly the base-resolution rules of `_resolve_method_cross_file`
    (`_resolve_base_class`: same-file class, a `from` import binding --
    re-exports followed -- or a dotted `mod.Base` on an exact module object).
    PVIZ-059: lets a sibling mixin's `self.x` be resolved through the
    classes that actually compose it."""
    index: _SubclassIndex = _SubclassMap()
    for file_id in sorted(file_cache):
        for name, leafs, methods in getattr(file_cache[file_id], "class_defs", ()):
            for leaf in leafs:
                index.name_children.setdefault(leaf, []).append((name, methods, len(leafs)))
        symbols = file_cache[file_id]
        own_bindings = bindings_cache.get(file_id) or {}
        for class_name in sorted(symbols.classes):
            for base in symbols.classes[class_name].bases:
                target = _resolve_base_class(
                    file_id, class_name, base,
                    symbols=symbols, own_bindings=own_bindings,
                    file_cache=file_cache, module_index=module_index,
                )
                if target is not None and target != (file_id, class_name):
                    subs = index.setdefault(target, [])
                    if (file_id, class_name) not in subs:
                        subs.append((file_id, class_name))
    for subs in index.values():
        subs.sort()
    return index


def _class_chain_closed(
    file_id: str,
    class_name: str,
    *,
    file_cache: Mapping[str, _FileSymbols],
    bindings_cache: Mapping[str, Dict[str, _ImportBinding]],
    module_index: Mapping[str, str],
) -> bool:
    """True when every base in `class_name`'s inheritance chain (other than
    `object`) is a structurally-resolved internal class. An external or
    dynamic base (e.g. `ast.NodeVisitor`) may itself define the method, so
    composition through descendants is not attempted for such a class."""
    seen: set = set()
    stack = [(file_id, class_name)]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        symbols = file_cache.get(current[0])
        table = symbols.classes.get(current[1]) if symbols is not None else None
        if table is None:
            return False
        own_bindings = bindings_cache.get(current[0]) or {}
        for base in table.bases:
            if base == "object":
                continue
            target = _resolve_base_class(
                current[0], current[1], base,
                symbols=symbols, own_bindings=own_bindings,
                file_cache=file_cache, module_index=module_index,
            )
            if target is None:
                return False
            stack.append(target)
    return True


def _resolve_method_via_composition(
    file_id: str,
    class_name: str,
    method_name: str,
    *,
    file_cache: Mapping[str, _FileSymbols],
    bindings_cache: Mapping[str, Dict[str, _ImportBinding]],
    module_index: Mapping[str, str],
    subclass_index: Optional[_SubclassIndex],
) -> Optional[Tuple[str, str]]:
    """PVIZ-059: `self.method` inside mixin `class_name` whose own base
    chain does not define `method`. Every structurally-proven descendant
    class is resolved with the existing exact `_resolve_method_cross_file`;
    the reference resolves only if all descendants that resolve it agree on
    ONE owner (no descendants, disagreement, or a descendant set larger than
    the bound -> None, never a name-only guess). The enclosing class's own
    chain must be fully internal (`_class_chain_closed`)."""
    if not subclass_index or not _class_chain_closed(
        file_id, class_name, file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index,
    ):
        return None
    owners: set = set()
    seen = {(file_id, class_name)}
    stack = [(file_id, class_name)]
    while stack:
        current = stack.pop()
        for sub in subclass_index.get(current, ()):
            if sub in seen:
                continue
            seen.add(sub)
            if len(seen) > _MAX_COMPOSITION_DESCENDANTS + 1:
                return None
            hit = _resolve_method_cross_file(
                sub[0], sub[1], method_name,
                file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index,
            )
            if hit:
                owners.add(hit)
            stack.append(sub)
    if len(owners) == 1:
        return next(iter(owners))
    return None


# ---------------------------------------------------------------------------
# CR02 (D-PY1): annotation-typed parameter receivers and `super().m()`.
# A parameter annotated with an internal class C (`r: C`, `"C"`,
# `Optional[C]`, `C | None`; resolved exactly like a constructor callee) is a
# receiver of static type C. The runtime object may be any subclass, so the
# method is looked up on C AND on every structurally-proven internal
# descendant (the PVIZ-059 subclass index, bounded): one owner -> RESOLVED
# `python_annotated_receiver_call`; several owners, a descendant whose own
# chain cannot be resolved, or an abstract / NotImplementedError stub ->
# AMBIGUOUS `python_annotated_receiver_dispatch` with the possible callees.
# Protocol classes (structural typing) and methods not found on C's chain
# keep the previous answer. Seeds never override a stronger fixture /
# value-flow seed; reassignment is handled by the existing binder.
# `super().m()` in a method of a class with exactly ONE resolvable internal
# base resolves along that base's chain, unless an internal descendant has
# several bases (cooperative MRO may insert a sibling).
# ---------------------------------------------------------------------------

_PROTOCOL_BASES = frozenset({"Protocol", "typing.Protocol", "typing_extensions.Protocol", "t.Protocol"})
_OPTIONAL_HEADS = frozenset({"Optional", "typing.Optional", "t.Optional"})
_MAX_STRING_ANNOTATION = 200


def _annotation_class(
    ann: Optional[ast.AST], *, own_symbols: "_FileSymbols", bindings: Dict[str, "_ImportBinding"],
    module_index: Mapping[str, str], file_cache: Mapping[str, "_FileSymbols"], own_file_id: str,
) -> Optional[Tuple[str, str]]:
    node = ann
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        # a string annotation is untrusted repository text: bounded, and every parser failure (deep nesting ->
        # RecursionError / MemoryError) is a plain miss
        text = node.value.strip()
        if not text or len(text) > _MAX_STRING_ANNOTATION:
            return None
        try:
            node = ast.parse(text, mode="eval").body
        except (SyntaxError, ValueError, RecursionError, MemoryError) as _exc:
            swallowed("analyzer_store/call_graph_python:_annotation_class", _exc)
            return None
    if isinstance(node, ast.Subscript) and _dotted_name(node.value) in _OPTIONAL_HEADS:
        node = node.slice
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        parts = [x for x in (node.left, node.right) if not (isinstance(x, ast.Constant) and x.value is None)]
        if len(parts) != 1:
            return None
        node = parts[0]
    if not isinstance(node, (ast.Name, ast.Attribute)):
        return None
    return _resolve_constructor_target(
        node, own_symbols=own_symbols, bindings=bindings, module_index=module_index, file_cache=file_cache,
        own_file_id=own_file_id, shadowed=set(own_symbols.module_assigned),
    )


_CALLABLE_HEADS = frozenset({
    "Callable", "typing.Callable", "t.Callable", "collections.abc.Callable", "abc.Callable", "cabc.Callable",
})
_UNION_HEADS = frozenset({"Union", "typing.Union", "t.Union"})


def _annotation_alternatives(node: ast.AST, depth: int = 0) -> List[ast.AST]:
    """The alternatives of `A | B`, `Union[A, B]`, `Optional[A]`; the node itself otherwise. `None` dropped."""
    if depth > 8:
        return []
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _annotation_alternatives(node.left, depth + 1) + _annotation_alternatives(node.right, depth + 1)
    if isinstance(node, ast.Subscript):
        head = _dotted_name(node.value)
        if head in _OPTIONAL_HEADS:
            return _annotation_alternatives(node.slice, depth + 1)
        if head in _UNION_HEADS:
            parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            return [x for p in parts for x in _annotation_alternatives(p, depth + 1)]
    if isinstance(node, ast.Constant) and node.value is None:
        return []
    return [node]


def _declared_result_class(
    texts: Sequence[str], *, called: bool, symbols: "_FileSymbols", bindings: Dict[str, "_ImportBinding"],
    module_index: Mapping[str, str], file_cache: Mapping[str, "_FileSymbols"], file_id: str,
) -> Optional[Tuple[str, str]]:
    """Fork patch 0150: the ONE internal class the return annotations `texts` (of a decorator declared in
    `file_id`) name for the decorated function: for `@d(..)` the result type of a returned
    `Callable[[..], R]`, for a bare `@d` the return type itself. Names are resolved where the decorator is
    declared. Type variables, external types and `Any` name nothing; None unless exactly one class."""
    found: Set[Tuple[str, str]] = set()
    for text in texts:
        try:
            node = ast.parse(text, mode="eval").body
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                # the whole annotation written as a string: `-> "Callable[[F], Command]"`
                node = ast.parse(node.value.strip(), mode="eval").body
        except (SyntaxError, ValueError, RecursionError, MemoryError) as _exc:
            swallowed("analyzer_store/call_graph_python:_declared_result_class", _exc)
            continue
        results: List[ast.AST] = []
        for part in _annotation_alternatives(node):
            if not called:
                results.append(part)
            elif (isinstance(part, ast.Subscript) and _dotted_name(part.value) in _CALLABLE_HEADS
                    and isinstance(part.slice, ast.Tuple) and len(part.slice.elts) == 2):
                results.extend(_annotation_alternatives(part.slice.elts[1]))
        for res in results:
            hit = _annotation_class(
                res, own_symbols=symbols, bindings=bindings, module_index=module_index, file_cache=file_cache,
                own_file_id=file_id,
            )
            if hit is not None:
                found.add((hit[0], hit[1]))
    return next(iter(found)) if len(found) == 1 else None


def _class_ancestry(
    file_id: str, class_name: str, *, file_cache: Mapping[str, "_FileSymbols"],
    bindings_cache: Mapping[str, Dict[str, "_ImportBinding"]], module_index: Mapping[str, str],
) -> Tuple[List[Tuple[str, str]], List[str]]:
    """(internal ancestors incl. the class, written base spellings that did not resolve internally)."""
    seen: List[Tuple[str, str]] = []
    unresolved: List[str] = []
    stack = [(file_id, class_name)]
    while stack and len(seen) <= _MAX_COMPOSITION_DESCENDANTS:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.append(cur)
        symbols = file_cache.get(cur[0])
        table = symbols.classes.get(cur[1]) if symbols is not None else None
        if table is None:
            continue
        for base in table.bases:
            target = _resolve_base_class(
                cur[0], cur[1], base, symbols=symbols, own_bindings=bindings_cache.get(cur[0]) or {},
                file_cache=file_cache, module_index=module_index,
            )
            if target is None:
                unresolved.append(base)
            else:
                stack.append(target)
    return seen, unresolved


def _inherited_from_external_base(
    file_id: str, class_name: str, *, file_cache: Mapping[str, "_FileSymbols"],
    bindings_cache: Mapping[str, Dict[str, "_ImportBinding"]], module_index: Mapping[str, str],
    attr: Optional[str] = None,
) -> bool:
    """Accuracy overhaul (Python): a method no internal ancestor of `class_name` declares, where every base that
    does not resolve internally is imported from a module OUTSIDE the repository (`class FlaskClient(Client)`
    with `from werkzeug.test import Client`), comes from that external base. False when any base is dynamic,
    unknown or internal-but-unresolved, or when there is no external base at all."""
    kw = dict(file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index)
    ancestors, _unresolved = _class_ancestry(file_id, class_name, **kw)
    external = False
    for decl_file, decl_class in ancestors:
        symbols = file_cache.get(decl_file)
        table = symbols.classes.get(decl_class) if symbols is not None else None
        if table is None:
            return False
        bindings = bindings_cache.get(decl_file) or {}
        for base in table.bases:
            if _resolve_base_class(decl_file, decl_class, base, symbols=symbols, own_bindings=bindings,
                                   file_cache=file_cache, module_index=module_index) is not None:
                continue
            if base == _DYNAMIC_BASE or not base:
                return False
            builtin = getattr(builtins, base, None) if "." not in base and base not in bindings                 and base not in symbols.classes else None
            if isinstance(builtin, type):
                # a builtin base (`class Config(dict)`): the method is its own only if that type has it
                if attr is not None and attr != "__init__" and hasattr(builtin, attr):
                    external = True
                continue
            bound = bindings.get(base.split(".", 1)[0])
            module = str(getattr(bound, "module", "") or "") if bound is not None else ""
            if not module or module.startswith(".") or module in module_index                     or any(k.startswith(module + ".") for k in module_index):
                return False
            external = True
    return external


def _is_stub_method(node: Optional[ast.AST]) -> bool:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    if any((_dotted_name(d) or "").rsplit(".", 1)[-1] == "abstractmethod" for d in node.decorator_list):
        return True
    body = [b for b in node.body if not (isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant))]
    if not body:
        return True  # docstring / `...` only
    if len(body) == 1 and isinstance(body[0], ast.Raise):
        exc = body[0].exc
        exc = exc.func if isinstance(exc, ast.Call) else exc
        return (_dotted_name(exc) or "") == "NotImplementedError"
    return len(body) == 1 and isinstance(body[0], ast.Pass)


def _annotated_dispatch(
    cls_file: str, cls_name: str, attr: str, *, file_cache: Mapping[str, "_FileSymbols"],
    bindings_cache: Mapping[str, Dict[str, "_ImportBinding"]], module_index: Mapping[str, str],
    subclass_index: Optional["_SubclassIndex"],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[List[str]]]]:
    kw = dict(file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index)
    ancestors, unresolved = _class_ancestry(cls_file, cls_name, **kw)
    if any(b in _PROTOCOL_BASES for b in unresolved):
        return None
    hit = _resolve_method_cross_file(cls_file, cls_name, attr, **kw)
    if not hit:
        return None
    owners = {hit}
    uncertain = False
    seen = {(cls_file, cls_name)}
    stack = [(cls_file, cls_name)]
    while stack:
        cur = stack.pop()
        for sub in (subclass_index or {}).get(cur, ()):
            if sub in seen:
                continue
            seen.add(sub)
            if len(seen) > _MAX_COMPOSITION_DESCENDANTS + 1:
                uncertain = True
                stack = []
                break
            sub_hit = _resolve_method_cross_file(sub[0], sub[1], attr, **kw)
            if sub_hit:
                owners.add(sub_hit)
            else:
                uncertain = True
            stack.append(sub)
    # name-level guard: a subclass the structural index cannot see (a class declared inside a function, a base
    # reached through a package re-export) that defines `attr` may be the runtime receiver.
    named = _name_level_descendants(subclass_index, cls_name)
    if named is None or any(attr in methods for _n, methods, _b in named):
        uncertain = True
    syms = sorted(make_symbol_id(f, qualifier_chain=[c], name=attr) for f, c in owners)
    hit_table = file_cache.get(hit[0]).classes.get(hit[1]) if file_cache.get(hit[0]) else None
    stub = hit_table is None or attr in hit_table.stubs
    if len(owners) == 1 and not uncertain and not stub:
        return CallStatus.RESOLVED_INTERNAL.value, 0.75, "python_annotated_receiver_call", hit[0], syms[0], None
    # Fork patch 0130 (owner decision 2026-11-11, as patch 0124 for Java / Kotlin / Rust): the DECLARED
    # target is the edge. A descendant may override the method, or the declaration is a stub, so the edge
    # says so (own reason, lower confidence) and the possible overrides stay listed. It used to be
    # AMBIGUOUS `python_annotated_receiver_dispatch` with no edge.
    declared = make_symbol_id(hit[0], qualifier_chain=[hit[1]], name=attr)
    return (CallStatus.RESOLVED_INTERNAL.value, 0.7, "python_annotated_receiver_declared_method_dispatch",
            hit[0], declared, [s for s in syms if s != declared] or None)


def _self_field_dispatch(
    func: ast.Attribute, *, file_id: str, class_name: Optional[str], self_names: Sequence[str],
    file_cache: Mapping[str, "_FileSymbols"], bindings_cache: Mapping[str, Dict[str, "_ImportBinding"]],
    module_index: Mapping[str, str], subclass_index: Optional["_SubclassIndex"],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[List[str]]]]:
    """Fork patch 0130: `self.field.method(..)` in a method of `class_name`. The field's declared type
    (`_class_field_annotations`, on the class or the nearest internal ancestor that declares it) is the
    receiver's static type; the method resolves on it exactly like an annotated parameter. None when the
    field has no single declared type, the type is not an internal class, or it has no such method.

    A mixin (2026-12-05): when neither the class nor an ancestor declares the field, the classes that inherit
    the mixin are asked. `class Flow(EntryMixin, Base)` sets `self._runtime: Runtime` in its `__init__`;
    `self._runtime.replace(..)` in a method of `EntryMixin` runs with a `Flow` as `self`. The field's type is
    used when every inheriting class that has the field (itself or through its own ancestors) gives it the same
    internal class, and none has it without a type (binds it, itself or in an ancestor, with no declared
    type anywhere). A class that binds the field itself is never typed by the classes that inherit it. Splitting a class into mixins used to turn every such call
    into an unresolved one and its target into an unused-code candidate."""
    recv = func.value
    if not (class_name and isinstance(recv, ast.Attribute) and isinstance(recv.value, ast.Name)
            and recv.value.id in self_names):
        return None
    kw = dict(file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index)

    def declared(owner_file: str, owner_class: str) -> Any:
        """(file, class) the field is declared to hold on `owner_class` or its nearest declaring ancestor;
        False when it is declared without one internal type; None when nothing declares it."""
        ancestors, _unresolved = _class_ancestry(owner_file, owner_class, **kw)
        bound_untyped = False
        for decl_file, decl_class in ancestors:
            symbols = file_cache.get(decl_file)
            table = symbols.classes.get(decl_class) if symbols is not None else None
            if table is None or recv.attr not in table.fields:
                bound_untyped = bound_untyped or (table is not None and recv.attr in table.assigned)
                continue
            text = table.fields[recv.attr]
            if not text:
                return False
            try:
                ann = ast.parse(text, mode="eval").body
            except (SyntaxError, ValueError, RecursionError, MemoryError) as _exc:
                swallowed("analyzer_store/call_graph_python:declared", _exc)
                return False
            return _annotation_class(
                ann, own_symbols=symbols, bindings=bindings_cache.get(decl_file) or {},
                module_index=module_index, file_cache=file_cache, own_file_id=decl_file,
            ) or False
        return False if bound_untyped else None

    target = declared(file_id, class_name)
    through_host = False
    if target is None and subclass_index is not None:
        hosts: List[Tuple[str, str]] = []
        queue = list(subclass_index.get((file_id, class_name)) or ())
        while queue and len(hosts) <= _MAX_COMPOSITION_DESCENDANTS:
            host = queue.pop(0)
            if host not in hosts:
                hosts.append(host)
                queue.extend(subclass_index.get(host) or ())
        if not hosts or len(hosts) > _MAX_COMPOSITION_DESCENDANTS:
            return None
        found = {declared(hf, hc) for hf, hc in hosts} - {None}
        if len(found) != 1 or False in found:
            return None
        target, through_host = found.pop(), True
    if not target:
        return None
    got = _annotated_dispatch(target[0], target[1], func.attr, subclass_index=subclass_index, **kw)
    if got is None:
        return None
    status, conf, reason, cfile, csym, possible = got
    if reason == "python_annotated_receiver_call":
        reason = "python_mixin_host_field_receiver_call" if through_host else "python_self_field_annotated_receiver_call"
    elif reason == "python_annotated_receiver_declared_method_dispatch":
        reason = ("python_mixin_host_field_declared_method_dispatch" if through_host
                  else "python_self_field_declared_method_dispatch")
    if through_host:
        conf = min(conf, 0.72)
    return status, conf, reason, cfile, csym, possible


def _member_class(
    owner_file: str, owner_class: str, attr: str, *, file_cache: Mapping[str, "_FileSymbols"],
    bindings_cache: Mapping[str, Dict[str, "_ImportBinding"]], module_index: Mapping[str, str],
) -> Optional[Tuple[str, str]]:
    """The internal class a member of `owner_class` is DECLARED to hold: an instance field's one written type
    (`_class_field_annotations`) or a property's one return annotation, on the class or the nearest internal
    ancestor that declares the member. None when the member is a plain method, has no single declared type,
    or the type is not an internal class."""
    kw = dict(file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index)
    ancestors, _unresolved = _class_ancestry(owner_file, owner_class, **kw)
    for decl_file, decl_class in ancestors:
        symbols = file_cache.get(decl_file)
        table = symbols.classes.get(decl_class) if symbols is not None else None
        if table is None:
            continue
        if attr in table.properties:
            written = table.returns.get(attr, ())
            text = written[0] if len(written) == 1 else None
        elif attr in table.methods:
            return None
        elif attr in table.fields:
            text = table.fields[attr]
        else:
            continue
        if not text:
            return None
        try:
            ann = ast.parse(text, mode="eval").body
        except (SyntaxError, ValueError, RecursionError, MemoryError) as _exc:
            swallowed("analyzer_store/call_graph_python:_member_class", _exc)
            return None
        if isinstance(ann, ast.Attribute) and isinstance(ann.value, ast.Name) and ann.value.id == "self":
            # accuracy overhaul (Python): `self.config = self.make_config(..)` -- the field holds what that
            # method of the class DECLARES it returns (`def make_config(..) -> Config`)
            return _method_declared_class(owner_file, owner_class, ann.attr, **kw)
        return _annotation_class(
            ann, own_symbols=symbols, bindings=bindings_cache.get(decl_file) or {},
            module_index=module_index, file_cache=file_cache, own_file_id=decl_file,
        )
    return None


def _method_declared_class(
    owner_file: str, owner_class: str, method: str, *, file_cache: Mapping[str, "_FileSymbols"],
    bindings_cache: Mapping[str, Dict[str, "_ImportBinding"]], module_index: Mapping[str, str],
) -> Optional[Tuple[str, str]]:
    """The ONE internal class the return annotation(s) of `method`, as declared on `owner_class` or its nearest
    internal ancestor, name; None otherwise."""
    hit = _resolve_method_cross_file(owner_file, owner_class, method, file_cache=file_cache,
                                     bindings_cache=bindings_cache, module_index=module_index)
    if not hit:
        return None
    symbols = file_cache.get(hit[0])
    table = symbols.classes.get(hit[1]) if symbols is not None else None
    texts = table.returns.get(method, ()) if table is not None else ()
    if not texts:
        return None
    return _declared_result_class(texts, called=False, symbols=symbols, bindings=bindings_cache.get(hit[0]) or {},
                                  module_index=module_index, file_cache=file_cache, file_id=hit[0])


_EXTERNAL_VALUE = ("", "")  # a receiver chain's value is an object of code outside the repository


def _member_declared_anywhere(owner_file: str, owner_class: str, attr: str, **kw: Any) -> bool:
    ancestors, _unresolved = _class_ancestry(owner_file, owner_class, **kw)
    for decl_file, decl_class in ancestors:
        symbols = kw["file_cache"].get(decl_file)
        table = symbols.classes.get(decl_class) if symbols is not None else None
        if table is not None and (attr in table.methods or attr in table.fields or attr in table.properties):
            return True
    return False


def _receiver_chain_type(
    expr: ast.AST, *, file_id: str, class_name: Optional[str], local_constructed: Mapping[str, Any],
    depth: int = 0, **kw: Any,
) -> Optional[Tuple[str, str]]:
    """Accuracy overhaul (Python): the internal class a receiver chain `a.b.c` declares (`_member_class` link by
    link, from `self` or a name this function typed), `_EXTERNAL_VALUE` once a link is a member no internal
    ancestor declares on a class with an external base (`jinja_env.filters`: jinja2's), else None."""
    if depth > 6:
        return None
    if isinstance(expr, ast.Name):
        if expr.id == "self" and class_name:
            return (file_id, class_name)
        held = local_constructed.get(expr.id)
        if isinstance(held, tuple) and len(held) >= 3 and isinstance(held[0], str) and isinstance(held[1], str):
            return (held[0], held[1])
        return None
    if not isinstance(expr, ast.Attribute):
        return None
    owner = _receiver_chain_type(expr.value, file_id=file_id, class_name=class_name,
                                 local_constructed=local_constructed, depth=depth + 1, **kw)
    if owner is None or owner == _EXTERNAL_VALUE:
        return owner
    target = _member_class(owner[0], owner[1], expr.attr, **kw)
    if target is not None:
        return target
    if not _member_declared_anywhere(owner[0], owner[1], expr.attr, **kw)             and _inherited_from_external_base(owner[0], owner[1], **kw):
        return _EXTERNAL_VALUE
    return None


def _member_chain_dispatch(
    func: ast.Attribute, *, file_id: str, class_name: Optional[str], local_constructed: Mapping[str, Any],
    file_cache: Mapping[str, "_FileSymbols"], bindings_cache: Mapping[str, Dict[str, "_ImportBinding"]],
    module_index: Mapping[str, str], subclass_index: Optional["_SubclassIndex"],
) -> Optional[Tuple[str, float, str, Optional[str], Optional[str], Optional[List[str]]]]:
    """`owner.member.method(..)`: the owner is a name whose class this function proves or declares
    (`manager: OrderManager`, `manager = OrderManager(..)`), `self`, or a typed field of `self`
    (`self._manager`); the member is a field or property whose type the owner's class declares
    (`_member_class`). The method then resolves on that declared type exactly like an annotated parameter
    (subclass-override guarded). None when any link has no single declared internal class."""
    recv = func.value
    if not isinstance(recv, ast.Attribute):
        return None
    kw = dict(file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index)
    # accuracy overhaul (Python): a chain of any depth (`app.jinja_env.filters.keys()`), link by link
    target = _receiver_chain_type(recv, file_id=file_id, class_name=class_name, local_constructed=local_constructed,
                                  **kw)
    if target is None:
        return None
    if target == _EXTERNAL_VALUE:
        return CallStatus.EXTERNAL.value, 0.65, "python_external_member_value_call", None, None, None
    got = _annotated_dispatch(target[0], target[1], func.attr, subclass_index=subclass_index, **kw)
    if got is None:
        if not _member_declared_anywhere(target[0], target[1], func.attr, **kw)                 and _inherited_from_external_base(target[0], target[1], attr=func.attr, **kw):
            # accuracy overhaul (Python): `app.config.update(..)` with `class Config(dict)`
            return CallStatus.EXTERNAL.value, 0.7, "python_method_inherited_from_external_base", None, None, None
        return None
    status, conf, reason, cfile, csym, possible = got
    if reason == "python_annotated_receiver_call":
        reason = "python_member_chain_receiver_call"
    elif reason == "python_annotated_receiver_declared_method_dispatch":
        reason = "python_member_chain_declared_method_dispatch"
    return status, conf, reason, cfile, csym, possible


def _super_target(
    file_id: str, class_name: Optional[str], attr: str, *, file_cache: Mapping[str, "_FileSymbols"],
    bindings_cache: Mapping[str, Dict[str, "_ImportBinding"]], module_index: Mapping[str, str],
    subclass_index: Optional["_SubclassIndex"],
) -> Optional[Tuple[str, str]]:
    symbols = file_cache.get(file_id)
    table = symbols.classes.get(class_name) if (symbols is not None and class_name) else None
    if table is None or len(table.bases) != 1:
        return None
    base = _resolve_base_class(
        file_id, class_name, table.bases[0], symbols=symbols, own_bindings=bindings_cache.get(file_id) or {},
        file_cache=file_cache, module_index=module_index,
    )
    if base is None:
        return None
    seen = {(file_id, class_name)}
    stack = [(file_id, class_name)]
    while stack:
        cur = stack.pop()
        for sub in (subclass_index or {}).get(cur, ()):
            if sub in seen:
                continue
            seen.add(sub)
            sub_table = file_cache.get(sub[0]).classes.get(sub[1]) if file_cache.get(sub[0]) else None
            if sub_table is None or len(sub_table.bases) != 1 or len(seen) > _MAX_COMPOSITION_DESCENDANTS + 1:
                return None
            stack.append(sub)
    named = _name_level_descendants(subclass_index, class_name)
    if named is None or any(nbases > 1 for _n, _m, nbases in named):
        return None  # a (possibly unseen) multiple-inheritance descendant may reorder the MRO
    return _resolve_method_cross_file(
        base[0], base[1], attr, file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index,
    )


def _walk_without_nested_scopes(root: ast.AST):
    """`ast.walk` that never enters function/class/lambda bodies -- module
    scope call sites only (PVIZ-160)."""
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, _NESTED_SCOPE_NODES):
                stack.append(child)




# Fork patch 0101 (CALLGRAPH-01): methods of the builtin container/string types. A call such as `items.append(x)` on a
# name that only ever holds a list, or `", ".join(parts)`, calls the builtin, never anything in the repository.
_PY_BUILTIN_METHODS = {
    kind: frozenset(name for name in dir(typ) if not name.startswith("_"))
    for kind, typ in (("list", list), ("dict", dict), ("set", set), ("str", str), ("bytes", bytes), ("tuple", tuple))
}
_PY_BUILTIN_CTORS = {"list": "list", "dict": "dict", "set": "set", "str": "str", "bytes": "bytes", "tuple": "tuple",
                     "sorted": "list"}

# Overhaul phase 1: the open-receiver reasons a std-typed receiver upgrades to EXTERNAL `python_std_method_call`.
_PY_STD_UPGRADABLE = frozenset({
    "python_receiver_shadowed_by_local_binding", "python_attribute_call_complex_receiver",
    "python_attribute_call_unknown_receiver_type",
})
_PY_STD_FLOW: List[Any] = []


def _py_std_flow() -> Optional[Any]:
    """The std-typing helper over the image's Python std pack (loaded once); None without a pack."""
    if not _PY_STD_FLOW:
        flow = None
        try:
            from analyzer.python_std_flow import PyStdFlow
            from analyzer.python_std_pack import load_pack

            pack = load_pack()
            flow = PyStdFlow(pack) if pack is not None else None
        except Exception:
            flow = None
        _PY_STD_FLOW.append(flow)
    return _PY_STD_FLOW[0]


def _py_literal_kind(expr: ast.AST) -> Optional[str]:
    """Builtin type of a literal/comprehension expression, else None."""
    if isinstance(expr, (ast.List, ast.ListComp)):
        return "list"
    if isinstance(expr, (ast.Dict, ast.DictComp)):
        return "dict"
    if isinstance(expr, (ast.Set, ast.SetComp)):
        return "set"
    if isinstance(expr, ast.JoinedStr):
        return "str"
    if isinstance(expr, ast.Tuple):
        return "tuple"
    if isinstance(expr, ast.Constant):
        if isinstance(expr.value, str):
            return "str"
        if isinstance(expr.value, bytes):
            return "bytes"
    return None


def _py_builtin_value_kind(expr: ast.AST, *, own_symbols: Any, bindings: Mapping[str, Any]) -> Optional[str]:
    kind = _py_literal_kind(expr)
    if kind is not None:
        return kind
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
        name = expr.func.id
        if (
            name in _PY_BUILTIN_CTORS and name not in bindings
            and name not in own_symbols.functions and name not in own_symbols.classes
        ):
            return _PY_BUILTIN_CTORS[name]
    return None


def _py_annotation_builtin_kind(ann: Optional[ast.AST], *, own_symbols: Any, bindings: Mapping[str, Any]) -> Optional[str]:
    """Fork patch 0113 (CALLGRAPH-02): the builtin container/string type a parameter annotation names: `str`, `dict[str, X]`,
    `Optional[str]`, `str | None`. A name the file rebinds (an import, a class or function of that name) is not the builtin."""
    if ann is None:
        return None
    if isinstance(ann, ast.Name):
        if ann.id in _PY_BUILTIN_METHODS and ann.id not in bindings \
                and ann.id not in own_symbols.functions and ann.id not in own_symbols.classes:
            return ann.id
        return None
    if isinstance(ann, ast.Subscript):
        base = ann.value
        if isinstance(base, ast.Name) and base.id in _PY_BUILTIN_METHODS:
            return _py_annotation_builtin_kind(base, own_symbols=own_symbols, bindings=bindings)
        leaf = base.id if isinstance(base, ast.Name) else (base.attr if isinstance(base, ast.Attribute) else None)
        if leaf == "Optional":
            return _py_annotation_builtin_kind(ann.slice, own_symbols=own_symbols, bindings=bindings)
        return None
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        left, right = ann.left, ann.right
        if isinstance(right, ast.Constant) and right.value is None:
            return _py_annotation_builtin_kind(left, own_symbols=own_symbols, bindings=bindings)
        if isinstance(left, ast.Constant) and left.value is None:
            return _py_annotation_builtin_kind(right, own_symbols=own_symbols, bindings=bindings)
        lk = _py_annotation_builtin_kind(left, own_symbols=own_symbols, bindings=bindings)
        rk = _py_annotation_builtin_kind(right, own_symbols=own_symbols, bindings=bindings)
        return lk if lk is not None and lk == rk else None
    return None


def _py_builtin_locals(
    func_node: ast.AST, *, own_symbols: Any, bindings: Mapping[str, Any], annotated_out: Optional[Set[str]] = None,
) -> Dict[str, str]:
    """Names of this scope that hold ONE builtin container/string type at every binding (a `**kwargs` parameter counts as a
    dict; fork patch 0113: so does a parameter ANNOTATED with a builtin type, which `annotated_out` collects). Any other way of
    binding the name (an unannotated or otherwise annotated parameter, loop/with/except target, import, nested def/class,
    `global`, `nonlocal`, walrus, `del`, unpacking, a non-builtin value) removes it. Nested scopes are not entered."""
    kinds: Dict[str, Set[str]] = {}
    bad: Set[str] = set()
    ok_targets: Set[int] = set()
    if isinstance(func_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        a = func_node.args
        for arg in list(a.posonlyargs) + list(a.args) + list(a.kwonlyargs):
            akind = _py_annotation_builtin_kind(arg.annotation, own_symbols=own_symbols, bindings=bindings)
            if akind is None:
                bad.add(arg.arg)
            else:
                kinds.setdefault(arg.arg, set()).add(akind)
                if annotated_out is not None:
                    annotated_out.add(arg.arg)
        if a.kwarg is not None:
            kinds.setdefault(a.kwarg.arg, set()).add("dict")
        if a.vararg is not None:
            kinds.setdefault(a.vararg.arg, set()).add("tuple")
    stack = list(ast.iter_child_nodes(func_node))
    while stack:
        node = stack.pop()
        if isinstance(node, _NESTED_SCOPE_NODES):
            nm = getattr(node, "name", None)
            if nm:
                bad.add(nm)
            continue
        if isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
            kind = _py_builtin_value_kind(node.value, own_symbols=own_symbols, bindings=bindings)
            for t in node.targets:
                if kind is None:
                    bad.add(t.id)
                else:
                    kinds.setdefault(t.id, set()).add(kind)
                ok_targets.add(id(t))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            kind = _py_builtin_value_kind(node.value, own_symbols=own_symbols, bindings=bindings) if node.value else None
            if kind is None:
                bad.add(node.target.id)
            else:
                kinds.setdefault(node.target.id, set()).add(kind)
            ok_targets.add(id(node.target))
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
            ok_targets.add(id(node.target))
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bad.update(node.names)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for al in node.names:
                bad.add((al.asname or al.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bad.add(node.name)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            bad.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            bad.add(node.rest)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)) and id(node) not in ok_targets:
            bad.add(node.id)
        stack.extend(ast.iter_child_nodes(node))
    return {n: next(iter(k)) for n, k in kinds.items() if len(k) == 1 and n not in bad}


def _scope_name_bindings(scope_node: ast.AST) -> Tuple[Dict[str, ast.AST], Set[str]]:
    """Accuracy overhaul (Python): (name -> its ONE undecorated nested `def` in this function's own scope, every
    other name the scope binds). A name bound by two defs, a decorated def, or a def plus anything else (a
    parameter, an assignment, a loop / with / except target, an import, a class, a global / nonlocal
    declaration) is in the second set only."""
    defs: Dict[str, List[ast.AST]] = {}
    other: Set[str] = set()
    args = getattr(scope_node, "args", None)
    if args is not None:
        for a in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs) + [x for x in (args.vararg, args.kwarg) if x]:
            other.add(a.arg)
    stack: List[ast.AST] = list(getattr(scope_node, "body", None) or [])
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defs.setdefault(node.name, []).append(node)
            continue  # its body is its own scope
        if isinstance(node, ast.ClassDef):
            other.add(node.name)
            continue
        if isinstance(node, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            other.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for al in node.names:
                other.add((al.asname or al.name).split(".", 1)[0])
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            other.update(node.names)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            other.add(node.name)
        elif isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
            other.add(node.target.id)
        stack.extend(ast.iter_child_nodes(node))
    single = {n: d[0] for n, d in defs.items() if len(d) == 1 and not d[0].decorator_list and n not in other}
    other.update(n for n in defs if n not in single)
    return single, other


def _nested_scope_paths(func_node: ast.AST) -> Dict[int, Tuple[str, ...]]:
    """Accuracy overhaul (Python): node id -> the path of named nested scopes (defs and classes) of `func_node`
    whose BODY the node is in (`("generate",)`, `("Handler", "get")`). Decorators, default values, base classes and
    annotations of a nested def / class run in the enclosing scope; a lambda has no name and stays with its
    enclosing scope. Nodes directly in `func_node` are not in the map."""
    out: Dict[int, Tuple[str, ...]] = {}

    def walk(nodes: List[ast.AST], path: Tuple[str, ...]) -> None:
        stack = list(nodes)
        while stack:
            node = stack.pop()
            if path:
                out[id(node)] = path
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                outer = [c for c in ast.iter_child_nodes(node) if c not in node.body]
                stack.extend(outer)
                walk(list(node.body), path + (node.name,))
                continue
            stack.extend(ast.iter_child_nodes(node))

    walk(list(getattr(func_node, "body", None) or []), ())
    return out


_SELF_REBOUND = "rebound"


def _nested_self_binders(func_node: ast.AST) -> Tuple[Dict[int, Dict[str, Any]], Dict[Tuple[str, ...], ast.ClassDef]]:
    """Accuracy overhaul (Python): which scope binds `self` / `cls` at each node of `func_node`. Nodes where the
    outer method's own `self` / `cls` is meant are not in the map. Under a method of a nested class
    (`class Handler: def get(self): ..`) the name holds an instance of THAT class: the value is the class's path of
    nested scopes from `func_node` (`("Handler",)`). A nested function or lambda taking a parameter of that name
    rebinds it to something unknown: `_SELF_REBOUND`. Also returns path -> nested ClassDef."""
    out: Dict[int, Dict[str, Any]] = {}
    classes: Dict[Tuple[str, ...], ast.ClassDef] = {}

    def params(node: ast.AST) -> List[str]:
        a = node.args
        return [p.arg for p in list(getattr(a, "posonlyargs", [])) + list(a.args) + list(a.kwonlyargs)] + [
            p.arg for p in (a.vararg, a.kwarg) if p is not None]

    def walk(nodes: List[ast.AST], path: Tuple[str, ...], binders: Dict[str, Any], in_class: bool) -> None:
        stack = [(n, in_class) for n in nodes]
        while stack:
            node, direct = stack.pop()
            if binders:
                out[id(node)] = binders
            if isinstance(node, ast.ClassDef):
                stack.extend((c, False) for c in ast.iter_child_nodes(node) if c not in node.body)
                classes[path + (node.name,)] = node
                walk(list(node.body), path + (node.name,), binders, True)
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                inner = dict(binders)
                names = params(node)
                for n in ("self", "cls"):
                    if n in names:
                        inner[n] = _SELF_REBOUND
                is_def = not isinstance(node, ast.Lambda)
                static = is_def and any((_dotted_name(d) or "") == "staticmethod" for d in node.decorator_list)
                if is_def and direct and names and not static and names[0] in ("self", "cls"):
                    pos = list(getattr(node.args, "posonlyargs", [])) + list(node.args.args)
                    if pos and pos[0].arg == names[0]:
                        inner[names[0]] = path
                if is_def:
                    stack.extend((c, False) for c in ast.iter_child_nodes(node) if c not in node.body)
                    walk(list(node.body), path + (node.name,), inner, False)
                else:
                    walk([node.body], path, inner, False)
                    stack.extend((c, False) for c in ast.iter_child_nodes(node.args))
                continue
            stack.extend((c, False) for c in ast.iter_child_nodes(node))

    walk(list(getattr(func_node, "body", None) or []), (), {}, False)
    return out, classes


def _nested_class_self_call(
    class_path: Tuple[str, ...], classes: Mapping[Tuple[str, ...], ast.ClassDef], attr: str, *,
    file_id: str, caller_symbol: str, base_is_external: Optional[Any] = None,
) -> Tuple[str, float, str, Optional[str], Optional[str]]:
    """Accuracy overhaul (Python): `self.attr(..)` in a method of a class nested in a function. The class is not
    in the file's class tables, so its own body is the evidence: one undecorated `def attr` there is the callee
    (`<outer>.Handler.attr`, the symbol its own calls are made under). A name the body does not declare, on a
    class whose every base is imported from outside the repository (`class FlaskTask(Task)`, celery's `Task`),
    is the external base's -- EXTERNAL `python_method_inherited_from_external_base` (0.7, an assumption: the
    instance could also set it). Anything else -- defined twice, decorated, an internal or unknown base, no
    base -- is not claimed."""
    cls = classes.get(class_path)
    body = cls.body if cls is not None else []
    defs = [n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == attr]
    if len(defs) == 1 and not defs[0].decorator_list:
        return (CallStatus.RESOLVED_INTERNAL.value, 0.85, "python_nested_class_self_method_call", file_id,
                f"{caller_symbol}.{'.'.join(class_path)}.{attr}")
    declared = any(
        (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == attr)
        or (isinstance(n, (ast.Assign, ast.AnnAssign))
            and any(isinstance(t, ast.Name) and t.id == attr
                    for t in (n.targets if isinstance(n, ast.Assign) else [n.target])))
        for n in body
    )
    if (not declared and cls is not None and cls.bases and not cls.keywords and base_is_external is not None
            and all(base_is_external(b) for b in cls.bases)):
        return CallStatus.EXTERNAL.value, 0.7, "python_method_inherited_from_external_base", None, None
    return CallStatus.UNRESOLVED.value, 0.3, "python_nested_class_self_method_not_found", None, None


_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)


def _literal_sequence(node: ast.AST) -> bool:
    """A literal list / tuple / set (`for f in (a, b):`): its elements are written in the source, so a call of the
    loop variable is enumerable, not decided at run time."""
    return isinstance(node, (ast.List, ast.Tuple, ast.Set))


def _dynamic_name_calls(func_node: ast.AST, *, skip_first: bool) -> Dict[int, str]:
    """Accuracy overhaul (DYNAMIC): for each bare call `name(..)` in `func_node` (its nested functions, lambdas and
    comprehensions included) whose function value is chosen at run time, its `dynamic_kind`. The innermost scope
    that binds `name` decides, and only when it binds it in ONE way:
      - only as a parameter (`def f(cb): cb()`) -> "parameter" (a method's own `self` / `cls` is not one);
      - only as the target of a loop or comprehension over a non-literal iterable (`for f in funcs: f()`)
        -> "container";
      - only by one assignment of a runtime value (`_runtime_value_source`: a subscript, `.get(..)`,
        `getattr(o, <non-literal>)`, or a parameter of that scope) -> its kind.
    A name bound anywhere else -- a def, an import, a lambda, any other value, `global` / `nonlocal`, or not in
    this function at all -- is not in the map."""
    out: Dict[int, str] = {}
    Ways = List[Tuple[str, Optional[ast.AST], Set[str]]]

    def binding_table(scope: ast.AST, skip: bool) -> Dict[str, Ways]:
        """name -> [(how, value, params)] for every way `scope` binds it; how in param|loop|assign|other."""
        table: Dict[str, Ways] = {}
        params: Set[str] = set()
        if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            a = scope.args
            pos = list(a.posonlyargs) + list(a.args)
            if skip and pos:
                table.setdefault(pos[0].arg, []).append(("other", None, params))
                pos = pos[1:]
            for p in pos + list(a.kwonlyargs) + [x for x in (a.vararg, a.kwarg) if x is not None]:
                params.add(p.arg)
                table.setdefault(p.arg, []).append(("param", None, params))
        if isinstance(scope, _COMPREHENSIONS):
            for gen in scope.generators:
                how = "other" if _literal_sequence(gen.iter) else "loop"
                for n in ast.walk(gen.target):
                    if isinstance(n, ast.Name):
                        table.setdefault(n.id, []).append((how, None, params))
            return table
        if isinstance(scope, ast.Lambda):
            return table
        stack: List[ast.AST] = list(scope.body)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                table.setdefault(node.name, []).append(("other", None, params))
                continue
            if isinstance(node, (ast.Lambda,) + _COMPREHENSIONS):
                continue
            if isinstance(node, (ast.Global, ast.Nonlocal)):
                for n in node.names:
                    table.setdefault(n, []).append(("other", None, params))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for al in node.names:
                    table.setdefault((al.asname or al.name).split(".")[0], []).append(("other", None, params))
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                how = "other" if _literal_sequence(node.iter) else "loop"
                for n in ast.walk(node.target):
                    if isinstance(n, ast.Name):
                        table.setdefault(n.id, []).append((how, None, params))
                stack.extend([node.iter] + node.body + node.orelse)
                continue
            elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                table.setdefault(node.targets[0].id, []).append(("assign", node.value, params))
                stack.append(node.value)
                continue
            elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                table.setdefault(node.id, []).append(("other", None, params))
            elif isinstance(node, ast.ExceptHandler) and node.name:
                table.setdefault(node.name, []).append(("other", None, params))
            elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and getattr(node, "name", None):
                table.setdefault(node.name, []).append(("other", None, params))
            stack.extend(ast.iter_child_nodes(node))
        return table

    def kind_of(name: str, chain: Tuple[Dict[str, Ways], ...]) -> Optional[str]:
        for table in reversed(chain):
            ways = table.get(name)
            if not ways:
                continue
            hows = {w[0] for w in ways}
            if hows == {"param"}:
                return "parameter"
            if hows == {"loop"}:
                return "container"
            if len(ways) == 1 and ways[0][0] == "assign":
                return _runtime_value_source(ways[0][1], ways[0][2])
            return None
        return None

    def visit(scope: ast.AST, chain: tuple, skip: bool) -> None:
        chain = chain + (binding_table(scope, skip),)
        if isinstance(scope, ast.Lambda):
            roots: List[ast.AST] = [scope.body]
        elif isinstance(scope, _COMPREHENSIONS):
            roots = [scope.key, scope.value] if isinstance(scope, ast.DictComp) else [scope.elt]
            roots += [i for g in scope.generators for i in g.ifs]
            roots += [g.iter for g in scope.generators[1:]]
        else:
            roots = list(scope.body)
        stack = list(roots)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                stack.extend(node.decorator_list)
                stack.extend(d for d in list(node.args.defaults) + list(node.args.kw_defaults) if d is not None)
                visit(node, chain, False)
                continue
            if isinstance(node, ast.ClassDef):
                stack.extend(list(node.decorator_list) + list(node.bases))
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        static = any((_dotted_name(d) or "") == "staticmethod" for d in item.decorator_list)
                        stack.extend(item.decorator_list)
                        visit(item, chain, not static)
                continue
            if isinstance(node, ast.Lambda):
                visit(node, chain, False)
                continue
            if isinstance(node, _COMPREHENSIONS):
                stack.append(node.generators[0].iter)
                visit(node, chain, False)
                continue
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                kind = kind_of(node.func.id, chain)
                if kind is not None:
                    out[id(node)] = kind
            stack.extend(ast.iter_child_nodes(node))

    visit(func_node, (), skip_first)
    return out


def _dynamic_callee_kind(func: ast.AST, factory_names: frozenset, class_like: Any = None) -> Optional[str]:
    """Accuracy overhaul (DYNAMIC): the `dynamic_kind` of a call whose callee is not a name or attribute:
      - `d[k](..)` -> "container";
      - `getattr(o, <non-literal>)(..)` -> "computed_name";
      - `x.get(k)(..)` -> "container";
      - any other `<call>(..)(..)` -> "call_result", unless the inner call names a repository function that returns
        one of its own nested functions or a lambda (`factory_names`: a decorator factory, `bp.route("/")(f)`, whose
        result is known code).
    A subscript of a class (`ConfigAttribute[bool]("X")`, `class_like`) constructs that generic class: not dynamic.
    None for anything else (a lambda called in place, a literal)."""
    if isinstance(func, ast.Subscript):
        if class_like is not None and class_like(func.value):
            return None
        return "container"
    if not isinstance(func, ast.Call):
        return None
    inner = func.func
    if isinstance(inner, ast.Name) and inner.id == "getattr":
        return "computed_name" if len(func.args) >= 2 and not isinstance(func.args[1], ast.Constant) else None
    if isinstance(inner, ast.Attribute) and inner.attr == "get" and func.args:
        return "container"
    name = inner.attr if isinstance(inner, ast.Attribute) else inner.id if isinstance(inner, ast.Name) else None
    if name is not None and name in factory_names:
        return None
    if name == "type" and isinstance(inner, ast.Name):
        return None  # `type(self)(..)`: constructs the instance's own class -- polymorphic, not a run-time value
    if name is not None and (name[:1].isupper() or (class_like is not None and class_like(inner))):
        return None  # `Path(..)(value)`: an instance of a class is called -- its `__call__`, named by the class
    return "call_result"


def _returns_nested_callable(func: ast.AST) -> bool:
    """`func` returns one of its own nested defs or a lambda (`def route(..): def decorator(f): ..; return decorator`)."""
    if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    nested = {n.name for n in getattr(func, "body", []) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for n in (x for stmt in func.body for x in _walk_without_nested_scopes(stmt)):
        if isinstance(n, ast.Return) and n.value is not None:
            if isinstance(n.value, ast.Lambda) or (isinstance(n.value, ast.Name) and n.value.id in nested):
                return True
    return False


# (file cache, names): the cache object itself is held, so a freed cache's reused id() can never return stale names
_FACTORY_NAMES: List[Tuple[Any, frozenset]] = []
# (file cache, the repository's pytest fixture names), registered by build_python_call_graph
_FIXTURE_NAMES: List[Tuple[Any, frozenset]] = []


def _register_fixture_names(file_cache: Mapping[str, Any], names: frozenset) -> None:
    if len(_FIXTURE_NAMES) > 4:
        _FIXTURE_NAMES.clear()
    _FIXTURE_NAMES.append((file_cache, names))


def _fixture_names(file_cache: Mapping[str, Any]) -> frozenset:
    for cache, names in _FIXTURE_NAMES:
        if cache is file_cache:
            return names
    return frozenset()


def _factory_names(file_cache: Mapping[str, Any]) -> frozenset:
    """Names of the repository's functions and methods that return a nested function or lambda (decorator
    factories), computed once per analysis (keyed by the file cache)."""
    for cache, hit in _FACTORY_NAMES:
        if cache is file_cache:
            return hit
    names: Set[str] = set()
    for symbols in file_cache.values():
        names.update(getattr(symbols, "factories", ()) or ())
    if len(_FACTORY_NAMES) > 4:
        _FACTORY_NAMES.clear()
    _FACTORY_NAMES.append((file_cache, frozenset(names)))
    return _FACTORY_NAMES[-1][1]


def _has_self_parameter(func_node: ast.AST, scope: Any) -> bool:
    """The first parameter of `func_node` is the instance / class (`self`, `cls`): a method that is not a staticmethod."""
    return bool(
        scope.class_name and isinstance(func_node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and not any((_dotted_name(d) or "") == "staticmethod" for d in func_node.decorator_list)
    )


def _callable_field(
    file_id: str, class_name: str, attr: str, *, file_cache: Mapping[str, Any],
    bindings_cache: Mapping[str, Mapping[str, Any]], module_index: Mapping[str, str], depth: int = 0,
) -> bool:
    """Accuracy overhaul (DYNAMIC): `attr` of an instance of `class_name` is a stored callable chosen at run time --
    the nearest class of its (repository) lineage that binds `attr` holds it in `callable_fields`. A class that
    defines or assigns `attr` any other way decides it is not; a lineage that leaves the repository before
    binding it says nothing."""
    symbols = file_cache.get(file_id)
    ct = symbols.classes.get(class_name) if symbols is not None else None
    if ct is None or depth > 12:
        return False
    if attr in ct.callable_fields:
        return True
    if attr in ct.methods or attr in ct.assigned:
        return False
    for base in ct.bases:
        hit = _resolve_base_class(
            file_id, class_name, base, symbols=symbols, own_bindings=bindings_cache.get(file_id) or {},
            file_cache=file_cache, module_index=module_index,
        )
        if hit is not None and _callable_field(
            hit[0], hit[1], attr, file_cache=file_cache, bindings_cache=bindings_cache,
            module_index=module_index, depth=depth + 1,
        ):
            return True
    return False


def _nested_def_calls(func_node: ast.AST) -> Dict[int, Tuple[str, ...]]:
    """Accuracy overhaul (Python): for each bare call `name(..)` in `func_node` (including calls inside its nested
    functions) that runs a nested `def` -- the innermost enclosing function scope that binds `name` does so by one
    undecorated `def` and nothing else -- the def-name path from `func_node` to it (`("generate",)`,
    `("index", "generate")`). A call under a nested class, or whose name an enclosing scope binds otherwise, is
    not in the map."""
    out: Dict[int, Tuple[str, ...]] = {}

    def visit(scope_node: ast.AST, path: Tuple[str, ...],
              chain: Tuple[Tuple[Tuple[str, ...], Dict[str, ast.AST], Set[str]], ...]) -> None:
        single, other = _scope_name_bindings(scope_node)
        chain = chain + ((path, single, other),)
        stack: List[ast.AST] = list(getattr(scope_node, "body", None) or [])
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                stack.extend(node.decorator_list)
                visit(node, path + (node.name,), chain)
                continue
            if isinstance(node, ast.ClassDef):
                continue
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                name = node.func.id
                for spath, ssingle, sother in reversed(chain):
                    if name in ssingle:
                        out[id(node)] = spath + (name,)
                        break
                    if name in sother:
                        break
            stack.extend(ast.iter_child_nodes(node))

    visit(func_node, (), ())
    return out


def _visit_function_body(
    func_node: ast.AST,
    *,
    scope: _EnclosingScope,
    file_id: str,
    own_symbols: _FileSymbols,
    bindings: Dict[str, _ImportBinding],
    module_index: Mapping[str, str],
    file_cache: Mapping[str, _FileSymbols],
    bindings_cache: Mapping[str, Dict[str, _ImportBinding]],
    out: List[ResolvedCall],
    producer_index: Optional[_ProducerIndex] = None,
    fixture_seed: Optional[Dict[str, Tuple[str, str, str]]] = None,
    dict_return_index: Optional[_DictReturnIndex] = None,
    value_flow_seed: Optional[Dict[str, List[Any]]] = None,
    subclass_index: Optional[_SubclassIndex] = None,
    lexical_shadowed: frozenset = frozenset(),
    extra_shadowed: frozenset = frozenset(),
) -> None:
    caller_qualifier = [scope.class_name] if scope.class_name else []
    caller_symbol = make_symbol_id(file_id, qualifier_chain=caller_qualifier, name=scope.name)
    # PVIZ-246 (PASS-89): positional shadows only. Per call site,
    # `_site_shadowed` adds the head name when its load position is shadowed
    # in `lexical_shadowed` (its nearest binding is a local non-import one,
    # or a module-scope import rebound at module scope). Module-scope code
    # additionally treats every module-assigned name as rebound
    # (flow-insensitive, conservative). Only ever adds suppression.
    shadowed = set(own_symbols.module_assigned) if scope.kind == "module" else set()
    shadowed |= set(extra_shadowed)

    # PVIZ-068 section 8: split this function's seeded parameters into
    # single-valued (fed into the one normal pass below, same as a fixture
    # seed) and multi-valued (callsite-sensitive -- replayed once per
    # distinct candidate value so neither caller's evidence is dropped nor
    # the two are ever merged into one false guess).
    single_valued_seed: Dict[str, Any] = {}
    multi_valued_seed: Dict[str, List[Any]] = {}
    for pname, candidates in (value_flow_seed or {}).items():
        if len(candidates) == 1:
            single_valued_seed[pname] = candidates[0]
        elif len(candidates) > 1:
            multi_valued_seed[pname] = candidates

    base_initial_env: Dict[str, Any] = dict(fixture_seed or {})
    base_initial_env.update(single_valued_seed)
    # CR02 (D-PY1): annotation-typed parameters (weakest seed; dispatch-guarded at the call).
    if isinstance(func_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        fargs = func_node.args
        params = list(getattr(fargs, "posonlyargs", [])) + list(fargs.args) + list(fargs.kwonlyargs)
        if scope.class_name and params and not any(
            (_dotted_name(d) or "") == "staticmethod" for d in func_node.decorator_list
        ):
            params = params[1:]
        for prm in params:
            if prm.annotation is None or prm.arg in base_initial_env or prm.arg in multi_valued_seed:
                continue
            ann_cls = _annotation_class(
                prm.annotation, own_symbols=own_symbols, bindings=bindings, module_index=module_index,
                file_cache=file_cache, own_file_id=file_id,
            )
            if ann_cls is not None:
                base_initial_env[prm.arg] = (ann_cls[0], ann_cls[1], "annotated")

    # Overhaul phase 1 (L2 + L4): the standard-library signature pack (typeshed). Types of this scope's names that a std
    # source PROVES (literal, std constructor / function through an unshadowed import, std annotation, loop / with
    # target); a call on such a receiver whose method the pack declares is std's.
    std_flow = _py_std_flow()
    std_ctx = None
    if std_flow is not None:
        from analyzer.python_std_flow import scope_env as _py_scope_env

        std_ctx = _py_scope_env(
            std_flow, func_node, bindings=bindings, module_index=module_index, own=own_symbols,
            shadow=set(lexical_shadowed),
        )

    def _emit_for_env(initial_env: Dict[str, Any], sink: List[ResolvedCall]) -> None:
        # PVIZ-057/PVIZ-017/PVIZ-060/PVIZ-068: `name = Class(...)` /
        # `name = factory(...)` / `name = other_bound_name` / dict-literal /
        # dict(...) / literal-key-extraction local receiver bindings (plus
        # parameter/container seeds), computed once per function body (per
        # replay) so the attribute-call loop below can resolve
        # `recv.method(...)` without re-walking the function for every call
        # site.
        local_constructed = _bind_constructor_locals(
            func_node,
            own_symbols=own_symbols, bindings=bindings, module_index=module_index,
            file_cache=file_cache, own_file_id=file_id, shadowed=shadowed,
            producer_index=producer_index, dict_return_index=dict_return_index,
            initial_env=initial_env, lexical_shadowed=lexical_shadowed, bindings_cache=bindings_cache,
        )
        _emit_calls(local_constructed, sink)

    def _emit_reference(node: ast.Attribute, sink: List[ResolvedCall]) -> None:
        # PVIZ-059: `self.method` / `cls.method` used as a value (e.g.
        # `command=self._show_dialog`), resolved only through the exact
        # class-chain resolver or exact mixin composition. Unresolved
        # references emit nothing: `self.attr` data access is not a call
        # site and must not become a diagnostic.
        hit = _resolve_method_cross_file(
            file_id, scope.class_name, node.attr,
            file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index,
        )
        reason, confidence = "python_bound_method_reference", 0.8
        if not hit:
            hit = _resolve_method_via_composition(
                file_id, scope.class_name, node.attr,
                file_cache=file_cache, bindings_cache=bindings_cache,
                module_index=module_index, subclass_index=subclass_index,
            )
            reason, confidence = "python_mixin_composition_reference", 0.7
        if not hit:
            return
        owning_file, owning_class = hit
        ref_caller, ref_enclosing = _site_caller(node)
        sink.append(ResolvedCall(
            language="python",
            caller_file=file_id,
            caller_symbol=ref_caller,
            caller_enclosing_symbol=ref_enclosing,
            status=CallStatus.RESOLVED_INTERNAL.value,
            confidence=confidence,
            reason=reason,
            callee_file=owning_file,
            callee_symbol=make_symbol_id(owning_file, qualifier_chain=[owning_class], name=node.attr),
            line=getattr(node, "lineno", None),
            call_expr=ast.dump(node, annotate_fields=False)[:160],
            receiver=node.value.id,
            callee_name=node.attr,
        ))

    # accuracy overhaul (Python): a call in the body of a nested def / class is made by that nested function
    # (`stream.generate`, as Go's `<closure#N>`), its outer function kept as caller_enclosing_symbol
    nested_scopes = _nested_scope_paths(func_node) if scope.kind != "module" else {}
    self_binders, nested_classes = _nested_self_binders(func_node) if scope.kind != "module" else ({}, {})

    def _class_like(expr: ast.AST) -> bool:
        """`expr` names a class (generic subscription `Cls[T]`): a class of this file, or a name / dotted name bound by
        an import (a library's generic class, `typing.Callable`) -- never a local container."""
        root = expr
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name):
            return False
        if isinstance(expr, ast.Name):
            return expr.id in own_symbols.classes or expr.id in bindings
        return root.id in bindings and expr.attr[:1].isupper()

    def _outer_self(node: ast.AST, name: str = "self") -> bool:
        """`name` at `node` is the enclosing method's own `self` / `cls` (not one of a nested class / function)."""
        return name not in self_binders.get(id(node), {})

    def _external_base(base: ast.AST) -> bool:
        """A nested class's base (`Task`, `celery.Task`) imported, and not rebound, from outside the repository."""
        root = base
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name):
            return False
        # `_external_import_root` takes an attribute chain; a bare imported name is the root of one
        return _external_import_root(
            base if isinstance(base, ast.Attribute) else ast.Attribute(value=base, attr="_", ctx=ast.Load()),
            bindings=bindings, module_index=module_index,
            shadowed=set(_site_shadowed(root, lexical_shadowed, shadowed, own_symbols=own_symbols, bindings=bindings))
            | set(own_symbols.module_assigned) | set(own_symbols.classes) | set(own_symbols.functions),
        )

    def _site_caller(node: ast.AST) -> Tuple[str, Optional[str]]:
        path = nested_scopes.get(id(node))
        return (f"{caller_symbol}.{'.'.join(path)}", caller_symbol) if path else (caller_symbol, None)

    def _emit_calls(local_constructed: Dict[str, Any], sink: List[ResolvedCall]) -> None:
        walker = _walk_without_nested_scopes if scope.kind == "module" else ast.walk
        call_funcs = {id(n.func) for n in walker(func_node) if isinstance(n, ast.Call)}
        # Fork patch 0101: names of this scope that only ever hold one builtin container/string type, and the calls made in
        # this scope itself (a nested function may rebind the name).
        annotated_params: Set[str] = set()
        builtin_locals = _py_builtin_locals(
            func_node, own_symbols=own_symbols, bindings=bindings, annotated_out=annotated_params,
        )
        own_scope_calls = (
            {id(n) for n in _walk_without_nested_scopes(func_node) if isinstance(n, ast.Call)} if builtin_locals else set()
        )
        own_walk_calls = (
            {id(n) for n in _walk_without_nested_scopes(func_node) if isinstance(n, ast.Call)} if std_ctx is not None else set()
        )
        nested_calls = _nested_def_calls(func_node) if scope.kind != "module" else {}
        # accuracy overhaul (DYNAMIC): calls of a function value chosen at run time
        dynamic_names = _dynamic_name_calls(func_node, skip_first=_has_self_parameter(func_node, scope))
        for node in walker(func_node):
            if (
                isinstance(node, ast.Attribute)
                and scope.class_name
                and isinstance(node.ctx, ast.Load)
                and isinstance(node.value, ast.Name)
                and node.value.id in ("self", "cls")
                and id(node) not in call_funcs
                and _outer_self(node, node.value.id)
            ):
                _emit_reference(node, sink)
                continue
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            line = getattr(node, "lineno", None)
            head = head_name(func)
            call_shadowed = _site_shadowed(head, lexical_shadowed, shadowed,
                                           own_symbols=own_symbols, bindings=bindings)

            status: str
            callee_file: Optional[str] = None
            callee_symbol: Optional[str] = None
            callee_name: Optional[str] = None
            receiver: Optional[str] = None
            confidence = 0.0
            reason = "python_unresolved"
            container_key: Optional[str] = None
            possible: Optional[List[str]] = None
            call_expr = ast.dump(func, annotate_fields=False)[:160]

            nested_path = nested_calls.get(id(node)) if isinstance(func, ast.Name) else None
            if nested_path is not None:
                # accuracy overhaul (Python): `def generate(): ..; generate()` -- the nested function of this one
                callee_name = func.id
                status, confidence, reason = CallStatus.RESOLVED_INTERNAL.value, 0.9, "python_nested_function_call"
                callee_file = file_id
                callee_symbol = f"{caller_symbol}.{'.'.join(nested_path)}"
            elif isinstance(func, ast.Name):
                callee_name = func.id
                if func.id in call_shadowed:
                    status, confidence, reason = (
                        CallStatus.AMBIGUOUS.value, 0.2, "python_name_shadowed_by_local_binding",
                    )
                elif func.id in _BUILTIN_NAMES:
                    status, confidence, reason = CallStatus.EXTERNAL.value, 0.95, "python_builtin"
                else:
                    hit = _top_level_target(func.id, own_symbols=own_symbols, own_file_id=file_id)
                    if hit:
                        status, confidence, reason = CallStatus.RESOLVED_INTERNAL.value, 0.95, "python_same_module_call"
                        callee_file, callee_symbol = hit
                    elif func.id in bindings:
                        b = bindings[func.id]
                        if b.kind == "from":
                            imported_name = b.original_name or func.id
                            status, callee_file, callee_symbol, confidence, reason = _resolve_module_qualified(
                                b.module, imported_name,
                                module_index=module_index, file_cache=file_cache,
                            )
                        else:
                            status, confidence, reason = CallStatus.EXTERNAL.value, 0.6, "python_import_alias_call_unsupported"
                    else:
                        status, confidence, reason = CallStatus.UNRESOLVED.value, 0.3, "python_unknown_name_call"

            elif isinstance(func, ast.Attribute):
                callee_name = func.attr
                if isinstance(func.value, ast.Name):
                    recv = func.value.id
                    receiver = recv
                    recv_binding = local_constructed.get(recv)
                    # Fork patch 0150: a decorated name's class is a DECLARED type too (the decorator's return
                    # annotation), so it resolves like an annotated parameter: subclass-override guarded.
                    # A module-level decorated name is seen from the file's functions unless a local binding
                    # of the same name is nearer (`call_shadowed`).
                    module_decorated = (
                        recv not in local_constructed and recv in own_symbols.decorated
                        and recv not in call_shadowed
                    )
                    if module_decorated:
                        recv_binding = own_symbols.decorated[recv]
                    annotated = (isinstance(recv_binding, tuple) and len(recv_binding) > 2
                                 and recv_binding[2] in ("annotated", "decorated"))
                    annotated_disp = _annotated_dispatch(
                        recv_binding[0], recv_binding[1], func.attr, file_cache=file_cache,
                        bindings_cache=bindings_cache, module_index=module_index, subclass_index=subclass_index,
                    ) if annotated and (recv in local_constructed or module_decorated) else None
                    nested_self = (self_binders.get(id(node), {}).get(recv)
                                   if recv in ("self", "cls") and recv not in local_constructed else None)
                    if nested_self == _SELF_REBOUND:
                        # accuracy overhaul (Python): a nested function's own `self` parameter is not the method's
                        status, confidence, reason = (
                            CallStatus.AMBIGUOUS.value, 0.2, "python_receiver_shadowed_by_local_binding",
                        )
                    elif nested_self is not None:
                        # accuracy overhaul (Python): `self` of a class nested in this function is that class
                        status, confidence, reason, callee_file, callee_symbol = _nested_class_self_call(
                            nested_self, nested_classes, func.attr, file_id=file_id, caller_symbol=caller_symbol,
                            base_is_external=_external_base,
                        )
                    elif annotated_disp is not None:
                        # CR02 (D-PY1): annotation-typed receiver, subclass-override guarded.
                        status, confidence, reason, callee_file, callee_symbol, possible = annotated_disp
                        if recv_binding[2] == "decorated":
                            reason = {
                                "python_annotated_receiver_call": "python_decorated_name_receiver_call",
                                "python_annotated_receiver_declared_method_dispatch":
                                    "python_decorated_name_declared_method_dispatch",
                            }.get(reason, reason)
                    elif recv in local_constructed and isinstance(recv_binding, tuple) and not annotated:
                        # PVIZ-057: `name = Class(...)` earlier in this
                        # function (same-file or cross-file import-bound),
                        # now called as `name.method(...)`. This is checked
                        # ahead of the generic shadowing guard below: `recv`
                        # is itself a locally-assigned name (that is exactly
                        # why it is a candidate here), but
                        # `_bind_constructor_locals` has already proven --
                        # branch-aware, reassignment-aware -- which
                        # structurally-resolvable class (if any) it holds at
                        # this point, which is strictly stronger evidence
                        # than the blanket "name is reassigned somewhere"
                        # guard. A `_DictShape` binding (someone calling a
                        # method directly on an un-extracted dict) is not a
                        # receiver candidate at all -- falls through to the
                        # generic unknown-receiver branch below.
                        ctor_file, ctor_class, ctor_kind = recv_binding[0], recv_binding[1], recv_binding[2]
                        recv_container_key = recv_binding[3] if len(recv_binding) > 3 else None
                        inst_hit = _resolve_method_cross_file(
                            ctor_file, ctor_class, func.attr,
                            file_cache=file_cache, bindings_cache=bindings_cache,
                            module_index=module_index,
                        )
                        if inst_hit:
                            owning_file, owning_class = inst_hit
                            callee_file = owning_file
                            callee_symbol = make_symbol_id(owning_file, qualifier_chain=[owning_class], name=func.attr)
                            if ctor_kind == "pytest_fixture":
                                # PVIZ-060: receiver is a parameter whose name
                                # structurally resolves to exactly one visible
                                # pytest fixture with a proven produced type.
                                status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.75
                                reason = "python_pytest_fixture_receiver_call"
                            elif ctor_kind == "annotated_result":
                                # accuracy overhaul (Python): the local holds a method result whose DECLARED
                                # return annotation names the class -- declared, not proven
                                status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.65
                                reason = "python_annotated_result_receiver_call"
                            elif ctor_kind == "factory":
                                # PVIZ-017: receiver was bound via a call to a
                                # structurally-proven producer function/
                                # classmethod factory, not a direct constructor.
                                status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.75
                                reason = "python_factory_receiver_call"
                            elif ctor_kind == "unpacked":
                                # receiver was unpacked from the tuple a helper returns
                                # (`journal, manager = make()`), each position a proven instance
                                status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.72
                                reason = "python_unpacked_return_receiver_call"
                            elif ctor_kind == "container":
                                # PVIZ-068 section 4/6: receiver was extracted
                                # via a literal-key subscript from a known
                                # dict shape.
                                status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.72
                                reason = "python_container_receiver_call"
                                container_key = recv_container_key
                            elif ctor_kind == "param_direct":
                                # PVIZ-068 section 5: receiver is a plain
                                # parameter whose value was proven at exactly
                                # one resolved internal call site.
                                status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.75
                                reason = "python_parameter_receiver_call"
                                container_key = recv_container_key
                            elif ctor_kind == "param_forwarded":
                                # PVIZ-068 section 7: receiver is a plain
                                # parameter forwarded unchanged through >=2
                                # resolved internal call hops before reaching
                                # real construction/container evidence.
                                status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.68
                                reason = "python_interprocedural_receiver_call"
                                container_key = recv_container_key
                            else:
                                status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.85
                                reason = (
                                    "python_same_file_instance_call" if owning_file == file_id
                                    else "python_cross_file_instance_call"
                                )
                        elif _inherited_from_external_base(
                            ctor_file, ctor_class, file_cache=file_cache, bindings_cache=bindings_cache,
                            module_index=module_index, attr=func.attr,
                        ):
                            status, confidence, reason = (
                                CallStatus.EXTERNAL.value, 0.7, "python_method_inherited_from_external_base",
                            )
                        else:
                            status, confidence, reason = (
                                CallStatus.UNRESOLVED.value, 0.3, "python_instance_call_method_not_found",
                            )
                    elif (
                        id(node) in own_scope_calls and recv in builtin_locals
                        and func.attr in _PY_BUILTIN_METHODS[builtin_locals[recv]]
                    ):
                        # Fork patch 0101: `items.append(x)` on a name bound only to builtin containers. Fork patch 0113: or a
                        # parameter annotated with one (`def f(s: str): s.split(".")`), a declared rather than proven type.
                        if recv in annotated_params:
                            status, confidence, reason = (
                                CallStatus.EXTERNAL.value, 0.75, "python_annotated_builtin_method_call",
                            )
                        else:
                            status, confidence, reason = (
                                CallStatus.EXTERNAL.value, 0.85, "python_builtin_container_method_call",
                            )
                    elif recv in call_shadowed and recv not in ("self", "cls"):
                        status, confidence, reason = (
                            CallStatus.AMBIGUOUS.value, 0.2, "python_receiver_shadowed_by_local_binding",
                        )
                    elif recv in ("self", "cls") and scope.class_name:
                        class_table = own_symbols.classes.get(scope.class_name)
                        if class_table and _resolve_method_in_class(
                            class_table, func.attr, all_classes=own_symbols.classes
                        ):
                            status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.9
                            reason = "python_self_method_call" if recv == "self" else "python_cls_method_call"
                            callee_file = file_id
                            callee_symbol = make_symbol_id(file_id, qualifier_chain=[scope.class_name], name=func.attr)
                        else:
                            # PVIZ-056: same-file lookup failed -- try cross-file
                            # bases (imported mixins/base classes) before giving
                            # up. Only a structurally-proven base chain can
                            # resolve this; an unresolved/dynamic base anywhere
                            # in the chain just leaves it AMBIGUOUS, never a
                            # guessed edge.
                            mixin_hit = (
                                _resolve_method_cross_file(
                                    file_id, scope.class_name, func.attr,
                                    file_cache=file_cache, bindings_cache=bindings_cache,
                                    module_index=module_index,
                                )
                                if scope.class_name
                                else None
                            )
                            composition_hit = (
                                None if mixin_hit else _resolve_method_via_composition(
                                    file_id, scope.class_name, func.attr,
                                    file_cache=file_cache, bindings_cache=bindings_cache,
                                    module_index=module_index, subclass_index=subclass_index,
                                )
                            )
                            if mixin_hit:
                                owning_file, owning_class = mixin_hit
                                status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.8
                                reason = "python_mixin_composed_call"
                                callee_file = owning_file
                                callee_symbol = make_symbol_id(owning_file, qualifier_chain=[owning_class], name=func.attr)
                            elif composition_hit:
                                # PVIZ-059: sibling mixin -- every composing
                                # descendant resolves to the same owner.
                                owning_file, owning_class = composition_hit
                                status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.75
                                reason = "python_mixin_composition_call"
                                callee_file = owning_file
                                callee_symbol = make_symbol_id(owning_file, qualifier_chain=[owning_class], name=func.attr)
                            else:
                                status, confidence, reason = (
                                    CallStatus.AMBIGUOUS.value, 0.4, "python_self_method_not_found_in_same_file_class",
                                )
                    elif recv in bindings:
                        b = bindings[recv]
                        module_token = b.module if b.kind == "module" else (b.original_name or recv)
                        if b.kind == "from":
                            # PVIZ-057: `obj.attr()` where `obj` is itself the
                            # imported name. Usually `obj` is an instance (not
                            # statically safe to resolve), BUT if the imported
                            # origin name is structurally a class declared in the
                            # target file and that class actually owns `attr`,
                            # this can only be a class-qualified call (e.g.
                            # `Store.create()` via `from a import Store`) --
                            # explicit ownership evidence, not a guess.
                            # PVIZ-160/PVIZ-091: the class may be re-exported
                            # through a package facade.
                            class_hit = _exported_class(
                                module_index.get(b.module), b.original_name or recv,
                                module_index=module_index, file_cache=file_cache,
                            )
                            target_file, origin_name = class_hit if class_hit else (None, b.original_name or recv)
                            target_symbols = file_cache.get(target_file) if target_file else None
                            class_table = (
                                target_symbols.classes.get(origin_name) if target_symbols else None
                            )
                            module_key = (
                                _module_object_key(
                                    func.value, bindings=bindings, shadowed=call_shadowed,
                                    file_cache=file_cache, module_index=module_index,
                                )
                                if class_table is None else None
                            )
                            if class_table is not None and _resolve_method_in_class(
                                class_table, func.attr, all_classes=target_symbols.classes
                            ):
                                status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.85
                                reason = "python_imported_class_qualified_call"
                                callee_file = target_file
                                callee_symbol = make_symbol_id(target_file, qualifier_chain=[origin_name], name=func.attr)
                            elif class_table is not None:
                                status, confidence, reason = (
                                    CallStatus.UNRESOLVED.value, 0.3, "python_imported_class_qualified_method_not_found",
                                )
                            elif module_key is not None:
                                # PVIZ-160: `from pkg import b` where `pkg.b` is
                                # an internal module -> `b.f()` is a module-
                                # qualified call, not a call on an unknown
                                # imported name.
                                status, callee_file, callee_symbol, confidence, reason = _resolve_module_qualified(
                                    module_key, func.attr,
                                    module_index=module_index, file_cache=file_cache,
                                )
                                if reason == "python_module_qualified_call":
                                    reason = "python_imported_module_object_call"
                            else:
                                status, confidence, reason = (
                                    CallStatus.AMBIGUOUS.value, 0.3, "python_imported_name_attribute_call_ambiguous",
                                )
                        else:
                            status, callee_file, callee_symbol, confidence, reason = _resolve_module_qualified(
                                b.module, func.attr,
                                module_index=module_index, file_cache=file_cache,
                            )
                    elif recv in own_symbols.classes:
                        # ClassName.method() — static/classmethod-style call on a
                        # locally-defined class.
                        class_table = own_symbols.classes[recv]
                        if _resolve_method_in_class(class_table, func.attr, all_classes=own_symbols.classes):
                            status, confidence, reason = CallStatus.RESOLVED_INTERNAL.value, 0.85, "python_class_qualified_call"
                            callee_file = file_id
                            callee_symbol = make_symbol_id(file_id, qualifier_chain=[recv], name=func.attr)
                        else:
                            status, confidence, reason = CallStatus.UNRESOLVED.value, 0.3, "python_class_qualified_method_not_found"
                    else:
                        # Unknown receiver: local variable / parameter / unresolved
                        # instance. Arbitrary dynamic dispatch is not statically
                        # resolvable — stays ambiguous by design.
                        status, confidence, reason = (
                            CallStatus.AMBIGUOUS.value, 0.2, "python_attribute_call_unknown_receiver_type",
                        )
                elif (
                    isinstance(func.value, ast.Subscript)
                    and isinstance(func.value.value, ast.Name)
                ):
                    # PVIZ-068 section 4: inline `payload["key"].method(...)`
                    # -- resolve the subscript directly against the same
                    # `local_constructed` dict-shape binding used for the
                    # `x = payload["key"]; x.method()` two-statement form,
                    # without introducing a second binder pass. A dynamic
                    # key or a non-dict-shaped base falls through to the
                    # generic complex-receiver branch below, never a guess.
                    base = func.value.value.id
                    key_node = func.value.slice
                    if isinstance(key_node, ast.Index):  # pragma: no cover - py<3.9 compat
                        key_node = key_node.value
                    base_shape = local_constructed.get(base)
                    if (
                        isinstance(base_shape, _DictShape)
                        and isinstance(key_node, ast.Constant)
                        and isinstance(key_node.value, str)
                        and key_node.value in base_shape.items
                    ):
                        ctor_file, ctor_class = base_shape.items[key_node.value][0], base_shape.items[key_node.value][1]
                        inst_hit = _resolve_method_cross_file(
                            ctor_file, ctor_class, func.attr,
                            file_cache=file_cache, bindings_cache=bindings_cache,
                            module_index=module_index,
                        )
                        if inst_hit:
                            owning_file, owning_class = inst_hit
                            status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.72
                            reason = "python_container_receiver_call"
                            callee_file = owning_file
                            callee_symbol = make_symbol_id(owning_file, qualifier_chain=[owning_class], name=func.attr)
                            container_key = key_node.value
                        elif _inherited_from_external_base(
                            ctor_file, ctor_class, file_cache=file_cache, bindings_cache=bindings_cache,
                            module_index=module_index, attr=func.attr,
                        ):
                            status, confidence, reason = (
                                CallStatus.EXTERNAL.value, 0.7, "python_method_inherited_from_external_base",
                            )
                        else:
                            status, confidence, reason = (
                                CallStatus.UNRESOLVED.value, 0.3, "python_instance_call_method_not_found",
                            )
                    else:
                        status, confidence, reason = (
                            CallStatus.AMBIGUOUS.value, 0.2, "python_attribute_call_unknown_receiver_type",
                        )
                elif (
                    isinstance(func.value, ast.Call) and isinstance(func.value.func, ast.Name)
                    and func.value.func.id == "super" and "super" not in call_shadowed
                    and "super" not in bindings and scope.class_name
                    and _outer_self(node) and _outer_self(node, "cls") and id(node) not in nested_scopes
                    and (not func.value.args or (
                        len(func.value.args) == 2 and isinstance(func.value.args[0], ast.Name)
                        and func.value.args[0].id == scope.class_name
                        and isinstance(func.value.args[1], ast.Name) and func.value.args[1].id in ("self", "cls")
                    ))
                    and _super_target(
                        file_id, scope.class_name, func.attr, file_cache=file_cache,
                        bindings_cache=bindings_cache, module_index=module_index, subclass_index=subclass_index,
                    ) is not None
                ):
                    # CR02 (D-PY1): `super().m()` along the single internal base's chain.
                    owning_file, owning_class = _super_target(
                        file_id, scope.class_name, func.attr, file_cache=file_cache,
                        bindings_cache=bindings_cache, module_index=module_index, subclass_index=subclass_index,
                    )
                    receiver = "super()"
                    status, confidence, reason = CallStatus.RESOLVED_INTERNAL.value, 0.8, "python_super_method_call"
                    callee_file = owning_file
                    callee_symbol = make_symbol_id(owning_file, qualifier_chain=[owning_class], name=func.attr)
                elif (
                    _py_literal_kind(func.value) is not None
                    and func.attr in _PY_BUILTIN_METHODS[_py_literal_kind(func.value)]
                ):
                    # Fork patch 0101: `", ".join(parts)` / `"{}".format(x)` / `[...].count(y)` -- a method of a builtin type.
                    status, confidence, reason = CallStatus.EXTERNAL.value, 0.9, "python_builtin_literal_method_call"
                elif isinstance(func.value, ast.Call):
                    # PVIZ-164: `Class(...).method(...)` -- a method call on an
                    # inline constructor expression. Resolved only when the
                    # callee of the inner call is exactly an internal class
                    # (`_resolve_constructor_target`: own class or import-bound
                    # class, never a locally rebound name) whose name has a
                    # single module-scope binding and which does not define
                    # its own `__new__` (the instance type is then the class
                    # itself); the method goes through the same exact
                    # class-chain resolver as `x = Class(); x.method()`. Any
                    # other inner call (factory function, `super()`,
                    # `type(x)()`, unknown/external class) is not a typed
                    # receiver and stays a complex receiver -- no
                    # return-type inference.
                    ctor_func = func.value.func
                    inline_ctor = _resolve_constructor_target(
                        ctor_func,
                        own_symbols=own_symbols, bindings=bindings, module_index=module_index,
                        file_cache=file_cache, own_file_id=file_id,
                        shadowed=_site_shadowed(head_name(ctor_func), lexical_shadowed, shadowed,
                                                own_symbols=own_symbols, bindings=bindings),
                    )
                    if inline_ctor is not None and isinstance(ctor_func, ast.Name) and (
                        own_symbols.module_name_counts.get(ctor_func.id, 1) != 1
                    ):
                        inline_ctor = None
                    if inline_ctor is not None:
                        ctor_symbols = file_cache.get(inline_ctor[0])
                        ctor_table = ctor_symbols.classes.get(inline_ctor[1]) if ctor_symbols else None
                        if ctor_table is None or "__new__" in ctor_table.methods:
                            inline_ctor = None
                    inst_hit = (
                        _resolve_method_cross_file(
                            inline_ctor[0], inline_ctor[1], func.attr,
                            file_cache=file_cache, bindings_cache=bindings_cache,
                            module_index=module_index,
                        )
                        if inline_ctor is not None else None
                    )
                    if inline_ctor is not None:
                        receiver = (_dotted_name(ctor_func) or inline_ctor[1]) + "()"
                    if inst_hit:
                        owning_file, owning_class = inst_hit
                        status, confidence = CallStatus.RESOLVED_INTERNAL.value, 0.85
                        reason = "python_inline_constructor_call"
                        callee_file = owning_file
                        callee_symbol = make_symbol_id(owning_file, qualifier_chain=[owning_class], name=func.attr)
                    elif inline_ctor is not None and _inherited_from_external_base(
                        inline_ctor[0], inline_ctor[1], file_cache=file_cache, bindings_cache=bindings_cache,
                        module_index=module_index, attr=func.attr,
                    ):
                        status, confidence, reason = (
                            CallStatus.EXTERNAL.value, 0.7, "python_method_inherited_from_external_base",
                        )
                    elif inline_ctor is not None:
                        status, confidence, reason = (
                            CallStatus.UNRESOLVED.value, 0.3, "python_instance_call_method_not_found",
                        )
                    else:
                        status, confidence, reason = (
                            CallStatus.UNRESOLVED.value, 0.2, "python_attribute_call_complex_receiver",
                        )
                else:
                    # PVIZ-160: `pkg.mod.f()` under a plain `import pkg.mod`.
                    module_key = _module_object_key(
                        func.value, bindings=bindings, shadowed=call_shadowed,
                        file_cache=file_cache, module_index=module_index,
                    )
                    field_disp = None
                    # accuracy overhaul (Python): `self.x.m()` under a nested class / function's own `self` is
                    # not the method's class
                    chain_class = scope.class_name if _outer_self(node, head or "self") else None
                    if module_key is None:
                        field_disp = _self_field_dispatch(  # fork patch 0130
                            func, file_id=file_id, class_name=chain_class, self_names=("self",),
                            file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index,
                            subclass_index=subclass_index,
                        )
                    if module_key is not None:
                        status, callee_file, callee_symbol, confidence, reason = _resolve_module_qualified(
                            module_key, func.attr,
                            module_index=module_index, file_cache=file_cache,
                        )
                    elif field_disp is not None:
                        status, confidence, reason, callee_file, callee_symbol, possible = field_disp
                        receiver = _dotted_name(func.value) or receiver
                    elif (chain_disp := _member_chain_dispatch(
                        func, file_id=file_id, class_name=chain_class, local_constructed=local_constructed,
                        file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index,
                        subclass_index=subclass_index,
                    )) is not None:
                        status, confidence, reason, callee_file, callee_symbol, possible = chain_disp
                        receiver = _dotted_name(func.value) or receiver
                    elif _external_import_root(
                        func.value, bindings=bindings, shadowed=call_shadowed, module_index=module_index,
                    ):
                        # Fork patch 0130: `pytest.mark.parametrize(..)`, `os.path.join(..)`,
                        # `os.environ.get(..)`: an attribute chain that starts at a name imported from a
                        # module outside the repository reaches that module's objects, never repository code.
                        status, confidence, reason = (
                            CallStatus.EXTERNAL.value, 0.8, "python_external_module_attribute_chain",
                        )
                    else:
                        status, confidence, reason = (
                            CallStatus.UNRESOLVED.value, 0.2, "python_attribute_call_complex_receiver",
                        )
            else:
                status, confidence, reason = CallStatus.UNRESOLVED.value, 0.1, "python_non_name_non_attribute_callee"

            if (
                std_ctx is not None and isinstance(func, ast.Attribute) and reason in _PY_STD_UPGRADABLE
                and id(node) in own_walk_calls
            ):
                from analyzer.python_std_flow import call_receiver_ctx as _py_call_ctx

                if std_flow.method_call(func, _py_call_ctx(std_ctx, node), node) is not None:
                    status, confidence, reason = CallStatus.EXTERNAL.value, 0.8, "python_std_method_call"
                    callee_file = callee_symbol = None
                    possible = None
                    if receiver is None:
                        try:
                            receiver = ast.unparse(func.value)[:80]
                        except Exception:
                            receiver = None

            dynamic_kind: Optional[str] = None
            if status in (CallStatus.UNRESOLVED.value, CallStatus.AMBIGUOUS.value):
                # accuracy overhaul (owner decision 2026-12-10): a call whose function value is decided at run time is
                # DYNAMIC -- only where the value's source is shown (a parameter, a container, a call's result, a
                # stored callable, a computed name), never because a receiver is merely unknown
                if isinstance(func, ast.Name):
                    dynamic_kind = dynamic_names.get(id(node))
                elif isinstance(func, ast.Attribute):
                    owner = None
                    if isinstance(func.value, ast.Name):
                        rv = func.value.id
                        if rv == "self" and scope.class_name and _outer_self(node) and id(node) not in nested_scopes:
                            owner = (file_id, scope.class_name)
                        elif isinstance(local_constructed.get(rv), tuple) and len(local_constructed[rv]) >= 2:
                            owner = (local_constructed[rv][0], local_constructed[rv][1])
                    if owner is not None and _callable_field(
                        owner[0], owner[1], func.attr, file_cache=file_cache, bindings_cache=bindings_cache,
                        module_index=module_index,
                    ):
                        dynamic_kind = "field"
                else:
                    dynamic_kind = _dynamic_callee_kind(func, _factory_names(file_cache), _class_like)
                if (dynamic_kind == "parameter" and isinstance(func, ast.Name) and _is_pytest_collected_file(file_id)
                        and (func.id in _fixture_names(file_cache) or (
                            scope.class_name and func.id in getattr(
                                own_symbols.classes.get(scope.class_name), "methods", {})))):
                    # a fixture pytest injects by this name (a module fixture, or a fixture method of the test
                    # class): named by the source
                    dynamic_kind = None
                if dynamic_kind is not None:
                    status, confidence = CallStatus.DYNAMIC.value, 0.8
                    reason = f"python_dynamic_{dynamic_kind}_call"
            site_caller, site_enclosing = _site_caller(node)
            sink.append(
                ResolvedCall(
                    language="python",
                    caller_file=file_id,
                    caller_symbol=site_caller,
                    caller_enclosing_symbol=site_enclosing,
                    status=status,
                    confidence=confidence,
                    reason=reason,
                    callee_file=callee_file,
                    callee_symbol=callee_symbol,
                    line=line,
                    call_expr=call_expr,
                    receiver=receiver,
                    callee_name=callee_name,
                    container_key=container_key,
                    possible_callee_symbols=possible,
                    dynamic_kind=dynamic_kind,
                )
            )

    if not multi_valued_seed:
        _emit_for_env(base_initial_env, out)
        return

    # PVIZ-068 section 8/21/22: bounded per-value replay for every parameter
    # with more than one distinct structurally-proven seed -- replay varies
    # ONE multi-valued parameter at a time (holding every other
    # multi-valued parameter at its first candidate), so the fan-out stays
    # linear in "number of distinct seeds across all ambiguous parameters",
    # never exponential in "number of ambiguous parameters". Unrelated call
    # sites inside the same function body re-emit identical edges on every
    # replay; the dedupe below collapses those back down to one.
    seen_edges: set = set()
    for pname, candidates in multi_valued_seed.items():
        for candidate in candidates[:_MAX_VALUE_FLOW_SEED_VALUES]:
            variant_env: Dict[str, Any] = dict(base_initial_env)
            for other_pname, other_candidates in multi_valued_seed.items():
                if other_pname != pname:
                    variant_env[other_pname] = other_candidates[0]
            variant_env[pname] = candidate
            replay_out: List[ResolvedCall] = []
            _emit_for_env(variant_env, replay_out)
            for call in replay_out:
                edge_key = (call.line, call.caller_symbol, call.callee_symbol, call.reason, call.container_key)
                if edge_key not in seen_edges:
                    seen_edges.add(edge_key)
                    out.append(call)


def _visit_class(
    class_node: ast.ClassDef,
    *,
    file_id: str,
    own_symbols: _FileSymbols,
    bindings: Dict[str, _ImportBinding],
    module_index: Mapping[str, str],
    file_cache: Mapping[str, _FileSymbols],
    bindings_cache: Mapping[str, Dict[str, _ImportBinding]],
    out: List[ResolvedCall],
    producer_index: Optional[_ProducerIndex] = None,
    fixture_seed_targets: Optional[Dict[Tuple[str, Optional[str], str], Dict[str, Tuple[str, str, str]]]] = None,
    dict_return_index: Optional[_DictReturnIndex] = None,
    value_flow_seeds: Optional[Dict[Tuple[str, Optional[str], str], Dict[str, List[Any]]]] = None,
    subclass_index: Optional[_SubclassIndex] = None,
    lexical_shadowed: frozenset = frozenset(),
) -> None:
    for item in class_node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = _EnclosingScope("method", item.name, class_node.name)
            fixture_seed = (fixture_seed_targets or {}).get((file_id, class_node.name, item.name))
            value_flow_seed = (value_flow_seeds or {}).get((file_id, class_node.name, item.name))
            _visit_function_body(
                item,
                scope=scope,
                file_id=file_id,
                own_symbols=own_symbols,
                bindings=bindings,
                module_index=module_index,
                file_cache=file_cache,
                bindings_cache=bindings_cache,
                out=out,
                producer_index=producer_index,
                fixture_seed=fixture_seed,
                dict_return_index=dict_return_index,
                value_flow_seed=value_flow_seed,
                subclass_index=subclass_index,
                lexical_shadowed=lexical_shadowed,
            )

    # Recorded gap: calls made in the class body itself (`timeout = default_timeout()`,
    # `registry = Registry()`), which run when the class statement does. They were not call sites at all.
    # The caller is the class. Names the class body binds (attributes, methods, nested classes) are
    # class-scope names and never resolve to a module-level function of the same name.
    body_stmts = [
        n for n in class_node.body
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    if any(isinstance(n, ast.Call) for stmt in body_stmts for n in ast.walk(stmt)):
        class_names: Set[str] = set()
        for stmt in class_node.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                class_names.add(stmt.name)
            elif isinstance(stmt, ast.Assign):
                for t in stmt.targets:
                    class_names.update(_target_names(t))
            elif isinstance(stmt, (ast.AnnAssign, ast.AugAssign)):
                class_names.update(_target_names(stmt.target))
            elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
                class_names.update((a.asname or a.name.split(".", 1)[0]) for a in stmt.names)
            else:
                class_names.update(
                    n.id for n in ast.walk(stmt) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
                )
        _visit_function_body(
            ast.Module(body=body_stmts, type_ignores=[]),
            scope=_EnclosingScope("module", class_node.name, None),
            file_id=file_id,
            own_symbols=own_symbols,
            bindings=bindings,
            module_index=module_index,
            file_cache=file_cache,
            bindings_cache=bindings_cache,
            out=out,
            producer_index=producer_index,
            dict_return_index=dict_return_index,
            subclass_index=subclass_index,
            lexical_shadowed=lexical_shadowed,
            extra_shadowed=frozenset(class_names),
        )


def _collect_calls_for_file(
    *,
    file_id: str,
    source: str,
    module_index: Mapping[str, str],
    file_cache: Mapping[str, _FileSymbols],
    bindings_cache: Mapping[str, Dict[str, _ImportBinding]],
    producer_index: Optional[_ProducerIndex] = None,
    fixture_seed_targets: Optional[Dict[Tuple[str, Optional[str], str], Dict[str, Tuple[str, str, str]]]] = None,
    dict_return_index: Optional[_DictReturnIndex] = None,
    value_flow_seeds: Optional[Dict[Tuple[str, Optional[str], str], Dict[str, List[Any]]]] = None,
    subclass_index: Optional[_SubclassIndex] = None,
) -> List[ResolvedCall]:
    out: List[ResolvedCall] = []
    try:
        tree = python_ast_cache.parse(source)
    except SyntaxError as _exc:
        swallowed("analyzer_store/call_graph_python:_collect_calls_for_file", _exc)
        return out

    own_symbols = file_cache.get(file_id) or _collect_file_symbols(tree)
    bindings = bindings_cache.get(file_id)
    if bindings is None:
        module_dotted = moduleish_for_path(file_id)
        bindings = _collect_import_bindings(tree, module_dotted=module_dotted, file_id=file_id)
    facts = scope_facts(tree, source)
    own_symbols.shadow_positions = facts.shadowed
    own_symbols.shadow_def_only = facts.def_only
    own_symbols.module_assigned = facts.module_assigned
    lexical_shadowed = facts.shadowed

    # Fork patch 0150: the module's decorated names (`@click.group()` / `def cli(): ..`), for the calls on
    # them made anywhere in this file (`@cli.command()` above another function, `cli.add_command(..)`).
    try:
        module_env = _bind_constructor_locals(
            tree, own_symbols=own_symbols, bindings=bindings, module_index=module_index, file_cache=file_cache,
            own_file_id=file_id, shadowed=set(own_symbols.module_assigned), lexical_shadowed=lexical_shadowed,
            bindings_cache=bindings_cache,
        )
    except RecursionError:
        module_env = {}
    own_symbols.decorated = {
        name: value for name, value in module_env.items()
        if isinstance(value, tuple) and len(value) > 2 and value[2] == "decorated"
        and own_symbols.module_name_counts.get(name, 0) == 1
    }

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = _EnclosingScope("function", node.name, None)
            fixture_seed = (fixture_seed_targets or {}).get((file_id, None, node.name))
            value_flow_seed = (value_flow_seeds or {}).get((file_id, None, node.name))
            _visit_function_body(
                node,
                scope=scope,
                file_id=file_id,
                own_symbols=own_symbols,
                bindings=bindings,
                module_index=module_index,
                file_cache=file_cache,
                bindings_cache=bindings_cache,
                out=out,
                producer_index=producer_index,
                fixture_seed=fixture_seed,
                dict_return_index=dict_return_index,
                value_flow_seed=value_flow_seed,
                subclass_index=subclass_index,
                lexical_shadowed=lexical_shadowed,
            )
        elif isinstance(node, ast.ClassDef):
            _visit_class(
                node,
                file_id=file_id,
                own_symbols=own_symbols,
                bindings=bindings,
                module_index=module_index,
                file_cache=file_cache,
                bindings_cache=bindings_cache,
                out=out,
                producer_index=producer_index,
                fixture_seed_targets=fixture_seed_targets,
                dict_return_index=dict_return_index,
                value_flow_seeds=value_flow_seeds,
                subclass_index=subclass_index,
                lexical_shadowed=lexical_shadowed,
            )

    # PVIZ-160: module-scope call sites (`run()` at import time, `if
    # __name__ == "__main__": main()`), attributed to the Ruby-style
    # "<file>" caller. Function/class/lambda bodies are not re-walked.
    module_stmts = [
        n for n in tree.body
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    if module_stmts:
        _visit_function_body(
            ast.Module(body=module_stmts, type_ignores=[]),
            scope=_EnclosingScope("module", "<file>", None),
            file_id=file_id,
            own_symbols=own_symbols,
            bindings=bindings,
            module_index=module_index,
            file_cache=file_cache,
            bindings_cache=bindings_cache,
            out=out,
            producer_index=producer_index,
            dict_return_index=dict_return_index,
            subclass_index=subclass_index,
            lexical_shadowed=lexical_shadowed,
        )

    return out


class _LazyFileSymbols(Mapping):
    """`file_cache` view for `PythonBaseResolver`: a file is parsed (symbols,
    import bindings, re-exports -- exactly as in `build_python_call_graph`
    pass 1) the first time a resolution step looks it up."""

    def __init__(self, owner: "PythonBaseResolver") -> None:
        self._owner = owner

    def __getitem__(self, file_id: str) -> _FileSymbols:
        symbols = self._owner._load(file_id)
        if symbols is None:
            raise KeyError(file_id)
        return symbols

    def __iter__(self):
        return iter(self._owner._symbols)

    def __len__(self) -> int:
        return len(self._owner._symbols)


class PythonBaseResolver:
    """PVIZ-194: `_resolve_base_class` for consumers outside the call graph
    (edge_pass inherit edges), with the same import resolver, module index,
    binding tables and re-export rule as `build_python_call_graph`. Files are
    parsed on demand, so only subclass modules with a dotted base and the
    modules their resolution touches are read."""

    def __init__(self, *, scan_root: Path, nodes: Mapping[str, Any]) -> None:
        self._root = Path(scan_root)
        self._module_index = _build_module_index(nodes)
        file_ids = sorted({
            fid for nid, node in nodes.items()
            for fid in (_node_file_id(node, nid),) if fid.endswith(".py")
        })
        try:
            self._resolver: Optional[PythonImportResolver] = PythonImportResolver.for_scan_root(
                file_ids, self._root,
            )
        except Exception:
            self._resolver = None
        self._known = frozenset(file_ids)
        self._symbols: Dict[str, Optional[_FileSymbols]] = {}
        self._bindings: Dict[str, Dict[str, _ImportBinding]] = {}
        # PVIZ-213: every binding of each name (any scope), module-scope star
        # import targets, and the parsed tree, for class-usage resolution.
        self._all_bindings: Dict[str, Dict[str, List[_ImportBinding]]] = {}
        self._stars: Dict[str, Tuple[str, ...]] = {}
        self._trees: Dict[str, ast.Module] = {}
        self._sources: Dict[str, str] = {}
        self._file_cache = _LazyFileSymbols(self)

    def _load(self, file_id: str) -> Optional[_FileSymbols]:
        if file_id in self._symbols:
            return self._symbols[file_id]
        symbols: Optional[_FileSymbols] = None
        if file_id in self._known:
            try:
                source = (self._root / file_id).read_text(encoding="utf-8", errors="replace")
                tree = python_ast_cache.parse(source)
            except (OSError, SyntaxError, ValueError) as _exc:
                swallowed("analyzer_store/call_graph_python:_load", _exc)
                tree = None
            if tree is not None:
                self._sources[file_id] = source
                symbols = _collect_file_symbols(tree)
                facts = scope_facts(tree, source)
                symbols.shadow_positions = facts.shadowed
                symbols.shadow_def_only = facts.def_only
                symbols.module_assigned = facts.module_assigned
                module_dotted = moduleish_for_path(file_id)
                import_nodes = _import_nodes(tree)
                self._bindings[file_id] = _collect_import_bindings(
                    tree, module_dotted=module_dotted, file_id=file_id,
                    resolver=self._resolver, module_index=self._module_index, import_nodes=import_nodes,
                )
                symbols.reexports = _collect_module_reexports(
                    tree, module_dotted=module_dotted, file_id=file_id, symbols=symbols,
                    resolver=self._resolver, module_index=self._module_index,
                )
                # Fork patch 0032 (EL02 Gate F, PY-P2b): the tree is not kept (it was held for every Python file until
                # the edge pass ended); class_usage_targets / import_binding_facts / module_attribute_uses each
                # need only their own file's tree and obtain it again through the AST cache (_tree). The symbol
                # tables keep names only (as PY-P2a).
                symbols.functions = dict.fromkeys(symbols.functions)
                for _ct in symbols.classes.values():
                    _ct.methods = dict.fromkeys(_ct.methods)
                self._all_bindings[file_id], self._stars[file_id] = _collect_binding_multimap(
                    tree, module_dotted=module_dotted, file_id=file_id,
                    resolver=self._resolver, module_index=self._module_index, import_nodes=import_nodes,
                )
        self._symbols[file_id] = symbols
        return symbols

    def _tree(self, file_id: str) -> Optional[ast.Module]:
        """fork patch 0032 (EL02 PY-P2b): the file's tree, parsed again from the source _load kept (the AST cache
        returns its own tree for the files it holds). None when _load could not parse the file."""
        source = self._sources.get(file_id)
        if source is None:
            return None
        try:
            return python_ast_cache.parse(source)
        except (SyntaxError, ValueError) as _exc:
            swallowed("analyzer_store/call_graph_python:_tree", _exc)
            return None

    def class_usage_targets(self, file_id: str) -> Optional[List[Tuple[str, str, str, List[str]]]]:
        """PVIZ-213: (spelling, declaring file, class name, re-exporting files
        followed) for every class usage of `file_id`
        (`ast_common.collect_class_usage_spellings`) that the exact binding
        rule resolves, or None when `file_id` cannot be parsed.

          - bare `Name`: a class `file_id` defines itself (any scope) is a
            self-reference and yields nothing. Otherwise every import
            binding of `Name` anywhere in the file must be a `from` binding
            resolving (re-exports followed) to the SAME class; with no
            binding at all, exactly one module-scope `from M import *`
            target must export the class. A bare name is never matched
            against classes of merely imported modules.
          - dotted `mod.Name`: the head must be an exact module object
            (`_module_object_key`; a head bound twice, or rebound at module
            scope, is not) and `Name` a class of that module. The bare leaf
            is never looked up.
          - a module-scope alias `Alias = Name` / `Alias = mod.Name` that is
            the alias's only module-scope binding (and never an import) is
            resolved as its value.
          - PVIZ-216: an occurrence whose head name (`Name`, or `mod` of
            `mod.Name`) is bound in its enclosing function/lambda/class/
            comprehension scope by a parameter, assignment or other non-import
            binding (`python_lexical_scopes`) denotes that local, so it is
            skipped before any of the rules above.
        """
        symbols = self._load(file_id)
        tree = self._tree(file_id)
        if symbols is None or tree is None:
            return None
        from analyzer.ast_common import collect_class_usage_occurrences

        local_shadows = shadowed_positions(tree, self._sources.get(file_id))
        spellings = {s for s, head in collect_class_usage_occurrences(tree) if not is_shadowed_at(local_shadows, head)}
        all_bindings = self._all_bindings.get(file_id, {})
        local_classes = {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
        # `Alias = Name` / `Alias = mod.Name` at module scope, when that
        # assignment is the alias's only module-scope binding and the alias
        # is never imported: the alias denotes exactly what its value does.
        aliases: Dict[str, str] = {}
        for stmt in _module_scope_statements(tree):
            if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)
                    and symbols.module_name_counts.get(stmt.targets[0].id, 0) == 1):
                value = _dotted_name(stmt.value)
                if value is not None and stmt.targets[0].id not in all_bindings:
                    aliases[stmt.targets[0].id] = value
        out: List[Tuple[str, str, str, List[str]]] = []
        for written in sorted(spellings):
            spelling = written
            for _ in range(4):
                if spelling not in aliases or spelling in local_classes:
                    break
                spelling = aliases[spelling]
            head, dot, attr = spelling.rpartition(".")
            if not dot:
                if spelling in local_classes or spelling in aliases:
                    continue
                bindings = all_bindings.get(spelling)
                if bindings:
                    found = {self._exported(b.module, b.original_name or spelling) if b.kind == "from" else None
                             for b in bindings}
                else:
                    found = {self._exported(m, spelling) for m in self._stars.get(file_id, ())} - {None}
            else:
                parts = head.split(".")
                if (len({(b.kind, b.module) for b in all_bindings.get(parts[0]) or []}) != 1
                        or symbols.module_name_counts.get(parts[0], 0) > 1):
                    continue
                expr: ast.AST = ast.Name(id=parts[0], ctx=ast.Load())
                for part in parts[1:]:
                    expr = ast.Attribute(value=expr, attr=part, ctx=ast.Load())
                module_key = _module_object_key(expr, bindings=self._bindings.get(file_id, {}), shadowed=set(),
                                                file_cache=self._file_cache, module_index=self._module_index)
                found = {self._exported(module_key, attr) if module_key is not None else None}
            if len(found) == 1:
                hit = next(iter(found))
                if hit is not None:
                    out.append((written, hit[0], hit[1], list(hit[2])))
        return out

    def _exported(self, module_key: str, name: str) -> Optional[Tuple[str, str, Tuple[str, ...]]]:
        trail: List[str] = []
        hit = _exported_class(self._module_index.get(module_key), name, module_index=self._module_index,
                              file_cache=self._file_cache, trail=trail)
        return None if hit is None else (hit[0], hit[1], tuple(trail))

    def import_binding_facts(self, file_id: str) -> Optional[List[Dict[str, Any]]]:
        """PVIZ-228 (PASS-89): one record per import alias binding of
        `file_id` (`python_lexical_scopes.ImportBindingFact`) with its
        canonical status and the internal files it resolves to, or None when
        the file cannot be parsed.

        `status` (first match wins): `future`; `used` (a load/use resolves to
        the scope the import binds in); `reexport_all` (literal module
        `__all__`), `reexport_alias` (`import x as x`), `reexport_package`
        (module-scope import of a package `__init__.py`),
        `reexport_dynamic_all` (non-literal `__all__`); `dynamic_scope`
        (globals()/locals()/vars()/eval/exec or `sys.modules[__name__]` in
        the file); `string_reference` (the name occurs in a type-like string
        constant, e.g. a forward reference); `side_effect_submodule`
        (`import a.b` without `as`); `side_effect_module` (the binding is an
        internal module object -- `import m`, `from pkg import mod` --
        imported, possibly, for its execution side effects); `noqa_declared`
        (a `# noqa` / `# noqa: F401` comment on the alias's line); else
        `unused` -- the only status that is an unused_import candidate
        (edge_pass turns an `unused` module-scope binding another file
        consumes from this module's namespace into `reexport_consumed`, see
        `module_attribute_uses`).
        `targets`: internal file ids of the imported module, then of the
        imported submodule(s), in that order."""
        symbols = self._load(file_id)
        tree = self._tree(file_id)
        if symbols is None or tree is None:
            return None
        facts = scope_facts(tree, self._sources.get(file_id))
        package = _package_for_file(moduleish_for_path(file_id), file_id)
        by_pos: Dict[Tuple[int, int], List[Tuple[str, _ImportBinding]]] = {}
        for node in _import_nodes(tree):
            by_pos[(node.lineno, node.col_offset)] = _bindings_from_import_node(
                node, package=package, file_id=file_id, resolver=self._resolver,
                module_index=self._module_index, previous={},
            )
        is_package_init = file_id == "__init__.py" or file_id.endswith("/__init__.py")
        source_lines = (self._sources.get(file_id) or "").splitlines()
        alias_lines: Dict[Tuple[int, int, str], int] = {}
        for node in _import_nodes(tree):
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                alias_lines[(node.lineno, node.col_offset, local)] = getattr(alias, "lineno", None) or node.lineno
        out: List[Dict[str, Any]] = []
        for fact in facts.import_bindings:
            targets: List[str] = []
            module_object = False
            for local, binding in by_pos.get((fact.line, fact.col), ()):
                if local != fact.local:
                    continue
                keys = [binding.module, binding.submodule, *binding.submodules.values()]
                for key in keys:
                    target = self._module_index.get(key) if key else None
                    if target and target not in targets:
                        targets.append(target)
                module_object = bool(
                    (binding.kind == "module" and self._module_index.get(binding.module))
                    or (binding.kind == "from" and binding.submodule and self._module_index.get(binding.submodule))
                )
                break
            alias_line = alias_lines.get((fact.line, fact.col, fact.local), fact.line)
            line_text = source_lines[alias_line - 1] if 0 < alias_line <= len(source_lines) else ""
            noqa = _NOQA_UNUSED_IMPORT.search(line_text) is not None
            module_scope = fact.scope == "module"
            if fact.future:
                status = "future"
            elif fact.loads:
                status = "used"
            elif fact.in_all:
                status = "reexport_all"
            elif fact.self_alias:
                status = "reexport_alias"
            elif module_scope and is_package_init:
                status = "reexport_package"
            elif module_scope and facts.dynamic_all:
                status = "reexport_dynamic_all"
            elif facts.dynamic_scope:
                status = "dynamic_scope"
            elif fact.string_mentions:
                status = "string_reference"
            elif fact.dotted_plain:
                status = "side_effect_submodule"
            elif module_object:
                status = "side_effect_module"
            elif noqa:
                status = "noqa_declared"
            else:
                status = "unused"
            record: Dict[str, Any] = {
                "local": fact.local, "imported": fact.imported, "line": fact.line,
                "scope": fact.scope, "status": status, "targets": targets,
            }
            if fact.type_checking:
                record["type_checking"] = True
            out.append(record)
        return out

    def module_attribute_uses(self, file_id: str) -> Set[Tuple[str, str]]:
        """PVIZ-228 (PASS-89): (internal module file, attribute name) pairs
        `file_id` consumes from another module's namespace, by exact module
        identity (the import resolver and `_module_object_key`, as for calls):

          - `from M import X` (any scope): (M, X);
          - an attribute load `m.X` whose `m` is an exact module object M;
          - a call whose first argument is an exact module object M and whose
            second is the string "X" (`getattr`/`hasattr`/`setattr`,
            `monkeypatch.setattr(m, "X", ..)`, `patch.object(m, "X")`);
          - a string constant "pkg.mod.X" whose "pkg.mod" is an internal
            module (`mock.patch("pkg.mod.X")`).

        A module-scope import binding X of M that another file consumes this
        way is part of M's namespace API (a re-export), never unused."""
        symbols = self._load(file_id)
        tree = self._tree(file_id)
        out: Set[Tuple[str, str]] = set()
        if symbols is None or tree is None:
            return out
        index = self._module_index
        for bindings in self._all_bindings.get(file_id, {}).values():
            for b in bindings:
                target = index.get(b.module) if b.kind == "from" else None
                if target and b.original_name:
                    out.add((target, b.original_name))
        own = self._bindings.get(file_id, {})

        def _module_file(expr: ast.AST) -> Optional[str]:
            key = _module_object_key(expr, bindings=own, shadowed=set(),
                                     file_cache=self._file_cache, module_index=index)
            return index.get(key) if key is not None else None

        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
                target = _module_file(node.value)
                if target:
                    out.add((target, node.attr))
            elif isinstance(node, ast.Call) and len(node.args) >= 2:
                name = node.args[1]
                if isinstance(name, ast.Constant) and isinstance(name.value, str):
                    target = _module_file(node.args[0])
                    if target:
                        out.add((target, name.value))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and "." in node.value:
                head, _dot, attr = node.value.rpartition(".")
                target = index.get(head) if _DOTTED_MODULE_STRING.match(node.value) else None
                if target:
                    out.add((target, attr))
        return out

    def resolve(self, file_id: str, class_name: str, base: str) -> Optional[Tuple[str, str, List[str]]]:
        """(declaring file, class name, re-exporting files followed) of the
        written base `base` of module-level class `class_name` in `file_id`,
        or None when the exact rule does not resolve it."""
        symbols = self._load(file_id)
        if symbols is None or class_name not in symbols.classes:
            return None
        trail: List[str] = []
        hit = _resolve_base_class(
            file_id, class_name, base, symbols=symbols, own_bindings=self._bindings.get(file_id, {}),
            file_cache=self._file_cache, module_index=self._module_index, trail=trail,
        )
        if hit is None:
            return None
        return hit[0], hit[1], trail


# Fork patch 0106 (CALLGRAPH-01): attribute-call outcomes that only say "the receiver's type is not known".
_PY_UNKNOWN_RECEIVER_REASONS = frozenset({
    "python_attribute_call_complex_receiver",
    "python_attribute_call_unknown_receiver_type",
    "python_receiver_shadowed_by_local_binding",
    "python_imported_name_attribute_call_ambiguous",
})


def _collect_declared_names(tree: ast.AST, into: Set[str]) -> bool:
    """Add every name the file declares or binds (defs, classes, assigned names and attributes, imported names) to `into`;
    True when the file defines `__getattr__`/`__getattribute__` (an attribute may then be answered dynamically)."""
    dynamic = False
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            into.add(node.name)
            if node.name in ("__getattr__", "__getattribute__"):
                dynamic = True
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            into.add(node.attr)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            into.add(node.id)
        elif isinstance(node, ast.alias):
            into.add((node.asname or node.name).split(".")[-1])
    return dynamic


def build_python_call_graph(*, scan_root: Path, nodefacts: Any, out_path: Path) -> Dict[str, Any]:
    """
    Compute the Python function-level call graph and persist it to
    `out_path` as a `call_graph@v1` artifact. Returns the same payload dict.

    Never raises: callers treat this as best-effort and non-fatal, matching
    every other optional artifact in this pipeline.
    """
    nodes = getattr(nodefacts, "nodes", None)
    if not isinstance(nodes, dict):
        nodes = {}

    module_index = _build_module_index(nodes)

    python_file_ids: List[str] = []
    for nid, node in nodes.items():
        fid = _node_file_id(node, nid)
        if fid and fid.endswith(".py"):
            python_file_ids.append(fid)
    python_file_ids = sorted(set(python_file_ids))

    # PVIZ-085: the same canonical import-root contract the folder index
    # uses, so `from analyzer_store.x import f` (ancestor import root) and
    # `from models import M` (canonical id root) bind to the same files in
    # the call graph as in the file graph.
    try:
        import_resolver: Optional[PythonImportResolver] = PythonImportResolver.for_scan_root(
            python_file_ids, Path(scan_root),
        )
    except Exception:
        import_resolver = None

    # Pass 1: parse every file once, build symbol tables (needed before call
    # resolution so cross-file references can be resolved deterministically
    # regardless of file processing order).
    sources: Dict[str, str] = {}
    file_cache: Dict[str, _FileSymbols] = {}
    # bindings_cache (PVIZ-056/057): every file's own import-binding table,
    # built once in pass 1 so cross-file mixin-base and constructor-target
    # resolution can look up an arbitrary file's imports without re-parsing
    # it (no repeated per-call-site repository scans).
    bindings_cache: Dict[str, Dict[str, _ImportBinding]] = {}
    # function_records (PVIZ-017/PVIZ-060): every top-level function and
    # `@classmethod` in every file, plus pytest-fixture decorator metadata,
    # collected once alongside the symbol/binding tables above so producer
    # inference never re-parses a file.
    function_records_by_file: Dict[str, List[_FuncRecord]] = {}
    repo_declared_names: Set[str] = set()      # fork patch 0106
    repo_has_dynamic_attrs = False
    files_failed: List[str] = []               # fork patch 0117: read or syntax errors
    pending_star_reexports: Dict[str, Dict[str, _ImportBinding]] = {}
    for file_id in python_file_ids:
        abs_path = (scan_root / file_id).resolve()
        try:
            text = abs_path.read_text(encoding="utf-8", errors="replace")
        except OSError as _exc:
            swallowed("analyzer_store/call_graph_python:build_python_call_graph", _exc)
            files_failed.append(file_id)
            continue
        sources[file_id] = text
        try:
            tree = python_ast_cache.parse(text)
        except SyntaxError as _exc:
            swallowed("analyzer_store/call_graph_python:build_python_call_graph", _exc)
            files_failed.append(file_id)
            continue
        file_cache[file_id] = _collect_file_symbols(tree)
        repo_has_dynamic_attrs = _collect_declared_names(tree, repo_declared_names) or repo_has_dynamic_attrs
        facts = scope_facts(tree, text)
        file_cache[file_id].shadow_positions = facts.shadowed
        file_cache[file_id].shadow_def_only = facts.def_only
        file_cache[file_id].module_assigned = facts.module_assigned
        module_dotted = moduleish_for_path(file_id)
        bindings_cache[file_id] = _collect_import_bindings(
            tree, module_dotted=module_dotted, file_id=file_id,
            resolver=import_resolver, module_index=module_index,
        )
        file_cache[file_id].reexports = _collect_module_reexports(
            tree, module_dotted=module_dotted, file_id=file_id, symbols=file_cache[file_id],
            resolver=import_resolver, module_index=module_index,
        )
        if file_cache[file_id].has_star_import:
            file_cache[file_id].star_modules = _star_module_keys(
                tree, package=_package_for_file(module_dotted, file_id), file_id=file_id,
                resolver=import_resolver, module_index=module_index,
            )
            pending_star_reexports[file_id] = _collect_module_reexports(
                tree, module_dotted=module_dotted, file_id=file_id, symbols=file_cache[file_id],
                resolver=import_resolver, module_index=module_index, ignore_star=True,
            )
        function_records_by_file[file_id] = _collect_function_records(
            tree, file_id=file_id, bindings=bindings_cache[file_id], own_symbols=file_cache[file_id],
        )
        # Fork patch 0031 (EL02 Gate F, PY-P2a): the function / method tables' AST values
        # are read only by the identity checks of _collect_function_records just above; every later reader
        # tests membership. Keeping only the names lets the subtrees of every method (and of top-level
        # functions without a record) be freed for files the AST cache does not hold.
        _fs = file_cache[file_id]
        # accuracy overhaul (DYNAMIC): decorator factories, read from the trees before they are dropped below
        _fs.factories = frozenset(
            [n for n, fn in _fs.functions.items() if _returns_nested_callable(fn)]
            + [n for ct in _fs.classes.values() for n, fn in ct.methods.items() if _returns_nested_callable(fn)]
        )
        _fs.functions = dict.fromkeys(_fs.functions)
        for _ct in _fs.classes.values():
            _ct.methods = dict.fromkeys(_ct.methods)

    # Pass 1.1: star imports of internal modules become the named bindings they stand for.
    if pending_star_reexports:
        try:
            _expand_star_imports(
                file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index,
                pending_reexports=pending_star_reexports,
            )
        except RecursionError:
            pass

    # Pass 1.5 (PVIZ-017/PVIZ-060): canonical producer/fixture indices, built
    # once over the whole repository before any call site is resolved, so
    # Pass 2 can propagate factory/fixture receiver evidence cross-file in a
    # single deterministic pass. See FACTORY_CONSTRUCTION_CONTRACT.md.
    all_function_records: List[_FuncRecord] = [
        r for recs in function_records_by_file.values() for r in recs
    ]
    producer_index = _build_producer_index(
        all_function_records, file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index,
    )
    fixture_produced, all_fixtures_by_name, conftest_fixtures_by_dir = _build_fixture_index(
        all_function_records, producer_index=producer_index, file_cache=file_cache,
        bindings_cache=bindings_cache, module_index=module_index,
    )
    fixture_seed_targets = _build_fixture_seed_targets(
        all_function_records, fixture_produced=fixture_produced,
        all_fixtures_by_name=all_fixtures_by_name, conftest_fixtures_by_dir=conftest_fixtures_by_dir,
    )

    # Pass 1.6 (PVIZ-068 / PASS-20): canonical returned-dict-shape index and
    # plain-parameter/dict-parameter value-flow seed index, built the same
    # way and at the same point as the producer/fixture indices above so
    # Pass 2 can resolve container/parameter receiver evidence cross-file in
    # a single deterministic pass. See VALUE_PROVENANCE_CONTRACT.md /
    # BOUNDED_INTERPROCEDURAL_FLOW.md.
    dict_return_index = _build_dict_return_index(
        all_function_records, file_cache=file_cache, bindings_cache=bindings_cache,
        module_index=module_index, producer_index=producer_index,
    )
    value_flow_seeds = _build_value_flow_seeds(
        all_function_records, file_cache=file_cache, bindings_cache=bindings_cache,
        module_index=module_index, producer_index=producer_index, dict_return_index=dict_return_index,
    )

    # PVIZ-059: structural subclass index for sibling-mixin composition.
    subclass_index = _build_subclass_index(
        file_cache=file_cache, bindings_cache=bindings_cache, module_index=module_index,
    )
    builtin_fixture_params = _build_builtin_fixture_params(  # fork patch 0140
        all_function_records, all_fixtures_by_name=all_fixtures_by_name,
    )
    # accuracy overhaul (DYNAMIC): a test's parameter named like a repository fixture is filled by that fixture --
    # named by the source, so not a run-time value
    _register_fixture_names(file_cache, frozenset(all_fixtures_by_name))
    # Fork patch 0033 (EL02 Gate F, PY-P2c): the function records' AST bodies are read only by the pass 1.5 / 1.6
    # builders above (_build_producer_index, _build_fixture_index, _build_dict_return_index,
    # _build_value_flow_seeds); pass 2 and the payload use the records' compact fields only.
    for _recs in function_records_by_file.values():
        for _rec in _recs:
            _rec.node = None

    # Pass 2: resolve call sites using the completed cross-file symbol tables.
    all_calls: List[ResolvedCall] = []
    files_analyzed = 0
    for file_id in python_file_ids:
        source = sources.get(file_id)
        if source is None:
            continue
        if file_id in file_cache:   # fork patch 0117: a file that did not parse is not an analyzed file
            files_analyzed += 1
        all_calls.extend(
            _collect_calls_for_file(
                file_id=file_id,
                source=source,
                module_index=module_index,
                file_cache=file_cache,
                bindings_cache=bindings_cache,
                producer_index=producer_index,
                fixture_seed_targets=fixture_seed_targets,
                dict_return_index=dict_return_index,
                value_flow_seeds=value_flow_seeds,
                subclass_index=subclass_index,
            )
        )

    # Fork patch 0140: `monkeypatch.setattr(..)`, `capfd.readouterr()` in a test function or fixture. The receiver is
    # a parameter pytest fills with one of its own fixtures, so its type is known and is not the repository's --
    # whatever a `__getattr__` elsewhere may answer and whatever names the repository declares.
    for c in all_calls:
        if (
            c.receiver in _PYTEST_BUILTIN_FIXTURES
            and c.status in (CallStatus.UNRESOLVED.value, CallStatus.AMBIGUOUS.value)
            and c.reason in ("python_receiver_shadowed_by_local_binding", "python_attribute_call_unknown_receiver_type")
            and c.receiver in builtin_fixture_params.get(c.caller_symbol, ())
        ):
            c.status, c.confidence, c.reason = CallStatus.EXTERNAL.value, 0.7, "python_pytest_builtin_fixture_method_call"
            c.possible_callee_symbols = None

    # Fork patch 0117: the names of a file that did not parse are unknown, so "declared nowhere in the
    # repository" cannot be concluded while any file failed.
    if not repo_has_dynamic_attrs and not files_failed:
        # Fork patch 0106: no def, class, assignment, attribute store or import of the repository carries the called
        # attribute's name and no class answers attributes dynamically (`__getattr__`), so an attribute call whose receiver
        # type is merely unknown can only reach a builtin or a library object.
        for c in all_calls:
            if (
                c.reason in _PY_UNKNOWN_RECEIVER_REASONS and c.callee_name
                and c.status in (CallStatus.UNRESOLVED.value, CallStatus.AMBIGUOUS.value)
                and c.callee_name not in repo_declared_names
            ):
                c.status, c.confidence, c.reason = CallStatus.EXTERNAL.value, 0.6, "python_attribute_not_declared_in_repository"
                c.possible_callee_symbols = None

    # Finding M18 (2026-12-02, Python; analyzer_store/candidate_edges.py): an attribute call whose receiver's type
    # is unknown keeps its status (UNRESOLVED or AMBIGUOUS) and reason; when exactly ONE method of the repository
    # carries the called name it is offered as a candidate. Only a method of a top-level class is offered; module
    # functions and the methods of nested classes count against uniqueness (`x.run()` is not THE `run` when a
    # function or a nested class's method is also called `run`). Dunder names and the builtin types' methods never.
    from analyzer_store.candidate_edges import attach_unique_name_candidates, unique_name_index

    _members: Set[str] = set()

    def _py_declarations():
        for _fid in sorted(file_cache):
            _fs = file_cache[_fid]
            for _cls, _ct in _fs.classes.items():
                for _m in _ct.methods:
                    _sym = make_symbol_id(_fid, qualifier_chain=[_cls], name=_m)
                    _members.add(_sym)
                    yield _m, _fid, _sym
            for _fn in _fs.functions:
                yield _fn, _fid, make_symbol_id(_fid, name=_fn)
            for _cname, _bases, _methods in _fs.class_defs:
                if _cname not in _fs.classes:
                    for _m in _methods:
                        yield _m, _fid, f"{_fid}#<nested:{_cname}>.{_m}"

    _py_unique = unique_name_index(_py_declarations())
    attach_unique_name_candidates(
        all_calls,
        {n: hit for n, hit in _py_unique.items() if hit[1] in _members and not (n.startswith("__") and n.endswith("__"))},
        language="python",
        reasons=frozenset({"python_attribute_call_complex_receiver", "python_attribute_call_unknown_receiver_type",
                           "python_receiver_shadowed_by_local_binding"}),
        statuses=frozenset({CallStatus.UNRESOLVED.value, CallStatus.AMBIGUOUS.value}),
    )

    # Deterministic ordering: never rely on dict/set iteration order.
    # PVIZ-068: callsite-sensitive multi-value replay can legitimately emit
    # more than one RESOLVED_INTERNAL edge for the exact same
    # (caller_file, line, caller_symbol, callee_name, status) tuple (e.g.
    # Store.save and Cache.save at the same call site) -- callee_symbol/
    # reason/container_key must be part of the sort key too, or tie order
    # falls back to list-insertion order, which is itself hash-seed-
    # dependent (PYTHONHASHSEED) via the `set()`-based seed bucketing in
    # `_build_value_flow_seeds`. Fully deterministic regardless of hash
    # seed with these fields included.
    all_calls.sort(
        key=lambda c: (
            c.caller_file, c.line or 0, c.caller_symbol, c.callee_name or "", c.status,
            c.callee_symbol or "", c.reason, c.container_key or "",
        )
    )

    status_counts: Dict[str, int] = {}
    for c in all_calls:
        status_counts[c.status] = status_counts.get(c.status, 0) + 1

    # PVIZ-017: canonical producer-function/classmethod-factory evidence,
    # exposed as a first-class list distinct from `calls` -- the semantic
    # relationship itself (producer -> proven constructed type), not merely
    # a side effect visible only through a call-site `reason` string.
    producers_list: List[Dict[str, Any]] = []
    for (p_file, p_class, p_func), (prod_file, prod_class, kind, conf) in producer_index.items():
        producers_list.append({
            "producer_file": p_file,
            "producer_symbol": make_symbol_id(p_file, qualifier_chain=[p_class] if p_class else [], name=p_func),
            "produced_file": prod_file,
            "produced_class": prod_class,
            "evidence_kind": kind,
            "confidence": conf,
        })
    producers_list.sort(key=lambda e: (e["producer_file"], e["producer_symbol"]))

    # PVIZ-060: canonical pytest-fixture produced-type evidence.
    fixtures_list: List[Dict[str, Any]] = []
    for rec in all_function_records:
        if not rec.is_fixture:
            continue
        prod = fixture_produced.get((rec.file_id, rec.func_name))
        if prod is None:
            continue
        prod_file, prod_class, kind, conf = prod
        fixtures_list.append({
            "fixture_name": rec.fixture_name,
            "producer_file": rec.file_id,
            "producer_symbol": make_symbol_id(rec.file_id, name=rec.func_name),
            "produced_file": prod_file,
            "produced_class": prod_class,
            "evidence_kind": kind,
            "confidence": conf,
        })
    fixtures_list.sort(key=lambda e: (e["producer_file"], e["fixture_name"]))

    payload = {
        "schema_version": CALL_GRAPH_SCHEMA_VERSION,
        "language": "python",
        "calls": [c.to_dict() for c in all_calls],
        "producers": producers_list,
        "fixtures": fixtures_list,
        "meta": {
            "files_analyzed": files_analyzed,
            **({"files_failed": len(files_failed), "files_failed_examples": sorted(files_failed)[:10]}
               if files_failed else {}),   # fork patch 0117: present only when a file failed
            "call_sites_total": len(all_calls),
            "status_counts": status_counts,
            "producers_total": len(producers_list),
            "fixtures_total": len(fixtures_list),
            # PVIZ-068 (PASS-20): bounded Python container/parameter
            # value-flow index sizes -- not emitted as first-class
            # `producers`/`fixtures`-style lists (section 14: prefer
            # enriching existing call-graph evidence over a new standalone
            # bundle section); the chains themselves are inspectable via the
            # `calls[]` entries' `reason`/`container_key` fields.
            "dict_return_shapes_total": len(dict_return_index),
            "value_flow_seeded_functions_total": len(value_flow_seeds),
            "value_flow_seeded_params_total": sum(len(p) for p in value_flow_seeds.values()),
            "resolution_scope": [
                "same_module_function_call",
                "imported_function_call",
                "module_qualified_call",
                "class_qualified_call",
                "self_cls_method_call",
                "constructor_call",
                "factory_producer_call",
                "pytest_fixture_receiver_call",
                "container_receiver_call",
                "parameter_receiver_call",
                "interprocedural_receiver_call",
                "module_scope_call",
                "module_object_attribute_call",
                "package_reexport_call",
                "bound_method_reference",
                "mixin_composition_call",
            ],
        },
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    import json
    # Fork patch 0014: stream the encoder's chunks to a temporary file and replace the target, instead of
    # building the whole JSON text in memory first (same encoder and options: identical bytes). The target
    # is left untouched if encoding fails, as before.
    tmp = out_path.with_name(out_path.name + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, sort_keys=False)
        tmp.replace(out_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return payload
