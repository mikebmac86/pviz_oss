# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M5 (measured by tests/accuracy, gson): engine patch 0129.

After patch 0124 the largest Java gap was overloads on a typed receiver: `gson.fromJson(json, Foo.class)` was
AMBIGUOUS `java_overload_ambiguous_typed_receiver_method` (1,600 call sites in google/gson; 25 of 25 sampled
are internal, and the argument types select one overload). The helper typed an argument only when it was a
literal, `new T(..)` or a cast. It now also types a class literal (java.lang.Class) and a plain name that is a
local variable, parameter or field with a written type, which is the type javac selects the overload by.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

JAVA = {
    "src/main/java/com/acme/Foo.java": "package com.acme;\npublic class Foo {}\n",
    "src/main/java/com/acme/Codec.java":
        "package com.acme;\n"
        "import java.io.Reader;\n"
        "import java.lang.reflect.Type;\n"
        "public class Codec {\n"
        "  public <T> T fromJson(String json, Class<T> c) { return null; }\n"
        "  public <T> T fromJson(String json, Type t) { return null; }\n"
        "  public <T> T fromJson(Reader r, Class<T> c) { return null; }\n"
        "  public <T> T fromJson(Reader r, Type t) { return null; }\n"
        "  public String toJson(Object o) { return null; }\n"
        "  public String toJson(Foo f) { return null; }\n"
        "}\n",
    "src/main/java/com/acme/Use.java":
        "package com.acme;\n"
        "import java.io.Reader;\n"
        "import java.lang.reflect.Type;\n"
        "public class Use {\n"
        "  private Reader field;\n"
        "  Foo a(Codec c, String json) { return c.fromJson(json, Foo.class); } // O-param-classlit\n"
        "  Foo b(Codec c) { Reader r = null; return c.fromJson(r, Foo.class); } // O-local\n"
        "  Foo d(Codec c, Type t) { return c.fromJson(\"{}\", t); } // O-literal-typevar\n"
        "  Foo e(Codec c) { return c.fromJson(this.field, Foo.class); } // O-unknown\n"
        "  String f(Codec c, Foo foo) { return c.toJson(foo); } // O-specific\n"
        "  <T> String g(Codec c, T any) { return c.toJson(any); } // O-typeparam\n"
        "  String h(Codec c) { var v = new Foo(); return c.toJson(v); } // O-var\n"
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
    tmp = tmp_path_factory.mktemp("java-overloads")
    root = tmp / "repo"
    for rel, text in JAVA.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg11-java-overloads")
    calls = json.loads(next(work.rglob("call_graph_java.json")).read_text())["calls"]
    f = "src/main/java/com/acme/Use.java"
    lines = JAVA[f].splitlines()

    def at(marker):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line
                and r.get("callee_name") in ("fromJson", "toJson")]
        assert hits, f"no call row at {marker}"
        return hits[0]
    return at


def _target(r):
    return (r.get("callee_symbol") or "").split("#", 1)[-1]


@pytest.mark.parametrize("marker,expected", [
    ("O-param-classlit", "com.acme.Codec.fromJson(String,Class)"),   # String parameter + class literal
    ("O-local", "com.acme.Codec.fromJson(Reader,Class)"),            # local with a written type
    ("O-literal-typevar", "com.acme.Codec.fromJson(String,Type)"),   # string literal + Type parameter
    ("O-specific", "com.acme.Codec.toJson(Foo)"),                    # Foo is more specific than Object
])
def test_declared_and_class_literal_arguments_select_the_overload(rows, marker, expected):
    r = rows(marker)
    assert r["status"] == "RESOLVED_INTERNAL" and _target(r) == expected, r


@pytest.mark.parametrize("marker", ["O-unknown", "O-typeparam", "O-var"])
def test_an_argument_without_a_written_type_selects_nothing(rows, marker):
    """`this.field` is not a plain name, `T any` is a type variable, `var v` has no written type: no guess."""
    r = rows(marker)
    assert r["status"] == "AMBIGUOUS", r
