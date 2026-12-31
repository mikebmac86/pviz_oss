# SPDX-License-Identifier: AGPL-3.0-only
"""Java calls through a qualified `super` or a qualified `this`.

`Iface.super.m()` names a default method of one of the caller's DIRECT superinterfaces: the interface's
own default, one it inherits from its own superinterface, or the one it overrides it with. The caller may
be a class, an interface (`default` body) or an anonymous class created from the interface. It is never
the caller's superclass method, and a qualifier that is an external interface names nothing in the
repository.

`Outer.this.m()` looks `m` up on the named enclosing class (not on the inner class that writes it, which
may declare a method of the same name): declared there, inherited from its superclass, a default of its
interfaces, or one overload chosen by the argument types. From a doubly nested class and from an
anonymous class too. A method of `java.lang.Object` or of an external superclass of the enclosing class
is not a repository method, whatever same-named methods other classes declare.

The cases this file first kept unasserted (`Outer.super.m()`, `Iface.super.m(arg)` among same-arity overloads,
`Iface.super.m()` of a default the interface declares itself while it extends an external interface) are
resolved since and asserted by the tests below.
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
    D + "Greeter.java": """\
package demo;

public interface Greeter {
    String name();

    default String greet() {
        return "Hello from " + name();
    }

    default String greet(String title) {
        return "Hello from " + title + " " + name();
    }

    default String sign(String text) {
        return text + " -- " + name();
    }

    default String sign(int copies) {
        return name() + " x" + copies;
    }
}
""",
    D + "Loud.java": """\
package demo;

public interface Loud {
    default String greet() {
        return "HELLO";
    }
}
""",
    D + "Formal.java": """\
package demo;

public interface Formal extends Greeter {
    @Override
    default String greet() {
        return "Dear guest, " + Greeter.super.greet(); // INTERFACE-CALLER
    }

    default String farewell() {
        return "Goodbye";
    }
}
""",
    D + "Base.java": """\
package demo;

public class Base {
    public String describe() {
        return "base";
    }

    public void reset() {
    }
}
""",
    D + "Host.java": """\
package demo;

public class Host extends Base implements Greeter, Loud {
    @Override
    public String name() {
        return "host";
    }

    @Override
    public String greet() {
        String plain = Greeter.super.greet(); // SUPER-DEFAULT
        String loud = Loud.super.greet(); // SUPER-OTHER-INTERFACE
        String titled = Greeter.super.greet("Dr."); // SUPER-BY-ARITY
        String signed = Greeter.super.sign("note"); // SUPER-SAME-ARITY
        return plain + loud + titled + signed;
    }

    @Override
    public String describe() {
        return super.describe() + greet(); // PLAIN-SUPER
    }

    class Badge {
        String text() {
            // Base.describe() on the enclosing Host instance
            return Host.super.describe(); // ENCLOSING-CLASS-SUPER
        }
    }
}
""",
    D + "Butler.java": """\
package demo;

public class Butler implements Formal {
    @Override
    public String name() {
        return "butler";
    }

    @Override
    public String greet() {
        return Formal.super.greet(); // SUPER-OVERRIDING-DEFAULT
    }

    @Override
    public String farewell() {
        return Formal.super.farewell() + Formal.super.greet("Sir"); // SUPER-OWN-AND-INHERITED
    }
}
""",
    D + "Desk.java": """\
package demo;

public class Desk {
    Greeter temporary(String who) {
        return new Greeter() {
            @Override
            public String name() {
                return who;
            }

            @Override
            public String greet() {
                return Greeter.super.greet() + "!"; // ANONYMOUS-CALLER
            }
        };
    }
}
""",
    # look-alikes: methods named like the external ones called below
    D + "Batch.java": """\
package demo;

public class Batch {
    public void forEach(Runnable step) {
        step.run();
    }

    public void clear() {
    }
}
""",
    D + "Shelf.java": """\
package demo;

import java.util.Collections;
import java.util.Iterator;
import java.util.function.Consumer;

public class Shelf implements Iterable<String> {
    @Override
    public Iterator<String> iterator() {
        return Collections.emptyIterator();
    }

    @Override
    public void forEach(Consumer<? super String> action) {
        Iterable.super.forEach(action); // SUPER-EXTERNAL-INTERFACE
    }
}
""",
    D + "Panel.java": """\
package demo;

public class Panel extends Base implements Greeter {
    @Override
    public String name() {
        return "panel";
    }

    void refresh() {
    }

    void record(String what) {
    }

    void record(int count) {
    }

    class Button {
        void refresh() {
        }

        void click() {
            Panel.this.refresh(); // QTHIS-OUTER
            this.refresh(); // THIS-INNER
            Button.this.refresh(); // QTHIS-SELF
            Panel.this.reset(); // QTHIS-INHERITED
            String text = Panel.this.greet(); // QTHIS-DEFAULT
            Panel.this.record("click"); // QTHIS-STRING
            Panel.this.record(1); // QTHIS-INT
            String id = Panel.this.toString(); // QTHIS-OBJECT-METHOD
        }

        class Icon {
            void draw() {
                Panel.this.refresh(); // QTHIS-TWO-LEVELS
                Button.this.refresh(); // QTHIS-MIDDLE
            }
        }
    }

    Runnable deferred() {
        return new Runnable() {
            @Override
            public void run() {
                Panel.this.refresh(); // QTHIS-FROM-ANONYMOUS
            }
        };
    }
}
""",
    D + "Stream.java": """package demo;

public interface Stream extends Iterable<String> {
    default int count() {
        int total = 0;
        for (String item : this) {
            total += item.length();
        }
        return total;
    }
}
""",
    D + "Inbox.java": """package demo;

import java.util.Collections;
import java.util.Iterator;

public class Inbox implements Stream {
    @Override
    public Iterator<String> iterator() {
        return Collections.emptyIterator();
    }

    @Override
    public int count() {
        return Stream.super.count() + 1; // SUPER-INTERFACE-WITH-EXTERNAL-PARENT
    }
}
""",
    D + "Archive.java": """package demo;

public class Archive extends Registry {
    void wipe() {
        super.clear(); // SUPER-EXTERNAL-GRANDPARENT
    }
}
""",
    D + "Registry.java": """\
package demo;

import java.util.ArrayList;

public class Registry extends ArrayList<String> {
    class Cursor {
        void rewind() {
            Registry.this.clear(); // QTHIS-EXTERNAL-SUPERCLASS
        }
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
    tmp = tmp_path_factory.mktemp("java-qualified-super-this")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg50-java-qualified-super-this")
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


def _sym(file, member):
    return f"{D}{file}#demo.{member}"


def _resolved(row, callee, caller=None, reason=None):
    assert (row["status"], row["callee_symbol"]) == ("RESOLVED_INTERNAL", callee), row
    if caller:
        assert row["caller_symbol"] == caller, row
    if reason:
        assert row["reason"] == reason, row


def _open(row):
    assert row["status"] != "RESOLVED_INTERNAL" and not row.get("callee_symbol"), row
    assert not row.get("possible_callee_symbols"), row


GREET = _sym("Greeter.java", "Greeter.greet()")
GREET_TITLED = _sym("Greeter.java", "Greeter.greet(String)")
SUPER_DEFAULT = "java_interface_qualified_super_default_call"


# ------------------------------------------------------------------------------ Iface.super.m()

def test_interface_super_calls_the_default_of_the_named_interface(calls):
    host = _sym("Host.java", "Host.greet")
    _resolved(calls("Host.java", "SUPER-DEFAULT", "greet"), GREET, host, SUPER_DEFAULT)
    # the same name in the other direct superinterface: the qualifier decides
    _resolved(calls("Host.java", "SUPER-OTHER-INTERFACE", "greet"), _sym("Loud.java", "Loud.greet"), host,
              SUPER_DEFAULT)


def test_interface_super_overload_is_chosen_by_argument_count(calls):
    _resolved(calls("Host.java", "SUPER-BY-ARITY", "greet"), GREET_TITLED, _sym("Host.java", "Host.greet"))


def test_interface_super_reaches_own_overriding_and_inherited_defaults(calls):
    # Formal overrides Greeter.greet(): Formal.super.greet() is Formal's, not Greeter's
    _resolved(calls("Butler.java", "SUPER-OVERRIDING-DEFAULT", "greet"), _sym("Formal.java", "Formal.greet"),
              _sym("Butler.java", "Butler.greet"), SUPER_DEFAULT)
    _resolved(calls("Butler.java", "SUPER-OWN-AND-INHERITED", "farewell"), _sym("Formal.java", "Formal.farewell"))
    # greet(String) is not overridden by Formal: it is the one Formal inherits from Greeter
    _resolved(calls("Butler.java", "SUPER-OWN-AND-INHERITED", "greet"), GREET_TITLED)


def test_interface_super_from_an_interface_and_from_an_anonymous_class(calls):
    _resolved(calls("Formal.java", "INTERFACE-CALLER", "greet"), GREET, _sym("Formal.java", "Formal.greet"))
    _resolved(calls("Desk.java", "ANONYMOUS-CALLER", "greet"), GREET, _sym("Desk.java", "Desk$1.greet"),
              SUPER_DEFAULT)


def test_plain_super_is_the_superclass_method(calls):
    _resolved(calls("Host.java", "PLAIN-SUPER", "describe"), _sym("Base.java", "Base.describe"),
              _sym("Host.java", "Host.describe"), "java_super_qualified_method_call")
    _resolved(calls("Host.java", "PLAIN-SUPER", "greet"), _sym("Host.java", "Host.greet"))


def test_super_of_an_external_interface_is_not_a_repository_method(calls):
    # Iterable.forEach, not the unrelated demo.Batch.forEach
    _open(calls("Shelf.java", "SUPER-EXTERNAL-INTERFACE", "forEach"))


def test_super_method_of_an_external_ancestor_is_not_a_repository_method(calls):
    # Archive extends Registry extends ArrayList: ArrayList.clear, not the unrelated demo.Batch.clear
    _open(calls("Archive.java", "SUPER-EXTERNAL-GRANDPARENT", "clear"))


# ------------------------------------------------------------------------------ Outer.this.m()

BUTTON_REFRESH = _sym("Panel.java", "Panel.Button.refresh")
PANEL_REFRESH = _sym("Panel.java", "Panel.refresh")
CLICK = _sym("Panel.java", "Panel.Button.click")


def test_qualified_this_names_the_enclosing_class_not_the_inner_one(calls):
    _resolved(calls("Panel.java", "QTHIS-OUTER", "refresh"), PANEL_REFRESH, CLICK, "java_qualified_this_method_call")
    _resolved(calls("Panel.java", "THIS-INNER", "refresh"), BUTTON_REFRESH, CLICK)
    _resolved(calls("Panel.java", "QTHIS-SELF", "refresh"), BUTTON_REFRESH, CLICK)


def test_qualified_this_finds_inherited_members_of_the_enclosing_class(calls):
    _resolved(calls("Panel.java", "QTHIS-INHERITED", "reset"), _sym("Base.java", "Base.reset"), CLICK,
              "java_qualified_this_method_call")
    _resolved(calls("Panel.java", "QTHIS-DEFAULT", "greet"), GREET, CLICK,
              "java_qualified_this_interface_default_call")


def test_qualified_this_overload_is_chosen_by_argument_types(calls):
    _resolved(calls("Panel.java", "QTHIS-STRING", "record"), _sym("Panel.java", "Panel.record(String)"), CLICK,
              "java_overload_resolved_by_argument_types")
    _resolved(calls("Panel.java", "QTHIS-INT", "record"), _sym("Panel.java", "Panel.record(int)"), CLICK,
              "java_overload_resolved_by_argument_types")


def test_qualified_this_from_deeper_scopes(calls):
    draw = _sym("Panel.java", "Panel.Button.Icon.draw")
    _resolved(calls("Panel.java", "QTHIS-TWO-LEVELS", "refresh"), PANEL_REFRESH, draw)
    _resolved(calls("Panel.java", "QTHIS-MIDDLE", "refresh"), BUTTON_REFRESH, draw)
    _resolved(calls("Panel.java", "QTHIS-FROM-ANONYMOUS", "refresh"), PANEL_REFRESH,
              _sym("Panel.java", "Panel$1.run"), "java_qualified_this_method_call")


def test_qualified_this_object_and_external_superclass_methods_are_not_repository_methods(calls):
    # java.lang.Object's method, as on a typed receiver (it was UNRESOLVED java_qualified_this_method_not_found)
    row = calls("Panel.java", "QTHIS-OBJECT-METHOD", "toString")
    assert (row["status"], row["reason"]) == ("EXTERNAL", "java_typed_receiver_object_method"), row
    # ArrayList.clear on the enclosing Registry, not the unrelated demo.Batch.clear
    _open(calls("Registry.java", "QTHIS-EXTERNAL-SUPERCLASS", "clear"))


def test_interface_super_among_overloads_of_one_arity_is_chosen_by_the_argument_type(calls):
    """`Greeter.super.sign("note")` with `sign(String)` and `sign(int)`: the argument types were not consulted
    for a qualified super call (AMBIGUOUS java_overload_ambiguous_interface_method)."""
    row = calls("Host.java", "SUPER-SAME-ARITY", "sign")
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"].startswith(D + "Greeter.java#"), row
    assert "sign(String)" in row["callee_symbol"], row


def test_an_interface_s_own_default_decides_although_it_extends_an_external_interface(calls):
    """`Stream.super.count()` where `Stream extends Iterable<String>` declares `count()` itself: its own
    declaration overrides anything inherited, so the unknown members of Iterable do not matter."""
    row = calls("Inbox.java", "SUPER-INTERFACE-WITH-EXTERNAL-PARENT", "count")
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"].startswith(D + "Stream.java#"), row


def test_a_super_call_qualified_by_an_enclosing_class_is_that_classes_superclass_member(calls):
    """Open defect D4: `Host.super.describe()` inside `Host.Badge` (it was UNRESOLVED, not modeled)."""
    row = calls("Host.java", "ENCLOSING-CLASS-SUPER", "describe")
    assert (row["status"], row["reason"]) == ("RESOLVED_INTERNAL", "java_enclosing_class_super_method_call"), row
    assert row["callee_symbol"].endswith("Base.describe"), row


def test_a_super_call_that_only_an_outside_superclass_can_supply_is_external(calls):
    """Open defect M5: `super.clear()` in `Archive extends Registry extends java.util.ArrayList`; no class of
    the repository declares `clear`, so it is ArrayList's (it was AMBIGUOUS, method not found)."""
    row = calls("Archive.java", "SUPER-EXTERNAL-GRANDPARENT", "clear")
    assert (row["status"], row["reason"]) == ("EXTERNAL", "java_super_external_superclass_method_call"), row
