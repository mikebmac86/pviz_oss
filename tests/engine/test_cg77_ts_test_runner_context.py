# SPDX-License-Identifier: AGPL-3.0-only
"""Test-runner context (measured on fastify/fastify and expressjs/express): a parameter of a function passed directly to a
test-runner call holds what the RUNNER hands in -- its test context (`t` of node:test / tap) or its `done` callback --
never a repository object. Calls on or of it were UNRESOLVED (`t.plan()`, `t.assert.ok()`, `done()`): about 10,500
call sites of fastify's tests, 136 of express's. They are EXTERNAL (`ts_js_test_runner_context_call`).

A runner call is a runner name (`test`, `it`, `describe`, hooks) called bare and bound to an import of a test-runner
module or to a runner global nothing declares, a modifier of such an import (`test.only`), or called on another
runner context (`t.test(..)`). Other library callbacks keep their answer: `_.map(users, u => u.save())` hands the
callback repository objects. A table-driven `test.each(rows)(name, (a) => ..)` has no host: its parameters are rows.

A module constant that is a member of a package import (`const t = require('node:test'); const test = t.test`,
fastify's plugin tests) is that package's function: its calls are EXTERNAL
(`ts_js_external_import_member_alias_call`), and it is a runner call when the package is a test runner.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

APP = (
    "'use strict'\n"
    "function plan () { return 1 }\n"
    "function ok () { return 2 }\n"
    "function run () { return 3 }\n"
    "module.exports = { plan, ok, run }\n"
)
NODE_TEST = (
    "'use strict'\n"
    "const { test } = require('node:test')\n"
    "const _ = require('lodash')\n"
    "const app = require('../lib/app')\n"
    "test('a', async t => {\n"
    "  t.plan(3) // E-plan\n"
    "  t.assert.ok(app.run()) // E-assert-path\n"
    "  await t.test('sub', st => {\n"
    "    st.ok(true) // E-subtest\n"
    "  })\n"
    "  _.map([app], u => {\n"
    "    u.run() // N-library-callback\n"
    "  })\n"
    "  {\n"
    "    const t = app\n"
    "    t.run() // N-shadowed\n"
    "  }\n"
    "})\n"
    "test.only('b', t => {\n"
    "  t.ok(1) // E-modifier\n"
    "})\n"
    "test.each([[app]])('c', (a) => {\n"
    "  a.run() // N-table\n"
    "})\n"
)
MOCHA = (
    "'use strict'\n"
    "const app = require('../lib/app')\n"
    "describe('x', function () {\n"
    "  it('y', function (done) {\n"
    "    app.run()\n"
    "    done() // E-done\n"
    "  })\n"
    "})\n"
)
ALIASED = (
    "'use strict'\n"
    "const nt = require('node:test')\n"
    "const test = nt.test\n"
    "const pkg = require('some-lib')\n"
    "const make = pkg.make\n"
    "const app = require('../lib/app')\n"
    "const run = app.run\n"
    "make() // E-member-alias\n"
    "run() // N-repository-alias\n"
    "test('x', (t, done) => {\n"
    "  t.assert.ok(1) // E-aliased-runner\n"
    "  done() // E-aliased-done\n"
    "})\n"
)
LOCAL_RUNNER = (
    "'use strict'\n"
    "const app = require('../lib/app')\n"
    "function test (name, fn) { return fn(app) }\n"
    "test('x', t => {\n"
    "  t.run() // N-local-test\n"
    "})\n"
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
    files = {"lib/app.js": APP, "test/node.test.js": NODE_TEST, "test/mocha.js": MOCHA, "test/local.test.js": LOCAL_RUNNER,
             "test/aliased.test.js": ALIASED}
    tmp = tmp_path_factory.mktemp("cg77")
    root = tmp / "repo"
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg77")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]

    def _find(path, marker, callee):
        line = next(i for i, ln in enumerate(files[path].splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == path and r.get("line") == line
                and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("caller_file") == path and r.get("line") == line])
        return hits[0]
    return _find


@pytest.mark.parametrize("path,marker,callee", [
    ("test/node.test.js", "E-plan", "plan"),            # the repository declares `plan`: the receiver decides, not the name
    ("test/node.test.js", "E-assert-path", "ok"),       # `t.assert.ok(..)`: the receiver path starts at the context
    ("test/node.test.js", "E-subtest", "ok"),           # the context of a subtest started on a context
    ("test/node.test.js", "E-modifier", "ok"),          # `test.only(..)`
    ("test/mocha.js", "E-done", "done"),                # mocha's `done`; `it` is a runner global
    ("test/aliased.test.js", "E-aliased-runner", "ok"),  # `const test = nt.test` of `require('node:test')`
    ("test/aliased.test.js", "E-aliased-done", "done"),
])
def test_calls_on_or_of_a_test_runner_callback_parameter_are_external(find, path, marker, callee):
    r = find(path, marker, callee)
    assert (r["status"], r["reason"]) == ("EXTERNAL", "ts_js_test_runner_context_call"), r
    assert not r.get("callee_symbol"), r


@pytest.mark.parametrize("path,marker,callee", [
    ("test/node.test.js", "N-library-callback", "run"),  # lodash hands the callback repository objects
    ("test/node.test.js", "N-shadowed", "run"),           # `const t = app` rebinds the name in between
    ("test/node.test.js", "N-table", "run"),              # `test.each(rows)(..)`: parameters are rows
    ("test/local.test.js", "N-local-test", "run"),        # the repository's own `test` decides what `t` is
])
def test_other_callback_parameters_keep_their_answer(find, path, marker, callee):
    r = find(path, marker, callee)
    assert r["reason"] != "ts_js_test_runner_context_call", r


def test_a_module_constant_that_is_a_package_member_is_external(find):
    r = find("test/aliased.test.js", "E-member-alias", "make")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "ts_js_external_import_member_alias_call"), r
    assert find("test/aliased.test.js", "N-repository-alias", "run")["reason"] != "ts_js_external_import_member_alias_call"
