# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/grpc_polyglot.py
"""
gRPC servers and clients outside Go and Rust (REMEDIATION_PLAN Phase 7, step 8: the polyglot corpus repository
showed that Python, C#, Java and Node gRPC servers were not modeled, 2026-12-02).

A service is the `.proto` service the code names (analyzer/framework/idl.py ProtoIndex). Copies of one .proto
in several services' directories declare the same service: one full name (`package.Service`) is one service,
and the copy nearest the repository root is its IDL file. A name the code gives without a package resolves
only when exactly one service of the repository has it.

Servers (RPC_IMPLEMENTATION per proto method, target the implementing method; the join key is
`grpc:<package.Service>/<Method>`, as for Go and tonic):
  Python   `class C(<mod>_pb2_grpc.<Svc>Servicer)` (mod imported as a generated `_pb2_grpc` module); methods by
           name                                                                    mechanism type_contract
  C#       a class whose base is `<Ns>.<Svc>.<Svc>Base` / `<Svc>.<Svc>Base` (Grpc.Tools' generated base); the
           namespace, lower-cased, is the proto package when one matches         mechanism type_contract
  Java     `class C extends <pkg>.<Svc>Grpc.<Svc>ImplBase`; methods lowerCamel of the proto names
                                                                                   mechanism type_contract
  Node     `server.addService(<x>.<Svc>.service, { m, m: f, m: C.f.bind(this) })` in a file that requires
           @grpc/grpc-js (or grpc); handlers are the file's functions / class members
                                                                                   mechanism imperative_call
Clients:
  Python   `stub = <mod>_pb2_grpc.<Svc>Stub(channel)` (a module-level name bound once, or a name of the same
           function) then `stub.<Method>(..)`: a client site with key grpc:<package.Service>/<Method>
  C#       a variable or field of the generated `<Svc>.<Svc>Client` type (`new X.<Svc>.<Svc>Client(channel)` or a
           declaration of that type) then `.<Method>(..)` / `.<Method>Async(..)` (2026-12-02)
  Java     `<Svc>Grpc.newBlockingStub(channel)` / `newStub` / `newFutureStub` (bound to a variable, or the call
           chained on directly) then `.<method>(..)` (2026-12-02)
  Node     `new <x>.<Svc>(address, credentials)` (a grpc-js client constructor of a service the protos declare)
           bound to a name, then `<name>.<method>(..)` in the same file (2026-12-02)
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import ast
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework import crossruntime as xr
from analyzer_store import framework_facts as ff

ADAPTER = "grpc.polyglot@1"
Svc = Tuple[str, Dict[str, Any], Dict[str, Any]]


def _norm(name: str) -> str:
    return name.replace("_", "").lower()


class Protos:
    def __init__(self, root: Any) -> None:
        from analyzer.framework import idl

        self.idx = idl.ProtoIndex(Path(root)) if root is not None else None
        by: Dict[str, List[Svc]] = {}
        for prel, p, s in (self.idx.services() if self.idx is not None else ()):
            full = f"{p['package']}.{s['name']}" if p["package"] else s["name"]
            by.setdefault(full, []).append((prel, p, s))
        self.by_full: Dict[str, Svc] = {k: sorted(v, key=lambda t: (t[0].count("/"), t[0]))[0] for k, v in by.items()}
        self.by_short: Dict[str, List[str]] = {}
        for full, (_r, _p, s) in sorted(self.by_full.items()):
            self.by_short.setdefault(s["name"], []).append(full)

    def find(self, name: str, package: Optional[str] = None) -> Optional[Svc]:
        if package and f"{package}.{name}" in self.by_full:
            return self.by_full[f"{package}.{name}"]
        fulls = self.by_short.get(name) or []
        return self.by_full[fulls[0]] if len(fulls) == 1 else None

    @staticmethod
    def full(svc: Svc) -> str:
        _r, p, s = svc
        return f"{p['package']}.{s['name']}" if p["package"] else s["name"]


def server_records(*, framework: str, language: str, svc: Svc, site: Mapping[str, Any], mechanism: str,
                   rule: str, registrar: str, impl_type: Optional[str],
                   method_target: Callable[[str], Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """One RPC_IMPLEMENTATION per proto method and an RPC_IMPLEMENTS relation for each implemented one. The
    target: the implementing method symbol, or a list of symbols (AMBIGUOUS when >= 2: subclasses that each
    implement it), else UNRESOLVED."""
    from analyzer.framework import idl

    prel, p, s = svc
    regs: List[Dict[str, Any]] = []
    rels: List[Dict[str, Any]] = []
    for m in s["methods"]:
        mid = idl.method_id(prel, p["package"], s["name"], m["name"])
        found = method_target(m["name"])
        if isinstance(found, (list, tuple)):
            found = sorted(set(found))
            found = found[0] if len(found) == 1 else (found or None)
        sym = found if isinstance(found, str) else None
        if sym:
            target = {"status": ff.EXACT, "symbol": sym, "reason": "grpc_generated_base_method"}
        elif isinstance(found, list):
            target = {"status": ff.AMBIGUOUS, "candidates": found, "reason": "grpc_servicer_subclasses"}
        else:
            target = {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": m["name"],
                      "note": "rpc_method_not_found"}
        rpc = {"protocol": "grpc", "service": Protos.full(svc), "service_id": idl.service_id(prel, p["package"], s["name"]),
               "method": m["name"], "idl_method": mid, "idl_file": prel,
               "impl_type_status": ff.EXACT if impl_type else ff.UNRESOLVED}
        if impl_type:
            rpc["impl_type"] = impl_type
        for k in ("client_streaming", "server_streaming"):
            if m.get(k):
                rpc[k] = True
        ref = f"<ref:rpc:{site.get('file')}:{site.get('line')}:{site.get('col') or 0}:{m['name']}>"
        rec = ff.make_registration(
            framework=framework, language=language, kind="RPC_IMPLEMENTATION", mechanism=mechanism,
            site={**site, "registrar": registrar}, target=target, adapter=ADAPTER, rule=rule,
            inputs=("idl.proto",), attributes={"rpc": rpc}, registrar_leaf=f"{registrar.rsplit('.', 1)[-1]}.{m['name']}")
        rec["_ref"] = ref
        regs.append(rec)
        if sym:
            rels.append({"kind": "RPC_IMPLEMENTS", "src": sym, "dst": mid, "status": ff.EXACT, "via": ref,
                         "framework": framework, "language": language, "attributes": {"protocol": "grpc"}})
    return regs, rels


def _detected(detection: Any, fw: str, rel: str, ecosystem: str) -> bool:
    if detection is None:
        return False
    try:
        return bool(detection.detected_for_file(fw, rel, ecosystem))
    except Exception:
        return False


# ---------------------------------------------------------------------------------------------- Python
def _generated_modules(tree: ast.Module) -> Dict[str, str]:
    """local name -> imported module path, for modules whose name ends with `_pb2_grpc`."""
    out: Dict[str, str] = {}
    for st in tree.body:
        if isinstance(st, ast.Import):
            for a in st.names:
                if a.name.split(".")[-1].endswith("_pb2_grpc"):
                    out[a.asname or a.name.split(".")[0]] = a.name
        elif isinstance(st, ast.ImportFrom):
            for a in st.names:
                if a.name.endswith("_pb2_grpc"):
                    out[a.asname or a.name] = f"{st.module or ''}.{a.name}".lstrip(".")
    return out


def grpc_python(*, texts: Mapping[str, str], scan_root: Any, detection: Any = None) -> Dict[str, List[Any]]:
    from analyzer_store.call_graph_types import make_symbol_id

    regs: List[Dict[str, Any]] = []
    rels: List[Dict[str, Any]] = []
    sites: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    protos: Optional[Protos] = None
    pkg_of_generated: Dict[str, Optional[str]] = {}

    def package_hint(mod: str, svc: str) -> Optional[str]:
        """the proto package a generated module names for `svc` (`'/hipstershop.EmailService/..'`)."""
        key = f"{mod}:{svc}"
        if key not in pkg_of_generated:
            found = None
            tail = mod.split(".")[-1] + ".py"
            for rel, text in texts.items():
                if rel.endswith("/" + tail) or rel == tail:
                    m = re.search(r"['\"]/([\w.]+)\." + re.escape(svc) + r"/", text)
                    if m:
                        found = m.group(1)
                        break
            pkg_of_generated[key] = found
        return pkg_of_generated[key]

    for rel in sorted(texts):
        text = texts[rel]
        if "_pb2_grpc" not in text or rel.endswith("_pb2_grpc.py"):
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError as _exc:
            swallowed("analyzer/framework/grpc_polyglot:grpc_python", _exc)
            continue
        gen = _generated_modules(tree)
        if not gen:
            continue
        if protos is None:
            protos = Protos(scan_root)

        def generated_name(node: Any, suffix: str) -> Optional[Tuple[str, str]]:
            """(module path, Svc) of `<gen>.<Svc><suffix>`."""
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in gen \
                    and node.attr.endswith(suffix) and len(node.attr) > len(suffix):
                return gen[node.value.id], node.attr[:-len(suffix)]
            return None

        # servers
        for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
            for base in cls.bases:
                hit = generated_name(base, "Servicer")
                if hit is None:
                    continue
                svc = protos.find(hit[1], package_hint(*hit))
                fw = "grpc_python"
                if svc is None:
                    diags.append({"framework": fw, "language": "python", "kind": "RPC_IMPLEMENTATION",
                                  "status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": hit[1],
                                  "site": {"file": rel, "line": cls.lineno}, "rule": f"{ADAPTER}.idl_service",
                                  "note": "idl_service_not_ingested"})
                    continue
                methods = {_norm(f.name): f.name for f in cls.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
                # a method the servicer class leaves to its subclasses (of the same file)
                subs = [c for c in ast.walk(tree) if isinstance(c, ast.ClassDef)
                        and any(isinstance(b, ast.Name) and b.id == cls.name for b in c.bases)]

                def implementers(n: str, cls: ast.ClassDef = cls, methods: Dict[str, str] = methods,
                                 subs: List[ast.ClassDef] = subs) -> Any:
                    if _norm(n) in methods:
                        return make_symbol_id(rel, qualifier_chain=[cls.name], name=methods[_norm(n)])
                    out = [make_symbol_id(rel, qualifier_chain=[c.name], name=f.name) for c in subs for f in c.body
                           if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and _norm(f.name) == _norm(n)]
                    return out or None
                r, rl = server_records(
                    framework=fw, language="python", svc=svc, mechanism="type_contract",
                    site={"file": rel, "line": cls.lineno, "col": cls.col_offset,
                          "caller_symbol": make_symbol_id(rel, name=cls.name)},
                    rule="grpc_python.servicer", registrar=f"{hit[0]}.{hit[1]}Servicer",
                    impl_type=make_symbol_id(rel, name=cls.name),
                    method_target=implementers)
                regs.extend(r)
                rels.extend(rl)

        # clients: stubs bound once at module level, or in the same function
        module_binds: Dict[str, int] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                module_binds[node.id] = module_binds.get(node.id, 0) + 1

        def stubs_in(stmts: Sequence[ast.stmt]) -> Dict[str, Tuple[str, str]]:
            out: Dict[str, Tuple[str, str]] = {}
            for node in ast.walk(ast.Module(body=list(stmts), type_ignores=[])):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and stmts is tree.body:
                    continue
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                        and isinstance(node.value, ast.Call):
                    hit = generated_name(node.value.func, "Stub")
                    if hit is not None:
                        out[node.targets[0].id] = hit
            return out

        def module_level(stmts: Sequence[ast.stmt]) -> List[ast.stmt]:
            """the module's statements, nested `if` / `try` / `with` bodies included, functions and classes not"""
            out: List[ast.stmt] = []
            for st in stmts:
                if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                out.append(st)
                for field in ("body", "orelse", "finalbody", "handlers"):
                    sub = getattr(st, field, None)
                    if isinstance(sub, list):
                        out.extend(module_level([x for x in sub if isinstance(x, ast.stmt)] +
                                                [y for h in sub if isinstance(h, ast.ExceptHandler) for y in h.body]))
            return out

        globals_stubs = {k: v for k, v in stubs_in([s for s in module_level(tree.body)
                                                    if isinstance(s, ast.Assign)]).items()
                         if module_binds.get(k) == 1}

        def scan(stmts: Sequence[ast.stmt], caller: str, local: Dict[str, Tuple[str, str]], shadow: set) -> None:
            visible = {**{k: v for k, v in globals_stubs.items() if k not in shadow}, **local}
            for node in ast.walk(ast.Module(body=list(stmts), type_ignores=[])):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name) and node.func.value.id in visible):
                    continue
                mod, sname = visible[node.func.value.id]
                svc = protos.find(sname, package_hint(mod, sname)) if protos is not None else None
                method = node.func.attr
                if svc is None or method not in {m["name"] for m in svc[2]["methods"]}:
                    continue
                sites.append(xr.make_client_site(
                    channel="grpc", framework="grpc_python", language="python", file=rel, line=node.lineno,
                    col=node.col_offset, caller=caller, client=f"{mod}.{sname}Stub.{method}",
                    key=f"grpc:{Protos.full(svc)}/{method}", key_status=ff.EXACT, raw=f"{node.func.value.id}.{method}",
                    attributes={"service": Protos.full(svc), "method": method}, rule=f"{ADAPTER}.python_stub",
                    adapter=ADAPTER, inputs=("python.ast", "idl.proto")))

        def locals_of(fn: ast.AST) -> set:
            names = {a.arg for a in getattr(getattr(fn, "args", None), "args", []) or []}
            return names | {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}

        for st in tree.body:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scan(st.body, make_symbol_id(rel, name=st.name), stubs_in(st.body), locals_of(st))
            elif isinstance(st, ast.ClassDef):
                for sub in st.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        scan(sub.body, make_symbol_id(rel, qualifier_chain=[st.name], name=sub.name),
                             stubs_in(sub.body), locals_of(sub))
        top = [s for s in tree.body if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        if top:
            scan(top, make_symbol_id(rel, name="<file>"), {}, set())
    decls = protos.idx.declarations("grpc_python", "python") if protos is not None and regs and protos.idx else []
    return {"registrations": regs, "relations": rels, "client_sites": sites, "diagnostics": diags,
            "declarations": decls}


# ---------------------------------------------------------------------------------------------- C#
_CS_BASE = re.compile(r"^(?:(?P<ns>[\w.]+)\.)?(?P<svc>\w+)\.(?P=svc)Base$")


def grpc_csharp_adapter(model: Any, ctx: Mapping[str, Any]) -> Dict[str, List[Any]]:
    """Structural-model adapter (C#): classes deriving from Grpc.Tools' generated `<Svc>.<Svc>Base`."""
    regs: List[Dict[str, Any]] = []
    rels: List[Dict[str, Any]] = []
    dets: List[Dict[str, Any]] = []
    protos: Optional[Protos] = None
    for rel in sorted(model.files):
        f = model.files[rel]
        for t in f.types:
            for b in t.get("bases") or ():
                m = _CS_BASE.match(str(b.get("name") or "").replace("global::", ""))
                if m is None:
                    continue
                if protos is None:
                    protos = Protos(ctx.get("scan_root"))
                ns = (m.group("ns") or "").split(".")[-1].lower() or None
                svc = protos.find(m.group("svc"), ns)
                if svc is None:
                    continue
                methods = {_norm(x["name"]): x["id"] for x in f.methods if x.get("owner") == t["id"]}
                if not dets:
                    dets.append(ff.make_detection(framework="grpc_dotnet", family="csharp.rpc", language="csharp",
                                                  scope=".", status=ff.EXACT,
                                                  evidence=[{"kind": "import", "file": rel,
                                                             "detail": str(b.get("name"))}]))
                r, rl = server_records(
                    framework="grpc_dotnet", language="csharp", svc=svc, mechanism="type_contract",
                    site={"file": rel, "line": t.get("line"), "caller_symbol": f"{rel}#{t['id']}"},
                    rule="grpc_dotnet.service_base", registrar=str(b.get("name")), impl_type=f"{rel}#{t['id']}",
                    method_target=lambda n, ms=methods: (f"{model.method_file[ms[_norm(n)]]}#{ms[_norm(n)]}"
                                                         if _norm(n) in ms and ms[_norm(n)] in model.method_file else None))
                regs.extend(r)
                rels.extend(rl)
    # clients: a name of the generated `<Svc>.<Svc>Client` type, then `.M(..)` / `.MAsync(..)`
    sites: List[Dict[str, Any]] = []
    root = Path(ctx.get("scan_root")) if ctx.get("scan_root") is not None else None
    for rel in sorted(model.files):
        if root is None:
            break
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError as _exc:
            swallowed("analyzer/framework/grpc_polyglot:grpc_csharp_adapter", _exc)
            continue
        if "Client" not in text:
            continue
        names: Dict[str, Svc] = {}
        # 2026-12-03 (review): the dotted names are read token by token (the earlier pattern with an optional dotted
        # prefix and a back-reference took quadratic time on a long `a.a.a.` run), and a name that the file also
        # declares with another type is dropped: with `Orders.OrdersClient client` in one method and
        # `HttpClient client` in another, `client.GetAsync(url)` was the rpc `Get`.
        for m in _DOTTED.finditer(text):
            parts = m.group(0).split(".")
            if len(parts) < 2 or parts[-1] != parts[-2] + "Client":
                continue
            before = _CS_ASSIGNED_NEW.search(text[max(0, m.start() - 200):m.start()])
            after = _CS_DECLARED.match(text[m.end():m.end() + 200])
            var = before.group(1) if before and text[m.end():m.end() + 20].lstrip().startswith("(") \
                else (after.group(1) if after else None)
            if var is None:
                continue
            if protos is None:
                protos = Protos(ctx.get("scan_root"))
            svc = protos.find(parts[-2])
            if svc is not None:
                names[var] = svc
        for var in sorted(names):
            client_type = names[var][2]["name"] + "Client"
            declared = {t.rsplit(".", 1)[-1] for t in re.findall(
                r"(?<![\w.])([A-Z][\w.]{0,120})(?:<[^<>\n]{0,80}>)?\??\s+" + re.escape(var) + r"\s*[=;,)]", text)}
            made = {t.rsplit(".", 1)[-1] for t in re.findall(
                r"(?<![\w.])" + re.escape(var) + r"\s*=\s*new\s+([\w.]{1,120})", text)}
            if (declared | made) - {client_type}:
                del names[var]
        if not names:
            continue
        for c in model.files[rel].calls:
            recv = str(c.get("receiver") or "")
            recv = recv[5:] if recv.startswith("this.") else recv
            svc = names.get(recv)
            if svc is None:
                continue
            nm = str(c.get("name") or "")
            meth = next((x["name"] for x in svc[2]["methods"] if nm in (x["name"], x["name"] + "Async")), None)
            if meth is None:
                continue
            caller = c.get("caller")
            sites.append(xr.make_client_site(
                channel="grpc", framework="grpc_dotnet", language="csharp", file=rel, line=c.get("line"),
                caller=f"{rel}#{caller}" if caller and caller in model.method_file else f"{rel}#<file>",
                client=f"{svc[2]['name']}.{svc[2]['name']}Client.{nm}", key=f"grpc:{Protos.full(svc)}/{meth}",
                key_status=ff.EXACT, raw=f"{recv}.{nm}", attributes={"service": Protos.full(svc), "method": meth},
                rule=f"{ADAPTER}.csharp_client", adapter=ADAPTER, inputs=("csharpextract.calls", "idl.proto")))
    return {"registrations": regs, "extra_relations": rels, "detections": dets, "client_sites": sites}


# ---------------------------------------------------------------------------------------------- Java
def grpc_jvm(*, language: str, parse_cache: Mapping[str, Any], detection: Any = None, scan_root: Any = None,
             **_unused: Any) -> Dict[str, List[Any]]:
    """Java: `class C extends <pkg>.<Svc>Grpc.<Svc>ImplBase` (grpc-java's generated base)."""
    from analyzer_store.call_graph_types import make_symbol_id

    regs: List[Dict[str, Any]] = []
    rels: List[Dict[str, Any]] = []
    if language != "java":
        return {"registrations": regs}
    protos: Optional[Protos] = None
    namers = None
    for fid in sorted(parse_cache):
        pf = parse_cache[fid]
        for cs in getattr(pf, "class_supertypes", None) or ():
            if not isinstance(cs, Mapping):
                continue
            owner = str(cs.get("owner_fq") or "")
            for ext in list(cs.get("extends_fq") or ()) + list(cs.get("extends_raw") or ()):
                parts = str(ext).split("<", 1)[0].split(".")
                if len(parts) < 2 or not parts[-1].endswith("ImplBase") or parts[-2] != parts[-1][:-len("ImplBase")] + "Grpc":
                    continue
                sname = parts[-1][:-len("ImplBase")]
                if protos is None:
                    protos = Protos(scan_root)
                svc = protos.find(sname, parts[-3] if len(parts) >= 3 else None)
                if svc is None:
                    continue
                if namers is None:
                    from analyzer.java import java_call_graph as jcg
                    namers = jcg._build_index(parse_cache).namers
                namer = namers.get(fid)
                decls = [d for d in getattr(pf, "method_decls", None) or ()
                         if isinstance(d, Mapping) and d.get("owner_fq") == owner]
                by_name: Dict[str, List[Mapping[str, Any]]] = {}
                for d in decls:
                    by_name.setdefault(_norm(str(d.get("name") or "")), []).append(d)

                def target(n: str, by_name: Mapping[str, List[Mapping[str, Any]]] = by_name, namer: Any = namer,
                           owner: str = owner) -> Optional[str]:
                    ds = by_name.get(_norm(n)) or []
                    if len(ds) != 1:
                        return None
                    d = ds[0]
                    member = namer.member(owner, str(d["name"]), d.get("param_types")) if namer is not None else str(d["name"])
                    return make_symbol_id(fid, name=f"{owner}.{member}")

                fw = "grpc_java"
                r, rl = server_records(
                    framework=fw, language="java", svc=svc, mechanism="type_contract",
                    site={"file": fid, "line": None, "caller_symbol": make_symbol_id(fid, name=owner)},
                    rule="grpc_java.impl_base", registrar=".".join(parts), impl_type=make_symbol_id(fid, name=owner),
                    method_target=target)
                regs.extend(r)
                rels.extend(rl)
                break
    # clients: `<Svc>Grpc.newBlockingStub(ch)` / newStub / newFutureStub, then `.m(..)`
    sites: List[Dict[str, Any]] = []
    from analyzer.framework.jvm_declarative import make_caller

    jidx = None
    for fid in sorted(parse_cache):
        recs = [r for r in getattr(parse_cache[fid], "method_calls", None) or () if isinstance(r, Mapping) and r.get("pos")]
        if not any(r.get("name") in ("newBlockingStub", "newStub", "newFutureStub") for r in recs):
            continue
        by_pos = {(int(r["pos"][0]), int(r["pos"][1])): r for r in recs}

        def stub_service(r: Mapping[str, Any]) -> Optional[str]:
            if r.get("name") in ("newBlockingStub", "newStub", "newFutureStub"):
                rn = str(r.get("receiver_name") or "").split(".")[-1]
                return rn[:-4] if rn.endswith("Grpc") and len(rn) > 4 else None
            return None

        for r in recs:
            origin = None
            rb, rc = r.get("receiver_binding"), r.get("recv_call")
            if isinstance(rb, (list, tuple)) and len(rb) == 2:
                origin = by_pos.get((int(rb[0]), int(rb[1])))
            elif isinstance(rc, Mapping) and rc.get("line") is not None:
                origin = by_pos.get((int(rc["line"]), int(rc.get("col") or 0)))
            sname = stub_service(origin) if origin is not None else None
            if not sname:
                continue
            if protos is None:
                protos = Protos(scan_root)
            svc = protos.find(sname)
            meth = next((x["name"] for x in svc[2]["methods"] if _norm(x["name"]) == _norm(str(r.get("name") or ""))),
                        None) if svc else None
            if meth is None:
                continue
            if jidx is None:
                from analyzer.java import java_call_graph as jcg
                jidx = (jcg, jcg._build_index(parse_cache))
            sites.append(xr.make_client_site(
                channel="grpc", framework="grpc_java", language="java", file=fid, line=int(r["pos"][0]),
                col=int(r["pos"][1]), caller=make_caller(jidx[0], jidx[1], fid, r),
                client=f"{sname}Grpc.{origin.get('name')}.{r.get('name')}", key=f"grpc:{Protos.full(svc)}/{meth}",
                key_status=ff.EXACT, raw=str(r.get("name")), attributes={"service": Protos.full(svc), "method": meth},
                rule=f"{ADAPTER}.java_stub", adapter=ADAPTER, inputs=("javaparser.call_args", "idl.proto")))
    return {"registrations": regs, "relations": rels, "client_sites": sites}


# ---------------------------------------------------------------------------------------------- Node
_ADD_SERVICE = re.compile(r"\.addService\(\s*(?:[\w$]+\.)*(?P<svc>[A-Z]\w*)\.service\s*,\s*\{")
_HANDLER = re.compile(r"^\s*(?P<key>[A-Za-z_$][\w$]*)\s*(?::\s*(?P<val>[A-Za-z_$][\w$.]*?)(?:\.bind\([^)]*\))?)?\s*$")


def _object_body(text: str, start: int) -> Optional[str]:
    depth, i = 0, start
    while i < len(text):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
        i += 1
    return None


# 2026-12-03 (review): the name starts at an identifier boundary (without it every position of a long `a$a$` run was
# tried: quadratic time)
_NODE_CLIENT = re.compile(r"(?<![\w$.])(?:this\.)?(?P<name>[A-Za-z_$][\w$]*)\s*=\s*new\s+(?:[\w$]+\.)+(?P<svc>[A-Z]\w*)\s*\(")
_NODE_ASSIGNED_NEW = r"\s*=\s*new\s+([\w$.]{1,160})\s*\("
_DOTTED = re.compile(r"[\w.]+")
_CS_ASSIGNED_NEW = re.compile(r"(\w+)\s*=\s*new\s+$")
_CS_DECLARED = re.compile(r"\s+(\w+)\b")


def grpc_node(*, files: Sequence[str], scan_root: Any, detection: Any = None,
              call_sites_by_file: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
              **_unused: Any) -> Dict[str, List[Any]]:
    from analyzer.framework import idl
    from analyzer_store.call_graph_types import make_symbol_id

    regs: List[Dict[str, Any]] = []
    rels: List[Dict[str, Any]] = []
    protos: Optional[Protos] = None
    root = Path(scan_root) if scan_root is not None else None
    for rel in sorted(files):
        if root is None or not rel.endswith((".js", ".ts", ".mjs", ".cjs")):
            continue
        text = idl.read_text(root, rel)
        if not text or ".addService(" not in text or not re.search(r"""['"](@grpc/grpc-js|grpc)['"]""", text):
            continue
        for m in _ADD_SERVICE.finditer(text):
            body = _object_body(text, m.end() - 1)
            if body is None:
                continue
            if protos is None:
                protos = Protos(root)
            svc = protos.find(m.group("svc"))
            if svc is None:
                continue
            handlers: Dict[str, Optional[str]] = {}
            for part in body.split(","):
                h = _HANDLER.match(part)
                if h is None:
                    continue
                val = h.group("val") or h.group("key")
                handlers[_norm(h.group("key"))] = val
            line = text.count("\n", 0, m.start()) + 1

            def target(n: str, handlers: Mapping[str, Optional[str]] = handlers) -> Optional[str]:
                val = handlers.get(_norm(n))
                if not val:
                    return None
                if "." in val:
                    cls, _, member = val.rpartition(".")
                    return make_symbol_id(rel, qualifier_chain=[cls.split(".")[-1]], name=member) \
                        if re.search(r"\bclass\s+" + re.escape(cls.split(".")[-1]) + r"\b", text) else None
                return make_symbol_id(rel, name=val) if re.search(
                    r"\bfunction\s+" + re.escape(val) + r"\s*\(|\b(?:const|let|var)\s+" + re.escape(val) + r"\s*=", text) else None

            r, rl = server_records(
                framework="grpc_node", language="typescript_javascript", svc=svc, mechanism="imperative_call",
                site={"file": rel, "line": line, "caller_symbol": make_symbol_id(rel, name="<module>")},
                rule="grpc_node.add_service", registrar=f"@grpc/grpc-js:Server.addService.{m.group('svc')}",
                impl_type=None, method_target=target)
            regs.extend(r)
            rels.extend(rl)
    # clients: `name = new <x>.<Svc>(addr, creds)` then `name.method(..)` (call sites of the same file)
    sites: List[Dict[str, Any]] = []
    from analyzer_store.call_graph_types import ts_js_member_name

    for rel in sorted(files):
        if root is None or not rel.endswith((".js", ".ts", ".mjs", ".cjs")):
            continue
        text = idl.read_text(root, rel)
        if not text or not re.search(r"""['"](@grpc/grpc-js|grpc)['"]""", text):
            continue
        names: Dict[str, Svc] = {}
        for m in _NODE_CLIENT.finditer(text):
            if protos is None:
                protos = Protos(root)
            svc = protos.find(m.group("svc"))
            if svc is not None:
                names[m.group("name")] = svc
        for var in sorted(names):      # a name the file also builds as something else is not that client
            made = {t.rsplit(".", 1)[-1] for t in re.findall(
                r"(?<![\w$])" + re.escape(var) + _NODE_ASSIGNED_NEW, text)}
            if made - {names[var][2]["name"] + "Client", names[var][2]["name"]}:
                del names[var]
        if not names:
            continue
        for rec in (call_sites_by_file or {}).get(rel) or ():
            callee, obj = rec.get("callee") or {}, rec.get("object") or {}
            if callee.get("kind") != "member":
                continue
            holder = obj.get("name") if obj.get("kind") == "ident" else None
            if holder is None and obj.get("kind") == "member" and (obj.get("object") or {}).get("kind") == "this":
                holder = obj.get("name")
            svc = names.get(str(holder or ""))
            if svc is None:
                continue
            meth = next((x["name"] for x in svc[2]["methods"] if _norm(x["name"]) == _norm(str(callee.get("name") or ""))),
                        None)
            if meth is None:
                continue
            cname, owner = rec.get("caller"), rec.get("owner_class")
            caller = make_symbol_id(rel, name=ts_js_member_name(str(owner), str(cname), bool(rec.get("is_static")))) \
                if owner and cname else make_symbol_id(rel, name=str(cname or "<module>"))
            sites.append(xr.make_client_site(
                channel="grpc", framework="grpc_node", language="typescript_javascript", file=rel, line=rec.get("line"),
                col=rec.get("col"), caller=caller, client=f"{svc[2]['name']}.{callee.get('name')}",
                key=f"grpc:{Protos.full(svc)}/{meth}", key_status=ff.EXACT, raw=f"{holder}.{callee.get('name')}",
                attributes={"service": Protos.full(svc), "method": meth}, rule=f"{ADAPTER}.node_client",
                adapter=ADAPTER, inputs=("ts.call_sites", "idl.proto")))
    return {"registrations": regs, "relations": rels, "client_sites": sites}
