# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk clients: RTK Query endpoint definitions are client sites (REMEDIATION_PLAN Phase 7, step 5).

    export const api = createApi({
      baseQuery: fetchBaseQuery({ baseUrl: "/api" }),
      endpoints: (build) => ({
        getOrders: build.query({ query: () => "/orders" }),
        addOrder: build.mutation({ query: (order) => ({ url: "/orders", method: "POST", body: order }) }),
      }),
    });

Each `build.query` / `build.mutation` inside the `endpoints` function of a `createApi` imported from
`@reduxjs/toolkit/query` (or `/query/react`) is an HTTP client site: the url (the `query` function's returned
string, or its `url` field) under the api's `fetchBaseQuery` baseUrl, the method from its `method` field (GET by
default). Before this change no RTK Query endpoint was a client site. As for every client, a URL with a dynamic
segment (`/orders/${id}`) is a partial key that lists the matching route as a candidate. A base that is not a literal
(`process.env..`) leaves the keys partial, with pattern candidates, and never joins.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
WEB = "web/src/store/api.ts"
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


@app.get("/api/orders/{order_id}")
def get_order(order_id: str):
    return {}


@app.delete("/api/orders/{order_id}")
def delete_order(order_id: str):
    return {}
""",
    "web/package.json": '{"name": "web", "dependencies": {"@reduxjs/toolkit": "2.2.0"}}\n',
    WEB: """\
import { createApi, fetchBaseQuery } from "@reduxjs/toolkit/query/react";

const ORDERS = "/orders";

export const api = createApi({
  reducerPath: "api",
  baseQuery: fetchBaseQuery({ baseUrl: "/api" }),
  endpoints: (build) => ({
    getOrders: build.query({ query: () => "/orders" }),  // QUERY-STRING
    getOrder: build.query({ query: (id) => `/orders/${id}` }),  // QUERY-TEMPLATE
    addOrder: build.mutation({ query: (order) => ({ url: ORDERS, method: "POST", body: order }) }),  // MUTATION-OBJECT
    removeOrder: build.mutation({ query: (id) => ({ url: `/orders/${id}`, method: "DELETE" }) }),  // MUTATION-DELETE
  }),
});

export const remote = createApi({
  baseQuery: fetchBaseQuery({ baseUrl: process.env.NEXT_PUBLIC_API }),
  endpoints: (builder) => ({
    listRemote: builder.query({ query: () => "/orders" }),  // UNKNOWN-BASE
  }),
});

const notAnApi = { query: (x: string) => x };
export const other = notAnApi.query("/orders");  // NOT-AN-ENDPOINT
""",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    yield
    sys.path.remove("/app/pviz_engine/saas_analyzer")


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr13")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr13-rtk-query")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _line(marker):
    return next(i for i, ln in enumerate(FILES[WEB].splitlines(), 1) if ln.endswith("// " + marker))


def _at(calls, marker):
    hits = [c for c in calls if c["client"]["file"] == WEB and c["client"]["line"] == _line(marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker, handler", [
    ("QUERY-STRING", "list_orders"),
    ("MUTATION-OBJECT", "create_order"),      # the url is a string constant of the file
])
def test_an_endpoint_definition_joins_the_route_under_the_api_base(calls, marker, handler):
    row = _at(calls, marker)
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == SERVER and row["server"]["handler"].rsplit("#", 1)[-1] == handler, row


@pytest.mark.parametrize("marker, handler", [("QUERY-TEMPLATE", "get_order"), ("MUTATION-DELETE", "delete_order")])
def test_an_endpoint_with_a_dynamic_segment_lists_its_route_as_a_candidate(calls, marker, handler):
    """`/orders/${id}`: like every client URL with a `{?}`, a partial key whose dynamic segment matches the route's
    parameter, listed as a candidate, never an exact join (crossruntime.http_key)."""
    row = _at(calls, marker)
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
    assert any(handler in c for c in row["pattern_candidates"]), row


def test_an_api_whose_base_is_not_a_literal_never_joins(calls):
    row = _at(calls, "UNKNOWN-BASE")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
    assert any("list_orders" in c for c in row["pattern_candidates"]), row


def test_a_query_method_of_something_else_is_no_client_site(calls):
    assert not [c for c in calls if c["client"]["file"] == WEB and c["client"]["line"] == _line("NOT-AN-ENDPOINT")]
