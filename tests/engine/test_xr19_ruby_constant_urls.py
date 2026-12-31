# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Ruby clients: a URL built from constants joins (REMEDIATION_PLAN Phase 7, step 5: "Ruby: ... a URL
built from a constant"; step 6: "Open: the other languages").

    class OrderClient
      BASE = "http://localhost:8000"
      ORDERS = "#{BASE}/api/orders"
      def list = HTTParty.get(ORDERS)          HTTParty.post(BASE + "/api/orders")       Urls::ORDERS

The Ruby helper wrote every piece of a URL that is not a literal as `{?}`, so a constant never joined. It now
writes a constant read as a token and lists each file's constant assignments; the adapter reads a token through
Ruby's lexical scopes (the class, its enclosing modules, the top level). A constant assigned twice, or to a value
that is not a URL text, stays unknown.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
CLIENT = "app/services/order_client.rb"
FILES = {
    "server/requirements.txt": "fastapi==0.110.0\n",
    SERVER: """\
from fastapi import FastAPI

app = FastAPI()


@app.get("/api/orders")
def list_orders():
    return []


@app.post("/api/orders")
def create_order():
    return {}
""",
    "Gemfile": 'source "https://rubygems.org"\ngem "httparty"\ngem "faraday"\n',
    "app/services/urls.rb": """\
module Urls
  HOST = "http://localhost:8000"
  ORDERS = HOST + "/api/orders"
end

TWICE = "http://localhost:8000"
TWICE = "http://localhost:9000"
FROM_ENV = ENV.fetch("ORDERS_URL")
""",
    CLIENT: """\
require "net/http"
require "httparty"
require "faraday"

module Shop
  ROOT = "http://localhost:8000"

  class OrderClient
    BASE = "http://localhost:8000"
    ORDERS = "#{BASE}/api/orders"

    def interp; HTTParty.get("#{BASE}/api/orders"); end # INTERPOLATED
    def concat; HTTParty.post(BASE + "/api/orders"); end # CONCAT
    def const; Net::HTTP.get(URI(ORDERS)); end # CONSTANT-OF-CONSTANT
    def other; HTTParty.get(Urls::ORDERS); end # OTHER-MODULE
    def outer; HTTParty.get("#{ROOT}/api/orders"); end # ENCLOSING-MODULE
    def conn
      c = Faraday.new(url: BASE)
      c.post("/api/orders") # FARADAY-BASE-CONSTANT
    end

    def twice; HTTParty.get("#{TWICE}/api/orders"); end # ASSIGNED-TWICE
    def env; HTTParty.get("#{FROM_ENV}/api/orders"); end # NOT-A-URL-TEXT
    def missing; HTTParty.get("#{NOWHERE}/api/orders"); end # NOT-FOUND
    def top_only; HTTParty.get("#{::BASE}/api/orders"); end # ROOT-ANCHORED
  end
end
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr19")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr19-ruby-constants")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("# " + marker))
    hits = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker, handler", [
    ("INTERPOLATED", "list_orders"),
    ("CONCAT", "create_order"),
    ("CONSTANT-OF-CONSTANT", "list_orders"),
    ("OTHER-MODULE", "list_orders"),
    ("ENCLOSING-MODULE", "list_orders"),
    ("FARADAY-BASE-CONSTANT", "create_order"),
])
def test_a_url_of_constants_joins(calls, marker, handler):
    row = _at(calls, marker)
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == SERVER and row["server"]["handler"].rsplit("#", 1)[-1] == handler, row


@pytest.mark.parametrize("marker", ["ASSIGNED-TWICE", "NOT-A-URL-TEXT", "NOT-FOUND", "ROOT-ANCHORED"])
def test_a_constant_that_is_not_one_url_never_joins(calls, marker):
    row = _at(calls, marker)
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
