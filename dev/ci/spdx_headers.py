#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""One-line SPDX license header on the repository's own source files.

    python dev/ci/spdx_headers.py --check     # exit 1 and list files that lack it (CI)
    python dev/ci/spdx_headers.py --write     # add it where it is missing (idempotent)

Which files are covered is decided here, in one place: tracked files with a source extension, minus EXCLUDE.
The header goes after a shebang, after a Python encoding line, and after `<?php`, so nothing about how a file
runs changes. A file's own line endings are kept. Empty files are skipped.
"""
import fnmatch
import re
import subprocess
import sys
from pathlib import Path

ID = "SPDX-License-Identifier: AGPL-3.0-only"

HASH = {".py", ".sh", ".rb"}
SLASH = {".ts", ".tsx", ".js", ".mjs", ".kt", ".java", ".go", ".cs", ".rs", ".php", ".gradle"}

# Not covered, and why:
#   tests/engine/fixtures/   inputs the analyzer reads; a header would shift their line numbers
#   *.generated.ts           written by a script; a header would be erased on the next run
# Note for the four compiled helpers (Go, Rust, Kotlin, Java): the analyzer records a digest of each one's sources in
# backend/pviz_engine/tools/HELPER_BUILD_IDENTITY.json. Editing their sources, a header included, makes the recorded
# artifacts stale until the helpers are rebuilt and recorded again (a backend image build does both; copy the
# manifest out of the image).
EXCLUDE = [
    "tests/engine/fixtures/*",
    "*.generated.ts",
]


def tracked(root: Path):
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
    for name in out.decode("utf-8").split("\0"):
        if name:
            yield name


def covered(name: str) -> bool:
    ext = Path(name).suffix.lower()
    if ext not in HASH | SLASH:
        return False
    return not any(fnmatch.fnmatch(name, pat) for pat in EXCLUDE)


def has_header(data: bytes) -> bool:
    head = b"\n".join(data.split(b"\n")[:6])
    return ID.encode() in head


def insert_at(lines: list, ext: str) -> int:
    """Index of the line the header goes before."""
    i = 0
    if lines and lines[0].lstrip(b"\xef\xbb\xbf").startswith(b"#!"):
        i = 1
    if ext == ".py":
        for j in range(i, min(i + 2, len(lines))):
            if re.match(rb"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+", lines[j]):
                i = j + 1
    if ext == ".php" and i < len(lines) and lines[i].strip().lower().startswith(b"<?php"):
        i += 1
    return i


def with_header(data: bytes, ext: str) -> bytes:
    nl = b"\r\n" if data.split(b"\n", 1)[0].endswith(b"\r") else b"\n"
    marker = b"# " if ext in HASH else b"// "
    bom = b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b""
    body = data[len(bom):]
    lines = body.split(b"\n")
    # keep each line's own ending: split on \n only, so \r stays attached to its line
    i = insert_at(lines, ext)
    if i == 0:
        header = marker + ID.encode() + nl
        return bom + header + body
    header = marker + ID.encode() + nl
    # the line before the insertion point ends in its own newline (it was split on \n)
    before = b"\n".join(lines[:i]) + b"\n"
    after = b"\n".join(lines[i:])
    return bom + before + header + after


def main(argv):
    mode = argv[1] if len(argv) > 1 else ""
    if mode not in ("--check", "--write"):
        print(__doc__)
        return 2
    root = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, check=True)
                .stdout.decode().strip())
    missing = []
    for name in tracked(root):
        if not covered(name):
            continue
        path = root / name
        data = path.read_bytes()
        if not data.strip() or has_header(data):
            continue
        missing.append(name)
        if mode == "--write":
            path.write_bytes(with_header(data, path.suffix.lower()))
    if mode == "--check":
        if missing:
            print(f"{len(missing)} source file(s) lack the header ({ID}):")
            for m in missing[:50]:
                print("  ", m)
            if len(missing) > 50:
                print(f"   ... and {len(missing) - 50} more")
            print("Run: python dev/ci/spdx_headers.py --write")
            return 1
        print("spdx_headers: every covered source file has the header")
        return 0
    print(f"spdx_headers: added the header to {len(missing)} file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
