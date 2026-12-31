# SPDX-License-Identifier: AGPL-3.0-only
# frozen_string_literal: true

# HttpClientExtractor (cross-talk, 2026-11-13): what is readable of an HTTP request's arguments, the classes that
# include HTTParty with their base_uri, and reads of ENV with a literal name.
require_relative "helper"

class HttpArgumentsTest < Minitest::Test
  SRC = <<~'RUBY'
    require "net/http"

    class Client
      BASE = "http://localhost:3000"

      def go(id, host, url, verb)
        Faraday.get("http://localhost:3000/orders") # LITERAL
        Faraday.get("http://localhost:3000/orders/#{id}") # INTERPOLATED
        Faraday.get(host + "/orders") # CONCAT-UNKNOWN-LEFT
        Faraday.get("http://x" + "/orders" + "/" + "7") # CONCAT-LITERALS
        Faraday.get(BASE + "/orders") # CONCAT-CONSTANT
        Net::HTTP.get(URI("http://localhost:3000/orders")) # URI-CALL
        Net::HTTP.post(URI.parse("http://localhost:3000/orders"), "{}") # URI-PARSE
        Faraday.get(url) # PARAMETER
        RestClient::Request.execute(method: :post, url: "http://localhost:3000/orders") # KEYWORDS
        RestClient::Request.execute(method: verb, url: url) # KEYWORDS-UNREADABLE
        Faraday.new(url: "http://localhost:3000") # FACTORY
        conn.delete(:orders) # SYMBOL
        Faraday.get("http://localhost:3000/orders", { page: 1 }, { "Accept" => "json" }) # EXTRA-ARGS
        items.select("x") # NOT-A-REQUEST-NAME
        cache.get # NO-ARGUMENTS
      end
    end
  RUBY

  def setup
    @record = extract(SRC)
  end

  def http(marker, name)
    call_at(@record, "Client#go", name, line_of(SRC, marker))["http"]
  end

  def test_a_string_literal_is_the_url
    assert_equal({ "args" => ["http://localhost:3000/orders"] }, http("LITERAL", "get"))
  end

  def test_an_interpolation_is_a_placeholder
    assert_equal ["http://localhost:3000/orders/{?}"], http("INTERPOLATED", "get")["args"]
  end

  def test_a_concatenation_keeps_its_literal_pieces
    assert_equal ["{?}/orders"], http("CONCAT-UNKNOWN-LEFT", "get")["args"]
    assert_equal ["http://x/orders/7"], http("CONCAT-LITERALS", "get")["args"]
    # a constant is not resolved by the extractor: a token Python reads through string_consts (Phase 7)
    assert_equal ["{const:BASE}/orders"], http("CONCAT-CONSTANT", "get")["args"]
  end

  def test_uri_and_uri_parse_are_unwrapped
    assert_equal ["http://localhost:3000/orders"], http("URI-CALL", "get")["args"]
    assert_equal ["http://localhost:3000/orders", "{}"], http("URI-PARSE", "post")["args"]
  end

  def test_an_unreadable_argument_is_nil_and_a_call_with_nothing_readable_has_no_payload
    assert_nil http("PARAMETER", "get")
    assert_nil http("KEYWORDS-UNREADABLE", "execute")
  end

  def test_the_url_method_and_base_url_keywords_are_read
    assert_equal({ "args" => [], "kw" => { "method" => ":post", "url" => "http://localhost:3000/orders" } },
                 http("KEYWORDS", "execute"))
    assert_equal({ "args" => [], "kw" => { "url" => "http://localhost:3000" } }, http("FACTORY", "new"))
  end

  def test_a_symbol_is_marked_as_one
    assert_equal [":orders"], http("SYMBOL", "delete")["args"]
  end

  def test_an_explicit_hash_argument_is_read_as_options_not_as_a_positional_value
    assert_equal({ "args" => ["http://localhost:3000/orders"] }, http("EXTRA-ARGS", "get"))
  end

  def test_only_request_names_carry_a_payload
    assert_nil http("NOT-A-REQUEST-NAME", "select")
    assert_nil http("NO-ARGUMENTS", "get")
  end
end

class HttpartyOwnersTest < Minitest::Test
  def owners(source)
    Array(extract(source).dig("rails", "dsl", "http_clients"))
  end

  def test_a_class_including_httparty_with_a_literal_base_uri
    got = owners(<<~RUBY)
      module Shop
        class OrdersApi
          include HTTParty
          base_uri "http://localhost:3000"
        end
      end
    RUBY
    assert_equal 1, got.size
    assert_equal "Shop::OrdersApi", got[0]["owner"]
    assert_equal true, got[0]["httparty"]
    assert_equal "http://localhost:3000", got[0]["base_uri"]
    assert_equal true, got[0]["base_uri_declared"]
  end

  def test_a_base_uri_that_is_not_readable_is_declared_without_a_value
    got = owners(<<~'RUBY')
      class Api
        include ::HTTParty
        base_uri ENV["API_URL"]
      end
    RUBY
    assert_nil got[0]["base_uri"]
    assert_equal true, got[0]["base_uri_declared"]
  end

  def test_two_base_uri_statements_name_no_base
    got = owners(<<~RUBY)
      class Api
        include HTTParty
        base_uri "http://a"
        base_uri "http://b"
      end
    RUBY
    assert_nil got[0]["base_uri"]
  end

  def test_only_a_direct_include_counts
    assert_empty owners(<<~RUBY)
      class Api
        def self.setup
          include HTTParty
        end
      end

      class Other
        include Comparable
      end
    RUBY
  end

  def test_an_absolute_constant_path_restarts_the_nesting
    got = owners(<<~RUBY)
      module Outer
        class ::Top
          include HTTParty
        end
      end
    RUBY
    assert_equal ["Top"], got.map { |o| o["owner"] }
  end
end

class EnvReadsTest < Minitest::Test
  SRC = <<~'RUBY'
    class Config
      def read(name)
        ENV["DATABASE_URL"] # BRACKET
        ENV.fetch("API_KEY") # FETCH
        ENV.fetch("PORT", "3000") # FETCH-DEFAULT
        ::ENV["ROOTED"] # ROOTED
        ENV[name] # COMPUTED
        Settings["NOT_ENV"] # OTHER-CONSTANT
        ENV.key?("FLAG") # OTHER-METHOD
      end
    end
  RUBY

  def env(marker, name)
    call_at(extract(SRC), "Config#read", name, line_of(SRC, marker))["env"]
  end

  def test_literal_names_are_read
    assert_equal "DATABASE_URL", env("BRACKET", "[]")
    assert_equal "API_KEY", env("FETCH", "fetch")
    assert_equal "PORT", env("FETCH-DEFAULT", "fetch")
    assert_equal "ROOTED", env("ROOTED", "[]")
  end

  def test_anything_else_is_not_a_read
    assert_nil env("COMPUTED", "[]")
    assert_nil env("OTHER-CONSTANT", "[]")
    assert_nil env("OTHER-METHOD", "key?")
  end
end

class StringConstantsTest < Minitest::Test
  SRC = <<~'RUBY'
    ROOT = "http://localhost:3000"

    module Shop
      class Client
        BASE = "#{ROOT}/api"
        ORDERS = BASE + "/orders"
        PATH = Shop::Paths::ORDERS
        ENV_URL = ENV.fetch("URL")
        COUNTER ||= "x"

        def go
          Faraday.get("#{BASE}/orders") # EMBEDDED
          Faraday.get(::ROOT) # ROOT-ANCHORED
          local = "not a constant"
        end
      end
    end
  RUBY

  def setup
    @record = extract(SRC)
    @consts = Array(@record.dig("rails", "dsl", "string_consts"))
  end

  def test_constant_assignments_are_listed_with_their_lexical_owner_and_url_text
    assert_equal [
      { "owner" => "", "name" => "ROOT", "text" => "http://localhost:3000" },
      { "owner" => "Shop::Client", "name" => "BASE", "text" => "{const:ROOT}/api" },
      { "owner" => "Shop::Client", "name" => "ORDERS", "text" => "{const:BASE}/orders" },
      { "owner" => "Shop::Client", "name" => "PATH", "text" => "{const:Shop::Paths::ORDERS}" },
      { "owner" => "Shop::Client", "name" => "ENV_URL", "text" => nil },
      { "owner" => "Shop::Client", "name" => "COUNTER", "text" => nil }
    ], @consts
  end

  def test_a_constant_inside_an_interpolation_or_root_anchored_is_a_token
    assert_equal ["{const:BASE}/orders"], call_at(@record, "Shop::Client#go", "get", line_of(SRC, "EMBEDDED"))["http"]["args"]
    assert_equal ["{const:::ROOT}"], call_at(@record, "Shop::Client#go", "get", line_of(SRC, "ROOT-ANCHORED"))["http"]["args"]
  end
end
