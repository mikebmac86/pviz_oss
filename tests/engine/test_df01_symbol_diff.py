# SPDX-License-Identifier: AGPL-3.0-only
"""Symbol-level diff of two bundles (2026-12-02, pviz_slicer/tools/symbol_diff.py), through the command line
(`pviz_slice.py CURRENT diff --baseline BASELINE`)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SLICER = Path("/app/pviz_engine/slicer/pviz_slice.py")
V1 = {
    "requirements.txt": "flask==3.0.0\nrequests==2.31.0\n",
    "app/__init__.py": "",
    "app/api.py": "from flask import Flask\n\napp = Flask(__name__)\n\n\n@app.route('/orders')\ndef orders():\n    return 'x'\n",
    "app/client.py": "import requests\n\n\ndef fetch():\n    return requests.get('http://localhost:5000/orders')\n",
    "app/a.py": "from app.b import helper\n\n\ndef run():\n    return helper()\n",
    "app/b.py": "def helper():\n    return 1\n",
    "app/old.py": "from app.b import helper\n\n\ndef legacy():\n    return helper()\n",
    "app/main.py": "from app.a import run\n\n\ndef main():\n    return run()\n",
}
V2 = dict(V1)
del V2["app/old.py"]
V2.update({
    # the route moves: the client's join breaks
    "app/api.py": "from flask import Flask\n\napp = Flask(__name__)\n\n\n@app.route('/v2/orders')\ndef orders():\n    return 'x'\n",
    # b now imports a: a new import cycle a <-> b; and a new uncalled function
    "app/b.py": "from app import a\n\n\ndef helper():\n    return 1\n\n\ndef back():\n    return a.run()\n\n\ndef _unused_new():\n    return 2\n",
    "app/extra.py": "from app.b import helper\n\n\ndef more():\n    return helper()\n",
})


def _analyze(tmp, files, name):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    root = tmp / name / "repo"
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / name / "work")
    return Path(run_pviz_analyzer(repo_path=str(root), job_id=f"df01-{name}").standard_json)


@pytest.fixture(scope="module")
def diff(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("df01")
    old, new = _analyze(tmp, V1, "v1"), _analyze(tmp, V2, "v2")
    out = tmp / "diff.json"
    p = subprocess.run([sys.executable, str(SLICER), str(new), "diff", "--baseline", str(old), "-o", str(out),
                        "--quiet"], cwd=str(SLICER.parent), capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(out.read_text(encoding="utf-8"))["result"]


def test_files(diff):
    f = diff["files"]
    assert f["added"] == ["app/extra.py"] and f["removed"] == ["app/old.py"]
    assert {"app/api.py", "app/b.py"} <= set(f["changed"]) and "app/main.py" not in f["changed"]


def test_symbols_and_calls(diff):
    assert "app/extra.py#more" in diff["symbols"]["added"] and "app/old.py#legacy" in diff["symbols"]["removed"]
    added = {(e["caller"], e["callee"]) for e in diff["call_edges"]["added"]}
    removed = {(e["caller"], e["callee"]) for e in diff["call_edges"]["removed"]}
    assert ("app/extra.py#more", "app/b.py#helper") in added
    assert ("app/old.py#legacy", "app/b.py#helper") in removed


def test_a_new_cycle(diff):
    assert ["app/a.py", "app/b.py"] in diff["cycles"]["new"] and diff["summary"]["cycles"]["new"] >= 1


def test_a_broken_cross_runtime_join(diff):
    xr = diff["cross_runtime"]
    assert any(b["client_file"] == "app/client.py" for b in xr["broken"]), xr
    assert xr["removed_total"] >= 1


def test_impact_lists_callers_outside_the_change(diff):
    rows = {r["symbol"]: r for r in diff["impact"]["symbols"]}
    # app/a.py#run is not in a changed file; helper in the changed app/b.py is called from unchanged app/a.py
    assert "app/a.py#run" in rows["app/b.py#helper"]["callers_outside_change"]


def test_the_summary_counts_are_exact(diff):
    s = diff["summary"]
    assert s["files"] == {"added": 1, "removed": 1, "changed": len(diff["files"]["changed"]), "moved": 0}
    assert s["call_edges"]["added"] == diff["call_edges"]["added_total"]
    assert diff["schema"] == "pviz.slice.symbol_diff.v1"


# --- 2026-12-03 (review): every language's files carry a content hash; moves and what cannot be compared ---------

POLY_V1 = {
    "web/package.json": '{"name": "web", "version": "1.0.0"}\n',
    "web/src/util.ts": "export function twice(n: number) {\n  return n * 2;\n}\n",
    "web/src/main.ts": "import { twice } from './util';\n\nexport function run() {\n  return twice(3);\n}\n",
    "native/calc.c": "int add(int a, int b) { return a + b; }\n",
    "native/keep.c": "int keep(void) { return 1; }\n",
    "lib/tool.rb": "def tool\n  1\nend\n",
}
POLY_V2 = {k: v for k, v in POLY_V1.items() if k != "lib/tool.rb"}
POLY_V2.update({
    "web/src/util.ts": "export function twice(n: number) {\n  return n + n;\n}\n",      # changed (same length)
    "native/calc.c": "int add(int a, int b) { return b + a; }\n",                      # changed (same length)
    "lib/moved/tool.rb": POLY_V1["lib/tool.rb"],                                         # moved, not changed
})


@pytest.fixture(scope="module")
def poly(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("df01p")
    old, new = _analyze(tmp, POLY_V1, "v1"), _analyze(tmp, POLY_V2, "v2")
    out = tmp / "diff.json"
    p = subprocess.run([sys.executable, str(SLICER), str(new), "diff", "--baseline", str(old), "-o", str(out),
                        "--quiet"], cwd=str(SLICER.parent), capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(new.read_text(encoding="utf-8")), json.loads(out.read_text(encoding="utf-8"))["result"]


def test_every_file_of_every_language_has_a_content_hash(poly):
    bundle, _diff = poly
    missing = [k for k, n in bundle["nodes"].items() if not (n.get("facts") or {}).get("hash")]
    assert missing == [], missing
    assert all(str(n["facts"]["hash"]).startswith("b2s:") for n in bundle["nodes"].values())


def test_a_change_is_seen_in_any_language_and_a_move_is_a_move(poly):
    _bundle, diff = poly
    f = diff["files"]
    assert {"web/src/util.ts", "native/calc.c"} <= set(f["changed"]), f
    assert "native/keep.c" not in f["changed"] and "web/src/main.ts" not in f["changed"], f
    assert f["moved"] == [{"from": "lib/tool.rb", "to": "lib/moved/tool.rb"}] and f["not_comparable_total"] == 0, f
    assert diff["summary"]["files"]["moved"] == 1
    assert diff["notes"] == [], diff["notes"]


def test_the_diff_says_what_it_cannot_compare():
    sys.path.insert(0, str(SLICER.parent))
    from pviz_slicer.tools.symbol_diff import build_symbol_diff

    def graph(engine, hashed, truncated):
        g = type("G", (), {})()
        node = type("N", (), {})()
        node.file, node.facts, node.scc_id, node.scc_size = "a.py", ({"hash": "b2s:1"} if hashed else {}), None, 1
        g.nodes, g.edges = {"a.py": node}, []
        g.call_graph = {"edges": [], "diagnostics": {"unresolved": [], "unresolved_truncated": truncated}}
        g.code_quality = {"dead_code": {"top_candidates": [], "top_candidates_truncated": truncated}}
        g.architecture = {"violations": [], "violations_truncated": truncated}
        g.framework = {"population": {"embedded": not truncated}}
        g.meta = {"pviz_engine": {"version": engine}}
        return g
    notes = " | ".join(build_symbol_diff(graph("e@1", False, True), graph("e@2", True, False))["notes"])
    for expected in ("dead_code: the baseline bundle lists its top candidates only",
                     "architecture: the baseline bundle lists its first violations only",
                     "symbols: the baseline bundle samples", "cross_runtime: the baseline bundle keeps",
                     "files: 1 files have no content hash", "engine: the bundles come from different engine versions"):
        assert expected in notes, (expected, notes)
    assert build_symbol_diff(graph("e@1", True, False), graph("e@1", True, False))["notes"] == []


def test_an_unused_code_candidate_that_only_moved_is_not_new():
    sys.path.insert(0, str(SLICER.parent))
    from pviz_slicer.tools.symbol_diff import build_symbol_diff
    from pviz_slicer.tools.workflow import build_revision_check

    def graph(files, dead):
        g = type("G", (), {})()
        g.nodes = {}
        for i, f in enumerate(files):
            node = type("N", (), {})()
            node.file, node.facts, node.scc_id, node.scc_size = f, {"hash": f"b2s:{i}"}, None, 1
            g.nodes[f] = node
        g.edges = []
        g.call_graph = {"edges": [], "diagnostics": {}}
        g.code_quality = {"dead_code": {"top_candidates": [
            {"file": f, "symbol": s, "finding_type": t} for f, s, t in dead]}}
        g.architecture, g.framework, g.meta = {"violations": []}, {"population": {"embedded": True}}, {}
        return g

    base = graph(["flow.py", "pool.py"], [
        ("flow.py", "Flow.halt", "unused_method"),          # moves with its class into a package
        ("flow.py", "Flow.propose", "unused_method"),       # moves into a mixin: another class, the same method name
        ("flow.py", "Flow.run", "unused_method"),           # two candidates of this name appear: not paired
        ("flow.py", "helper", "unused_function"),           # really removed
        ("pool.py", "Pool.old", "unused_method"),           # stays
    ])
    head = graph(["flow/__init__.py", "flow/core.py", "flow/entry.py", "pool.py"], [
        ("flow/core.py", "Flow.halt", "unused_method"),
        ("flow/entry.py", "EntryMixin.propose", "unused_method"),
        ("flow/core.py", "A.run", "unused_method"),
        ("flow/entry.py", "B.run", "unused_method"),
        ("pool.py", "Pool.old", "unused_method"),
        ("pool.py", "Pool.fresh", "unused_method"),         # really new
    ])
    d = build_symbol_diff(base, head)["dead_code"]
    assert d["moved"] == [
        {"symbol": "Flow.halt", "finding_type": "unused_method", "from": "flow.py", "to": "flow/core.py",
         "basis": "same_symbol"},
        {"symbol": "EntryMixin.propose", "finding_type": "unused_method", "from": "flow.py", "to": "flow/entry.py",
         "basis": "same_name", "from_symbol": "Flow.propose"},
    ]
    assert {(r["file"], r["symbol"]) for r in d["added"]} == {
        ("flow/core.py", "A.run"), ("flow/entry.py", "B.run"), ("pool.py", "Pool.fresh")}
    assert {(r["file"], r["symbol"]) for r in d["removed"]} == {("flow.py", "Flow.run"), ("flow.py", "helper")}
    assert (d["added_total"], d["removed_total"], d["moved_total"]) == (3, 2, 2)

    check = build_revision_check(base, head)
    rows = [f for f in check["findings"] if f["check"] == "dead_code"]
    assert rows and rows[0]["count"] == 3
    assert check["change"]["dead_code"] == {"new": 3, "gone": 2, "moved": 2}
