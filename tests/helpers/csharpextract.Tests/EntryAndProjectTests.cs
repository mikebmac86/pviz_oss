// SPDX-License-Identifier: AGPL-3.0-only
using System.Text.Json.Nodes;
using static PViz.CSharpExtract.Tests.Facts;

namespace PViz.CSharpExtract.Tests;

/// The command-line protocol of Main, project discovery and a few per-file features (each test extracts its own fixture).
public class EntryAndProjectTests
{
    [Fact]
    public void Missing_arguments_exit_2() =>
        Assert.Equal(2, Harness.RunMain("--request", "only-one-pair-is-not-enough"));

    [Fact]
    public void Unreadable_request_exits_1()
    {
        var root = Harness.NewRoot();
        try
        {
            var outPath = Path.Combine(root, "facts.json");
            Assert.Equal(1, Harness.RunMain("--request", Path.Combine(root, "missing.json"), "--out", outPath));
            Assert.Equal(1, Harness.RunMain("--out", outPath, "--request", WriteText(root, "bad.json", "{\"files\": []}")));
        }
        finally { Directory.Delete(root, recursive: true); }
    }

    private static string WriteText(string dir, string name, string text)
    {
        var p = Path.Combine(dir, name);
        File.WriteAllText(p, text);
        return p;
    }

    [Fact]
    public void Missing_and_outside_root_files_are_error_records()
    {
        var f = Harness.Extract(new Dictionary<string, string> { ["A.cs"] = "class A { }" },
                                request: new[] { "A.cs", "Nope.cs", "../Outside.cs" });
        Assert.Equal("ok", S(f.File("A.cs"), "parse_status"));
        foreach (var rel in new[] { "Nope.cs", "../Outside.cs" })
        {
            Assert.Equal("error", S(f.File(rel), "parse_status"));
            Assert.Equal("unreadable, outside the repository or larger than the source size limit", S(f.File(rel), "error"));
        }
    }

    [Fact]
    public void Syntax_errors_are_recovered()
    {
        var f = Harness.Extract(new Dictionary<string, string> { ["Broken.cs"] = "namespace N; class B { void M( { } }" });
        Assert.Equal("recovered", S(f.File("Broken.cs"), "parse_status"));
        Assert.Equal("N.B", S(Assert.Single(f.All("types")), "id"));
    }

    [Fact]
    public void Memory_limit_option_is_disclosed()
    {
        var root = Harness.NewRoot();
        try
        {
            WriteText(root, "A.cs", "class A { }");
            var req = new JsonObject
            {
                ["repo_root"] = root,
                ["files"] = new JsonArray("A.cs"),
                ["options"] = new JsonObject { ["semantic"] = false, ["semantic_memory_limit_reached"] = true },
            };
            var reqPath = WriteText(root, "req.json", req.ToJsonString());
            var outPath = Path.Combine(root, "facts.json");
            Assert.Equal(0, Harness.RunMain("--request", reqPath, "--out", outPath));
            var analysis = JsonNode.Parse(File.ReadAllText(outPath))!["analysis"]!.AsObject();
            Assert.True((bool)analysis["semantic_memory_limit_reached"]!);
            Assert.Equal("syntax", S(analysis, "mode"));
        }
        finally { Directory.Delete(root, recursive: true); }
    }

    [Fact]
    public void Project_reference_resolves_calls_across_projects()
    {
        var f = Harness.Extract(new Dictionary<string, string>
        {
            ["Lib/Lib.csproj"] = "<Project Sdk=\"Microsoft.NET.Sdk\"><ItemGroup><PackageReference Include=\"Some.Package\" Version=\"1.0.0\" /></ItemGroup></Project>",
            ["Lib/Greeter.cs"] = "namespace Lib; public class Greeter { public static string Hello() => \"hi\"; }",
            ["App/App.csproj"] = "<Project Sdk=\"Microsoft.NET.Sdk\"><ItemGroup><ProjectReference Include=\"..\\Lib\\Lib.csproj\" /></ItemGroup></Project>",
            ["App/Main.cs"] = "using Lib; namespace App; public class Main { public string Go() => Greeter.Hello(); }",
        });
        Assert.Equal(2, (int)f.Analysis["projects"]!);
        Assert.Equal(1, (int)f.Analysis["project_references"]!);
        Assert.Equal(1, (int)f.Analysis["package_references_not_available"]!);
        var call = f.Call("App.Main.Go", "Hello");
        Assert.Equal(("class", "Lib.Greeter.Hello"), (S(call, "receiver_kind"), S(call, "target")));
        var import = f.File("App/Main.cs")["imports"]![0]!.AsObject();
        Assert.Equal(("Lib", "using"), (S(import, "name"), S(import, "kind")));
    }

    [Fact]
    public void Web_sdk_project_is_counted()
    {
        var f = Harness.Extract(new Dictionary<string, string>
        {
            ["Web/Web.csproj"] = "<Project Sdk=\"Microsoft.NET.Sdk.Web\"><PropertyGroup><ImplicitUsings>enable</ImplicitUsings></PropertyGroup></Project>",
            ["Web/Api.cs"] = "namespace Web; public class Api { public Task<string> Get(HttpClient c) => c.GetStringAsync(\"/ping\"); }",
        });
        Assert.Equal(1, (int)f.Analysis["web_projects"]!);
        Assert.Equal("System.Net.Http.HttpClient.GetStringAsync", S(f.Call("Web.Api.Get", "GetStringAsync"), "external"));
    }

    [Fact]
    public void Define_constants_select_the_built_branch_and_disabled_names_are_kept()
    {
        var f = Harness.Extract(new Dictionary<string, string>
        {
            ["P/P.csproj"] = "<Project Sdk=\"Microsoft.NET.Sdk\"><PropertyGroup><DefineConstants>$(DefineConstants);FEATURE_X</DefineConstants></PropertyGroup></Project>",
            ["P/C.cs"] = """
                namespace P;
                public class C
                {
                #if FEATURE_X
                    public void Enabled() { }
                #else
                    public void Disabled() { }
                #endif
                #if NOT_DEFINED
                    class GoneType { }
                #endif
                }
                """,
        });
        Assert.Equal(1, (int)f.Analysis["preprocessor_symbols_defined"]!);
        f.Method("P.C.Enabled");
        Assert.DoesNotContain(f.All("methods"), m => S(m, "id") == "P.C.Disabled");
        Assert.Equal(new List<string?> { "Disabled", "GoneType" }, Strs(f.File("P/C.cs"), "inactive_names"));
    }

    [Fact]
    public void Import_kinds()
    {
        var f = Harness.Extract(new Dictionary<string, string>
        {
            ["G.cs"] = "global using System.Text;\nusing Alias = System.Text.StringBuilder;\nusing static System.Math;\nnamespace G; class X { }",
        });
        var imports = f.File("G.cs")["imports"]!.AsArray().Select(i => i!.AsObject()).ToList();
        Assert.Equal(new[] { "global_using", "using_alias", "using_static" }, imports.Select(i => S(i, "kind")));
        Assert.Equal("Alias", S(imports[1], "alias"));
        Assert.Equal("System.Text.StringBuilder", S(imports[1], "name"));
    }

    [Fact]
    public void Missing_package_types_are_hinted_and_counted()
    {
        var f = Harness.Extract(new Dictionary<string, string>
        {
            ["M.cs"] = "namespace M; class X { void Go() { var t = new Missing.Thing(); Newtonsoft.Json.JsonConvert.SerializeObject(1); } }",
        });
        Assert.Equal("missing_dependency", S(f.Call("M.X.Go", "Missing.Thing"), "hint"));
        Assert.Equal("missing_dependency", S(f.Call("M.X.Go", "SerializeObject"), "hint"));
        Assert.Equal(2, (int)f.Analysis["unresolved_type_references"]!);
    }

    [Fact]
    public void Method_group_of_external_method_is_a_reference_with_external()
    {
        var f = Harness.Extract(new Dictionary<string, string>
        {
            ["R.cs"] = "using System; using System.Net.Http; using System.Threading.Tasks;\nnamespace R; class X { void Go(HttpClient c) { Func<string, Task<string>> g = c.GetStringAsync; } }",
        });
        var r = f.Call("R.X.Go", "GetStringAsync");
        Assert.True((bool)r["reference"]!);
        Assert.Equal("System.Net.Http.HttpClient.GetStringAsync", S(r, "external"));
        Assert.False(Has(r, "args"));   // not an invocation: no arguments
    }

    [Fact]
    public void Url_text_shapes_verbatim_and_constant_concatenation()
    {
        var f = Harness.Extract(new Dictionary<string, string>
        {
            ["U.cs"] = """
                using System.Net.Http;
                namespace U;
                class X
                {
                    async System.Threading.Tasks.Task Go(HttpClient c)
                    {
                        await c.GetAsync(@"https://verbatim");
                        await c.PutAsync("https://a" + "/b", null);
                        await c?.PatchAsync(("https://paren"), null)!;
                    }
                }
                """,
        });
        Assert.Equal(new List<string?> { "https://verbatim" }, Strs(f.Call("U.X.Go", "GetAsync"), "arg_values"));
        Assert.Equal(new List<string?> { "https://a/b", null }, Strs(f.Call("U.X.Go", "PutAsync"), "arg_values"));
        var patch = f.Call("U.X.Go", "PatchAsync");
        Assert.Equal(new List<string?> { "https://paren", null }, Strs(patch, "arg_values"));
        Assert.False(Has(patch, "receiver"));   // a?.M(): member binding, no receiver text
    }
}
