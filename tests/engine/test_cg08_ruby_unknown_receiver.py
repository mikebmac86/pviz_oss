# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4 (measured by tests/accuracy, sinatra): engine patch 0126.

A Ruby call on a receiver of unknown type (a local, an instance variable, a call result) was EXTERNAL with
confidence 0.0 (`ruby_unresolved_receiver_external_or_unknown`) whatever the method: in the accuracy sample of
sinatra/sinatra 6 of 25 EXTERNAL answers were calls of the repository's own methods. As for the other languages,
EXTERNAL now needs evidence: no class or module of the repository declares a method of that name (also not by
`alias`, `attr_*` or a literal `define_method`). A name the repository does declare is UNRESOLVED. The rows carry
their line, which they lacked.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

RUBY = {
    "lib/store.rb":
        "class Store\n"
        "  attr_reader :size\n"
        "  attr_accessor :label\n"
        "  def put(x)\n    x\n  end\n"
        "  alias add put\n"
        "  define_method(:drain) { 0 }\n"
        "end\n",
    "lib/use.rb":
        "require_relative 'store'\n\n"
        "def run(s, t)\n"
        "  s.put(1)\n"
        "  s.add(2)\n"
        "  s.size\n"
        "  s.label = 'x'\n"
        "  s.drain\n"
        "  t.strip\n"
        "  t.frobnicate\n"
        "end\n",
}


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "ruby-unknown-receiver"
    for rel, text in RUBY.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg08-ruby-unknown-receiver")
    _dg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]["diagnostics"]
    data = {"rows": {"UNRESOLVED": _dg["unresolved"], "AMBIGUOUS": _dg["ambiguous"],
                     "EXTERNAL": _dg["external"]}}
    return {r["callee_name"]: (status, r) for status, rs in data["rows"].items() for r in rs
            if r["caller_file"] == "lib/use.rb" and r.get("receiver") in ("s", "t")}


@pytest.mark.parametrize("name", ["put", "add", "size", "label=", "drain"])
def test_a_method_the_repository_declares_is_not_called_external(rows, name):
    status, r = rows[name]                      # def, alias, attr_reader, attr_accessor writer, define_method
    assert (status, r["reason"]) == ("UNRESOLVED", "ruby_unknown_receiver_method_declared_in_repository"), r


@pytest.mark.parametrize("name", ["strip", "frobnicate"])
def test_a_name_declared_nowhere_is_external(rows, name):
    status, r = rows[name]
    assert (status, r["reason"]) == ("EXTERNAL", "ruby_method_not_declared_in_repository"), r


def test_the_rows_carry_their_line(rows):
    assert {n: r["line"] for n, (_s, r) in rows.items()} == {
        "put": 4, "add": 5, "size": 6, "label=": 7, "drain": 8, "strip": 9, "frobnicate": 10}
