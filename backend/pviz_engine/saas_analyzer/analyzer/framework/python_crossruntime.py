# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/python_crossruntime.py
"""
Python HTTP client sites (FW-27, campaign PVIZ-FRAMEWORK-20261020, pass F07)
for the cross-runtime engine (analyzer/framework/crossruntime.py).

Client proof = the import-resolved identity of the call (the F01 reference
adapters' `_Bindings`: module-level imports, never a same-named module-level
object): `requests.get | post | put | patch | delete | head | options(url)`,
`requests.request(method, url)`, the same `httpx.*` functions, and methods of
a session / client bound in the same function body (`s = requests.Session()`,
`c = httpx.Client(base_url='<lit>')`, `with httpx.Client() as c:`). URLs and
methods must be literals (else PARTIAL / UNRESOLVED keys that never join), or (Phase 7, 2026-12-02) string
constants of the module (`BASE = "http://.."` bound once, not shadowed by a local or parameter): `BASE`,
`f"{BASE}/orders"`, `BASE + "/orders"`; also (2026-12-02) such a constant of another module of the repository
imported by name (`from app.config import BASE`, `from .config import BASE as B`; see module_constants_index).

Phase 7: aiohttp sessions (`async with aiohttp.ClientSession() as s:` / `s = aiohttp.ClientSession(base_url=
'<lit>')` then `s.get | post | ..(url)`, `s.request(method, url)`) and the standard library
(`urllib.request.urlopen(url)`: GET, or POST when a `data` argument is given; a Request object is not read).

Caller symbols follow the Python call graph: `<file>#f`, `<file>#C.m`, and
`<file>#<file>` at module level; a call inside a nested function is
attributed to its outermost function / method.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import ast
from typing import Any, Dict, List, Optional, Tuple

from analyzer.framework import crossruntime as xr
from analyzer_store import framework_facts as ff

ADAPTER = "python.crossruntime@1"
_INPUTS = ("python.ast", "python.import_bindings")
_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE", "head": "HEAD",
          "options": "OPTIONS"}
_LIBS = ("requests", "httpx")
_SESSIONS = {"requests.Session", "requests.session", "requests.sessions.Session", "httpx.Client", "httpx.AsyncClient",
             "aiohttp.ClientSession", "aiohttp.client.ClientSession"}
_URLOPEN = {"urllib.request.urlopen"}


def _str(node: Optional[ast.AST], consts: Optional[Dict[str, str]] = None) -> Tuple[Optional[str], str]:
    """(text, status) of a URL / method expression. `consts`: the module's string constants visible here (Phase 7,
    2026-12-02): a bare name, an f-string field `{NAME}` and a `+` of literals and constants read as their text."""
    consts = consts or {}
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, ff.EXACT
    if isinstance(node, ast.Name) and node.id in consts:
        return consts[node.id], ff.EXACT
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, lst = _str(node.left, consts)
        right, rst = _str(node.right, consts)
        if left is not None and right is not None and lst == ff.EXACT and rst == ff.EXACT:
            return left + right, ff.EXACT
        return None, ff.UNRESOLVED
    if isinstance(node, ast.JoinedStr):
        parts = []
        exact = True
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            elif isinstance(v, ast.FormattedValue) and v.conversion == -1 and v.format_spec is None \
                    and isinstance(v.value, ast.Name) and v.value.id in consts:
                parts.append(consts[v.value.id])
            else:
                parts.append("{?}")
                exact = False
        return "".join(parts), ff.EXACT if exact else ff.PARTIAL
    return None, ff.UNRESOLVED


def _module_string_constants(tree: ast.Module) -> Dict[str, str]:
    """`NAME = "text"` (or `NAME: str = "text"`) at module level, the name's only binding in the module: never
    assigned again, never declared `global` in a function, never bound by an import, loop or `with`."""
    first: Dict[str, str] = {}
    bindings: Dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bindings[node.id] = bindings.get(node.id, 0) + 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                n = (a.asname or a.name).split(".", 1)[0]
                bindings[n] = bindings.get(n, 0) + 1
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for n in node.names:
                bindings[n] = bindings.get(n, 0) + 2
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            target, value = stmt.targets[0].id, stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            target, value = stmt.target.id, stmt.value
        else:
            continue
        # a literal, or (2026-12-02) a `+` / f-string of literals and constants declared before it
        text, st = _str(value, {k: v for k, v in first.items() if bindings.get(k) == 1})
        if text is not None and st == ff.EXACT:
            first.setdefault(target, text)
    return {k: v for k, v in first.items() if bindings.get(k) == 1}


def _module_key(rel: str) -> Optional[str]:
    if not rel.endswith(".py"):
        return None
    parts = rel[:-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts else None


def module_constants_index(texts: Dict[str, str]) -> Dict[str, Dict[str, str]]:
    """Dotted module name -> its string constants (see _module_string_constants), for every Python file of the
    repository. A module is also known by each shorter dotted suffix of its path (`src/app/config.py` is
    `src.app.config`, `app.config` and `config`), as source roots are not known here; a name two files share is
    dropped."""
    out: Dict[str, Dict[str, str]] = {}
    dropped: set = set()
    for rel in sorted(texts):
        key = _module_key(rel)
        text = texts[rel]
        if key is None or "=" not in text:
            continue
        try:
            consts = _module_string_constants(ast.parse(text))
        except SyntaxError as _exc:
            swallowed("analyzer/framework/python_crossruntime:module_constants_index", _exc)
            continue
        parts = key.split(".")
        for i in range(len(parts)):
            k = ".".join(parts[i:])
            if k in dropped:
                continue
            if k in out:
                dropped.add(k)
                out.pop(k, None)
                continue
            out[k] = consts
    return out


def _imported_constants(rel: str, tree: ast.Module, index: Dict[str, Dict[str, str]]) -> Dict[str, str]:
    """`from M import NAME [as A]` at module level, NAME a string constant of module M of the repository."""
    out: Dict[str, str] = {}
    pkg = (_module_key(rel) or "").split(".")
    if not rel.endswith("__init__.py"):
        pkg = pkg[:-1]
    for stmt in tree.body:
        if not isinstance(stmt, ast.ImportFrom):
            continue
        if stmt.level:
            base = pkg[:len(pkg) - (stmt.level - 1)] if stmt.level - 1 <= len(pkg) else None
            if base is None:
                continue
            mod = ".".join(base + ([stmt.module] if stmt.module else []))
        else:
            mod = stmt.module or ""
        consts = index.get(mod) or {}
        for a in stmt.names:
            if a.name in consts:
                out[a.asname or a.name] = consts[a.name]
    return out


def _local_names(fn: ast.AST) -> set:
    """Parameters and every name bound in a function body: a module constant of that name is shadowed there."""
    out = set()
    args = getattr(fn, "args", None)
    if isinstance(args, ast.arguments):
        for a in args.posonlyargs + args.args + args.kwonlyargs + [args.vararg, args.kwarg]:
            if a is not None:
                out.add(a.arg)
    for node in ast.walk(fn):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            out.add(node.id)
    return out


def python_client_sites(rel: str, text: str, constants_index: Optional[Dict[str, Dict[str, str]]] = None
                        ) -> List[Dict[str, Any]]:
    from analyzer.framework.python_adapters import _attr_chain, _Bindings
    from analyzer_store.call_graph_types import make_symbol_id

    if "requests" not in text and "httpx" not in text and "aiohttp" not in text and "urllib" not in text             and "param_serialize" not in text and "call_api" not in text:
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError as _exc:
        swallowed("analyzer/framework/python_crossruntime:python_client_sites", _exc)
        return []
    b = _Bindings(tree)
    out: List[Dict[str, Any]] = []
    module_consts = _module_string_constants(tree)
    if constants_index:
        imported = _imported_constants(rel, tree, constants_index)
        bound: Dict[str, int] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                bound[node.id] = bound.get(node.id, 0) + 1
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                for n in node.names:
                    bound[n] = bound.get(n, 0) + 1
        # an imported constant the module never rebinds
        module_consts.update({k: v for k, v in imported.items() if k not in bound and k not in module_consts})
    cur: Dict[str, Dict[str, str]] = {"consts": {}}          # the module constants visible in the body being visited

    def resolve(func: ast.AST) -> Optional[str]:
        chain = _attr_chain(func)
        if not chain or chain[0] in b.objects or chain[0] in b.rebound:
            return None
        return b.resolve(chain)

    def emit(call: ast.Call, caller: str, client: str, method: Optional[str], url_node: Optional[ast.AST],
             base: Optional[str] = None) -> None:
        url, st = _str(url_node, cur["consts"])
        if url is not None and base is not None and not url.startswith(("http://", "https://")):
            url = base.rstrip("/") + "/" + url.lstrip("/")
        key, kst, attrs = xr.http_key(method, url, st)
        if method is None and kst == ff.EXACT:
            kst, attrs["method_status"] = ff.PARTIAL, ff.UNRESOLVED
        out.append(xr.make_client_site(
            channel="http", framework=client.split(".", 1)[0], language="python", file=rel, line=call.lineno,
            col=call.col_offset, caller=caller, client=client, key=key, key_status=kst, raw=url,
            attributes=attrs, rule=f"{ADAPTER}.http", adapter=ADAPTER, inputs=_INPUTS))

    def session_of(value: ast.AST) -> Optional[Tuple[str, Optional[str]]]:
        if isinstance(value, ast.Call):
            fq = resolve(value.func)
            if fq in _SESSIONS:
                base = None
                for kw in value.keywords:
                    if kw.arg == "base_url":
                        bv, bst = _str(kw.value, cur["consts"])
                        base = bv if bst == ff.EXACT else "{?}"
                return fq, base
        return None

    generated = any(m in text[:2000].lower() for m in ("openapi generator", "openapi-generator"))

    def visit_body(stmts: List[ast.stmt], caller: str, shadowed: Optional[set] = None) -> None:
        cur["consts"] = {k: v for k, v in module_consts.items() if k not in (shadowed or set())}
        sessions: Dict[str, Tuple[str, Optional[str]]] = {}
        for node in ast.walk(ast.Module(body=stmts, type_ignores=[])):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                s = session_of(node.value)
                if s is not None:
                    sessions[node.targets[0].id] = s
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    s = session_of(item.context_expr)
                    if s is not None and isinstance(item.optional_vars, ast.Name):
                        sessions[item.optional_vars.id] = s
        for node in ast.walk(ast.Module(body=stmts, type_ignores=[])):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            a0 = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "url"), None)
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in sessions \
                    and func.value.id not in b.imports:
                fq, base = sessions[func.value.id]
                verb = func.attr
                if verb in _VERBS:
                    if base == "{?}":
                        v, _st = _str(a0, cur["consts"])
                        a0 = ast.JoinedStr(values=[ast.Constant(value="{?}/" + (v or "{?}").lstrip("/"))])
                        emit(node, caller, f"{fq}.{verb}", _VERBS[verb], a0)
                    else:
                        emit(node, caller, f"{fq}.{verb}", _VERBS[verb], a0, base=base)
                elif verb == "request" and len(node.args) >= 2:
                    m, ms = _str(node.args[0], cur["consts"])
                    emit(node, caller, f"{fq}.request", m.upper() if ms == ff.EXACT and m else None, node.args[1],
                         base=None if base == "{?}" else base)
                continue
            if generated and isinstance(func, ast.Attribute) and func.attr in ("param_serialize", "call_api"):
                # openapi-generator (2026-12-02): `self.api_client.param_serialize(method='GET', resource_path='/x')`
                # (older: `call_api('/x', 'GET', ..)`) in a generated file: the generated method is the client site
                kw = {k.arg: k.value for k in node.keywords if k.arg}
                path_node = kw.get("resource_path") or (node.args[0] if func.attr == "call_api" and node.args else None)
                method_node = kw.get("method") or (node.args[1] if func.attr == "call_api" and len(node.args) > 1 else None)
                m, ms = _str(method_node, cur["consts"])
                if path_node is not None:
                    # 2026-12-03 (review): the base URL is the client's configuration, unknown here (`{?}`), as for the
                    # JVM, C# and PHP clients. Without it the bare path joined EXACT with any route of that path in the
                    # repository, also for a vendored client of somebody else's API.
                    emit(node, caller, f"openapi.{func.attr}", m.upper() if ms == ff.EXACT and m else None, path_node,
                         base="{?}")
                continue
            fq = resolve(func)
            if fq in _URLOPEN:
                # a string URL only: `urlopen(Request(..))` carries its method in the Request
                if isinstance(a0, (ast.Constant, ast.JoinedStr)) or _str(a0, cur["consts"])[1] == ff.EXACT:
                    posts = len(node.args) >= 2 or any(k.arg == "data" for k in node.keywords)
                    emit(node, caller, fq, "POST" if posts else "GET", a0)
                continue
            if not fq or fq.split(".", 1)[0] not in _LIBS:
                continue
            lib, _, leaf = fq.partition(".")
            if leaf in _VERBS:
                emit(node, caller, fq, _VERBS[leaf], a0)
            elif leaf == "request" and len(node.args) >= 2:
                m, ms = _str(node.args[0], cur["consts"])
                emit(node, caller, fq, m.upper() if ms == ff.EXACT and m else None, node.args[1])

    module_stmts: List[ast.stmt] = []
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            visit_body(list(stmt.body), make_symbol_id(rel, name=stmt.name), _local_names(stmt))
        elif isinstance(stmt, ast.ClassDef):
            for sub in stmt.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    visit_body(list(sub.body), make_symbol_id(rel, qualifier_chain=[stmt.name], name=sub.name),
                               _local_names(sub))
        else:
            module_stmts.append(stmt)
    if module_stmts:
        visit_body(module_stmts, make_symbol_id(rel, name="<file>"))
    return out
