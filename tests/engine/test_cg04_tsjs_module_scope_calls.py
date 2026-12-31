# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M1 (measured by tests/accuracy): engine patch 0122.

The TS/JS call extractor dropped every call that had no durable enclosing callable: module-scope statements and
the identity-less callbacks in them. That is almost all of a mocha / jest / vitest test file
(`describe(.., function () { it(.., function () { .. }) })`) and of Express-style wiring
(`app.get('/', function (req, res) { .. })`). On expressjs/express the source has about 1,159 `it(` calls and 7
were recorded; 630 call sites in all, 11,832 with this patch. `call_sites_total` counts recorded sites, so the
loss was invisible in a bundle. Such a call now belongs to the file's synthetic caller `<file>`, as in Python.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

TREE = {
    "lib/math.js": "function add(a, b) { return a + b; }\nmodule.exports = { add: add };\n",
    "test/math.test.js":
        "const { add } = require('../lib/math');\n"
        "function check(x) { return x; }\n"
        "describe('add', function () {\n"
        "  it('adds', function () {\n"
        "    check(add(1, 2));\n"
        "  });\n"
        "});\n",
    "src/util.ts": "export function fmt(n: number): string { return String(n); }\n",
    "src/main.ts":
        "import { fmt } from './util';\n"
        "const banner = fmt(1);\n"                      # module-scope statement
        "[1, 2].forEach((n) => { fmt(n); });\n"         # identity-less callback at module scope
        "export function run(): string { return fmt(2); }\n",
}


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "tsjs-module-scope"
    for rel, text in TREE.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg04-tsjs-module-scope")
    b = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    _dg = b["call_graph"]["diagnostics"]          # every call site of each status (self-contained bundle)
    return b, {"rows": {"UNRESOLVED": _dg["unresolved"], "AMBIGUOUS": _dg["ambiguous"],
                     "EXTERNAL": _dg["external"]}}


def _edges(b):
    return {(e["caller_symbol"], e["callee_symbol"]): e for e in b["call_graph"]["edges"]}


def test_calls_in_test_callbacks_belong_to_the_file_caller(bundle):
    edges = _edges(bundle[0])
    assert ("test/math.test.js#<file>", "lib/math.js#add") in edges           # inside describe -> it
    assert ("test/math.test.js#<file>", "test/math.test.js#check") in edges   # same-file helper


def test_module_scope_statements_and_callbacks_are_recorded(bundle):
    e = _edges(bundle[0])[("src/main.ts#<file>", "src/util.ts#fmt")]
    assert e["call_site_count"] == 2 and sorted(e["lines"]) == [2, 3]


def test_a_call_inside_a_named_function_keeps_its_caller(bundle):
    edges = _edges(bundle[0])
    assert ("src/main.ts#run", "src/util.ts#fmt") in edges
    assert edges[("src/main.ts#run", "src/util.ts#fmt")]["call_site_count"] == 1


def test_unresolved_module_scope_calls_are_in_the_diagnostics(bundle):
    b, diag = bundle
    rows = [r for rs in diag["rows"].values() for r in rs if r["caller_file"] == "test/math.test.js"]
    names = sorted(r["callee_name"] for r in rows)
    assert "describe" in names and "it" in names and "require" in names       # used to be absent altogether
    assert all(r["caller_symbol"] == "test/math.test.js#<file>" for r in rows)
    total = b["call_graph"]["summary"]["by_language"]["typescript_javascript"]["call_sites_total"]
    assert total == 10            # every call of the four files; 4 before the patch (run's fmt and three others)


def test_the_run_stays_complete(bundle):
    assert bundle[0]["meta"]["analysis_health"] == "complete"
