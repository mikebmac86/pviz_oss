# SPDX-License-Identifier: AGPL-3.0-only
"""A receiver unpacked from the tuple a helper returns: `journal, manager = make(); journal.get(..)`.

Found by using PViz on a rename (`OrderJournal.get`): 123 of the call sites the caller list missed were in tests
that build their objects in one helper and unpack them (`broker, journal, manager = make_manager(tmp_path)`).
Each was `python_receiver_shadowed_by_local_binding`: the name is assigned locally and nothing proved its class.

A helper whose every `return` is a tuple of the same length, with a proven instance at a position, gives that
class to the name unpacked at that position. Each rule is pinned next to the conservative behaviour beside it.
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
        "class Journal:\n"
        "    def get(self, key):\n        return key\n\n\n"
        "class Manager:\n"
        "    def __init__(self, journal: Journal):\n"
        "        self._journal = journal\n\n"
        "    @property\n"
        "    def journal(self) -> Journal:\n        return self._journal\n\n"
        "    def submit(self):\n        return 1\n",
    "app/helpers.py":
        "from app.parts import Journal, Manager\n\n\n"
        "def make(path):\n"
        "    journal = Journal()\n"
        "    manager = Manager(journal)\n"
        "    return path, journal, manager\n\n\n"
        "def make_branches(flag):\n"
        "    if flag:\n"
        "        return Journal(), Manager(Journal())\n"
        "    journal = Journal()\n"
        "    return journal, Manager(journal)\n\n\n"
        "def make_disagree(flag):\n"
        "    if flag:\n"
        "        return Journal(), Manager(Journal())\n"
        "    return Manager(Journal()), Journal()\n\n\n"
        "def make_sizes(flag):\n"
        "    if flag:\n"
        "        return Journal(), Manager(Journal())\n"
        "    return Journal(), Manager(Journal()), 1\n\n\n"
        "def make_starred(rest):\n"
        "    return (Journal(), *rest)\n\n\n"
        "def make_or_none(flag):\n"
        "    if flag:\n"
        "        return Journal(), Manager(Journal())\n"
        "    return None\n",
    "tests/test_use.py":
        "from app.helpers import make, make_branches, make_disagree, make_sizes, make_starred, make_or_none\n\n\n"
        "def test_unpacked(tmp_path):\n"
        "    path, journal, manager = make(tmp_path)\n"
        "    journal.get(1)  # U-name\n"
        "    manager.submit()  # U-second\n"
        "    manager.journal.get(2)  # U-member-chain\n"
        "    check(lambda: journal.get(3))  # U-lambda\n"
        "    path.get(4)  # N-unproven-position\n\n\n"
        "def test_branches():\n"
        "    journal, manager = make_branches(True)\n"
        "    journal.get(1)  # B-agreeing-returns\n\n\n"
        "def test_list_target():\n"
        "    [journal, manager] = make_branches(True)\n"
        "    journal.get(1)  # L-list-target\n\n\n"
        "def test_rebound():\n"
        "    journal, manager = make_branches(True)\n"
        "    journal = object()\n"
        "    journal.get(1)  # N-rebound\n\n\n"
        "def test_disagree():\n"
        "    journal, manager = make_disagree(True)\n"
        "    journal.get(1)  # N-returns-disagree\n\n\n"
        "def test_sizes():\n"
        "    journal, manager = make_sizes(True)\n"
        "    journal.get(1)  # N-returns-differ-in-length\n\n\n"
        "def test_wrong_count():\n"
        "    journal, manager, extra = make_branches(True)\n"
        "    journal.get(1)  # N-count-mismatch\n\n\n"
        "def test_starred_target():\n"
        "    journal, *others = make_branches(True)\n"
        "    journal.get(1)  # N-starred-target\n\n\n"
        "def test_starred_return():\n"
        "    journal, other = make_starred([1])\n"
        "    journal.get(1)  # N-starred-return\n\n\n"
        "def test_or_none():\n"
        "    journal, manager = make_or_none(True)\n"
        "    journal.get(1)  # N-may-return-none\n\n\n"
        "def test_whole():\n"
        "    both = make_branches(True)\n"
        "    both.get(1)  # N-not-unpacked\n\n\n"
        "def check(f):\n    return f()\n",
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
    tmp = tmp_path_factory.mktemp("py-unpacked")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg75-python-unpacked")
    calls = json.loads(next(work.rglob("call_graph_python.json")).read_text())["calls"]
    f = "tests/test_use.py"
    lines = FILES[f].splitlines()

    def find(marker, name):
        line = next(i for i, ln in enumerate(lines, 1) if ln.rstrip().endswith("# " + marker))
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line
                and r.get("callee_name") == name]
        assert hits, f"no call row {name} at {marker}: {[r for r in calls if r.get('line') == line]}"
        return hits[0]
    return find


@pytest.mark.parametrize("marker,name,target", [
    ("U-name", "get", "parts.py#Journal.get"),
    ("U-second", "submit", "parts.py#Manager.submit"),
    ("U-lambda", "get", "parts.py#Journal.get"),
    ("B-agreeing-returns", "get", "parts.py#Journal.get"),
    ("L-list-target", "get", "parts.py#Journal.get"),
])
def test_a_name_unpacked_from_a_helpers_tuple_has_the_class_at_its_position(at, marker, name, target):
    r = at(marker, name)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "python_unpacked_return_receiver_call"), r
    assert r["callee_symbol"].endswith(target), r
    assert r["confidence"] < 0.75, r


def test_an_unpacked_owner_carries_a_member_chain(at):
    r = at("U-member-chain", "get")
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "python_member_chain_receiver_call"), r
    assert r["callee_symbol"].endswith("parts.py#Journal.get"), r


@pytest.mark.parametrize("marker", [
    "N-unproven-position",              # the helper proves nothing about that position
    "N-rebound",                        # assigned again after the unpacking
    "N-returns-disagree",               # two returns put different classes at the position
    "N-returns-differ-in-length",       # two returns of different lengths
    "N-count-mismatch",                 # three names from a two-element tuple
    "N-starred-target",                 # `a, *rest = ..`
    "N-starred-return",                 # `return (x, *rest)`
    "N-may-return-none",                # one return is not a tuple
    "N-not-unpacked",                   # the tuple itself is not an instance of anything
])
def test_an_unpacking_that_proves_nothing_gets_no_edge(at, marker):
    r = at(marker, "get")
    assert r["status"] != "RESOLVED_INTERNAL", r
