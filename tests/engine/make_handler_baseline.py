# SPDX-License-Identifier: AGPL-3.0-only
"""Rewrite tests/engine/handler_baseline.json from the current tree (run only when silent handlers were removed or deliberately accepted):

    python tests/engine/make_handler_baseline.py backend/pviz_engine/saas_analyzer backend
"""
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from handler_scan import silent_handlers  # noqa: E402

APP_SKIP = {"pviz_engine", "migrations", "scripts", "grammars"}
root, app_root = Path(sys.argv[1]), Path(sys.argv[2])
counts = Counter(f"{h.file}:{h.fn}" for h in silent_handlers(root) if h.broad and not h.boundary and not h.marked)
app_counts = Counter(f"{h.file}:{h.fn}" for h in silent_handlers(app_root, APP_SKIP) if h.broad and not h.boundary and not h.marked)
out = Path(__file__).parent / "handler_baseline.json"
out.write_text(json.dumps({"_comment": "Broad silent handlers (no log / report / re-raise) outside any boundary, per file:function, that existed "
                           "when the trace component landed (counts: the engine, app_counts: the application). The guard test lets a count "
                           "go down, never up.",
                           "counts": dict(sorted(counts.items())), "app_counts": dict(sorted(app_counts.items()))}, indent=1) + "\n",
               encoding="utf-8")
print(f"engine {sum(counts.values())} handlers in {len(counts)} functions; app {sum(app_counts.values())} in {len(app_counts)} -> {out}")
