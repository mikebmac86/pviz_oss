#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/trace/retrofit_handlers.py - give every silent boundary handler of the engine a `swallowed(...)` call (trace component).

    python dev/trace/retrofit_handlers.py ROOT [--write] [--only fragment] [--flavor engine|services] [--skip dir,dir]

A handler is "silent" when its body neither logs, prints, re-raises nor reports; it is a "boundary" handler when its `try` body touches
a process, a file, JSON, a network / DB call, a plugin import or a parser (the same classification as the review). For each one:
  * the handler gets a name (`except Exception as _exc:`) when it has none, and
  * its first statement becomes `swallowed("<module>:<function>", <name>)` (diagnostics/logging.py), nothing else changes.
The file gets one guarded import (a no-op stand-in outside the engine process). Handlers whose header or body is on one line are
skipped and listed. Without --write nothing is changed.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

BOUNDARY = {
    "process": {"run", "Popen", "check_output", "check_call", "communicate", "wait", "kill", "terminate"},
    "file-io": {"open", "read_text", "write_text", "read_bytes", "write_bytes", "mkdir", "unlink", "rename", "replace", "rmtree", "copy",
                "copytree", "stat", "exists", "iterdir", "glob", "rglob", "listdir", "walk"},
    "json": {"loads", "load", "dump", "dumps"},
    "network/db": {"request", "urlopen", "get", "post", "execute", "commit", "connect", "fetch"},
    "import/plugin": {"import_module", "__import__", "find_spec", "load_module"},
    "parse": {"parse", "parse_file", "parse_ruby", "literal_eval", "compile", "ast_parse"},
}
LOG = {"log_event", "_log_event", "_log", "log", "dlog", "print", "warn", "swallowed", "degraded", "_swallow", "security_event", "warn_swallowed",
       "debug", "info", "warning", "error", "exception", "critical"}   # + stdlib logging
IMPORT_BLOCK = (
    "try:  # trace component (docs/DEBUGGING.md)\n"
    "    from diagnostics.logging import swallowed\n"
    "except ImportError:  # pragma: no cover - used outside the engine process\n"
    "    def swallowed(*_a, **_k):\n"
    "        return None\n"
)
HEADER = re.compile(r"^(\s*)except(?P<types>[^:#]*?)(?P<as>\s+as\s+(?P<name>\w+))?\s*:\s*(#.*)?$")
SKIP_PARTS = {"tests", "__pycache__", "migrations", "diagnostics"}
SERVICES_IMPORT_BLOCK = "from services.trace import swallowed  # trace component (docs/DEBUGGING.md)\n"
FLAVOR = "engine"


def call_names(nodes):
    out = set()
    for s in nodes:
        for n in ast.walk(s):
            if isinstance(n, ast.Call):
                f = n.func
                out.add(f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else "")
    return out


def targets(tree):
    parents = {}
    for n in ast.walk(tree):
        for c in ast.iter_child_nodes(n):
            parents[c] = n
    for t in [n for n in ast.walk(tree) if isinstance(n, ast.Try)]:
        trynames = call_names(t.body)
        cats = [c for c, ks in BOUNDARY.items() if trynames & ks]
        if not cats:
            continue
        fn = parents.get(t)
        while fn is not None and not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = parents.get(fn)
        for h in t.handlers:
            hn = call_names(h.body)
            if any(isinstance(n, ast.Raise) for s in h.body for n in ast.walk(s)) or (hn & LOG) or any(x.startswith("log") for x in hn):
                continue
            yield h, getattr(fn, "name", "<module>"), cats


def plan(path: Path, root: Path):
    raw = path.read_bytes()
    nl = "\r\n" if b"\r\n" in raw else "\n"   # read_text would hide the file's line endings
    src = raw.decode("utf-8", errors="ignore")
    lines = src.replace("\r\n", "\n").split("\n")
    tree = ast.parse("\n".join(lines))
    mod = path.relative_to(root).with_suffix("").as_posix()
    edits, skipped = [], []
    for h, fn, cats in targets(tree):
        first = h.body[0]
        hdr = lines[h.lineno - 1]
        m = HEADER.match(hdr)
        if m is None or first.lineno <= h.lineno or "\t" in hdr:
            skipped.append((path, h.lineno, "one-line or unusual header/body"))
            continue
        name = m.group("name") or "_exc"
        indent = " " * first.col_offset
        edits.append((h.lineno, None if m.group("name") else (name, m), f'{indent}swallowed("{mod}:{fn}", {name})'))
    return lines, nl, tree, edits, skipped


def apply(path: Path, root: Path):
    lines, nl, tree, edits, skipped = plan(path, root)
    if not edits:
        return 0, skipped
    # bottom-up so line numbers stay valid
    for lineno, rename, call in sorted(edits, key=lambda e: -e[0]):
        if rename is not None:
            name, _m = rename
            hdr = lines[lineno - 1]
            colon = len(re.sub(r"\s*#.*$", "", hdr).rstrip()) - 1   # the header's own colon (before any comment)
            lines[lineno - 1] = hdr[:colon] + f" as {name}" + hdr[colon:]
        lines.insert(lineno, call)
    body = tree.body
    at = 0
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) and isinstance(body[0].value.value, str):
        at = body[0].end_lineno
    for n in body:
        if isinstance(n, ast.ImportFrom) and n.module == "__future__":
            at = max(at, n.end_lineno)
    if at == 0:  # a file that starts with comment lines (shebang, coding, licence): the import goes below them
        while at < len(lines) and lines[at].startswith("#"):
            at += 1
    block = SERVICES_IMPORT_BLOCK if FLAVOR == "services" else IMPORT_BLOCK
    new = lines[:at] + [""] + block.rstrip("\n").split("\n") + ([""] if lines[at:at + 1] != [""] else []) + lines[at:]
    path.write_bytes(nl.join(new).encode("utf-8"))
    return len(edits), skipped


def main() -> int:
    root = Path(sys.argv[1]).resolve()
    write = "--write" in sys.argv
    global FLAVOR
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else ""
    skip = set(sys.argv[sys.argv.index("--skip") + 1].split(",")) if "--skip" in sys.argv else set()
    if "--flavor" in sys.argv:
        FLAVOR = sys.argv[sys.argv.index("--flavor") + 1]   # engine (default) | services: `from services.trace import swallowed`
    total, skipped, files = 0, [], 0
    for f in sorted(root.rglob("*.py")):
        if SKIP_PARTS & set(f.relative_to(root).parts) or (skip & set(f.relative_to(root).parts)) or (only and only not in f.as_posix()):
            continue
        try:
            n_sk = plan(f, root)
        except SyntaxError:
            continue
        lines, nl, tree, edits, sk = n_sk
        skipped += sk
        if not edits:
            continue
        files += 1
        total += len(edits)
        if write:
            apply(f, root)
    print(f"{'patched' if write else 'would patch'} {total} handlers in {files} files; skipped {len(skipped)}")
    for p, ln, why in skipped[:15]:
        print(f"  skipped {p.relative_to(root)}:{ln} ({why})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
