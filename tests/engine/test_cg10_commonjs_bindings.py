# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M11 (measured by tests/accuracy, express): engine patch 0128.

Three gaps kept classic CommonJS code out of the call graph. On expressjs/express every test file starts with
`var express = require('..')` and calls `express()` (678 call sites), and none of them resolved:
  1. `require("..")` / `require(".")`, and any directory import that names the repository root, resolved to no
     file (taken for a package name; the root gave no candidate);
  2. only `const x = require(..)` was a binding; `var` / `let` were not, even when never rebound;
  3. `exports = module.exports = fn` made the module's exports opaque.
Measured on express: resolved 304 -> 982, import edges 58 -> 154, and calls into npm packages (supertest) are
EXTERNAL instead of UNRESOLVED.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

TREE = {
    "package.json": json.dumps({"name": "demo", "main": "index.js"}),
    "index.js": "'use strict';\nmodule.exports = require('./lib/main');\n",
    "lib/main.js":
        "'use strict';\n"
        "exports = module.exports = create;\n\n"
        "function create() {\n  return helper();\n}\n\n"
        "function helper() {\n  return 1;\n}\n\n"
        "exports.helper = helper;\n",
    "test/dotdot.js":
        "var lib = require('..')\n  , sup = require('supertest');\n\n"
        "function t() {\n  sup(lib());\n}\n\nmodule.exports = t;\n",
    "test/slash.js": "var lib = require('../');\n\nfunction t() {\n  return lib();\n}\n\nmodule.exports = t;\n",
    "test/let.js": "let lib = require('../.');\n\nfunction t() {\n  return lib();\n}\n\nmodule.exports = t;\n",
    "test/deep/two.js": "var lib = require('../..');\n\nfunction t() {\n  return lib();\n}\n\nmodule.exports = t;\n",
    # 2026-12-11: express's file header "Module exports." (a comment) and a string naming `exports.` are no writes
    "test/support/utils.js":
        "/**\n * Module exports.\n * @public\n */\n\n"
        "exports.shouldHave = shouldHave;\n\n"
        "function shouldHave(h) {\n  return 'see exports.shouldHave ' + h;\n}\n",
    # 2026-12-11: express's lib shapes -- a `var` bound to a package call / a package member, an anonymous function export
    "lib/shapes.js":
        "var debug = require('debug')('demo:shapes');\n"
        "var path = require('node:path');\n"
        "var basename = path.basename;\n"
        "var compile = require('./compile').compile;\n"
        "function t() {\n"
        "  debug('x'); // S-package-call-value\n"
        "  basename('a/b'); // S-package-member-alias\n"
        "  return compile(1); // S-function-expression-export\n"
        "}\n\n"
        "module.exports = t;\n",
    # the module also READS its own export (express lib/utils.js: `fn = exports.wetag`) -- no write
    "lib/compile.js": "exports.compile = function (val) {\n  return val;\n};\n\n"
                      "exports.twice = function (v) {\n  var f = exports.compile;\n  return f(v) * 2;\n};\n",
    "test/uses_utils.js":
        "var utils = require('./support/utils');\n\nfunction t() {\n  return utils.shouldHave('x');\n}\n\nmodule.exports = t;\n",
    # the name is rebound: no longer provably the module
    "test/rebound.js":
        "var lib = require('..');\n\nlib = function () {};\n\nfunction t() {\n  return lib();\n}\n\nmodule.exports = t;\n",
}
CREATE = "lib/main.js#create"


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "commonjs-bindings"
    for rel, text in TREE.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg10-commonjs-bindings")
    b = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    _dg = b["call_graph"]["diagnostics"]          # every call site of each status (self-contained bundle)
    return b, {"rows": {"UNRESOLVED": _dg["unresolved"], "AMBIGUOUS": _dg["ambiguous"],
                     "EXTERNAL": _dg["external"]}}


def _callees(b, caller):
    return sorted(e["callee_symbol"] for e in b["call_graph"]["edges"] if e["caller_symbol"] == caller)


def _imports(b, src):
    return sorted(e["dst"] for e in b["edges"] if e["src"] == src)


@pytest.mark.parametrize("test_file", ["test/dotdot.js", "test/slash.js", "test/let.js", "test/deep/two.js"])
def test_a_directory_import_of_the_repository_root_is_an_edge(bundle, test_file):
    assert "index.js" in _imports(bundle[0], test_file)


@pytest.mark.parametrize("test_file", ["test/dotdot.js", "test/slash.js", "test/let.js", "test/deep/two.js"])
def test_calling_the_required_module_reaches_its_exported_function(bundle, test_file):
    # through index.js (`module.exports = require('./lib/main')`) to `exports = module.exports = create`
    assert _callees(bundle[0], f"{test_file}#t") == [CREATE]


def test_a_comment_or_string_mentioning_exports_does_not_hide_the_module_s_exports(bundle):
    assert _callees(bundle[0], "test/uses_utils.js#t") == ["test/support/utils.js#shouldHave"]


@pytest.mark.parametrize("marker, status, reason", [
    ("S-package-call-value", "EXTERNAL", "ts_js_external_call_result_value_call"),
    ("S-package-member-alias", "EXTERNAL", "ts_js_external_import_member_alias_call"),
])
def test_a_var_bound_to_a_package_call_or_member_is_outside_code(bundle, marker, status, reason):
    text = TREE["lib/shapes.js"]
    line = next(i for i, ln in enumerate(text.splitlines(), 1) if marker in ln)
    hits = [(st, r["reason"]) for st, rs in bundle[1]["rows"].items() for r in rs
            if r["caller_file"] == "lib/shapes.js" and r.get("line") == line]
    assert hits == [(status, reason)], hits


def test_an_anonymous_function_export_is_the_required_member(bundle):
    assert _callees(bundle[0], "lib/shapes.js#t") == ["lib/compile.js#exports.compile"]


def test_a_rebound_name_is_not_the_module(bundle):
    assert _callees(bundle[0], "test/rebound.js#t") == []


def test_a_required_npm_package_is_external(bundle):
    rows = [(st, r) for st, rs in bundle[1]["rows"].items() for r in rs
            if r["caller_file"] == "test/dotdot.js" and r["callee_name"] == "sup"]
    assert [st for st, _r in rows] == ["EXTERNAL"], rows


def test_the_run_stays_complete(bundle):
    assert bundle[0]["meta"]["analysis_health"] == "complete"
