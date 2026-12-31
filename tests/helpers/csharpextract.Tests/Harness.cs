// SPDX-License-Identifier: AGPL-3.0-only
global using Xunit;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace PViz.CSharpExtract.Tests;

/// Runs the helper through its real entry point (Program.Main: --request REQUEST.json --out FACTS.json)
/// on fixture files written to a fresh temporary repository, and parses the facts it writes.
public static class Harness
{
    private static readonly MethodInfo MainMethod =
        typeof(PViz.CSharpExtract.Program).GetMethod("Main", BindingFlags.NonPublic | BindingFlags.Static)
        ?? throw new InvalidOperationException("Program.Main not found");

    public static int RunMain(params string[] args) => (int)MainMethod.Invoke(null, new object[] { args })!;

    public static string NewRoot()
    {
        var root = Path.Combine(Path.GetTempPath(), "pviz-csx-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        return root;
    }

    /// Writes `files` (repo-relative path -> content) under a new root, runs the helper on the .cs files
    /// (or on `request` when given) and returns the parsed facts.
    public static Facts Extract(IDictionary<string, string> files, bool? semantic = null, IEnumerable<string>? request = null)
    {
        var root = NewRoot();
        try
        {
            foreach (var (rel, text) in files)
            {
                var path = Path.Combine(root, rel);
                Directory.CreateDirectory(Path.GetDirectoryName(path)!);
                File.WriteAllText(path, text);
            }
            var req = new JsonObject
            {
                ["repo_root"] = root,
                ["files"] = new JsonArray((request ?? files.Keys.Where(k => k.EndsWith(".cs", StringComparison.Ordinal)))
                                          .Select(f => (JsonNode)JsonValue.Create(f)!).ToArray()),
            };
            if (semantic is not null) req["options"] = new JsonObject { ["semantic"] = semantic.Value };
            var reqPath = Path.Combine(root, "..", Path.GetFileName(root) + ".request.json");
            var outPath = Path.Combine(root, "..", Path.GetFileName(root) + ".facts.json");
            File.WriteAllText(reqPath, req.ToJsonString());
            var rc = RunMain("--request", reqPath, "--out", outPath);
            if (rc != 0) throw new InvalidOperationException($"helper exited {rc}");
            var facts = new Facts(JsonNode.Parse(File.ReadAllText(outPath))!.AsObject());
            File.Delete(reqPath);
            File.Delete(outPath);
            return facts;
        }
        finally
        {
            try { Directory.Delete(root, recursive: true); } catch (IOException) { }
        }
    }
}

public sealed class Facts
{
    public JsonObject Root { get; }
    public Facts(JsonObject root) { Root = root; }

    public JsonObject Analysis => Root["analysis"]!.AsObject();
    public JsonObject File(string rel) => Root["files"]![rel]!.AsObject();

    public IEnumerable<JsonObject> All(string section) =>
        Root["files"]!.AsObject().SelectMany(f => f.Value![section] is JsonArray a ? a.Select(n => n!.AsObject()) : Enumerable.Empty<JsonObject>());

    public JsonObject Type(string id) => All("types").Single(t => S(t, "id") == id);
    public JsonObject Method(string id) => All("methods").Single(m => S(m, "id") == id);

    /// The single call named `name` made by `caller` (a method id, or null for file-level code).
    public JsonObject Call(string? caller, string name) => Calls(caller, name).Single();

    public List<JsonObject> Calls(string? caller, string name) =>
        All("calls").Where(c => S(c, "caller") == caller && S(c, "name") == name).ToList();

    public static string? S(JsonObject o, string key) => o[key] is JsonValue v ? v.GetValue<string>() : null;

    /// a JSON array of strings / nulls as a list (null when the key is absent)
    public static List<string?>? Strs(JsonObject o, string key) =>
        o[key] is JsonArray a ? a.Select(n => n is null ? null : n.GetValue<string>()).ToList() : null;

    public static bool Has(JsonObject o, string key) => o.ContainsKey(key);
}
