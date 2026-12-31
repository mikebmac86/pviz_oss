# SPDX-License-Identifier: AGPL-3.0-only
"""Ruby: a call without a receiver that no rule settles is still a call site.

The diagnostics fallback of the Ruby resolver had branches for several target candidates, a `self.` receiver, a
constant receiver and any other receiver, and none for NO receiver. `audit(entry)` in a class whose ancestors are
open, or `puts "x"`, therefore produced neither an edge nor a diagnostics row: the call was in no count, and the
bundle's totals for Ruby were short by every such call.

The rule is the one for an unknown receiver: a name the repository declares nowhere can only reach Ruby itself or
a gem (EXTERNAL); a name it does declare is not provably external (UNRESOLVED). Every row carries its line (three
branches of the same fallback gave none: rows at line 0).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

LEDGER = "lib/ledger.rb"
FILES = {
    "Gemfile": 'source "https://rubygems.org"\n',
    "lib/plugin.rb": """\
class Plugin
  def self.inherited(subclass)
    super
    registry << subclass
    subclass.define_singleton_method(:kind) { :plugin }
  end

  def self.registry
    @registry ||= []
  end

  def self.label
    name.downcase
  end
end
""",
    LEDGER: """\
require_relative "plugin"

class Ledger < Plugin
  def self.title
    label # INHERITED-THROUGH-OPEN-PARENT
  end

  def post(entry)
    puts "posting" # KERNEL
    format_entry(entry) # NOT-DECLARED-ANYWHERE
    self.label # SELF-RECEIVER
    AuditLog.info(entry) # UNDECLARED-CONSTANT
    total(entry) # OWN-METHOD
  end

  def total(entry)
    entry.to_i
  end
end
""",
}


def _line(marker):
    return next(i for i, ln in enumerate(FILES[LEDGER].splitlines(), 1) if ln.rstrip().endswith("# " + marker))


@pytest.fixture(scope="module")
def graph(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("cg66")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg66-ruby-unqualified")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]


def _row(graph, marker, name):
    line = _line(marker)
    rows = [dict(r, status=s.upper()) for s in ("unresolved", "ambiguous", "external")
            for r in graph["diagnostics"][s] if r["caller_file"] == LEDGER and r.get("callee_name") == name]
    rows += [dict(e, status="RESOLVED_INTERNAL", line=ln) for e in graph["edges"] if e["caller_file"] == LEDGER
             for ln in e["lines"] if e["callee_symbol"].rsplit("#", 1)[-1].rsplit(".", 1)[-1].rsplit("#", 1)[-1] == name]
    hits = [r for r in rows if r["line"] == line]
    assert len(hits) == 1, (marker, name, rows)
    return hits[0]


def test_a_name_declared_nowhere_in_the_repository_is_external(graph):
    for marker, name in (("KERNEL", "puts"), ("NOT-DECLARED-ANYWHERE", "format_entry")):
        row = _row(graph, marker, name)
        assert (row["status"], row["reason"]) == ("EXTERNAL", "ruby_method_not_declared_in_repository"), row


def test_a_declared_name_the_rules_do_not_settle_is_unresolved_not_dropped(graph):
    """`label` in `Ledger.title`: the parent's `self.inherited` defines methods on each subclass, so the rules do
    not name `Plugin.label` (a hook that changes nothing would leave it exact: test_cg62);
    the call is a row all the same, and it is not credited to anything else."""
    row = _row(graph, "INHERITED-THROUGH-OPEN-PARENT", "label")
    assert row["status"] in ("UNRESOLVED", "AMBIGUOUS") and not row.get("callee_symbol"), row


def test_rows_of_the_fallback_carry_their_line(graph):
    assert _row(graph, "SELF-RECEIVER", "label")["line"] == _line("SELF-RECEIVER")
    assert _row(graph, "UNDECLARED-CONSTANT", "info")["line"] == _line("UNDECLARED-CONSTANT")
    assert not [r for s in ("unresolved", "ambiguous", "external") for r in graph["diagnostics"][s]
                if r["caller_file"] == LEDGER and not r.get("line")]


def test_a_call_the_rules_do_settle_is_still_one_edge_and_no_second_row(graph):
    row = _row(graph, "OWN-METHOD", "total")
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"].endswith("Ledger#total"), row


def test_every_call_of_the_file_is_in_the_totals(graph):
    by_status = graph["summary"]["by_language"]["ruby"]
    listed = sum(len(graph["diagnostics"][s]) for s in ("unresolved", "ambiguous", "external"))
    assert by_status["UNRESOLVED"] + by_status["AMBIGUOUS"] + by_status["EXTERNAL"] == listed
    assert by_status["call_sites_total"] == listed + by_status["RESOLVED_INTERNAL"]
    # the five receiver-less calls of this file that no rule settles are among them
    names = {r["callee_name"] for s in ("unresolved", "ambiguous", "external") for r in graph["diagnostics"][s]
             if r["caller_file"] == LEDGER}
    assert {"puts", "format_entry", "label"} <= names
