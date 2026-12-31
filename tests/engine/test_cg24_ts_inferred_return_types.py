# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M16 (measured by tests/accuracy, colinhacks/zod): engine patch 0143.

Patch 0141 types a call-result receiver by the return annotation of the called function. Three common shapes carry
the type somewhere else:

    export function literal(v: string): Lit;  export function literal(v: number): Lit;
    export function literal(v: any) { .. }                       // the overload signatures agree
    email() { return this._addCheck({..}); }                     // returns `this` / `this.m(..)`
    _addCheck(c) { return new Str({..}); }                       // every return constructs one class

and a chain may start at a namespace path: `z.coerce.text().parse(..)`.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "src/types.ts":
        "export class Base {\n"
        "  parse(data: unknown): unknown { return data; }\n"
        "  self() { return this; }\n"
        "}\n"
        "export class Str extends Base {\n"
        "  _addCheck(c: object) { return new Str(); }\n"
        "  email() { return this._addCheck({}); }\n"
        "  both(flag: boolean) { if (flag) { return this; } return this.self(); }\n"
        "  mixed(flag: boolean) { if (flag) { return this; } return this.other(); }\n"
        "  other() { return new Lit(); }\n"
        "  sometimes(flag: boolean) { if (flag) { return this; } return; }\n"
        "  viaCallback() { [1].forEach(function () { return 1; }); return this; }\n"
        "  min(n: number): Str;\n"
        "  min(n: string): Str;\n"
        "  min(n: any) { return this; }\n"
        "  static create(): Str { return new Str(); }\n"
        "}\n"
        "export class Lit extends Base { only(): number { return 1; } }\n",
    "src/coerce.ts":
        'import { Str } from "./types.js";\n'
        "export function text(): Str { return new Str(); }\n",
    "src/api.ts":
        'import { Str, Lit } from "./types.js";\n'
        'export * as coerce from "./coerce.js";\n'
        "export function literal(v: string): Lit;\n"
        "export function literal(v: number): Lit;\n"
        "export function literal(v: any) { return new Lit(); }\n"
        "export function split(v: string): Lit;\n"
        "export function split(v: number): Str;\n"
        "export function split(v: any) { return v; }\n"
        "export function half(v: string): Lit;\n"
        "export function half(v: number);\n"
        "export function half(v: any) { return v; }\n"
        "export function built() { return new Str(); }\n"
        "export function opaque(x: any) { return x; }\n",
    "src/use.ts":
        'import * as z from "./api.js";\n'
        'import { Str } from "./types.js";\n'
        "z.literal('a').only(); // R-overloads\n"
        "z.built().parse(1); // R-constructed\n"
        "Str.create().email().parse(1); // R-this-member\n"
        "Str.create().both(true).email(); // R-this-and-member\n"
        "Str.create().viaCallback().email(); // R-nested-return-ignored\n"
        "Str.create().min(1).email(); // R-method-overloads\n"
        "z.coerce.text().email(); // R-namespace-path-root\n"
        "const c = z.coerce.text();\n"
        "c.parse(2); // R-namespace-path-const\n"
        "z.split('a').only(); // N-overloads-disagree\n"
        "z.half('a').only(); // N-overload-without-type\n"
        "z.opaque(1).parse(1); // N-returns-parameter\n"
        "Str.create().mixed(true).parse(1); // N-alternatives-disagree\n"
        "Str.create().sometimes(true).parse(1); // N-bare-return\n",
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
    tmp = tmp_path_factory.mktemp("ts-inferred-returns")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg24-ts-inferred-returns")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]
    lines = FILES["src/use.ts"].splitlines()

    def find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == "src/use.ts" and r.get("line") == line
                and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("line") == line])
        return hits[0]
    return find


T = "src/types.ts#"


@pytest.mark.parametrize("marker,callee,target", [
    ("R-overloads", "only", T + "Lit.only"),
    ("R-constructed", "parse", T + "Base.parse"),
    ("R-this-member", "parse", T + "Base.parse"),          # email -> this._addCheck -> new Str
    ("R-this-member", "email", T + "Str.email"),
    ("R-this-and-member", "email", T + "Str.email"),       # `this` and `this.self()` agree on Str
    ("R-nested-return-ignored", "email", T + "Str.email"),
    ("R-method-overloads", "email", T + "Str.email"),
    ("R-namespace-path-root", "email", T + "Str.email"),
    ("R-namespace-path-const", "parse", T + "Base.parse"),
])
def test_a_return_type_carried_by_overloads_constructions_or_this_types_the_receiver(at, marker, callee, target):
    r = at(marker, callee)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "ts_js_return_type_receiver_call"), r
    assert r["callee_symbol"] == target and r["confidence"] <= 0.7, r


@pytest.mark.parametrize("marker,callee", [
    ("N-overloads-disagree", "only"),
    ("N-overload-without-type", "only"),
    ("N-returns-parameter", "parse"),
    ("N-alternatives-disagree", "parse"),   # `this` (Str) or `this.other()` (Lit)
    ("N-bare-return", "parse"),
])
def test_no_claim_when_the_returns_do_not_agree_on_one_internal_type(at, marker, callee):
    r = at(marker, callee)
    assert r["status"] != "RESOLVED_INTERNAL", r
