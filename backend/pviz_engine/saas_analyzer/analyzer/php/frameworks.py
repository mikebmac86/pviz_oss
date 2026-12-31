# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/php/frameworks.py
"""Laravel and Symfony framework adapters for the PHP bucket (fork patch 0050).

Source-only and bounded; the frameworks are never executed. Registrars must be proven: the
Route facade resolved by name resolution to Illuminate\\Support\\Facades\\Route (or the global
`Route` alias in a project whose composer.json requires laravel/framework); attributes resolved to
Symfony\\Component\\... classes. Unproven shapes are registrar_unproven diagnostics.

Laravel
  ROUTE_HANDLER   Route::{get,post,put,patch,delete,options,any,match} with a literal path and a
                  [Controller::class, 'method'] / Controller::class (invokable) / 'Controller@method'
                  handler; paths composed with enclosing group prefixes (call context); Route::
                  {resource,apiResource} conventional actions that the controller declares;
                  closures are registered with an UNRESOLVED target
  DI_PROVIDER     $this->app->{bind,singleton,scoped} / App::{bind,singleton} in service providers
  COMMAND_ENTRY   Illuminate\\Console\\Command subclasses (handle)
Symfony
  ROUTE_HANDLER   #[Route] on controller methods with the class-level #[Route] prefix
                  (path / methods / name, positional or named arguments)
  COMMAND_ENTRY   #[AsCommand] classes and Console\\Command subclasses (execute / __invoke)
  EVENT_SUBSCRIBER #[AsEventListener] (class or method level), EventSubscriberInterface implementers

Not modelled (documented): route chains after the registration call (->middleware(), ->name()),
Laravel middleware kernels / bootstrap configuration, route model binding, service container
closures, Symfony YAML / XML routing and service definitions (resource autowiring is reported as
detection evidence only), annotations in doc comments.
"""

from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

LANG = "php"
LARAVEL_ADAPTER = "laravel@1"
SYMFONY_ADAPTER = "symfony@1"
ROUTE_FACADE = "Illuminate\\Support\\Facades\\Route"
APP_FACADE = "Illuminate\\Support\\Facades\\App"
SERVICE_PROVIDER = "Illuminate\\Support\\ServiceProvider"
LARAVEL_COMMAND = "Illuminate\\Console\\Command"
VERBS = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE", "options": "OPTIONS",
         "any": "*"}
RESOURCE_ACTIONS = (("index", "GET", ""), ("create", "GET", "/create"), ("store", "POST", ""),
                    ("show", "GET", "/{id}"), ("edit", "GET", "/{id}/edit"), ("update", "PUT", "/{id}"),
                    ("destroy", "DELETE", "/{id}"))
SF_ROUTE = {"Symfony\\Component\\Routing\\Attribute\\Route", "Symfony\\Component\\Routing\\Annotation\\Route"}
SF_AS_COMMAND = "Symfony\\Component\\Console\\Attribute\\AsCommand"
SF_COMMAND = "Symfony\\Component\\Console\\Command\\Command"
SF_AS_LISTENER = "Symfony\\Component\\EventDispatcher\\Attribute\\AsEventListener"
SF_SUBSCRIBER = "Symfony\\Component\\EventDispatcher\\EventSubscriberInterface"

_STR = re.compile(r"""^(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\$]|\\.)*)")$""", re.S)
_CLASS = re.compile(r"^\\?([A-Za-z_][\w\\]*)::class$")
_PAIR = re.compile(r"""^\[\s*\\?([A-Za-z_][\w\\]*)::class\s*,\s*'(\w+)'\s*\]$""")


def _str(text: Optional[str]) -> Optional[str]:
    if text is None:
        return None
    m = _STR.match(text.strip())
    if not m:
        return None
    return (m.group(1) if m.group(1) is not None else m.group(2)).replace("\\'", "'").replace("\\\\", "\\")


def _named(args: List[str], name: str, position: Optional[int]) -> Optional[str]:
    """Attribute / call argument by `name:` or by position (positional arguments only)."""
    positional = [a for a in args if not re.match(r"^\w+\s*:\s", a)]
    for a in args:
        m = re.match(rf"^{name}\s*:\s*(.*)$", a, re.S)
        if m:
            return m.group(1).strip()
    if position is not None and position < len(positional):
        return positional[position]
    return None


def _str_list(text: Optional[str]) -> List[str]:
    if text is None:
        return []
    t = text.strip()
    if t.startswith("[") and t.endswith("]"):
        return [v for v in (_str(x) for x in re.split(r"\s*,\s*", t[1:-1].strip()) if x) if v]
    v = _str(t)
    return [v] if v else []


def _join(*parts: Optional[str]) -> str:
    segs = [p.strip("/") for p in parts if p and p.strip("/")]
    return "/" + "/".join(segs)


def _composer_requires(scan_root: Any) -> Dict[str, str]:
    try:
        data = json.loads((Path(scan_root) / "composer.json").read_text(encoding="utf-8"))
        req = {}
        for k in ("require", "require-dev"):
            req.update({str(n): str(v) for n, v in (data.get(k) or {}).items()})
        return req
    except (OSError, ValueError, AttributeError) as _exc:
        swallowed("analyzer/php/frameworks:_composer_requires", _exc)
        return {}


class _Ctx:
    def __init__(self, model: Any):
        self.m = model

    def sym(self, mid: str) -> str:
        return f"{self.m.method_file[mid]}#{mid}"

    def site_symbol(self, rel: str, caller: Optional[str]) -> str:
        return f"{rel}#{caller}" if caller and caller in self.m.method_file else f"{rel}#<file>"

    def type_symbol(self, tid: str) -> Optional[str]:
        files = self.m.type_files.get(tid)
        return f"{files[0]}#{tid}" if files else None

    def ext_lineage(self, tid: str) -> set:
        return {b for t in self.m.lineage(tid) for b in self.m.external_bases.get(t, [])}

    def method_target(self, cls: str, name: str) -> Dict[str, Any]:
        from analyzer_store import framework_facts as ff

        cls = cls.lstrip("\\")
        if cls not in self.m.type_kind:
            return {"status": ff.EXTERNAL, "target_kind": "callable", "external": f"{cls}::{name}"}
        ids, _inh = self.m._lookup(cls, name)
        if len(ids) == 1:
            return {"status": ff.EXACT, "symbol": self.sym(ids[0]), "target_kind": "callable"}
        if len(ids) > 1:
            return {"status": ff.AMBIGUOUS, "candidates": [self.sym(i) for i in ids], "target_kind": "callable"}
        return {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "target_kind": "callable"}


# ---------------------------------------------------------------------------------------------- Laravel

def laravel_adapter(model: Any, ctx: Mapping[str, Any]) -> Dict[str, List[Any]]:
    from analyzer.framework.imperative import route_join
    from analyzer_store import framework_facts as ff

    c = _Ctx(model)
    requires = _composer_requires(ctx.get("scan_root"))
    evidence: List[Dict[str, Any]] = []
    if "laravel/framework" in requires:
        evidence.append({"kind": "manifest", "file": "composer.json", "package": "laravel/framework",
                         "version_spec": requires["laravel/framework"]})
    facade_names = {ROUTE_FACADE} | ({"Route"} if evidence else set())
    regs: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    uses_illuminate = False

    def handler_target(text: Optional[str], caller: Optional[str]) -> Tuple[Dict[str, Any], str]:
        if text is None:
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "target_kind": "callable"}, "missing"
        t = text.strip()
        if t.startswith(("function", "fn", "static function", "static fn")):
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "target_kind": "callable"}, "closure"
        m = _PAIR.match(t)
        if m:
            return c.method_target(m.group(1), m.group(2)), "controller_action"
        m = _CLASS.match(t)
        if m:
            return c.method_target(m.group(1), "__invoke"), "invokable_controller"
        s = _str(t)
        if s and "@" in s:
            cls, meth = s.split("@", 1)
            return c.method_target(cls, meth), "controller_at_string"
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "target_kind": "callable"}, "expression"

    for rel in sorted(model.files):
        for t in model.files[rel].types:
            ext = c.ext_lineage(t["id"])
            if any(e.startswith("Illuminate\\") for e in ext):
                uses_illuminate = True
            if LARAVEL_COMMAND in ext:
                tgt = c.method_target(t["id"], "handle")
                if tgt["status"] == ff.EXACT:
                    regs.append(ff.make_registration(
                        framework="laravel", language=LANG, kind="COMMAND_ENTRY", mechanism="type_contract",
                        site={"file": rel, "caller_symbol": c.type_symbol(t["id"]), "registrar": "laravel:Command",
                              "line": t["line"]},
                        target=tgt, adapter=LARAVEL_ADAPTER, rule="laravel.console_command",
                        inputs=("php_parser.types",), attributes={"command": {"class": t["id"]}},
                        registrar_leaf="Command"))
        for call in model.files[rel].calls:
            args = call.get("args") or []
            rtype = call.get("receiver_type")
            site = {"file": rel, "caller_symbol": c.site_symbol(rel, call["caller"]), "line": call["line"]}
            name = call["name"]
            # ------------------------------------------------ routes
            if call["receiver_kind"] == "class" and rtype in facade_names | {"Route"}:
                verb = VERBS.get(name)
                if rtype not in facade_names:
                    if name in VERBS or name in ("match", "resource", "apiResource"):
                        diags.append(ff.registrar_unproven_row(framework="laravel", language=LANG, kind="ROUTE_HANDLER",
                                                               site=site, raw=f"Route::{name}",
                                                               rule="laravel.route.unbound_facade"))
                    continue
                uses_illuminate = True
                prefixes = [lbl.split(":", 1)[1] for lbl in call.get("context") or [] if lbl.startswith("prefix:")]
                middleware = [lbl.split(":", 1)[1] for lbl in call.get("context") or [] if lbl.startswith("middleware:")]
                controller_ctx = [lbl.split(":", 1)[1] for lbl in call.get("context") or [] if lbl.startswith("controller:")]
                prefix_exact = all(p != "?" for p in prefixes)
                if name == "match" and len(args) >= 3:
                    methods = [m.upper() for m in _str_list(args[0])] or ["*"]
                    path_arg, handler = args[1], args[2]
                elif verb is not None and len(args) >= 1:
                    methods, path_arg, handler = [verb], args[0], (args[1] if len(args) > 1 else None)
                elif name in ("resource", "apiResource") and len(args) >= 2:
                    base = _str(args[0])
                    m = _CLASS.match(args[1].strip())
                    if base is None or m is None:
                        continue
                    cls = m.group(1)
                    for action, method, suffix in RESOURCE_ACTIONS:
                        if name == "apiResource" and action in ("create", "edit"):
                            continue
                        tgt = c.method_target(cls, action)
                        if tgt["status"] != ff.EXACT:
                            continue
                        path = _join(*prefixes, base) + suffix
                        regs.append(ff.make_registration(
                            framework="laravel", language=LANG, kind="ROUTE_HANDLER", mechanism="dsl_call",
                            site={**site, "registrar": f"laravel:Route::{name}"}, target=tgt,
                            adapter=LARAVEL_ADAPTER, rule="laravel.route.resource", inputs=("php_parser.calls",),
                            attributes={"route": {"protocol": "http", "method": method, "path": path,
                                                  "path_status": ff.EXACT if prefix_exact else ff.PARTIAL,
                                                  "join": route_join(method, path, prefix_exact),
                                                  "middleware": middleware, "resource_action": action}},
                            registrar_leaf=f"Route::{name}"))
                    continue
                else:
                    continue
                path_lit = _str(path_arg)
                if handler is not None and controller_ctx and _str(handler) is not None and "@" not in (_str(handler) or "@"):
                    handler = f"[{controller_ctx[-1]}::class, {handler}]"   # Route::controller(X::class)->group(...)
                tgt, form = handler_target(handler, call["caller"])
                exact = path_lit is not None and prefix_exact
                path = _join(*prefixes, path_lit) if path_lit is not None else _join(*prefixes, "{?}")
                for method in methods:
                    regs.append(ff.make_registration(
                        framework="laravel", language=LANG, kind="ROUTE_HANDLER", mechanism="dsl_call",
                        site={**site, "registrar": f"laravel:Route::{name}"}, target=tgt,
                        adapter=LARAVEL_ADAPTER, rule="laravel.route", inputs=("php_parser.calls",),
                        attributes={"route": {"protocol": "http", "method": method, "path": path,
                                              "path_status": ff.EXACT if exact else (ff.PARTIAL if path_lit else ff.UNRESOLVED),
                                              "join": route_join(method, path, exact), "middleware": middleware},
                                    "handler": form},
                        registrar_leaf=f"Route::{name}"))
            # ------------------------------------------------ container bindings
            elif name in ("bind", "singleton", "scoped") and args and (
                    (call["receiver_kind"] == "expression" and (call.get("receiver") or "") == "$this->app")
                    or (call["receiver_kind"] == "class" and rtype == APP_FACADE)):
                owner = model.method_owner.get(call["caller"]) if call["caller"] else None
                if call["receiver_kind"] == "expression" and not (owner and SERVICE_PROVIDER in c.ext_lineage(owner)):
                    continue
                abstract = _CLASS.match(args[0].strip())
                concrete_text = args[1].strip() if len(args) > 1 else args[0].strip()
                concrete = _CLASS.match(concrete_text)
                if concrete is None:
                    tgt = {"status": ff.UNRESOLVED, "reason": "unsupported_form", "target_kind": "type"}
                else:
                    ts = c.type_symbol(concrete.group(1))
                    tgt = ({"status": ff.EXACT, "symbol": ts, "target_kind": "type"} if ts
                           else {"status": ff.EXTERNAL, "target_kind": "type", "external": concrete.group(1)})
                uses_illuminate = True
                regs.append(ff.make_registration(
                    framework="laravel", language=LANG, kind="DI_PROVIDER", mechanism="imperative_call",
                    site={**site, "registrar": f"laravel:container::{name}"}, target=tgt,
                    adapter=LARAVEL_ADAPTER, rule="laravel.container_binding", inputs=("php_parser.calls",),
                    attributes={"di": {"lifetime": {"bind": "transient", "singleton": "singleton", "scoped": "scoped"}[name],
                                       "service": abstract.group(1) if abstract else None,
                                       "implementation": concrete.group(1) if concrete else None}},
                    registrar_leaf=name))

    if uses_illuminate and not evidence:
        evidence.append({"kind": "import", "detail": "Illuminate\\* symbols"})
    detections = [ff.make_detection(framework="laravel", family="php.mvc", language=LANG, scope=".", status=ff.EXACT,
                                    evidence=evidence)] if evidence and (uses_illuminate or regs) else []
    return {"detections": detections, "registrations": regs, "diagnostics": diags}


# ---------------------------------------------------------------------------------------------- Symfony

def symfony_adapter(model: Any, ctx: Mapping[str, Any]) -> Dict[str, List[Any]]:
    from analyzer.framework.imperative import route_join
    from analyzer_store import framework_facts as ff

    c = _Ctx(model)
    requires = _composer_requires(ctx.get("scan_root"))
    evidence: List[Dict[str, Any]] = [{"kind": "manifest", "file": "composer.json", "package": p, "version_spec": v}
                                      for p, v in sorted(requires.items())
                                      if p in ("symfony/framework-bundle", "symfony/routing", "symfony/console")]
    regs: List[Dict[str, Any]] = []
    used = False
    for rel in sorted(model.files):
        f = model.files[rel]
        by_owner: Dict[str, List[Dict[str, Any]]] = {}
        for m in f.methods:
            if m["owner"]:
                by_owner.setdefault(m["owner"], []).append(m)
        for t in f.types:
            attrs = {a["name"]: a for a in t["attributes"]}
            ext = c.ext_lineage(t["id"])
            tsym = c.type_symbol(t["id"])
            # routes
            class_route = next((a for n, a in attrs.items() if n in SF_ROUTE), None)
            prefix = _str(_named(class_route["args"], "path", 0)) if class_route else None
            for m in by_owner.get(t["id"], []):
                for a in m["attributes"]:
                    if a["name"] not in SF_ROUTE:
                        continue
                    used = True
                    path_lit = _str(_named(a["args"], "path", 0))
                    methods = [x.upper() for x in _str_list(_named(a["args"], "methods", None))] or ["*"]
                    exact = path_lit is not None and (class_route is None or prefix is not None)
                    path = _join(prefix, path_lit if path_lit is not None else "{?}")
                    name = _str(_named(a["args"], "name", None))
                    cname = _str(_named(class_route["args"], "name", None)) if class_route else None
                    for method in methods:
                        regs.append(ff.make_registration(
                            framework="symfony", language=LANG, kind="ROUTE_HANDLER", mechanism="annotation",
                            site={"file": rel, "caller_symbol": c.sym(m["id"]), "registrar": "symfony:#[Route]",
                                  "line": m["line"]},
                            target={"status": ff.EXACT, "symbol": c.sym(m["id"]), "target_kind": "callable"},
                            adapter=SYMFONY_ADAPTER, rule="symfony.route_attribute", inputs=("php_parser.attributes",),
                            attributes={"route": {"protocol": "http", "method": method, "path": path,
                                                  "path_status": ff.EXACT if exact else ff.PARTIAL,
                                                  "join": route_join(method, path, exact),
                                                  **({"name": (cname or "") + name} if name else {})}},
                            registrar_leaf="Route"))
                    for la in m["attributes"]:
                        if la["name"] == SF_AS_LISTENER:
                            used = True
                            regs.append(ff.make_registration(
                                framework="symfony", language=LANG, kind="EVENT_SUBSCRIBER", mechanism="annotation",
                                site={"file": rel, "caller_symbol": c.sym(m["id"]), "registrar": "symfony:#[AsEventListener]",
                                      "line": m["line"]},
                                target={"status": ff.EXACT, "symbol": c.sym(m["id"]), "target_kind": "callable"},
                                adapter=SYMFONY_ADAPTER, rule="symfony.as_event_listener.method",
                                inputs=("php_parser.attributes",),
                                attributes={"event": {"event": _named(la["args"], "event", 0) or "?"}},
                                registrar_leaf="AsEventListener"))
            # commands
            if SF_AS_COMMAND in attrs or SF_COMMAND in ext:
                used = True
                tgt = c.method_target(t["id"], "execute")
                if tgt["status"] != ff.EXACT:
                    tgt = c.method_target(t["id"], "__invoke")
                if tgt["status"] == ff.EXACT:
                    a = attrs.get(SF_AS_COMMAND)
                    regs.append(ff.make_registration(
                        framework="symfony", language=LANG, kind="COMMAND_ENTRY",
                        mechanism="annotation" if a else "type_contract",
                        site={"file": rel, "caller_symbol": tsym, "registrar": "symfony:#[AsCommand]" if a else "symfony:Command",
                              "line": t["line"]},
                        target=tgt, adapter=SYMFONY_ADAPTER, rule="symfony.console_command",
                        inputs=("php_parser.attributes",),
                        attributes={"command": {"name": _str(_named(a["args"], "name", 0)) if a else None, "class": t["id"]}},
                        registrar_leaf="AsCommand" if a else "Command"))
            # class-level event listeners and subscribers
            if SF_AS_LISTENER in attrs:
                used = True
                a = attrs[SF_AS_LISTENER]
                meth = _str(_named(a["args"], "method", None)) or "__invoke"
                tgt = c.method_target(t["id"], meth)
                regs.append(ff.make_registration(
                    framework="symfony", language=LANG, kind="EVENT_SUBSCRIBER", mechanism="annotation",
                    site={"file": rel, "caller_symbol": tsym, "registrar": "symfony:#[AsEventListener]", "line": t["line"]},
                    target=tgt, adapter=SYMFONY_ADAPTER, rule="symfony.as_event_listener.class",
                    inputs=("php_parser.attributes",),
                    attributes={"event": {"event": _named(a["args"], "event", 0) or "?"}}, registrar_leaf="AsEventListener"))
            if SF_SUBSCRIBER in ext and tsym:
                used = True
                regs.append(ff.make_registration(
                    framework="symfony", language=LANG, kind="EVENT_SUBSCRIBER", mechanism="type_contract",
                    site={"file": rel, "caller_symbol": tsym, "registrar": "symfony:EventSubscriberInterface",
                          "line": t["line"]},
                    target={"status": ff.EXACT, "symbol": tsym, "target_kind": "type"},
                    adapter=SYMFONY_ADAPTER, rule="symfony.event_subscriber_interface", inputs=("php_parser.types",),
                    attributes={"event": {"via": "getSubscribedEvents"}}, registrar_leaf="EventSubscriberInterface"))
    root = Path(ctx.get("scan_root") or ".")
    if (root / "config" / "services.yaml").is_file():
        evidence.append({"kind": "config", "file": "config/services.yaml", "detail": "service container configuration (not modelled)"})
    detections = []
    if used or [e for e in evidence if e["kind"] == "manifest"]:
        if not evidence:
            evidence.append({"kind": "import", "detail": "Symfony\\* attributes"})
        detections.append(ff.make_detection(framework="symfony", family="php.mvc", language=LANG, scope=".",
                                            status=ff.EXACT, evidence=evidence))
    return {"detections": detections, "registrations": regs}
