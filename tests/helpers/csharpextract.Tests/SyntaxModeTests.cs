// SPDX-License-Identifier: AGPL-3.0-only
using static PViz.CSharpExtract.Tests.Facts;

namespace PViz.CSharpExtract.Tests;

/// options.semantic = false: no compilations, ids from the syntax, nothing resolved, URL text from literals only.
public class SyntaxModeTests : IClassFixture<SyntaxFixture>
{
    private readonly Facts _f;
    public SyntaxModeTests(SyntaxFixture fx) { _f = fx.Facts; }

    [Fact]
    public void Analysis_mode_is_syntax()
    {
        Assert.Equal("syntax", S(_f.Analysis, "mode"));
        Assert.Equal(2, (int)_f.Analysis["projects"]!);   // src/App/App.csproj and "<repository>"
        Assert.Equal(0, (int)_f.Analysis["reference_assemblies"]!);
        Assert.Equal(0, (int)_f.Analysis["files_without_semantic_model"]!);
        Assert.Equal(0, (int)_f.Analysis["unresolved_type_references"]!);
    }

    [Fact]
    public void Bases_are_UNRESOLVED_with_a_positional_relation_guess()
    {
        var bases = _f.Type("Demo.Model.Order")["bases"]!.AsArray().Select(b => b!.AsObject()).ToList();
        Assert.Equal(new[] { "extends", "implements", "implements" }, bases.Select(b => S(b, "relation")));
        Assert.All(bases, b => { Assert.Equal("UNRESOLVED", S(b, "status")); Assert.Null(b["id"]); });
        var named = Assert.Single(_f.Type("Demo.Model.INamed")["bases"]!.AsArray())!.AsObject();
        Assert.Equal("extends", S(named, "relation"));
        var point = Assert.Single(_f.Type("Demo.Model.Point")["bases"]!.AsArray())!.AsObject();
        Assert.Equal("implements", S(point, "relation"));
    }

    [Fact]
    public void Ids_and_attributes_come_from_the_syntax()
    {
        Assert.Equal("Demo.Model.Order", S(_f.Method("Demo.Model.Order.Create"), "owner"));
        // the ids semantic mode writes (ContractTests): keyword types as System.*, and the static constructor is
        // not an overload of the instance one (the instance constructor used to get a parameter list here)
        _f.Method("Demo.Model.Order.Overload(System.Int32)");
        _f.Method("Demo.Model.Order.Overload(System.String)");
        Assert.Equal("<init>", S(_f.Method("Demo.Model.Order.<init>"), "name"));
        Assert.Equal("<clinit>", S(_f.Method("Demo.Model.Order.<clinit>"), "name"));
        Assert.Equal("Finalize", S(_f.Method("Demo.Model.Special.Finalize"), "name"));
        Assert.Equal("protected internal", S(_f.Method("Demo.Model.Special.Shared"), "visibility"));
        Assert.Equal("private protected", S(_f.Method("Demo.Model.Special.Narrow"), "visibility"));
        var attr = Assert.Single(_f.Method("Demo.Model.Order.CompareTo")["attributes"]!.AsArray())!.AsObject();
        Assert.Equal("Obsolete", S(attr, "name"));
        // no primary constructor records without a semantic model
        Assert.DoesNotContain(_f.All("methods"), m => Has(m, "primary"));
    }

    [Fact]
    public void Calls_have_no_target_or_external()
    {
        Assert.All(_f.All("calls"), c =>
        {
            Assert.False(Has(c, "target"));
            Assert.False(Has(c, "external"));
            Assert.False(Has(c, "reference"));
        });
        Assert.Equal("expression", S(_f.Calls("Demo.Model.Order.Run", "Create").Single(c => Has(c, "receiver")), "receiver_kind"));
        Assert.Equal("this", S(_f.Call("Demo.Model.Order.Run", "Local"), "receiver_kind"));
        Assert.Equal("Plain", S(_f.Call("Demo.Model.Order.Run", "Plain"), "name"));
    }

    [Fact]
    public void Url_text_without_semantic_model_uses_literals_only()
    {
        Assert.Equal(new List<string?> { "https://api.example.com/health" },
                     Strs(_f.Call("Demo.Http.Client.Literal", "GetStringAsync"), "arg_values"));
        Assert.Equal(new List<string?> { null }, Strs(_f.Call("Demo.Http.Client.ConstUrl", "GetAsync"), "arg_values"));
        Assert.Equal(new List<string?> { "{?}/items/{?}?q=x" },
                     Strs(_f.Call("Demo.Http.Client.InterpNonConst", "GetAsync"), "arg_values"));
        Assert.Equal(new List<string?> { null }, Strs(_f.Call("Demo.Http.Client.EnvConst", "GetEnvironmentVariable"), "arg_values"));
        Assert.Equal(new List<string?> { null, null },
                     Strs(_f.Call("Demo.Http.Client.RequestExplicit", "HttpRequestMessage"), "arg_values"));
    }

    [Fact]
    public void Target_typed_HttpRequestMessage_needs_the_semantic_model() =>
        Assert.False(Has(_f.Call("Demo.Http.Client.RequestTargetTyped", "new()"), "args"));

    [Fact]
    public void Framework_args_and_group_context_are_syntax_only()
    {
        Assert.Equal(new List<string?> { "IFoo", "Foo" }, Strs(_f.Call(null, "AddScoped"), "type_args"));
        Assert.Equal(new List<string?> { "group_prefix:/api", "group_prefix:v1" }, Strs(_f.Call(null, "MapPost"), "context"));
    }

    [Fact]
    public void No_references_without_semantic_model() =>
        Assert.Empty(_f.File("Model.cs")["references"]!.AsArray());
}
