# SPDX-License-Identifier: AGPL-3.0-only
"""
Tree-sitter grammars baked into the backend image.

The analyzer parses TypeScript/JavaScript (plus HTML, Vue, Svelte, Astro),
strips comments for Go/Java/Kotlin/Rust/Ruby, and reads gRPC/Prisma IDL with
tree-sitter-language-pack. Version 1.8.1 ships no grammars: get_parser()
downloads a platform bundle from GitHub on first use. Offline that fails and
TS/JS analysis silently drops out; online it is an unverified download inside
the worker.

The image therefore downloads the required grammars once at build time,
verifies them against fixed sha256 checksums, and points XDG_CACHE_HOME at a
read-only copy, so analysis never downloads anything. The analysis worker
calls verify_grammars_or_exit() at startup and refuses to run without them.

This module only imports the standard library and tree_sitter_language_pack,
so the Docker build can run it before the application source is copied:

    python grammar_check.py download   # build time, network required
    python grammar_check.py verify     # build time and startup, offline
"""
from __future__ import annotations

import hashlib
import os
import sys
from importlib import metadata
from pathlib import Path
from typing import List

TSLP_VERSION = "1.8.1"

# Every grammar the analyzer requests through get_parser().
REQUIRED_GRAMMARS = (
    "javascript", "typescript", "tsx", "html", "vue", "svelte", "astro",
    "go", "java", "kotlin", "rust", "ruby",
    "proto", "prisma",
    "c", "cpp", "swift", "scala",   # 2026-12-02: the structural languages (analyzer/treesitter_structural)
)

CHECKSUMS_FILE = Path(__file__).resolve().parents[1] / "grammars" / f"tree-sitter-language-pack-{TSLP_VERSION}.sha256"


def cache_root() -> Path:
    """Directory tree-sitter-language-pack caches into (honours XDG_CACHE_HOME)."""
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "tree-sitter-language-pack"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _expected(checksums_file: Path) -> dict:
    out = {}
    for line in checksums_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            digest, rel = line.split(None, 1)
            out[rel.strip()] = digest
    return out


def download() -> None:
    """Fetch the required grammars into cache_root() (build time only)."""
    import tree_sitter_language_pack as tslp

    tslp.download(list(REQUIRED_GRAMMARS))


def verify(checksums_file: Path = CHECKSUMS_FILE, *, load: bool = True) -> List[str]:
    """Return a list of problems; empty means every grammar is present, intact and loadable."""
    problems: List[str] = []
    try:
        installed = metadata.version("tree-sitter-language-pack")
    except metadata.PackageNotFoundError:
        return ["tree-sitter-language-pack is not installed"]
    if installed != TSLP_VERSION:
        problems.append(f"tree-sitter-language-pack {installed} installed, grammars are verified for {TSLP_VERSION}")

    root = cache_root()
    expected = _expected(checksums_file)
    for rel, digest in sorted(expected.items()):
        path = root / rel
        if not path.is_file():
            problems.append(f"missing {path}")
        elif _sha256(path) != digest:
            problems.append(f"checksum mismatch {path}")
    libs = root / f"v{TSLP_VERSION}" / "libs"
    for grammar in REQUIRED_GRAMMARS:
        if f"v{TSLP_VERSION}/libs/libtree_sitter_{grammar}.so" not in expected:
            problems.append(f"no checksum recorded for required grammar {grammar}")
    if libs.is_dir():
        unexpected = sorted(p.name for p in libs.iterdir() if p.name not in {Path(r).name for r in expected})
        if unexpected:
            problems.append(f"unverified files in {libs}: {', '.join(unexpected)}")

    # Loading a grammar whose file is missing would make the library try to
    # download it, so only load once every file is accounted for.
    if load and not problems:
        import tree_sitter_language_pack as tslp

        for grammar in REQUIRED_GRAMMARS:
            try:
                tslp.get_parser(grammar).parse("x")
            except Exception as exc:  # trace: ignore: reported through the problems list (standalone build script)
                problems.append(f"grammar {grammar} does not load: {type(exc).__name__}: {str(exc)[:200]}")
    return problems


def verify_grammars_or_exit(component: str) -> None:
    """Startup guard: exit non-zero with a clear message if grammars are unusable."""
    problems = verify()
    if problems:
        print(f"[{component}] FATAL: tree-sitter grammars unavailable; refusing to start "
              f"(TS/JS and framework analysis would silently degrade).", file=sys.stderr)
        for p in problems:
            print(f"[{component}]   - {p}", file=sys.stderr)
        print(f"[{component}]   cache: {cache_root()}", file=sys.stderr)
        raise SystemExit(78)
    print(f"[{component}] tree-sitter grammars OK: {len(REQUIRED_GRAMMARS)} verified at {cache_root()}", flush=True)


def main(argv: List[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "verify"
    checksums = Path(argv[2]) if len(argv) > 2 else CHECKSUMS_FILE
    if cmd == "download":
        download()
        return 0
    if cmd == "verify":
        problems = verify(checksums)
        for p in problems:
            print(f"GRAMMAR_CHECK: {p}", file=sys.stderr)
        print(f"GRAMMAR_CHECK={'FAIL' if problems else 'PASS'} ({len(REQUIRED_GRAMMARS)} grammars, {cache_root()})")
        return 1 if problems else 0
    print(f"usage: {argv[0]} [download|verify] [checksums-file]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
