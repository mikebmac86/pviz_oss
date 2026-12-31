# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk: two files reading one environment variable share a setting, they do not depend on each other
(REMEDIATION_PLAN Phase 7, decision 2).

The old rule made a `crosstalk` edge of the module graph from every Python reader of a variable to every
TypeScript reader of it. The edge counted as a dependency: here it would close a cycle between the API and the
web client (the client really calls the API's module through a generated import), and it made a hub of whatever
module reads the most settings. On Supermemory 251 of 873 module dependencies were such edges.

The link is now a row of `shared_configuration`, for readers of any language pair, and nothing else.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

FILES = {
    "api/settings.py": """\
import os

DATABASE_URL = os.environ["DATABASE_URL"]
API_BASE_URL = os.getenv("API_BASE_URL")
SECRET = os.environ.get("SESSION_SECRET")
""",
    "api/worker.py": """\
import os

from api import settings

QUEUE = os.environ.get("DATABASE_URL")


def run():
    return settings.SECRET
""",
    "web/package.json": '{"name": "web", "version": "1.0.0"}\n',
    "web/src/config.ts": """\
export const apiBase = process.env.API_BASE_URL;
export const analytics = process.env.ANALYTICS_KEY;
""",
    "web/src/client.ts": """\
import { apiBase } from "./config";

export const fallback = process.env.API_BASE_URL ?? apiBase;
""",
}


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr07")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr07-shared-configuration")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _variables(bundle):
    return {v["name"]: v for v in bundle["shared_configuration"]["variables"]}


def test_a_variable_read_by_two_files_is_one_row_with_its_readers(bundle):
    v = _variables(bundle)["API_BASE_URL"]
    assert [(r["file"], r["language"], r["lines"]) for r in v["readers"]] == [
        ("api/settings.py", "python", [4]),
        ("web/src/client.ts", "typescript_javascript", [3]),
        ("web/src/config.ts", "typescript_javascript", [1]),
    ]
    assert v["files"] == 3 and v["languages"] == ["python", "typescript_javascript"]


def test_readers_of_the_same_language_are_a_row_too(bundle):
    """The old rule joined a Python reader to a TypeScript reader only."""
    v = _variables(bundle)["DATABASE_URL"]
    assert [r["file"] for r in v["readers"]] == ["api/settings.py", "api/worker.py"] and v["languages"] == ["python"]


def test_a_variable_with_one_reader_is_counted_and_not_listed(bundle):
    assert set(_variables(bundle)) == {"API_BASE_URL", "DATABASE_URL"}
    assert bundle["shared_configuration"]["summary"] == {
        "variables_read": 4, "shared_variables": 2, "cross_language_variables": 1,
        "languages_with_readers": ["csharp", "go", "java", "kotlin", "php", "python", "ruby", "rust",
                                   "typescript_javascript"]}


def test_a_shared_variable_is_not_an_edge_of_the_module_graph(bundle):
    edges = {(e["src"], e["dst"]) for e in bundle["edges"]}
    assert not [e for e in bundle["edges"] if e.get("kind") == "crosstalk"]
    # the dependencies the source states are all there is
    assert edges == {("api/worker.py", "api/settings.py"), ("web/src/client.ts", "web/src/config.ts")}


def test_the_section_is_named_in_the_guide(bundle):
    assert "shared_configuration" in json.dumps(bundle["guide"])
