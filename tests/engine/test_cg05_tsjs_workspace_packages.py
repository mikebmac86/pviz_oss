# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M8 (measured by tests/accuracy): engine patch 0123.

In a monorepo one package imports another by its package name. The TS/JS import resolver knew relative
specifiers and tsconfig aliases only, so `import { make } from "@acme/core"` inside the same repository was an
external dependency: no import edge, and every call through it EXTERNAL. In the accuracy sample of colinhacks/zod
8 of 23 EXTERNAL answers were calls into the repository's own `zod` package.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

TREE = {
    "package.json": json.dumps({"name": "acme-monorepo", "private": True, "workspaces": ["packages/*"]}),
    # exports point at build output that is not in the repository: resolved to the source it is built from
    "packages/core/package.json": json.dumps({
        "name": "@acme/core",
        "exports": {".": {"types": "./dist/index.d.ts", "import": "./dist/index.js"},
                    "./util": "./dist/util.js",
                    "./deep/*": "./dist/deep/*.js"}}),
    "packages/core/src/index.ts": "export function make(n: number): number { return n; }\n",
    "packages/core/src/util.ts": "export function helper(): number { return 1; }\n",
    "packages/core/src/deep/thing.ts": "export function thing(): number { return 2; }\n",
    # `main` names a file that exists
    "packages/plain/package.json": json.dumps({"name": "plain", "main": "./lib/entry.js"}),
    "packages/plain/lib/entry.js": "function entry() { return 3; }\nmodule.exports = { entry: entry };\n",
    # a name that merely starts with another package's name
    "packages/core-extra/package.json": json.dumps({"name": "@acme/core-extra"}),
    "packages/core-extra/src/index.ts": "export function extra(): number { return 4; }\n",
    "packages/app/package.json": json.dumps({"name": "@acme/app", "dependencies": {"left-pad": "^1.0.0"}}),
    "packages/app/src/main.ts":
        'import { make } from "@acme/core";\n'
        'import { helper } from "@acme/core/util";\n'
        'import { thing } from "@acme/core/deep/thing";\n'
        'import { extra } from "@acme/core-extra";\n'
        'import leftPad from "left-pad";\n'
        'import { missing } from "@acme/core/not-there";\n'
        "export function run(): number {\n"
        "  leftPad('a', 2);\n"
        "  missing();\n"
        "  return make(1) + helper() + thing() + extra();\n"
        "}\n",
    "packages/app/src/cjs.js": "const { entry } = require('plain');\nfunction go() { return entry(); }\nmodule.exports = { go: go };\n",
}


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "tsjs-workspace"
    for rel, text in TREE.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg05-tsjs-workspace")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _file_edges(b, src):
    return sorted(e["dst"] for e in b["edges"] if e["src"] == src)


def _calls(b, caller):
    return sorted(e["callee_symbol"] for e in b["call_graph"]["edges"] if e["caller_symbol"] == caller)


def test_imports_of_workspace_packages_are_file_edges(bundle):
    assert _file_edges(bundle, "packages/app/src/main.ts") == [
        "packages/core-extra/src/index.ts",     # conventional src/index, no exports / main
        "packages/core/src/deep/thing.ts",      # "./deep/*" pattern, dist -> src
        "packages/core/src/index.ts",           # "." conditions, dist -> src
        "packages/core/src/util.ts",            # "./util", dist -> src
    ]


def test_calls_through_workspace_imports_are_resolved(bundle):
    assert _calls(bundle, "packages/app/src/main.ts#run") == [
        "packages/core-extra/src/index.ts#extra",
        "packages/core/src/deep/thing.ts#thing",
        "packages/core/src/index.ts#make",
        "packages/core/src/util.ts#helper",
    ]


def test_commonjs_require_of_a_workspace_package(bundle):
    assert _file_edges(bundle, "packages/app/src/cjs.js") == ["packages/plain/lib/entry.js"]
    assert _calls(bundle, "packages/app/src/cjs.js#go") == ["packages/plain/lib/entry.js#entry"]


def test_a_real_dependency_and_a_missing_subpath_stay_unresolved(bundle):
    """left-pad is not a package of the repository; "@acme/core/not-there" names no file: neither is guessed."""
    dsts = _file_edges(bundle, "packages/app/src/main.ts")
    assert not [d for d in dsts if "left-pad" in d or "not-there" in d]
    assert not [c for c in _calls(bundle, "packages/app/src/main.ts#run") if c.endswith("#missing") or "leftPad" in c]


def test_the_run_stays_complete(bundle):
    assert bundle["meta"]["analysis_health"] == "complete"
