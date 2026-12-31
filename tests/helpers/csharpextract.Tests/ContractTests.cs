// SPDX-License-Identifier: AGPL-3.0-only
using System.Text.Json.Nodes;
using static PViz.CSharpExtract.Tests.Facts;

namespace PViz.CSharpExtract.Tests;

/// The basic pviz.lang_facts@v1 contract in semantic mode: types, bases, methods, calls and receiver kinds.
public class ContractTests : IClassFixture<ContractFixture>
{
    private readonly Facts _f;
    public ContractTests(ContractFixture fx) { _f = fx.Facts; }

    private const string Run = "Demo.Model.Order.Run";

    private static JsonObject Base(JsonObject type, string name) =>
        type["bases"]!.AsArray().Select(b => b!.AsObject()).Single(b => S(b, "name") == name);

    [Fact]
    public void Header_and_analysis()
    {
        Assert.Equal("pviz.lang_facts@v1", S(_f.Root, "schema"));
        Assert.Equal("csharp", S(_f.Root, "language"));
        Assert.Equal("pviz-csharp-extract", S(_f.Root["helper"]!.AsObject(), "name"));
        Assert.StartsWith("4.12.", S(_f.Root["helper"]!.AsObject(), "roslyn"));
        Assert.Equal("semantic", S(_f.Analysis, "mode"));
        Assert.Equal(1, (int)_f.Analysis["projects"]!);                    // the "<repository>" project
        Assert.Equal(1, (int)_f.Analysis["unresolved_type_references"]!);  // IMissingThing
        Assert.False((bool)_f.Analysis["semantic_memory_limit_reached"]!);
        Assert.False(Has(_f.Analysis, "preprocessor_symbols_defined"));
    }

    [Fact]
    public void File_record()
    {
        var file = _f.File("Model.cs");
        Assert.Equal("ok", S(file, "parse_status"));
        Assert.Equal("Demo.Model", S(file, "namespace"));
        var imports = file["imports"]!.AsArray().Select(i => S(i!.AsObject(), "name")).ToList();
        Assert.Equal(new List<string?> { "System", "System.Collections.Generic" }, imports);
        Assert.Equal("using", S(file["imports"]![0]!.AsObject(), "kind"));
    }

    [Theory]
    [InlineData("Demo.Model.IEntity", "interface")]
    [InlineData("Demo.Model.Order", "class")]
    [InlineData("Demo.Model.Point", "struct")]
    [InlineData("Demo.Model.Color", "enum")]
    [InlineData("Demo.Model.Money", "record")]
    public void Type_kinds(string id, string kind) => Assert.Equal(kind, S(_f.Type(id), "kind"));

    [Fact]
    public void Type_record_fields()
    {
        var order = _f.Type("Demo.Model.Order");
        Assert.Equal("Order", S(order, "name"));
        Assert.Equal(10, (int)order["line"]!);
        Assert.Equal(38, (int)order["end_line"]!);
        Assert.True((bool)order["partial"]!);
        Assert.False((bool)_f.Type("Demo.Model.Plain")["partial"]!);
        var attr = Assert.Single(order["attributes"]!.AsArray())!.AsObject();
        Assert.Equal("System.SerializableAttribute", S(attr, "name"));
    }

    [Fact]
    public void Repository_base_class_is_RESOLVED_extends()
    {
        var b = Base(_f.Type("Demo.Model.Order"), "EntityBase");
        Assert.Equal("extends", S(b, "relation"));
        Assert.Equal("Demo.Model.EntityBase", S(b, "id"));
        Assert.Equal("RESOLVED", S(b, "status"));
    }

    [Fact]
    public void Framework_interface_is_EXTERNAL_implements_with_generic_definition_id()
    {
        var b = Base(_f.Type("Demo.Model.Order"), "IComparable<Order>");
        Assert.Equal("implements", S(b, "relation"));
        Assert.Equal("System.IComparable<T>", S(b, "id"));
        Assert.Equal("EXTERNAL", S(b, "status"));
        var p = Base(_f.Type("Demo.Model.Point"), "IEquatable<Point>");
        Assert.Equal(("implements", "EXTERNAL"), (S(p, "relation"), S(p, "status")));
    }

    [Fact]
    public void Unknown_base_is_UNRESOLVED_with_null_id()
    {
        var b = Base(_f.Type("Demo.Model.Order"), "IMissingThing");
        Assert.Equal("UNRESOLVED", S(b, "status"));
        Assert.Null(b["id"]);
    }

    [Fact]
    public void Interface_bases_extend_and_class_implements_repository_interface()
    {
        var named = Base(_f.Type("Demo.Model.INamed"), "IEntity");
        Assert.Equal(("extends", "RESOLVED"), (S(named, "relation"), S(named, "status")));
        var eb = Base(_f.Type("Demo.Model.EntityBase"), "IEntity");
        Assert.Equal(("implements", "Demo.Model.IEntity"), (S(eb, "relation"), S(eb, "id")));
    }

    [Fact]
    public void Method_owner_visibility_static_and_attributes()
    {
        var cmp = _f.Method("Demo.Model.Order.CompareTo");
        Assert.Equal("CompareTo", S(cmp, "name"));
        Assert.Equal("Demo.Model.Order", S(cmp, "owner"));
        Assert.Equal("method", S(cmp, "kind"));
        Assert.Equal("public", S(cmp, "visibility"));
        Assert.False((bool)cmp["static"]!);
        var attr = Assert.Single(cmp["attributes"]!.AsArray())!.AsObject();
        Assert.Equal("System.ObsoleteAttribute", S(attr, "name"));
        Assert.Equal(new List<string?> { "\"old\"" }, Strs(attr, "args"));
        Assert.Equal(16, (int)attr["line"]!);
    }

    [Theory]
    [InlineData("Demo.Model.Order.Create", "internal", true)]
    [InlineData("Demo.Model.Order.Touch", "protected", false)]
    [InlineData("Demo.Model.Order.Hidden", null, false)]
    public void Method_visibility(string id, string? visibility, bool isStatic)
    {
        var m = _f.Method(id);
        Assert.Equal(visibility, S(m, "visibility"));
        Assert.Equal(isStatic, (bool)m["static"]!);
    }

    [Fact]
    public void Overloads_get_parameter_types_in_their_ids()
    {
        _f.Method("Demo.Model.Order.Overload(System.Int32)");
        _f.Method("Demo.Model.Order.Overload(System.String)");
        Assert.DoesNotContain(_f.All("methods"), m => S(m, "id") == "Demo.Model.Order.Overload");
    }

    [Fact]
    public void Constructors()
    {
        var ctor = _f.Method("Demo.Model.Order.<init>");
        Assert.Equal(("constructor", "<init>", "public"), (S(ctor, "kind"), S(ctor, "name"), S(ctor, "visibility")));
        var cctor = _f.Method("Demo.Model.Order.<clinit>");
        Assert.Equal(("constructor", "<clinit>"), (S(cctor, "kind"), S(cctor, "name")));   // was named "<init>"
        Assert.True((bool)cctor["static"]!);
    }

    [Fact]
    public void Destructors_and_operators_have_their_metadata_names()
    {
        // both used to be named "<init>" (their ids were already right)
        Assert.Equal(("method", "Finalize"), (S(_f.Method("Demo.Model.Special.Finalize"), "kind"), S(_f.Method("Demo.Model.Special.Finalize"), "name")));
        Assert.Equal("op_Addition", S(_f.Method("Demo.Model.Special.op_Addition"), "name"));
    }

    [Fact]
    public void Combined_accessibility_is_recorded_whole()
    {
        // the first keyword alone used to be recorded: "protected" and "private"
        Assert.Equal("protected internal", S(_f.Method("Demo.Model.Special.Shared"), "visibility"));
        Assert.Equal("private protected", S(_f.Method("Demo.Model.Special.Narrow"), "visibility"));
    }

    [Fact]
    public void An_unresolved_base_after_the_base_class_implements()
    {
        // an error type used to be "extends" in any position; only the first base of a class can be its base class
        Assert.Equal("implements", S(Base(_f.Type("Demo.Model.Order"), "IMissingThing"), "relation"));
    }

    [Fact]
    public void Record_primary_constructor()
    {
        var pc = _f.Method("Demo.Model.Money.<init>(System.Decimal,System.String)");
        Assert.True((bool)pc["primary"]!);
        Assert.Equal(("constructor", "Demo.Model.Money"), (S(pc, "kind"), S(pc, "owner")));
    }

    [Fact]
    public void Extension_method_is_marked()
    {
        Assert.True((bool)_f.Method("Demo.Model.OrderExtensions.Twice")["extension"]!);
        Assert.False(Has(_f.Method("Demo.Model.Order.Touch"), "extension"));
    }

    [Fact]
    public void Receiver_kind_this_for_unqualified_own_member()
    {
        var hidden = _f.Call(Run, "Hidden");
        Assert.Equal(("this", "Demo.Model.Order.Hidden"), (S(hidden, "receiver_kind"), S(hidden, "target")));
        Assert.False(Has(hidden, "receiver"));
        // an unqualified static own member stays "this"
        var create = _f.Calls(Run, "Create").Single(c => !Has(c, "receiver"));
        Assert.Equal("this", S(create, "receiver_kind"));
    }

    [Fact]
    public void Receiver_kind_class_for_static_repository_method_on_type_name()
    {
        var create = _f.Calls(Run, "Create").Single(c => S(c, "receiver") == "Order");
        Assert.Equal(("class", "Demo.Model.Order.Create"), (S(create, "receiver_kind"), S(create, "target")));
    }

    [Fact]
    public void Receiver_kind_expression_and_this_for_member_access()
    {
        var touches = _f.Calls(Run, "Touch");
        Assert.Equal(2, touches.Count);
        var other = touches.Single(c => S(c, "receiver") == "other");
        Assert.Equal(("expression", "Demo.Model.Order.Touch"), (S(other, "receiver_kind"), S(other, "target")));
        var self = touches.Single(c => S(c, "receiver") == "this");
        Assert.Equal("this", S(self, "receiver_kind"));
    }

    [Fact]
    public void Receiver_kind_parent_for_base_access()
    {
        var call = _f.Call("Demo.Model.Derived.Go", "Touch");
        Assert.Equal(("parent", "base", "Demo.Model.Order.Touch"), (S(call, "receiver_kind"), S(call, "receiver"), S(call, "target")));
    }

    [Fact]
    public void Receiver_kind_variable_for_local_function_and_delegate()
    {
        foreach (var name in new[] { "Local", "f" })
        {
            var call = _f.Call(Run, name);
            Assert.Equal("variable", S(call, "receiver_kind"));
            Assert.False(Has(call, "target"));
            Assert.False(Has(call, "external"));
        }
    }

    [Fact]
    public void Receiver_kind_new_for_object_creation()
    {
        var own = _f.Call("Demo.Model.Order.Create", "Order");
        Assert.Equal(("new", "Demo.Model.Order.<init>"), (S(own, "receiver_kind"), S(own, "target")));
        var list = _f.Call(Run, "List<int>");
        Assert.Equal(("new", "System.Collections.Generic.List<T>.<init>"), (S(list, "receiver_kind"), S(list, "external")));
    }

    [Fact]
    public void Implicit_constructor_of_repository_type()
    {
        var call = _f.Call(Run, "<init>");
        Assert.Equal(("new", "Demo.Model.Plain"), (S(call, "receiver_kind"), S(call, "receiver_type")));
        Assert.False(Has(call, "target"));
    }

    [Fact]
    public void External_static_call()
    {
        var call = _f.Call(Run, "WriteLine");
        Assert.Equal(("expression", "Console", "System.Console.WriteLine"),
                     (S(call, "receiver_kind"), S(call, "receiver"), S(call, "external")));
        Assert.Equal(36, (int)call["line"]!);
    }

    [Fact]
    public void References_list_repository_types_once_with_first_line()
    {
        var refs = _f.File("Model.cs")["references"]!.AsArray().Select(r => r!.AsObject())
            .ToDictionary(r => S(r, "id")!, r => (int)r["line"]!);
        Assert.Equal(11, refs["Demo.Model.EntityBase"]);
        Assert.Equal(7, refs["Demo.Model.IEntity"]);
        Assert.Equal(35, refs["Demo.Model.Plain"]);
        Assert.DoesNotContain("System.Console", refs.Keys);
        Assert.Equal(refs.Keys.OrderBy(k => k, StringComparer.Ordinal), refs.Keys);
    }
}
