# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M5 (measured by tests/accuracy, google/gson): engine patch 0146.

After patch 0129, 761 gson call sites were still AMBIGUOUS overloads, although every argument type was known for
417 of them. Three JDK facts were missing from the selection:

    gson.fromJson(json, type)          // Type vs (String, Class) / (String, Type) / (String, TypeToken)
    gson.toJson(date)                  // java.util.Date vs (Object) / (JsonElement)
    gson.toJson(src, Foo.class)        // (Object, Type) / (Object, Appendable) / (JsonElement, Appendable) / ..

1. a `java.*` / `javax.*` type is never a subtype of a type the repository declares (TypeToken, JsonElement);
2. `java.lang.reflect.Type`, `Reader`, `Writer`, .. have known, complete supertype sets although they are not final;
3. a parameter written `Appendable` is `java.lang.Appendable` (implicitly imported), not an unknown type.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

JAVA = {
    "src/main/java/com/acme/Element.java": "package com.acme;\npublic class Element {}\n",
    "src/main/java/com/acme/Token.java": "package com.acme;\npublic class Token<T> {}\n",
    "src/main/java/com/acme/Sink.java": "package com.acme;\npublic class Sink {}\n",
    "src/main/java/com/acme/Shape.java": "package com.acme;\npublic interface Shape {}\n",
    "src/main/java/com/acme/Codec.java":
        "package com.acme;\n"
        "import java.io.Reader;\n"
        "import java.lang.reflect.Type;\n"
        "public class Codec {\n"
        "  public <T> T fromJson(String json, Class<T> c) { return null; }\n"
        "  public <T> T fromJson(String json, Type t) { return null; }\n"
        "  public <T> T fromJson(String json, Token<T> t) { return null; }\n"
        "  public <T> T fromJson(Reader r, Type t) { return null; }\n"
        "  public String toJson(Object o) { return null; }\n"
        "  public String toJson(Element e) { return null; }\n"
        "  public String toJson(Object o, Type t) { return null; }\n"
        "  public void toJson(Object o, Appendable out) {}\n"
        "  public void toJson(Element e, Appendable out) {}\n"
        "  public void toJson(Element e, Sink out) {}\n"
        "  public void draw(Object o) {}\n"
        "  public void draw(Shape s) {}\n"
        "}\n",
    "src/main/java/com/acme/Use.java":
        "package com.acme;\n"
        "import java.io.Reader;\n"
        "import java.io.StringWriter;\n"
        "import java.lang.reflect.Type;\n"
        "import java.util.Date;\n"
        "import java.util.List;\n"
        "import org.other.Widget;\n"
        "public class Use {\n"
        "  Object a(Codec c, String json, Type t) { return c.fromJson(json, t); } // J-type-not-token\n"
        "  String b(Codec c, Date d) { return c.toJson(d); } // J-jdk-not-repo-class\n"
        "  String d(Codec c, List<String> l) { return c.toJson(l); } // J-jdk-interface\n"
        "  String e(Codec c, Object o) { return c.toJson(o, Use.class); } // J-appendable-known\n"
        "  String f(Codec c) { return c.toJson(1, Integer.class); } // J-boxed\n"
        "  void g(Codec c, Element el, StringWriter w) { c.toJson(el, w); } // J-writer-is-appendable\n"
        "  Object h(Codec c, Reader r, Type t) { return c.fromJson(r, t); } // J-reader\n"
        "  void i(Codec c, Widget w) { c.draw(w); } // N-third-party-may-implement\n"
        "  void j(Codec c, Runnable r) { c.draw(r); } // N-jdk-interface-vs-repo-interface\n"
        "}\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("java-overload-jdk")
    root = tmp / "repo"
    for rel, text in JAVA.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg27-java-overload-jdk")
    calls = json.loads(next(work.rglob("call_graph_java.json")).read_text())["calls"]
    f = "src/main/java/com/acme/Use.java"
    lines = JAVA[f].splitlines()

    def at(marker):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line
                and r.get("callee_name") in ("fromJson", "toJson", "draw")]
        assert hits, f"no call row at {marker}"
        return hits[0]
    return at


def _target(r):
    return (r.get("callee_symbol") or "").split("#", 1)[-1]


@pytest.mark.parametrize("marker,expected", [
    ("J-type-not-token", "com.acme.Codec.fromJson(String,Type)"),
    ("J-jdk-not-repo-class", "com.acme.Codec.toJson(Object)"),
    ("J-jdk-interface", "com.acme.Codec.toJson(Object)"),
    ("J-appendable-known", "com.acme.Codec.toJson(Object,Type)"),
    ("J-boxed", "com.acme.Codec.toJson(Object,Type)"),
    ("J-writer-is-appendable", "com.acme.Codec.toJson(Element,Appendable)"),
    ("J-reader", "com.acme.Codec.fromJson(Reader,Type)"),
])
def test_jdk_facts_select_the_overload(rows, marker, expected):
    r = rows(marker)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "java_overload_resolved_by_argument_types"), r
    assert _target(r) == expected, r


@pytest.mark.parametrize("marker", ["N-third-party-may-implement", "N-jdk-interface-vs-repo-interface"])
def test_no_selection_when_the_argument_type_may_still_be_a_repository_subtype(rows, marker):
    """`org.other.Widget` is not a JDK type: it may implement the repository interface, so nothing is proven.
    `Runnable` is a JDK type and cannot be a `Shape`; javac selects by the static type, so `draw(Shape)` is
    never the answer for it."""
    r = rows(marker)
    assert _target(r) != "com.acme.Codec.draw(Shape)", r
