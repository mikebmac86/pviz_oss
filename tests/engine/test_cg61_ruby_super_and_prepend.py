# SPDX-License-Identifier: AGPL-3.0-only
"""Ruby method lookup through ancestors: `super` and `prepend` (analyzer/ruby/ruby_ancestry.py
`RubyAncestry.super_lookup` / `prepend_dispatch`, reached from analyzer/ruby/ruby_call_graph.py).

One inline library, analyzed once. Every call under test carries a `# MARKER` comment.

`super`: to the superclass's method (also from `initialize`), to an included module's method (a mixin
comes before the superclass; of two mixins the last included is searched first), past a parent that does
not define the method, from a class method to the superclass's class method and to an `extend`ed
module's method, from a module's own singleton method to the module it extends, and from a module's
instance method (the target depends on the including class: every includer's target is a possible
callee, never an edge).

`prepend`: a bare or `self.` call of a method the class declares itself reaches the prepended module's
method first (of two prepended modules the last one), also from a subclass; a method the prepended
module does not define stays the class's own; a prepended module that is not part of the repository
leaves the target open, and so does a prepended module that defines the method with `define_method`.

Look-alikes that must not be chosen: a same-named method of an unrelated class, and modules that define
the method but are never included / prepended.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

L = "lib/ledger/"

FILES = {
    "lib/ledger.rb": """\
require_relative "ledger/entry"
require_relative "ledger/formatting"
require_relative "ledger/branding"
require_relative "ledger/rounding"
require_relative "ledger/taxed_entry"
require_relative "ledger/import_entry"
require_relative "ledger/receipt"
require_relative "ledger/refund"
require_relative "ledger/estimate"
require_relative "ledger/cacheable"
require_relative "ledger/report"
require_relative "ledger/errors"
require_relative "ledger/printer"
require_relative "ledger/audited"
require_relative "ledger/locking"
require_relative "ledger/throttled"
require_relative "ledger/memoized"
require_relative "ledger/account"
""",
    L + "entry.rb": """\
module Ledger
  class Entry
    attr_reader :amount

    def initialize(amount)
      @amount = amount
    end

    def total
      amount
    end

    def label
      "entry"
    end

    def to_h
      { label: label, total: total } # SELF_POLYMORPHIC
    end

    def self.build(amount)
      new(amount)
    end

    def self.table_name
      "entries"
    end
  end
end
""",
    L + "formatting.rb": """\
module Ledger
  module Formatting
    def label
      "formatted entry"
    end
  end
end
""",
    L + "branding.rb": """\
module Ledger
  module Branding
    def label
      "ACME entry"
    end
  end
end
""",
    L + "rounding.rb": """\
module Ledger
  # Included by Refund (an Entry) and by Quote (an Estimate).
  module Rounding
    def total
      super.round(2) # SUPER_IN_MODULE
    end
  end
end
""",
    L + "taxed_entry.rb": """\
module Ledger
  class TaxedEntry < Entry
    include Formatting

    def initialize(amount, rate)
      super(amount) # SUPER_INITIALIZE
      @rate = rate
    end

    def total
      super * (1 + @rate) # SUPER_PARENT
    end

    def label
      super.upcase # SUPER_MIXIN
    end

    def amount
      # Entry's `attr_reader :amount` is the only `amount` above TaxedEntry: the generated reader, which has no symbol.
      super.round(2) # SUPER_ATTR_READER
    end

    def self.build(amount)
      super(amount.abs) # SUPER_SINGLETON
    end
  end
end
""",
    L + "import_entry.rb": """\
module Ledger
  # TaxedEntry defines neither `to_h` nor `table_name`.
  class ImportEntry < TaxedEntry
    def to_h
      super.merge(imported: true) # SUPER_GRANDPARENT
    end

    def self.table_name
      "imported_" + super # SUPER_SINGLETON_GRANDPARENT
    end
  end
end
""",
    L + "receipt.rb": """\
module Ledger
  class Receipt < Entry
    include Formatting
    include Branding

    def label
      "#{super} (paid)" # SUPER_LAST_MIXIN
    end
  end
end
""",
    L + "refund.rb": """\
module Ledger
  class Refund < Entry
    include Rounding
  end
end
""",
    L + "estimate.rb": """\
module Ledger
  class Estimate
    def initialize(low, high)
      @low = low
      @high = high
    end

    def total
      (@low + @high) / 2.0
    end
  end

  class Quote < Estimate
    include Rounding
  end
end
""",
    L + "cacheable.rb": """\
module Ledger
  module Cacheable
    def fetch(key)
      cache[key]
    end

    def cache
      @cache ||= {}
    end
  end
end
""",
    L + "report.rb": """\
module Ledger
  class Report
    extend Cacheable

    def self.fetch(key)
      super(key.to_s) # SUPER_EXTENDED
    end
  end

  module Registry
    extend Cacheable

    def self.fetch(key)
      super(key.to_sym) # SUPER_MODULE_SINGLETON
    end
  end
end
""",
    L + "errors.rb": """\
module Ledger
  class OverdrawnError < StandardError
    def message
      "overdrawn: #{super}" # SUPER_EXTERNAL_PARENT
    end
  end

  class Voucher
    def to_s
      "voucher #{super}" # SUPER_OBJECT
    end
  end
end
""",
    L + "printer.rb": """\
module Ledger
  # Unrelated to every class above: same method names, never an ancestor.
  class Printer
    def message
      "printing"
    end

    def to_s
      "printer"
    end

    def total
      0
    end

    def label
      "printer"
    end

    def self.fetch(key)
      key
    end
  end
end
""",
    L + "audited.rb": """\
module Ledger
  module Audited
    def total
      AuditLog.info("total read")
      super # SUPER_IN_PREPENDED
    end
  end
end
""",
    L + "locking.rb": """\
module Ledger
  module Locking
    def total
      # Wallet is the only class with Locking in its ancestors, so this `super` is always Audited#total
      synchronize { super } # MODULE_SUPER_SOLE_TARGET
    end

    def synchronize
      yield
    end
  end
end
""",
    L + "throttled.rb": """\
module Ledger
  # Defined, never included or prepended anywhere.
  module Throttled
    def total
      sleep(0.1)
      super # SUPER_NEVER_INCLUDED
    end

    def balance
      -1
    end
  end
end
""",
    L + "memoized.rb": """\
module Ledger
  # Defines its methods with `define_method`: there is no `def total` in this module.
  module Memoized
    %i[total balance].each do |name|
      define_method(name) do
        @memo ||= {}
        @memo[name] ||= super()
      end
    end
  end
end
""",
    L + "account.rb": """\
module Ledger
  class Account
    prepend Audited

    def initialize(entries)
      @entries = entries
    end

    def total
      @entries.sum(&:total)
    end

    def balance
      0
    end

    def close
      total.zero? # PREPEND_BARE
    end

    def statement
      "Total: #{self.total}" # PREPEND_SELF
    end

    def overdrawn?
      balance.negative? # OWN_NOT_PREPENDED
    end
  end

  class SavingsAccount < Account
    def interest
      total * 0.02 # PREPEND_FROM_SUBCLASS
    end
  end

  class Wallet
    prepend Audited
    prepend Locking

    def total
      42
    end

    def empty?
      total.zero? # PREPEND_LAST_WINS
    end
  end

  class Vault
    prepend Tracing::Instrumented

    def total
      1_000
    end

    def audit
      total > 0 # PREPEND_EXTERNAL
    end
  end

  class Portfolio
    prepend Memoized

    def total
      99
    end

    def rich?
      total > 50 # PREPEND_DEFINE_METHOD
    end
  end

  class Budget
    def total
      10
    end

    def spent?
      total.zero? # OWN_NO_PREPEND
    end
  end
end
""",
}


def _marker(marker):
    hits = [(path, i) for path, text in FILES.items() for i, line in enumerate(text.split("\n"), 1)
            if line.endswith("# " + marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.fixture(scope="module")
def graph(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "ledger"
    for rel, text in FILES.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg61-ruby-super-and-prepend")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    return bundle["call_graph"]


def _targets(graph, marker):
    """Callee symbols of every resolved call on the marker's line."""
    path, line = _marker(marker)
    return {e["callee_symbol"] for e in graph["edges"]
            if e["caller_symbol"].startswith(path + "#") and line in e["lines"]}


def _rows(graph, marker, name):
    """(status, row) of every call of `name` on the marker's line that is not resolved."""
    path, line = _marker(marker)
    return [(status, r) for status in ("unresolved", "ambiguous", "external") for r in graph["diagnostics"][status]
            if r["caller_symbol"].startswith(path + "#") and r["line"] == line and r["callee_name"] == name]


def _reason(graph, marker, callee):
    path, line = _marker(marker)
    return [e["reason"] for e in graph["edges"] if e["caller_symbol"].startswith(path + "#") and line in e["lines"]
            and e["callee_symbol"] == callee]


@pytest.mark.parametrize("marker, target", [
    ("SUPER_PARENT", L + "entry.rb#Ledger::Entry#total"),
    ("SUPER_INITIALIZE", L + "entry.rb#Ledger::Entry#initialize"),
    # an included module is searched before the superclass (Entry#label)
    ("SUPER_MIXIN", L + "formatting.rb#Ledger::Formatting#label"),
    # `include Formatting` then `include Branding`: the last included module is searched first
    ("SUPER_LAST_MIXIN", L + "branding.rb#Ledger::Branding#label"),
    # TaxedEntry does not define the method: the lookup continues to Entry
    ("SUPER_GRANDPARENT", L + "entry.rb#Ledger::Entry#to_h"),
    ("SUPER_SINGLETON", L + "entry.rb#Ledger::Entry.build"),
    ("SUPER_SINGLETON_GRANDPARENT", L + "entry.rb#Ledger::Entry.table_name"),
    # a class method's `super` reaches the instance method of the module the class extends
    ("SUPER_EXTENDED", L + "cacheable.rb#Ledger::Cacheable#fetch"),
    ("SUPER_MODULE_SINGLETON", L + "cacheable.rb#Ledger::Cacheable#fetch"),
])
def test_super_calls_the_next_definer_in_the_ancestors(graph, marker, target):
    assert _targets(graph, marker) == {target}
    assert _reason(graph, marker, target) == ["ruby_super_method_call"]


@pytest.mark.parametrize("marker, possible", [
    # Refund < Entry and Quote < Estimate both include Rounding
    ("SUPER_IN_MODULE", [L + "entry.rb#Ledger::Entry#total", L + "estimate.rb#Ledger::Estimate#total"]),
    # Audited is prepended to Account and to Wallet: `super` is the class's own method
    ("SUPER_IN_PREPENDED", [L + "account.rb#Ledger::Account#total", L + "account.rb#Ledger::Wallet#total"]),
])
def test_super_in_a_module_method_depends_on_the_including_class(graph, marker, possible):
    assert _targets(graph, marker) == set()
    rows = _rows(graph, marker, "total")
    assert [(s, r["reason"]) for s, r in rows] == [("ambiguous", "ruby_module_super_possible")], rows
    assert rows[0][1]["possible_callee_symbols"] == possible


@pytest.mark.parametrize("marker, name", [
    ("SUPER_EXTERNAL_PARENT", "message"),   # StandardError#message, not Printer#message
    ("SUPER_OBJECT", "to_s"),               # Object#to_s, not Printer#to_s
    ("SUPER_NEVER_INCLUDED", "total"),      # a module nobody includes has no receiver class
])
def test_super_without_a_repository_definer_has_no_internal_target(graph, marker, name):
    assert _targets(graph, marker) == set()
    rows = _rows(graph, marker, name)
    assert len(rows) == 1 and rows[0][0] != "ambiguous", rows
    assert not rows[0][1].get("possible_callee_symbols")


@pytest.mark.parametrize("marker, name", [("SUPER_EXTERNAL_PARENT", "message"), ("SUPER_OBJECT", "to_s")])
def test_super_whose_only_open_ancestor_is_the_external_superclass_is_external(graph, marker, name):
    """No repository class or module after the owner defines the method, and the chain ends in StandardError /
    the implicit Object: the `super` reaches external code. It was UNRESOLVED `ruby_super_undecided`."""
    rows = _rows(graph, marker, name)
    assert [(s, r["reason"]) for s, r in rows] == [("external", "ruby_super_external_ancestor")], rows


def test_a_module_super_with_one_target_for_every_receiver_is_resolved(graph):
    """Locking is in Wallet's ancestors only, after the prepended Audited: every receiver decides this `super`
    the same way. It was AMBIGUOUS `ruby_module_super_possible` with that single possible callee."""
    target = L + "audited.rb#Ledger::Audited#total"
    assert _targets(graph, "MODULE_SUPER_SOLE_TARGET") >= {target}
    assert _reason(graph, "MODULE_SUPER_SOLE_TARGET", target) == ["ruby_module_super_sole_target"]


@pytest.mark.parametrize("marker, target, own", [
    ("PREPEND_BARE", L + "audited.rb#Ledger::Audited#total", L + "account.rb#Ledger::Account#total"),
    ("PREPEND_SELF", L + "audited.rb#Ledger::Audited#total", L + "account.rb#Ledger::Account#total"),
    # `prepend Audited` then `prepend Locking`: the last prepended module is first
    ("PREPEND_LAST_WINS", L + "locking.rb#Ledger::Locking#total", L + "account.rb#Ledger::Wallet#total"),
])
def test_a_prepended_module_is_called_before_the_class_itself(graph, marker, target, own):
    assert _targets(graph, marker) == {target}
    assert _reason(graph, marker, target) == ["ruby_prepended_method_call"]
    # the class's own method is reachable only through the module's `super`: a possible callee, not an edge
    rows = _rows(graph, marker, "total")
    assert [(s, r["reason"], r["possible_callee_symbols"]) for s, r in rows] == \
        [("ambiguous", "ruby_prepend_super_chain_possible", [own])]


def test_a_subclass_inherits_the_prepended_method(graph):
    # SavingsAccount < Account: Audited precedes Account in the subclass's ancestors as well
    assert _targets(graph, "PREPEND_FROM_SUBCLASS") == {L + "audited.rb#Ledger::Audited#total"}
    assert _rows(graph, "PREPEND_FROM_SUBCLASS", "total") == []


@pytest.mark.parametrize("marker, target", [
    ("OWN_NOT_PREPENDED", L + "account.rb#Ledger::Account#balance"),   # Audited has no `balance`
    ("OWN_NO_PREPEND", L + "account.rb#Ledger::Budget#total"),        # Budget prepends nothing
])
def test_a_method_no_prepended_module_defines_stays_the_own_method(graph, marker, target):
    assert _targets(graph, marker) == {target}
    assert _rows(graph, marker, target.rsplit("#", 1)[1]) == []


def test_an_external_prepended_module_leaves_the_target_open(graph):
    # `prepend Tracing::Instrumented` is not repository code: it may or may not define `total`
    assert _targets(graph, "PREPEND_EXTERNAL") == set()
    rows = _rows(graph, "PREPEND_EXTERNAL", "total")
    assert [(s, r["reason"], r["possible_callee_symbols"]) for s, r in rows] == \
        [("ambiguous", "ruby_prepended_ancestor_open", [L + "account.rb#Ledger::Vault#total"])]


def test_a_prepended_module_defining_the_method_dynamically_is_not_skipped(graph):
    # Memoized is prepended and defines `total` with `define_method`: the call does not go straight to
    # Portfolio#total, which only that method's `super()` reaches
    assert _targets(graph, "PREPEND_DEFINE_METHOD") == set()
    rows = _rows(graph, "PREPEND_DEFINE_METHOD", "total")
    assert [(s, r["reason"], r["possible_callee_symbols"]) for s, r in rows] == \
        [("ambiguous", "ruby_ancestor_dynamic_definition_conflict", [L + "account.rb#Ledger::Portfolio#total"])]


def test_super_to_an_attribute_reader_is_no_edge_to_a_lookalike(graph):
    assert _targets(graph, "SUPER_ATTR_READER") == set()
    # named as the generated accessor, not as an unknown dynamic definition
    rows = _rows(graph, "SUPER_ATTR_READER", "amount") + _rows(graph, "SUPER_ATTR_READER", "super")
    assert [(st, r["reason"]) for st, r in rows] == [("ambiguous", "ruby_generated_attribute_accessor")], rows


def test_a_self_call_lists_the_overrides_of_subclasses(graph):
    entry = L + "entry.rb#Ledger::Entry#"
    assert _targets(graph, "SELF_POLYMORPHIC") == {entry + "label", entry + "total"}
    possible = {n: r["possible_callee_symbols"] for n in ("label", "total") for s, r in _rows(graph, "SELF_POLYMORPHIC", n)
                if (s, r["reason"]) == ("ambiguous", "ruby_self_call_possible_override")}
    assert possible == {
        "label": [L + "receipt.rb#Ledger::Receipt#label", L + "taxed_entry.rb#Ledger::TaxedEntry#label"],
        # Refund has Rounding#total before Entry#total; Quote is no Entry
        "total": [L + "rounding.rb#Ledger::Rounding#total", L + "taxed_entry.rb#Ledger::TaxedEntry#total"],
    }


def test_lookalikes_are_never_a_target(graph):
    # Printer is unrelated to every caller; Throttled is included / prepended nowhere
    lookalikes = (L + "printer.rb#", L + "throttled.rb#")
    assert [e for e in graph["edges"] if e["callee_symbol"].startswith(lookalikes)] == []
    listed = [r for status in ("unresolved", "ambiguous", "external") for r in graph["diagnostics"][status]
              if any(p.startswith(lookalikes) for p in r.get("possible_callee_symbols") or ())]
    assert listed == []
