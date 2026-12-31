# SPDX-License-Identifier: AGPL-3.0-only
"""LANGUAGE-EXPANSION-01: registry-driven bucket languages (patches 0042-0052): the shared structural contract,
C# (Roslyn) and PHP (nikic/php-parser) through the bucket analyzer, their framework adapters, disclosure of
partial / failed analysis, and the safety rules (repository code and project logic are never executed)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


def _analyze(tmp_path, files, name, env=None, monkeypatch=None):
    from services.analyzer import run_pviz_analyzer

    root = tmp_path / name
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path / f"work-{name}")
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    res = run_pviz_analyzer(repo_path=str(root), job_id=f"le01-{name}")
    bundle = json.loads(Path(res.standard_json).read_text())
    work = tmp_path / f"work-{name}"
    return bundle, work


def _lang(bundle, language):
    return next((e for e in bundle["meta"].get("language_analysis", []) if e["language"] == language), None)


def _calls(work, bucket):
    p = next(work.rglob(f"analyzers/{bucket}/call_graph_{bucket}.json"))
    return json.loads(p.read_text())["calls"]


def _framework(work, bucket):
    p = next(work.rglob(f"analyzers/{bucket}/framework_facts_{bucket}.json"))
    return json.loads(p.read_text())


# ----------------------------------------------------------------------------------------- shared contract

def _model(files):
    from analyzer.structural.model import StructuralModel

    facts = {"schema": "pviz.lang_facts@v1", "language": "toy", "files": files}
    return StructuralModel.from_facts(facts, language="toy", in_scope=list(files))


def test_structural_resolution_is_conservative():
    m = _model({
        "a.toy": {"parse_status": "ok",
                  "types": [{"id": "A", "name": "A", "kind": "class", "line": 1},
                            {"id": "B", "name": "B", "kind": "class", "line": 2,
                             "bases": [{"name": "A", "id": "A", "relation": "extends", "status": "RESOLVED"}]},
                            {"id": "C", "name": "C", "kind": "class", "line": 3,
                             "bases": [{"name": "Ext", "id": None, "relation": "extends", "status": "EXTERNAL"}]},
                            {"id": "D", "name": "D", "kind": "class", "line": 4}],
                  "methods": [{"id": "A.m", "name": "m", "owner": "A", "kind": "method", "line": 1},
                              {"id": "B.n", "name": "n", "owner": "B", "kind": "method", "line": 2},
                              {"id": "B.o(int)", "name": "o", "owner": "B", "kind": "method", "line": 2},
                              {"id": "B.o(str)", "name": "o", "owner": "B", "kind": "method", "line": 2},
                              {"id": "C.p", "name": "p", "owner": "C", "kind": "method", "line": 3}]}})

    def r(call, owner):
        base = {"caller": None, "line": 1, "receiver": None, "receiver_kind": "expression", "receiver_type": None,
                "target": None, "external": None, "candidates": [], "hint": None}
        return m.resolve({**base, **call}, owner)

    assert r({"name": "m", "receiver_kind": "this"}, "B") == {
        "status": "RESOLVED_INTERNAL", "callee": "A.m", "reason": "toy_inherited_self_method_call", "confidence": 0.85}
    assert r({"name": "m", "receiver_kind": "parent"}, "B")["callee"] == "A.m"
    assert r({"name": "o", "receiver_kind": "this"}, "B")["status"] == "AMBIGUOUS"        # overloads, no semantics
    assert r({"name": "q", "receiver_kind": "variable"}, "B")["status"] == "UNRESOLVED"   # unknown receiver: no guess
    assert r({"name": "q", "receiver_kind": "variable", "hint": "missing_dependency"}, "B")["reason"] == "toy_missing_dependency"
    # CALLGRAPH-01 (0103): a name no class of the repository declares can only come from the external base ...
    assert r({"name": "q", "receiver_kind": "this"}, "C")["reason"] == "toy_method_of_external_base"
    # ... one the repository declares elsewhere (here `n` on B) stays "possibly inherited" -- not provable
    assert r({"name": "n", "receiver_kind": "this"}, "C")["reason"] == (
        "toy_method_not_declared_possibly_inherited_from_external_base")
    assert r({"name": "__construct", "receiver_kind": "class", "receiver_type": "D"}, None)["reason"] == \
        "toy_implicit_constructor"
    assert r({"name": "w", "receiver_kind": "class", "receiver_type": "Vendor\\X"}, None)["status"] == "EXTERNAL"
    assert r({"name": "z", "target": "Not.Declared"}, None)["reason"] == "toy_target_without_declaration"
    assert r({"name": "n", "target": "B.n"}, None)["status"] == "RESOLVED_INTERNAL"


def test_malformed_fact_rows_are_dropped_and_counted():
    m = _model({"a.toy": {"parse_status": "ok", "types": [{"id": "A", "kind": "nonsense"}],
                          "methods": [{"name": "x"}], "calls": [{"line": 1}]}})
    assert m.dropped_rows == 3 and not m.type_files and not m.method_file


# ----------------------------------------------------------------------------------------- C#

CS = {
    "src/Core/Core.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                            '<ImplicitUsings>enable</ImplicitUsings></PropertyGroup>'
                            '<Target Name="Evil" BeforeTargets="Build"><Exec Command="touch /tmp/le01-pwned-csproj" />'
                            '</Target></Project>\n',
    "src/Core/IShape.cs": "namespace Core;\n\npublic interface IShape { double Area(); }\n",
    "src/Core/Shapes.cs": "namespace Core;\n\n"
                          "public abstract class Shape : IShape\n{\n    public abstract double Area();\n"
                          "    protected string Tag() => \"shape\";\n}\n\n"
                          "public record Pair(int A, int B);\n",
    "src/Core/Circle.cs": "namespace Core;\n\n"
                          "public sealed partial class Circle : Shape\n{\n    public double R { get; init; }\n"
                          "    public override double Area() => Math.PI * R * R;\n}\n",
    "src/Core/Circle.More.cs": "namespace Core;\n\npublic sealed partial class Circle\n{\n"
                               "    public string Describe() => Tag() + Area();\n}\n\n"
                               "public static class ShapeExt\n{\n    public static double Twice(this IShape s) => s.Area() * 2;\n}\n",
    "src/App/App.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                          '<ImplicitUsings>enable</ImplicitUsings></PropertyGroup><ItemGroup>'
                          '<ProjectReference Include="..\\Core\\Core.csproj" /></ItemGroup></Project>\n',
    "src/App/ShapesController.cs": "using Core;\nusing Microsoft.AspNetCore.Mvc;\n\nnamespace App;\n\n"
                                   "[ApiController]\n[Route(\"api/[controller]\")]\n"
                                   "public class ShapesController : ControllerBase\n{\n"
                                   "    [HttpGet(\"{r}\")]\n    public IActionResult Get(double r) => "
                                   "Ok(new Circle { R = r }.Twice());\n}\n",
    "src/App/Program.cs": "using Core;\n\nvar builder = WebApplication.CreateBuilder(args);\n"
                          "builder.Services.AddScoped<IShape, Circle>();\nvar app = builder.Build();\n"
                          "app.MapGet(\"/pair\", Handlers.MakePair);\napp.Run();\n\n"
                          "static class Handlers\n{\n    public static Pair MakePair() => new Pair(1, 2);\n}\n",
    # 0054: a route group (literal prefix through a chained call) in an Allman-style block namespace whose
    # field initializer must not make the file an entry point
    "src/App/GroupsApi.cs": "namespace App\n{\n    public static class GroupsApi\n    {\n"
                            "        private static readonly string Name = \"g\".ToUpperInvariant();\n"
                            "        public static void Map(IEndpointRouteBuilder app)\n        {\n"
                            "            var g = app.MapGroup(\"api/v1\").WithTags(\"v1\");\n"
                            "            g.MapGet(\"/pair\", Handlers.MakePair);\n        }\n    }\n}\n",
}


def test_csharp_bucket_resolves_semantically_and_publishes_the_artifact_set(tmp_path):
    b, work = _analyze(tmp_path, CS, "cs")
    assert b["meta"]["analysis_health"] == "complete"
    cs = _lang(b, "csharp")
    assert cs["fidelity"] == "full" and cs["engine_used"] == "roslyn"
    langs = {n.get("language") for n in b["nodes"].values()}
    assert langs == {"csharp"}
    kinds = {e["kind"] for e in b["edges"]}
    assert {"csharp:extends", "csharp:implements", "csharp:type_ref", "csharp:call"} <= kinds
    calls = {(c["caller_symbol"].split("#")[1], c["callee_name"]): c for c in _calls(work, "csharp")}
    # partial class across files, inherited protected call, interface dispatch, extension method, primary ctor
    assert calls[("Core.Circle.Describe", "Tag")]["callee_symbol"] == "src/Core/Shapes.cs#Core.Shape.Tag"
    assert calls[("Core.ShapeExt.Twice", "Area")]["callee_symbol"] == "src/Core/IShape.cs#Core.IShape.Area"
    assert calls[("App.ShapesController.Get", "Twice")]["callee_symbol"] == "src/Core/Circle.More.cs#Core.ShapeExt.Twice"
    assert calls[("Handlers.MakePair", "Pair")]["callee_symbol"].endswith("#Core.Pair.<init>(System.Int32,System.Int32)")
    assert calls[("App.ShapesController.Get", "Ok")]["status"] == "EXTERNAL"       # ASP.NET Core reference pack
    # hand-audited: Describe->Tag, Describe->Area, Twice->Area, Get->Twice, MakePair->Pair ctor (new Circle {..}: implicit)
    assert b["call_graph"]["summary"]["by_language"]["csharp"]["RESOLVED_INTERNAL"] == 5
    fw = _framework(work, "csharp")
    routes = {(r["attributes"]["route"]["method"], r["attributes"]["route"]["path"]): r for r in fw["registrations"]
              if r["kind"] == "ROUTE_HANDLER"}
    assert routes[("GET", "/api/Shapes/{r}")]["target"]["symbol"] == "src/App/ShapesController.cs#App.ShapesController.Get"
    assert routes[("GET", "/pair")]["target"]["symbol"] == "src/App/Program.cs#Handlers.MakePair"
    di = [r for r in fw["registrations"] if r["kind"] == "DI_PROVIDER"]
    assert di and di[0]["target"]["symbol"] in ("src/Core/Circle.cs#Core.Circle", "src/Core/Circle.More.cs#Core.Circle")
    assert not Path("/tmp/le01-pwned-csproj").exists()                           # project logic never runs
    # 0053: a using of a namespace the repository declares is internal (no file edge), never third-party
    ctl = b["nodes"]["src/App/ShapesController.cs"]
    assert "Core" in ctl["imports_all_raw"] and "Core" not in (ctl.get("imports_external") or [])
    assert "Microsoft.AspNetCore.Mvc" in ctl["imports_external"]
    # 0054: route-group prefix composed; entry points only where top-level statements are
    assert routes[("GET", "/api/v1/pair")]["attributes"]["route"]["path_status"] == "EXACT"
    entries = [r for r in fw["registrations"] if r["kind"] == "RUNTIME_ENTRY"]
    assert [r["target"]["symbol"] for r in entries] == ["src/App/Program.cs#<file>"]


def test_csharp_syntax_only_mode_is_disclosed_as_reduced(tmp_path, monkeypatch):
    b, _work = _analyze(tmp_path, CS, "cs_syntax", env={"PVIZ_CSHARP_SEMANTIC": "0"}, monkeypatch=monkeypatch)
    cs = _lang(b, "csharp")
    assert cs["fidelity"] == "reduced" and b["meta"]["analysis_health"] == "degraded"
    assert any("semantic_resolution" in (d.get("reason") or "") for d in b["meta"]["pipeline_degradations"])


# ----------------------------------------------------------------------------------------- PHP

PHP = {
    "composer.json": json.dumps({"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\": "app/"}},
                                 "scripts": {"post-install-cmd": "touch /tmp/le01-pwned-composer"}}) + "\n",
    "app/Models/Model.php": "<?php\nnamespace App\\Models;\n\nabstract class Model\n{\n"
                            "    protected function save(): bool { return true; }\n}\n",
    "app/Models/HasSlug.php": "<?php\nnamespace App\\Models;\n\ntrait HasSlug { public function slug(): string { return 's'; } }\n",
    "app/Models/Post.php": "<?php\nnamespace App\\Models;\n\nclass Post extends Model\n{\n    use HasSlug;\n"
                           "    public function publish(): bool { $this->slug(); return parent::save(); }\n}\n",
    "app/Http/PostController.php": "<?php\nnamespace App\\Http;\n\nuse App\\Models\\Post;\n\nclass PostController\n{\n"
                                   "    public function __construct(private Post $post) {}\n"
                                   "    public function store() { $p = new Post(); $p->publish(); return $this->post->slug(); }\n"
                                   "    public function show($id) { $m = 'publish'; return $this->post->$m(); }\n}\n",
    "routes/web.php": "<?php\nuse App\\Http\\PostController;\nuse Illuminate\\Support\\Facades\\Route;\n\n"
                      "Route::middleware('auth')->prefix('admin')->group(function () {\n"
                      "    Route::post('/posts', [PostController::class, 'store']);\n});\n"
                      "Route::get('/posts/{id}', [PostController::class, 'show']);\n",
    "public/run.php": "<?php\nfile_put_contents('/tmp/le01-pwned-php', 'x');\n",
}


def test_php_bucket_resolves_declarations_and_laravel_routes(tmp_path):
    b, work = _analyze(tmp_path, PHP, "php")
    assert b["meta"]["analysis_health"] == "complete"
    php = _lang(b, "php")
    assert php["fidelity"] == "full" and php["engine_used"] == "php-parser"
    calls = {(c["caller_symbol"].split("#")[1], c["callee_name"]): c for c in _calls(work, "php")}
    assert calls[("App\\Models\\Post::publish", "slug")]["callee_symbol"].endswith("#App\\Models\\HasSlug::slug")
    assert calls[("App\\Models\\Post::publish", "save")]["reason"] == "php_parent_method_call"
    assert calls[("App\\Http\\PostController::store", "publish")]["reason"] == "php_constructed_receiver_call" or \
        calls[("App\\Http\\PostController::store", "publish")]["reason"] == "php_typed_receiver_call"
    assert calls[("App\\Http\\PostController::store", "slug")]["status"] == "RESOLVED_INTERNAL"   # promoted property
    assert calls[("App\\Http\\PostController::show", "<dynamic>")]["reason"] == "php_dynamic_call"
    fw = _framework(work, "php")
    routes = {(r["attributes"]["route"]["method"], r["attributes"]["route"]["path"]): r for r in fw["registrations"]
              if r["kind"] == "ROUTE_HANDLER"}
    assert routes[("POST", "/admin/posts")]["attributes"]["route"]["middleware"] == ["auth"]
    assert routes[("POST", "/admin/posts")]["target"]["symbol"].endswith("#App\\Http\\PostController::store")
    assert routes[("GET", "/posts/{id}")]["status"] == "EXACT"
    assert [d["framework"] for d in fw["detections"]] == ["laravel"]
    assert not Path("/tmp/le01-pwned-php").exists() and not Path("/tmp/le01-pwned-composer").exists()


def test_php_helper_failure_is_contained_and_disclosed(tmp_path, monkeypatch):
    files = dict(PHP)
    files["lib/tool.py"] = "def tool():\n    return 1\n"
    b, _work = _analyze(tmp_path, files, "php_fail", env={"PVIZ_PHP_BIN": "/nonexistent/php"}, monkeypatch=monkeypatch)
    assert _lang(b, "php")["fidelity"] == "unavailable"
    assert b["meta"]["analysis_health"] == "degraded"
    assert _lang(b, "python")["fidelity"] == "full"                              # other languages unaffected
    assert any(n.get("language") == "python" for n in b["nodes"].values())


# ----------------------------------------------------------------------------------------- mixed

def test_mixed_repository_with_new_and_original_languages(tmp_path):
    files = {**{f"dotnet/{k}": v for k, v in CS.items()}, **{f"web/{k}": v for k, v in PHP.items()
                                                              if k != "public/run.php"},
             "tools/report.py": "import json\n\ndef report():\n    return json.dumps({})\n",
             "ui/app.ts": "export function hello(): string { return 'hi'; }\n"}
    b, _work = _analyze(tmp_path, files, "mixed")
    assert b["meta"]["analysis_health"] == "complete"
    present = {e["language"]: e["fidelity"] for e in b["meta"]["language_analysis"]}
    assert present == {"csharp": "full", "php": "full", "python": "full", "typescript": "full"}
    assert {n.get("language") for n in b["nodes"].values()} >= {"csharp", "php", "python"}
    assert set(b["call_graph"]["languages_present"]) >= {"csharp", "php"}


CS_MVC = {
    # 0056: the ASP.NET Core framework reference flows from a library to its referrer; [Route] is inherited from
    # a repository base controller; an action without any route template is conventionally routed
    "src/Web/Web.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                          '<ImplicitUsings>enable</ImplicitUsings></PropertyGroup><ItemGroup>'
                          '<FrameworkReference Include="Microsoft.AspNetCore.App" /></ItemGroup></Project>\n',
    "src/Web/BaseApi.cs": "using Microsoft.AspNetCore.Mvc;\n\nnamespace Web;\n\n"
                          "[ApiController]\n[Route(\"api/[controller]\")]\npublic abstract class BaseApi : ControllerBase\n{\n}\n",
    "src/Api/Api.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                          '<ImplicitUsings>enable</ImplicitUsings></PropertyGroup><ItemGroup>'
                          '<ProjectReference Include="..\\Web\\Web.csproj" /></ItemGroup></Project>\n',
    "src/Api/ItemsController.cs": "using Microsoft.AspNetCore.Mvc;\nusing Web;\n\nnamespace Api;\n\n"
                                  "public class ItemsController : BaseApi\n{\n"
                                  "    [HttpGet(\"{id}\")]\n    public IActionResult Get(int id) => Ok(id);\n}\n",
    "src/Api/HomeController.cs": "using Microsoft.AspNetCore.Mvc;\n\nnamespace Api;\n\n"
                                 "public class HomeController : Controller\n{\n"
                                 "    [HttpGet]\n    public IActionResult Index() => View();\n}\n",
}


def test_csharp_framework_reference_flows_and_route_inheritance(tmp_path):
    b, work = _analyze(tmp_path, CS_MVC, "csmvc")
    fw = _framework(work, "csharp")
    routes = {(r["attributes"]["route"]["method"], r["attributes"]["route"]["path"]): r for r in fw["registrations"]
              if r["kind"] == "ROUTE_HANDLER"}
    item = routes[("GET", "/api/Items/{id}")]
    assert item["attributes"]["route"]["path_status"] == "EXACT"
    assert item["target"]["symbol"] == "src/Api/ItemsController.cs#Api.ItemsController.Get"
    home = routes[("GET", "/{conventional}")]
    assert home["attributes"]["route"]["path_status"] == "UNRESOLVED"
    assert home["target"]["symbol"] == "src/Api/HomeController.cs#Api.HomeController.Index"
    assert not fw["diagnostics"]                                                   # nothing left unproven
