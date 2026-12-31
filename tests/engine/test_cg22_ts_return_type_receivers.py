# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M13 "return-type chains" (measured by tests/accuracy, colinhacks/zod): engine patch 0141.

    export function makeQuery(): Query { .. }
    makeQuery().where("a").run();            // a call on a call result
    const q = makeQuery(); q.run();          // a constant bound to a call result

The receiver of `.run()` is neither a name with a declared type nor `this`, so the call was UNRESOLVED
(`ts_js_complex_receiver_expression` / `ts_js_unknown_receiver_or_local_variable`). The called function DECLARES what
it returns; the receiver is typed by that annotation (and by the annotation of every method in the chain, `this`
included) and dispatched exactly like a parameter declared with the type.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "src/query.ts":
        "export class Query {\n"
        "  where(cond: string): this { return this; }\n"
        "  limit(n: number): Query { return this; }\n"
        "  compile(): Plan { return new Plan(); }\n"
        "  untyped(x: any) { return x; }\n"
        "  run(): number { return 1; }\n"
        "}\n"
        "export class Plan {\n"
        "  execute(): number { return 2; }\n"
        "}\n"
        "export class Base { go(): number { return 1; } }\n"
        "export class Derived extends Base { go(): number { return 2; } }\n"
        "export interface Shape { area(): number; scaled(k: number): this; }\n"
        "export class Square implements Shape {\n"
        "  area(): number { return 1; }\n"
        "  scaled(k: number): this { return this; }\n"
        "}\n",
    "src/factory.ts":
        'import { Query, Base, Shape, Square } from "./query.js";\n'
        'import * as q from "./query.js";\n'
        "export function makeQuery(): Query { return new Query(); }\n"
        "export const arrowQuery = (): q.Query => new Query();\n"
        "export function makeBase(): Base { return new Base(); }\n"
        "export function makeShape(): Shape { return new Square(); }\n"
        "export function inferred(x: any) { return x; }\n"
        "export function maybe(): Query | undefined { return undefined; }\n"
        "export function generic<T>(x: T): T { return x; }\n"
        "export async function later(): Promise<Query> { return new Query(); }\n"
        "export class Repo {\n"
        "  static open(): Repo { return new Repo(); }\n"
        "  query(): Query { return new Query(); }\n"
        "}\n",
    "src/use.ts":
        'import { makeQuery, arrowQuery, makeBase, makeShape, inferred, maybe, generic, later, Repo } from "./factory.js";\n'
        'import * as f from "./factory.js";\n'
        "const moduleQuery = makeQuery().where('m');\n"
        "let rebindable = makeQuery();\n"
        "let stable = makeQuery();\n"
        "var legacy = makeQuery().limit(3);\n"
        "let counter = makeQuery();\n"
        "let pair = makeQuery();\n"
        "makeQuery().run(); // R-direct\n"
        "f.makeQuery().run(); // R-namespace-root\n"
        "arrowQuery().run(); // R-arrow\n"
        "makeQuery().where('a').limit(1).run(); // R-chain\n"
        "makeQuery().compile().execute(); // R-other-class\n"
        "Repo.open().query().run(); // R-static-root\n"
        "moduleQuery.run(); // R-module-const\n"
        "makeBase().go(); // A-subclass-override\n"
        "makeShape().scaled(2).area(); // A-interface\n"
        "inferred().run(); // N-no-annotation\n"
        "maybe().run(); // N-union\n"
        "generic(1).run(); // N-type-parameter\n"
        "makeQuery().untyped().run(); // N-step-without-annotation\n"
        "makeQuery().missing(); // N-no-such-member\n"
        "rebindable.run(); // N-let\n"
        "rebindable = makeQuery();\n"
        "stable.run(); // R-let-never-written\n"
        "legacy.run(); // R-var-never-written\n"
        "counter.run(); // N-updated\n"
        "counter++;\n"
        "pair.run(); // N-destructured-write\n"
        "[pair] = [makeQuery()];\n"
        "export async function work(param: unknown) {\n"
        "  const local = makeQuery().limit(2);\n"
        "  local.run(); // R-local-const\n"
        "  (await later()).run(); // N-await\n"
        "  if (param) {\n"
        "    const local = param as any;\n"
        "    local.run(); // N-shadowed\n"
        "  }\n"
        "  [1].forEach(function () {\n"
        "    var inner = makeQuery();\n"
        "    inner.run(); // R-var-in-callback\n"
        "    var shared = makeQuery();\n"
        "    shared.run(); // N-var-written-in-other-scope\n"
        "  });\n"
        "  var shared;\n"
        "  shared = param;\n"
        "  [1].forEach((moduleQuery) => {\n"
        "    moduleQuery.run(); // N-parameter-shadows-module-const\n"
        "  });\n"
        "}\n",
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
    tmp = tmp_path_factory.mktemp("ts-return-types")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg22-ts-return-types")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]
    lines = FILES["src/use.ts"].splitlines()

    def find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == "src/use.ts" and r.get("line") == line
                and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("line") == line])
        return hits[0]
    return find


@pytest.mark.parametrize("marker,callee,target", [
    ("R-direct", "run", "src/query.ts#Query.run"),
    ("R-namespace-root", "run", "src/query.ts#Query.run"),
    ("R-arrow", "run", "src/query.ts#Query.run"),
    ("R-chain", "run", "src/query.ts#Query.run"),
    ("R-chain", "limit", "src/query.ts#Query.limit"),       # every link of the chain is itself such a call
    ("R-chain", "where", "src/query.ts#Query.where"),
    ("R-other-class", "execute", "src/query.ts#Plan.execute"),
    ("R-static-root", "run", "src/query.ts#Query.run"),
    ("R-static-root", "query", "src/factory.ts#Repo.query"),
    ("R-module-const", "run", "src/query.ts#Query.run"),
    ("R-local-const", "run", "src/query.ts#Query.run"),
    ("R-let-never-written", "run", "src/query.ts#Query.run"),     # patch 0145
    ("R-var-never-written", "run", "src/query.ts#Query.run"),
    ("R-var-in-callback", "run", "src/query.ts#Query.run"),
])
def test_a_call_on_a_declared_return_type_is_an_edge_to_the_declared_target(at, marker, callee, target):
    r = at(marker, callee)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "ts_js_return_type_receiver_call"), r
    assert r["callee_symbol"] == target and r["confidence"] <= 0.7, r


def test_a_subclass_override_keeps_the_call_ambiguous_with_both_as_possibles(at):
    r = at("A-subclass-override", "go")
    assert (r["status"], r["reason"]) == ("AMBIGUOUS", "ts_js_return_type_receiver_dispatch"), r
    assert r["possible_callee_symbols"] == ["src/query.ts#Base.go", "src/query.ts#Derived.go"], r


def test_an_interface_return_type_is_interface_dispatch_and_this_keeps_the_type(at):
    for callee in ("scaled", "area"):
        r = at("A-interface", callee)
        assert (r["status"], r["reason"]) == ("AMBIGUOUS", "ts_js_return_type_interface_dispatch"), r
        assert r["possible_callee_symbols"] == [f"src/query.ts#Square.{callee}"], r


@pytest.mark.parametrize("marker,callee", [
    ("N-no-annotation", "run"),             # no annotation and nothing the body proves (patch 0143 reads
                                            # `return new C()` / `return this` bodies)
    ("N-union", "run"),
    ("N-type-parameter", "run"),
    ("N-step-without-annotation", "run"),
    ("N-no-such-member", "missing"),
    ("N-let", "run"),                       # a `let` the file writes again (patch 0145: the others count)
    ("N-updated", "run"),
    ("N-destructured-write", "run"),
    ("N-var-written-in-other-scope", "run"),
    ("N-await", "run"),                     # Promise<Query> is not Query
    ("N-shadowed", "run"),
    ("N-parameter-shadows-module-const", "run"),
])
def test_no_claim_without_a_declared_internal_type_for_every_link(at, marker, callee):
    r = at(marker, callee)
    assert r["status"] != "RESOLVED_INTERNAL" and "return_type" not in r["reason"], r
