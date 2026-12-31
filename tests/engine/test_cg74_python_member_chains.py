# SPDX-License-Identifier: AGPL-3.0-only
"""A call through a typed member: `owner.member.method()`.

Found by using PViz on a rename (`OrderJournal.get` in a 97,000-line application): the caller list covered 10 of
the 35 files that call the method. The application reaches the journal through its owner
(`order_manager.journal.get(..)`, `self._order_manager.journal.get(..)`), and every such call was
`python_attribute_call_complex_receiver`: no edge.

The owner is a name whose class the function declares or proves, `self`, or a typed field of `self`; the member
is a field or a property whose type the owner's class declares. The method then resolves on that declared type
like an annotated parameter. Each rule is pinned next to the conservative behaviour beside it.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "app/__init__.py": "",
    "app/journal.py":
        "class Journal:\n"
        "    def get(self, key):\n        return key\n\n"
        "    def put(self, key):\n        return key\n\n\n"
        "class AuditJournal(Journal):\n"
        "    def put(self, key):\n        return None\n\n\n"
        "class Other:\n"
        "    def get(self, key):\n        return key\n",
    "app/manager.py":
        "from functools import cached_property\n"
        "from app.journal import Journal, Other\n\n\n"
        "class Manager:\n"
        "    def __init__(self, journal: Journal, spare, flag):\n"
        "        self._journal = journal\n"
        "        self.spare = spare\n"
        "        self.direct = Journal()\n\n"
        "    @property\n"
        "    def journal(self) -> Journal:\n        return self._journal\n\n"
        "    @cached_property\n"
        "    def cached(self) -> Journal:\n        return self._journal\n\n"
        "    @property\n"
        "    def untyped(self):\n        return self._journal\n\n"
        "    @property\n"
        "    def other(self) -> Other:\n        return Other()\n\n"
        "    def method(self) -> Journal:\n        return self._journal\n\n"
        "    def own(self):\n"
        "        return self.journal.get(1)  # S-self-property\n\n\n"
        "class SubManager(Manager):\n"
        "    pass\n",
    "app/use.py":
        "from app.manager import Manager, SubManager\n"
        "from app.journal import Journal\n\n\n"
        "def by_param(manager: Manager, loose):\n"
        "    manager.journal.get(1)  # P-property\n"
        "    manager.cached.get(2)  # P-cached-property\n"
        "    manager._journal.get(3)  # P-field\n"
        "    manager.direct.get(4)  # P-constructed-field\n"
        "    manager.journal.put(5)  # P-override\n"
        "    manager.other.get(6)  # P-other-class\n"
        "    manager.untyped.get(7)  # N-untyped-property\n"
        "    manager.spare.get(8)  # N-untyped-field\n"
        "    manager.method.get(9)  # N-plain-method\n"
        "    manager.journal.missing(10)  # N-no-method\n"
        "    loose.journal.get(11)  # N-untyped-owner\n"
        "    manager.nothing.get(12)  # N-unknown-member\n\n\n"
        "def by_construction():\n"
        "    made = Manager(Journal(), None, 0)\n"
        "    return made.journal.get(1)  # C-constructed\n\n\n"
        "def inherited(sub: SubManager):\n"
        "    return sub.journal.get(1)  # I-inherited-property\n\n\n"
        "class Workflow:\n"
        "    def __init__(self, manager: Manager, loose):\n"
        "        self._manager = manager\n"
        "        self._loose = loose\n\n"
        "    def run(self):\n"
        "        self._manager.journal.get(1)  # W-self-field-property\n"
        "        self._manager._journal.get(2)  # W-self-field-field\n"
        "        self._loose.journal.get(3)  # N-self-untyped-field\n",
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
    tmp = tmp_path_factory.mktemp("py-member-chains")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg74-python-member-chains")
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
    ("P-property", "get", "journal.py#Journal.get"),
    ("P-cached-property", "get", "journal.py#Journal.get"),
    ("P-field", "get", "journal.py#Journal.get"),
    ("P-constructed-field", "get", "journal.py#Journal.get"),
    ("P-other-class", "get", "journal.py#Other.get"),
    ("C-constructed", "get", "journal.py#Journal.get"),
    ("I-inherited-property", "get", "journal.py#Journal.get"),
    ("W-self-field-property", "get", "journal.py#Journal.get"),
    ("W-self-field-field", "get", "journal.py#Journal.get"),
    ("S-self-property", "get", "journal.py#Journal.get"),
])
def test_a_call_through_a_typed_member_resolves_on_the_members_declared_type(at, marker, name, target):
    r = at(marker, name)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "python_member_chain_receiver_call"), r
    assert r["callee_symbol"].endswith(target), r


def test_an_overridden_method_is_an_edge_to_the_declared_target_with_the_overrides_listed(at):
    r = at("P-override", "put")
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "python_member_chain_declared_method_dispatch"), r
    assert r["callee_symbol"].endswith("journal.py#Journal.put"), r
    assert [x.rsplit("#", 1)[1] for x in r["possible_callee_symbols"]] == ["AuditJournal.put"], r


@pytest.mark.parametrize("marker,name", [
    ("N-untyped-property", "get"),     # a property without a return annotation
    ("N-untyped-field", "get"),        # a field assigned from an unannotated parameter
    ("N-plain-method", "get"),         # `manager.method` is a bound method, not the value it returns
    ("N-no-method", "missing"),        # the member's class has no such method
    ("N-untyped-owner", "get"),        # nothing declares the owner's class
    ("N-unknown-member", "get"),       # the owner's class declares no such member
    ("N-self-untyped-field", "get"),   # the owner is a field of self without a declared type
])
def test_a_chain_with_an_undeclared_link_gets_no_edge(at, marker, name):
    r = at(marker, name)
    assert r["status"] != "RESOLVED_INTERNAL", r
