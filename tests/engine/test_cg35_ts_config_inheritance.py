# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, audit gap G5: path aliases of an extended tsconfig, and jsconfig.json.

    tsconfig.base.json            { "compilerOptions": { "baseUrl": ".", "paths": { "@lib/*": ["packages/a/src/*"] } } }
    packages/b/tsconfig.json      { "extends": "../../tsconfig.base.json" }
    packages/b/src/x.ts           import { fa2 } from "@lib/extra";      // was EXTERNAL

An inherited `baseUrl` is relative to the file that writes it (TypeScript's rule); it was re-based on the
extending file's directory, so the alias was looked up under `packages/b` and the import called external.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "package.json": '{"name": "root", "private": true}\n',
    "tsconfig.base.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["packages/a/src/*"], "@old/*": ["packages/a/old/*"]}}}\n',
    "packages/a/src/extra.ts": "export function fa2() { return 3; }\n",
    "packages/a/old/legacy.ts": "export function legacy() { return 4; }\n",
    "packages/b/tsconfig.json": '{"extends": "../../tsconfig.base.json"}\n',
    "packages/b/src/x.ts":
        'import { fa2 } from "@lib/extra";\n'
        "export function go() {\n"
        "  return fa2();  // R-inherited-base-url\n"
        "}\n",
    # a child that writes its own `paths` replaces the parent's (the old alias is gone), relative to its own file
    "packages/c/tsconfig.json": '{"extends": "../../tsconfig.base.json", "compilerOptions": {"baseUrl": ".", "paths": {"@own/*": ["lib/*"]}}}\n',
    "packages/c/lib/thing.ts": "export function thing() { return 5; }\n",
    "packages/c/src/y.ts":
        'import { thing } from "@own/thing";\n'
        'import { legacy } from "@old/legacy";\n'
        "export function go() {\n"
        "  thing();  // R-own-paths\n"
        "  legacy();  // X-replaced-alias\n"
        "}\n",
    "js/jsconfig.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"~/*": ["src/*"]}}}\n',
    "js/src/helper.js": "export function h() { return 7; }\n",
    "js/src/main.js": 'import { h } from "~/helper";\nexport function main() {\n  return h();  // R-jsconfig\n}\n',
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def analysis(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("ts-config")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg35-ts-config")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    calls = []
    for p in sorted(work.rglob("call_graph_*.json")):
        calls.extend(json.loads(p.read_text()).get("calls") or [])

    def at(marker):
        f, line = next((f, i) for f, t in FILES.items() for i, ln in enumerate(t.splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line]
        assert len(hits) == 1, (marker, hits)
        return hits[0]
    return bundle, at


@pytest.mark.parametrize("marker,symbol", [
    ("R-inherited-base-url", "packages/a/src/extra.ts#fa2"),
    ("R-own-paths", "packages/c/lib/thing.ts#thing"),
    ("R-jsconfig", "js/src/helper.js#h"),
])
def test_the_alias_is_followed(analysis, marker, symbol):
    _bundle, at = analysis
    r = at(marker)
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == symbol, r


def test_a_child_that_writes_paths_replaces_the_parents(analysis):
    _bundle, at = analysis
    assert at("X-replaced-alias")["status"] != "RESOLVED_INTERNAL"


def test_the_file_graph_has_the_import_edges(analysis):
    bundle, _at = analysis
    edges = {(e["src"], e["dst"]) for e in bundle["edges"] if e.get("kind") == "import"}
    assert ("packages/b/src/x.ts", "packages/a/src/extra.ts") in edges
    assert ("packages/c/src/y.ts", "packages/c/lib/thing.ts") in edges
    assert ("js/src/main.js", "js/src/helper.js") in edges
    assert ("packages/c/src/y.ts", "packages/a/old/legacy.ts") not in edges
