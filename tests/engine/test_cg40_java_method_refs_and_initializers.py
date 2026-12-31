# SPDX-License-Identifier: AGPL-3.0-only
"""Recorded gaps: Java method references and calls in initializers.

Initializers. A call in a field initializer (`private final int seed = compute();`) or an initializer block
(`static { register(); }`) was not a call site: the helper recorded calls only inside a method or a
constructor. It is now one; the caller is the class.

Method references. `Util::twice`, `this::local`, `field::op`, `Util::new` named no call site, so a method
used only by reference had no caller. Each is now a call site (`reference`, arity unknown): resolved when the
name denotes one method of the receiver's type, AMBIGUOUS when it is overloaded, EXTERNAL / UNRESOLVED like a
call on the same receiver would be.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
APP_FILE = "src/main/java/demo/App.java"
UTIL = "src/main/java/demo/Util.java"

FILES = {
    UTIL:
        "package demo;\n\n"
        "public class Util {\n"
        "    public Util() {\n    }\n\n"
        "    public static int twice(int x) {\n        return x * 2;\n    }\n\n"
        "    public static String label() {\n        return \"label\";\n    }\n\n"
        "    public int instanceOp(int x) {\n        return x + 1;\n    }\n\n"
        "    public static int over(int x) {\n        return x;\n    }\n\n"
        "    public static int over(int x, int y) {\n        return x + y;\n    }\n"
        "}\n",
    APP_FILE:
        "package demo;\n\n"
        "import java.util.List;\n"
        "import java.util.function.BiFunction;\n"
        "import java.util.function.Function;\n"
        "import java.util.function.Supplier;\n"
        "import java.util.stream.Collectors;\n\n"
        "public class App {\n"
        "    private static final String LABEL = Util.label(); // STATIC-FIELD-INIT\n"
        "    private final Util util = new Util(); // FIELD-INIT-NEW\n"
        "    private final int seed = compute(); // FIELD-INIT-CALL\n\n"
        "    static {\n"
        "        register(); // STATIC-BLOCK\n"
        "    }\n\n"
        "    {\n"
        "        prepare(); // INSTANCE-BLOCK\n"
        "    }\n\n"
        "    static void register() {\n    }\n\n"
        "    void prepare() {\n    }\n\n"
        "    static int compute() {\n        return 1;\n    }\n\n"
        "    int local(int x) {\n        return x;\n    }\n\n"
        "    List<Integer> run(List<Integer> xs) {\n"
        "        Function<Integer, Integer> f = Util::twice; // REF-STATIC\n"
        "        Function<Integer, Integer> g = this::local; // REF-THIS\n"
        "        Function<Integer, Integer> h = util::instanceOp; // REF-FIELD\n"
        "        Supplier<Util> s = Util::new; // REF-CTOR\n"
        "        Function<Integer, String> ext = String::valueOf; // REF-EXTERNAL\n"
        "        BiFunction<Util, Integer, Integer> unbound = Util::instanceOp; // REF-UNBOUND\n"
        "        Function<Integer, Integer> o = Util::over; // REF-OVERLOADED\n"
        "        return xs.stream().map(Util::twice).collect(Collectors.toList()); // REF-IN-CALL\n"
        "    }\n"
        "}\n",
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
    tmp = tmp_path_factory.mktemp("java-refs-init")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg40-java-refs-init")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    rows = []
    for p in sorted(work.rglob("call_graph_*.json")):
        rows.extend(r for r in (json.loads(p.read_text()).get("calls") or []) if r.get("language") == "java")

    def at(marker, name):
        line = next(i for i, ln in enumerate(FILES[APP_FILE].splitlines(), 1) if marker in ln)
        hits = [r for r in rows if r.get("caller_file") == APP_FILE and r.get("line") == line
                and r.get("callee_name") == name]
        assert len(hits) == 1, (marker, name, [r for r in rows if r.get("line") == line])
        return hits[0]

    return at


CLASS = f"{APP_FILE}#demo.App"


def _resolved(row, symbol, caller=None):
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"] == symbol, row
    if caller:
        assert row["caller_symbol"] == caller, row


# ------------------------------------------------------------------------------ initializers

def test_field_initializer_calls_are_call_sites_of_the_class(calls):
    _resolved(calls("STATIC-FIELD-INIT", "label"), f"{UTIL}#demo.Util.label", CLASS)
    _resolved(calls("FIELD-INIT-CALL", "compute"), f"{APP_FILE}#demo.App.compute", CLASS)
    _resolved(calls("FIELD-INIT-NEW", "<init>"), f"{UTIL}#demo.Util.<init>", CLASS)


def test_initializer_block_calls_are_call_sites_of_the_class(calls):
    _resolved(calls("STATIC-BLOCK", "register"), f"{APP_FILE}#demo.App.register", CLASS)
    _resolved(calls("INSTANCE-BLOCK", "prepare"), f"{APP_FILE}#demo.App.prepare", CLASS)


# ------------------------------------------------------------------------------ method references

RUN = f"{APP_FILE}#demo.App.run"


def test_method_references_resolve_like_calls_on_the_same_receiver(calls):
    _resolved(calls("REF-STATIC", "twice"), f"{UTIL}#demo.Util.twice", RUN)
    _resolved(calls("REF-THIS", "local"), f"{APP_FILE}#demo.App.local", RUN)
    _resolved(calls("REF-FIELD", "instanceOp"), f"{UTIL}#demo.Util.instanceOp", RUN)   # `util` is a field of type Util
    _resolved(calls("REF-UNBOUND", "instanceOp"), f"{UTIL}#demo.Util.instanceOp", RUN)  # Type::instanceMethod
    _resolved(calls("REF-IN-CALL", "twice"), f"{UTIL}#demo.Util.twice", RUN)            # as an argument


def test_constructor_reference(calls):
    _resolved(calls("REF-CTOR", "<init>"), f"{UTIL}#demo.Util.<init>", RUN)


def test_an_overloaded_name_is_ambiguous_not_guessed(calls):
    row = calls("REF-OVERLOADED", "over")
    assert row["status"] == "AMBIGUOUS" and not row.get("callee_symbol"), row


def test_a_reference_to_an_external_method_is_not_internal(calls):
    row = calls("REF-EXTERNAL", "valueOf")
    assert row["status"] in ("EXTERNAL", "UNRESOLVED") and not row.get("callee_symbol"), row
