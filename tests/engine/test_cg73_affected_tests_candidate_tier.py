# SPDX-License-Identifier: AGPL-3.0-only
"""affected-tests with candidate calls: a test the proven call graph reaches keeps its proven basis (review of
2026-12-03).

`test_launch` reaches `Server.start_up` through proven calls (launch -> Server.boot -> Server.start_up, three hops) and
also through a candidate call (`app.start_up()`, one hop). Walking both kinds of hop in one pass, the shorter candidate
hop claimed the test first and it was reported with basis `candidate`, so a consumer that sets candidates aside lost a
proven test. `test_only_candidate` is reachable through the candidate hop only.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

FILES = {
    "py/__init__.py": "",
    "py/server.py": """\
class Server:
    def start_up(self):
        return 1

    def boot(self):
        return self.start_up()


def launch():
    return Server().boot()
""",
    "tests/test_app.py": """\
from py.server import launch


def test_launch(app):
    launch()
    app.start_up()


def test_only_candidate(app):
    app.start_up()
""",
}
SEED = "py/server.py#Server.start_up"


@pytest.fixture(scope="module")
def affected(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("cg73")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg73-affected-tests-candidate-tier")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    cg = bundle["call_graph"]
    assert (("tests/test_app.py#test_launch", SEED) in
            {(e["caller_symbol"], e["callee_symbol"]) for e in cg["candidate_edges"]}), cg["candidate_edges"]
    assert {(e["caller_symbol"], e["callee_symbol"]) for e in cg["edges"]} >= {
        ("tests/test_app.py#test_launch", "py/server.py#launch"), ("py/server.py#Server.boot", SEED)}, cg["edges"]

    def run(*extra):
        slicer = Path("/app/pviz_engine/slicer/pviz_slice.py")
        out = tmp / f"affected-{len(extra)}.json"
        p = subprocess.run([sys.executable, str(slicer), str(result.standard_json), "affected-tests", "--symbol", SEED,
                            "-o", str(out), "--quiet", *extra],
                           cwd=str(slicer.parent), capture_output=True, text=True, timeout=300)
        assert p.returncode == 0, p.stderr[-2000:]
        return {t["test"]: t for t in json.loads(out.read_text(encoding="utf-8"))["result"].get("tests") or ()}
    return run


def test_a_proven_test_keeps_its_basis_when_candidates_are_followed(affected):
    plain = affected()
    assert plain["tests/test_app.py#test_launch"]["basis"] == "call_graph", plain
    assert "tests/test_app.py#test_only_candidate" not in plain
    with_candidates = affected("--include-candidates")
    proven = with_candidates["tests/test_app.py#test_launch"]
    assert proven["basis"] == "call_graph" and proven["chain"] == plain["tests/test_app.py#test_launch"]["chain"], proven
    assert with_candidates["tests/test_app.py#test_only_candidate"]["basis"] == "candidate", with_candidates
