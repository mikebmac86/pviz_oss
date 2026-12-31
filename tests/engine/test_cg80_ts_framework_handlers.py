# SPDX-License-Identifier: AGPL-3.0-only
"""Framework handler model (owner request 2026-12-08; supersedes finding M18 for express and fastify).

A function passed directly to a handler-registering method of a PROVEN framework instance receives the framework's
objects: `app.use((req, res, next) => ..)`, `fastify.get('/', (request, reply) => ..)`, `fastify.addHook('onSend',
(request, reply, payload, done) => ..)`, `fastify.register((instance, opts, done) => ..)`. Calls on them were UNRESOLVED
(about 2,700 call sites of fastify, 1,000 of express).

- In the framework's own repository (the instance is what the call resolving to the framework's factory returned) a
  member resolves to the ONE function the role's object stores (`res.send = function send ..` in lib/response.js,
  `Reply.prototype.send = function ..` in lib/reply.js); a plugin's `instance` to the factory object's member. A member
  stored nowhere stays UNRESOLVED (an app's decorations), except Node's base members of express's req / res.
- Analyzing an app (the instance comes from the package import), a documented member of the role is EXTERNAL;
  `next()` / `done()` too.
- Chains follow methods that return their receiver (`res.status(404).json(..)`).
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

EXPRESS_REPO = {
    "package.json": '{"name": "express", "main": "index.js"}\n',
    "index.js": "'use strict'\nmodule.exports = require('./lib/express')\n",
    "lib/express.js": (
        "'use strict'\n"
        "var mixin = require('merge-descriptors')\n"
        "var proto = require('./application')\n"
        "exports = module.exports = createApplication\n"
        "function createApplication () {\n"
        "  var app = function (req, res, next) { app.handle(req, res, next) }\n"
        "  mixin(app, proto, false)\n"
        "  return app\n"
        "}\n"
    ),
    "lib/application.js": (
        "'use strict'\n"
        "var app = exports = module.exports = {}\n"
        "app.handle = function handle (req, res, next) { return next }\n"
        "app.listen = function listen () { return 1 }\n"
        "app.setHeader = function setHeader () { return 2 }  // the name is declared: patch 0108 does not decide\n"
    ),
    "lib/response.js": (
        "'use strict'\n"
        "var http = require('node:http')\n"
        "var res = Object.create(http.ServerResponse.prototype)\n"
        "module.exports = res\n"
        "res.status = function status (code) { this.statusCode = code; return this }\n"
        "res.send = function send (body) { return this.end(body) }\n"
        "res.json = function json (obj) { return this.send(JSON.stringify(obj)) }\n"
    ),
    "lib/request.js": (
        "'use strict'\n"
        "var http = require('node:http')\n"
        "var req = Object.create(http.IncomingMessage.prototype)\n"
        "module.exports = req\n"
        "req.get = function header (name) { return name }\n"
    ),
    "test/res.send.js": (
        "'use strict'\n"
        "var express = require('..')\n"
        "describe('res', function () {\n"
        "  it('sends', function (done) {\n"
        "    var app = express()\n"
        "    app.use(function (req, res) {\n"
        "      res.send('x') // R-res-send\n"
        "      res.status(404).json({}) // R-chain\n"
        "      res.setHeader('a', 'b') // E-node-base\n"
        "      res.locals.flash() // N-path\n"
        "      res.custom() // N-not-stored\n"
        "      req.get('host') // R-req\n"
        "    })\n"
        "    app.use(function (err, req, res, next) {\n"
        "      res.send(err) // R-error-handler\n"
        "      next() // N-internal-next\n"
        "    })\n"
        "    var other = makeThing()\n"
        "    other.use(function (req, res) {\n"
        "      res.send('y') // N-not-an-instance\n"
        "    })\n"
        "    done()\n"
        "  })\n"
        "})\n"
    ),
}

FASTIFY_REPO = {
    "package.json": '{"name": "fastify", "main": "fastify.js"}\n',
    "fastify.js": (
        "'use strict'\n"
        "const Avvio = require('avvio')\n"
        "function fastify () {\n"
        "  const instance = {\n"
        "    get: function _get (url, handler) { return instance },\n"
        "    addHook,\n"
        "    register: null,\n"
        "  }\n"
        "  Avvio(instance, {})\n"
        "  function addHook (name, fn) { return instance }\n"
        "  return instance\n"
        "}\n"
        "module.exports = fastify\n"
    ),
    "lib/reply.js": (
        "'use strict'\n"
        "function Reply (res) { this.raw = res }\n"
        "Reply.prototype.send = function (payload) { return this }\n"
        "Reply.prototype.code = function (code) { this.statusCode = code; return this }\n"
        "Reply.prototype.header = function (k, v) { if (!k) { return this } return this }\n"
        "module.exports = Reply\n"
    ),
    "lib/request.js": "'use strict'\nfunction Request () {}\nfunction decorated () {}\nmodule.exports = { Request, decorated }\n",
    "test/route.test.js": (
        "'use strict'\n"
        "const { test } = require('node:test')\n"
        "const Fastify = require('..')\n"
        "test('x', t => {\n"
        "  const fastify = Fastify()\n"
        "  fastify.get('/', (request, reply) => {\n"
        "    reply.send('x') // R-reply\n"
        "    reply.code(200).header('a', 'b').send() // R-reply-chain\n"
        "    reply.decorated() // N-decorated\n"
        "  })\n"
        "  fastify.addHook('onSend', (request, reply, payload, done) => {\n"
        "    reply.code(201) // R-hook\n"
        "  })\n"
        "  fastify.register((instance, opts, done) => {\n"
        "    instance.get('/a', (req, rep) => {\n"
        "      rep.send() // R-plugin-route\n"
        "    })\n"
        "    instance.addHook('x', () => {}) // R-plugin-instance\n"
        "  })\n"
        "})\n"
    ),
}

APP_REPO = {
    "package.json": '{"name": "my-app", "dependencies": {"express": "5", "fastify": "5"}}\n',
    "src/server.js": (
        "'use strict'\n"
        "const express = require('express')\n"
        "const Fastify = require('fastify')\n"
        "const app = express()\n"
        "function send (x) { return x }\n"
        "function status (x) { return x }\n"
        "app.get('/', (req, res, next) => {\n"
        "  res.status(200).send('ok') // E-app-chain\n"
        "  res.send('ok') // E-app-send\n"
        "  res.renderPage() // N-app-own\n"
        "  next() // E-app-next\n"
        "})\n"
        "const f = Fastify()\n"
        "f.register(async (instance) => {\n"
        "  instance.get('/', async (request, reply) => {\n"
        "    reply.status(201) // E-plugin-reply\n"
        "  })\n"
        "})\n"
        "module.exports = { send, status }\n"
    ),
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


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

    def find(path, marker, callee):
        line = next(i for i, ln in enumerate(files[path].splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == path and r.get("line") == line and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("caller_file") == path and r.get("line") == line])
        return hits[0]
    return find


@pytest.fixture(scope="module")
def express_repo(tmp_path_factory):
    return _analyze(tmp_path_factory, "cg80-express", EXPRESS_REPO)


@pytest.fixture(scope="module")
def fastify_repo(tmp_path_factory):
    return _analyze(tmp_path_factory, "cg80-fastify", FASTIFY_REPO)


@pytest.fixture(scope="module")
def app_repo(tmp_path_factory):
    return _analyze(tmp_path_factory, "cg80-app", APP_REPO)


@pytest.mark.parametrize("marker,callee,symbol", [
    ("R-res-send", "send", "lib/response.js#send"),
    ("R-chain", "json", "lib/response.js#json"),           # `status` returns `this`
    ("R-chain", "status", "lib/response.js#status"),
    ("R-req", "get", "lib/request.js#header"),
    ("R-error-handler", "send", "lib/response.js#send"),   # (err, req, res, next)
])
def test_express_handler_params_resolve_in_express_itself(express_repo, marker, callee, symbol):
    r = express_repo("test/res.send.js", marker, callee)
    assert (r["status"], r["callee_symbol"], r["reason"]) == (
        "RESOLVED_INTERNAL", symbol, "ts_js_framework_handler_param_member_call"), r


def test_express_node_base_member_is_external(express_repo):
    r = express_repo("test/res.send.js", "E-node-base", "setHeader")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "ts_js_framework_handler_param_node_member_call"), r


@pytest.mark.parametrize("marker,callee", [
    ("N-path", "flash"), ("N-not-stored", "custom"), ("N-internal-next", "next"), ("N-not-an-instance", "send"),
])
def test_express_calls_the_model_does_not_decide(express_repo, marker, callee):
    r = express_repo("test/res.send.js", marker, callee)
    assert not r["reason"].startswith("ts_js_framework_"), r


@pytest.mark.parametrize("marker,callee,symbol", [
    ("R-reply", "send", "lib/reply.js#Reply.prototype.send"),
    ("R-reply-chain", "send", "lib/reply.js#Reply.prototype.send"),   # code / header return `this`
    ("R-reply-chain", "header", "lib/reply.js#Reply.prototype.header"),
    ("R-hook", "code", "lib/reply.js#Reply.prototype.code"),
    ("R-plugin-route", "send", "lib/reply.js#Reply.prototype.send"),  # a route of a plugin instance
    ("R-plugin-instance", "addHook", "fastify.js#fastify.addHook"),   # the plugin instance: the factory's object
])
def test_fastify_handler_params_resolve_in_fastify_itself(fastify_repo, marker, callee, symbol):
    r = fastify_repo("test/route.test.js", marker, callee)
    assert (r["status"], r["callee_symbol"], r["reason"]) == (
        "RESOLVED_INTERNAL", symbol, "ts_js_framework_handler_param_member_call"), r


def test_fastify_decorated_member_stays_unresolved(fastify_repo):
    r = fastify_repo("test/route.test.js", "N-decorated", "decorated")
    assert r["status"] == "UNRESOLVED", r


@pytest.mark.parametrize("marker,callee,reason", [
    ("E-app-chain", "send", "ts_js_framework_handler_param_api_call"),   # the app declares `send` / `status` itself
    ("E-app-chain", "status", "ts_js_framework_handler_param_api_call"),
    ("E-app-send", "send", "ts_js_framework_handler_param_api_call"),
    ("E-app-next", "next", "ts_js_framework_handler_callback_call"),
    ("E-plugin-reply", "status", "ts_js_framework_handler_param_api_call"),
])
def test_an_apps_handler_params_are_the_frameworks(app_repo, marker, callee, reason):
    r = app_repo("src/server.js", marker, callee)
    assert (r["status"], r["reason"]) == ("EXTERNAL", reason), r


def test_an_apps_own_member_on_res_is_not_decided(app_repo):
    r = app_repo("src/server.js", "N-app-own", "renderPage")
    assert not r["reason"].startswith("ts_js_framework_"), r
