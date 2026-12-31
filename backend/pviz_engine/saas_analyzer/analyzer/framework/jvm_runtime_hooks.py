# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/jvm_runtime_hooks.py
"""
JVM ordering, lifecycle, events, schedules, commands and deployment
manifests (campaign PVIZ-FRAMEWORK-20261020, pass F05: FW-22 / FW-23 /
FW-24), for Java and Kotlin, from the F02 annotation member facts, the
parsers' supertype facts and the Java call facts. Type / annotation identity
reuses the F03 declarative adapter's Java / Kotlin scoping
(`jvm_declarative._Java` / `_Kotlin`: an annotation or supertype proves
nothing unless its fully qualified identity is import-proven).

Lifecycle contracts (FW-23)
  A method declared by a class whose supertype closure (internal supertypes
  followed, then their EXTERNAL supertypes) contains an import-proven
  framework contract type is a LIFECYCLE_HOOK with its phase: Android
  `Activity` / `AppCompatActivity` / `ComponentActivity` / `Fragment` /
  `Service` / `BroadcastReceiver` / `Application` / `ViewModel`, Servlet
  `HttpServlet` / `GenericServlet` / `Filter` / `ServletContextListener`,
  JavaFX `Application`, Spring `InitializingBean` / `DisposableBean` /
  `SmartLifecycle` / `Lifecycle` / `HandlerInterceptor` /
  `OncePerRequestFilter` / `GenericFilterBean`. A same-named local base
  class (`com.x.fake.Activity`) proves nothing. Annotation hooks:
  `@PostConstruct` / `@PreDestroy` (javax / jakarta.annotation; liveness
  legacy_leaf: the PASS-17 leaf table already credits them), JUnit 5
  `@BeforeAll / @BeforeEach / @Test / @ParameterizedTest / @RepeatedTest /
  @TestFactory / @TestTemplate / @AfterEach / @AfterAll` (phase + `test_owner`
  for the affected-test mapping). FRAMEWORK_LIFECYCLE owner -> hook relations
  carry the phase rank (`order`).

Events / schedules / commands (FW-24)
  subscribers  Spring `@EventListener` / `@TransactionalEventListener` (key =
               `classes` / `value` class literal, else the first parameter
               type), `ApplicationListener<E>.onApplicationEvent` (key E);
               Micronaut `@EventListener` / `ApplicationEventListener<E>`;
               CDI `@Observes` / `@ObservesAsync` parameters (Quarkus /
               Jakarta); Vert.x `EventBus.consumer / localConsumer("addr", h)`.
  publishers   (Java call facts, receiver typed by its declaration)
               Spring `ApplicationEventPublisher / ApplicationContext
               .publishEvent(new E())`, Micronaut `ApplicationEventPublisher
               .publishEvent`, CDI `Event<E>.fire / fireAsync`, Vert.x
               `EventBus.publish / send / request("addr")` (also through
               `vertx.eventBus()` inside an `AbstractVerticle`).
  schedules    `@Scheduled` (Spring / Quarkus / Micronaut members; liveness
               legacy_leaf for the PASS-17 `Scheduled` leaf).
  commands     Spring Boot `CommandLineRunner` / `ApplicationRunner.run`.

Middleware (FW-22, ordering engine)
  servlet filters  a Spring stereotype class whose supertypes contain
               `Filter` / `OncePerRequestFilter` / `GenericFilterBean` (scope
               `global:servlet:<maven scope>`, precedence = literal
               `@Order(n)`, missing -> order UNRESOLVED); `@WebFilter(urls)`
               (matcher = servlet url pattern); web.xml `<filter-mapping>`
               (document order = EXACT precedence).
  interceptors `InterceptorRegistry.addInterceptor(new X())` +
               `.addPathPatterns("..")` (ant matcher) inside one body ->
               source order EXACT (scope `global:spring_mvc:<scope>`).
  security     a Spring `@Bean` method taking `HttpSecurity` (the
               SecurityFilterChain bean): phase security_filter_chain;
               literal `requestMatchers / securityMatcher` patterns and
               `addFilterBefore / After / At(new F(), Anchor.class)` filters
               recorded (custom filters are MIDDLEWARE with their anchor).
  Routes of Spring MVC / JAX-RS / Servlet declare their levels
  (jvm_declarative `mw_levels`); Ktor `install(..)` is in jvm_adapter.

Manifests (FW-23)
  AndroidManifest.xml  `<application> / <activity> / <service> /
               <receiver> / <provider android:name>` -> RUNTIME_ENTRY
               (entry_kind, launcher), receiver `<intent-filter><action>` ->
               EVENT_SUBSCRIBER (bus android_broadcast, target onReceive).
               Names resolve against the manifest `package` / module gradle
               `namespace`.
  web.xml      `<servlet>` + `<servlet-mapping>` -> ROUTE_HANDLER (type
               target, mechanism config_file); `<filter>` + mapping ->
               MIDDLEWARE; `<listener>` -> LIFECYCLE_HOOK.
  XML is read with the stdlib parser after a bounded size check; a document
  declaring a DTD / entities is not read (diagnostics row).
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer.framework import ordering
from analyzer.framework.events import EventFacts, schedule_value
from analyzer_store import framework_facts as ff

ADAPTER = "jvm.runtime_hooks@1"
MAX_XML_BYTES = 1_000_000

_ACTIVITY = {"onCreate": ("create", 1), "onStart": ("start", 2), "onRestart": ("restart", 2), "onResume": ("resume", 3),
             "onPause": ("pause", 5), "onStop": ("stop", 6), "onDestroy": ("destroy", 9),
             "onSaveInstanceState": ("save_state", 5), "onNewIntent": ("new_intent", 3),
             "onActivityResult": ("activity_result", 3)}
_FRAGMENT = dict(_ACTIVITY, onAttach=("attach", 0), onCreateView=("create_view", 1), onViewCreated=("view_created", 1),
                 onDestroyView=("destroy_view", 8), onDetach=("detach", 9))
_SERVICE = {"onCreate": ("create", 1), "onStartCommand": ("start_command", 2), "onBind": ("bind", 2),
            "onUnbind": ("unbind", 7), "onDestroy": ("destroy", 9)}
_SERVLET = {"init": ("init", 1), "service": ("service", 2), "doGet": ("request", 3), "doPost": ("request", 3),
            "doPut": ("request", 3), "doDelete": ("request", 3), "doHead": ("request", 3), "doOptions": ("request", 3),
            "doPatch": ("request", 3), "destroy": ("destroy", 9)}
_FILTER = {"init": ("init", 1), "doFilter": ("filter", 3), "destroy": ("destroy", 9)}
_SPRING_FILTER = {"doFilterInternal": ("filter", 3), "doFilter": ("filter", 3), "initFilterBean": ("init", 1),
                  "shouldNotFilter": ("filter_match", 2)}
_FX = {"init": ("init", 1), "start": ("start", 2), "stop": ("stop", 9)}

# external contract type -> (framework, kind, {method: (phase, rank)})
CONTRACTS: Dict[str, Tuple[str, str, Dict[str, Tuple[str, int]]]] = {}
for _t in ("android.app.Activity", "androidx.appcompat.app.AppCompatActivity", "androidx.activity.ComponentActivity",
           "androidx.fragment.app.FragmentActivity", "androidx.core.app.ComponentActivity"):
    CONTRACTS[_t] = ("android", "LIFECYCLE_HOOK", _ACTIVITY)
for _t in ("android.app.Fragment", "androidx.fragment.app.Fragment"):
    CONTRACTS[_t] = ("android", "LIFECYCLE_HOOK", _FRAGMENT)
CONTRACTS["android.app.Service"] = ("android", "LIFECYCLE_HOOK", _SERVICE)
CONTRACTS["android.content.BroadcastReceiver"] = ("android", "LIFECYCLE_HOOK", {"onReceive": ("receive", 2)})
CONTRACTS["android.app.Application"] = ("android", "LIFECYCLE_HOOK", {"onCreate": ("create", 1),
                                                                      "onTerminate": ("terminate", 9),
                                                                      "onLowMemory": ("low_memory", 5)})
CONTRACTS["androidx.lifecycle.ViewModel"] = ("android", "LIFECYCLE_HOOK", {"onCleared": ("cleared", 9)})
for _p in ("javax", "jakarta"):
    CONTRACTS[f"{_p}.servlet.http.HttpServlet"] = ("servlet", "LIFECYCLE_HOOK", _SERVLET)
    CONTRACTS[f"{_p}.servlet.GenericServlet"] = ("servlet", "LIFECYCLE_HOOK", _SERVLET)
    CONTRACTS[f"{_p}.servlet.Filter"] = ("servlet", "LIFECYCLE_HOOK", _FILTER)
    CONTRACTS[f"{_p}.servlet.ServletContextListener"] = ("servlet", "LIFECYCLE_HOOK", {
        "contextInitialized": ("context_init", 1), "contextDestroyed": ("context_destroy", 9)})
    CONTRACTS[f"{_p}.servlet.http.HttpSessionListener"] = ("servlet", "LIFECYCLE_HOOK", {
        "sessionCreated": ("session_create", 2), "sessionDestroyed": ("session_destroy", 8)})
CONTRACTS["javafx.application.Application"] = ("javafx", "LIFECYCLE_HOOK", _FX)
for _t in ("io.dropwizard.core.Application", "io.dropwizard.Application"):
    CONTRACTS[_t] = ("dropwizard", "LIFECYCLE_HOOK", {"initialize": ("initialize", 1), "run": ("run", 2)})
# Jetpack Compose effect handlers: name -> (phase, rank); the trailing lambda runs
# when the composable enters (disposes on leaving) the composition
COMPOSE_RUNTIME = "androidx.compose.runtime"
COMPOSE_EFFECTS = {"LaunchedEffect": ("launched_effect", 2), "DisposableEffect": ("disposable_effect", 2),
                   "SideEffect": ("side_effect", 3)}
CONTRACTS["org.springframework.web.filter.OncePerRequestFilter"] = ("spring_web", "LIFECYCLE_HOOK", _SPRING_FILTER)
CONTRACTS["org.springframework.web.filter.GenericFilterBean"] = ("spring_web", "LIFECYCLE_HOOK", _SPRING_FILTER)
CONTRACTS["org.springframework.web.servlet.HandlerInterceptor"] = ("spring_web", "LIFECYCLE_HOOK", {
    "preHandle": ("pre_handle", 1), "postHandle": ("post_handle", 2), "afterCompletion": ("after_completion", 3)})
CONTRACTS["org.springframework.beans.factory.InitializingBean"] = ("spring_core", "LIFECYCLE_HOOK", {
    "afterPropertiesSet": ("init", 2)})
CONTRACTS["org.springframework.beans.factory.DisposableBean"] = ("spring_core", "LIFECYCLE_HOOK", {
    "destroy": ("destroy", 9)})
for _t in ("org.springframework.context.SmartLifecycle", "org.springframework.context.Lifecycle"):
    CONTRACTS[_t] = ("spring_core", "LIFECYCLE_HOOK", {"start": ("start", 3), "stop": ("stop", 8)})
CONTRACTS["org.springframework.boot.CommandLineRunner"] = ("spring_core", "COMMAND_ENTRY", {"run": ("run", 1)})
CONTRACTS["org.springframework.boot.ApplicationRunner"] = ("spring_core", "COMMAND_ENTRY", {"run": ("run", 1)})
LISTENER_CONTRACTS = {"org.springframework.context.ApplicationListener": ("spring_events", "spring_events"),
                      "io.micronaut.context.event.ApplicationEventListener": ("micronaut", "micronaut_events")}
FILTER_TYPES = {"javax.servlet.Filter", "jakarta.servlet.Filter", "org.springframework.web.filter.OncePerRequestFilter",
                "org.springframework.web.filter.GenericFilterBean"}

ANNOTATION_HOOKS: Dict[str, Tuple[str, int, str]] = {}
for _p in ("javax", "jakarta"):
    ANNOTATION_HOOKS[f"{_p}.annotation.PostConstruct"] = ("post_construct", 2, "legacy_leaf")
    ANNOTATION_HOOKS[f"{_p}.annotation.PreDestroy"] = ("pre_destroy", 9, "legacy_leaf")
JUNIT = "org.junit.jupiter.api"
JUNIT_HOOKS = {f"{JUNIT}.BeforeAll": ("class_setup", 1), f"{JUNIT}.BeforeEach": ("test_setup", 2),
               f"{JUNIT}.Test": ("test", 3), f"{JUNIT}.RepeatedTest": ("test", 3), f"{JUNIT}.TestFactory": ("test", 3),
               f"{JUNIT}.TestTemplate": ("test", 3), "org.junit.jupiter.params.ParameterizedTest": ("test", 3),
               f"{JUNIT}.AfterEach": ("test_teardown", 4), f"{JUNIT}.AfterAll": ("class_teardown", 5)}
SCHEDULED = {"org.springframework.scheduling.annotation.Scheduled": "spring_events",
             "io.quarkus.scheduler.Scheduled": "quarkus", "io.micronaut.scheduling.annotation.Scheduled": "micronaut"}
_SCHED_MEMBERS = (("cron", "cron"), ("fixedRate", "fixed_rate"), ("fixedRateString", "fixed_rate"),
                  ("fixedDelay", "fixed_delay"), ("fixedDelayString", "fixed_delay"), ("every", "every"),
                  ("delayed", "initial_delay"), ("initialDelay", "initial_delay"),
                  ("initialDelayString", "initial_delay"))
EVENT_LISTENERS = {"org.springframework.context.event.EventListener": ("spring_events", "spring_events", "legacy_leaf"),
                   "org.springframework.transaction.event.TransactionalEventListener": ("spring_events", "spring_events", None),
                   "io.micronaut.runtime.event.annotation.EventListener": ("micronaut", "micronaut_events", "legacy_leaf")}
OBSERVES = {f"{p}.enterprise.event.{n}" for p in ("javax", "jakarta") for n in ("Observes", "ObservesAsync")}
PUBLISHERS = {
    "org.springframework.context.ApplicationEventPublisher": ("spring_events", "spring_events", ("publishEvent",)),
    "org.springframework.context.ApplicationContext": ("spring_events", "spring_events", ("publishEvent",)),
    "org.springframework.context.ConfigurableApplicationContext": ("spring_events", "spring_events", ("publishEvent",)),
    "io.micronaut.context.event.ApplicationEventPublisher": ("micronaut", "micronaut_events",
                                                             ("publishEvent", "publishEventAsync")),
    "javax.enterprise.event.Event": ("jakarta_cdi", "cdi_events", ("fire", "fireAsync")),
    "jakarta.enterprise.event.Event": ("jakarta_cdi", "cdi_events", ("fire", "fireAsync")),
}
VERTX_BUS = "io.vertx.core.eventbus.EventBus"
SPRING_ORDER = "org.springframework.core.annotation.Order"
SPRING_BEAN = "org.springframework.context.annotation.Bean"
HTTP_SECURITY = "org.springframework.security.config.annotation.web.builders.HttpSecurity"
INTERCEPTOR_REGISTRY = "org.springframework.web.servlet.config.annotation.InterceptorRegistry"
WEB_FILTERS = {"javax.servlet.annotation.WebFilter", "jakarta.servlet.annotation.WebFilter"}
SPRING_STEREOTYPES = {"org.springframework.stereotype.Component", "org.springframework.stereotype.Service",
                      "org.springframework.stereotype.Repository", "org.springframework.context.annotation.Configuration"}
_SECURITY_MATCHERS = ("requestMatchers", "antMatchers", "mvcMatchers", "regexMatchers", "securityMatcher")

EXTRA_KNOWN = (set(ANNOTATION_HOOKS) | set(JUNIT_HOOKS) | set(SCHEDULED) | set(EVENT_LISTENERS) | OBSERVES
               | WEB_FILTERS | {SPRING_ORDER, SPRING_BEAN})


def _generic_arg(raw: Optional[str]) -> Optional[str]:
    """`ApplicationListener<UserCreated>` -> `UserCreated`."""
    m = re.match(r"^[^<]*<\s*([A-Za-z_][\w.$]*)\s*(?:<.*>)?\s*>\s*$", str(raw or "").strip())
    return m.group(1) if m else None


def _ann_int(a: Optional[Mapping[str, Any]], *names: str) -> Tuple[Optional[int], str]:
    if a is None:
        return None, ff.UNRESOLVED
    members = a.get("members") or {}
    for n in names or ("value",):
        m = members.get(n)
        if isinstance(m, Mapping):
            v = str(m.get("value") or "")
            if m.get("kind") in ("number", "int", "long") and re.fullmatch(r"-?\d+", v.rstrip("Ll")):
                return int(v.rstrip("Ll")), ff.EXACT
            return None, ff.PARTIAL
    return None, ff.UNRESOLVED


def _literals(member: Any) -> List[Tuple[str, str]]:
    from analyzer.framework.declarative import literal_paths

    return literal_paths(member)


def jvm_runtime_hooks(
    *,
    language: str,
    parse_cache: Mapping[str, Any],
    calls: Sequence[Any] = (),
    detection: Any = None,
    scan_root: Optional[Path] = None,
    **_unused: Any,
) -> Dict[str, List[Any]]:
    def detected(fw: str, rel: str) -> bool:
        return bool(detection is not None and detection.detected_for_file(fw, rel, "maven"))

    if language == "java":
        return _JavaHooks(parse_cache, detected, detection, scan_root).run()
    if language == "kotlin":
        return _KotlinHooks(parse_cache, detected, detection, scan_root).run()
    return {}


class _Owner:
    __slots__ = ("fq", "file", "line", "internal_supers", "external_supers", "methods", "type_anns", "kind")

    def __init__(self, fq: str, file: str) -> None:
        self.fq, self.file = fq, file
        self.line: Optional[int] = None
        self.internal_supers: List[str] = []
        self.external_supers: List[Tuple[str, Optional[str]]] = []   # (fq, raw written text)
        self.methods: List[Dict[str, Any]] = []                      # {name, symbol, line, params, anns, param_anns}
        self.type_anns: List[Tuple[str, Mapping[str, Any]]] = []
        self.kind = "class"


class _Base:
    language = ""
    adapter = ADAPTER

    def __init__(self, parse_cache: Mapping[str, Any], detected: Any, detection: Any, scan_root: Optional[Path]) -> None:
        self.pc = parse_cache
        self.detected = detected
        self.detection = detection
        self.root = Path(scan_root) if scan_root else None
        self.ev = EventFacts(language=self.language, adapter=ADAPTER)
        self.rels: List[Dict[str, Any]] = []
        self.owners: Dict[str, _Owner] = {}
        self.manifests = getattr(detection, "manifests", None)

    # ---- helpers -------------------------------------------------------------------
    def maven_scope(self, rel: str) -> str:
        return (self.manifests.scope_for("maven", rel) if self.manifests is not None else None) or "."

    def type_id(self, fq: str) -> Optional[str]:
        raise NotImplementedError

    def resolve(self, fid: str, owner: str, written: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
        raise NotImplementedError

    def type_key(self, fid: str, owner: str, written: Optional[str]) -> Tuple[Optional[str], str]:
        k, fq = self.resolve(fid, owner, written)
        if k == "internal" and fq and self.type_id(fq):
            return self.type_id(fq), ff.EXACT
        if k == "external" and fq:
            return f"ext:{fq}", ff.EXACT
        return None, ff.UNRESOLVED

    def contract_closure(self, owner: _Owner) -> List[Tuple[str, Optional[str]]]:
        out: List[Tuple[str, Optional[str]]] = []
        seen: Set[str] = set()
        todo = [owner.fq]
        while todo:
            t = todo.pop(0)
            if t in seen:
                continue
            seen.add(t)
            o = self.owners.get(t)
            if o is None:
                continue
            out.extend(o.external_supers)
            todo.extend(o.internal_supers)
        return out

    def first_detected(self, rel: str, fws: Sequence[str]) -> Optional[str]:
        return next((fw for fw in fws if self.detected(fw, rel)), None)

    # ---- FW-23 lifecycle -------------------------------------------------------------
    def lifecycle(self) -> None:
        for fq in sorted(self.owners):
            o = self.owners[fq]
            owner_id = self.type_id(fq)
            if not owner_id:
                continue
            closure = self.contract_closure(o)
            ext = {e for e, _raw in closure}
            for cfq in sorted(ext):
                spec = CONTRACTS.get(cfq)
                if spec is None:
                    continue
                fw, kind, table = spec
                if not self.detected(fw, o.file) and not (fw == "spring_web" and self.detected("spring_core", o.file)):
                    continue
                for m in o.methods:
                    if m["name"] not in table:
                        continue
                    phase, rank = table[m["name"]]
                    self.hook(fw, kind, o, owner_id, m, phase, rank, f"{cfq}#{m['name']}", "type_contract",
                              f"{fw}.contract.{cfq.rsplit('.', 1)[-1]}")
            for lfq, (fw, bus) in LISTENER_CONTRACTS.items():
                if lfq not in ext or not self.detected(fw, o.file):
                    continue
                raw = next((r for e, r in closure if e == lfq), None)
                key, kst = self.type_key(o.file, fq, _generic_arg(raw)) if _generic_arg(raw) else (None, ff.UNRESOLVED)
                for m in o.methods:
                    if m["name"] == "onApplicationEvent":
                        self.ev.subscriber(framework=fw, bus=bus, file=o.file, line=m.get("line"), caller=owner_id,
                                           registrar=f"{lfq}#onApplicationEvent", mechanism="type_contract",
                                           target={"status": ff.EXACT, "symbol": m["symbol"], "reason": "jvm_contract_method"},
                                           key_kind="type", key=key, key_status=kst, rule=f"{fw}.ApplicationListener",
                                           inputs=self.inputs, registrar_leaf="onApplicationEvent")
            # annotation hooks
            for m in o.methods:
                for afq, ann in m["anns"]:
                    if afq in ANNOTATION_HOOKS:
                        fw = self.first_detected(o.file, ("spring_core", "quarkus", "micronaut", "jakarta_cdi"))
                        if fw is None:
                            continue
                        phase, rank, liveness = ANNOTATION_HOOKS[afq]
                        self.hook(fw, "LIFECYCLE_HOOK", o, owner_id, m, phase, rank, afq, "annotation",
                                  f"{fw}.{afq.rsplit('.', 1)[-1]}", liveness=liveness)
                    elif afq in JUNIT_HOOKS and self.detected("junit5", o.file):
                        phase, rank = JUNIT_HOOKS[afq]
                        self.hook("junit5", "LIFECYCLE_HOOK", o, owner_id, m, phase, rank, afq, "annotation",
                                  f"junit5.{afq.rsplit('.', 1)[-1]}", extra={"test_owner": owner_id})

    def hook(self, fw: str, kind: str, o: _Owner, owner_id: str, m: Mapping[str, Any], phase: str, rank: int,
             registrar: str, mechanism: str, rule: str, *, liveness: Optional[str] = None,
             extra: Optional[Mapping[str, Any]] = None) -> None:
        target = {"status": ff.EXACT, "symbol": m["symbol"], "reason": "jvm_contract_method"
                  if mechanism == "type_contract" else "jvm_annotated_method"}
        if kind == "COMMAND_ENTRY":
            self.ev.command(framework=fw, file=o.file, line=m.get("line"), caller=owner_id, registrar=registrar,
                            mechanism=mechanism, target=target,
                            command={"channel": "spring_runner", "name": o.fq.rsplit(".", 1)[-1],
                                     "path": o.fq, "path_status": ff.EXACT, "runner": registrar.split("#")[0]},
                            rule=rule, inputs=self.inputs, registrar_leaf=m["name"])
            return
        lc: Dict[str, Any] = {"phase": phase, "rank": rank, "owner": owner_id, "contract": registrar}
        lc.update(dict(extra or {}))
        self.ev.regs.append(ff.make_registration(
            framework=fw, language=self.language, kind="LIFECYCLE_HOOK", mechanism=mechanism,
            site={"file": o.file, "line": m.get("line"), "caller_symbol": owner_id, "registrar": registrar},
            target=target, adapter=ADAPTER, rule=rule, inputs=self.inputs, attributes={"lifecycle": lc},
            registrar_leaf=m["name"], liveness=liveness,
        ))
        self.rels.append({"kind": "FRAMEWORK_LIFECYCLE", "src": owner_id, "dst": m["symbol"], "status": ff.EXACT,
                          "framework": fw, "language": self.language, "order": rank, "order_status": ff.EXACT,
                          "attributes": {"phase": phase}})

    # ---- FW-24 annotations -------------------------------------------------------------
    def annotated_events(self) -> None:
        for fq in sorted(self.owners):
            o = self.owners[fq]
            owner_id = self.type_id(fq)
            if not owner_id:
                continue
            for m in o.methods:
                for afq, ann in m["anns"]:
                    if afq in SCHEDULED and self.detected(SCHEDULED[afq], o.file):
                        fw = SCHEDULED[afq]
                        members = ann.get("members") or {}
                        found = [(k2, members[k]) for k, k2 in _SCHED_MEMBERS if k in members]
                        sched = schedule_value(found[0][0], found[0][1]) if found else \
                            {"kind": None, "value": None, "schedule_status": ff.UNRESOLVED}
                        if len(found) > 1:
                            sched["also"] = [schedule_value(k, v) for k, v in found[1:]]
                        self.ev.scheduled(framework=fw, file=o.file, line=m.get("line"), caller=owner_id, registrar=afq,
                                          mechanism="annotation",
                                          target={"status": ff.EXACT, "symbol": m["symbol"], "reason": "jvm_annotated_method"},
                                          schedule=sched, rule=f"{fw}.Scheduled", inputs=self.inputs,
                                          liveness="legacy_leaf", registrar_leaf="Scheduled")
                    elif afq in EVENT_LISTENERS and self.detected(EVENT_LISTENERS[afq][0], o.file):
                        fw, bus, liveness = EVENT_LISTENERS[afq]
                        members = ann.get("members") or {}
                        cls_m = members.get("classes") or members.get("value")
                        written = None
                        if isinstance(cls_m, Mapping) and cls_m.get("kind") == "class":
                            written = cls_m.get("value")
                        elif isinstance(cls_m, Mapping) and cls_m.get("kind") == "array":
                            items = [i for i in cls_m.get("items") or () if isinstance(i, Mapping)]
                            written = items[0].get("value") if len(items) == 1 and items[0].get("kind") == "class" else None
                        elif m.get("params"):
                            written = m["params"][0]
                        key, kst = self.type_key(o.file, fq, written) if written else (None, ff.UNRESOLVED)
                        self.ev.subscriber(framework=fw, bus=bus, file=o.file, line=m.get("line"), caller=owner_id,
                                           registrar=afq, mechanism="annotation",
                                           target={"status": ff.EXACT, "symbol": m["symbol"], "reason": "jvm_annotated_method"},
                                           key_kind="type", key=key, key_status=kst,
                                           rule=f"{fw}.{afq.rsplit('.', 1)[-1]}", inputs=self.inputs, liveness=liveness,
                                           registrar_leaf=afq.rsplit(".", 1)[-1])
                for idx_, afq in m.get("param_anns") or ():
                    if afq not in OBSERVES:
                        continue
                    fw = self.first_detected(o.file, ("quarkus", "jakarta_cdi"))
                    if fw is None:
                        continue
                    params = m.get("params") or []
                    written = params[idx_] if idx_ < len(params) else None
                    key, kst = self.type_key(o.file, fq, written) if written else (None, ff.UNRESOLVED)
                    self.ev.subscriber(framework=fw, bus="cdi_events", file=o.file, line=m.get("line"), caller=owner_id,
                                       registrar=afq, mechanism="annotation",
                                       target={"status": ff.EXACT, "symbol": m["symbol"], "reason": "jvm_annotated_method"},
                                       key_kind="type", key=key, key_status=kst, rule=f"{fw}.Observes",
                                       inputs=self.inputs, registrar_leaf=afq.rsplit(".", 1)[-1])

    # ---- FW-22 declarative filters ------------------------------------------------------
    def filters(self) -> None:
        for fq in sorted(self.owners):
            o = self.owners[fq]
            owner_id = self.type_id(fq)
            if not owner_id:
                continue
            ext = {e for e, _r in self.contract_closure(o)}
            tfq = {a for a, _ in o.type_anns}
            web = next(((a, ann) for a, ann in o.type_anns if a in WEB_FILTERS), None)
            scope = f"global:servlet:{self.maven_scope(o.file)}"
            if web is not None and self.detected("servlet", o.file):
                pats = _literals((web[1].get("members") or {}).get("value") or (web[1].get("members") or {}).get("urlPatterns")) \
                    or [("/*", ff.EXACT)]
                for i, (pat, st) in enumerate(pats):
                    self.middleware("servlet", o.file, o.line, owner_id, web[0], "annotation", owner_id,
                                    phase="servlet_filter", scope=scope, seq=(o.file, int(o.line or 0), 0, i),
                                    matcher=(pat, st, "servlet"), rule="servlet.WebFilter", precedence_status=ff.UNRESOLVED)
            elif (ext & FILTER_TYPES) and (tfq & SPRING_STEREOTYPES) and self.detected("spring_web", o.file):
                order_ann = next((ann for a, ann in o.type_anns if a == SPRING_ORDER), None)
                prec, pst = _ann_int(order_ann, "value")
                if order_ann is not None and not (order_ann.get("members") or {}):
                    prec, pst = None, ff.UNRESOLVED   # `@Order` without a value = lowest precedence
                self.middleware("spring_web", o.file, o.line, owner_id, next(a for a in tfq if a in SPRING_STEREOTYPES),
                                "annotation", owner_id, phase="servlet_filter", scope=scope,
                                seq=(o.file, int(o.line or 0), 0, 0), rule="spring.filter_bean",
                                precedence=prec, precedence_status=pst if prec is not None else ff.UNRESOLVED,
                                extra={"order_annotation": order_ann is not None}, precedence_scale="spring_order")

    def middleware(self, fw: str, file: str, line: Optional[int], target_sym: Optional[str], registrar: str,
                   mechanism: str, body: str, *, phase: str, scope: str, seq: Tuple[Any, ...], rule: str,
                   matcher: Optional[Tuple[Optional[str], str, str]] = None, precedence: Optional[int] = None,
                   precedence_status: Optional[str] = None, target: Optional[Mapping[str, Any]] = None,
                   extra: Optional[Mapping[str, Any]] = None, col: Optional[int] = None,
                   precedence_scale: Optional[str] = None) -> Dict[str, Any]:
        rank, relation = ordering.JVM_PHASES[phase]
        tgt = dict(target) if target is not None else {"status": ff.EXACT, "symbol": target_sym, "target_kind": "type",
                                                       "reason": "jvm_filter_type"}
        site = {"file": file, "line": line, "caller_symbol": body, "registrar": registrar}
        if col is not None:
            site["col"] = col
        attrs: Dict[str, Any] = {"registrar_rule": rule, "arg_index": int(seq[3]) if len(seq) > 3 else 0}
        attrs.update(dict(extra or {}))
        rec = ff.make_registration(
            framework=fw, language=self.language, kind="MIDDLEWARE", mechanism=mechanism, site=site, target=tgt,
            adapter=ADAPTER, rule=rule, inputs=self.inputs, attributes={"middleware": attrs},
            registrar_leaf=registrar.rsplit("/", 1)[-1].rsplit(".", 1)[-1].rsplit("#", 1)[-1],
        )
        rec["_mw"] = ordering.mw_facts(framework=fw, scope=scope, body=body, seq=seq, phase=(phase, rank),
                                       relation=relation, matcher=matcher, precedence=precedence,
                                       precedence_status=precedence_status, scope_kind="global",
                                       precedence_scale=precedence_scale if precedence is not None else None)
        self.ev.regs.append(rec)
        return rec

    # ---- FW-23 manifests ---------------------------------------------------------------
    def manifests_xml(self) -> None:
        if self.root is None:
            return
        for rel in self._xml_files("AndroidManifest.xml"):
            self.android_manifest(rel)
        for rel in self._xml_files("web.xml"):
            self.web_xml(rel)

    def _xml_files(self, name: str) -> List[str]:
        import os

        from analyzer.framework.manifests import PRUNE_DIRS

        out: List[str] = []
        root = self.root
        assert root is not None
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in PRUNE_DIRS and not d.startswith(".")
                                 and d not in ("build", "target", "out", "bin", "generated"))
            if name in filenames:
                p = Path(dirpath) / name
                out.append(p.relative_to(root).as_posix())
        return sorted(out)

    def _xml(self, rel: str) -> Optional[Any]:
        import xml.etree.ElementTree as ET

        assert self.root is not None
        p = self.root / rel
        try:
            data = p.read_bytes()
        except Exception as _exc:
            swallowed("analyzer/framework/jvm_runtime_hooks:_xml", _exc)
            return None
        if len(data) > MAX_XML_BYTES or b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            self.ev.diag(framework="android" if rel.endswith("AndroidManifest.xml") else "servlet",
                         kind="RUNTIME_ENTRY", status=ff.UNRESOLVED, reason="unsupported_form", file=rel, line=None,
                         raw="xml_not_read", rule="jvm.manifest_xml")
            return None
        try:
            return ET.fromstring(data)
        except Exception:
            self.ev.diag(framework="android" if rel.endswith("AndroidManifest.xml") else "servlet",
                         kind="RUNTIME_ENTRY", status=ff.UNRESOLVED, reason="unsupported_form", file=rel, line=None,
                         raw="xml_parse_error", rule="jvm.manifest_xml")
            return None

    def _owns_unresolved(self, module_dir: str, simple: str) -> bool:
        """The stage that reports an unresolved manifest class: the class is
        declared by neither language's source file of that simple name."""
        assert self.root is not None
        base = self.root / module_dir if module_dir not in ("", ".") else self.root
        other = ".kt" if self.language == "java" else ".java"
        try:
            if any(base.rglob(f"{simple}{other}")):
                return False
            if self.language == "java" and any(base.rglob("*.kt")):
                return False      # the Kotlin stage reports it
        except Exception as _exc:
            swallowed("analyzer/framework/jvm_runtime_hooks:_owns_unresolved", _exc)
            return False
        return True

    def android_manifest(self, rel: str) -> None:
        if not self.detected("android", rel) and not self.detected("android", rel.replace("src/main/AndroidManifest.xml", "build.gradle")):
            return
        root = self._xml(rel)
        if root is None:
            return
        A = "{http://schemas.android.com/apk/res/android}"
        module_dir = rel.split("/src/main/")[0] if "/src/main/" in rel else str(Path(rel).parent.parent.parent.as_posix())
        pkg = root.get("package") or self._gradle_namespace(module_dir)
        app = root.find("application")
        if app is None:
            return
        comps: List[Tuple[str, Any]] = [("application", app)] if app.get(f"{A}name") else []
        for tag in ("activity", "activity-alias", "service", "receiver", "provider"):
            comps.extend((tag, el) for el in app.findall(tag))
        for tag, el in comps:
            name = el.get(f"{A}name") or ""
            if tag == "activity-alias":
                name = el.get(f"{A}targetActivity") or ""
            fq = (pkg + name) if name.startswith(".") and pkg else (name if "." in name else (f"{pkg}.{name}" if pkg else name))
            tid = self.type_id(fq) if fq else None
            actions = sorted({a.get(f"{A}name") or "" for f_ in el.findall("intent-filter")
                              for a in f_.findall("action") if a.get(f"{A}name")})
            cats = {c.get(f"{A}name") for f_ in el.findall("intent-filter") for c in f_.findall("category")}
            if tid is None:
                if fq and self._owns_unresolved(module_dir, fq.rsplit(".", 1)[-1]):
                    self.ev.diag(framework="android", kind="RUNTIME_ENTRY", status=ff.UNRESOLVED,
                                 reason="string_target_unmatched", file=rel, line=None, raw=fq,
                                 rule="android.manifest", component=tag)
                continue
            entry = {"entry_kind": "application" if tag == "application" else tag.replace("activity-alias", "activity"),
                     "runtime": "android"}
            if "android.intent.action.MAIN" in actions and "android.intent.category.LAUNCHER" in cats:
                entry["launcher"] = True
            if actions:
                entry["intent_actions"] = actions
            self.ev.regs.append(ff.make_registration(
                framework="android", language=self.language, kind="RUNTIME_ENTRY", mechanism="config_file",
                site={"file": rel, "caller_symbol": rel, "registrar": f"android:manifest/{tag}"},
                target={"status": ff.EXACT, "symbol": tid, "target_kind": "type", "reason": "android_manifest_component"},
                adapter=ADAPTER, rule=f"android.manifest.{tag}", inputs=("AndroidManifest.xml", self.inputs[0]),
                attributes={"entry": entry}, registrar_leaf=tag,
            ))
            if tag == "receiver":
                o = self.owners.get(fq)
                recv = next((m for m in (o.methods if o else ()) if m["name"] == "onReceive"), None)
                target = ({"status": ff.EXACT, "symbol": recv["symbol"], "reason": "android_receiver_onReceive"}
                          if recv else {"status": ff.EXACT, "symbol": tid, "target_kind": "type",
                                        "reason": "android_manifest_component"})
                for act in actions:
                    self.ev.subscriber(framework="android", bus="android_broadcast", file=rel, line=None, caller=tid,
                                       registrar="android:manifest/receiver/intent-filter", mechanism="config_file",
                                       target=target, key_kind="string", key=act, key_status=ff.EXACT,
                                       rule="android.manifest.intent_filter", inputs=("AndroidManifest.xml",),
                                       registrar_leaf="intent-filter")

    def _gradle_namespace(self, module_dir: str) -> Optional[str]:
        assert self.root is not None
        for name in ("build.gradle.kts", "build.gradle"):
            p = (self.root / module_dir / name) if module_dir not in ("", ".") else self.root / name
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except Exception as _exc:
                swallowed("analyzer/framework/jvm_runtime_hooks:_gradle_namespace", _exc)
                continue
            m = re.search(r"\bnamespace\s*=?\s*[\"']([\w.]+)[\"']", text) or \
                re.search(r"\bapplicationId\s*=?\s*[\"']([\w.]+)[\"']", text)
            if m:
                return m.group(1)
        return None

    def web_xml(self, rel: str) -> None:
        if not self.detected("servlet", rel):
            return
        root = self._xml(rel)
        if root is None:
            return
        ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
        module_dir = rel.split("/src/main/")[0] if "/src/main/" in rel else "."
        scope = f"global:servlet:{self.maven_scope(rel)}"

        def text(el: Any, tag: str) -> Optional[str]:
            x = el.find(ns + tag)
            return (x.text or "").strip() if x is not None and x.text else None

        def cls(fq: Optional[str], what: str) -> Optional[str]:
            if not fq:
                return None
            tid = self.type_id(fq)
            if tid is None and self._owns_unresolved(module_dir, fq.rsplit(".", 1)[-1]):
                self.ev.diag(framework="servlet", kind=what, status=ff.UNRESOLVED, reason="string_target_unmatched",
                             file=rel, line=None, raw=fq, rule="servlet.web_xml")
            return tid
        filters = {text(f, "filter-name"): text(f, "filter-class") for f in root.findall(ns + "filter")}
        mapped: Set[str] = set()
        for i, fm in enumerate(root.findall(ns + "filter-mapping")):
            name = text(fm, "filter-name")
            tid = cls(filters.get(name), "MIDDLEWARE")
            if name:
                mapped.add(name)
            if tid is None:
                continue
            pats = [(u.text or "").strip() for u in fm.findall(ns + "url-pattern") if u.text]
            for j, pat in enumerate(pats or ["/*"]):
                self.middleware("servlet", rel, None, tid, "servlet:web.xml/filter-mapping", "config_file", rel,
                                phase="servlet_filter", scope=scope, seq=(rel, i + 1, j, 0), rule="servlet.web_xml.filter",
                                matcher=(pat, ff.EXACT, "servlet"), precedence=i + 1, precedence_status=ff.EXACT,
                                extra={"filter_name": name}, precedence_scale="web_xml_position")
        for name in sorted(n for n in filters if n and n not in mapped):
            cls(filters.get(name), "MIDDLEWARE")
        servlets = {text(s, "servlet-name"): text(s, "servlet-class") for s in root.findall(ns + "servlet")}
        from analyzer.framework.imperative import route_join

        for sm in root.findall(ns + "servlet-mapping"):
            name = text(sm, "servlet-name")
            tid = cls(servlets.get(name), "ROUTE_HANDLER")
            if tid is None:
                continue
            for u in sm.findall(ns + "url-pattern"):
                pat = (u.text or "").strip()
                rec = ff.make_registration(
                    framework="servlet", language=self.language, kind="ROUTE_HANDLER", mechanism="config_file",
                    site={"file": rel, "caller_symbol": rel, "registrar": "servlet:web.xml/servlet-mapping"},
                    target={"status": ff.EXACT, "symbol": tid, "target_kind": "type", "reason": "servlet_type"},
                    adapter=ADAPTER, rule="servlet.web_xml.servlet", inputs=("web.xml",),
                    attributes={"route": {"protocol": "http", "method": "*", "path": pat, "path_status": ff.EXACT,
                                          "join": route_join("*", pat, True), "servlet_name": name}},
                    registrar_leaf="servlet-mapping",
                )
                rec["_mwctx"] = {"levels": [[scope, None]], "unknown": False}
                self.ev.regs.append(rec)
        for ln in root.findall(ns + "listener"):
            tid = cls(text(ln, "listener-class"), "LIFECYCLE_HOOK")
            if tid is None:
                continue
            self.ev.regs.append(ff.make_registration(
                framework="servlet", language=self.language, kind="LIFECYCLE_HOOK", mechanism="config_file",
                site={"file": rel, "caller_symbol": rel, "registrar": "servlet:web.xml/listener"},
                target={"status": ff.EXACT, "symbol": tid, "target_kind": "type", "reason": "servlet_listener_type"},
                adapter=ADAPTER, rule="servlet.web_xml.listener", inputs=("web.xml",),
                attributes={"lifecycle": {"phase": "context_listener", "rank": 0, "owner": rel,
                                          "contract": "servlet:web.xml/listener"}},
                registrar_leaf="listener",
            ))

    def finish(self) -> Dict[str, List[Any]]:
        out = self.ev.finish()
        out["relations"] = out.get("relations", []) + self.rels
        return out


# ---------------------------------------------------------------------------
# Java
# ---------------------------------------------------------------------------

class _JavaHooks(_Base):
    language = "java"
    inputs = ("javaparser.annotation_facts", "javaparser.supertypes", "javaparser.call_args", "java.imports")

    def __init__(self, parse_cache: Mapping[str, Any], detected: Any, detection: Any, scan_root: Optional[Path]) -> None:
        super().__init__(parse_cache, detected, detection, scan_root)
        from analyzer.framework import jvm_declarative as jd

        self.j = jd._Java(parse_cache, detected)
        self.jcg = self.j.jcg
        self.idx = self.j.idx
        self._build()

    def type_id(self, fq: str) -> Optional[str]:
        return self.j.types.type_id(fq)

    def resolve(self, fid: str, owner: str, written: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
        return self.j.resolve_type(fid, owner, written)

    def _build(self) -> None:
        idx, jcg = self.idx, self.jcg
        for fq, f in sorted(idx.type_file_by_fq.items()):
            self.owners[fq] = _Owner(fq, f)
        for fid in sorted(self.pc):
            pf = self.pc[fid]
            for ent in getattr(pf, "class_supertypes", None) or ():
                o = self.owners.get(str((ent or {}).get("owner_fq") or ""))
                if o is None:
                    continue
                raws = list(ent.get("extends_raw") or ())
                fqs = list(ent.get("extends_fq") or ())
                for i, raw in enumerate(raws or fqs):
                    fq0 = fqs[i] if i < len(fqs) and fqs[i] else None
                    self._super(fid, o, fq0 or raw, raw)
            for ent in getattr(pf, "type_interfaces", None) or ():
                o = self.owners.get(str((ent or {}).get("owner_fq") or ""))
                if o is None:
                    continue
                for si in ent.get("superinterfaces") or ():
                    if isinstance(si, Mapping):
                        self._super(fid, o, si.get("fq") or si.get("raw"), si.get("raw"))
            ann_methods: Dict[Tuple[str, str, Tuple[str, ...]], List[Tuple[str, Mapping[str, Any]]]] = {}
            ann_lines: Dict[Tuple[str, str, Tuple[str, ...]], Optional[int]] = {}
            ann_params: Dict[Tuple[str, str, Tuple[str, ...]], List[Tuple[int, str]]] = {}
            for f in getattr(pf, "annotation_facts", None) or ():
                if not isinstance(f, Mapping):
                    continue
                owner = str(f.get("owner_fq") or "")
                anns = self.j.anns(fid, f)
                tk = f.get("target_kind")
                if tk == "type" and owner in self.owners:
                    self.owners[owner].type_anns = anns
                    self.owners[owner].line = f.get("line")
                elif tk == "method":
                    k = (owner, str(f.get("name") or ""), tuple(f.get("param_types") or ()))
                    ann_methods[k] = anns
                    ann_lines[k] = f.get("line")
                elif tk == "parameter":
                    k = (owner, str(f.get("name") or ""), tuple(f.get("param_types") or ()))
                    for afq, _a in anns:
                        ann_params.setdefault(k, []).append((int(f.get("param_index") or 0), afq))
            for owner in sorted({o for o, f in idx.type_file_by_fq.items() if f == fid}):
                o = self.owners[owner]
                for name, decls in sorted((idx.class_methods.get(owner) or {}).items()):
                    for d in decls:
                        # (file_id, param_count, is_vararg, param_types, is_private)
                        if d[0] != fid:
                            continue
                        params = tuple(d[3] or ())
                        k = (owner, name, params)
                        o.methods.append({"name": name, "symbol": jcg._decl_symbol(idx, owner, name, d),
                                          "line": ann_lines.get(k), "params": list(params),
                                          "anns": ann_methods.get(k, []), "param_anns": ann_params.get(k, [])})

    def _super(self, fid: str, o: _Owner, written: Optional[str], raw: Optional[str]) -> None:
        k, fq = self.resolve(fid, o.fq, written)
        if k == "internal" and fq:
            o.internal_supers.append(fq)
        elif k == "external" and fq:
            o.external_supers.append((fq, raw))

    def run(self) -> Dict[str, List[Any]]:
        self.lifecycle()
        self.annotated_events()
        self.filters()
        self.calls()
        self.manifests_xml()
        return self.finish()

    # ---- Java call facts: publishers, Vert.x bus, interceptors, security -------------------
    def decl_type(self, fid: str, owner: str, rec: Mapping[str, Any]) -> Tuple[Optional[str], Optional[str]]:
        written = rec.get("receiver_decl_type")
        if not written:
            return None, None
        k, fq = self.resolve(fid, owner, written)
        return (fq, str(written)) if k == "external" else (None, None)

    def calls(self) -> None:
        from analyzer.framework.jvm_declarative import make_caller

        jcg, idx = self.jcg, self.idx
        verticles = {fq for fq, o in self.owners.items()
                     if any(e == "io.vertx.core.AbstractVerticle" for e, _r in self.contract_closure(o))}
        for fid in sorted(self.pc):
            pf = self.pc[fid]
            recs = [r for r in getattr(pf, "method_calls", None) or () if isinstance(r, Mapping)]
            by_pos = {tuple(r["pos"]): r for r in recs if r.get("pos")}
            bus_sites: Set[Tuple[int, int]] = set()
            for rec in recs:
                if rec.get("name") == "eventBus" and rec.get("pos") and self.detected("vertx", fid):
                    owner = str(rec.get("caller_owner_fq") or "")
                    fq, _ = self.decl_type(fid, owner, rec)
                    if fq == "io.vertx.core.Vertx" or (rec.get("receiver_kind") == "simple_name"
                                                       and rec.get("receiver_name") == "vertx"
                                                       and not rec.get("receiver_decl") and owner in verticles):
                        bus_sites.add(tuple(rec["pos"]))
            for rec in recs:
                owner = str(rec.get("caller_owner_fq") or "")
                name = str(rec.get("name") or "")
                fq, written = self.decl_type(fid, owner, rec)
                caller = make_caller(jcg, idx, fid, rec)
                line = int(rec.get("line") or 0)
                args = list(rec.get("args") or ())
                # ---- event publishers
                if fq in PUBLISHERS and name in PUBLISHERS[fq][2]:
                    fw, bus, _n = PUBLISHERS[fq]
                    fw = self.first_detected(fid, ("quarkus", "jakarta_cdi")) if bus == "cdi_events" else fw
                    if fw is None or not self.detected(fw, fid):
                        continue
                    key, kst = None, ff.UNRESOLVED
                    a0 = args[0] if args else None
                    if isinstance(a0, Mapping) and a0.get("kind") == "new":
                        key, kst = self.type_key(fid, owner, a0.get("type"))
                    elif bus == "cdi_events" and _generic_arg(written):
                        key, kst = self.type_key(fid, owner, _generic_arg(written))
                    self.ev.publisher(framework=fw, bus=bus, file=fid, line=line, caller=caller, registrar=f"{fq}#{name}",
                                      key_kind="type", key=key, key_status=kst, rule=f"{fw}.{name}",
                                      raw=str((a0 or {}).get("type") or (a0 or {}).get("name") or ""))
                    continue
                # ---- Vert.x event bus
                via_bus = fq == VERTX_BUS or (isinstance(rec.get("recv_call"), Mapping)
                                              and (int(rec["recv_call"]["line"]), int(rec["recv_call"]["col"])) in bus_sites)
                if via_bus and self.detected("vertx", fid):
                    a0 = args[0] if args else None
                    key, kst = ((str(a0.get("value")), ff.EXACT) if isinstance(a0, Mapping) and a0.get("kind") == "string"
                                else ("{?}", ff.PARTIAL))
                    if name in ("consumer", "localConsumer") and len(args) >= 2:
                        t = self.handler_target(fid, rec, args[1])
                        r = self.ev.subscriber(framework="vertx", bus="vertx_eventbus", file=fid, line=line,
                                               col=int(rec["pos"][1]) if rec.get("pos") else None, caller=caller,
                                               registrar=f"{VERTX_BUS}#{name}", mechanism="imperative_call",
                                               target={k: v for k, v in t.items() if k != "anonymous"},
                                               key_kind="channel", key=key, key_status=kst, rule=f"vertx.EventBus.{name}",
                                               inputs=self.inputs, registrar_leaf=name)
                        if t.get("anonymous"):
                            r["attributes"]["handler"] = {"anonymous": True}
                    elif name in ("publish", "send", "request"):
                        self.ev.publisher(framework="vertx", bus="vertx_eventbus", file=fid, line=line, caller=caller,
                                          registrar=f"{VERTX_BUS}#{name}", key_kind="channel", key=key, key_status=kst,
                                          rule=f"vertx.EventBus.{name}", raw=key)
                    continue
                # ---- Spring MVC interceptors
                if fq == INTERCEPTOR_REGISTRY and name == "addInterceptor" and args and self.detected("spring_web", fid):
                    a0 = args[0]
                    t = self.new_target(fid, owner, a0)
                    pats: List[Tuple[str, str]] = []
                    excl: List[str] = []
                    order_v: Optional[int] = None
                    for other in recs:
                        rc = other.get("recv_call")
                        if not isinstance(rc, Mapping) or (int(rc["line"]), int(rc["col"])) != tuple(rec.get("pos") or ()):
                            continue
                        lits = [str(x.get("value")) for x in other.get("args") or ()
                                if isinstance(x, Mapping) and x.get("kind") == "string"]
                        if other.get("name") == "addPathPatterns":
                            pats.extend((p, ff.EXACT) for p in lits)
                            if len(lits) < len(other.get("args") or ()):
                                pats.append(("{?}", ff.PARTIAL))
                        elif other.get("name") == "excludePathPatterns":
                            excl.extend(lits)
                        elif other.get("name") == "order":
                            v = next((x.get("value") for x in other.get("args") or () if isinstance(x, Mapping)), None)
                            order_v = int(v) if v is not None and re.fullmatch(r"-?\d+", str(v)) else None
                    matcher = None
                    if len(pats) == 1:
                        matcher = (pats[0][0], pats[0][1], "ant")
                    elif len(pats) > 1:
                        matcher = (pats[0][0], ff.PARTIAL, "ant")
                    extra: Dict[str, Any] = {}
                    if len(pats) > 1:
                        extra["path_patterns"] = [p for p, _s in pats]
                    if excl:
                        extra["exclude_patterns"] = excl
                    self.middleware("spring_web", fid, line, None, f"{INTERCEPTOR_REGISTRY}#addInterceptor",
                                    "imperative_call", caller, phase="handler_interceptor",
                                    scope=f"global:spring_mvc:{self.maven_scope(fid)}",
                                    seq=(fid, int(rec["pos"][0]), int(rec["pos"][1]), 0), rule="spring.addInterceptor",
                                    matcher=matcher, target=t, extra=extra, col=int(rec["pos"][1]),
                                    precedence=order_v, precedence_status=ff.EXACT if order_v is not None else None,
                                    precedence_scale="spring_order")
                    continue
        self.security()

    def handler_target(self, fid: str, rec: Mapping[str, Any], a: Mapping[str, Any]) -> Dict[str, Any]:
        from analyzer.framework.jvm_declarative import make_caller

        k = a.get("kind")
        if k == "lambda" and a.get("lambda"):
            return {"status": ff.EXACT, "symbol": f"{make_caller(self.jcg, self.idx, fid, rec)}.<lambda#{a['lambda']}>",
                    "reason": "java_lambda_handler", "anonymous": True}
        if k == "method_ref":
            owner = str(rec.get("caller_owner_fq") or "") if a.get("scope_kind") == "this" else None
            if a.get("scope_kind") == "type":
                kk, fq = self.resolve(fid, str(rec.get("caller_owner_fq") or ""), a.get("scope"))
                owner = fq if kk == "internal" else None
            if owner:
                decls = self.idx.class_methods.get(owner, {}).get(str(a.get("name") or ""), [])
                syms = sorted({self.jcg._decl_symbol(self.idx, owner, str(a.get("name")), d) for d in decls})
                if len(syms) == 1:
                    return {"status": ff.EXACT, "symbol": syms[0], "reason": "java_method_reference"}
                if len(syms) > 1:
                    return {"status": ff.AMBIGUOUS, "candidates": syms, "reason": "java_method_reference_overloaded"}
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": str(a.get("name") or k)}

    def new_target(self, fid: str, owner: str, a: Mapping[str, Any]) -> Dict[str, Any]:
        if isinstance(a, Mapping) and a.get("kind") == "new":
            k, fq = self.resolve(fid, owner, a.get("type"))
            if k == "internal" and fq and self.type_id(fq):
                return {"status": ff.EXACT, "symbol": self.type_id(fq), "target_kind": "type",
                        "reason": "java_constructed_type"}
            if k == "external" and fq:
                return {"status": ff.EXTERNAL, "external_symbol": fq, "target_kind": "type", "reason": "java_external_type"}
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "target_kind": "type",
                "raw": str((a or {}).get("type") or (a or {}).get("name") or (a or {}).get("kind"))}

    def security(self) -> None:
        from analyzer.framework.jvm_declarative import make_caller

        for fq in sorted(self.owners):
            o = self.owners[fq]
            if not self.detected("spring_security", o.file):
                continue
            for m in o.methods:
                if not any(a == SPRING_BEAN for a, _ in m["anns"]):
                    continue
                if not any(self.resolve(o.file, fq, p) == ("external", HTTP_SECURITY) for p in m["params"]):
                    continue
                order_ann = next((ann for a, ann in m["anns"] if a == SPRING_ORDER), None)
                prec, pst = _ann_int(order_ann, "value")
                matchers: List[str] = []
                chain_matcher = None
                inner: List[Tuple[Mapping[str, Any], str]] = []
                for rec in getattr(self.pc[o.file], "method_calls", None) or ():
                    if not isinstance(rec, Mapping) or rec.get("caller_owner_fq") != fq or rec.get("caller_name") != m["name"]:
                        continue
                    if make_caller(self.jcg, self.idx, o.file, rec) != m["symbol"]:
                        continue
                    nm = str(rec.get("name") or "")
                    lits = [str(x.get("value")) for x in rec.get("args") or () if isinstance(x, Mapping) and x.get("kind") == "string"]
                    if nm in _SECURITY_MATCHERS:
                        if nm == "securityMatcher" and len(lits) == 1:
                            chain_matcher = lits[0]
                        matchers.extend(lits)
                    elif nm in ("addFilterBefore", "addFilterAfter", "addFilterAt") and rec.get("args"):
                        inner.append((rec, nm[len("addFilter"):].lower()))
                attrs: Dict[str, Any] = {"security": {"request_matchers": sorted(set(matchers))}}
                rec0 = self.middleware(
                    "spring_security", o.file, m.get("line"), None, SPRING_BEAN, "annotation", m["symbol"],
                    phase="security_filter_chain", scope=f"global:servlet:{self.maven_scope(o.file)}",
                    seq=(o.file, int(m.get("line") or 0), 0, 0), rule="spring_security.SecurityFilterChain",
                    matcher=(chain_matcher, ff.EXACT, "ant") if chain_matcher else None,
                    target={"status": ff.EXACT, "symbol": m["symbol"], "reason": "spring_security_filter_chain_bean"},
                    precedence=prec, precedence_status=pst if prec is not None else ff.UNRESOLVED, extra=attrs,
                    precedence_scale="spring_order")
                for rec, where in inner:
                    args = rec.get("args") or []
                    anchor = args[1] if len(args) > 1 and isinstance(args[1], Mapping) else {}
                    aval = str(anchor.get("value") or "")
                    written = aval[:-len(".class")] if aval.endswith(".class") else (aval if anchor.get("kind") == "class" else None)
                    k, afq = self.resolve(o.file, fq, written) if written else (None, None)
                    self.middleware(
                        "spring_security", o.file, int(rec.get("line") or 0), None,
                        f"{HTTP_SECURITY}#addFilter{where.capitalize()}", "imperative_call", m["symbol"],
                        phase="security_filter_chain", scope=f"security:{m['symbol']}",
                        seq=(o.file, int(rec["pos"][0]) if rec.get("pos") else 0, int(rec["pos"][1]) if rec.get("pos") else 0, 0),
                        rule="spring_security.addFilter", target=self.new_target(o.file, fq, args[0]),
                        extra={"anchor": afq, "position": where, "security_chain": rec0.get("_ref") or m["symbol"]},
                        col=int(rec["pos"][1]) if rec.get("pos") else None)


# ---------------------------------------------------------------------------
# Kotlin
# ---------------------------------------------------------------------------

class _KotlinHooks(_Base):
    language = "kotlin"
    inputs = ("kotlinparser.annotation_facts", "kotlinparser.supertypes", "kotlin.imports")

    def __init__(self, parse_cache: Mapping[str, Any], detected: Any, detection: Any, scan_root: Optional[Path]) -> None:
        super().__init__(parse_cache, detected, detection, scan_root)
        from analyzer.framework import jvm_declarative as jd

        self.k = jd._Kotlin(parse_cache, detected)
        self._build()

    def type_id(self, fq: str) -> Optional[str]:
        return self.k.types.type_id(fq)

    def resolve(self, fid: str, owner: str, written: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
        return self.k.resolve_type(fid, written)

    def _build(self) -> None:
        from analyzer_store.kotlin_symbol_identity import function_symbol_name, overloaded_groups

        for fid in sorted(self.pc):
            pf = self.pc[fid]
            pkg = str(getattr(pf, "package_name", "") or "")
            for c in list(getattr(pf, "classes", None) or ()) + list(getattr(pf, "objects", None) or ()):
                fq = str(getattr(c, "fq_name", "") or "")
                if not fq:
                    continue
                o = self.owners.setdefault(fq, _Owner(fq, fid))
                for st in getattr(c, "super_types", None) or ():
                    raw = str(st)
                    k, sfq = self.resolve(fid, fq, raw)
                    if k == "internal" and sfq:
                        o.internal_supers.append(sfq)
                    elif k == "external" and sfq:
                        o.external_supers.append((sfq, raw))
            functions = list(getattr(pf, "functions", None) or ())
            overloaded = overloaded_groups(functions)
            raw = getattr(pf, "raw", None) or {}
            facts = [f for f in (raw.get("annotation_facts") if isinstance(raw, Mapping) else None) or ()
                     if isinstance(f, Mapping)]
            anns_by_fn: Dict[str, List[Tuple[str, Mapping[str, Any]]]] = {}
            lines_by_fn: Dict[str, Optional[int]] = {}
            pann_by_fn: Dict[str, List[Tuple[int, str]]] = {}
            for f in facts:
                tk = f.get("target_kind")
                anns = self.k.anns(fid, f)
                if tk == "type" and str(f.get("owner_fq") or "") in self.owners:
                    self.owners[str(f["owner_fq"])].type_anns = anns
                    self.owners[str(f["owner_fq"])].line = f.get("line")
                elif tk == "function":
                    anns_by_fn.setdefault(str(f.get("name") or ""), []).extend(anns)
                    lines_by_fn[str(f.get("name") or "")] = f.get("line")
                elif tk == "parameter":
                    for afq, _a in anns:
                        pann_by_fn.setdefault(str(f.get("name") or ""), []).append((int(f.get("param_index") or 0), afq))
            for fn in functions:
                fq = str(getattr(fn, "fq_name", "") or "")
                owner_fq, _, mname = fq.rpartition(".")
                if owner_fq not in self.owners or not getattr(fn, "is_member", False):
                    continue
                n = function_symbol_name(fn, pkg, overloaded)
                if not n:
                    continue
                self.owners[owner_fq].methods.append({
                    "name": mname, "symbol": f"{fid}#{n}", "line": lines_by_fn.get(fq),
                    "params": list(getattr(fn, "value_parameter_types", None) or ()),
                    "anns": anns_by_fn.get(fq, []), "param_anns": pann_by_fn.get(fq, [])})

    def run(self) -> Dict[str, List[Any]]:
        self.lifecycle()
        self.annotated_events()
        self.filters()
        self.compose_effects()
        self.manifests_xml()
        return self.finish()

    def compose_effects(self) -> None:
        """`LaunchedEffect(key) { .. }` / `DisposableEffect` / `SideEffect`
        from androidx.compose.runtime (explicit or star import, not shadowed,
        not a same-package function): LIFECYCLE_HOOK of the calling
        composable, target = the effect lambda `<caller>.<lambda#N>`."""
        from analyzer_store.call_graph_types import make_symbol_id
        from analyzer_store.kotlin_symbol_identity import caller_symbol_name, overloaded_groups

        for fid in sorted(self.pc):
            pf = self.pc[fid]
            if not self.detected("compose", fid):
                continue
            raw = getattr(pf, "raw", None) or {}
            sites = raw.get("call_sites") if isinstance(raw, Mapping) else None
            if not sites:
                continue
            pkg = str(getattr(pf, "package_name", "") or "")
            explicit = self.k.explicit.get(fid, {})
            stars = set(self.k.stars.get(fid, ()))
            own = {str(getattr(fn, "name", "") or "") for fn in getattr(pf, "functions", None) or ()}
            overloaded = overloaded_groups(getattr(pf, "functions", None) or ())
            for rec in sites:
                name = str((rec or {}).get("name") or "")
                if name not in COMPOSE_EFFECTS or rec.get("qualified") or rec.get("shadowed") or not rec.get("caller_function_fq"):
                    continue
                ident = explicit.get(name) or (f"{COMPOSE_RUNTIME}.{name}" if COMPOSE_RUNTIME in stars and name not in own else None)
                if ident != f"{COMPOSE_RUNTIME}.{name}":
                    continue
                csym = make_symbol_id(fid, name=caller_symbol_name(
                    caller_fq=str(rec["caller_function_fq"]), caller_class_fq=rec.get("caller_class_fq"),
                    caller_receiver_type=rec.get("caller_receiver_type"), caller_signature=rec.get("caller_signature"),
                    package=pkg, overloaded=overloaded))
                lam = [a for a in rec.get("args") or () if isinstance(a, Mapping) and a.get("kind") == "lambda" and a.get("lambda")]
                target = ({"status": ff.EXACT, "symbol": f"{csym}.<lambda#{lam[-1]['lambda']}>", "reason": "kotlin_effect_lambda"}
                          if lam else {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": name})
                phase, rank = COMPOSE_EFFECTS[name]
                pos = rec.get("pos") or [None, None]
                r = ff.make_registration(
                    framework="compose", language="kotlin", kind="LIFECYCLE_HOOK", mechanism="imperative_call",
                    site={"file": fid, "line": pos[0], "col": pos[1], "caller_symbol": csym, "registrar": ident},
                    target=target, adapter=ADAPTER, rule=f"compose.{name}", inputs=("kotlinparser.call_sites", "kotlin.imports"),
                    attributes={"lifecycle": {"phase": phase, "rank": rank, "owner": csym, "contract": ident}},
                    registrar_leaf=name,
                )
                if lam:
                    r["attributes"]["handler"] = {"anonymous": True}
                    self.rels.append({"kind": "FRAMEWORK_LIFECYCLE", "src": csym, "dst": target["symbol"],
                                      "status": ff.EXACT, "framework": "compose", "language": "kotlin",
                                      "order": rank, "order_status": ff.EXACT, "attributes": {"phase": phase}})
                self.ev.regs.append(r)
