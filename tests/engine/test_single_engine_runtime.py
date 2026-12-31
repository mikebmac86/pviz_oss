# SPDX-License-Identifier: AGPL-3.0-only
"""P3: the application has exactly one analyzer and one slicer (backend/pviz_engine).

Replaces dev/phase3/engine_selection.py and dev/phase4/slicer_selection.py (deleted in P3):
their isolation scenarios (API imports no engine, helper overrides and GEM_HOME scoped to a
run, foreign-import / shadowed-module / missing-engine guards, slicer root and cwd) are kept
here; the selection scenarios (legacy/reference values, pairing) no longer exist and are
replaced by checks that nothing can select or reach a second implementation.

Runs inside the backend image, offline (tests/run_engine_tests.sh). Scenarios that must start
from a clean interpreter run in a child process.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

APP = Path("/app")


def _py(code: str, *, env: dict | None = None, cwd: str = "/app", timeout: int = 600) -> subprocess.CompletedProcess:
    e = {k: v for k, v in os.environ.items() if k not in ("PVIZ_ANALYZER_ENGINE", "PVIZ_SLICER_ENGINE",
                                                          "PVIZ_ENGINE_CHANGE_APPROVED")}
    e.update(env or {})
    return subprocess.run([sys.executable, "-c", code], cwd=cwd, env=e, capture_output=True, text=True,
                          timeout=timeout)


# --------------------------------------------------------------- one implementation on disk

def test_legacy_implementations_absent_from_image():
    assert not (APP / "saas_analyzer").exists()
    assert not (APP / "slicer").exists()
    assert not (APP / "tools").exists()
    assert not Path("/opt/pviz").exists(), "legacy helper copies (/opt/pviz) must not ship"
    assert (APP / "pviz_engine" / "saas_analyzer" / "core" / "json_export.py").is_file()
    assert (APP / "pviz_engine" / "slicer" / "pviz_slice.py").is_file()


def test_exactly_one_analyzer_and_one_slicer_entry_point_in_image():
    analyzers = sorted(str(p.relative_to(APP)) for p in APP.rglob("json_export.py") if p.parent.name == "core")
    slicers = sorted(str(p.relative_to(APP)) for p in APP.rglob("pviz_slice.py"))
    assert analyzers == ["pviz_engine/saas_analyzer/core/json_export.py"]
    assert slicers == ["pviz_engine/slicer/pviz_slice.py"]


def test_no_legacy_helper_environment_in_image():
    from services.analyzer_engine import HELPER_OVERRIDE_ENV
    present = [k for k in HELPER_OVERRIDE_ENV if k in os.environ]
    assert present == [], f"image ENV still sets helper overrides: {present}"
    assert "/opt/pviz/bin" not in os.environ.get("PATH", "")
    assert os.environ.get("GEM_HOME") == "/opt/pviz-ref/gems" == os.environ.get("GEM_PATH")


def test_legacy_packages_cannot_be_imported():
    r = _py("import importlib.util, sys; sys.path.insert(0, '/app');"
            "print(importlib.util.find_spec('saas_analyzer'), importlib.util.find_spec('slicer'))")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["None", "None"]


def test_application_code_has_no_legacy_reference():
    """No application module imports the removed analyzer, runs the removed slicer or reads a
    selection flag. The vendored engine is excluded: its own folder-as-root modules include
    alternate-layout `saas_analyzer.*` import fallbacks, refused at runtime (see below)."""
    pattern = re.compile(r"from saas_analyzer|import saas_analyzer|backend/slicer\b|Path\(\"slicer\"\)|"
                         r"configured_engine|configured_slicer|LegacySliceId|ReferenceSliceId|slicerEngine")
    offenders = []
    for p in list(APP.glob("*.py")) + [p for d in ("api", "services", "workers", "schemas", "ai_wrapper", "scripts")
                                       for p in (APP / d).rglob("*.py")]:
        text = p.read_text(encoding="utf-8", errors="replace")
        for m in pattern.finditer(text):
            offenders.append(f"{p.relative_to(APP)}: {m.group(0)}")
    assert offenders == []
    flags = [str(p.relative_to(APP)) for p in APP.rglob("*.py")
             if "pviz_engine" not in p.parts and p.name != "engine_identity.py"
             and re.search(r"PVIZ_(ANALYZER|SLICER)_ENGINE|PVIZ_ENGINE_CHANGE_APPROVED", p.read_text(errors="replace"))]
    assert flags == [], "only services/engine_identity.py may name the removed settings (to refuse them)"


# --------------------------------------------------------------- no selection, fail closed

@pytest.mark.parametrize("name,value", [("PVIZ_ANALYZER_ENGINE", "legacy"), ("PVIZ_ANALYZER_ENGINE", "reference"),
                                        ("PVIZ_ANALYZER_ENGINE", ""), ("PVIZ_SLICER_ENGINE", "legacy"),
                                        ("PVIZ_ENGINE_CHANGE_APPROVED", "r1")])
@pytest.mark.parametrize("guard", ["services.analyzer_engine:verify_engine_or_exit",
                                   "services.slicer_engine:verify_slicer_or_exit"])
def test_removed_selection_settings_refuse_worker_start(name, value, guard):
    mod, fn = guard.split(":")
    r = _py(f"import {mod} as m; m.{fn}('probe')", env={name: value})
    assert r.returncode == 78, (r.stdout, r.stderr)
    assert f"{name} is no longer supported" in r.stderr and "refusing to start" in r.stderr


def test_worker_guards_pass_without_selection_settings():
    from services.engine_identity import engine_version
    r = _py("from services.analyzer_engine import verify_engine_or_exit as a; "
            "from services.slicer_engine import verify_slicer_or_exit as s; print(a('probe')); print(s('probe'))")
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert [ln for ln in lines if ln.startswith("pviz_engine@")] == [engine_version(), engine_version()]
    assert "29 public slice ids available" in r.stdout and "preflight OK" in r.stdout


def test_worker_entrypoints_import_and_use_the_guards():
    r = _py("import worker_analysis, worker_slice; print('ok')")
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr
    assert "verify_engine_or_exit" in (APP / "worker_analysis.py").read_text()
    assert "verify_slicer_or_exit" in (APP / "worker_slice.py").read_text()


def test_slicer_preflight_fails_closed_when_incomplete(tmp_path):
    """A slicer tree missing a required file (or a public command) is reported, never substituted."""
    import shutil
    from services.slicer_engine import preflight
    root = tmp_path / "backend"
    shutil.copytree(APP / "pviz_engine" / "slicer", root / "pviz_engine" / "slicer")
    (root / "pviz_engine" / "slicer" / "pviz_slicer" / "loader.py").unlink()
    report = preflight(root)
    assert report["ok"] is False and report["checks"][0]["check"] == "slicer_files"


def test_slice_worker_refuses_to_start_on_an_incomplete_slicer(tmp_path):
    import shutil
    root = tmp_path / "backend"
    root.mkdir()
    for f in APP.glob("*.py"):
        shutil.copy2(f, root / f.name)
    for d in ("services", "schemas"):
        shutil.copytree(APP / d, root / d, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(APP / "pviz_engine" / "slicer", root / "pviz_engine" / "slicer",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (root / "pviz_engine" / "slicer" / "pviz_slice.py").unlink()
    r = _py("import worker_slice; worker_slice.main()", cwd=str(root), env={"PYTHONPATH": str(root)})
    assert r.returncode == 78, (r.stdout[-500:], r.stderr[-500:])
    assert "cannot run every public slice" in r.stderr


# --------------------------------------------------------------- isolation (from engine_selection)

def test_api_import_loads_no_engine_code():
    r = _py("import json, sys, main; watch=('analyzer','analyzer_store','core','adapters','i_o','services.analyzer',"
            "'services.slice_runner','workers.analysis_task','workers.slice_task','tree_sitter_language_pack','pviz_slicer');"
            "print(json.dumps(sorted(m for m in sys.modules if m.split('.')[0] in watch or m.startswith(watch))))")
    assert r.returncode == 0, r.stderr[-800:]
    assert json.loads(r.stdout.strip().splitlines()[-1]) == []


def test_runtime_env_scopes_helper_overrides_and_gem_home():
    r = _py(f"""
import os, json
os.environ['PVIZ_GOEXTRACT_BIN'] = '/bogus/goextract'
os.environ['GEM_HOME'] = '/bogus/gems'
from services.analyzer_engine import engine_runtime_env, HELPER_OVERRIDE_ENV
with engine_runtime_env():
    inside = {{k: os.environ.get(k) for k in ('PVIZ_GOEXTRACT_BIN', 'GEM_HOME', 'GEM_PATH')}}
    leaked = [k for k in HELPER_OVERRIDE_ENV if k in os.environ]
after = {{k: os.environ.get(k) for k in ('PVIZ_GOEXTRACT_BIN', 'GEM_HOME')}}
print(json.dumps([inside, leaked, after]))
""")
    assert r.returncode == 0, r.stderr
    inside, leaked, after = json.loads(r.stdout.strip().splitlines()[-1])
    assert inside == {"PVIZ_GOEXTRACT_BIN": None, "GEM_HOME": "/opt/pviz-ref/gems", "GEM_PATH": "/opt/pviz-ref/gems"}
    assert leaked == []
    assert after == {"PVIZ_GOEXTRACT_BIN": "/bogus/goextract", "GEM_HOME": "/bogus/gems"}


def test_runtime_env_restored_after_failure_and_failure_surfaces():
    r = _py("""
import os
os.environ['PVIZ_RUBY_EXTRACT'] = '/x'
from services.analyzer_engine import engine_runtime_env
try:
    with engine_runtime_env():
        raise ValueError('boom')
except ValueError:
    pass
print(os.environ.get('PVIZ_RUBY_EXTRACT'))
""")
    assert r.returncode == 0 and r.stdout.strip() == "/x", r.stderr


def test_analyzer_failure_is_an_analyzer_failure(tmp_path):
    r = _py(f"""
import services.analyzer_engine as ae, services.analyzer as a
eng = ae.load_engine()
def boom(**kw): raise RuntimeError('engine exploded')
ae._ENGINE = eng.__class__(**{{**eng.__dict__, 'build_llm_bundle_headless': boom}})
import os; os.environ['PVIZ_WORK_DIR'] = '{tmp_path}'
os.makedirs('{tmp_path}/repo', exist_ok=True)
try:
    a.run_pviz_analyzer(repo_path='{tmp_path}/repo', job_id='j1')
except a.AnalyzerFailure as e:
    print('AnalyzerFailure', e.returncode, 'engine exploded' in str(e))
""")
    assert r.stdout.strip().splitlines()[-1] == "AnalyzerFailure 1 True", r.stderr[-800:]


def test_foreign_saas_analyzer_import_during_a_run_is_refused():
    r = _py("""
import sys, types
from services.analyzer_engine import engine_runtime_env, EngineConfigError
try:
    with engine_runtime_env():
        sys.modules['saas_analyzer'] = types.ModuleType('saas_analyzer')
except EngineConfigError as e:
    print('refused', 'alternate-layout' in str(e))
""")
    assert r.stdout.strip() == "refused True", r.stderr


def test_shadowed_engine_module_refuses_to_load(tmp_path):
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "__init__.py").write_text("")
    r = _py(f"import sys; sys.path.insert(0, '{tmp_path}');"
            "from services.analyzer_engine import load_engine, EngineConfigError\n"
            "try:\n    load_engine()\nexcept EngineConfigError as e:\n    print('refused', 'core' in str(e))")
    assert r.stdout.strip() == "refused True", r.stderr


def test_missing_engine_refuses_to_load(tmp_path):
    r = _py(f"import services.analyzer_engine as ae; from pathlib import Path; ae.ANALYZER_DIR = Path('{tmp_path}/none')\n"
            "try:\n    ae.load_engine()\nexcept ae.EngineConfigError as e:\n    print('refused', 'not found' in str(e))")
    assert r.stdout.strip() == "refused True", r.stderr


def test_engine_version_is_the_digest_of_the_engine_sources():
    """The image records the source-tree digest before the helper builds; it is the engine version while the
    running sources are the recorded ones."""
    from services.engine_identity import (DIGEST_FILE, VERIFIED_TREES, compute_tree_sha256, engine_identity,
                                          engine_version)
    digest, word, sources = (APP / "pviz_engine" / DIGEST_FILE).read_text().split()
    assert len(digest) == 64 and word == "sources" and len(sources) == 64
    version = engine_identity()
    assert version["name"] == "pviz_engine" and version["version"] == engine_version() \
        and version["version"] == f"pviz_engine@{version['tree_sha256'][:16]}"
    unchanged = compute_tree_sha256(APP / "pviz_engine", only=VERIFIED_TREES) == sources
    # sources mounted over the image's (the fast test loop) must not carry the image's version
    assert (version["tree_sha256"] == digest) is unchanged


def test_a_recorded_digest_is_checked_against_the_running_sources(tmp_path):
    """2026-12-03 (review): the recorded digest was trusted as it stood, so sources mounted over an image, or a
    digest file written on a host, reported another tree's version."""
    from services.engine_identity import DIGEST_FILE, compute_tree_sha256, resolve_tree_sha256, write_engine_digest
    root = tmp_path / "e"
    for rel, text in (("slicer/pviz_slice.py", "a = 1\n"), ("saas_analyzer/core/json_export.py", "b = 2\n"),
                      ("tools/goextract/main.go", "package main\n")):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    recorded = write_engine_digest(root)
    assert resolve_tree_sha256(root) == recorded == compute_tree_sha256(root)
    # a helper build output lands in the tree: the recorded digest still stands
    (root / "tools/goextract/goextract").write_bytes(b"\x7fELF")
    (root / "tools/rustparser_cli/target").mkdir(parents=True)
    (root / "tools/rustparser_cli/target/x").write_text("built")
    assert resolve_tree_sha256(root) == recorded
    # a source changes under the recorded digest: another version, and not the recorded one
    (root / "saas_analyzer/core/json_export.py").write_text("b = 3\n")
    changed = resolve_tree_sha256(root)
    assert changed != recorded and len(changed) == 64
    (root / "saas_analyzer/core/json_export.py").write_text("b = 4\n")
    assert resolve_tree_sha256(root) not in (recorded, changed)
    # a digest file without the check line is not trusted
    (root / DIGEST_FILE).write_text("0" * 64 + "\n")
    assert resolve_tree_sha256(root) == compute_tree_sha256(root)


def test_the_digest_leaves_out_what_the_image_never_holds(tmp_path):
    from services.engine_identity import engine_files
    root = tmp_path / "e"
    keep = ["saas_analyzer/a.py", "tools/phpextract/bin/pviz-php-extract.php", "tools/goextract/main.go"]
    drop = ["saas_analyzer/tests/test_a.py", "tools/self_validation/x.json", "tools/csharpextract/bin/x.dll",
            "tools/phpextract/vendor/autoload.php", "tools/goextract/goextract", "tools/goextract/goextract.exe",
            "tools/x/y.exe"]
    for rel in keep + drop:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x")
    assert engine_files(root) == sorted(keep)


def test_the_engine_digest_changes_with_any_source_file(tmp_path):
    import shutil
    from services.engine_identity import compute_tree_sha256, engine_files
    root = tmp_path / "e"
    for rel in ("slicer/pviz_slice.py", "saas_analyzer/core/json_export.py"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(APP / "pviz_engine" / rel, root / rel)
    (root / "slicer" / "__pycache__").mkdir()
    (root / "slicer" / "__pycache__" / "x.pyc").write_bytes(b"0")
    (root / "README.md").write_text("doc")
    assert engine_files(root) == ["saas_analyzer/core/json_export.py", "slicer/pviz_slice.py"]
    before = compute_tree_sha256(root)
    (root / "slicer" / "pviz_slice.py").write_bytes((root / "slicer" / "pviz_slice.py").read_bytes() + b"#")
    assert compute_tree_sha256(root) != before
