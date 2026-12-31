// SPDX-License-Identifier: AGPL-3.0-only
using static PViz.CSharpExtract.Tests.Facts;

namespace PViz.CSharpExtract.Tests;

/// WriteFrameworkArgs (Map* / Add* / Use*: args, type_args) and WriteGroupContext (route group prefixes).
public class FrameworkArgsTests : IClassFixture<FrameworkFixture>
{
    private readonly Facts _f;
    public FrameworkArgsTests(FrameworkFixture fx) { _f = fx.Facts; }

    [Fact]
    public void Top_level_program_is_marked_and_has_no_namespace()
    {
        var file = _f.File("Program.cs");
        Assert.True((bool)file["top_level_statements"]!);
        Assert.Null(file["namespace"]);
        Assert.False(Has(_f.File("Web.cs"), "top_level_statements"));
    }

    [Fact]
    public void MapGet_args_are_argument_texts()
    {
        var call = _f.Call(null, "MapGet");
        Assert.Equal(new List<string?> { "\"/x\"", "Handlers.Get" }, Strs(call, "args"));
        Assert.False(Has(call, "arg_values"));
        Assert.False(Has(call, "context"));   // registered on the application, not a group
    }

    [Fact]
    public void AddScoped_type_args_resolve_to_repository_type_ids()
    {
        var call = _f.Call(null, "AddScoped");
        Assert.Equal(new List<string?>(), Strs(call, "args"));
        Assert.Equal(new List<string?> { "Demo.Web.IFoo", "Demo.Web.Foo" }, Strs(call, "type_args"));
    }

    [Fact]
    public void AddSingleton_single_type_arg() =>
        Assert.Equal(new List<string?> { "Demo.Web.Foo" }, Strs(_f.Call(null, "AddSingleton"), "type_args"));

    [Fact]
    public void Use_call_has_empty_args_and_no_type_args()
    {
        var call = _f.Call(null, "UseRouting");
        Assert.Equal(new List<string?>(), Strs(call, "args"));
        Assert.False(Has(call, "type_args"));
    }

    [Fact]
    public void Non_framework_calls_have_no_args()
    {
        Assert.False(Has(_f.Call(null, "Run"), "args"));
        Assert.False(Has(_f.Call(null, "Build"), "args"));
    }

    [Fact]
    public void Nested_route_groups_give_prefix_context_outermost_first()
    {
        var call = _f.Call(null, "MapPost");
        Assert.Equal(new List<string?> { "\"/orders\"", "Handlers.Create" }, Strs(call, "args"));
        Assert.Equal(new List<string?> { "group_prefix:/api", "group_prefix:v1" }, Strs(call, "context"));
    }

    [Fact]
    public void Non_literal_group_prefix_is_unresolved() =>
        Assert.Equal(new List<string?> { "group_prefix_unresolved" }, Strs(_f.Call(null, "MapDelete"), "context"));

    [Fact]
    public void MapGroup_itself_carries_args_but_no_context()
    {
        var groups = _f.Calls(null, "MapGroup");
        Assert.Equal(3, groups.Count);
        Assert.Equal(new List<string?> { "\"/api\"" }, Strs(groups[0], "args"));
        Assert.All(groups, g => Assert.False(Has(g, "context")));
    }

    [Fact]
    public void Calls_on_unavailable_framework_types_are_hinted_missing_dependency()
    {
        Assert.Equal("missing_dependency", S(_f.Call(null, "CreateBuilder"), "hint"));
        Assert.Equal("missing_dependency", S(_f.Call(null, "MapGet"), "hint"));
        Assert.Equal(0, (int)_f.Analysis["aspnetcore_reference_assemblies"]!);
    }

    [Fact]
    public void Handler_method_group_is_a_reference_call()
    {
        var refs = _f.Calls(null, "Create").Where(c => Has(c, "reference")).ToList();
        var r = Assert.Single(refs);
        Assert.True((bool)r["reference"]!);
        Assert.Equal("Handlers", S(r, "receiver"));
        Assert.Equal(new List<string?> { "Demo.Web.Handlers.Create" }, Strs(r, "candidates"));
    }
}
