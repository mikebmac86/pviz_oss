# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L2 -> L4 for Rails controllers: a class whose superclass chain ends in ActionController::Base (through the repository's
ApplicationController) answers the controller API (`render`, `redirect_to`, `head`, ..), and a call chain rooted at one of its framework objects
(`params`, `session`, `cookies`, `request`, `response`, `flash`, ..) is the framework's whatever the callee -- unless the controller's chain
redefines that name. Anything else stays open.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

CODE = (
    "class ApplicationController < ActionController::Base\nend\n\n"
    "class StoriesController < ApplicationController\n"
    "  def show\n"
    "    params[:id].to_s # C-params\n"
    "    session.keys # C-session\n"
    "    request.remote_ip # C-request\n"
    "    render plain: 'x' # C-render\n"
    "    mine.keys # C-mine\n"
    "  end\n\n"
    "  def mine\n"
    "    {}\n"
    "  end\n"
    "end\n\n"
    "class OtherController < ApplicationController\n"
    "  def request\n"
    "    Object.new\n"
    "  end\n\n"
    "  def use\n"
    "    request.foo # C-redefined\n"
    "  end\n"
    "end\n\n"
    "class NotAController\n"
    "  def use(params)\n"
    "    params.keys # C-plain\n"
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
    result = run_pviz_analyzer(repo_path=repo, job_id="cg105-ruby")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _at(rows, marker):
    line = next(i for i, ln in enumerate(CODE.splitlines(), 1) if marker in ln)
    return [r for r in rows if r.get("line") == line]


def _fw(r):
    return r["status"] == "EXTERNAL" and r.get("reason") in ("ruby_framework_object_call", "ruby_framework_inherited_call")


@pytest.mark.parametrize("marker", ["C-params", "C-session", "C-request", "C-render"])
def test_the_controller_api_and_chains_off_its_objects_are_the_frameworks(rows, marker):
    assert any(_fw(r) for r in _at(rows, marker)), _at(rows, marker)


def test_a_method_of_the_controller_itself_is_not_taken(rows):
    assert not any(_fw(r) and r.get("callee_name") == "keys" for r in _at(rows, "C-mine")), _at(rows, "C-mine")


def test_a_name_the_controller_redefines_is_not_the_frameworks(rows):
    assert not any(_fw(r) for r in _at(rows, "C-redefined")), _at(rows, "C-redefined")


def test_a_class_outside_the_framework_chain_is_not_taken(rows):
    assert not any(_fw(r) for r in _at(rows, "C-plain")), _at(rows, "C-plain")
