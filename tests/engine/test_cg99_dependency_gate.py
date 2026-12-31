# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L1 -> L2: a signature pack speaks only for a repository that declares the library.

PHPUnit's API, RSpec's DSL and supertest's chain members are taken from the packs only when the repository's manifests / locks
(dependency_map) name the library. A repository with manifests of that ecosystem that do not name it keeps the older answer; a
repository with NO manifest of the ecosystem cannot be judged and keeps the pack (the answer before the pack existed is the
only thing that can be lost by that).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

PHP_TEST = (
    "<?php\nnamespace App;\n\nuse PHPUnit\\Framework\\TestCase;\n\n"
    "class UseTest extends TestCase {\n"
    "    public function testIt($unknown) {\n"
    "        $unknown->expects($this->once())->method('a'); // P-line\n"
    "    }\n"
    "}\n"
)
RB_SPEC = (
    "RSpec.describe Object do # R-line\n"
    "  it 'works' do\n"
    "    expect(1).to eq(1)\n"
    "  end\n"
    "end\n"
)
JS_TEST = (
    "const request = require('supertest')\n"
    "const app = {}\n\n"
    "function check() {\n"
    "  request(app).get('/x').set('A', 'b').expect(200) // J-line\n"
    "}\n"
)
JS_LIB = (  # the repository declares methods of the same names, which is what makes the pack matter
    "function App() {}\n"
    "App.prototype.get = function (p) { return this }\n"
    "App.prototype.set = function (k, v) { return this }\n"
    "App.prototype.expect = function (n) { return this }\n"
    "module.exports = App\n"
)
GEMFILE_RSPEC = "source 'https://rubygems.org'\ngem 'rspec'\n"
GEMFILE_OTHER = "source 'https://rubygems.org'\ngem 'rake'\n"


def _run(tmp_path_factory, name, files):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / name
    repo.mkdir()
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id=f"cg99-{name}")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    return [r for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]


def _reasons(rows, text, marker):
    line = next(i for i, ln in enumerate(text.splitlines(), 1) if marker in ln)
    return {r["callee_name"]: r.get("reason") for r in rows if r.get("line") == line}


@pytest.mark.parametrize("manifest,expect_pack", [
    ('{"require-dev": {"phpunit/phpunit": "^10"}}', True),
    ('{"require": {"monolog/monolog": "^3"}}', False),
    (None, True),  # no composer manifest: cannot be judged
])
def test_phpunit_pack_needs_phpunit(tmp_path_factory, manifest, expect_pack):
    files = {"tests/UseTest.php": PHP_TEST}
    if manifest is not None:
        files["composer.json"] = manifest
    rows = _run(tmp_path_factory, "php", files)
    got = _reasons(rows, PHP_TEST, "P-line").get("expects") == "php_test_framework_api_call"
    assert got is expect_pack, _reasons(rows, PHP_TEST, "P-line")


@pytest.mark.parametrize("gemfile,expect_pack", [(GEMFILE_RSPEC, True), (GEMFILE_OTHER, False), (None, True)])
def test_rspec_pack_needs_rspec(tmp_path_factory, gemfile, expect_pack):
    files = {"spec/a_spec.rb": RB_SPEC}
    if gemfile is not None:
        files["Gemfile"] = gemfile
    rows = _run(tmp_path_factory, "rb", files)
    got = _reasons(rows, RB_SPEC, "R-line").get("describe") == "ruby_test_framework_api_call"
    assert got is expect_pack, _reasons(rows, RB_SPEC, "R-line")


@pytest.mark.parametrize("manifest,expect_pack", [
    ('{"name": "x", "devDependencies": {"supertest": "*"}}', True),
    ('{"name": "x", "devDependencies": {"mocha": "*"}}', False),
    (None, True),
])
def test_supertest_pack_needs_supertest(tmp_path_factory, manifest, expect_pack):
    files = {"test/a.test.js": JS_TEST, "lib/app.js": JS_LIB}
    if manifest is not None:
        files["package.json"] = manifest
    rows = _run(tmp_path_factory, "js", files)
    got = _reasons(rows, JS_TEST, "J-line").get("expect") == "ts_js_library_chain_api_call"
    assert got is expect_pack, (_reasons(rows, JS_TEST, "J-line"), [(r["callee_name"], r["line"], r.get("reason")) for r in rows])
