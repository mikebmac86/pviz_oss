# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, JVM clients not covered before (REMEDIATION_PLAN Phase 7, step 5, "Not covered: Java / Kotlin: Apache
HttpClient, Spring `@HttpExchange` interfaces, a RestTemplate with a builder `rootUri`, a client reached through
`this.x` in Kotlin").

    new HttpGet("http://localhost:8080/api/orders")             // Apache HttpClient 4 / 5 (also Kotlin `HttpPost(..)`)
    @HttpExchange("/api") interface Orders { @GetExchange("/orders") .. }   // base: the proxy factory's, unknown
    new RestTemplateBuilder().rootUri("http://localhost:8080").build().getForObject("/api/orders", ..)
    this.client.get("http://localhost:8080/api/orders")         // Kotlin, a member reached through `this`
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

CONTROLLER = "api/src/main/java/com/acme/api/OrderController.java"
JAVA = "client/src/main/java/com/acme/client/Clients.java"
EXCHANGE = "client/src/main/java/com/acme/client/OrdersApi.java"
KOTLIN = "kt/src/main/kotlin/com/acme/kt/KtClient.kt"
FILES = {
    "api/pom.xml": """<project><modelVersion>4.0.0</modelVersion><groupId>a</groupId><artifactId>api</artifactId><version>1</version>
<dependencies><dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-web</artifactId><version>3.2.0</version></dependency></dependencies></project>
""",
    CONTROLLER: """\
package com.acme.api;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/orders")
public class OrderController {
    @GetMapping
    public String list() { return "[]"; }

    @PostMapping
    public String create() { return "ok"; }
}
""",
    "client/pom.xml": """<project><modelVersion>4.0.0</modelVersion><groupId>a</groupId><artifactId>client</artifactId><version>1</version>
<dependencies>
<dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-web</artifactId><version>3.2.0</version></dependency>
<dependency><groupId>org.apache.httpcomponents.client5</groupId><artifactId>httpclient5</artifactId><version>5.3</version></dependency>
</dependencies></project>
""",
    JAVA: """\
package com.acme.client;

import org.apache.hc.client5.http.classic.methods.HttpGet;
import org.apache.hc.client5.http.classic.methods.HttpPost;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.web.client.RestTemplate;

public class Clients {
    private final RestTemplate rooted = new RestTemplateBuilder().rootUri("http://localhost:8080").build();

    Object apacheGet() { return new HttpGet("http://localhost:8080/api/orders"); } // APACHE-GET
    Object apachePost() { return new HttpPost("http://localhost:8080/api/orders"); } // APACHE-POST
    String rootUri() { return rooted.getForObject("/api/orders", String.class); } // REST-TEMPLATE-ROOT-URI
}
""",
    EXCHANGE: """\
package com.acme.client;

import org.springframework.web.service.annotation.GetExchange;
import org.springframework.web.service.annotation.HttpExchange;
import org.springframework.web.service.annotation.PostExchange;

@HttpExchange("/api")
public interface OrdersApi {
    // the site is the annotation's line, as for Retrofit (test_xr01)
    @GetExchange("/orders") // EXCHANGE-GET
    String list();

    @PostExchange("http://localhost:8080/api/orders") // EXCHANGE-ABSOLUTE
    String create();
}
""",
    "kt/build.gradle.kts": 'dependencies { implementation("io.ktor:ktor-client-core:2.3.7")\n'
                           '  implementation("org.apache.httpcomponents:httpclient:4.5.14") }\n',
    KOTLIN: """\
package com.acme.kt

import io.ktor.client.HttpClient
import io.ktor.client.request.get
import org.apache.http.client.methods.HttpPost

class KtClient(private val client: HttpClient) {
    suspend fun viaThis() = this.client.get("http://localhost:8080/api/orders") // KOTLIN-THIS-MEMBER
    fun apache() = HttpPost("http://localhost:8080/api/orders") // KOTLIN-APACHE
}
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr28")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr28-jvm-more-clients")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _hits(calls, rel, marker):
    line = next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if ln.endswith("// " + marker))
    return [c for c in calls if c["client"]["file"] == rel and c["client"]["line"] == line]


@pytest.mark.parametrize("rel, marker, handler", [
    (JAVA, "APACHE-GET", "list"),
    (JAVA, "APACHE-POST", "create"),
    (JAVA, "REST-TEMPLATE-ROOT-URI", "list"),
    (EXCHANGE, "EXCHANGE-ABSOLUTE", "create"),
    (KOTLIN, "KOTLIN-THIS-MEMBER", "list"),
    (KOTLIN, "KOTLIN-APACHE", "create"),
])
def test_the_client_joins(calls, rel, marker, handler):
    hits = _hits(calls, rel, marker)
    assert len(hits) == 1, (marker, hits)
    row = hits[0]
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == CONTROLLER and row["server"]["handler"].rsplit(".", 1)[-1] == handler, row


def test_an_http_interface_path_has_an_unknown_base(calls):
    hits = _hits(calls, EXCHANGE, "EXCHANGE-GET")
    assert len(hits) == 1, hits
    assert (hits[0]["status"], hits[0]["reason"]) == ("UNRESOLVED", "partial_key"), hits[0]
    assert hits[0]["attributes"]["path"].endswith("/api/orders"), hits[0]
