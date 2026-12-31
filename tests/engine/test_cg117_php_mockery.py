# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L2 for PHP test code: Mockery and asserthtml (packs/phpunit_api.json `libraries`, built from mockery/mockery and
ssddanbrown/asserthtml).

  * in a test class, `$mock->shouldReceive('x')->once()->andReturn(1)`: names Mockery's API declares and no class of the repository does are
    EXTERNAL, even with a `__call` elsewhere in the repository (which switches the undeclared-name rule off);
  * only in a repository that declares mockery/mockery; a name the repository declares is never taken.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

MAGIC = "<?php\nnamespace App;\n\nclass Magic {\n    public function __call($name, $args) { return null; }\n    public function times() {}\n}\n"
TEST = (
    "<?php\nnamespace Tests;\n\nuse PHPUnit\\Framework\\TestCase;\n\n"
    "class MockTest extends TestCase {\n"
    "    public function testIt() {\n"
    "        $m = \\Mockery::mock('Foo');\n"
    "        $m->shouldReceive('x')->once()->andReturn(1); // K-mock\n"
    "        $m->shouldReceive('y')->times(2); // K-declared\n"
    "        $this->withHtml($m)->assertElementContains('a', 'b'); // H-html\n"
    "    }\n"
    "}\n"
)


def _run(tmp_path_factory, composer: str, job: str):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "mapp"
    for rel, text in {"src/Magic.php": MAGIC, "tests/MockTest.php": TEST, "composer.json": composer}.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id=job)
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    return [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]


def _reasons(rows, marker, name):
    line = next(i for i, ln in enumerate(TEST.splitlines(), 1) if marker in ln)
    return {r.get("reason") for r in rows if r.get("line") == line and r.get("callee_name") == name}


@pytest.fixture(scope="module")
def with_mockery(tmp_path_factory):
    return _run(tmp_path_factory, '{"require-dev": {"phpunit/phpunit": "^12.0", "mockery/mockery": "^1.6", "ssddanbrown/asserthtml": "^3.1"}}',
                "cg117-mockery")


def test_asserthtml_names_in_a_test_class_are_external(with_mockery):
    # `$this->withHtml(..)` is the test class's external base's (the TestsHtml trait); what it returns answers assertElementContains
    assert "php_test_framework_api_call" in _reasons(with_mockery, "H-html", "assertElementContains")


@pytest.mark.parametrize("name", ["shouldReceive", "once", "andReturn"])
def test_mockery_names_in_a_test_class_are_external(with_mockery, name):
    assert "php_test_framework_api_call" in _reasons(with_mockery, "K-mock", name), name


def test_a_name_the_repository_declares_is_not_taken(with_mockery):
    assert "php_test_framework_api_call" not in _reasons(with_mockery, "K-declared", "times")


def test_mockery_names_need_a_repository_that_declares_mockery(tmp_path_factory):
    rows = _run(tmp_path_factory, '{"require-dev": {"phpunit/phpunit": "^12.0"}}', "cg117-phpunit-only")
    for marker, name in (("K-mock", "shouldReceive"), ("K-mock", "andReturn"), ("H-html", "assertElementContains")):
        assert "php_test_framework_api_call" not in _reasons(rows, marker, name), name
