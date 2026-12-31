# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L2 for TS/JS: a call chain rooted at a call of a library the pack lists (supertest's
`request(app).get(u).set(h).expect(200)`, the web platform's `fetch(u)` then `res.json()`) is the library's, even though the
repository declares methods of the same names (Express: `get`, `set`, `send`; Fastify: `json`). A repository object reached the
same way, or a chain with a link the pack does not name, keeps the older answer.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

LIB = (
    "function App() {}\n"
    "App.prototype.get = function (p) { return this }\n"
    "App.prototype.set = function (k, v) { return this }\n"
    "App.prototype.expect = function (n) { return this }\n"
    "App.prototype.json = function () { return this }\n"
    "module.exports = App\n"
)
TEST = (
    "const request = require('supertest')\n"
    "const App = require('../lib/app')\n"
    "const app = new App()\n\n"
    "function check(other) {\n"
    "  request(app).get('/x').set('A', 'b').expect(200) // E-chain\n"
    "  other(app).get('/y').set('A', 'b').expect(200) // N-not-library\n"
    "}\n\n"
    "async function run() {\n"
    "  const res = await fetch('http://localhost/')\n"
    "  return res.json() // E-fetch\n"
    "}\n"
)


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "jsapp"
    files = {"package.json": json.dumps({"name": "x", "devDependencies": {"supertest": "*"}}),
             "lib/app.js": LIB, "test/app.test.js": TEST}
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg97-js")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _find(rows, marker, callee):
    line = next(i for i, ln in enumerate(TEST.splitlines(), 1) if marker in ln)
    hits = [r for r in rows if r.get("line") == line and str(r.get("callee_name") or r.get("callee_symbol", "")).endswith(callee)]
    assert len(hits) == 1, (marker, callee, [r for r in rows if r.get("line") == line])
    return hits[0]


def _is_pack(r):
    return (r["status"], r.get("reason")) == ("EXTERNAL", "ts_js_library_chain_api_call")


def test_a_supertest_chain_is_external_though_the_repository_declares_get_set_and_expect(rows):
    for callee in ("get", "set", "expect"):
        assert _is_pack(_find(rows, "E-chain", callee)), (callee, _find(rows, "E-chain", callee))


def test_a_fetch_result_member_is_external_though_the_repository_declares_json(rows):
    r = _find(rows, "E-fetch", "json")
    fetch_row = [(x["status"], x.get("reason")) for x in rows if x.get("callee_name") == "fetch"]
    assert _is_pack(r), (r["status"], r.get("reason"), r.get("receiver"), fetch_row)


def test_a_chain_rooted_at_something_else_is_not_taken(rows):
    for callee in ("get", "set", "expect"):
        assert not _is_pack(_find(rows, "N-not-library", callee))
