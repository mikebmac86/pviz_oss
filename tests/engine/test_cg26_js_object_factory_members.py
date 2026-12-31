# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M14 (measured by tests/accuracy, expressjs/express): engine patch 0145.

    // lib/express.js
    var mixin = require('merge-descriptors');
    var proto = require('./application');
    module.exports = createApplication;
    function createApplication() { var app = function () {..}; mixin(app, proto, false); return app; }
    // lib/application.js
    var app = exports = module.exports = {};
    app.use = function use(fn) {..};
    // a test
    var app = express();
    app.use(handler);

`app.use(..)` was UNRESOLVED: `app` is a `var` (patch 0141 typed `const` only) and what `express()` returns is no
class. A `var` / `let` the file never writes again keeps its initializer, and a factory that copies module objects
onto the local object it returns gives that object their named functions.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "lib/application.js":
        "var app = exports = module.exports = {};\n"
        "app.use = function use(fn) { return this; };\n"
        "app.set = function set(k, v) { return this; };\n"
        "app.twice = function first() {};\n"
        "app.twice = function second() {};\n"
        "app.anonymous = function () {};\n"
        "app.shared = function appShared() {};\n",
    "lib/extra.js":
        "var extra = {};\n"
        "extra.shared = function extraShared() {};\n"
        "extra.only = function onlyExtra() {};\n"
        "module.exports = extra;\n",
    "lib/express.js":
        "var mixin = require('merge-descriptors');\n"
        "var other = require('some-other-package');\n"
        "var proto = require('./application');\n"
        "var extra = require('./extra');\n"
        "var local = {};\n"
        "local.here = function hereFn() {};\n"
        "exports = module.exports = createApplication;\n"
        "exports.plain = plain;\n"
        "exports.unknownMerge = unknownMerge;\n"
        "exports.twoReturns = twoReturns;\n"
        "function createApplication() {\n"
        "  var app = function (req, res, next) {};\n"
        "  mixin(app, proto, false);\n"
        "  Object.assign(app, extra, local);\n"
        "  return app;\n"
        "}\n"
        "function plain() { var o = {}; return o; }\n"
        "function unknownMerge() { var o = {}; other(o, proto); return o; }\n"
        "function twoReturns(flag) { var o = {}; mixin(o, proto); if (flag) { return {}; } return o; }\n",
    "test/app.js":
        "var express = require('../lib/express');\n"
        "var moduleApp = express();\n"
        "moduleApp.use(1); // R-module-var\n"
        "describe('app', function () {\n"
        "  it('works', function () {\n"
        "    var blog = express()\n"
        "      , app = express();\n"
        "    app.use(blog); // R-var-in-callback\n"
        "    blog.set('a', 1); // R-second-declarator\n"
        "    app.only(); // R-second-source\n"
        "    app.here(); // R-factory-file-object\n"
        "    app.shared(); // N-two-sources\n"
        "    app.twice(); // N-two-functions\n"
        "    app.anonymous(); // N-anonymous\n"
        "    app.on('x'); // N-not-stored\n"
        "    var p = express.plain();\n"
        "    p.use(1); // N-no-merge\n"
        "    var u = express.unknownMerge();\n"
        "    u.use(1); // N-unknown-merge-function\n"
        "    var t = express.twoReturns(true);\n"
        "    t.use(1); // N-two-returns\n"
        "    var w = express();\n"
        "    w = null;\n"
        "    w.use(1); // N-written-again\n"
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
    tmp = tmp_path_factory.mktemp("js-object-factories")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg26-js-object-factories")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]
    f = "test/app.js"
    lines = FILES[f].splitlines()

    def find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("caller_file") == f and r.get("line") == line])
        return hits[0]
    return find


@pytest.mark.parametrize("marker,callee,target", [
    ("R-module-var", "use", "lib/application.js#use"),
    ("R-var-in-callback", "use", "lib/application.js#use"),
    ("R-second-declarator", "set", "lib/application.js#set"),
    ("R-second-source", "only", "lib/extra.js#onlyExtra"),
    ("R-factory-file-object", "here", "lib/express.js#hereFn"),
    ("N-anonymous", "anonymous", "lib/application.js#app.anonymous"),  # anonymous: named by its member path
])
def test_a_call_on_a_factory_made_object_reaches_the_function_a_mixed_in_object_stores(at, marker, callee, target):
    r = at(marker, callee)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "ts_js_object_factory_member_call"), r
    assert r["callee_symbol"] == target and r["confidence"] <= 0.7, r


@pytest.mark.parametrize("marker,callee", [
    ("N-two-sources", "shared"),             # two mixed-in objects store a function under the name
    ("N-two-functions", "twice"),
    ("N-not-stored", "on"),
    ("N-no-merge", "use"),
    ("N-unknown-merge-function", "use"),     # not a known merge package
    ("N-two-returns", "use"),
    ("N-written-again", "use"),
])
def test_no_edge_without_one_stored_function_on_a_proven_factory_object(at, marker, callee):
    r = at(marker, callee)
    assert r["status"] != "RESOLVED_INTERNAL", r
