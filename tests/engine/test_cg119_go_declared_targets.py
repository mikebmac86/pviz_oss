# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul (Go): declared targets of interface calls, and the package name of a directory with an
external test package.

Owner decision 2026-11-11 (fork patch 0124, extended to Go): a call through an interface value is an edge to the
interface method that DECLARES it -- also when the method comes from an embedded interface -- with the
implementing types' methods as possible callees. Through an interface of another module (`ctx.Err()`,
`err.Error()`) the declared target is outside the repository: EXTERNAL `go_external_interface_declared_method_dispatch`.

A directory whose first file is an external test package (`a_test.go`: `package lib_test`) is still package
`lib` to its importers: `lib.New()` resolves.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "go.mod": "module example.com/demo\n\ngo 1.22\n",
    "lib/a_test.go":
        "package lib_test\n\n"
        "import (\n\t\"testing\"\n\n\t\"example.com/demo/lib\"\n)\n\n"
        "func TestNew(t *testing.T) {\n\tlib.New() // R-own-package-from-external-test\n}\n",
    "lib/lib.go":
        "package lib\n\n"
        "type Reader interface { Read() int }\n\n"
        "type ReadCloser interface {\n\tReader\n\tClose() error\n}\n\n"
        "type file struct{}\n\n"
        "func (f *file) Read() int { return 1 }\n\n"
        "func (f *file) Close() error { return nil }\n\n"
        "type Box struct{ N int }\n\n"
        "func New() *Box { return &Box{} }\n",
    "use/use.go":
        "package use\n\n"
        "import (\n\t\"context\"\n\n\t\"example.com/demo/lib\"\n)\n\n"
        "func Use(ctx context.Context, rc lib.ReadCloser, err error) int {\n"
        "\tlib.New() // R-imported-package\n"
        "\trc.Close() // D-direct\n"
        "\t_ = ctx.Err() // X-external-interface\n"
        "\t_ = err.Error() // X-error\n"
        "\treturn rc.Read() // D-embedded\n"
        "}\n",
    "ext/ext.go":
        "package ext\n\n"
        "import \"github.com/example/metrics\"\n\n"
        "type counter struct{ n int }\n\n"
        "func (c *counter) Inc() { c.n++ }\n\n"
        "type stats struct{ hits metrics.Counter }\n\n"
        "type server struct{ st *stats }\n\n"
        "func (s *server) Hit(c metrics.Counter) {\n"
        "\ts.st.hits.Inc() // E-field-chain\n"
        "\tc.Inc() // E-parameter\n"
        "\tm := metrics.NewRegistry()\n"
        "\tm.Inc() // O-producer\n"
        "\tsub := m.Sub(\"x\").Child\n"
        "\tsub.Inc() // O-chain\n"
        "\tmine := newCounter()\n"
        "\tmine.Inc() // I-own-producer\n"
        "}\n\n"
        "func newCounter() *counter { return &counter{} }\n",
    "fv/fv.go":
        "package fv\n\n"
        "import \"context\"\n\n"
        "func cancel() {}\n\n"
        "func Funcs(apply func(int) int) int {\n"
        "\t_, cancel := context.WithCancel(context.Background())\n"
        "\tcancel() // X-library-func-value\n"
        "\tfor _, op := range map[string]func() int{\"a\": func() int { return 1 }, \"b\": func() int { return 2 }} {\n"
        "\t\t_ = op() // A-range-literals\n"
        "\t}\n"
        "\treturn apply(1) // P-parameter\n"
        "}\n\n"
        "type scenario struct{ sample func(int) int }\n\n"
        "func (s scenario) sampleOf(n int) int {\n\treturn s.sample(n) // F-self-field\n}\n\n"
        "func Use(sc scenario) int {\n"
        "\treturn sc.sample(1) // F-field\n"
        "}\n",
    "loc/loc.go":
        "package loc\n\n"
        "func minutes(m int) int { return m }\n\n"
        "func Run(cb func(int) int) int {\n"
        "\tminutes := func(m int) int { return m * 60 }\n"
        "\tvar fib func(int) int\n"
        "\tfib = func(n int) int {\n"
        "\t\tif n < 2 {\n\t\t\treturn n\n\t\t}\n"
        "\t\treturn fib(n-1) + fib(n-2) // L-recursive\n"
        "\t}\n"
        "\tpick := func() int { return 1 }\n"
        "\tpick = func() int { return 2 }\n"
        "\t_ = cb(1) // N-parameter\n"
        "\t_ = pick() // N-reassigned\n"
        "\treturn minutes(fib(3)) // L-shadowing-literal\n"
        "}\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def at(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("cg119")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg119")
    calls = json.loads(next(work.rglob("call_graph_go.json")).read_text())["calls"]

    def _at(marker, callee, many=False):
        rel = next(f for f, text in FILES.items() if marker in text)
        line = next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == rel and r.get("line") == line
                and str(r.get("callee_name") or "").rsplit(".", 1)[-1] == callee]
        assert hits if many else len(hits) == 1, (marker, [r for r in calls if r.get("line") == line])
        return hits if many else hits[0]
    return _at


@pytest.mark.parametrize("marker,callee,symbol", [
    ("D-direct", "Close", "lib/lib.go#ReadCloser.Close"),
    ("D-embedded", "Read", "lib/lib.go#Reader.Read"),
])
def test_a_call_through_an_interface_is_an_edge_to_its_declaration(at, marker, callee, symbol):
    r = at(marker, callee)
    assert (r["status"], r["reason"], r["callee_symbol"]) == (
        "RESOLVED_INTERNAL", "go_interface_declared_method_dispatch", symbol), r
    assert r["possible_callee_symbols"] == [f"lib/lib.go#file.{callee}"], r


@pytest.mark.parametrize("marker,callee,ext", [
    ("X-external-interface", "Err", "(context.Context).Err"),
    ("X-error", "Error", "(error).Error"),
])
def test_through_an_interface_of_another_module_the_call_is_external(at, marker, callee, ext):
    r = at(marker, callee)
    assert (r["status"], r["reason"]) == ("EXTERNAL", "go_external_interface_declared_method_dispatch"), r
    assert r["external_symbol"] == ext, r


@pytest.mark.parametrize("marker", ["E-field-chain", "E-parameter"])
def test_a_receiver_typed_by_another_modules_type_is_external_without_its_source(at, marker):
    r = at(marker, "Inc")  # the repository declares an `Inc` too, so "named nowhere" does not decide it
    assert (r["status"], r["reason"]) == ("EXTERNAL", "go_external_package_type_receiver_call"), r
    assert r["external_symbol"] == "(github.com/example/metrics.Counter).Inc", r


def test_a_function_value_made_by_a_library_is_external_and_shadows_the_package_function(at):
    r = at("X-library-func-value", "cancel")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "go_external_function_value_call"), r


def test_a_range_over_function_literals_offers_each_literal(at):
    r = at("A-range-literals", "op")
    assert (r["status"], r["reason"]) == ("AMBIGUOUS", "go_range_function_literal_call"), r
    assert r["possible_callee_symbols"] == ["fv/fv.go#Funcs.<closure#1>", "fv/fv.go#Funcs.<closure#2>"], r


def test_a_function_parameter_is_named_as_such(at):
    r = at("P-parameter", "apply")
    assert (r["status"], r["reason"], r["dynamic_kind"]) == ("DYNAMIC", "go_function_parameter_call", "parameter"), r


@pytest.mark.parametrize("marker", ["F-field", "F-self-field"])
def test_a_function_field_is_named_as_such(at, marker):
    r = at(marker, "sample")
    assert (r["status"], r["reason"], r["dynamic_kind"]) == ("DYNAMIC", "go_function_field_call", "field"), r


@pytest.mark.parametrize("marker", ["O-producer", "O-chain"])
def test_a_value_from_a_package_without_source_is_outside_code(at, marker):
    r = at(marker, "Inc")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "go_external_value_receiver_call"), r


def test_a_value_from_the_repository_keeps_its_own_resolution(at):
    r = at("I-own-producer", "Inc")
    assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", "ext/ext.go#counter.Inc"), r


@pytest.mark.parametrize("marker,callee,symbol", [
    ("L-shadowing-literal", "minutes", "loc/loc.go#Run.<closure#1>"),
    ("L-shadowing-literal", "fib", "loc/loc.go#Run.<closure#2>"),
    ("L-recursive", "fib", "loc/loc.go#Run.<closure#2>"),
])
def test_a_local_bound_to_one_function_literal_calls_it(at, marker, callee, symbol):
    hits = at(marker, callee, many=True)
    assert {(r["status"], r["reason"], r["callee_symbol"]) for r in hits} == {
        ("RESOLVED_INTERNAL", "go_local_function_literal_call", symbol)}, hits


@pytest.mark.parametrize("marker,callee", [("N-parameter", "cb"), ("N-reassigned", "pick")])
def test_a_parameter_or_a_reassigned_local_is_not_bound(at, marker, callee):
    assert at(marker, callee)["reason"] != "go_local_function_literal_call"


@pytest.mark.parametrize("marker", ["R-imported-package", "R-own-package-from-external-test"])
def test_a_package_whose_first_file_is_an_external_test_keeps_its_name(at, marker):
    r = at(marker, "New")
    assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", "lib/lib.go#New"), r
