# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4 (measured by tests/accuracy, colinhacks/zod): engine patch 0131.

zod's own tests and benchmarks reach the library as a namespace: `import * as z from "zod/v4"`,
`import { z } from "zod/v4"`, `import z from "zod"`, and call `z.string()`, `z.core.util.isPlainObject()`,
`z.coerce.string()`. Two gaps kept those calls UNRESOLVED:

  - a default or named import whose target is a namespace (`export { z }` of `import * as z`) was looked up in
    the namespace's own file only; its `export * from` barrels were not followed
    (`ts_js_imported_target_not_found`);
  - a receiver written as a dotted path (`z.core.util`) was a `ts_js_complex_receiver_expression` whatever the
    path named.

The path is followed through namespace imports and namespace re-exports only; anything else on it keeps the old
answer.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

LIB = "packages/lib/src/"
FILES = {
    "package.json": '{"name": "root", "private": true, "workspaces": ["packages/*"]}\n',
    "packages/lib/package.json": '{"name": "lib", "exports": {".": {"import": "./src/index.ts"}}}\n',
    LIB + "index.ts":
        'import * as z from "./external.js";\nexport * from "./external.js";\nexport { z, z as default };\n',
    LIB + "external.ts":
        'export * as core from "./core/index.js";\n'
        'export * from "./schemas.js";\n'
        'export * as coerce from "./coerce.js";\n'
        'export { helper } from "./core/index.js";\n'
        'export const table = { run() { return 1; } };\n',
    LIB + "schemas.ts":
        'export function string(params?: string) { return params; }\n'
        'export function object(shape: object) { return shape; }\n',
    LIB + "coerce.ts": 'export function string(params?: string) { return params; }\n',
    LIB + "core/index.ts":
        'export * as util from "./util.js";\nexport * from "./api.js";\nimport * as ext from "left-pad";\nexport { ext };\n',
    LIB + "core/util.ts": 'export function isPlainObject(a: unknown) { return !!a; }\n',
    LIB + "core/api.ts":
        'export function helper() { return 1; }\nexport function run() { return 2; }\n',
    "packages/app/package.json": '{"name": "app", "dependencies": {"lib": "workspace:*"}}\n',
    "packages/app/main.ts":
        'import * as z from "lib";\n'
        'import zd from "lib";\n'
        'import { z as zn } from "lib";\n'
        'import * as pad from "left-pad";\n'
        'zd.string(); // P-default\n'
        'zn.object({}); // P-named\n'
        'z.core.util.isPlainObject(1); // P-path-3\n'
        'z.coerce.string(); // P-path-2\n'
        'zn.core.helper(); // P-path-named-root\n'
        'z.core.ext.pad(); // P-path-external\n'
        'pad.sub.go(); // P-external-root\n'
        'z.table.run(); // P-not-a-namespace\n'
        'z.core.missing.run(); // P-missing-segment\n'
        'function shadow(z: any) {\n'
        '  z.core.run(); // P-shadowed\n'
        '}\n',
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
    tmp = tmp_path_factory.mktemp("ts-namespace-paths")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg13-ts-namespace-paths")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]
    f = "packages/app/main.ts"
    lines = FILES[f].splitlines()

    def find(marker):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line]
        assert len(hits) == 1, (marker, hits)
        return hits[0]
    return find


@pytest.mark.parametrize("marker,target", [
    ("P-default", LIB + "schemas.ts#string"),
    ("P-named", LIB + "schemas.ts#object"),
])
def test_default_or_named_import_of_a_namespace_follows_its_barrels(at, marker, target):
    r = at(marker)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "ts_js_reexported_function_call"), r
    assert r["callee_symbol"] == target, r


@pytest.mark.parametrize("marker,target,receiver", [
    ("P-path-3", LIB + "core/util.ts#isPlainObject", "z.core.util"),
    ("P-path-2", LIB + "coerce.ts#string", "z.coerce"),
    ("P-path-named-root", LIB + "core/api.ts#helper", "zn.core"),
])
def test_a_namespace_path_receiver_resolves_to_the_member(at, marker, target, receiver):
    r = at(marker)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "ts_js_namespace_path_call"), r
    assert r["callee_symbol"] == target and r["receiver"] == receiver, r


@pytest.mark.parametrize("marker", ["P-path-external", "P-external-root"])
def test_a_path_that_leaves_the_repository_is_external(at, marker):
    r = at(marker)
    assert r["status"] == "EXTERNAL", r


@pytest.mark.parametrize("marker", ["P-not-a-namespace", "P-missing-segment", "P-shadowed"])
def test_a_path_through_anything_but_a_namespace_gets_no_edge(at, marker):
    """`table` is an object, `missing` is exported by nothing, and the parameter `z` shadows the import."""
    r = at(marker)
    assert r["status"] != "RESOLVED_INTERNAL", r
