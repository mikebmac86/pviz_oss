# SPDX-License-Identifier: AGPL-3.0-only
"""Java local classes and anonymous classes.

Local classes (declared inside a method). The class is known only inside that method: `new Line(..)`,
a variable of type `Line`, a static member `Line.of(..)` and `new Line(..).m()` name the local class of
THAT method (another method may declare its own `Line`). Inside the class, calls reach its own members;
a local class extending another local class inherits from it (`super(..)`, `super.m()`, an inherited
call), and one implementing a repository interface reaches its defaults (`Iface.super.m()`, an inherited
default, its own override). Where no local class of the name is visible, the name is the top-level class
as usual.

Anonymous classes. A body created from a repository interface calls its own members and the interface's
default methods (bare and through `this`); one created from a repository class (or from a local class)
calls `super.m()` and inherited members of that class; one created from an external interface still
calls its own members. A lambda is not a class: its calls belong to the method that writes it.

Negative cases: a local class that shadows a top-level class of the same name is never that top-level
class; a call on a captured variable of an external type is not the same-named method of the enclosing
class.

An unqualified call from an anonymous class of a JDK interface to a method of the enclosing class resolves
(2026-12-02: the helper reads the JDK type's members by reflection). Local classes, and anonymous classes of a fully known
type, reach the enclosing class's methods since (asserted below).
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
    D + "Entry.java": """\
package demo;

public class Entry {
    public int size() {
        return 1;
    }

    public String label() {
        return "entry";
    }
}
""",
    D + "Base.java": """\
package demo;

public class Base {
    public String describe() {
        return "base " + tag();
    }

    protected String tag() {
        return "#";
    }
}
""",
    D + "Greeter.java": """\
package demo;

public interface Greeter {
    String name();

    default String greet() {
        return "Hello from " + name();
    }

    default String farewell() {
        return "Goodbye from " + name();
    }
}
""",
    D + "Report.java": """\
package demo;

import java.util.List;

public class Report {
    String render(List<String> rows) {
        class Line {
            private final String text;

            Line(String text) {
                this.text = text;
            }

            String format() {
                return indent(text); // LOCAL-OWN-METHOD
            }

            String indent(String value) {
                return "  " + value;
            }

            static Line of(String text) {
                return new Line(text); // LOCAL-NEW-INSIDE
            }
        }
        class Heading extends Line {
            Heading(String text) {
                super(text); // LOCAL-SUPER-CTOR
            }

            String title() {
                return format().trim(); // LOCAL-INHERITED
            }

            @Override
            String indent(String value) {
                return super.indent(value) + ":"; // LOCAL-SUPER
            }
        }
        Line first = new Line(rows.get(0)); // LOCAL-NEW
        String a = first.format(); // LOCAL-TYPED-RECEIVER
        Line second = Line.of("second"); // LOCAL-STATIC
        Heading heading = new Heading("Report"); // LOCAL-NEW-SUBCLASS
        String b = heading.title(); // LOCAL-SUBCLASS-METHOD
        String c = heading.format(); // LOCAL-SUBCLASS-INHERITED
        String d = new Line("x").indent("y"); // LOCAL-NEW-RECEIVER
        return a + second.format() + b + c + d + footer();
    }

    String summary() {
        class Line {
            String format() {
                return "summary";
            }
        }
        return new Line().format(); // OTHER-METHOD-SAME-NAME
    }

    int count() {
        class Entry {
            int size() {
                return 2;
            }
        }
        // The local Entry shadows demo.Entry here. The analyzer does not decide between them
        // (UNRESOLVED); only "not the top-level class" is asserted.
        Entry local = new Entry(); // LOCAL-SHADOWS-TOP-LEVEL-NEW
        return local.size(); // LOCAL-SHADOWS-TOP-LEVEL
    }

    int plain(Entry entry) {
        Entry copy = new Entry(); // TOP-LEVEL-NEW
        return entry.size() + copy.size(); // TOP-LEVEL-WHERE-NO-LOCAL
    }

    String footer() {
        return "--";
    }

    String shout(String who) {
        class Shouter implements Greeter {
            @Override
            public String name() {
                return who;
            }

            @Override
            public String greet() {
                return Greeter.super.greet().toUpperCase(); // LOCAL-INTERFACE-SUPER
            }

            String both() {
                return greet() + farewell(); // LOCAL-OVERRIDE-AND-DEFAULT
            }
        }
        return new Shouter().both(); // LOCAL-IMPLEMENTS-INTERFACE
    }

    String withHelper() {
        class Helper {
            String run() {
                return footer(); // LOCAL-CALLS-ENCLOSING
            }
        }
        return new Helper().run(); // LOCAL-NEW-AND-CALL
    }
}
""",
    D + "Wiring.java": """\
package demo;

public class Wiring {
    void step() {
    }

    void start() {
    }

    Greeter polite(String who) {
        return new Greeter() {
            @Override
            public String name() {
                return decorate(who); // ANON-OWN-METHOD
            }

            String decorate(String value) {
                return greet() + value; // ANON-INTERFACE-DEFAULT
            }

            String self() {
                return this.greet() + this.name(); // ANON-THIS
            }
        };
    }

    Base custom() {
        return new Base() {
            @Override
            public String describe() {
                return super.describe() + tag(); // ANON-CLASS-SUPER
            }
        };
    }

    Runnable job(Thread worker) {
        return new Runnable() {
            @Override
            public void run() {
                // Wiring.step() of the enclosing instance: Runnable (a JDK interface the Java helper reads by
                // reflection, 2026-12-02) declares no step()
                step(); // ANON-CALLS-ENCLOSING
                worker.start(); // EXTERNAL-RECEIVER
                helper(); // ANON-EXTERNAL-OWN
            }

            void helper() {
            }
        };
    }

    Greeter chatty() {
        return new Greeter() {
            @Override
            public String name() {
                step(); // ANON-INTERFACE-CALLS-ENCLOSING
                return "chatty";
            }
        };
    }

    Runnable lambda() {
        return () -> step(); // LAMBDA-CALLS-OWN
    }

    String localBase() {
        class Tagged extends Base {
            @Override
            protected String tag() {
                return "local";
            }
        }
        Base named = new Tagged() {
            @Override
            public String describe() {
                return tag() + super.describe(); // ANON-OF-LOCAL
            }
        };
        return named.describe();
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
    tmp = tmp_path_factory.mktemp("java-local-anonymous")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg52-java-local-anonymous")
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


REPORT = D + "Report.java#demo.Report"
WIRING = D + "Wiring.java#demo.Wiring"
BASE = D + "Base.java#demo.Base"
GREET = D + "Greeter.java#demo.Greeter.greet"
ENTRY_FILE = D + "Entry.java#"
LINE = REPORT + "$1Line"
HEADING = REPORT + "$1Heading"
RENDER = REPORT + ".render"


def _not_in(row, file_prefix):
    symbols = [row.get("callee_symbol") or ""] + list(row.get("possible_callee_symbols") or [])
    assert not any(s.startswith(file_prefix) for s in symbols), row


# ------------------------------------------------------------------------------ local classes

def test_local_class_members_call_each_other(calls):
    _resolved(calls("Report.java", "LOCAL-OWN-METHOD", "indent"), LINE + ".indent", LINE + ".format",
              "java_self_class_method_call")
    _resolved(calls("Report.java", "LOCAL-NEW-INSIDE", "<init>"), LINE + ".<init>", LINE + ".of",
              "java_constructor_call")


def test_local_class_extending_a_local_class(calls):
    _resolved(calls("Report.java", "LOCAL-SUPER-CTOR", "<init>"), LINE + ".<init>", HEADING + ".<init>",
              "java_constructor_call")
    _resolved(calls("Report.java", "LOCAL-INHERITED", "format"), LINE + ".format", HEADING + ".title",
              "java_inherited_superclass_method_call")
    _resolved(calls("Report.java", "LOCAL-SUPER", "indent"), LINE + ".indent", HEADING + ".indent",
              "java_super_qualified_method_call")


def test_the_enclosing_method_constructs_and_calls_its_local_classes(calls):
    _resolved(calls("Report.java", "LOCAL-NEW", "<init>"), LINE + ".<init>", RENDER)
    _resolved(calls("Report.java", "LOCAL-TYPED-RECEIVER", "format"), LINE + ".format", RENDER)
    _resolved(calls("Report.java", "LOCAL-STATIC", "of"), LINE + ".of", RENDER, "java_class_qualified_method_call")
    _resolved(calls("Report.java", "LOCAL-NEW-SUBCLASS", "<init>"), HEADING + ".<init>", RENDER)
    _resolved(calls("Report.java", "LOCAL-SUBCLASS-METHOD", "title"), HEADING + ".title", RENDER,
              "java_typed_receiver_method_call")
    # Heading does not override format(): the one it inherits from the local Line
    _resolved(calls("Report.java", "LOCAL-SUBCLASS-INHERITED", "format"), LINE + ".format", RENDER)
    _resolved(calls("Report.java", "LOCAL-NEW-RECEIVER", "<init>"), LINE + ".<init>", RENDER)
    _resolved(calls("Report.java", "LOCAL-NEW-RECEIVER", "indent"), LINE + ".indent", RENDER)
    _resolved(calls("Report.java", "LOCAL-NEW-AND-CALL", "run"), REPORT + "$1Helper.run", REPORT + ".withHelper",
              "java_constructed_receiver_method_call")


def test_local_class_implementing_a_repository_interface(calls):
    shouter = REPORT + "$1Shouter"
    _resolved(calls("Report.java", "LOCAL-INTERFACE-SUPER", "greet"), GREET, shouter + ".greet",
              "java_interface_qualified_super_default_call")
    # greet() is overridden by the local class, farewell() is the interface default
    _resolved(calls("Report.java", "LOCAL-OVERRIDE-AND-DEFAULT", "greet"), shouter + ".greet", shouter + ".both",
              "java_self_class_method_call")
    _resolved(calls("Report.java", "LOCAL-OVERRIDE-AND-DEFAULT", "farewell"),
              D + "Greeter.java#demo.Greeter.farewell", shouter + ".both",
              "java_inherited_interface_default_method_call")
    _resolved(calls("Report.java", "LOCAL-IMPLEMENTS-INTERFACE", "both"), shouter + ".both", REPORT + ".shout")


def test_a_local_class_of_the_same_name_in_another_method_is_another_class(calls):
    _resolved(calls("Report.java", "OTHER-METHOD-SAME-NAME", "format"), REPORT + "$2Line.format",
              REPORT + ".summary", "java_constructed_receiver_method_call")


def test_a_local_class_shadowing_a_top_level_class_is_not_the_top_level_class(calls):
    _not_in(calls("Report.java", "LOCAL-SHADOWS-TOP-LEVEL-NEW", "<init>"), ENTRY_FILE)
    _not_in(calls("Report.java", "LOCAL-SHADOWS-TOP-LEVEL", "size"), ENTRY_FILE)


def test_the_top_level_class_where_no_local_class_is_visible(calls):
    # the same file declares a local `Entry` in another method; it is not in scope here
    _resolved(calls("Report.java", "TOP-LEVEL-WHERE-NO-LOCAL", "size"), ENTRY_FILE + "demo.Entry.size",
              REPORT + ".plain", "java_typed_receiver_method_call")


# ------------------------------------------------------------------------------ anonymous classes

def test_anonymous_class_created_from_a_repository_interface(calls):
    anon = WIRING + "$1"
    _resolved(calls("Wiring.java", "ANON-OWN-METHOD", "decorate"), anon + ".decorate", anon + ".name",
              "java_self_class_method_call")
    _resolved(calls("Wiring.java", "ANON-INTERFACE-DEFAULT", "greet"), GREET, anon + ".decorate",
              "java_inherited_interface_default_method_call")
    _resolved(calls("Wiring.java", "ANON-THIS", "greet"), GREET, anon + ".self",
              "java_inherited_interface_default_method_call")
    _resolved(calls("Wiring.java", "ANON-THIS", "name"), anon + ".name", anon + ".self")


def test_anonymous_class_created_from_a_repository_class(calls):
    anon = WIRING + "$2"
    _resolved(calls("Wiring.java", "ANON-CLASS-SUPER", "describe"), BASE + ".describe", anon + ".describe",
              "java_super_qualified_method_call")
    _resolved(calls("Wiring.java", "ANON-CLASS-SUPER", "tag"), BASE + ".tag", anon + ".describe",
              "java_inherited_superclass_method_call")


def test_anonymous_class_created_from_a_local_class(calls):
    anon = WIRING + "$5"
    # tag() is overridden by the local Tagged, describe() is not
    _resolved(calls("Wiring.java", "ANON-OF-LOCAL", "tag"), WIRING + "$1Tagged.tag", anon + ".describe",
              "java_inherited_superclass_method_call")
    _resolved(calls("Wiring.java", "ANON-OF-LOCAL", "describe"), BASE + ".describe", anon + ".describe",
              "java_super_qualified_method_call")


def test_anonymous_class_created_from_an_external_interface_calls_its_own_members(calls):
    _resolved(calls("Wiring.java", "ANON-EXTERNAL-OWN", "helper"), WIRING + "$3.helper", WIRING + "$3.run",
              "java_self_class_method_call")


def test_a_call_on_a_captured_external_variable_is_not_the_enclosing_method(calls):
    # Thread.start() on the captured parameter, not Wiring.start()
    _open(calls("Wiring.java", "EXTERNAL-RECEIVER", "start"))


def test_a_lambda_body_belongs_to_the_method_that_writes_it(calls):
    _resolved(calls("Wiring.java", "LAMBDA-CALLS-OWN", "step"), WIRING + ".step", WIRING + ".lambda",
              "java_self_class_method_call")


def test_a_local_or_anonymous_class_with_known_supertypes_calls_the_enclosing_class(calls):
    """An unqualified call that the local / anonymous class and its (fully known) supertypes do not declare is a
    member of the enclosing class. It was never looked up there: UNRESOLVED."""
    _resolved(calls("Report.java", "LOCAL-CALLS-ENCLOSING", "footer"), REPORT + ".footer")
    _resolved(calls("Wiring.java", "ANON-INTERFACE-CALLS-ENCLOSING", "step"), WIRING + ".step")


def test_an_anonymous_class_of_a_jdk_interface_reaches_the_enclosing_class(calls):
    """`new Runnable() { .. step(); .. }`: Runnable's members are read by reflection (it declares no step()), so
    the call is the enclosing Wiring.step()."""
    row = calls("Wiring.java", "ANON-CALLS-ENCLOSING", "step")
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"] == WIRING + ".step", row
