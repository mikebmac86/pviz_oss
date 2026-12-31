# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk, Ruby `Net::HTTP.start` blocks (REMEDIATION_PLAN Phase 7, step 5, "Not covered: Ruby: `Net::HTTP.start`
blocks").

    Net::HTTP.start("localhost", 8000) { |http| http.get("/api/orders") }

The block's parameter is the started instance; its host and port are the base of the paths requested on it
inside the block. A host that is not readable leaves the base unknown (partial).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
CLIENT = "app/services/orders.rb"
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
    "Gemfile": 'source "https://rubygems.org"\n',
    CLIENT: """\
require "net/http"

class Orders
  HOST = "localhost"

  def list
    Net::HTTP.start("localhost", 8000) do |http|
      http.get("/api/orders") # START-GET
    end
  end

  def create
    Net::HTTP.start(HOST, 8000) { |conn| conn.post("/api/orders", "{}") } # START-POST-CONSTANT-HOST
  end

  def unknown(host)
    Net::HTTP.start(host, 8000) { |http| http.get("/api/orders") } # START-UNKNOWN-HOST
  end
end
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr31")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr31-ruby-net-http-start")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _hits(calls, marker):
    line = next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.endswith("# " + marker))
    return [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == line]


@pytest.mark.parametrize("marker, handler", [("START-GET", "list_orders"), ("START-POST-CONSTANT-HOST", "create_order")])
def test_a_request_in_a_start_block_joins(calls, marker, handler):
    hits = _hits(calls, marker)
    assert len(hits) == 1 and hits[0]["status"] == "EXACT", hits
    assert hits[0]["server"]["handler"].rsplit("#", 1)[-1] == handler, hits[0]


def test_an_unknown_host_is_partial(calls):
    hits = _hits(calls, "START-UNKNOWN-HOST")
    assert len(hits) == 1 and (hits[0]["status"], hits[0]["reason"]) == ("UNRESOLVED", "partial_key"), hits
