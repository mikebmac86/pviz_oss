# SPDX-License-Identifier: AGPL-3.0-only
"""The guard that keeps the trace component in use (docs/DEBUGGING.md):

  * a handler around a process / file / JSON / network / plugin / parser call must log, report, print or re-raise; the rare exception
    carries `# trace: ignore <why>` on its `except` line or the first line of its body;
  * the broad silent handlers of in-process code that existed when the component landed are a baseline (handler_baseline.json): a function
    may have fewer of them, never more. New code that swallows an exception reports it with swallowed(...) (or degraded(...)).
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from handler_scan import silent_handlers  # noqa: E402

ROOT = Path("/app/pviz_engine/saas_analyzer")
APP_ROOT = Path("/app")                                   # services, workers, api, s0, jobs_queue ...
APP_SKIP = {"pviz_engine", "migrations", "scripts", "grammars"}
_BASE = json.loads((Path(__file__).parent / "handler_baseline.json").read_text(encoding="utf-8"))
BASELINE, APP_BASELINE = _BASE["counts"], _BASE["app_counts"]
HINT = ("report it: `except X as e: swallowed(\"<module>:<function>\", e)` (engine: diagnostics.logging; application: services.trace), or "
        "degraded(...) when the result can change; or mark an intentional one `# trace: ignore <why>`")


def test_no_silent_handler_guards_an_external_boundary():
    bad = [h for h in [*silent_handlers(ROOT), *silent_handlers(APP_ROOT, APP_SKIP)] if h.boundary and not h.marked]
    assert not bad, f"{len(bad)} silent handler(s) around a {{process,file,json,network,plugin,parser}} call; {HINT}:\n" + "\n".join(
        f"  {h.file}:{h.line} in {h.fn} ({h.boundary})" for h in bad[:25])


def test_broad_silent_handlers_outside_boundaries_do_not_grow():
    now = Counter(f"{h.file}:{h.fn}" for h in silent_handlers(ROOT) if h.broad and not h.boundary and not h.marked)
    grew = {k: (BASELINE.get(k, 0), n) for k, n in now.items() if n > BASELINE.get(k, 0)}
    assert not grew, f"broad silent handlers increased (was, now); {HINT}:\n" + "\n".join(f"  {k}: {a} -> {b}" for k, (a, b) in sorted(grew.items())[:25])


def test_broad_silent_handlers_of_the_application_do_not_grow():
    now = Counter(f"{h.file}:{h.fn}" for h in silent_handlers(APP_ROOT, APP_SKIP) if h.broad and not h.boundary and not h.marked)
    grew = {k: (APP_BASELINE.get(k, 0), n) for k, n in now.items() if n > APP_BASELINE.get(k, 0)}
    assert not grew, f"broad silent handlers of the application increased (was, now); {HINT}:\n" + "\n".join(
        f"  {k}: {a} -> {b}" for k, (a, b) in sorted(grew.items())[:25])


def test_the_scanner_sees_what_it_should(tmp_path):
    (tmp_path / "m.py").write_text(
        "import subprocess\n\n\ndef a():\n    try:\n        subprocess.run(['x'])\n    except Exception:\n        pass\n\n\n"
        "def b():\n    try:\n        subprocess.run(['x'])\n    except Exception:  # trace: ignore expected on hosts without x\n        pass\n\n\n"
        "def c():\n    try:\n        int('x')\n    except Exception:\n        pass\n\n\n"
        "def d():\n    try:\n        subprocess.run(['x'])\n    except Exception as e:\n        swallowed('m:d', e)\n", encoding="utf-8")
    got = {(h.fn, h.broad, h.boundary, h.marked) for h in silent_handlers(tmp_path)}
    assert got == {("a", True, "process", False), ("b", True, "process", True), ("c", True, "", False)}, got
