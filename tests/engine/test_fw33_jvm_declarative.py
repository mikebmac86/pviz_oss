# SPDX-License-Identifier: AGPL-3.0-only
"""Framework coverage: JVM declarative routes and dependency injection (analyzer/framework/jvm_declarative.py)
and the JVM imperative / DSL route adapters (analyzer/framework/jvm_adapter.py), Java and Kotlin.

One inline Gradle project (Java sources and a Kotlin source set), analyzed once.

Declarative routes. JAX-RS class `@Path` x method `@Path` + verb (a method `@Path` without a verb is a
sub-resource locator and no route; a resource class without a class `@Path` has an unknown prefix);
Spring MVC `@RequestMapping(method, path = {..})` fan-out, annotations found through an on-demand import, a
mapping on an interface (a client, not a server route); Servlet `@WebServlet(urlPatterns)`; Micronaut
`@Controller` + `@Get` / `@Post`; Kotlin Spring controllers.

Dependency injection. Stereotype beans and `@Bean` methods as providers (bean names, provided types through
the interface, `@Primary`), field / constructor / provider-parameter injection points and their
resolution: by type, by `@Qualifier`, ambiguous (two candidates) and unresolved (no provider).

Imperative routes. Vert.x `Router.router(..).get(..).handler(..)`, WebFlux functional
`route(GET(..), h).andRoute(..)`, Dropwizard `environment.jersey().register(new R())`, Ktor `routing { }`
with nested `route`, `install(Plugin)` and a `Route` extension function.

Look-alikes that must stay silent: a `@GetMapping` / `@RestController` pair declared by the repository
itself, a local class named `Router`, user functions named `routing` / `get`.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
D = "src/main/java/web/"
K = "src/main/kotlin/ktorapp/"

FILES = {
    "build.gradle":
        "plugins {\n    id 'java'\n    id 'org.jetbrains.kotlin.jvm' version '1.9.22'\n}\n\n"
        "dependencies {\n"
        "    implementation 'org.springframework.boot:spring-boot-starter-web:3.2.0'\n"
        "    implementation 'org.springframework.boot:spring-boot-starter-webflux:3.2.0'\n"
        "    implementation 'jakarta.ws.rs:jakarta.ws.rs-api:3.1.0'\n"
        "    implementation 'jakarta.servlet:jakarta.servlet-api:6.0.0'\n"
        "    implementation 'io.micronaut:micronaut-http:4.2.0'\n"
        "    implementation 'io.vertx:vertx-web:4.5.0'\n"
        "    implementation 'io.dropwizard:dropwizard-core:4.0.0'\n"
        "    implementation 'io.ktor:ktor-server-core:2.3.7'\n"
        "}\n",
    # ---- JAX-RS
    D + "OrderResource.java":
        "package web;\n\nimport jakarta.ws.rs.GET;\nimport jakarta.ws.rs.POST;\nimport jakarta.ws.rs.Path;\n\n"
        "@Path(\"/orders\")\npublic class OrderResource {\n"
        "    @GET\n    public String list() {\n        return \"\";\n    }\n\n"
        "    @GET\n    @Path(\"/{id}\")\n    public String get(String id) {\n        return id;\n    }\n\n"
        "    @POST\n    public String create() {\n        return \"\";\n    }\n\n"
        "    @Path(\"/items\")\n    public ItemResource items() {\n        return new ItemResource();\n    }\n}\n",
    D + "ItemResource.java":
        "package web;\n\nimport jakarta.ws.rs.GET;\n\n"
        "public class ItemResource {\n"
        "    @GET\n    public String all() {\n        return \"\";\n    }\n}\n",
    # ---- Spring MVC
    D + "AccountController.java":
        "package web;\n\nimport org.springframework.web.bind.annotation.*;\n\n"
        "@RestController\n@RequestMapping(\"/accounts\")\npublic class AccountController {\n"
        "    @RequestMapping(method = RequestMethod.POST, path = {\"/open\", \"/create\"})\n"
        "    public String open() {\n        return \"\";\n    }\n\n"
        "    @DeleteMapping(\"/{id}\")\n    public void close(String id) {\n    }\n\n"
        "    public String helper() {\n        return \"\";\n    }\n}\n",
    D + "AccountClient.java":
        "package web;\n\nimport org.springframework.web.bind.annotation.GetMapping;\n\n"
        "public interface AccountClient {\n"
        "    @GetMapping(\"/accounts/remote\")\n    String remote();\n}\n",
    D + "fake/GetMapping.java":
        "package web.fake;\n\npublic @interface GetMapping {\n    String value() default \"\";\n}\n",
    D + "fake/RestController.java": "package web.fake;\n\npublic @interface RestController {\n}\n",
    D + "fake/FakeController.java":
        "package web.fake;\n\n@RestController\npublic class FakeController {\n"
        "    @GetMapping(\"/fake\")\n    public String fake() {\n        return \"\";\n    }\n}\n",
    # ---- Servlet
    D + "ExportServlet.java":
        "package web;\n\nimport jakarta.servlet.annotation.WebServlet;\nimport jakarta.servlet.http.HttpServlet;\n\n"
        "@WebServlet(urlPatterns = {\"/export\", \"/export/*\"})\npublic class ExportServlet extends HttpServlet {\n}\n",
    # ---- Micronaut
    D + "PingController.java":
        "package web;\n\nimport io.micronaut.http.annotation.Controller;\nimport io.micronaut.http.annotation.Get;\n"
        "import io.micronaut.http.annotation.Post;\n\n"
        "@Controller(\"/mn\")\npublic class PingController {\n"
        "    @Get(\"/ping\")\n    public String ping() {\n        return \"pong\";\n    }\n\n"
        "    @Post\n    public String save() {\n        return \"\";\n    }\n}\n",
    # ---- DI
    D + "Notifier.java": "package web;\n\npublic interface Notifier {\n    void send(String text);\n}\n",
    D + "EmailNotifier.java":
        "package web;\n\nimport org.springframework.stereotype.Service;\n\n"
        "@Service(\"mail\")\npublic class EmailNotifier implements Notifier {\n"
        "    public void send(String text) {\n    }\n}\n",
    D + "SmsNotifier.java":
        "package web;\n\nimport org.springframework.stereotype.Component;\n\n"
        "@Component\npublic class SmsNotifier implements Notifier {\n"
        "    public void send(String text) {\n    }\n}\n",
    D + "Ledger.java": "package web;\n\npublic class Ledger {\n    public void post() {\n    }\n}\n",
    D + "Auditor.java": "package web;\n\npublic class Auditor {\n}\n",
    D + "AppConfig.java":
        "package web;\n\nimport org.springframework.context.annotation.Bean;\n"
        "import org.springframework.context.annotation.Configuration;\n\n"
        "@Configuration\npublic class AppConfig {\n"
        "    @Bean\n    public Ledger ledger() {\n        return new Ledger();\n    }\n}\n",
    D + "Billing.java":
        "package web;\n\nimport org.springframework.beans.factory.annotation.Autowired;\n"
        "import org.springframework.beans.factory.annotation.Qualifier;\n"
        "import org.springframework.stereotype.Service;\n\n"
        "@Service\npublic class Billing {\n"
        "    @Autowired\n    private Ledger ledger;\n\n"
        "    @Autowired\n    @Qualifier(\"mail\")\n    private Notifier mailer;\n\n"
        "    @Autowired\n    private Notifier anyNotifier;\n\n"
        "    @Autowired\n    private Auditor auditor;\n\n"
        "    public void charge() {\n        ledger.post();\n    }\n}\n",
    D + "Reports.java":
        "package web;\n\nimport org.springframework.stereotype.Service;\n\n"
        "@Service\npublic class Reports {\n"
        "    private final Billing billing;\n\n"
        "    public Reports(Billing billing) {\n        this.billing = billing;\n    }\n}\n",
    # ---- Vert.x
    D + "VertxRoutes.java":
        "package web;\n\nimport io.vertx.core.Vertx;\nimport io.vertx.ext.web.Router;\n"
        "import io.vertx.ext.web.RoutingContext;\n\n"
        "public class VertxRoutes {\n"
        "    public Router build(Vertx vertx) {\n"
        "        Router router = Router.router(vertx);\n"
        "        router.get(\"/vx/users\").handler(this::listUsers);\n"
        "        router.post(\"/vx/users\").handler(ctx -> ctx.end());\n"
        "        return router;\n"
        "    }\n\n"
        "    void listUsers(RoutingContext ctx) {\n    }\n}\n",
    # look-alike: a local class named Router is no registrar
    D + "fake/Router.java":
        "package web.fake;\n\npublic class Router {\n"
        "    public Router get(String path) {\n        return this;\n    }\n\n"
        "    public Router handler(Runnable r) {\n        return this;\n    }\n}\n",
    D + "fake/LocalRoutes.java":
        "package web.fake;\n\npublic class LocalRoutes {\n"
        "    public void build(Router router) {\n"
        "        router.get(\"/local\").handler(() -> { });\n"
        "    }\n}\n",
    # ---- WebFlux functional
    D + "GreetingHandler.java":
        "package web;\n\nimport org.springframework.web.reactive.function.server.ServerRequest;\n"
        "import org.springframework.web.reactive.function.server.ServerResponse;\n"
        "import reactor.core.publisher.Mono;\n\n"
        "public class GreetingHandler {\n"
        "    public Mono<ServerResponse> hello(ServerRequest request) {\n        return null;\n    }\n\n"
        "    public Mono<ServerResponse> save(ServerRequest request) {\n        return null;\n    }\n}\n",
    D + "FunctionalRoutes.java":
        "package web;\n\n"
        "import static org.springframework.web.reactive.function.server.RequestPredicates.GET;\n"
        "import static org.springframework.web.reactive.function.server.RequestPredicates.POST;\n"
        "import static org.springframework.web.reactive.function.server.RouterFunctions.route;\n\n"
        "import org.springframework.web.reactive.function.server.RouterFunction;\n"
        "import org.springframework.web.reactive.function.server.ServerResponse;\n\n"
        "public class FunctionalRoutes {\n"
        "    public RouterFunction<ServerResponse> routes(GreetingHandler handler) {\n"
        "        return route(GET(\"/fn/hello\"), handler::hello)\n"
        "                .andRoute(POST(\"/fn/hello\"), handler::save);\n"
        "    }\n}\n",
    # ---- Dropwizard
    D + "ShopApplication.java":
        "package web;\n\nimport io.dropwizard.core.setup.Environment;\n\n"
        "public class ShopApplication {\n"
        "    public void run(Environment environment) {\n"
        "        environment.jersey().register(new OrderResource());\n"
        "    }\n}\n",
    # ---- Kotlin: Ktor DSL and Spring
    K + "Module.kt":
        "package ktorapp\n\n"
        "import io.ktor.server.application.*\n"
        "import io.ktor.server.plugins.cors.routing.CORS\n"
        "import io.ktor.server.routing.*\n\n"
        "fun Application.module() {\n"
        "    install(CORS)\n"
        "    routing {\n"
        "        get(\"/kt/health\") {\n        }\n"
        "        route(\"/kt/api\") {\n"
        "            post(\"/items\") {\n            }\n"
        "        }\n"
        "    }\n"
        "}\n\n"
        "fun Route.extra() {\n"
        "    get(\"/extra\") {\n    }\n"
        "}\n",
    "src/main/kotlin/plain/Dsl.kt":
        "package plain\n\n"
        "fun routing(block: () -> Unit) {\n    block()\n}\n\n"
        "fun get(path: String, block: () -> Unit) {\n    block()\n}\n\n"
        "fun setup() {\n"
        "    routing {\n"
        "        get(\"/not-ktor\") {\n        }\n"
        "    }\n"
        "}\n",
    K + "KtController.kt":
        "package ktorapp\n\n"
        "import org.springframework.context.annotation.Bean\n"
        "import org.springframework.context.annotation.Configuration\n"
        "import org.springframework.web.bind.annotation.GetMapping\n"
        "import org.springframework.web.bind.annotation.RequestMapping\n"
        "import org.springframework.web.bind.annotation.RestController\n\n"
        "class Clock\n\n"
        "@RestController\n@RequestMapping(\"/kt/mvc\")\nclass KtController {\n"
        "    @GetMapping(\"/hello\")\n    fun hello(): String = \"hi\"\n"
        "}\n\n"
        "@Configuration\nclass KtConfig {\n"
        "    @Bean\n    fun clock(): Clock = Clock()\n"
        "}\n",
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
    tmp = tmp_path_factory.mktemp("fw33")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw33-jvm-declarative")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    section = bundle["framework"]
    assert section["population"]["embedded"] is True and section["population"]["complete"] is True
    return section


def _j(name, member=None):
    return f"{D}{name}.java#web.{name}" + (f".{member}" if member else "")


MODULE = K + "Module.kt#ktorapp.Application::module"
KT = K + "KtController.kt#ktorapp."


def _regs(fw, kind, **where):
    out = [r for r in fw["population"]["registrations"] if r["kind"] == kind]
    for k, v in where.items():
        out = [r for r in out if (r["provenance"]["rule"] if k == "rule" else r.get(k)) == v]
    return out


def _routes(fw, framework, language="java"):
    """{(method, path): target symbol} of one framework's routes."""
    out = {}
    for r in _regs(fw, "ROUTE_HANDLER", framework=framework, language=language):
        route = r["attributes"]["route"]
        key = (route["method"], route["path"])
        assert key not in out, key
        out[key] = r
    return out


def _decl(fw, symbol):
    hits = [d for d in fw["population"]["declarations"] if d["kind"] == "DI_INJECTION_POINT" and d["symbol"] == symbol]
    assert len(hits) == 1, (symbol, hits)
    return hits[0]


def test_detections_per_language(fw):
    by = {(d["framework"], d["language"]): d["status"] for d in fw["population"]["detections"]}
    for key in ("spring_core", "spring_web", "jax_rs", "servlet", "micronaut", "vertx", "dropwizard"):
        assert by.get((key, "java")) == "EXACT", (key, by)
    assert by.get(("ktor", "kotlin")) == "EXACT" and by.get(("spring_web", "kotlin")) == "EXACT", by
    # declared in the build file, never imported by a Kotlin source: not proven for Kotlin
    assert by.get(("vertx", "kotlin")) == "AMBIGUOUS", by
    assert ("ktor", "java") not in by, by


def test_jaxrs_routes_compose_class_and_method_paths(fw):
    routes = _routes(fw, "jax_rs")
    exact = {k: v["target"]["symbol"] for k, v in routes.items() if v["attributes"]["route"]["path_status"] == "EXACT"}
    assert exact == {("GET", "/orders"): _j("OrderResource", "list"),
                     ("GET", "/orders/{id}"): _j("OrderResource", "get"),
                     ("POST", "/orders"): _j("OrderResource", "create")}
    get = routes[("GET", "/orders/{id}")]
    assert (get["status"], get["mechanism"], get["provenance"]["rule"]) == ("EXACT", "annotation", "jaxrs.resource_method")
    assert get["attributes"]["route"]["join"] == "http:GET:/orders/:id"
    scope = _regs(fw, "ROUTE_SCOPE", framework="jax_rs")
    assert [(r["target"]["symbol"], r["attributes"]["scope"]) for r in scope] == \
        [(_j("OrderResource"), {"prefix": "/orders", "prefix_status": "EXACT"})]


def test_jaxrs_sub_resource_locator_and_unmounted_resource_class(fw):
    regs = _regs(fw, "ROUTE_HANDLER", framework="jax_rs")
    # a method @Path without a verb is a locator, not a route
    assert not [r for r in regs if r["target"]["symbol"] == _j("OrderResource", "items")]
    # a resource class without a class @Path is mounted by a locator: its prefix is not known
    sub = [r for r in regs if r["target"]["symbol"] == _j("ItemResource", "all")]
    assert len(sub) == 1
    route = sub[0]["attributes"]["route"]
    assert (route["method"], route["path_status"], route["scopes_exact"]) == ("GET", "PARTIAL", False)
    assert (route["mount_status"], route["mount_note"]) == ("UNRESOLVED", "jaxrs_sub_resource_class")
    assert route["path"].startswith("/{?}")


def test_spring_request_mapping_methods_and_path_arrays(fw):
    routes = _routes(fw, "spring_web")
    mvc = {k: v["target"]["symbol"] for k, v in routes.items() if k[1].startswith("/accounts")}
    assert mvc == {("POST", "/accounts/open"): _j("AccountController", "open"),
                   ("POST", "/accounts/create"): _j("AccountController", "open"),
                   ("DELETE", "/accounts/{id}"): _j("AccountController", "close")}
    # the annotations are known through `import org.springframework.web.bind.annotation.*`
    assert routes[("POST", "/accounts/open")]["site"]["registrar"] == \
        "org.springframework.web.bind.annotation.RequestMapping"
    assert routes[("DELETE", "/accounts/{id}")]["provenance"]["rule"] == "spring.DeleteMapping"
    targets = {r["target"].get("symbol") for r in fw["population"]["registrations"]}
    assert _j("AccountController", "helper") not in targets


def test_mapping_on_an_interface_is_not_a_server_route(fw):
    rows = [d for d in fw["population"]["diagnostics"] if d.get("raw") == "web.AccountClient"]
    assert len(rows) == 1
    assert (rows[0]["framework"], rows[0]["kind"], rows[0]["status"], rows[0]["reason"]) == \
        ("spring_web", "ROUTE_HANDLER", "UNRESOLVED", "unsupported_form")
    assert rows[0]["rule"].endswith("mapping_without_controller")
    assert not [r for r in _regs(fw, "ROUTE_HANDLER") if "AccountClient" in json.dumps(r)]


def test_servlet_annotation_url_patterns(fw):
    routes = _routes(fw, "servlet")
    assert set(routes) == {("*", "/export"), ("*", "/export/*")}
    for r in routes.values():
        assert r["target"] == {"status": "EXACT", "symbol": _j("ExportServlet"), "target_kind": "type",
                               "reason": "servlet_type"}
        assert r["provenance"]["rule"] == "servlet.WebServlet"
        assert r["site"]["registrar"] == "jakarta.servlet.annotation.WebServlet"


def test_micronaut_controller_routes(fw):
    routes = _routes(fw, "micronaut")
    assert {k: v["target"]["symbol"] for k, v in routes.items()} == {
        ("GET", "/mn/ping"): _j("PingController", "ping"), ("POST", "/mn"): _j("PingController", "save")}
    assert routes[("GET", "/mn/ping")]["provenance"]["rule"] == "micronaut.Get"
    bean = [r for r in _regs(fw, "DI_PROVIDER", framework="micronaut")]
    assert [(r["target"]["symbol"], r["provenance"]["rule"]) for r in bean] == \
        [(_j("PingController"), "micronaut.bean_class")]


def test_kotlin_spring_controller_and_bean_method(fw):
    routes = _routes(fw, "spring_web", "kotlin")
    assert {k: v["target"]["symbol"] for k, v in routes.items()} == {("GET", "/kt/mvc/hello"): KT + "KtController.hello"}
    provs = {r["target"]["symbol"]: r for r in _regs(fw, "DI_PROVIDER", language="kotlin")}
    assert set(provs) == {KT + "KtController", KT + "KtConfig", KT + "KtConfig.clock"}
    clock = provs[KT + "KtConfig.clock"]
    assert clock["provenance"]["rule"] == "spring_core.provider_method"
    # Kotlin: the produced type is the declared return type
    assert clock["attributes"]["di"] == {"names": ["clock"], "provided_type_status": "EXACT",
                                         "provided_types": [KT + "Clock"]}


def test_di_providers_names_and_provided_types(fw):
    provs = {r["target"]["symbol"]: r for r in _regs(fw, "DI_PROVIDER", framework="spring_core", language="java")}
    assert set(provs) == {_j("AccountController"), _j("AppConfig"), _j("AppConfig", "ledger"), _j("Billing"),
                          _j("EmailNotifier"), _j("SmsNotifier"), _j("Reports")}
    mail = provs[_j("EmailNotifier")]
    assert mail["target"]["target_kind"] == "type" and mail["provenance"]["rule"] == "spring_core.bean_class"
    assert mail["attributes"]["di"] == {"names": ["mail"], "provided_type_status": "EXACT",
                                        "provided_types": [_j("EmailNotifier"), _j("Notifier")]}
    assert provs[_j("SmsNotifier")]["attributes"]["di"]["names"] == ["smsNotifier"]
    bean = provs[_j("AppConfig", "ledger")]
    assert bean["provenance"]["rule"] == "spring_core.provider_method"
    assert bean["site"]["registrar"] == "org.springframework.context.annotation.Bean"
    assert bean["attributes"]["di"] == {"names": ["ledger"], "provided_type_status": "EXACT",
                                        "provided_types": [_j("Ledger")]}
    # plain classes are no beans
    assert _j("Ledger") not in provs and _j("Auditor") not in provs


def test_di_injection_points_and_their_resolution(fw):
    by_type = _decl(fw, _j("Billing", "ledger"))
    assert by_type["status"] == "EXACT" and by_type["attributes"]["site_kind"] == "field"
    assert by_type["attributes"]["resolution"] == {"status": "EXACT", "provider": _j("AppConfig", "ledger"),
                                                   "reason": "di_single_provider"}
    qualified = _decl(fw, _j("Billing", "mailer"))["attributes"]
    assert qualified["qualifier"] == "mail" and qualified["type"] == _j("Notifier")
    assert qualified["resolution"] == {"status": "EXACT", "provider": _j("EmailNotifier"),
                                       "reason": "di_qualified_provider"}
    ambiguous = _decl(fw, _j("Billing", "anyNotifier"))
    assert ambiguous["status"] == "AMBIGUOUS"
    assert ambiguous["attributes"]["resolution"] == {
        "status": "AMBIGUOUS", "candidates": [_j("EmailNotifier"), _j("SmsNotifier")], "reason": "di_multiple_providers"}
    missing = _decl(fw, _j("Billing", "auditor"))
    assert missing["status"] == "UNRESOLVED"
    assert missing["attributes"]["resolution"] == {"status": "UNRESOLVED", "reason": "no_provider"}
    # the single constructor of a Spring bean is an injection point without @Autowired
    ctor = _decl(fw, _j("Reports", "<init>"))
    assert ctor["attributes"]["site_kind"] == "constructor_param" and ctor["attributes"]["index"] == 0
    assert ctor["evidence"]["marker"] == "implicit_single_constructor"
    assert ctor["attributes"]["resolution"]["provider"] == _j("Billing")


def test_only_exact_injections_become_relations(fw):
    rels = {(r["src"], r["dst"]) for r in fw["population"]["relations"] if r["kind"] == "DI_INJECTS"}
    assert rels == {(_j("Billing", "ledger"), _j("AppConfig", "ledger")),
                    (_j("Billing", "mailer"), _j("EmailNotifier")),
                    (_j("Reports", "<init>"), _j("Billing"))}


def test_vertx_router_routes(fw):
    routes = _routes(fw, "vertx")
    assert set(routes) == {("GET", "/vx/users"), ("POST", "/vx/users")}
    get = routes[("GET", "/vx/users")]
    assert (get["status"], get["mechanism"], get["provenance"]["rule"]) == ("EXACT", "imperative_call", "vertx.handler")
    assert get["target"]["symbol"] == _j("VertxRoutes", "listUsers")
    assert get["site"]["caller_symbol"] == _j("VertxRoutes", "build")
    post = routes[("POST", "/vx/users")]
    assert post["target"]["symbol"] == _j("VertxRoutes", "build") + ".<lambda#1>"
    assert post["attributes"]["handler"] == {"anonymous": True}


def test_webflux_functional_routes(fw):
    routes = _routes(fw, "spring_web")
    hello, save = routes[("GET", "/fn/hello")], routes[("POST", "/fn/hello")]
    assert (hello["provenance"]["rule"], hello["target"]["symbol"]) == ("webflux.route", _j("GreetingHandler", "hello"))
    assert (save["provenance"]["rule"], save["target"]["symbol"]) == ("webflux.andRoute", _j("GreetingHandler", "save"))
    for r in (hello, save):
        assert r["status"] == "EXACT" and r["site"]["caller_symbol"] == _j("FunctionalRoutes", "routes")
        assert r["attributes"]["route"]["path_status"] == "EXACT"


def test_dropwizard_registers_the_jaxrs_resource_type(fw):
    regs = _regs(fw, "ROUTE_SCOPE", framework="dropwizard")
    assert len(regs) == 1
    r = regs[0]
    assert (r["status"], r["provenance"]["rule"]) == ("EXACT", "dropwizard.jersey.register")
    assert r["target"]["symbol"] == _j("OrderResource") and r["target"]["target_kind"] == "type"
    assert r["site"]["caller_symbol"] == _j("ShopApplication", "run")
    assert r["attributes"]["scope"] == {"registers": "jaxrs_resource"}


def test_ktor_routing_dsl(fw):
    routes = _routes(fw, "ktor", "kotlin")
    assert set(routes) == {("GET", "/kt/health"), ("POST", "/kt/api/items"), ("GET", "/{?}/extra")}
    health = routes[("GET", "/kt/health")]
    assert (health["status"], health["provenance"]["rule"], health["site"]["caller_symbol"]) == ("EXACT", "ktor.get", MODULE)
    assert health["target"]["symbol"].startswith(MODULE + ".<lambda#") and health["attributes"]["handler"] == {"anonymous": True}
    # nested `route("/kt/api") { post("/items") }`
    nested = routes[("POST", "/kt/api/items")]["attributes"]["route"]
    assert (nested["local_path"], nested["path_status"], nested["scopes_exact"]) == ("/items", "EXACT", True)
    scope = _regs(fw, "ROUTE_SCOPE", framework="ktor")
    assert len(scope) == 1 and scope[0]["attributes"]["scope"]["full_prefix"] == "/kt/api"
    # `fun Route.extra()`: mounted wherever it is called, the prefix is not known
    extra = routes[("GET", "/{?}/extra")]
    assert extra["site"]["caller_symbol"] == K + "Module.kt#ktorapp.Route::extra"
    assert (extra["attributes"]["route"]["path_status"], extra["attributes"]["route"]["scopes_exact"]) == ("PARTIAL", False)


def test_ktor_install_is_middleware_of_every_route_of_the_module(fw):
    mw = _regs(fw, "MIDDLEWARE", framework="ktor")
    assert len(mw) == 1
    assert (mw[0]["status"], mw[0]["provenance"]["rule"]) == ("EXTERNAL", "ktor.install")
    assert mw[0]["target"]["external_symbol"] == "io.ktor.server.plugins.cors.routing.CORS"
    assert mw[0]["attributes"]["middleware"]["relation"] == "MIDDLEWARE_WRAPS"
    routes = _routes(fw, "ktor", "kotlin")
    for key in (("GET", "/kt/health"), ("POST", "/kt/api/items")):
        chain = routes[key]["attributes"]["middleware_chain"]
        assert [(c["middleware"], c["external_symbol"]) for c in chain] == \
            [(mw[0]["id"], "io.ktor.server.plugins.cors.routing.CORS")], key
        assert routes[key]["attributes"]["middleware_chain_status"] == "EXACT"


def test_same_named_local_declarations_register_nothing(fw):
    text = json.dumps(fw["population"])
    for needle in ("web.fake", "web/fake/", "/fake", "/local", "/not-ktor", "plain/Dsl.kt"):
        assert needle not in text, needle


def test_the_summary_counts_every_declaration_kind(fw):
    """`summary.declarations_by_kind` listed only the kinds that have an inventory of their own: DI injection
    points (and components) were in the population and missing from the count."""
    from collections import Counter
    declared = Counter(d["kind"] for d in fw["population"]["declarations"])
    assert declared["DI_INJECTION_POINT"] > 0
    assert fw["summary"]["declarations_by_kind"] == dict(sorted(declared.items()))
