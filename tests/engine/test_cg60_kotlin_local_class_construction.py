# SPDX-License-Identifier: AGPL-3.0-only
"""Kotlin: constructing a local class that has the name of a package class.

    class Meter                      // package class
    fun measure(): Int {
        class Meter { fun read() = 5 }
        val meter = Meter()          // the LOCAL class
        return meter.read()
    }

`Meter()` was an edge to the package class's constructor (`kotlin_constructor_call`), on the syntactic path and
with the compiler-assisted path on: the capitalised name was resolved in the file's scope without looking at the
local classes in scope. A local class declared earlier in the caller's function, or in one enclosing it, now takes
the name; its constructor has no symbol of its own, so the call names no callee. The package class is still
constructed where no local class of that name is in scope, and by a local class declared only AFTER the call.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SRC = "src/main/kotlin/com/acme/Workshop.kt"
FILES = {
    "build.gradle.kts": 'plugins { kotlin("jvm") version "2.0.0" }\n',
    "src/main/kotlin/com/acme/Meter.kt": "package com.acme\n\nclass Meter {\n    fun read(): Int = 1\n}\n",
    SRC: """\
package com.acme

class Workshop {
    fun measure(): Int {
        class Meter {
            fun read(): Int = 5
        }
        val meter = Meter() // LOCAL
        return meter.read()
    }

    fun nested(): Int {
        class Meter {
            fun read(): Int = 7
        }
        val make = { Meter() } // LOCAL-IN-LAMBDA
        return make().read()
    }

    fun plain(): Int {
        val meter = Meter() // PACKAGE
        return meter.read()
    }

    fun early(): Int {
        val meter = Meter() // PACKAGE-BEFORE-LOCAL
        class Meter
        return meter.read()
    }
}
""",
}
PACKAGE_INIT = "src/main/kotlin/com/acme/Meter.kt#com.acme.Meter.<init>"


def _line(marker):
    return next(i for i, ln in enumerate(FILES[SRC].splitlines(), 1) if ln.rstrip().endswith("// " + marker))


@pytest.fixture(scope="module", params=["off", "on"])
def calls(request, tmp_path_factory):
    """{line: (status, callee symbol, reason)} of the `Meter(..)` calls, with the semantic path off and on."""
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("cg60-" + request.param)
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    old = os.environ.get("PVIZ_KOTLIN_SEMANTIC")
    if request.param == "off":
        os.environ["PVIZ_KOTLIN_SEMANTIC"] = "off"
    else:
        os.environ.pop("PVIZ_KOTLIN_SEMANTIC", None)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    try:
        result = run_pviz_analyzer(repo_path=str(root), job_id="cg60-" + request.param)
    finally:
        if old is None:
            os.environ.pop("PVIZ_KOTLIN_SEMANTIC", None)
        else:
            os.environ["PVIZ_KOTLIN_SEMANTIC"] = old
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = {}
    for e in cg["edges"]:
        if e["caller_file"] == SRC and e["callee_symbol"].endswith(".<init>"):
            for ln in e["lines"]:
                out[ln] = ("RESOLVED_INTERNAL", e["callee_symbol"], e["reason"])
    for status in ("unresolved", "ambiguous", "external"):
        for r in cg["diagnostics"][status]:
            if r["caller_file"] == SRC and r.get("callee_name") == "Meter":
                out[r["line"]] = (status.upper(), None, r["reason"])
    return out


@pytest.mark.parametrize("marker", ["LOCAL", "LOCAL-IN-LAMBDA"])
def test_a_local_class_in_scope_is_what_its_name_constructs(calls, marker):
    status, callee, _reason = calls[_line(marker)]
    assert callee != PACKAGE_INIT and status != "RESOLVED_INTERNAL", calls[_line(marker)]


@pytest.mark.parametrize("marker", ["PACKAGE", "PACKAGE-BEFORE-LOCAL"])
def test_the_package_class_is_constructed_where_no_local_class_is_in_scope(calls, marker):
    assert calls[_line(marker)][:2] == ("RESOLVED_INTERNAL", PACKAGE_INIT), calls[_line(marker)]
