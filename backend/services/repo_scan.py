# SPDX-License-Identifier: AGPL-3.0-only
"""
Repository file discovery and SLOC counting (the "pre-scan" rules).

Used by the analysis worker on its own clone: services.analysis_scope measures the
analysis scope with these functions, and the worker enforces the file and SLOC limits on
it. The API no longer clones or scans (S2): the synchronous shallow clone, the subpath
option and the private-repository token were removed.

Rules:
- Tests are NOT excluded by default
- Exclusions now support:
    * exact directory names
    * glob-style directory patterns (e.g., *.egg-info, bazel-*)
    * generated-output directories (exact + glob)
- Optional early skip for obvious non-code fluff extensions
- Deterministic, consistent accounting:
    * SLOC computed once per file and reused for totals + breakdown
    * breakdown percentages use TOTAL SLOC, not eligible SLOC
"""

from __future__ import annotations

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

import concurrent.futures
import re
from collections import defaultdict
from fnmatch import fnmatch
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
import os

# =============================================================================
# Language coverage + exclusion configuration
# =============================================================================

# Supported languages (what we can analyze)
SUPPORTED_EXTENSIONS: Set[str] = {
    # Python
    ".py",
    # Go
    ".go",
    # Java
    ".java",
    # Rust
    ".rs",
    # Kotlin
    ".kt", ".kts",
    # Ruby
    ".rb", ".rake", ".ru", ".gemspec",
    # C# and PHP (LANGUAGE-EXPANSION-01: registered bucket languages of the engine)
    ".cs",
    ".php",
    # C / C++, Swift, Scala (2026-12-02: tree-sitter structural languages of the engine)
    ".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx",
    ".swift",
    ".scala", ".sc",
    # TypeScript/JavaScript
    ".ts", ".tsx", ".mts", ".cts",
    ".js", ".jsx", ".mjs", ".cjs",
}

# All code extensions (for coverage calculation)
# NOTE: Coverage considers "code-like" files even if we can't analyze them yet.
ALL_CODE_EXTENSIONS: Set[str] = {
    # Supported (analyzed)
    ".py",
    ".js", ".jsx", ".mjs", ".cjs",
    ".ts", ".tsx", ".mts", ".cts",
    ".go",
    ".java",
    ".rs",  # Rust - NOW SUPPORTED (MOVED FROM UNSUPPORTED)
    ".kt", ".kts",
    ".rb", ".rake", ".ru", ".gemspec",
    # Unsupported but counted (coverage only)
    ".c", ".cpp", ".cc", ".cxx", ".h", ".hpp", ".hxx",
    ".php",
    ".cs",
    ".swift",
    ".scala",
    ".r", ".R",
    ".m", ".mm",  # Objective-C
    ".sh", ".bash", ".zsh",
    ".pl", ".pm",  # Perl
    ".lua",
    ".dart",
    ".ex", ".exs",  # Elixir
    ".clj", ".cljs",  # Clojure
    ".erl", ".hrl",  # Erlang
}

# --------------------------------------------------------------------
# Exclusions
#
# IMPORTANT: we are NOT excluding tests by default.
# These exclusions aim at:
#   - build outputs
#   - caches
#   - vendored deps
#   - generated outputs (common ones)
# --------------------------------------------------------------------

# Exact directory names to skip (fast path)
SKIP_DIRS_EXACT: Set[str] = {
    # VCS / metadata
    ".git", ".hg", ".svn",

    # Python caches / envs
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".venv", "venv", "env", ".tox", ".eggs",

    # Node / web
    "node_modules", ".next", ".nuxt",

    # General build / dist / coverage / cache
    "dist", "build", "out", "coverage",
    ".cache", "cache", "tmp", ".tmp",

    # Vendor / third party
    "vendor", "third_party", "third-party", "deps", "external",

    # Java/IDE build outputs
    "target",      # Maven output (also used by Rust)
    ".gradle",     # Gradle cache
    ".idea",       # IntelliJ settings
    ".settings",   # Eclipse settings

    # Bazel outputs
    "bazel-bin", "bazel-out", "bazel-testlogs",

    # Go build output (sometimes)
    "bin",
}

# Glob-like directory patterns (slower path; directory-name match anywhere in tree)
SKIP_DIR_GLOBS: List[str] = [
    "*.egg-info",   # python packaging artifacts (directory names)
    "bazel-*",      # bazel workspace dirs (bazel-<repo>)
]

# Generated outputs that are commonly huge and not hand-written.
# Skipped by default because they inflate "work" while adding little analysis value.
SKIP_GENERATED_DIRS_EXACT: Set[str] = {
    "generated", "gen",
    "generated-sources", "generated_sources",
    "openapi", "swagger",
    "protobuf", "proto",
    "thrift",
    "crd", "crds",
}

# Full-path-ish glob patterns for generated outputs (we match against a normalized
# relative POSIX path from scan_root)
SKIP_GENERATED_DIR_GLOBS: List[str] = [
    "build/generated*",
    "target/generated*",
]

# File patterns to skip (minified/bundled artifacts, sourcemaps, etc.)
SKIP_FILE_PATTERNS: List[str] = [
    "*.min.js",
    "*.min.mjs",
    "*.min.cjs",
    "*.bundle.js",
    "*.bundle.mjs",
    "*.bundle.cjs",
    "*.chunk.js",
    "*.chunk.mjs",
    "*.map",          # sourcemaps
    "*.pyc",
    "*.pyo",
    "*.class",
    "*.jar",
    "*.war",
    "*.ear",
    "*.zip",
    "*.tar",
    "*.tar.gz",
    "*.tgz",
    "Dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "Makefile",
    "CMakeLists.txt",
    "build.gradle",
    "settings.gradle",
    "pom.xml",
]

# Optional: skip "fluff" extensions early (these are not code and can confuse output)
SKIP_FILE_EXTENSIONS: Set[str] = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico",
    ".pdf",
    ".woff", ".woff2", ".ttf", ".otf",
    ".mp3", ".mp4", ".mov", ".avi", ".mkv",
    ".exe", ".dll", ".so", ".dylib",
    ".yml", ".yaml",
    ".json", ".toml",
    ".ini", ".cfg",
    ".xml",
    ".md",
    ".properties",
    ".gradle",  # build scripts (these matter a lot in Java/Gradle repos)
    ".tf", ".tfvars",   # terraform
    ".dockerfile",      # if you treat it as extension (often file name)
}


# =============================================================================
# Public API
# =============================================================================

def _engine_ignore_policy(scan_root: Path):
    """The analyzer's own ignore policy for this repository (analyzer/ignore_policy.py), or None when
    the analyzer cannot be loaded in this process."""
    try:
        from services.analyzer_engine import load_engine

        load_engine()
        from analyzer.ignore_policy import policy_for

        return policy_for(Path(scan_root))
    except Exception:
        return None


# Declaration files: the TypeScript analyzer leaves them out (they declare, they do not implement).
_DECLARATION_SUFFIXES = (".d.ts", ".d.mts", ".d.cts")


def _discover_all_code_files(scan_root: Path) -> Tuple[List[Path], List[Path]]:
    """
    Discover the code files under scan_root that the analyzer will analyse, categorized as:
      - eligible_files: supported/analyzed extensions
      - other_code_files: other code extensions (coverage only)

    The pre-scan measures a repository against the usage limits and gives the validator its
    expectation, so it has to count what the analyzer analyses. It asks the analyzer's own ignore
    policy (full-stack alignment, REMEDIATION Phase 5 item 3): tool directories, what the repository's
    `.gitignore` ignores, vendored directories and minified files are left out; everything else is
    counted, generated sources and directories named `build` / `dist` / `gen` included, as the analyzer
    analyses them. Before, the pre-scan had its own, longer directory list: it left out directories the
    analyzer analysed and counted vendored ones the analyzer skipped.

    Tests are included. When the analyzer cannot be loaded, the pre-scan's former list applies
    (`_discover_all_code_files_by_own_lists`).
    """
    policy = _engine_ignore_policy(scan_root)
    if policy is None:
        return _discover_all_code_files_by_own_lists(scan_root)

    eligible_files: List[Path] = []
    other_code_files: List[Path] = []
    root = Path(scan_root)
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir
        dirnames[:] = sorted(
            d for d in dirnames if policy.dir_decision(f"{rel_dir}/{d}" if rel_dir else d) is None
        )
        for name in sorted(filenames):
            file_path = Path(dirpath) / name
            extension = file_path.suffix.lower()
            if extension in SKIP_FILE_EXTENSIONS or name.endswith(_DECLARATION_SUFFIXES):
                continue
            if extension not in SUPPORTED_EXTENSIONS and extension not in ALL_CODE_EXTENSIONS:
                continue
            if not file_path.is_file():
                continue
            if policy.file_decision(f"{rel_dir}/{name}" if rel_dir else name, file_path) is not None:
                continue
            if extension in SUPPORTED_EXTENSIONS:
                eligible_files.append(file_path)
            else:
                other_code_files.append(file_path)
    return eligible_files, other_code_files


def _discover_all_code_files_by_own_lists(scan_root: Path) -> Tuple[List[Path], List[Path]]:
    """The pre-scan's former discovery (its own directory and file-pattern lists), used only when the
    analyzer's ignore policy is not available."""
    eligible_files: List[Path] = []
    other_code_files: List[Path] = []

    for file_path in scan_root.rglob("*"):
        if not file_path.is_file():
            continue

        if _should_skip_by_directory(file_path, scan_root):
            continue

        # optional early skip for obvious non-code fluff
        if file_path.suffix.lower() in SKIP_FILE_EXTENSIONS:
            continue

        # Skip TypeScript definition files
        if file_path.name.endswith(".d.ts"):
            continue

        if _should_skip_by_pattern(file_path):
            continue

        extension = file_path.suffix.lower()

        if extension in SUPPORTED_EXTENSIONS:
            eligible_files.append(file_path)
        elif extension in ALL_CODE_EXTENSIONS:
            other_code_files.append(file_path)

    return eligible_files, other_code_files


def _iter_parent_dirnames(file_path: Path, scan_root: Path) -> List[str]:
    """
    Return directory names from scan_root -> file_path (excluding filename).
    """
    try:
        rel = file_path.relative_to(scan_root)
    except ValueError:
        return []
    return list(rel.parts[:-1])


def _should_skip_by_directory(file_path: Path, scan_root: Path) -> bool:
    """
    Skip if the file is under an excluded directory.

    Supports:
      - exact directory names (SKIP_DIRS_EXACT, SKIP_GENERATED_DIRS_EXACT)
      - glob directory patterns (SKIP_DIR_GLOBS)
      - generated-output path globs (SKIP_GENERATED_DIR_GLOBS) matched against
        normalized relative POSIX paths
    """
    # Fast path: check each parent directory name
    for d in _iter_parent_dirnames(file_path, scan_root):
        if d in SKIP_DIRS_EXACT:
            return True
        if d in SKIP_GENERATED_DIRS_EXACT:
            return True
        for pat in SKIP_DIR_GLOBS:
            if fnmatch(d, pat):
                return True

    # Generated glob path check (match against rel posix path)
    try:
        rel_posix = file_path.relative_to(scan_root).as_posix()
    except ValueError:
        return True

    for pat in SKIP_GENERATED_DIR_GLOBS:
        if fnmatch(rel_posix, pat) or fnmatch(rel_posix.lower(), pat.lower()):
            return True

    return False


def _should_skip_by_pattern(file_path: Path) -> bool:
    """
    Check if filename matches skip patterns.
    """
    filename = file_path.name
    return any(fnmatch(filename, pattern) for pattern in SKIP_FILE_PATTERNS)


# =============================================================================
# Language breakdown + SLOC computation (consistent accounting)
# =============================================================================

def _build_language_breakdown_from_cache(
    all_files: List[Path],
    sloc_by_path: Dict[Path, int],
) -> Dict[str, int]:
    """
    Group files by language and sum SLOC from a precomputed cache.
    """
    breakdown: Dict[str, int] = defaultdict(int)
    for file_path in all_files:
        lang = _extension_to_language(file_path.suffix)
        breakdown[lang] += int(sloc_by_path.get(file_path, 0))
    return dict(breakdown)


def _extension_to_language(ext: str) -> str:
    """Map file extension to human-readable language name."""
    mapping = {
        ".py": "python",
        ".js": "javascript",
        ".jsx": "javascript",
        ".mjs": "javascript",
        ".cjs": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".mts": "typescript",
        ".cts": "typescript",
        ".cpp": "cpp",
        ".cc": "cpp",
        ".cxx": "cpp",
        ".c": "cpp",   # 2026-12-02: one language with C++ (the engine's `cpp`)
        ".h": "cpp",
        ".hh": "cpp",
        ".sc": "scala",
        ".hpp": "cpp",
        ".hxx": "cpp",
        ".go": "go",
        ".java": "java",
        ".rs": "rust",
        ".rb": "ruby",
        ".rake": "ruby",
        ".ru": "ruby",
        ".gemspec": "ruby",
        ".php": "php",
        ".cs": "csharp",
        ".swift": "swift",
        ".kt": "kotlin",
        ".kts": "kotlin",
        ".scala": "scala",
        ".r": "r",
        ".R": "r",
        ".m": "objective-c",
        ".mm": "objective-c",
        ".sh": "shell",
        ".bash": "shell",
        ".zsh": "shell",
        ".pl": "perl",
        ".pm": "perl",
        ".lua": "lua",
        ".dart": "dart",
        ".ex": "elixir",
        ".exs": "elixir",
        ".clj": "clojure",
        ".cljs": "clojure",
        ".erl": "erlang",
        ".hrl": "erlang",
    }
    return mapping.get(ext.lower(), "other")


def _count_sloc_parallel_cached(files: List[Path], *, max_workers: int = 8) -> Dict[Path, int]:
    """
    Count SLOC across files using parallel processing, returning a per-file cache.

    Using a cache ensures:
      - totals and breakdown reconcile perfectly
      - we avoid re-reading files multiple times
    """
    if not files:
        return {}

    max_workers = max(1, int(max_workers or 1))
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        sloc_counts = list(executor.map(_count_file_sloc, files))

    return {fp: int(s) for fp, s in zip(files, sloc_counts)}


# --- NEW: per-language comment heuristics -------------------------------

_RUBY_EXTENSIONS = {".rb", ".rake", ".ru", ".gemspec"}

_C_STYLE_BLOCK_COMMENT_EXTS = {
    ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts",
    ".go", ".java",
    ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".hxx",
    ".rs",
    ".kt", ".kts",  # Kotlin uses C-style comments
    ".cs", ".php",  # LANGUAGE-EXPANSION-01: C# and PHP (PHP also has `#` line comments, below)
    ".hh", ".swift", ".scala", ".sc",  # 2026-12-02
}


def _count_file_sloc(file_path: Path) -> int:
    """
    Count SLOC in a single file (fast heuristic).

    SLOC heuristic:
      - skip empty lines
      - skip comment-only lines
      - skip lines inside multiline comments:
          * C-style: /* ... */  (JS/TS/Go/Java/C/C++/Rust/Kotlin)
          * Python:  triple-quote docstrings (''' / \""")
          * Ruby:    =begin / =end blocks (must start at column 0)

    Note: This is a heuristic; edge cases exist for all languages.
    """
    ext = file_path.suffix.lower()

    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            sloc = 0
            in_multiline_comment = False
            py_triple: Optional[str] = None  # track """ vs '''

            for line in f:
                stripped = line.strip()
                if not stripped:
                    continue

                # ---- Python docstring heuristic ----
                if ext == ".py":
                    if stripped.startswith('"""') or stripped.startswith("'''"):
                        q = '"""' if stripped.startswith('"""') else "'''"

                        # single-line triple quote: """x""" or '''x'''
                        if stripped.count(q) >= 2:
                            continue

                        if in_multiline_comment:
                            in_multiline_comment = False
                            py_triple = None
                            continue
                        else:
                            in_multiline_comment = True
                            py_triple = q
                            continue

                    if in_multiline_comment:
                        if py_triple and py_triple in stripped:
                            in_multiline_comment = False
                            py_triple = None
                        continue

                    if stripped.startswith("#"):
                        continue

                    sloc += 1
                    continue

                # ---- Ruby: # single-line + =begin/=end block ----
                # =begin and =end must appear at column 0 (no leading whitespace)
                if ext in _RUBY_EXTENSIONS:
                    if in_multiline_comment:
                        # =end must also be at column 0
                        if line.startswith("=end"):
                            in_multiline_comment = False
                        continue

                    if line.startswith("=begin"):
                        in_multiline_comment = True
                        continue

                    if stripped.startswith("#"):
                        continue

                    sloc += 1
                    continue

                # ---- PHP `#` line comments (not `#[` attributes) ----
                if ext == ".php" and not in_multiline_comment and stripped.startswith("#") and not stripped.startswith("#["):
                    continue

                # ---- C-style block comments (JS/TS/Go/Java/Rust/Kotlin/etc) ----
                if ext in _C_STYLE_BLOCK_COMMENT_EXTS:
                    if in_multiline_comment:
                        if "*/" in stripped:
                            after = stripped.split("*/", 1)[1].strip()
                            in_multiline_comment = False
                            if not after:
                                continue
                            stripped = after
                        else:
                            continue

                    if "/*" in stripped:
                        before, after = stripped.split("/*", 1)
                        before = before.strip()

                        has_code_before = bool(before) and not before.startswith("//")

                        if "*/" in after:
                            after2 = after.split("*/", 1)[1].strip()
                            if has_code_before:
                                sloc += 1
                                continue
                            if after2 and not after2.startswith("//"):
                                sloc += 1
                            continue
                        else:
                            in_multiline_comment = True
                            if has_code_before:
                                sloc += 1
                            continue

                    if stripped.startswith("//"):
                        continue

                    sloc += 1
                    continue

                # ---- default fallback (unknown extension) ----
                if stripped.startswith("#") or stripped.startswith("//"):
                    continue
                sloc += 1

            return sloc

    except Exception as _exc:
        swallowed("services/repo_scan:_count_file_sloc", _exc)
        try:
            file_size = file_path.stat().st_size
            return max(1, file_size // 31)
        except Exception as _exc:
            swallowed("services/repo_scan:_count_file_sloc", _exc)
            return 100
