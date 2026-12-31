# SPDX-License-Identifier: AGPL-3.0-only
"""TS `namespace` members are bound in the namespace body, not at module scope (review of 2026-12-03).

After the namespace change of 2026-12-02 a member was registered as a module-scope function under its bare name:

    import { validate } from "./validate";
    export namespace Schema { export function validate(x: unknown) { return true; } }
    export function run(x: unknown) { return validate(x); }        // bound to Schema.validate, not the import

and `X.f()` on an imported function `X` bound to a function nested inside `X`, whose path has the same shape.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

FILES = {
    "package.json": '{"name": "ns-scope", "version": "1.0.0"}\n',
    "tsconfig.json": '{"compilerOptions": {"target": "es2020", "module": "esnext"}}\n',
    "src/validate.ts": "export function validate(x: unknown): boolean {\n  return x !== null;\n}\n",
    "src/schema.ts": """\
import { validate } from "./validate";

export namespace Schema {
  export function validate(x: unknown): boolean {
    return true;
  }
  export function check(x: unknown): boolean {
    return validate(x); // INSIDE-NAMESPACE
  }
  export namespace deep {
    export function clone<T>(x: T): T {
      return x;
    }
  }
}

export function run(x: unknown): boolean {
  return validate(x); // BARE-OUTSIDE
}

export function viaNamespace(x: unknown): boolean {
  Schema.deep.clone(x); // NESTED-PATH
  return Schema.validate(x); // QUALIFIED
}
""",
    "src/store.js": """\
export function createStore() {
  function dispatch() {
    return 1;
  }
  return dispatch;
}
""",
    "src/main.js": """\
import { createStore } from "./store";

export function main() {
  return createStore.dispatch(); // NESTED-FUNCTION-NOT-A-MEMBER
}
""",
}


@pytest.fixture(scope="module")
def at(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("cg72")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg72-ts-namespace-scope")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]

    def find(f, marker):
        line = next(i for i, ln in enumerate(FILES[f].splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line]
        assert hits, (marker, f)
        return hits[-1]
    return find


def test_a_bare_call_outside_the_namespace_is_the_import(at):
    r = at("src/schema.ts", "BARE-OUTSIDE")
    assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", "src/validate.ts#validate"), r


def test_a_bare_call_inside_the_namespace_is_the_member(at):
    r = at("src/schema.ts", "INSIDE-NAMESPACE")
    assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", "src/schema.ts#Schema.validate"), r


def test_a_qualified_call_is_the_member(at):
    r = at("src/schema.ts", "QUALIFIED")
    assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", "src/schema.ts#Schema.validate"), r


def test_a_nested_namespace_path_is_not_bound_to_another_function(at):
    r = at("src/schema.ts", "NESTED-PATH")
    assert r["status"] != "RESOLVED_INTERNAL" or r["callee_symbol"] == "src/schema.ts#Schema.deep.clone", r


def test_a_function_nested_in_a_function_is_not_its_member(at):
    r = at("src/main.js", "NESTED-FUNCTION-NOT-A-MEMBER")
    assert r["status"] != "RESOLVED_INTERNAL", r
