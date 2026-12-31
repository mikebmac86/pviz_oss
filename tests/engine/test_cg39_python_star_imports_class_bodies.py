# SPDX-License-Identifier: AGPL-3.0-only
"""Recorded gaps: Python star imports and calls in class bodies.

Star imports. `from M import *` bound no name: a call of a starred name was UNRESOLVED, and a file with a
star import re-exported nothing, so a package facade (`pkg/__init__.py: from .core import *`) hid all of
`core`. When every star of a file names an internal module whose exports are statically known (a literal
`__all__`, or every public module-scope name), the star is the names it binds. Nothing is guessed when the
exports are not known: a computed `__all__`, an external module, an import cycle.

Class bodies. A call in a class body (`timeout = default_timeout()`) was not a call site at all. It is now
one, with the class as the caller; a name the class body binds never resolves to a module-level function.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

APP = (
    "from pkg.lib import *\n"
    "from pkg.noall import *\n"
    "\n"
    "\n"
    "def make_default():\n"
    "    return 7\n"
    "\n"
    "\n"
    "def shadowed_in_class():\n"
    "    return 8\n"
    "\n"
    "\n"
    "class Config:\n"
    "    value = make_default()  # CLASS-BODY\n"
    "    other = open_fn()  # CLASS-BODY-STAR\n"
    "    shadowed_in_class = len\n"
    "    size = shadowed_in_class([])  # CLASS-SCOPE-NAME\n"
    "\n"
    "    def method(self):\n"
    "        return public_fn()  # STAR-ALL-IN-METHOD\n"
    "\n"
    "\n"
    "def use():\n"
    "    a = public_fn()  # STAR-ALL\n"
    "    b = open_fn()  # STAR-NOALL\n"
    "    c = Exported()  # STAR-CLASS\n"
    "    d = c.run()  # STAR-METHOD\n"
    "    e = not_exported()  # NOT-IN-ALL\n"
    "    f = _private()  # PRIVATE\n"
    "    return a + b + d + e + f\n"
)
FILES = {
    "app.py": APP,
    "pkg/__init__.py": "",
    "pkg/lib.py":
        '__all__ = ["public_fn", "Exported"]\n\n\n'
        "def public_fn():\n    return 1\n\n\n"
        "def not_exported():\n    return 2\n\n\n"
        "class Exported:\n    def run(self):\n        return 3\n",
    "pkg/noall.py": "def open_fn():\n    return 4\n\n\ndef _private():\n    return 5\n",
    # a package facade: the star re-exports
    "facade/__init__.py": "from .core import *\nfrom .extra import named\n",
    "facade/core.py": "def core_fn():\n    return 1\n\n\nclass CoreThing:\n    def go(self):\n        return 2\n",
    "facade/extra.py": "def named():\n    return 3\n",
    "uses_facade.py":
        "from facade import core_fn, CoreThing, named\n"
        "import facade\n\n\n"
        "def run():\n"
        "    x = core_fn()  # FACADE-FN\n"
        "    y = CoreThing().go()  # FACADE-CLASS\n"
        "    z = named()  # FACADE-NAMED\n"
        "    return x + y + z + facade.core_fn()  # FACADE-ATTR\n",
    # a chain of stars
    "chain/__init__.py": "",
    "chain/a.py": "from chain.b import *\n",
    "chain/b.py": "from chain.c import *\n\n\ndef in_b():\n    return 1\n",
    "chain/c.py": "def in_c():\n    return 2\n",
    "uses_chain.py":
        "from chain.a import *\n\n\n"
        "def run():\n"
        "    return in_b() + in_c()  # CHAIN\n",
    # the importing file's own definition wins over a starred name
    "own.py":
        "from pkg.noall import *\n\n\n"
        "def open_fn():\n    return 0\n\n\n"
        "def run():\n"
        "    return open_fn()  # OWN-DEFINITION\n",
    # exports that are not known: nothing is bound
    "dyn/__init__.py": "",
    "dyn/computed.py": "def hidden():\n    return 1\n\n\n__all__ = [n for n in dir() if not n.startswith('_')]\n",
    "uses_computed.py": "from dyn.computed import *\n\n\ndef run():\n    return hidden()  # COMPUTED-ALL\n",
    "uses_external.py":
        "from pkg.noall import *\n"
        "from os.path import *\n\n\n"
        "def run():\n"
        "    return open_fn()  # EXTERNAL-STAR-IN-FILE\n",
    "cyc/__init__.py": "",
    "cyc/x.py": "from cyc.y import *\n\n\ndef in_x():\n    return 1\n",
    "cyc/y.py": "from cyc.x import *\n\n\ndef in_y():\n    return 2\n",
    "uses_cycle.py": "from cyc.x import *\n\n\ndef run():\n    return in_y()  # CYCLE\n",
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
    tmp = tmp_path_factory.mktemp("py-star-class")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg39-py-star-class")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    rows = []
    for p in sorted(work.rglob("call_graph_*.json")):
        rows.extend(r for r in (json.loads(p.read_text()).get("calls") or []) if r.get("language") == "python")

    def at(file, marker, name=None):
        line = next(i for i, ln in enumerate(FILES[file].splitlines(), 1) if marker in ln)
        hits = [r for r in rows if r.get("caller_file") == file and r.get("line") == line
                and (name is None or r.get("callee_name") == name)]
        assert len(hits) == 1, (file, marker, name, hits)
        return hits[0]

    return at


def _resolved(row, symbol):
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"] == symbol, row


def _open(row):
    assert row["status"] != "RESOLVED_INTERNAL" and not row.get("callee_symbol"), row


# ------------------------------------------------------------------------------ star imports

def test_names_of_a_literal_all_are_bound(calls):
    _resolved(calls("app.py", "STAR-ALL"), "pkg/lib.py#public_fn")
    _resolved(calls("app.py", "STAR-ALL-IN-METHOD"), "pkg/lib.py#public_fn")
    _resolved(calls("app.py", "STAR-CLASS"), "pkg/lib.py#Exported")
    _resolved(calls("app.py", "STAR-METHOD"), "pkg/lib.py#Exported.run")


def test_without_all_every_public_name_is_bound(calls):
    _resolved(calls("app.py", "STAR-NOALL"), "pkg/noall.py#open_fn")


def test_names_a_star_does_not_export_stay_open(calls):
    _open(calls("app.py", "NOT-IN-ALL"))          # defined in the module, left out of __all__
    _open(calls("app.py", "PRIVATE"))             # leading underscore, no __all__


def test_a_star_in_a_package_facade_reexports(calls):
    _resolved(calls("uses_facade.py", "FACADE-FN"), "facade/core.py#core_fn")
    _resolved(calls("uses_facade.py", "FACADE-CLASS", "CoreThing"), "facade/core.py#CoreThing")
    _resolved(calls("uses_facade.py", "FACADE-CLASS", "go"), "facade/core.py#CoreThing.go")
    _resolved(calls("uses_facade.py", "FACADE-NAMED"), "facade/extra.py#named")   # the facade's named import too
    _resolved(calls("uses_facade.py", "FACADE-ATTR", "core_fn"), "facade/core.py#core_fn")


def test_a_chain_of_stars_is_followed(calls):
    _resolved(calls("uses_chain.py", "CHAIN", "in_b"), "chain/b.py#in_b")
    _resolved(calls("uses_chain.py", "CHAIN", "in_c"), "chain/c.py#in_c")


def test_the_files_own_definition_wins(calls):
    _resolved(calls("own.py", "OWN-DEFINITION"), "own.py#open_fn")


def test_unknown_exports_bind_nothing(calls):
    _open(calls("uses_computed.py", "COMPUTED-ALL"))
    _open(calls("uses_external.py", "EXTERNAL-STAR-IN-FILE"))   # os.path may export the name too
    _open(calls("uses_cycle.py", "CYCLE"))


# ------------------------------------------------------------------------------ class bodies

def test_calls_in_a_class_body_are_call_sites_of_the_class(calls):
    row = calls("app.py", "CLASS-BODY")
    _resolved(row, "app.py#make_default")
    assert row["caller_symbol"] == "app.py#Config"
    star = calls("app.py", "CLASS-BODY-STAR")
    _resolved(star, "pkg/noall.py#open_fn")
    assert star["caller_symbol"] == "app.py#Config"


def test_a_class_scope_name_is_not_the_module_function(calls):
    row = calls("app.py", "CLASS-SCOPE-NAME")
    assert row.get("callee_symbol") != "app.py#shadowed_in_class", row
