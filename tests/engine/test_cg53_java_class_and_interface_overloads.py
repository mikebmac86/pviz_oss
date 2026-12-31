# SPDX-License-Identifier: AGPL-3.0-only
"""Java overloads declared across a class and its interfaces, and inherited interface methods.

A class that declares `write(Object)` and inherits the default `write(String)` from its interface has
two one-argument candidates: Java picks by the argument (`write("x")` is the interface default,
`write(new Object())`, `write(42)` and a call with an `Object` variable are the class method). The same
choice is made on every path that reaches the class: an unqualified call, `super.write(..)` in a
subclass, a call from an inner class of a subclass, `Outer.this.write(..)`, a typed variable and
`new FileSink().write(..)`.

Interface members a class does not declare: the default of the nearest interface that overrides it, the
overload selected by argument types or by argument count, an abstract method (the declared method is the
target; an implementation in the calling class wins). A class method that implements an interface
signature (also a generic one, or one whose parameter type is imported differently) is the target, not a
competitor of it. A static method of an interface is not inherited by the implementing class.

A type named through `import java.util.*` selects the overload like a singly imported one.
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
    D + "Sink.java": """\
package demo;

public interface Sink {
    void flush();

    default void write(String text) {
        flush();
    }

    default void write(String text, int times) {
        flush();
    }

    default void close() {
        flush();
    }
}
""",
    D + "FileSink.java": """\
package demo;

public class FileSink implements Sink {
    @Override
    public void flush() {
    }

    public void write(Object value) {
    }

    void run() {
        write("text"); // DEFAULT-MORE-SPECIFIC
        write(new Object()); // CLASS-OVERLOAD
        write(42); // CLASS-OVERLOAD-BOXED
        flush(); // IMPLEMENTED
        close(); // INHERITED-DEFAULT
        write("text", 2); // DEFAULT-OTHER-ARITY
    }

    void relay(Object value) {
        write(value); // CLASS-OVERLOAD-VARIABLE
    }

    @Override
    public String toString() {
        return "file sink";
    }

    String label() {
        return toString(); // OBJECT-METHOD-OVERRIDDEN
    }
}
""",
    D + "BufferedSink.java": """\
package demo;

public class BufferedSink extends FileSink {
    @Override
    public void flush() {
        super.flush(); // SUPER-CLASS-METHOD
        super.write("tail"); // SUPER-DEFAULT-MORE-SPECIFIC
        super.write(new Object()); // SUPER-CLASS-OVERLOAD
        super.close(); // SUPER-INHERITED-DEFAULT
    }

    class Monitor {
        void report() {
            write("status"); // ENCLOSING-DEFAULT-MORE-SPECIFIC
            write(new Object()); // ENCLOSING-CLASS-OVERLOAD
        }

        void viaThis() {
            BufferedSink.this.write("status"); // QTHIS-DEFAULT-MORE-SPECIFIC
        }
    }
}
""",
    D + "Exporter.java": """\
package demo;

public class Exporter {
    void export(FileSink sink) {
        sink.write("row"); // TYPED-DEFAULT-MORE-SPECIFIC
        sink.write(new Object()); // TYPED-CLASS-OVERLOAD
        sink.close(); // TYPED-INHERITED-DEFAULT
        new FileSink().write("row"); // NEW-DEFAULT-MORE-SPECIFIC
    }
}
""",
    D + "Logger.java": """\
package demo;

public interface Logger {
    default void log(String message) {
    }

    default void log(int code) {
    }

    default void log(String message, Object detail) {
    }

    static Logger silent() {
        return new Logger() {
        };
    }

    static void reset(String scope) {
    }
}
""",
    D + "AuditLogger.java": """\
package demo;

public interface AuditLogger extends Logger {
    @Override
    default void log(String message) {
        commit();
    }

    void commit();

    void record(String entry);
}
""",
    D + "Service.java": """\
package demo;

public class Service implements AuditLogger {
    @Override
    public void commit() {
    }

    @Override
    public void record(String entry) {
    }

    void reset(String scope) {
    }

    void run() {
        log("started"); // INTERFACE-OVERRIDING-DEFAULT
        log(7); // INTERFACE-OVERLOAD-INT
        log("failed", this); // INTERFACE-OVERLOAD-ARITY
        commit(); // IMPLEMENTED-ABSTRACT
        reset("all"); // CLASS-NOT-INTERFACE-STATIC
    }
}
""",
    D + "Job.java": """\
package demo;

public abstract class Job implements AuditLogger {
    void finish() {
        commit(); // ABSTRACT-INTERFACE-METHOD
        log("done"); // ABSTRACT-CLASS-DEFAULT
        record("finished"); // ABSTRACT-INTERFACE-OVERLOAD
        record(new Object()); // CLASS-NEXT-TO-ABSTRACT-OVERLOAD
    }

    void record(Object entry) {
    }
}
""",
    D + "Handler.java": """\
package demo;

import java.util.List;

public interface Handler {
    default void handle(List<String> batch) {
    }

    default void handle(String item) {
    }
}
""",
    D + "Worker.java": """\
package demo;

import java.util.*;

public class Worker implements Handler {
    @Override
    public void handle(List<String> batch) {
    }

    void drain() {
        handle(new ArrayList<String>()); // CLASS-IMPLEMENTS-INTERFACE-SIGNATURE
        // a String is not a List, so this is the inherited default Handler.handle(String); `List` is named
        // through `import java.util.*` (it was AMBIGUOUS while that name had no type)
        handle("single"); // DEFAULT-NEXT-TO-CLASS-SIGNATURE
    }
}
""",
    D + "Parser.java": """\
package demo;

public interface Parser<T> {
    default String parse(T input) {
        return "generic";
    }

    default String parse(T input, int limit) {
        return "limited";
    }
}
""",
    D + "TextParser.java": """\
package demo;

public class TextParser implements Parser<String> {
    @Override
    public String parse(String input) {
        return input;
    }

    String run() {
        return parse("text"); // GENERIC-INTERFACE-IMPLEMENTED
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
    tmp = tmp_path_factory.mktemp("java-class-interface-overloads")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg53-java-class-interface-overloads")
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


SINK = D + "Sink.java#demo.Sink"
FILE_SINK = D + "FileSink.java#demo.FileSink"
BUFFERED = D + "BufferedSink.java#demo.BufferedSink"
LOGGER = D + "Logger.java#demo.Logger"
AUDIT = D + "AuditLogger.java#demo.AuditLogger"
SERVICE = D + "Service.java#demo.Service"
DEFAULT_WRITE = SINK + ".write(String)"
CLASS_WRITE = FILE_SINK + ".write"
IFACE_BY_TYPES = "java_interface_default_resolved_by_argument_types"
BY_TYPES = "java_overload_resolved_by_argument_types"


# ------------------------------------------------------------------------------ class method vs interface default

def test_unqualified_call_picks_between_class_method_and_interface_default(calls):
    run = FILE_SINK + ".run"
    _resolved(calls("FileSink.java", "DEFAULT-MORE-SPECIFIC", "write"), DEFAULT_WRITE, run, IFACE_BY_TYPES)
    _resolved(calls("FileSink.java", "CLASS-OVERLOAD", "write"), CLASS_WRITE, run, BY_TYPES)
    # an int boxes to Integer, which is an Object and not a String
    _resolved(calls("FileSink.java", "CLASS-OVERLOAD-BOXED", "write"), CLASS_WRITE, run, BY_TYPES)
    _resolved(calls("FileSink.java", "CLASS-OVERLOAD-VARIABLE", "write"), CLASS_WRITE, FILE_SINK + ".relay",
              BY_TYPES)


def test_implemented_and_inherited_interface_methods_of_the_same_class(calls):
    _resolved(calls("FileSink.java", "IMPLEMENTED", "flush"), FILE_SINK + ".flush", FILE_SINK + ".run",
              "java_self_class_method_call")
    _resolved(calls("FileSink.java", "INHERITED-DEFAULT", "close"), SINK + ".close", FILE_SINK + ".run",
              "java_inherited_interface_default_method_call")


def test_super_call_picks_between_superclass_method_and_its_interface_default(calls):
    flush = BUFFERED + ".flush"
    _resolved(calls("BufferedSink.java", "SUPER-CLASS-METHOD", "flush"), FILE_SINK + ".flush", flush,
              "java_super_qualified_method_call")
    _resolved(calls("BufferedSink.java", "SUPER-DEFAULT-MORE-SPECIFIC", "write"), DEFAULT_WRITE, flush,
              IFACE_BY_TYPES)
    _resolved(calls("BufferedSink.java", "SUPER-CLASS-OVERLOAD", "write"), CLASS_WRITE, flush, BY_TYPES)
    _resolved(calls("BufferedSink.java", "SUPER-INHERITED-DEFAULT", "close"), SINK + ".close", flush,
              "java_super_inherited_interface_default_call")


def test_inner_class_call_picks_between_enclosing_class_method_and_interface_default(calls):
    report = BUFFERED + ".Monitor.report"
    _resolved(calls("BufferedSink.java", "ENCLOSING-DEFAULT-MORE-SPECIFIC", "write"), DEFAULT_WRITE, report,
              IFACE_BY_TYPES)
    _resolved(calls("BufferedSink.java", "ENCLOSING-CLASS-OVERLOAD", "write"), CLASS_WRITE, report, BY_TYPES)
    _resolved(calls("BufferedSink.java", "QTHIS-DEFAULT-MORE-SPECIFIC", "write"), DEFAULT_WRITE,
              BUFFERED + ".Monitor.viaThis", IFACE_BY_TYPES)


def test_typed_receiver_picks_between_class_method_and_interface_default(calls):
    export = D + "Exporter.java#demo.Exporter.export"
    _resolved(calls("Exporter.java", "TYPED-DEFAULT-MORE-SPECIFIC", "write"), DEFAULT_WRITE, export)
    _resolved(calls("Exporter.java", "TYPED-CLASS-OVERLOAD", "write"), CLASS_WRITE, export, BY_TYPES)
    _resolved(calls("Exporter.java", "TYPED-INHERITED-DEFAULT", "close"), SINK + ".close", export,
              "java_typed_receiver_interface_default_call")
    _resolved(calls("Exporter.java", "NEW-DEFAULT-MORE-SPECIFIC", "write"), DEFAULT_WRITE, export)


# ------------------------------------------------------------------------------ interface members only

def test_inherited_default_is_the_one_of_the_nearest_overriding_interface(calls):
    # AuditLogger overrides Logger.log(String)
    _resolved(calls("Service.java", "INTERFACE-OVERRIDING-DEFAULT", "log"), AUDIT + ".log", SERVICE + ".run",
              IFACE_BY_TYPES)
    _resolved(calls("Job.java", "ABSTRACT-CLASS-DEFAULT", "log"), AUDIT + ".log", D + "Job.java#demo.Job.finish")


def test_inherited_default_overload_is_chosen_by_argument_types_and_count(calls):
    _resolved(calls("Service.java", "INTERFACE-OVERLOAD-INT", "log"), LOGGER + ".log(int)", SERVICE + ".run",
              IFACE_BY_TYPES)
    _resolved(calls("Service.java", "INTERFACE-OVERLOAD-ARITY", "log"), LOGGER + ".log(String,Object)",
              SERVICE + ".run", "java_inherited_interface_default_method_call")


def test_abstract_interface_method_implemented_or_declared(calls):
    _resolved(calls("Service.java", "IMPLEMENTED-ABSTRACT", "commit"), SERVICE + ".commit", SERVICE + ".run",
              "java_self_class_method_call")
    # an abstract class that does not implement it: the declared interface method is the target
    _resolved(calls("Job.java", "ABSTRACT-INTERFACE-METHOD", "commit"), AUDIT + ".commit",
              D + "Job.java#demo.Job.finish", "java_interface_declared_method_virtual_dispatch")


def test_abstract_interface_overload_next_to_a_class_method(calls):
    # Job declares record(Object) and inherits the abstract AuditLogger.record(String)
    finish = D + "Job.java#demo.Job.finish"
    _resolved(calls("Job.java", "ABSTRACT-INTERFACE-OVERLOAD", "record"), AUDIT + ".record", finish,
              "java_interface_declared_method_virtual_dispatch")
    _resolved(calls("Job.java", "CLASS-NEXT-TO-ABSTRACT-OVERLOAD", "record"), D + "Job.java#demo.Job.record", finish,
              BY_TYPES)


def test_an_overridden_object_method_is_the_class_method(calls):
    _resolved(calls("FileSink.java", "OBJECT-METHOD-OVERRIDDEN", "toString"), FILE_SINK + ".toString",
              FILE_SINK + ".label", "java_self_class_method_call")


def test_a_static_interface_method_is_not_inherited(calls):
    # Logger.reset(String) is static: `reset("all")` in the implementing class is the class's own method
    _resolved(calls("Service.java", "CLASS-NOT-INTERFACE-STATIC", "reset"), SERVICE + ".reset", SERVICE + ".run",
              "java_self_class_method_call")


# ------------------------------------------------------------------------------ class method implementing the signature

def test_class_method_implementing_an_interface_signature_is_the_target(calls):
    # Worker.handle(List) is Handler.handle(List): `List` is imported on demand in one file, singly in the other
    worker = D + "Worker.java#demo.Worker"
    _resolved(calls("Worker.java", "CLASS-IMPLEMENTS-INTERFACE-SIGNATURE", "handle"), worker + ".handle",
              worker + ".drain")
    # TextParser.parse(String) implements Parser<T>.parse(T)
    parser = D + "TextParser.java#demo.TextParser"
    _resolved(calls("TextParser.java", "GENERIC-INTERFACE-IMPLEMENTED", "parse"), parser + ".parse", parser + ".run",
              "java_self_class_method_call")


def test_a_type_named_through_an_on_demand_jdk_import_selects_the_overload(calls):
    """`import java.util.*;`: `List` is java.util.List and `new ArrayList<String>()` constructs a JDK class."""
    row = calls("Worker.java", "DEFAULT-NEXT-TO-CLASS-SIGNATURE", "handle")
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"].startswith(D + "Handler.java#demo.Handler.handle"), row
    ctor = calls("Worker.java", "CLASS-IMPLEMENTS-INTERFACE-SIGNATURE", "<init>")
    assert (ctor["status"], ctor["reason"]) == ("EXTERNAL", "java_external_type_constructor_call"), ctor


def test_an_inherited_default_with_another_argument_count_than_the_class_method_of_its_name(calls):
    """`write("text", 2)` in `FileSink implements Sink`, where FileSink declares `write(Object)` and Sink the
    defaults `write(String)` and `write(String, int)`: no class method takes two arguments, the default does.
    It was AMBIGUOUS (java_overload_ambiguous_same_class_method) with no candidate."""
    row = calls("FileSink.java", "DEFAULT-OTHER-ARITY", "write")
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"].startswith(D + "Sink.java#"), row
    assert "write(String,int)" in row["callee_symbol"].replace(" ", ""), row
