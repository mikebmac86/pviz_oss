# SPDX-License-Identifier: AGPL-3.0-only
"""Recorded gap: C# method groups.

A method used as a value (`Func<int,int> f = Util.Twice;`, `xs.Select(Local)`, `Changed += OnChanged;`,
`new Thread(Work)`) named no call site, so a method used only that way had no caller. Each is now a call
site: the target is the method the delegate conversion selects (an overload is chosen by the delegate's
type), an external method stays EXTERNAL, and `nameof(Method)` is still not a call site.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
APP = "src/App.cs"
UTIL = "src/Util.cs"

FILES = {
    "Demo.csproj":
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
        "</PropertyGroup></Project>\n",
    UTIL:
        "namespace Demo;\n\n"
        "public static class Util\n{\n"
        "    public static int Twice(int x) { return x * 2; }\n"
        "    public static int Over(int x) { return x; }\n"
        "    public static int Over(int x, int y) { return x + y; }\n"
        "    public static int OnlyNamed(int x) { return x; }\n"
        "}\n",
    APP:
        "using System;\n"
        "using System.Collections.Generic;\n"
        "using System.Linq;\n\n"
        "namespace Demo;\n\n"
        "public class App\n{\n"
        "    public event Action Changed;\n\n"
        "    int Local(int x) { return x; }\n"
        "    void OnChanged() { }\n"
        "    static void Work() { }\n\n"
        "    public List<int> Run(List<int> xs)\n    {\n"
        "        Func<int, int> f = Util.Twice; // MG-STATIC\n"
        "        Func<int, int> g = Local; // MG-BARE\n"
        "        Func<int, int> h = this.Local; // MG-THIS\n"
        "        Changed += OnChanged; // MG-EVENT\n"
        "        var t = new System.Threading.Thread(Work); // MG-ARG-NEW\n"
        "        Func<int, int> o = Util.Over; // MG-OVERLOADED\n"
        "        Func<string, int> ext = int.Parse; // MG-EXTERNAL\n"
        "        string n = nameof(Util.OnlyNamed); // NAMEOF\n"
        "        int direct = Util.Twice(2); // DIRECT-CALL\n"
        "        return xs.Select(Util.Twice).ToList(); // MG-IN-CALL\n"
        "    }\n"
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
    tmp = tmp_path_factory.mktemp("cs-method-groups")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg41-cs-method-groups")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    out = []
    for p in sorted(work.rglob("call_graph_*.json")):
        out.extend(r for r in (json.loads(p.read_text()).get("calls") or []) if r.get("language") == "csharp")

    def at(marker, name=None):
        line = next(i for i, ln in enumerate(FILES[APP].splitlines(), 1) if marker in ln)
        return [r for r in out if r.get("caller_file") == APP and r.get("line") == line
                and (name is None or r.get("callee_name") == name)]

    return at


def _one(hits):
    assert len(hits) == 1, hits
    return hits[0]


def _resolved(row, symbol):
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"] == symbol, row
    assert row["caller_symbol"] == f"{APP}#Demo.App.Run", row


def test_method_groups_are_call_sites(rows):
    _resolved(_one(rows("MG-STATIC", "Twice")), f"{UTIL}#Demo.Util.Twice")
    _resolved(_one(rows("MG-BARE", "Local")), f"{APP}#Demo.App.Local")
    _resolved(_one(rows("MG-THIS", "Local")), f"{APP}#Demo.App.Local")
    _resolved(_one(rows("MG-EVENT", "OnChanged")), f"{APP}#Demo.App.OnChanged")
    _resolved(_one(rows("MG-ARG-NEW", "Work")), f"{APP}#Demo.App.Work")
    _resolved(_one(rows("MG-IN-CALL", "Twice")), f"{UTIL}#Demo.Util.Twice")


def test_the_delegate_type_selects_the_overload(rows):
    _resolved(_one(rows("MG-OVERLOADED", "Over")), f"{UTIL}#Demo.Util.Over(System.Int32)")


def test_an_external_method_group_is_external(rows):
    row = _one(rows("MG-EXTERNAL", "Parse"))
    assert row["status"] == "EXTERNAL" and not row.get("callee_symbol"), row


def test_nameof_and_the_callee_of_a_call_are_not_method_groups(rows):
    assert rows("NAMEOF") == []
    _resolved(_one(rows("DIRECT-CALL")), f"{UTIL}#Demo.Util.Twice")          # one site, not two
