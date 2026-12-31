# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L2 for Ruby test code: RSpec and Minitest.

  * the framework's constant (`RSpec.describe`) and its DSL words called without a receiver in a test file
    (`describe`, `it`, `let`, `eq`) are EXTERNAL when no class of the repository declares the name;
  * a chain rooted at the framework's entry call (`expect(x).to ..`) stays inside the framework even though the
    repository declares a method of the link's name (Sinatra's `to`);
  * nothing of this outside test files, and never for a name the repository declares.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

LIB = (
    "class Foo\n"
    "  def to(path)\n    path\n  end\n\n"
    "  def helper_in_lib(x)\n    x\n  end\n\n"
    "  def run\n"
    "    describe # N-lib-not-a-test\n"
    "  end\n"
    "end\n"
)
SPEC = (
    "require 'foo'\n\n"
    "RSpec.describe Foo do # C-const\n"
    "  let(:foo) { Foo.new } # B-let\n"
    "  it 'works' do # B-it\n"
    "    expect(foo.run).to eq(1) # A-to\n"
    "    allow(foo).to receive(:run).and_return(2) # A-and-return\n"
    "    foo.helper_in_lib(1) # R-repo\n"
    "  end\n"
    "end\n"
)


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rbapp"
    for rel, text in {"lib/foo.rb": LIB, "spec/foo_spec.rb": SPEC}.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg95-ruby")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _find(rows, text, marker, callee):
    line = next(i for i, ln in enumerate(text.splitlines(), 1) if marker in ln)
    hits = [r for r in rows if r.get("line") == line and str(r.get("callee_name") or r.get("callee_symbol", "")).endswith(callee)]
    assert len(hits) == 1, (marker, callee, [r for r in rows if r.get("line") == line])
    return hits[0]


def _is_pack(r):
    return (r["status"], r.get("reason")) == ("EXTERNAL", "ruby_test_framework_api_call")


def test_the_framework_constant_and_its_dsl_words_are_external(rows):
    assert _is_pack(_find(rows, SPEC, "C-const", "describe"))
    assert _is_pack(_find(rows, SPEC, "B-let", "let"))
    assert _is_pack(_find(rows, SPEC, "B-it", "it"))


def test_a_chain_rooted_at_expect_or_allow_is_external_although_the_repository_declares_to(rows):
    assert _is_pack(_find(rows, SPEC, "A-to", "to"))
    assert _is_pack(_find(rows, SPEC, "A-and-return", "and_return"))


def test_a_repository_method_in_a_test_is_not_taken_from_the_pack(rows):
    assert not _is_pack(_find(rows, SPEC, "R-repo", "helper_in_lib"))


def test_the_dsl_words_outside_a_test_file_are_not_taken(rows):
    assert not _is_pack(_find(rows, LIB, "N-lib-not-a-test", "describe"))


def test_application_methods_do_not_hide_a_test_frameworks_name_in_a_spec(tmp_path_factory):
    """`create` is also a controller action of the application, but a spec's receiverless `create` cannot reach it: the Rails test helper
    packs (FactoryBot, request specs) take it, when the repository declares the gem."""
    code_ctrl = "class StoriesController\n  def create\n  end\nend\n"
    spec = "RSpec.describe 'x' do\n  it 'works' do\n    create(:story) # H-create\n    get '/x' # H-get\n  end\nend\n"
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rbapp2"
    for rel, text in {"app/stories_controller.rb": code_ctrl, "spec/x_spec.rb": spec,
                      "Gemfile": "source 'https://rubygems.org'\ngem 'rails'\ngem 'rspec-rails'\ngem 'factory_bot_rails'\n"}.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg95-helpers")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    rows = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    for marker, callee in (("H-create", "create"), ("H-get", "get")):
        line = next(i for i, ln in enumerate(spec.splitlines(), 1) if marker in ln)
        hits = [r for r in rows if r.get("line") == line and r.get("callee_name") == callee]
        assert hits and all(_is_pack(r) for r in hits), (marker, hits)


def test_a_group_level_dsl_call_is_rspecs_although_other_files_declare_the_name(tmp_path_factory):
    """Sinatra's layout: a Minitest helper declares `it`, the application's DSL declares `before`; directly in an RSpec example-group
    body both are RSpec's. Inside a block handed to another method (`mock_app { before { .. } }`) `self` may be anything: left open."""
    files = {
        "Gemfile": "source 'https://rubygems.org'\ngem 'rspec'\ngem 'minitest'\n",
        "lib/app.rb": "class App\n  def self.before(*)\n  end\n\n  def self.let(*)\n  end\n\n  def self.subject(*)\n  end\nend\n",
        "test/helper.rb": "class Minitest::Test\n  def self.it(name, &block)\n  end\nend\n",
        "spec/support/helpers.rb": "module Helpers\n  def mock_app(&block)\n    Class.new(App, &block)\n  end\nend\n",
        "spec/app_spec.rb": (
            "RSpec.describe App do\n"
            "  before do # G-before\n  end\n"
            "  it 'works' do # G-it\n"
            "    mock_app do\n"
            "      subject do # N-block-subject\n      end\n"
            "      before do # N-block-before\n      end\n"
            "    end\n"
            "  end\n"
            "  context 'inner' do\n"
            "    let(:x) { 1 } # G-nested-let\n"
            "  end\n"
            "end\n"
        ),
    }
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rbapp4"
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg95-groups")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    rows = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    rows += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    spec = files["spec/app_spec.rb"]
    for marker, callee, expect in (("G-before", "before", True), ("G-it", "it", True), ("G-nested-let", "let", True),
                                   ("N-block-subject", "subject", False), ("N-block-before", "before", False)):
        line = next(i for i, ln in enumerate(spec.splitlines(), 1) if marker in ln)
        hits = [r for r in rows if r.get("line") == line and str(r.get("callee_name") or r.get("callee_symbol", "")).endswith(callee)]
        assert hits and all(_is_pack(r) is expect for r in hits), (marker, hits)


def test_in_a_rails_application_an_applications_method_does_not_hide_an_rspec_name(tmp_path_factory):
    """`context` is also a method of the application's code, but a Rails spec cannot reach it: RSpec's names are judged against the test files'
    own declarations when the repository names the Rails gems. Without them (a Sinatra application) a receiverless call made directly in an
    example-group body is still the group's DSL (2026-12-11): only a group-level `extend` can bring another method there -- an `extend` of a
    repository module keeps the name open; Ruby's own `Forwardable` does not."""
    app = "class Helper\n  def context\n  end\nend\n\nmodule GroupHelpers\n  def context(*)\n  end\nend\n"
    spec = "RSpec.describe 'x' do\n  context 'y' do # C-context\n  end\nend\n"
    stdlib = "RSpec.describe 'x' do\n  extend Forwardable\n  context 'y' do # C-context\n  end\nend\n"
    extended = "RSpec.describe 'x' do\n  extend GroupHelpers\n  context 'y' do # C-context\n  end\nend\n"
    rspec = "source 'https://rubygems.org'\ngem 'rspec'\n"
    for gemfile, spec, expect in (("source 'https://rubygems.org'\ngem 'rails'\ngem 'rspec-rails'\n", spec, True), (rspec, spec, True),
                                  (rspec, stdlib, True), (rspec, extended, False)):
        os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
        repo = tmp_path_factory.mktemp("repo") / "rbapp3"
        for rel, text in {"app/helper.rb": app, "spec/x_spec.rb": spec, "Gemfile": gemfile}.items():
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        from services.analyzer import run_pviz_analyzer
        result = run_pviz_analyzer(repo_path=repo, job_id="cg95-rails-relax")
        cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
        rows = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
        line = next(i for i, ln in enumerate(spec.splitlines(), 1) if "C-context" in ln)
        hits = [r for r in rows if r.get("line") == line and r.get("caller_file") == "spec/x_spec.rb" and r.get("callee_name") == "context"]
        assert (bool(hits) and all(_is_pack(r) for r in hits)) if expect else not any(_is_pack(r) for r in hits), (expect, spec, hits)
