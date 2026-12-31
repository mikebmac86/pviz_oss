# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, C#: HttpClient calls meet the routes that serve them (REMEDIATION_PLAN Phase 7, step 5).

A C# service calling another service of the repository was no client site. A client is the call Roslyn bound to
`System.Net.Http.HttpClient` (or its JSON extensions, or the `HttpRequestMessage` constructor); the URL is what
the helper could read of the argument: a constant, an interpolated string or a concatenation with a marker for
each piece that is not a constant.

A relative URL is relative to `HttpClient.BaseAddress`, which is configuration: it never joins as exact.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

API = "src/Api/OrdersController.cs"
CLIENT = "src/Client/OrderClient.cs"
REFIT = "src/Client/IOrderApi.cs"
LOOKALIKE = "src/Client/Lookalike.cs"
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

    [HttpGet("{id}")]
    public string One(string id) => id;

    [HttpPost]
    public string Create() => "ok";

    [HttpPut("{id}")]
    public string Replace(string id) => id;

    [HttpDelete("{id}")]
    public void Remove(string id) { }
}
""",
    "src/Client/Client.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                                "<ImplicitUsings>enable</ImplicitUsings></PropertyGroup></Project>\n",
    CLIENT: """\
using System.Net.Http;
using System.Net.Http.Json;
using System.Threading.Tasks;

namespace Shop.Client;

public class OrderClient
{
    private const string Base = "http://localhost:5000";
    private const string Orders = Base + "/api/orders";
    private readonly HttpClient _http;
    private readonly string _host;

    public OrderClient(HttpClient http, string host) { _http = http; _host = host; }

    public Task<string> List() => _http.GetStringAsync("http://localhost:5000/api/orders"); // GET-LITERAL

    public Task<HttpResponseMessage> Create(HttpContent body) => _http.PostAsync(Orders, body); // POST-CONSTANT

    public Task<HttpResponseMessage> Replace(object body) =>
        _http.PutAsJsonAsync($"{Base}/api/orders/7", body); // PUT-JSON-INTERPOLATED-CONSTANT

    public Task<string?> One(string id) =>
        _http.GetFromJsonAsync<string>($"http://localhost:5000/api/orders/{id}"); // GET-INTERPOLATED-SEGMENT

    public Task<HttpResponseMessage> Remove() =>
        _http.DeleteAsync(new Uri("http://localhost:5000/api/orders/7")); // DELETE-URI

    public Task<string> Relative() => _http.GetStringAsync("/api/orders"); // GET-RELATIVE

    public Task<string> Host() => _http.GetStringAsync(_host + "/api/orders"); // GET-HOST-UNKNOWN

    public Task<string> Elsewhere() => _http.GetStringAsync("https://api.github.com/orgs/acme"); // GET-EXTERNAL

    public Task<string> Dynamic(string url) => _http.GetStringAsync(url); // GET-PARAMETER

    public Task<HttpResponseMessage> Message()
    {
        var request = new HttpRequestMessage(HttpMethod.Post, "http://localhost:5000/api/orders"); // MESSAGE-POST
        return _http.SendAsync(request);
    }

    public Task<HttpResponseMessage> MessageAny(HttpMethod method)
    {
        var request = new HttpRequestMessage(method, "http://localhost:5000/api/orders"); // MESSAGE-METHOD-UNKNOWN
        return _http.SendAsync(request);
    }
}
""",
    REFIT: """\
using System.Threading.Tasks;
using Refit;

namespace Shop.Client;

public interface IOrderApi
{
    [Get("/api/orders/{id}")]
    Task<string> One(string id);

    [Post("/api/orders")]
    Task<string> Create([Body] object body);
}
""",
    # a class of the repository with the client's method names is not a client
    LOOKALIKE: """\
using System.Threading.Tasks;

namespace Shop.Client;

public class Courier
{
    public Task<string> GetStringAsync(string url) => Task.FromResult(url);
}

public class Lookalike
{
    private readonly Courier _courier = new Courier();

    public Task<string> Own() => _courier.GetStringAsync("http://localhost:5000/api/orders"); // OWN-CLASS
}
""",
}


def _line(rel, marker):
    return next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if ln.rstrip().endswith("// " + marker))


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr03")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr03-csharp-clients")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker, rel=CLIENT):
    hits = [c for c in calls if c["client"]["file"] == rel and c["client"]["line"] == _line(rel, marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


def _handler(row):
    assert row["status"] == "EXACT", row
    return row["server"]["handler"].rsplit(".", 1)[-1].split("(")[0]


@pytest.mark.parametrize("marker,handler", [
    ("GET-LITERAL", "List"),
    ("POST-CONSTANT", "Create"),                    # a `const` built from another `const`
    ("PUT-JSON-INTERPOLATED-CONSTANT", "Replace"),  # an interpolation whose only hole is a constant
    ("DELETE-URI", "Remove"),                       # new Uri("..")
    ("MESSAGE-POST", "Create"),                     # the request a SendAsync carries
])
def test_a_client_call_joins_the_route_that_serves_it(calls, marker, handler):
    row = _at(calls, marker)
    assert _handler(row) == handler, row
    assert row["server"]["file"] == API and row["client"]["language"] == "csharp"


def test_the_caller_is_the_method_that_makes_the_call(calls):
    sym = _at(calls, "GET-LITERAL")["client"]["caller_symbol"]
    assert sym.startswith(f"{CLIENT}#") and "OrderClient.List" in sym


def test_an_interpolated_segment_lists_the_route_and_does_not_join(calls):
    row = _at(calls, "GET-INTERPOLATED-SEGMENT")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
    assert len(row["pattern_candidates"]) == 1 and "One" in row["pattern_candidates"][0]


def test_a_relative_url_or_an_unknown_host_never_joins_as_exact(calls):
    for marker in ("GET-RELATIVE", "GET-HOST-UNKNOWN"):
        row = _at(calls, marker)
        assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
        assert row["attributes"]["base"] == "dynamic" and row["attributes"]["path"].endswith("/api/orders")


def test_a_url_of_another_host_is_external_and_a_parameter_is_dynamic(calls):
    row = _at(calls, "GET-EXTERNAL")
    assert (row["status"], row["reason"]) == ("EXTERNAL", "external_url"), row
    row = _at(calls, "GET-PARAMETER")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "dynamic_expression"), row


def test_an_unknown_method_is_not_a_get(calls):
    row = _at(calls, "MESSAGE-METHOD-UNKNOWN")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
    assert row["attributes"]["method"] == "*" and row["attributes"]["method_status"] == "UNRESOLVED"


def test_refit_interface_methods_are_client_sites_with_an_unknown_host(calls):
    rows = [c for c in calls if c["client"]["file"] == REFIT]
    assert sorted(r["attributes"]["method"] for r in rows) == ["GET", "POST"], rows
    for row in rows:
        assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key") and row["attributes"]["base"] == "dynamic"
        assert row["client"]["framework"] == "refit" and "IOrderApi" in row["client"]["caller_symbol"]


def test_a_repository_class_with_the_same_method_names_is_not_a_client(calls):
    assert not [c for c in calls if c["client"]["file"] == LOOKALIKE]
