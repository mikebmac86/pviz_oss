# SPDX-License-Identifier: AGPL-3.0-only
"""P4a WP-A: artifact validation against the analysis scope (PVIZ-RELAUNCH-006).

P3 found kafka analyses with analysis_health=complete failing artifact validation: the worker
compared the bundle's SLOC (459,671) with the API pre-scan (1,150,520), which counts Java test
sources that the engine then left out (include_tests=False). The validator now compares with
the analysis scope (services.analysis_scope: the pre-scan minus the engine's declared exclusions,
applied with the engine's own predicate) and checks each language for lost output. Since fork
patch 0097 the engine analyzes Java tests by default and declares no exclusion; the exclusion
mechanism is still exercised through a run that sets include_tests=False.

Covered here: the scope measurement, legitimate exclusions passing, real loss of output failing
(one language, truncation, empty metrics), and both outcomes through the real analyzer and the
real analysis worker. The only stub in the worker tests is the network clone (as in P3).
"""
from __future__ import annotations

import json
import shutil
import tempfile
import uuid
from pathlib import Path

import pytest

from helpers import job_payload

pytestmark = pytest.mark.current

FIXTURE = Path("/tests/engine/fixtures/polyglot-mini")


# ------------------------------------------------------------------------------ fixtures

def _java_class(package: str, name: str, methods: int) -> str:
    body = "".join(
        f"    public int m{i}(int x) {{\n        int y = x + {i};\n        return y * 2;\n    }}\n\n"
        for i in range(methods)
    )
    return f"package {package};\n\n/** Generated for the P4a validation tests. */\npublic class {name} {{\n{body}}}\n"


def make_java_heavy_repo(dst: Path) -> Path:
    """polyglot-mini plus ~1k SLOC of Java main sources and ~3.2k SLOC of Java test sources:
    the test tree is ~70 % of the pre-scan SLOC, as in kafka (60 %)."""
    shutil.copytree(FIXTURE, dst, dirs_exist_ok=True)
    main = dst / "java/src/main/java/com/example"
    test = dst / "java/src/test/java/com/example"
    test.mkdir(parents=True, exist_ok=True)
    (main / "Big.java").write_text(_java_class("com.example", "Big", 260))
    (test / "BigTest.java").write_text(_java_class("com.example", "BigTest", 400))
    (test / "AppTests.java").write_text(_java_class("com.example", "AppTests", 400))
    # Python tests stay in scope: the engine analyzes them.
    (dst / "py/tests").mkdir(parents=True, exist_ok=True)
    (dst / "py/tests/test_calc.py").write_text("def test_add():\n    assert 1 + 1 == 2\n")
    return dst


@pytest.fixture
def java_heavy_repo(tmp_path):
    return make_java_heavy_repo(tmp_path / "repo")


def _prescan(root: Path):
    from services.repo_scan import _count_sloc_parallel_cached, _discover_all_code_files
    eligible, _ = _discover_all_code_files(root)
    sloc = _count_sloc_parallel_cached(eligible)
    return len(eligible), sum(sloc.values())


def _engine_exclusions():
    from services.analyzer_engine import load_engine
    return load_engine().scope_exclusions


def _java_tests_off_exclusions():
    """What the engine declares for a run that leaves Java tests out (include_tests=False): the mechanism the
    P3 kafka failure needed. With the default now True, _engine_exclusions() is empty."""
    import types
    from services.analyzer_engine import _scope_exclusions, load_engine
    load_engine()
    from analyzer.java.java_config import JavaAnalyzerCfg
    from analyzer.java.java_folder_index import _is_test_java_path
    return _scope_exclusions(lambda: types.SimpleNamespace(include_tests=False), JavaAnalyzerCfg, _is_test_java_path)


def _bundle(tmp_path: Path, by_ext: dict, files: int) -> Path:
    p = tmp_path / "bundle.json"
    p.write_text(json.dumps({
        "nodes": [], "edges": [],
        "meta": {"sloc_code": sum(by_ext.values()), "metrics_code_files": files, "sloc_by_ext_code": by_ext},
    }))
    return p


def _scope(**langs):
    from services.analysis_scope import AnalysisScope
    sloc = sum(s for _, s in langs.values())
    files = sum(f for f, _ in langs.values())
    return AnalysisScope(prescan_files=files, prescan_sloc=sloc, files=files, sloc=sloc,
                         files_by_language={k: f for k, (f, _) in langs.items()},
                         sloc_by_language={k: s for k, (_, s) in langs.items()})


# ------------------------------------------------------------------------------ scope measurement

def test_language_groups_cover_exactly_the_prescan_extensions():
    from services.analysis_scope import EXTENSION_LANGUAGE
    from services.repo_scan import SUPPORTED_EXTENSIONS
    assert set(EXTENSION_LANGUAGE) == set(SUPPORTED_EXTENSIONS)


def test_engine_analyzes_java_tests_by_default_and_declares_only_its_ignore_policy():
    assert [e.reason for e in _engine_exclusions()] == ["ignore_policy"]


def test_the_prescan_counts_what_the_engine_analyses(tmp_path):
    """Full-stack alignment (REMEDIATION Phase 5 item 3): the pre-scan measures a repository against the
    usage limits and is the validator's expectation, so it asks the engine's own ignore policy. What
    the engine leaves out (gitignored, vendored, minified, tool directories) is not counted; what it
    analyses is, including directories the pre-scan's former list skipped by name."""
    from services.analysis_scope import measure_analysis_scope
    from services.repo_scan import _discover_all_code_files
    root = tmp_path / "repo"
    files = {
        ".gitignore": "/generated-out/\n*.gen.py\n",
        "app/main.py": "def main():\n    return 1\n",
        "app/model.gen.py": "def generated():\n    return 2\n",          # gitignored by pattern
        "generated-out/big.py": "def a():\n    return 3\n",              # gitignored directory
        "Pods/Lib/lib.py": "def pod():\n    return 5\n",                 # vendored
        "bower_components/x/x.js": "function x() { return 6; }\n",       # vendored
        "node_modules/dep/index.js": "module.exports = 1;\n",            # tool directory
        "web/app.js": "export function hello() { return 7; }\n",
        "web/lib.min.js": "function a(){return 1}\n",                    # minified
        "web/types.d.ts": "export declare function t(): number;\n",      # declaration file
        # analysed by the engine, formerly skipped by the pre-scan's own list
        "build/tool.py": "def tool():\n    return 8\n",
        "gen/api.py": "def api():\n    return 9\n",
        "deps/local.py": "def local():\n    return 10\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    eligible, _other = _discover_all_code_files(root)
    assert sorted(p.relative_to(root).as_posix() for p in eligible) == [
        "app/main.py", "build/tool.py", "deps/local.py", "gen/api.py", "web/app.js"]
    scope = measure_analysis_scope(root, _engine_exclusions())
    assert scope.prescan_files == scope.files == 5 and scope.excluded == {}
    assert scope.files_by_language == {"python": 4, "typescript/javascript": 1}


def test_engine_declares_java_test_sources_out_of_scope_when_a_run_leaves_them_out():
    ex = _java_tests_off_exclusions()
    assert [e.reason for e in ex] == ["java_test_sources"]
    assert ex[0].extensions == frozenset({".java"})


def test_scope_removes_java_test_sources_with_the_engines_predicate(java_heavy_repo):
    from services.analysis_scope import measure_analysis_scope
    files, sloc = _prescan(java_heavy_repo)
    scope = measure_analysis_scope(java_heavy_repo, _java_tests_off_exclusions())
    ex = scope.excluded["java_test_sources"]
    assert ex["files"] == 2 and ex["sloc"] > 0.6 * sloc                # BigTest.java, AppTests.java
    assert (scope.prescan_files, scope.prescan_sloc) == (files, sloc)    # same discovery and counter
    assert scope.files == files - 2 and scope.sloc == sloc - ex["sloc"]
    assert scope.files_by_language["java"] == len(list(FIXTURE.rglob("*.java"))) + 1   # + Big.java
    assert scope.files_by_language["python"] >= 1 and "py/tests" not in json.dumps(scope.excluded)


def test_scope_without_exclusions_is_the_prescan(java_heavy_repo):
    from services.analysis_scope import measure_analysis_scope
    files, sloc = _prescan(java_heavy_repo)
    scope = measure_analysis_scope(java_heavy_repo, ())
    assert (scope.files, scope.sloc, scope.excluded) == (files, sloc, {})


# ------------------------------------------------------------------------------ validator

def test_p3_kafka_figures_fail_on_the_prescan_basis_and_pass_on_the_scope(tmp_path):
    """The recorded P3 kafka numbers: shallow 1,150,520, bundle 459,671 (ratio 0.600 > 0.5)."""
    from services.analysis_scope import AnalysisScope
    from services.validation import validate_artifact
    b = _bundle(tmp_path, {".java": 438596, ".py": 20928, "": 147}, files=4106)
    old = validate_artifact(json_path=str(b), expected_file_count=6453, expected_sloc=1150520)
    assert not old.ok and "SLOC mismatch" in old.reason and "ratio=0.600" in old.reason
    scope = AnalysisScope(prescan_files=6453, prescan_sloc=1150520, files=4100, sloc=458836,
                          files_by_language={"java": 3916, "python": 184},
                          sloc_by_language={"java": 438488, "python": 20348},
                          excluded={"java_test_sources": {"files": 2353, "sloc": 691684}})
    new = validate_artifact(json_path=str(b), expected_file_count=6453, expected_sloc=1150520, scope=scope)
    assert new.ok, new.reason
    assert "java_test_sources=2353 files/691684 sloc" in new.reason
    assert new.details["scoped_sloc"] == 458836 and new.details["json_sloc"] == 459671


def test_lost_language_output_fails_although_totals_are_within_tolerance(tmp_path):
    from services.validation import validate_artifact
    scope = _scope(java=(100, 10000), python=(30, 3000))
    b = _bundle(tmp_path, {".java": 10000}, files=100)                  # every Python file lost
    r = validate_artifact(json_path=str(b), expected_file_count=0, expected_sloc=0, scope=scope)
    assert not r.ok and r.reason.startswith("Analyzer output missing for python"), r.reason
    # The total alone (10,000 vs 13,000: ratio 0.23) would not have caught it.
    assert abs(10000 - 13000) / 13000 < 0.5


def test_truncated_language_output_fails(tmp_path):
    from services.validation import validate_artifact
    scope = _scope(java=(1000, 100000))
    b = _bundle(tmp_path, {".java": 40000}, files=400)                  # 60 % of the Java SLOC missing
    r = validate_artifact(json_path=str(b), expected_file_count=0, expected_sloc=0, scope=scope)
    assert not r.ok and r.reason.startswith("Analyzer output missing for java") and "deficit=0.600" in r.reason


def test_empty_analyzer_metrics_fail_as_missing_output(tmp_path):
    from services.validation import validate_artifact
    p = tmp_path / "bundle.json"
    p.write_text(json.dumps({"nodes": [], "edges": [], "meta": {"analysis_health": "complete"}}))
    r = validate_artifact(json_path=str(p), expected_file_count=0, expected_sloc=0, scope=_scope(go=(10, 900)))
    assert not r.ok and r.reason.startswith("Analyzer output missing: bundle meta.sloc_code=None")


def test_excess_output_beyond_tolerance_still_fails(tmp_path):
    from services.validation import validate_artifact
    b = _bundle(tmp_path, {".py": 31000}, files=100)
    r = validate_artifact(json_path=str(b), expected_file_count=0, expected_sloc=0, scope=_scope(python=(100, 20000)))
    assert not r.ok and r.reason.startswith("SLOC mismatch between analysis scope and JSON")


def test_file_count_uses_the_analyzers_per_file_count(tmp_path):
    """Go nodes are keyed by package import path; the bundle's own per-file count is used instead
    (P3 prometheus: 1,023 scanned files vs 267 countable nodes failed validation)."""
    from services.validation import validate_artifact
    b = _bundle(tmp_path, {".go": 300000, ".ts": 50000}, files=1020)
    r = validate_artifact(json_path=str(b), expected_file_count=0, expected_sloc=0,
                          scope=_scope(go=(800, 300000), **{"typescript/javascript": (223, 50000)}))
    assert r.ok, r.reason
    b = _bundle(tmp_path, {".go": 300000, ".ts": 50000}, files=267)
    r = validate_artifact(json_path=str(b), expected_file_count=0, expected_sloc=0,
                          scope=_scope(go=(800, 300000), **{"typescript/javascript": (223, 50000)}))
    assert not r.ok and r.reason.startswith("File count mismatch between analysis scope")


def test_small_languages_are_not_checked_on_their_own(tmp_path):
    from services.validation import validate_artifact
    b = _bundle(tmp_path, {".java": 10000}, files=100)
    r = validate_artifact(json_path=str(b), expected_file_count=0, expected_sloc=0,
                          scope=_scope(java=(100, 10000), ruby=(2, 300)))
    assert r.ok, r.reason


def test_worker_classifies_missing_output_as_hard():
    """S2 (P4b D4): missing analyzer output is never a warning; only a metrics mismatch is soft."""
    from services.validation import ValidationResult
    from workers.analysis_task import _classify_validation_failure
    assert _classify_validation_failure(ValidationResult(False, "Analyzer output missing for java: x")) == \
        ("VALIDATION_FAILED_OUTPUT_MISSING", False)
    assert _classify_validation_failure(ValidationResult(False, "Missing top-level key 'nodes'")) == \
        ("VALIDATION_FAILED_STRUCTURE", False)
    assert _classify_validation_failure(ValidationResult(False, "SLOC mismatch between analysis scope and JSON")) == \
        ("VALIDATION_FAILED_REPO_METADATA", True)


# ------------------------------------------------------------------------------ real analyzer

def test_real_analyzer_includes_java_tests_and_validates_against_the_scope(java_heavy_repo):
    from services.analysis_scope import measure_analysis_scope
    from services.analyzer import job_work_root, run_pviz_analyzer
    from services.validation import validate_artifact
    jid = f"p4a-scope-{uuid.uuid4().hex[:8]}"
    try:
        r = run_pviz_analyzer(repo_path=java_heavy_repo, job_id=jid)
        bundle = json.loads(Path(r.standard_json).read_text())
        meta = bundle["meta"]
        assert meta["analysis_health"] == "complete"
        scope = measure_analysis_scope(java_heavy_repo, _engine_exclusions())
        files, sloc = _prescan(java_heavy_repo)
        assert scope.excluded == {} and (scope.files, scope.sloc) == (files, sloc)   # no exclusion: scope == pre-scan
        # The engine analyzed the Java test sources as well as the main sources (fork patch 0097).
        nodes = bundle["nodes"]
        names = list(nodes) if isinstance(nodes, dict) else [str(n.get("file") or n.get("node_id")) for n in nodes]
        assert any(n.endswith("BigTest.java") for n in names) and any(n.endswith("AppTests.java") for n in names)
        java = meta["sloc_by_ext_code"][".java"]
        assert abs(java - scope.sloc_by_language["java"]) <= 0.1 * scope.sloc_by_language["java"]
        new = validate_artifact(json_path=r.standard_json, artifacts_root=r.artifacts_root,
                                expected_file_count=files, expected_sloc=sloc, scope=scope)
        assert new.ok, new.reason
        # The plain pre-scan basis agrees too now that nothing is left out.
        old = validate_artifact(json_path=r.standard_json, artifacts_root=r.artifacts_root,
                                expected_file_count=files, expected_sloc=sloc)
        assert old.ok, old.reason
    finally:
        shutil.rmtree(job_work_root(jid), ignore_errors=True)


# ------------------------------------------------------------------------------ real worker

@pytest.fixture
def java_heavy_clone(monkeypatch):
    """clone_repo_to_temp -> a fresh java-heavy repo at <tmp>/pviz-repo-* (where the real clone lands)."""
    import workers.analysis_task as at
    clones = []

    def fake_clone(repo_url, branch=None, **kw):
        d = Path(tempfile.mkdtemp(prefix="pviz-repo-"))
        make_java_heavy_repo(d)
        clones.append(d)
        return str(d)
    monkeypatch.setattr(at, "clone_repo_to_temp", fake_clone)
    return clones


def _run_job(client, db, user):
    from s0.models import Job
    from workers.analysis_task import run_full_analysis_job
    r = client.post("/jobs/github", json=job_payload(), headers=user.headers)
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    run_full_analysis_job(jid, 0)
    db.expire_all()
    return db.get(Job, uuid.UUID(jid))


def test_worker_completes_a_java_repo_with_a_large_test_tree_without_warning(client, db, verified_user,
                                                                             java_heavy_clone, capsys):
    from services.analysis_scope import measure_analysis_scope
    job = _run_job(client, db, verified_user)
    assert job.status == "completed"
    assert job.error_code is None and job.error_message is None
    with tempfile.TemporaryDirectory() as d:
        scope = measure_analysis_scope(make_java_heavy_repo(Path(d) / "r"), _engine_exclusions())
    assert (job.file_count, job.sloc) == (scope.files, scope.sloc)       # the worker measured the scope (= the pre-scan)
    out = capsys.readouterr().out
    assert "[VALIDATION] scope reconciliation" in out and '"java_test_sources"' not in out   # Java tests are analyzed
    assert not java_heavy_clone[0].exists()


def test_worker_fails_a_job_whose_language_output_was_lost(client, db, verified_user, java_heavy_clone, monkeypatch):
    """The analyzer 'loses' its Java output (bundle meta and nodes): the job fails ARTIFACT_INVALID,
    nothing is published and the reservation is released (S2: never a warning)."""
    import workers.analysis_task as at
    real = at.run_analyzer_isolated

    def lossy(**kw):
        res = real(**kw)
        p = Path(res.standard_json)
        b = json.loads(p.read_text())
        meta = b["meta"]
        lost = int(meta["sloc_by_ext_code"].pop(".java"))
        meta["sloc_code"] -= lost
        b["nodes"] = [n for n in b["nodes"] if not str(n.get("file") or "").endswith(".java")] \
            if isinstance(b["nodes"], list) else {k: n for k, n in b["nodes"].items()
                                                   if not str(n.get("file") or "").endswith(".java")}
        p.write_text(json.dumps(b))
        return res
    monkeypatch.setattr(at, "run_analyzer_isolated", lossy)
    from s0.models import UsageEvent
    job = _run_job(client, db, verified_user)
    assert job.status == "failed" and job.error_code == "ARTIFACT_INVALID"
    assert job.error_message.startswith("VALIDATION_FAILED_OUTPUT_MISSING: Analyzer output missing for java")
    assert job.artifact_path is None
    assert db.query(UsageEvent).filter(UsageEvent.job_id == job.id).one().state == "released"
