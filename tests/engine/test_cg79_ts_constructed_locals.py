# SPDX-License-Identifier: AGPL-3.0-only
"""Constructed locals and anonymous prototype methods (measured on fastify/fastify).

1. `Reply.prototype.send = function (payload) {..}` at module scope: the anonymous method is a callable of its own,
   named by the member path, visible under no bare name, and the caller of its own calls (they were filed under
   `<file>`). Patch 0138's member facts include it, so `this.code()` inside it and members of its object resolve.
2. `const reply = new Reply(..)` in ANY scope (fastify's tests live in anonymous `test(..)` callbacks, where the
   PVIZ-064 receiver binds of named callables do not reach): `reply.send()` is the instance member of class Reply,
   or `Reply.prototype.send` for a constructor function.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

REPLY = (
    "'use strict'\n"
    "function Reply (res) { this.res = res }\n"
    "Reply.prototype.send = function (payload) {\n"
    "  this.code(200) // R-this-in-anonymous\n"
    "  return payload\n"
    "}\n"
    "Reply.prototype.code = function (c) { return c }\n"
    "function buildReply () { return Reply }\n"
    "module.exports = Reply\n"
    "module.exports.buildReply = buildReply\n"
)
BOX = "export class Box { open () { return 1 } }\n"
USE = (
    "'use strict'\n"
    "const { test } = require('node:test')\n"
    "const Reply = require('../lib/reply')\n"
    "test('x', t => {\n"
    "  const reply = new Reply({})\n"
    "  reply.send(1) // R-prototype\n"
    "  let other = new Reply({})\n"
    "  other = {}\n"
    "  other.send(1) // N-reassigned\n"
    "})\n"
)
USE_TS = (
    "import { Box } from '../lib/box'\n"
    "describe('y', () => {\n"
    "  it('z', () => {\n"
    "    const b = new Box()\n"
    "    b.open() // R-class\n"
    "  })\n"
    "})\n"
)
FILES = {"lib/reply.js": REPLY, "lib/box.ts": BOX, "test/use.test.js": USE, "test/box.test.ts": USE_TS}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("cg79")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg79")
    return json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]


def _find(calls, path, marker, callee):
    line = next(i for i, ln in enumerate(FILES[path].splitlines(), 1) if marker in ln)
    hits = [r for r in calls if r.get("caller_file") == path and r.get("line") == line and r.get("callee_name") == callee]
    assert len(hits) == 1, (marker, [r for r in calls if r.get("caller_file") == path and r.get("line") == line])
    return hits[0]


def test_an_anonymous_prototype_method_is_its_own_caller(calls):
    r = _find(calls, "lib/reply.js", "R-this-in-anonymous", "code")
    assert r["caller_symbol"] == "lib/reply.js#Reply.prototype.send", r
    assert (r["status"], r["callee_symbol"]) == ("RESOLVED_INTERNAL", "lib/reply.js#Reply.prototype.code"), r


@pytest.mark.parametrize("path,marker,callee,symbol,reason", [
    ("test/use.test.js", "R-prototype", "send", "lib/reply.js#Reply.prototype.send",
     "ts_js_constructed_prototype_member_call"),
    ("test/box.test.ts", "R-class", "open", "lib/box.ts#Box.open", "ts_js_constructed_receiver_call"),
])
def test_a_constructed_local_in_a_callback_resolves(calls, path, marker, callee, symbol, reason):
    r = _find(calls, path, marker, callee)
    assert (r["status"], r["callee_symbol"], r["reason"]) == ("RESOLVED_INTERNAL", symbol, reason), r


def test_a_reassigned_local_is_not_an_instance(calls):
    r = _find(calls, "test/use.test.js", "N-reassigned", "send")
    assert r["status"] != "RESOLVED_INTERNAL", r
