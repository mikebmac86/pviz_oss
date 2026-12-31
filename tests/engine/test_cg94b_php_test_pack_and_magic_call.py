# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L2 / L4 for PHP (Monolog's tests: PHPUnit mock chains and `TestHandler`'s `hasXRecords`).

  * a test class (a base outside the repository) calling a name PHPUnit's API declares and no class of the repository
    does is EXTERNAL, even when a `__call` exists elsewhere in the repository (that switches the undeclared-name rule
    off repo-wide);
  * a typed receiver whose class declares `__call` and not the called method reaches `__call`.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

MAGIC = (
    "<?php\nnamespace App;\n\n"
    "class Magic {\n"
    "    public function __call($name, $args) { return null; }\n"
    "    public function real() {}\n"
    "}\n"
)
USE = (
    "<?php\nnamespace App;\n\n"
    "use PHPUnit\\Framework\\TestCase;\n\n"
    "class Plain { public function with($x) { return $this; } }\n\n"
    "class UseTest extends TestCase {\n"
    "    public function testIt(Magic $m, Plain $p, $unknown) {\n"
    "        $unknown->expects($this->once())->method('a')->willReturn(1); // E-chain\n"
    "        $unknown->frobnicate(); // O-undeclared-with-magic\n"
    "        $unknown->with(1); // O-declared\n"
    "        $m->hasThing(); // M-magic\n"
    "        $m->real(); // R-real\n"
    "    }\n"
    "}\n\n"
    "class NotATest {\n"
    "    public function go($unknown) {\n"
    "        $unknown->expects(1); // N-not-a-test\n"
    "    }\n"
    "}\n"
)


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "phpapp"
    for rel, text in {"src/Magic.php": MAGIC, "tests/UseTest.php": USE, "composer.json": "{}"}.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg94b-php")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _find(rows, marker, callee):
    line = next(i for i, ln in enumerate(USE.splitlines(), 1) if marker in ln)
    hits = [r for r in rows if r.get("line") == line and str(r.get("callee_name") or r.get("callee_symbol", "")).endswith(callee)]
    assert len(hits) == 1, (marker, callee, [r for r in rows if r.get("line") == line])
    return hits[0]


def test_mock_chain_names_in_a_test_class_are_external_despite_a_call_method_elsewhere(rows):
    for callee in ("expects", "method", "willReturn"):
        r = _find(rows, "E-chain", callee)
        assert (r["status"], r["reason"]) == ("EXTERNAL", "php_test_framework_api_call"), r


def test_an_undeclared_name_outside_the_pack_stays_open_while_a_call_method_exists(rows):
    assert _find(rows, "O-undeclared-with-magic", "frobnicate")["status"] != "EXTERNAL"


def test_a_name_the_repository_declares_is_not_taken_from_the_pack(rows):
    assert _find(rows, "O-declared", "with")["reason"] != "php_test_framework_api_call"


def test_a_class_that_is_not_a_test_never_takes_the_pack(rows):
    assert _find(rows, "N-not-a-test", "expects")["reason"] != "php_test_framework_api_call"


def test_an_undeclared_method_on_a_typed_receiver_reaches_its_call_method(rows):
    r = _find(rows, "M-magic", "__call")
    assert r["status"] == "RESOLVED_INTERNAL"
    assert _find(rows, "R-real", "real")["status"] == "RESOLVED_INTERNAL"
