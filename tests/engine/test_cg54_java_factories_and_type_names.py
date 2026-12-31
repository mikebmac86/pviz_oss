# SPDX-License-Identifier: AGPL-3.0-only
"""Java receivers typed by a factory result, and which type a written type name denotes.

Factory results. `var w = Widgets.create(); w.render();` has no written type: the receiver is typed by
what the factory provably constructs (every return is `new Widget()`, or a local constructed once and
returned, or all branches agree). The factory may be a static method of a same-package or an imported
class, the caller's own method (bare or through `this`), and may return a same-package, an imported or
a nested class; an alias of the variable and a use inside a loop keep the binding. A factory of an
external class, or a repository factory constructing an external class, types nothing in the repository.

Type names. Inside a class its own member type; `Outer.Inner` and a fully qualified repository name;
a local class whose name some unrelated class also uses for a member type (also inside a class with an
external superclass); a same-package supertype. `new` of a `java.lang` class or of a fully qualified
external class is EXTERNAL.

Negative cases: a supertype or variable type imported from an external package is not the same-named
type of the caller's own package (`import org.vendor.core.Base` next to `demo.Base`); a local class
shadowing an inherited member type is not that member type; a class declared in two source sets is not
resolved to either of them.

The cases this file first kept unasserted (a `var` reassigned under a condition, a member type inherited from the
superclass, a static method called through the name of a subclass) are resolved since and asserted below.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
D = "src/main/java/demo/"

FILES = {
    D + "Renderable.java": """\
package demo;

public interface Renderable {
    void render();
}
""",
    D + "Widget.java": """\
package demo;

public class Widget implements Renderable {
    public Widget() {
    }

    @Override
    public void render() {
    }

    public Widget normalize() {
        return this;
    }

    public void clear() {
    }
}
""",
    D + "Shapes.java": """package demo;

public class Shapes {
    public static Widget square() {
        return new Widget();
    }
}
""",
    D + "RoundShapes.java": """package demo;

public class RoundShapes extends Shapes {
    public static Widget circle() {
        return new Widget();
    }
}
""",
    D + "Gadget.java": """\
package demo;

public class Gadget implements Renderable {
    @Override
    public void render() {
    }
}
""",
    D + "Widgets.java": """\
package demo;

import demo.parts.Bolt;
import java.util.ArrayList;
import java.util.List;

public final class Widgets {
    private Widgets() {
    }

    public static Bolt fastener() {
        return new Bolt();
    }

    public static List<String> names() {
        return new ArrayList<>();
    }

    public static Widget create() {
        return new Widget();
    }

    public static Widget configured() {
        Widget widget = new Widget();
        widget.render();
        return widget;
    }

    public static Renderable either(boolean large) {
        if (large) {
            return new Widget();
        }
        return new Widget();
    }

    public static Renderable pick(boolean large) {
        if (large) {
            return new Widget();
        }
        return new Gadget();
    }
}
""",
    D + "parts/Bolt.java": """\
package demo.parts;

public class Bolt {
    public void tighten() {
    }
}
""",
    D + "parts/Parts.java": """\
package demo.parts;

public final class Parts {
    private Parts() {
    }

    public static Bolt bolt() {
        return new Bolt();
    }

    public static Nut nut() {
        return new Nut();
    }

    public static class Nut {
        public void tighten() {
        }
    }
}
""",
    D + "Screen.java": """\
package demo;

import demo.parts.Parts;
import java.nio.file.Paths;

public class Screen {
    Widget local() {
        return new Widget();
    }

    void fromStatic() {
        var widget = Widgets.create();
        widget.render(); // FACTORY-STATIC
    }

    void fromLocalReturn() {
        var widget = Widgets.configured();
        widget.render(); // FACTORY-LOCAL-RETURN
    }

    void fromOwn() {
        var widget = local();
        widget.render(); // FACTORY-OWN
    }

    void fromThis() {
        var widget = this.local();
        widget.render(); // FACTORY-THIS
    }

    void fromAlias() {
        var widget = Widgets.create();
        var alias = widget;
        alias.render(); // FACTORY-ALIAS
    }

    void fromAgreeingBranches(boolean large) {
        var shape = Widgets.either(large);
        shape.render(); // FACTORY-BRANCHES-AGREE
    }

    void fromDifferingBranches(boolean large) {
        var shape = Widgets.pick(large);
        // the variable is a Renderable (the declared return type of `pick`), so the call is
        // Renderable.render() dispatched to Widget or Gadget
        shape.render(); // FACTORY-BRANCHES-DIFFER
    }

    void fromImported() {
        var bolt = Parts.bolt();
        bolt.tighten(); // FACTORY-IMPORTED
    }

    void fromNested() {
        var nut = Parts.nut();
        nut.tighten(); // FACTORY-NESTED-TYPE
    }

    void fromImportedType() {
        var bolt = Widgets.fastener();
        bolt.tighten(); // FACTORY-IMPORTED-TYPE
    }

    void fromExternalType() {
        var names = Widgets.names();
        names.clear(); // FACTORY-OF-EXTERNAL-TYPE
    }

    void fromSubclassName() {
        Widget round = RoundShapes.square(); // STATIC-INHERITED-THROUGH-SUBCLASS
        round.render();
    }

    void fromExternal() {
        var path = Paths.get("screen");
        path.normalize(); // FACTORY-EXTERNAL
    }

    void typed() {
        Widget widget = Widgets.create();
        widget.render(); // TYPED-LOCAL
    }

    void chained() {
        Widgets.create().render(); // CHAINED
    }

    void reassigned(boolean large) {
        var widget = Widgets.create();
        if (large) {
            widget = local();
        }
        widget.render(); // FACTORY-REASSIGNED
    }

    void reassignedNew(boolean again) {
        var made = new Widget();
        if (again) {
            made = new Widget();
        }
        made.render(); // NEW-REASSIGNED
    }

    void inLoop(int times) {
        var widget = Widgets.create();
        for (int i = 0; i < times; i++) {
            widget.render(); // FACTORY-IN-LOOP
        }
    }
}
""",
    D + "Graph.java": """\
package demo;

public class Graph {
    public static class Node {
        public String label() {
            return "node";
        }
    }

    protected Node root() {
        return new Node(); // NEW-OWN-MEMBER-TYPE
    }

    String rootLabel() {
        return root().label(); // OWN-MEMBER-TYPE-RESULT
    }
}
""",
    D + "Table.java": """\
package demo;

public class Table {
    public static class Row {
        public String cells() {
            return "table";
        }
    }

    String first() {
        Row row = new Row();
        return row.cells(); // MEMBER-TYPE-RECEIVER
    }
}
""",
    D + "Tree.java": """\
package demo;

public class Tree extends Graph {
    String top() {
        Node node = root(); // INHERITED-METHOD
        return node.label(); // INHERITED-MEMBER-TYPE-RECEIVER
    }

    String fresh() {
        Node node = new Node(); // NEW-INHERITED-MEMBER-TYPE
        String qualified = new Graph.Node().label(); // QUALIFIED-MEMBER-TYPE
        return node + qualified;
    }

    String localRow() {
        class Row {
            String cells() {
                return "local";
            }
        }
        return new Row().cells(); // LOCAL-NOT-AN-INHERITED-MEMBER
    }

    String localNode() {
        class Node {
            String label() {
                return "local";
            }
        }
        // The local Node shadows the inherited Graph.Node here. The analyzer does not decide between
        // them (UNRESOLVED); only "not Graph.Node" is asserted.
        return new Node().label(); // LOCAL-SHADOWS-INHERITED-MEMBER
    }
}
""",
    D + "Listener.java": """\
package demo;

public interface Listener {
    default void onEvent(String event) {
    }
}
""",
    D + "Base.java": """\
package demo;

public class Base {
    public String describe() {
        return "base";
    }
}
""",
    D + "VendorBridge.java": """\
package demo;

import org.vendor.events.Listener;

public class VendorBridge implements Listener {
    void forward() {
        onEvent("forwarded"); // EXTERNAL-INTERFACE-SAME-NAME
    }

    Listener inline() {
        return new Listener() {
            void again() {
                onEvent("again"); // ANONYMOUS-EXTERNAL-INTERFACE-SAME-NAME
            }
        };
    }
}
""",
    D + "VendorRelay.java": """\
package demo;

import org.vendor.events.Listener;

public class VendorRelay implements Listener {
    @Override
    public void onEvent(String event) {
        Listener.super.onEvent(event); // EXTERNAL-INTERFACE-SUPER-SAME-NAME
    }
}
""",
    D + "VendorJob.java": """\
package demo;

import org.vendor.core.Base;

public class VendorJob extends Base {
    String run() {
        String own = describe(); // EXTERNAL-SUPERCLASS-SAME-NAME
        return own + super.describe(); // EXTERNAL-SUPER-SAME-NAME
    }

    String typed(Base other) {
        return other.describe(); // EXTERNAL-TYPE-SAME-NAME
    }

    String rows() {
        class Row {
            String cells() {
                return "vendor";
            }
        }
        return new Row().cells(); // LOCAL-IN-CLASS-WITH-EXTERNAL-SUPERCLASS
    }
}
""",
    D + "LocalJob.java": """\
package demo;

public class LocalJob extends Base implements Listener {
    String run() {
        onEvent("local"); // SAME-PACKAGE-INTERFACE
        return describe(); // SAME-PACKAGE-SUPERCLASS
    }
}
""",
    D + "Builders.java": """\
package demo;

public class Builders {
    String build() {
        StringBuilder text = new StringBuilder(); // NEW-JAVA-LANG
        java.util.ArrayList<String> items = new java.util.ArrayList<>(); // NEW-QUALIFIED-JDK
        demo.parts.Bolt bolt = new demo.parts.Bolt(); // NEW-QUALIFIED-INTERNAL
        bolt.tighten(); // QUALIFIED-INTERNAL-RECEIVER
        Widget widget = new Widget(); // NEW-SAME-PACKAGE
        new Widget().render(); // NEW-RECEIVER
        StringBuilder joined = new StringBuilder().append("x"); // NEW-EXTERNAL-RECEIVER
        int count = items.size(); // QUALIFIED-JDK-RECEIVER
        if (count > 9) {
            throw new IllegalStateException("too many"); // NEW-JAVA-LANG-EXCEPTION
        }
        Object clock = new org.vendor.core.Clock(); // NEW-QUALIFIED-VENDOR
        return text.toString() + count + widget + joined + clock;
    }
}
""",
    "src/free/java/demo/Flags.java": """\
package demo;

public class Flags {
    public static boolean premium() {
        return false;
    }
}
""",
    "src/paid/java/demo/Flags.java": """\
package demo;

public class Flags {
    public static boolean premium() {
        return true;
    }
}
""",
    D + "Gate.java": """\
package demo;

public class Gate {
    boolean open() {
        return Flags.premium(); // TYPE-DECLARED-TWICE
    }
}
""",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("java-factories-type-names")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg54-java-factories-type-names")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    graph = bundle["call_graph"]
    rows = []
    for edge in graph["edges"]:
        name = edge["callee_symbol"].rsplit("#", 1)[-1].split("(", 1)[0].rsplit(".", 1)[-1]
        rows.extend(dict(edge, status="RESOLVED_INTERNAL", line=n, callee_name=name) for n in set(edge["lines"]))
    for bucket in ("unresolved", "ambiguous", "external"):
        rows.extend(dict(d, status=bucket.upper()) for d in graph["diagnostics"][bucket])

    def at(file, marker, name):
        rel = D + file
        line = next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if ln.endswith("// " + marker))
        on_line = [r for r in rows if r["caller_symbol"].startswith(rel + "#") and r["line"] == line]
        hits = [r for r in on_line if r["callee_name"] == name]
        assert len(hits) == 1, (marker, name, on_line)
        return hits[0]

    return at


def _resolved(row, callee, caller=None, reason=None):
    assert (row["status"], row["callee_symbol"]) == ("RESOLVED_INTERNAL", callee), row
    if caller:
        assert row["caller_symbol"] == caller, row
    if reason:
        assert row["reason"] == reason, row


def _open(row):
    assert row["status"] != "RESOLVED_INTERNAL" and not row.get("callee_symbol"), row
    assert not row.get("possible_callee_symbols"), row


def _external(row):
    assert row["status"] == "EXTERNAL" and not row.get("callee_symbol"), row


SCREEN = D + "Screen.java#demo.Screen"
WIDGET = D + "Widget.java#demo.Widget"
GRAPH = D + "Graph.java#demo.Graph"
TREE = D + "Tree.java#demo.Tree"
BOLT = D + "parts/Bolt.java#demo.parts.Bolt"
BUILD = D + "Builders.java#demo.Builders.build"
FACTORY = "java_factory_receiver_call"


# ------------------------------------------------------------------------------ factory results

@pytest.mark.parametrize("marker, caller", [
    ("FACTORY-STATIC", "fromStatic"),                  # every return is `new Widget()`
    ("FACTORY-LOCAL-RETURN", "fromLocalReturn"),       # a local constructed once, then returned
    ("FACTORY-OWN", "fromOwn"),                        # the caller's own method
    ("FACTORY-THIS", "fromThis"),
    ("FACTORY-ALIAS", "fromAlias"),                    # `var alias = widget;`
    ("FACTORY-BRANCHES-AGREE", "fromAgreeingBranches"),  # declared Renderable, both branches construct Widget
    ("FACTORY-IN-LOOP", "inLoop"),
])
def test_var_receiver_is_typed_by_what_the_factory_constructs(calls, marker, caller):
    _resolved(calls("Screen.java", marker, "render"), WIDGET + ".render", f"{SCREEN}.{caller}", FACTORY)


def test_factory_of_an_imported_class_and_factory_of_a_nested_class(calls):
    _resolved(calls("Screen.java", "FACTORY-IMPORTED", "tighten"), BOLT + ".tighten", SCREEN + ".fromImported",
              FACTORY)
    _resolved(calls("Screen.java", "FACTORY-NESTED-TYPE", "tighten"),
              D + "parts/Parts.java#demo.parts.Parts.Nut.tighten", SCREEN + ".fromNested", FACTORY)


def test_factory_whose_file_imports_the_constructed_class(calls):
    _resolved(calls("Screen.java", "FACTORY-IMPORTED-TYPE", "tighten"), BOLT + ".tighten",
              SCREEN + ".fromImportedType", FACTORY)


def test_external_factory_or_external_product_types_nothing_in_the_repository(calls):
    # java.nio.file.Path.normalize, not the unrelated demo.Widget.normalize
    _open(calls("Screen.java", "FACTORY-EXTERNAL", "normalize"))
    # Widgets.names() constructs a java.util.ArrayList: ArrayList.clear, not demo.Widget.clear
    _open(calls("Screen.java", "FACTORY-OF-EXTERNAL-TYPE", "clear"))


def test_written_type_and_chained_call_on_a_factory_result(calls):
    _resolved(calls("Screen.java", "TYPED-LOCAL", "render"), WIDGET + ".render", SCREEN + ".typed",
              "java_typed_receiver_method_call")
    _resolved(calls("Screen.java", "CHAINED", "create"), D + "Widgets.java#demo.Widgets.create", SCREEN + ".chained",
              "java_class_qualified_method_call")
    _resolved(calls("Screen.java", "CHAINED", "render"), WIDGET + ".render", SCREEN + ".chained",
              "java_call_result_receiver_method_call")


# ------------------------------------------------------------------------------ member, local and qualified type names

def test_own_member_type(calls):
    _resolved(calls("Graph.java", "OWN-MEMBER-TYPE-RESULT", "root"), GRAPH + ".root", GRAPH + ".rootLabel")
    _resolved(calls("Graph.java", "OWN-MEMBER-TYPE-RESULT", "label"), GRAPH + ".Node.label", GRAPH + ".rootLabel",
              "java_call_result_receiver_method_call")
    table = D + "Table.java#demo.Table"
    _resolved(calls("Table.java", "MEMBER-TYPE-RECEIVER", "cells"), table + ".Row.cells", table + ".first",
              "java_typed_receiver_method_call")


def test_inherited_method_and_qualified_member_type(calls):
    _resolved(calls("Tree.java", "INHERITED-METHOD", "root"), GRAPH + ".root", TREE + ".top",
              "java_inherited_superclass_method_call")
    _resolved(calls("Tree.java", "QUALIFIED-MEMBER-TYPE", "label"), GRAPH + ".Node.label", TREE + ".fresh",
              "java_constructed_receiver_method_call")


def test_local_class_named_like_a_member_type_of_an_unrelated_class(calls):
    # Table.Row is not in scope in Tree: `Row` is the local class
    _resolved(calls("Tree.java", "LOCAL-NOT-AN-INHERITED-MEMBER", "cells"), TREE + "$1Row.cells", TREE + ".localRow",
              "java_constructed_receiver_method_call")
    # the same inside a class whose superclass is external: Table.Row is not in scope there either
    vendor = D + "VendorJob.java#demo.VendorJob"
    _resolved(calls("VendorJob.java", "LOCAL-IN-CLASS-WITH-EXTERNAL-SUPERCLASS", "cells"), vendor + "$1Row.cells",
              vendor + ".rows", "java_constructed_receiver_method_call")


def test_local_class_shadowing_an_inherited_member_type_is_not_that_member_type(calls):
    row = calls("Tree.java", "LOCAL-SHADOWS-INHERITED-MEMBER", "label")
    symbols = [row.get("callee_symbol") or ""] + list(row.get("possible_callee_symbols") or [])
    assert GRAPH + ".Node.label" not in symbols, row


def test_fully_qualified_repository_type(calls):
    _resolved(calls("Builders.java", "QUALIFIED-INTERNAL-RECEIVER", "tighten"), BOLT + ".tighten", BUILD,
              "java_typed_receiver_method_call")


# ------------------------------------------------------------------------------ constructed types

def test_constructing_repository_classes(calls):
    _resolved(calls("Builders.java", "NEW-SAME-PACKAGE", "<init>"), WIDGET + ".<init>", BUILD,
              "java_constructor_call")
    _resolved(calls("Builders.java", "NEW-RECEIVER", "<init>"), WIDGET + ".<init>", BUILD)
    _resolved(calls("Builders.java", "NEW-RECEIVER", "render"), WIDGET + ".render", BUILD,
              "java_constructed_receiver_method_call")


def test_constructing_jdk_classes_is_external(calls):
    _external(calls("Builders.java", "NEW-JAVA-LANG", "<init>"))
    _external(calls("Builders.java", "NEW-QUALIFIED-JDK", "<init>"))
    _external(calls("Builders.java", "NEW-JAVA-LANG-EXCEPTION", "<init>"))
    _external(calls("Builders.java", "NEW-QUALIFIED-VENDOR", "<init>"))
    _external(calls("Builders.java", "NEW-EXTERNAL-RECEIVER", "<init>"))
    _external(calls("Builders.java", "NEW-EXTERNAL-RECEIVER", "append"))
    _open(calls("Builders.java", "QUALIFIED-JDK-RECEIVER", "size"))


# ------------------------------------------------------------------------------ same simple name, other type

def test_same_package_supertypes(calls):
    run = D + "LocalJob.java#demo.LocalJob.run"
    _resolved(calls("LocalJob.java", "SAME-PACKAGE-INTERFACE", "onEvent"), D + "Listener.java#demo.Listener.onEvent",
              run, "java_inherited_interface_default_method_call")
    _resolved(calls("LocalJob.java", "SAME-PACKAGE-SUPERCLASS", "describe"), D + "Base.java#demo.Base.describe", run,
              "java_inherited_superclass_method_call")


def test_an_imported_external_supertype_is_not_the_same_named_type_of_the_package(calls):
    # `import org.vendor.events.Listener` / `import org.vendor.core.Base` next to demo.Listener / demo.Base
    _open(calls("VendorBridge.java", "EXTERNAL-INTERFACE-SAME-NAME", "onEvent"))
    _open(calls("VendorRelay.java", "EXTERNAL-INTERFACE-SUPER-SAME-NAME", "onEvent"))
    _open(calls("VendorBridge.java", "ANONYMOUS-EXTERNAL-INTERFACE-SAME-NAME", "onEvent"))
    _open(calls("VendorJob.java", "EXTERNAL-SUPERCLASS-SAME-NAME", "describe"))
    _open(calls("VendorJob.java", "EXTERNAL-SUPER-SAME-NAME", "describe"))
    _external(calls("VendorJob.java", "EXTERNAL-TYPE-SAME-NAME", "describe"))


def test_a_class_declared_in_two_source_sets_is_not_resolved_to_either(calls):
    row = calls("Gate.java", "TYPE-DECLARED-TWICE", "premium")
    assert row["status"] == "AMBIGUOUS" and not row.get("callee_symbol"), row


def test_a_static_method_called_through_a_subclass_name_is_the_superclass_method(calls):
    """`RoundShapes.square()` with `RoundShapes extends Shapes` and `square` declared only in Shapes: a static
    method is inherited. Only the named class was looked at (UNRESOLVED java_qualified_target_method_not_found)."""
    _resolved(calls("Screen.java", "STATIC-INHERITED-THROUGH-SUBCLASS", "square"),
              D + "Shapes.java#demo.Shapes.square")


def test_a_member_type_inherited_from_the_superclass_is_in_scope_in_the_class_body(calls):
    """`Node node = root(); node.label()` and `new Node()` in `Tree extends Graph`, where Graph declares
    `static class Node`: the inherited member type was not found (UNRESOLVED unknown receiver /
    java_constructor_type_unresolved). A local class of the same name still takes precedence."""
    _resolved(calls("Tree.java", "INHERITED-MEMBER-TYPE-RECEIVER", "label"), D + "Graph.java#demo.Graph.Node.label")
    made = calls("Tree.java", "NEW-INHERITED-MEMBER-TYPE", "<init>")
    # Graph.Node declares no constructor: the construction is known, its target is the implicit one
    assert (made["status"], made["reason"]) == ("RESOLVED_INTERNAL", "java_implicit_default_constructor_call"), made
    assert made["callee_symbol"].endswith("Graph.Node.<init>"), made
    shadowed = calls("Tree.java", "LOCAL-SHADOWS-INHERITED-MEMBER", "label")
    assert shadowed["status"] != "RESOLVED_INTERNAL", shadowed


def test_a_receiver_declared_with_a_full_jdk_type_name_is_external(calls):
    """`java.util.ArrayList<String> items = ..; items.size()`: the declared type is written with its package.
    It was UNRESOLVED (java_unknown_receiver_or_local_variable) although `new java.util.ArrayList<>()` on the
    same line was already EXTERNAL."""
    row = calls("Builders.java", "QUALIFIED-JDK-RECEIVER", "size")
    assert row["status"] == "EXTERNAL" and not row.get("callee_symbol"), row


def test_a_var_local_is_what_its_initializer_call_is_declared_to_return(calls):
    """Open defect D8. `var shape = Widgets.pick(large);` where the factory's branches construct different
    classes: no producer hint types the variable, but `pick` is declared to return Renderable, so the call is
    Renderable.render (dispatched). `var names = Widgets.names();` is a java.util.List: external."""
    row = calls("Screen.java", "FACTORY-BRANCHES-DIFFER", "render")
    assert (row["status"], row["callee_symbol"]) == ("RESOLVED_INTERNAL", D + "Renderable.java#demo.Renderable.render"), row
    assert row["reason"].startswith("java_call_result_receiver"), row
    row = calls("Screen.java", "FACTORY-OF-EXTERNAL-TYPE", "clear")
    assert (row["status"], row["reason"]) == ("EXTERNAL", "java_call_result_receiver_external_type"), row
    # a `var` assigned again keeps the static type of its initializer (JLS 14.4.1); it was UNRESOLVED
    _resolved(calls("Screen.java", "FACTORY-REASSIGNED", "render"), WIDGET + ".render", SCREEN + ".reassigned",
              "java_call_result_receiver_method_call")
    # with `new T(..)` as initializer the type is written there
    _resolved(calls("Screen.java", "NEW-REASSIGNED", "render"), WIDGET + ".render", SCREEN + ".reassignedNew")
