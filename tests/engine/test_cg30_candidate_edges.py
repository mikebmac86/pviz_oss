# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M18 (owner decision 2026-11-12, option b): candidate edges.

    app.get('/', function (req, res) { res.send('ok') })     // `res`: a callback parameter, no type
    def run(app) app.start_up end                             # `app`: whatever the caller passed

Such a call stays UNRESOLVED: nothing proves the receiver. When the repository declares exactly ONE function
or method with the called name (and the name is not one the language's own objects answer), that declaration
is offered as a CANDIDATE: on the call record, and grouped under `call_graph.candidate_edges`. It is never an
edge: the status, the reason, `call_graph.edges` and every resolved count are what they were.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "package.json": '{"name": "demo", "version": "1.0.0"}\n',
    "lib/response.js":
        "var res = {};\n"
        "res.send = function send(body) { return body; };\n"
        "res.push = function push(item) { return item; };\n"
        "res.render = function render(view) { return view; };\n"
        "res.status = function status(code) { return code; };\n"
        "module.exports = res;\n",
    "lib/app.js":
        "var app = {};\n"
        "app.use = function use(fn) { return fn; };\n"
        "app.render = function render(name) { return name; };\n"
        "module.exports = app;\n",
    "lib/router.js":
        "var proto = {};\n"
        "proto.use = function use(fn) { return fn; };\n"
        "proto.patch = function (x) { return x; };\n"
        "proto.status = 200;\n"
        "module.exports = proto;\n",
    "lib/store.js":
        "class Store {\n"
        "  saveAll(items) { return items; }\n"
        "  bigint() { return 1; }\n"
        "}\n"
        "function bigint() { return 2; }\n"
        "function format(path) { return path; }\n"
        "function direct() { return format('a'); }  // R-js-resolved\n"
        "class Editor {\n"
        "  patch(x) { return x; }\n"
        "}\n"
        "module.exports = { Store: Store, direct: direct };\n",
    "lib/handlers.js":
        "function one(req, res) {\n"
        "  res.send('x');  // C-js-unique-member\n"
        "  res.push(1);  // N-js-builtin-name\n"
        "  res.render('v');  // N-js-two-declarations\n"
        "  res.format('p');  // N-js-plain-function-only\n"
        "  res.status(404);  // C-js-data-key-elsewhere-is-no-definition\n"
        "}\n"
        "function two(thing, app) {\n"
        "  thing.saveAll([]);  // C-js-unique-class-method\n"
        "  thing.bigint();  // N-js-method-and-function\n"
        "  app.use(one);  // N-js-use-twice\n"
        "  thing.send('y');  // C-js-unique-member-again\n"
        "  thing.patch(1);  // N-js-also-a-property-elsewhere\n"
        "}\n"
        "var request = require('supertest');\n"
        "function three(app) {\n"
        "  request(app).post('/').send('z');  // N-js-library-call-result\n"
        "}\n"
        "module.exports = { one: one, two: two, three: three };\n",
    "rb/server.rb":
        "class Server\n"
        "  attr_accessor :level\n"
        "  def start_up\n"
        "    1\n"
        "  end\n"
        "  def each\n"
        "    2\n"
        "  end\n"
        "  def shared\n"
        "    3\n"
        "  end\n"
        "end\n"
        "class Other\n"
        "  def shared\n"
        "    4\n"
        "  end\n"
        "  def level\n"
        "    5\n"
        "  end\n"
        "end\n",
    "rb/runner.rb":
        "class Runner\n"
        "  def run(app)\n"
        "    app.start_up  # C-rb-unique\n"
        "    app.each  # N-rb-builtin-name\n"
        "    app.shared  # N-rb-two-declarations\n"
        "    app.level  # N-rb-also-an-accessor\n"
        "  end\n"
        "end\n",
}

CANDIDATE = {
    "C-js-unique-member": "lib/response.js#send", "C-js-unique-member-again": "lib/response.js#send",
    "C-js-unique-class-method": "lib/store.js#Store.saveAll", "C-rb-unique": "rb/server.rb#Server#start_up",
    "C-js-data-key-elsewhere-is-no-definition": "lib/response.js#status",
}
NONE = ["N-js-builtin-name", "N-js-two-declarations", "N-js-plain-function-only", "N-js-method-and-function",
        "N-js-use-twice", "N-js-library-call-result", "N-js-also-a-property-elsewhere", "N-rb-builtin-name", "N-rb-two-declarations", "N-rb-also-an-accessor"]


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def analysis(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("candidate-edges")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg30-candidate-edges")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    calls = []
    for p in sorted(work.rglob("call_graph_*.json")):
        calls.extend(json.loads(p.read_text()).get("calls") or [])

    def find(marker):
        f, line = next((f, i) for f, t in FILES.items() for i, ln in enumerate(t.splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line]
        if "library-call-result" in marker:
            hits = [r for r in hits if r.get("callee_name") == "send"]
        assert len(hits) == 1, (marker, hits)
        return hits[0]
    return bundle, find


@pytest.mark.parametrize("marker", sorted(CANDIDATE))
def test_the_one_declaration_of_the_name_is_offered_and_the_call_stays_unresolved(analysis, marker):
    _bundle, find = analysis
    r = find(marker)
    assert r["status"] == "UNRESOLVED", r
    assert "callee_symbol" not in r and "callee_file" not in r, r
    assert r["candidate_callee_symbol"] == CANDIDATE[marker], r
    assert r["candidate_callee_file"] == CANDIDATE[marker].split("#", 1)[0]
    assert r["candidate_basis"] == "unique_callable_name_in_repository"
    assert r["reason"] in ("ts_js_unknown_receiver_or_local_variable", "ts_js_complex_receiver_expression",
                           "ruby_unknown_receiver_method_declared_in_repository"), r


@pytest.mark.parametrize("marker", NONE)
def test_no_candidate_without_one_unambiguous_declaration(analysis, marker):
    _bundle, find = analysis
    r = find(marker)
    assert r["status"] != "RESOLVED_INTERNAL", r
    assert "candidate_callee_symbol" not in r and "candidate_basis" not in r, r


def test_a_resolved_call_has_no_candidate(analysis):
    _bundle, find = analysis
    r = find("R-js-resolved")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == "lib/store.js#format", r
    assert "candidate_callee_symbol" not in r


def test_the_bundle_lists_candidates_apart_from_edges(analysis):
    bundle, _find = analysis
    cg = bundle["call_graph"]
    cands = cg["candidate_edges"]
    got = {(e["caller_symbol"], e["callee_symbol"]): e for e in cands}
    assert set(got) == {
        ("lib/handlers.js#one", "lib/response.js#send"), ("lib/handlers.js#two", "lib/response.js#send"),
        ("lib/handlers.js#one", "lib/response.js#status"),
        ("lib/handlers.js#two", "lib/store.js#Store.saveAll"), ("rb/runner.rb#Runner#run", "rb/server.rb#Server#start_up"),
    }
    for e in cands:
        assert e["basis"] == "unique_callable_name_in_repository" and e["confidence"] == 0.3
        assert e["call_site_count"] == 1 and len(e["lines"]) == 1 and e["callee_file"] and e["caller_file"]
    assert cands == sorted(cands, key=lambda e: (e["language"], e["caller_file"], e["caller_symbol"], e["callee_symbol"]))
    # never among the proven edges, and not in any resolved count
    proven = {(e["caller_symbol"], e["callee_symbol"]) for e in cg["edges"]}
    assert not (set(got) & proven)
    s = cg["summary"]
    assert s["candidate_edges_total"] == 5
    assert s["candidate_edges_by_language"] == {"ruby": 1, "typescript_javascript": 4}
    assert s["candidate_call_sites_by_language"] == {"ruby": 1, "typescript_javascript": 4}
    assert s["resolved_internal_edges_total"] == len(cg["edges"])
    for lang, counts in s["by_language"].items():
        assert counts["call_sites_total"] == sum(counts[k] for k in ("RESOLVED_INTERNAL", "UNRESOLVED", "AMBIGUOUS", "EXTERNAL")), lang
    assert s["by_language"]["typescript_javascript"]["UNRESOLVED"] >= 3


def test_the_file_graph_gains_no_edge_from_a_candidate(analysis):
    bundle, _find = analysis
    file_edges = {(e.get("src"), e.get("dst")) for e in bundle.get("edges") or []}
    assert ("lib/handlers.js", "lib/response.js") not in file_edges
    assert ("rb/runner.rb", "rb/server.rb") not in file_edges


def test_the_unit_helpers():
    from analyzer_store import candidate_edges as ce
    idx = ce.unique_name_index([("a", "f.js", "f.js#a"), ("a", "f.js", "f.js#a"), ("b", "f.js", "f.js#b"),
                                ("b", "g.js", "g.js#b"), ("", "f.js", "f.js#")])
    assert idx == {"a": ("f.js", "f.js#a")}                      # the same declaration twice is one; two files are two
    edges, by_lang, sites = ce.group_candidate_edges({"ruby": [
        {"status": "UNRESOLVED", "caller_file": "x.rb", "caller_symbol": "x.rb#m", "line": 3,
         "candidate_callee_symbol": "y.rb#C#n", "candidate_callee_file": "y.rb", "candidate_basis": "b"},
        {"status": "UNRESOLVED", "caller_file": "x.rb", "caller_symbol": "x.rb#m", "line": 9,
         "candidate_callee_symbol": "y.rb#C#n", "candidate_callee_file": "y.rb", "candidate_basis": "b"},
        {"status": "RESOLVED_INTERNAL", "caller_symbol": "x.rb#m", "candidate_callee_symbol": "y.rb#C#z"},
        {"status": "UNRESOLVED", "caller_symbol": "x.rb#m"},
    ]})
    assert len(edges) == 1 and edges[0]["call_site_count"] == 2 and edges[0]["lines"] == [3, 9]
    assert by_lang == {"ruby": 1} and sites == {"ruby": 2}
