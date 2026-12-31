# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk: more Python and TypeScript HTTP clients (REMEDIATION_PLAN Phase 7, step 5).

Python had requests and httpx; TypeScript had fetch and axios. Added, with the same proof (the import of the
library, never a same-named local):

  Python      aiohttp sessions, `urllib.request.urlopen`
  TypeScript  ky, got, superagent (`<lib>.<verb>(url)`; ky and got also `<lib>(url, {method})` and instances
              made with `create` / `extend({prefixUrl})`), ofetch (`ofetch(url, {method})`, Nuxt's `$fetch`)

and one rule for every instance-making library: an instance exported by one file and imported by name in
another is the same client (`export const api = axios.create({baseURL})` used across the front end was no
client at all outside the file that made it).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
PY = "tools/sync.py"
TS = "web/src/calls.ts"
TS_USER = "web/src/orders.ts"
FILES = {
    "server/requirements.txt": "fastapi==0.110.0\naiohttp==3.9.0\n",
    SERVER: """\
from fastapi import FastAPI

app = FastAPI()


@app.get("/api/orders")
def list_orders():
    return []


@app.post("/api/orders")
def create_order():
    return {}


@app.put("/api/orders/{order_id}")
def replace_order(order_id: str):
    return {}


@app.delete("/api/orders/{order_id}")
def remove_order(order_id: str):
    return {}
""",
    PY: """\
import urllib.request

import aiohttp


async def with_session():
    async with aiohttp.ClientSession() as session:
        async with session.get("http://localhost:8000/api/orders") as resp:  # AIOHTTP-GET
            return await resp.json()


async def with_base():
    session = aiohttp.ClientSession(base_url="http://localhost:8000")
    return await session.post("/api/orders")  # AIOHTTP-BASE-URL


async def with_request(verb):
    async with aiohttp.ClientSession() as session:
        return await session.request("DELETE", "http://localhost:8000/api/orders/7")  # AIOHTTP-REQUEST


def stdlib():
    return urllib.request.urlopen("http://localhost:8000/api/orders")  # URLOPEN-GET


def stdlib_post(payload):
    return urllib.request.urlopen("http://localhost:8000/api/orders", data=payload)  # URLOPEN-POST


def stdlib_request(req):
    return urllib.request.urlopen(req)  # URLOPEN-REQUEST-OBJECT


class ClientSession:
    def get(self, url):
        return url


def own():
    session = ClientSession()
    return session.get("http://localhost:8000/api/orders")  # OWN-CLASS
""",
    "web/package.json": '{"name": "web", "version": "1.0.0", "dependencies": {"ky": "1.2.0", "got": "14.0.0", '
                        '"superagent": "9.0.0", "ofetch": "1.3.0", "axios": "1.6.0"}}\n',
    "web/src/client.ts": """\
import axios from "axios";
import ky from "ky";

export const api = axios.create({ baseURL: "http://localhost:8000" });
export const kyApi = ky.create({ prefixUrl: "http://localhost:8000" });
export const configured = ky.create({ prefixUrl: process.env.API_URL });
""",
    TS: """\
import got from "got";
import ky from "ky";
import { ofetch } from "ofetch";
import superagent from "superagent";

export const a = () => ky.get("http://localhost:8000/api/orders"); // KY-VERB
export const b = () => ky("http://localhost:8000/api/orders", { method: "post" }); // KY-CALL-METHOD
export const c = () => got.put("http://localhost:8000/api/orders/7"); // GOT-VERB
export const d = () => got("http://localhost:8000/api/orders"); // GOT-CALL
export const e = () => superagent.delete("http://localhost:8000/api/orders/7"); // SUPERAGENT-VERB
export const f = () => ofetch("http://localhost:8000/api/orders", { method: "POST" }); // OFETCH-METHOD
export const g = () => $fetch("/api/orders"); // NUXT-GLOBAL-FETCH
export const h = (opts: any) => ky("http://localhost:8000/api/orders", opts); // KY-OPTIONS-UNKNOWN
""",
    TS_USER: """\
import { api, configured, kyApi } from "./client";

export const list = () => api.get("/api/orders"); // IMPORTED-AXIOS-INSTANCE
export const create = () => kyApi.post("api/orders"); // IMPORTED-KY-INSTANCE
export const remote = () => configured.get("api/orders"); // IMPORTED-INSTANCE-BASE-UNKNOWN

export function shadowed(api: { get(path: string): string }) {
  return api.get("/api/orders"); // PARAMETER-SHADOWS-THE-IMPORT
}
""",
}


def _line(rel, marker):
    return next(i for i, ln in enumerate(FILES[rel].splitlines(), 1)
                if ln.rstrip().endswith(("// " + marker, "# " + marker)))


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr10")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr10-more-clients")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, rel, marker):
    hits = [c for c in calls if c["client"]["file"] == rel and c["client"]["line"] == _line(rel, marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


def _handler(row):
    assert row["status"] == "EXACT", row
    return row["server"]["handler"].rsplit("#", 1)[-1]


@pytest.mark.parametrize("rel,marker,handler", [
    (PY, "AIOHTTP-GET", "list_orders"),
    (PY, "AIOHTTP-BASE-URL", "create_order"),
    (PY, "AIOHTTP-REQUEST", "remove_order"),
    (PY, "URLOPEN-GET", "list_orders"),
    (PY, "URLOPEN-POST", "create_order"),        # a `data` argument makes it a POST
    (TS, "KY-VERB", "list_orders"),
    (TS, "KY-CALL-METHOD", "create_order"),
    (TS, "GOT-VERB", "replace_order"),
    (TS, "GOT-CALL", "list_orders"),
    (TS, "SUPERAGENT-VERB", "remove_order"),
    (TS, "OFETCH-METHOD", "create_order"),
    (TS, "NUXT-GLOBAL-FETCH", "list_orders"),
    (TS_USER, "IMPORTED-AXIOS-INSTANCE", "list_orders"),   # the instance is made in another file
    (TS_USER, "IMPORTED-KY-INSTANCE", "create_order"),
])
def test_a_client_call_joins_the_route_that_serves_it(calls, rel, marker, handler):
    row = _at(calls, rel, marker)
    assert _handler(row) == handler, row
    assert row["server"]["file"] == SERVER


def test_an_instance_with_a_configured_base_never_joins_as_exact(calls):
    row = _at(calls, TS_USER, "IMPORTED-INSTANCE-BASE-UNKNOWN")
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key") and row["attributes"]["base"] == "dynamic", row
    assert len(row["pattern_candidates"]) == 1 and "list_orders" in row["pattern_candidates"][0]


def test_options_that_are_a_value_leave_the_method_unknown(calls):
    row = _at(calls, TS, "KY-OPTIONS-UNKNOWN")
    assert row["status"] == "UNRESOLVED" and row["attributes"].get("method_status") == "UNRESOLVED", row


def test_what_is_not_a_client_is_no_client_site(calls):
    for rel, marker in ((PY, "URLOPEN-REQUEST-OBJECT"), (PY, "OWN-CLASS"), (TS_USER, "PARAMETER-SHADOWS-THE-IMPORT")):
        line = _line(rel, marker)
        assert not [c for c in calls if c["client"]["file"] == rel and c["client"]["line"] == line], marker
