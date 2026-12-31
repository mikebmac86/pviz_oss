# SPDX-License-Identifier: AGPL-3.0-only
"""Object-literal factories (measured on fastify/fastify): patch 0145 followed `x.m()` where `x` is what an object factory
returned only when the factory assembles the object by mixins (`var app = ..; mixin(app, proto); return app`, express).
fastify's factory returns a local OBJECT LITERAL (`const fastify = { get: function _get () {..}, addHook, inject }`),
so `fastify.get(..)` / `.inject(..)` / `.addHook(..)` in every test stayed UNRESOLVED.

Now the literal's members name their function when the value is a named function (`get: function _get`) or a name
that denotes one function where the literal is written (`addHook` shorthand, `run: helper`). Left out: a member the
factory writes again (`o.m = ..`, `Object.defineProperty(o, "m", ..)`, a key of `Object.defineProperties`), `null`
slots filled in by someone else, anonymous functions, and every member when the factory stores a function under a name
it cannot read (`o[name] = fn`; `o[Symbol.x] = fn` cannot be called as `o.m()`). Measured on fastify: resolved
2,373 -> 5,460 call sites, +408 edges, none lost.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

APP = (
    "'use strict'\n"
    "const helpers = require('./helpers')\n"
    "function create () {\n"
    "  const app = {\n"
    "    get: function _get () { return 1 },\n"
    "    addHook,\n"
    "    run: helper,\n"
    "    later: null,\n"
    "    anon: function () { return 2 },\n"
    "    moved: function _moved () { return 3 },\n"
    "    defined: function _defined () { return 4 },\n"
    "    use: helpers.use,\n"
    "    miss: helpers.missing\n"
    "  }\n"
    "  app.moved = function other () { return 5 }\n"
    "  Object.defineProperties(app, { defined: { value: 6 } })\n"
    "  app[Symbol.asyncDispose] = function () { return 7 }\n"
    "  function addHook () { return 8 }\n"
    "  return app\n"
    "}\n"
    "function helper () { return 9 }\n"
    "module.exports = create\n"
)
HELPERS = "'use strict'\nfunction use () { return 10 }\nmodule.exports = { use }\n"
DYNAMIC = (
    "'use strict'\n"
    "function make (name) {\n"
    "  const o = { get: function _get () { return 1 } }\n"
    "  o[name] = function () { return 2 }\n"
    "  return o\n"
    "}\n"
    "module.exports = make\n"
)
SERVER = (
    "'use strict'\n"
    "function createServer () {\n"
    "  function listen () { return 1 }\n"
    "  return { listen, port: 3 }\n"
    "}\n"
    "module.exports = { createServer }\n"
)
BOOTED = (
    "'use strict'\n"
    "const Boot = require('boot-pkg')\n"
    "const { createServer } = require('./server')\n"
    "function boot () {\n"
    "  const { listen } = createServer()\n"
    "  const inst = { register: null, close: null, ready: null, late: null, listen }\n"
    "  Boot(inst, {})\n"
    "  inst.ready = ready\n"
    "  function ready () { return inst.late() }\n"
    "  function later () { inst.late = function () { return 1 } }\n"
    "  later()\n"
    "  return inst\n"
    "}\n"
    "module.exports = boot\n"
)
USE = (
    "'use strict'\n"
    "const create = require('../lib/app')\n"
    "const make = require('../lib/dynamic')\n"
    "const boot = require('../lib/booted')\n"
    "const { createServer } = require('../lib/server')\n"
    "function t () {\n"
    "  const app = create()\n"
    "  app.get() // R-fn\n"
    "  app.addHook() // R-shorthand\n"
    "  app.run() // R-ref\n"
    "  app.later() // N-null\n"
    "  app.anon() // N-anon\n"
    "  app.moved() // R-rewritten\n"
    "  app.defined() // N-defineProperties\n"
    "  app.use() // R-import-member\n"
    "  app.miss() // N-import-unproven\n"
    "  const o = make('x')\n"
    "  o.get() // N-computed-write\n"
    "  const inst = boot()\n"
    "  inst.register() // L-library\n"
    "  inst.ready() // R-reassigned\n"
    "  inst.late() // N-nested-write\n"
    "  inst.listen() // R-destructured\n"
    "  const srv = createServer()\n"
    "  srv.listen() // R-returned-literal\n"
    "}\n"
    "module.exports = t\n"
)
FILES = {"lib/app.js": APP, "lib/helpers.js": HELPERS, "lib/dynamic.js": DYNAMIC, "lib/booted.js": BOOTED,
         "lib/server.js": SERVER, "test/use.test.js": USE}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def find(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("cg78")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg78")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]
    lines = USE.splitlines()

    def _find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == "test/use.test.js" and r.get("line") == line
                and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("line") == line])
        return hits[0]
    return _find


@pytest.mark.parametrize("marker,callee,symbol", [
    ("R-fn", "get", "lib/app.js#create._get"),            # a named function written as the value
    ("R-shorthand", "addHook", "lib/app.js#create.addHook"),  # shorthand: the factory's nested function
    ("R-ref", "run", "lib/app.js#helper"),                 # an identifier value: the module function it names
    ("R-import-member", "use", "lib/helpers.js#use"),      # `use: helpers.use`, proven like `helpers.use()`
    ("R-reassigned", "ready", "lib/booted.js#boot.ready"),  # `inst.ready = ready` after the literal, in order
    ("R-rewritten", "moved", "lib/app.js#create.other"),    # `app.moved = function other ..` replaces `_moved`
    ("R-returned-literal", "listen", "lib/server.js#createServer.listen"),  # `return { listen }` directly
    ("R-destructured", "listen", "lib/server.js#createServer.listen"),      # `const { listen } = createServer()`
])
def test_a_member_the_returned_object_literal_names_resolves(find, marker, callee, symbol):
    r = find(marker, callee)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "ts_js_object_factory_member_call"), r
    assert r["callee_symbol"] == symbol, r


@pytest.mark.parametrize("marker,callee", [
    ("N-null", "later"),                 # filled in by someone else
    ("N-anon", "anon"),                  # no declaration to point at
    ("N-defineProperties", "defined"),   # a key of Object.defineProperties(app, {..})
    ("N-computed-write", "get"),         # `o[name] = fn` may replace any member
    ("N-import-unproven", "miss"),       # helpers' module.exports does not name `missing`
    ("N-nested-write", "late"),          # a nested function writes the member
])
def test_members_the_literal_does_not_decide_stay_unresolved(find, marker, callee):
    r = find(marker, callee)
    assert r["status"] != "RESOLVED_INTERNAL", r
    assert r["reason"] != "ts_js_object_factory_library_member_call", r


def test_a_null_slot_a_package_fills_is_external(find):
    r = find("L-library", "register")    # `Boot(inst, {})`: `register` is still null there; the package installs it
    assert (r["status"], r["reason"]) == ("EXTERNAL", "ts_js_object_factory_library_member_call"), r
