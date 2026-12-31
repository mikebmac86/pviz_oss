# SPDX-License-Identifier: AGPL-3.0-only
# frozen_string_literal: true

# CallExtractor / DeclarationExtractor / AncestryExtractor: the call records, declarations and mixin facts the
# Ruby call graph is built from.
require_relative "helper"

class CallRecordsTest < Minitest::Test
  SRC = <<~'RUBY'
    class Ledger < Base
      def post(entry)
        total(entry) # BARE
        self.audit # SELF
        AuditLog.info(entry) # CONSTANT
        Shop::Mailer.deliver # CONSTANT-PATH
        @store.save(entry) # IVAR
        entry.amount # LOCAL
        build(entry).run # CHAINED
        Report.new(entry).render # CONSTRUCTED
        new.reset # CONSTRUCTED-SELF
        public_send(:total, entry) # DYNAMIC
        instance_eval { helper } # REBOUND
        [1, 2].each { |x| total(x) } # PLAIN-BLOCK
        require "json"
      end
    end
  RUBY

  def setup
    @record = extract(SRC)
  end

  def at(marker, name)
    call_at(@record, "Ledger#post", name, line_of(SRC, marker))
  end

  def test_receiver_kind_and_call_form
    {
      "BARE" => ["total", nil, "bare_call"],
      "SELF" => ["audit", "self", "self_receiver"],
      "CONSTANT" => ["info", "constant", "constant_receiver"],
      "IVAR" => ["save", "ivar", "ivar_receiver"],
      "LOCAL" => ["amount", "local", "local_receiver"],
    }.each do |marker, (name, kind, form)|
      c = at(marker, name)
      kind.nil? ? assert_nil(c["receiver_kind"], marker) : assert_equal(kind, c["receiver_kind"], marker)
      assert_equal form, c["call_form"], marker
    end
    assert_equal "Shop::Mailer", at("CONSTANT-PATH", "deliver")["receiver"]
    assert_equal "chained_call", at("CHAINED", "run")["call_form"]
  end

  def test_a_receiver_built_right_there_names_its_class
    assert_equal "Report", at("CONSTRUCTED", "render")["receiver_constructed"]
    assert_equal "self", at("CONSTRUCTED-SELF", "reset")["receiver_constructed"]
    assert_nil at("CHAINED", "run")["receiver_constructed"]
  end

  def test_a_dynamic_send_keeps_its_source
    c = at("DYNAMIC", "public_send")
    assert_equal true, c["dynamic"]
    assert_equal "public_send", c["call_form"]
    assert_equal "public_send(:total, entry)", c["raw"]
  end

  def test_calls_in_a_self_rebinding_block_are_marked_and_ordinary_blocks_are_not
    assert_equal true, at("REBOUND", "helper")["self_rebound"]
    assert_nil at("PLAIN-BLOCK", "total")["self_rebound"]
  end

  def test_require_and_language_keywords_are_not_calls
    refute(calls_of(@record, "Ledger#post").any? { |c| c["method"] == "require" })
  end

  def test_every_call_has_a_location
    calls_of(@record, "Ledger#post").each { |c| assert_kind_of Integer, c.dig("loc", "line") }
  end
end

class MethodsAndScopesTest < Minitest::Test
  SRC = <<~'RUBY'
    module Shop
      class Order
        def total; end

        def self.build
          new
        end

        class << self
          def find; end
        end

        private

        def secret; end
      end
    end

    puts "top level"
  RUBY

  def setup
    @record = extract(SRC)
  end

  def method_named(fq)
    @record["methods"].find { |m| m["fq_name"] == fq } || flunk("no #{fq}: #{@record['methods'].map { |m| m['fq_name'] }}")
  end

  def test_instance_and_singleton_methods_are_named_by_their_owner
    assert_equal "instance", method_named("Shop::Order#total")["owner_context"]
    assert_equal "singleton", method_named("Shop::Order.build")["owner_context"]
    assert_equal "singleton", method_named("Shop::Order.find")["owner_context"]
  end

  def test_visibility_and_lexical_nesting
    assert_equal "private", method_named("Shop::Order#secret")["visibility"]
    assert_equal "public", method_named("Shop::Order#total")["visibility"]
    assert_equal ["Shop::Order", "Shop"], method_named("Shop::Order#total")["lexical_nesting"]
  end

  def test_top_level_calls_belong_to_the_file
    assert(calls_of(@record).any? { |c| c["method"] == "puts" })
    refute(calls_of(@record).any? { |c| c["method"] == "new" }, "a method body's calls are not top-level calls")
  end

  def test_declarations_name_classes_and_modules
    got = @record["declarations"].map { |d| [d["kind"], d["fq_name"]] }
    assert_includes got, ["module", "Shop"]
    assert_includes got, ["class", "Shop::Order"]
  end
end

class SuperAndAncestryTest < Minitest::Test
  SRC = <<~'RUBY'
    class Report < Base
      include Printable
      prepend Audited
      extend Finders

      def render(page)
        super # FORWARDING
        super(page) # EXPLICIT
        define_method(:x) { super() } # REBOUND
      end
    end
  RUBY

  def test_super_sites_of_the_def_itself
    record = extract(SRC)
    render = record["methods"].find { |m| m["fq_name"] == "Report#render" }
    lines = render["super_calls"].map { |s| [s.dig("loc", "line"), s["forwarding"]] }
    assert_equal [[line_of(SRC, "FORWARDING"), true], [line_of(SRC, "EXPLICIT"), nil]], lines
  end

  def test_mixins_are_recorded_on_the_declaration
    decl = extract(SRC)["declarations"].find { |d| d["fq_name"] == "Report" }
    assert_equal ["Printable"], decl["includes"]
    assert_equal ["Audited"], decl["prepends"]
    assert_equal ["Finders"], decl["extends"]
  end
end
