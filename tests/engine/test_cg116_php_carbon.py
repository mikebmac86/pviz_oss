# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L2 for PHP: Carbon dates (packs/laravel_api.json `self_api` and the `date` family, built from nesbot/carbon).

  * `Carbon::now()->subDays(3)->toDateTimeString()`: a chain that starts on Carbon (a static factory, a typed parameter) keeps the class through
    the methods Carbon documents to return the object itself, so every call of it is Carbon's;
  * a name Carbon does not return itself from breaks the chain;
  * Laravel's `now()` / `today()` helpers start a date chain in a Laravel repository;
  * a repository that declares neither Laravel nor nesbot/carbon is not taken; one that declares only nesbot/carbon gets the Carbon chains,
    not Laravel's helpers.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

CODE = (
    "<?php\nnamespace App;\n\nuse Carbon\\Carbon;\n\n"
    "class Clock {\n"
    "    public function a(Carbon $d) {\n"
    "        Carbon::now()->subDays(3)->toDateTimeString(); // D-static\n"
    "        Carbon::createFromTimestampUTC(5)->toISOString(); // D-factory\n"
    "        $d->startOfDay()->addDays(2)->toDateString(); // D-typed\n"
    "        Carbon::now()->bogusThing()->format('Y'); // D-broken\n"
    "        now()->subDays(1)->toDateString(); // D-helper\n"
    "    }\n\n"
    "    public function format() {}\n"
    "}\n"
)


def _run(tmp_path_factory, composer: str, job: str):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "capp"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "Clock.php").write_text(CODE, encoding="utf-8")
    (repo / "composer.json").write_text(composer, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id=job)
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _reasons(rows, marker, name):
    line = next(i for i, ln in enumerate(CODE.splitlines(), 1) if marker in ln)
    return {r.get("reason") for r in rows if r.get("line") == line and r.get("callee_name") == name}


@pytest.fixture(scope="module")
def laravel(tmp_path_factory):
    return _run(tmp_path_factory, '{"require": {"laravel/framework": "^13.0"}}', "cg116-laravel")


@pytest.fixture(scope="module")
def carbon_only(tmp_path_factory):
    return _run(tmp_path_factory, '{"require": {"nesbot/carbon": "^3.0"}}', "cg116-carbon")


CHAINS = [("D-static", "subDays"), ("D-static", "toDateTimeString"), ("D-factory", "toISOString"), ("D-typed", "addDays"),
          ("D-typed", "toDateString")]


@pytest.mark.parametrize("marker,name", CHAINS)
def test_a_carbon_chain_is_carbons(laravel, carbon_only, marker, name):
    for rows in (laravel, carbon_only):
        assert "php_chain_external_type" in _reasons(rows, marker, name), (marker, name)


def test_a_name_carbon_does_not_return_itself_from_breaks_the_chain(laravel):
    assert "php_chain_external_type" not in _reasons(laravel, "D-broken", "format")


def test_laravels_now_helper_starts_a_date_chain_only_in_a_laravel_repository(laravel, carbon_only):
    assert "php_framework_family_call" in _reasons(laravel, "D-helper", "toDateString")
    assert "php_framework_family_call" not in _reasons(carbon_only, "D-helper", "toDateString")


def test_a_repository_that_declares_neither_is_not_taken(tmp_path_factory):
    rows = _run(tmp_path_factory, '{"require": {"monolog/monolog": "^3.0"}}', "cg116-none")
    for marker, name in (("D-static", "toDateTimeString"), ("D-typed", "toDateString")):
        assert "php_chain_external_type" not in _reasons(rows, marker, name), (marker, name)
