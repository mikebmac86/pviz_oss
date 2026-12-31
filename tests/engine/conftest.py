# SPDX-License-Identifier: AGPL-3.0-only
"""Engine contract suite for backend/pviz_engine (the sole future analyzer/slicer).

Runs INSIDE the backend image (cwd /app) with --network none, through the same
service functions the workers use. Fixture repositories are copied to a temp dir
(the analyzer never writes into them). Engine code is never modified.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
OUT = Path(os.environ.get("PVIZ_ENGINE_OUT", "/out"))
INVARIANTS: dict = {}
collect_ignore = ["fixtures"]  # fixture repos contain their own test files; they are data, not tests

# Parallel runs (pytest-xdist, tests/run_engine_tests.sh): each worker process has its own INVARIANTS and
# edge-golden candidate, so a worker writes its records to a part file of its own and the controller merges
# the parts into the one file at the end of the session. In a single process the file is written directly.
WORKER = os.environ.get("PYTEST_XDIST_WORKER")          # "gw0", "gw1", ... under xdist; unset otherwise
OUT_FILES = {"invariants.json": (2, ""), "edge_goldens.json": (1, "\n")}   # name -> (indent, trailing text)


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_out(name: str, data: dict) -> None:
    """Write one of OUT_FILES: the file itself, or under xdist this worker's part of it."""
    OUT.mkdir(parents=True, exist_ok=True)
    indent, tail = OUT_FILES[name]
    target = OUT / (f"{Path(name).stem}.{WORKER}.part.json" if WORKER else name)
    _atomic_write(target, json.dumps(data, indent=indent, sort_keys=True) + tail)


def _deep_merge(into: dict, part: dict) -> None:
    for k, v in part.items():
        if isinstance(v, dict) and isinstance(into.get(k), dict):
            _deep_merge(into[k], v)
        else:
            into[k] = v


def _merge_parts(name: str) -> bool:
    parts = sorted(OUT.glob(f"{Path(name).stem}.gw*.part.json"))
    if not parts:
        return False
    merged: dict = {}
    for p in parts:
        _deep_merge(merged, json.loads(p.read_text(encoding="utf-8")))
    indent, tail = OUT_FILES[name]
    _atomic_write(OUT / name, json.dumps(merged, indent=indent, sort_keys=True) + tail)
    for p in parts:
        p.unlink()
    return True


def pytest_configure(config):
    if WORKER:
        # An xdist worker runs execnet's I/O thread beside the tests, so Python 3.12 warns on every fork the
        # engine's process pool makes (the single-process run has none). The runner's per-test --timeout
        # turns a fork deadlock, should one ever happen, into a failure instead of a hang.
        config.addinivalue_line(
            "filterwarnings", "ignore:This process .* is multi-threaded, use of fork:DeprecationWarning")


def pytest_sessionfinish(session, exitstatus):
    if WORKER:
        write_out("invariants.json", INVARIANTS)
        return
    OUT.mkdir(parents=True, exist_ok=True)
    merged = [_merge_parts(name) for name in OUT_FILES]
    if not merged[0]:                                    # a single-process run: this process holds them all
        write_out("invariants.json", INVARIANTS)


@pytest.fixture(scope="session", params=["polyglot-mini", "framework-mini", "structural-mini"])
def analyzed(request, tmp_path_factory):
    """Analyze one fixture repo with the worker's run_pviz_analyzer (backend/pviz_engine, the only engine)."""
    name = request.param
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / name
    shutil.copytree(FIXTURES / name, repo)
    from services.analyzer import run_pviz_analyzer
    t = time.time()
    result = run_pviz_analyzer(repo_path=repo, job_id=f"fixture-{name}")
    seconds = round(time.time() - t, 2)
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    raw = OUT / "raw" / name
    raw.mkdir(parents=True, exist_ok=True)
    for p in [result.standard_json, *result.side_files.values()]:
        if p:   # several xdist workers may analyze the same fixture: copy, then rename into place
            tmp = raw / f".{Path(p).name}.{os.getpid()}.tmp"
            shutil.copy2(p, tmp)
            os.replace(tmp, raw / Path(p).name)
    INVARIANTS.setdefault(name, {})["analyze_seconds_volatile"] = seconds
    return {"name": name, "repo": repo, "result": result, "bundle": bundle, "raw": raw}
