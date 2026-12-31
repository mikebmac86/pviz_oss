# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/python_adapters.py
"""
Python reference adapters (FW-04, pass F01): Flask, FastAPI, Starlette,
Celery, Django signals and pytest fixtures re-expressed as framework facts.

Registrar proof is the import-resolved identity of the decorator: the
decorator's receiver is a module-level name bound by `x = Flask(...)` /
`FastAPI()` / `APIRouter()` / `Blueprint(...)` / `Celery(...)` /
`Starlette()` whose constructor resolves through the file's imports, or the
decorator itself resolves to `celery.shared_task`, `django.dispatch.receiver`
or `pytest.fixture`. A decorator that only matches the legacy LEAF tables of
analyzer/dead_code.py (`@fake.route`, an unimported `@task`) is a
`registrar_unproven` diagnostics row.

Targets are the decorated declaration's call-graph id (`<file>#f`,
`<file>#C.m`). Route records carry the SAME join key as the file-level
crosstalk candidates (analyzer/extract_crosstalk.py is called on the same
decorator node), so route facts and crosstalk join exactly.

Liveness: every record is `legacy_leaf`: dead code keeps crediting these
declarations through the unchanged decorator-leaf path (byte parity with
the pre-F01 reports); the facts add identity, registrar and route.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import ast
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer_store import framework_facts as ff

ADAPTER = "python_reference@1"

# constructor fq -> (framework, object kind)
_CONSTRUCTORS = {
    "flask.Flask": ("flask", "app"),
    "flask.app.Flask": ("flask", "app"),
    "flask.Blueprint": ("flask", "blueprint"),
    "flask.blueprints.Blueprint": ("flask", "blueprint"),
    "fastapi.FastAPI": ("fastapi", "app"),
    "fastapi.applications.FastAPI": ("fastapi", "app"),
    "fastapi.APIRouter": ("fastapi", "router"),
    "fastapi.routing.APIRouter": ("fastapi", "router"),
    "starlette.applications.Starlette": ("starlette", "app"),
    "celery.Celery": ("celery", "app"),
}
_HTTP = ("get", "post", "put", "delete", "patch", "head", "options", "trace")
# (framework, object kind) -> {decorator method: (kind, registrar class)}
_METHODS: Dict[Tuple[str, str], Dict[str, str]] = {
    ("flask", "app"): {**{m: "ROUTE_HANDLER" for m in _HTTP[:5]}, "route": "ROUTE_HANDLER"},
    ("flask", "blueprint"): {**{m: "ROUTE_HANDLER" for m in _HTTP[:5]}, "route": "ROUTE_HANDLER"},
    ("fastapi", "app"): {**{m: "ROUTE_HANDLER" for m in _HTTP}, "api_route": "ROUTE_HANDLER", "websocket": "ROUTE_HANDLER"},
    ("fastapi", "router"): {**{m: "ROUTE_HANDLER" for m in _HTTP}, "api_route": "ROUTE_HANDLER", "websocket": "ROUTE_HANDLER"},
    ("starlette", "app"): {"route": "ROUTE_HANDLER", "websocket_route": "ROUTE_HANDLER"},
    ("celery", "app"): {"task": "SCHEDULED_ENTRY"},
}
_CLASS_NAMES = {
    ("flask", "app"): "flask.Flask", ("flask", "blueprint"): "flask.Blueprint",
    ("fastapi", "app"): "fastapi.FastAPI", ("fastapi", "router"): "fastapi.APIRouter",
    ("starlette", "app"): "starlette.applications.Starlette", ("celery", "app"): "celery.Celery",
}
# decorator function fq -> (framework, kind)
_FUNCTIONS = {
    "celery.shared_task": ("celery", "SCHEDULED_ENTRY"),
    "django.dispatch.receiver": ("django", "EVENT_SUBSCRIBER"),
    "django.dispatch.dispatcher.receiver": ("django", "EVENT_SUBSCRIBER"),
    "pytest.fixture": ("pytest", "DI_PROVIDER"),
}

# The legacy leaf tables (analyzer/dead_code.py) - only to report unproven
# registrar shapes; never used to emit a registration.
_LEGACY_ROUTE = {"route", "get", "post", "put", "delete", "patch", "websocket", "api_route", "head", "options"}
_LEGACY_TASK = {"task", "shared_task", "periodic_task"}
_LEGACY_SIGNAL = {"receiver"}


def _attr_chain(node: ast.AST) -> Optional[List[str]]:
    parts: List[str] = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return list(reversed(parts))
    return None


class _Bindings:
    """Module-level names -> imported fq (`Flask` -> flask.Flask, `fl` ->
    flask) and framework objects (`app` -> ("flask", "app"))."""

    def __init__(self, tree: ast.Module) -> None:
        self.imports: Dict[str, str] = {}
        self.objects: Dict[str, Tuple[str, str]] = {}
        self.rebound: set = set()
        for stmt in tree.body:
            self._visit(stmt)

    def _visit(self, stmt: ast.stmt) -> None:
        if isinstance(stmt, ast.Import):
            for a in stmt.names:
                if a.asname:
                    self.imports[a.asname] = a.name
                else:
                    top = a.name.split(".", 1)[0]
                    self.imports[top] = top
        elif isinstance(stmt, ast.ImportFrom) and not stmt.level and stmt.module:
            for a in stmt.names:
                if a.name != "*":
                    self.imports[a.asname or a.name] = f"{stmt.module}.{a.name}"
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            value = stmt.value
            names = [t.id for t in targets if isinstance(t, ast.Name)]
            obj = self._constructed(value) if value is not None else None
            for n in names:
                if n in self.objects or n in self.rebound:
                    # A second module-level binding: the object is no longer
                    # a single proven instance.
                    self.objects.pop(n, None)
                    self.rebound.add(n)
                    continue
                if obj is not None:
                    self.objects[n] = obj
                else:
                    self.rebound.add(n)
        elif isinstance(stmt, (ast.If, ast.Try)):
            for sub in getattr(stmt, "body", []) + getattr(stmt, "orelse", []) + getattr(stmt, "finalbody", []):
                if isinstance(sub, (ast.Import, ast.ImportFrom)):
                    self._visit(sub)

    def resolve(self, chain: Sequence[str]) -> Optional[str]:
        if not chain:
            return None
        head = self.imports.get(chain[0])
        if head is None:
            return None
        return ".".join([head] + list(chain[1:]))

    def _constructed(self, value: ast.AST) -> Optional[Tuple[str, str]]:
        if not isinstance(value, ast.Call):
            return None
        chain = _attr_chain(value.func)
        fq = self.resolve(chain) if chain else None
        return _CONSTRUCTORS.get(fq or "")


def _route_attrs(source: str, dec: ast.AST, method_attr: str, framework: str) -> List[Dict[str, Any]]:
    """Route attribute payloads, one per HTTP method, with the crosstalk
    join keys of the same decorator node."""
    from analyzer.extract_crosstalk import _emit_fastapi_route, _emit_flask_route

    if not isinstance(dec, ast.Call):
        return [{"route": {"protocol": "http", "path_status": ff.UNRESOLVED}}]
    path_node = dec.args[0] if dec.args else None
    literal = path_node.value if isinstance(path_node, ast.Constant) and isinstance(path_node.value, str) else None
    cands: List[Mapping[str, Any]] = []
    if method_attr.lower() in _HTTP[:5]:
        c = _emit_fastapi_route(source=source, dec_call=dec, method=method_attr.upper())
        cands = [c] if c else []
    elif method_attr == "route":
        cands = _emit_flask_route(source=source, dec_call=dec)
    out: List[Dict[str, Any]] = []
    for c in cands:
        meta = c.get("meta") or {}
        out.append({"route": {
            "protocol": "http", "method": meta.get("method"), "path": meta.get("path"),
            "path_status": ff.EXACT, "join": c.get("join"),
        }})
    if not out:
        route: Dict[str, Any] = {"protocol": "websocket" if "websocket" in method_attr else "http"}
        if method_attr.lower() in _HTTP:
            route["method"] = method_attr.upper()
        if literal is not None:
            route["path"] = literal
            route["path_status"] = ff.EXACT
        else:
            route["path_status"] = ff.UNRESOLVED
        out.append({"route": route})
    return out


def _legacy_category(name: str) -> Optional[str]:
    leaf = name.rsplit(".", 1)[-1].lower()
    if "." in name and leaf in _LEGACY_ROUTE:
        return "ROUTE_HANDLER"
    if leaf in _LEGACY_TASK:
        return "SCHEDULED_ENTRY"
    if leaf in _LEGACY_SIGNAL:
        return "EVENT_SUBSCRIBER"
    if "fixture" in name.lower():
        return "DI_PROVIDER"
    return None


def _celery_keys(file_id: str, qualified: str, dec: ast.AST) -> List[str]:
    """2026-12-02: a Celery task's job keys; `name=` of the decorator call (a literal) replaces the default name."""
    from analyzer.framework.queues import celery_job_keys

    name = None
    if isinstance(dec, ast.Call):
        for kw in dec.keywords:
            if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                name = kw.value.value
    return celery_job_keys(file_id, qualified, name)


def python_file_registrations(file_id: str, source: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    try:
        tree = ast.parse(source)
    except Exception as _exc:
        swallowed("analyzer/framework/python_adapters:python_file_registrations", _exc)
        return [], []
    b = _Bindings(tree)
    regs: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []

    def handle(fn: ast.AST, qualified: str) -> None:
        symbol = f"{file_id}#{qualified}"
        for dec in getattr(fn, "decorator_list", None) or ():
            func = dec.func if isinstance(dec, ast.Call) else dec
            chain = _attr_chain(func)
            if not chain:
                continue
            line = getattr(dec, "lineno", None)
            emitted = False
            if len(chain) == 2 and chain[0] in b.objects:
                fw, okind = b.objects[chain[0]]
                kind = _METHODS.get((fw, okind), {}).get(chain[1])
                if kind:
                    registrar = f"{_CLASS_NAMES[(fw, okind)]}.{chain[1]}"
                    attr_sets = _route_attrs(source, dec, chain[1], fw) if kind == "ROUTE_HANDLER" else [{}]
                    if fw == "celery":
                        # 2026-12-02: the job keys `.delay` / `send_task` producers join (analyzer/framework/queues.py)
                        attr_sets = [{"job": {"system": "celery", "keys": _celery_keys(file_id, qualified, dec)}}]
                    for attrs in attr_sets:
                        if okind in ("blueprint", "router"):
                            attrs.setdefault("route", {})["mount_status"] = ff.UNRESOLVED
                        regs.append(ff.make_registration(
                            framework=fw, language="python", kind=kind, mechanism="decorator",
                            site={"file": file_id, "line": line, "caller_symbol": symbol,
                                  "registrar": registrar, "receiver": chain[0]},
                            target={"status": ff.EXACT, "symbol": symbol, "target_kind": "callable"},
                            adapter=ADAPTER, rule=f"python.{fw}.{okind}_decorator",
                            inputs=["python.ast.decorators", "python.import_bindings"],
                            attributes=attrs, registrar_leaf=chain[1], liveness="legacy_leaf",
                        ))
                    emitted = True
            if not emitted:
                fq = b.resolve(chain)
                hit = _FUNCTIONS.get(fq or "")
                if hit:
                    fw, kind = hit
                    attrs: Dict[str, Any] = {}
                    if fw == "celery":
                        attrs = {"job": {"system": "celery", "keys": _celery_keys(file_id, qualified, dec)}}
                    if kind == "DI_PROVIDER":
                        attrs = {"provider": {"provides": qualified.rsplit(".", 1)[-1], "provides_status": ff.EXACT}}
                    regs.append(ff.make_registration(
                        framework=fw, language="python", kind=kind, mechanism="decorator",
                        site={"file": file_id, "line": line, "caller_symbol": symbol, "registrar": fq},
                        target={"status": ff.EXACT, "symbol": symbol, "target_kind": "callable"},
                        adapter=ADAPTER, rule=f"python.{fw}.{fq.rsplit('.', 1)[-1]}",
                        inputs=["python.ast.decorators", "python.import_bindings"],
                        attributes=attrs, registrar_leaf=fq.rsplit(".", 1)[-1], liveness="legacy_leaf",
                    ))
                    emitted = True
            if not emitted:
                name = ".".join(chain)
                cat = _legacy_category(name)
                if cat:
                    diags.append(ff.registrar_unproven_row(
                        framework="python_decorator_leaf", language="python", kind=cat,
                        site={"file": file_id, "line": line, "caller_symbol": symbol, "registrar": name},
                        raw=f"@{name}", rule="python.legacy_leaf_shape",
                    ))

    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            handle(stmt, stmt.name)
        elif isinstance(stmt, ast.ClassDef):
            for sub in stmt.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    handle(sub, f"{stmt.name}.{sub.name}")
    return regs, diags
