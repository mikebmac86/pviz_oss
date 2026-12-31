// SPDX-License-Identifier: AGPL-3.0-only
// PViz C# extractor (fork patch 0044, LANGUAGE-EXPANSION-01).
//
// usage: pviz-csharp-extract --request REQUEST.json --out FACTS.json
//   REQUEST.json: {"repo_root": abs path, "files": [repo-relative .cs paths], "options": {...}}
//   FACTS.json:   pviz.lang_facts@v1 (backend/pviz_engine/saas_analyzer/analyzer/structural)
//
// Safety: repository content is data. Project files (.csproj) are read with a DTD-free XML
// reader for their ProjectReference / PackageReference / AssemblyName items only; nothing is
// built, restored or evaluated (no MSBuild, no targets, no analyzers or source generators, no
// network). Semantic resolution uses Roslyn compilations of the repository sources against the
// helper's own trusted framework assemblies and the repository's other projects; symbols from
// packages that are not available stay unresolved and are counted, never guessed.
using System.Text;
using System.Text.Json;
using System.Xml;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

namespace PViz.CSharpExtract;

internal sealed record Project(string Dir, string Name, List<string> Files, List<string> ProjectRefs, int PackageRefs,
                               string[] ImplicitUsings, bool Web);

internal static class Program
{
    private const long MaxFileBytes = 4L * 1024 * 1024;   // larger .cs files are generated code: skipped as errors
    private const long MaxProjectFileBytes = 1L * 1024 * 1024;

    private static int Main(string[] args)
    {
        string? request = null, output = null;
        for (int i = 0; i + 1 < args.Length; i += 2)
        {
            if (args[i] == "--request") request = args[i + 1];
            else if (args[i] == "--out") output = args[i + 1];
        }
        if (request is null || output is null)
        {
            Console.Error.WriteLine("usage: pviz-csharp-extract --request REQUEST.json --out FACTS.json");
            return 2;
        }
        try
        {
            using var doc = JsonDocument.Parse(File.ReadAllBytes(request));
            var root = Path.GetFullPath(doc.RootElement.GetProperty("repo_root").GetString()!);
            var files = doc.RootElement.GetProperty("files").EnumerateArray().Select(e => e.GetString()!).ToList();
            var semantic = !(doc.RootElement.TryGetProperty("options", out var opt)
                             && opt.TryGetProperty("semantic", out var s) && s.ValueKind == JsonValueKind.False);
            // fork patch 0057: the runner retries a semantic run that ran out of heap before the per-file fallback
            // could apply (parsing, building compilations) in a fresh process, syntax-only, with this option set
            var limitReached = doc.RootElement.TryGetProperty("options", out var opt2)
                               && opt2.TryGetProperty("semantic_memory_limit_reached", out var l) && l.ValueKind == JsonValueKind.True;
            new Extractor(root, files, semantic, semanticMemoryLimitReached: limitReached).Run(output);
            return 0;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine($"pviz-csharp-extract failed: {e.GetType().Name}: {e.Message}");
            return 1;
        }
    }

    internal static bool UnderRoot(string root, string path)
    {
        var full = Path.GetFullPath(path);
        return full.StartsWith(root.TrimEnd('/') + "/", StringComparison.Ordinal);
    }

    // DTD processing off, no external resolution, size-bounded: project files are data only.
    internal static XmlDocument? ReadProjectXml(string path)
    {
        try
        {
            var info = new FileInfo(path);
            if (!info.Exists || info.Length > MaxProjectFileBytes) return null;
            var settings = new XmlReaderSettings { DtdProcessing = DtdProcessing.Prohibit, XmlResolver = null,
                                                   MaxCharactersInDocument = MaxProjectFileBytes };
            using var reader = XmlReader.Create(path, settings);
            var x = new XmlDocument { XmlResolver = null };
            x.Load(reader);
            return x;
        }
        catch (Exception) { return null; }
    }

    internal static long MaxSourceBytes => MaxFileBytes;
}

internal sealed class Extractor
{
    private readonly string _root;
    private readonly List<string> _files;
    private readonly bool _semantic;
    private readonly Dictionary<string, SyntaxTree> _trees = new(StringComparer.Ordinal);
    private readonly Dictionary<SyntaxTree, string> _relOf = new();
    private readonly HashSet<string> _unreadable = new(StringComparer.Ordinal);
    private int _unresolvedTypeRefs, _packageRefs, _projectRefs, _semanticFailedFiles;
    private CSharpParseOptions _parse = new(LanguageVersion.Latest, DocumentationMode.None);
    // Phase 4 audit G4: the conditional-compilation symbols the repository's project files define.
    private string[] _symbols = Array.Empty<string>();

    private static readonly SymbolDisplayFormat IdFormat = new(
        globalNamespaceStyle: SymbolDisplayGlobalNamespaceStyle.Omitted,
        typeQualificationStyle: SymbolDisplayTypeQualificationStyle.NameAndContainingTypesAndNamespaces,
        genericsOptions: SymbolDisplayGenericsOptions.IncludeTypeParameters,
        miscellaneousOptions: SymbolDisplayMiscellaneousOptions.ExpandNullable);

    public Extractor(string root, List<string> files, bool semantic, bool semanticMemoryLimitReached = false)
    {
        _root = root; _files = files; _semantic = semantic; _semanticOom = semanticMemoryLimitReached;
    }

    // Phase 4 audit G4. `#if FEATURE_X .. #else .. #endif`: with no symbol defined the parser keeps the
    // `#else` branch and drops the other, also when every project of the repository defines FEATURE_X
    // (`<DefineConstants>$(DefineConstants);FEATURE_X</DefineConstants>`): the code that is actually built
    // was not analysed, and its calls were in no count. The symbols are read from the project files as
    // data (the same DTD-free reader as the project discovery): every `DefineConstants` value of every
    // *.csproj / *.props / *.targets under the root, split on `;` and `,`; MSBuild expressions (`$(..)`)
    // and anything that is not an identifier are dropped. One set for the whole repository: a symbol some
    // project defines is treated as defined. DEBUG / TRACE and the target-framework symbols (NET8_0, ..)
    // are configuration, not source, and stay undefined.
    private string[] DiscoverPreprocessorSymbols()
    {
        var found = new SortedSet<string>(StringComparer.Ordinal);
        try
        {
            foreach (var pattern in new[] { "*.csproj", "*.props", "*.targets" })
            {
                int seen = 0;
                foreach (var path in Directory.EnumerateFiles(_root, pattern, new EnumerationOptions
                         { RecurseSubdirectories = true, IgnoreInaccessible = true, AttributesToSkip = FileAttributes.ReparsePoint }))
                {
                    if (++seen > 2000 || found.Count >= 500) break;
                    if (!Program.UnderRoot(_root, path)) continue;
                    var x = Program.ReadProjectXml(path);
                    if (x is null) continue;
                    foreach (XmlNode node in x.GetElementsByTagName("DefineConstants"))
                    {
                        foreach (var raw in (node.InnerText ?? "").Split(new[] { ';', ',' }, StringSplitOptions.RemoveEmptyEntries))
                        {
                            var s = raw.Trim();
                            if (s.Length is > 0 and <= 100
                                && System.Text.RegularExpressions.Regex.IsMatch(s, "^[A-Za-z_][A-Za-z0-9_]*$"))
                                found.Add(s);
                        }
                    }
                }
            }
        }
        catch (Exception) { }
        return found.Take(500).ToArray();
    }

    public void Run(string output)
    {
        _symbols = DiscoverPreprocessorSymbols();
        if (_symbols.Length > 0) _parse = _parse.WithPreprocessorSymbols(_symbols);
        foreach (var rel in _files)
        {
            var path = Path.Combine(_root, rel);
            try
            {
                if (!Program.UnderRoot(_root, path) || new FileInfo(path).Length > Program.MaxSourceBytes)
                { _unreadable.Add(rel); continue; }
                var text = Microsoft.CodeAnalysis.Text.SourceText.From(File.ReadAllText(path), Encoding.UTF8);
                var tree = CSharpSyntaxTree.ParseText(text, _parse, path: rel);
                _trees[rel] = tree;
                _relOf[tree] = rel;
            }
            catch (Exception) { _unreadable.Add(rel); }
        }
        var projects = DiscoverProjects();
        var compilations = _semantic ? BuildCompilations(projects) : new Dictionary<string, CSharpCompilation>();

        using var stream = File.Create(output);
        using var w = new Utf8JsonWriter(stream, new JsonWriterOptions { Indented = false });
        w.WriteStartObject();
        w.WriteString("schema", "pviz.lang_facts@v1");
        w.WriteString("language", "csharp");
        w.WriteStartObject("helper");
        w.WriteString("name", "pviz-csharp-extract");
        w.WriteString("version", "1.0.0");
        w.WriteString("roslyn", typeof(CSharpCompilation).Assembly.GetName().Version?.ToString() ?? "");
        w.WriteEndObject();
        w.WriteStartObject("files");
        foreach (var rel in _files)
        {
            w.WritePropertyName(rel);
            if (!_trees.TryGetValue(rel, out var tree))
            {
                w.WriteStartObject();
                w.WriteString("parse_status", "error");
                w.WriteString("error", "unreadable, outside the repository or larger than the source size limit");
                w.WriteEndObject();
                continue;
            }
            SemanticModel? model = null;
            var proj = ProjectOf(projects, rel);
            if (proj is not null && compilations.TryGetValue(proj.Dir, out var comp))
            {
                try { model = comp.GetSemanticModel(tree, ignoreAccessibility: true); }
                catch (Exception) { model = null; }
            }
            // each file is written to a buffer first, so a failure (including running out of the helper's
            // heap limit) never leaves a half-written record: the file is redone without a semantic model,
            // and once memory ran out the remaining files are analyzed syntax-only (counted, disclosed)
            byte[]? record = null;
            if (model is not null)
            {
                try { record = WriteFile(tree, rel, model); }
                catch (OutOfMemoryException)
                {
                    model = null; compilations.Clear(); _semanticOom = true;
                    GC.Collect(); GC.WaitForPendingFinalizers(); GC.Collect();
                }
                catch (Exception) { model = null; }
            }
            if (record is null)
            {
                if (_semantic) _semanticFailedFiles++;
                record = WriteFile(tree, rel, null);
            }
            w.WriteRawValue(record, skipInputValidation: true);
        }
        w.WriteEndObject();
        w.WriteStartObject("analysis");
        w.WriteString("mode", _semantic && compilations.Count > 0 ? "semantic" : "syntax");
        w.WriteNumber("projects", projects.Count);
        w.WriteNumber("project_references", _projectRefs);
        w.WriteNumber("package_references_not_available", _packageRefs);
        w.WriteNumber("unresolved_type_references", _unresolvedTypeRefs);
        w.WriteNumber("files_without_semantic_model", _semanticFailedFiles);
        w.WriteBoolean("semantic_memory_limit_reached", _semanticOom);
        w.WriteNumber("reference_assemblies", _referenceSets.netcore);
        w.WriteNumber("aspnetcore_reference_assemblies", _referenceSets.aspnetcore);
        w.WriteNumber("web_projects", projects.Count(p => p.Web));
        if (_symbols.Length > 0) w.WriteNumber("preprocessor_symbols_defined", _symbols.Length);
        w.WriteEndObject();
        w.WriteEndObject();
    }

    private bool _semanticOom;
    private (int netcore, int aspnetcore) _referenceSets;

    private byte[] WriteFile(SyntaxTree tree, string rel, SemanticModel? model)
    {
        using var ms = new MemoryStream();
        using (var fw = new Utf8JsonWriter(ms)) new FileWalker(this, tree, rel, model, fw).Write();
        return ms.ToArray();
    }

    internal void CountUnresolvedType() => _unresolvedTypeRefs++;
    internal bool IsRepositorySymbol(ISymbol s) =>
        s.Locations.Any(l => l.IsInSource && l.SourceTree is not null && _relOf.ContainsKey(l.SourceTree));
    internal string? RelOf(SyntaxTree? t) => t is not null && _relOf.TryGetValue(t, out var r) ? r : null;

    internal static string TypeId(INamedTypeSymbol t) => t.OriginalDefinition.ToDisplayString(IdFormat);

    internal static string MethodId(IMethodSymbol m)
    {
        m = (m.ReducedFrom ?? m).OriginalDefinition;
        if (m.MethodKind == MethodKind.LocalFunction || m.MethodKind == MethodKind.AnonymousFunction)
            return "";
        var owner = m.ContainingType is null ? "" : TypeId(m.ContainingType);
        var name = m.MethodKind switch
        {
            MethodKind.Constructor => "<init>",
            MethodKind.StaticConstructor => "<clinit>",
            _ => m.Name,
        };
        // overloads get their parameter types, so every declaration has its own id
        var overloaded = m.ContainingType is not null && m.ContainingType.GetMembers(m.Name).OfType<IMethodSymbol>().Count() > 1;
        if (overloaded)
            name += "(" + string.Join(",", m.Parameters.Select(p => p.Type.ToDisplayString(IdFormat))) + ")";
        return owner.Length > 0 ? owner + "." + name : name;
    }

    // ------------------------------------------------------------------ projects (data only)
    private List<Project> DiscoverProjects()
    {
        var projects = new List<Project>();
        var csprojs = new List<string>();
        try
        {
            foreach (var p in Directory.EnumerateFiles(_root, "*.csproj", new EnumerationOptions
                     { RecurseSubdirectories = true, IgnoreInaccessible = true, AttributesToSkip = FileAttributes.ReparsePoint }))
            {
                if (Program.UnderRoot(_root, p)) csprojs.Add(p);
                if (csprojs.Count >= 2000) break;
            }
        }
        catch (Exception) { }
        foreach (var cp in csprojs.OrderBy(x => x, StringComparer.Ordinal))
        {
            var dir = Path.GetDirectoryName(cp)!;
            var refs = new List<string>();
            int pkgs = 0;
            string name = Path.GetFileNameWithoutExtension(cp);
            string[] implicitUsings = Array.Empty<string>();
            bool web = false;
            var x = Program.ReadProjectXml(cp);
            if (x is not null)
            {
                var sdkAttr = x.DocumentElement?.GetAttribute("Sdk") ?? "";
                web = sdkAttr.StartsWith("Microsoft.NET.Sdk.Web", StringComparison.Ordinal)
                      || x.GetElementsByTagName("FrameworkReference").Cast<XmlNode>()
                          .Any(n => n.Attributes?["Include"]?.Value == "Microsoft.AspNetCore.App");
                // <ImplicitUsings>enable</ImplicitUsings>: the SDK's documented global usings (data only). Fork patch 0109
                // (CALLGRAPH-02): evaluated as MSBuild does, Directory.Build.props < project file < Directory.Build.targets,
                // so a repository that turns it on once for all projects (Serilog, Humanizer) gets `System` etc. too.
                var iuValue = EvaluatedProperty(dir, "ImplicitUsings", x);
                if (iuValue is "enable" or "true")
                {
                    var sdk = x.DocumentElement?.GetAttribute("Sdk") ?? "";
                    implicitUsings = ImplicitUsingsFor(sdk).Concat(UsingItems(dir, x)).Distinct(StringComparer.Ordinal).ToArray();
                }
                foreach (XmlNode n in x.GetElementsByTagName("ProjectReference"))
                {
                    var inc = n.Attributes?["Include"]?.Value;
                    if (string.IsNullOrEmpty(inc)) continue;
                    var target = Path.GetFullPath(Path.Combine(dir, inc.Replace('\\', '/')));
                    if (Program.UnderRoot(_root, target)) refs.Add(Path.GetDirectoryName(target)!);
                }
                pkgs = x.GetElementsByTagName("PackageReference").Count;
                var an = x.GetElementsByTagName("AssemblyName");
                if (an.Count > 0 && !string.IsNullOrWhiteSpace(an[0]!.InnerText)) name = an[0]!.InnerText.Trim();
            }
            projects.Add(new Project(dir, name, new List<string>(), refs, pkgs, implicitUsings, web));
        }
        // each source file belongs to the nearest enclosing project directory
        var byDepth = projects.OrderByDescending(p => p.Dir.Length).ToList();
        var orphan = new Project(_root, "<repository>", new List<string>(), new List<string>(), 0, Array.Empty<string>(), false);
        foreach (var rel in _trees.Keys)
        {
            var full = Path.Combine(_root, rel);
            var p = byDepth.FirstOrDefault(pr => full.StartsWith(pr.Dir.TrimEnd('/') + "/", StringComparison.Ordinal));
            (p ?? orphan).Files.Add(rel);
        }
        projects = projects.Where(p => p.Files.Count > 0).ToList();
        if (orphan.Files.Count > 0) projects.Add(orphan);
        _projectRefs = projects.Sum(p => p.ProjectRefs.Count);
        _packageRefs = projects.Sum(p => p.PackageRefs);
        return projects;
    }

    // Fork patch 0109 (CALLGRAPH-02). Unconditional PropertyGroups only (the build configuration is unknown); the last
    // assignment in a file wins. Directory.Build.props/.targets are looked up from the project directory up to the
    // repository root: the nearest file that sets the property decides (a chained parent import is approximated the same way).
    private static string? LastUnconditional(XmlDocument x, string tag)
    {
        string? value = null;
        foreach (XmlNode pg in x.GetElementsByTagName("PropertyGroup"))
        {
            if (pg.Attributes?["Condition"] is not null) continue;
            foreach (XmlNode n in pg.ChildNodes)
                if (n.NodeType == XmlNodeType.Element && n.Name == tag && n.Attributes?["Condition"] is null)
                    value = n.InnerText.Trim();
        }
        return value;
    }

    private string? InheritedProperty(string dir, string file, string tag)
    {
        var root = Path.GetFullPath(_root).TrimEnd('/');
        var d = Path.GetFullPath(dir).TrimEnd('/');
        for (int i = 0; i < 64; i++)
        {
            var f = Path.Combine(d, file);
            if (Program.UnderRoot(_root, f) && Program.ReadProjectXml(f) is { } px && LastUnconditional(px, tag) is { } v) return v;
            if (d == root) break;
            var parent = Path.GetDirectoryName(d);
            if (string.IsNullOrEmpty(parent)) break;
            d = parent.TrimEnd('/');
        }
        return null;
    }

    private string? EvaluatedProperty(string dir, string tag, XmlDocument projectXml)
    {
        var value = InheritedProperty(dir, "Directory.Build.props", tag);
        var own = LastUnconditional(projectXml, tag);
        if (own is null && projectXml.GetElementsByTagName(tag) is { Count: > 0 } any) own = any[0]!.InnerText.Trim();
        value = own ?? value;
        return InheritedProperty(dir, "Directory.Build.targets", tag) ?? value;
    }

    // <Using Include="Ns" /> / Static="true" / Alias="A": global usings the SDK adds when ImplicitUsings is on.
    // Encoded for BuildCompilations: "Ns", "static Ns", "A=Ns".
    private IEnumerable<string> UsingItems(string dir, XmlDocument projectXml)
    {
        var docs = new List<XmlDocument> { projectXml };
        var root = Path.GetFullPath(_root).TrimEnd('/');
        var d = Path.GetFullPath(dir).TrimEnd('/');
        for (int i = 0; i < 64; i++)
        {
            var f = Path.Combine(d, "Directory.Build.props");
            if (Program.UnderRoot(_root, f) && Program.ReadProjectXml(f) is { } px) { docs.Add(px); break; }
            if (d == root) break;
            var parent = Path.GetDirectoryName(d);
            if (string.IsNullOrEmpty(parent)) break;
            d = parent.TrimEnd('/');
        }
        foreach (var doc in docs)
            foreach (XmlNode n in doc.GetElementsByTagName("Using"))
            {
                var inc = n.Attributes?["Include"]?.Value?.Trim();
                if (string.IsNullOrEmpty(inc) || inc.Contains(';') || inc.Contains('$')) continue;
                var alias = n.Attributes?["Alias"]?.Value?.Trim();
                if (!string.IsNullOrEmpty(alias)) yield return alias + "=" + inc;
                else if (n.Attributes?["Static"]?.Value?.Trim().ToLowerInvariant() is "true") yield return "static " + inc;
                else yield return inc;
            }
    }

    private static string GlobalUsingLine(string u) =>
        u.StartsWith("static ", StringComparison.Ordinal) ? $"global using static global::{u[7..]};\n"
        : u.Contains('=') ? $"global using {u[..u.IndexOf('=')]} = global::{u[(u.IndexOf('=') + 1)..]};\n"
        : $"global using global::{u};\n";

    private static string[] ImplicitUsingsFor(string sdk)
    {
        var common = new[] { "System", "System.Collections.Generic", "System.IO", "System.Linq", "System.Net.Http",
                             "System.Threading", "System.Threading.Tasks" };
        if (sdk.StartsWith("Microsoft.NET.Sdk.Web", StringComparison.Ordinal))
            return common.Concat(new[] { "System.Net.Http.Json", "Microsoft.AspNetCore.Builder", "Microsoft.AspNetCore.Hosting",
                "Microsoft.AspNetCore.Http", "Microsoft.AspNetCore.Routing", "Microsoft.Extensions.Configuration",
                "Microsoft.Extensions.DependencyInjection", "Microsoft.Extensions.Hosting", "Microsoft.Extensions.Logging" }).ToArray();
        if (sdk.StartsWith("Microsoft.NET.Sdk.Worker", StringComparison.Ordinal))
            return common.Concat(new[] { "Microsoft.Extensions.Configuration", "Microsoft.Extensions.DependencyInjection",
                "Microsoft.Extensions.Hosting", "Microsoft.Extensions.Logging" }).ToArray();
        return common;
    }

    private static Project? ProjectOf(List<Project> projects, string rel) =>
        projects.FirstOrDefault(p => p.Files.Contains(rel));

    private Dictionary<string, CSharpCompilation> BuildCompilations(List<Project> projects)
    {
        // Trusted reference assemblies shipped with the helper (copied from the SDK's targeting packs in the
        // image build stage): refs/netcore for every project, refs/aspnetcore for web projects. Without them
        // (development builds) the helper's own runtime assemblies are used.
        var refRoot = Path.Combine(AppContext.BaseDirectory, "refs");
        List<MetadataReference> Load(string sub) => Directory.Exists(Path.Combine(refRoot, sub))
            ? Directory.EnumerateFiles(Path.Combine(refRoot, sub), "*.dll").OrderBy(f => f, StringComparer.Ordinal)
                .Select(f => (MetadataReference)MetadataReference.CreateFromFile(f)).ToList()
            : new List<MetadataReference>();
        var tpa = Load("netcore");
        if (tpa.Count == 0)
            tpa = (AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES") as string ?? "")
                .Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries)
                .Where(p => Path.GetFileName(p).StartsWith("System.", StringComparison.Ordinal)
                            || Path.GetFileName(p) is "mscorlib.dll" or "netstandard.dll" or "Microsoft.CSharp.dll"
                            || Path.GetFileName(p).StartsWith("Microsoft.Win32.", StringComparison.Ordinal))
                .Select(p => (MetadataReference)MetadataReference.CreateFromFile(p))
                .ToList();
        var aspnet = Load("aspnetcore");
        _referenceSets = (tpa.Count, aspnet.Count);
        var byDir = projects.ToDictionary(p => p.Dir, StringComparer.Ordinal);
        var result = new Dictionary<string, CSharpCompilation>(StringComparer.Ordinal);
        var visiting = new HashSet<string>(StringComparer.Ordinal);
        var options = new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, concurrentBuild: false,
            nullableContextOptions: NullableContextOptions.Disable, allowUnsafe: true);

        // fork patch 0056: the ASP.NET Core shared framework flows through ProjectReferences, as in MSBuild
        // (a library with <FrameworkReference Include="Microsoft.AspNetCore.App" /> gives it to its referrers)
        var webMemo = new Dictionary<string, bool>(StringComparer.Ordinal);
        bool IsWeb(Project p, HashSet<string> path)
        {
            if (webMemo.TryGetValue(p.Dir, out var known)) return known;
            if (!path.Add(p.Dir)) return false;   // reference cycle
            var web = p.Web || p.ProjectRefs.Any(r => byDir.TryGetValue(r, out var rp) && IsWeb(rp, path));
            path.Remove(p.Dir);
            webMemo[p.Dir] = web;
            return web;
        }

        CSharpCompilation? Build(Project p)
        {
            if (result.TryGetValue(p.Dir, out var done)) return done;
            if (!visiting.Add(p.Dir)) return null;   // reference cycle: that edge is ignored
            var refs = new List<MetadataReference>(tpa);
            if (IsWeb(p, new HashSet<string>(StringComparer.Ordinal))) refs.AddRange(aspnet);
            foreach (var r in p.ProjectRefs.Distinct(StringComparer.Ordinal))
                if (byDir.TryGetValue(r, out var rp) && Build(rp) is { } rc) refs.Add(rc.ToMetadataReference());
            var trees = p.Files.Select(f => _trees[f]).ToList();
            if (p.ImplicitUsings.Length > 0)   // synthetic, not a repository file (never reported)
                trees.Add(CSharpSyntaxTree.ParseText(string.Concat(p.ImplicitUsings.Select(GlobalUsingLine)),
                                                     _parse, path: "<implicit-usings>"));
            var comp = CSharpCompilation.Create(p.Name + "#" + result.Count, trees, refs, options);
            visiting.Remove(p.Dir);
            result[p.Dir] = comp;
            return comp;
        }
        foreach (var p in projects) Build(p);
        return result;
    }
}

internal sealed class FileWalker
{
    private readonly Extractor _x;
    private readonly SyntaxTree _tree;
    private readonly string _rel;
    private readonly SemanticModel? _m;
    private readonly Utf8JsonWriter _w;
    private readonly Dictionary<string, int> _refs = new(StringComparer.Ordinal);

    public FileWalker(Extractor x, SyntaxTree tree, string rel, SemanticModel? model, Utf8JsonWriter w)
    {
        _x = x; _tree = tree; _rel = rel; _m = model; _w = w;
    }

    private static int Line(SyntaxNode n) => n.GetLocation().GetLineSpan().StartLinePosition.Line + 1;
    private static int EndLine(SyntaxNode n) => n.GetLocation().GetLineSpan().EndLinePosition.Line + 1;

    private ISymbol? Sym(SyntaxNode n)
    {
        if (_m is null) return null;
        try { return _m.GetSymbolInfo(n).Symbol; } catch (Exception) { return null; }
    }

    private ISymbol? Decl(SyntaxNode n)
    {
        if (_m is null) return null;
        try { return _m.GetDeclaredSymbol(n); } catch (Exception) { return null; }
    }

    private static readonly System.Text.RegularExpressions.Regex DisabledDeclaration = new(
        @"\b(?:class|struct|interface|enum|record|delegate)\s+(?:class\s+|struct\s+)?(?<t>[A-Za-z_][A-Za-z0-9_]*)"
        + @"|(?<w>[A-Za-z_][A-Za-z0-9_]*|>|\]|\?)\s+(?<m>[A-Za-z_][A-Za-z0-9_]*)\s*(?:<[^<>;(){}]*>)?\s*\(",
        System.Text.RegularExpressions.RegexOptions.CultureInvariant);

    // words that precede a call or an expression, never the type of a declaration
    private static readonly HashSet<string> NotATypeToken = new(StringComparer.Ordinal)
    {
        "return", "new", "await", "throw", "else", "yield", "in", "is", "as", "case", "when", "and", "or", "not", "typeof",
        "nameof", "default", "sizeof", "using", "lock", "if", "while", "for", "foreach", "switch", "catch", "fixed",
        "checked", "unchecked", "do", "out", "ref", "params", "this", "base", "goto", "stackalloc",
    };

    public void Write()
    {
        var root = _tree.GetCompilationUnitRoot();
        var hasErrors = _tree.GetDiagnostics().Any(d => d.Severity == DiagnosticSeverity.Error);
        _w.WriteStartObject();
        _w.WriteString("parse_status", hasErrors ? "recovered" : "ok");
        var ns = root.DescendantNodes().OfType<BaseNamespaceDeclarationSyntax>().FirstOrDefault();
        if (ns is not null) _w.WriteString("namespace", ns.Name.ToString());
        else _w.WriteNull("namespace");
        // fork patch 0054: a file with top-level statements (the program's entry point), from the syntax tree
        if (root.Members.OfType<GlobalStatementSyntax>().Any()) _w.WriteBoolean("top_level_statements", true);

        // fork patch 0111 (CALLGRAPH-02): names DECLARED inside preprocessor-disabled text (`#if NET6_0_OR_GREATER` with no such
        // symbol defined): `class|struct|interface|enum|record|delegate Name` and `<type> Name(`. The compilation does not
        // see those declarations; keeping their names makes "no class declares this name" a statement about the whole source
        // text. `new Name(`, `return Name(` and member calls are not declarations and are not kept.
        var inactive = new SortedSet<string>(StringComparer.Ordinal);
        foreach (var tr in root.DescendantTrivia(descendIntoTrivia: false))
        {
            if (!tr.IsKind(SyntaxKind.DisabledTextTrivia)) continue;
            foreach (System.Text.RegularExpressions.Match im in DisabledDeclaration.Matches(tr.ToString()))
            {
                var t = im.Groups["t"];
                if (t.Success) { inactive.Add(t.Value); continue; }
                if (!NotATypeToken.Contains(im.Groups["w"].Value)) inactive.Add(im.Groups["m"].Value);
                if (inactive.Count >= 20000) break;
            }
        }
        if (inactive.Count > 0)
        {
            _w.WriteStartArray("inactive_names");
            foreach (var s in inactive) _w.WriteStringValue(s);
            _w.WriteEndArray();
        }

        // imports
        _w.WriteStartArray("imports");
        foreach (var u in root.DescendantNodes(n => n is CompilationUnitSyntax or BaseNamespaceDeclarationSyntax)
                     .OfType<UsingDirectiveSyntax>())
        {
            if (u.Name is null) continue;
            _w.WriteStartObject();
            _w.WriteString("name", u.Name.ToString());
            if (u.Alias is not null) _w.WriteString("alias", u.Alias.Name.Identifier.Text); else _w.WriteNull("alias");
            var kind = u.StaticKeyword.IsKind(SyntaxKind.StaticKeyword) ? "using_static"
                     : u.Alias is not null ? "using_alias" : "using";
            if (u.GlobalKeyword.IsKind(SyntaxKind.GlobalKeyword)) kind = "global_" + kind;
            _w.WriteString("kind", kind);
            _w.WriteNumber("line", Line(u));
            var target = Sym(u.Name) as INamedTypeSymbol;
            if (target is not null && _x.IsRepositorySymbol(target)) _w.WriteString("target", Extractor.TypeId(target));
            else _w.WriteNull("target");
            _w.WriteEndObject();
        }
        _w.WriteEndArray();

        // types
        var types = root.DescendantNodes().OfType<BaseTypeDeclarationSyntax>().ToList();
        _w.WriteStartArray("types");
        foreach (var t in types) WriteType(t);
        foreach (var d in root.DescendantNodes().OfType<DelegateDeclarationSyntax>()) { /* delegates: types without members */ }
        _w.WriteEndArray();

        // methods and calls
        var members = root.DescendantNodes().OfType<BaseMethodDeclarationSyntax>()
            .Where(m => m.Parent is TypeDeclarationSyntax).ToList();
        _w.WriteStartArray("methods");
        var ids = new Dictionary<BaseMethodDeclarationSyntax, string>();
        foreach (var md in members)
        {
            var id = MemberId(md);
            if (id is null) continue;
            ids[md] = id;
            WriteMethod(md, id);
        }
        // fork patch 0052: primary constructors (records; C# 12 classes and structs) are declarations too
        foreach (var td in root.DescendantNodes().OfType<TypeDeclarationSyntax>().Where(t => t.ParameterList is not null))
            WritePrimaryConstructor(td);
        // top-level statements: one synthetic entry point function
        var globals = root.Members.OfType<GlobalStatementSyntax>().ToList();
        _w.WriteEndArray();

        _w.WriteStartArray("calls");
        foreach (var md in members)
            if (ids.TryGetValue(md, out var id)) WriteCalls(md, id);
        foreach (var g in globals) WriteCalls(g, null);
        // property / field initializers and accessors: attributed to the file body
        foreach (var p in root.DescendantNodes().OfType<BasePropertyDeclarationSyntax>()) WriteCalls(p, null);
        foreach (var f in root.DescendantNodes().OfType<FieldDeclarationSyntax>()) WriteCalls(f, null);
        _w.WriteEndArray();

        WriteBaseAddresses(root);
        CollectReferences(root);
        _w.WriteStartArray("references");
        foreach (var (id, line) in _refs.OrderBy(kv => kv.Key, StringComparer.Ordinal))
        {
            _w.WriteStartObject();
            _w.WriteString("id", id);
            _w.WriteNumber("line", line);
            _w.WriteEndObject();
        }
        _w.WriteEndArray();
        _w.WriteEndObject();
    }

    private static string FallbackTypeId(BaseTypeDeclarationSyntax t)
    {
        var parts = new List<string> { t.Identifier.Text };
        for (var p = t.Parent; p is not null; p = p.Parent)
        {
            if (p is BaseTypeDeclarationSyntax bt) parts.Insert(0, bt.Identifier.Text);
            else if (p is BaseNamespaceDeclarationSyntax ns) parts.Insert(0, ns.Name.ToString());
        }
        return string.Join(".", parts);
    }

    private string TypeIdOf(BaseTypeDeclarationSyntax t) =>
        Decl(t) is INamedTypeSymbol s ? Extractor.TypeId(s) : FallbackTypeId(t);

    private void WriteType(BaseTypeDeclarationSyntax t)
    {
        var kind = t switch
        {
            InterfaceDeclarationSyntax => "interface",
            StructDeclarationSyntax => "struct",
            EnumDeclarationSyntax => "enum",
            RecordDeclarationSyntax => "record",
            _ => "class",
        };
        _w.WriteStartObject();
        _w.WriteString("id", TypeIdOf(t));
        _w.WriteString("name", t.Identifier.Text);
        _w.WriteString("kind", kind);
        _w.WriteNumber("line", Line(t));
        _w.WriteNumber("end_line", EndLine(t));
        _w.WriteBoolean("partial", t.Modifiers.Any(m => m.IsKind(SyntaxKind.PartialKeyword)));
        _w.WriteStartArray("bases");
        if (t.BaseList is not null)
        {
            bool first = true;
            foreach (var b in t.BaseList.Types)
            {
                var bs = _m is null ? null : SafeType(b.Type);
                string relation;
                if (kind == "interface") relation = "extends";
                else if (bs is not null && bs.TypeKind != TypeKind.Error)
                    relation = bs.TypeKind == TypeKind.Interface ? "implements" : "extends";
                // unresolved (no model, or an error type): only the first base of a class or record can be its
                // base class. An error type used to take the branch above and be "extends" in any position.
                else relation = first && kind is "class" or "record" ? "extends" : "implements";
                first = false;
                _w.WriteStartObject();
                _w.WriteString("name", b.Type.ToString());
                _w.WriteString("relation", relation);
                if (bs is null || bs.TypeKind == TypeKind.Error)
                {
                    if (bs is not null) _x.CountUnresolvedType();
                    _w.WriteNull("id");
                    _w.WriteString("status", "UNRESOLVED");
                }
                else
                {
                    _w.WriteString("id", Extractor.TypeId(bs));
                    _w.WriteString("status", _x.IsRepositorySymbol(bs) ? "RESOLVED" : "EXTERNAL");
                }
                _w.WriteEndObject();
            }
        }
        _w.WriteEndArray();
        WriteAttributes(t.AttributeLists);
        _w.WriteEndObject();
    }

    private INamedTypeSymbol? SafeType(TypeSyntax ts)
    {
        try { return _m!.GetTypeInfo(ts).Type as INamedTypeSymbol; } catch (Exception) { return null; }
    }

    private void WriteAttributes(SyntaxList<AttributeListSyntax> lists)
    {
        _w.WriteStartArray("attributes");
        foreach (var a in lists.SelectMany(l => l.Attributes))
        {
            _w.WriteStartObject();
            var name = a.Name.ToString();
            if (Sym(a) is IMethodSymbol ctor && ctor.ContainingType is not null) name = Extractor.TypeId(ctor.ContainingType);
            _w.WriteString("name", name);
            _w.WriteStartArray("args");
            foreach (var arg in (a.ArgumentList?.Arguments ?? default).Take(8))
            {
                var text = arg.ToString();
                _w.WriteStringValue(text.Length > 200 ? text[..200] : text);
            }
            _w.WriteEndArray();
            _w.WriteNumber("line", Line(a));
            _w.WriteEndObject();
        }
        _w.WriteEndArray();
    }

    private string? MemberId(BaseMethodDeclarationSyntax md)
    {
        if (Decl(md) is IMethodSymbol s)
        {
            var id = Extractor.MethodId(s);
            return id.Length > 0 ? id : null;
        }
        // syntax fallback (no semantic model): owner + name (+ arity, to keep overloads apart)
        if (md.Parent is not BaseTypeDeclarationSyntax owner) return null;
        var name = md switch
        {
            MethodDeclarationSyntax m => m.Identifier.Text,
            ConstructorDeclarationSyntax c => CtorName(c),
            DestructorDeclarationSyntax => "Finalize",      // the destructor's metadata name, as in semantic mode
            _ => null,                                      // operators: no metadata name without the model
        };
        if (name is null) return null;
        // overloads as in semantic mode (Extractor.MethodId): same-named members, so the static constructor is
        // not an overload of an instance constructor (it was, and the instance constructor's id got a parameter
        // list here but not in semantic mode)
        var siblings = owner.ChildNodes().OfType<BaseMethodDeclarationSyntax>()
            .Count(o => o switch { MethodDeclarationSyntax m => m.Identifier.Text == name,
                                   ConstructorDeclarationSyntax c => CtorName(c) == name, _ => false });
        if (siblings > 1) name += "(" + string.Join(",", md.ParameterList.Parameters.Select(p => SyntaxTypeId(p.Type))) + ")";
        return FallbackTypeId(owner) + "." + name;
    }

    private static string CtorName(ConstructorDeclarationSyntax c) =>
        c.Modifiers.Any(x => x.IsKind(SyntaxKind.StaticKeyword)) ? "<clinit>" : "<init>";

    // C#'s keyword types as semantic mode writes them (IdFormat: namespace-qualified, Nullable<T> expanded), so an
    // overload's syntax-mode id matches its semantic one wherever the parameter types are keywords. A named type
    // (List<string>, Order) cannot be qualified without the model and keeps its source text.
    private static readonly Dictionary<string, string> KeywordTypes = new()
    {
        ["bool"] = "System.Boolean", ["byte"] = "System.Byte", ["sbyte"] = "System.SByte", ["char"] = "System.Char",
        ["short"] = "System.Int16", ["ushort"] = "System.UInt16", ["int"] = "System.Int32", ["uint"] = "System.UInt32",
        ["long"] = "System.Int64", ["ulong"] = "System.UInt64", ["nint"] = "System.IntPtr", ["nuint"] = "System.UIntPtr",
        ["float"] = "System.Single", ["double"] = "System.Double", ["decimal"] = "System.Decimal",
        ["string"] = "System.String", ["object"] = "System.Object",
    };

    private static string SyntaxTypeId(TypeSyntax? t) => t switch
    {
        null => "",
        PredefinedTypeSyntax p => KeywordTypes.TryGetValue(p.Keyword.Text, out var s) ? s : p.ToString(),
        NullableTypeSyntax { ElementType: PredefinedTypeSyntax p } n =>
            p.Keyword.Text is "string" or "object" ? SyntaxTypeId(p)                 // a reference type's annotation
                                                    : "System.Nullable<" + SyntaxTypeId(p) + ">",
        ArrayTypeSyntax a when a.ElementType is PredefinedTypeSyntax =>
            SyntaxTypeId(a.ElementType) + string.Concat(a.RankSpecifiers.Select(r => r.ToString())),
        _ => t.ToString(),
    };

    private void WriteMethod(BaseMethodDeclarationSyntax md, string id)
    {
        var owner = md.Parent is BaseTypeDeclarationSyntax o ? TypeIdOf(o) : null;
        _w.WriteStartObject();
        _w.WriteString("id", id);
        // every non-method member used to be named "<init>": destructors, operators and the static constructor
        _w.WriteString("name", md switch
        {
            MethodDeclarationSyntax m => m.Identifier.Text,
            ConstructorDeclarationSyntax c => CtorName(c),
            // the metadata name (op_Addition, op_Implicit, Finalize); without a model an operator has no id and
            // is not written (MemberId), so only the destructor needs a syntax answer
            _ => Decl(md)?.Name ?? (md is DestructorDeclarationSyntax ? "Finalize" : "operator"),
        });
        if (owner is not null) _w.WriteString("owner", owner); else _w.WriteNull("owner");
        _w.WriteString("kind", md is ConstructorDeclarationSyntax ? "constructor" : "method");
        _w.WriteNumber("line", Line(md));
        _w.WriteNumber("end_line", EndLine(md));
        _w.WriteBoolean("static", md.Modifiers.Any(m => m.IsKind(SyntaxKind.StaticKeyword)));
        var vis = Visibility(md.Modifiers);
        if (vis is not null) _w.WriteString("visibility", vis); else _w.WriteNull("visibility");
        if (md is MethodDeclarationSyntax mds && mds.ParameterList.Parameters.FirstOrDefault()?.Modifiers
                .Any(m => m.IsKind(SyntaxKind.ThisKeyword)) == true)
            _w.WriteBoolean("extension", true);
        WriteAttributes(md.AttributeLists);
        _w.WriteEndObject();
    }

    // The declared accessibility, combined forms included: the first keyword alone made `protected internal`
    // "protected" and `private protected` "private".
    private static string? Visibility(SyntaxTokenList mods)
    {
        bool Has(SyntaxKind k) => mods.Any(m => m.IsKind(k));
        if (Has(SyntaxKind.PublicKeyword)) return "public";
        bool prot = Has(SyntaxKind.ProtectedKeyword), intl = Has(SyntaxKind.InternalKeyword), priv = Has(SyntaxKind.PrivateKeyword);
        if (prot && intl) return "protected internal";
        if (priv && prot) return "private protected";
        return prot ? "protected" : intl ? "internal" : priv ? "private" : null;
    }

    private void WritePrimaryConstructor(TypeDeclarationSyntax td)
    {
        if (Decl(td) is not INamedTypeSymbol nt) return;
        var pc = nt.InstanceConstructors.FirstOrDefault(c => !c.IsImplicitlyDeclared && c.DeclaringSyntaxReferences
            .Any(r => r.SyntaxTree == td.SyntaxTree && r.Span == td.Span));
        if (pc is null) return;
        var id = Extractor.MethodId(pc);
        if (id.Length == 0) return;
        _w.WriteStartObject();
        _w.WriteString("id", id);
        _w.WriteString("name", "<init>");
        _w.WriteString("owner", TypeIdOf(td));
        _w.WriteString("kind", "constructor");
        _w.WriteNumber("line", Line(td));
        _w.WriteNumber("end_line", Line(td));
        _w.WriteBoolean("static", false);
        _w.WriteString("visibility", "public");
        _w.WriteBoolean("primary", true);
        _w.WriteStartArray("attributes");
        _w.WriteEndArray();
        _w.WriteEndObject();
    }

    private void WriteCalls(SyntaxNode scope, string? caller)
    {
        foreach (var node in scope.DescendantNodes())
        {
            ExpressionSyntax? target = null;
            string name;
            string receiverKind = "none";
            string? receiver = null;
            bool methodGroup = false;
            switch (node)
            {
                case InvocationExpressionSyntax inv:
                    target = inv.Expression;
                    switch (inv.Expression)
                    {
                        case MemberAccessExpressionSyntax ma:
                            name = ma.Name.Identifier.Text;
                            receiver = ma.Expression.ToString();
                            receiverKind = ma.Expression switch
                            {
                                ThisExpressionSyntax => "this",
                                BaseExpressionSyntax => "parent",
                                _ => "expression",
                            };
                            break;
                        case MemberBindingExpressionSyntax mb:   // a?.M()
                            name = mb.Name.Identifier.Text;
                            receiverKind = "expression";
                            break;
                        case SimpleNameSyntax sn:
                            name = sn.Identifier.Text;
                            receiverKind = "this";              // unqualified: own member, static import or local function
                            break;
                        default:
                            name = inv.Expression.ToString();
                            if (name.Length > 80) name = name[..80];
                            receiverKind = "expression";
                            break;
                    }
                    break;
                case BaseObjectCreationExpressionSyntax oc:
                    target = oc;
                    name = oc is ObjectCreationExpressionSyntax o ? o.Type.ToString() : "new()";
                    receiverKind = "new";
                    break;
                default:
                    // Recorded gap (method groups): a method used as a value (`Func<int,int> f = Util.Twice;`,
                    // `xs.Select(Local)`, `Changed += OnChanged;`, `new Thread(Work)`) named no call site, so a
                    // method used only that way had no caller. It is one, marked "reference".
                    if (!TryMethodGroup(node, out name, out receiver, out receiverKind)) continue;
                    methodGroup = true;
                    break;
            }
            if (name == "nameof") continue;
            ISymbol? sym = null;
            var candidates = new ImmutableArrayView(default);
            if (_m is not null)
            {
                try
                {
                    var info = _m.GetSymbolInfo(node);
                    sym = info.Symbol;
                    candidates = new ImmutableArrayView(info.CandidateSymbols);
                }
                catch (Exception) { }
            }
            // fork patch 0052: an implicitly declared constructor of a repository type has no declaration;
            // the structural model reports it as the language's implicit constructor
            bool implicitCtor = sym is IMethodSymbol { MethodKind: MethodKind.Constructor, IsImplicitlyDeclared: true } ic
                                && ic.ContainingType is not null && _x.IsRepositorySymbol(ic.ContainingType);
            if (implicitCtor) name = "<init>";
            _w.WriteStartObject();
            WriteFrameworkArgs(node, name);
            WriteGroupContext(node, name);
            if (caller is not null) _w.WriteString("caller", caller); else _w.WriteNull("caller");
            _w.WriteString("name", name.Length > 120 ? name[..120] : name);
            _w.WriteNumber("line", Line(node));
            if (methodGroup) _w.WriteBoolean("reference", true);
            if (receiver is not null) _w.WriteString("receiver", receiver.Length > 120 ? receiver[..120] : receiver);
            if (implicitCtor)
            {
                _w.WriteString("receiver_kind", "new");
                _w.WriteString("receiver_type", Extractor.TypeId(((IMethodSymbol)sym!).ContainingType));
                _w.WriteEndObject();
                continue;
            }
            if (sym is IMethodSymbol ms)
            {
                var id = Extractor.MethodId(ms);
                var isLocal = ms.MethodKind is MethodKind.LocalFunction or MethodKind.AnonymousFunction
                              or MethodKind.DelegateInvoke;
                if (!isLocal && id.Length > 0 && _x.IsRepositorySymbol(ms.ReducedFrom ?? ms))
                {
                    _w.WriteString("receiver_kind", ms.IsStatic && receiverKind == "expression" ? "class" : receiverKind);
                    _w.WriteString("target", id);
                }
                else if (isLocal)
                {
                    _w.WriteString("receiver_kind", "variable");     // local function / delegate: not a declaration
                    // a local function is declared in the repository (inside the caller): the compiler bound this call to it
                    if (ms.MethodKind == MethodKind.LocalFunction) _w.WriteString("hint", "local_function");
                    // accuracy overhaul (DYNAMIC): a delegate held by a parameter / field / property / event runs whatever
                    // the caller or a subscriber supplied; a local may hold a lambda (known code) and is left alone
                    var source = ms.MethodKind == MethodKind.DelegateInvoke ? DelegateSource(node) : null;
                    if (source is not null)
                    {
                        _w.WriteString("hint", "dynamic");
                        _w.WriteString("dynamic_kind", source);
                    }
                }
                else
                {
                    _w.WriteString("receiver_kind", receiverKind);
                    var owner = ms.ContainingType is null ? "" : Extractor.TypeId(ms.ContainingType) + ".";
                    _w.WriteString("external", owner + (ms.MethodKind == MethodKind.Constructor ? "<init>" : ms.Name));
                }
            }
            else
            {
                _w.WriteString("receiver_kind", receiverKind);
                var all = candidates.Items.OfType<IMethodSymbol>().ToList();
                var repoCands = all.Where(c => _x.IsRepositorySymbol(c.ReducedFrom ?? c)).Select(Extractor.MethodId)
                    .Where(i => i.Length > 0).Distinct().ToList();
                var extNames = all.Where(c => !_x.IsRepositorySymbol(c.ReducedFrom ?? c))
                    .Select(c => (c.ContainingType is null ? "" : Extractor.TypeId(c.ContainingType) + ".") + c.Name)
                    .Distinct().ToList();
                if (repoCands.Count > 0)
                {
                    _w.WriteStartArray("candidates");
                    foreach (var c in repoCands.Take(16)) _w.WriteStringValue(c);
                    _w.WriteEndArray();
                }
                else if (extNames.Count == 1)
                {
                    // overload resolution failed (e.g. an argument of a missing type), but every candidate is the
                    // same external method: the target is that method, outside the repository
                    _w.WriteString("external", extNames[0]);
                }
                else if (_m is not null && ReceiverIsMissingType(node))
                {
                    _w.WriteString("hint", "missing_dependency");
                    _x.CountUnresolvedType();
                }
            }
            _w.WriteEndObject();
        }
    }

    /// A name that denotes a method (or a set of overloads) and is not being called: a method group used
    /// as a value. Not: the callee of an invocation, the name part of a longer member access (the access
    /// itself is the group), an argument of `nameof`, a local function or a lambda.
    private bool TryMethodGroup(SyntaxNode node, out string name, out string? receiver, out string receiverKind)
    {
        name = "";
        receiver = null;
        receiverKind = "none";
        if (_m is null) return false;
        if (node is not (IdentifierNameSyntax or GenericNameSyntax or MemberAccessExpressionSyntax)) return false;
        var parent = node.Parent;
        if (parent is InvocationExpressionSyntax pinv && pinv.Expression == node) return false;
        if (parent is MemberAccessExpressionSyntax or MemberBindingExpressionSyntax or QualifiedNameSyntax
            or AliasQualifiedNameSyntax or NameColonSyntax or NameEqualsSyntax or AttributeSyntax) return false;
        SymbolInfo info;
        try { info = _m.GetSymbolInfo(node); } catch (Exception) { return false; }
        static bool Named(ISymbol? s) => s is IMethodSymbol { MethodKind: MethodKind.Ordinary or MethodKind.ReducedExtension };
        bool group = info.Symbol is not null ? Named(info.Symbol)
                     : info.CandidateSymbols.Length > 0 && info.CandidateSymbols.All(Named);
        if (!group) return false;
        foreach (var anc in node.Ancestors())
        {
            if (anc is InvocationExpressionSyntax { Expression: IdentifierNameSyntax { Identifier.Text: "nameof" } }) return false;
            if (anc is MemberDeclarationSyntax) break;
        }
        if (node is MemberAccessExpressionSyntax ma)
        {
            name = ma.Name.Identifier.Text;
            receiver = ma.Expression.ToString();
            receiverKind = ma.Expression switch
            {
                ThisExpressionSyntax => "this",
                BaseExpressionSyntax => "parent",
                _ => "expression",
            };
        }
        else
        {
            name = ((SimpleNameSyntax)node).Identifier.Text;
            receiverKind = "this";
        }
        return true;
    }

    // fork patch 0054: endpoint calls on route groups. The literal MapGroup prefixes the receiver carries
    // (`var api = app.MapGroup("api/x").WithTags("x"); api.MapGet("/y", H);`), outermost first, become
    // call context labels "group_prefix:<p>"; a non-literal prefix adds "group_prefix_unresolved".
    // Syntax only, within the enclosing member; reassigned variables are not followed.
    private static readonly HashSet<string> EndpointVerbs = new() { "MapGet", "MapPost", "MapPut", "MapDelete", "MapPatch" };

    private void WriteGroupContext(SyntaxNode node, string name)
    {
        if (node is not InvocationExpressionSyntax { Expression: MemberAccessExpressionSyntax ma } || !EndpointVerbs.Contains(name)) return;
        var labels = new List<string>();
        if (!GroupPrefixes(ma.Expression, node, labels, 0)) labels.Add("group_prefix_unresolved");
        if (labels.Count == 0) return;
        _w.WriteStartArray("context");
        foreach (var l in labels.Take(8)) _w.WriteStringValue(l.Length > 200 ? l[..200] : l);
        _w.WriteEndArray();
    }

    // false: a group prefix exists but is not a string literal, or the chain is too long to follow
    private static bool GroupPrefixes(ExpressionSyntax e, SyntaxNode site, List<string> outerFirst, int depth)
    {
        while (true)
        {
            if (++depth > 16) return false;
            switch (e)
            {
                case ParenthesizedExpressionSyntax p:
                    e = p.Expression;
                    continue;
                case InvocationExpressionSyntax { Expression: MemberAccessExpressionSyntax m } inv:
                    if (m.Name.Identifier.Text != "MapGroup")
                    {
                        e = m.Expression;                 // .WithTags(..), .HasApiVersion(..), .RequireAuthorization()
                        continue;
                    }
                    if (!GroupPrefixes(m.Expression, site, outerFirst, depth)) return false;
                    var a = inv.ArgumentList.Arguments.FirstOrDefault()?.Expression;
                    if (a is LiteralExpressionSyntax lit && lit.IsKind(SyntaxKind.StringLiteralExpression))
                    {
                        outerFirst.Add("group_prefix:" + lit.Token.ValueText);
                        return true;
                    }
                    return false;
                case IdentifierNameSyntax id:
                    var init = FindLocal(site, id.Identifier.Text)?.Initializer?.Value;
                    if (init is null) return true;        // a parameter, field or the application: no group known
                    e = init;
                    continue;
                default:
                    return true;
            }
        }
    }

    private static VariableDeclaratorSyntax? FindLocal(SyntaxNode site, string name)
    {
        var scope = site.Ancestors().FirstOrDefault(n => n is BaseMethodDeclarationSyntax or LocalFunctionStatementSyntax
                                                     or AccessorDeclarationSyntax or CompilationUnitSyntax);
        return scope?.DescendantNodes().OfType<VariableDeclaratorSyntax>()
            .LastOrDefault(v => v.Identifier.Text == name && v.SpanStart < site.SpanStart);
    }

    // Map* / Add* / Use* calls (endpoint, DI and middleware registration shapes): argument texts and generic
    // type arguments, for the framework adapters only
    private static readonly System.Text.RegularExpressions.Regex FrameworkCall = new("^(Map|Add|Use)[A-Z][A-Za-z0-9]*$");

    // Phase 7 (cross-talk clients): HttpClient request methods (`GetAsync`, `PostAsJsonAsync`, ..) and
    // `new HttpRequestMessage(method, url)`: argument texts plus `arg_values`, the URL text of each argument when
    // it can be read from the source (see UrlText), for the HTTP client adapter only
    private static readonly System.Text.RegularExpressions.Regex HttpCall = new("^(Get|Post|Put|Patch|Delete)[A-Za-z]*Async$");

    /// The text of a URL expression: a string constant (literal, `const`, a concatenation of constants), an
    /// interpolated string or a `+` concatenation with `{?}` for each piece that is not a constant,
    /// `new Uri(<that>)`. Null when nothing of it is known. Phase 7 (2026-12-02): a `static readonly string`
    /// field read as its initializer's text (in any file of the compilation), unless a static constructor of
    /// its type assigns it. `model`: the semantic model of `e`'s tree (default: this file's).
    private string? UrlText(ExpressionSyntax? e, int depth = 0, SemanticModel? model = null)
    {
        while (e is ParenthesizedExpressionSyntax p) e = p.Expression;
        if (e is null || depth > 8) return null;
        var m = model ?? _m;
        if (m is not null)
        {
            try
            {
                var cv = m.GetConstantValue(e);
                if (cv.HasValue && cv.Value is string s) return s;
            }
            catch (Exception) { }
            if (e is IdentifierNameSyntax or MemberAccessExpressionSyntax)
            {
                var ro = ReadonlyStringInitializer(e, m);
                if (ro is not null) return UrlText(ro.Value.Init, depth + 1, ro.Value.Model);
            }
        }
        switch (e)
        {
            case LiteralExpressionSyntax lit when lit.Token.Value is string ls:
                return ls;
            case InterpolatedStringExpressionSyntax interp:
            {
                var sb = new System.Text.StringBuilder();
                foreach (var c in interp.Contents)
                {
                    if (c is InterpolatedStringTextSyntax t)
                        // `{{` / `}}` in a regular or verbatim interpolated string is one brace (the token keeps both);
                        // a raw string ($"""...""") has no such escape
                        sb.Append(interp.StringStartToken.Text.Contains("\"\"\"")
                            ? t.TextToken.ValueText
                            : t.TextToken.ValueText.Replace("{{", "{").Replace("}}", "}"));
                    else if (c is InterpolationSyntax hole)
                        sb.Append((hole.AlignmentClause is null && hole.FormatClause is null
                            ? UrlText(hole.Expression, depth + 1, m) : null) is { } ht && !ht.Contains("{?}") ? ht : "{?}");
                }
                return sb.ToString();
            }
            case BinaryExpressionSyntax bin when bin.IsKind(SyntaxKind.AddExpression):
            {
                var l = UrlText(bin.Left, depth + 1, m);
                var r = UrlText(bin.Right, depth + 1, m);
                if (l is null && r is null) return null;
                return (l ?? "{?}") + (r ?? "{?}");
            }
            case BaseObjectCreationExpressionSyntax oc when oc.ArgumentList is { Arguments.Count: >= 1 }
                    && (oc is ImplicitObjectCreationExpressionSyntax
                        || (oc is ObjectCreationExpressionSyntax o && o.Type.ToString().Split('.').Last() == "Uri")):
                return UrlText(oc.ArgumentList.Arguments[0].Expression, depth + 1, m);
            default:
                return null;
        }
    }

    /// Phase 7: the initializer of the `static readonly string` field `e` names, with its tree's semantic model;
    /// null for anything else, or when a static constructor of the field's type assigns it.
    private static (ExpressionSyntax Init, SemanticModel Model)? ReadonlyStringInitializer(ExpressionSyntax e, SemanticModel m)
    {
        try
        {
            if (m.GetSymbolInfo(e).Symbol is not IFieldSymbol f || !f.IsStatic || !f.IsReadOnly || f.IsConst
                || f.Type.SpecialType != SpecialType.System_String || f.DeclaringSyntaxReferences.Length != 1)
                return null;
            if (f.DeclaringSyntaxReferences[0].GetSyntax() is not VariableDeclaratorSyntax { Initializer.Value: { } init } decl)
                return null;
            if (decl.Ancestors().OfType<TypeDeclarationSyntax>().FirstOrDefault() is { } owner
                && owner.Members.OfType<ConstructorDeclarationSyntax>()
                    .Where(c => c.Modifiers.Any(SyntaxKind.StaticKeyword))
                    .SelectMany(c => c.DescendantNodes().OfType<AssignmentExpressionSyntax>())
                    .Any(a => a.Left.ToString().Split('.').Last() == f.Name))
                return null;
            var tm = init.SyntaxTree == m.SyntaxTree ? m : m.Compilation.GetSemanticModel(init.SyntaxTree, true);
            return (init, tm);
        }
        catch (Exception) { return null; }
    }

    private bool WriteHttpArgs(SyntaxNode node, string name)
    {
        ArgumentListSyntax? list = null;
        if (node is InvocationExpressionSyntax hinv && (HttpCall.IsMatch(name) || name == "GetEnvironmentVariable"))
            list = hinv.ArgumentList;
        else if (node is ObjectCreationExpressionSyntax oc
                 && oc.Type.ToString().Split('.').Last() is "HttpRequestMessage" or "RestRequest" or "RestClient" or "Url")
            list = oc.ArgumentList;   // RestSharp / Flurl (2026-12-02): unbound packages, read by the type as written
        else if (node is ImplicitObjectCreationExpressionSyntax ioc && _m is not null)
        {
            try { if (_m.GetTypeInfo(ioc).Type?.Name == "HttpRequestMessage") list = ioc.ArgumentList; } catch (Exception) { }
        }
        if (list is null) return false;
        var args = list.Arguments.Take(4).ToList();
        _w.WriteStartArray("args");
        foreach (var a in args)
        {
            var t = a.ToString();
            _w.WriteStringValue(t.Length > 200 ? t[..200] : t);
        }
        _w.WriteEndArray();
        _w.WriteStartArray("arg_values");
        foreach (var a in args)
        {
            var v = UrlText(a.Expression);
            if (v is null) _w.WriteNullValue(); else _w.WriteStringValue(v.Length > 400 ? v[..400] : v);
        }
        _w.WriteEndArray();
        // Flurl (2026-12-02): `"http://..".AppendPathSegment("x").GetJsonAsync<T>()`: the URL is the receiver chain
        if (node is InvocationExpressionSyntax { Expression: MemberAccessExpressionSyntax fma })
        {
            var ru = FlurlUrl(fma.Expression);
            if (ru is not null) _w.WriteString("receiver_url", ru.Length > 400 ? ru[..400] : ru);
        }
        return true;
    }

    /// The URL text of a Flurl receiver: a string URL (or `new Url(..)`) followed by AppendPathSegment(s) and
    /// configuration calls (headers, query, auth); null when the chain is rooted at anything else.
    private string? FlurlUrl(ExpressionSyntax e)
    {
        var segments = new List<string>();
        for (var i = 0; i < 16; i++)
        {
            while (e is ParenthesizedExpressionSyntax p) e = p.Expression;
            if (e is InvocationExpressionSyntax { Expression: MemberAccessExpressionSyntax ma } inv)
            {
                var n = ma.Name.Identifier.Text;
                if (n is "AppendPathSegment" or "AppendPathSegments")
                {
                    var parts = inv.ArgumentList.Arguments.Select(a => UrlText(a.Expression) ?? "{?}").ToList();
                    segments.InsertRange(0, parts);
                }
                else if (!(n.StartsWith("With") || n.StartsWith("SetQueryParam") || n.StartsWith("AllowHttpStatus")
                           || n.StartsWith("AllowAnyHttpStatus") || n == "ConfigureRequest"))
                    return null;
                e = ma.Expression;
                continue;
            }
            var root = e is ObjectCreationExpressionSyntax { Type: var t, ArgumentList.Arguments.Count: 1 } oc
                       && t.ToString().Split('.').Last() == "Url" ? UrlText(oc.ArgumentList.Arguments[0].Expression)
                : e is LiteralExpressionSyntax or InterpolatedStringExpressionSyntax or BinaryExpressionSyntax ? UrlText(e)
                : e is IdentifierNameSyntax or MemberAccessExpressionSyntax ? ConstOrReadonly(e) : null;
            if (root is null) return null;
            foreach (var s in segments) root = root.TrimEnd('/') + "/" + s.TrimStart('/');
            return root;
        }
        return null;
    }

    private string? ConstOrReadonly(ExpressionSyntax e)
    {
        if (_m is null) return null;
        try
        {
            var cv = _m.GetConstantValue(e);
            if (cv.HasValue && cv.Value is string s) return s;
        }
        catch (Exception) { }
        var ro = ReadonlyStringInitializer(e, _m);
        return ro is null ? null : UrlText(ro.Value.Init, 1, ro.Value.Model);
    }

    /// `<x>.BaseAddress = <url>` / `new HttpClient { BaseAddress = <url> }` (2026-12-02): the owner type, the
    /// client expression as written (`_http`, the variable an initialized creation is assigned to) and, inside
    /// `services.AddHttpClient<T>(c => ..)`, the typed client T.
    private void WriteBaseAddresses(SyntaxNode root)
    {
        _w.WriteStartArray("base_addresses");
        foreach (var asg in root.DescendantNodes().OfType<AssignmentExpressionSyntax>())
        {
            string? target = null;
            if (asg.Left is MemberAccessExpressionSyntax ma && ma.Name.Identifier.Text == "BaseAddress")
                target = ma.Expression.ToString();
            else if (asg.Left is IdentifierNameSyntax { Identifier.Text: "BaseAddress" } && asg.Parent is InitializerExpressionSyntax
                     { Parent: BaseObjectCreationExpressionSyntax oc })
                target = oc.Parent switch
                {
                    EqualsValueClauseSyntax { Parent: VariableDeclaratorSyntax v } => v.Identifier.Text,
                    AssignmentExpressionSyntax a => a.Left.ToString(),
                    _ => null,
                };
            if (target is null) continue;
            string? typed = null;
            var lam = asg.Ancestors().OfType<LambdaExpressionSyntax>().FirstOrDefault();
            if (lam?.Parent is ArgumentSyntax { Parent.Parent: InvocationExpressionSyntax inv }
                && inv.Expression is MemberAccessExpressionSyntax { Name: GenericNameSyntax g } && g.Identifier.Text == "AddHttpClient")
                typed = g.TypeArgumentList.Arguments.Last().ToString();
            var owner = asg.Ancestors().OfType<BaseTypeDeclarationSyntax>().FirstOrDefault();
            _w.WriteStartObject();
            if (owner is not null) _w.WriteString("owner", TypeIdOf(owner)); else _w.WriteNull("owner");
            _w.WriteString("target", target.StartsWith("this.") ? target[5..] : target);
            var value = UrlText(asg.Right);
            if (value is null) _w.WriteNull("value"); else _w.WriteString("value", value);
            if (typed is not null) _w.WriteString("typed_client", typed);
            _w.WriteNumber("line", Line(asg));
            _w.WriteEndObject();
        }
        _w.WriteEndArray();
    }

    private void WriteFrameworkArgs(SyntaxNode node, string name)
    {
        if (WriteHttpArgs(node, name)) return;
        if (node is not InvocationExpressionSyntax inv || !FrameworkCall.IsMatch(name)) return;
        _w.WriteStartArray("args");
        foreach (var a in inv.ArgumentList.Arguments.Take(4))
        {
            var t = a.ToString();
            _w.WriteStringValue(t.Length > 200 ? t[..200] : t);
        }
        _w.WriteEndArray();
        var gn = inv.Expression switch
        {
            MemberAccessExpressionSyntax { Name: GenericNameSyntax g } => g,
            GenericNameSyntax g => g,
            _ => null,
        };
        if (gn is null) return;
        _w.WriteStartArray("type_args");
        foreach (var ta in gn.TypeArgumentList.Arguments.Take(4))
        {
            var ts = _m is null ? null : SafeType(ta);
            _w.WriteStringValue(ts is not null && ts.TypeKind != TypeKind.Error ? Extractor.TypeId(ts) : ta.ToString());
        }
        _w.WriteEndArray();
    }

    // the receiver (or the invoked name) is a type the compilation cannot find: a package / assembly
    // reference that is not available to the analysis
    /// Accuracy overhaul (DYNAMIC): where the delegate a `DelegateInvoke` call runs comes from -- "parameter" or "field"
    /// (a field, property or event), from the symbol of the invoked value: `f(..)`, `f.Invoke(..)`, `Changed?.Invoke(..)`.
    /// null for a local (it may hold a lambda) or anything else.
    private string? DelegateSource(SyntaxNode node)
    {
        if (_m is null || node is not InvocationExpressionSyntax inv) return null;
        ExpressionSyntax? value = inv.Expression;
        if (value is MemberAccessExpressionSyntax ma && ma.Name.Identifier.Text == "Invoke") value = ma.Expression;
        else if (value is MemberBindingExpressionSyntax mb && mb.Name.Identifier.Text == "Invoke"
                 && inv.Parent is ConditionalAccessExpressionSyntax ca) value = ca.Expression;
        ISymbol? s;
        try { s = _m.GetSymbolInfo(value).Symbol; } catch (Exception) { return null; }
        return s switch
        {
            IParameterSymbol => "parameter",
            IFieldSymbol or IPropertySymbol or IEventSymbol => "field",
            _ => null,
        };
    }

    private bool ReceiverIsMissingType(SyntaxNode node)
    {
        try
        {
            ExpressionSyntax? recv = node is InvocationExpressionSyntax { Expression: MemberAccessExpressionSyntax ma } ? ma.Expression
                                   : node is ObjectCreationExpressionSyntax oc ? oc.Type : null;
            if (recv is null) return false;
            var t = _m!.GetTypeInfo(recv).Type;
            if (t is not null && t.TypeKind == TypeKind.Error) return true;
            var si = _m.GetSymbolInfo(recv);
            return si.Symbol is null && si.CandidateSymbols.IsEmpty && recv is IdentifierNameSyntax or QualifiedNameSyntax or GenericNameSyntax;
        }
        catch (Exception) { return false; }
    }

    private void CollectReferences(CompilationUnitSyntax root)
    {
        if (_m is null) return;
        foreach (var n in root.DescendantNodes().OfType<SimpleNameSyntax>())
        {
            if (n.Parent is QualifiedNameSyntax q && q.Left == n) continue;   // namespace parts of a qualified name
            ITypeSymbol? t = null;
            try { t = _m.GetSymbolInfo(n).Symbol as ITypeSymbol; } catch (Exception) { }
            if (t is INamedTypeSymbol nt)
            {
                if (nt.TypeKind == TypeKind.Error) { _x.CountUnresolvedType(); continue; }
                if (_x.IsRepositorySymbol(nt))
                {
                    var id = Extractor.TypeId(nt);
                    if (!_refs.ContainsKey(id)) _refs[id] = Line(n);
                }
            }
        }
    }
}

internal readonly struct ImmutableArrayView
{
    public readonly IEnumerable<ISymbol> Items;
    public ImmutableArrayView(System.Collections.Immutable.ImmutableArray<ISymbol> a) { Items = a.IsDefault ? Array.Empty<ISymbol>() : a; }
}
