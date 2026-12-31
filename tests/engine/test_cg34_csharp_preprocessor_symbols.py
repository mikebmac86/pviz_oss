# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, audit gap G4 (measured on serilog/serilog): C# conditional compilation.

    #if FEATURE_X
          Util.OnlyFeature();      // the code every project builds: was dropped
    #else
          Util.Compute();          // the branch nobody builds: was analysed
    #endif

The project files say which symbols are defined (`<DefineConstants>`). The helper now reads them, so the
branch that is built is the branch that is analysed. serilog: 190 `#if` in 43 files, all on symbols its project
files define.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

PROGRAM = (
    "using System;\nnamespace Demo {\n"
    "  public static class Util {\n"
    "    public static int Compute() { return 1; }\n"
    "    public static int OnlyFeature() { return 3; }\n"
    "    public static int OnlyOther() { return 4; }\n"
    "    public static int OnlyDebug() { return 5; }\n"
    "  }\n"
    "  public class Program {\n"
    "    public static void Main() {\n"
    "#if FEATURE_X\n"
    "      Util.OnlyFeature();  // IN-defined-branch\n"
    "#else\n"
    "      Util.Compute();  // OUT-else-of-defined\n"
    "#endif\n"
    "#if FEATURE_Y && !MISSING\n"
    "      Util.OnlyOther();  // IN-second-symbol\n"
    "#endif\n"
    "#if DEBUG\n"
    "      Util.OnlyDebug();  // OUT-configuration-symbol\n"
    "#endif\n"
    "#if UNDEFINED_ANYWHERE\n"
    "      Util.Compute();  // OUT-undefined\n"
    "#endif\n"
    "    }\n  }\n}\n"
)
WITH = {
    "Demo.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                   "<DefineConstants>$(DefineConstants);FEATURE_X</DefineConstants></PropertyGroup></Project>\n",
    "Directory.Build.props": "<Project><PropertyGroup><DefineConstants>$(DefineConstants);FEATURE_Y;not-an-identifier!"
                             "</DefineConstants></PropertyGroup></Project>\n",
    "Program.cs": PROGRAM,
}
WITHOUT = {
    "Demo.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                   "</PropertyGroup></Project>\n",
    "Program.cs": PROGRAM,
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


def _analyze(tmp, name, tree):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    root = tmp / name / "repo"
    for rel, text in tree.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / name / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id=f"cg34-{name}")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    calls = []
    for p in sorted(work.rglob("call_graph_*.json")):
        calls.extend(json.loads(p.read_text()).get("calls") or [])

    def at(marker):
        line = next(i for i, ln in enumerate(tree["Program.cs"].splitlines(), 1) if marker in ln)
        return [r for r in calls if r.get("caller_file") == "Program.cs" and r.get("line") == line]
    return bundle, at


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("csharp-symbols")
    return _analyze(tmp, "with", WITH), _analyze(tmp, "without", WITHOUT)


def test_the_branch_the_project_builds_is_the_branch_analysed(runs):
    (bundle, at), _ = runs
    r = at("IN-defined-branch")
    assert len(r) == 1 and r[0]["status"] == "RESOLVED_INTERNAL", r
    assert r[0]["callee_symbol"] == "Program.cs#Demo.Util.OnlyFeature", r
    assert at("OUT-else-of-defined") == []
    r = at("IN-second-symbol")                      # FEATURE_Y from Directory.Build.props, MISSING undefined
    assert len(r) == 1 and r[0]["callee_symbol"] == "Program.cs#Demo.Util.OnlyOther", r
    assert at("OUT-configuration-symbol") == [] and at("OUT-undefined") == []


def test_without_a_definition_nothing_changes(runs):
    _, (bundle, at) = runs
    assert at("IN-defined-branch") == [] and at("IN-second-symbol") == []
    r = at("OUT-else-of-defined")
    assert len(r) == 1 and r[0]["callee_symbol"] == "Program.cs#Demo.Util.Compute", r
