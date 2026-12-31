# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/jvm_declarative.py
"""
JVM declarative routes + dependency injection (FW-16 / FW-17, campaign
PVIZ-FRAMEWORK-20261020, pass F03), from the F02 annotation member facts
(javaparser / kotlinparser `annotation_facts`, FW-10).

Registrar proof = the annotation's fully qualified identity:
  * the helper's own fq (single-type import / qualified spelling / solver);
  * otherwise Java/Kotlin scoping for an on-demand import: the simple name
    is a KNOWN framework annotation in exactly one star-imported package and
    no type of that simple name is declared in the file's own package (same
    package beats on-demand imports).
An annotation whose fq names any other package (`com.acme.web.GetMapping`)
proves nothing: same-named non-framework annotations never register.
Records are emitted only where the framework is detected for the file
(manifest + import, FW-02); otherwise a `framework_not_detected` row.

Routes (FW-16):
  Spring MVC / WebFlux  class `@RequestMapping` prefix(es) x method
        `@Get/Post/Put/Delete/PatchMapping` or `@RequestMapping(method=..)`
        (`value` / `path`, arrays fan out; no method = "*"). Handler methods
        are taken only from `@Controller` / `@RestController` classes (an
        interface with mappings, e.g. a Feign client, is not a server route:
        `unsupported_form` diagnostics row).
  JAX-RS (javax / jakarta; Quarkus, Dropwizard, Jersey)  class `@Path` +
        method `@Path` + `@GET`/`@POST`/... (a method `@Path` without a verb
        is a sub-resource locator: no route, FUTURE). A resource class without
        a class `@Path` composes `{?}` (it is mounted by a locator).
  Micronaut  `@Controller("/x")` + `@Get("/y")` (`value` / `uri` / `uris`).
  Servlet    `@WebServlet("/x")` / `urlPatterns` -> ROUTE_HANDLER with the
        servlet TYPE as target (method "*": the container dispatches to
        doGet/doPost/service).

DI (FW-17): providers = stereotypes (`@Component`, `@Service`,
`@Repository`, `@Controller`, `@RestController`, `@Configuration`), CDI
bean-defining scopes (`@ApplicationScoped`, `@RequestScoped`,
`@SessionScoped`, `@Dependent`, `@Singleton`), Micronaut `@Singleton` /
`@Prototype` / `@Controller` beans, `@Bean` / `@Produces` / `@Provides` /
`@Binds` methods (produced type: Kotlin declared return type; Java has no
return-type facts -- the producer hint of the body, else
provided_type_status UNRESOLVED), Dagger/Hilt `@Inject` constructors.
Injection points = `@Autowired` / `@Inject` fields (Kotlin properties),
setters and methods, `@Autowired` / `@Inject` constructors and the single
constructor of a Spring / Micronaut bean, `@Bean` / `@Provides` method
parameters; qualifiers `@Qualifier("x")` / `@Named("x")`; `@Primary`.
Resolution: analyzer.framework.declarative.resolve_injections.

Injected-receiver typing (Java): a call `users.find(..)` / `this.users.find(..)`
whose receiver is a field (javaparser `receiver_decl: field`) of the caller's
class that is (a) an EXACT field injection point or (b) bound to an EXACT
constructor injection parameter -- by name when the parameter name is known
(annotated parameter), else as the ONLY constructor parameter of the
field's declared type (no field-assignment facts exist) -- is resolved to
the provider class's own declaration of the method (one declaration only)
with reason `java_di_injected_receiver_call`, if the language call graph
left it UNRESOLVED / AMBIGUOUS (analyzer/framework/di_receivers.py).
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer.framework.declarative import (
    DYN, DeclRoute, DeclScope, Injection, Provider, compose_declared, di_records, literal_paths,
)
from analyzer_store import framework_facts as ff

ADAPTER = "jvm.declarative@1"

SPRING_WEB = "org.springframework.web.bind.annotation"
SPRING_MAPPINGS = {f"{SPRING_WEB}.{n}": m for n, m in (
    ("RequestMapping", None), ("GetMapping", "GET"), ("PostMapping", "POST"), ("PutMapping", "PUT"),
    ("DeleteMapping", "DELETE"), ("PatchMapping", "PATCH"))}
SPRING_CONTROLLERS = {"org.springframework.stereotype.Controller", f"{SPRING_WEB}.RestController"}
JAXRS_PKGS = ("javax.ws.rs", "jakarta.ws.rs")
JAXRS_VERBS = {f"{p}.{v}": v for p in JAXRS_PKGS for v in ("GET", "POST", "PUT", "DELETE", "HEAD", "OPTIONS", "PATCH")}
JAXRS_PATH = {f"{p}.Path" for p in JAXRS_PKGS}
MN = "io.micronaut.http.annotation"
MN_VERBS = {f"{MN}.{n}": n.upper() for n in ("Get", "Post", "Put", "Delete", "Patch", "Head", "Options")}
MN_CONTROLLER = f"{MN}.Controller"
SERVLETS = {"javax.servlet.annotation.WebServlet", "jakarta.servlet.annotation.WebServlet"}

SPRING_STEREOTYPES = {
    "org.springframework.stereotype.Component", "org.springframework.stereotype.Service",
    "org.springframework.stereotype.Repository", "org.springframework.stereotype.Controller",
    f"{SPRING_WEB}.RestController", "org.springframework.context.annotation.Configuration",
}
SPRING_BEAN = "org.springframework.context.annotation.Bean"
SPRING_PRIMARY = "org.springframework.context.annotation.Primary"
SPRING_AUTOWIRED = "org.springframework.beans.factory.annotation.Autowired"
SPRING_QUALIFIER = "org.springframework.beans.factory.annotation.Qualifier"
INJECTS = {"javax.inject.Inject", "jakarta.inject.Inject", SPRING_AUTOWIRED}
NAMED = {"javax.inject.Named", "jakarta.inject.Named"}
CDI_SCOPES = {f"{p}.enterprise.context.{s}" for p in ("javax", "jakarta")
              for s in ("ApplicationScoped", "RequestScoped", "SessionScoped", "Dependent")}
SINGLETONS = {"javax.inject.Singleton", "jakarta.inject.Singleton"}
PRODUCES = {"javax.enterprise.inject.Produces", "jakarta.enterprise.inject.Produces"}
MN_BEANS = {"io.micronaut.context.annotation.Prototype", "io.micronaut.context.annotation.Bean",
            "io.micronaut.context.annotation.Context", MN_CONTROLLER}
MN_PRIMARY = "io.micronaut.context.annotation.Primary"
DAGGER_PROVIDES = "dagger.Provides"
DAGGER_BINDS = "dagger.Binds"
HILT_VIEWMODEL = "dagger.hilt.android.lifecycle.HiltViewModel"

KNOWN = (set(SPRING_MAPPINGS) | SPRING_CONTROLLERS | set(JAXRS_VERBS) | JAXRS_PATH | set(MN_VERBS) | {MN_CONTROLLER}
         | SERVLETS | SPRING_STEREOTYPES | {SPRING_BEAN, SPRING_PRIMARY, SPRING_AUTOWIRED, SPRING_QUALIFIER}
         | INJECTS | NAMED | CDI_SCOPES | SINGLETONS | PRODUCES | MN_BEANS | {MN_PRIMARY, DAGGER_PROVIDES,
                                                                              DAGGER_BINDS, HILT_VIEWMODEL})
# pass F05 (FW-22/23/24): lifecycle / event / schedule / filter annotations
# are known framework annotations too (on-demand import resolution only;
# the F03 adapters ignore them)
try:
    from analyzer.framework.jvm_runtime_hooks import EXTRA_KNOWN as _F05_KNOWN

    KNOWN = KNOWN | set(_F05_KNOWN)
except Exception:  # pragma: no cover
    pass
# pass F06 (FW-25 / FW-26): persistence / generated-component annotations
try:
    from analyzer.framework.jvm_persistence import EXTRA_KNOWN as _F06_KNOWN

    KNOWN = KNOWN | set(_F06_KNOWN)
except Exception:  # pragma: no cover
    pass


def _persistence_providers(model: Any, language: str) -> List[Any]:
    """Pass F06 (FW-25): Spring Data repository / MyBatis mapper proxies are
    DI providers of their own interface type (jvm_persistence)."""
    try:
        from analyzer.framework.jvm_persistence import repository_providers

        return repository_providers(model, language)
    except Exception:  # pragma: no cover - never drops the F03 records
        return []
QUALIFIERS = {SPRING_QUALIFIER} | NAMED
JVM_LANG_TYPES = {"String", "Integer", "Long", "Object", "Boolean", "Double", "Float", "Short", "Byte", "Character",
                  "int", "long", "boolean", "double", "float", "short", "byte", "char", "void", "Unit", "Int", "Any"}


def _member(ann: Mapping[str, Any], *names: str) -> Any:
    members = ann.get("members") or {}
    for n in names:
        if n in members:
            return members[n]
    return None


def _str_member(ann: Mapping[str, Any], *names: str) -> Optional[str]:
    m = _member(ann, *names)
    if isinstance(m, Mapping) and m.get("kind") in ("string", "const_ref") and m.get("value") is not None:
        return str(m["value"])
    return None


def _methods_of(member: Any) -> List[str]:
    """`method = RequestMethod.POST` / `{GET, POST}` -> ["POST"]."""
    if member is None:
        return []
    items = member.get("items") if isinstance(member, Mapping) and member.get("kind") == "array" else [member]
    out: List[str] = []
    for it in items or ():
        v = str((it or {}).get("value") or (it or {}).get("name") or "") if isinstance(it, Mapping) else str(it)
        leaf = v.rsplit(".", 1)[-1].upper()
        out.append(leaf if leaf.isalpha() else DYN)
    return out


def _fw_for_di(fq: str, detected_any: Any, rel: str) -> Optional[str]:
    if fq.startswith("org.springframework"):
        return "spring_core"
    if fq.startswith("dagger.hilt") or fq == HILT_VIEWMODEL:
        return "hilt"
    if fq.startswith("dagger."):
        return "hilt" if detected_any("hilt", rel) else "dagger"
    if fq.startswith("io.micronaut"):
        return "micronaut"
    if fq.startswith(("javax.", "jakarta.")):
        for fw in ("quarkus", "micronaut", "spring_core", "hilt", "dagger"):
            if detected_any(fw, rel):
                return fw
        return "jakarta_cdi"
    return None


class _JvmTypes:
    """Internal type identity + supertypes for one language run."""

    def __init__(self) -> None:
        self.type_file: Dict[str, str] = {}             # fq -> file
        self.supers: Dict[str, Set[str]] = {}           # fq -> direct internal supertypes (fq)

    def type_id(self, fq: str) -> Optional[str]:
        from analyzer_store.call_graph_types import make_symbol_id

        f = self.type_file.get(fq)
        return make_symbol_id(f, name=fq) if f else None

    def closure(self, fq: str) -> List[str]:
        out: List[str] = []
        todo = [fq]
        seen: Set[str] = set()
        while todo:
            t = todo.pop()
            if t in seen:
                continue
            seen.add(t)
            out.append(t)
            todo.extend(sorted(self.supers.get(t, ())))
        return out

    def key(self, kind: Optional[str], fq: Optional[str]) -> Optional[str]:
        if not fq:
            return None
        if kind == "internal":
            return self.type_id(fq)
        return f"ext:{fq}"


def jvm_declarative(
    *,
    language: str,
    parse_cache: Mapping[str, Any],
    calls: Sequence[Any] = (),
    detection: Any = None,
) -> Dict[str, List[Any]]:
    def detected(fw: str, rel: str) -> bool:
        return bool(detection is not None and detection.detected_for_file(fw, rel, "maven"))

    man = getattr(detection, "manifests", None)

    def maven_scope(rel: str) -> str:
        return (man.scope_for("maven", rel) if man is not None else None) or "."

    if language == "java":
        j = _Java(parse_cache, detected)
        j.maven_scope = maven_scope
        return j.run()
    if language == "kotlin":
        k = _Kotlin(parse_cache, detected)
        k.maven_scope = maven_scope
        return k.run()
    return {}


class _Common:
    language = ""
    inputs: Tuple[str, ...] = ()

    def __init__(self, detected: Any) -> None:
        self.detected = detected
        self.routes: List[DeclRoute] = []
        self.providers: List[Provider] = []
        self.injections: List[Injection] = []
        self.diags: List[Dict[str, Any]] = []
        self.types = _JvmTypes()
        self.maven_scope = lambda rel: "."   # pass F05: set by jvm_declarative()

    def mw_levels(self, fw: str, rel: str, type_id: Optional[str], target: Mapping[str, Any]) -> List[str]:
        """FW-22 (pass F05): middleware scope keys of a declared route,
        outermost first: the servlet container's filter chain, Spring MVC's
        handler interceptors, the controller type, the handler method."""
        sc = self.maven_scope(rel)
        levels = [f"global:servlet:{sc}"]
        if fw == "spring_web":
            levels.append(f"global:spring_mvc:{sc}")
        if type_id and fw != "servlet":
            levels.append(f"decl:{type_id}")
        if target.get("symbol") and fw != "servlet":
            levels.append(f"method:{target['symbol']}")
        return levels

    def gate(self, fw: str, rel: str, line: Optional[int], raw: str, symbol: Optional[str] = None) -> bool:
        if self.detected(fw, rel):
            return True
        self.diags.append(ff.registrar_unproven_row(
            framework=fw, language=self.language, kind="ROUTE_HANDLER" if fw in (
                "spring_web", "jax_rs", "servlet") else "DI_PROVIDER",
            site={"file": rel, "line": line, "caller_symbol": symbol}, raw=raw,
            rule=f"{ADAPTER}.framework_not_detected"))
        return False

    # -------- routes (shared by Java / Kotlin) --------------------------------
    def type_routes(self, rel: str, owner_fq: str, type_anns: List[Tuple[str, Mapping[str, Any]]],
                    methods: List[Tuple[Optional[int], Dict[str, Any], List[Tuple[str, Mapping[str, Any]]]]],
                    line: Optional[int]) -> None:
        type_id = self.types.type_id(owner_fq)
        if not type_id:
            return
        tfq = {fq for fq, _ in type_anns}
        # ---- Servlet
        for fq, ann in type_anns:
            if fq in SERVLETS and self.gate("servlet", rel, line, f"@{fq}", type_id):
                paths = literal_paths(_member(ann, "value", "urlPatterns")) or [("", ff.UNRESOLVED)]
                self.routes.append(DeclRoute(
                    framework="servlet", language=self.language, mechanism="annotation", file=rel, line=line,
                    target={"status": ff.EXACT, "symbol": type_id, "target_kind": "type", "reason": "servlet_type"},
                    registrar=fq, methods=("*",), paths=paths, rule="servlet.WebServlet", inputs=self.inputs,
                    adapter=ADAPTER, mw_levels=self.mw_levels("servlet", rel, type_id, {})))
        # ---- Spring MVC / WebFlux
        spring_cls = next(((fq, a) for fq, a in type_anns if fq == f"{SPRING_WEB}.RequestMapping"), None)
        is_ctl = bool(tfq & SPRING_CONTROLLERS)
        spring_methods = [(ln, t, [(fq, a) for fq, a in anns if fq in SPRING_MAPPINGS]) for ln, t, anns in methods]
        spring_methods = [m for m in spring_methods if m[2]]
        if spring_methods and not is_ctl:
            self.diags.append({"framework": "spring_web", "language": self.language, "kind": "ROUTE_HANDLER",
                               "status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": owner_fq,
                               "site": {"file": rel, "line": line}, "rule": f"{ADAPTER}.mapping_without_controller"})
        elif spring_methods and self.gate("spring_web", rel, line, f"@RequestMapping {owner_fq}", type_id):
            scope = None
            if spring_cls is not None:
                prefixes = literal_paths(_member(spring_cls[1], "value", "path")) or [("", ff.EXACT)]
                scope = DeclScope(framework="spring_web", language=self.language, mechanism="annotation", file=rel,
                                  line=line, symbol=type_id, registrar=spring_cls[0], prefixes=prefixes,
                                  rule="spring.class_request_mapping", inputs=self.inputs, adapter=ADAPTER)
            for ln, target, anns in spring_methods:
                for fq, ann in anns:
                    verb = SPRING_MAPPINGS[fq]
                    ms = [verb] if verb else (_methods_of(_member(ann, "method")) or ["*"])
                    paths = literal_paths(_member(ann, "value", "path")) or [("", ff.EXACT)]
                    self.routes.append(DeclRoute(
                        framework="spring_web", language=self.language, mechanism="annotation", file=rel, line=ln,
                        target=target, registrar=fq, methods=tuple(ms), paths=paths,
                        rule=f"spring.{fq.rsplit('.', 1)[-1]}", inputs=self.inputs, adapter=ADAPTER, scope=scope,
                        mw_levels=self.mw_levels("spring_web", rel, type_id, target)))
        # ---- JAX-RS
        cls_path = next(((fq, a) for fq, a in type_anns if fq in JAXRS_PATH), None)
        jax_methods = []
        for ln, target, anns in methods:
            verbs = [JAXRS_VERBS[fq] for fq, _ in anns if fq in JAXRS_VERBS]
            mpath = next(((fq, a) for fq, a in anns if fq in JAXRS_PATH), None)
            if verbs:
                jax_methods.append((ln, target, verbs, mpath))
        if jax_methods and self.gate("jax_rs", rel, line, f"@Path {owner_fq}", type_id):
            scope = None
            unknown = None
            if cls_path is not None:
                scope = DeclScope(framework="jax_rs", language=self.language, mechanism="annotation", file=rel,
                                  line=line, symbol=type_id, registrar=cls_path[0],
                                  prefixes=literal_paths(_member(cls_path[1], "value")) or [("", ff.EXACT)],
                                  rule="jaxrs.class_path", inputs=self.inputs, adapter=ADAPTER)
            else:
                unknown = "jaxrs_sub_resource_class"
            for ln, target, verbs, mpath in jax_methods:
                paths = literal_paths(_member(mpath[1], "value")) if mpath else [("", ff.EXACT)]
                self.routes.append(DeclRoute(
                    framework="jax_rs", language=self.language, mechanism="annotation", file=rel, line=ln,
                    target=target, registrar=f"{(mpath or cls_path or ('javax.ws.rs.Path',))[0].rsplit('.', 1)[0]}.{verbs[0]}",
                    methods=tuple(verbs), paths=paths or [("", ff.EXACT)], rule="jaxrs.resource_method",
                    inputs=self.inputs, adapter=ADAPTER, scope=scope, scope_unknown=unknown,
                    mw_levels=self.mw_levels("jax_rs", rel, type_id, target)))
        # ---- Micronaut
        mn_cls = next(((fq, a) for fq, a in type_anns if fq == MN_CONTROLLER), None)
        mn_methods = [(ln, t, [(fq, a) for fq, a in anns if fq in MN_VERBS]) for ln, t, anns in methods]
        mn_methods = [m for m in mn_methods if m[2]]
        if mn_cls is not None and mn_methods and self.gate("micronaut", rel, line, f"@Controller {owner_fq}", type_id):
            scope = DeclScope(framework="micronaut", language=self.language, mechanism="annotation", file=rel,
                              line=line, symbol=type_id, registrar=MN_CONTROLLER,
                              prefixes=literal_paths(_member(mn_cls[1], "value")) or [("/", ff.EXACT)],
                              rule="micronaut.Controller", inputs=self.inputs, adapter=ADAPTER)
            for ln, target, anns in mn_methods:
                for fq, ann in anns:
                    paths = literal_paths(_member(ann, "value", "uri", "uris")) or [("/", ff.EXACT)]
                    self.routes.append(DeclRoute(
                        framework="micronaut", language=self.language, mechanism="annotation", file=rel, line=ln,
                        target=target, registrar=fq, methods=(MN_VERBS[fq],), paths=paths,
                        rule=f"micronaut.{fq.rsplit('.', 1)[-1]}", inputs=self.inputs, adapter=ADAPTER, scope=scope))

    # -------- DI (shared) -------------------------------------------------------
    def type_provider(self, rel: str, owner_fq: str, type_anns: List[Tuple[str, Mapping[str, Any]]],
                      line: Optional[int], *, inject_ctor: bool = False, is_abstract: bool = False) -> Optional[Provider]:
        type_id = self.types.type_id(owner_fq)
        if not type_id or is_abstract:
            return None
        defining = [(fq, a) for fq, a in type_anns
                    if fq in SPRING_STEREOTYPES or fq in CDI_SCOPES or fq in SINGLETONS or fq in MN_BEANS
                    or fq == HILT_VIEWMODEL]
        reg_fq = defining[0][0] if defining else None
        if reg_fq is None and inject_ctor:
            fw0 = "hilt" if self.detected("hilt", rel) else ("dagger" if self.detected("dagger", rel) else None)
            if fw0 is None:
                return None
            reg_fq = "javax.inject.Inject"
        if reg_fq is None:
            return None
        fw = _fw_for_di(reg_fq, self.detected, rel) or "spring_core"
        if not self.gate(fw, rel, line, f"@{reg_fq.rsplit('.', 1)[-1]} {owner_fq}", type_id):
            return None
        names: List[str] = []
        qual = None
        for fq, a in type_anns:
            if fq in SPRING_STEREOTYPES:
                v = _str_member(a, "value")
                if v:
                    names.append(v)
            if fq in QUALIFIERS:
                qual = _str_member(a, "value")
        if fw == "spring_core" and not names:
            simple = owner_fq.rsplit(".", 1)[-1].split("$")[-1]
            names.append(simple[:1].lower() + simple[1:])
        provided = tuple(sorted({k for k in (self.types.type_id(t) for t in self.types.closure(owner_fq)) if k}))
        p = Provider(framework=fw, language=self.language, mechanism="annotation", file=rel, line=line,
                     symbol=type_id, target_kind="type", provided=provided, provided_status=ff.EXACT,
                     registrar=reg_fq, rule=f"{fw}.bean_class", inputs=self.inputs, adapter=ADAPTER,
                     qualifier=qual, names=tuple(names),
                     primary=any(fq in (SPRING_PRIMARY, MN_PRIMARY) for fq, _ in type_anns))
        self.providers.append(p)
        return p

    def finish(self, receiver_calls: Iterable[Mapping[str, Any]] = ()) -> Dict[str, List[Any]]:
        regs, rels, decls, _res = di_records(self.providers, self.injections)
        return {
            "registrations": compose_declared(self.routes) + regs,
            "relations": rels,
            "declarations": decls,
            "diagnostics": self.diags,
            "receiver_calls": list(receiver_calls),
        }


# ---------------------------------------------------------------------------
# Java
# ---------------------------------------------------------------------------

class _Java(_Common):
    language = "java"
    inputs = ("javaparser.annotation_facts", "java.imports", "java.call_graph_index")

    def __init__(self, parse_cache: Mapping[str, Any], detected: Any) -> None:
        super().__init__(detected)
        from analyzer.java import java_call_graph as jcg

        self.pc = parse_cache
        self.jcg = jcg
        self.idx = jcg._build_index(parse_cache)
        for fq, f in self.idx.type_file_by_fq.items():
            self.types.type_file[fq] = f
        for fid in sorted(parse_cache):
            pf = parse_cache[fid]
            for ent in getattr(pf, "class_supertypes", None) or ():
                if not isinstance(ent, Mapping):
                    continue
                owner = str(ent.get("owner_fq") or "")
                raws = list(ent.get("extends_raw") or ())
                fqs = list(ent.get("extends_fq") or ())
                for i, raw in enumerate(raws or fqs):
                    fq = fqs[i] if i < len(fqs) and fqs[i] else None
                    k, fq2 = self.resolve_type(fid, owner, fq or raw)
                    if k == "internal":
                        self.types.supers.setdefault(owner, set()).add(fq2)
            for ent in getattr(pf, "type_interfaces", None) or ():
                if not isinstance(ent, Mapping):
                    continue
                owner = str(ent.get("owner_fq") or "")
                for si in ent.get("superinterfaces") or ():
                    if not isinstance(si, Mapping):
                        continue
                    k, fq2 = self.resolve_type(fid, owner, str(si.get("fq") or si.get("raw") or ""))
                    if k == "internal":
                        self.types.supers.setdefault(owner, set()).add(fq2)

    def resolve_type(self, fid: str, owner: str, written: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
        if not written:
            return None, None
        jcg = self.jcg
        w = jcg._strip_type_args(str(written)).strip().rstrip("[]").replace("...", "")
        if not w:
            return None, None
        if w in self.idx.type_file_by_fq:
            return "internal", w
        state, fq, _d = jcg._resolve_type_name(self.idx, fid, owner, w)
        if state == jcg._SUPER_INTERNAL and fq:
            return "internal", fq
        first, _, rest = w.partition(".")
        imported = self.idx.file_type_imports.get(fid, {}).get(first)
        if imported and imported.rpartition(".")[0] not in self.idx.internal_packages:
            return "external", f"{imported}.{rest}" if rest else imported
        if w in JVM_LANG_TYPES:
            return "external", f"java.lang.{w}" if w[:1].isupper() else w
        if "." in w and w.split(".")[0].islower():
            return "external", w
        return None, None

    def ann_fq(self, fid: str, ann: Mapping[str, Any]) -> Optional[str]:
        fq = ann.get("fq")
        name = str(ann.get("name") or "")
        if fq:
            return str(fq)
        if "." in name and name.split(".")[0].islower():
            return name
        if "." in name:
            first, _, rest = name.partition(".")
            imp = self.idx.file_type_imports.get(fid, {}).get(first)
            return f"{imp}.{rest}" if imp else None
        imp = self.idx.file_type_imports.get(fid, {}).get(name)
        if imp:
            return imp
        pkg = self.idx.file_pkg.get(fid, "")
        if (f"{pkg}.{name}" if pkg else name) in self.idx.type_file_by_fq:
            return None
        cands = sorted({f"{p}.{name}" for p in self.idx.file_wildcard_imports.get(fid, ()) if f"{p}.{name}" in KNOWN})
        return cands[0] if len(cands) == 1 else None

    def anns(self, fid: str, fact: Mapping[str, Any]) -> List[Tuple[str, Mapping[str, Any]]]:
        out = []
        for a in fact.get("annotations") or ():
            if isinstance(a, Mapping):
                fq = self.ann_fq(fid, a)
                if fq:
                    out.append((fq, a))
        return out

    def method_symbol(self, fid: str, owner: str, name: str, param_types: Any) -> str:
        from analyzer_store.call_graph_types import make_symbol_id

        namer = self.idx.namers.get(fid)
        member = namer.member(owner, name, param_types) if namer is not None else name
        return make_symbol_id(fid, name=f"{owner}.{member}")

    def qualifier(self, anns: List[Tuple[str, Mapping[str, Any]]]) -> Optional[str]:
        for fq, a in anns:
            if fq in QUALIFIERS:
                return _str_member(a, "value")
        return None

    def run(self) -> Dict[str, List[Any]]:
        from analyzer_store.call_graph_types import make_symbol_id

        idx = self.idx
        bean_classes: Dict[str, Provider] = {}
        # (owner_fq, field name) -> injection (field / ctor-bound)
        field_inj: Dict[Tuple[str, str], List[Injection]] = {}
        # (owner_fq, type key) -> constructor injections whose parameter name
        # is unknown (javaparser emits no parameter names for unannotated
        # constructor parameters): a field receiver binds to one only when it
        # is the ONLY constructor injection of that declared type
        ctor_by_type: Dict[Tuple[str, str], List[Injection]] = {}
        for fid in sorted(self.pc):
            pf = self.pc[fid]
            facts = [f for f in getattr(pf, "annotation_facts", None) or () if isinstance(f, Mapping)]
            by_owner: Dict[str, Dict[str, Any]] = {}
            for f in facts:
                owner = str(f.get("owner_fq") or "")
                slot = by_owner.setdefault(owner, {"type": [], "line": None, "methods": [], "fields": [], "params": [],
                                                   "ctors": []})
                anns = self.anns(fid, f)
                tk = f.get("target_kind")
                if tk == "type":
                    slot["type"] = anns
                    slot["line"] = f.get("line")
                elif tk == "method":
                    slot["methods"].append((f, anns))
                elif tk == "constructor":
                    slot["ctors"].append((f, anns))
                elif tk == "field":
                    slot["fields"].append((f, anns))
                elif tk == "parameter":
                    slot["params"].append((f, anns))
            ctor_decls: Dict[str, List[Mapping[str, Any]]] = {}
            for d in getattr(pf, "constructor_decls", None) or ():
                if isinstance(d, Mapping):
                    ctor_decls.setdefault(str(d.get("owner_fq") or ""), []).append(d)
            owners = sorted(set(by_owner) | set(ctor_decls))
            for owner in owners:
                slot = by_owner.get(owner) or {"type": [], "line": None, "methods": [], "fields": [], "params": [],
                                               "ctors": []}
                if owner not in idx.type_file_by_fq:
                    continue
                line = slot["line"]
                methods = []
                for f, anns in slot["methods"]:
                    sym = self.method_symbol(fid, owner, str(f.get("name") or ""), f.get("param_types"))
                    methods.append((f.get("line"), {"status": ff.EXACT, "symbol": sym, "reason": "java_annotated_method"},
                                    anns))
                self.type_routes(fid, owner, slot["type"], methods, line)
                # ---- DI providers
                ctor_anns = {tuple(f.get("param_types") or ()): anns for f, anns in slot["ctors"]}
                inject_ctor = any(any(fq in INJECTS for fq, _ in anns) for anns in ctor_anns.values())
                p = self.type_provider(fid, owner, slot["type"], line, inject_ctor=inject_ctor)
                if p is not None:
                    bean_classes[owner] = p
                params_by_member: Dict[Tuple[str, Tuple[str, ...], int], List[Tuple[str, Mapping[str, Any]]]] = {}
                for f, anns in slot["params"]:
                    params_by_member[(str(f.get("name") or ""), tuple(f.get("param_types") or ()),
                                      int(f.get("param_index") or 0))] = anns
                # @Bean / @Produces / @Provides / @Binds methods
                for f, anns in slot["methods"]:
                    afq = {fq for fq, _ in anns}
                    reg = next((x for x in (SPRING_BEAN, *sorted(PRODUCES), DAGGER_PROVIDES, DAGGER_BINDS,
                                            "io.micronaut.context.annotation.Bean") if x in afq), None)
                    if reg is None:
                        continue
                    fw = _fw_for_di(reg, self.detected, fid) or "spring_core"
                    mname = str(f.get("name") or "")
                    sym = self.method_symbol(fid, owner, mname, f.get("param_types"))
                    if not self.gate(fw, fid, f.get("line"), f"@{reg.rsplit('.', 1)[-1]} {owner}.{mname}", sym):
                        continue
                    produced, pstatus = self.produced_type(fid, owner, mname, reg, f)
                    bean_names = []
                    for fq, a in anns:
                        if fq == SPRING_BEAN:
                            v = _member(a, "name", "value")
                            bean_names += [t for t, st in literal_paths(v) if st == ff.EXACT]
                    if fw == "spring_core" and not bean_names:
                        bean_names = [mname]
                    self.providers.append(Provider(
                        framework=fw, language="java", mechanism="annotation", file=fid, line=f.get("line"),
                        symbol=sym, target_kind="callable", provided=produced, provided_status=pstatus,
                        registrar=reg, rule=f"{fw}.provider_method", inputs=self.inputs, adapter=ADAPTER,
                        qualifier=self.qualifier(anns), names=tuple(bean_names),
                        primary=bool(afq & {SPRING_PRIMARY, MN_PRIMARY})))
                    if reg != DAGGER_BINDS:
                        for i, t in enumerate(f.get("param_types") or ()):
                            self.add_injection(fid, owner, sym, "provider_param", t, fw, reg,
                                               params_by_member.get((mname, tuple(f.get("param_types") or ()), i), []),
                                               f.get("line"), index=i)
                # ---- DI injection points
                for f, anns in slot["fields"]:
                    reg = next((fq for fq, _ in anns if fq in INJECTS), None)
                    if reg is None:
                        continue
                    fw = _fw_for_di(reg, self.detected, fid) or "spring_core"
                    fname = str(f.get("name") or "")
                    inj = self.add_injection(fid, owner, make_symbol_id(fid, name=f"{owner}.{fname}"), "field",
                                             f.get("field_type"), fw, reg, anns, f.get("line"), name=fname, member=fname)
                    if inj is not None:
                        field_inj.setdefault((owner, fname), []).append(inj)
                for f, anns in slot["methods"]:
                    reg = next((fq for fq, _ in anns if fq in INJECTS), None)
                    if reg is None:
                        continue
                    fw = _fw_for_di(reg, self.detected, fid) or "spring_core"
                    mname = str(f.get("name") or "")
                    ptypes = list(f.get("param_types") or ())
                    sym = self.method_symbol(fid, owner, mname, ptypes)
                    kind = "setter" if mname.startswith("set") and len(ptypes) == 1 else "method_param"
                    for i, t in enumerate(ptypes):
                        self.add_injection(fid, owner, sym, kind, t, fw, reg,
                                           params_by_member.get((mname, tuple(ptypes), i), []), f.get("line"), index=i)
                ctors = ctor_decls.get(owner, [])
                chosen: List[Tuple[Mapping[str, Any], str]] = []
                for d in ctors:
                    anns = ctor_anns.get(tuple(d.get("param_types") or ()), [])
                    reg = next((fq for fq, _ in anns if fq in INJECTS), None)
                    if reg:
                        chosen.append((d, reg))
                if not chosen and p is not None and p.framework in ("spring_core", "micronaut") and len(ctors) == 1 \
                        and ctors[0].get("param_types"):
                    chosen = [(ctors[0], "implicit_single_constructor")]
                for d, reg in chosen[:1] if len(chosen) == 1 else []:
                    fw = _fw_for_di(reg, self.detected, fid) if reg != "implicit_single_constructor" else p.framework  # type: ignore[union-attr]
                    fw = fw or "spring_core"
                    ptypes = list(d.get("param_types") or ())
                    sym = self.method_symbol(fid, owner, "<init>", ptypes)
                    pnames = self.ctor_param_names(fid, owner, ptypes)
                    for i, t in enumerate(ptypes):
                        pname = pnames[i] if i < len(pnames) else None
                        inj = self.add_injection(fid, owner, sym, "constructor_param", t, fw, reg,
                                                 params_by_member.get(("<init>", tuple(ptypes), i), []),
                                                 slot["line"], index=i, name=pname, member=pname)
                        if inj is not None and pname:
                            field_inj.setdefault((owner, pname), []).append(inj)
                        elif inj is not None and inj.type_key:
                            ctor_by_type.setdefault((owner, inj.type_key), []).append(inj)
        self.providers.extend(_persistence_providers(self, "java"))
        regs_rels = self.finish()
        res = {id(r.injection): r for r in di_records(self.providers, self.injections)[3]}
        regs_rels["receiver_calls"] = self.receiver_calls(field_inj, ctor_by_type, res)
        return regs_rels

    def ctor_param_names(self, fid: str, owner: str, ptypes: Sequence[str]) -> List[Optional[str]]:
        """Constructor parameter names: from annotated-parameter facts and
        the constructor body's own argument facts are not available, so
        names come from the method_calls that pass a parameter inside the
        constructor (`decl: param`) -- unknown names stay None."""
        names: Dict[int, str] = {}
        for f in getattr(self.pc[fid], "annotation_facts", None) or ():
            if isinstance(f, Mapping) and f.get("target_kind") == "parameter" and f.get("name") == "<init>" \
                    and tuple(f.get("param_types") or ()) == tuple(ptypes) and f.get("param_name"):
                names[int(f.get("param_index") or 0)] = str(f["param_name"])
        for d in getattr(self.pc[fid], "constructor_decls", None) or ():
            if isinstance(d, Mapping) and d.get("owner_fq") == owner and tuple(d.get("param_types") or ()) == tuple(ptypes):
                for i, n in enumerate(d.get("param_names") or ()):
                    names.setdefault(i, str(n))
        return [names.get(i) for i in range(len(ptypes))]

    def produced_type(self, fid: str, owner: str, mname: str, reg: str, f: Mapping[str, Any]) -> Tuple[Tuple[str, ...], str]:
        """Java has no return-type facts: a `@Binds` method provides its
        parameter's type is NOT assumed; the producer hint (the body returns
        exactly one constructed type) is the produced type."""
        for h in getattr(self.pc[fid], "producer_hints", None) or ():
            if isinstance(h, Mapping) and h.get("owner_fq") == owner and h.get("name") == mname and h.get("type_simple"):
                k, fq = self.resolve_type(fid, owner, str(h["type_simple"]))
                if k == "internal" and fq:
                    keys = tuple(sorted({x for x in (self.types.type_id(t) for t in self.types.closure(fq)) if x}))
                    return keys, ff.EXACT
                if k == "external" and fq:
                    return (f"ext:{fq}",), ff.EXACT
        return (), ff.UNRESOLVED

    def add_injection(self, fid: str, owner: str, consumer: str, site_kind: str, written: Optional[str], fw: str,
                      reg: str, anns: Sequence[Tuple[str, Mapping[str, Any]]], line: Optional[int], *,
                      index: Optional[int] = None, name: Optional[str] = None,
                      member: Optional[str] = None) -> Optional[Injection]:
        if not self.detected(fw, fid):
            return None
        k, fq = self.resolve_type(fid, owner, written)
        inj = Injection(framework=fw, language="java", file=fid, line=line, consumer=consumer,
                        owner=self.types.type_id(owner), site_kind=site_kind, type_key=self.types.key(k, fq),
                        type_raw=str(written) if written else None, registrar=reg, rule=f"{fw}.{site_kind}",
                        adapter=ADAPTER, qualifier=self.qualifier(list(anns)), name=name, index=index, member=member,
                        unresolved_reason=None if k else "unsupported_form")
        self.injections.append(inj)
        return inj

    def receiver_calls(self, field_inj: Mapping[Tuple[str, str], List[Injection]],
                       ctor_by_type: Mapping[Tuple[str, str], List[Injection]],
                       res: Mapping[int, Any]) -> List[Dict[str, Any]]:
        jcg = self.jcg
        idx = self.idx
        out: List[Dict[str, Any]] = []
        for fid in sorted(self.pc):
            for rec in getattr(self.pc[fid], "method_calls", None) or ():
                if not isinstance(rec, Mapping) or rec.get("receiver_decl") != "field":
                    continue
                owner = str(rec.get("caller_owner_fq") or "")
                field = str(rec.get("receiver_name") or "")
                if field.startswith("this."):
                    field = field[5:]
                k, fq = self.resolve_type(fid, owner, rec.get("receiver_decl_type"))
                tkey = self.types.key(k, fq)
                injs = field_inj.get((owner, field)) or []
                if not injs and tkey:
                    by_type = ctor_by_type.get((owner, tkey)) or []
                    injs = by_type if len(by_type) == 1 else []
                provs: Dict[Optional[str], Optional[Provider]] = {}
                for inj in injs:
                    r = res.get(id(inj))
                    if r is None or r.status != ff.EXACT or r.provider is None or inj.type_key != tkey:
                        provs[None] = None
                        continue
                    provs[r.provider.symbol] = r.provider
                if len(provs) != 1 or None in provs:
                    continue
                prov = next(iter(provs.values()))
                if prov is None:
                    continue
                impl = self.impl_class(prov)
                if impl is None:
                    continue
                sym = self.declared_method(impl, str(rec.get("name") or ""), len(rec.get("args") or ()) if rec.get("args") is not None else int(rec.get("arg_count") or 0))
                if sym is None:
                    continue
                out.append({"caller_symbol": make_caller(jcg, idx, fid, rec), "line": int(rec.get("line") or 0),
                            "callee_name": str(rec.get("name") or ""), "receiver": str(rec.get("receiver_name") or ""),
                            "callee_symbol": sym})
        return out

    def impl_class(self, prov: Provider) -> Optional[str]:
        if prov.target_kind == "type":
            fq = prov.symbol.split("#", 1)[1]
            return fq if fq in self.idx.type_file_by_fq else None
        # provider method: the concrete produced type (first provided type is
        # the concrete class: the closure starts at it)
        concrete = [t for t in prov.provided if "#" in t]
        if not concrete:
            return None
        cands = [t.split("#", 1)[1] for t in concrete]
        leaves = [c for c in cands if not any(c in self.types.supers.get(o, ()) for o in cands)]
        return leaves[0] if len(leaves) == 1 else None

    def declared_method(self, impl: str, name: str, nargs: int) -> Optional[str]:
        jcg = self.jcg
        cur: Optional[str] = impl
        seen: Set[str] = set()
        while cur and cur not in seen:
            seen.add(cur)
            decls = [d for d in self.idx.class_methods.get(cur, {}).get(name, []) if jcg._arg_count_matches(d, nargs)]
            syms = sorted({jcg._decl_symbol(self.idx, cur, name, d) for d in decls})
            if len(syms) == 1:
                return syms[0]
            if len(syms) > 1:
                return None
            cur = self.idx.class_supertype.get(cur)
        return None


def make_caller(jcg: Any, idx: Any, fid: str, rec: Mapping[str, Any]) -> str:
    from analyzer_store.call_graph_types import make_symbol_id

    return make_symbol_id(fid, name=f"{rec.get('caller_owner_fq')}.{jcg._caller_member_name(idx, fid, rec)}")


# ---------------------------------------------------------------------------
# Kotlin
# ---------------------------------------------------------------------------

class _Kotlin(_Common):
    language = "kotlin"
    inputs = ("kotlinparser.annotation_facts", "kotlin.imports")

    def __init__(self, parse_cache: Mapping[str, Any], detected: Any) -> None:
        super().__init__(detected)
        self.pc = parse_cache
        self.pkg_of: Dict[str, str] = {}
        self.explicit: Dict[str, Dict[str, str]] = {}
        self.stars: Dict[str, List[str]] = {}
        for fid in sorted(parse_cache):
            pf = parse_cache[fid]
            pkg = str(getattr(pf, "package_name", "") or "")
            self.pkg_of[fid] = pkg
            ex: Dict[str, str] = {}
            st: List[str] = []
            for imp in getattr(pf, "imports", None) or ():
                path = str(getattr(imp, "path", "") or "")
                if getattr(imp, "is_wildcard", False):
                    st.append(path[:-2] if path.endswith(".*") else path)
                elif path:
                    ex[str(getattr(imp, "alias", None) or path.rsplit(".", 1)[-1])] = path
            self.explicit[fid] = ex
            self.stars[fid] = sorted(set(st))
            for c in list(getattr(pf, "classes", None) or ()) + list(getattr(pf, "objects", None) or ()) \
                    + list(getattr(pf, "interfaces", None) or ()):
                fq = str(getattr(c, "fq_name", "") or "")
                if fq:
                    self.types.type_file.setdefault(fq, fid)
        for fid in sorted(parse_cache):
            for c in list(getattr(parse_cache[fid], "classes", None) or ()) + list(getattr(parse_cache[fid], "objects", None) or ()):
                fq = str(getattr(c, "fq_name", "") or "")
                for st in getattr(c, "super_types", None) or ():
                    k, sfq = self.resolve_type(fid, str(st))
                    if k == "internal":
                        self.types.supers.setdefault(fq, set()).add(sfq)

    def resolve_type(self, fid: str, written: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
        from analyzer_store.kotlin_symbol_identity import normalize_type_text

        if not written:
            return None, None
        w = normalize_type_text(written) or ""
        w = w.split("<", 1)[0].rstrip("?").strip()
        if not w or w.startswith("("):
            return None, None
        if w in self.types.type_file:
            return "internal", w
        first, _, rest = w.partition(".")
        if first in self.explicit.get(fid, {}):
            fq = self.explicit[fid][first] + (f".{rest}" if rest else "")
            return ("internal" if fq in self.types.type_file else "external"), fq
        pkg = self.pkg_of.get(fid, "")
        cand = f"{pkg}.{w}" if pkg else w
        if cand in self.types.type_file:
            return "internal", cand
        for p in self.stars.get(fid, ()):
            if f"{p}.{w}" in self.types.type_file:
                return "internal", f"{p}.{w}"
        if w in JVM_LANG_TYPES:
            return "external", f"kotlin.{w}"
        return None, None

    def ann_fq(self, fid: str, ann: Mapping[str, Any]) -> Optional[str]:
        if ann.get("fq"):
            return str(ann["fq"])
        name = str(ann.get("name") or "")
        if "." in name and name.split(".")[0].islower():
            return name
        if name in self.explicit.get(fid, {}):
            return self.explicit[fid][name]
        pkg = self.pkg_of.get(fid, "")
        if (f"{pkg}.{name}" if pkg else name) in self.types.type_file:
            return None
        cands = sorted({f"{p}.{name}" for p in self.stars.get(fid, ()) if f"{p}.{name}" in KNOWN})
        return cands[0] if len(cands) == 1 else None

    def anns(self, fid: str, fact: Mapping[str, Any]) -> List[Tuple[str, Mapping[str, Any]]]:
        out = []
        for a in fact.get("annotations") or ():
            if isinstance(a, Mapping):
                fq = self.ann_fq(fid, a)
                if fq:
                    out.append((fq, a))
        return out

    def run(self) -> Dict[str, List[Any]]:
        from analyzer_store.call_graph_types import make_symbol_id
        from analyzer_store.kotlin_symbol_identity import function_symbol_name, overloaded_groups

        for fid in sorted(self.pc):
            pf = self.pc[fid]
            raw = getattr(pf, "raw", None) or {}
            facts = [f for f in (raw.get("annotation_facts") if isinstance(raw, Mapping) else None) or ()
                     if isinstance(f, Mapping)]
            if not facts:
                continue
            pkg = self.pkg_of.get(fid, "")
            functions = list(getattr(pf, "functions", None) or ())
            overloaded = overloaded_groups(functions)
            fns_by_fq: Dict[str, List[Any]] = {}
            for fn in functions:
                fns_by_fq.setdefault(str(getattr(fn, "fq_name", "") or ""), []).append(fn)
            props = {str(getattr(p, "fq_name", "") or ""): p for p in getattr(pf, "properties", None) or ()}
            by_owner: Dict[str, Dict[str, Any]] = {}
            for f in facts:
                owner = str(f.get("owner_fq") or "")
                slot = by_owner.setdefault(owner, {"type": [], "line": None, "methods": [], "props": [], "params": []})
                anns = self.anns(fid, f)
                tk = f.get("target_kind")
                if tk == "type":
                    slot["type"], slot["line"] = anns, f.get("line")
                elif tk == "function":
                    slot["methods"].append((f, anns))
                elif tk == "property":
                    slot["props"].append((f, anns))
                elif tk == "parameter":
                    slot["params"].append((f, anns))

            def fn_target(fq: str) -> Tuple[Dict[str, Any], Optional[Any]]:
                cands = fns_by_fq.get(fq, [])
                syms = sorted({f"{fid}#{n}" for n in (function_symbol_name(fn, pkg, overloaded) for fn in cands) if n})
                if len(syms) == 1:
                    return {"status": ff.EXACT, "symbol": syms[0], "reason": "kotlin_annotated_function"}, cands[0]
                if len(syms) >= 2:
                    return {"status": ff.AMBIGUOUS, "candidates": syms, "reason": "kotlin_overloaded_function"}, None
                return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": fq}, None

            for owner in sorted(by_owner):
                slot = by_owner[owner]
                if owner not in self.types.type_file:
                    continue
                line = slot["line"]
                methods = [(f.get("line"), fn_target(str(f.get("name") or ""))[0], anns) for f, anns in slot["methods"]]
                self.type_routes(fid, owner, slot["type"], methods, line)
                self.type_provider(fid, owner, slot["type"], line)
                for f, anns in slot["methods"]:
                    afq = {fq for fq, _ in anns}
                    reg = next((x for x in (SPRING_BEAN, *sorted(PRODUCES), DAGGER_PROVIDES, DAGGER_BINDS,
                                            "io.micronaut.context.annotation.Bean") if x in afq), None)
                    if reg is None:
                        continue
                    target, fn = fn_target(str(f.get("name") or ""))
                    if target["status"] != ff.EXACT or fn is None:
                        continue
                    fw = _fw_for_di(reg, self.detected, fid) or "spring_core"
                    if not self.gate(fw, fid, f.get("line"), f"@{reg.rsplit('.', 1)[-1]}", target["symbol"]):
                        continue
                    k, rfq = self.resolve_type(fid, getattr(fn, "return_type", None))
                    if k == "internal":
                        provided = tuple(sorted({x for x in (self.types.type_id(t) for t in self.types.closure(rfq)) if x}))
                        pst = ff.EXACT
                    elif k == "external":
                        provided, pst = (f"ext:{rfq}",), ff.EXACT
                    else:
                        provided, pst = (), ff.UNRESOLVED
                    names = [str(getattr(fn, "name", "") or "")] if fw == "spring_core" else []
                    qual = next((_str_member(a, "value") for q, a in anns if q in QUALIFIERS), None)
                    self.providers.append(Provider(
                        framework=fw, language="kotlin", mechanism="annotation", file=fid, line=f.get("line"),
                        symbol=target["symbol"], target_kind="callable", provided=provided, provided_status=pst,
                        registrar=reg, rule=f"{fw}.provider_method", inputs=self.inputs, adapter=ADAPTER,
                        qualifier=qual, names=tuple(names), primary=bool(afq & {SPRING_PRIMARY, MN_PRIMARY})))
                    if reg != DAGGER_BINDS:
                        ptypes = list(getattr(fn, "value_parameter_types", None) or ())
                        pnames = list(getattr(fn, "value_parameter_names", None) or ())
                        for i, t in enumerate(ptypes):
                            self.injection(fid, owner, target["symbol"], "provider_param", t, fw, reg, [], f.get("line"),
                                           index=i, name=pnames[i] if i < len(pnames) else None)
                for f, anns in slot["props"]:
                    reg = next((fq for fq, _ in anns if fq in INJECTS), None)
                    if reg is None:
                        continue
                    fw = _fw_for_di(reg, self.detected, fid) or "spring_core"
                    pfq = str(f.get("name") or "")
                    prop = props.get(pfq)
                    pname = pfq.rsplit(".", 1)[-1]
                    self.injection(fid, owner, make_symbol_id(fid, name=pfq), "field",
                                   getattr(prop, "type_ref", None) if prop is not None else None, fw, reg, anns,
                                   f.get("line"), name=pname, member=pname)
                for f, anns in slot["params"]:
                    # annotated constructor / function parameters (@Qualifier-only
                    # parameters of an un-annotated primary constructor carry no
                    # type facts: LIMITATION, see the pass note)
                    reg = next((fq for fq, _ in anns if fq in INJECTS), None)
                    if reg is None:
                        continue
        self.providers.extend(_persistence_providers(self, "kotlin"))
        return self.finish()

    def injection(self, fid: str, owner: str, consumer: str, site_kind: str, written: Optional[str], fw: str, reg: str,
                  anns: Sequence[Tuple[str, Mapping[str, Any]]], line: Optional[int], *, index: Optional[int] = None,
                  name: Optional[str] = None, member: Optional[str] = None) -> None:
        if not self.detected(fw, fid):
            return
        k, fq = self.resolve_type(fid, written)
        self.injections.append(Injection(
            framework=fw, language="kotlin", file=fid, line=line, consumer=consumer, owner=self.types.type_id(owner),
            site_kind=site_kind, type_key=self.types.key(k, fq), type_raw=str(written) if written else None,
            registrar=reg, rule=f"{fw}.{site_kind}", adapter=ADAPTER,
            qualifier=next((_str_member(a, "value") for q, a in anns if q in QUALIFIERS), None),
            name=name, index=index, member=member, unresolved_reason=None if k else "unsupported_form"))
