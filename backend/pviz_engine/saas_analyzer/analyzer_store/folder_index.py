# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

"""
FolderIndex — deterministic snapshot of a workspace's Python files.

This module consumes the existing analyzer primitives (fs, parse, imports_lex,
module_resolve, module_map) and emits a JSON-ready structure conforming to the
schema defined in analyzer_store.types.

Current schema:
  - folder-index-1.2.0

Public API
----------
build_folder_index(root: Path, cfg) -> FolderIndex
save_folder_index(idx: FolderIndex, path: Path) -> None
load_folder_index(path: Path) -> FolderIndex

Notes
-----
• Deterministic: stable sorting, deduped lists, positional-agnostic IDs.
• Internal edges use the normalized module-id space to decide if a target module
  belongs to the folder.
• Error tolerant: parse_status captures failures; facts may be partial.
• Atomic writes via analyzer_store.io_utils.atomic_write_json.
• IMPORTANT: The per-file key and FileEntry.id are **module ids relative to the
  chosen scan root**. If you choose a *sub-package* root (e.g. 'scrapy/core'),
  modules will be named 'downloader', 'scraper', ... rather than
  'scrapy.core.downloader'. Absolute imports like 'scrapy.core.*' will then be
  treated as external, which is why scanning deeply under 'scrapy/core' yields
  few or no internal edges. For full graph connectivity, prefer scanning from
  the package root ('scrapy') or repo root.

v1.9 compatibility notes
------------------------
• FileEntry.imports_all preserves raw import/module targets seen by the analyzer.
• FileEntry.imports_internal contains resolved internal module/file targets.
• FileEntry.imports_external contains unresolved external specs after internal
  resolution.
• FileEntry.language_facts is preserved when present, but the Python folder index
  does not currently populate Python-specific language facts here.
"""

from dataclasses import asdict
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Set, Tuple
import ast
import os  # local default_store_root helper uses env/home

from analyzer_store.types import (
    FOLDER_INDEX_SCHEMA,
    FileEntry,
    FolderIndex,
)
from analyzer_store.io_utils import iso_utc, blake2s_short, atomic_write_json, load_json_bytes, effective_cpu_count
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
# Analyzer primitives (existing project modules)
from analyzer import fs as a_fs
from analyzer.fs import ensure_dir_root, normalize
from analyzer import parse as a_parse
from analyzer import module_resolve as a_resolve
from analyzer.python_import_roots import (
    STATUS_AMBIGUOUS,
    PythonImportResolver,
    canonical_import_roots,
)
from analyzer import config as a_config
from adapters.canonical import moduleish_for_path, repo_rel, to_posix
from core.store_root import default_store_root
# Diagnostics logging (central controller)
try:
    from diagnostics.logging import log_event
except Exception:  # pragma: no cover
    def log_event(*_a, **_k):
        return

def _docstring_line_numbers(text: str) -> Set[int]:
    """
    Return physical line numbers occupied by real Python docstring statements.

    This counts module, class, function, and async-function docstrings using AST
    source positions. It does not count arbitrary string literals as comments.
    """
    try:
        tree = ast.parse(text)
    except Exception as _exc:
        swallowed("analyzer_store/folder_index:_docstring_line_numbers", _exc)
        return set()

    doc_lines: Set[int] = set()

    for node in ast.walk(tree):
        if not isinstance(
            node,
            (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
        ):
            continue

        body = getattr(node, "body", None) or []
        if not body:
            continue

        first = body[0]
        if not isinstance(first, ast.Expr):
            continue

        value = getattr(first, "value", None)
        if not (isinstance(value, ast.Constant) and isinstance(value.value, str)):
            continue

        start = getattr(first, "lineno", None)
        end = getattr(first, "end_lineno", start)

        if start is None:
            continue

        for ln in range(start, (end or start) + 1):
            doc_lines.add(ln)

    return doc_lines


def count_python_metrics(text: str):
    """
    Count basic Python file metrics.

    Definitions:
      loc:
        Physical line count, including blank lines.

      sloc:
        Nonblank, non-comment, non-docstring code lines.

      comment_lines:
        Physical lines that are either:
          - # comment-only lines, or
          - real module/class/function/async-function docstring lines.

        This intentionally treats docstrings as comment/documentation lines.

      blank_lines:
        Physical blank/whitespace-only lines.

      comment_pct:
        comment_lines / physical loc.
    """
    loc = 0
    sloc = 0
    comment_lines = 0
    blank_lines = 0

    doc_lines = _docstring_line_numbers(text)

    for lineno, raw in enumerate(text.splitlines(), start=1):
        loc += 1
        line = raw.strip()

        if not line:
            blank_lines += 1
            continue

        if lineno in doc_lines:
            comment_lines += 1
            continue

        if line.startswith("#"):
            comment_lines += 1
            continue

        sloc += 1

    comment_pct = (comment_lines / loc) if loc else None
    return loc, sloc, comment_lines, blank_lines, comment_pct

def _tuple_strs(value: object) -> Tuple[str, ...]:
    """
    Normalize a JSON-loaded sequence into a deterministic tuple[str, ...].

    This is intentionally tolerant because older folder-index artifacts may have
    missing fields, nulls, lists, tuples, or occasional scalar values.
    """
    if value is None:
        return tuple()

    if isinstance(value, str):
        return (value,) if value else tuple()

    if isinstance(value, (list, tuple, set, frozenset)):
        out = []
        for item in value:
            if item is None:
                continue
            s = str(item)
            if s:
                out.append(s)
        return tuple(out)

    s = str(value)
    return (s,) if s else tuple()


def _mapping_or_empty(value: object) -> Mapping[str, object]:
    """
    Normalize a JSON-loaded mapping-ish value.

    The dataclass type is Mapping, so returning a plain dict is fine and keeps
    the object JSON-friendly.
    """
    if isinstance(value, dict):
        return value
    return {}

# ---------------------------------------------------------------------------
# TC line-range collector (used by _expand_imports_ast runtime_only mode)
# ---------------------------------------------------------------------------

def _tc_line_ranges(tree: ast.AST) -> Set[int]:
    """
    Return the set of line numbers that fall inside any TYPE_CHECKING block.

    Uses collect_top_level_imports_and_tc_blocks from ast_common when available;
    falls back to a direct AST walk that identifies the canonical pattern:

        if TYPE_CHECKING:
            ...

    The fallback covers aliased forms like `if typing.TYPE_CHECKING:` as well.
    """
    tc_lines: Set[int] = set()

    # Preferred: reuse the project's own TC-block extractor which already
    # handles aliases (e.g. `TC = TYPE_CHECKING`).
    try:
        from analyzer.ast_common import (
            collect_typing_aliases_and_tc_names,
            collect_top_level_imports_and_tc_blocks,
        )
        typing_aliases, tc_names = collect_typing_aliases_and_tc_names(tree)
        _, tc_blocks = collect_top_level_imports_and_tc_blocks(
            tree, typing_aliases, tc_names
        )
        for block in tc_blocks:
            for stmt in block:
                start = getattr(stmt, "lineno", None)
                end = getattr(stmt, "end_lineno", start)
                if start is not None:
                    for ln in range(start, (end or start) + 1):
                        tc_lines.add(ln)
        return tc_lines
    except Exception:
        pass

    # Fallback: walk for `if TYPE_CHECKING:` / `if typing.TYPE_CHECKING:` patterns
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        is_tc = False
        if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
            is_tc = True
        elif (
            isinstance(test, ast.Attribute)
            and test.attr == "TYPE_CHECKING"
        ):
            is_tc = True
        if not is_tc:
            continue
        for child in ast.walk(node):
            start = getattr(child, "lineno", None)
            end = getattr(child, "end_lineno", start)
            if start is not None:
                for ln in range(start, (end or start) + 1):
                    tc_lines.add(ln)

    return tc_lines

def _build_folder_index_batch(
    root: Path,
    paths: List[Path],
    cfg: "a_config.AnalyzerCfg",
) -> Tuple[List["FileEntry"], List[str]]:
    """
    Worker: process a batch of paths and return FileEntry list + parse_issues.

    NOTE: We intentionally *do not* use ModuleMap or log here — this is
    pure CPU work with no prints, to keep multiprocessing clean. The
    final internal-imports pass in the parent recomputes imports_internal
    and imports_runtime_internal.

    v1.1: Splits import collection into imports_all (all imports including
    TYPE_CHECKING-gated ones) and imports_runtime (runtime-only, no TC).
    Both are stored on FileEntry; imports_runtime_internal is resolved in
    the parent recompute pass once all internal module IDs are known.
    """
    files: List[FileEntry] = []
    parse_issues: List[str] = []

    root = normalize(ensure_dir_root(Path(root)))

    for path in paths:
        # Consumer module logical name (ID space for FolderIndex & NodeFacts)
        mod_id = _logical_module_for_path(root, path)

        # Defaults
        parse_status = "ok"
        imports_all: Set[str] = set()
        imports_runtime: Set[str] = set()                    # runtime-only, no TC
        imports_internal: Tuple[str, ...] = tuple()          # recomputed later
        imports_runtime_internal: Tuple[str, ...] = tuple()  # recomputed later

        loc: Optional[int] = None
        sloc: Optional[int] = None
        comment_lines: Optional[int] = None
        blank_lines: Optional[int] = None
        comment_pct: Optional[float] = None

        size_bytes: Optional[int] = None
        mtime_iso: Optional[str] = None
        short_hash: Optional[int] = None
        err_snip: Optional[str] = None
        eligible = True

        style_counts = {
            "absolute": 0,
            "relative": 0,
            "from": 0,
            "star": 0,
            "dynamic": None,
        }

        try:
            # Read file once (binary) for hashing; pass decoded text to parser
            data = path.read_bytes()
            short_hash = blake2s_short(data)
            size_bytes = len(data)
            mtime_iso = iso_utc(path.stat().st_mtime)

            max_bytes = getattr(cfg, "max_file_bytes", None)
            if isinstance(max_bytes, int) and max_bytes > 0 and size_bytes is not None:
                eligible = size_bytes <= max_bytes

            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = data.decode("latin-1", errors="replace")

            loc, sloc, comment_lines, blank_lines, comment_pct = count_python_metrics(text)

            # Parse with project rules (this also guards huge files via cfg)
            try:
                parsed = a_parse.parse_file(path, cfg, rel_path=repo_rel(path, root))
            except Exception as _e:
                swallowed("analyzer_store/folder_index:_build_folder_index_batch", _e)
                parsed = None
                parse_status = "error"
                parse_issues.append(f"{repo_rel(path, root)}: {type(_e).__name__}")

            # Fork patch 0117: parse_file REPORTS a file it could not read or parse as
            # (None, [reason]) instead of raising. The result was never inspected, so such a file
            # (Python 2 source, syntax newer than this interpreter, a syntax error) stayed
            # parse_status "ok" with no imports and no parse issue. A file over cfg.max_file_bytes
            # is not an error: it is already reported through `eligible`.
            if isinstance(parsed, tuple) and parsed and parsed[0] is None:
                _why = next((str(w) for w in (parsed[1] or [])
                             if str(w).startswith(("SyntaxError", "IOError"))), None)
                if _why is not None:
                    parse_status = "error"
                    err_snip = _why[:200]
                    parse_issues.append(f"{repo_rel(path, root)}: {_why.split(':', 1)[0]}")

            # PVIZ-090 (PASS-46): the former lexical-import branch called
            # a_lex.extract_imports, which never existed (AttributeError
            # swallowed -> zero refs on every run), and would have bypassed
            # the canonical relative-import contract if revived. Removed;
            # imports come solely from the AST extractor below, whose
            # relative imports go through relative_import_target().
            # import_style_counts therefore stays at its (always-observed)
            # zero/None initial values.
            # AST-derived imports (relative imports anchored per PASS-27).
            # Full set goes into imports_all; runtime-only set into imports_runtime.
            is_init = path.name == "__init__.py"
            ast_targets_all = _expand_imports_ast(text, mod_id, is_package_init=is_init)
            ast_targets_runtime = _expand_imports_ast(
                text, mod_id, runtime_only=True, is_package_init=is_init,
            )

            for tgt in ast_targets_all:
                imports_all.add(tgt)

            for tgt in ast_targets_runtime:
                imports_runtime.add(tgt)

        except Exception as exc:
            swallowed("analyzer_store/folder_index:_build_folder_index_batch", exc)
            parse_status = "error"

            try:
                err_snip = repr(exc)[:200]
            except Exception:
                err_snip = None

            try:
                parse_issues.append(f"{repo_rel(path, root)}: {type(exc).__name__}")
            except Exception:
                parse_issues.append(f"{path}: {type(exc).__name__}")

        name = mod_id.split(".")[-1] if mod_id else ""
        entry = FileEntry(
            id=mod_id,
            file=repo_rel(path, root),
            name=name,
            parse_status=parse_status,
            imports_all=tuple(sorted(imports_all)),
            imports_internal=imports_internal,
            imports_runtime=tuple(sorted(imports_runtime)),
            imports_runtime_internal=imports_runtime_internal,
            loc=loc,
            sloc=sloc,
            comment_lines=comment_lines,
            blank_lines=blank_lines,
            comment_pct=comment_pct,
            size_bytes=size_bytes,
            mtime=mtime_iso,
            hash=short_hash,
            import_style_counts=style_counts,
            symbol_internal=tuple(),
            imports_external=tuple(),      # computed after normalized resolution
            language_facts={},             # Python-specific facts can be added later
            error_snippet=err_snip,
            eligible=eligible,
        )

        files.append(entry)

    return files, parse_issues

# ---------------------------------------------------------------------------
# Helpers: imports + file enumeration
# ---------------------------------------------------------------------------

# PVIZ-090 (PASS-46): the canonical relative-import helper now lives in
# analyzer.module_resolve so the legacy absolutizers share it; this name is
# kept for existing callers/tests.
_relative_import_target = a_resolve.relative_import_target


def _expand_imports_ast(
    text: str,
    logical_mod: str | None,
    *,
    runtime_only: bool = False,
    is_package_init: bool = False,
) -> list[str]:
    """
    Fallback extractor using Python AST; returns module targets like 'pkg.mod'.

    v1.1: When runtime_only=True, nodes whose line numbers fall inside any
    TYPE_CHECKING block are skipped, producing a runtime-only import list.

    PASS-27: relative imports are anchored at the consumer's package
    (`is_package_init` -> the package itself); an escaping relative import
    yields no target.
    """
    out: list[str] = []
    try:
        tree = ast.parse(text)
    except Exception as _exc:
        swallowed("analyzer_store/folder_index:_expand_imports_ast", _exc)
        return out

    tc_lines: Set[int] = _tc_line_ranges(tree) if runtime_only else set()

    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue

        if runtime_only:
            node_line = getattr(node, "lineno", None)
            if node_line is not None and node_line in tc_lines:
                continue

        if isinstance(node, ast.Import):
            for n in node.names:
                if n.name:
                    out.append(n.name)

        elif isinstance(node, ast.ImportFrom):
            level = getattr(node, "level", 0) or 0
            mod = node.module or ""

            if level > 0:
                rel_abs = _relative_import_target(
                    level, mod, logical_mod, is_package_init=is_package_init,
                )
                if not rel_abs:
                    continue
                mod_abs = rel_abs
            else:
                mod_abs = mod

            if not node.names:
                # 'from pkg import *'
                if mod_abs:
                    out.append(mod_abs)
            else:
                for n in node.names:
                    nm = getattr(n, "name", "")
                    if mod_abs and nm:
                        out.append(f"{mod_abs}.{nm}")
                    elif mod_abs:
                        out.append(mod_abs)
                    elif nm:
                        out.append(nm)

    # de-dup while preserving order
    seen: set[str] = set()
    uniq: list[str] = []
    for m in out:
        if m and m not in seen:
            seen.add(m)
            uniq.append(m)
    return uniq


def _iter_python_files(root: Path, cfg: a_config.AnalyzerCfg) -> List[Path]:
    """
    Unified iterable of Python files:
      - everything the project walker yields
      - PLUS any root-level *.py files (like 'main.py') that some walkers skip.

    De-duped and sorted (POSIX) for determinism.
    """
    root = root.resolve()
    seen: Set[Path] = set()

    # 1) Files from the project's configured iterator
    try:
        for p in a_fs.iter_project_files(root, cfg):
            rp = Path(p).resolve()
            if rp.suffix.lower() == ".py" and rp.exists() and rp not in seen:
                seen.add(rp)
    except Exception as _exc:
        swallowed("analyzer_store/folder_index:_iter_python_files", _exc)
        pass

    # 2) Explicitly add root-level *.py files
    try:
        for p in root.glob("*.py"):
            rp = p.resolve()
            if rp.suffix.lower() == ".py" and rp.exists() and rp not in seen:
                seen.add(rp)
    except Exception as _exc:
        swallowed("analyzer_store/folder_index:_iter_python_files", _exc)
        pass

    return sorted(seen, key=lambda p: to_posix(str(p)))


def _logical_module_for_path(root: Path, path: Path) -> str:
    """
    Derive a *module id* for a file under the given scan root.

    Behavior is intentionally **relative to the chosen root**:

      root = '/project/scrapy/core'
      path = '/project/scrapy/core/downloader/__init__.py'
      -> 'downloader'

    i.e. we do **not** invent a 'scrapy.core.' prefix. This is why choosing a
    sub-package root like 'scrapy/core' yields ids 'downloader', 'scraper', ...

    If resolver fails, we derive from repo-relative POSIX path:
      rel = 'downloader/__init__.py' -> 'downloader'
    """
    try:
        _phys, logical_mod = a_resolve.module_names_for_path(root, path)
    except Exception:
        logical_mod = None

    if logical_mod:
        return logical_mod

    try:
        rel = to_posix(path.relative_to(root))
    except Exception:
        rel = to_posix(path)
    return moduleish_for_path(rel)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def build_folder_index(root: Path, cfg: a_config.AnalyzerCfg) -> FolderIndex:
    # Entry + root normalization
    log_event("FOLDER_INDEX:build_enter", root=str(root))

    # Treat root strictly as a read-only scan anchor
    root = normalize(ensure_dir_root(Path(root)))
    log_event("FOLDER_INDEX:root_normalized", root=str(root))

    # Deterministic, de-duped list of project files (includes root/*.py)
    log_event("FOLDER_INDEX:iter_files_begin", root=str(root))
    paths: List[Path] = _iter_python_files(root, cfg)
    log_event("FOLDER_INDEX:iter_files_end", root=str(root), count=len(paths))

    files: Dict[str, FileEntry] = {}
    parse_issues: List[str] = []

    if not paths:
        log_event("FOLDER_INDEX:no_paths_short_circuit", root=str(root))
    else:
        # ---------------- Multiprocessing: batch paths across workers --------
        cpu_count = effective_cpu_count()  # fork patch 0017: the container's CPUs, not the host's
        max_workers = min(cpu_count, len(paths))

        if max_workers <= 1:
            # Fallback: sequential
            log_event("FOLDER_INDEX:sequential_fallback_begin", root=str(root), paths=len(paths))
            batch_files, batch_issues = _build_folder_index_batch(root, paths, cfg)
            for fe in batch_files:
                files[fe.id] = fe
            parse_issues.extend(batch_issues)
            log_event(
                "FOLDER_INDEX:sequential_fallback_end",
                root=str(root),
                batch_size=len(batch_files),
                parse_issues=len(batch_issues),
            )
        else:
            def _chunk(seq: List[Path], n: int) -> List[List[Path]]:
                chunks: List[List[Path]] = []
                base = len(seq) // n
                extra = len(seq) % n
                start = 0
                for i in range(n):
                    size = base + (1 if i < extra else 0)
                    if size <= 0:
                        continue
                    end = start + size
                    chunks.append(seq[start:end])
                    start = end
                return chunks

            batches = _chunk(paths, max_workers)
            log_event(
                "FOLDER_INDEX:multiprocessing_begin",
                root=str(root),
                workers=max_workers,
                batches=len(batches),
            )

            # PVIZ-248: batches are contiguous slices of the discovery-ordered
            # paths; merge them in batch order (not as_completed order) so the
            # files map and parse_issues match the serial path exactly.
            batch_results: Dict[int, Tuple[List[FileEntry], List[str]]] = {}
            with ProcessPoolExecutor(max_workers=max_workers) as ex:
                futures = {
                    ex.submit(_build_folder_index_batch, root, batch, cfg): idx
                    for idx, batch in enumerate(batches)
                }
                for fut in as_completed(futures):
                    idx = futures[fut]
                    batch_files, batch_issues = fut.result()
                    batch_results[idx] = (batch_files, batch_issues)
                    log_event(
                        "FOLDER_INDEX:worker_done",
                        root=str(root),
                        batch_index=idx,
                        batch_size=len(batch_files),
                        parse_issues=len(batch_issues),
                    )
            for idx in sorted(batch_results):
                batch_files, batch_issues = batch_results[idx]
                for fe in batch_files:
                    files[fe.id] = fe
                parse_issues.extend(batch_issues)

            log_event(
                "FOLDER_INDEX:multiprocessing_end",
                root=str(root),
                total_files=len(files),
                parse_issues=len(parse_issues),
            )

    # ---------- Normalize IDs to src-root key-space (monorepo-safe) ----------
    log_event("FOLDER_INDEX:normalize_ids_begin", root=str(root))

    # Candidate id roots (monorepo/src layouts) come from the canonical
    # Python import-root contract so the folder index and the call graph
    # agree on module identity (PVIZ-085).
    canonical_roots = canonical_import_roots(root)
    id_roots: List[Path] = [root / r if r else root for r in canonical_roots]
    id_roots.sort(key=lambda p: (-len(p.parts), str(p)))

    def _choose_id_root_for_rel(rel_posix: str) -> Path:
        ap = root / rel_posix
        try:
            ap = ap.resolve()
        except Exception:
            pass
        for r in id_roots:
            try:
                ap.relative_to(r.resolve())
                return r
            except Exception:
                continue
        return root

    files2: Dict[str, FileEntry] = {}
    collisions: List[str] = []
    # Fork patch 0118: what the collisions cost, for the folder index meta (repository-relative paths).
    collision_kept: List[str] = []   # files kept under their repository-root module id
    collision_lost: List[str] = []   # files that could not be kept under any id

    for old_id, fe in list(files.items()):
        rel_file = fe.file
        new_id = old_id
        if isinstance(rel_file, str) and rel_file:
            id_root = _choose_id_root_for_rel(rel_file)
            new_id = _logical_module_for_path(id_root, root / rel_file)

        if new_id in files2:
            collisions.append(f"{new_id} <= {old_id} AND {files2[new_id].id}")
            # Fork patch 0118: two files under different import roots normalize to one module id
            # (backend/utils.py and services/utils.py -> "utils"). The second file used to be DROPPED
            # here: no node, none of its imports, only a log line. It is kept under its
            # repository-root module id (the id it was parsed with), which is unique unless another
            # file already holds it. Imports of the shared name still resolve to the first file.
            if old_id == new_id or old_id in files2:
                collision_lost.append(str(rel_file or old_id))
                continue
            collision_kept.append(str(rel_file or old_id))
            new_id = old_id

        if new_id == fe.id:
            files2[new_id] = fe
        else:
            files2[new_id] = FileEntry(
                id=new_id,
                file=fe.file,
                name=fe.name,
                parse_status=fe.parse_status,
                imports_all=fe.imports_all,
                imports_internal=fe.imports_internal,
                imports_runtime=fe.imports_runtime,
                imports_runtime_internal=fe.imports_runtime_internal,
                loc=fe.loc,
                sloc=fe.sloc,
                comment_lines=fe.comment_lines,
                blank_lines=fe.blank_lines,
                comment_pct=fe.comment_pct,
                size_bytes=fe.size_bytes,
                mtime=fe.mtime,
                hash=fe.hash,
                import_style_counts=fe.import_style_counts,
                symbol_internal=fe.symbol_internal,
                imports_external=fe.imports_external,
                language_facts=fe.language_facts,
                error_snippet=fe.error_snippet,
                eligible=fe.eligible,
            )

    files = files2

    log_event(
        "FOLDER_INDEX:normalize_ids_end",
        root=str(root),
        id_roots=[to_posix(p.relative_to(root)) if p != root else "" for p in id_roots],
        collisions=len(collisions),
    )
    if collisions:
        log_event("FOLDER_INDEX:normalize_ids_collisions", sample=collisions[:10])

    # ---------- Recompute internal imports in normalized id-space ----------
    # v1.1: Also computes imports_runtime_internal from imports_runtime.
    log_event("FOLDER_INDEX:recompute_internal_imports_begin", root=str(root))
    # PVIZ-085: one canonical resolver (analyzer/python_import_roots.py)
    # replaces the id-space-only "closest internal id" lookup. Targets are
    # resolved against the scan root and the canonical id roots (so both
    # `backend.models` and `models` reach backend/models.py) and, for
    # non-stdlib tops, against structurally-qualified ancestor import roots
    # of the importing file (e.g. backend/saas_analyzer for
    # `from analyzer_store.x import y`). Ambiguous targets stay external.
    id_by_file: Dict[str, str] = {
        fe.file: fid for fid, fe in files.items() if isinstance(fe.file, str) and fe.file
    }
    # PVIZ-089: plus each file's own proven file-relative sys.path roots.
    resolver = PythonImportResolver.for_scan_root(id_by_file.keys(), root, canonical_roots)
    resolution_tiers: Dict[str, int] = {}
    ambiguous_count = 0

    def _closest_internal_for(mod: str, consumer_file: str) -> str | None:
        nonlocal ambiguous_count
        res = resolver.resolve(mod, consumer_file)
        if res.internal and res.file_id in id_by_file:
            resolution_tiers[res.tier or ""] = resolution_tiers.get(res.tier or "", 0) + 1
            return id_by_file[res.file_id]
        if res.status == STATUS_AMBIGUOUS:
            ambiguous_count += 1
        return None

    files3: Dict[str, FileEntry] = {}
    for mod_id, fe in list(files.items()):
        # imports_all -> resolved internal targets + unresolved external specs
        all_mods = list(fe.imports_all or ())
        mapped: List[str] = []
        external: List[str] = []

        consumer_file = fe.file or ""
        for m in all_mods:
            ci = _closest_internal_for(m, consumer_file)
            if ci is not None:
                mapped.append(ci)
            else:
                external.append(m)

        internal_mods = tuple(sorted(set(mapped)))
        external_mods = tuple(sorted(set(external)))

        # imports_runtime -> resolved runtime internal targets
        runtime_mods_raw = list(fe.imports_runtime or ())
        runtime_mapped: List[str] = []

        for m in runtime_mods_raw:
            ci = _closest_internal_for(m, consumer_file)
            if ci is not None:
                runtime_mapped.append(ci)

        runtime_internal_mods = tuple(sorted(set(runtime_mapped)))

        unchanged = (
            internal_mods == fe.imports_internal
            and runtime_internal_mods == fe.imports_runtime_internal
            and external_mods == fe.imports_external
        )

        if unchanged:
            files3[mod_id] = fe
        else:
            files3[mod_id] = FileEntry(
                id=fe.id,
                file=fe.file,
                name=fe.name,
                parse_status=fe.parse_status,
                imports_all=fe.imports_all,
                imports_internal=internal_mods,
                imports_runtime=fe.imports_runtime,
                imports_runtime_internal=runtime_internal_mods,
                loc=fe.loc,
                sloc=fe.sloc,
                comment_lines=fe.comment_lines,
                blank_lines=fe.blank_lines,
                comment_pct=fe.comment_pct,
                size_bytes=fe.size_bytes,
                mtime=fe.mtime,
                hash=fe.hash,
                import_style_counts=fe.import_style_counts,
                symbol_internal=fe.symbol_internal,
                imports_external=external_mods,
                language_facts=fe.language_facts,
                error_snippet=fe.error_snippet,
                eligible=fe.eligible,
            )

    files = files3
    log_event(
        "FOLDER_INDEX:recompute_internal_imports_end",
        root=str(root),
        canonical_roots=list(canonical_roots),
        resolution_tiers=dict(sorted(resolution_tiers.items())),
        ambiguous=ambiguous_count,
    )

    # ---- Meta summary (what integration expects) -------------------------
    log_event("FOLDER_INDEX:meta_summary_begin", root=str(root))

    parsed_files = [v.file for v in files.values()]  # POSIX, repo-relative
    parsed_count = sum(1 for v in files.values() if v.parse_status == "ok")
    internal_edge_count = sum(len(v.imports_internal) for v in files.values())
    runtime_internal_edge_count = sum(len(v.imports_runtime_internal) for v in files.values())

    # FolderIndex.meta is typed Mapping[str, str]; stringify values to be safe
    meta: Dict[str, str] = {
        "created": str(iso_utc()),
        "root": str(to_posix(root.resolve())),
        "eligible_count": str(len(files)),
        "parsed_count": str(parsed_count),
        "internal_edge_count": str(int(internal_edge_count)),
        "runtime_internal_edge_count": str(int(runtime_internal_edge_count)),
    }
    # Keep additional meta as JSON-ish strings if you want them available,
    # but remain type-correct.
    meta["parse_issues_count"] = str(len(parse_issues))
    if collisions:  # fork patch 0118: present only when module ids collided
        meta["id_collisions_count"] = str(len(collisions))
        meta["id_collisions_kept"] = json.dumps(sorted(collision_kept)[:10])
        meta["id_collisions_lost_count"] = str(len(collision_lost))
        meta["id_collisions_lost"] = json.dumps(sorted(collision_lost)[:10])
    meta["external_roots"] = json.dumps(
        [to_posix(p.relative_to(root)) if p != root else "" for p in id_roots],
        ensure_ascii=False,
    )

    idx = FolderIndex(
        schema=FOLDER_INDEX_SCHEMA,
        meta=meta,
        files=files,
    )

    log_event(
        "FOLDER_INDEX:meta_summary_end",
        root=str(root),
        eligible=len(files),
        parsed=parsed_count,
        internal_edges=internal_edge_count,
        runtime_internal_edges=runtime_internal_edge_count,
        parse_issues=len(parse_issues),
    )
    log_event("FOLDER_INDEX:build_return", root=str(root))
    return idx

def save_folder_index(idx: FolderIndex, path: Path) -> None:
    """
    Serialize the FolderIndex using the folder_id schema only.
    Drops legacy 'id' key to eliminate ambiguity.

    v1.1: Serializes imports_runtime and imports_runtime_internal.
    v1.2/v1.9-compatible: Serializes imports_external and language_facts when
    present on FileEntry.
    """
    files_payload: Dict[str, dict] = {}
    for k, v in idx.files.items():
        rec = asdict(v)
        # Rename 'id' -> 'folder_id' for clarity
        if "id" in rec:
            rec["folder_id"] = rec.pop("id")
        files_payload[k] = rec

    payload = {
        "schema": idx.schema,
        "meta": dict(idx.meta),
        "files": files_payload,
    }
    atomic_write_json(payload, Path(path))

def load_folder_index(path: Path) -> FolderIndex:
    """
    Load FolderIndex strictly using folder_id.
    Fails fast if legacy 'id' keys are still present to ensure clean migration.
    Uses tolerant bytes loader: orjson fast-path, UTF-8 fallback.

    v1.1:
      Loads imports_runtime and imports_runtime_internal with graceful defaults
      for backward compatibility with v1.0 indexes.

    v1.2/v1.9-compatible:
      Loads imports_external, symbol_internal, and language_facts with graceful
      defaults for older indexes.
    """
    data = load_json_bytes(Path(path))
    if not isinstance(data, dict) or not data:
        raise ValueError(f"Invalid or empty FolderIndex JSON at {path}")

    schema = data.get("schema")

    # ------------------------------------------------------------------
    # Buckets-merged placeholder guard
    #
    # When the Python bucket fails, the merger writes a placeholder file like:
    #   { "folders": [], "files": [], "meta": {...} }
    # which is NOT a real FolderIndex artifact and has no schema.
    # ------------------------------------------------------------------
    if schema is None:
        files_val = data.get("files", None)
        folders_val = data.get("folders", None)
        meta_val = data.get("meta", None)

        is_placeholder = (
            isinstance(meta_val, dict)
            and isinstance(files_val, list)
            and isinstance(folders_val, list)
        )
        if is_placeholder:
            raise ValueError(
                f"FolderIndex at {path} is a buckets-merged placeholder (no schema). "
                f"This usually means the Python analyzer failed earlier. "
                f"Delete {path.name} and rerun, or ensure bucket analyzers write "
                f"analyzer_store-native artifacts before load."
            )

    if schema != FOLDER_INDEX_SCHEMA:
        raise ValueError(f"Unexpected schema: {schema}")

    files: Dict[str, FileEntry] = {}

    # Real FolderIndex uses a mapping: { "<mod_id>": { ... } }
    files_raw: Mapping[str, Mapping[str, object]] = data.get("files", {})  # type: ignore[assignment]

    for mod_id, rec in files_raw.items():
        fid = rec.get("folder_id")
        if not fid:
            raise KeyError(f"Missing 'folder_id' in record for {mod_id}")

        files[mod_id] = FileEntry(
            id=str(fid),
            file=str(rec["file"]),
            name=str(rec["name"]),
            parse_status=str(rec.get("parse_status", "ok")),

            imports_all=_tuple_strs(rec.get("imports_all", ())),
            imports_internal=_tuple_strs(rec.get("imports_internal", ())),
            imports_runtime=_tuple_strs(rec.get("imports_runtime", ())),
            imports_runtime_internal=_tuple_strs(
                rec.get("imports_runtime_internal", ())
            ),

            loc=rec.get("loc"),  # type: ignore[arg-type]
            sloc=rec.get("sloc"),  # type: ignore[arg-type]
            comment_lines=rec.get("comment_lines"),  # type: ignore[arg-type]
            blank_lines=rec.get("blank_lines"),  # type: ignore[arg-type]
            comment_pct=rec.get("comment_pct"),  # type: ignore[arg-type]

            size_bytes=rec.get("size_bytes"),  # type: ignore[arg-type]
            mtime=rec.get("mtime"),  # type: ignore[arg-type]
            hash=rec.get("hash"),  # type: ignore[arg-type]
            import_style_counts=_mapping_or_empty(
                rec.get("import_style_counts", {})
            ),  # type: ignore[arg-type]

            symbol_internal=_tuple_strs(rec.get("symbol_internal", ())),
            imports_external=_tuple_strs(rec.get("imports_external", ())),
            language_facts=_mapping_or_empty(rec.get("language_facts", {})),

            error_snippet=rec.get("error_snippet"),  # type: ignore[arg-type]
            eligible=bool(rec.get("eligible", True)),
        )

    return FolderIndex(schema=data["schema"], meta=data.get("meta", {}), files=files)