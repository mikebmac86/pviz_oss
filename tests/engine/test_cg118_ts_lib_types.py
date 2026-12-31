# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul (TS): a receiver declared with one of TypeScript's own lib types calls into the runtime.

`ctx: CanvasRenderingContext2D` then `ctx.lineTo(..)`, `s: string` then `s.trim()`, `const parts: string[] = []` then `parts.push(..)`,
`const seen = new Set()` then `seen.has(..)`: when the type name has no binding in the file (no import, no declaration: a global) and
TypeScript's lib declares the member on that interface or one it extends (js_library_api.json `lib_types`, from typescript's
lib.*.d.ts), the call is EXTERNAL `ts_js_declared_lib_type_call` -- even where the repository declares a method of that name (which
keeps the "declared nowhere" rule off). A member the lib type does not declare, an imported type of the same name, or a repository
class stays as before.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

OWN = (
    "export class Canvas {\n"
    "  lineTo(x: number, y: number) { return x + y; }\n"
    "  map() { return 1; }\n  push() { return 1; }\n  trim() { return 1; }\n"
    "  get() { return 1; }\n  has() { return 1; }\n  bogus() { return 1; }\n"
    "}\n"
    "export function useState(x: number) { return [x, (y: number) => y] as const; }\n"
)
USE = (
    'import { Canvas } from "./own.js";\n'
    'import type { Set as LibSet } from "immutable";\n'
    'import { Map } from "immutable";\n'
    "export function draw(ctx: CanvasRenderingContext2D, s: string, maybe?: string[] | null, own: Canvas, ext: LibSet<string>) {\n"
    "  ctx.lineTo(1, 2); // L-canvas\n"
    "  s.trim(); // L-string\n"
    "  maybe?.push('a'); // L-optional-array\n"
    "  const parts: string[] = [];\n"
    "  parts.map((p) => p); // L-annotated-array\n"
    "  const xs = [];\n"
    "  xs.push(1); // L-literal-array\n"
    "  const seen = new Set<string>();\n"
    "  seen.has('a'); // L-new-set\n"
    "  s.bogus(); // N-not-a-member\n"
    "  own.lineTo(1, 2); // N-repository-class\n"
    "  ext.has('a'); // N-imported-type\n"
    "  const m = new Map();\n"
    "  m.get('a'); // N-imported-constructor\n"
    "  localStorage.getItem('k'); // L-global\n"
    "}\n"
)
HOOKS = (
    'import { useState } from "react";\n'
    'import * as React from "react";\n'
    'import { useState as useLocal } from "./own.js";\n'
    "export function Form() {\n"
    "  const [error, setError] = useState(null);\n"
    "  setError(null); // S-setter\n"
    "  const [n, dispatch] = React.useReducer((a: number) => a, 0);\n"
    "  dispatch(); // S-dispatch\n"
    "  const [v, setV] = useLocal(1);\n"
    "  setV(2); // N-own-hook\n"
    "}\n"
)


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def find(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("cg118")
    root = tmp / "repo"
    for rel, text in {"src/own.ts": OWN, "src/use.ts": USE, "src/hooks.tsx": HOOKS}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg118")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]
    def _find(marker, callee):
        f, text = ("src/hooks.tsx", HOOKS) if marker.startswith("S-") or marker == "N-own-hook" else ("src/use.ts", USE)
        line = next(i for i, ln in enumerate(text.splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("line") == line])
        return hits[0]
    return _find


@pytest.mark.parametrize("marker,callee", [
    ("L-canvas", "lineTo"), ("L-string", "trim"), ("L-optional-array", "push"), ("L-annotated-array", "map"),
    ("L-literal-array", "push"), ("L-new-set", "has"), ("L-global", "getItem"),
])
def test_a_receiver_declared_with_a_lib_type_calls_the_runtime(find, marker, callee):
    r = find(marker, callee)
    assert (r["status"], r["reason"]) == ("EXTERNAL", "ts_js_declared_lib_type_call"), r


@pytest.mark.parametrize("marker,callee", [("N-not-a-member", "bogus"), ("N-imported-type", "has"), ("N-imported-constructor", "get")])
def test_a_member_the_lib_type_lacks_or_an_imported_type_is_not_taken(find, marker, callee):
    assert find(marker, callee)["reason"] != "ts_js_declared_lib_type_call"


def test_a_repository_class_keeps_its_own_resolution(find):
    r = find("N-repository-class", "lineTo")
    assert r["status"] == "RESOLVED_INTERNAL", r


@pytest.mark.parametrize("marker,callee", [("S-setter", "setError"), ("S-dispatch", "dispatch")])
def test_a_react_state_setter_is_reacts(find, marker, callee):
    r = find(marker, callee)
    assert (r["status"], r["reason"]) == ("EXTERNAL", "ts_js_react_state_setter_call"), r


def test_a_setter_of_a_repository_hook_is_not_reacts(find):
    assert find("N-own-hook", "setV")["reason"] != "ts_js_react_state_setter_call"
