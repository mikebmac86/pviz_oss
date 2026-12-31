#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/trace/instrument_java_catches.py - give every EMPTY catch block of the Java helper a `Diag.swallowed(site, throwable)` call.

    python dev/trace/instrument_java_catches.py backend/pviz_engine/tools/javaparser_cli/src [--write]

An empty catch (nothing but whitespace and comments) is rewritten to record itself in Diag (the helper's counter of absorbed exceptions);
a catch that does something is left alone. The site is `<Class>.<method>#<n>`: the nearest enclosing member declaration plus the catch's
ordinal inside it. Diag.java is skipped (it must not record itself). Without --write nothing changes. Line endings are preserved.
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

CATCH = re.compile(r"catch\s*\(\s*([\w.| ]+?)\s+(\w+)\s*\)\s*\{([^{}]*)\}")
KEYWORDS = {"if", "for", "while", "switch", "catch", "synchronized", "return", "new", "else", "try", "do"}
MEMBER = re.compile(r"^ {2}(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|private|protected|static|final|abstract|synchronized)\s+)*"
                    r"(?:<[^>]+>\s+)?[\w<>\[\],.? ]+?\s+(\w+)\s*\([^;{]*\)\s*(?:throws [\w, .]+)?\{\s*$")
SKIP_FILES = {"Diag.java"}
SKIP_SITES = {"Main.writeSolverReport"}   # hand-edited: when the report cannot be written there is nobody to tell


def is_empty(body: str) -> bool:
    return not re.sub(r"//[^\n]*|/\*.*?\*/", "", body, flags=re.S).strip()


def member_of(lines: list, idx: int) -> str:
    for k in range(idx, -1, -1):
        m = MEMBER.match(lines[k])
        if m and m.group(1) not in KEYWORDS:
            return m.group(1)
    return "<init>"


def instrument(path: Path, write: bool) -> int:
    raw = path.read_bytes()
    nl = "\r\n" if b"\r\n" in raw else "\n"
    src = raw.decode("utf-8").replace("\r\n", "\n")
    cls = path.stem
    lines = src.split("\n")
    line_of = []
    pos = 0
    for i, ln in enumerate(lines):
        line_of.append(pos)
        pos += len(ln) + 1
    ordinal: Counter = Counter()
    out, last, n = [], 0, 0
    for m in CATCH.finditer(src):
        if not is_empty(m.group(3)):
            continue
        idx = max(i for i, p in enumerate(line_of) if p <= m.start())
        meth = member_of(lines, idx)
        site = f"{cls}.{meth}"
        if site in SKIP_SITES:
            continue
        ordinal[site] += 1
        call = f'Diag.swallowed("{site}#{ordinal[site]}", {m.group(2)});'
        body = m.group(3)
        comments = "".join(ln + "\n" for ln in re.findall(r"[ \t]*//[^\n]*|[ \t]*/\*.*?\*/", body, flags=re.S))
        if "\n" in body:
            indent = re.match(r"[ \t]*", lines[idx]).group(0)
            new = f"catch ({m.group(1)} {m.group(2)}) {{\n{comments}{indent}  {call}\n{indent}}}"
        else:
            new = f"catch ({m.group(1)} {m.group(2)}) {{ {call} }}"
        out.append(src[last:m.start()])
        out.append(new)
        last = m.end()
        n += 1
    out.append(src[last:])
    if n and write:
        path.write_bytes("".join(out).replace("\n", nl).encode("utf-8"))
    return n


def main() -> int:
    root = Path(sys.argv[1])
    write = "--write" in sys.argv
    total = 0
    for f in sorted(root.rglob("*.java")):
        if f.name in SKIP_FILES:
            continue
        n = instrument(f, write)
        total += n
        if n:
            print(f"  {f.name}: {n}")
    print(f"{'instrumented' if write else 'would instrument'} {total} empty catch blocks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
