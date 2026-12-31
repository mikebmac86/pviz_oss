# SPDX-License-Identifier: AGPL-3.0-only
"""PRE-STAGING-QUAL-01: engine patch 0035 (TS/JS crosstalk extractor on the engine's tree-sitter binding).

Before 0035 every call of extract_crosstalk_candidates_ts_v1 raised AttributeError (tree.root_node used as an
attribute, node.type / node.children / start_byte / start_point attributes that the tree-sitter-language-pack
nodes do not have); extract_imports_and_crosstalk swallowed it, so no TS/JS crosstalk candidate and no
python -> typescript crosstalk edge was ever produced, while the run stayed complete at full fidelity.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


CLIENT = b'''import axios from "axios";
declare const trpc: any;
export async function loadUsers() { const res = await fetch("/api/users"); return res.json(); }
export function createOrder(body: object) { return axios.post("/api/orders", body); }
export function configured() { return axios({ url: "/api/orders", method: "post" }); }
export const base = process.env.API_BASE_URL;
export const vite = import.meta.env.VITE_PUBLIC_URL;
export function useUser(id: string) { return trpc.user.byId.useQuery({ id }); }
'''


def _candidates(name, data):
    from analyzer.ts.parser_runtime import TSRuntime
    from analyzer.ts.extract_crosstalk import extract_crosstalk_candidates_ts_v1
    tree = TSRuntime().parse(rel_path=name, source_bytes=data)
    return extract_crosstalk_candidates_ts_v1(tree=tree, source=data)


def test_crosstalk_candidates_follow_the_extractors_rules():
    got = [(c["kind"], c["join"], c["where"]["line"]) for c in _candidates("client.ts", CLIENT)]
    assert got == [
        ("http_call", "http:GET:/api/users", 3),
        ("http_call", "http:POST:/api/orders", 4),
        ("http_call", "http:POST:/api/orders", 5),
        ("env_ref", "env:API_BASE_URL", 6),
        ("env_ref", "env:VITE_PUBLIC_URL", 7),
        ("rpc_call", "rpc:trpc:user.byId", 8),
    ]  # line numbers as everywhere else in the bundle (they were tree-sitter's zero-based rows until Phase 7)


def test_a_fetch_url_is_its_first_argument_and_its_method_comes_from_the_options():
    """The URL was the LAST string literal anywhere in the arguments: `fetch('/api/items', { method: 'POST' })`
    was a GET of `/POST`."""
    src = (b"export const a = () => fetch('/api/items', { method: 'POST', body: JSON.stringify({ n: 1 }) });\n"
           b"export const b = () => fetch('/api/items', { headers: { accept: 'application/json' } });\n"
           b"export const c = () => fetch('/api/items/1', { method: 'delete' });\n"
           b"export const d = (opts: RequestInit) => fetch('/api/ping', opts);\n")
    got = [(c["join"], c["meta"]["method"], c["meta"]["path"]) for c in _candidates("calls.ts", src)]
    assert got == [("http:POST:/api/items", "POST", "/api/items"), ("http:GET:/api/items", "GET", "/api/items"),
                   ("http:DELETE:/api/items/:id", "DELETE", "/api/items/1"), ("http:GET:/api/ping", "GET", "/api/ping")]


def test_files_without_crosstalk_and_deep_or_recovered_files():
    assert _candidates("none.ts", b"export const add = (a: number, b: number) => a + b;\n") == []
    deep = ("const v = " + "f(" * 1500 + 'fetch("/api/users")' + ")" * 1500 + ";\n").encode()
    assert [c["join"] for c in _candidates("deep.js", deep)] == ["http:GET:/api/users"]
    rec = b'export const a = fetch("/api/users");\nexport const b = 1 +;\nexport const c = process.env.X;\n'
    assert [c["join"] for c in _candidates("rec.ts", rec)] == ["http:GET:/api/users", "env:X"]
    jsx = b'export const U = () => <b onClick={() => fetch("/api/users")}>{"u"}</b>;\n'
    assert [c["join"] for c in _candidates("u.tsx", jsx)] == ["http:GET:/api/users"]


TREE = {
    "api/server.py": 'import os\nfrom fastapi import FastAPI\napp = FastAPI()\nBASE = os.getenv("API_BASE_URL")\n\n\n'
                     '@app.get("/api/users")\ndef list_users():\n    return []\n',
    "web/client.ts": CLIENT.decode(),
    "web/none.ts": "export const one = 1;\n",
}


def _analyze(tmp_path, files, name):
    from services.analyzer import run_pviz_analyzer
    root = tmp_path / name
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path / f"work-{name}")
    return json.loads(Path(run_pviz_analyzer(repo_path=str(root), job_id=f"psq01-{name}").standard_json).read_text())


def test_python_and_typescript_candidates_reach_the_bundle_and_are_not_graph_edges(tmp_path):
    """Patch 0035 made the TS/JS candidates exist, and with them two `crosstalk` edges of the module graph from
    api/server.py to web/client.ts: one for the shared environment variable, one for the route (pointing from
    the server to its client). Since Phase 7 neither is a module dependency: the variable is a row of
    `shared_configuration`, the route is joined by the cross-runtime engine, client to handler."""
    b = _analyze(tmp_path, TREE, "edges")
    assert b["meta"]["analysis_health"] == "complete"
    assert "crosstalk_candidates_ts_v1" in json.dumps(b["nodes"])
    assert not [e for e in b["edges"] if e.get("kind") == "crosstalk"]
    shared = {v["name"]: [r["file"] for r in v["readers"]] for v in b["shared_configuration"]["variables"]}
    assert shared == {"API_BASE_URL": ["api/server.py", "web/client.ts"]}
    joined = [(c["client"]["file"], c["server"]["handler"]) for c in b["framework"]["population"]["cross_runtime"]["calls"]
              if c["status"] == "EXACT"]
    assert joined == [("web/client.ts", "api/server.py#list_users")]


def test_a_failed_crosstalk_extraction_is_a_partial_extraction(tmp_path, monkeypatch):
    """No longer silent: the file keeps its imports and symbols, the run says crosstalk is missing."""
    from analyzer.ts import run as tsrun
    real = tsrun.extract_crosstalk_candidates_ts_v1

    def failing(*, tree, source):
        if b"loadUsers" in source:
            raise RuntimeError("injected")
        return real(tree=tree, source=source)
    monkeypatch.setattr(tsrun, "extract_crosstalk_candidates_ts_v1", failing)
    b = _analyze(tmp_path, TREE, "partial")
    assert b["meta"]["analysis_health"] == "degraded"
    deg = [d for d in b["meta"]["pipeline_degradations"] if d["component"] == "ts_coverage"]
    assert len(deg) == 1 and "PartialExtraction: 1 of 2" in deg[0]["reason"] and "crosstalk: 1" in deg[0]["reason"]
    ts = next(e for e in b["meta"]["language_analysis"] if e["language"] == "typescript")
    assert ts["fidelity"] == "reduced" and ts["coverage"]["files_with_warnings"] == 1
    assert not [e for e in b["edges"] if e.get("kind") == "crosstalk"]


# ------------------------------------------------------------------------------ 0036 (deterministic crosstalk edges)

_ORDER_PROBE = r"""
import json, sys
sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
from core.artifact_sets_merge.crosstalk import generate_crosstalk_edges
def cand(kind, join): return {"kind": kind, "join": join, "where": {"line": 1, "col": 0}, "confidence": 1.0}
py = {"api/s.py": {"crosstalk_candidates_py_v1": [cand("http_route", f"http:GET:/r{i}") for i in range(12)]
                   + [cand("env_ref", f"env:V{i}") for i in range(12)]}}
ts = {f"web/c{i}.ts": {"crosstalk_candidates_ts_v1": [cand("http_call", f"http:GET:/r{i}"), cand("env_ref", f"env:V{i}")]}
      for i in range(12)}
edges, stats = generate_crosstalk_edges(nodes_by_lang={"python": py, "ts": ts})
print(json.dumps([[e["dst"], e["crosstalk"]["join"]] for e in edges]))
"""


def test_crosstalk_edge_order_does_not_depend_on_the_hash_seed():
    import subprocess
    outs = {subprocess.run([sys.executable, "-c", _ORDER_PROBE], env={**os.environ, "PYTHONHASHSEED": str(seed)},
                           capture_output=True, text=True, check=True).stdout for seed in (1, 2, 3, 4)}
    assert len(outs) == 1
    joins = [j for _, j in json.loads(outs.pop())]
    assert joins == sorted(joins) and len(joins) == 24
