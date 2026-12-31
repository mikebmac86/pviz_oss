# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L1 -> L4 for Ruby: a call or chain rooted at a constant that is a locked gem's namespace, and that no class of the
repository owns (or that the repository only reopens as a namespace: `module Rails; module ConsoleMethods`), is the gem's.

The gem is known from the repository's Gemfile / lock by Ruby's naming convention (`SolidQueue` <- solid_queue) and a small table (the
Rails family). A constant no gem accounts for, a class of the repository itself, and a repository without a Gemfile keep the older
answer (the repository may define a constant in a file the analyzer does not parse).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

CODE = (
    "module Rails\n  module ConsoleMethods\n    def hi; end\n  end\nend\n\n"
    "class Story\n  def self.mine; end\nend\n\n"
    "class Job\n"
    "  def run\n"
    "    SolidQueue::Queue.find_by_name('x') # G-solid\n"
    "    Rails.application.config # G-rails\n"
    "    Story.mine # R-own\n"
    "    UnknownLib.go # U-unknown\n"
    "  end\n"
    "end\n"
)
GEMFILE = "source 'https://rubygems.org'\ngem 'rails'\ngem 'solid_queue'\n"


def _rows(tmp_path_factory, gemfile):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rbapp"
    repo.mkdir()
    (repo / "app.rb").write_text(CODE, encoding="utf-8")
    if gemfile is not None:
        (repo / "Gemfile").write_text(gemfile, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg101-ruby")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _at(rows, marker):
    line = next(i for i, ln in enumerate(CODE.splitlines(), 1) if marker in ln)
    return [r for r in rows if r.get("line") == line]


@pytest.fixture(scope="module")
def with_gems(tmp_path_factory):
    return _rows(tmp_path_factory, GEMFILE)


@pytest.fixture(scope="module")
def without_gemfile(tmp_path_factory):
    return _rows(tmp_path_factory, None)


def _is_gem(r):
    return (r["status"], r.get("reason")) == ("EXTERNAL", "ruby_gem_constant_call")


def test_a_chain_rooted_at_a_locked_gems_constant_is_external(with_gems):
    assert any(_is_gem(r) for r in _at(with_gems, "G-solid")), _at(with_gems, "G-solid")


def test_a_reopened_gem_namespace_is_still_the_gems(with_gems):
    assert any(_is_gem(r) for r in _at(with_gems, "G-rails")), _at(with_gems, "G-rails")


def test_the_repositorys_own_class_is_not_taken(with_gems):
    assert not any(_is_gem(r) for r in _at(with_gems, "R-own")), _at(with_gems, "R-own")


def test_a_constant_no_gem_accounts_for_is_not_taken(with_gems):
    assert not any(_is_gem(r) for r in _at(with_gems, "U-unknown")), _at(with_gems, "U-unknown")


def test_without_a_gemfile_nothing_is_taken_from_a_gem(without_gemfile):
    assert not any(_is_gem(r) for r in _at(without_gemfile, "G-solid") + _at(without_gemfile, "G-rails"))
