# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M16 (measured by tests/accuracy, colinhacks/zod): engine patch 0142.

    export interface Schema { parse(data: unknown): unknown; check(n: number): this; }
    export const Schema = construct("Schema", init, {
      check(n) { return this.clone(n); },
      parse: function _parse(data) { .. },
    });

No class implements `Schema`: the value the interface describes is the same-named constant, and its methods are the
functions the object literal stores. A call typed with the interface (a declared parameter, a declared return type,
`this` inside those functions) was AMBIGUOUS interface dispatch with no candidate. With ONE function stored under the
member name and no implementing class, that function is the declared target
(`ts_js_interface_companion_member_call`).
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "src/core.ts":
        "export function construct<T>(name: string, init: (inst: any) => void, proto?: object): any { return proto; }\n",
    "src/schemas.ts":
        'import { construct } from "./core.js";\n'
        "export interface Schema {\n"
        "  parse(data: unknown): unknown;\n"
        "  check(n: number): this;\n"
        "  clone(n: number): this;\n"
        "  arrow(n: number): this;\n"
        "  twice(): number;\n"
        "  nowhere(): number;\n"
        "}\n"
        "export const Schema = construct<Schema>('Schema', (inst) => {\n"
        "  const local = { nowhere() { return 0; } };\n"
        "}, {\n"
        "  check(n) { return this.clone(n); }, // T-this\n"
        "  clone(n) { return this; },\n"
        "  parse: function _parse(data) { return data; },\n"
        "  arrow: (n) => n,\n"
        "  twice() { return 1; },\n"
        "  get size() { return 1; },\n"
        "});\n"
        "export const Other = construct('Other', () => {}, { twice() { return 2; }, parse() { return 0; } });\n"
        "export interface Text extends Schema { min(n: number): this; check(n: number): this; }\n"
        "export const Text = construct<Text>('Text', () => {}, {\n"
        "  min(n) { return this.check(n); }, // T-own-wins\n"
        "  check(n) { return this; },\n"
        "});\n"
        "export interface Shape { area(): number; }\n"
        "export class Square implements Shape { area(): number { return 1; } }\n"
        "export const Shape = { area() { return 0; } };\n"
        "export function schema(): Schema { return Schema; }\n"
        "export function text(): Text { return Text; }\n"
        "export function shape(): Shape { return new Square(); }\n",
    "src/use.ts":
        'import { schema, text, shape, Schema, Text } from "./schemas.js";\n'
        "text().min(1).parse(2); // C-inherited\n"
        "text().check(1); // C-own-wins\n"
        "schema().check(1); // A-sub-override\n"
        "schema().clone(1).parse(3); // C-chain\n"
        "schema().arrow(1); // N-arrow-has-no-symbol\n"
        "schema().nowhere(); // N-not-in-the-constant\n"
        "shape().area(); // A-class-implements\n"
        "export function typed(s: Schema, t: Text) {\n"
        "  s.parse(1); // C-declared-parameter\n"
        "  t.min(1); // C-declared-sub\n"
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
    tmp = tmp_path_factory.mktemp("ts-companions")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg23-ts-companions")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]

    def find(marker, callee):
        f, line = next((f, i) for f, t in FILES.items() for i, ln in enumerate(t.splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("caller_file") == f and r.get("line") == line])
        return hits[0]
    return find


S = "src/schemas.ts#"


@pytest.mark.parametrize("marker,callee,target", [
    ("C-inherited", "parse", S + "_parse"),               # declared by Schema, stored by Schema's constant
    ("C-inherited", "min", S + "<object#4>.min"),
    ("C-own-wins", "check", S + "<object#4>.check"),      # Text's own constant overrides Schema's
    ("C-chain", "clone", S + "<object#2>.clone"),
    ("C-chain", "parse", S + "_parse"),
    ("C-declared-parameter", "parse", S + "_parse"),
    ("C-declared-sub", "min", S + "<object#4>.min"),
    ("T-this", "clone", S + "<object#2>.clone"),          # `this` inside a stored function is the interface
    ("T-own-wins", "check", S + "<object#4>.check"),
])
def test_a_member_of_an_interface_resolves_to_the_function_its_companion_constant_stores(at, marker, callee, target):
    r = at(marker, callee)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "ts_js_interface_companion_member_call"), r
    assert r["callee_symbol"] == target and r["confidence"] <= 0.7, r


def test_an_override_in_a_sub_interface_constant_keeps_the_call_ambiguous(at):
    r = at("A-sub-override", "check")
    assert r["status"] == "AMBIGUOUS", r
    assert r["possible_callee_symbols"] == [S + "<object#2>.check", S + "<object#4>.check"], r


def test_an_implementing_class_is_never_overruled_by_a_constant(at):
    r = at("A-class-implements", "area")
    assert r["status"] == "AMBIGUOUS", r
    assert S + "Square.area" in r["possible_callee_symbols"], r


@pytest.mark.parametrize("marker,callee", [
    ("N-arrow-has-no-symbol", "arrow"),
    ("N-not-in-the-constant", "nowhere"),     # stored by an object inside the initializer's callback only
])
def test_no_edge_without_a_stored_function_that_has_an_identity(at, marker, callee):
    r = at(marker, callee)
    assert r["status"] != "RESOLVED_INTERNAL", r
