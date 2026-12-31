# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, C# clients: a URL from a `static readonly string` field joins (REMEDIATION_PLAN Phase 7, step 6: "a
base that is a constant ... Open: the other languages").

    private static readonly string Orders = "http://localhost:5000/api/orders";
    _http.GetStringAsync(Orders)        _http.GetStringAsync($"{Endpoints.Base}/api/orders")

C# `const` strings already joined (Roslyn folds them, also across files and in interpolations). A
`static readonly string` is the other common way to write a service URL and was unknown. It is now read as
its initializer's text, in any file of the compilation, unless a static constructor of its type assigns it.
An instance field and a `static` field that is not readonly stay unknown.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

API = "src/Api/OrdersController.cs"
CLIENT = "src/Client/OrderClient.cs"
FILES = {
    "src/Api/Api.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                          "</PropertyGroup></Project>\n",
    API: """\
using Microsoft.AspNetCore.Mvc;

namespace Shop.Api;

[ApiController]
[Route("api/orders")]
public class OrdersController : ControllerBase
{
    [HttpGet]
    public string List() => "[]";

    [HttpPost]
    public string Create() => "ok";
}
""",
    "src/Client/Client.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                                "</PropertyGroup></Project>\n",
    "src/Client/Endpoints.cs": """\
namespace Shop.Client;

public static class Endpoints
{
    public static readonly string Base = "http://localhost:5000";
    public static readonly string Orders = Base + "/api/orders";
    public static string Mutable = "http://localhost:5000";
    public static readonly string Late;

    static Endpoints() { Late = "http://localhost:5000"; }
}
""",
    CLIENT: """\
using System.Net.Http;
using System.Threading.Tasks;

namespace Shop.Client;

public class OrderClient
{
    private static readonly string Orders = "http://localhost:5000/api/orders";
    private readonly string _instance = "http://localhost:5000";
    private readonly HttpClient _http;

    public OrderClient(HttpClient http) { _http = http; }

    public Task<string> Same() => _http.GetStringAsync(Orders); // SAME-CLASS
    public Task<string> Other() => _http.GetStringAsync(Endpoints.Orders); // OTHER-CLASS-CHAINED
    public Task<HttpResponseMessage> Interp(HttpContent b) => _http.PostAsync($"{Endpoints.Base}/api/orders", b); // INTERPOLATED
    public Task<string> Concat() => _http.GetStringAsync(Endpoints.Base + "/api/orders"); // CONCAT

    public Task<string> Instance() => _http.GetStringAsync(_instance + "/api/orders"); // INSTANCE-FIELD
    public Task<string> Mutable() => _http.GetStringAsync(Endpoints.Mutable + "/api/orders"); // NOT-READONLY
    public Task<string> Late() => _http.GetStringAsync(Endpoints.Late + "/api/orders"); // STATIC-CONSTRUCTOR
}
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr24")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr24-csharp-readonly")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("// " + marker))
    hits = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker, handler", [
    ("SAME-CLASS", "List"),
    ("OTHER-CLASS-CHAINED", "List"),
    ("INTERPOLATED", "Create"),
    ("CONCAT", "List"),
])
def test_a_static_readonly_url_joins(calls, marker, handler):
    row = _at(calls, marker)
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == API and row["server"]["handler"].rsplit(".", 1)[-1].startswith(handler), row


@pytest.mark.parametrize("marker", ["INSTANCE-FIELD", "NOT-READONLY", "STATIC-CONSTRUCTOR"])
def test_a_field_that_may_change_never_joins(calls, marker):
    row = _at(calls, marker)
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
