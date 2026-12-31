# SPDX-License-Identifier: AGPL-3.0-only
"""Recorded gap: Go calls written with their type arguments.

    util.Map[int, int](xs, double)      util.Zero[string]()      local[int](3)      util.NewBox[int](4)

The function of such a call is an index expression, not a name, and the extractor skipped it: the call was
no call site at all, and `b := util.NewBox[int](4)` bound nothing, so `b.Get()` was unresolved. The call now
reads like its inferred form. `handlers[key](x)` (an element of a table of functions) is the same syntax and
is left alone, as is a conversion to a generic type.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

MAIN = (
    "package main\n\n"
    'import "example.com/demo/util"\n\n'
    "func double(x int) int { return x * 2 }\n\n"
    "func local[T any](v T) T { return v }\n\n"
    "type key string\n\n"
    "var handlers = map[key]func(int) int{}\n\n"
    "func main() {\n"
    "\ta := util.Map[int, int]([]int{1}, double) // EXPLICIT-PKG-TWO\n"
    "\tb := util.Map([]int{1}, double) // INFERRED-PKG\n"
    "\tc := util.Zero[string]() // EXPLICIT-PKG-ONE\n"
    "\td := local[int](3) // EXPLICIT-LOCAL\n"
    "\te := util.NewBox[int](4) // EXPLICIT-CTOR\n"
    "\tf := e.Get() // METHOD-ON-RESULT\n"
    "\tg := util.Zero[util.Named]() // EXPLICIT-PKG-NAMED-TYPE\n"
    "\th := handlers[key(\"k\")](5) // TABLE-OF-FUNCS\n"
    "\ti := util.Box[int](util.Box[int]{V: 1}) // GENERIC-CONVERSION\n"
    "\t_, _, _, _, _, _, _, _ = a, b, c, d, f, g, h, i\n"
    "}\n"
)
FILES = {
    "go.mod": "module example.com/demo\n\ngo 1.22\n",
    "main.go": MAIN,
    "util/util.go":
        "package util\n\n"
        "type Named struct{}\n\n"
        "func Map[T any, U any](xs []T, f func(T) U) []U {\n"
        "\tout := make([]U, 0, len(xs))\n"
        "\tfor _, x := range xs {\n\t\tout = append(out, f(x))\n\t}\n"
        "\treturn out\n}\n\n"
        "func Zero[T any]() T {\n\tvar z T\n\treturn z\n}\n\n"
        "type Box[T any] struct{ V T }\n\n"
        "func NewBox[T any](v T) *Box[T] { return &Box[T]{V: v} }\n\n"
        "func (b *Box[T]) Get() T { return b.V }\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("go-type-args")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg42-go-type-args")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    out = []
    for p in sorted(work.rglob("call_graph_*.json")):
        out.extend(r for r in (json.loads(p.read_text()).get("calls") or []) if r.get("language") == "go")

    def at(marker):
        line = next(i for i, ln in enumerate(MAIN.splitlines(), 1) if marker in ln)
        return [r for r in out if r.get("caller_file") == "main.go" and r.get("line") == line]

    return at


def _resolved(hits, symbol):
    assert [(r["status"], r["callee_symbol"]) for r in hits] == [("RESOLVED_INTERNAL", symbol)], hits


def test_calls_with_type_arguments_are_call_sites(rows):
    _resolved(rows("EXPLICIT-PKG-TWO"), "util/util.go#Map")
    _resolved(rows("EXPLICIT-PKG-ONE"), "util/util.go#Zero")
    _resolved(rows("EXPLICIT-LOCAL"), "main.go#local")
    _resolved(rows("EXPLICIT-CTOR"), "util/util.go#NewBox")
    _resolved(rows("EXPLICIT-PKG-NAMED-TYPE"), "util/util.go#Zero")       # a type argument written as pkg.Name
    _resolved(rows("INFERRED-PKG"), "util/util.go#Map")                   # unchanged


def test_the_result_of_such_a_call_is_a_typed_receiver(rows):
    _resolved(rows("METHOD-ON-RESULT"), "util/util.go#Box.Get")


def test_an_indexed_table_of_functions_is_not_a_generic_call(rows):
    hits = rows("TABLE-OF-FUNCS")
    assert not any(r.get("callee_name") == "handlers" for r in hits), hits
    assert not any(r["status"] == "RESOLVED_INTERNAL" and r.get("callee_name") != "key" for r in hits), hits


def test_a_conversion_to_a_generic_type_is_not_resolved_to_a_function(rows):
    assert not any(r["status"] == "RESOLVED_INTERNAL" for r in rows("GENERIC-CONVERSION")), rows("GENERIC-CONVERSION")
