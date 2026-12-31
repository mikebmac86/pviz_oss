# SPDX-License-Identifier: AGPL-3.0-only
# services/engine_identity.py
"""
Identity of the one PViz engine (backend/pviz_engine/: analyzer, slicer, helper sources).

The version is a digest of the engine's source tree: the sha256 of the sorted lines
"<sha256 of the file>  <path relative to pviz_engine>" of every engine file (caches,
build outputs and the directory's own README / git files left out). Any change to the
analyzer, the slicer or a helper source changes it. The image computes it once, right
after copying the sources and before any helper is built, into pviz_engine/ENGINE_DIGEST
(backend/Dockerfile); outside the image it is computed from the tree on first use. It is
recorded

  * in every analysis bundle (top-level "pviz_engine", added by the analysis worker
    next to "job_id"; workers/analysis_task.py), and
  * in every stored slice manifest ("engineVersion"; services/artifacts.py), where the
    slice request cache uses it: a stored result is reused only when the running engine
    has the same version (api/slices.py).

It imports no engine code, so the API can use it.

2026-12-02: replaced SYNC_MANIFEST.json (a committed list of every file's sha256, whose own
digest was the version), which every engine commit had to rewrite by hand.

2026-12-03 (review): the recorded digest is checked, not trusted. ENGINE_DIGEST has two lines:
the tree digest, and `sources <digest of saas_analyzer/ and slicer/>`, the two trees no helper
build writes into. On first use the second is computed again; when the running sources differ
(a working tree mounted over the image's analyzer, the fast test loop) the version is the digest
of the recorded tree digest and the current sources, so bundles, slice reuse and the bucket
cache never carry the image's version for other code. A file without the second line (written
by hand on a host) is ignored. The files left out of the digest are the ones backend/.dockerignore
keeps out of the image, so a host tree and the image of the same commit agree.
"""
from __future__ import annotations

import fnmatch
import hashlib
import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional

ENGINE_NAME = "pviz_engine"
ENGINE_ROOT = Path(__file__).resolve().parents[1] / "pviz_engine"
DIGEST_FILE = "ENGINE_DIGEST"

# Files of the directory that are not engine files, and what is never source.
NOT_ENGINE = {DIGEST_FILE, "README.md", ".gitattributes", ".gitignore"}
NOT_SOURCE_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", "target", "build", ".gradle",
                   ".kotlin", ".git", "venv", ".venv", "node_modules", "obj", "tests"}
NOT_SOURCE_FILES = ("*.pyc", "*.pyo", ".env*", "*.sqlite3", "*.sqlite", "*.bak", "*.bak_*", "*.orig", "*.new",
                    "*.pre-*", "*.rej", "*.swp", "*~", ".DS_Store", "*.exe")
# helper build outputs and harness data that backend/.dockerignore keeps out of the image (prefixes of the path)
NOT_SOURCE_PREFIXES = ("tools/self_validation/", "tools/csharpextract/bin/", "tools/phpextract/vendor/",
                       "tools/goextract/goextract.")
NOT_SOURCE_PATHS = {"tools/goextract/goextract"}
# the trees no helper build writes into: what the recorded digest is checked against
VERIFIED_TREES = ("saas_analyzer/", "slicer/")

EX_CONFIG = 78
# Engine-selection settings removed in P3 (PVIZ-RELAUNCH-005). Present = a configuration
# written for the former dual-engine application: the workers refuse to start rather
# than run with a setting that no longer means anything.
REMOVED_ENGINE_SETTINGS = ("PVIZ_ANALYZER_ENGINE", "PVIZ_SLICER_ENGINE", "PVIZ_ENGINE_CHANGE_APPROVED")


def engine_files(root: Path = ENGINE_ROOT) -> List[str]:
    """The engine's source files, as sorted POSIX paths relative to `root`."""
    out: List[str] = []
    for p in root.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(root).as_posix()
        parts = rel.split("/")
        if (rel in NOT_ENGINE or rel in NOT_SOURCE_PATHS or rel.startswith(NOT_SOURCE_PREFIXES)
                or any(d in NOT_SOURCE_DIRS for d in parts[:-1])
                or any(fnmatch.fnmatch(parts[-1], pat) for pat in NOT_SOURCE_FILES)):
            continue
        out.append(rel)
    return sorted(out)


def compute_tree_sha256(root: Path = ENGINE_ROOT, *, only: Optional[tuple] = None) -> str:
    """The digest of the engine files, or of those under the `only` prefixes."""
    lines = []
    for rel in engine_files(root):
        if only is not None and not rel.startswith(only):
            continue
        lines.append(f"{hashlib.sha256((root / rel).read_bytes()).hexdigest()}  {rel}\n")
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def write_engine_digest(root: Path = ENGINE_ROOT) -> str:
    """Image build: record the digest of the sources before any helper build output lands in the tree, and the
    digest of the trees it is checked against."""
    digest = compute_tree_sha256(root)
    sources = compute_tree_sha256(root, only=VERIFIED_TREES)
    (root / DIGEST_FILE).write_text(f"{digest}\nsources {sources}\n", encoding="ascii")
    return digest


def resolve_tree_sha256(root: Path = ENGINE_ROOT) -> str:
    recorded = root / DIGEST_FILE
    lines = recorded.read_text(encoding="ascii").split() if recorded.is_file() else []
    if len(lines) == 3 and lines[1] == "sources" and len(lines[0]) == 64:
        current = compute_tree_sha256(root, only=VERIFIED_TREES)
        if current == lines[2]:
            return lines[0]
        print(f"[engine_identity] the engine sources differ from the recorded digest ({DIGEST_FILE}); "
              "the version is derived from the running sources", file=sys.stderr)
        return hashlib.sha256(f"{lines[0]}\n{current}\n".encode()).hexdigest()
    return compute_tree_sha256(root)


@lru_cache(maxsize=1)
def tree_sha256() -> str:
    return resolve_tree_sha256(ENGINE_ROOT)


def engine_version() -> str:
    """'pviz_engine@<first 16 hex of the engine tree sha256>'."""
    return f"{ENGINE_NAME}@{tree_sha256()[:16]}"


def engine_identity() -> Dict[str, str]:
    """The record written into bundles: name, version and the full tree digest."""
    return {
        "name": ENGINE_NAME,
        "version": engine_version(),
        "tree_sha256": tree_sha256(),
    }


def removed_engine_settings(environ: Optional[Dict[str, str]] = None) -> List[str]:
    """REMOVED_ENGINE_SETTINGS present in the environment (any value, even empty)."""
    env = os.environ if environ is None else environ
    return [name for name in REMOVED_ENGINE_SETTINGS if name in env]


def refuse_removed_engine_settings(component: str) -> None:
    """Exit 78 if the process was configured for the removed engine selection."""
    found = removed_engine_settings()
    if found:
        print(f"[{component}] FATAL: {', '.join(found)} {'is' if len(found) == 1 else 'are'} no longer "
              f"supported: {ENGINE_NAME} is the only analyzer and slicer. Remove the setting; "
              "refusing to start.", file=sys.stderr)
        raise SystemExit(EX_CONFIG)


if __name__ == "__main__":
    if sys.argv[1:] == ["write-digest"]:
        print(f"ENGINE_DIGEST={write_engine_digest()}")
    else:
        print(engine_version())
