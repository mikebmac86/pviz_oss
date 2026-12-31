# SPDX-License-Identifier: AGPL-3.0-only
"""Scan a source tree for exception handlers that neither log, report, print nor re-raise (shared by the guard test and its baseline tool)."""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Dict, Iterator, List, NamedTuple, Set

BOUNDARY: Dict[str, Set[str]] = {
    "process": {"run", "Popen", "check_output", "check_call", "communicate", "wait", "kill", "terminate"},
    "file-io": {"open", "read_text", "write_text", "read_bytes", "write_bytes", "mkdir", "unlink", "rename", "replace", "rmtree", "copy",
                "copytree", "stat", "exists", "iterdir", "glob", "rglob", "listdir", "walk"},
    "json": {"loads", "load", "dump", "dumps"},
    "network/db": {"request", "urlopen", "get", "post", "execute", "commit", "connect", "fetch"},
    "import/plugin": {"import_module", "__import__", "find_spec", "load_module"},
    "parse": {"parse", "parse_file", "parse_ruby", "literal_eval", "compile", "ast_parse"},
}
REPORTS = {"log_event", "_log_event", "_log", "log", "dlog", "print", "warn", "swallowed", "degraded", "_swallow", "_failed", "record",
           "diag_print", "record_degradation", "security_event", "debug", "info", "warning", "error", "exception", "critical"}
SKIP_PARTS = {"tests", "__pycache__", "migrations", "diagnostics"}
REPORTS = REPORTS | {"warn_swallowed"}
MARKER = "# trace: ignore"


class Handler(NamedTuple):
    file: str
    line: int
    fn: str
    broad: bool
    boundary: str      # "" when the try body touches no boundary
    marked: bool


def _calls(nodes) -> Set[str]:
    out: Set[str] = set()
    for s in nodes:
        for n in ast.walk(s):
            if isinstance(n, ast.Call):
                f = n.func
                out.add(f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else "")
    return out


def silent_handlers(root: Path, skip: Set[str] = frozenset()) -> Iterator[Handler]:
    """`skip`: extra directory names to leave out (the application scan leaves out pviz_engine, which has its own scan)."""
    for f in sorted(root.rglob("*.py")):
        rel = f.relative_to(root)
        if SKIP_PARTS & set(rel.parts) or skip & set(rel.parts):
            continue
        src = f.read_bytes().decode("utf-8", errors="ignore").replace("\r\n", "\n")
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        lines = src.split("\n")
        parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        for t in [n for n in ast.walk(tree) if isinstance(n, ast.Try)]:
            trycalls = _calls(t.body)
            boundary = next((c for c, ks in BOUNDARY.items() if trycalls & ks), "")
            fn = parents.get(t)
            while fn is not None and not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn = parents.get(fn)
            for h in t.handlers:
                names = _calls(h.body)
                if any(isinstance(n, ast.Raise) for s in h.body for n in ast.walk(s)) or (names & REPORTS) or any(x.startswith("log") for x in names):
                    continue
                broad = h.type is None or any(isinstance(n, ast.Name) and n.id in ("Exception", "BaseException") for n in ast.walk(h.type))
                span = lines[h.lineno - 1: h.body[0].lineno]
                yield Handler(rel.as_posix(), h.lineno, getattr(fn, "name", "<module>"), broad, boundary, any(MARKER in ln for ln in span))
