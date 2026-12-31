# SPDX-License-Identifier: AGPL-3.0-only
"""An import that a plain module cannot satisfy is not an import of that module.

`backend/services/loader.py` runs `from analyzer import helper` and `from analyzer.config import Cfg`. The name
`analyzer` there is a package another directory puts on `sys.path` at run time; the file next to the importer,
`backend/services/analyzer.py`, is a plain module that binds neither `helper` nor a submodule `config`. The
resolver used to land both imports on that file (the importer's own directory is an import root), which drew an
import edge loader -> analyzer and, with the real edge analyzer -> loader, a dependency cycle that does not exist
(found on this repository itself: services/analyzer_engine.py and services/analyzer.py).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/pviz_engine/saas_analyzer")

TREE = {
    "backend/services/analyzer.py": "from services.loader import load\n\ndef run():\n    return load()\n",
    "backend/services/loader.py": (
        "def load():\n"
        "    from analyzer import helper\n"
        "    from analyzer.config import Cfg\n"
        "    return helper, Cfg\n"),
    "backend/services/user.py": "from analyzer import run\nimport loader\n\ndef go():\n    return run(), loader\n",
    "backend/services/tolerant.py": (
        "try:\n    from analyzer import fast\nexcept ImportError:\n    fast = None\n"),
    "backend/services/wrapped.py": (
        "def f():\n    try:\n        from analyzer import helper\n"
        "    except Exception as e:\n        raise RuntimeError(e)\n"),
    "backend/services/star.py": "from loader import *\n",
    "backend/services/starred.py": "from star import anything\n",
    "tools/stale.py": "from services.loader import gone\n",
    "backend/engine/analyzer/__init__.py": "",
    "backend/engine/analyzer/helper.py": "x = 1\n",
    "backend/engine/analyzer/config.py": "class Cfg:\n    pass\n",
}


def _write(root: Path) -> Path:
    for rel, text in TREE.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


@pytest.fixture(scope="module")
def resolver(tmp_path_factory):
    from analyzer.python_import_roots import PythonImportResolver
    root = _write(tmp_path_factory.mktemp("ir01-resolver"))
    return PythonImportResolver.for_scan_root(TREE.keys(), root)


@pytest.mark.parametrize("consumer,target,expected", [
    # the plain module binds none of the names taken from it: some other `analyzer`
    ("backend/services/loader.py", "analyzer", None),
    ("backend/services/loader.py", "analyzer.helper", None),
    # a plain module has no submodules
    ("backend/services/loader.py", "analyzer.config", None),
    ("backend/services/loader.py", "analyzer.config.Cfg", None),
    # the same module name, taken for a name it does bind
    ("backend/services/user.py", "analyzer", "backend/services/analyzer.py"),
    ("backend/services/user.py", "analyzer.run", "backend/services/analyzer.py"),
    ("backend/services/user.py", "loader", "backend/services/loader.py"),
    # an import that is allowed to fail still imports the module
    ("backend/services/tolerant.py", "analyzer", "backend/services/analyzer.py"),
    ("backend/services/tolerant.py", "analyzer.fast", "backend/services/analyzer.py"),
    # a try that does not catch the import error does not make the import optional
    ("backend/services/wrapped.py", "analyzer", None),
    ("backend/services/wrapped.py", "analyzer.helper", None),
    # bindings that cannot be known (star import) are not judged
    ("backend/services/starred.py", "star", "backend/services/star.py"),
    ("backend/services/starred.py", "star.anything", "backend/services/star.py"),
    # a canonical-root import of a name the module no longer binds is still an import of it
    ("tools/stale.py", "services.loader", "backend/services/loader.py"),
    ("tools/stale.py", "services.loader.gone", "backend/services/loader.py"),
    # the canonical form is untouched
    ("backend/services/analyzer.py", "services.loader.load", "backend/services/loader.py"),
])
def test_what_a_plain_module_can_satisfy(resolver, consumer, target, expected):
    assert resolver.resolve(target, consumer).file_id == expected


def test_a_resolver_without_sources_resolves_by_structure_only():
    from analyzer.python_import_roots import PythonImportResolver
    r = PythonImportResolver(TREE.keys(), ("backend", ""))
    assert r.resolve("analyzer.config.Cfg", "backend/services/loader.py").file_id == "backend/services/analyzer.py"


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = _write(tmp_path_factory.mktemp("repo") / "ir01")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="ir01")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _import_edges(bundle):
    return {(e["src"], e["dst"]) for e in bundle["edges"] if e.get("kind") == "import"}


def test_no_import_edge_to_the_module_that_cannot_satisfy_the_import(bundle):
    edges = _import_edges(bundle)
    assert ("backend/services/analyzer.py", "backend/services/loader.py") in edges
    assert ("backend/services/loader.py", "backend/services/analyzer.py") not in edges
    assert ("backend/services/user.py", "backend/services/analyzer.py") in edges
    assert ("backend/services/tolerant.py", "backend/services/analyzer.py") in edges


def test_no_dependency_cycle_is_reported(bundle):
    text = json.dumps(bundle.get("architecture", {}))
    edges = _import_edges(bundle)
    graph: dict = {}
    for s, d in edges:
        graph.setdefault(s, set()).add(d)

    def reaches(a, b, seen=None):
        seen = seen or set()
        for n in graph.get(a, ()):
            if n == b or (n not in seen and not seen.add(n) and reaches(n, b, seen)):
                return True
        return False

    assert not any(reaches(f, f) for f in graph), text[:400]
