// SPDX-License-Identifier: AGPL-3.0-only
using static PViz.CSharpExtract.Tests.Facts;

namespace PViz.CSharpExtract.Tests;

/// WriteHttpArgs / UrlText: `args` (argument texts) and `arg_values` (URL text, `{?}` per unknown piece, null when
/// nothing is known) of HttpClient request calls, `new HttpRequestMessage(..)` and Environment.GetEnvironmentVariable.
public class HttpArgsTests : IClassFixture<HttpFixture>
{
    private readonly Facts _f;
    public HttpArgsTests(HttpFixture fx) { _f = fx.Facts; }

    private const string C = "Demo.Http.Client.";

    private List<string?> Values(string method, string name) => Strs(_f.Call(C + method, name), "arg_values")!;

    [Fact]
    public void Fixture_is_analysed_semantically_with_implicit_usings()
    {
        Assert.Equal("semantic", S(_f.Analysis, "mode"));
        Assert.Equal(1, (int)_f.Analysis["projects"]!);
        Assert.Equal(0, (int)_f.Analysis["unresolved_type_references"]!);
        Assert.Equal("ok", S(_f.File("src/App/Client.cs"), "parse_status"));
    }

    [Fact]
    public void Literal_url()
    {
        var call = _f.Call(C + "Literal", "GetStringAsync");
        Assert.Equal(new List<string?> { "\"https://api.example.com/health\"" }, Strs(call, "args"));
        Assert.Equal(new List<string?> { "https://api.example.com/health" }, Strs(call, "arg_values"));
    }

    [Fact]
    public void Const_url_is_folded()
    {
        var call = _f.Call(C + "ConstUrl", "GetAsync");
        Assert.Equal(new List<string?> { "Routes.Base" }, Strs(call, "args"));
        Assert.Equal(new List<string?> { "https://api.example.com" }, Strs(call, "arg_values"));
    }

    [Fact]
    public void Const_built_from_another_const_is_folded() =>
        Assert.Equal(new List<string?> { "https://api.example.com/orders" }, Values("ConstFromConst", "GetAsync"));

    [Fact]
    public void Interpolated_string_with_const_hole_is_folded() =>
        Assert.Equal(new List<string?> { "https://api.example.com/items" }, Values("InterpConst", "GetAsync"));

    [Fact]
    public void Interpolated_string_non_const_hole_becomes_placeholder() =>
        Assert.Equal(new List<string?> { "https://api.example.com/items/{?}?q=x" }, Values("InterpNonConst", "GetAsync"));

    [Fact]
    public void Interpolated_string_escaped_braces_are_single_braces() =>
        // `{{literal}}` is the text {literal}; it was kept doubled
        Assert.Equal(new List<string?> { "https://api.example.com/{literal}/{?}" }, Values("InterpEscapedBraces", "GetAsync"));

    [Fact]
    public void Concatenation_with_non_constant_pieces()
    {
        var call = _f.Call(C + "ConcatNonConst", "DeleteAsync");
        Assert.Equal(new List<string?> { "_baseUrl + \"/items/\" + id" }, Strs(call, "args"));
        Assert.Equal(new List<string?> { "{?}/items/{?}" }, Strs(call, "arg_values"));
    }

    [Fact]
    public void Concatenation_of_only_unknown_pieces_is_null() =>
        Assert.Equal(new List<string?> { null }, Values("ConcatAllUnknown", "GetAsync"));

    [Fact]
    public void New_uri_with_literal_is_unwrapped() =>
        Assert.Equal(new List<string?> { "https://api.example.com/uri" }, Values("UriCtor", "GetAsync"));

    [Fact]
    public void New_uri_with_parameter_is_null() =>
        Assert.Equal(new List<string?> { null }, Values("UriCtorParam", "GetAsync"));

    [Fact]
    public void Parameter_url_is_null()
    {
        var call = _f.Call(C + "Param", "GetAsync");
        Assert.Equal(new List<string?> { "url" }, Strs(call, "args"));
        Assert.Equal(new List<string?> { null }, Strs(call, "arg_values"));
    }

    [Fact]
    public void Post_has_one_value_per_argument()
    {
        var call = _f.Call(C + "Post", "PostAsync");
        Assert.Equal(new List<string?> { "\"https://api.example.com/post\"", "new StringContent(\"x\")" }, Strs(call, "args"));
        Assert.Equal(new List<string?> { "https://api.example.com/post", null }, Strs(call, "arg_values"));
        Assert.Equal("System.Net.Http.HttpClient.PostAsync", S(call, "external"));
    }

    [Fact]
    public void New_HttpRequestMessage_explicit_type()
    {
        var call = _f.Call(C + "RequestExplicit", "HttpRequestMessage");
        Assert.Equal("new", S(call, "receiver_kind"));
        Assert.Equal("System.Net.Http.HttpRequestMessage.<init>", S(call, "external"));
        Assert.Equal(new List<string?> { "HttpMethod.Post", "url" }, Strs(call, "args"));
        Assert.Equal(new List<string?> { null, null }, Strs(call, "arg_values"));
    }

    [Fact]
    public void New_HttpRequestMessage_target_typed()
    {
        var call = _f.Call(C + "RequestTargetTyped", "new()");
        Assert.Equal("new", S(call, "receiver_kind"));
        Assert.Equal("System.Net.Http.HttpRequestMessage.<init>", S(call, "external"));
        Assert.Equal(new List<string?> { "HttpMethod.Put", "Routes.Orders + \"/1\"" }, Strs(call, "args"));
        Assert.Equal(new List<string?> { null, "https://api.example.com/orders/1" }, Strs(call, "arg_values"));
    }

    [Fact]
    public void SendAsync_carries_no_args()
    {
        var call = _f.Call(C + "RequestExplicit", "SendAsync");
        Assert.False(Has(call, "args"));
        Assert.False(Has(call, "arg_values"));
        Assert.Equal("System.Net.Http.HttpClient.SendAsync", S(call, "external"));
    }

    [Fact]
    public void Environment_variable_literal_name()
    {
        var call = _f.Call(C + "EnvLiteral", "GetEnvironmentVariable");
        Assert.Equal(new List<string?> { "\"X\"" }, Strs(call, "args"));
        Assert.Equal(new List<string?> { "X" }, Strs(call, "arg_values"));
        Assert.Equal("System.Environment.GetEnvironmentVariable", S(call, "external"));
        Assert.Equal("Environment", S(call, "receiver"));
        Assert.Equal("expression", S(call, "receiver_kind"));
    }

    [Fact]
    public void Environment_variable_const_name() =>
        Assert.Equal(new List<string?> { "ORDERS_URL" }, Values("EnvConst", "GetEnvironmentVariable"));

    [Fact]
    public void External_HttpClient_call_names_the_framework_method()
    {
        var call = _f.Call(C + "Literal", "GetStringAsync");
        Assert.Equal("System.Net.Http.HttpClient.GetStringAsync", S(call, "external"));
        Assert.Equal("_http", S(call, "receiver"));
        Assert.Equal("expression", S(call, "receiver_kind"));
        Assert.False(Has(call, "target"));
    }

    [Fact]
    public void Repository_method_with_HttpClient_name_gets_a_target_not_external()
    {
        var call = _f.Call(C + "Repo", "GetStringAsync");
        Assert.Equal("Demo.Http.OrdersRepository.GetStringAsync", S(call, "target"));
        Assert.False(Has(call, "external"));
        Assert.Equal("_repo", S(call, "receiver"));
    }

    [Fact]
    public void Field_initializers_are_file_level_calls()
    {
        var http = _f.Call(null, "HttpClient");
        Assert.Equal("new", S(http, "receiver_kind"));
        Assert.Equal("System.Net.Http.HttpClient.<init>", S(http, "external"));
        // a repository class without a declared constructor: the implicit constructor
        var repo = _f.Call(null, "<init>");
        Assert.Equal("Demo.Http.OrdersRepository", S(repo, "receiver_type"));
        Assert.False(Has(repo, "target"));
    }
}
