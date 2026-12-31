# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M11 (measured by tests/accuracy, expressjs/express): engine patch 0138.

    var res = Object.create(http.ServerResponse.prototype);
    res.type = function contentType(type) { .. };
    res.send = function send(body) { this.type('html'); .. };

`this.type(..)` inside `send` was UNRESOLVED `ts_js_this_call_outside_class`: the functions are not class members. A
named function stored on an object at module scope (`X.m = function name() {..}`, `X.prototype.m = ..`) runs with
`this` being that object, so `this.n(..)` is the ONE named function the same file stores as `X.n`.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "lib/response.js":
        "var http = require('http');\n"
        "var res = Object.create(http.ServerResponse.prototype);\n"
        "var other = {};\n"
        "module.exports = res;\n"
        "res.type = function contentType(type) { return type; };\n"
        "res.set = res.header = function header(field, val) { return field; };\n"
        "res.get = function (field) { return field; };\n"
        "res.twice = function first() { return 1; };\n"
        "res.twice = function second() { return 2; };\n"
        "other.type = function otherType() { return 0; };\n"
        "res.send = function send(body) {\n"
        "  this.type('html'); // T-member\n"
        "  this.set('a', 'b'); // T-chained\n"
        "  this.get('a'); // T-anonymous\n"
        "  this.twice(); // T-two-functions\n"
        "  this.end(body); // T-not-stored\n"
        "  [1].forEach(function (x) {\n"
        "    this.type(x); // T-rebound\n"
        "  });\n"
        "  return this;\n"
        "};\n",
    "lib/view.js":
        "function View(name) {\n"
        "  this.name = name;\n"
        "  this.lookup(name); // T-constructor\n"
        "}\n"
        "View.prototype.lookup = function lookup(name) { return this.resolve(name); }; // T-prototype\n"
        "View.prototype.resolve = function resolve(name) { return name; };\n"
        "function plain() {\n"
        "  this.resolve('x'); // T-plain-function\n"
        "}\n"
        "module.exports = View;\n",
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
    tmp = tmp_path_factory.mktemp("js-this-object-members")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg19-js-this-object-members")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]

    def find(f, marker, callee):
        lines = FILES[f].splitlines()
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("line") == line])
        return hits[0]
    return find


@pytest.mark.parametrize("f,marker,callee,target", [
    ("lib/response.js", "T-member", "type", "lib/response.js#contentType"),
    ("lib/response.js", "T-chained", "set", "lib/response.js#header"),
    ("lib/response.js", "T-anonymous", "get", "lib/response.js#res.get"),  # an anonymous one: its member path
    ("lib/view.js", "T-prototype", "resolve", "lib/view.js#resolve"),
    ("lib/view.js", "T-constructor", "lookup", "lib/view.js#lookup"),
])
def test_this_call_in_a_stored_function_resolves_to_the_function_stored_under_that_name(at, f, marker, callee, target):
    r = at(f, marker, callee)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "ts_js_this_object_member_function_call"), r
    assert r["callee_symbol"] == target and r["confidence"] <= 0.7, r


@pytest.mark.parametrize("f,marker,callee", [
    ("lib/response.js", "T-two-functions", "twice"),  # two different functions under one member
    ("lib/response.js", "T-not-stored", "end"),       # inherited from the prototype chain, not stored here
    ("lib/response.js", "T-rebound", "type"),         # `this` of the callback is not `res`
    ("lib/view.js", "T-plain-function", "resolve"),   # a function stored nowhere
])
def test_no_edge_without_one_named_stored_function_and_the_objects_own_this(at, f, marker, callee):
    r = at(f, marker, callee)
    assert r["status"] != "RESOLVED_INTERNAL", r
