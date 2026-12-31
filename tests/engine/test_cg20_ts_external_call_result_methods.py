# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M13 (b) (measured by tests/accuracy, colinhacks/zod and expressjs/express): engine
patch 0139.

"The called name is declared nowhere in the repository, so it is a library's" (patch 0108) is switched off for the
whole repository as soon as ONE file creates properties under names the analyzer cannot read
(`Object.defineProperty(obj, key, ..)`, `app[method] = function () {..}`): any object might then carry any name.
That left about 8,000 test-matcher calls of zod (`expect(x).toEqual(y)`) UNRESOLVED.

Narrowed: the switch still protects every receiver that may be a repository object, but a receiver that is what a call
of an imported LIBRARY function returned (or is reached from it) is the library's object. A method on it whose name no
readable declaration of the repository carries is EXTERNAL
(`ts_js_external_call_result_method_not_declared_in_repository`).
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

DYNAMIC = (
    "export function define(target: object, key: string, value: unknown) {\n"
    "  Object.defineProperty(target, key, { value });\n"
    "}\n"
    "export class Box { open() { return 1; } }\n"
    "export function make() { return new Box(); }\n"
)
USE = (
    'import { expect, vi } from "vitest";\n'
    'import request from "supertest";\n'
    'import * as lib from "some-lib";\n'
    'import { make } from "./dynamic.js";\n'
    'declare const thing: any;\n'
    'expect(thing).toEqual(1); // E-direct\n'
    'expect(thing).not.toBe(2); // E-member-chain\n'
    'request(thing).fetch("/").expectStatus(200); // E-call-chain\n'
    'vi.fn().mockReturnValue(3); // E-qualified-root\n'
    'lib.create().configure(); // E-namespace-root\n'
    '(await request(thing))!.finish(); // E-wrapped\n'
    'expect(thing).open(); // N-declared-name\n'
    'make().launch(); // N-internal-root\n'
    'thing.launch(); // N-name-root\n'
    'thing.child.launch(); // N-path-root\n'
    'Object.assign(thing).launch(); // N-global-root\n'
    'new Map().launch(); // N-new-root\n'
    'export function locals() {\n'
    '  const kept = request(thing).fetch("/");\n'
    '  kept.settle(); // E-local\n'
    '  const own = make();\n'
    '  own.launch(); // N-local-internal-root\n'
    '}\n'
)


def _analyze(tmp_path_factory, tag, files):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp(tag)
    root = tmp / "repo"
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id=tag)
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]
    lines = files["src/use.ts"].splitlines()

    def find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == "src/use.ts" and r.get("line") == line
                and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("line") == line])
        return hits[0]
    return find


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def dynamic_repo(tmp_path_factory):
    return _analyze(tmp_path_factory, "cg20-dynamic", {"src/dynamic.ts": DYNAMIC, "src/use.ts": USE})


@pytest.fixture(scope="module")
def static_repo(tmp_path_factory):
    files = {"src/dynamic.ts": DYNAMIC.replace("Object.defineProperty(target, key, { value });", "return [target, key, value];"),
             "src/use.ts": USE}
    return _analyze(tmp_path_factory, "cg20-static", files)


@pytest.mark.parametrize("marker,callee", [
    ("E-direct", "toEqual"),
    ("E-member-chain", "toBe"),
    ("E-call-chain", "expectStatus"),
    ("E-call-chain", "fetch"),
    ("E-qualified-root", "mockReturnValue"),
    ("E-namespace-root", "configure"),
    ("E-wrapped", "finish"),
    ("E-local", "settle"),             # a const bound to a library call chain (`const res = request(..).get(..)`)
])
def test_method_on_a_library_call_result_is_external_although_a_file_defines_properties_dynamically(
        dynamic_repo, marker, callee):
    r = dynamic_repo(marker, callee)
    assert (r["status"], r["reason"]) == (
        "EXTERNAL", "ts_js_external_call_result_method_not_declared_in_repository"), r
    assert r["confidence"] <= 0.6 and not r.get("callee_symbol"), r


@pytest.mark.parametrize("marker,callee", [
    ("N-declared-name", "open"),      # the repository declares `open`: the library may hand back a repository object
    ("N-internal-root", "launch"),    # the chain starts at a repository function
    ("N-name-root", "launch"),        # no call at the root: may be an object with dynamically defined properties
    ("N-path-root", "launch"),
    ("N-global-root", "launch"),      # `Object.assign(..)` returns its argument
    ("N-new-root", "launch"),
    ("N-local-internal-root", "launch"),  # a const bound to a repository function's result
])
def test_the_switch_still_covers_every_receiver_that_may_be_a_repository_object(dynamic_repo, marker, callee):
    r = dynamic_repo(marker, callee)
    assert r["status"] == "UNRESOLVED", r


def test_without_dynamic_definitions_the_repository_wide_rule_answers_as_before(static_repo):
    """Patch 0108's rule and reason are unchanged when every declared name is readable."""
    for marker, callee in (("E-direct", "toEqual"), ("N-name-root", "launch"), ("N-internal-root", "launch")):
        r = static_repo(marker, callee)
        assert (r["status"], r["reason"]) == ("EXTERNAL", "ts_js_method_not_declared_in_repository"), r
    assert static_repo("N-declared-name", "open")["status"] == "UNRESOLVED"
