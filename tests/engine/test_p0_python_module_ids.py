# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 0 (silent loss, wrong edges): engine patch 0118.

Two Python files under different canonical import roots normalize to one module id (backend/utils.py and
services/utils.py -> "utils"). The second file was dropped from the folder index: no node, none of its imports,
in a run reported complete; and every `import utils` in the repository resolved to the first file, also from
services/. The file is kept under its repository-root module id, the collision is a `python_module_ids`
degradation, and an import of the shared name resolves to the file under the importer's own import root.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

COLLIDING = {
    "backend/utils.py": "def b():\n    return 1\n",
    "backend/main.py": "import utils\n\ndef run():\n    return utils.b()\n",
    "services/utils.py": "import helper\n\ndef s():\n    return helper.h()\n",
    "services/helper.py": "def h():\n    return 2\n",
    "services/worker.py": "import utils\n\ndef work():\n    return utils.s()\n",
    "tool.py": "import utils\n\ndef go():\n    return utils\n",       # outside both roots
}
DISTINCT = {
    "backend/utils.py": "def b():\n    return 1\n",
    "backend/main.py": "import utils\n\ndef run():\n    return utils.b()\n",
    "services/helper.py": "def h():\n    return 2\n",
    "services/worker.py": "import helper\n\ndef work():\n    return helper.h()\n",
}


def _analyze(tmp_path_factory, name, tree):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / name
    for rel, text in tree.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id=f"p0-{name}")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def colliding(tmp_path_factory):
    return _analyze(tmp_path_factory, "py-collide", COLLIDING)


@pytest.fixture(scope="module")
def distinct(tmp_path_factory):
    return _analyze(tmp_path_factory, "py-distinct", DISTINCT)


def _files(bundle):
    nodes = bundle["nodes"]
    rows = nodes.values() if isinstance(nodes, dict) else nodes
    return sorted(n["file"] for n in rows if isinstance(n, dict) and n.get("file"))


def _imports(bundle):
    return sorted((e["src"], e["dst"]) for e in bundle["edges"] if e.get("kind") == "import")


def test_both_files_of_a_shared_module_name_are_nodes(colliding):
    assert _files(colliding) == sorted(COLLIDING)       # services/utils.py used to be missing


def test_the_kept_file_has_its_own_imports(colliding):
    assert ("services/utils.py", "services/helper.py") in _imports(colliding)


def test_a_shared_name_resolves_under_the_importers_own_root(colliding):
    imports = _imports(colliding)
    assert ("backend/main.py", "backend/utils.py") in imports
    assert ("services/worker.py", "services/utils.py") in imports
    assert ("services/worker.py", "backend/utils.py") not in imports     # the former wrong edge


def test_an_importer_outside_those_roots_stays_unresolved(colliding):
    assert not [e for e in _imports(colliding) if e[0] == "tool.py"]


def test_the_collision_is_disclosed(colliding):
    meta = colliding["meta"]
    recs = [r for r in meta["pipeline_degradations"] if r.get("component") == "python_module_ids"]
    assert len(recs) == 1 and recs[0]["severity"] == "low"
    assert "1 python file(s) share their import name" in recs[0]["reason"]
    assert "services/utils.py" in recs[0]["reason"]
    assert meta["analysis_health"] == "degraded"
    from services.validation import assess_completeness
    from types import SimpleNamespace
    verdict = assess_completeness(meta, SimpleNamespace(sloc_by_language={"python": 50_000}), language_min_sloc=1_000)
    assert verdict["verdict"] == "partial"               # disclosed, never a failed job


def test_a_repository_without_a_collision_is_reported_as_before(distinct):
    meta = distinct["meta"]
    assert meta["analysis_health"] == "complete" and not meta.get("pipeline_degradations")
    assert _files(distinct) == sorted(DISTINCT)
    assert _imports(distinct) == [("backend/main.py", "backend/utils.py"), ("services/worker.py", "services/helper.py")]
