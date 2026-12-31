# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, C# clients not covered before (REMEDIATION_PLAN Phase 7, step 5, "Not covered: C#: RestSharp, Flurl, a
literal `BaseAddress`").

    _http.BaseAddress = new Uri("http://localhost:5000"); _http.GetStringAsync("/api/orders")
    services.AddHttpClient<OrderClient>(c => c.BaseAddress = new Uri("http://localhost:5000"))
    new RestClient("http://localhost:5000"); new RestRequest("api/orders", Method.Post)
    "http://localhost:5000".AppendPathSegment("api/orders").GetJsonAsync<T>()
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

API = "src/Api/OrdersController.cs"
CLIENT = "src/Client/Clients.cs"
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
    "src/Client/Client.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                                "</PropertyGroup></Project>\n",
    "src/Client/Startup.cs": """\
using System;
using Microsoft.Extensions.DependencyInjection;

namespace Shop.Client;

public static class Startup
{
    public static void Configure(IServiceCollection services)
    {
        services.AddHttpClient<TypedClient>(c => c.BaseAddress = new Uri("http://localhost:5000"));
    }
}
""",
    CLIENT: """\
using System;
using System.Net.Http;
using System.Threading.Tasks;
using Flurl.Http;
using RestSharp;

namespace Shop.Client;

public class AssignedBase
{
    private readonly HttpClient _http;

    public AssignedBase(HttpClient http)
    {
        _http = http;
        _http.BaseAddress = new Uri("http://localhost:5000");
    }

    public Task<string> List() => _http.GetStringAsync("/api/orders"); // ASSIGNED-BASE
}

public class TypedClient
{
    private readonly HttpClient _http;

    public TypedClient(HttpClient http) { _http = http; }

    public Task<HttpResponseMessage> Create() => _http.PostAsync("api/orders", null); // TYPED-CLIENT-BASE
}

public class Rest
{
    private readonly RestClient _client = new RestClient("http://localhost:5000");

    public object Create() => new RestRequest("api/orders", Method.Post); // RESTSHARP-POST
    public object List() => new RestRequest("api/orders"); // RESTSHARP-GET
}

public class Fluent
{
    public Task<string> List() => "http://localhost:5000".AppendPathSegment("api/orders").GetStringAsync(); // FLURL-GET
    public Task<IFlurlResponse> Create() => "http://localhost:5000/api".AppendPathSegment("orders").PostJsonAsync(new { }); // FLURL-POST
}

public class NoBase
{
    private readonly HttpClient _http;

    public NoBase(HttpClient http) { _http = http; }

    public Task<string> List() => _http.GetStringAsync("/api/orders"); // NO-BASE
}
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr29")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr29-csharp-more-clients")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _hits(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("// " + marker))
    return [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]


@pytest.mark.parametrize("marker, handler", [
    ("ASSIGNED-BASE", "List"),
    ("TYPED-CLIENT-BASE", "Create"),
    ("RESTSHARP-POST", "Create"),
    ("RESTSHARP-GET", "List"),
    ("FLURL-GET", "List"),
    ("FLURL-POST", "Create"),
])
def test_the_client_joins(calls, marker, handler):
    hits = _hits(calls, marker)
    assert len(hits) == 1, (marker, hits)
    row = hits[0]
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == API and row["server"]["handler"].rsplit(".", 1)[-1].startswith(handler), row


def test_a_client_without_a_written_base_stays_partial(calls):
    hits = _hits(calls, "NO-BASE")
    assert len(hits) == 1 and (hits[0]["status"], hits[0]["reason"]) == ("UNRESOLVED", "partial_key"), hits
