# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul (Python): fixtures that return a method result, and methods of an external base class.

pallets/flask's tests take `client`, a fixture written `def client(app): return app.test_client()`, where `app` is
a fixture proven to be `Flask` and `Flask.test_client` is annotated `-> FlaskClient`. The fixture's type is the
DECLARED return type of that method (producer kind `annotated_method_result`, lower confidence than a proven
construction). `FlaskClient(Client)` with `from werkzeug.test import Client`: `client.get(..)`, declared by no
internal class, is the external base's method -- EXTERNAL `python_method_inherited_from_external_base` (0.7).
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "pkg/__init__.py": "",
    "pkg/testing.py":
        "from werkzeug.test import Client\n\n\n"
        "class AppClient(Client):\n"
        "    def session_transaction(self):\n        return 1\n\n\n"
        "class Plain:\n"
        "    def own(self):\n        return 1\n",
    "pkg/config.py":
        "from jinja2 import Environment as BaseEnvironment\n\n\n"
        "class Config(dict):\n"
        "    def from_mapping(self, m):\n        return m\n\n\n"
        "class Environment(BaseEnvironment):\n"
        "    def own(self):\n        return 1\n",
    "pkg/app.py":
        "from pkg.testing import AppClient, Plain\n"
        "from pkg.config import Config, Environment\n\n\n"
        "class App:\n"
        "    def __init__(self):\n        self.config = self.make_config()\n\n"
        "    def make_config(self) -> Config:\n        return Config()\n\n"
        "    @property\n"
        "    def jinja_env(self) -> Environment:\n        return Environment()\n\n"
        "    def test_client(self) -> AppClient:\n        return AppClient()\n\n"
        "    def plain(self) -> Plain:\n        return Plain()\n\n"
        "    def unknown(self):\n        return Plain()\n",
    "tests/conftest.py":
        "import pytest\n\nfrom pkg.app import App\n\n\n"
        "@pytest.fixture\n"
        "def app():\n    return App()\n\n\n"
        "@pytest.fixture\n"
        "def client(app):\n    return app.test_client()\n\n\n"
        "@pytest.fixture\n"
        "def plain(app):\n    return app.plain()\n\n\n"
        "@pytest.fixture\n"
        "def unannotated(app):\n    return app.unknown()\n\n\n"
        "@pytest.fixture\n"
        "def yielded():\n    app = App()\n    yield app\n    app.plain()\n",
    "pkg/nested.py":
        "import functools\n\nfrom celery import Task\n\n\n"
        "def stream(items):\n"
        "    def generate():\n"
        "        yield from items\n"
        "        helper()  # D-inner-to-sibling\n\n"
        "    def helper():\n        return 1\n\n"
        "    return list(generate())  # D-nested\n\n\n"
        "def outer():\n"
        "    def index():\n"
        "        def gen():\n            return 1\n"
        "        return gen()  # D-two-levels\n"
        "    return index()\n\n\n"
        "def rebound(flag):\n"
        "    def f():\n        return 1\n"
        "    if flag:\n        f = len\n"
        "    return f()  # N-rebound\n\n\n"
        "def decorated():\n"
        "    @functools.lru_cache(maxsize=2)  # O-decorator-call\n"
        "    def g():\n        return 1\n"
        "    return g()  # N-decorated\n\n\n"
        "def param(h):\n"
        "    def inner():\n        return h()  # N-parameter\n"
        "    return inner()\n\n\n"
        "class Outer:\n"
        "    def run(self):\n        return 1\n\n"
        "    def build(self):\n"
        "        class Handler:\n"
        "            def get(self):\n                return self.post()  # S-nested-class-self\n\n"
        "            def post(self):\n                return self.run()  # S-not-outer-class\n\n"
        "        def wrap(self):\n            return self.run()  # S-rebound-param\n"
        "        self.run()  # S-outer-self\n"
        "        return Handler, wrap\n\n\n"
        "def factory():\n"
        "    class Local:\n"
        "        def a(self):\n            return self.b()  # S-function-class\n\n"
        "        def b(self):\n            return 1\n"
        "    return Local\n\n\n"
        "def tasks():\n"
        "    class AppTask(Task):\n"
        "        def __call__(self):\n            return self.run()  # N-nested-declared-in-body\n\n"
        "        run = None\n\n"
        "    class Own(Task):\n"
        "        def go(self):\n            return self.retry()  # X-nested-undeclared\n\n"
        "    class Sub(Outer):\n"
        "        def go(self):\n            return self.retry()  # N-nested-internal-base\n"
        "    return AppTask, Own, Sub\n",
    "tests/test_use.py":
        "def test_it(client, plain, unannotated, yielded):\n"
        "    client.session_transaction()  # R-own-method\n"
        "    client.get('/')  # X-external-base\n"
        "    plain.own()  # R-plain\n"
        "    plain.missing()  # N-no-external-base\n"
        "    unannotated.own()  # N-unannotated\n"
        "    yielded.plain()  # Y-yield-fixture\n"
        "    c = yielded.test_client()\n"
        "    c.session_transaction()  # A-annotated-local\n\n\n"
        "def test_chains(app):\n"
        "    app.config.from_mapping({})  # C-field-from-method\n"
        "    app.config.update({})  # X-builtin-base-method\n"
        "    app.config.own()  # N-not-on-builtin\n"
        "    app.jinja_env.filters.keys()  # X-external-member-value\n"
        "    app.jinja_env.own()  # C-property\n\n\n"
        "class TestGroup:\n"
        "    def plain(self):\n        return 1\n\n"
        "    def test_method(self, client, plain):\n"
        "        client.session_transaction()  # M-test-method\n"
        "        plain.own()  # N-class-shadows-fixture\n",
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
    tmp = tmp_path_factory.mktemp("cg120")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg120")
    calls = json.loads(next(work.rglob("call_graph_python.json")).read_text())["calls"]

    def _at(marker):
        text = FILES["tests/test_use.py"]
        line = next(i for i, ln in enumerate(text.splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == "tests/test_use.py" and r.get("line") == line]
        assert len(hits) == 1, (marker, hits)
        return hits[0]
    _at.calls = calls
    return _at


@pytest.mark.parametrize("marker,symbol", [
    ("R-own-method", "pkg/testing.py#AppClient.session_transaction"),
    ("R-plain", "pkg/testing.py#Plain.own"),
])
def test_a_fixture_returning_an_annotated_method_result_types_its_parameter(at, marker, symbol):
    r = at(marker)
    assert (r["status"], r["reason"], r["callee_symbol"]) == (
        "RESOLVED_INTERNAL", "python_pytest_fixture_receiver_call", symbol), r


@pytest.mark.parametrize("marker,reason,symbol", [
    ("Y-yield-fixture", "python_pytest_fixture_receiver_call", "pkg/app.py#App.plain"),
    ("M-test-method", "python_pytest_fixture_receiver_call", "pkg/testing.py#AppClient.session_transaction"),
    ("A-annotated-local", "python_annotated_result_receiver_call", "pkg/testing.py#AppClient.session_transaction"),
])
def test_yield_fixtures_test_methods_and_annotated_locals(at, marker, reason, symbol):
    r = at(marker)
    assert (r["status"], r["reason"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", reason, symbol), r


@pytest.mark.parametrize("marker,symbol", [
    ("C-field-from-method", "pkg/config.py#Config.from_mapping"),
    ("C-property", "pkg/config.py#Environment.own"),
])
def test_member_chains_follow_declared_types(at, marker, symbol):
    r = at(marker)
    assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", symbol), r


@pytest.mark.parametrize("marker,reason", [
    ("X-builtin-base-method", "python_method_inherited_from_external_base"),
    ("X-external-member-value", "python_external_member_value_call"),
])
def test_chains_into_external_bases_are_external(at, marker, reason):
    r = at(marker)
    assert (r["status"], r["reason"]) == ("EXTERNAL", reason), r


def test_a_name_the_builtin_base_lacks_is_not_claimed(at):
    r = at("N-not-on-builtin")
    assert r["status"] != "EXTERNAL", r


def test_a_class_member_of_the_fixture_name_is_not_seeded(at):
    assert at("N-class-shadows-fixture")["reason"] != "python_pytest_fixture_receiver_call"


def test_a_method_of_an_external_base_is_external(at):
    r = at("X-external-base")
    assert (r["status"], r["reason"], r["confidence"]) == (
        "EXTERNAL", "python_method_inherited_from_external_base", 0.7), r


@pytest.mark.parametrize("marker", ["N-no-external-base", "N-unannotated"])
def test_without_an_external_base_or_an_annotation_nothing_is_claimed(at, marker):
    r = at(marker)
    assert r["status"] != "RESOLVED_INTERNAL" and r["reason"] != "python_method_inherited_from_external_base", r


@pytest.fixture(scope="module")
def nested(at):
    calls = at.calls

    def _n(marker):
        text = FILES["pkg/nested.py"]
        line = next(i for i, ln in enumerate(text.splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == "pkg/nested.py" and r.get("line") == line
                and r.get("callee_name") not in ("list", "len")]
        assert len(hits) == 1, (marker, hits)
        return hits[0]
    return _n


@pytest.mark.parametrize("marker,symbol", [
    ("D-nested", "pkg/nested.py#stream.generate"),
    ("D-inner-to-sibling", "pkg/nested.py#stream.helper"),
    ("D-two-levels", "pkg/nested.py#outer.index.gen"),
])
def test_a_call_of_a_nested_def_is_an_edge_to_it(nested, marker, symbol):
    r = nested(marker)
    assert (r["status"], r["reason"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", "python_nested_function_call", symbol), r


@pytest.mark.parametrize("marker", ["N-rebound", "N-decorated", "N-parameter"])
def test_a_rebound_decorated_or_parameter_name_is_not_bound_to_a_nested_def(nested, marker):
    assert nested(marker)["reason"] != "python_nested_function_call"


def _nested_rows(at, marker, callee):
    text = FILES["pkg/nested.py"]
    line = next(i for i, ln in enumerate(text.splitlines(), 1) if marker in ln)
    hits = [r for r in at.calls if r.get("caller_file") == "pkg/nested.py" and r.get("line") == line
            and r.get("callee_name") == callee]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker,callee,caller,enclosing", [
    ("D-inner-to-sibling", "helper", "pkg/nested.py#stream.generate", "pkg/nested.py#stream"),
    ("D-two-levels", "gen", "pkg/nested.py#outer.index", "pkg/nested.py#outer"),
    ("D-nested", "generate", "pkg/nested.py#stream", None),
    ("O-decorator-call", "lru_cache", "pkg/nested.py#decorated", None),
])
def test_a_nested_def_is_the_caller_of_the_calls_in_its_body(at, marker, callee, caller, enclosing):
    r = _nested_rows(at, marker, callee)
    assert (r["caller_symbol"], r.get("caller_enclosing_symbol")) == (caller, enclosing), r


@pytest.mark.parametrize("marker,caller,symbol", [
    ("S-nested-class-self", "pkg/nested.py#Outer.build.Handler.get", "pkg/nested.py#Outer.build.Handler.post"),
    ("S-function-class", "pkg/nested.py#factory.Local.a", "pkg/nested.py#factory.Local.b"),
])
def test_self_in_a_nested_class_is_that_class(nested, marker, caller, symbol):
    r = nested(marker)
    assert (r["status"], r["reason"], r["caller_symbol"], r["callee_symbol"]) == (
        "RESOLVED_INTERNAL", "python_nested_class_self_method_call", caller, symbol), r


def test_self_in_a_nested_class_is_not_the_outer_class(nested):
    r = nested("S-not-outer-class")
    assert (r["status"], r["reason"]) == ("UNRESOLVED", "python_nested_class_self_method_not_found"), r


def test_a_nested_function_taking_self_does_not_reach_the_outer_class(nested):
    assert nested("S-rebound-param")["status"] != "RESOLVED_INTERNAL"


def test_a_nested_class_of_an_external_base_inherits_undeclared_methods_from_it(nested):
    r = nested("X-nested-undeclared")
    assert (r["status"], r["reason"], r["confidence"]) == (
        "EXTERNAL", "python_method_inherited_from_external_base", 0.7), r


@pytest.mark.parametrize("marker", ["N-nested-declared-in-body", "N-nested-internal-base"])
def test_a_name_set_in_the_body_or_an_internal_base_is_not_claimed_external(nested, marker):
    r = nested(marker)
    assert (r["status"], r["reason"]) == ("UNRESOLVED", "python_nested_class_self_method_not_found"), r


def test_the_methods_own_self_still_resolves(nested):
    r = nested("S-outer-self")
    assert (r["status"], r["reason"], r["callee_symbol"]) == (
        "RESOLVED_INTERNAL", "python_self_method_call", "pkg/nested.py#Outer.run"), r
