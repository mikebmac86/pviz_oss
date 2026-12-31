# SPDX-License-Identifier: AGPL-3.0-only
"""A loader function that puts a directory on `sys.path` makes it importable for the file's imports.

`backend/services/loader.py` computes the engine directory at module scope and, inside `load()`, inserts it into
`sys.path` and imports `from analyzer.config import Cfg`. Only a module-scope insert used to count, so the imports
of the engine resolved to nothing and no test of this repository reached its own engine through an import (the
tests import `services.analyzer`, which loads the engine this way; found by the agent trial of 2026-12-04, where
test selection said no test reaches the engine files).
"""
from __future__ import annotations

import ast
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/pviz_engine/saas_analyzer")

LOADER = (
    "import sys\n"
    "from pathlib import Path\n"
    "ROOT = Path(__file__).resolve().parents[1]\n"
    "ENGINE = ROOT / 'engine' / 'core_dir'\n"
    "def load():\n"
    "    if str(ENGINE) not in sys.path:\n"
    "        sys.path.insert(0, str(ENGINE))\n"
    "    from analyzer.config import Cfg\n"
    "    from analyzer import helper\n"
    "    return Cfg, helper\n"
)

TREE = {
    "backend/services/loader.py": LOADER,
    "backend/services/analyzer.py": "from services.loader import load\n\ndef run():\n    return load()\n",
    "backend/engine/core_dir/analyzer/__init__.py": "",
    "backend/engine/core_dir/analyzer/helper.py": "x = 1\n",
    "backend/engine/core_dir/analyzer/config.py": "class Cfg:\n    pass\n",
    "tests/test_run.py": (
        "import sys\nsys.path.insert(0, '/app')\n\n"
        "def test_run():\n    from services.analyzer import run\n    assert run()\n"),
}


def _roots(src: str, fid: str = "backend/services/loader.py"):
    from analyzer.python_import_roots import collect_sys_path_roots
    return collect_sys_path_roots(ast.parse(src), fid)


def test_an_insert_in_a_function_with_a_module_scope_directory_is_a_root():
    assert _roots(LOADER) == ["backend/engine/core_dir"]


@pytest.mark.parametrize("body", [
    # a directory computed inside the function is not evaluated
    "def load():\n    d = str(ROOT / 'engine')\n    sys.path.insert(0, d)\n",
    # a parameter is not a known directory
    "def load(d):\n    sys.path.insert(0, d)\n",
    # behind a condition other than the membership guard
    "def load(flag):\n    if flag:\n        sys.path.insert(0, str(ROOT / 'engine'))\n",
    # inside a loop
    "def load():\n    for _ in range(1):\n        sys.path.insert(0, str(ROOT / 'engine'))\n",
    # a name bound twice in the file is not a constant
    "ROOT = Path('/elsewhere')\ndef load():\n    sys.path.insert(0, str(ROOT / 'engine'))\n",
    # a Path object is ignored by the import system
    "def load():\n    sys.path.insert(0, ROOT / 'engine')\n",
])
def test_what_is_not_evidence(body):
    head = "import sys\nfrom pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\n"
    assert _roots(head + body) == []


def test_a_method_body_counts_and_roots_are_listed_once():
    src = (
        "import sys, os\n"
        "HERE = os.path.dirname(os.path.abspath(__file__))\n"
        "sys.path.insert(0, os.path.join(HERE, 'lib'))\n"
        "class Loader:\n"
        "    def load(self):\n"
        "        sys.path.append(os.path.join(HERE, 'lib'))\n"
        "        sys.path.append(os.path.join(HERE, 'plugins'))\n")
    assert _roots(src, "tools/run.py") == ["tools/lib", "tools/plugins"]


def _write(root: Path) -> Path:
    for rel, text in TREE.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def test_the_resolver_follows_the_loader(tmp_path):
    from analyzer.python_import_roots import PythonImportResolver
    r = PythonImportResolver.for_scan_root(TREE.keys(), _write(tmp_path))
    loader = "backend/services/loader.py"
    assert r.resolve("analyzer.config.Cfg", loader).file_id == "backend/engine/core_dir/analyzer/config.py"
    assert r.resolve("analyzer.helper", loader).file_id == "backend/engine/core_dir/analyzer/helper.py"
    # the plain module beside the loader is still not the package the loader imports
    assert r.resolve("analyzer.config", loader).file_id != "backend/services/analyzer.py"
    # another file gets nothing from the loader's insert
    assert r.resolve("analyzer.config.Cfg", "tests/test_run.py").file_id is None


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = _write(tmp_path_factory.mktemp("repo") / "ir02")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="ir02")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def test_the_bundle_has_the_import_edges_into_the_loaded_directory(bundle):
    edges = {(e["src"], e["dst"]) for e in bundle["edges"] if e.get("kind") == "import"}
    assert ("backend/services/loader.py", "backend/engine/core_dir/analyzer/config.py") in edges
    assert ("backend/services/loader.py", "backend/engine/core_dir/analyzer/helper.py") in edges
    assert ("backend/services/loader.py", "backend/services/analyzer.py") not in edges
    assert ("backend/services/analyzer.py", "backend/services/loader.py") in edges
