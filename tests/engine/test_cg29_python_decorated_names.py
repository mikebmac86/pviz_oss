# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M3 (measured by tests/accuracy, pallets/click): engine patch 0150.

    @click.group()
    def cli(): ...

    @cli.command()            # was AMBIGUOUS: `cli` "is a function", its attribute a mystery
    def push(): ...

`cli` is not a function after the decorator ran: it is what the decorator returned. The decorator declares
that: `def group(..) -> Callable[[F], Group]`. So `cli` has the declared type `Group` and `cli.command` is
`Group.command`, resolved like a call on an annotated parameter (guarded for subclass overrides).
About 100 call sites in click.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "kit/__init__.py": "from .decorators import group, command, register, either, passthrough\n",
    "kit/core.py":
        "class Command:\n"
        "    def invoke(self):\n"
        "        return 1\n"
        "    def name(self):\n"
        "        return 'c'\n"
        "class Group(Command):\n"
        "    def command(self, *args, **kwargs) -> 't.Callable[[t.Callable], Command]':\n"
        "        return lambda f: Command()\n"
        "    def group(self, *args) -> 't.Callable[[t.Callable], Group]':\n"
        "        return lambda f: Group()\n"
        "    def add(self, cmd):\n"
        "        return cmd\n"
        "class Other:\n"
        "    def invoke(self):\n"
        "        return 2\n",
    "kit/decorators.py":
        "import typing as t\n"
        "from .core import Command, Group, Other\n"
        "F = t.TypeVar('F')\n"
        "G = t.TypeVar('G', bound=Group)\n"
        "@t.overload\n"
        "def group(name: t.Callable) -> Group: ...\n"
        "@t.overload\n"
        "def group(name: str = None, *, cls: t.Type[G], **attrs) -> t.Callable[[t.Callable], G]: ...\n"
        "@t.overload\n"
        "def group(name: str = None, cls: None = None, **attrs) -> t.Callable[[t.Callable], Group]: ...\n"
        "def group(name=None, cls=None, **attrs) -> t.Union[Group, t.Callable[[t.Callable], t.Union[Group, G]]]:\n"
        "    return lambda f: Group()\n"
        "def command(name=None) -> t.Callable[[t.Callable], Command]:\n"
        "    return lambda f: Command()\n"
        "def register(f) -> Command:\n"
        "    return Command()\n"
        "def either(name=None) -> t.Callable[[t.Callable], t.Union[Command, Other]]:\n"
        "    return lambda f: Command()\n"
        "def passthrough(f: F) -> F:\n"
        "    return f\n"
        "def untyped(name=None):\n"
        "    return lambda f: f\n",
    "app.py":
        "import kit\n"
        "from kit import command, register, passthrough\n"
        "from kit.decorators import untyped\n"
        "@kit.group()\n"
        "def cli():\n"
        "    pass\n"
        "@cli.command()  # R-module-decorator\n"
        "def push():\n"
        "    pass\n"
        "@cli.group()  # R-module-subgroup\n"
        "def remote():\n"
        "    pass\n"
        "@remote.command()  # R-chained\n"
        "def add():\n"
        "    pass\n"
        "cli.add(push)  # R-module-scope\n"
        "def main():\n"
        "    cli.add(push)  # R-from-function\n"
        "    push.invoke()  # R-command-method\n"
        "    return push.name()  # R-inherited-nothing-overrides\n"
        "def shadow(cli):\n"
        "    cli.add(1)  # N-parameter\n"
        "def rebound():\n"
        "    cli = make()\n"
        "    cli.add(1)  # N-local-rebinding\n"
        "def make():\n"
        "    return None\n",
    "tests/test_app.py":
        "import kit\n"
        "from kit import command, register, either, passthrough\n"
        "from kit.decorators import untyped\n"
        "def test_local():\n"
        "    @kit.group()\n"
        "    def cli():\n"
        "        pass\n"
        "    @cli.command()  # R-local\n"
        "    def sub():\n"
        "        pass\n"
        "    sub.invoke()  # R-local-command\n"
        "def test_bare_and_from_import():\n"
        "    @register\n"
        "    def one():\n"
        "        pass\n"
        "    one.invoke()  # R-bare\n"
        "    @command('x')\n"
        "    def two():\n"
        "        pass\n"
        "    two.invoke()  # R-from-import\n"
        "def test_bare_group():\n"
        "    @kit.group\n"
        "    def g():\n"
        "        pass\n"
        "    g.add(1)  # R-bare-overload\n"
        "def test_outermost_decides():\n"
        "    @command()\n"
        "    @passthrough\n"
        "    def a():\n"
        "        pass\n"
        "    a.invoke()  # R-outermost\n"
        "    @passthrough\n"
        "    @command()\n"
        "    def b():\n"
        "        pass\n"
        "    b.invoke()  # N-typevar-outermost\n"
        "def test_no_answer():\n"
        "    @either()\n"
        "    def c():\n"
        "        pass\n"
        "    c.invoke()  # N-two-classes\n"
        "    @untyped()\n"
        "    def d():\n"
        "        pass\n"
        "    d.invoke()  # N-no-annotation\n"
        "    def e():\n"
        "        pass\n"
        "    e.invoke()  # N-plain-function\n"
        "def test_reassigned():\n"
        "    @command()\n"
        "    def f():\n"
        "        pass\n"
        "    f = make()\n"
        "    f.invoke()  # N-reassigned\n"
        "def test_redefined():\n"
        "    @command()\n"
        "    def h():\n"
        "        pass\n"
        "    def h():\n"
        "        pass\n"
        "    h.invoke()  # N-redefined-plain\n"
        "def make():\n"
        "    return None\n",
    "twice.py":
        "import kit\n"
        "@kit.group()\n"
        "def cli():\n"
        "    pass\n"
        "cli = None\n"
        "def use():\n"
        "    cli.add(1)  # N-module-name-bound-twice\n",
}

SYMBOL = {
    "command": "kit/core.py#Group.command", "group": "kit/core.py#Group.group", "add": "kit/core.py#Group.add",
    "invoke": "kit/core.py#Command.invoke", "name": "kit/core.py#Command.name",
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
    tmp = tmp_path_factory.mktemp("py-decorated-names")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg29-py-decorated-names")
    calls = json.loads(next(work.rglob("call_graph_python.json")).read_text())["calls"]

    def find(marker):
        f, line = next((f, i) for f, t in FILES.items() for i, ln in enumerate(t.splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("receiver")]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("caller_file") == f and r.get("line") == line])
        return hits[0]
    return find


RESOLVED = [
    ("R-module-decorator", "command"), ("R-module-subgroup", "group"), ("R-chained", "command"),
    ("R-module-scope", "add"), ("R-from-function", "add"), ("R-local", "command"),
    ("R-bare-overload", "add"), ("R-inherited-nothing-overrides", "name"),
]


@pytest.mark.parametrize("marker,method", RESOLVED)
def test_a_decorated_name_has_the_class_its_decorator_declares(at, marker, method):
    r = at(marker)
    assert r["status"] == "RESOLVED_INTERNAL", r
    assert r["callee_symbol"] == SYMBOL[method] and r["reason"] == "python_decorated_name_receiver_call", r
    assert r["confidence"] == 0.75


@pytest.mark.parametrize("marker", ["R-command-method", "R-local-command", "R-bare", "R-from-import", "R-outermost"])
def test_a_method_another_class_also_defines_is_the_declared_target(at, marker):
    """`Other.invoke` exists too, but `Other` is no subclass of `Command`: the edge is `Command.invoke`."""
    r = at(marker)
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == SYMBOL["invoke"], r
    assert r["reason"] in ("python_decorated_name_receiver_call", "python_decorated_name_declared_method_dispatch"), r


@pytest.mark.parametrize("marker", [
    "N-parameter", "N-local-rebinding", "N-typevar-outermost", "N-two-classes", "N-no-annotation",
    "N-plain-function", "N-reassigned", "N-redefined-plain", "N-module-name-bound-twice",
])
def test_no_class_is_claimed_without_one_declared_answer(at, marker):
    r = at(marker)
    assert r["status"] != "RESOLVED_INTERNAL", r
    assert not str(r.get("reason", "")).startswith("python_decorated_name"), r
