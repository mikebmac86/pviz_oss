# SPDX-License-Identifier: AGPL-3.0-only
# services/slicer_engine.py
"""
The slicer: backend/pviz_engine/slicer, the only slicer in the application.

There is no slicer selection (the former legacy slicer and its selection setting were
removed in P3, PVIZ-RELAUNCH-005; services/engine_identity.REMOVED_ENGINE_SETTINGS).
services.slice_runner.run_slice_request is the only caller; it runs pviz_slice.py as
a subprocess with the slicer directory as the working directory. Every public slice id
(schemas.slices.SliceId, 29) is available; snapshot-diff stays internal.

The slice worker runs `verify_slicer_or_exit()` at start-up: it exits 78 when a removed
engine-selection setting is present, the slicer is incomplete, or it doesn't provide
every public SliceId's command.

    python -m services.slicer_engine preflight [--json]
"""
from __future__ import annotations

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

import json
import subprocess
import sys
import typing
from pathlib import Path
from typing import Any, Dict, List

from services.engine_identity import engine_version, refuse_removed_engine_settings

EX_CONFIG = 78

BACKEND_ROOT = Path(__file__).resolve().parents[1]
# The slicer directory, relative to the backend root.
SLICER_DIR = Path("pviz_engine") / "slicer"


class SlicerConfigError(RuntimeError):
    """The slicer is missing or incomplete."""


def slicer_root(backend_root: Path = BACKEND_ROOT) -> Path:
    return Path(backend_root) / SLICER_DIR


def public_slice_ids() -> tuple:
    """The public slice ids (all of them; the slicer provides every one)."""
    from schemas.slices import SliceId

    return typing.get_args(SliceId)


def public_slice_commands() -> Dict[str, str]:
    """Each public SliceId and the pviz_slice.py command it runs."""
    from services.slice_runner import command_for_slice

    return {sid: command_for_slice(sid) for sid in public_slice_ids()}


_LIST_COMMANDS = "import json, pviz_slice; print(json.dumps(sorted(pviz_slice.COMMAND_HANDLERS)))"


def preflight(backend_root: Path = BACKEND_ROOT) -> Dict[str, Any]:
    """Can the slicer run every public slice? Runs it exactly as slice_runner does. Never raises."""
    checks: List[Dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    root = slicer_root(backend_root)
    required = [root / "pviz_slice.py", root / "pviz_slicer" / "__init__.py",
                root / "pviz_slicer" / "tools" / "__init__.py", root / "pviz_slicer" / "loader.py"]
    missing = [str(p.relative_to(backend_root)) for p in required if not p.is_file()]
    check("slicer_files", not missing, missing or str(root.relative_to(backend_root)))
    if not missing:
        try:
            proc = subprocess.run([sys.executable, "-c", _LIST_COMMANDS], cwd=str(root), capture_output=True,
                                  text=True, timeout=60, check=False)
            handlers = json.loads(proc.stdout) if proc.returncode == 0 else []
            wanted = public_slice_commands()
            absent = {sid: cmd for sid, cmd in wanted.items() if cmd not in handlers}
            check("public_slice_commands", proc.returncode == 0 and not absent,
                  {"absent": absent} if absent or proc.returncode else
                  {"public_slice_ids": len(wanted), "commands": len(handlers)})
            if proc.returncode != 0:
                checks[-1]["detail"]["stderr"] = proc.stderr.strip()[-500:]
        except Exception as e:
            swallowed("services/slicer_engine:preflight", e)
            check("public_slice_commands", False, f"{type(e).__name__}: {e}")
    return {"engine": engine_version(), "slicer_root": str(root), "ok": all(c["ok"] for c in checks),
            "checks": checks}


def verify_slicer_or_exit(component: str) -> str:
    """Startup guard for the slice worker. Returns the engine version."""
    refuse_removed_engine_settings(component)
    report = preflight()
    if not report["ok"]:
        print(f"[{component}] FATAL: the slicer ({report['slicer_root']}) cannot run every public slice; "
              "refusing to start.", file=sys.stderr)
        for c in report["checks"]:
            if not c["ok"]:
                print(f"[{component}]   - {c['check']}: {json.dumps(c['detail'])[:500]}", file=sys.stderr)
        raise SystemExit(EX_CONFIG)
    print(f"[{component}] slicer: {report['engine']} ({report['slicer_root']}); "
          f"{len(public_slice_commands())} public slice ids available", flush=True)
    return report["engine"]


def main(argv: List[str]) -> int:
    if len(argv) < 2 or argv[1] != "preflight":
        print(f"usage: {argv[0]} preflight [--json]", file=sys.stderr)
        return 2
    report = preflight()
    if "--json" in argv:
        print(json.dumps(report, indent=2))
    else:
        for c in report["checks"]:
            print(f"{'ok  ' if c['ok'] else 'FAIL'} {c['check']}: {json.dumps(c['detail'])[:300]}")
        print(f"SLICER_PREFLIGHT={'PASS' if report['ok'] else 'FAIL'} ({report['engine']})")
    return 0 if report["ok"] else EX_CONFIG


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
