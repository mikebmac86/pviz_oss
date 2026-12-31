# SPDX-License-Identifier: AGPL-3.0-only
"""TS `namespace` members are declarations and calls on them resolve (M13 (d): "members of a TS `namespace` (they have
no symbols at all)"); `.mts` / `.cts` files are parsed and resolved like `.ts`.

    namespace util { export function isPlain(x: unknown) { .. } }     util.isPlain(v)
    import { util } from "./util";                                     util.isPlain(v)    // from another file

A namespace body was walked as a block, so its functions were block-local declarations no call outside could
reach. They are now declarations of the namespace path (`util.isPlain`); a call `util.isPlain()` resolves to
it, in the same file or through a named import of the namespace. A local value of the same name shadows it.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
UTIL = "src/util.ts"
MAIN = "src/main.ts"
FILES = {
    "package.json": '{"name": "ns-app", "version": "1.0.0"}\n',
    "tsconfig.json": '{"compilerOptions": {"target": "es2020", "module": "esnext"}}\n',
    UTIL: """\
export namespace util {
  export function isPlain(x: unknown): boolean {
    return typeof x === "object";
  }
  export namespace deep {
    export function clone<T>(x: T): T {
      return x;
    }
  }
}

namespace local {
  export function twice(n: number) {
    return n * 2;
  }
}

export function useLocal() {
  return local.twice(2); // SAME-FILE
}
""",
    MAIN: """\
import { util } from "./util";

export function main(v: unknown) {
  util.isPlain(v); // IMPORTED
  util.deep.clone(v); // NESTED-PATH
}

export function shadowed(util: { isPlain(x: unknown): boolean }) {
  return util.isPlain(1); // SHADOWED
}
""",
    "src/esm.mts": """\
import { helper } from "./common.cjs";

export function run() {
  return helper(); // MTS-CALL
}
""",
    "src/common.cts": """\
export function helper() {
  return 1;
}
""",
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
    tmp = tmp_path_factory.mktemp("cg69")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg69-ts-namespace-members")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]

    def find(f, marker):
        line = next(i for i, ln in enumerate(FILES[f].splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line]
        assert hits, (marker, f)
        return hits[-1]
    return find


@pytest.mark.parametrize("f, marker, target", [
    (UTIL, "SAME-FILE", UTIL + "#local.twice"),
    (MAIN, "IMPORTED", UTIL + "#util.isPlain"),
])
def test_a_namespace_member_call_resolves(at, f, marker, target):
    r = at(f, marker)
    assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", target), r


def test_a_parameter_of_the_same_name_shadows_the_namespace(at):
    r = at(MAIN, "SHADOWED")
    assert r["status"] != "RESOLVED_INTERNAL", r


def test_mts_and_cts_files_are_parsed_and_resolved(at):
    r = at("src/esm.mts", "MTS-CALL")
    assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", "src/common.cts#helper"), r
