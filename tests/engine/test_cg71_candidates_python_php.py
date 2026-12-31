# SPDX-License-Identifier: AGPL-3.0-only
"""Finding M18 for Python and PHP (owner decision 2026-12-02: a separate, labelled list, never an edge).

    def run(app): app.start_up()          # Python: `app` is a parameter of unknown type
    function run($app) { $app->startUp(); }  // PHP: `$app` is untyped

As for TS/JS and Ruby (test_cg30): the call keeps its status and reason; when the repository declares exactly ONE
method of the called name (and the name is not one the language's own objects answer) that method is offered as a
candidate, on the record and under `call_graph.candidate_edges`. Python offers only methods of top-level classes:
a module function of the same name (or a nested class's method) makes the name not unique. Ruby no longer offers
a repository method for a Rack request / response name (`response.status`).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "py/server.py": """\
class Server:
    def start_up(self):
        return 1

    def shared(self):
        return 2

    def append(self, x):
        return x

    def loaded(self):
        return 3


class Other:
    def shared(self):
        return 4


def helper_fn():
    return 5


def loaded():
    return 6
""",
    "py/runner.py": """\
def run(app):
    app.start_up()  # C-py-unique
    app.shared()  # N-py-two-methods
    app.append(1)  # N-py-builtin-name
    app.helper_fn()  # N-py-function-only
    app.loaded()  # N-py-method-and-function
""",
    "tests/test_runner_py.py": """def test_start(app):
    app.start_up()  # C-py-from-test
""",
    "composer.json": '{"name": "acme/demo", "autoload": {"psr-4": {"Acme\\\\": "src/"}}}\n',
    "src/Server.php": """\
<?php
namespace Acme;

class Server
{
    public function startUp() { return 1; }
    public function shared() { return 2; }
    public function getMessage() { return 'm'; }
}
""",
    "src/Other.php": """\
<?php
namespace Acme;

class Other
{
    public function shared() { return 3; }
}
""",
    "src/Runner.php": """\
<?php
namespace Acme;

class Runner
{
    public function run($app)
    {
        $app->startUp(); // C-php-unique
        $app->shared(); // N-php-two-methods
        $app->getMessage(); // N-php-builtin-name
    }
}
""",
    "Gemfile": 'source "https://rubygems.org"\ngem "rack"\n',
    "rb/app.rb": """\
class App
  def status
    1
  end

  def warm_up
    2
  end
end
""",
    "rb/handler.rb": """\
class Handler
  def handle(response, app)
    response.status # N-rb-rack-name
    app.warm_up # C-rb-unique
  end
end
""",
}

PY_REASONS = {"python_attribute_call_complex_receiver", "python_attribute_call_unknown_receiver_type",
              "python_receiver_shadowed_by_local_binding"}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def analysis(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("cg71")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg71-candidates-python-php")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    calls = []
    for p in sorted(work.rglob("call_graph_*.json")):
        calls.extend(json.loads(p.read_text()).get("calls") or [])

    def find(marker, name):
        f, line = next((f, i) for f, t in FILES.items() for i, ln in enumerate(t.splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == name]
        assert len(hits) == 1, (marker, hits)
        return hits[0]
    find.bundle_path = Path(result.standard_json)
    find.tmp = tmp
    return bundle, find


def test_python_one_method_is_offered_and_the_call_keeps_its_status(analysis):
    _b, find = analysis
    r = find("C-py-unique", "start_up")
    assert r["status"] in ("UNRESOLVED", "AMBIGUOUS") and r["reason"] in PY_REASONS, r
    assert "callee_symbol" not in r, r
    assert (r["candidate_callee_symbol"], r["candidate_basis"]) == (
        "py/server.py#Server.start_up", "unique_callable_name_in_repository"), r


@pytest.mark.parametrize("marker, name", [
    ("N-py-two-methods", "shared"),
    ("N-py-builtin-name", "append"),
    ("N-py-function-only", "helper_fn"),
    ("N-py-method-and-function", "loaded"),
])
def test_python_no_candidate_without_one_method(analysis, marker, name):
    _b, find = analysis
    r = find(marker, name)
    assert r["status"] != "RESOLVED_INTERNAL" and "candidate_callee_symbol" not in r, r


def test_php_one_method_is_offered_and_the_call_stays_unresolved(analysis):
    _b, find = analysis
    r = find("C-php-unique", "startUp")
    assert (r["status"], r["reason"]) == ("UNRESOLVED", "php_unknown_receiver_variable"), r
    assert r["candidate_callee_file"] == "src/Server.php" and r["candidate_callee_symbol"].startswith("src/Server.php#")
    assert r["candidate_callee_symbol"].endswith("startUp"), r


@pytest.mark.parametrize("marker, name", [("N-php-two-methods", "shared"), ("N-php-builtin-name", "getMessage")])
def test_php_no_candidate_without_one_method(analysis, marker, name):
    _b, find = analysis
    r = find(marker, name)
    assert r["status"] != "RESOLVED_INTERNAL" and "candidate_callee_symbol" not in r, r


def test_ruby_rack_names_are_never_a_candidate(analysis):
    _b, find = analysis
    assert "candidate_callee_symbol" not in find("N-rb-rack-name", "status")
    assert find("C-rb-unique", "warm_up")["candidate_callee_symbol"] == "rb/app.rb#App#warm_up"


def test_candidates_stay_out_of_edges_and_resolved_counts(analysis):
    bundle, _f = analysis
    cg = bundle["call_graph"]
    langs = cg["summary"]["candidate_edges_by_language"]
    assert langs.get("python") == 2 and langs.get("php") == 1 and langs.get("ruby") == 1, langs
    proven = {(e["caller_symbol"], e["callee_symbol"]) for e in cg["edges"]}
    assert not ({(e["caller_symbol"], e["callee_symbol"]) for e in cg["candidate_edges"]} & proven)
    assert cg["summary"]["resolved_internal_edges_total"] == len(cg["edges"])


def test_a_candidate_lowers_the_confidence_of_a_never_called_finding(analysis):
    """`Server.start_up` has no proven caller and two call sites name it as their candidate. A candidate may be wrong,
    so the method is still listed (2026-12-03, review: it was removed from the list), with a confidence 0.30 below
    `Server.loaded`'s, whose only call site has no candidate, and the call sites named in its reason."""
    bundle, _f = analysis
    dead = {(d.get("file"), d.get("symbol")): d for d in bundle["code_quality"]["dead_code"]["top_candidates"]}
    start, loaded = dead[("py/server.py", "Server.start_up")], dead[("py/server.py", "Server.loaded")]
    assert round(loaded["confidence"] - start["confidence"], 2) == 0.30, (start, loaded)
    assert "2 unresolved call site(s) name it as their candidate target" in start["reason"], start


def _affected(find, *extra):
    import subprocess
    slicer = Path("/app/pviz_engine/slicer/pviz_slice.py")
    out = find.tmp / f"affected-{len(extra)}.json"
    p = subprocess.run([sys.executable, str(slicer), str(find.bundle_path), "affected-tests", "--symbol",
                        "py/server.py#Server.start_up", "-o", str(out), "--quiet", *extra],
                       cwd=str(slicer.parent), capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(out.read_text(encoding="utf-8"))["result"]


def test_affected_tests_follow_candidates_only_when_asked(analysis):
    """`tests/test_runner_py.py::test_start` reaches `Server.start_up` only through a candidate edge."""
    _b, find = analysis
    plain = _affected(find)
    assert not any(t["test_file"] == "tests/test_runner_py.py" for t in plain.get("tests") or ()), plain.get("tests")
    with_c = _affected(find, "--include-candidates")
    assert with_c["query"]["include_candidates"] is True
    hits = [t for t in with_c.get("tests") or () if t["test_file"] == "tests/test_runner_py.py"]
    assert hits and hits[0]["basis"] == "candidate", with_c.get("tests")
