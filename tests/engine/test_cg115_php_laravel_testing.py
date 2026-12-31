# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L2 for PHP: a repository test class that extends the Laravel framework's TestCase.

  * `$this->get(...)`, `actingAs` and the other names the framework's TestCase answers are the framework's;
  * a chain from the test class through those names to the response's assert* names (also through a repository helper with a declared
    return type, and through a variable holding the response) stays inside the framework;
  * a name the framework does not answer, or one the repository's own test class declares, breaks the chain;
  * nothing of this for a repository that does not declare Laravel.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

BASE = ("<?php\nnamespace Tests;\n\nuse Illuminate\Foundation\Testing\TestCase as BaseTestCase;\n\n"
        "abstract class TestCase extends BaseTestCase {\n"
        "    public function asEditor(): static { return $this; }\n"
        "    public function plain() {}\n"
        "    public function assertMine() {}\n"
        "    public function asViewer() { return $this->actingAs($this->who()); }\n"
        "    public function fluent() { $this->x = 1; return $this; }\n"
        "    public function branchy($a) { if ($a) { return $this; } return null; }\n"
        "    public function who() {}\n"
        "}\n")
TEST = (
    "<?php\nnamespace Tests;\n\n"
    "class PageTest extends TestCase {\n"
    "    public function testIt() {\n"
    "        $this->get('/x'); // T-verb\n"
    "        $this->get('/x')->assertSee('a'); // T-assert\n"
    "        $this->actingAs($u)->get('/x')->assertOk(); // T-acting\n"
    "        $this->asEditor()->get('/x')->assertRedirect('/y'); // T-helper\n"
    "        $resp = $this->get('/x'); // T-var\n"
    "        $resp->assertDontSee('z'); // T-var-assert\n"
    "        $this->get('/x')->nonsense(); // T-broken\n"
    "        $this->plain()->assertSee('a'); // T-declared-first\n"
    "        $this->get('/x')->assertMine(); // T-declared-later\n"
    "        $this->asViewer()->get('/x')->assertOk(); // T-inferred\n"
    "        $this->fluent()->get('/x')->assertOk(); // T-inferred-this\n"
    "        $this->branchy(1)->get('/x')->assertOk(); // T-not-inferred\n"
    "    }\n"
    "}\n"
)
FILES = {"tests/TestCase.php": BASE, "tests/PageTest.php": TEST}


def _run(tmp_path_factory, composer: str, job: str):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "tapp"
    for rel, text in {**FILES, "composer.json": composer}.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id=job)
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    return _run(tmp_path_factory, '{"require-dev": {"laravel/framework": "^13.0"}}', "cg115-laravel")


def _at(rows, marker, name=None):
    line = next(i for i, ln in enumerate(TEST.splitlines(), 1) if marker in ln)
    return [r for r in rows if r.get("line") == line and r.get("caller_file") == "tests/PageTest.php"
            and (name is None or r.get("callee_name") == name)]


def _reasons(rows, marker, name):
    return {r.get("reason") for r in _at(rows, marker, name)}


@pytest.mark.parametrize("marker,name", [("T-verb", "get"), ("T-acting", "actingAs"), ("T-acting", "get")])
def test_a_name_the_frameworks_test_case_answers_is_the_frameworks(rows, marker, name):
    assert _reasons(rows, marker, name) & {"php_framework_inherited_call", "php_framework_family_call"}, _at(rows, marker)


@pytest.mark.parametrize("marker,name", [("T-assert", "assertSee"), ("T-acting", "assertOk"), ("T-helper", "assertRedirect"),
                                         ("T-var-assert", "assertDontSee")])
def test_a_chain_to_the_responses_assertions_stays_inside_the_framework(rows, marker, name):
    assert "php_framework_family_call" in _reasons(rows, marker, name), _at(rows, marker)


@pytest.mark.parametrize("marker,name", [("T-broken", "nonsense"), ("T-declared-first", "assertSee"), ("T-declared-later", "assertMine")])
def test_a_link_outside_the_family_or_declared_by_the_repository_breaks_the_chain(rows, marker, name):
    assert "php_framework_family_call" not in _reasons(rows, marker, name), _at(rows, marker)


def test_a_repository_that_does_not_declare_laravel_is_not_taken(tmp_path_factory):
    rows = _run(tmp_path_factory, '{"require": {"monolog/monolog": "^3.0"}}', "cg115-nolaravel")
    for marker, name in (("T-assert", "assertSee"), ("T-helper", "assertRedirect"), ("T-verb", "get")):
        assert not _reasons(rows, marker, name) & {"php_framework_family_call", "php_framework_inherited_call"}, (marker, _at(rows, marker))


@pytest.mark.parametrize("marker", ["T-inferred", "T-inferred-this"])
def test_a_helper_without_a_declared_return_type_that_returns_the_test_case_keeps_the_chain(rows, marker):
    assert _reasons(rows, marker, "get") & {"php_framework_inherited_call", "php_framework_family_call"}, _at(rows, marker)
    assert "php_framework_family_call" in _reasons(rows, marker, "assertOk"), _at(rows, marker)


def test_a_helper_whose_returns_differ_is_not_inferred(rows):
    hits = _reasons(rows, "T-not-inferred", "assertOk")
    assert not hits & {"php_framework_inherited_call", "php_framework_family_call"}, _at(rows, "T-not-inferred")
