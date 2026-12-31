# SPDX-License-Identifier: AGPL-3.0-only
"""Ruby class-level (singleton) method lookup (analyzer/ruby/ruby_ancestry.py `RubyAncestry._build`,
`_concern_class_methods`, `_concern_hook_extends`, `_singleton_levels`, reached from
analyzer/ruby/ruby_call_graph.py).

One inline library, analyzed once. Every call under test carries a `# MARKER` comment.

`ActiveSupport::Concern`: including a Concern extends the class with the Concern's `class_methods do`
block or its `module ClassMethods`; a Concern that includes another Concern brings that one's class
methods too, and its own class methods are searched first.

`extend`: the module's instance methods are class methods of the extending class (the last extended
module is searched first; a class reopened in a second file is extended by the modules of both files),
`extend self` and `module_function` make a module's instance methods callable on the module, and a class
method is inherited from the superclass. A class whose superclass is `Struct.new(..)` still resolves its
calls on repository modules.

Look-alikes that must not be chosen: a same-named instance method of an unrelated class, a module that
defines the method but is never extended, and the class methods of a Concern the class does not include.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

S = "lib/shop/"

FILES = {
    "lib/shop.rb": """\
require "active_support/concern"
require_relative "shop/searchable"
require_relative "shop/sluggable"
require_relative "shop/timestamped"
require_relative "shop/archivable"
require_relative "shop/discountable"
require_relative "shop/record"
require_relative "shop/product"
require_relative "shop/order"
require_relative "shop/parsing"
require_relative "shop/money"
require_relative "shop/text"
require_relative "shop/weight"
require_relative "shop/weight_units"
require_relative "shop/plugin"
require_relative "shop/trackable"
require_relative "shop/customer"
require_relative "shop/shipment"
require_relative "shop/extensions"
require_relative "shop/catalog"
""",
    S + "searchable.rb": """\
module Shop
  module Searchable
    extend ActiveSupport::Concern

    class_methods do
      def search(term)
        all.select { |record| record.matches?(term) }
      end
    end

    def matches?(term)
      name.include?(term)
    end
  end
end
""",
    S + "sluggable.rb": """\
module Shop
  module Sluggable
    extend ActiveSupport::Concern

    module ClassMethods
      def find_by_slug(slug)
        all.find { |record| record.slug == slug }
      end
    end

    def slug
      name.downcase.tr(" ", "-")
    end
  end
end
""",
    S + "timestamped.rb": """\
module Shop
  module Timestamped
    extend ActiveSupport::Concern

    class_methods do
      def recent
        all.last(10)
      end

      def stale
        all.first(10)
      end
    end
  end
end
""",
    S + "archivable.rb": """\
module Shop
  # A Concern that depends on another Concern.
  module Archivable
    extend ActiveSupport::Concern
    include Timestamped

    class_methods do
      def archived
        all.select(&:archived?)
      end

      def stale
        archived
      end
    end

    def archived?
      !@archived_at.nil?
    end
  end
end
""",
    S + "discountable.rb": """\
module Shop
  # Included by no class.
  module Discountable
    extend ActiveSupport::Concern

    class_methods do
      def discounted
        all.select(&:discount)
      end

      def search(term)
        discounted.select { |record| record.name == term }
      end
    end
  end
end
""",
    S + "record.rb": """\
module Shop
  class Record
    def self.all
      @all ||= []
    end

    def self.table_name
      name.downcase + "s"
    end
  end
end
""",
    S + "product.rb": """\
module Shop
  class Product < Record
    include Searchable
    include Sluggable

    attr_reader :name

    def self.featured
      search("featured") # CONCERN_BLOCK_BARE
    end

    def self.landing_page
      find_by_slug("home") # CONCERN_MODULE_BARE
    end

    def self.describe
      "#{table_name}: #{all.size}" # INHERITED_SINGLETON_BARE
    end
  end
end
""",
    S + "order.rb": """\
module Shop
  class Order < Record
    include Archivable

    def self.dashboard
      [
        archived, # CONCERN_OWN_CLASS_METHOD
        recent, # CONCERN_DEPENDENCY_CLASS_METHOD
        stale, # CONCERN_OWN_BEFORE_DEPENDENCY
      ]
    end
  end
end
""",
    S + "parsing.rb": """\
module Shop
  module Parsing
    def parse(text)
      new(text.to_f)
    end

    def currency
      "EUR"
    end
  end

  module StrictParsing
    def parse(text)
      raise ArgumentError, text unless text.match?(/\\A\\d+(\\.\\d+)?\\z/)

      new(text.to_f)
    end
  end

  # Defined, extended by no class.
  module LegacyParsing
    def parse(text)
      new(text.to_i)
    end

    def zero
      new(-0.0)
    end
  end
end
""",
    S + "money.rb": """\
module Shop
  class Money
    extend Parsing
    extend StrictParsing

    def initialize(amount)
      @amount = amount
    end

    def self.zero
      parse("0") # EXTEND_LAST_WINS
    end

    def self.default_currency
      currency # EXTEND_BARE
    end
  end
end
""",
    S + "text.rb": """\
module Shop
  module Text
    extend self

    def slugify(text)
      squish(text).downcase.tr(" ", "-")
    end

    def squish(text)
      text.strip.gsub(/\\s+/, " ")
    end
  end

  module Geometry
    module_function

    def area(width, height)
      width * height
    end

    def square(side)
      area(side, side) # MODULE_FUNCTION_BARE
    end
  end

  # Unrelated: instance methods with the names used above, on a class nobody calls them on.
  class Importer
    def parse(text)
      text.split(",")
    end

    def search(term)
      term
    end

    def area(width, height)
      [width, height]
    end

    def slugify(text)
      text
    end
  end
end
""",
    S + "weight.rb": """\
module Shop
  class Weight
    extend Parsing

    def initialize(grams)
      @grams = grams
    end

    def self.from_label(text)
      parse(text.delete_suffix(unit)) # EXTEND_REOPENED_PARSE
    end
  end
end
""",
    S + "weight_units.rb": """\
module Shop
  module Units
    def unit
      "g"
    end
  end

  # Weight is reopened here: its two `extend` statements are in different files.
  class Weight
    extend Units

    def self.suffix
      unit # EXTEND_REOPENED_UNIT
    end
  end
end
""",
    S + "plugin.rb": """\
module Shop
  class Plugin
    def self.inherited(subclass)
      super
      registry << subclass
    end

    def self.registry
      @registry ||= []
    end

    def self.label
      name.split("::").last
    end
  end

  class TaxPlugin < Plugin
    def self.title
      # Plugin.label: Plugin's `inherited` hook changes nothing, so its subclasses inherit exactly.
      "#{label} plugin" # INHERITED_HOOK_PARENT
    end
  end

  class Dimensions < Struct.new(:width, :depth)
    def area
      Geometry.area(width, depth) # STRUCT_SUBCLASS_CALL
    end
  end
end
""",
    S + "trackable.rb": """\
module Shop
  # The pre-Concern idiom: the inclusion hook extends the including class.
  module Trackable
    def self.included(base)
      base.extend(ClassMethods)
    end

    module ClassMethods
      def tracked_events
        @tracked_events ||= []
      end
    end

    def track(event)
      self.class.tracked_events << event
    end
  end
end
""",
    S + "customer.rb": """\
module Shop
  class Customer < Record
    include Trackable

    def self.audit
      # Trackable.included extends Customer with Trackable::ClassMethods.
      tracked_events.size # HOOK_EXTENDED_CLASS_METHOD
    end
  end
end
""",
    S + "shipment.rb": """\
module Shop
  module Serializable
    def to_payload
      { type: self.class.name }
    end
  end

  class Shipment
    def dispatch
      # extensions.rb includes Serializable into Shipment.
      to_payload # FOREIGN_INCLUDE
    end
  end
end
""",
    S + "extensions.rb": """\
Shop::Shipment.include(Shop::Serializable)
""",
    # 2026-12-03 (review): hooks that can change the hooked class, and includes that do not always run
    S + "hooks.rb": """\
module Shop
  module Dsl
    def config
      :dsl
    end
  end

  class HookBase
    def self.config
      :base
    end

    def self.events
      []
    end
  end

  module Auditable
    def self.prepended(base)
      base.extend(Dsl)
    end
  end

  class Invoice < HookBase
    prepend Auditable

    def self.setup
      config # PREPENDED_HOOK_EXTENDS
    end
  end

  module Eventful
    def self.included(base)
      base.class_attribute :events
    end
  end

  class Ticket < HookBase
    include Eventful

    def self.audit
      events # INCLUDED_HOOK_CALLS_ON_BASE
    end
  end

  module Conditional
    def self.included(base)
      base.extend(Dsl) if base.name
    end
  end

  class Parcel < HookBase
    include Conditional

    def self.setup
      config # INCLUDED_HOOK_CONDITIONAL_EXTEND
    end
  end

  module Manifest
    def to_manifest
      {}
    end
  end

  module TestManifest
    def to_manifest
      { test: true }
    end
  end

  class Crate
    include Manifest

    def ship
      to_manifest # FOREIGN_INCLUDE_IN_A_METHOD
    end
  end

  class Pallet
    include Manifest

    def ship
      to_manifest # FOREIGN_INCLUDE_IN_A_SPEC
    end
  end

  def self.install!
    Shop::Crate.include(Shop::TestManifest)
  end
end
""",
    "spec/support/pallet_patch.rb": """\
Shop::Pallet.include(Shop::TestManifest)
""",
    S + "catalog.rb": """\
module Shop
  class Catalog
    def find(term)
      Product.search(term) # CONCERN_BLOCK_CONSTANT
    end

    def page(slug)
      Product.find_by_slug(slug) # CONCERN_MODULE_CONSTANT
    end

    def everything
      Product.all # INHERITED_SINGLETON_CONSTANT
    end

    def latest_orders
      Order.recent # CONCERN_DEPENDENCY_CONSTANT
    end

    def price(text)
      Money.parse(text) # EXTEND_CONSTANT
    end

    def url_for(product)
      Text.slugify(product.name) # EXTEND_SELF_CONSTANT
    end

    def shelf_space(product)
      Geometry.area(product.width, product.depth) # MODULE_FUNCTION_CONSTANT
    end

    def discounts
      Product.discounted # CONCERN_NOT_INCLUDED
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
    repo = tmp_path_factory.mktemp("repo") / "shop"
    for rel, text in FILES.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg62-ruby-concerns-and-singleton-chains")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    return bundle["call_graph"]


def _edges(graph, marker):
    """{callee symbol: reason} of every resolved call on the marker's line."""
    path, line = _marker(marker)
    return {e["callee_symbol"]: e["reason"] for e in graph["edges"]
            if e["caller_symbol"].startswith(path + "#") and line in e["lines"]}


SEARCH = S + "searchable.rb#Shop::Searchable::ClassMethods#search"
FIND_BY_SLUG = S + "sluggable.rb#Shop::Sluggable::ClassMethods#find_by_slug"
RECENT = S + "timestamped.rb#Shop::Timestamped::ClassMethods#recent"
ARCHIVABLE = S + "archivable.rb#Shop::Archivable::ClassMethods#"
RECORD = S + "record.rb#Shop::Record."
AREA = S + "text.rb#Shop::Geometry#area"


@pytest.mark.parametrize("marker, target", [
    # `class_methods do ... end` of an included Concern
    ("CONCERN_BLOCK_BARE", SEARCH),
    ("CONCERN_BLOCK_CONSTANT", SEARCH),
    # `module ClassMethods` of an included Concern
    ("CONCERN_MODULE_BARE", FIND_BY_SLUG),
    ("CONCERN_MODULE_CONSTANT", FIND_BY_SLUG),
    ("CONCERN_OWN_CLASS_METHOD", ARCHIVABLE + "archived"),
    # Order includes Archivable only; Archivable includes the Concern Timestamped
    ("CONCERN_DEPENDENCY_CLASS_METHOD", RECENT),
    ("CONCERN_DEPENDENCY_CONSTANT", RECENT),
    # both Concerns define `stale`: the including Concern's own class methods extend the class last
    ("CONCERN_OWN_BEFORE_DEPENDENCY", ARCHIVABLE + "stale"),
])
def test_an_included_concern_extends_the_class_with_its_class_methods(graph, marker, target):
    assert _edges(graph, marker) == {target: "ruby_extended_module_method_call"}


@pytest.mark.parametrize("marker, target", [
    # `extend Parsing` then `extend StrictParsing`: the last extended module is searched first
    ("EXTEND_LAST_WINS", S + "parsing.rb#Shop::StrictParsing#parse"),
    ("EXTEND_CONSTANT", S + "parsing.rb#Shop::StrictParsing#parse"),
    # only Parsing defines `currency`
    ("EXTEND_BARE", S + "parsing.rb#Shop::Parsing#currency"),
    # Weight is extended in weight.rb (Parsing) and in weight_units.rb (Units); each name has one definer
    ("EXTEND_REOPENED_UNIT", S + "weight_units.rb#Shop::Units#unit"),
])
def test_an_extended_module_s_methods_are_class_methods(graph, marker, target):
    assert _edges(graph, marker) == {target: "ruby_extended_module_method_call"}


def test_a_class_reopened_in_two_files_is_extended_by_both(graph):
    assert _edges(graph, "EXTEND_REOPENED_PARSE") == {
        S + "parsing.rb#Shop::Parsing#parse": "ruby_extended_module_method_call",
        S + "weight_units.rb#Shop::Units#unit": "ruby_extended_module_method_call",
    }


@pytest.mark.parametrize("marker, targets", [
    ("INHERITED_SINGLETON_BARE", {RECORD + "all", RECORD + "table_name"}),
    ("INHERITED_SINGLETON_CONSTANT", {RECORD + "all"}),
])
def test_a_class_method_is_inherited_from_the_superclass(graph, marker, targets):
    assert _edges(graph, marker) == dict.fromkeys(targets, "ruby_inherited_singleton_method_call")


def test_extend_self_and_module_function_make_instance_methods_module_methods(graph):
    assert _edges(graph, "EXTEND_SELF_CONSTANT") == {S + "text.rb#Shop::Text#slugify": "ruby_extend_self_method_call"}
    assert _edges(graph, "MODULE_FUNCTION_CONSTANT") == {AREA: "ruby_module_function_call"}
    # inside the module the bare call is the same method
    assert set(_edges(graph, "MODULE_FUNCTION_BARE")) == {AREA}
    # the caller's class has a superclass that is no constant (`Struct.new(:width, :depth)`)
    assert _edges(graph, "STRUCT_SUBCLASS_CALL") == {AREA: "ruby_module_function_call"}


def test_class_methods_of_a_concern_the_class_does_not_include_are_no_target(graph):
    # Product includes Searchable and Sluggable, not Discountable
    assert not any(t.startswith(S + "discountable.rb#") for t in _edges(graph, "CONCERN_NOT_INCLUDED"))
    outside = [e for e in graph["edges"] if e["callee_symbol"].startswith(S + "discountable.rb#")
               and not e["caller_symbol"].startswith(S + "discountable.rb#")]
    assert outside == []


def test_lookalikes_are_never_a_target(graph):
    # LegacyParsing is extended by nobody; Importer's instance methods are never called
    lookalikes = (S + "parsing.rb#Shop::LegacyParsing#", S + "text.rb#Shop::Importer#")
    assert [e for e in graph["edges"] if e["callee_symbol"].startswith(lookalikes)] == []
    listed = [r for status in ("unresolved", "ambiguous", "external") for r in graph["diagnostics"][status]
              if any(p.startswith(lookalikes) for p in r.get("possible_callee_symbols") or ())]
    assert listed == []


@pytest.mark.parametrize("marker, target", [
    # a hook whose body changes nothing leaves subclasses exact
    ("INHERITED_HOOK_PARENT", S + "plugin.rb#Shop::Plugin.label"),
    # `def self.included(base) base.extend(ClassMethods) end`
    ("HOOK_EXTENDED_CLASS_METHOD", S + "trackable.rb#Shop::Trackable::ClassMethods#tracked_events"),
    # `Shop::Shipment.include(Shop::Serializable)` in another file
    ("FOREIGN_INCLUDE", S + "shipment.rb#Shop::Serializable#to_payload"),
])
def test_benign_hooks_and_foreign_includes_keep_ancestry_exact(graph, marker, target):
    assert set(_edges(graph, marker)) == {target}


@pytest.mark.parametrize("marker, wrong", [
    # a `prepended` hook's `base.extend(X)` is not applied, so the prepender's singleton chain is open
    ("PREPENDED_HOOK_EXTENDS", S + "hooks.rb#Shop::HookBase.config"),
    # `base.class_attribute :events` defines `events` on the includer
    ("INCLUDED_HOOK_CALLS_ON_BASE", S + "hooks.rb#Shop::HookBase.events"),
    # `base.extend(Dsl) if ..` may or may not have run
    ("INCLUDED_HOOK_CONDITIONAL_EXTEND", S + "hooks.rb#Shop::HookBase.config"),
    # an include inside a method, or in a spec file, does not always run
    ("FOREIGN_INCLUDE_IN_A_METHOD", S + "hooks.rb#Shop::TestManifest#to_manifest"),
    ("FOREIGN_INCLUDE_IN_A_SPEC", S + "hooks.rb#Shop::TestManifest#to_manifest"),
])
def test_a_hook_or_include_that_may_change_a_class_leaves_it_open(graph, marker, wrong):
    assert wrong not in _edges(graph, marker), _edges(graph, marker)


DYN_FILES = {
    "lib/app.rb": """\
module Helpers
  def body
    1
  end
end

class App
  include Helpers

  def call
    route # D-OWN-INSTANCE
    body # D-MIXIN-AFTER-HOLE
  end

  def route
    2
  end

  class << self
    def get(path)
      path
    end

    def helpers(*extensions)
      include(*extensions)
    end

    def register(*extensions)
      extensions.each do |extension|
        extend extension
      end
    end

    def setup
      get "/" # D-OWN-SINGLETON
    end
  end
end

class Sub < App
  def self.boot
    get "/x" # D-INHERITED-SINGLETON
  end

  def run
    route # D-INHERITED-INSTANCE
  end
end

""",
    "test/test_helper.rb": """\
class App
  include Comparable
end
""",
}


def test_a_dynamic_include_or_extend_opens_the_chain_after_the_class_s_own_level(tmp_path_factory):
    """2026-12-11: `include(*mods)` in a class method and `extend ext` in a class method (also inside an ordinary `each`
    block) put the unknown module right after the class's own level; its own instance and singleton methods still resolve,
    a mixin's method behind the hole does not. A test file reopening the
    class (test/test_helper.rb) does not shape its chain."""
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "dyn"
    for rel, text in DYN_FILES.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg62-dyn")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]

    def edges(marker):
        line = next(i for i, ln in enumerate(DYN_FILES["lib/app.rb"].split("\n"), 1) if ln.endswith("# " + marker))
        return {e["callee_symbol"] for e in cg["edges"] if e["caller_symbol"].startswith("lib/app.rb#") and line in e["lines"]}

    assert edges("D-OWN-INSTANCE") == {"lib/app.rb#App#route"}
    assert edges("D-OWN-SINGLETON") == {"lib/app.rb#App.get"}
    assert edges("D-MIXIN-AFTER-HOLE") == set()
    assert edges("D-INHERITED-SINGLETON") == {"lib/app.rb#App.get"}
    assert edges("D-INHERITED-INSTANCE") == {"lib/app.rb#App#route"}
