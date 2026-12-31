# SPDX-License-Identifier: AGPL-3.0-only
# services/start_here.py
"""
START_HERE for analysis jobs.

The slicer's `pviz_slicer.start_here.render_start_here(bundle,
bundle_path)` writes a short routing block for an agent reading the bundle:
health, coverage, framework registrations and one runnable slicer query per
task. Its query line names the engine's own host paths (`start_here.SLICER`
and the bundle path). Here it is rendered unchanged with the bundle path a
user downloads (`<job_id>.json`), and only the slicer path in that query line
is replaced (SLICER_COMMAND), so the text is byte-identical to
render_start_here(bundle, "<job_id>.json") apart from that line.

When PVIZ_START_HERE=1 (off by default, see START_HERE_ENV), the analysis worker
renders it after saving the bundle and
stores it beside the bundle (start_here_key). It fails open: any error is
logged and the job completes without it. Jobs analyzed before P3 by the former
legacy analyzer have none. The API exposes it through
GET /jobs/{id}/artifact-links when stored.

Rendering runs the slicer (backend/pviz_engine/slicer) in a subprocess (as the
slice runner does), so the analysis worker never imports a `pviz_slicer` package.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

from services.child_env import child_env
from services.slicer_engine import slicer_root as engine_slicer_root

START_HERE_SUFFIX = ".start_here.txt"
# Sidelined (owner decision 2026-11-12): START_HERE tells an agent how to query the bundle with the
# slicer, which makes sense when the analyzer runs inside a workflow, not for a one-off hosted
# analysis whose user downloads the bundle. It is rendered and stored only when PVIZ_START_HERE=1.
# Nothing else changes: the API lists it when it is stored, and stored ones are deleted with their job.
START_HERE_ENV = "PVIZ_START_HERE"


def start_here_enabled() -> bool:
    return os.getenv(START_HERE_ENV, "").strip().lower() in ("1", "true", "yes", "on")
# Slicer command shown in the query line (replaces the engine's host path)
SLICER_COMMAND = "pviz_slice.py"
RENDER_TIMEOUT_SECONDS = 120

BACKEND_ROOT = Path(__file__).resolve().parents[1]
# Runs inside the slicer directory: render, then swap the slicer
# path in the single query line. argv: slicer_root bundle display_path slicer
_RENDER = r"""
import json, sys
slicer_root, bundle_path, display_path, slicer = sys.argv[1:5]
sys.path.insert(0, slicer_root)
from pviz_slicer import start_here
with open(bundle_path, encoding="utf-8") as f:
    bundle = json.load(f)
lines = start_here.render_start_here(bundle, display_path).split("\n")
prefix = 'Query, do not json.load the bundle: S="python3 ' + start_here.SLICER + " "
hits = [i for i, line in enumerate(lines) if line.startswith(prefix)]
if len(hits) != 1:
    sys.exit("START_HERE query line not found exactly once")
lines[hits[0]] = lines[hits[0]].replace(start_here.SLICER, slicer, 1)
sys.stdout.buffer.write("\n".join(lines).encode("utf-8"))
"""


def start_here_key(standard_key: str) -> str:
    """`<prefix>/<user>/<job>.json` -> `<prefix>/<user>/<job>.start_here.txt`."""
    stem = standard_key[: -len(".json")] if standard_key.endswith(".json") else standard_key
    return f"{stem}{START_HERE_SUFFIX}"


def display_bundle_path(job_id: str) -> str:
    """The bundle path printed in START_HERE: the downloaded file's name."""
    return f"{job_id}.json"


def render_start_here_text(
    *,
    bundle_path: str | Path,
    display_path: str,
    slicer: str = SLICER_COMMAND,
    backend_root: Path = BACKEND_ROOT,
    timeout_seconds: int = RENDER_TIMEOUT_SECONDS,
) -> str:
    """Render START_HERE for a local bundle file. Raises on any failure."""
    slicer_root = engine_slicer_root(backend_root)
    if not (slicer_root / "pviz_slicer" / "start_here.py").is_file():
        raise RuntimeError(f"slicer not found at {slicer_root}")
    completed = subprocess.run(
        [sys.executable, "-I", "-B", "-c", _RENDER,
         str(slicer_root), str(bundle_path), display_path, slicer],
        cwd=str(slicer_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        shell=False,
        timeout=timeout_seconds,
        env=child_env(os.environ),   # the renderer needs none of the service's credentials
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"START_HERE render failed (rc={completed.returncode}): {completed.stderr.strip()[-2000:]}"
        )
    if not completed.stdout.startswith("PVIZ_START_HERE_BEGIN"):
        raise RuntimeError("START_HERE render produced unexpected output")
    return completed.stdout


def build_and_store_start_here(
    *,
    standard_json: str,
    standard_key: str,
    job_id: str,
) -> Optional[str]:
    """Render START_HERE for a saved reference bundle and store it beside the
    bundle. Returns the key, or None when it is switched off (the default) or on
    any failure (logged, never raised)."""
    if not start_here_enabled():
        return None
    try:
        text = render_start_here_text(
            bundle_path=standard_json,
            display_path=display_bundle_path(job_id),
        )
        from services.artifacts import save_text_artifact

        key = start_here_key(standard_key)
        save_text_artifact(text=text, key=key)
        print(f"[START_HERE] Stored for job {job_id}: {key} ({len(text.encode('utf-8'))} bytes)")
        return key
    except Exception as exc:
        print(f"[START_HERE] Skipped for job {job_id} (fails open): {exc!r}")
        return None
