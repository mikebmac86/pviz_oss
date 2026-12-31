# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Kotlin: HTTP client calls meet the routes that serve them (REMEDIATION_PLAN Phase 7, step 5).

The Kotlin call graph has no receiver types, and the Kotlin helper recorded only calls with arguments, so a
client could not be told from `map.get("a")` and a chain (`web.get().uri("/x")`) was cut in half. The helper
now records, for a call on a simple name, the declared or constructor-initialized type of the name's nearest
visible binding and the call that initialized a `val`; a qualified call is recorded without arguments too.

A client is proven by that type naming an imported client library. Rules that must NOT join are in the same
repository.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

GRADLE = """\
plugins { kotlin("jvm") version "1.9.22" }
dependencies {
    implementation("org.springframework.boot:spring-boot-starter-web:3.2.0")
    implementation("org.springframework.boot:spring-boot-starter-webflux:3.2.0")
    implementation("io.ktor:ktor-client-core:2.3.7")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.squareup.retrofit2:retrofit:2.9.0")
}
"""
CONTROLLER = "src/main/kotlin/com/acme/api/OrderController.kt"
CLIENT = "src/main/kotlin/com/acme/client/OrderClient.kt"
RETROFIT = "src/main/kotlin/com/acme/client/OrderApi.kt"
LOOKALIKE = "src/main/kotlin/com/acme/own/Lookalike.kt"
FILES = {
    "build.gradle.kts": GRADLE,
    "settings.gradle.kts": 'rootProject.name = "shop"\n',
    CONTROLLER: """\
package com.acme.api

import org.springframework.web.bind.annotation.DeleteMapping
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestMapping
import org.springframework.web.bind.annotation.RestController

@RestController
@RequestMapping("/api/orders")
class OrderController {
    @GetMapping("/{id}")
    fun one(@PathVariable id: String): String = id

    @PostMapping
    fun create(): String = "ok"

    @GetMapping
    fun list(): String = "[]"

    @DeleteMapping("/{id}")
    fun remove(@PathVariable id: String) { }
}
""",
    CLIENT: """\
package com.acme.client

import io.ktor.client.HttpClient
import io.ktor.client.request.delete
import io.ktor.client.request.get
import io.ktor.client.request.post
import io.ktor.client.request.request
import okhttp3.Request
import okhttp3.RequestBody
import org.springframework.http.HttpMethod
import org.springframework.web.client.RestTemplate
import org.springframework.web.reactive.function.client.WebClient

const val ORDERS = "http://localhost:8080/api/orders"

class OrderClient(private val client: HttpClient, private val rest: RestTemplate, private val web: WebClient) {
    private val local = WebClient.create("http://localhost:8080")
    private val base = System.getenv("ORDERS_URL")

    suspend fun list() = client.get("http://localhost:8080/api/orders") // KTOR-GET

    suspend fun create() = client.post(ORDERS) { } // KTOR-POST-CONSTANT

    suspend fun one(id: String) = client.get("http://localhost:8080/api/orders/$id") // KTOR-TEMPLATE-SEGMENT

    suspend fun viaBase() = client.get("$base/api/orders") // KTOR-BASE-UNKNOWN

    suspend fun any() = client.request("http://localhost:8080/api/orders") { } // KTOR-REQUEST-METHOD-UNKNOWN

    suspend fun block() = client.get { } // KTOR-BUILDER-BLOCK

    suspend fun elsewhere() = client.get("https://api.github.com/orgs/acme") // KTOR-EXTERNAL

    suspend fun param(other: HttpClient) = other.delete("http://localhost:8080/api/orders/7") // KTOR-PARAMETER

    suspend fun localClient() {
        val c = HttpClient()
        c.get("http://localhost:8080/api/orders") // KTOR-LOCAL-VAL
    }

    fun viaRest(): String? = rest.getForObject("http://localhost:8080/api/orders", String::class.java) // REST-GET

    fun exchange() = rest.exchange("http://localhost:8080/api/orders", HttpMethod.POST, null, String::class.java) // REST-EXCHANGE

    fun injected() = web.get().uri("/api/orders").retrieve() // WEB-BASE-UNKNOWN

    fun created() = local.post().uri("/api/orders").retrieve() // WEB-BASE-CREATE

    fun okGet() = Request.Builder().url("http://localhost:8080/api/orders").build() // OK-GET

    fun okPost(body: RequestBody) = Request.Builder().url("http://localhost:8080/api/orders").post(body).build() // OK-POST

    fun notAClient() {
        val m = mapOf("http://localhost:8080/api/orders" to 1)
        m.get("http://localhost:8080/api/orders") // MAP-GET
    }
}
""",
    RETROFIT: """\
package com.acme.client

import retrofit2.http.*

interface OrderApi {
    @GET("api/orders/{id}")
    suspend fun one(@Path("id") id: String): String

    @POST("/api/orders")
    suspend fun create(@Body body: Any): String
}
""",
    # a class of the repository with a client's name is not a client
    "src/main/kotlin/com/acme/own/HttpClient.kt": """\
package com.acme.own

class HttpClient {
    fun get(url: String): String = url
}
""",
    LOOKALIKE: """\
package com.acme.own

class Lookalike(private val client: HttpClient) {
    fun own() = client.get("http://localhost:8080/api/orders") // OWN-CLASS
}
""",
}


def _line(rel, marker):
    return next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if ln.rstrip().endswith("// " + marker))


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr02")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr02-kotlin-clients")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker, rel=CLIENT):
    hits = [c for c in calls if c["client"]["file"] == rel and c["client"]["line"] == _line(rel, marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


def _handler(row):
    assert row["status"] == "EXACT", row
    return row["server"]["handler"].rsplit(".", 1)[-1]


@pytest.mark.parametrize("marker,handler", [
    ("KTOR-GET", "list"),
    ("KTOR-POST-CONSTANT", "create"),   # a top-level `const val` as the URL
    ("KTOR-PARAMETER", "remove"),       # the client is a parameter of the function
    ("KTOR-LOCAL-VAL", "list"),         # the client is a local `val c = HttpClient()`
    ("REST-GET", "list"),
    ("REST-EXCHANGE", "create"),        # the method is the HttpMethod argument
    ("WEB-BASE-CREATE", "create"),      # base from the `val`'s initializer WebClient.create("..")
    ("OK-GET", "list"),
    ("OK-POST", "create"),
])
def test_a_client_call_joins_the_route_that_serves_it(calls, marker, handler):
    row = _at(calls, marker)
    assert _handler(row) == handler, row
    assert row["server"]["file"] == CONTROLLER and row["client"]["language"] == "kotlin"


def test_the_caller_is_the_function_that_makes_the_call(calls):
    assert _at(calls, "KTOR-GET")["client"]["caller_symbol"] == f"{CLIENT}#com.acme.client.OrderClient.list"


def test_a_template_segment_lists_the_route_and_does_not_join(calls):
    row = _at(calls, "KTOR-TEMPLATE-SEGMENT")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
    assert len(row["pattern_candidates"]) == 1 and "OrderController.one" in row["pattern_candidates"][0]


def test_an_unknown_base_never_joins_as_exact(calls):
    for marker in ("KTOR-BASE-UNKNOWN", "WEB-BASE-UNKNOWN"):
        row = _at(calls, marker)
        assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
        assert row["attributes"]["base"] == "dynamic"


def test_an_unknown_method_is_not_a_get(calls):
    row = _at(calls, "KTOR-REQUEST-METHOD-UNKNOWN")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
    assert row["attributes"]["method"] == "*" and row["attributes"]["method_status"] == "UNRESOLVED"


def test_a_request_built_in_a_block_is_a_client_site_with_an_unknown_url(calls):
    row = _at(calls, "KTOR-BUILDER-BLOCK")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "dynamic_expression"), row


def test_a_url_of_another_host_is_external(calls):
    row = _at(calls, "KTOR-EXTERNAL")
    assert (row["status"], row["reason"]) == ("EXTERNAL", "external_url"), row


def test_retrofit_interface_functions_are_client_sites_through_a_star_import(calls):
    rows = {c["client"]["caller_symbol"].rsplit(".", 1)[-1]: c for c in calls if c["client"]["file"] == RETROFIT}
    assert set(rows) == {"one", "create"}
    assert rows["one"]["client"]["client"] == "retrofit2.http.GET" and rows["create"]["attributes"]["method"] == "POST"
    for row in rows.values():
        assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key") and row["attributes"]["base"] == "dynamic"


def test_a_call_on_a_value_that_is_not_a_client_is_no_client_site(calls):
    line = _line(CLIENT, "MAP-GET")
    assert not [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]
    # a class of the repository named HttpClient is not Ktor's
    assert not [c for c in calls if c["client"]["file"] == LOOKALIKE]
