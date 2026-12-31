# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Kotlin clients: a URL built from constants joins (REMEDIATION_PLAN Phase 7, step 6: "a base that is
a constant ... Open: the other languages").

    const val BASE = "http://localhost:8080"
    client.get("$BASE/api/orders")       client.get(Urls.ORDERS)       client.post(BASE + PATH)   // companion PATH

The Kotlin helper read a same-file top-level `const val` only as a whole argument: a template with `$BASE` or a
`+` was partial, and an object or companion constant was unknown. It now folds same-file constants into
templates and `+`, lists the pieces of a template or `+` (`parts`), marks a name a local or parameter shadows,
and lists every `const val` with its owner (`string_consts`). The adapter reads a constant of the caller's
class or companion, of an object (`Urls.ORDERS`), imported or of the same package. A `val` that is not const
and a shadowed name stay unknown.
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
    implementation("io.ktor:ktor-client-core:2.3.7")
}
"""
CONTROLLER = "src/main/kotlin/com/acme/api/OrderController.kt"
CLIENT = "src/main/kotlin/com/acme/client/OrderClient.kt"
FILES = {
    "build.gradle.kts": GRADLE,
    "settings.gradle.kts": 'rootProject.name = "shop"\n',
    CONTROLLER: """\
package com.acme.api

import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestMapping
import org.springframework.web.bind.annotation.RestController

@RestController
@RequestMapping("/api/orders")
class OrderController {
    @PostMapping
    fun create(): String = "ok"

    @GetMapping
    fun list(): String = "[]"
}
""",
    "src/main/kotlin/com/acme/client/Urls.kt": """\
package com.acme.client

const val HOST = "http://localhost:8080"

object Urls {
    const val ORDERS = "$HOST/api/orders"
    val notConst = "http://localhost:8080/api/orders"
}
""",
    "src/main/kotlin/com/acme/shared/Paths.kt": """\
package com.acme.shared

const val ORDERS_PATH = "/api/orders"
""",
    CLIENT: """\
package com.acme.client

import com.acme.shared.ORDERS_PATH
import io.ktor.client.HttpClient
import io.ktor.client.request.get
import io.ktor.client.request.post

const val BASE = "http://localhost:8080"

class OrderClient(private val client: HttpClient) {
    companion object {
        const val PATH = "/api/orders"
    }

    suspend fun template() = client.get("$BASE/api/orders") // TEMPLATE
    suspend fun braces() = client.get("${BASE}/api/orders") // TEMPLATE-BRACES
    suspend fun obj() = client.get(Urls.ORDERS) // OBJECT
    suspend fun companion() = client.post(BASE + PATH) // COMPANION-CONCAT
    suspend fun samePackage() = client.get("$HOST$PATH") // SAME-PACKAGE
    suspend fun imported() = client.post(HOST + ORDERS_PATH) // IMPORTED
    suspend fun qualifiedCompanion() = client.get("${OrderClient.PATH}".let { BASE + it }) // NOT-READ

    suspend fun notConst() = client.get(Urls.notConst) // NOT-CONST
    suspend fun shadowed(PATH: String) = client.get(BASE + PATH) // SHADOWED
    suspend fun unknown(id: Int) = client.get("$BASE/api/orders/$id") // UNKNOWN-PIECE
}
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr23")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr23-kotlin-constants")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _hits(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("// " + marker))
    return [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]


def _at(calls, marker):
    hits = _hits(calls, marker)
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker, handler", [
    ("TEMPLATE", "list"),
    ("TEMPLATE-BRACES", "list"),
    ("OBJECT", "list"),
    ("COMPANION-CONCAT", "create"),
    ("SAME-PACKAGE", "list"),
    ("IMPORTED", "create"),
])
def test_a_url_of_constants_joins(calls, marker, handler):
    row = _at(calls, marker)
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == CONTROLLER and row["server"]["handler"].rsplit(".", 1)[-1] == handler, row


@pytest.mark.parametrize("marker", ["NOT-CONST", "SHADOWED", "UNKNOWN-PIECE", "NOT-READ"])
def test_a_value_that_is_not_a_constant_never_joins(calls, marker):
    assert not [c for c in _hits(calls, marker) if c["status"] == "EXACT"], _hits(calls, marker)
