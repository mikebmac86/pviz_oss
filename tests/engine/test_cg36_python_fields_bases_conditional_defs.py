# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, audit gap G6 (measured on pallets/click): Python fields typed by construction,
subscripted bases, conditionally defined functions.

    self.store = Store()        ...  self.store.save()        was UNRESOLVED (complex receiver)
    class Sub(Boxed[int])       ...  self.base_method()       was AMBIGUOUS (the subscripted base was skipped)
    if WIN: def f(): ..  else: def f(): ..   ...  f()         was UNRESOLVED (unknown name)
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "app/__init__.py": "",
    "app/store.py":
        "class Store:\n    def save(self):\n        return 1\n\n"
        "class Other:\n    def save(self):\n        return 2\n\n"
        "class Base:\n    def base_method(self):\n        return 3\n\n"
        "def make_store():\n    return Store()\n",
    "app/main.py":
        "import sys\n"
        "from typing import Generic, TypeVar\n"
        "from app.store import Store, Other, Base, make_store\n"
        "T = TypeVar('T')\n"
        "class Service:\n"
        "    def __init__(self, flag):\n"
        "        self.store = Store()\n"
        "        self.made = make_store()\n"
        "        self.either = Store()\n"
        "        if flag:\n"
        "            self.either = Other()\n"
        "    def run(self):\n"
        "        self.store.save()  # R-field-constructed\n"
        "        self.made.save()  # N-field-from-a-function\n"
        "        return self.either.save()  # N-field-two-classes\n"
        "class Boxed(Base, Generic[T]):\n"
        "    pass\n"
        "class Sub(Boxed[int]):\n"
        "    def run(self):\n"
        "        return self.base_method()  # R-subscripted-parent\n"
        "class Plain(Generic[T]):\n"
        "    def own(self):\n"
        "        return 1\n"
        "    def run(self):\n"
        "        return self.own()  # R-generic-only-base-unchanged\n"
        "if sys.platform == 'win32':\n"
        "    def cond():\n        return 1\n"
        "else:\n"
        "    def cond():\n        return 2\n"
        "try:\n"
        "    from fastlib import speedy\n"
        "except ImportError:\n"
        "    def speedy():\n        return 3\n"
        "def use():\n"
        "    cond()  # R-defined-in-both-branches\n"
        "    speedy()  # N-import-or-def\n"
        "    s = Sub()\n"
        "    return s.base_method()  # R-inherited-through-subscripted-base\n",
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
    tmp = tmp_path_factory.mktemp("py-fields-bases")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg36-py-fields-bases")
    calls = json.loads(next(work.rglob("call_graph_python.json")).read_text())["calls"]

    def find(marker):
        f, line = next((f, i) for f, t in FILES.items() for i, ln in enumerate(t.splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") != "Sub"]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("caller_file") == f and r.get("line") == line])
        return hits[0]
    return find


@pytest.mark.parametrize("marker,symbol", [
    ("R-field-constructed", "app/store.py#Store.save"),
    ("R-subscripted-parent", "app/store.py#Base.base_method"),
    ("R-generic-only-base-unchanged", "app/main.py#Plain.own"),
    ("R-defined-in-both-branches", "app/main.py#cond"),
    ("R-inherited-through-subscripted-base", "app/store.py#Base.base_method"),
])
def test_resolved(at, marker, symbol):
    r = at(marker)
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == symbol, r


@pytest.mark.parametrize("marker", ["N-field-from-a-function", "N-field-two-classes", "N-import-or-def"])
def test_nothing_is_claimed_without_one_answer(at, marker):
    assert at(marker)["status"] != "RESOLVED_INTERNAL", at(marker)
