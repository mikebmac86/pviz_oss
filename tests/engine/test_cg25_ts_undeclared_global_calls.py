# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M14 (measured by tests/accuracy, expressjs/express): engine patch 0144.

    describe('res', function () { it('sends', function (done) { .. }) })      // mocha
    var path = require('node:path')                                           // CommonJS

`describe`, `it` and `require` are bound by nothing in the repository: no function, class, import, parameter or
variable of any file, no `global.x = ..` write. Such an unqualified call was UNRESOLVED
`ts_js_unresolved_unqualified_call` (2,224 call sites in express); it can only reach a global the runtime or the test
runner provides, so it is EXTERNAL `ts_js_undeclared_global_call`. A method on what such a global returned
(jest's `expect(x).toBe(y)`) follows patch 0139.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "lib/dynamic.js":
        "var app = {};\n"
        # a key read from a parameter is unreadable (a key from a literal list is readable since test_cg70)
        "function install(m) { app[m] = function () { return m; }; }\n"
        "install(process.argv[2]);\n"
        "module.exports = app;\n",
    "lib/globals.js":
        "global.installed = function installed() { return 1; };\n"
        "var topLevel = function () { return 2; };\n",
    "test/a.test.js":
        "var path = require('node:path'); // G-require\n"
        "var chosen = Math.random() > 0.5 ? path.join : path.resolve;\n"
        "describe('thing', function () { // G-describe\n"
        "  it('works', function (done) { // G-it\n"
        "    expect(1).toBe(1); // G-expect\n"
        "    done(); // N-parameter\n"
        "    chosen('a'); // N-module-variable\n"
        "    installed(); // N-global-write\n"
        "    topLevel(); // N-other-file-variable\n"
        "  });\n"
        "});\n",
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
    tmp = tmp_path_factory.mktemp("ts-undeclared-globals")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg25-ts-undeclared-globals")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]
    f = "test/a.test.js"
    lines = FILES[f].splitlines()

    def find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("caller_file") == f and r.get("line") == line])
        return hits[0]
    return find


@pytest.mark.parametrize("marker,callee", [("G-require", "require"), ("G-describe", "describe"), ("G-it", "it"),
                                           ("G-expect", "expect")])
def test_an_unqualified_call_of_a_name_nothing_binds_is_an_external_global(at, marker, callee):
    r = at(marker, callee)
    assert (r["status"], r["reason"]) == ("EXTERNAL", "ts_js_undeclared_global_call"), r


def test_a_method_on_what_such_a_global_returned_is_external_too(at):
    """jest's global `expect(1).toBe(1)`, although lib/dynamic.js defines properties under computed names."""
    r = at("G-expect", "toBe")
    assert (r["status"], r["reason"]) == (
        "EXTERNAL", "ts_js_external_call_result_method_not_declared_in_repository"), r


@pytest.mark.parametrize("marker,callee", [
    ("N-parameter", "done"),
    ("N-module-variable", "chosen"),
    ("N-global-write", "installed"),
    ("N-other-file-variable", "topLevel"),     # a script file may read another file's top-level variable
])
def test_a_name_the_repository_binds_somewhere_is_not_a_global(at, marker, callee):
    r = at(marker, callee)
    assert r["reason"] != "ts_js_undeclared_global_call", r
