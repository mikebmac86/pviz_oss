# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/go_persistence.py
"""
Go declared schemas, IDL bindings and generated code (FW-25 / FW-26,
campaign PVIZ-FRAMEWORK-20261020, pass F06).

Inputs are the Go run's own facts (goextract files, the Go call graph's
resolved call records, the interface-satisfaction payload) plus the .proto /
.api files of the scan root (analyzer/framework/idl.py). No call record is
written; framework wiring stays in framework_facts_go.json.

gRPC-Go / Kratos (FP14 / FP17)
  registrar  `<pb>.Register<Svc>Server(s, impl)` (gRPC) and Kratos'
             `<pb>.Register<Svc>HTTPServer(s, impl)` are registrars only when
             (a) the call resolves (Go call graph, RESOLVED_INTERNAL) to that
             function in a file whose generator header names a protobuf
             generator (protoc-gen-go-grpc / protoc-gen-go-http), or (b) the
             call's import path is the `go_package` of an ingested .proto
             declaring <Svc> (generated code absent / external). A
             hand-written `RegisterXServer` is a `registrar_unproven` row.
  impl value `&T{}` / `T{}` (the composite type), `NewT()` (the constructor's
             first non-error result, goextract func_results) -> EXACT type; a
             parameter / local variable -> AMBIGUOUS over the internal
             satisfiers of the generated `<Svc>Server` interface when >= 2,
             else UNRESOLVED.
  records    one RPC_IMPLEMENTATION per IDL method (Kratos HTTP: one
             ROUTE_HANDLER per method with a literal `google.api.http`
             rule; route key from the rule) targeting T's own method
             `<file>#T.M`; a method T does not declare is served by an
             embedded `Unimplemented<Svc>Server` (EXACT generated stub,
             `implementation: generated_unimplemented_stub`) or an embedded
             internal type's method; RPC_IMPLEMENTS impl method -> IDL method
             `<proto>#<pkg>.<Svc>.<M>`.
  generated  every in-module proto service: GENERATED_BINDING IDL service ->
             the generated `<Svc>Server` (and `<Svc>HTTPServer`) interface,
             or an UNRESOLVED `generated_absent` row when the go_package
             directory has no such generated declaration.
go-zero      goctl-generated `server.AddRoutes([]rest.Route{{Method, Path,
             Handler}}, rest.WithPrefix(..))` (registrar proven by the call's
             external symbol): the composite elements are read by a bounded
             scan of the call's own source text (goextract emits no nested
             composite elements); handler `Fn` / `pkg.Fn` -> the package
             function, `Fn(ctx)` (goctl's handler factory) -> UNRESOLVED
             with `factory_symbol`. .api `service` blocks are IDL_SERVICE
             declarations; GENERATED_BINDING .api service -> the generated
             RegisterHandlers function.
go-kit       `httptransport.NewServer(endpoint, dec, enc)` / grpc transport ->
             RPC_IMPLEMENTATION targeting the endpoint function (a factory
             call is UNRESOLVED with `factory_symbol`).
GORM (FP15 / FP16 / FP07)
             entities = composite arguments of `(*gorm.DB).AutoMigrate` and
             structs embedding `gorm.Model`; table = the literal returned by
             `TableName() string` (bounded body scan) else the default naming
             (snake_case plural, PARTIAL); relations from field types (`[]T`
             has many, `T` + `<Field>ID` belongs to, `T` with `<Owner>ID` has
             one) and struct tags (`many2many:`, `foreignKey:`; bounded
             struct-body scan: goextract emits no tags); hooks = methods
             `BeforeCreate(tx *gorm.DB) error` .. on entities.
Generated files: GENERATED_FILE declarations for recognised generator
headers (protobuf, goctl, Wire), linked to the IDL service / .api service /
Wire injector they derive from.
"""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework import idl
from analyzer.framework.orm import OrmFacts, plural, snake
from analyzer_store import framework_facts as ff

ADAPTER = "go.persistence@1"
_INPUTS = ("goextract.call_args", "go.call_graph", "goextract.type_decls", "idl.proto")
GORM_PKGS = ("gorm.io/gorm", "github.com/jinzhu/gorm")
GORM_HOOKS = {"BeforeSave": ("before_save", 1), "BeforeCreate": ("before_create", 2), "AfterCreate": ("after_create", 3),
              "BeforeUpdate": ("before_update", 2), "AfterUpdate": ("after_update", 3), "AfterSave": ("after_save", 4),
              "BeforeDelete": ("before_delete", 2), "AfterDelete": ("after_delete", 3), "AfterFind": ("after_find", 5)}
GOZERO_ADD = {"(*github.com/zeromicro/go-zero/rest.Server).AddRoutes", "(*github.com/zeromicro/go-zero/rest.Server).AddRoute"}
GOKIT_SERVERS = {"github.com/go-kit/kit/transport/http.NewServer": "http",
                 "github.com/go-kit/kit/transport/grpc.NewServer": "grpc"}
_REGISTER = re.compile(r"^Register(?P<svc>\w+?)(?P<http>HTTP)?Server$")


def _dir(rel: str) -> str:
    return str(PurePosixPath(rel).parent)


class _Go:
    def __init__(self, *, idx: Any, bp: Any, repo_root: Path, module_path: Optional[str], calls: Sequence[Any],
                 iface: Optional[Mapping[str, Any]], detection: Any) -> None:
        from analyzer.framework.go_adapter import _GoFacts

        self.root = Path(repo_root)
        self.module = module_path or ""
        self.facts = _GoFacts(idx=idx, bp=bp, repo_root=self.root)
        self.detection = detection
        self.iface = iface or {}
        self.first: Dict[Tuple[str, int, str, str, str], List[Any]] = {}
        self.by_line: Dict[Tuple[str, int, str], List[Any]] = {}
        for rc in calls or ():
            k = (rc.caller_file, int(rc.line or 0), rc.caller_symbol, str(rc.callee_name or ""), str(rc.receiver or ""))
            self.first.setdefault(k, []).append(rc)
            self.by_line.setdefault((rc.caller_file, int(rc.line or 0), str(rc.callee_name or "")), []).append(rc)
        self.types: Dict[Tuple[str, str], List[Tuple[str, Mapping[str, Any]]]] = {}
        self.methods: Dict[Tuple[str, str, str], List[Tuple[str, Mapping[str, Any]]]] = {}
        self.funcs: Dict[Tuple[str, str], List[str]] = {}
        for rel, gp in sorted(self.facts.files.items()):
            d = _dir(rel)
            for td in getattr(gp, "type_decls", None) or ():
                if isinstance(td, Mapping) and td.get("name"):
                    self.types.setdefault((d, str(td["name"])), []).append((rel, td))
            for ms in getattr(gp, "method_sigs", None) or ():
                if isinstance(ms, Mapping) and ms.get("name") and ms.get("recv"):
                    self.methods.setdefault((d, str(ms["recv"]).lstrip("*"), str(ms["name"])), []).append((rel, ms))
            for fn in getattr(gp, "functions", None) or ():
                if isinstance(fn, str) and fn.isidentifier():
                    self.funcs.setdefault((d, fn), []).append(rel)
        self.texts: Dict[str, str] = {}
        self.headers: Dict[str, Optional[Dict[str, Any]]] = {}
        self.orm = OrmFacts(language="go", adapter=ADAPTER)
        self.regs: List[Dict[str, Any]] = []
        self.rels: List[Dict[str, Any]] = []
        self.decls: List[Dict[str, Any]] = []
        self.diags: List[Dict[str, Any]] = []
        self.links: Dict[str, List[str]] = {}       # generated file -> linked source ids
        self.protos = idl.ProtoIndex(self.root)
        self.bound_services: Dict[str, set] = {}    # IDL service id -> frameworks of its bindings

    # ------------------------------------------------------------------ helpers
    def detected(self, fw: str, rel: str) -> bool:
        return bool(self.detection is not None and self.detection.detected_for_file(fw, rel, "go"))

    def text(self, rel: str) -> str:
        if rel not in self.texts:
            self.texts[rel] = idl.read_text(self.root, rel) or ""
        return self.texts[rel]

    def header(self, rel: str) -> Optional[Dict[str, Any]]:
        if rel not in self.headers:
            self.headers[rel] = idl.generated_header(self.text(rel))
        return self.headers[rel]

    def spec_dir(self, spec: str) -> Optional[str]:
        if not self.module:
            return None
        if spec == self.module:
            return "."
        if spec.startswith(self.module + "/"):
            return spec[len(self.module) + 1:]
        return None

    def dir_spec(self, d: str) -> Optional[str]:
        if not self.module:
            return None
        return self.module if d in (".", "") else f"{self.module}/{d}"

    def resolved(self, rel: str, rec: Mapping[str, Any], line: Optional[int] = None,
                 name: Optional[str] = None, qualifier: Optional[str] = None) -> Optional[Any]:
        from analyzer.framework.go_adapter import _caller_symbol

        csym, _ = _caller_symbol(rel, rec)
        hits = self.first.get((rel, int(line if line is not None else rec.get("line") or 0), csym,
                               str(name if name is not None else rec.get("name") or ""),
                               str(qualifier if qualifier is not None else rec.get("qualifier") or "")))
        return hits[0] if hits and len(hits) == 1 else None

    def type_ref(self, rel: str, text: str) -> Optional[Tuple[str, str]]:
        """(package dir, type name) of an internal named type text, else None."""
        t = text.strip().lstrip("*").strip()
        if t.startswith("[]"):
            return None
        if t.startswith("{=") and t.endswith("}"):
            path, _, name = t[2:-1].rpartition(".")
            d = self.spec_dir(path)
            return (d, name) if d is not None else None
        if t.startswith("{") and t.endswith("}"):
            t = t[1:-1]
        q, _, name = t.rpartition(".")
        if not name.isidentifier():
            return None
        if not q:
            return _dir(rel), name
        spec = self.facts.imports.get(rel, {}).get(q)
        d = self.spec_dir(spec) if spec else None
        return (d, name) if d is not None else None

    def type_symbol(self, d: str, name: str) -> Optional[str]:
        from analyzer_store.call_graph_types import make_symbol_id

        hits = self.types.get((d, name)) or []
        files = sorted({f for f, _ in hits})
        return make_symbol_id(files[0], name=name) if len(files) == 1 else None

    def type_decl(self, d: str, name: str) -> Optional[Tuple[str, Mapping[str, Any]]]:
        hits = self.types.get((d, name)) or []
        return hits[0] if len(hits) == 1 else None

    def func_symbol(self, d: str, name: str) -> Optional[str]:
        from analyzer_store.call_graph_types import make_symbol_id

        files = sorted(set(self.funcs.get((d, name)) or ()))
        return make_symbol_id(files[0], name=name) if len(files) == 1 else None

    def method_symbol(self, d: str, recv: str, name: str) -> Optional[str]:
        from analyzer_store.call_graph_types import make_symbol_id

        files = sorted({f for f, _ in self.methods.get((d, recv, name)) or ()})
        return make_symbol_id(files[0], qualifier_chain=[recv], name=name) if len(files) == 1 else None

    def result_type(self, sym: str) -> Optional[Tuple[str, str]]:
        rel, _, name = sym.partition("#")
        gp = self.facts.files.get(rel)
        for fr in getattr(gp, "func_results", None) or ():
            if isinstance(fr, Mapping) and fr.get("name") == name:
                rts = [str(t) for t in fr.get("result_types") or () if str(t).strip("*") != "{error}"]
                return self.type_ref(rel, rts[0]) if rts else None
        return None

    def value_type(self, rel: str, rec: Mapping[str, Any], a: Mapping[str, Any]) -> Dict[str, Any]:
        """Framework target of a value argument naming a TYPE instance."""
        k = a.get("kind")
        if k in ("composite", "addr_composite") and a.get("type"):
            tr = self.type_ref(rel, str(a["type"]))
            sym = self.type_symbol(*tr) if tr else None
            if sym:
                return {"status": ff.EXACT, "symbol": sym, "target_kind": "type", "reason": "go_composite_literal_type",
                        "_dir": tr[0], "_name": tr[1]}
            return {"status": ff.UNRESOLVED, "reason": "external_unknown" if tr is None else "dynamic_expression",
                    "raw": str(a.get("type"))}
        if k == "call" and a.get("name"):
            rc = self.resolved(rel, rec, int(a.get("line") or rec.get("line") or 0), str(a["name"]),
                               str(a.get("qualifier") or ""))
            if rc is not None and rc.status == "RESOLVED_INTERNAL" and rc.callee_symbol:
                tr = self.result_type(str(rc.callee_symbol))
                sym = self.type_symbol(*tr) if tr else None
                if sym:
                    return {"status": ff.EXACT, "symbol": sym, "target_kind": "type",
                            "reason": "go_constructor_result_type", "constructor": rc.callee_symbol,
                            "_dir": tr[0], "_name": tr[1]}
                return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "factory_symbol": rc.callee_symbol,
                        "raw": str(a.get("name"))}
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": str(a.get("name"))}
        if k == "ident":
            local = self.local_instance_type(rel, int(rec.get("line") or 0), str(a.get("name") or ""))                 if a.get("local") else None
            if local is not None:
                return local
            return {"status": ff.UNRESOLVED, "reason": "parameter_value" if a.get("local") else "dynamic_expression",
                    "raw": str(a.get("name") or "")}
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": str(a.get("name") or k or "")}

    def local_instance_type(self, rel: str, line: int, name: str) -> Optional[Dict[str, Any]]:
        """2026-12-02: a local `name := &T{..}` / `name := T{..}` / `name := new(T)` of the same function, the
        nearest binding before `line` and the only assignment to `name` from there to `line` (a bounded scan of
        the source, as for go-zero routes): the instance's type."""
        import re as _re

        if not name.isidentifier() or line <= 1:
            return None
        lines = self.text(rel).splitlines()[:line - 1]
        bind = _re.compile(r"^\s*" + _re.escape(name) + r"\s*:=\s*(?:&\s*(?P<c>[\w.]+)\s*\{|(?P<v>[\w.]+)\s*\{|new\(\s*(?P<n>[\w.]+)\s*\))")
        other = _re.compile(r"(?:^|[\s,(])" + _re.escape(name) + r"\s*(?::=|=[^=])")
        for i in range(len(lines) - 1, -1, -1):
            ln = lines[i]
            if ln.startswith("func "):
                return None
            m = bind.match(ln)
            if m:
                tr = self.type_ref(rel, m.group("c") or m.group("v") or m.group("n"))
                sym = self.type_symbol(*tr) if tr else None
                if not sym:
                    return None
                return {"status": ff.EXACT, "symbol": sym, "target_kind": "type", "reason": "go_local_instance_type",
                        "_dir": tr[0], "_name": tr[1]}
            if other.search(ln):
                return None
        return None

    def func_value(self, rel: str, rec: Mapping[str, Any], a: Mapping[str, Any]) -> Dict[str, Any]:
        """Framework target of a FUNCTION value argument (go-kit endpoints)."""
        from analyzer.framework.go_adapter import _caller_symbol

        k = a.get("kind")
        if k == "func_lit" and a.get("closure"):
            _c, named = _caller_symbol(rel, rec)
            return {"status": ff.EXACT, "symbol": f"{named}.{a['closure']}", "reason": "go_function_literal"}
        if k == "ident" and a.get("name") and not a.get("local"):
            sym = self.func_symbol(_dir(rel), str(a["name"]))
            if sym:
                return {"status": ff.EXACT, "symbol": sym, "reason": "go_package_function_value"}
        if k == "selector" and a.get("qualifier") and a.get("name"):
            spec = self.facts.imports.get(rel, {}).get(str(a["qualifier"]))
            d = self.spec_dir(spec) if spec else None
            sym = self.func_symbol(d, str(a["name"])) if d is not None else None
            if sym:
                return {"status": ff.EXACT, "symbol": sym, "reason": "go_imported_function_value"}
            if spec and d is None:
                return {"status": ff.EXTERNAL, "external_symbol": f"{spec}.{a['name']}", "reason": "go_external_function_value"}
        if k == "call" and a.get("name"):
            rc = self.resolved(rel, rec, int(a.get("line") or rec.get("line") or 0), str(a["name"]),
                               str(a.get("qualifier") or ""))
            t = {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": str(a.get("name"))}
            if rc is not None and rc.status == "RESOLVED_INTERNAL" and rc.callee_symbol:
                t["factory_symbol"] = rc.callee_symbol
            return t
        return {"status": ff.UNRESOLVED, "reason": "parameter_value" if a.get("local") else "dynamic_expression",
                "raw": str(a.get("name") or k or "")}

    def site(self, rel: str, rec: Mapping[str, Any], registrar: str) -> Tuple[Dict[str, Any], str, str]:
        from analyzer.framework.go_adapter import _caller_symbol

        csym, named = _caller_symbol(rel, rec)
        return ({"file": rel, "line": int(rec.get("line") or 0), "col": int(rec.get("col") or 0),
                 "caller_symbol": csym, "registrar": registrar}, csym, named)

    def unproven(self, fw: str, kind: str, rel: str, rec: Mapping[str, Any], raw: str, rule: str) -> None:
        from analyzer.framework.go_adapter import _caller_symbol

        csym, _ = _caller_symbol(rel, rec)
        self.diags.append(ff.registrar_unproven_row(framework=fw, language="go", kind=kind,
                                                    site={"file": rel, "line": int(rec.get("line") or 0),
                                                          "caller_symbol": csym}, raw=raw, rule=f"{ADAPTER}.{rule}"))

    # ------------------------------------------------------------------ run
    def run(self) -> Dict[str, List[Any]]:
        for rel in sorted(self.facts.files):
            gp = self.facts.files[rel]
            for rec in getattr(gp, "calls", None) or ():
                if not isinstance(rec, Mapping):
                    continue
                leaf = str(rec.get("name") or "")
                m = _REGISTER.match(leaf)
                if m and rec.get("args"):
                    self.rpc_register(rel, rec, m.group("svc"), bool(m.group("http")))
                    continue
                if leaf in ("AutoMigrate", "AddRoutes", "AddRoute", "NewServer"):
                    rc = self.resolved(rel, rec)
                    ext = str(getattr(rc, "external_symbol", "") or "") if rc is not None and rc.status == "EXTERNAL" else ""
                    if ext in (f"(*{p}.DB).AutoMigrate" for p in GORM_PKGS):
                        self.automigrate(rel, rec, ext)
                    elif ext in GOZERO_ADD:
                        self.gozero_routes(rel, rec, ext)
                    elif ext in GOKIT_SERVERS:
                        self.gokit_server(rel, rec, ext)
        self.gorm_embedding()
        self.gorm_details()
        self.proto_generated()
        self.gozero_api()
        self.generated_files()
        out = self.orm.finish()
        return {"registrations": self.regs + out["registrations"], "relations": self.rels + out["relations"],
                "declarations": self.decls + out["declarations"], "diagnostics": self.diags + out["diagnostics"]}

    # ------------------------------------------------------------------ gRPC / Kratos
    def _rpc_framework(self, rel: str, http: bool) -> str:
        specs = set(self.facts.imports.get(rel, {}).values())
        if http or any(s.startswith("github.com/go-kratos/kratos") for s in specs):
            return "kratos"
        if any(s.startswith("github.com/zeromicro/go-zero") for s in specs):
            return "go_zero"
        return "grpc_go"

    def _idl_service(self, go_pkg: str, svc: str) -> List[Tuple[str, Dict[str, Any], Dict[str, Any]]]:
        out = []
        for prel, p in self.protos.by_go_package().get(go_pkg, []):
            for s in p["services"]:
                if s["name"] == svc:
                    out.append((prel, p, s))
        return out

    def idl_service(self, go_pkg: Optional[str], svc: str,
                    gen_file: Optional[str] = None) -> List[Tuple[str, Dict[str, Any], Dict[str, Any]]]:
        """The .proto service of generated code: by the `go_package` of the generated file's import path, else
        (2026-12-02) by the full name the generated `_grpc.pb.go` itself declares (`ServiceName:
        "pkg.Svc"`, `"/pkg.Svc/Method"`): a repository may generate into a directory its `go_package` does not
        name (one `genproto/` per service). Copies of one .proto declare one service: the copy nearest the root."""
        hits = self._idl_service(go_pkg or "", svc)
        if len({f"{p['package']}.{s['name']}" for _r, p, s in hits}) == 1 and len(hits) > 1:
            hits = [sorted(hits, key=lambda t: (t[0].count("/"), t[0]))[0]]    # copies of one .proto
        if hits or not gen_file:
            return hits
        import re as _re

        text = self.text(gen_file)
        m = _re.search(r'ServiceName:\s*"((?:[\w.]+\.)?' + _re.escape(svc) + r')"', text) \
            or _re.search(r'"/((?:[\w.]+\.)?' + _re.escape(svc) + r')/\w+"', text)
        if not m:
            return []
        cands = [(prel, p, s) for prel, p, s in self.protos.services()
                 if (f"{p['package']}.{s['name']}" if p["package"] else s["name"]) == m.group(1)]
        return [sorted(cands, key=lambda t: (t[0].count("/"), t[0]))[0]] if cands else []

    def rpc_register(self, rel: str, rec: Mapping[str, Any], svc: str, http: bool) -> None:
        rc = self.resolved(rel, rec)
        leaf = str(rec.get("name"))
        gen_file: Optional[str] = None
        go_pkg: Optional[str] = None
        if rc is not None and rc.status == "RESOLVED_INTERNAL" and rc.callee_symbol:
            f = str(rc.callee_symbol).split("#", 1)[0]
            h = self.header(f)
            if h is None or h.get("generator_family") != "protobuf":
                if self.detected("grpc_go", rel):
                    self.unproven("grpc_go", "RPC_IMPLEMENTATION", rel, rec, leaf, "register_not_generated")
                return
            gen_file, go_pkg = f, self.dir_spec(_dir(f))
        else:
            q = str(rec.get("qualifier") or "")
            go_pkg = self.facts.imports.get(rel, {}).get(q) if q else None
            if not go_pkg or not self._idl_service(go_pkg, svc):
                return
        fw = self._rpc_framework(rel, http)
        site, csym, _named = self.site(rel, rec, f"{go_pkg}.{leaf}")
        if not self.detected(fw, rel):
            self.unproven(fw, "RPC_IMPLEMENTATION", rel, rec, leaf, "framework_not_detected")
            return
        services = self.idl_service(go_pkg, svc, gen_file)
        if len(services) != 1:
            self.diags.append({"framework": fw, "language": "go", "kind": "RPC_IMPLEMENTATION",
                               "status": ff.UNRESOLVED if not services else ff.AMBIGUOUS,
                               "reason": "string_target_unmatched" if not services else "string_target_ambiguous",
                               "raw": f"{go_pkg}.{svc}", "site": {"file": rel, "line": site["line"]},
                               "rule": f"{ADAPTER}.idl_service", "note": "idl_service_not_ingested"})
            return
        prel, p, s = services[0]
        sid = idl.service_id(prel, p["package"], s["name"])
        self.bound_services.setdefault(sid, set()).add(fw)
        if gen_file is None and self.spec_dir(go_pkg or "") is not None:
            self.diags.append(idl.generated_absent_row(
                framework=fw, language="go", kind="RPC_IMPLEMENTATION", raw=f"{go_pkg}.{leaf}", file=rel,
                line=site["line"], rule=f"{ADAPTER}.registrar_generated_absent", idl_service=sid))
        args = [a for a in rec.get("args") or () if isinstance(a, Mapping)]
        impl_arg = next((a for a in args if int(a.get("index") or 0) == 1), None)
        impl = self.value_type(rel, rec, impl_arg) if impl_arg is not None else {"status": ff.UNRESOLVED,
                                                                                "reason": "unsupported_form"}
        if impl["status"] != ff.EXACT and impl_arg is not None and impl_arg.get("kind") == "ident":
            cands = self._satisfiers(go_pkg or "", f"{svc}{'HTTP' if http else ''}Server")
            if len(cands) >= 2:
                impl = {"status": ff.AMBIGUOUS, "candidates": cands, "target_kind": "type",
                        "reason": "go_interface_satisfiers", "raw": impl["raw"] if "raw" in impl else None}
        methods = [m for m in s["methods"] if not http or (m.get("http") or {}).get("path_status") == ff.EXACT]
        kind = "ROUTE_HANDLER" if http else "RPC_IMPLEMENTATION"
        for m in methods:
            mid = idl.method_id(prel, p["package"], s["name"], m["name"])
            target, implementation = self._impl_method(impl, m["name"], go_pkg or "", svc)
            rpc = {"protocol": "http" if http else "grpc", "service": f"{p['package']}.{s['name']}" if p["package"] else s["name"],
                   "service_id": sid, "method": m["name"], "idl_method": mid, "idl_file": prel,
                   "impl_type_status": impl["status"]}
            if impl.get("symbol"):
                rpc["impl_type"] = impl["symbol"]
            if implementation:
                rpc["implementation"] = implementation
            for k in ("client_streaming", "server_streaming"):
                if m.get(k):
                    rpc[k] = True
            attrs: Dict[str, Any] = {"rpc": rpc}
            if http:
                from analyzer.framework.imperative import route_join

                h = m["http"]
                attrs["route"] = {"protocol": "http", "method": h["method"], "path": h["path"],
                                  "path_status": ff.EXACT, "join": route_join(h["method"], h["path"], True),
                                  "source": "proto:google.api.http"}
            ref = f"<ref:rpc:{rel}:{site['line']}:{site['col']}:{m['name']}>"
            rec_out = ff.make_registration(
                framework=fw, language="go", kind=kind, mechanism="imperative_call", site=site,
                target={k: v for k, v in target.items() if not k.startswith("_")}, adapter=ADAPTER,
                rule=f"{fw}.{'register_http_server' if http else 'register_server'}", inputs=_INPUTS,
                attributes=attrs, registrar_leaf=f"{leaf}.{m['name']}")
            rec_out["_ref"] = ref
            self.regs.append(rec_out)
            if target["status"] == ff.EXACT:
                self.rels.append({"kind": "RPC_IMPLEMENTS", "src": target["symbol"], "dst": mid, "status": ff.EXACT,
                                  "via": ref, "framework": fw, "language": "go",
                                  "attributes": {"protocol": rpc["protocol"]}})

    def _satisfiers(self, go_pkg: str, iface_name: str) -> List[str]:
        from analyzer_store.call_graph_types import make_symbol_id

        owner = f"{go_pkg}.{iface_name}"
        out = set()
        for s in self.iface.get("interface_satisfactions") or ():
            if ((s or {}).get("interface") or {}).get("owner_qualified") != owner:
                continue
            c = s.get("concrete") or {}
            f = str(c.get("file") or "")
            h = self.header(f) if f else None
            if f and c.get("name") and not (h and h.get("generator_family")):
                out.add(make_symbol_id(f, name=str(c["name"])))
        return sorted(out)

    def _impl_method(self, impl: Mapping[str, Any], method: str, go_pkg: str, svc: str) -> Tuple[Dict[str, Any], Optional[str]]:
        if impl["status"] == ff.EXACT:
            return self._method_of(str(impl["_dir"]), str(impl["_name"]), method, go_pkg, svc, 0)
        if impl["status"] == ff.AMBIGUOUS:
            syms = []
            for c in impl.get("candidates") or ():
                f, _, name = str(c).partition("#")
                t, _impl = self._method_of(_dir(f), name, method, go_pkg, svc, 0)
                if t["status"] == ff.EXACT:
                    syms.append(t["symbol"])
            if len(set(syms)) >= 2:
                return {"status": ff.AMBIGUOUS, "candidates": sorted(set(syms)), "reason": "go_interface_satisfiers"}, None
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": method}, None
        return {k: v for k, v in impl.items() if k not in ("target_kind", "symbol")}, None

    def _method_of(self, d: str, tname: str, method: str, go_pkg: str, svc: str, depth: int) -> Tuple[Dict[str, Any], Optional[str]]:
        sym = self.method_symbol(d, tname, method)
        if sym:
            return {"status": ff.EXACT, "symbol": sym, "reason": "go_declared_method" if depth == 0
                    else "go_promoted_method"}, None if depth == 0 else "embedded_promoted"
        td = self.type_decl(d, tname)
        if td is not None and depth < 3:
            rel, decl = td
            for e in decl.get("embeds") or ():
                if not isinstance(e, Mapping) or not e.get("name"):
                    continue
                q = str(e.get("qualifier") or "")
                if q:
                    spec = self.facts.imports.get(rel, {}).get(q)
                    ed = self.spec_dir(spec) if spec else None
                else:
                    ed = d
                if ed is None:
                    continue
                t, how = self._method_of(ed, str(e["name"]), method, go_pkg, svc, depth + 1)
                if t["status"] == ff.EXACT:
                    stub = str(e["name"]) == f"Unimplemented{svc}Server"
                    return dict(t, reason="go_embedded_unimplemented_stub" if stub else "go_promoted_method"), \
                        ("generated_unimplemented_stub" if stub else "embedded_promoted")
        return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": f"{tname}.{method}",
                "note": "rpc_method_not_found"}, None

    def proto_generated(self) -> None:
        if not self.protos.files:
            return
        used: List[str] = []
        for go_pkg, protos in sorted(self.protos.by_go_package().items()):
            d = self.spec_dir(go_pkg)
            if d is None:
                continue
            for prel, p in protos:
                for s in p["services"]:
                    sid = idl.service_id(prel, p["package"], s["name"])
                    fws = sorted(self.bound_services.get(sid) or {"grpc_go"})
                    fw = "grpc_go" if "grpc_go" in fws else fws[0]
                    if not self.detected(fw, prel) and not any(self.detected(x, prel) for x in ("grpc_go", "kratos", "go_zero")):
                        continue
                    used.append(sid)
                    bound = False
                    for iname, fam_gen in ((f"{s['name']}Server", None), (f"{s['name']}HTTPServer", None)):
                        hit = self.type_decl(d, iname)
                        if hit is None:
                            continue
                        grel, _td = hit
                        h = self.header(grel)
                        if h is None or h.get("generator_family") != "protobuf":
                            continue
                        bound = True
                        self.links.setdefault(grel, []).append(sid)
                        self.rels.append({"kind": "GENERATED_BINDING", "src": sid, "dst": self.type_symbol(d, iname),
                                          "status": ff.EXACT, "framework": "kratos" if "HTTP" in iname else fw,
                                          "language": "go",
                                          "attributes": {"generator": h.get("generator"), "generated_file": grel,
                                                         "binding_status": ff.EXACT, "binding": "service_interface"}})
                    if not bound:
                        self.diags.append(idl.generated_absent_row(
                            framework=fw, language="go", kind="GENERATED_BINDING", raw=sid, file=prel, line=s["line"],
                            rule=f"{ADAPTER}.proto_generated", expected_package=go_pkg))
                    # every generated file of the package derived from this proto
                    for grel in sorted({f for (dd, _n), hits in self.types.items() if dd == d for f, _ in hits}
                                       | {f for (dd, _n), fs in self.funcs.items() if dd == d for f in fs}):
                        h = self.header(grel)
                        if h and h.get("generator_family") == "protobuf" and (not h.get("source") or h.get("source") == prel):
                            self.links.setdefault(grel, []).append(sid)
        for fw in ("grpc_go", "kratos", "go_zero"):
            keep = sorted({sid for sid in used if fw in (self.bound_services.get(sid) or {"grpc_go"})})
            if keep:
                self.decls.extend(self.protos.declarations(fw, "go", keep))

    # ------------------------------------------------------------------ go-zero
    def gozero_routes(self, rel: str, rec: Mapping[str, Any], ext: str) -> None:
        from analyzer.framework.imperative import DYN, route_join

        if not self.detected("go_zero", rel):
            self.unproven("go_zero", "ROUTE_HANDLER", rel, rec, ext, "framework_not_detected")
            return
        site, csym, _named = self.site(rel, rec, ext)
        text = self.text(rel)
        lines = text.split("\n")
        start = sum(len(x) + 1 for x in lines[: max(0, int(rec.get("line") or 1) - 1)])
        i = text.find("AddRoute", start)
        j = text.find("(", i) if i >= 0 else -1
        span = _paren_span(text, j) if j >= 0 else None
        if span is None:
            self.diags.append({"framework": "go_zero", "language": "go", "kind": "ROUTE_HANDLER",
                               "status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": ext,
                               "site": {"file": rel, "line": site["line"]}, "rule": f"{ADAPTER}.gozero_scan"})
            return
        body = text[span[0] + 1:span[1]]
        pm = re.search(r"rest\.WithPrefix\(\s*\"([^\"]*)\"\s*\)", body)
        prefix = pm.group(1) if pm else ""
        elems = list(re.finditer(r"\{([^{}]*\bPath\s*:[^{}]*)\}", body))
        for n, em in enumerate(elems, 1):
            el = em.group(1)
            line = text.count("\n", 0, span[0] + 1 + em.start()) + 1
            mm = re.search(r"\bMethod\s*:\s*(?:http\.Method(\w+)|\"(\w+)\")", el)
            method = (mm.group(1) or mm.group(2)).upper() if mm else DYN
            pth = re.search(r"\bPath\s*:\s*\"([^\"]*)\"", el)
            path = (prefix.rstrip("/") + pth.group(1)) if pth else None
            hm = re.search(r"\bHandler\s*:\s*([A-Za-z_][\w.]*)\s*(\()?", el)
            target: Dict[str, Any] = {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": el.strip()[:80]}
            if hm:
                expr, call = hm.group(1), bool(hm.group(2))
                q, _, name = expr.rpartition(".")
                if call:
                    hline = text.count("\n", 0, span[0] + 1 + em.start(1) + hm.start(1)) + 1
                    hits = [h for h in self.by_line.get((rel, hline, name), ()) if h.status == "RESOLVED_INTERNAL"]
                    target = {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": expr}
                    syms = sorted({h.callee_symbol for h in hits if h.callee_symbol})
                    if len(syms) == 1:
                        target["factory_symbol"] = syms[0]
                else:
                    target = self.func_value(rel, rec, {"kind": "selector" if q else "ident", "qualifier": q or None,
                                                        "name": name})
                    target.setdefault("raw", expr)
            route = {"protocol": "http", "method": method, "path": path if path is not None else DYN,
                     "path_status": ff.EXACT if path is not None and method != DYN else ff.PARTIAL,
                     "source": "goctl_routes"}
            route["join"] = route_join(method if method != DYN else None, route["path"], route["path_status"] == ff.EXACT)
            self.regs.append(ff.make_registration(
                framework="go_zero", language="go", kind="ROUTE_HANDLER", mechanism="generated", site=dict(site, line=line),
                target=target, adapter=ADAPTER, rule="go_zero.AddRoutes", inputs=_INPUTS + ("go.source_text",),
                attributes={"route": route}, registrar_leaf=f"AddRoutes.{n}"))

    def gozero_api(self) -> None:
        from analyzer_store.call_graph_types import make_symbol_id

        for rel in idl.find_files(self.root, (".api",)):
            if not self.detected("go_zero", rel):
                continue
            services = idl.parse_goctl_api(idl.read_text(self.root, rel) or "")
            for s in services:
                sid = f"{rel}#{s['name']}"
                self.decls.append({"kind": "IDL_SERVICE", "framework": "go_zero", "language": "go", "symbol": sid,
                                   "status": ff.EXACT,
                                   "attributes": {"idl": "goctl_api", "service": s["name"],
                                                  "methods": [{"name": r["handler"], "http": {"method": r["method"], "path": r["path"],
                                                                                              "path_status": ff.EXACT}}
                                                              for r in s["routes"]]},
                                   "evidence": {"file": rel, "line": s["line"], "marker": "goctl:service",
                                                "rule": "idl.goctl_api", "adapter": ADAPTER}})
                # generated twin: a goctl `routes.go` RegisterHandlers below the .api's directory
                base = _dir(rel)
                gens = sorted(f for (d, n), fs in self.funcs.items() if n == "RegisterHandlers" for f in fs
                              if (base in (".", "") or f.startswith(base + "/"))
                              and (self.header(f) or {}).get("generator_family") == "goctl_api")
                if len(gens) == 1:
                    self.links.setdefault(gens[0], []).append(sid)
                    self.rels.append({"kind": "GENERATED_BINDING", "src": sid,
                                      "dst": make_symbol_id(gens[0], name="RegisterHandlers"), "status": ff.EXACT,
                                      "framework": "go_zero", "language": "go",
                                      "attributes": {"generator": (self.header(gens[0]) or {}).get("generator"),
                                                     "generated_file": gens[0], "binding_status": ff.EXACT,
                                                     "binding": "route_registration"}})
                else:
                    self.diags.append(idl.generated_absent_row(
                        framework="go_zero", language="go", kind="GENERATED_BINDING", raw=sid, file=rel,
                        line=s["line"], rule=f"{ADAPTER}.goctl_generated",
                        **({"status_note": "ambiguous", "candidates": gens} if gens else {})))

    # ------------------------------------------------------------------ go-kit
    def gokit_server(self, rel: str, rec: Mapping[str, Any], ext: str) -> None:
        if not self.detected("go_kit", rel):
            self.unproven("go_kit", "RPC_IMPLEMENTATION", rel, rec, ext, "framework_not_detected")
            return
        site, csym, _named = self.site(rel, rec, ext)
        args = {int(a.get("index") or 0): a for a in rec.get("args") or () if isinstance(a, Mapping)}
        target = self.func_value(rel, rec, args[0]) if 0 in args else {"status": ff.UNRESOLVED, "reason": "unsupported_form"}
        rpc: Dict[str, Any] = {"protocol": GOKIT_SERVERS[ext], "transport": "go-kit", "endpoint_status": target["status"]}
        for i, k in ((1, "decoder"), (2, "encoder")):
            if i in args:
                t = self.func_value(rel, rec, args[i])
                if t.get("symbol"):
                    rpc[k] = t["symbol"]
        if rec.get("assigned_to"):
            rpc["server_var"] = str(rec["assigned_to"])
        self.regs.append(ff.make_registration(
            framework="go_kit", language="go", kind="RPC_IMPLEMENTATION", mechanism="imperative_call", site=site,
            target=target, adapter=ADAPTER, rule=f"go_kit.{GOKIT_SERVERS[ext]}.NewServer", inputs=_INPUTS,
            attributes={"rpc": rpc}, registrar_leaf="NewServer"))

    # ------------------------------------------------------------------ GORM
    def automigrate(self, rel: str, rec: Mapping[str, Any], ext: str) -> None:
        if not self.detected("gorm", rel):
            self.unproven("gorm", "ORM_ENTITY", rel, rec, ext, "framework_not_detected")
            return
        for a in rec.get("args") or ():
            if not isinstance(a, Mapping):
                continue
            t = self.value_type(rel, rec, a)
            if t["status"] == ff.EXACT:
                self._gorm_entity(str(t["_dir"]), str(t["_name"]), "(*gorm.DB).AutoMigrate", "gorm.auto_migrate")
            else:
                self.orm.diag(framework="gorm", kind="ORM_ENTITY", status=t["status"], reason=t.get("reason") or "dynamic_expression",
                              file=rel, line=int(rec.get("line") or 0), raw=str(t.get("raw") or a.get("kind")),
                              rule="gorm.auto_migrate")

    def gorm_embedding(self) -> None:
        for (d, name), hits in sorted(self.types.items()):
            if len(hits) != 1:
                continue
            rel, td = hits[0]
            for e in td.get("embeds") or ():
                if isinstance(e, Mapping) and e.get("name") == "Model" and \
                        self.facts.imports.get(rel, {}).get(str(e.get("qualifier") or "")) in GORM_PKGS:
                    if self.detected("gorm", rel):
                        self._gorm_entity(d, name, "gorm.Model", "gorm.model_embedding")

    def _gorm_entity(self, d: str, name: str, marker: str, rule: str) -> None:
        sym = self.type_symbol(d, name)
        hit = self.type_decl(d, name)
        if not sym or hit is None:
            return
        rel, td = hit
        table, tst, src = plural(snake(name)), ff.PARTIAL, "naming_convention"
        for f, ms in self.methods.get((d, name, "TableName")) or ():
            res = (ms.get("sig") or {}).get("results") or []
            if res == ["{string}"]:
                lit = _returned_literal(self.text(f), int(ms.get("line") or 0))
                if lit is not None:
                    table, tst, src = lit, ff.EXACT, "TableName"
        fields = [str(x.get("name")) for x in td.get("fields") or ()
                  if isinstance(x, Mapping) and x.get("name") and not x.get("embedded")]
        if any(isinstance(x, Mapping) and x.get("embedded") and x.get("name") == "Model" for x in td.get("fields") or ()):
            fields += ["ID", "CreatedAt", "UpdatedAt", "DeletedAt"]
        self.orm.entity(framework="gorm", symbol=sym, file=rel, line=td.get("line"), marker=marker, rule=rule,
                        table=table, table_status=tst, table_source=src, fields=fields)

    def gorm_details(self) -> None:
        from analyzer_store.call_graph_types import make_symbol_id

        for sym in sorted(self.orm.entities):
            rel, _, name = sym.partition("#")
            d = _dir(rel)
            hit = self.type_decl(d, name)
            if hit is None:
                continue
            _r, td = hit
            tags = _struct_tags(self.text(rel), name)
            fields = [x for x in td.get("fields") or () if isinstance(x, Mapping) and x.get("name") and not x.get("embedded")]
            own = {str(x["name"]) for x in fields}
            for fld in fields:
                fname, ftype = str(fld["name"]), str(fld.get("type") or "")
                is_list = ftype.startswith("[]")
                tr = self.type_ref(rel, ftype[2:] if is_list else ftype)
                tsym = self.type_symbol(*tr) if tr else None
                tag = _gorm_tag(tags.get(fname, ""))
                if not tsym or (tsym not in self.orm.entities and not (set(tag) & {"many2many", "foreignKey", "references"})):
                    continue
                extra: Dict[str, Any] = {}
                if is_list and "many2many" in tag:
                    card, owning = "many_to_many", True
                    extra["join_table"] = tag["many2many"]
                elif is_list:
                    card, owning = "one_to_many", False
                    extra["fk"] = tag.get("foreignKey") or f"{name}ID"
                else:
                    fk = tag.get("foreignKey")
                    other = {str(x.get("name")) for x in (self.type_decl(*tr)[1].get("fields") or ())
                             if isinstance(x, Mapping)} if tr and self.type_decl(*tr) else set()
                    if (fk and fk in own) or f"{fname}ID" in own:
                        card, owning = "many_to_one", True
                        extra["fk"] = fk or f"{fname}ID"
                    elif (fk and fk in other) or f"{name}ID" in other:
                        card, owning = "one_to_one", False
                        extra["fk"] = fk or f"{name}ID"
                    else:
                        card, owning = None, None
                if tag:
                    extra["tag"] = {k: v for k, v in sorted(tag.items())}
                self.orm.relation(framework="gorm", src=sym, field=fname, file=rel, line=td.get("line"),
                                  rule="gorm.field_relation", target={"status": ff.EXACT, "symbol": tsym},
                                  cardinality=card, owning_side=owning, extra=extra)
            # hooks
            for hook, (phase, rank) in sorted(GORM_HOOKS.items()):
                for f, ms in self.methods.get((d, name, hook)) or ():
                    params = list((ms.get("sig") or {}).get("params") or ())
                    if len(params) != 1:
                        continue
                    tq = params[0].lstrip("*").strip("{}")
                    q, _, tn = tq.rpartition(".")
                    if tn != "DB" or self.facts.imports.get(f, {}).get(q) not in GORM_PKGS:
                        continue
                    self.orm.hook(framework="gorm", owner=sym, symbol=make_symbol_id(f, qualifier_chain=[name], name=hook),
                                  file=f, line=ms.get("line"), phase=phase, rank=rank, registrar=f"gorm.io/gorm#{hook}",
                                  mechanism="type_contract", rule=f"gorm.hook.{hook}", inputs=_INPUTS)

    # ------------------------------------------------------------------ generated files
    def generated_files(self) -> None:
        from analyzer.framework.go_di import _constraint, _is_wireinject
        from analyzer_store.call_graph_types import make_symbol_id

        for rel in sorted(self.facts.files):
            h = self.header(rel)
            if h is None:
                continue
            fam = h.get("generator_family")
            linked = list(self.links.get(rel, ()))
            if fam == "wire":
                d = _dir(rel)
                for fn in getattr(self.facts.files[rel], "functions", None) or ():
                    for other in self.funcs.get((d, str(fn)), ()):
                        if other != rel and _is_wireinject(_constraint(self.root / other)) is True:
                            linked.append(make_symbol_id(other, name=str(fn)))
            if fam is None:
                self.diags.append({"framework": "go_generate", "language": "go", "kind": "GENERATED_FILE",
                                   "status": ff.UNRESOLVED, "reason": "generator_unlinked",
                                   "raw": str(h.get("generator") or ""), "site": {"file": rel},
                                   "rule": f"{ADAPTER}.generated_header"})
                continue
            fw = {"protobuf": "kratos" if str(h.get("generator") or "").startswith("protoc-gen-go-http") else "grpc_go",
                  "goctl_api": "go_zero", "wire": "wire"}.get(str(fam), "grpc_go")
            if not self.detected(fw, rel):
                continue
            self.decls.append(idl.generated_file_decl(framework=fw, language="go", rel=rel, header=h, linked=linked,
                                                      adapter=ADAPTER))


def _paren_span(text: str, i: int) -> Optional[Tuple[int, int]]:
    depth = 0
    in_str: Optional[str] = None
    j = i
    while j < len(text) and j < i + 200_000:
        ch = text[j]
        if in_str:
            if ch == "\\" and in_str == '"':
                j += 2
                continue
            if ch == in_str:
                in_str = None
        elif ch in "\"`":
            in_str = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i, j
        j += 1
    return None


def _returned_literal(text: str, line: int) -> Optional[str]:
    """The string literal of a single `return "x"` in the method body that
    starts at `line` (bounded: 12 lines)."""
    lines = text.split("\n")[max(0, line - 1): line + 11]
    chunk = "\n".join(lines)
    o = chunk.find("{")
    if o < 0:
        return None
    depth, end = 0, None
    for k in range(o, len(chunk)):
        if chunk[k] == "{":
            depth += 1
        elif chunk[k] == "}":
            depth -= 1
            if depth == 0:
                end = k
                break
    if end is None:
        return None
    body = chunk[o + 1:end]
    rets = re.findall(r"\breturn\b\s*([^\n;]*)", body)
    if len(rets) != 1:
        return None
    m = re.fullmatch(r"\s*\"([^\"\\]*)\"\s*", rets[0])
    return m.group(1) if m else None


def _struct_tags(text: str, name: str) -> Dict[str, str]:
    """field -> raw struct tag text inside `type <name> struct {..}`
    (bounded scan; goextract emits no tags)."""
    m = re.search(r"\btype\s+" + re.escape(name) + r"\s+struct\s*\{", text)
    if not m:
        return {}
    depth, k = 0, m.end() - 1
    end = None
    while k < len(text) and k < m.end() + 50_000:
        if text[k] == "{":
            depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0:
                end = k
                break
        k += 1
    body = text[m.end():end] if end is not None else ""
    out: Dict[str, str] = {}
    for line in body.split("\n"):
        mm = re.match(r"\s*(\w+)\s+[^`\n]+`([^`]*)`", line)
        if mm:
            out[mm.group(1)] = mm.group(2)
    return out


def _gorm_tag(tag: str) -> Dict[str, str]:
    m = re.search(r'\bgorm:"([^"]*)"', tag)
    out: Dict[str, str] = {}
    if not m:
        return out
    for part in m.group(1).split(";"):
        k, _, v = part.partition(":")
        if k.strip():
            out[k.strip()] = v.strip()
    return out


def go_persistence(*, idx: Any, bp: Any, repo_root: Path, module_path: Optional[str] = None, calls: Sequence[Any] = (),
                   iface: Optional[Mapping[str, Any]] = None, detection: Any = None,
                   **_unused: Any) -> Dict[str, List[Any]]:
    return _Go(idx=idx, bp=bp, repo_root=repo_root, module_path=module_path, calls=calls, iface=iface,
               detection=detection).run()
