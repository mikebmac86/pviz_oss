# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk clients: RTK Query `api.injectEndpoints(..)` endpoint definitions are client sites (REMEDIATION_PLAN
Phase 7, step 5: "RTK Query `api.injectEndpoints(..)`").

    // store/api.ts                                   // store/users.ts
    export const api = createApi({                    import { api } from "./api";
      baseQuery: fetchBaseQuery({ baseUrl: "/api" }), export const usersApi = api.injectEndpoints({
      endpoints: () => ({}),                            endpoints: (build) => ({ getUsers: build.query(..) }),
    });                                               });

Code-split RTK Query apps define an empty api once and inject the endpoints per feature, in other files. Each
injected `build.query` / `build.mutation` is a client site under the base query of the api it is injected into: a
module-level `createApi` result of the same file or imported by name, or an api that is itself an injection
(`usersApi.injectEndpoints(..)`). Before this change only endpoints written inside `createApi` were client sites.
An `injectEndpoints` of anything else is not one.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
USERS = "web/src/store/users.ts"
ADMIN = "web/src/store/admin.ts"
FILES = {
    "server/requirements.txt": "fastapi==0.110.0\n",
    SERVER: """\
from fastapi import FastAPI

app = FastAPI()


@app.get("/api/users")
def list_users():
    return []


@app.post("/api/users")
def create_user():
    return {}
""",
    "web/package.json": '{"name": "web", "dependencies": {"@reduxjs/toolkit": "2.2.0"}}\n',
    "web/src/store/api.ts": """\
import { createApi, fetchBaseQuery } from "@reduxjs/toolkit/query/react";

export const api = createApi({
  baseQuery: fetchBaseQuery({ baseUrl: "/api" }),
  endpoints: () => ({}),
});

export const remote = createApi({
  baseQuery: fetchBaseQuery({ baseUrl: process.env.NEXT_PUBLIC_API }),
  endpoints: () => ({}),
});
""",
    USERS: """\
import { api, remote } from "./api";

export const usersApi = api.injectEndpoints({
  endpoints: (build) => ({
    getUsers: build.query({ query: () => "/users" }),  // INJECTED-QUERY
  }),
});

export const remoteUsers = remote.injectEndpoints({
  endpoints: (build) => ({
    listRemote: build.query({ query: () => "/users" }),  // UNKNOWN-BASE
  }),
});

const plugin = { injectEndpoints: (x: unknown) => x };
export const notAnApi = plugin.injectEndpoints({
  endpoints: (build: any) => ({
    nothing: build.query({ query: () => "/users" }),  // NOT-AN-API
  }),
});
""",
    ADMIN: """\
import { usersApi } from "./users";

export const adminApi = usersApi.injectEndpoints({
  endpoints: (build) => ({
    addUser: build.mutation({ query: (user) => ({ url: "/users", method: "POST", body: user }) }),  // INJECTED-TWICE
  }),
});
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr16")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr16-rtk-inject")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _line(rel, marker):
    return next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if ln.endswith("// " + marker))


def _at(calls, rel, marker):
    return [c for c in calls if c["client"]["file"] == rel and c["client"]["line"] == _line(rel, marker)]


@pytest.mark.parametrize("rel, marker, handler", [
    (USERS, "INJECTED-QUERY", "list_users"),
    (ADMIN, "INJECTED-TWICE", "create_user"),     # injected into an api that is itself an injection, imported
])
def test_an_injected_endpoint_joins_the_route_under_the_api_base(calls, rel, marker, handler):
    hits = _at(calls, rel, marker)
    assert len(hits) == 1, hits
    row = hits[0]
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == SERVER and row["server"]["handler"].rsplit("#", 1)[-1] == handler, row


def test_an_api_whose_base_is_not_a_literal_never_joins(calls):
    hits = _at(calls, USERS, "UNKNOWN-BASE")
    assert len(hits) == 1, hits
    assert (hits[0]["status"], hits[0]["reason"]) == ("UNRESOLVED", "partial_key"), hits[0]


def test_inject_endpoints_of_something_else_is_no_client_site(calls):
    assert not _at(calls, USERS, "NOT-AN-API")
