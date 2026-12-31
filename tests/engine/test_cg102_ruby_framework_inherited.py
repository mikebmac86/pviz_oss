# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L2 -> L4 for Ruby on Rails: a class whose superclass chain ends in `ActiveRecord::Base` (through the repository's
own `ApplicationRecord`) answers the names the framework defines (`where`, `first`, `find_by`, ..): a call or chain on it with such a name,
that nothing of the repository's chain declares, is the framework's. The pack needs the repository to declare activerecord / rails.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

CODE = (
    "class ApplicationRecord < ActiveRecord::Base\n  self.abstract_class = true\nend\n\n"
    "class Story < ApplicationRecord\n  def self.mine\n    where(a: 1)\n  end\n\n  def self.where_mine; end\nend\n\n"
    "class Plain\n  def self.where; end\nend\n\n"
    "class Job\n"
    "  def run\n"
    "    Story.where(a: 1).first # A-where\n"
    "    Story.mine # A-own\n"
    "    Story.frobnicate # A-unknown\n"
    "    Plain.where # P-own\n"
    "  end\n"
    "end\n"
)
GEMFILE = "source 'https://rubygems.org'\ngem 'rails'\n"


def _rows(tmp_path_factory, gemfile):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rbapp"
    repo.mkdir()
    (repo / "app.rb").write_text(CODE, encoding="utf-8")
    if gemfile is not None:
        (repo / "Gemfile").write_text(gemfile, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg102-ruby")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _at(rows, marker, callee=None):
    line = next(i for i, ln in enumerate(CODE.splitlines(), 1) if marker in ln)
    return [r for r in rows if r.get("line") == line and (callee is None or str(r.get("callee_name") or "").endswith(callee))]


def _fw(r):
    return (r["status"], r.get("reason")) == ("EXTERNAL", "ruby_framework_inherited_call")


@pytest.fixture(scope="module")
def rails(tmp_path_factory):
    return _rows(tmp_path_factory, GEMFILE)


@pytest.fixture(scope="module")
def other_gems(tmp_path_factory):
    return _rows(tmp_path_factory, "source 'https://rubygems.org'\ngem 'sinatra'\n")


def test_an_inherited_framework_name_on_a_model_is_the_frameworks(rails):
    assert any(_fw(r) for r in _at(rails, "A-where", "where")), _at(rails, "A-where")
    assert any(_fw(r) for r in _at(rails, "A-where", "first")), _at(rails, "A-where")


def test_a_name_the_model_declares_is_not_taken(rails):
    assert not any(_fw(r) for r in _at(rails, "A-own", "mine")), _at(rails, "A-own")


def test_a_name_the_framework_does_not_define_is_not_taken(rails):
    assert not any(_fw(r) for r in _at(rails, "A-unknown", "frobnicate") if r.get("reason") == "ruby_framework_inherited_call")


def test_a_class_outside_the_framework_chain_is_not_taken(rails):
    assert not any(_fw(r) for r in _at(rails, "P-own"))


def test_without_the_gem_nothing_is_taken(other_gems):
    assert not any(_fw(r) for r in _at(other_gems, "A-where"))
