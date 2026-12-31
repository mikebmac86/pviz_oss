# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk: a proven cross-runtime call counts in blast radius, and never in cycles or hubs
(REMEDIATION_PLAN Phase 7, decision 3).

A web client that calls a route, and the handler of that route, are in different programs. The call is not a
dependency of the module graph (the client does not import the server), so it must not close a cycle or make a
hub; but a change to the handler does reach the client. `framework.cross_runtime.file_edges` is the file-level
view of the EXACT joins (client file -> file of the handler); the blast-radius slice follows it.

Here the server module also imports nothing from the client, and the client imports nothing from the server: the
only link between `web/` and `server/` is the cross-runtime one.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SERVER = "server/main.py"
CLIENT = "web/src/api.ts"
PAGE = "web/src/page.ts"
FILES = {
    "server/requirements.txt": "fastapi==0.110.0\n",
    SERVER: """\
from fastapi import FastAPI

from server.store import load

app = FastAPI()


@app.get("/api/orders")
def list_orders():
    return load()


@app.post("/api/orders")
def create_order():
    return {}


@app.get("/api/unused")
def unused():
    return {}
""",
    "server/__init__.py": "",
    "server/store.py": "def load():\n    return []\n",
    "web/package.json": '{"name": "web", "version": "1.0.0"}\n',
    CLIENT: """\
export async function list() {
  return fetch("/api/orders");
}

export async function create(body: string) {
  return fetch("/api/orders", { method: "POST", body });
}

export async function configured(base: string) {
  return fetch(`${base}/api/unused`);
}
""",
    PAGE: """\
import { list } from "./api";

export async function render() {
  return list();
}
""",
}


@pytest.fixture(scope="module")
def analyzed(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr08")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr08-file-edges")
    std = Path(result.standard_json)
    return json.loads(std.read_text(encoding="utf-8")), std


def _blast(std, target, direction):
    sys.path.insert(0, "/app/pviz_engine/slicer")
    try:
        from pviz_slicer.loader import load_bundle
        from pviz_slicer.tools.blast_radius import build_blast_radius_slice
        return build_blast_radius_slice(load_bundle(std), target=target, direction=direction, depth=3,
                                        max_nodes=100, max_edges=100)
    finally:
        sys.path.remove("/app/pviz_engine/slicer")


def test_the_proven_joins_have_one_file_edge_from_client_to_handler(analyzed):
    bundle, _ = analyzed
    edges = bundle["framework"]["cross_runtime"]["file_edges"]
    assert edges == [{"src": CLIENT, "dst": SERVER, "kind": "cross_runtime", "structural": False, "channels": ["http"],
                      "calls": 2, "keys": ["http:GET:/api/orders", "http:POST:/api/orders"],
                      "src_language": "typescript_javascript", "dst_language": "python"}]
    assert bundle["framework"]["population"]["cross_runtime"]["file_edges"] == edges


def test_a_call_with_an_unknown_base_makes_no_file_edge(analyzed):
    """`${base}/api/unused` lists its candidate route and is no join: 2 calls on the edge, not 3."""
    bundle, _ = analyzed
    calls = bundle["framework"]["population"]["cross_runtime"]["calls"]
    assert sorted(c["status"] for c in calls) == ["EXACT", "EXACT", "UNRESOLVED"]


def test_it_is_not_an_edge_of_the_module_graph_and_makes_no_cycle(analyzed):
    bundle, _ = analyzed
    pairs = {(e["src"], e["dst"]) for e in bundle["edges"]}
    assert (CLIENT, SERVER) not in pairs and (SERVER, CLIENT) not in pairs
    nodes = bundle["nodes"]
    items = nodes.items() if isinstance(nodes, dict) else [(n["id"], n) for n in nodes]
    assert all(int(n.get("scc_size") or 1) == 1 for _id, n in items)


def test_a_change_to_the_handler_reaches_the_client_and_its_callers(analyzed):
    _, std = analyzed
    out = _blast(std, SERVER, "dependents")
    reached = {n for layer in out["layers"].values() for n in (x["id"] if isinstance(x, dict) else x for x in layer)}
    assert {CLIENT, PAGE} <= reached, reached
    assert out["summary"]["cross_runtime_edges"] == 1
    xr = [e for e in out["edges"] if e.get("kind") == "cross_runtime"]
    assert [(e["src"], e["dst"], e["structural"]) for e in xr] == [(CLIENT, SERVER, False)]


def test_the_client_reaches_the_handler_and_what_it_depends_on(analyzed):
    _, std = analyzed
    out = _blast(std, CLIENT, "dependencies")
    reached = {n for layer in out["layers"].values() for n in (x["id"] if isinstance(x, dict) else x for x in layer)}
    assert {SERVER, "server/store.py"} <= reached, reached
