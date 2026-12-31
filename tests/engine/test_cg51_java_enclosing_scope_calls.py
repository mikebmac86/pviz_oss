# SPDX-License-Identifier: AGPL-3.0-only
"""Java unqualified calls from nested types to members of the enclosing class, and static imports.

An unqualified `m()` that is not a member of the class writing it is looked up on the lexically enclosing
classes, innermost first: a method the enclosing class declares (instance or static), one it inherits
from its superclass, a default method of its interfaces, the overload the argument types select. The
caller may be an inner class, an inner class of an inner class, a static nested class, a nested interface
or a nested enum. The innermost class that declares the name wins, and a member of an enclosing class
hides a static import of the same name.

A static import is used only when no class in scope has a member of that name: a repository method
(one overload selected by argument count and types), or EXTERNAL when the import (single or
on-demand) names a class outside the repository.

Negative cases: a name the nested class inherits from an external supertype (`Thread.start()`,
`Enum.name()`) or the enclosing class inherits from an external superclass or interface
(`ArrayList.size()`, `Iterable.forEach`) is never the same-named method of the enclosing class or of an
unrelated repository class.

Kept in the input but not asserted (see the comment there): a call inside an inner class with an
external superclass that only the enclosing class can supply.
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
    D + "util/Text.java": """\
package demo.util;

public final class Text {
    private Text() {
    }

    public static String pad(String text) {
        return " " + text + " ";
    }

    public static String shorten(String text) {
        return text.substring(0, 1);
    }

    public static String join(String left, String right) {
        return left + right;
    }

    public static String join(String left, int right) {
        return left + right;
    }
}
""",
    D + "Base.java": """\
package demo;

public class Base {
    public String describe() {
        return "base";
    }

    protected void audit(String event) {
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
}
""",
    D + "Server.java": """\
package demo;

import static demo.util.Text.join;
import static demo.util.Text.pad;
import static demo.util.Text.shorten;
import static java.util.Objects.requireNonNull;

public class Server extends Base implements Greeter {
    @Override
    public String name() {
        return "server";
    }

    void start() {
    }

    void close() {
    }

    static void log(String message) {
    }

    void send(String text) {
    }

    void send(int code) {
    }

    String pad(String text) {
        return "[" + text + "]";
    }

    String banner() {
        return shorten(pad("server")); // OUTER-OWN-AND-STATIC-IMPORT
    }

    class Session {
        void close() {
        }

        void open(Object peer) {
            start(); // ENCLOSING-METHOD
            log("open"); // ENCLOSING-STATIC
            describe(); // ENCLOSING-INHERITED
            audit("open"); // ENCLOSING-INHERITED-PROTECTED
            greet(); // ENCLOSING-DEFAULT
            send("hello"); // ENCLOSING-STRING
            send(200); // ENCLOSING-INT
            close(); // OWN-BEATS-ENCLOSING
            pad("x"); // ENCLOSING-BEATS-STATIC-IMPORT
            shorten("x"); // STATIC-IMPORT
            join("a", "b"); // STATIC-IMPORT-STRING
            join("a", 1); // STATIC-IMPORT-INT
            requireNonNull(peer); // EXTERNAL-STATIC-IMPORT
        }

        class Channel {
            void ping() {
                start(); // TWO-LEVELS
                close(); // NEAREST-ENCLOSING
            }
        }
    }

    static class Settings {
        void load() {
            log("settings"); // STATIC-NESTED
        }
    }

    interface Hook {
        default void fire() {
            log("hook"); // NESTED-INTERFACE
        }
    }

    enum Mode {
        FAST, SAFE;

        void announce() {
            log(name()); // NESTED-ENUM
        }
    }

    class Watchdog extends Thread {
        @Override
        public void run() {
            start(); // INNER-EXTERNAL-SUPERCLASS
            // Thread declares no close(), so this is Server.close() of the enclosing instance: the Java
            // helper reads the JDK superclass's members by reflection (2026-12-02)
            close(); // INNER-EXTERNAL-SUPERCLASS-MISS
        }
    }

    // 2026-12-03 (review): a JDK superclass AND an interface: the interface's member comes before the enclosing class
    class ClosingWatchdog extends Thread implements Closer {
        @Override
        public void run() {
            close(); // INNER-JDK-SUPERCLASS-AND-REPOSITORY-INTERFACE
        }
    }

    abstract class ForeignWatchdog extends Thread implements java.io.Closeable {
        @Override
        public void run() {
            close(); // INNER-JDK-SUPERCLASS-AND-EXTERNAL-INTERFACE
        }
    }
}
""",
    D + "Closer.java": """package demo;

public interface Closer {
    default void close() {
    }
}
""",
    D + "Feed.java": """\
package demo;

import java.util.Collections;
import java.util.Iterator;

public class Feed implements Iterable<String> {
    @Override
    public Iterator<String> iterator() {
        return Collections.emptyIterator();
    }

    void publish() {
    }

    class Reader {
        void poll() {
            publish(); // ENCLOSING-WITH-EXTERNAL-INTERFACE
            forEach(item -> publish()); // ENCLOSING-EXTERNAL-DEFAULT
        }
    }
}
""",
    D + "Batch.java": """\
package demo;

public class Batch {
    public void forEach(Runnable step) {
        step.run();
    }

    public static double sqrt(double value) {
        return value;
    }

    public int size() {
        return 0;
    }
}
""",
    D + "Roster.java": """package demo;

import java.util.ArrayList;

public class Roster extends ArrayList<String> {
    void announce() {
    }

    class Cursor {
        int remaining() {
            announce(); // ENCLOSING-WITH-EXTERNAL-SUPERCLASS
            return size(); // ENCLOSING-EXTERNAL-SUPERCLASS
        }
    }
}
""",
    D + "Geometry.java": """\
package demo;

import static java.lang.Math.*;

public class Geometry {
    double square(double value) {
        return value * value;
    }

    double hypotenuse(double a, double b) {
        return sqrt(square(a) + square(b)); // WILDCARD-STATIC-IMPORT
    }

    class Circle {
        double diagonal(double side) {
            return sqrt(2 * square(side)); // WILDCARD-FROM-INNER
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
    tmp = tmp_path_factory.mktemp("java-enclosing-scope")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg51-java-enclosing-scope")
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


SERVER = D + "Server.java#demo.Server"
BASE = D + "Base.java#demo.Base"
TEXT = D + "util/Text.java#demo.util.Text"
GEOMETRY = D + "Geometry.java#demo.Geometry"
FEED = D + "Feed.java#demo.Feed"
OPEN = SERVER + ".Session.open"
PING = SERVER + ".Session.Channel.ping"
BY_TYPES = "java_overload_resolved_by_argument_types"


# ------------------------------------------------------------------------------ enclosing class members

def test_inner_class_calls_methods_the_enclosing_class_declares(calls):
    _resolved(calls("Server.java", "ENCLOSING-METHOD", "start"), SERVER + ".start", OPEN,
              "java_enclosing_class_method_call")
    _resolved(calls("Server.java", "ENCLOSING-STATIC", "log"), SERVER + ".log", OPEN,
              "java_enclosing_class_method_call")


def test_inner_class_calls_methods_the_enclosing_class_inherits(calls):
    _resolved(calls("Server.java", "ENCLOSING-INHERITED", "describe"), BASE + ".describe", OPEN,
              "java_enclosing_inherited_method_call")
    _resolved(calls("Server.java", "ENCLOSING-INHERITED-PROTECTED", "audit"), BASE + ".audit", OPEN,
              "java_enclosing_inherited_method_call")
    _resolved(calls("Server.java", "ENCLOSING-DEFAULT", "greet"), D + "Greeter.java#demo.Greeter.greet", OPEN,
              "java_enclosing_inherited_interface_default_method_call")


def test_enclosing_overload_is_chosen_by_argument_types(calls):
    _resolved(calls("Server.java", "ENCLOSING-STRING", "send"), SERVER + ".send(String)", OPEN, BY_TYPES)
    _resolved(calls("Server.java", "ENCLOSING-INT", "send"), SERVER + ".send(int)", OPEN, BY_TYPES)


def test_the_innermost_class_declaring_the_name_wins(calls):
    session_close = SERVER + ".Session.close"
    _resolved(calls("Server.java", "OWN-BEATS-ENCLOSING", "close"), session_close, OPEN,
              "java_self_class_method_call")
    # from Channel: Session.close() is nearer than Server.close(); start() is only two levels out
    _resolved(calls("Server.java", "NEAREST-ENCLOSING", "close"), session_close, PING)
    _resolved(calls("Server.java", "TWO-LEVELS", "start"), SERVER + ".start", PING,
              "java_enclosing_class_method_call")


def test_static_nested_interface_and_enum_callers(calls):
    log = SERVER + ".log"
    _resolved(calls("Server.java", "STATIC-NESTED", "log"), log, SERVER + ".Settings.load")
    _resolved(calls("Server.java", "NESTED-INTERFACE", "log"), log, SERVER + ".Hook.fire")
    _resolved(calls("Server.java", "NESTED-ENUM", "log"), log, SERVER + ".Mode.announce")


def test_enclosing_class_with_an_external_supertype_still_supplies_its_own_methods(calls):
    poll = FEED + ".Reader.poll"
    _resolved(calls("Feed.java", "ENCLOSING-WITH-EXTERNAL-INTERFACE", "publish"), FEED + ".publish", poll)
    # the call inside the lambda belongs to the method that writes the lambda
    _resolved(calls("Feed.java", "ENCLOSING-EXTERNAL-DEFAULT", "publish"), FEED + ".publish", poll)
    roster = D + "Roster.java#demo.Roster"
    _resolved(calls("Roster.java", "ENCLOSING-WITH-EXTERNAL-SUPERCLASS", "announce"), roster + ".announce",
              roster + ".Cursor.remaining", "java_enclosing_class_method_call")


# ------------------------------------------------------------------------------ static imports

def test_an_enclosing_member_hides_a_static_import_of_the_same_name(calls):
    # `import static demo.util.Text.pad` is hidden by Server.pad inside Server and its inner classes
    _resolved(calls("Server.java", "ENCLOSING-BEATS-STATIC-IMPORT", "pad"), SERVER + ".pad", OPEN,
              "java_enclosing_class_method_call")
    _resolved(calls("Server.java", "OUTER-OWN-AND-STATIC-IMPORT", "pad"), SERVER + ".pad", SERVER + ".banner")
    _resolved(calls("Server.java", "OUTER-OWN-AND-STATIC-IMPORT", "shorten"), TEXT + ".shorten", SERVER + ".banner",
              "java_static_imported_method_call")


def test_static_import_is_used_when_no_class_in_scope_declares_the_name(calls):
    _resolved(calls("Server.java", "STATIC-IMPORT", "shorten"), TEXT + ".shorten", OPEN,
              "java_static_imported_method_call")
    _resolved(calls("Server.java", "STATIC-IMPORT-STRING", "join"), TEXT + ".join(String,String)", OPEN, BY_TYPES)
    _resolved(calls("Server.java", "STATIC-IMPORT-INT", "join"), TEXT + ".join(String,int)", OPEN, BY_TYPES)


def test_static_import_of_an_external_class_is_external(calls):
    _external(calls("Server.java", "EXTERNAL-STATIC-IMPORT", "requireNonNull"))


def test_external_on_demand_static_import(calls):
    # java.lang.Math.sqrt, not the unrelated demo.Batch.sqrt; square() is the repository's own
    _external(calls("Geometry.java", "WILDCARD-STATIC-IMPORT", "sqrt"))
    _resolved(calls("Geometry.java", "WILDCARD-STATIC-IMPORT", "square"), GEOMETRY + ".square",
              GEOMETRY + ".hypotenuse", "java_self_class_method_call")
    _external(calls("Geometry.java", "WILDCARD-FROM-INNER", "sqrt"))
    _resolved(calls("Geometry.java", "WILDCARD-FROM-INNER", "square"), GEOMETRY + ".square",
              GEOMETRY + ".Circle.diagonal", "java_enclosing_class_method_call")


# ------------------------------------------------------------------------------ look-alikes

def test_a_member_inherited_from_an_external_supertype_is_not_the_enclosing_method(calls):
    # Thread.start() inside `class Watchdog extends Thread`, not Server.start(): Thread's own member
    _external(calls("Server.java", "INNER-EXTERNAL-SUPERCLASS", "start"))
    # Thread declares no close(): the enclosing Server.close()
    row = calls("Server.java", "INNER-EXTERNAL-SUPERCLASS-MISS", "close")
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"] == SERVER + ".close", row
    # Enum.name() inside the nested enum, not Server.name()
    _open(calls("Server.java", "NESTED-ENUM", "name"))


def test_a_member_the_enclosing_class_inherits_from_an_external_type_is_not_a_repository_method(calls):
    # Iterable.forEach on the enclosing Feed, not the unrelated demo.Batch.forEach
    _open(calls("Feed.java", "ENCLOSING-EXTERNAL-DEFAULT", "forEach"))
    # ArrayList.size on the enclosing Roster, not the unrelated demo.Batch.size
    _open(calls("Roster.java", "ENCLOSING-EXTERNAL-SUPERCLASS", "size"))


def test_an_interface_of_a_class_with_a_jdk_superclass_comes_before_the_enclosing_class(calls):
    row = calls("Server.java", "INNER-JDK-SUPERCLASS-AND-REPOSITORY-INTERFACE", "close")
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"].endswith("#demo.Closer.close"), row
    row = calls("Server.java", "INNER-JDK-SUPERCLASS-AND-EXTERNAL-INTERFACE", "close")
    assert not (row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"] == SERVER + ".close"), row
