# SPDX-License-Identifier: AGPL-3.0-only
"""`self.field.method()` in a mixin, where the class that inherits the mixin sets the field.

Found by the agent trial of 2026-12-04: a 2,000-line workflow class was split into mixins. Every
`self._runtime.replace_strategy_order(..)` that moved into a mixin became `python_attribute_call_complex_receiver`
(the mixin declares no `_runtime`; the composing class's `__init__` does), and the revision check listed the
called methods as new unused-code candidates on a change that moved code and changed nothing.

The field's type is taken from the classes that inherit the mixin, when all of them that have the field agree on
one internal class. Each rule is pinned next to the conservative behaviour beside it.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "app/__init__.py": "",
    "app/parts.py":
        "class Runtime:\n"
        "    def replace(self, key):\n        return key\n\n"
        "    def stop(self):\n        return None\n\n\n"
        "class FastRuntime(Runtime):\n"
        "    def stop(self):\n        return 1\n\n\n"
        "class Ledger:\n"
        "    def replace(self, key):\n        return key\n\n"
        "    def entry(self):\n        return 1\n",
    "app/mixins.py":
        "class EntryMixin:\n"
        "    def enter(self):\n"
        "        self._runtime.replace(1)  # M-host-field\n"
        "        self._runtime.stop()  # M-host-field-override\n"
        "        self._ledger.entry()  # M-second-host-agrees\n"
        "        self._mixed.replace(2)  # N-hosts-disagree\n"
        "        self._loose.replace(3)  # N-host-field-untyped\n"
        "        self._nowhere.replace(4)  # N-no-host-has-it\n"
        "        self._runtime.missing()  # N-no-method\n"
        "        self._base_field.entry()  # M-host-ancestor\n\n\n"
        "class Lonely:\n"
        "    def go(self):\n"
        "        self._runtime.replace(1)  # N-no-host\n\n\n"
        "class OwnField:\n"
        "    def __init__(self, ledger):\n"
        "        self._runtime = ledger\n\n"
        "    def go(self):\n"
        "        self._runtime.replace(1)  # N-own-untyped-field-wins\n",
    "app/flow.py":
        "from app.mixins import EntryMixin, OwnField\n"
        "from app.parts import Ledger, Runtime\n\n\n"
        "class Base:\n"
        "    def __init__(self, ledger: Ledger):\n"
        "        self._base_field = ledger\n\n\n"
        "class Flow(EntryMixin, Base):\n"
        "    def __init__(self, runtime: Runtime, ledger: Ledger, loose):\n"
        "        Base.__init__(self, ledger)\n"
        "        self._runtime = runtime\n"
        "        self._ledger = ledger\n"
        "        self._mixed = runtime\n"
        "        self._loose = loose\n\n\n"
        "class SubFlow(Flow):\n"
        "    pass\n\n\n"
        "class OtherFlow(EntryMixin, Base):\n"
        "    def __init__(self, runtime: Runtime, ledger: Ledger):\n"
        "        Base.__init__(self, ledger)\n"
        "        self._runtime = runtime\n"
        "        self._ledger = ledger\n"
        "        self._mixed = ledger\n\n\n"
        "class Typed(OwnField):\n"
        "    def __init__(self, runtime: Runtime):\n"
        "        self._runtime = runtime\n",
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
    tmp = tmp_path_factory.mktemp("py-mixin-host-fields")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg76-python-mixin-host-fields")
    calls = json.loads(next(work.rglob("call_graph_python.json")).read_text())["calls"]

    def find(marker, name):
        for f, text in FILES.items():
            for i, ln in enumerate(text.splitlines(), 1):
                if ln.rstrip().endswith("# " + marker):
                    hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == i
                            and r.get("callee_name") == name]
                    assert hits, f"no call row {name} at {marker}: {[r for r in calls if r.get('line') == i]}"
                    return hits[0]
        raise AssertionError(marker)
    return find


@pytest.mark.parametrize("marker,name,target", [
    ("M-host-field", "replace", "parts.py#Runtime.replace"),
    ("M-second-host-agrees", "entry", "parts.py#Ledger.entry"),
    ("M-host-ancestor", "entry", "parts.py#Ledger.entry"),      # the field is set by a base of the composing class
])
def test_a_field_set_by_the_composing_class_types_the_call_in_the_mixin(at, marker, name, target):
    r = at(marker, name)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "python_mixin_host_field_receiver_call"), r
    assert r["callee_symbol"].endswith(target), r
    assert r["confidence"] <= 0.72, r


def test_an_overridden_method_is_an_edge_to_the_declared_target_with_the_overrides_listed(at):
    r = at("M-host-field-override", "stop")
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "python_mixin_host_field_declared_method_dispatch"), r
    assert r["callee_symbol"].endswith("parts.py#Runtime.stop"), r
    assert [x.rsplit("#", 1)[1] for x in r["possible_callee_symbols"]] == ["FastRuntime.stop"], r


@pytest.mark.parametrize("marker,name", [
    ("N-hosts-disagree", "replace"),            # one composing class holds a Runtime there, another a Ledger
    ("N-host-field-untyped", "replace"),        # the composing class assigns it from an unannotated parameter
    ("N-no-host-has-it", "replace"),            # no composing class sets the field
    ("N-no-method", "missing"),                 # the field's class has no such method
    ("N-no-host", "replace"),                   # nothing inherits the class
    ("N-own-untyped-field-wins", "replace"),    # the class sets the field itself, untyped: subclasses are not asked
])
def test_what_stays_unresolved(at, marker, name):
    r = at(marker, name)
    assert r["status"] != "RESOLVED_INTERNAL", r
