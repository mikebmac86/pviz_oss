# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Java clients: a URL built from constants joins (REMEDIATION_PLAN Phase 7, step 6: "a base that is a
constant ... Open: the other languages").

    private static final String LIST = BASE + "/api/orders";     rest.getForObject(LIST, ..)
    rest.getForObject(Urls.ORDERS, ..)      import static com.acme.client.Urls.ORDERS;      String.format("%s/..", BASE)

The Java helper folded a constant of the caller's own type only when it was a string literal. It now also folds
a `+` of literals and constants, lists the operands of a `+` (`parts`) and each member type's `static final
String` fields with their initializer (`string_consts`). The adapter reads a constant of another type of the
repository (by its written type name or a static import), the operands of a `+` and `String.format` with %s /
%d. A local, a parameter and a field that is not final stay unknown.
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
  </dependencies>
</project>
"""
CONTROLLER = "src/main/java/com/acme/api/OrderController.java"
CLIENT = "src/main/java/com/acme/client/OrderClient.java"
FILES = {
    "pom.xml": POM,
    CONTROLLER: """\
package com.acme.api;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/orders")
public class OrderController {
    @PostMapping
    public String create() { return "ok"; }

    @GetMapping
    public String list() { return "[]"; }
}
""",
    "src/main/java/com/acme/client/Urls.java": """\
package com.acme.client;

public final class Urls {
    public static final String HOST = "http://localhost:8080";
    public static final String ORDERS = HOST + "/api/orders";
    public static String mutable = "http://localhost:8080";

    private Urls() { }
}
""",
    "src/main/java/com/acme/client/Paths.java": """\
package com.acme.client;

public interface Paths {
    String ORDERS = "/api/orders";
}
""",
    CLIENT: """\
package com.acme.client;

import static com.acme.client.Urls.ORDERS;

import org.springframework.web.client.RestTemplate;

public class OrderClient {
    private static final String BASE = "http://localhost:8080";
    private static final String LIST = BASE + "/api/orders";
    private final RestTemplate rest = new RestTemplate();
    private String host = "http://localhost:8080";

    String chained() { return rest.getForObject(LIST, String.class); } // CHAINED-CONSTANT
    String other() { return rest.getForObject(Urls.ORDERS, String.class); } // OTHER-CLASS
    String otherConcat() { return rest.postForObject(Urls.HOST + Paths.ORDERS, null, String.class); } // OTHER-CLASS-CONCAT
    String imported() { return rest.getForObject(ORDERS, String.class); } // STATIC-IMPORT
    String format() { return rest.getForObject(String.format("%s/api/orders", BASE), String.class); } // FORMAT
    String qualified() { return rest.getForObject(com.acme.client.Urls.ORDERS, String.class); } // QUALIFIED

    String field() { return rest.getForObject(host + "/api/orders", String.class); } // NOT-FINAL-FIELD
    String mutable() { return rest.getForObject(Urls.mutable + "/api/orders", String.class); } // NOT-FINAL-STATIC
    String param(String base) { return rest.getForObject(base + Paths.ORDERS, String.class); } // PARAMETER
    String unknown(int id) { return rest.getForObject(String.format("%s/api/orders/%d", BASE, id), String.class); } // FORMAT-UNKNOWN
}
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr22")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr22-java-constants")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("// " + marker))
    hits = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker, handler", [
    ("CHAINED-CONSTANT", "list"),
    ("OTHER-CLASS", "list"),
    ("OTHER-CLASS-CONCAT", "create"),
    ("STATIC-IMPORT", "list"),
    ("FORMAT", "list"),
    ("QUALIFIED", "list"),
])
def test_a_url_of_constants_joins(calls, marker, handler):
    row = _at(calls, marker)
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == CONTROLLER and row["server"]["handler"].rsplit(".", 1)[-1] == handler, row


@pytest.mark.parametrize("marker", ["NOT-FINAL-FIELD", "NOT-FINAL-STATIC", "PARAMETER", "FORMAT-UNKNOWN"])
def test_a_value_that_is_not_a_constant_never_joins(calls, marker):
    row = _at(calls, marker)
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
