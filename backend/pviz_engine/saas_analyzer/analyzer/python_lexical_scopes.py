# SPDX-License-Identifier: AGPL-3.0-only
"""
PVIZ-216 (PASS-84) / PVIZ-246, PVIZ-228 (PASS-89): Python lexical scopes for
name loads and import bindings.

`LexicalScopes(tree)` resolves every `ast.Name` load in a module to the
scope that binds it under Python's static scoping rules:

  - scopes: module, function/lambda, class body, comprehension;
  - bindings: parameters, assignment/aug/annotated targets (`x: T` without a
    value binds too), for/with/except/`del` targets, walrus (bound in the
    nearest non-comprehension scope), nested def/class names, match
    captures, and imports (recorded separately as import bindings);
  - decorators, defaults, annotations and class bases/keywords are evaluated
    in the enclosing scope; a comprehension's first iterable likewise;
  - `global X` resolves X at module scope -- and a `global X` scope's own
    binding of X (`X = ...`, `import X`) is a MODULE-scope binding;
    `nonlocal X` skips the own scope; class bodies are not visible from
    nested functions or comprehensions.

Shadowed loads (`shadowed_positions`), used only to suppress resolution
(never to add any), so they cannot introduce an edge:

  - a load whose binding scope is not the module scope and that scope binds
    the name other than by import (a parameter, assignment, def, ...) --
    including a scope that binds it both ways (`def_only`: the loads whose
    local binding is only a nested def/class name);
  - PVIZ-246: a load resolving at module scope (from module code, or from a
    nested scope through no local binding / `global`) of a name the module
    scope binds BOTH by import and by a non-import, non-def/class binding
    (`from m import Base; Base = wrap(Base)`, `global Base; Base = ...` in a
    function). Flow-insensitive: the import is never trusted for any load
    of that name.
    PASS-94 (P94-RES-2): the optional-import sentinel `try: <import X> /
    except ...: X = None` (the handler assigns exactly `None` to a name the
    `try` body imports) is not such a rebinding -- every successful call
    through X reaches the import target, and None is only tested.

Module-scope names bound only by assignment-like statements are not shadowed
positions; `module_assigned` lists the module-scope names with a non-import,
non-def/class binding for callers whose module-code rule treats them as
locals.

PVIZ-228: `import_bindings` is one `ImportBindingFact` per import alias with
the number of loads that resolve to the scope the import binds in (`del X`
and `X += ...` count as uses; a name bound in that scope both by the import
and otherwise is credited by any such load). Re-export and dynamic-scope
facts (`__all__`, `import x as x`, `globals()`/`eval`, `sys.modules[__name__]`) and string
mentions (forward-reference annotations, `cast("T", ...)`) are reported
alongside so consumers can stay conservative.

Loads are identified by source position (line, column), so one result can
serve every parse of the same text: `scope_facts(tree, source)` keeps a
bounded per-process cache keyed by the source hash (PVIZ-226: the call
graph and the edge pass's class-usage resolver share one walk per file).
"""
from __future__ import annotations

import ast
import hashlib
import re
from collections import OrderedDict
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Set, Tuple

_IMPORT = "import"
_OTHER = "other"
_DEF = "def"  # def/class name (non-import; never a module-scope rebinding)
# PASS-94: `X = None` in the except handler of a `try` whose body imports X
# (optional-import sentinel): neither a rebinding nor a local shadow.
_SENTINEL = "import_fallback_none"
_NON_IMPORT = frozenset({_OTHER, _DEF})
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)
_SPECIAL = frozenset({
    ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef, *_COMPREHENSIONS,
    ast.NamedExpr, ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal,
})
# Fields that never hold a node whose subtree can bind or load a name.
_SKIP_FIELDS = frozenset({"ctx", "type_comment"})
_CHILD_FIELDS: Dict[type, Tuple[str, ...]] = {}
# Loads of these names make every import binding of the file dynamically
# reachable (`globals()["X"]`, `eval("X")`, `vars()[...]`).
_DYNAMIC_SCOPE_NAMES = frozenset({"globals", "locals", "vars", "eval", "exec"})
# A string constant that may spell a type expression / dotted name
# (forward-reference annotations, `cast("T", x)`, `TypeVar(bound="T")`).
_TYPEISH_STRING = re.compile(r"^[A-Za-z_][\w.\[\], |'\"]*$")
_IDENT = re.compile(r"[A-Za-z_]\w*")
_STRING_SCAN_MAX = 200


def _import_fallback_targets(tree: ast.AST) -> Set[int]:
    """ids of the Name targets of `X = None` statements written directly in an
    except handler of a `try` whose body directly imports X (PASS-94)."""
    out: Set[int] = set()
    try_types = tuple(t for t in (ast.Try, getattr(ast, "TryStar", None)) if t is not None)
    for node in ast.walk(tree):
        if not isinstance(node, try_types):
            continue
        imported = {a.asname or a.name.split(".")[0] for st in node.body if isinstance(st, (ast.Import, ast.ImportFrom))
                    for a in st.names if a.name != "*"}
        if not imported:
            continue
        for h in node.handlers:
            for st in h.body:
                if (isinstance(st, ast.Assign) and isinstance(st.value, ast.Constant) and st.value.value is None
                        and all(isinstance(t, ast.Name) and t.id in imported for t in st.targets)):
                    out.update(id(t) for t in st.targets)
    return out


def _push_children(node: ast.AST, scope: "_Scope", stack: list) -> None:
    """`ast.iter_child_nodes` without its generator and `ctx` children."""
    fields = _CHILD_FIELDS.get(type(node))
    if fields is None:
        fields = _CHILD_FIELDS[type(node)] = tuple(f for f in node._fields if f not in _SKIP_FIELDS)
    for f in fields:
        v = getattr(node, f, None)
        if isinstance(v, list):
            for c in v:
                if isinstance(c, ast.AST):
                    stack.append((c, scope))
        elif isinstance(v, ast.AST):
            stack.append((v, scope))


class _Scope:
    __slots__ = ("kind", "parent", "bindings", "globals", "nonlocals")

    def __init__(self, kind: str, parent: Optional["_Scope"]) -> None:
        self.kind = kind  # "module" | "function" | "class" | "comprehension"
        self.parent = parent
        self.bindings: Dict[str, Set[str]] = {}
        self.globals: Set[str] = set()
        self.nonlocals: Set[str] = set()

    def bind(self, name: str, how: str = _OTHER) -> None:
        self.bindings.setdefault(name, set()).add(how)


class ImportBindingFact(NamedTuple):
    """One `import` alias binding (PVIZ-228).

    `local`: the bound name (`a` for `import a.b`); `imported`: the written
    imported name (`m.X` -> `X`, `import a.b` -> `a.b`); `line`/`col`: the
    import statement's position (the key callers resolve targets by);
    `scope`: kind of the scope the name binds in; `loads`: loads/uses that
    resolve to that scope's binding of the name; `string_mentions`: the name
    occurs as an identifier inside a short type-like string constant of the
    file; `type_checking`: inside an `if TYPE_CHECKING:` body; `in_all`:
    listed in a literal module `__all__`; `self_alias`: `import x as x` /
    `from m import x as x`; `future`: `from __future__ import ...`;
    `dotted_plain`: `import a.b` without `as` (may be executed for its side
    effects); `also_bound`: the scope binds the name otherwise as well."""

    local: str
    imported: str
    line: int
    col: int
    scope: str
    loads: int
    string_mentions: bool
    type_checking: bool
    in_all: bool
    self_alias: bool
    future: bool
    dotted_plain: bool
    also_bound: bool


class ScopeFacts(NamedTuple):
    shadowed: FrozenSet[Tuple[int, int]]
    # the subset of `shadowed` whose local binding is only a nested def/class
    # name (consumers may keep a purely local helper's status, PVIZ-216).
    def_only: FrozenSet[Tuple[int, int]]
    module_assigned: FrozenSet[str]
    import_bindings: Tuple[ImportBindingFact, ...]
    # `__all__` assigned at module scope from something other than a literal
    # list/tuple of strings (every module import may be re-exported).
    dynamic_all: bool
    # a load of globals/locals/vars/eval/exec anywhere in the file, or the
    # module namespace escaping through `sys.modules[__name__]`.
    dynamic_scope: bool


def _bind_arguments(args: ast.arguments, scope: _Scope) -> None:
    for a in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        scope.bind(a.arg)
    if args.vararg is not None:
        scope.bind(args.vararg.arg)
    if args.kwarg is not None:
        scope.bind(args.kwarg.arg)


def _argument_exprs(args: ast.arguments) -> List[ast.AST]:
    """Default values and annotations: evaluated in the enclosing scope."""
    out: List[ast.AST] = list(args.defaults)
    out.extend(d for d in args.kw_defaults if d is not None)
    for a in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg):
        if a is not None and a.annotation is not None:
            out.append(a.annotation)
    return out


def _is_type_checking_test(test: ast.AST) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _literal_all_names(value: Optional[ast.AST]) -> Optional[List[str]]:
    """Names of a literal list/tuple of strings, else None."""
    if isinstance(value, (ast.List, ast.Tuple)) and all(
        isinstance(e, ast.Constant) and isinstance(e.value, str) for e in value.elts
    ):
        return [e.value for e in value.elts]
    return None


class LexicalScopes:
    """Scope resolution of every name load in one parsed module."""

    __slots__ = ("_shadowed", "_facts")

    def __init__(self, tree: ast.AST) -> None:
        module = _Scope("module", None)
        scopes: List[_Scope] = [module]
        loads: List[Tuple[ast.Name, _Scope]] = []
        uses: List[Tuple[str, _Scope]] = []  # accounting-only uses (del, aug-assign)
        imports: List[Tuple[ast.AST, ast.alias, _Scope]] = []
        type_checking_imports: Set[int] = set()
        string_idents: Set[str] = set()
        all_names: Set[str] = set()
        dynamic_all = False
        namespace_escapes = False
        stack: List[Tuple[ast.AST, _Scope]] = [(tree, module)]
        fallback_targets = _import_fallback_targets(tree)
        pop = stack.pop
        name_t, const_t = ast.Name, ast.Constant
        while stack:
            node, scope = pop()
            t = type(node)
            if t is name_t:
                if isinstance(node.ctx, ast.Load):
                    loads.append((node, scope))
                else:
                    if isinstance(node.ctx, ast.Del):
                        uses.append((node.id, scope))
                    scope.bind(node.id, _SENTINEL if id(node) in fallback_targets else _OTHER)
                continue
            if t is const_t:
                v = node.value
                if isinstance(v, str) and len(v) <= _STRING_SCAN_MAX and _TYPEISH_STRING.match(v):
                    string_idents.update(_IDENT.findall(v))
                continue
            if t not in _SPECIAL:
                if t is ast.ExceptHandler and node.name:
                    scope.bind(node.name)
                elif t in (ast.MatchAs, ast.MatchStar) and node.name:
                    scope.bind(node.name)
                elif t is ast.MatchMapping and node.rest:
                    scope.bind(node.rest)
                elif t is ast.AugAssign and isinstance(node.target, ast.Name):
                    uses.append((node.target.id, scope))
                elif (t is ast.Subscript and isinstance(node.slice, ast.Name) and node.slice.id == "__name__"
                      and isinstance(node.value, ast.Attribute) and node.value.attr == "modules"):
                    # `sys.modules[__name__]`: the module namespace escapes.
                    namespace_escapes = True
                elif t is ast.If and _is_type_checking_test(node.test):
                    type_checking_imports.update(
                        id(n) for b in node.body for n in ast.walk(b)
                        if isinstance(n, (ast.Import, ast.ImportFrom))
                    )
                if scope is module and t in (ast.Assign, ast.AugAssign, ast.AnnAssign):
                    targets = node.targets if t is ast.Assign else [node.target]
                    if any(isinstance(x, ast.Name) and x.id == "__all__" for x in targets):
                        names = _literal_all_names(node.value)
                        if names is None:
                            dynamic_all = True
                        else:
                            all_names.update(names)
                elif (scope is module and t is ast.Call and isinstance(node.func, ast.Attribute)
                      and isinstance(node.func.value, ast.Name) and node.func.value.id == "__all__"):
                    if node.func.attr == "extend" and len(node.args) == 1:
                        names = _literal_all_names(node.args[0])
                    elif node.func.attr == "append" and len(node.args) == 1:
                        names = _literal_all_names(ast.List(elts=list(node.args), ctx=ast.Load()))
                    else:
                        names = None
                    if names is None:
                        dynamic_all = True
                    else:
                        all_names.update(names)
                _push_children(node, scope, stack)
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                if not isinstance(node, ast.Lambda):
                    scope.bind(node.name, _DEF)
                    stack.extend((d, scope) for d in node.decorator_list)
                    if node.returns is not None:
                        stack.append((node.returns, scope))
                stack.extend((e, scope) for e in _argument_exprs(node.args))
                inner = _Scope("function", scope)
                scopes.append(inner)
                _bind_arguments(node.args, inner)
                body = node.body if isinstance(node.body, list) else [node.body]
                stack.extend((b, inner) for b in body)
            elif isinstance(node, ast.ClassDef):
                scope.bind(node.name, _DEF)
                stack.extend((e, scope) for e in (*node.decorator_list, *node.bases, *node.keywords))
                inner = _Scope("class", scope)
                scopes.append(inner)
                stack.extend((b, inner) for b in node.body)
            elif isinstance(node, _COMPREHENSIONS):
                gens = node.generators
                stack.append((gens[0].iter, scope))
                inner = _Scope("comprehension", scope)
                scopes.append(inner)
                for i, gen in enumerate(gens):
                    stack.append((gen.target, inner))
                    if i:
                        stack.append((gen.iter, inner))
                    stack.extend((c, inner) for c in gen.ifs)
                if isinstance(node, ast.DictComp):
                    stack.extend(((node.key, inner), (node.value, inner)))
                else:
                    stack.append((node.elt, inner))
            elif isinstance(node, ast.NamedExpr):
                owner = scope
                while owner.kind == "comprehension" and owner.parent is not None:
                    owner = owner.parent
                if isinstance(node.target, ast.Name):
                    owner.bind(node.target.id)
                stack.append((node.value, scope))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    if alias.name != "*":
                        scope.bind(alias.asname or alias.name.split(".")[0], _IMPORT)
                        imports.append((node, alias, scope))
            elif isinstance(node, ast.Global):
                scope.globals.update(node.names)
            elif isinstance(node, ast.Nonlocal):
                scope.nonlocals.update(node.names)

        # `global X` + a binding of X in that scope binds X at module scope.
        for s in scopes:
            if s is module or not s.globals:
                continue
            for name in s.globals & set(s.bindings):
                for how in s.bindings[name]:
                    module.bind(name, how)

        module_rebound = {n for n, h in module.bindings.items() if _IMPORT in h and _OTHER in h}
        use_counts: Dict[Tuple[int, str], int] = {}
        shadowed: Set[Tuple[int, int]] = set()
        def_only: Set[Tuple[int, int]] = set()
        for name_node, scope in loads:
            name = name_node.id
            owner = _resolve(name, scope) if (scope.kind != "module" or name in scope.nonlocals) else None
            target = owner if owner is not None else module
            key = (id(target), name)
            use_counts[key] = use_counts.get(key, 0) + 1
            if owner is not None:
                how = owner.bindings[name]
                if how & _NON_IMPORT:
                    shadowed.add((name_node.lineno, name_node.col_offset))
                    if _OTHER not in how and _IMPORT not in how:
                        def_only.add((name_node.lineno, name_node.col_offset))
            elif name in module_rebound:
                shadowed.add((name_node.lineno, name_node.col_offset))
        for name, scope in uses:
            owner = _resolve(name, scope) if scope.kind != "module" else None
            key = (id(owner if owner is not None else module), name)
            use_counts[key] = use_counts.get(key, 0) + 1
        self._shadowed = frozenset(shadowed)

        facts: List[ImportBindingFact] = []
        for node, alias, scope in imports:
            local = alias.asname or alias.name.split(".")[0]
            binder = module if local in scope.globals else scope
            how = binder.bindings.get(local, set())
            is_from = isinstance(node, ast.ImportFrom)
            facts.append(ImportBindingFact(
                local=local,
                imported=alias.name,
                line=node.lineno,
                col=node.col_offset,
                scope=binder.kind,
                loads=use_counts.get((id(binder), local), 0) + (1 if local in scope.nonlocals else 0),
                string_mentions=local in string_idents,
                type_checking=id(node) in type_checking_imports,
                in_all=binder is module and local in all_names,
                self_alias=alias.asname is not None and alias.asname == alias.name,
                future=is_from and node.module == "__future__" and not node.level,
                dotted_plain=not is_from and alias.asname is None and "." in alias.name,
                also_bound=bool(how & _NON_IMPORT),
            ))
        facts.sort(key=lambda f: (f.line, f.col, f.local, f.imported))
        dynamic_scope = namespace_escapes or any(n.id in _DYNAMIC_SCOPE_NAMES for n, _s in loads)
        self._facts = ScopeFacts(
            shadowed=self._shadowed,
            def_only=frozenset(def_only),
            module_assigned=frozenset(n for n, h in module.bindings.items() if _OTHER in h),
            import_bindings=tuple(facts),
            dynamic_all=dynamic_all,
            dynamic_scope=dynamic_scope,
        )

    @property
    def shadowed_positions(self) -> FrozenSet[Tuple[int, int]]:
        """(line, column) of every shadowed name load (see module doc)."""
        return self._shadowed

    @property
    def facts(self) -> ScopeFacts:
        return self._facts

    def is_shadowed(self, name_node: ast.AST) -> bool:
        return (getattr(name_node, "lineno", None), getattr(name_node, "col_offset", None)) in self._shadowed


_CACHE_MAX = 4096
_CACHE: "OrderedDict[bytes, ScopeFacts]" = OrderedDict()


def scope_facts(tree: ast.AST, source: Optional[str] = None) -> ScopeFacts:
    """`LexicalScopes(tree).facts`, cached by `source` (the exact text `tree`
    was parsed from) when given. Bounded LRU, per process."""
    if source is None:
        return LexicalScopes(tree).facts
    key = hashlib.sha1(source.encode("utf-8", "surrogatepass")).digest()
    hit = _CACHE.get(key)
    if hit is not None:
        _CACHE.move_to_end(key)
        return hit
    result = LexicalScopes(tree).facts
    _CACHE[key] = result
    if len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    return result


def clear_cache() -> None:
    """Fork patch 0034 (EL02 Gate F, PY-P2d): drop the cached facts (the classic stage clears it on entry and exit,
    like the AST cache). A pure cache: a later call recomputes the same facts from its tree and source."""
    _CACHE.clear()


def shadowed_positions(tree: ast.AST, source: Optional[str] = None) -> FrozenSet[Tuple[int, int]]:
    """`LexicalScopes(tree).shadowed_positions` (cached like `scope_facts`)."""
    return scope_facts(tree, source).shadowed


def is_shadowed_at(positions: FrozenSet[Tuple[int, int]], name_node: Optional[ast.AST]) -> bool:
    return name_node is not None and (name_node.lineno, name_node.col_offset) in positions


def _resolve(name: str, scope: _Scope) -> Optional[_Scope]:
    """The non-module scope binding `name` as loaded in `scope`, or None
    when it resolves at module scope (incl. `global`) or is unbound."""
    if name in scope.globals:
        return None
    if name not in scope.nonlocals:
        if scope.kind == "module":
            return None
        if name in scope.bindings:
            return scope
    p = scope.parent
    while p is not None and p.kind != "module":
        if p.kind != "class":
            if name in p.globals:
                return None
            if name in p.bindings:
                return p
        p = p.parent
    return None


def head_name(expr: ast.AST) -> Optional[ast.Name]:
    """The leftmost `ast.Name` of a `Name` / `a.b.c` attribute chain."""
    while isinstance(expr, ast.Attribute):
        expr = expr.value
    return expr if isinstance(expr, ast.Name) else None
