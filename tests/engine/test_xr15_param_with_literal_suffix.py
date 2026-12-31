# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk join keys: a path parameter followed by a literal suffix keeps the suffix (REMEDIATION_PLAN, open
framework gaps: "Astro endpoint joins with a literal suffix").

    src/pages/api/posts/[id].json.ts   ->  GET /api/posts/:id.json
    src/pages/api/posts/[id].ts        ->  GET /api/posts/:id
    fetch(`/api/posts/${id}.json`)     ->  a candidate of the first, never of the second

The HTTP join key turned every segment that starts with a parameter into `:id`, so `:id.json` became `:id`: the two
endpoints had one key and the `.json` request joined both (or the wrong one), while the client's `{dyn}.json` matched
neither. Now the suffix stays on both sides (`:id.json`). A modifier after the name (`:id?`, `:id(\\d+)`, `:path*`)
is not a suffix and still reads as the parameter alone.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
CLIENT = "src/components/posts.ts"
FILES = {
    "package.json": json.dumps({"name": "astro-site", "private": True, "dependencies": {"astro": "4.8.0"}}) + "\n",
    "src/pages/api/posts/[id].json.ts":
        "import type { APIRoute } from 'astro';\n\n"
        "export const GET: APIRoute = ({ params }) => new Response(JSON.stringify({ id: params.id }));\n",
    "src/pages/api/posts/[id].ts":
        "import type { APIRoute } from 'astro';\n\n"
        "export const GET: APIRoute = ({ params }) => new Response(String(params.id));\n",
    CLIENT:
        "export async function loadJson(id: string) {\n"
        "  return fetch(`/api/posts/${id}.json`); // JSON-SUFFIX\n"
        "}\n\n"
        "export async function loadPlain(id: string) {\n"
        "  return fetch(`/api/posts/${id}`); // NO-SUFFIX\n"
        "}\n",
}


def _line(marker):
    return next(i for i, ln in enumerate(FILES[CLIENT].splitlines(), 1) if ln.rstrip().endswith("// " + marker))


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr15")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr15-param-suffix")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


@pytest.mark.parametrize("marker, server", [
    ("JSON-SUFFIX", "src/pages/api/posts/[id].json.ts"),
    ("NO-SUFFIX", "src/pages/api/posts/[id].ts"),
])
def test_a_request_matches_only_the_endpoint_with_its_suffix(calls, marker, server):
    """`${id}` is a parameter of the caller: like every client URL with a dynamic segment, the key is partial and the
    matching routes are `pattern_candidates` (test_xr13). Only the endpoint with the same suffix is one."""
    hits = [c for c in calls if c["client"]["file"] == CLIENT and c["client"]["line"] == _line(marker)]
    assert len(hits) == 1, (marker, hits)
    row = hits[0]
    assert (row["status"], row["reason"]) == ("UNRESOLVED", "partial_key"), row
    candidates = row.get("pattern_candidates") or []
    assert candidates and all(f"FILE_ROUTE:{server}#" in c for c in candidates), row


@pytest.mark.parametrize("path, key", [
    ("/api/posts/:id.json", "http:GET:/api/posts/:id.json"),
    ("/api/posts/{dyn}.json", "http:GET:/api/posts/:id.json"),
    ("/api/posts/{postId}.json", "http:GET:/api/posts/:id.json"),
    ("/files/:name-v2", "http:GET:/files/:id-v2"),
    ("/api/posts/:id", "http:GET:/api/posts/:id"),
    ("/api/posts/:id?", "http:GET:/api/posts/:id"),
    ("/api/posts/:id(\\d+)", "http:GET:/api/posts/:id"),
    ("/files/:path*", "http:GET:/files/:id"),
    ("/v1/{name}:cancel", "http:GET:/v1/{name}:cancel"),
])
def test_the_join_key_keeps_a_literal_suffix_after_a_parameter(path, key):
    sys.path.insert(0, ANALYZER)
    try:
        from core.build_pipeline import py_crosstalk_contract, ts_crosstalk_contract
        assert py_crosstalk_contract.join_http("GET", path) == key
        assert ts_crosstalk_contract.join_http("GET", path) == key
    finally:
        sys.path.remove(ANALYZER)
