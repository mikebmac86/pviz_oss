# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk: a client URL with an unknown base lists the routes it could reach, and never joins
(REMEDIATION_PLAN Phase 7, decision 4).

`fetch(`${API}/api/orders`)` is how most front ends call their own back end: the host (and often a path prefix)
is configuration. Such a call was reported UNRESOLVED `partial_key` with nothing else, so the most common
client of a repository pointed nowhere. It now lists as `pattern_candidates` the routes whose path is the
client's path or ends with it at a segment boundary, for the client's method, routes with the same path first.

It stays UNRESOLVED: the base is not known, so no relation and no dependency is made from it.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

WEB = "web/src/api.ts"
FILES = {
    "server/requirements.txt": "fastapi==0.110.0\n",
    "server/main.py": """\
from fastapi import FastAPI

app = FastAPI()


@app.get("/api/orders")
def list_orders():
    return []


@app.post("/api/orders")
def create_order():
    return {}


@app.get("/api/orders/{order_id}")
def get_order(order_id: str):
    return {}


@app.get("/v2/api/orders")
def list_orders_v2():
    return []


@app.get("/health")
def health():
    return "ok"
""",
    "web/package.json": '{"name": "web", "version": "1.0.0"}\n',
    WEB: """\
const API = process.env.API_URL;

export async function list() {
  return fetch(`${API}/api/orders`); // SAME-PATH-FIRST
}

export async function listShort() {
  return fetch(`${API}/orders`); // BASE-HOLDS-A-PREFIX
}

export async function create(body: string) {
  return fetch(`${API}/api/orders`, { method: "POST", body }); // METHOD-FILTERS
}

export async function one(id: string) {
  return fetch(`${API}/api/orders/${id}`); // PARAMETER-SEGMENT
}

export async function anything(path: string) {
  return fetch(`${API}/${path}`); // NO-LITERAL-SEGMENT
}

export async function nothing() {
  return fetch(`${API}/api/invoices`); // NO-SUCH-ROUTE
}

export async function glued() {
  return fetch(`${API}/api/orders-${Date.now()}`); // DYNAMIC-INSIDE-A-SEGMENT
}
""",
}


def _line(marker):
    return next(i for i, ln in enumerate(FILES[WEB].splitlines(), 1) if ln.rstrip().endswith("// " + marker))


@pytest.fixture(scope="module")
def xr(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr06")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr06-unknown-base")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]


def _at(xr, marker):
    hits = [c for c in xr["calls"] if c["client"]["file"] == WEB and c["client"]["line"] == _line(marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


def _names(row):
    return [c.split("#", 1)[1].split(":", 1)[0] for c in row.get("pattern_candidates") or []]


def test_routes_with_the_same_path_come_first_then_longer_ones(xr):
    assert _names(_at(xr, "SAME-PATH-FIRST")) == ["list_orders", "list_orders_v2"]


def test_a_base_that_holds_a_path_prefix_reaches_the_longer_routes(xr):
    assert _names(_at(xr, "BASE-HOLDS-A-PREFIX")) == ["list_orders", "list_orders_v2"]


def test_only_routes_of_the_clients_method_are_candidates(xr):
    assert _names(_at(xr, "METHOD-FILTERS")) == ["create_order"]


def test_a_dynamic_segment_matches_a_route_parameter(xr):
    assert _names(_at(xr, "PARAMETER-SEGMENT")) == ["get_order"]


@pytest.mark.parametrize("marker", ["NO-LITERAL-SEGMENT", "NO-SUCH-ROUTE", "DYNAMIC-INSIDE-A-SEGMENT"])
def test_a_path_that_says_nothing_or_matches_nothing_has_no_candidates(xr, marker):
    assert "pattern_candidates" not in _at(xr, marker)


def test_an_unknown_base_is_never_a_join(xr):
    for marker in ("SAME-PATH-FIRST", "BASE-HOLDS-A-PREFIX", "METHOD-FILTERS", "PARAMETER-SEGMENT"):
        row = _at(xr, marker)
        assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key") and "server" not in row, row
    assert xr["relations"] == [] and xr["summary"]["calls_by_status"]["EXACT"] == 0
