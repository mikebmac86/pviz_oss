# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L4 for Ruby on Rails: a local or instance variable that every write of a method binds to one ActiveRecord finder
(`story = Story.find(id)`, `@story = Story.first`) holds a record of that class, wherever it is used afterwards in the method (a
condition, an argument, a block). A repository method of the class resolves to it; a name the framework root defines is the framework's;
anything else stays open. A parameter, a name written with different producers, or one written in a block is not typed.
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
    "class Story < ApplicationRecord\n  def bump; end\nend\n\n"
    "class Other\n  def self.thing; end\nend\n\n"
    "class Ctl\n"
    "  def show(id)\n"
    "    story = Story.find(id)\n"
    "    story.bump # T-own\n"
    "    story.save # T-ar\n"
    "    story.frobnicate # T-unknown\n"
    "    if story.valid? # T-cond\n"
    "      puts 1\n"
    "    end\n"
    "    @story = Story.first\n"
    "    @story.destroy # T-ivar\n"
    "    [1].each { |x| story.touch(x) } # T-block\n"
    "  end\n\n"
    "  def other(story)\n"
    "    story.save # T-param\n"
    "  end\n\n"
    "  def chained\n"
    "    c = Story.where(id: 1).order(:id).first\n"
    "    c.save # T-chain\n"
    "    Story.where(id: 2).each { |st| st.touch } # T-element\n"
    "    Story.find_each { |st2| st2.bump } # T-element-own\n"
    "    Story.where(id: 3).each { |st3| st3 = 1; st3.touch } # T-element-rewritten\n"
    "    Story.custom_scope.each { |st4| st4.touch } # T-element-unknown-chain\n"
    "  end\n\n"
    "  def twice\n"
    "    s = Story.find(1)\n"
    "    s = Other.thing\n"
    "    s.save # T-reassigned\n"
    "  end\n"
    "end\n\n"
    "class Ctl2\n"
    "  def load\n"
    "    @story2 = Story.find(1)\n"
    "  end\n\n"
    "  def show\n"
    "    @story2.bump # T-ivar-class\n"
    "    @story2.save # T-ivar-class-ar\n"
    "  end\n\n"
    "  def other\n"
    "    @mixed = Story.find(2)\n"
    "  end\n\n"
    "  def other2\n"
    "    @mixed = Other.thing\n"
    "  end\n\n"
    "  def use\n"
    "    @mixed.save # T-ivar-mixed\n"
    "  end\n"
    "end\n\n"
    "class Ctl3\n"
    "  def find_story\n"
    "    s = Story.where(id: 1).first\n"
    "    return nil unless s\n"
    "    s\n"
    "  end\n\n"
    "  def show\n"
    "    @s3 = find_story\n"
    "    @s3.bump # T-return-ivar\n"
    "    @s3.save # T-return-ivar-ar\n"
    "  end\n\n"
    "  def local\n"
    "    t = find_story\n"
    "    t.save # T-return-local\n"
    "  end\n\n"
    "  def made\n"
    "    m = Story.new\n"
    "    m.save # T-new-ar\n"
    "  end\n"
    "end\n\n"
    "class BaseCtl\n"
    "  def before\n"
    "    @owner = Story.where(id: 1).first\n"
    "    @owner ||= Story.find(2)\n"
    "  end\n"
    "end\n\n"
    "module Finder\n"
    "  def find_it\n"
    "    r = Story.find_by(id: 1)\n"
    "    r ||= Story.find(2)\n"
    "    r\n"
    "  end\n\n"
    "  def load!\n"
    "    @loaded = find_it\n"
    "  end\n"
    "end\n\n"
    "class UsesFinder\n"
    "  include Finder\n\n"
    "  def act\n"
    "    @loaded.bump # T-concern-ivar\n"
    "    @loaded.save # T-concern-ivar-ar\n"
    "  end\n"
    "end\n\n"
    "module Auth\n"
    "  def authenticate\n"
    "    if (u = Story.find_by(id: 1)) && u.valid?\n"
    "      @authed = u\n"
    "    end\n"
    "  end\n"
    "end\n\n"
    "class AuthCtl\n"
    "  include Auth\n\n"
    "  def act\n"
    "    @authed.bump # T-alias-ivar\n"
    "    @authed.save # T-alias-ivar-ar\n"
    "  end\n"
    "end\n\n"
    "class CondCtl\n"
    "  def pick(flag)\n"
    "    @pick = if flag\n"
    "      Story.find(1)\n"
    "    else\n"
    "      Story.where(id: 2).first\n"
    "    end\n"
    "    @pick.bump # T-cond-write\n"
    "    @pick.save # T-cond-write-ar\n"
    "  end\n\n"
    "  def either\n"
    "    @either = Story.first || Story.find(3)\n"
    "    @either.save # T-or-write\n"
    "  end\n\n"
    "  def mixed(flag)\n"
    "    @mixed2 = flag ? Story.first : Other.thing\n"
    "    @mixed2.save # T-cond-mixed\n"
    "  end\n"
    "end\n\n"
    "class ChildCtl < BaseCtl\n"
    "  def act\n"
    "    @owner.bump # T-super-ivar\n"
    "    @owner.save # T-super-ivar-ar\n"
    "  end\n\n"
    "  def two\n"
    "    c = Story.where(id: 1).first\n"
    "    c ||= Story.find(2)\n"
    "    c.save # T-two-finders\n"
    "  end\n"
    "end\n"
)


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rbapp"
    repo.mkdir()
    (repo / "app.rb").write_text(CODE, encoding="utf-8")
    (repo / "Gemfile").write_text("source 'https://rubygems.org'\ngem 'rails'\n", encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg103-ruby")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _at(rows, marker):
    line = next(i for i, ln in enumerate(CODE.splitlines(), 1) if marker in ln)
    return [r for r in rows if r.get("line") == line]


def _fw(r):
    return (r["status"], r.get("reason")) == ("EXTERNAL", "ruby_framework_inherited_call")


def test_a_repository_method_of_the_finders_class_resolves(rows):
    hits = _at(rows, "T-own")
    assert any(r["status"] == "RESOLVED_INTERNAL" and str(r.get("callee_symbol", "")).endswith("Story#bump") for r in hits), hits


@pytest.mark.parametrize("marker", ["T-ar", "T-cond", "T-ivar", "T-block"])
def test_a_framework_name_on_the_typed_record_is_the_frameworks(rows, marker):
    assert any(_fw(r) for r in _at(rows, marker)), _at(rows, marker)


def test_an_unknown_name_stays_open(rows):
    assert not any(_fw(r) for r in _at(rows, "T-unknown")), _at(rows, "T-unknown")


@pytest.mark.parametrize("marker", ["T-param", "T-reassigned"])
def test_a_parameter_or_a_name_written_with_different_producers_is_not_typed(rows, marker):
    assert not any(_fw(r) for r in _at(rows, marker)), _at(rows, marker)


def test_a_record_reached_through_a_relation_chain_is_typed(rows):
    assert any(_fw(r) for r in _at(rows, "T-chain")), _at(rows, "T-chain")


def test_the_block_parameter_of_an_iterated_relation_is_a_record(rows):
    assert any(_fw(r) for r in _at(rows, "T-element")), _at(rows, "T-element")
    hits = _at(rows, "T-element-own")
    assert any(r["status"] == "RESOLVED_INTERNAL" and str(r.get("callee_symbol", "")).endswith("Story#bump") for r in hits), hits


@pytest.mark.parametrize("marker", ["T-element-rewritten", "T-element-unknown-chain"])
def test_a_rewritten_element_or_an_unknown_chain_is_not_typed(rows, marker):
    # the element's own calls (`touch`); the chain's `each` is the framework's by the chain-root rule either way
    touches = [r for r in _at(rows, marker) if r.get("callee_name") == "touch"]
    assert touches and not any(_fw(r) for r in touches), _at(rows, marker)


def test_an_instance_variable_written_only_by_finders_is_a_record_in_every_method_of_the_class(rows):
    own = _at(rows, "T-ivar-class")
    assert any(r["status"] == "RESOLVED_INTERNAL" and str(r.get("callee_symbol", "")).endswith("Story#bump") for r in own), own
    assert any(_fw(r) for r in _at(rows, "T-ivar-class-ar")), _at(rows, "T-ivar-class-ar")


def test_an_instance_variable_with_another_kind_of_write_is_not_typed(rows):
    assert not any(_fw(r) for r in _at(rows, "T-ivar-mixed")), _at(rows, "T-ivar-mixed")


def test_a_method_returning_one_record_types_what_it_is_assigned_to(rows):
    own = _at(rows, "T-return-ivar")
    assert any(r["status"] == "RESOLVED_INTERNAL" and str(r.get("callee_symbol", "")).endswith("Story#bump") for r in own), own
    assert any(_fw(r) for r in _at(rows, "T-return-ivar-ar")), _at(rows, "T-return-ivar-ar")
    assert any(_fw(r) for r in _at(rows, "T-return-local")), _at(rows, "T-return-local")


def test_a_constructed_record_answers_the_frameworks_names(rows):
    assert any(_fw(r) for r in _at(rows, "T-new-ar")), _at(rows, "T-new-ar")


def test_an_instance_variable_set_in_a_repository_superclass_is_typed_in_its_subclasses(rows):
    own = _at(rows, "T-super-ivar")
    assert any(r["status"] == "RESOLVED_INTERNAL" and str(r.get("callee_symbol", "")).endswith("Story#bump") for r in own), own
    assert any(_fw(r) for r in _at(rows, "T-super-ivar-ar")), _at(rows, "T-super-ivar-ar")


def test_a_name_written_by_two_finders_of_one_class_is_typed(rows):
    assert any(_fw(r) for r in _at(rows, "T-two-finders")), _at(rows, "T-two-finders")


def test_a_name_written_by_the_two_branches_of_a_conditional_is_typed(rows):
    own = _at(rows, "T-cond-write")
    assert any(r["status"] == "RESOLVED_INTERNAL" and str(r.get("callee_symbol", "")).endswith("Story#bump") for r in own), own
    assert any(_fw(r) for r in _at(rows, "T-cond-write-ar")), _at(rows, "T-cond-write-ar")
    assert any(_fw(r) for r in _at(rows, "T-or-write")), _at(rows, "T-or-write")


def test_a_conditional_with_another_producer_is_not_typed(rows):
    assert not any(_fw(r) for r in _at(rows, "T-cond-mixed")), _at(rows, "T-cond-mixed")


def test_an_instance_variable_a_concern_sets_is_typed_in_the_classes_that_include_it(rows):
    own = _at(rows, "T-concern-ivar")
    assert any(r["status"] == "RESOLVED_INTERNAL" and str(r.get("callee_symbol", "")).endswith("Story#bump") for r in own), own
    assert any(_fw(r) for r in _at(rows, "T-concern-ivar-ar")), _at(rows, "T-concern-ivar-ar")


def test_an_instance_variable_set_from_a_typed_local_is_typed(rows):
    own = _at(rows, "T-alias-ivar")
    assert any(r["status"] == "RESOLVED_INTERNAL" and str(r.get("callee_symbol", "")).endswith("Story#bump") for r in own), own
    assert any(_fw(r) for r in _at(rows, "T-alias-ivar-ar")), _at(rows, "T-alias-ivar-ar")
