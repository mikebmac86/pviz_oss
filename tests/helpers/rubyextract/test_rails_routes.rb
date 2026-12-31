# SPDX-License-Identifier: AGPL-3.0-only
# frozen_string_literal: true

# RailsDslExtractor: routes files of a Rails app and the route items the Python Rails adapter turns into
# registrations.
require_relative "helper"

class RailsRoutesTest < Minitest::Test
  ROUTES = <<~'RUBY'
    Rails.application.routes.draw do
      get "/status", to: "health#show" # GET-TO
      post "/webhooks/stripe" => "webhooks#stripe" # HASH-ROCKET
      resources :orders, only: [:index, :show] # RESOURCES
      namespace :admin do
        resources :users # NAMESPACED
      end
      draw(:partners) # DRAW
    end
  RUBY

  def routes
    record = extract(ROUTES, path: "config/routes.rb", files: { "app/models/.keep" => "" })
    Array(record.dig("rails", "dsl", "routes"))
  end

  def route_at(marker)
    hits = routes.select { |r| r.dig("loc", "line") == line_of(ROUTES, marker) }
    assert_equal 1, hits.size, "routes on #{marker}: #{routes.map { |r| [r['kind'], r.dig('loc', 'line')] }}"
    hits.first
  end

  def test_a_route_with_to_names_its_path_and_action
    r = route_at("GET-TO")
    assert_equal "get", r["kind"]
    assert_equal "/status", r["path"]
    assert_equal "health#show", r["to"]
  end

  def test_a_hash_rocket_route_keeps_its_path
    # fixed 2026-11-13: the path was taken from the first argument, which is the hash here, and recorded as "/"
    r = route_at("HASH-ROCKET")
    assert_equal "/webhooks/stripe", r["path"]
    assert_equal "webhooks#stripe", r["to"]
  end

  def test_resources_keep_their_names_and_options
    r = route_at("RESOURCES")
    assert_equal "resources", r["kind"]
    assert_equal ["orders"], r["names"]
  end

  def test_a_route_inside_a_namespace_is_scoped_with_its_module
    r = route_at("NAMESPACED")
    assert_equal "admin", r["scope_module"]
  end

  def test_a_draw_call_names_its_file
    r = route_at("DRAW")
    assert_equal "draw", r["kind"]
    assert_equal ["partners"], r["names"]
  end

  def test_a_file_that_is_not_a_routes_file_has_no_routes
    record = extract(ROUTES, path: "lib/not_routes.rb")
    assert_empty Array(record.dig("rails", "dsl", "routes"))
  end
end
