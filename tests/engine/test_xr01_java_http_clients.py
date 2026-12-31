# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Java: HTTP client calls meet the routes that serve them (REMEDIATION_PLAN Phase 7, step 5).

Before this, the cross-runtime engine had client sites for TypeScript, Python, Go and Rust only: a Java service
calling another service of the same repository was no client at all. A client is proven by the TYPE of its
receiver (an import of the client library, never a same-named class of the repository) or by the full name of
an annotation, and joins by method and path like every other client.

Each case is one line of the client file, marked; the rules that must NOT join are in the same repository.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

POM = """\
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.acme</groupId><artifactId>shop</artifactId><version>1</version>
  <dependencies>
    <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-web</artifactId><version>3.2.0</version></dependency>
    <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-webflux</artifactId><version>3.2.0</version></dependency>
    <dependency><groupId>org.springframework.cloud</groupId><artifactId>spring-cloud-starter-openfeign</artifactId><version>4.1.0</version></dependency>
    <dependency><groupId>com.squareup.okhttp3</groupId><artifactId>okhttp</artifactId><version>4.12.0</version></dependency>
    <dependency><groupId>com.squareup.retrofit2</groupId><artifactId>retrofit</artifactId><version>2.9.0</version></dependency>
  </dependencies>
</project>
"""
CONTROLLER = "src/main/java/com/acme/api/OrderController.java"
CLIENT = "src/main/java/com/acme/client/OrderClient.java"
RETROFIT = "src/main/java/com/acme/client/OrderApi.java"
FEIGN = "src/main/java/com/acme/client/OrderFeign.java"
FEIGN_CONFIGURED = "src/main/java/com/acme/client/StockFeign.java"
LOOKALIKE = "src/main/java/com/acme/own/Lookalike.java"
FILES = {
    "pom.xml": POM,
    CONTROLLER: """\
package com.acme.api;

import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/orders")
public class OrderController {
    @GetMapping("/{id}")
    public String one(@PathVariable String id) { return id; }

    @PostMapping
    public String create() { return "ok"; }

    @GetMapping
    public String list() { return "[]"; }

    @DeleteMapping("/{id}")
    public void remove(@PathVariable String id) { }
}
""",
    CLIENT: """\
package com.acme.client;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import org.springframework.http.HttpMethod;
import org.springframework.web.client.RestTemplate;
import org.springframework.web.reactive.function.client.WebClient;

public class OrderClient {
    private static final String BASE = "http://localhost:8080";
    private final RestTemplate rest = new RestTemplate();
    private final WebClient web;
    private final WebClient local = WebClient.create("http://localhost:8080");
    private final WebClient built = WebClient.builder().baseUrl("http://localhost:8080/api").build();
    private final OkHttpClient ok = new OkHttpClient();
    private final String host;

    public OrderClient(WebClient web, String host) { this.web = web; this.host = host; }

    public String one(String id) {
        return rest.getForObject("http://localhost:8080/api/orders/{id}", String.class, id); // REST-GET-ONE
    }

    public String create(Object body) {
        return rest.postForObject(BASE + "/api/orders", body, String.class); // REST-POST-CONSTANT
    }

    public Object exchange() {
        return rest.exchange("http://localhost:8080/api/orders", HttpMethod.GET, null, String.class); // REST-EXCHANGE
    }

    public Object exchangeUnknown(HttpMethod m) {
        return rest.exchange("http://localhost:8080/api/orders", m, null, String.class); // REST-EXCHANGE-METHOD-UNKNOWN
    }

    public String dynamic(String id) {
        return rest.getForObject(host + "/api/orders/" + id, String.class); // REST-HOST-UNKNOWN
    }

    public String elsewhere() {
        return rest.getForObject("https://api.github.com/orgs/acme", String.class); // REST-EXTERNAL
    }

    public Object injected() {
        return web.get().uri("/api/orders").retrieve().bodyToMono(String.class); // WEB-BASE-UNKNOWN
    }

    public Object created(Object b) {
        return this.local.post().uri("/api/orders").bodyValue(b).retrieve(); // WEB-BASE-CREATE
    }

    public Object builder(String id) {
        return built.method(HttpMethod.DELETE).uri("/orders/{id}", id).retrieve(); // WEB-BASE-BUILDER
    }

    public Object okGet() throws Exception {
        Request r = new Request.Builder().url("http://localhost:8080/api/orders").build(); // OK-GET
        return ok.newCall(r).execute();
    }

    public Object okPost(RequestBody body) throws Exception {
        Request r = new Request.Builder().url("http://localhost:8080/api/orders").post(body).build(); // OK-POST
        return ok.newCall(r).execute();
    }

    public Request.Builder okOpen() {
        return new Request.Builder().url("http://localhost:8080/api/orders"); // OK-CHAIN-OPEN
    }

    public Object jdk() throws Exception {
        HttpRequest req = HttpRequest.newBuilder().uri(URI.create("http://localhost:8080/api/orders")).GET().build(); // JDK-GET
        return HttpClient.newHttpClient().send(req, HttpResponse.BodyHandlers.ofString());
    }

    public Object jdkPost() throws Exception {
        HttpRequest req = HttpRequest.newBuilder(URI.create("http://localhost:8080/api/orders")) // JDK-POST
            .POST(HttpRequest.BodyPublishers.noBody()).build();
        return HttpClient.newHttpClient().send(req, HttpResponse.BodyHandlers.ofString());
    }
}
""",
    RETROFIT: """\
package com.acme.client;

import retrofit2.Call;
import retrofit2.http.*;

public interface OrderApi {
    @GET("api/orders/{id}")
    Call<String> one(@Path("id") String id);

    @HTTP(method = "DELETE", path = "/api/orders/{id}", hasBody = true)
    Call<Void> remove(@Path("id") String id);

    @GET
    Call<String> anywhere(@Url String url);
}
""",
    FEIGN: """\
package com.acme.client;

import org.springframework.cloud.openfeign.FeignClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;

@FeignClient(name = "orders", url = "http://localhost:8080", path = "/api/orders")
public interface OrderFeign {
    @GetMapping("/{id}")
    String one(@PathVariable("id") String id);

    @PostMapping
    String create(Object body);
}
""",
    FEIGN_CONFIGURED: """\
package com.acme.client;

import org.springframework.cloud.openfeign.FeignClient;
import org.springframework.web.bind.annotation.GetMapping;

@FeignClient(name = "stock", url = "${stock.url}")
public interface StockFeign {
    @GetMapping("/api/orders")
    String list();
}
""",
    # a class of the repository with a client's name and methods is not a client
    "src/main/java/com/acme/own/RestTemplate.java": """\
package com.acme.own;

public class RestTemplate {
    public String getForObject(String url, Class<?> type) { return url; }
}
""",
    LOOKALIKE: """\
package com.acme.own;

public class Lookalike {
    private final RestTemplate rest = new RestTemplate();

    public String own() {
        return rest.getForObject("http://localhost:8080/api/orders", String.class); // OWN-CLASS
    }
}
""",
}


def _line(rel, marker):
    return next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if ln.rstrip().endswith("// " + marker))


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr01")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr01-java-clients")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker, rel=CLIENT):
    hits = [c for c in calls if c["client"]["file"] == rel and c["client"]["line"] == _line(rel, marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


def _by_caller(calls, rel, member):
    hits = [c for c in calls if c["client"]["file"] == rel and c["client"]["caller_symbol"].endswith("." + member)]
    assert len(hits) == 1, (member, hits)
    return hits[0]


def _handler(row):
    assert row["status"] == "EXACT", row
    return row["server"]["handler"].rsplit(".", 1)[-1]


@pytest.mark.parametrize("marker,handler", [
    ("REST-GET-ONE", "one"),            # a `{id}` template variable is a path parameter
    ("REST-POST-CONSTANT", "create"),   # a constant folded into the URL
    ("REST-EXCHANGE", "list"),          # the method is the HttpMethod argument
    ("WEB-BASE-CREATE", "create"),      # base from WebClient.create("..") of the final field
    ("WEB-BASE-BUILDER", "remove"),     # base from builder().baseUrl(".."), method from method(HttpMethod.X)
    ("OK-GET", "list"),                 # a closed builder chain without a verb is a GET
    ("OK-POST", "create"),
    ("JDK-GET", "list"),
    ("JDK-POST", "create"),
])
def test_a_client_call_joins_the_route_that_serves_it(calls, marker, handler):
    row = _at(calls, marker)
    assert _handler(row) == handler, row
    assert row["server"]["file"] == CONTROLLER and row["client"]["language"] == "java"


def test_the_caller_is_the_method_that_makes_the_call(calls):
    assert _at(calls, "REST-GET-ONE")["client"]["caller_symbol"] == f"{CLIENT}#com.acme.client.OrderClient.one"


def test_an_unknown_method_is_not_a_get(calls):
    """`exchange(url, m, ..)` with a method parameter, and a builder chain that is returned open: the URL is
    known, the method is not. Neither may join the GET route as if it were proven."""
    for marker in ("REST-EXCHANGE-METHOD-UNKNOWN", "OK-CHAIN-OPEN"):
        row = _at(calls, marker)
        assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
        assert row["attributes"]["method"] == "*" and row["attributes"]["method_status"] == "UNRESOLVED", row


def test_an_unknown_host_never_joins_as_exact(calls):
    row = _at(calls, "REST-HOST-UNKNOWN")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key") and row["attributes"]["base"] == "dynamic", row
    # a client instance that was injected has a base nobody wrote here
    row = _at(calls, "WEB-BASE-UNKNOWN")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key") and row["attributes"]["base"] == "dynamic", row
    assert row["attributes"]["path"].endswith("/api/orders")


def test_a_url_of_another_host_is_external(calls):
    row = _at(calls, "REST-EXTERNAL")
    assert (row["status"], row["reason"]) == ("EXTERNAL", "external_url"), row


def test_retrofit_interface_methods_are_client_sites_with_an_unknown_base(calls):
    one = _by_caller(calls, RETROFIT, "one")
    assert one["client"]["client"] == "retrofit2.http.GET" and one["attributes"]["method"] == "GET"
    assert (one["status"], one["reason"]) == ("UNRESOLVED", "partial_key") and one["attributes"]["base"] == "dynamic"
    remove = _by_caller(calls, RETROFIT, "remove")
    assert remove["attributes"]["method"] == "DELETE" and remove["attributes"]["path"].endswith("/api/orders/{id}")
    # `@GET` with a `@Url` parameter: the whole URL is a runtime value
    anywhere = _by_caller(calls, RETROFIT, "anywhere")
    assert (anywhere["status"], anywhere["reason"]) == ("UNRESOLVED", "dynamic_expression"), anywhere


def test_a_feign_client_with_a_literal_url_joins(calls):
    assert _handler(_by_caller(calls, FEIGN, "one")) == "one"
    assert _handler(_by_caller(calls, FEIGN, "create")) == "create"


def test_a_feign_client_with_a_configured_url_does_not(calls):
    row = _by_caller(calls, FEIGN_CONFIGURED, "list")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key") and row["attributes"]["base"] == "dynamic", row


def test_a_feign_interface_is_not_a_server_route(calls):
    servers = {c["server"]["file"] for c in calls if c["status"] == "EXACT"}
    assert servers == {CONTROLLER}


def test_a_repository_class_named_like_a_client_is_not_a_client(calls):
    assert not [c for c in calls if c["client"]["file"] == LOOKALIKE]
