# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/go_adapter.py
"""
Go imperative route adapters (FW-12, campaign PVIZ-FRAMEWORK-20261020,
pass F02): net/http (1.22 method patterns), Gin, Echo, Chi, Fiber,
Gorilla/mux and Beego `web.Router`.

Registrar proof: the call's own `external_symbol` from the Go call graph
(go/types FullName spelling, provided offline by go_external_symbols from
GOROOT / vendor / module cache), or -- for a receiver statically typed as a
framework INTERFACE (`chi.Router`, `fiber.Router`) -- the interface method
`(<path>.<Iface>).<M>` from the resolver's `go_external_interface_method_
dispatch` owner. A same-named method of an application type (a local `GET`)
resolves internally and is never a registrar; an unknown receiver is a
`registrar_unproven` diagnostics row only.

Handler identity (FW-08): each callable argument is resolved by the Go call
resolver itself (`build_go_call_graph(calls_override=...)`): a function value
`h` / `pkg.H` as the bare / package-qualified call it would be, a method
value `x.M` through its `method_value` receiver binding (goextract), a
function literal as its `<closure#N>` identity, `http.HandlerFunc(f)` /
`gin.WrapF(f)` through the wrapped argument, `&T{}` (an http.Handler value)
as `T.ServeHTTP` through a typed receiver binding. Interface dispatch is
AMBIGUOUS over the interface's satisfiers; anything computed (a map lookup,
a parameter, a factory result) is UNRESOLVED.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework.imperative import Arg, Engine, Rule, Site
from analyzer_store import framework_facts as ff

ADAPTER = "go.imperative@1"

_HTTP_VERBS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "CONNECT", "TRACE")

GIN = "github.com/gin-gonic/gin"
ECHO = "github.com/labstack/echo/v4"
CHI = "github.com/go-chi/chi/v5"
FIBER = "github.com/gofiber/fiber/v2"
MUX = "github.com/gorilla/mux"
BEEGO = "github.com/beego/beego/v2/server/web"


def _rules() -> Dict[str, Rule]:
    r: Dict[str, Rule] = {}
    # net/http (stdlib): Go 1.22 patterns carry the method.
    for owner in ("net/http", "(*net/http.ServeMux)"):
        for leaf in ("HandleFunc", "Handle"):
            key = f"{owner}.{leaf}"
            r[key] = Rule("net_http", "route", method="*", path_arg=0, handler="1", method_from_pattern=True,
                          rule=f"net_http.{leaf}")
    r["net/http.NewServeMux"] = Rule("net_http", "root", returns="mux", rule="net_http.NewServeMux")
    # Gin: Engine embeds RouterGroup; promoted methods name the declaring type.
    for v in _HTTP_VERBS[:7]:
        r[f"(*{GIN}.RouterGroup).{v}"] = Rule("gin", "route", method=v, path_arg=0, rule=f"gin.{v}")
    r[f"(*{GIN}.RouterGroup).Any"] = Rule("gin", "route", method="*", path_arg=0, rule="gin.Any")
    r[f"(*{GIN}.RouterGroup).Handle"] = Rule("gin", "route", method_arg=0, path_arg=1, rule="gin.Handle")
    r[f"(*{GIN}.RouterGroup).Group"] = Rule("gin", "scope", prefix_arg=0, rule="gin.Group", mw_from=1)
    # FW-22 (pass F05): middleware (Engine embeds RouterGroup)
    r[f"(*{GIN}.RouterGroup).Use"] = Rule("gin", "middleware", rule="gin.Use")
    r[f"{GIN}.Default"] = Rule("gin", "root", rule="gin.Default")
    r[f"{GIN}.New"] = Rule("gin", "root", rule="gin.New")
    # Echo: *Echo and *Group.
    for owner in ("Echo", "Group"):
        for v in _HTTP_VERBS:
            r[f"(*{ECHO}.{owner}).{v}"] = Rule("echo", "route", method=v, path_arg=0, handler="1", rule=f"echo.{v}",
                                               route_mw="after")
        r[f"(*{ECHO}.{owner}).Any"] = Rule("echo", "route", method="*", path_arg=0, handler="1", rule="echo.Any",
                                           route_mw="after")
        r[f"(*{ECHO}.{owner}).Add"] = Rule("echo", "route", method_arg=0, path_arg=1, handler="2", rule="echo.Add",
                                           route_mw="after")
        r[f"(*{ECHO}.{owner}).Group"] = Rule("echo", "scope", prefix_arg=0, rule="echo.Group", mw_from=1)
        r[f"(*{ECHO}.{owner}).Use"] = Rule("echo", "middleware", rule="echo.Use")
    r[f"(*{ECHO}.Echo).Pre"] = Rule("echo", "middleware", mw_phase="pre_router", rule="echo.Pre")
    r[f"{ECHO}.New"] = Rule("echo", "root", rule="echo.New")
    # Chi: *Mux and the chi.Router interface (callback receivers).
    for owner in (f"(*{CHI}.Mux)", f"({CHI}.Router)"):
        for v in _HTTP_VERBS:
            r[f"{owner}.{v.capitalize()}"] = Rule("chi", "route", method=v, path_arg=0, handler="1", rule=f"chi.{v.capitalize()}")
        r[f"{owner}.HandleFunc"] = Rule("chi", "route", method="*", path_arg=0, handler="1", rule="chi.HandleFunc")
        r[f"{owner}.Handle"] = Rule("chi", "route", method="*", path_arg=0, handler="1", rule="chi.Handle")
        r[f"{owner}.Method"] = Rule("chi", "route", method_arg=0, path_arg=1, handler="2", rule="chi.Method")
        r[f"{owner}.MethodFunc"] = Rule("chi", "route", method_arg=0, path_arg=1, handler="2", rule="chi.MethodFunc")
        r[f"{owner}.Route"] = Rule("chi", "scope", prefix_arg=0, callback_arg=1, rule="chi.Route")
        r[f"{owner}.Group"] = Rule("chi", "scope", callback_arg=0, rule="chi.Group")
        r[f"{owner}.Mount"] = Rule("chi", "mount", prefix_arg=0, value_arg=1, rule="chi.Mount")
        r[f"{owner}.Use"] = Rule("chi", "middleware", rule="chi.Use")
        r[f"{owner}.With"] = Rule("chi", "middleware", returns="same", mw_new_scope=True, rule="chi.With")
    r[f"{CHI}.NewRouter"] = Rule("chi", "root", rule="chi.NewRouter")
    r[f"{CHI}.NewMux"] = Rule("chi", "root", rule="chi.NewMux")
    # Fiber: *App and the fiber.Router interface (groups).
    for owner in (f"(*{FIBER}.App)", f"({FIBER}.Router)", f"(*{FIBER}.Group)"):
        for v in _HTTP_VERBS:
            r[f"{owner}.{v.capitalize()}"] = Rule("fiber", "route", method=v, path_arg=0, rule=f"fiber.{v.capitalize()}")
        r[f"{owner}.All"] = Rule("fiber", "route", method="*", path_arg=0, rule="fiber.All")
        r[f"{owner}.Add"] = Rule("fiber", "route", method_arg=0, path_arg=1, rule="fiber.Add")
        r[f"{owner}.Group"] = Rule("fiber", "scope", prefix_arg=0, rule="fiber.Group", mw_from=1)
        r[f"{owner}.Use"] = Rule("fiber", "middleware", matcher_arg=0, matcher_optional=True, rule="fiber.Use")
        r[f"{owner}.Route"] = Rule("fiber", "scope", prefix_arg=0, callback_arg=1, rule="fiber.Route")
    r[f"{FIBER}.New"] = Rule("fiber", "root", rule="fiber.New")
    # Gorilla/mux: HandleFunc returns *Route; `.Methods(..)` narrows it.
    r[f"(*{MUX}.Router).HandleFunc"] = Rule("gorilla_mux", "route", method="*", path_arg=0, handler="1", rule="mux.HandleFunc")
    r[f"(*{MUX}.Router).Handle"] = Rule("gorilla_mux", "route", method="*", path_arg=0, handler="1", rule="mux.Handle")
    r[f"(*{MUX}.Route).Methods"] = Rule("gorilla_mux", "route_method", rule="mux.Methods")
    r[f"(*{MUX}.Router).PathPrefix"] = Rule("gorilla_mux", "scope", prefix_arg=0, rule="mux.PathPrefix")
    r[f"(*{MUX}.Route).Subrouter"] = Rule("gorilla_mux", "scope", rule="mux.Subrouter")
    r[f"(*{MUX}.Router).Use"] = Rule("gorilla_mux", "middleware", rule="mux.Use")
    r[f"{MUX}.NewRouter"] = Rule("gorilla_mux", "root", rule="mux.NewRouter")
    # Beego: web.Router(path, &Ctrl{}, "get:Method") -- controller method by mapping string.
    r[f"{BEEGO}.Router"] = Rule("beego", "route", method="*", path_arg=0, handler="1", rule="beego.Router")
    return r


RULES = _rules()

# net/http's method constants as source spells them with the package's own name (an alias is not followed)
_NET_HTTP_METHOD_CONSTANTS = {f"http.Method{m.capitalize()}": m for m in
                              ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "CONNECT", "OPTIONS", "TRACE")}

_REGISTRAR_LEAVES = {
    "gin": ("GET", "POST", "PUT", "PATCH", "DELETE", "Any", "Handle", "Group"),
    "echo": ("GET", "POST", "PUT", "PATCH", "DELETE", "Any", "Add", "Group"),
    "chi": ("Get", "Post", "Put", "Patch", "Delete", "HandleFunc", "Handle", "Route", "Mount", "Method"),
    "fiber": ("Get", "Post", "Put", "Patch", "Delete", "All", "Group"),
    "gorilla_mux": ("HandleFunc", "PathPrefix"),
}

# FW-18 (pass F03): Fx / Wire DI registrars (analyzer/framework/go_di.py).
FX = "go.uber.org/fx"
WIRE = "github.com/google/wire"
DI_REGISTRARS = {
    f"{FX}.Provide": "provide", f"{FX}.Invoke": "invoke", f"({FX}.Lifecycle).Append": "lifecycle",
    f"{WIRE}.NewSet": "provide", f"{WIRE}.Build": "build",
}

# Handler adapters: the registered handler is the wrapped argument.
_WRAPPERS = {
    ("net/http", "HandlerFunc"),
    (GIN, "WrapF"), (GIN, "WrapH"),
    (ECHO, "WrapHandler"),
}
# Types whose `&T{}` / `T{}` handler value is dispatched through ServeHTTP.
_SERVE_HTTP_RULES = {"net_http", "chi", "gorilla_mux"}


def _caller_symbol(rel: str, rec: Mapping[str, Any]) -> Tuple[str, str]:
    from analyzer_store.call_graph_types import make_symbol_id

    recv = str(rec.get("caller_recv") or "")
    named = make_symbol_id(rel, qualifier_chain=[recv] if recv else [], name=str(rec.get("caller_name") or ""))
    closure = str(rec.get("closure") or "")
    return (f"{named}.{closure}" if closure else named), named


def _is_default_serve_mux(receiver: str, imports: Mapping[str, str]) -> bool:
    """`<q>.DefaultServeMux` with `q` the file's import of net/http."""
    head, dot, tail = receiver.partition(".")
    return bool(dot) and tail == "DefaultServeMux" and imports.get(head) == "net/http"


def _registrar_of(rc: Any) -> Optional[str]:
    if rc is None:
        return None
    ext = getattr(rc, "external_symbol", None)
    if getattr(rc, "status", None) == "EXTERNAL" and ext:
        return str(ext)
    owner = str(getattr(rc, "dispatch_owner", "") or "")
    if getattr(rc, "reason", "") == "go_external_interface_method_dispatch" and owner.startswith("ext:"):
        return f"({owner[4:]}).{getattr(rc, 'callee_name', '')}"
    return None


class _GoFacts:
    def __init__(self, *, idx: Any, bp: Any, repo_root: Path) -> None:
        from analyzer.go.go_call_graph import _iter_go_files

        self.files: Dict[str, Any] = {}
        for fe in _iter_go_files(idx):
            rel = str(getattr(fe, "file", "") or "")
            if not rel:
                continue
            try:
                gp = bp.get((Path(repo_root) / rel).resolve(strict=False))
            except Exception as _exc:
                swallowed("analyzer/framework/go_adapter:__init__", _exc)
                gp = None
            if gp is None or str(getattr(gp, "parse_status", "") or "") == "error":
                continue
            self.files[rel] = gp
        self.imports: Dict[str, Dict[str, str]] = {}
        from analyzer.go.go_canonical import normalize_import_spec
        from analyzer.go.go_package_identity import default_import_qualifiers

        for rel, gp in self.files.items():
            q: Dict[str, str] = {}
            for imp in getattr(gp, "imports", None) or ():
                if not isinstance(imp, Mapping):
                    continue
                spec = normalize_import_spec(str(imp.get("path") or ""))
                alias = str(imp.get("name") or "").strip()
                if not spec or alias in ("_", "."):
                    continue
                for name in ([alias] if alias else default_import_qualifiers(spec)):
                    q.setdefault(name, spec)
            self.imports[rel] = q


def _type_ref(text: str, imports: Mapping[str, str]) -> Optional[Tuple[str, str]]:
    """(qualifier, type name) of a goextract-rendered named type: `{T}` (the
    file's own package), `{=import/path.T}` (an import, mapped back to its
    qualifier in the file), plain `T` / `q.T`; None for anything else."""
    t = text.strip().lstrip("*")
    if t.startswith("{=") and t.endswith("}"):
        path, _, name = t[2:-1].rpartition(".")
        quals = sorted(q for q, spec in imports.items() if spec == path)
        return (quals[0], name) if len(quals) == 1 and name else None
    if t.startswith("{") and t.endswith("}"):
        t = t[1:-1]
    q, _, name = t.rpartition(".")
    if not name or not name.isidentifier() or (q and not q.isidentifier()):
        return None
    return q, name


def _arg_of(raw: Mapping[str, Any]) -> Arg:
    kind = str(raw.get("kind") or "other")
    value = raw.get("value")
    if value is None and kind in ("string", "const_ref"):
        # goextract omits an empty `value` (`omitempty`): `g.GET("", h)` is the literal "", not an unknown
        value = ""
    a = Arg(index=int(raw.get("index") or 0), kind=kind, value=value, partial=bool(raw.get("partial")),
            name=raw.get("name"))
    if kind in ("string", "const_ref") and raw.get("truncated"):
        a.partial = True
    q = raw.get("qualifier")
    a.raw = f"{q}.{raw.get('name')}" if q and raw.get("name") else (raw.get("name") or raw.get("value") or raw.get("type") or kind)
    if kind == "concat":
        a.partial = bool(raw.get("partial"))
    for f in raw.get("fields") or ():
        if isinstance(f, Mapping) and isinstance(f.get("value"), Mapping):
            a.fields[str(f.get("key"))] = _arg_of(f["value"])
    a.args = [_arg_of(x) for x in raw.get("args") or () if isinstance(x, Mapping)]
    a.params = tuple(str(p) for p in raw.get("params") or ())
    return a


def go_registrations(
    *,
    idx: Any,
    bp: Any,
    repo_root: Path,
    module_path: Optional[str],
    calls: Sequence[Any],
    external_provider: Any,
    iface: Optional[Mapping[str, Any]],
    detection: Any,
    di_out: Optional[Dict[str, List[Any]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    from analyzer.go.go_call_graph import build_go_call_graph
    from analyzer_store.call_graph_types import make_symbol_id

    facts = _GoFacts(idx=idx, bp=bp, repo_root=repo_root)
    first: Dict[Tuple[str, int, str, str, str], List[Any]] = {}
    for rc in calls or ():
        k = (rc.caller_file, int(rc.line or 0), rc.caller_symbol, str(rc.callee_name or ""), str(rc.receiver or ""))
        first.setdefault(k, []).append(rc)

    def resolved(rel: str, rec: Mapping[str, Any], line: Optional[int] = None) -> Optional[Any]:
        csym, _ = _caller_symbol(rel, rec)
        hits = first.get((rel, int(line if line is not None else rec.get("line") or 0), csym,
                          str(rec.get("name") or ""), str(rec.get("qualifier") or "")))
        return hits[0] if hits and len(hits) == 1 else None

    def detected(fw: str, rel: str) -> bool:
        if detection is None:
            return False
        return bool(detection.detected_for_file(fw, rel, "go"))

    # ---- pass 1: candidate registration sites --------------------------------
    raw_sites: List[Tuple[str, Mapping[str, Any], Optional[str], Any]] = []
    for rel in sorted(facts.files):
        gp = facts.files[rel]
        for rec in getattr(gp, "calls", None) or ():
            if not isinstance(rec, Mapping):
                continue
            rc = resolved(rel, rec)
            reg = _registrar_of(rc)
            leaf = str(rec.get("name") or "")
            interesting = (reg in RULES) or (reg in DI_REGISTRARS) or bool(rec.get("assigned_to")) or (
                rc is not None and rc.status == "UNRESOLVED" and any(leaf in v for v in _REGISTRAR_LEAVES.values()))
            if not interesting and not rec.get("col"):
                continue
            raw_sites.append((rel, rec, reg, rc))

    # ---- pass 2: callable-reference resolution (the Go resolver itself) ----
    override_calls: Dict[str, List[Dict[str, Any]]] = {}
    override_binds: Dict[str, List[Mapping[str, Any]]] = {}
    pending: Dict[Tuple[str, int, int, int], Dict[str, Any]] = {}

    def want(rel: str, rec: Mapping[str, Any], arg: Mapping[str, Any], line: int, synth: Dict[str, Any], tag: Tuple[str, int, int, int]) -> None:
        base = {"caller_name": rec.get("caller_name"), "caller_recv": rec.get("caller_recv"),
                "closure": rec.get("closure"), "line": line}
        base.update(synth)
        override_calls.setdefault(rel, []).append(base)
        pending[tag] = base

    for rel, rec, reg, rc in raw_sites:
        rule = RULES.get(reg or "")
        if rule is None or rule.kind not in ("route", "scope", "mount", "middleware"):
            continue
        for a in rec.get("args") or ():
            if not isinstance(a, Mapping):
                continue
            tag = (rel, int(rec.get("line") or 0), int(rec.get("col") or 0), int(a.get("index") or 0))
            kind = a.get("kind")
            line = int(a.get("line") or rec.get("line") or 0)
            if kind == "ident" and not a.get("local") and a.get("name"):
                want(rel, rec, a, line, {"kind": "call", "name": a["name"]}, tag)
            elif kind == "selector" and a.get("name"):
                want(rel, rec, a, line, {"kind": "method_call", "qualifier": a.get("qualifier"), "name": a["name"],
                                         "is_self_receiver": a.get("is_self_receiver"),
                                         "receiver_expr": a.get("receiver_expr")}, tag)
            elif kind == "call" and a.get("args"):
                inner = (a.get("args") or [None])[0]
                if isinstance(inner, Mapping):
                    il = int(inner.get("line") or line)
                    if inner.get("kind") == "ident" and not inner.get("local") and inner.get("name"):
                        want(rel, rec, inner, il, {"kind": "call", "name": inner["name"]}, tag + (1,))
                    elif inner.get("kind") == "selector" and inner.get("name"):
                        want(rel, rec, inner, il, {"kind": "method_call", "qualifier": inner.get("qualifier"),
                                                   "name": inner["name"], "is_self_receiver": inner.get("is_self_receiver"),
                                                   "receiver_expr": inner.get("receiver_expr")}, tag + (1,))
            elif kind in ("composite", "addr_composite") and a.get("type") and rule.framework in (_SERVE_HTTP_RULES | {"beego"}):
                parsed = _type_ref(str(a["type"]), facts.imports.get(rel, {}))
                if parsed is None:
                    continue
                tq, tn = parsed
                method = "ServeHTTP"
                if rule.framework == "beego":
                    mapping = next((x for x in rec.get("args") or () if isinstance(x, Mapping) and x.get("index") == 2), None)
                    mtext = str((mapping or {}).get("value") or "") if (mapping or {}).get("kind") in ("string", "const_ref") else ""
                    if not mtext or ";" in mtext or ":" not in mtext:
                        continue
                    method = mtext.split(":", 1)[1].strip()
                qtext = f"<fw:{a['type']}>"
                want(rel, rec, a, line, {"kind": "method_call", "qualifier": qtext, "name": method, "receiver_expr": True}, tag)
                override_binds.setdefault(rel, []).append({
                    "caller_name": rec.get("caller_name"), "caller_recv": rec.get("caller_recv"),
                    "closure": rec.get("closure"), "line": line, "qualifier": qtext, "method": method,
                    "bind_kind": "typed_local", "method_value": True,
                    "decl_qualifier": tq, "decl_type_simple": tn.lstrip("*"),
                })
        for b in getattr(facts.files.get(rel), "receiver_binds", None) or ():
            if isinstance(b, Mapping) and b.get("method_value"):
                override_binds.setdefault(rel, [])
    for rel in list(override_binds):
        for b in getattr(facts.files.get(rel), "receiver_binds", None) or ():
            if isinstance(b, Mapping) and b.get("method_value"):
                override_binds[rel].append(b)
    for rel in override_calls:
        override_binds.setdefault(rel, [])
        for b in getattr(facts.files.get(rel), "receiver_binds", None) or ():
            if isinstance(b, Mapping) and b.get("method_value") and b not in override_binds[rel]:
                override_binds[rel].append(b)

    # FW-18 (pass F03): function values of Fx / Wire DI calls are resolved
    # by the same Go resolver (constructors, invoke targets, hook fields).
    for rel, rec, reg, rc in raw_sites:
        if reg not in DI_REGISTRARS:
            continue
        for a in rec.get("args") or ():
            if not isinstance(a, Mapping):
                continue
            vals = [(a, ())]
            if a.get("kind") in ("composite", "addr_composite"):
                vals = [(f.get("value"), (str(f.get("key")),)) for f in a.get("fields") or ()
                        if isinstance(f, Mapping) and isinstance(f.get("value"), Mapping)]
            for v, sub in vals:
                tag = (rel, int(rec.get("line") or 0), int(rec.get("col") or 0), int(a.get("index") or 0), "di") + sub
                line = int(v.get("line") or rec.get("line") or 0)
                if v.get("kind") == "ident" and not v.get("local") and v.get("name"):
                    want(rel, rec, v, line, {"kind": "call", "name": v["name"]}, tag)
                elif v.get("kind") == "selector" and v.get("name"):
                    want(rel, rec, v, line, {"kind": "method_call", "qualifier": v.get("qualifier"), "name": v["name"],
                                             "is_self_receiver": v.get("is_self_receiver"),
                                             "receiver_expr": v.get("receiver_expr")}, tag)
                if rel not in override_binds:
                    override_binds[rel] = [b for b in getattr(facts.files.get(rel), "receiver_binds", None) or ()
                                           if isinstance(b, Mapping) and b.get("method_value")]

    # FW-24 (pass F05): Cobra `Run` / `RunE` function values, resolved by the
    # same Go resolver in the command variable's own caller context
    cobra = None
    try:
        from analyzer.framework.go_commands import CobraScan

        cobra = CobraScan(facts=facts, repo_root=repo_root, detected=detected)
        cobra.scan()

        def want_cobra(rel: str, ctx: Mapping[str, Any], arg: Mapping[str, Any], line: int,
                       synth: Dict[str, Any], tag: Tuple[Any, ...]) -> None:
            want(rel, ctx, arg, line, synth, tag)  # type: ignore[arg-type]
            if rel not in override_binds:
                override_binds[rel] = [b for b in getattr(facts.files.get(rel), "receiver_binds", None) or ()
                                       if isinstance(b, Mapping) and b.get("method_value")]

        cobra.requests(want_cobra)
    except Exception as e:  # never drops the route records
        cobra = None
        try:
            from diagnostics.logging import log_event

            log_event("FRAMEWORK:go_cobra_failed", err=f"{type(e).__name__}:{str(e)[:300]}")
        except Exception:
            pass

    second: Dict[Tuple[str, int, str, str, str], List[Any]] = {}
    if override_calls:
        for rc in build_go_call_graph(idx=idx, bp=bp, module_path=module_path, repo_root=repo_root,
                                      external_provider=external_provider, calls_override=override_calls,
                                      receiver_binds_override=override_binds):
            k = (rc.caller_file, int(rc.line or 0), rc.caller_symbol, str(rc.callee_name or ""), str(rc.receiver or ""))
            second.setdefault(k, []).append(rc)

    satisfiers: Dict[Tuple[str, str], List[str]] = {}
    for rel_ in (iface or {}).get("interface_satisfactions") or ():
        owner = str(((rel_ or {}).get("interface") or {}).get("owner_qualified") or "")
        for m in rel_.get("matched_methods") or ():
            sym = m.get("provider_symbol") if isinstance(m, Mapping) else None
            if sym:
                satisfiers.setdefault((owner, str(m.get("method") or "")), []).append(str(sym))

    def target_of(rel: str, tag: Tuple[Any, ...]) -> Optional[Dict[str, Any]]:
        syn = pending.get(tag)
        if syn is None:
            return None
        csym, _ = _caller_symbol(rel, syn)
        hits = second.get((rel, int(syn.get("line") or 0), csym, str(syn.get("name") or ""), str(syn.get("qualifier") or "")))
        if not hits or len(hits) != 1:
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}
        rc = hits[0]
        if rc.reason == "go_interface_declared_method_dispatch" and rc.dispatch_owner:
            # accuracy overhaul (Go): the call graph's edge is the interface's DECLARED method; the handler that
            # runs is one of its implementations, so a handler stays dispatch over the satisfiers, as before
            cands = sorted(set(satisfiers.get((str(rc.dispatch_owner), str(rc.callee_name or "")), ())))
            if len(cands) >= 2:
                return {"status": ff.AMBIGUOUS, "candidates": cands, "reason": "go_interface_method_dispatch",
                        "dispatch_owner": rc.dispatch_owner}
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "dispatch_owner": rc.dispatch_owner}
        if rc.status == "RESOLVED_INTERNAL" and rc.callee_symbol:
            return {"status": ff.EXACT, "symbol": rc.callee_symbol, "reason": rc.reason}
        if rc.status == "EXTERNAL" and rc.external_symbol:
            return {"status": ff.EXTERNAL, "external_symbol": rc.external_symbol, "reason": rc.reason}
        if rc.status == "AMBIGUOUS" and rc.dispatch_owner:
            cands = sorted(set(satisfiers.get((str(rc.dispatch_owner), str(rc.callee_name or "")), ())))
            if len(cands) >= 2:
                return {"status": ff.AMBIGUOUS, "candidates": cands, "reason": rc.reason,
                        "dispatch_owner": rc.dispatch_owner}
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "dispatch_owner": rc.dispatch_owner}
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "resolver_reason": rc.reason}

    # functions whose result is passed as a mount value (`r.Mount("/x",
    # sub())`): routers built there have an unknown prefix
    mounted_fns: set = set()
    for rel, rec, reg, rc in raw_sites:
        rule = RULES.get(reg or "")
        if rule is None or rule.kind != "mount":
            continue
        for a in rec.get("args") or ():
            if isinstance(a, Mapping) and a.get("kind") == "call":
                inner_rc = resolved(rel, {"caller_name": rec.get("caller_name"), "caller_recv": rec.get("caller_recv"),
                                          "closure": rec.get("closure"), "name": a.get("name"),
                                          "qualifier": a.get("qualifier")}, int(a.get("line") or rec.get("line") or 0))
                if inner_rc is not None and inner_rc.status == "RESOLVED_INTERNAL" and inner_rc.callee_symbol:
                    mounted_fns.add(str(inner_rc.callee_symbol))

    # ---- pass 3: normalized sites ------------------------------------------------
    rules = dict(RULES)
    engine = Engine(language="go", adapter=ADAPTER, rules=rules, registrar_leaves=_REGISTRAR_LEAVES, detected=detected)
    # callback literal -> (scope site key, arg index, params)
    callbacks: Dict[Tuple[str, str], Tuple[Tuple[str, int, int], int, Tuple[str, ...]]] = {}
    named_of: Dict[Tuple[str, int, int], str] = {}   # site key -> its enclosing function's key
    method_overrides: Dict[Tuple[str, int, int], str] = {}
    built: List[Tuple[Site, Mapping[str, Any]]] = []
    for rel, rec, reg, rc in raw_sites:
        csym, named = _caller_symbol(rel, rec)
        line, col = int(rec.get("line") or 0), int(rec.get("col") or 0)
        args: List[Arg] = []
        for a in rec.get("args") or ():
            if not isinstance(a, Mapping):
                continue
            arg = _arg_of(a)
            tag = (rel, line, col, arg.index)
            if arg.kind == "func_lit" and a.get("closure"):
                arg.target = {"status": ff.EXACT, "symbol": f"{named}.{a['closure']}", "reason": "go_function_literal"}
                callbacks[(named, str(a["closure"]))] = ((rel, line, col), arg.index, arg.params)
            elif arg.kind in ("ident", "selector", "composite", "addr_composite"):
                t = target_of(rel, tag)
                if t is not None:
                    arg.target = t
                elif arg.kind == "ident" and a.get("local"):
                    arg.target = {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}
            elif arg.kind == "call":
                inner = (a.get("args") or [None])[0]
                spec = facts.imports.get(rel, {}).get(str(a.get("qualifier") or ""))
                if spec and (spec, str(a.get("name") or "")) in _WRAPPERS and isinstance(inner, Mapping):
                    if inner.get("kind") == "func_lit" and inner.get("closure"):
                        arg.target = {"status": ff.EXACT, "symbol": f"{named}.{inner['closure']}", "reason": "go_function_literal"}
                    else:
                        arg.target = target_of(rel, tag + (1,)) or {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}
                else:
                    inner_rc = resolved(rel, {"caller_name": rec.get("caller_name"), "caller_recv": rec.get("caller_recv"),
                                              "closure": rec.get("closure"), "name": a.get("name"),
                                              "qualifier": a.get("qualifier")}, int(a.get("line") or line))
                    if inner_rc is not None and inner_rc.status == "EXTERNAL" and inner_rc.external_symbol:
                        arg.target = {"status": ff.EXTERNAL, "external_symbol": inner_rc.external_symbol,
                                      "reason": "go_external_handler_value"}
                    else:
                        arg.target = {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}
                        if inner_rc is not None and inner_rc.status == "RESOLVED_INTERNAL" and inner_rc.callee_symbol:
                            # FW-22: `r.Use(Recover())` -- the value a factory returns (no return-flow facts)
                            arg.target["factory_symbol"] = inner_rc.callee_symbol
            args.append(arg)
        site = Site(language="go", file=rel, line=line, col=col, caller_symbol=csym, leaf=str(rec.get("name") or ""),
                    args=args, registrar=reg, raw=f"{rec.get('qualifier')}.{rec.get('name')}" if rec.get("qualifier") else str(rec.get("name")),
                    inputs=("goextract.call_args", "go.external_symbol", "go.call_graph"))
        recv = rec.get("recv")
        q = str(rec.get("qualifier") or "")
        if isinstance(recv, Mapping) and recv.get("col"):
            site.recv_site = (rel, int(recv.get("line") or line), int(recv.get("col") or 0))
        elif rec.get("kind") == "method_call" and q and not rec.get("receiver_expr") and q not in facts.imports.get(rel, {}):
            site.recv_var = (named, q)
            site.recv_unknown = None
        elif rec.get("kind") == "call" or (rec.get("kind") == "method_call" and q in facts.imports.get(rel, {})):
            site.static_root = True
        elif rec.get("kind") == "method_call" and rec.get("receiver_expr") and _is_default_serve_mux(q, facts.imports.get(rel, {})):
            # `http.DefaultServeMux.HandleFunc(..)`: the mux that `http.HandleFunc(..)` registers on
            site.static_root = True
        if rc is not None and rc.status in ("UNRESOLVED", "DYNAMIC"):  # DYNAMIC: a function value decided at run time
            site.recv_unknown = "unresolved_receiver"
        if rec.get("assigned_to"):
            site.produces_var = (named, str(rec["assigned_to"]))
        if RULES.get(reg or "") is not None and RULES[reg].kind == "root":
            # a router built in a function that returns a value may be
            # mounted by its caller: its prefix is unknown unless a mount of
            # this very value is proven (no return-flow facts are used).
            site.escapes = named in mounted_fns
        if RULES.get(reg or "") is not None and RULES[reg].framework == "beego":
            # `"get:Index"` mapping: the verb of a single mapping
            mapping = next((x for x in args if x.index == 2), None)
            if mapping is not None and mapping.kind in ("string", "const_ref") and mapping.value \
                    and ";" not in str(mapping.value) and ":" in str(mapping.value):
                verb = str(mapping.value).split(":", 1)[0].strip().upper()
                site.method_override = verb if verb.isalpha() and verb != "*" else "*"
        if RULES.get(reg or "") is not None and RULES[reg].kind == "route_method":
            m_args = [x for x in args if x.kind in ("string", "const_ref") and x.value]
            if site.recv_site is not None and len(m_args) == 1 and len(args) == 1:
                method_overrides[site.recv_site] = str(m_args[0].value).upper()
            elif site.recv_site is not None and len(args) == 1 and args[0].kind == "selector"                     and str(args[0].raw or "") in _NET_HTTP_METHOD_CONSTANTS:
                # `.Methods(http.MethodPost)`: a constant of net/http, whose value is its name's suffix
                method_overrides[site.recv_site] = _NET_HTTP_METHOD_CONSTANTS[str(args[0].raw)]
        built.append((site, rec))
        named_of[site.key] = named
    # a router mounted through the variable it was assigned to (`admin := chi.NewRouter(); r.Mount("/admin",
    # admin)`): the mounted value is the site that produced that variable, when exactly one in the function did
    producers: Dict[Tuple[str, str], List[Site]] = {}
    for site, _rec in built:
        if site.produces_var is not None:
            producers.setdefault(site.produces_var, []).append(site)
    for site, _rec in built:
        m_rule = RULES.get(site.registrar or "")
        if m_rule is None or m_rule.kind != "mount" or m_rule.value_arg is None:
            continue
        for arg in site.args:
            if arg.index == m_rule.value_arg and arg.kind == "ident" and arg.name:
                made = producers.get((named_of[site.key], str(arg.name))) or []
                if len(made) == 1:
                    arg.target = dict(arg.target or {"status": ff.UNRESOLVED, "reason": "dynamic_expression"},
                                      value_site=made[0].key)
    # callback parameters: a receiver named like an enclosing callback's
    # parameter is that callback's scope value (innermost closure first).
    for site, rec in built:
        if site.recv_var is None:
            continue
        named, q = site.recv_var
        path = str(rec.get("closure") or "")
        segs = path.split(".") if path else []
        for i in range(len(segs), 0, -1):
            cb = callbacks.get((named, ".".join(segs[:i])))
            if cb is None:
                continue
            if q in cb[2]:
                site.recv_var = None
                site.recv_param = (cb[0], cb[1])
                break
        engine.add(site)
    for site, rec in built:
        if site.key not in engine.sites:
            engine.add(site)
    regs, diags = engine.run()
    if di_out is not None:
        try:
            from analyzer.framework.go_di import go_di_records

            part = go_di_records(raw_sites=raw_sites, facts=facts, target_of=target_of, caller_symbol=_caller_symbol,
                                 detected=detected, repo_root=repo_root, module_path=module_path)
            for k, v in part.items():
                di_out.setdefault(k, []).extend(v)
        except Exception as e:  # never drops the route records
            try:
                from diagnostics.logging import log_event

                log_event("FRAMEWORK:go_di_failed", err=f"{type(e).__name__}:{str(e)[:300]}")
            except Exception:
                pass
    if cobra is not None:
        try:
            c_regs, c_diags = cobra.records(target_of=target_of, caller_symbol=_caller_symbol, resolved=resolved)
            regs.extend(c_regs)
            diags.extend(c_diags)
        except Exception as e:
            try:
                from diagnostics.logging import log_event

                log_event("FRAMEWORK:go_cobra_failed", err=f"{type(e).__name__}:{str(e)[:300]}")
            except Exception:
                pass
    if method_overrides:
        for r in regs:
            s = r.get("site") or {}
            m = method_overrides.get((s.get("file"), s.get("line"), s.get("col")))
            route = (r.get("attributes") or {}).get("route")
            if m and isinstance(route, dict) and route.get("method") == "*":
                route["method"] = m
                if route.get("path") is not None:
                    from analyzer.framework.imperative import route_join

                    route["join"] = route_join(m, route["path"], route.get("path_status") == ff.EXACT)
        # The engine compared the routes before their `.Methods(..)` were applied: two routes of one path with
        # different methods looked like the same `* /path`. Keep a conflict only where a method is still shared.
        method_at: Dict[str, List[str]] = {}
        for r in regs:
            route = (r.get("attributes") or {}).get("route")
            s = r.get("site") or {}
            if r.get("kind") == "ROUTE_HANDLER" and isinstance(route, dict):
                method_at.setdefault(f"{s.get('file')}:{s.get('line')}", []).append(str(route.get("method")))
        kept: List[Dict[str, Any]] = []
        for d in diags:
            if d.get("reason") != "route_conflict" or not str(d.get("raw") or "").startswith("* "):
                kept.append(d)
                continue
            by_method: Dict[str, List[str]] = {}
            for where in d.get("sites") or ():
                for m in method_at.get(where) or ["*"]:
                    by_method.setdefault(m, []).append(where)
            path = str(d["raw"])[2:]
            for m in sorted(by_method):
                if len(by_method[m]) > 1:
                    where0 = sorted(by_method[m])[0]
                    kept.append({**d, "raw": f"{m} {path}", "sites": sorted(by_method[m]),
                                 "site": {"file": where0.rsplit(":", 1)[0], "line": int(where0.rsplit(":", 1)[1])}})
        diags = kept
    return regs, diags
