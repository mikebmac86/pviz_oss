# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M13 (c) (measured by tests/accuracy, colinhacks/zod): engine patch 0136.

    export const _parse = (Err) => (schema, value) => { .. };     // core/parse.ts
    export const parse = core._parse(ZodRealError);                // classic/parse.ts
    z.parse(schema, data);                                         // a caller

`parse` is neither a function declaration nor a class, so `z.parse(..)` was UNRESOLVED
`ts_js_imported_target_not_found` (about 1,100 call sites in zod). The function that runs is a closure `_parse`
creates, and a closure's own calls are attributed to the function that creates it, so the call is an edge to `_parse`
(`ts_js_closure_factory_result_call`, lower confidence); when the factory returns ONE named local function
(`const fn = ..; return fn;`), that function is a declaration of its own and is the target (patch 0137). It needs both facts: the const is bound to a plain call, and
every value the callee returns is a function it creates.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "src/core.ts":
        'export const _parse = (Err: any) => (schema: object, value: unknown) => value;\n'
        'export const _encode = (Err: any) => {\n'
        '  const fn = (schema: object, value: unknown) => value;\n'
        '  return fn;\n'
        '};\n'
        'export function _decode(Err: any) {\n'
        '  function inner(schema: object, value: unknown) { return value; }\n'
        '  return inner;\n'
        '}\n'
        'export function makeConfig(Err: any) { return { run() { return 1; } }; }\n'
        'export function passThrough(fn: any) { return fn; }\n'
        'export function sometimes(flag: boolean) {\n'
        '  if (flag) { return () => 1; }\n'
        '  return null;\n'
        '}\n'
        'export class Factory { static create(): Factory { return new Factory(); } }\n',
    "src/api.ts":
        'import * as core from "./core.js";\n'
        'import { _decode, Factory } from "./core.js";\n'
        'export const parse: (schema: object, value: unknown) => unknown = /* @__PURE__ */ core._parse(Error);\n'
        'export const encode = core._encode(Error) as any;\n'
        'export const decode = _decode(Error);\n'
        'export const config = core.makeConfig(Error);\n'
        'export const same = core.passThrough(Error);\n'
        'export const maybe = core.sometimes(true);\n'
        'export const built = new core.Factory();\n'
        'export let rebindable = core._parse(Error);\n'
        'export const make = Factory.create;\n'
        'export const validate = ((schema: object) => schema) as any;\n',
    "src/index.ts": 'export * from "./api.js";\n',
    "src/use.ts":
        'import * as z from "./index.js";\n'
        'import { parse, make } from "./index.js";\n'
        'z.parse({}, 1); // C-arrow-arrow\n'
        'z.encode({}, 1); // C-local-const\n'
        'z.decode({}, 1); // C-nested-function\n'
        'parse({}, 1); // C-named-import\n'
        'make(); // C-exported-alias\n'
        'z.config(); // C-returns-object\n'
        'z.same(); // C-returns-parameter\n'
        'z.maybe(); // C-returns-null-too\n'
        'z.built(); // C-new\n'
        'z.rebindable({}, 1); // C-let\n'
        'z.validate({}); // C-wrapped-arrow\n',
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
    tmp = tmp_path_factory.mktemp("ts-closure-factories")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg18-ts-closure-factories")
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
    ("C-arrow-arrow", "src/core.ts#_parse"),
    ("C-local-const", "src/core.ts#_encode.fn"),          # patch 0137: the named closure is a declaration
    ("C-nested-function", "src/core.ts#_decode.inner"),
    ("C-named-import", "src/core.ts#_parse"),
])
def test_a_call_of_a_closure_a_factory_made_is_an_edge_to_the_factory(at, marker, target):
    r = at(marker)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "ts_js_closure_factory_result_call"), r
    assert r["callee_symbol"] == target and r["confidence"] < 0.75, r


def test_a_directly_exported_alias_of_a_static_member_resolves(at):
    """`export const make = Factory.create` (patch 0132 covered `export { x as y }` only)."""
    r = at("C-exported-alias")
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "ts_js_static_member_alias_call"), r
    assert r["callee_symbol"] == "src/core.ts#Factory.<static>.create", r


def test_a_function_value_under_a_cast_or_parentheses_is_a_declaration(at):
    """Patch 0137: `export const validate = ((..) => ..) as T`."""
    r = at("C-wrapped-arrow")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == "src/api.ts#validate", r


@pytest.mark.parametrize("marker", [
    "C-returns-object", "C-returns-parameter", "C-returns-null-too", "C-new", "C-let",
])
def test_a_const_whose_value_is_not_provably_such_a_closure_gets_no_edge(at, marker):
    r = at(marker)
    assert r["status"] != "RESOLVED_INTERNAL", r
