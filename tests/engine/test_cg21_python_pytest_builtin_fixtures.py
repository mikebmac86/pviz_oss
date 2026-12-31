# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M15 (measured by tests/accuracy, pallets/click): engine patch 0140.

    def test_env(monkeypatch, capfd):
        monkeypatch.setattr(os, "name", "nt")
        capfd.readouterr()

`monkeypatch` is a parameter, so the call was AMBIGUOUS `python_receiver_shadowed_by_local_binding`, and the
"declared nowhere in the repository" rule (patch 0106) could not make it EXTERNAL either: one class with
`__getattr__` switches that rule off for the whole repository (click has eight). The receiver's type is known,
though: pytest fills the parameter with one of its own fixtures. 135 call sites in click.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "pkg/__init__.py": "",
    "pkg/proxy.py":
        "class Proxy:\n"
        "    def __init__(self, inner):\n"
        "        self.inner = inner\n"
        "    def __getattr__(self, name):\n"
        "        return getattr(self.inner, name)\n"
        "    def setattr(self, a, b, c):\n"
        "        return a\n",
    "pkg/views.py":
        "def test_connection(request, cache):\n"
        "    cache.clear()  # N-not-a-collected-file\n",
    "tests/conftest.py":
        "import pytest\n"
        "@pytest.fixture\n"
        "def caplog():\n"
        "    return object()\n"
        "@pytest.fixture\n"
        "def patched(monkeypatch):\n"
        "    monkeypatch.setenv('A', '1')  # E-fixture\n"
        "    return 1\n",
    "tests/test_env.py":
        "import os\n"
        "import pytest\n"
        "def test_env(monkeypatch, capfd):\n"
        "    monkeypatch.setattr(os, 'name', 'nt')  # E-declared-name\n"
        "    capfd.readouterr()  # E-undeclared-name\n"
        "def test_repo_fixture(caplog):\n"
        "    caplog.clear()  # N-repository-fixture\n"
        "def test_rebound(capsys):\n"
        "    capsys = make()\n"
        "    capsys.readouterr()  # N-rebound\n"
        "@pytest.mark.parametrize('recwarn', [1, 2])\n"
        "def test_parametrized(recwarn):\n"
        "    recwarn.pop()  # N-parametrized\n"
        "def helper(monkeypatch):\n"
        "    monkeypatch.undo()  # N-plain-helper\n"
        "def test_other(thing):\n"
        "    thing.undo()  # N-not-builtin\n"
        "def make():\n"
        "    return None\n",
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
    tmp = tmp_path_factory.mktemp("py-builtin-fixtures")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg21-py-builtin-fixtures")
    calls = json.loads(next(work.rglob("call_graph_python.json")).read_text())["calls"]

    def find(marker):
        f, line = next((f, i) for f, t in FILES.items() for i, ln in enumerate(t.splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("receiver")]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("caller_file") == f and r.get("line") == line])
        return hits[0]
    return find


@pytest.mark.parametrize("marker", ["E-declared-name", "E-undeclared-name", "E-fixture"])
def test_a_call_on_a_pytest_builtin_fixture_is_external(at, marker):
    r = at(marker)
    assert (r["status"], r["reason"]) == ("EXTERNAL", "python_pytest_builtin_fixture_method_call"), r
    assert not r.get("callee_symbol"), r


@pytest.mark.parametrize("marker", [
    "N-repository-fixture",    # the repository declares a fixture of that name
    "N-rebound",               # the parameter is assigned in the body
    "N-parametrized",          # the value comes from `parametrize`
    "N-plain-helper",          # pytest does not call this function
    "N-not-builtin",
    "N-not-a-collected-file",  # `test_*` function outside a test file (a Django view named test_connection)
])
def test_no_claim_without_pytest_filling_the_parameter_with_its_own_fixture(at, marker):
    r = at(marker)
    assert r["reason"] != "python_pytest_builtin_fixture_method_call", r
