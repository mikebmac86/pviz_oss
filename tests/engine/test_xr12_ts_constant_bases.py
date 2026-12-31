# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk keys: a client URL built from a string constant joins the route it names (REMEDIATION_PLAN Phase 7,
step 6: "a base that is a constant of another file").

    import { API_BASE } from "./config";      // config.ts: export const API_BASE = "/api";
    fetch(`${API_BASE}/orders`)

Every `${..}` of a template (and every non-string operand of a `+` chain) was `{?}`: such a call was a partial key
(`~/:id/orders`) with pattern candidates and no join, even when the name was a `const` declared one line above.
Measured before the change on this file's inputs: all four constant forms below were UNRESOLVED partial_key.

A placeholder is filled only when its name is a `const` bound to a plain string literal: the innermost local
binding, else the file's module-scope constant, else a named import whose source file declares it at module
scope. An environment read, a `let`, or a parameter that shadows the constant leaves it, and the key stays partial.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
WEB = "web/src/api.ts"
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


@app.get("/api/users")
def list_users():
    return []


@app.get("/api/items")
def list_items():
    return []
""",
    "web/package.json": '{"name": "web", "dependencies": {}}\n',
    "web/src/config.ts": """\
export const API_BASE = "/api";
export const ENV_BASE = process.env.NEXT_PUBLIC_API ?? "";
""",
    WEB: """\
import { API_BASE, ENV_BASE } from "./config";

const LOCAL = "/api";
const ORDERS_URL = "/api/orders";
let MUTABLE = "/api";

export function a() { return fetch(`${LOCAL}/users`); }  // SAME-FILE-CONST
export function b() { return fetch(`${API_BASE}/orders`); }  // IMPORTED-CONST
export function c() { return fetch(API_BASE + "/orders", { method: "POST" }); }  // IMPORTED-CONST-CONCAT
export function d() {
  const PREFIX = "/api/items";
  return fetch(`${PREFIX}`);  // LOCAL-CONST
}
export function h() { return fetch(ORDERS_URL); }  // BARE-CONSTANT
export function e() { return fetch(`${ENV_BASE}/items`); }  // ENV-BASE
export function f() { return fetch(`${MUTABLE}/users`); }  // LET-BASE
export function g(API_BASE: string) { return fetch(`${API_BASE}/orders`); }  // SHADOWING-PARAMETER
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
    tmp = tmp_path_factory.mktemp("xr12")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr12-ts-constant-bases")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _at(calls, marker):
    line = next(i for i, ln in enumerate(FILES[WEB].splitlines(), 1) if ln.endswith("// " + marker))
    hits = [c for c in calls if c["client"]["file"] == WEB and c["client"]["line"] == line]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.mark.parametrize("marker, handler", [
    ("SAME-FILE-CONST", "list_users"),
    ("IMPORTED-CONST", "list_orders"),
    ("IMPORTED-CONST-CONCAT", "create_order"),
    ("LOCAL-CONST", "list_items"),
    ("BARE-CONSTANT", "list_orders"),      # `fetch(ORDERS_URL)` had no key at all
])
def test_a_url_built_from_a_string_constant_joins_its_route(calls, marker, handler):
    row = _at(calls, marker)
    assert row["status"] == "EXACT", row
    assert row["server"]["file"] == SERVER and row["server"]["handler"].rsplit("#", 1)[-1] == handler, row


@pytest.mark.parametrize("marker", ["ENV-BASE", "LET-BASE", "SHADOWING-PARAMETER"])
def test_a_base_that_is_not_a_string_constant_stays_unknown(calls, marker):
    row = _at(calls, marker)
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
    assert row["pattern_candidates"], row
