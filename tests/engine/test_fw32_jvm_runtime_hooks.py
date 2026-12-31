# SPDX-License-Identifier: AGPL-3.0-only
"""Framework coverage: JVM runtime hooks (analyzer/framework/jvm_runtime_hooks.py), the events engine
(analyzer/framework/events.py) and the middleware ordering engine (analyzer/framework/ordering.py), Java.

One inline Gradle build (a Spring Boot application and a `legacy` servlet module), analyzed once.

Lifecycle. A method of a class whose supertypes reach an import-proven contract type is a LIFECYCLE_HOOK
with its phase (`InitializingBean`, `DisposableBean`, `HandlerInterceptor`, `OncePerRequestFilter`, servlet
`Filter` / `HttpServlet` through an internal base class / `ServletContextListener`); `@PostConstruct` /
`@PreDestroy` and the JUnit 5 annotations likewise; a `CommandLineRunner.run` is a COMMAND_ENTRY.

Events and schedules. `@EventListener` (key = parameter type or `classes`), `@TransactionalEventListener`,
`ApplicationListener<E>`, CDI `@Observes`, Vert.x `EventBus.consumer` are EVENT_SUBSCRIBER rows; publishers
(`publishEvent(new E())`, `Event<E>.fire`, `EventBus.publish / send`) join them by key (EVENT_PUBLISHES); a
published key nobody listens to and a non-literal event are diagnostics rows; a listener of a framework's
own event type is marked external. `@Scheduled` members give the schedule kind / value / status.

Middleware. Spring filter beans ordered by `@Order`, `@WebFilter` url patterns, `addInterceptor(..)` with
ant path patterns in source order, the `SecurityFilterChain` bean with its matcher and added filters,
web.xml filter mappings in document order; each route's effective chain and the MIDDLEWARE_* relations.

web.xml. Servlet mappings (ROUTE_HANDLER on the servlet type), listeners, a class that does not exist.

Look-alikes that must stay silent: a local interface named `InitializingBean`, local `@Scheduled` /
`@EventListener` annotations, a `run(String...)` method on an unrelated class, a filter class that is
neither a bean nor mapped.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
D = "src/main/java/app/"
T = "src/test/java/app/"
L = "legacy/src/main/java/legacy/"
WEB_XML = "legacy/src/main/webapp/WEB-INF/web.xml"

FILES = {
    "build.gradle":
        "plugins {\n    id 'java'\n    id 'org.springframework.boot' version '3.2.0'\n}\n\n"
        "dependencies {\n"
        "    implementation 'org.springframework.boot:spring-boot-starter-web:3.2.0'\n"
        "    implementation 'org.springframework.boot:spring-boot-starter-security:3.2.0'\n"
        "    implementation 'jakarta.servlet:jakarta.servlet-api:6.0.0'\n"
        "    implementation 'jakarta.enterprise:jakarta.enterprise.cdi-api:4.0.1'\n"
        "    implementation 'io.vertx:vertx-core:4.5.0'\n"
        "    testImplementation 'org.junit.jupiter:junit-jupiter:5.10.0'\n"
        "}\n",
    # ---- events
    D + "UserCreated.java": "package app;\n\npublic class UserCreated {\n}\n",
    D + "UserDeleted.java": "package app;\n\npublic class UserDeleted {\n}\n",
    D + "AuditEvent.java": "package app;\n\npublic class AuditEvent {\n}\n",
    D + "Listeners.java":
        "package app;\n\n"
        "import jakarta.annotation.PostConstruct;\nimport jakarta.annotation.PreDestroy;\n"
        "import org.springframework.boot.context.event.ApplicationReadyEvent;\n"
        "import org.springframework.context.event.EventListener;\n"
        "import org.springframework.scheduling.annotation.Scheduled;\n"
        "import org.springframework.stereotype.Component;\n"
        "import org.springframework.transaction.event.TransactionalEventListener;\n\n"
        "@Component\npublic class Listeners {\n"
        "    @EventListener\n    public void onCreated(UserCreated event) {\n    }\n\n"
        "    @EventListener(classes = UserDeleted.class)\n    public void onDeleted() {\n    }\n\n"
        "    @TransactionalEventListener\n    public void afterCommit(AuditEvent event) {\n    }\n\n"
        "    @EventListener\n    public void onReady(ApplicationReadyEvent event) {\n    }\n\n"
        "    @Scheduled(cron = \"0 0 * * * *\")\n    public void hourly() {\n    }\n\n"
        "    @Scheduled(fixedRate = 5000, initialDelay = 1000)\n    public void poll() {\n    }\n\n"
        "    @Scheduled(fixedDelayString = \"${jobs.delay}\")\n    public void configured() {\n    }\n\n"
        "    @PostConstruct\n    void init() {\n    }\n\n"
        "    @PreDestroy\n    void shutdown() {\n    }\n}\n",
    D + "TypedListener.java":
        "package app;\n\nimport org.springframework.context.ApplicationListener;\n"
        "import org.springframework.stereotype.Component;\n\n"
        "@Component\npublic class TypedListener implements ApplicationListener<UserCreated> {\n"
        "    @Override\n    public void onApplicationEvent(UserCreated event) {\n    }\n}\n",
    D + "UserService.java":
        "package app;\n\nimport org.springframework.context.ApplicationEventPublisher;\n"
        "import org.springframework.stereotype.Service;\n\n"
        "@Service\npublic class UserService {\n"
        "    private final ApplicationEventPublisher events;\n\n"
        "    public UserService(ApplicationEventPublisher events) {\n        this.events = events;\n    }\n\n"
        "    public void create() {\n        events.publishEvent(new UserCreated());\n    }\n\n"
        "    public void orphan() {\n        events.publishEvent(new Unheard());\n    }\n\n"
        "    public void forward(Object event) {\n        events.publishEvent(event);\n    }\n}\n",
    D + "Unheard.java": "package app;\n\npublic class Unheard {\n}\n",
    D + "CdiBeans.java":
        "package app;\n\nimport jakarta.enterprise.event.Event;\nimport jakarta.enterprise.event.Observes;\n\n"
        "public class CdiBeans {\n"
        "    private Event<AuditEvent> audit;\n\n"
        "    public void record(AuditEvent e) {\n        audit.fire(e);\n    }\n\n"
        "    public void onAudit(@Observes AuditEvent e) {\n    }\n}\n",
    D + "BusVerticle.java":
        "package app;\n\nimport io.vertx.core.AbstractVerticle;\nimport io.vertx.core.eventbus.EventBus;\n"
        "import io.vertx.core.eventbus.Message;\n\n"
        "public class BusVerticle extends AbstractVerticle {\n"
        "    @Override\n    public void start() {\n"
        "        EventBus bus = vertx.eventBus();\n"
        "        bus.consumer(\"orders.created\", this::onOrder);\n"
        "        bus.publish(\"orders.created\", \"o-1\");\n"
        "        vertx.eventBus().send(\"orders.audit\", \"o-1\");\n"
        "    }\n\n"
        "    void onOrder(Message<String> message) {\n    }\n}\n",
    # ---- lifecycle contracts and runners
    D + "Warmup.java":
        "package app;\n\nimport org.springframework.beans.factory.DisposableBean;\n"
        "import org.springframework.beans.factory.InitializingBean;\nimport org.springframework.stereotype.Component;\n\n"
        "@Component\npublic class Warmup implements InitializingBean, DisposableBean {\n"
        "    @Override\n    public void afterPropertiesSet() {\n    }\n\n"
        "    @Override\n    public void destroy() {\n    }\n\n"
        "    public void helper() {\n    }\n}\n",
    D + "SeedRunner.java":
        "package app;\n\nimport org.springframework.boot.CommandLineRunner;\n"
        "import org.springframework.stereotype.Component;\n\n"
        "@Component\npublic class SeedRunner implements CommandLineRunner {\n"
        "    @Override\n    public void run(String... args) {\n    }\n}\n",
    L + "BaseServlet.java":
        "package legacy;\n\nimport jakarta.servlet.http.HttpServlet;\n\n"
        "public abstract class BaseServlet extends HttpServlet {\n}\n",
    L + "ReportServlet.java":
        "package legacy;\n\nimport jakarta.servlet.http.HttpServletRequest;\n"
        "import jakarta.servlet.http.HttpServletResponse;\n\n"
        "public class ReportServlet extends BaseServlet {\n"
        "    @Override\n    public void init() {\n    }\n\n"
        "    @Override\n    protected void doGet(HttpServletRequest req, HttpServletResponse resp) {\n    }\n\n"
        "    void render() {\n    }\n}\n",
    L + "StatusServlet.java":
        "package legacy;\n\nimport jakarta.servlet.http.HttpServlet;\n\n"
        "public class StatusServlet extends HttpServlet {\n}\n",
    L + "StartupListener.java":
        "package legacy;\n\nimport jakarta.servlet.ServletContextEvent;\nimport jakarta.servlet.ServletContextListener;\n\n"
        "public class StartupListener implements ServletContextListener {\n"
        "    @Override\n    public void contextInitialized(ServletContextEvent sce) {\n    }\n}\n",
    L + "AccessFilter.java":
        "package legacy;\n\nimport jakarta.servlet.Filter;\nimport jakarta.servlet.FilterChain;\n"
        "import jakarta.servlet.ServletRequest;\nimport jakarta.servlet.ServletResponse;\n\n"
        "public class AccessFilter implements Filter {\n"
        "    @Override\n    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain) {\n"
        "    }\n}\n",
    L + "ReportFilter.java":
        "package legacy;\n\nimport jakarta.servlet.Filter;\nimport jakarta.servlet.FilterChain;\n"
        "import jakarta.servlet.ServletRequest;\nimport jakarta.servlet.ServletResponse;\n\n"
        "public class ReportFilter implements Filter {\n"
        "    @Override\n    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain) {\n"
        "    }\n}\n",
    # look-alike: a local base class named like a framework contract proves nothing
    D + "fake/InitializingBean.java":
        "package app.fake;\n\npublic interface InitializingBean {\n    void afterPropertiesSet();\n}\n",
    D + "fake/Pretender.java":
        "package app.fake;\n\npublic class Pretender implements InitializingBean {\n"
        "    public void afterPropertiesSet() {\n    }\n\n"
        "    public void run(String... args) {\n    }\n}\n",
    # look-alike: annotations of the same simple names declared by the repository
    D + "fake/Scheduled.java": "package app.fake;\n\npublic @interface Scheduled {\n    String cron() default \"\";\n}\n",
    D + "fake/EventListener.java": "package app.fake;\n\npublic @interface EventListener {\n}\n",
    D + "fake/Imitation.java":
        "package app.fake;\n\npublic class Imitation {\n"
        "    @Scheduled(cron = \"* * * * * *\")\n    public void tick() {\n    }\n\n"
        "    @EventListener\n    public void heard(String event) {\n    }\n}\n",
    # ---- middleware
    D + "TraceFilter.java":
        "package app;\n\nimport org.springframework.core.annotation.Order;\n"
        "import org.springframework.stereotype.Component;\n"
        "import org.springframework.web.filter.OncePerRequestFilter;\n\n"
        "@Component\n@Order(1)\npublic class TraceFilter extends OncePerRequestFilter {\n"
        "    @Override\n    protected void doFilterInternal(jakarta.servlet.http.HttpServletRequest request,\n"
        "            jakarta.servlet.http.HttpServletResponse response, jakarta.servlet.FilterChain chain) {\n    }\n}\n",
    D + "TenantFilter.java":
        "package app;\n\nimport org.springframework.core.annotation.Order;\n"
        "import org.springframework.stereotype.Component;\n"
        "import org.springframework.web.filter.OncePerRequestFilter;\n\n"
        "@Component\n@Order(2)\npublic class TenantFilter extends OncePerRequestFilter {\n"
        "    @Override\n    protected void doFilterInternal(jakarta.servlet.http.HttpServletRequest request,\n"
        "            jakarta.servlet.http.HttpServletResponse response, jakarta.servlet.FilterChain chain) {\n    }\n}\n",
    D + "AdminFilter.java":
        "package app;\n\nimport jakarta.servlet.Filter;\nimport jakarta.servlet.FilterChain;\n"
        "import jakarta.servlet.ServletRequest;\nimport jakarta.servlet.ServletResponse;\n"
        "import jakarta.servlet.annotation.WebFilter;\n\n"
        "@WebFilter(\"/admin/*\")\npublic class AdminFilter implements Filter {\n"
        "    @Override\n    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain) {\n    }\n}\n",
    # a filter class that is no bean and has no @WebFilter: not registered anywhere
    D + "UnusedFilter.java":
        "package app;\n\nimport org.springframework.web.filter.OncePerRequestFilter;\n\n"
        "public class UnusedFilter extends OncePerRequestFilter {\n"
        "    @Override\n    protected void doFilterInternal(jakarta.servlet.http.HttpServletRequest request,\n"
        "            jakarta.servlet.http.HttpServletResponse response, jakarta.servlet.FilterChain chain) {\n    }\n}\n",
    D + "AuthInterceptor.java":
        "package app;\n\nimport org.springframework.web.servlet.HandlerInterceptor;\n\n"
        "public class AuthInterceptor implements HandlerInterceptor {\n"
        "    @Override\n    public boolean preHandle(jakarta.servlet.http.HttpServletRequest request,\n"
        "            jakarta.servlet.http.HttpServletResponse response, Object handler) {\n        return true;\n    }\n}\n",
    D + "LogInterceptor.java":
        "package app;\n\nimport org.springframework.web.servlet.HandlerInterceptor;\n\n"
        "public class LogInterceptor implements HandlerInterceptor {\n}\n",
    D + "WebConfig.java":
        "package app;\n\nimport org.springframework.context.annotation.Configuration;\n"
        "import org.springframework.web.servlet.config.annotation.InterceptorRegistry;\n"
        "import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;\n\n"
        "@Configuration\npublic class WebConfig implements WebMvcConfigurer {\n"
        "    @Override\n    public void addInterceptors(InterceptorRegistry registry) {\n"
        "        registry.addInterceptor(new LogInterceptor());\n"
        "        registry.addInterceptor(new AuthInterceptor()).addPathPatterns(\"/api/**\");\n"
        "    }\n}\n",
    D + "SecurityConfig.java":
        "package app;\n\nimport org.springframework.context.annotation.Bean;\n"
        "import org.springframework.context.annotation.Configuration;\n"
        "import org.springframework.security.config.annotation.web.builders.HttpSecurity;\n"
        "import org.springframework.security.web.SecurityFilterChain;\n"
        "import org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter;\n\n"
        "@Configuration\npublic class SecurityConfig {\n"
        "    @Bean\n    public SecurityFilterChain chain(HttpSecurity http) throws Exception {\n"
        "        http.securityMatcher(\"/api/**\");\n"
        "        http.addFilterBefore(new TenantFilter(), UsernamePasswordAuthenticationFilter.class);\n"
        "        return http.build();\n"
        "    }\n}\n",
    D + "ApiController.java":
        "package app;\n\nimport org.springframework.web.bind.annotation.GetMapping;\n"
        "import org.springframework.web.bind.annotation.RequestMapping;\n"
        "import org.springframework.web.bind.annotation.RestController;\n\n"
        "@RestController\n@RequestMapping(\"/api\")\npublic class ApiController {\n"
        "    @GetMapping(\"/users\")\n    public String users() {\n        return \"u\";\n    }\n}\n",
    D + "PublicController.java":
        "package app;\n\nimport org.springframework.web.bind.annotation.GetMapping;\n"
        "import org.springframework.web.bind.annotation.RestController;\n\n"
        "@RestController\npublic class PublicController {\n"
        "    @GetMapping(\"/health\")\n    public String health() {\n        return \"ok\";\n    }\n}\n",
    WEB_XML:
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<web-app xmlns=\"https://jakarta.ee/xml/ns/jakartaee\" version=\"6.0\">\n"
        "  <filter>\n    <filter-name>access</filter-name>\n    <filter-class>legacy.AccessFilter</filter-class>\n"
        "  </filter>\n"
        "  <filter>\n    <filter-name>report</filter-name>\n    <filter-class>legacy.ReportFilter</filter-class>\n"
        "  </filter>\n"
        "  <filter-mapping>\n    <filter-name>access</filter-name>\n    <url-pattern>/*</url-pattern>\n"
        "  </filter-mapping>\n"
        "  <filter-mapping>\n    <filter-name>report</filter-name>\n    <url-pattern>/reports/*</url-pattern>\n"
        "  </filter-mapping>\n"
        "  <servlet>\n    <servlet-name>report</servlet-name>\n    <servlet-class>legacy.ReportServlet</servlet-class>\n"
        "  </servlet>\n"
        "  <servlet-mapping>\n    <servlet-name>report</servlet-name>\n    <url-pattern>/reports/daily</url-pattern>\n"
        "  </servlet-mapping>\n"
        "  <servlet>\n    <servlet-name>status</servlet-name>\n    <servlet-class>legacy.StatusServlet</servlet-class>\n"
        "  </servlet>\n"
        "  <servlet-mapping>\n    <servlet-name>status</servlet-name>\n    <url-pattern>/status</url-pattern>\n"
        "  </servlet-mapping>\n"
        "  <servlet>\n    <servlet-name>gone</servlet-name>\n    <servlet-class>legacy.MissingServlet</servlet-class>\n"
        "  </servlet>\n"
        "  <servlet-mapping>\n    <servlet-name>gone</servlet-name>\n    <url-pattern>/gone</url-pattern>\n"
        "  </servlet-mapping>\n"
        "  <listener>\n    <listener-class>legacy.StartupListener</listener-class>\n  </listener>\n"
        "</web-app>\n",
    "legacy/build.gradle":
        "plugins {\n    id 'war'\n}\n\n"
        "dependencies {\n    compileOnly 'jakarta.servlet:jakarta.servlet-api:6.0.0'\n}\n",
    T + "UserServiceTest.java":
        "package app;\n\nimport org.junit.jupiter.api.AfterEach;\nimport org.junit.jupiter.api.BeforeAll;\n"
        "import org.junit.jupiter.api.BeforeEach;\nimport org.junit.jupiter.api.Test;\n"
        "import org.junit.jupiter.params.ParameterizedTest;\n\n"
        "class UserServiceTest {\n"
        "    @BeforeAll\n    static void boot() {\n    }\n\n"
        "    @BeforeEach\n    void setUp() {\n    }\n\n"
        "    @Test\n    void creates() {\n    }\n\n"
        "    @ParameterizedTest\n    void createsMany(int n) {\n    }\n\n"
        "    @AfterEach\n    void tearDown() {\n    }\n\n"
        "    void helper() {\n    }\n}\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def fw(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw32")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw32-jvm-runtime-hooks")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    section = bundle["framework"]
    assert section["population"]["embedded"] is True and section["population"]["complete"] is True
    return section


def _sym(name, member=None, base=D, pkg="app"):
    return f"{base}{name}.java#{pkg}.{name}" + (f".{member}" if member else "")


def _regs(fw, kind, **where):
    out = [r for r in fw["population"]["registrations"] if r["kind"] == kind]
    for k, v in where.items():
        out = [r for r in out if (r["provenance"]["rule"] if k == "rule" else r.get(k)) == v]
    return out


def _one(fw, kind, target):
    hits = [r for r in _regs(fw, kind) if r["target"].get("symbol") == target]
    assert len(hits) == 1, (kind, target, hits)
    return hits[0]


def _rels(fw, kind):
    return [r for r in fw["population"]["relations"] if r["kind"] == kind]


def _chain(route):
    return [(c["target"], c["phase"], c["order_status"], c["applies_status"])
            for c in route["attributes"]["middleware_chain"]]


def test_detections(fw):
    by = {(d["framework"], d["scope"]): d["status"] for d in fw["population"]["detections"]}
    for key in ("spring_core", "spring_web", "spring_events", "spring_security", "servlet", "jakarta_cdi", "vertx",
                "junit5"):
        assert by.get((key, ".")) == "EXACT", (key, by)
    # the nested module is its own scope; nothing of Spring is there
    assert by.get(("servlet", "legacy")) == "EXACT", by
    assert not [k for k in by if k[1] == "legacy" and k[0].startswith("spring")], by


def test_contract_lifecycle_hooks(fw):
    def lc(target):
        r = _one(fw, "LIFECYCLE_HOOK", target)
        assert r["status"] == "EXACT" and r["mechanism"] == "type_contract", r
        return r["framework"], r["attributes"]["lifecycle"]["phase"], r["attributes"]["lifecycle"]["contract"]

    assert lc(_sym("Warmup", "afterPropertiesSet")) == \
        ("spring_core", "init", "org.springframework.beans.factory.InitializingBean#afterPropertiesSet")
    assert lc(_sym("Warmup", "destroy")) == \
        ("spring_core", "destroy", "org.springframework.beans.factory.DisposableBean#destroy")
    assert lc(_sym("AuthInterceptor", "preHandle")) == \
        ("spring_web", "pre_handle", "org.springframework.web.servlet.HandlerInterceptor#preHandle")
    assert lc(_sym("TraceFilter", "doFilterInternal")) == \
        ("spring_web", "filter", "org.springframework.web.filter.OncePerRequestFilter#doFilterInternal")
    assert lc(_sym("AdminFilter", "doFilter")) == ("servlet", "filter", "jakarta.servlet.Filter#doFilter")
    # through the internal abstract base class
    assert lc(_sym("ReportServlet", "doGet", L, "legacy")) == \
        ("servlet", "request", "jakarta.servlet.http.HttpServlet#doGet")
    assert lc(_sym("ReportServlet", "init", L, "legacy")) == ("servlet", "init", "jakarta.servlet.http.HttpServlet#init")
    assert lc(_sym("StartupListener", "contextInitialized", L, "legacy")) == \
        ("servlet", "context_init", "jakarta.servlet.ServletContextListener#contextInitialized")
    owner = _one(fw, "LIFECYCLE_HOOK", _sym("Warmup", "destroy"))
    assert owner["site"]["caller_symbol"] == _sym("Warmup") and owner["attributes"]["lifecycle"]["owner"] == _sym("Warmup")
    order = {r["dst"]: r["order"] for r in _rels(fw, "FRAMEWORK_LIFECYCLE") if r["src"] == _sym("Warmup")}
    assert order == {_sym("Warmup", "afterPropertiesSet"): 2, _sym("Warmup", "destroy"): 9}


def test_methods_outside_the_contract_are_not_hooks(fw):
    targets = {r["target"].get("symbol") for r in fw["population"]["registrations"]}
    assert _sym("Warmup", "helper") not in targets
    assert _sym("ReportServlet", "render", L, "legacy") not in targets


def test_annotation_lifecycle_hooks(fw):
    init = _one(fw, "LIFECYCLE_HOOK", _sym("Listeners", "init"))
    assert (init["framework"], init["mechanism"], init["provenance"]["rule"]) == \
        ("spring_core", "annotation", "spring_core.PostConstruct")
    assert init["attributes"]["lifecycle"]["phase"] == "post_construct"
    assert init["site"]["registrar"] == "jakarta.annotation.PostConstruct"
    stop = _one(fw, "LIFECYCLE_HOOK", _sym("Listeners", "shutdown"))
    assert stop["attributes"]["lifecycle"]["phase"] == "pre_destroy"


def test_junit5_hooks_name_their_test_owner(fw):
    owner = T + "UserServiceTest.java#app.UserServiceTest"
    hooks = {r["target"]["symbol"].rsplit(".", 1)[-1]: r for r in _regs(fw, "LIFECYCLE_HOOK", framework="junit5")}
    assert {k: v["attributes"]["lifecycle"]["phase"] for k, v in hooks.items()} == {
        "boot": "class_setup", "setUp": "test_setup", "creates": "test", "createsMany": "test",
        "tearDown": "test_teardown"}
    for r in hooks.values():
        assert r["status"] == "EXACT" and r["attributes"]["lifecycle"]["test_owner"] == owner, r
    assert hooks["createsMany"]["site"]["registrar"] == "org.junit.jupiter.params.ParameterizedTest"


def test_command_line_runner_is_a_command_entry(fw):
    r = _one(fw, "COMMAND_ENTRY", _sym("SeedRunner", "run"))
    assert (r["framework"], r["status"], r["mechanism"]) == ("spring_core", "EXACT", "type_contract")
    assert r["attributes"]["command"] == {"channel": "spring_runner", "name": "SeedRunner", "path": "app.SeedRunner",
                                          "path_status": "EXACT",
                                          "runner": "org.springframework.boot.CommandLineRunner"}
    assert len(_regs(fw, "COMMAND_ENTRY")) == 1


def test_spring_event_subscribers_and_their_keys(fw):
    def ev(method, cls="Listeners"):
        r = _one(fw, "EVENT_SUBSCRIBER", _sym(cls, method))
        assert r["framework"] == "spring_events" and r["attributes"]["event"]["bus"] == "spring_events", r
        return r

    created = ev("onCreated")
    assert created["provenance"]["rule"] == "spring_events.EventListener"
    assert created["attributes"]["event"] == {
        "bus": "spring_events", "key_kind": "type", "key": _sym("UserCreated"), "key_id": _sym("UserCreated"),
        "key_status": "EXACT", "publishers": [_sym("UserService", "create")]}
    # the `classes` member names the event type of a parameterless listener
    deleted = ev("onDeleted")["attributes"]["event"]
    assert (deleted["key"], deleted["key_status"], deleted["publishers"]) == (_sym("UserDeleted"), "EXACT", [])
    tx = ev("afterCommit")
    assert tx["provenance"]["rule"] == "spring_events.TransactionalEventListener"
    assert tx["attributes"]["event"]["key"] == _sym("AuditEvent")
    # a framework event type: an external key, no in-tree publisher expected
    ready = ev("onReady")["attributes"]["event"]
    assert ready["key"] == "ext:org.springframework.boot.context.event.ApplicationReadyEvent"
    assert ready["external_event"] is True
    typed = ev("onApplicationEvent", "TypedListener")
    assert typed["mechanism"] == "type_contract"
    assert typed["site"]["registrar"] == "org.springframework.context.ApplicationListener#onApplicationEvent"
    assert typed["attributes"]["event"]["key"] == _sym("UserCreated")
    assert typed["attributes"]["event"]["publishers"] == [_sym("UserService", "create")]


def test_publishers_join_subscribers_by_key(fw):
    pubs = {(r["src"], r["dst"]): r for r in _rels(fw, "EVENT_PUBLISHES")}
    spring = pubs[(_sym("UserService", "create"), _sym("UserCreated"))]
    assert spring["status"] == "EXACT" and spring["framework"] == "spring_events"
    assert spring["attributes"]["registrar"] == "org.springframework.context.ApplicationEventPublisher#publishEvent"
    assert sorted(spring["attributes"]["subscriber"]) == sorted(
        [_one(fw, "EVENT_SUBSCRIBER", _sym("Listeners", "onCreated"))["id"],
         _one(fw, "EVENT_SUBSCRIBER", _sym("TypedListener", "onApplicationEvent"))["id"]])
    # CDI: `Event<AuditEvent>.fire` joins the `@Observes AuditEvent` parameter, on its own bus
    cdi = pubs[(_sym("CdiBeans", "record"), _sym("AuditEvent"))]
    assert (cdi["framework"], cdi["attributes"]["bus"]) == ("jakarta_cdi", "cdi_events")
    observer = _one(fw, "EVENT_SUBSCRIBER", _sym("CdiBeans", "onAudit"))
    assert cdi["attributes"]["subscriber"] == [observer["id"]]
    assert observer["attributes"]["event"]["publishers"] == [_sym("CdiBeans", "record")]
    assert observer["site"]["registrar"] == "jakarta.enterprise.event.Observes"
    # the Spring listener of the same type is on another bus and is not joined to the CDI publisher
    assert _one(fw, "EVENT_SUBSCRIBER", _sym("Listeners", "afterCommit"))["attributes"]["event"]["publishers"] == []


def test_vertx_event_bus_addresses(fw):
    start = _sym("BusVerticle", "start")
    sub = _one(fw, "EVENT_SUBSCRIBER", _sym("BusVerticle", "onOrder"))
    assert (sub["framework"], sub["mechanism"], sub["provenance"]["rule"]) == \
        ("vertx", "imperative_call", "vertx.EventBus.consumer")
    assert sub["site"]["caller_symbol"] == start
    assert sub["attributes"]["event"] == {
        "bus": "vertx_eventbus", "key_kind": "channel", "key": "orders.created", "key_status": "EXACT",
        "key_id": "event:vertx_eventbus:orders.created", "publishers": [start]}
    pubs = {r["dst"]: r for r in _rels(fw, "EVENT_PUBLISHES") if r["framework"] == "vertx"}
    assert set(pubs) == {"event:vertx_eventbus:orders.created", "event:vertx_eventbus:orders.audit"}
    assert pubs["event:vertx_eventbus:orders.created"]["attributes"]["subscriber"] == [sub["id"]]
    # `vertx.eventBus().send(..)` inside a verticle, to an address nobody consumes
    assert pubs["event:vertx_eventbus:orders.audit"]["attributes"]["subscriber"] == []
    assert pubs["event:vertx_eventbus:orders.audit"]["attributes"]["registrar"] == "io.vertx.core.eventbus.EventBus#send"


def test_event_diagnostics(fw):
    diags = [d for d in fw["population"]["diagnostics"] if d["kind"] == "EVENT_PUBLISHES"]
    by = {(d["reason"], d["site"]["caller_symbol"]): d for d in diags}
    assert set(by) == {("event_no_subscriber", _sym("UserService", "orphan")),
                       ("event_no_subscriber", _sym("BusVerticle", "start")),
                       ("dynamic_expression", _sym("UserService", "forward"))}
    assert by[("event_no_subscriber", _sym("UserService", "orphan"))]["key_id"] == _sym("Unheard")
    assert by[("event_no_subscriber", _sym("BusVerticle", "start"))]["raw"] == "orders.audit"
    # a non-literal event never joins
    assert not [r for r in _rels(fw, "EVENT_PUBLISHES") if r["src"] == _sym("UserService", "forward")]


def test_scheduled_entries(fw):
    def sched(method):
        r = _one(fw, "SCHEDULED_ENTRY", _sym("Listeners", method))
        assert (r["framework"], r["status"], r["provenance"]["rule"]) == ("spring_events", "EXACT", "spring_events.Scheduled")
        return r["attributes"]["schedule"]

    assert sched("hourly") == {"kind": "cron", "value": "0 0 * * * *", "schedule_status": "EXACT"}
    assert sched("poll") == {"kind": "fixed_rate", "value": "5000", "schedule_status": "EXACT",
                             "also": [{"kind": "initial_delay", "value": "1000", "schedule_status": "EXACT"}]}
    assert sched("configured") == {"kind": "fixed_delay", "value": "${jobs.delay}", "schedule_status": "PARTIAL",
                                   "note": "property_placeholder"}
    assert len(_regs(fw, "SCHEDULED_ENTRY")) == 3


def test_same_named_local_types_and_annotations_prove_nothing(fw):
    text = json.dumps(fw["population"])
    for name in ("app.fake", "app/fake/", "Pretender", "Imitation"):
        assert name not in text, name


def test_spring_filter_beans_are_ordered_by_order_annotation(fw):
    trace = _one(fw, "MIDDLEWARE", _sym("TraceFilter"))
    tenant = [r for r in _regs(fw, "MIDDLEWARE", rule="spring.filter_bean") if r["target"]["symbol"] == _sym("TenantFilter")]
    assert len(tenant) == 1
    for r, n in ((trace, 1), (tenant[0], 2)):
        mw = r["attributes"]["middleware"]
        assert (r["framework"], r["status"], r["target"]["target_kind"]) == ("spring_web", "EXACT", "type"), r
        assert (mw["phase"], mw["relation"], mw["scope"], mw["precedence"]) == \
            ("servlet_filter", "MIDDLEWARE_WRAPS", "global:servlet:.", n), mw
        assert (r["order"], r["order_status"]) == (n, "EXACT"), r
    # a filter class that is neither a bean nor mapped is not middleware
    assert not [r for r in _regs(fw, "MIDDLEWARE") if "UnusedFilter" in json.dumps(r)]


def test_web_filter_annotation_pattern(fw):
    r = [x for x in _regs(fw, "MIDDLEWARE", rule="servlet.WebFilter")]
    assert len(r) == 1 and r[0]["target"]["symbol"] == _sym("AdminFilter")
    mw = r[0]["attributes"]["middleware"]
    assert (mw["matcher"], mw["matcher_kind"], mw["matcher_status"]) == ("/admin/*", "servlet", "EXACT")
    # no declared order: its position among the ordered filters is not known
    assert r[0]["order_status"] == "UNRESOLVED"


def test_interceptors_in_source_order_with_path_patterns(fw):
    regs = sorted(_regs(fw, "MIDDLEWARE", rule="spring.addInterceptor"), key=lambda r: r["site"]["line"])
    assert [r["target"]["symbol"] for r in regs] == [_sym("LogInterceptor"), _sym("AuthInterceptor")]
    assert [(r["order"], r["order_status"]) for r in regs] == [(1, "EXACT"), (2, "EXACT")]
    for r in regs:
        assert r["site"]["caller_symbol"] == _sym("WebConfig", "addInterceptors")
        assert r["attributes"]["middleware"]["phase"] == "handler_interceptor"
        assert r["attributes"]["middleware"]["scope"] == "global:spring_mvc:."
    assert "matcher" not in regs[0]["attributes"]["middleware"]
    auth = regs[1]["attributes"]["middleware"]
    assert (auth["matcher"], auth["matcher_kind"], auth["matcher_status"]) == ("/api/**", "ant", "EXACT")


def test_security_filter_chain_bean_and_added_filter(fw):
    chain = _sym("SecurityConfig", "chain")
    bean = [r for r in _regs(fw, "MIDDLEWARE", rule="spring_security.SecurityFilterChain")]
    assert len(bean) == 1 and bean[0]["target"]["symbol"] == chain and bean[0]["framework"] == "spring_security"
    mw = bean[0]["attributes"]["middleware"]
    assert (mw["phase"], mw["relation"], mw["matcher"], mw["matcher_kind"]) == \
        ("security_filter_chain", "MIDDLEWARE_BEFORE", "/api/**", "ant")
    assert mw["security"] == {"request_matchers": ["/api/**"]}
    added = [r for r in _regs(fw, "MIDDLEWARE", rule="spring_security.addFilter")]
    assert len(added) == 1 and added[0]["target"]["symbol"] == _sym("TenantFilter")
    a = added[0]["attributes"]["middleware"]
    assert a["anchor"] == "org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter"
    assert (a["position"], a["security_chain"]) == ("before", chain)
    assert added[0]["site"]["caller_symbol"] == chain


def test_effective_chain_of_spring_routes(fw):
    users = _one(fw, "ROUTE_HANDLER", _sym("ApiController", "users"))
    assert users["attributes"]["route"]["path"] == "/api/users"
    assert [(t, p) for t, p, _o, _a in _chain(users)] == [
        (_sym("SecurityConfig", "chain"), "security_filter_chain"),
        (_sym("TraceFilter"), "servlet_filter"), (_sym("TenantFilter"), "servlet_filter"),
        (_sym("LogInterceptor"), "handler_interceptor"), (_sym("AuthInterceptor"), "handler_interceptor")]
    # outside /api: no security chain, no /api/** interceptor, no /admin/* filter
    health = _one(fw, "ROUTE_HANDLER", _sym("PublicController", "health"))
    assert _chain(health) == [(_sym("TraceFilter"), "servlet_filter", "EXACT", "EXACT"),
                              (_sym("TenantFilter"), "servlet_filter", "EXACT", "EXACT"),
                              (_sym("LogInterceptor"), "handler_interceptor", "EXACT", "EXACT")]
    assert health["attributes"]["middleware_chain_status"] == "EXACT"
    wraps = {(r["src"], r["order"]) for r in _rels(fw, "MIDDLEWARE_WRAPS") if r["dst"] == health["id"]}
    assert wraps == {(_sym("TraceFilter"), 1), (_sym("TenantFilter"), 2), (_sym("LogInterceptor"), 3)}
    before = [r for r in _rels(fw, "MIDDLEWARE_BEFORE") if r["dst"] == users["id"]]
    assert [r["src"] for r in before] == [_sym("SecurityConfig", "chain")]


def test_web_xml_filters_servlets_and_listener(fw):
    access, report = _sym("AccessFilter", None, L, "legacy"), _sym("ReportFilter", None, L, "legacy")
    filters = sorted(_regs(fw, "MIDDLEWARE", rule="servlet.web_xml.filter"), key=lambda r: r["order"])
    assert [(r["target"]["symbol"], r["order"], r["order_status"]) for r in filters] == \
        [(access, 1, "EXACT"), (report, 2, "EXACT")]
    for r, pattern in zip(filters, ("/*", "/reports/*")):
        assert r["mechanism"] == "config_file" and r["site"]["file"] == WEB_XML
        mw = r["attributes"]["middleware"]
        assert (mw["matcher"], mw["matcher_kind"], mw["scope"]) == (pattern, "servlet", "global:servlet:legacy")
    routes = {r["attributes"]["route"]["path"]: r for r in _regs(fw, "ROUTE_HANDLER", rule="servlet.web_xml.servlet")}
    assert set(routes) == {"/reports/daily", "/status"}
    daily = routes["/reports/daily"]
    assert daily["target"] == {"status": "EXACT", "symbol": _sym("ReportServlet", None, L, "legacy"),
                               "target_kind": "type", "reason": "servlet_type"}
    assert (daily["attributes"]["route"]["method"], daily["attributes"]["route"]["servlet_name"]) == ("*", "report")
    # document order; the /reports/* filter does not apply to /status
    assert [c["target"] for c in daily["attributes"]["middleware_chain"]] == [access, report]
    assert [c["target"] for c in routes["/status"]["attributes"]["middleware_chain"]] == [access]
    assert daily["attributes"]["middleware_chain_status"] == "EXACT"
    listener = [r for r in _regs(fw, "LIFECYCLE_HOOK", rule="servlet.web_xml.listener")]
    assert len(listener) == 1 and listener[0]["target"]["symbol"] == _sym("StartupListener", None, L, "legacy")
    assert listener[0]["target"]["target_kind"] == "type"


def test_web_xml_class_that_does_not_exist_is_a_diagnostics_row(fw):
    rows = [d for d in fw["population"]["diagnostics"] if d.get("raw") == "legacy.MissingServlet"]
    assert len(rows) == 1
    assert (rows[0]["framework"], rows[0]["kind"], rows[0]["status"], rows[0]["reason"]) == \
        ("servlet", "ROUTE_HANDLER", "UNRESOLVED", "string_target_unmatched")
    assert rows[0]["site"] == {"file": WEB_XML}
    assert not [r for r in _regs(fw, "ROUTE_HANDLER") if r["attributes"]["route"].get("path") == "/gone"]
