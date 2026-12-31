// SPDX-License-Identifier: AGPL-3.0-only
namespace PViz.CSharpExtract.Tests;

// Fixture repositories. Each is extracted ONCE per test class (xUnit class fixture); the tests assert on parts of it.

/// HTTP client calls (arg_values / UrlText) in a project with ImplicitUsings (System.Net.Http comes from it).
public sealed class HttpFixture
{
    public const string Csproj = """
        <Project Sdk="Microsoft.NET.Sdk">
          <PropertyGroup>
            <TargetFramework>net8.0</TargetFramework>
            <ImplicitUsings>enable</ImplicitUsings>
          </PropertyGroup>
        </Project>
        """;

    public const string Source = """
        namespace Demo.Http;

        public static class Routes
        {
            public const string Base = "https://api.example.com";
            public const string Orders = Base + "/orders";
            public const string EnvName = "ORDERS_URL";
        }

        public class OrdersRepository
        {
            public Task<string> GetStringAsync(string path) => Task.FromResult(path);
        }

        public class Client
        {
            private readonly HttpClient _http = new HttpClient();
            private readonly OrdersRepository _repo = new OrdersRepository();
            private string _baseUrl = "https://dynamic";

            public async Task Literal() { await _http.GetStringAsync("https://api.example.com/health"); }
            public async Task ConstUrl() { await _http.GetAsync(Routes.Base); }
            public async Task ConstFromConst() { await _http.GetAsync(Routes.Orders); }
            public async Task InterpConst() { await _http.GetAsync($"{Routes.Base}/items"); }
            public async Task InterpNonConst(int id) { await _http.GetAsync($"{Routes.Base}/items/{id}?q={"x"}"); }
            public async Task InterpEscapedBraces(int id) { await _http.GetAsync($"{Routes.Base}/{{literal}}/{id}"); }
            public async Task ConcatNonConst(string id) { await _http.DeleteAsync(_baseUrl + "/items/" + id); }
            public async Task ConcatAllUnknown(string a, string b) { await _http.GetAsync(a + b); }
            public async Task UriCtor() { await _http.GetAsync(new Uri("https://api.example.com/uri")); }
            public async Task UriCtorParam(string u) { await _http.GetAsync(new Uri(u)); }
            public async Task Param(string url) { await _http.GetAsync(url); }
            public async Task Post() { await _http.PostAsync("https://api.example.com/post", new StringContent("x")); }
            public async Task RequestExplicit(string url)
            {
                var req = new HttpRequestMessage(HttpMethod.Post, url);
                await _http.SendAsync(req);
            }
            public async Task RequestTargetTyped()
            {
                HttpRequestMessage req = new(HttpMethod.Put, Routes.Orders + "/1");
                await _http.SendAsync(req);
            }
            public string? EnvLiteral() => Environment.GetEnvironmentVariable("X");
            public string? EnvConst() => Environment.GetEnvironmentVariable(Routes.EnvName);
            public Task<string> Repo() => _repo.GetStringAsync("/orders");
        }
        """;

    public Facts Facts { get; } = Harness.Extract(new Dictionary<string, string>
    {
        ["src/App/App.csproj"] = Csproj,
        ["src/App/Client.cs"] = Source,
    });
}

/// Endpoint / DI / middleware registrations in a top-level-statements file. The ASP.NET Core reference assemblies
/// are not available in a development build of the helper: these shapes are read from the syntax.
public sealed class FrameworkFixture
{
    public const string ProgramSource = """
        using Demo.Web;

        var builder = WebApplication.CreateBuilder(args);
        builder.Services.AddScoped<IFoo, Foo>();
        builder.Services.AddSingleton<Foo>();
        var app = builder.Build();
        app.MapGet("/x", Handlers.Get);
        var api = app.MapGroup("/api").WithTags("api");
        var v1 = api.MapGroup("v1");
        v1.MapPost("/orders", Handlers.Create);
        var dyn = app.MapGroup(Prefixes.Value);
        dyn.MapDelete("/d", Handlers.Get);
        app.UseRouting();
        app.Run();
        """;

    public const string WebSource = """
        namespace Demo.Web;

        public interface IFoo { }
        public class Foo : IFoo { }
        public static class Prefixes { public static string Value = "/dyn"; }
        public static class Handlers
        {
            public static string Get() => "ok";
            public static string Create() => "created";
        }
        """;

    public Facts Facts { get; } = Harness.Extract(new Dictionary<string, string>
    {
        ["Program.cs"] = ProgramSource,
        ["Web.cs"] = WebSource,
    });
}

/// Types, bases, methods and receiver kinds (no project file: the files form the "<repository>" project).
public sealed class ContractFixture
{
    public const string Source = """
        using System;
        using System.Collections.Generic;

        namespace Demo.Model
        {
            public interface IEntity { int Id { get; } }
            public interface INamed : IEntity { string Name { get; } }
            public abstract class EntityBase : IEntity { public int Id { get; set; } }

            [Serializable]
            public partial class Order : EntityBase, IComparable<Order>, IMissingThing
            {
                public Order() { }
                static Order() { }

                [Obsolete("old")]
                public int CompareTo(Order other) => 0;
                internal static Order Create() => new Order();
                protected void Touch() { }
                void Hidden() { }
                public void Overload(int a) { }
                public void Overload(string a) { }

                public void Run(Func<int> f, Order other)
                {
                    var a = Create();
                    var b = Order.Create();
                    other.Touch();
                    this.Touch();
                    Hidden();
                    int Local() => 1;
                    Local();
                    f();
                    var list = new List<int>();
                    var plain = new Plain();
                    Console.WriteLine(list.Count);
                }
            }

            public class Plain { }
            public struct Point : IEquatable<Point> { public bool Equals(Point p) => true; }
            public enum Color { Red, Green }
            public record Money(decimal Amount, string Currency);

            public static class OrderExtensions
            {
                public static int Twice(this Order o) => 2;
            }

            public class Derived : Order
            {
                public void Go() { base.Touch(); }
            }

            public class Special
            {
                ~Special() { }
                public static Special operator +(Special a, Special b) => a;
                protected internal void Shared() { }
                private protected void Narrow() { }
            }
        }
        """;

    public Facts Facts { get; } = Harness.Extract(new Dictionary<string, string> { ["Model.cs"] = Source });
}

/// The same sources, syntax-only (options.semantic = false).
public sealed class SyntaxFixture
{
    public Facts Facts { get; } = Harness.Extract(new Dictionary<string, string>
    {
        ["Model.cs"] = ContractFixture.Source,
        ["src/App/App.csproj"] = HttpFixture.Csproj,
        ["src/App/Client.cs"] = HttpFixture.Source,
        ["Program.cs"] = FrameworkFixture.ProgramSource,
        ["Web.cs"] = FrameworkFixture.WebSource,
    }, semantic: false);
}
