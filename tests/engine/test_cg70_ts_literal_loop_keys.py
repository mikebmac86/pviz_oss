# SPDX-License-Identifier: AGPL-3.0-only
"""TS: a computed-key write whose key runs over a literal list names its properties (M13: "a narrower
dynamic-names switch").

    for (const m of ["get", "post"]) app[m] = function () {..};       ["put", "patch"].forEach((m) => { app[m] = .. })

Patch 0108 makes a call on an unknown receiver whose method name no file of the repository declares EXTERNAL
(`list.push(x)`), but only while every property name is readable: one file that stores a function under an
unreadable name turns the rule off for the whole repository. A key that is the variable of a loop over a literal
array (or a literal object's keys), or the parameter of a literal array's forEach / map callback, is readable:
its values are names the repository declares, and the rule stays on. A key that is a parameter is not.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
READABLE = {
    "package.json": '{"name": "a", "version": "1.0.0"}\n',
    "src/app.js": """\
const app = {};
for (const m of ["get", "post"]) {
  app[m] = function (path) { return path; };
}
["put", "patch"].forEach((m) => {
  app[m] = function (path) { return path; };
});
module.exports = app;
""",
    "src/main.js": """\
const app = require("./app");

function run(list, client) {
  list.push(1); // UNDECLARED
  client.get("/x"); // DECLARED-BY-LOOP
}
module.exports = { run };
""",
}
UNREADABLE = {
    "package.json": '{"name": "b", "version": "1.0.0"}\n',
    "src/app.js": """\
function install(app, name) {
  app[name] = function (path) { return path; };
}
module.exports = install;
""",
    "src/main.js": """\
function run(list) {
  list.push(1); // UNDECLARED
}
module.exports = { run };
""",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


def _analyze(tmp_path_factory, files, name):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp(name)
    root = tmp / "repo"
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id=name)
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]

    def find(marker):
        line = next(i for i, ln in enumerate(files["src/main.js"].splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == "src/main.js" and r.get("line") == line]
        assert len(hits) == 1, (marker, hits)
        return hits[0]
    return find


@pytest.fixture(scope="module")
def readable(tmp_path_factory):
    return _analyze(tmp_path_factory, READABLE, "cg70-readable")


@pytest.fixture(scope="module")
def unreadable(tmp_path_factory):
    return _analyze(tmp_path_factory, UNREADABLE, "cg70-unreadable")


def test_keys_from_literal_lists_keep_the_rule_on(readable):
    r = readable("UNDECLARED")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "ts_js_method_not_declared_in_repository"), r
    # `get` is a name the loop declares: never claimed external
    assert readable("DECLARED-BY-LOOP")["status"] != "EXTERNAL"


def test_an_unreadable_key_still_turns_the_rule_off(unreadable):
    assert unreadable("UNDECLARED")["status"] != "EXTERNAL"
