# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Ruby: Net::HTTP, Faraday, HTTParty and RestClient calls meet the routes that serve them
(REMEDIATION_PLAN Phase 7, step 5).

The Ruby extractor recorded no call arguments, so a Ruby client had no URL. It now records, for a call named
like an HTTP request, what is readable of its arguments (a literal, an interpolated string or a concatenation
with a marker for each piece that is not a literal, `URI("..")` of one of those) and, per class, a direct
`include HTTParty` with its `base_uri` literal.

A client is the constant the call is made on (when the repository declares no class of that name), a local the
helper's receiver-binding evidence traces to `Faraday.new` / `Net::HTTP.new`, or a class that includes HTTParty.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

CONTROLLER = "app/controllers/orders_controller.rb"
CLIENT = "app/services/order_client.rb"
MIXIN = "app/services/orders_api.rb"
LOOKALIKE = "app/services/lookalike.rb"
FILES = {
    "Gemfile": 'source "https://rubygems.org"\ngem "rails"\ngem "faraday"\ngem "httparty"\ngem "rest-client"\n',
    "config/routes.rb": """\
Rails.application.routes.draw do
  get "/api/orders", to: "orders#index"
  get "/api/orders/:id", to: "orders#show"
  post "/api/orders", to: "orders#create"
  delete "/api/orders/:id", to: "orders#destroy"
end
""",
    "app/controllers/application_controller.rb": "class ApplicationController < ActionController::Base\nend\n",
    CONTROLLER: """\
class OrdersController < ApplicationController
  def index; end
  def show; end
  def create; end
  def destroy; end
end
""",
    CLIENT: """\
require "net/http"

class OrderClient
  def initialize(host)
    @host = host
  end

  def list
    Net::HTTP.get(URI("http://localhost:3000/api/orders")) # NET-GET-URI
  end

  def create(data)
    Net::HTTP.post(URI.parse("http://localhost:3000/api/orders"), data) # NET-POST-URI-PARSE
  end

  def net_instance
    http = Net::HTTP.new("localhost", 3000)
    http.get("/api/orders") # NET-INSTANCE-HOST-IS-A-VALUE
  end

  def faraday
    Faraday.get("http://localhost:3000/api/orders") # FARADAY-GET
  end

  def faraday_connection
    conn = Faraday.new(url: "http://localhost:3000")
    conn.delete("/api/orders/7") # FARADAY-CONNECTION
  end

  def faraday_configured
    conn = Faraday.new(url: @host)
    conn.get("/api/orders") # FARADAY-CONNECTION-BASE-UNKNOWN
  end

  def httparty(id)
    HTTParty.get("http://localhost:3000/api/orders/#{id}") # HTTPARTY-INTERPOLATED-SEGMENT
  end

  def rest
    RestClient.post("http://localhost:3000/api/orders", {}) # REST-POST
  end

  def rest_execute
    RestClient::Request.execute(method: :get, url: "http://localhost:3000/api/orders/7") # REST-EXECUTE
  end

  def rest_execute_any(verb)
    RestClient::Request.execute(method: verb, url: "http://localhost:3000/api/orders") # REST-EXECUTE-METHOD-UNKNOWN
  end

  def host_unknown
    Faraday.get(@host + "/api/orders") # FARADAY-HOST-UNKNOWN
  end

  def elsewhere
    Faraday.get("https://api.github.com/orgs/acme") # FARADAY-EXTERNAL
  end

  def dynamic(url)
    Faraday.get(url) # FARADAY-PARAMETER
  end
end
""",
    MIXIN: """\
class OrdersApi
  include HTTParty
  base_uri "http://localhost:3000"

  def self.all
    get("/api/orders") # MIXIN-CLASS-METHOD
  end

  def one
    self.class.get("/api/orders/7") # MIXIN-SELF-CLASS
  end
end

class Elsewhere
  def run
    OrdersApi.post("/api/orders") # MIXIN-THROUGH-THE-CLASS
  end
end
""",
    # a class of the repository named like a client, and a local that is not a client
    "lib/excon.rb": """\
class Excon
  def self.get(url)
    url
  end
end
""",
    LOOKALIKE: """\
class Lookalike
  def own
    Excon.get("http://localhost:3000/api/orders") # OWN-CLASS
  end

  def cache
    store = Hash.new
    store.delete("/api/orders/7") # LOCAL-NOT-A-CLIENT
  end

  def get(path)
    path
  end

  def plain
    get("/api/orders") # OWN-METHOD
  end
end
""",
}


def _line(rel, marker):
    return next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if ln.rstrip().endswith("# " + marker))


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr05")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr05-ruby-clients")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker, rel=CLIENT):
    hits = [c for c in calls if c["client"]["file"] == rel and c["client"]["line"] == _line(rel, marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


def _handler(row):
    assert row["status"] == "EXACT", row
    return row["server"]["handler"].rsplit("#", 1)[-1]


@pytest.mark.parametrize("rel,marker,handler", [
    (CLIENT, "NET-GET-URI", "index"),
    (CLIENT, "NET-POST-URI-PARSE", "create"),
    (CLIENT, "FARADAY-GET", "index"),
    (CLIENT, "FARADAY-CONNECTION", "destroy"),     # the path is relative to Faraday.new(url: "..")
    (CLIENT, "REST-POST", "create"),
    (CLIENT, "REST-EXECUTE", "show"),              # method: and url: keywords
    (MIXIN, "MIXIN-CLASS-METHOD", "index"),        # `get` of a class that includes HTTParty, with its base_uri
    (MIXIN, "MIXIN-SELF-CLASS", "show"),
    (MIXIN, "MIXIN-THROUGH-THE-CLASS", "create"),
])
def test_a_client_call_joins_the_route_that_serves_it(calls, rel, marker, handler):
    row = _at(calls, marker, rel)
    assert _handler(row) == handler, row
    assert row["server"]["handler"].startswith(CONTROLLER) and row["client"]["language"] == "ruby"


def test_the_caller_is_the_method_that_makes_the_call(calls):
    assert _at(calls, "NET-GET-URI")["client"]["caller_symbol"] == f"{CLIENT}#OrderClient#list"
    assert _at(calls, "MIXIN-CLASS-METHOD", MIXIN)["client"]["caller_symbol"] == f"{MIXIN}#OrdersApi.all"


def test_an_unknown_base_never_joins_as_exact(calls):
    for marker in ("NET-INSTANCE-HOST-IS-A-VALUE", "FARADAY-CONNECTION-BASE-UNKNOWN", "FARADAY-HOST-UNKNOWN"):
        row = _at(calls, marker)
        assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
        assert row["attributes"]["base"] == "dynamic" and row["attributes"]["path"].endswith("/api/orders")


def test_an_interpolated_segment_lists_the_route_and_does_not_join(calls):
    row = _at(calls, "HTTPARTY-INTERPOLATED-SEGMENT")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
    assert len(row["pattern_candidates"]) == 1


def test_an_unknown_method_is_not_a_get(calls):
    row = _at(calls, "REST-EXECUTE-METHOD-UNKNOWN")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
    assert row["attributes"]["method"] == "*" and row["attributes"]["method_status"] == "UNRESOLVED"


def test_a_url_of_another_host_is_external_and_a_parameter_is_dynamic(calls):
    row = _at(calls, "FARADAY-EXTERNAL")
    assert (row["status"], row["reason"]) == ("EXTERNAL", "external_url"), row
    row = _at(calls, "FARADAY-PARAMETER")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "dynamic_expression"), row


def test_a_repository_class_a_plain_local_and_an_own_method_are_not_clients(calls):
    assert not [c for c in calls if c["client"]["file"] == LOOKALIKE]
