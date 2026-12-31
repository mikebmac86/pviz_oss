# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul: a C# `new T(..)` that the compiler binds to T's implicit default constructor is a call of the repository type's
own constructor (RESOLVED_INTERNAL, `csharp_implicit_constructor_call`), also when T has a base class outside the repository (C#
constructors are not inherited). A type with a declared constructor still resolves to that declaration.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

CS = (
    "using System;\n\n"
    "namespace App\n{\n"
    "    public class Plain { }\n\n"
    "    public class WithCtor { public WithCtor(int n) { } }\n\n"
    "    public class FromExternal : Exception { }\n\n"
    "    public class User\n    {\n"
    "        public void Run()\n        {\n"
    "            var a = new Plain(); // I-plain\n"
    "            var b = new WithCtor(1); // I-explicit\n"
    "            var c = new FromExternal(); // I-external-base\n"
    "            int Twice(int x) => x * 2;\n"
    "            var d = Twice(1); // I-local-function\n"
    "            Func<int, int> f = x => x;\n"
    "            var e = f(1); // I-delegate\n"
    "        }\n"
    "    }\n"
    "}\n"
)
CSPROJ = "<Project Sdk=\"Microsoft.NET.Sdk\"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>\n"


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "csapp"
    repo.mkdir()
    (repo / "App.csproj").write_text(CSPROJ, encoding="utf-8")
    (repo / "Program.cs").write_text(CS, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg100-cs")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _at(rows, marker):
    line = next(i for i, ln in enumerate(CS.splitlines(), 1) if marker in ln)
    return [r for r in rows if r.get("line") == line]


def test_a_type_with_only_the_implicit_constructor_resolves_to_its_own(rows):
    hits = _at(rows, "I-plain")
    assert hits and all(r["status"] == "RESOLVED_INTERNAL" for r in hits), hits
    assert any(r.get("reason") == "csharp_implicit_constructor_call" and str(r.get("callee_symbol", "")).endswith("Plain.<init>")
               for r in hits), hits


def test_an_implicit_constructor_of_a_type_with_an_external_base_resolves_too(rows):
    hits = _at(rows, "I-external-base")
    assert hits and all(r["status"] == "RESOLVED_INTERNAL" for r in hits), hits


def test_a_declared_constructor_is_still_the_target(rows):
    hits = _at(rows, "I-explicit")
    assert hits and all(r["status"] == "RESOLVED_INTERNAL" for r in hits), hits
    assert not any(r.get("reason") == "csharp_implicit_constructor_call" for r in hits), hits


def test_a_call_of_a_local_function_resolves_within_the_caller(rows):
    hits = _at(rows, "I-local-function")
    assert any(r["status"] == "RESOLVED_INTERNAL" and r.get("reason") == "csharp_local_function_call"
               and str(r.get("callee_symbol", "")).endswith("User.Run.Twice") for r in hits), hits


def test_a_delegate_call_stays_unresolved(rows):
    hits = _at(rows, "I-delegate")
    assert hits and not any(r["status"] == "RESOLVED_INTERNAL" for r in hits), hits
