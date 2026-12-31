# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L4 for PHP: a bare function call whose name no file of the repository declares (`trans`, `env`, `redirect`, `view` --
Laravel's helpers; PHP's own and extension functions) can only reach the runtime or a library: EXTERNAL. A function the repository declares
resolves to it; a dynamic call (`$f()`) is not taken.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

HELPERS = "<?php\nnamespace App;\n\nfunction mine($x) { return $x; }\n"
USE = (
    "<?php\nnamespace App;\n\n"
    "class Use1 {\n"
    "    public function redirect($to) {}\n\n"
    "    public function go($f) {\n"
    "        redirect('/x'); // F-method-named\n"
    "        trans('a.b'); // F-undeclared\n"
    "        mine(1); // F-own\n"
    "        $f(1); // F-dynamic\n"
    "    }\n"
    "}\n"
)


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "phpapp"
    for rel, text in {"src/helpers.php": HELPERS, "src/Use1.php": USE, "composer.json": "{}"}.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg106-php")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _at(rows, marker):
    line = next(i for i, ln in enumerate(USE.splitlines(), 1) if marker in ln)
    return [r for r in rows if r.get("line") == line and r.get("caller_file") == "src/Use1.php"]


def test_a_function_no_file_declares_is_external(rows):
    hits = _at(rows, "F-undeclared")
    assert any(r["status"] == "EXTERNAL" and r.get("reason") == "php_function_not_declared_in_repository" for r in hits), hits


def test_a_function_the_repository_declares_is_not_taken(rows):
    assert not any(r.get("reason") == "php_function_not_declared_in_repository" for r in _at(rows, "F-own"))


def test_a_dynamic_call_is_not_taken(rows):
    assert not any(r.get("reason") == "php_function_not_declared_in_repository" for r in _at(rows, "F-dynamic"))


def test_a_method_of_the_same_name_does_not_make_a_bare_function_call_internal(rows):
    """A bare `redirect(..)` cannot reach a method `redirect` of a class: it is still a function no file declares."""
    hits = _at(rows, "F-method-named")
    assert any(r["status"] == "EXTERNAL" and r.get("reason") == "php_function_not_declared_in_repository" for r in hits), hits
