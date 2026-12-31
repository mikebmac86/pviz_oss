# SPDX-License-Identifier: AGPL-3.0-only
"""Local analysis inside the image (2026-12-02, services/local_analysis.py; the host side is cli/pviz.py):
the worker's analysis and publication of a directory, written to an output directory."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

FILES = {
    "app/__init__.py": "",
    "app/a.py": "from app.b import helper\n\n\ndef run():\n    return helper()\n",
    "app/b.py": "def helper():\n    return 1\n",
}


def test_local_analysis_writes_the_bundle_and_a_run_record(tmp_path):
    src = tmp_path / "myrepo"
    for rel, text in FILES.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text)
    (src / ".git").mkdir()
    (src / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    out = tmp_path / "out"
    env = dict(os.environ, PYTHONPATH="/app", PVIZ_WORK_DIR=str(tmp_path / "work"))
    p = subprocess.run([sys.executable, "-B", "-m", "services.local_analysis", str(src), str(out)],
                       cwd="/app", env=env, capture_output=True, text=True, timeout=600)
    assert p.returncode == 0, (p.stdout[-1500:], p.stderr[-1500:])
    rec = json.loads((out / "run.json").read_text())
    assert rec["status"] == "ok" and rec["name"] == "myrepo" and rec["files"] == 3, rec
    assert rec["engine"].startswith("pviz_engine@")
    bundle = json.loads((out / "bundle.json").read_text())
    assert bundle["pviz_engine"]["version"] == rec["engine"] and bundle["job_id"] == "local-myrepo"
    assert any(e["callee_symbol"] == "app/b.py#helper" for e in bundle["call_graph"]["edges"])
    assert (out / "bundle.json").stat().st_size > 0 and not (out / "bundle.compressed.json").exists()   # 2026-12-12
    assert "PVIZ_LOCAL " in p.stdout
    # the source is read, never written
    assert sorted(x.name for x in src.iterdir()) == [".git", "app"]


def test_a_failed_analysis_is_reported_in_the_run_record(tmp_path):
    out = tmp_path / "out"
    p = subprocess.run([sys.executable, "-B", "-m", "services.local_analysis", str(tmp_path / "missing"), str(out)],
                       cwd="/app", env=dict(os.environ, PYTHONPATH="/app"), capture_output=True, text=True, timeout=120)
    assert p.returncode == 1
    rec = json.loads((out / "run.json").read_text())
    assert rec["status"] == "error" and rec["error"]
