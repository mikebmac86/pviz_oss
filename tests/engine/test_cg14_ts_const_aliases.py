# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4 (measured by tests/accuracy, colinhacks/zod): engine patch 0132.

zod v3 exports its factories as aliases of static members:

    const stringType = ZodString.create;
    export { stringType as string };

Export lookup stopped at `stringType` (it is neither a function declaration nor a class), so every `z.string()`
was UNRESOLVED `ts_js_imported_target_not_found` (about 1,350 call sites). A module-scope `const x = y` or
`const x = Owner.member` is now followed to the function, or to the static member of the class, it names.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "src/types.ts":
        'import { Imported } from "./other.js";\n'
        'export class ZodString {\n'
        '  static create = (params?: object): ZodString => new ZodString();\n'
        '}\n'
        'export class ZodNumber {\n'
        '  static create(params?: object): ZodNumber { return new ZodNumber(); }\n'
        '  make() { return 1; }\n'
        '}\n'
        'export function plain() { return 1; }\n'
        'const table = { create() { return 1; } };\n'
        'const stringType = ZodString.create;\n'
        'const numberType = ZodNumber.create;\n'
        'const importedType = Imported.build;\n'
        'const plainAlias = plain;\n'
        'const twice = plainAlias;\n'
        'const instanceMember = ZodNumber.make;\n'
        'const objectMember = table.create;\n'
        'let rebindable = ZodString.create;\n'
        'const called = ZodString.create();\n'
        'export {\n'
        '  stringType as string, numberType as number, importedType as imported, twice as plain2,\n'
        '  instanceMember as inst, objectMember as obj, rebindable as rebound, called as result,\n'
        '};\n',
    "src/other.ts":
        'export class Imported {\n  static build() { return new Imported(); }\n}\n',
    "src/index.ts": 'export * from "./types.js";\n',
    "src/use.ts":
        'import * as z from "./index.js";\n'
        'import { string, plain2 } from "./index.js";\n'
        'z.string(); // A-arrow-field\n'
        'z.number(); // A-static-method\n'
        'z.imported(); // A-imported-class\n'
        'z.plain2(); // A-identifier-chain\n'
        'string(); // A-named-import\n'
        'plain2(); // A-named-identifier\n'
        'z.inst(); // A-instance-member\n'
        'z.obj(); // A-object-member\n'
        'z.rebound(); // A-let\n'
        'z.result(); // A-call-result\n',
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
    tmp = tmp_path_factory.mktemp("ts-const-aliases")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg14-ts-const-aliases")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]
    f = "src/use.ts"
    lines = FILES[f].splitlines()

    def find(marker):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line]
        assert len(hits) == 1, (marker, hits)
        return hits[0]
    return find


@pytest.mark.parametrize("marker,target", [
    ("A-arrow-field", "src/types.ts#ZodString.<static>.create"),
    ("A-static-method", "src/types.ts#ZodNumber.<static>.create"),
    ("A-imported-class", "src/other.ts#Imported.<static>.build"),
    ("A-named-import", "src/types.ts#ZodString.<static>.create"),
])
def test_an_exported_alias_of_a_static_member_resolves_to_the_member(at, marker, target):
    r = at(marker)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "ts_js_static_member_alias_call"), r
    assert r["callee_symbol"] == target, r


@pytest.mark.parametrize("marker", ["A-identifier-chain", "A-named-identifier"])
def test_an_exported_alias_of_a_function_resolves_to_the_function(at, marker):
    r = at(marker)
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == "src/types.ts#plain", r


@pytest.mark.parametrize("marker", ["A-instance-member", "A-object-member", "A-let", "A-call-result"])
def test_anything_but_a_const_alias_of_a_function_or_static_member_gets_no_edge(at, marker):
    """An instance method taken off the class, a property of an object, a `let` binding and a call result
    are not a second name for a static member."""
    r = at(marker)
    assert r["status"] != "RESOLVED_INTERNAL", r
