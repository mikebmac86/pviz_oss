# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4 (measured by tests/accuracy, click): engine patch 0130.

`python_attribute_call_complex_receiver` was the largest UNRESOLVED Python reason in pallets/click (749 call
sites). Three things changed:

  - `self.field.method()` resolves through the field's DECLARED type: `field: T` in the class body,
    `self.field: T = ..` in a method, or `self.field = param` where `param` is annotated `T`;
  - an annotated receiver whose method a subclass overrides (or whose declaration is a stub) is an edge to the
    declared target, with the overrides listed (owner decision 2026-11-11, as patch 0124);
  - an attribute chain rooted at a name imported from a module outside the repository
    (`pytest.mark.parametrize(..)`, `os.path.join(..)`) is EXTERNAL, not UNRESOLVED.

Each rule is pinned next to the conservative behaviour beside it. The negative cases call names that ARE declared
in the repository, so the older `python_attribute_not_declared_in_repository` rule does not decide them.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "pkg/__init__.py": "",
    "pkg/helpers/__init__.py": "",
    "pkg/helpers/paths.py": "class Joiner:\n    def join(self, *a):\n        return a\n\n\nmark = Joiner()\n",
    "pkg/models.py":
        "class Cache:\n"
        "    def save(self, x):\n        return x\n\n"
        "    def load(self):\n        return 1\n\n\n"
        "class FastCache(Cache):\n"
        "    def load(self):\n        return 2\n\n\n"
        "class Log:\n"
        "    def write(self, s):\n        return s\n",
    "pkg/svc.py":
        "import os\n"
        "import os.path as osp\n"
        "import pytest\n"
        "from dataclasses import dataclass\n"
        "from pkg import helpers\n"
        "from pkg.models import Cache, Log\n"
        "from . import models\n\n\n"
        "@dataclass\n"
        "class Svc:\n"
        "    cache: Cache\n\n"
        "    def __init__(self, log: Log, other, flag):\n"
        "        self.log = log\n"
        "        self.other = other\n"
        "        self.twice: Cache = None\n"
        "        self.twice: Log = None\n"
        "        self.typed: Log = None\n\n"
        "    def go(self):\n"
        "        self.cache.save(1)  # F-body\n"
        "        self.cache.load()  # F-override\n"
        "        self.log.write('a')  # F-param\n"
        "        self.typed.write('b')  # F-self-annotated\n"
        "        self.other.write('c')  # F-untyped\n"
        "        self.twice.write('d')  # F-two-types\n"
        "        self.cache.write('f')  # F-no-method\n\n\n"
        "class Sub(Svc):\n"
        "    def more(self):\n"
        "        return self.log.write('e')  # F-inherited\n\n\n"
        "@pytest.mark.parametrize('a', [1])  # X-decorator\n"
        "def chains(pytest_local, os):\n"
        "    osp.join('a', 'b')  # X-alias\n"
        "    pytest.mark.skipif(True)  # X-chain\n"
        "    os.path.join('a')  # X-shadowed\n"
        "    helpers.paths.mark.join('a')  # X-internal\n"
        "    models.Cache.save.join()  # X-relative\n"
        "    pytest_local.mark.join()  # X-local\n\n\n"
        "def plain():\n"
        "    return os.environ.get('HOME')  # X-environ\n",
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
    tmp = tmp_path_factory.mktemp("py-fields")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg12-python-fields")
    calls = json.loads(next(work.rglob("call_graph_python.json")).read_text())["calls"]
    f = "pkg/svc.py"
    lines = FILES[f].splitlines()

    def find(marker, name):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line
                and r.get("callee_name") == name]
        assert hits, f"no call row {name} at {marker}: {[r for r in calls if r.get('line') == line]}"
        return hits[0]
    return find


@pytest.mark.parametrize("marker,name,target,reason", [
    ("F-body", "save", "models.py#Cache.save", "python_self_field_annotated_receiver_call"),
    ("F-param", "write", "models.py#Log.write", "python_self_field_annotated_receiver_call"),
    ("F-self-annotated", "write", "models.py#Log.write", "python_self_field_annotated_receiver_call"),
    ("F-inherited", "write", "models.py#Log.write", "python_self_field_annotated_receiver_call"),
])
def test_self_field_call_resolves_through_the_declared_field_type(at, marker, name, target, reason):
    r = at(marker, name)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", reason), r
    assert r["callee_symbol"].endswith(target), r


def test_overridden_method_on_a_typed_field_is_an_edge_to_the_declared_target(at):
    r = at("F-override", "load")
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "python_self_field_declared_method_dispatch"), r
    assert r["callee_symbol"].endswith("models.py#Cache.load"), r
    assert [x.rsplit("#", 1)[1] for x in r["possible_callee_symbols"]] == ["FastCache.load"], r
    assert r["confidence"] < 0.75, r


@pytest.mark.parametrize("marker,name", [
    ("F-untyped", "write"),      # assigned from an unannotated parameter
    ("F-two-types", "write"),    # two different annotations: no declared type
    ("F-no-method", "write"),    # the declared type (Cache) has no such method
])
def test_a_field_without_one_declared_type_gets_no_edge(at, marker, name):
    r = at(marker, name)
    assert r["status"] != "RESOLVED_INTERNAL", r
    assert r["status"] != "EXTERNAL", r


@pytest.mark.parametrize("marker,name", [
    ("X-decorator", "parametrize"), ("X-alias", "join"), ("X-chain", "skipif"), ("X-environ", "get"),
])
def test_attribute_chain_rooted_at_an_external_import_is_external(at, marker, name):
    r = at(marker, name)
    assert r["status"] == "EXTERNAL", r


@pytest.mark.parametrize("marker,name", [
    ("X-shadowed", "join"),   # `os` is a parameter here, not the module
    ("X-internal", "join"),   # rooted at a package of this repository
    ("X-relative", "join"),   # relative import
    ("X-local", "join"),      # a plain parameter
])
def test_internal_or_rebound_roots_are_never_called_external(at, marker, name):
    r = at(marker, name)
    assert r["status"] != "EXTERNAL", r
