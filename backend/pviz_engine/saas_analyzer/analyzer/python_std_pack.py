# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/python_std_pack.py
"""Python standard-library signature pack (accuracy overhaul phase 1, layer L2).

For every standard-library class and function: the methods and attributes it declares with their DECLARED types,
class generics and bases, module-level functions and re-exports -- read from typeshed's stdlib stubs (`.pyi`, MIT /
Apache-2.0), pinned by version and hash in the image build, with Python's own `ast`. Nothing of an analysed
repository and nothing from the network is involved at analysis time; a missing pack makes every lookup answer
"unknown".

    python python_std_pack.py build <typeshed dir> <out.json.gz>

Types are `Ty` = a class id string (`"builtins.str"`) or `[id, [args...]]`; type variables are `"~T"`, `Self` is
`"~Self"`, `None` is `"None"`, unions `["typing.Union", [..]]`. A class id is `<module>.<Class>` where the stub
DEFINES it (`typing.Iterator`, not `collections.abc.Iterator`); the aliases typeshed writes (`List = list`) and the
re-exports (`from typing import X as X`) are followed at build time.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import ast
import gzip
import json
import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

PACK_VERSION = 1
DEFAULT_PACK_PATH = "/opt/pviz-ref/packs/python-std.json.gz"

Ty = Union[str, list]

_SPECIAL_FORMS = {
    "Optional", "Union", "Annotated", "Literal", "ClassVar", "Final", "Required", "NotRequired", "ReadOnly",
    "Callable", "Concatenate", "TypeGuard", "TypeIs", "Unpack", "LiteralString", "Never", "NoReturn", "Any",
}
_TYPING_MODULES = ("typing", "typing_extensions", "_typeshed", "collections.abc")


# ---------------------------------------------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------------------------------------------

def _module_name(rel: Path) -> str:
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


class _Module:
    def __init__(self, name: str, tree: ast.Module, is_pkg: bool = False) -> None:
        self.name = name
        self.tree = tree
        self._is_pkg = is_pkg
        self.typevars: Set[str] = set()
        self.classes: Dict[str, ast.ClassDef] = {}
        self.funcs: Dict[str, List[ast.FunctionDef]] = {}
        self.aliases: Dict[str, ast.expr] = {}                # `X = Y` / `X: TypeAlias = Y`
        self.imports: Dict[str, Tuple[str, Optional[str]]] = {}  # local -> (module, name | None for `import m`)
        self.submodules: Set[str] = set()
        self.stars: List[str] = []                              # `from M import *`
        self.variables: Dict[str, ast.expr] = {}                # module-level `name: annotation`
        self._scan(tree.body)

    def _scan(self, body: Sequence[ast.stmt]) -> None:
        for st in body:
            if isinstance(st, ast.If):  # `if sys.version_info >= ..` / `sys.platform`: both branches count
                self._scan(st.body)
                self._scan(st.orelse)
            elif isinstance(st, ast.ClassDef):
                self.classes.setdefault(st.name, st)
            elif isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.funcs.setdefault(st.name, []).append(st)  # type: ignore[arg-type]
            elif isinstance(st, ast.Import):
                for a in st.names:
                    self.imports[a.asname or a.name.split(".")[0]] = (a.name if a.asname else a.name.split(".")[0], None)
            elif isinstance(st, ast.ImportFrom):
                mod = self._abs(st.module, st.level)
                for a in st.names:
                    if a.name == "*":
                        if mod not in self.stars:
                            self.stars.append(mod)
                    else:
                        self.imports[a.asname or a.name] = (mod, a.name)
            elif isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name):
                name = st.targets[0].id
                if isinstance(st.value, ast.Call) and _leaf(st.value.func) in ("TypeVar", "ParamSpec", "TypeVarTuple"):
                    self.typevars.add(name)
                else:
                    self.aliases[name] = st.value
            elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                if st.value is not None and isinstance(st.annotation, (ast.Name, ast.Attribute)) \
                        and _leaf(st.annotation) == "TypeAlias":
                    self.aliases[st.target.id] = st.value
                else:
                    self.variables[st.target.id] = st.annotation  # `stdout: TextIO`
            elif isinstance(st, ast.TypeAlias if hasattr(ast, "TypeAlias") else ()):  # pragma: no cover (3.12 syntax)
                self.aliases[st.name.id] = st.value

    def _abs(self, module: Optional[str], level: int) -> str:
        if not level:
            return module or ""
        parts = self.name.split(".")
        # a package's `__init__` is its own module name; a plain module's package is its parent
        base = parts[: len(parts) - (level - 1)] if self.tree is not None and self._is_pkg else parts[: len(parts) - level]
        return ".".join(base + ([module] if module else []))

    _is_pkg = False


def _fold(rets: List[Optional[Ty]]) -> Optional[Ty]:
    """One return type for a method's overloads: the common type; else, when every overload returns the same class
    (`list[LiteralString]` / `list[str]`), that class with unknown arguments; else unknown."""
    known = [r for r in rets if r is not None]
    if not known or len(known) != len(rets):
        return None
    first = known[0]
    if all(r == first for r in known):
        return first
    heads = {r if isinstance(r, str) else r[0] for r in known}
    if len(heads) == 1:
        h = next(iter(heads))
        shaped = [r[1] for r in known if not isinstance(r, str)]
        n = max((len(a) for a in shaped), default=0)
        if not n:
            return h
        merged: List[Ty] = []
        for i in range(n):
            col = [a[i] for a in shaped if len(a) > i and a[i] != "?"]
            merged.append(col[0] if col and all(c == col[0] for c in col) else "?")  # `list[LiteralString]` + `list[str]`
        return [h, merged]
    return None


def _leaf(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


class _Builder:
    def __init__(self, root: Path) -> None:
        self.mods: Dict[str, _Module] = {}
        for f in sorted(root.rglob("*.pyi")):
            rel = f.relative_to(root)
            if any(p.startswith(".") for p in rel.parts):
                continue
            name = _module_name(rel)
            try:
                tree = ast.parse(f.read_text(encoding="utf-8", errors="replace"))
            except Exception as _exc:
                swallowed("analyzer/python_std_pack:__init__", _exc)
                continue
            self.mods[name] = _Module(name, tree, f.name == "__init__.pyi")
        for name in self.mods:
            if "." in name:
                parent = name.rsplit(".", 1)[0]
                if parent in self.mods:
                    self.mods[parent].submodules.add(name.rsplit(".", 1)[1])

    def star_names(self, module: str, depth: int = 0) -> Set[str]:
        """The public names `from M import *` chains bring into `module`."""
        m = self.mods.get(module)
        out: Set[str] = set()
        if m is None or depth > 6:
            return out
        for star in m.stars:
            sm = self.mods.get(star)
            if sm is None:
                continue
            out |= {n for n in (set(sm.classes) | set(sm.funcs) | set(sm.aliases) | set(sm.imports)) if not n.startswith("_")}
            out |= self.star_names(star, depth + 1)
        return out

    # -- name resolution --------------------------------------------------------------------------------------------

    def resolve(self, module: str, name: str, depth: int = 0) -> Optional[Tuple[str, Any]]:
        """What `name` means in `module`: ("class", id) | ("func", id) | ("alias", ast expr, module) |
        ("module", dotted) | ("typevar", name); None when unknown."""
        if depth > 8:
            return None
        m = self.mods.get(module)
        if m is None:
            return None
        if name in m.classes:
            return "class", f"{module}.{name}"
        if name in m.typevars:
            return "typevar", name
        if name in m.aliases:
            expr = m.aliases[name]
            if isinstance(expr, ast.Name):  # `path = _path` where `_path` is a module
                inner = self.resolve(module, expr.id, depth + 1)
                if inner is not None and inner[0] == "module":
                    return inner
            return "alias", (expr, module)
        if name in m.funcs:
            return "func", f"{module}.{name}"
        if name in m.imports:
            src, orig = m.imports[name]
            if orig is None:
                return "module", src
            if src == module and f"{src}.{orig}" in self.mods:  # `from . import path` inside package `os`
                return "module", f"{src}.{orig}"
            got = self.resolve(src, orig, depth + 1)
            if got is not None:
                return got
            sub = f"{src}.{orig}"
            if sub in self.mods:
                return "module", sub
        if name in m.submodules:
            return "module", f"{module}.{name}"
        for star in m.stars:
            got = self.resolve(star, name, depth + 1)
            if got is not None:
                return got
        if module != "builtins" and name in ("int", "str", "float", "bool", "bytes", "list", "dict", "set", "tuple",
                                             "object", "type", "complex", "frozenset", "bytearray", "range", "slice"):
            return self.resolve("builtins", name, depth + 1)
        return None

    # -- annotations -> Ty ------------------------------------------------------------------------------------------

    def ty(self, node: Optional[ast.AST], module: str, tvars: Set[str], depth: int = 0) -> Optional[Ty]:
        if node is None or depth > 8:
            return None
        if isinstance(node, ast.Constant):
            if node.value is None:
                return "None"
            if isinstance(node.value, str):
                try:
                    return self.ty(ast.parse(node.value, mode="eval").body, module, tvars, depth + 1)
                except Exception as _exc:
                    swallowed("analyzer/python_std_pack:ty", _exc)
                    return None
            return None
        if isinstance(node, ast.Name):
            return self._named(node.id, module, tvars, depth)
        if isinstance(node, ast.Attribute):
            base = node.value
            if isinstance(base, ast.Name):
                got = self.resolve(module, base.id)
                if got and got[0] == "module":
                    return self._named(node.attr, got[1], tvars, depth)
            return None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            parts = [self.ty(node.left, module, tvars, depth + 1), self.ty(node.right, module, tvars, depth + 1)]
            return ["typing.Union", [p if p is not None else "?" for p in parts]]
        if isinstance(node, ast.Subscript):
            return self._subscript(node, module, tvars, depth)
        return None

    def _named(self, name: str, module: str, tvars: Set[str], depth: int) -> Optional[Ty]:
        if name in tvars:
            return f"~{name}"
        if name == "Self":
            return "~Self"
        if name == "None":
            return "None"
        got = self.resolve(module, name)
        if got is None:
            return None
        kind = got[0]
        if kind == "class":
            return got[1]
        if kind == "typevar":
            return f"~{got[1]}"
        if kind == "alias":
            expr, amod = got[1]
            return self.ty(expr, amod, tvars, depth + 1)
        return None

    def _subscript(self, node: ast.Subscript, module: str, tvars: Set[str], depth: int) -> Optional[Ty]:
        base = node.value
        leaf = _leaf(base)
        sl = node.slice
        elts = list(sl.elts) if isinstance(sl, ast.Tuple) else [sl]
        if leaf in ("Optional",):
            inner = self.ty(elts[0], module, tvars, depth + 1)
            return ["typing.Union", [inner if inner is not None else "?", "None"]]
        if leaf in ("Union",):
            return ["typing.Union", [(self.ty(e, module, tvars, depth + 1) or "?") for e in elts]]
        if leaf in ("Annotated", "ClassVar", "Final", "Required", "NotRequired", "ReadOnly"):
            return self.ty(elts[0], module, tvars, depth + 1)
        if leaf in ("Literal",):
            kinds = {type(e.value).__name__ for e in elts if isinstance(e, ast.Constant)}
            return f"builtins.{kinds.pop()}" if len(kinds) == 1 and next(iter(kinds)) in ("str", "int", "bytes", "bool") else None
        if leaf in ("Callable", "Concatenate", "TypeGuard", "TypeIs", "Unpack"):
            return None
        head = self.ty(base, module, tvars, depth + 1)
        if head is None:
            return None
        if isinstance(head, list):
            head = head[0]
        args = [(self.ty(e, module, tvars, depth + 1) or "?") for e in elts if not (isinstance(e, ast.Constant) and e.value is Ellipsis)]
        return [head, args]

    # -- classes / functions ----------------------------------------------------------------------------------------

    def class_info(self, module: str, cls: ast.ClassDef) -> dict:
        m = self.mods[module]
        # class generics: `Generic[T, ..]` / `Protocol[T]`, else the type variables of the bases in order
        tv_names: List[str] = []
        bases: List[Ty] = []
        scope_tv: Set[str] = set(m.typevars)
        for b in cls.bases:
            if isinstance(b, ast.Subscript) and _leaf(b.value) in ("Generic", "Protocol"):
                sl = b.slice
                for e in (sl.elts if isinstance(sl, ast.Tuple) else [sl]):
                    if isinstance(e, ast.Name) and e.id not in tv_names:
                        tv_names.append(e.id)
        for b in cls.bases:
            if isinstance(b, ast.Subscript) and _leaf(b.value) in ("Generic", "Protocol"):
                continue
            t = self.ty(b, module, scope_tv)
            if t is not None and (t if isinstance(t, str) else t[0]) not in ("typing.Protocol", "typing.Generic"):
                bases.append(t)
            for n in ast.walk(b):
                if isinstance(n, ast.Name) and n.id in m.typevars and n.id not in tv_names:
                    tv_names.append(n.id)
        methods: Dict[str, List[Optional[Ty]]] = {}
        attrs: Dict[str, Optional[Ty]] = {}
        self._class_body(cls.body, module, scope_tv, methods, attrs)
        folded: Dict[str, Optional[Ty]] = {name: _fold(rets) for name, rets in methods.items()}
        return {"g": tv_names, "b": bases, "m": folded, "a": attrs}

    def _class_body(self, body: Sequence[ast.stmt], module: str, tvars: Set[str],
                    methods: Dict[str, List[Optional[Ty]]], attrs: Dict[str, Optional[Ty]]) -> None:
        for st in body:
            if isinstance(st, ast.If):
                self._class_body(st.body, module, tvars, methods, attrs)
                self._class_body(st.orelse, module, tvars, methods, attrs)
            elif isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                decos = {_leaf(d.func if isinstance(d, ast.Call) else d) for d in st.decorator_list}
                local_tv = set(tvars)
                ret = self.ty(st.returns, module, local_tv)
                if isinstance(st, ast.AsyncFunctionDef):
                    ret = ["typing.Coroutine", ["?", "?", ret if ret is not None else "?"]]
                if "property" in decos or "cached_property" in decos:
                    attrs[st.name] = ret if st.name not in attrs or attrs[st.name] == ret else None
                else:
                    methods.setdefault(st.name, []).append(ret)
            elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                t = self.ty(st.annotation, module, tvars)
                attrs[st.target.id] = t

    def function_ret(self, module: str, defs: List[ast.FunctionDef]) -> Optional[Ty]:
        m = self.mods[module]
        return _fold([self.ty(d.returns, module, set(m.typevars)) for d in defs])


def build_pack(root: Path) -> dict:
    b = _Builder(root)
    classes: Dict[str, dict] = {}
    funcs: Dict[str, Optional[Ty]] = {}
    mods: Dict[str, Dict[str, list]] = {}
    for mname, m in sorted(b.mods.items()):
        exported: Dict[str, list] = {}
        for cname, cls in m.classes.items():
            if cname.startswith("_") and not cname.startswith("__"):
                pass  # private classes still matter as return types
            classes[f"{mname}.{cname}"] = b.class_info(mname, cls)
        for fname, defs in m.funcs.items():
            funcs[f"{mname}.{fname}"] = b.function_ret(mname, defs)
        names = set(m.classes) | set(m.funcs) | set(m.aliases) | set(m.imports) | m.submodules | b.star_names(mname)
        for vname, ann in m.variables.items():
            if not vname.startswith("_") and vname not in names:
                vt = b.ty(ann, mname, set(m.typevars))
                if vt is not None:
                    exported[vname] = ["v", vt]
        for name in sorted(names):
            if name.startswith("_") and name != "__version__":
                continue
            got = b.resolve(mname, name)
            if got is None:
                continue
            if got[0] == "class":
                exported[name] = ["c", got[1]]
            elif got[0] == "func":
                exported[name] = ["f", got[1]]
            elif got[0] == "module":
                exported[name] = ["m", got[1]]
            elif got[0] == "alias":
                t = b.ty(ast.Name(id=name, ctx=ast.Load()), mname, set())
                if t is not None:
                    exported[name] = ["t", t]
        mods[mname] = exported
    return {"v": PACK_VERSION, "classes": classes, "funcs": funcs, "mods": mods}


# ---------------------------------------------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------------------------------------------

def head_of(ty: Optional[Ty]) -> Optional[str]:
    if ty is None:
        return None
    return ty if isinstance(ty, str) else ty[0]


def args_of(ty: Ty) -> List[Ty]:
    return [] if isinstance(ty, str) else list(ty[1])


def subst(ty: Optional[Ty], env: Mapping[str, Ty]) -> Optional[Ty]:
    """Replace `~T` / `~Self` in a type by the receiver's bindings; an unbound variable becomes unknown (None)."""
    if ty is None:
        return None
    if isinstance(ty, str):
        if ty.startswith("~"):
            return env.get(ty[1:])
        return ty
    args = [subst(a, env) if a != "?" else None for a in ty[1]]
    return [ty[0], ["?" if a is None else a for a in args]]


class PyStdPack:
    def __init__(self, data: Mapping[str, Any]) -> None:
        self.classes: Mapping[str, dict] = data.get("classes") or {}
        self.funcs: Mapping[str, Any] = data.get("funcs") or {}
        self.mods: Mapping[str, Mapping[str, list]] = data.get("mods") or {}

    def has_module(self, module: str) -> bool:
        return module in self.mods

    def lookup(self, module: str, name: str) -> Optional[list]:
        """The module attribute `name` of std module `module`: ["c", class id] | ["f", func id] | ["m", module] |
        ["t", Ty]."""
        return (self.mods.get(module) or {}).get(name)

    def builtin(self, name: str) -> Optional[list]:
        return self.lookup("builtins", name)

    def _env(self, ty: Ty) -> Dict[str, Ty]:
        info = self.classes.get(head_of(ty) or "")
        if info is None:
            return {}
        env: Dict[str, Ty] = {"Self": ty}
        for name, arg in zip(info.get("g") or [], args_of(ty)):
            if arg != "?":
                env[name] = arg
        return env

    def _mro(self, ty: Ty, limit: int = 24) -> List[Ty]:
        """ty, then its bases (breadth-first, generics substituted)."""
        out: List[Ty] = []
        seen: Set[str] = set()
        queue: List[Ty] = [ty]
        while queue and len(out) < limit:
            cur = queue.pop(0)
            h = head_of(cur)
            if h is None or h in seen or h not in self.classes:
                continue
            seen.add(h)
            out.append(cur)
            env = self._env(cur)
            for b in self.classes[h].get("b") or []:
                sb = subst(b, env)
                if sb is not None:
                    queue.append(sb)
        return out

    def method(self, ty: Ty, name: str) -> Optional[Tuple[str, Optional[Ty]]]:
        """(declaring class id, return type with the receiver's generics substituted or None) when a std class in
        ty's MRO declares method `name`."""
        ty = self._collapse(ty)
        if ty is None:
            return None
        for cur in self._mro(ty):
            info = self.classes[head_of(cur)]  # type: ignore[index]
            if name in (info.get("m") or {}):
                ret = info["m"][name]
                return head_of(cur) or "", subst(ret, self._env(ty)) if ret is not None else None
            if name in (info.get("a") or {}) and False:
                pass
        # `object` members every class has
        if name in (self.classes.get("builtins.object", {}).get("m") or {}):
            return "builtins.object", self.classes["builtins.object"]["m"][name]
        return None

    def attr(self, ty: Ty, name: str) -> Tuple[bool, Optional[Ty]]:
        """(declared, type) of data attribute / property `name`."""
        ty = self._collapse(ty)
        if ty is None:
            return False, None
        for cur in self._mro(ty):
            info = self.classes[head_of(cur)]  # type: ignore[index]
            if name in (info.get("a") or {}):
                t = info["a"][name]
                return True, subst(t, self._env(ty)) if t is not None else None
        return False, None

    def _collapse(self, ty: Optional[Ty]) -> Optional[Ty]:
        """A Union reduced to its one non-None member (`Optional[X]` -> X), else None."""
        if ty is None:
            return None
        if head_of(ty) == "typing.Union":
            members = [a for a in args_of(ty) if a not in ("None", "?")]
            return self._collapse(members[0]) if len(members) == 1 else None
        return ty

    def iter_item(self, ty: Ty) -> Optional[Ty]:
        """The element type a `for x in <ty>` yields."""
        it = self.method(ty, "__iter__")
        if it is None or it[1] is None:
            return None
        nxt = self.method(it[1], "__next__")
        return nxt[1] if nxt else None

    def func_ret(self, func_id: str) -> Optional[Ty]:
        return self.funcs.get(func_id)


_LOADED: Dict[str, Optional[PyStdPack]] = {}


def load_pack(path: Optional[str] = None) -> Optional[PyStdPack]:
    p = path or os.environ.get("PVIZ_PYTHON_STD_PACK") or DEFAULT_PACK_PATH
    if p in _LOADED:
        return _LOADED[p]
    pack: Optional[PyStdPack] = None
    try:
        with gzip.open(p, "rt", encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("v") == PACK_VERSION:
            pack = PyStdPack(data)
    except Exception as _exc:
        swallowed("analyzer/python_std_pack:load_pack", _exc)
        pack = None
    _LOADED[p] = pack
    return pack


def _main(argv: Sequence[str]) -> int:
    if len(argv) >= 3 and argv[0] == "build":
        data = build_pack(Path(argv[1]))
        out = Path(argv[2])
        out.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(out, "wt", encoding="utf-8", compresslevel=9) as fh:
            json.dump(data, fh, sort_keys=True, separators=(",", ":"))
        print(f"python std pack: {len(data['mods'])} modules, {len(data['classes'])} classes, "
              f"{len(data['funcs'])} functions -> {out}")
        return 0 if data["classes"] else 1
    print(__doc__)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_main(sys.argv[1:]))
