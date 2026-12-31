# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L4 for Ruby on Rails: the members the framework generates for a model -- association readers and builders
(`belongs_to :user`), scopes, and the attribute readers / writers / predicates of the table's columns (db/schema.rb) -- are the framework's:
called without a receiver inside the model, on the class (scopes), or on a record typed by a finder. The framework root's own names
apply in the same places. Anything else stays open.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

APP = "class ApplicationRecord < ActiveRecord::Base\n  self.abstract_class = true\nend\n"
USER = "class User < ApplicationRecord\nend\n"
STORY = (
    "class Story < ApplicationRecord\n"
    "  belongs_to :user\n"
    "  has_many :comments\n"
    "  scope :recent, -> { order(id: :desc) }\n\n"
    "  def shout\n"
    "    title # G-column\n"
    "    user # G-assoc\n"
    "    errors # G-errors\n"
    "    comments # G-has-many\n"
    "    self.title = 'x' # G-self\n"
    "    unknown_thing # G-unknown\n"
    "  end\n"
    "end\n"
)
JOB = (
    "class Job\n"
    "  def run\n"
    "    Story.recent # G-scope\n"
    "    s = Story.first\n"
    "    s.user # G-record-assoc\n"
    "    s.title # G-record-column\n"
    "    s.nonsense # G-record-unknown\n"
    "    s2 = Story.recent.first\n"
    "    s2.touch # G-scope-chain\n"
    "  end\n"
    "end\n"
)
SCHEMA = (
    "ActiveRecord::Schema[8.0].define(version: 1) do\n"
    "  create_table \"stories\", force: :cascade do |t|\n"
    "    t.string \"title\"\n"
    "    t.references \"user\"\n"
    "  end\n"
    "end\n"
)
FILES = {"app/models/application_record.rb": APP, "app/models/user.rb": USER, "app/models/story.rb": STORY, "app/job.rb": JOB,
         "db/schema.rb": SCHEMA, "Gemfile": "source 'https://rubygems.org'\ngem 'rails'\n"}


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rbapp"
    for rel, text in FILES.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg104-ruby")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _at(rows, text, marker, callee=None):
    line = next(i for i, ln in enumerate(text.splitlines(), 1) if marker in ln)
    file = {STORY: "app/models/story.rb", JOB: "app/job.rb"}[text]
    return [r for r in rows if r.get("line") == line and r.get("caller_file") == file and (callee is None or r.get("callee_name") == callee)]


def _fw(r):
    return (r["status"], r.get("reason")) == ("EXTERNAL", "ruby_framework_inherited_call")


@pytest.mark.parametrize("marker", ["G-column", "G-assoc", "G-errors", "G-has-many"])
def test_receiverless_generated_and_framework_names_in_a_model_are_the_frameworks(rows, marker):
    assert any(_fw(r) for r in _at(rows, STORY, marker)), _at(rows, STORY, marker)


def test_an_unknown_receiverless_name_in_a_model_stays_open(rows):
    assert not any(_fw(r) for r in _at(rows, STORY, "G-unknown", "unknown_thing"))


@pytest.mark.parametrize("marker,callee", [("G-record-assoc", "user"), ("G-record-column", "title")])
def test_generated_members_on_a_finders_record_are_the_frameworks(rows, marker, callee):
    assert any(_fw(r) for r in _at(rows, JOB, marker, callee)), _at(rows, JOB, marker)


def test_an_unknown_name_on_a_record_stays_open(rows):
    assert not any(_fw(r) for r in _at(rows, JOB, "G-record-unknown", "nonsense"))


def test_self_assignment_of_a_column_in_a_model_is_the_frameworks(rows):
    hits = _at(rows, STORY, "G-self")
    assert any(_fw(r) for r in hits), hits


def test_a_record_reached_through_the_models_own_scope_is_typed(rows):
    assert any(_fw(r) for r in _at(rows, JOB, "G-scope-chain", "touch")), _at(rows, JOB, "G-scope-chain")
