# SPDX-License-Identifier: AGPL-3.0-only
"""C# clients: a base address belongs to the client it is set on, HttpClient resolves a URI against it as RFC 3986
does, and a RestSharp request without a method is not a GET when it is sent through another verb (review of
2026-12-03).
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

[ApiController]
[Route("orders")]
public class RootOrdersController : ControllerBase
{
    [HttpGet]
    public string Root() => "[]";
}
""",
    "src/Client/Client.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                                "</PropertyGroup></Project>\n",
    CLIENT: """\
using System;
using System.Net.Http;
using System.Threading.Tasks;
using RestSharp;

namespace Shop.Client;

public class LocalBase
{
    public void Configure()
    {
        var client = new HttpClient();
        client.BaseAddress = new Uri("http://localhost:5000/");
    }

    public Task<string> Other(HttpClient client) => client.GetStringAsync("/api/orders"); // OTHER-METHODS-PARAMETER

    public Task<string> Same()
    {
        var client = new HttpClient();
        client.BaseAddress = new Uri("http://localhost:5000/");
        return client.GetStringAsync("/api/orders"); // SAME-METHOD-LOCAL
    }
}

public class PathBase
{
    private readonly HttpClient _http;

    public PathBase(HttpClient http)
    {
        _http = http;
        _http.BaseAddress = new Uri("http://localhost:5000/api/");
    }

    public Task<string> Absolute() => _http.GetStringAsync("/orders"); // ABSOLUTE-PATH
    public Task<string> Relative() => _http.GetStringAsync("orders"); // RELATIVE-PATH
}

public class Rest
{
    private readonly RestClient _client = new RestClient("http://localhost:5000");

    public async Task Send()
    {
        var r = new RestRequest("api/orders"); // RESTSHARP-SENT-AS-POST
        await _client.PostAsync(r);
    }

    public async Task Fetch()
    {
        var r = new RestRequest("api/orders"); // RESTSHARP-DEFAULT-GET
        await _client.ExecuteAsync(r);
    }
}
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr41")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr41-csharp-verbs-and-bases")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _row(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("// " + marker))
    rows = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]
    assert len(rows) == 1, (marker, rows)
    return rows[0]


@pytest.mark.parametrize("marker, handler", [
    ("SAME-METHOD-LOCAL", "List"), ("ABSOLUTE-PATH", "Root"), ("RELATIVE-PATH", "List"),
    ("RESTSHARP-DEFAULT-GET", "List"),
])
def test_the_request_reaches_the_handler_of_its_method_and_path(calls, marker, handler):
    row = _row(calls, marker)
    assert row["status"] == "EXACT" and row["server"]["handler"].rsplit(".", 1)[-1].startswith(handler), row


def test_a_base_set_on_another_methods_local_is_not_this_parameters(calls):
    row = _row(calls, "OTHER-METHODS-PARAMETER")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row


def test_a_request_sent_through_another_verb_is_not_a_get(calls):
    row = _row(calls, "RESTSHARP-SENT-AS-POST")
    assert row["status"] != "EXACT" and row["attributes"]["method"] == "*", row
