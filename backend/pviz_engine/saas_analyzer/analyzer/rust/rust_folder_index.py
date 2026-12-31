# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

"""
FolderIndex — deterministic snapshot of a workspace's Rust files.

Following Java analyzer pattern:
  - Parallel parsing with ProcessPoolExecutor
  - Caches RustParsedFile objects for reuse in build_artifacts.py
  - Uses rustparser_cli for accurate parsing
  - Eliminates double-parsing bottleneck

Schema: FOLDER_INDEX_SCHEMA (analyzer_store.types)

Design mirrors analyzer/java:
  - Deterministic: stable sorting, deduped lists
  - Error tolerant: parse_status captures failures; facts may be partial
  - use_statements: from rustparser_cli
  - use_internal: recomputed from crate-qualified internal module indexes
  - IDs are *file ids* (repo-relative POSIX path) for FileEntry.id and FolderIndex.files keys
  - FileEntry.file remains repo-relative POSIX file path
  - Atomic writes through analyzer_store.io_utils.atomic_write_json

v1.1 CLI path fallback
----------------------
If cfg.rustparser_cli_path is missing/empty, build_folder_index() now checks:

  - PVIZ_RUSTPARSER_CLI
  - PVIZ_RUSTPARSER_CLI_PATH
  - RUSTPARSER_CLI

This keeps the bucket/config layer unchanged while allowing the parser binary to
be injected from the same shell that runs pviz_cli.py.
"""

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple
from concurrent.futures import ProcessPoolExecutor, as_completed
import time
import os
try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
    import tomli as tomllib  # type: ignore[no-redef]

from analyzer_store.types import FOLDER_INDEX_SCHEMA, FileEntry, FolderIndex
from analyzer_store.io_utils import iso_utc, blake2s_short, atomic_write_json, load_json_bytes, effective_cpu_count

# Canonical helpers (project)
from adapters.canonical import repo_rel, to_posix

# Single source of truth for Rust canonicalization/resolution
from analyzer.rust.rust_canonical import (
    normalize_rust_use_path,
    resolve_rust_use,
)

# Rust parsing
from analyzer.helper_resolution import RUST_HELPER, HelperResolution, record_executed, resolve_helper
from analyzer.rust.rust_parse import parse_rust_file
from analyzer.rust.rust_parse import RustParsedFile
from analyzer.language_registry import extensions_for

# PVIZ-055 (PASS-47): suffix membership comes from the canonical language
# registry (analyzer/language_registry.py), never a local literal.
_RUST_EXTS = extensions_for("rust")

# Diagnostics logging
try:
    from diagnostics.logging import log_event
except Exception:  # pragma: no cover
    def log_event(*_a, **_k):
        return


# ---------------------------------------------------------------------------
# DIAGNOSTIC ONLY prints
# ---------------------------------------------------------------------------

def _diag_enabled(cfg: object) -> bool:
    """
    Diagnostic print gate:
      - cfg.rust_diag == True, OR
      - env PVIZ_RUST_DIAG in {"1","true","yes","on"}
    """
    try:
        if bool(getattr(cfg, "rust_diag", False)):
            return True
    except Exception:
        pass
    v = os.getenv("PVIZ_RUST_DIAG", "").strip().lower()
    return v in ("1", "true", "yes", "on")


def _diag_print(cfg: object, name: str, **k) -> None:
    """
    DIAGNOSTIC ONLY prints.

    Intentionally does NOT go through log_event/structured logging so you can
    grep these easily and remove later.

    NOTE:
      Currently left ungated to match the active debugging version you provided.
      Restore the _diag_enabled(cfg) guard once Rust parser path wiring is stable.
    """
    # accuracy overhaul (trace component): the explicit switch keeps the stdout line; otherwise PVIZ_TRACE decides (diagnostics/logging.py)
    try:
        from diagnostics.logging import diag_print
    except ImportError:  # outside the engine process
        diag_print = None
    if diag_print is None:
        parts = " ".join(f"{kk}={k[kk]!r}" for kk in sorted(k.keys()))
        print(f"[RUST_DIAG] {name} {parts}".rstrip())
        return
    diag_print("RUST_DIAG", name, enabled=_diag_enabled(cfg), **k)


def _diag_sample_map(m: Mapping, *, max_items: int = 5) -> Dict[str, object]:
    """Best-effort map sampling for diagnostics."""
    out: Dict[str, object] = {
        "type": type(m).__name__,
        "size": None,
        "keys_sample": [],
        "value_type_sample": None,
        "ok": False,
    }
    try:
        out["size"] = len(m)  # type: ignore[arg-type]
        keys = list(m.keys())  # type: ignore[call-arg]
        out["keys_sample"] = [str(k) for k in keys[:max_items]]
        if keys:
            v0 = m[keys[0]]  # type: ignore[index]
            out["value_type_sample"] = type(v0).__name__
        out["ok"] = True
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _tuple_strs(value: object) -> Tuple[str, ...]:
    """
    Normalize a JSON-loaded sequence into tuple[str, ...].
    Tolerates older artifacts with missing/null/scalar fields.
    """
    if value is None:
        return tuple()

    if isinstance(value, str):
        s = value.strip()
        return (s,) if s else tuple()

    if isinstance(value, (list, tuple, set, frozenset)):
        out: List[str] = []
        for item in value:
            if item is None:
                continue
            s = str(item).strip()
            if s:
                out.append(s)
        return tuple(out)

    s = str(value).strip()
    return (s,) if s else tuple()


def _mapping_or_empty(value: object) -> Mapping[str, object]:
    if isinstance(value, dict):
        return value
    return {}

def _iter_rust_files(root: Path, *, include_tests: bool = True) -> List[Path]:
    """Deterministic, de-duped list of .rs files under root."""
    root = root.resolve()
    out: List[Path] = []
    try:
        for p in (q for ext in sorted(_RUST_EXTS) for q in root.rglob("*" + ext)):
            if not p.is_file():
                continue
            if not include_tests:
                s = to_posix(str(p))
                if "/test/" in s.lower() or "/tests/" in s.lower():
                    continue
            out.append(p.resolve())
    except Exception as _exc:
        swallowed("analyzer/rust/rust_folder_index:_iter_rust_files", _exc)
        pass
    return sorted(set(out), key=lambda p: to_posix(str(p)))


def _count_rust_metrics(text: str) -> Tuple[int, int, int, int, Optional[float]]:
    loc = 0
    sloc = 0
    comment_lines = 0
    blank_lines = 0
    in_block = False

    for raw in text.splitlines():
        loc += 1

        if not raw.strip():
            blank_lines += 1
            continue

        i = 0
        out_chars: List[str] = []
        saw_comment = False

        while i < len(raw):
            if in_block:
                saw_comment = True
                j = raw.find("*/", i)
                if j == -1:
                    i = len(raw)
                    break
                in_block = False
                i = j + 2
                continue

            if raw.startswith("/*", i):
                saw_comment = True
                in_block = True
                i += 2
                continue

            if raw.startswith("//", i):
                saw_comment = True
                break

            out_chars.append(raw[i])
            i += 1

        has_code = bool("".join(out_chars).strip())

        if has_code:
            sloc += 1
        elif saw_comment:
            comment_lines += 1

    comment_pct = (comment_lines / loc) if loc else None
    return loc, sloc, comment_lines, blank_lines, comment_pct


def _chunk_files(files: List[Path], max_workers: int) -> List[List[Path]]:
    """
    Chunking by count (simple + deterministic).
    NOTE: if you see imbalanced worker times, consider size-weighted chunking.
    """
    if not files or max_workers <= 1:
        return [files]

    # small chunks give better load balancing for "spawn CLI per file"
    # while staying deterministic.
    target_chunks = max_workers * 4
    chunk_size = max(1, len(files) // target_chunks)
    chunks: List[List[Path]] = []
    for i in range(0, len(files), chunk_size):
        chunk = files[i:i + chunk_size]
        if chunk:
            chunks.append(chunk)
    return chunks


def _parse_hash_to_int(hash_str: str) -> Optional[int]:
    """
    blake2s_short() may return decimal or hex depending on implementation.
    We accept both.
    """
    s = (hash_str or "").strip()
    if not s:
        return None
    try:
        return int(s)
    except Exception:
        pass

    # hex-like
    try:
        ss = s.lower()
        if ss.startswith("0x"):
            ss = ss[2:]
        return int(ss, 16)
    except Exception:
        return None


def _resolve_rustparser_cli(cfg: object) -> HelperResolution:
    """
    Resolve rustparser_cli once per build with the trusted resolver
    (PVIZ-105/106/107): cfg.rustparser_cli_path, then PVIZ_RUSTPARSER_BIN,
    then the legacy PVIZ_RUSTPARSER_CLI / PVIZ_RUSTPARSER_CLI_PATH /
    RUSTPARSER_CLI aliases, then the analyzer-relative build, then PATH only
    with PVIZ_HELPER_ALLOW_PATH=1. A set-but-unusable explicit value is
    unavailable and never falls through to another helper.

    Side effect: when an env var supplied the helper, cfg.rustparser_cli_path
    is updated best-effort so downstream diagnostics/builders see the same
    value.
    """
    res = resolve_helper(RUST_HELPER, getattr(cfg, "rustparser_cli_path", None))
    if res.available and res.source.startswith("env:"):
        try:
            setattr(cfg, "rustparser_cli_path", str(res.path))
        except Exception:
            pass
    return res


def _worker_cli_path(res: HelperResolution) -> Optional[str]:
    """The path handed to parse workers. For a rejected explicit value, pass
    the rejected path itself: the worker's RustParser then reports it
    unavailable instead of re-resolving to a different helper."""
    if res.available and res.path is not None:
        return str(res.path)
    if res.rejected is not None:
        return str(res.rejected)
    return None


@dataclass(frozen=True)
class _CargoTarget:
    """
    A Cargo compilation target with a concrete root source file.

    `crate_name` is the identifier used in Rust paths for that target. Target
    roots let module derivation support both conventional `src/lib.rs` layouts
    and packages that set `[lib].path = "lib.rs"` (or another nonstandard path).
    """
    root_file: Path
    crate_name: str
    kind: str  # "lib" | "bin" | "test" | "example" | "bench"


@dataclass(frozen=True)
class _CargoCrate:
    """
    Cargo package metadata needed to give scanned files a target-qualified Rust
    namespace. A package can expose more than one compilation target.
    """
    manifest_path: Path
    package_root: Path
    crate_name: str
    targets: Tuple[_CargoTarget, ...]


def _rust_crate_name(value: object) -> str:
    """
    Cargo package names commonly use hyphens while Rust import paths use
    underscores. Apply that normalization consistently.
    """
    raw = str(value or "").strip()
    return raw.replace("-", "_") if raw else ""


def _cargo_target_path(package_root: Path, value: object, default_rel: str) -> Path:
    """Resolve an explicit Cargo target path or a Cargo convention fallback."""
    raw = str(value or "").strip()
    rel = raw if raw else default_rel
    return (package_root / rel).resolve()


def _cargo_targets_for_package(
    *,
    package_root: Path,
    package: Mapping[str, object],
    data: Mapping[str, object],
) -> Tuple[_CargoTarget, ...]:
    """
    Discover concrete Cargo target roots for one package.

    The library target is preferred for files reachable from overlapping source
    directories because it is the reusable crate namespace. Exact target-root
    matches still win for binary/test/example roots.
    """
    package_crate_name = _rust_crate_name(package.get("name"))
    if not package_crate_name:
        return tuple()

    candidates: List[_CargoTarget] = []

    lib_cfg = data.get("lib")
    if isinstance(lib_cfg, Mapping):
        lib_name = _rust_crate_name(lib_cfg.get("name")) or package_crate_name
        lib_path = _cargo_target_path(package_root, lib_cfg.get("path"), "src/lib.rs")
        if lib_path.is_file():
            candidates.append(_CargoTarget(lib_path, lib_name, "lib"))
    else:
        default_lib = _cargo_target_path(package_root, None, "src/lib.rs")
        if default_lib.is_file():
            candidates.append(_CargoTarget(default_lib, package_crate_name, "lib"))

    # Cargo's default binary target exists even without [[bin]].
    default_main = _cargo_target_path(package_root, None, "src/main.rs")
    if default_main.is_file():
        candidates.append(_CargoTarget(default_main, package_crate_name, "bin"))

    # Automatically discovered binaries under src/bin/*.rs.
    src_bin = package_root / "src" / "bin"
    if src_bin.is_dir():
        for path in sorted((q for ext in _RUST_EXTS for q in src_bin.glob("*" + ext)), key=lambda p: to_posix(str(p))):
            if path.is_file():
                candidates.append(_CargoTarget(path.resolve(), _rust_crate_name(path.stem), "bin"))

    # Explicit package targets. Include common non-library target kinds because
    # files passed through a bucket can include tests/examples independently of
    # cfg.include_tests.
    for kind, default_dir in (
        ("bin", "src"),
        ("test", "tests"),
        ("example", "examples"),
        ("bench", "benches"),
    ):
        raw_targets = data.get(kind)
        if not isinstance(raw_targets, list):
            continue
        for raw_target in raw_targets:
            if not isinstance(raw_target, Mapping):
                continue
            target_name = _rust_crate_name(raw_target.get("name")) or package_crate_name
            default_rel = (
                "src/main.rs"
                if kind == "bin"
                else f"{default_dir}/{target_name}.rs"
            )
            target_path = _cargo_target_path(package_root, raw_target.get("path"), default_rel)
            if target_path.is_file():
                candidates.append(_CargoTarget(target_path, target_name, kind))

    # Stable de-duplication: one root file can appear through both default and
    # explicit discovery. Prefer library metadata, then lexical order.
    kind_rank = {"lib": 0, "bin": 1, "test": 2, "example": 3, "bench": 4}
    by_root: Dict[Path, _CargoTarget] = {}
    for target in sorted(
        candidates,
        key=lambda t: (kind_rank.get(t.kind, 99), to_posix(str(t.root_file)), t.crate_name),
    ):
        by_root.setdefault(target.root_file, target)

    return tuple(
        sorted(
            by_root.values(),
            key=lambda t: (
                kind_rank.get(t.kind, 99),
                to_posix(str(t.root_file)),
                t.crate_name,
            ),
        )
    )


def _cargo_crates_under(root: Path) -> List[_CargoCrate]:
    """
    Discover Cargo packages and their concrete target roots without invoking
    Cargo. A workspace manifest without [package] is not itself a crate.
    """
    crates: List[_CargoCrate] = []

    try:
        manifests = sorted(root.rglob("Cargo.toml"), key=lambda p: to_posix(str(p)))
    except Exception as _exc:
        swallowed("analyzer/rust/rust_folder_index:_cargo_crates_under", _exc)
        manifests = []

    for manifest in manifests:
        try:
            if "target" in manifest.parts:
                continue

            data_raw = tomllib.loads(manifest.read_text(encoding="utf-8"))
            if not isinstance(data_raw, dict):
                continue
            package = data_raw.get("package")
            if not isinstance(package, Mapping):
                continue

            package_root = manifest.parent.resolve()
            crate_name = _rust_crate_name(package.get("name"))
            if not crate_name:
                continue

            targets = _cargo_targets_for_package(
                package_root=package_root,
                package=package,
                data=data_raw,
            )
            crates.append(
                _CargoCrate(
                    manifest_path=manifest.resolve(),
                    package_root=package_root,
                    crate_name=crate_name,
                    targets=targets,
                )
            )
        except Exception as _exc:
            swallowed("analyzer/rust/rust_folder_index:_cargo_crates_under", _exc)
            continue

    # Nearest package wins when package roots nest.
    crates.sort(key=lambda item: (-len(item.package_root.parts), to_posix(str(item.manifest_path))))
    return crates


def _crate_context_by_file(
    *,
    file_ids: Iterable[str],
    repo_root: Path,
    cargo_crates: Sequence[_CargoCrate],
) -> Tuple[Dict[str, str], Dict[str, Path]]:
    """
    Map files to a Cargo target crate name and its concrete root source file.

    A package may have a root outside `src/`, so the second mapping is a target
    *file*, not merely a package directory. Files with no known Cargo target
    remain unindexed rather than being assigned a potentially false module path.
    """
    crate_name_by_file: Dict[str, str] = {}
    target_root_by_file: Dict[str, Path] = {}
    kind_rank = {"lib": 0, "bin": 1, "test": 2, "example": 3, "bench": 4}

    for fid in file_ids:
        fidp = to_posix(str(fid or "").strip())
        if not fidp:
            continue

        try:
            abs_file = (repo_root / fidp).resolve()
        except Exception:
            abs_file = repo_root / fidp

        selected_package: Optional[_CargoCrate] = None
        for candidate in cargo_crates:
            try:
                abs_file.relative_to(candidate.package_root)
                selected_package = candidate
                break
            except Exception:
                continue

        if selected_package is None:
            continue

        target_matches: List[Tuple[Tuple[int, int, int, str], _CargoTarget]] = []
        for target in selected_package.targets:
            source_root = target.root_file.parent
            try:
                abs_file.relative_to(source_root)
            except Exception:
                continue

            exact_root = abs_file == target.root_file
            rank = (
                0 if exact_root else 1,
                -len(source_root.parts),
                kind_rank.get(target.kind, 99),
                to_posix(str(target.root_file)),
            )
            target_matches.append((rank, target))

        if not target_matches:
            continue

        _, selected_target = min(target_matches, key=lambda item: item[0])
        crate_name_by_file[fidp] = selected_target.crate_name
        target_root_by_file[fidp] = selected_target.root_file

    return crate_name_by_file, target_root_by_file


def _qualified_module_from_file(
    *,
    file_id: str,
    repo_root: Path,
    crate_name: str,
    target_root: Path,
) -> Optional[str]:
    """
    Derive a crate-qualified module from a Cargo target root.

    This supports standard roots such as `src/lib.rs` and explicit roots such
    as `[lib] path = "lib.rs"` without assuming any `src/` path component.
    """
    fid = to_posix(str(file_id or "").strip())
    crate = str(crate_name or "").strip()
    if not fid or not crate:
        return None

    try:
        abs_file = (repo_root / fid).resolve()
        root_file = target_root.resolve()
        rel = abs_file.relative_to(root_file.parent)
    except Exception:
        return None

    if abs_file == root_file:
        return crate
    if rel.suffix not in _RUST_EXTS:
        return None

    parts = list(rel.parts)
    if not parts:
        return None

    leaf = parts.pop()
    modules = [str(part) for part in parts]
    if leaf == "mod.rs":
        pass
    else:
        modules.append(Path(leaf).stem)

    if not modules:
        # A non-target root `mod.rs` directly under the target directory is
        # unusual; avoid treating it as a second crate root.
        return None

    return "::".join([crate, *modules])



def _normalize_use_with_context(use_path: str, module_path: Optional[str]) -> str:
    """
    Preserve raw relative Rust import forms for importer-context resolution.

    `super::` and `self::` can occur inside inline modules whose lexical scope is
    not represented by the file-level module path. Rewriting them here creates
    false file dependencies. The resolver therefore only removes an optional
    leading absolute qualifier and defers relative forms conservatively.
    """
    s = (use_path or "").strip()
    if not s:
        return ""

    if s.startswith("::"):
        return s.lstrip(":")

    while ":::" in s:
        s = s.replace(":::", "::")

    return s


def _parse_files_batch(
    repo_root_str: str,
    paths: List[Path],
    max_bytes: Optional[int],
    cli_path: Optional[str],
) -> Dict[str, Tuple[RustParsedFile, int, int, int, int, Optional[float], int, str, str]]:
    """
    Worker function: Parse a batch of Rust files.

    Returns dict of:
      file_id (repo-relative posix) ->
      (parsed_file, loc, sloc, comment_lines, blank_lines, comment_pct,
       size_bytes, mtime_iso, hash_str)
    """
    repo_root = Path(repo_root_str)
    results: Dict[str, Tuple[RustParsedFile, int, int, int, int, Optional[float], int, str, str]] = {}

    for path in paths:
        try:
            rel_file = repo_rel(path, repo_root)
            file_id = to_posix(rel_file)

            # Read file for metadata
            data = path.read_bytes()
            short_hash = blake2s_short(data)
            size_bytes = len(data)

            try:
                mtime_iso = iso_utc(path.stat().st_mtime)
            except Exception as _exc:
                swallowed("analyzer/rust/rust_folder_index:_parse_files_batch", _exc)
                mtime_iso = ""

            # Check size eligibility
            if isinstance(max_bytes, int) and max_bytes > 0 and size_bytes > max_bytes:
                pf = RustParsedFile(
                    file_path=path,
                    ok=False,
                    parse_status="file_too_large",
                    error=f"file_too_large:{size_bytes}",
                )
                results[file_id] = (pf, 0, 0, 0, 0, None, size_bytes, mtime_iso, str(short_hash))
                continue

            # Decode text (for loc/sloc only)
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = data.decode("latin-1", errors="replace")

            loc, sloc, comment_lines, blank_lines, comment_pct = _count_rust_metrics(text)

            pf = parse_rust_file(
                path, cli_path=Path(cli_path) if cli_path else None, repo_root=repo_root,
            )

            results[file_id] = (
                pf,
                loc,
                sloc,
                comment_lines,
                blank_lines,
                comment_pct,
                size_bytes,
                mtime_iso,
                str(short_hash),
            )

        except Exception as e:
            swallowed("analyzer/rust/rust_folder_index:_parse_files_batch", e)
            try:
                rel_file = repo_rel(path, repo_root)
                file_id = to_posix(rel_file)
            except Exception:
                file_id = to_posix(str(path))

            pf = RustParsedFile(
                file_path=path,
                ok=False,
                parse_status="error",
                error=f"{type(e).__name__}:{str(e)[:100]}",
            )
            results[file_id] = (pf, 0, 0, 0, 0, None, 0, "", "")

    return results


def _build_module_indexes(
    *,
    file_ids: List[str],
    repo_root: Path,
    crate_name_by_file: Mapping[str, str],
    target_root_by_file: Mapping[str, Path],
) -> Tuple[Dict[str, str], Dict[str, Set[str]], Dict[str, str]]:
    """
    Build crate-qualified indexes:

      - module_to_file: `crate_name::module` -> file ID
      - crate_to_files: real Rust crate name -> file IDs
      - file_to_module: file ID -> crate-qualified module

    This deliberately does not use parser-provided `crate::...` paths as global
    keys, because every package root would otherwise collide under literal
    `crate`.
    """
    module_to_file: Dict[str, str] = {}
    crate_to_files: Dict[str, Set[str]] = {}
    file_to_module: Dict[str, str] = {}

    for fid_raw in file_ids:
        fid = to_posix(str(fid_raw or "").strip())
        if not fid:
            continue

        crate_name = str(crate_name_by_file.get(fid, "") or "").strip()
        target_root = target_root_by_file.get(fid)
        if not crate_name or target_root is None:
            continue
        module_path = _qualified_module_from_file(
            file_id=fid,
            repo_root=repo_root,
            crate_name=crate_name,
            target_root=target_root,
        )
        if not module_path:
            continue

        # A duplicate canonical module path is ambiguous. Keep the deterministic
        # first file rather than inventing a relationship.
        module_to_file.setdefault(module_path, fid)
        crate_to_files.setdefault(crate_name, set()).add(fid)
        file_to_module[fid] = module_path

    return module_to_file, crate_to_files, file_to_module

def _build_mod_decl_internal_edges(
    *,
    file_ids: List[str],
    parsed_by_id: Mapping[str, RustParsedFile],
    module_to_file: Mapping[str, str],
    file_to_module: Mapping[str, str],
) -> Dict[str, Tuple[str, ...]]:
    """
    Turn `mod foo;` declarations into additional internal edges.

    Without a compiler, best-effort:
      - Use current file's module_path (or derive fallback)
      - If declaration is inline (mod foo { ... }), do nothing
      - For "mod foo;" => edge to module "<current_module>::foo" if present in module_to_file
    """
    out: Dict[str, Tuple[str, ...]] = {}

    for fid in file_ids:
        pf = parsed_by_id.get(fid)
        if pf is None:
            out[fid] = ()
            continue

        mod_path = str(file_to_module.get(fid, "") or "").strip() or None

        decls = getattr(pf, "mod_declarations", None) or []
        edges: Set[str] = set()

        for d in decls:
            try:
                # skip inline mods: they live inside this file
                if bool(getattr(d, "is_inline", False)):
                    continue
                name = getattr(d, "name", None)
                if not isinstance(name, str) or not name.strip():
                    continue
                if not mod_path:
                    continue
                target_mod = f"{mod_path}::{name.strip()}"
                target_fid = module_to_file.get(target_mod)
                if target_fid:
                    edges.add(to_posix(target_fid))
            except Exception as _exc:
                swallowed("analyzer/rust/rust_folder_index:_build_mod_decl_internal_edges", _exc)
                continue

        out[fid] = tuple(sorted(edges))

    return out


# ---------------------------------------------------------------------------
# Public API (following Java pattern)
# ---------------------------------------------------------------------------

def build_folder_index(
    root: Path,
    cfg,
    files: Optional[Sequence[Path]] = None,
    *,
    parsed_cache: Optional[Dict[str, RustParsedFile]] = None,
) -> Tuple[FolderIndex, Dict[str, RustParsedFile]]:
    """
    Build FolderIndex for Rust with parallel parsing and caching.

    Args:
        root: Repository root path
        cfg: Configuration object
        files: Optional pre-filtered file list for bucket mode
        parsed_cache: Optional pre-parsed files (for avoiding re-parsing)

    Returns:
        (FolderIndex, parsed_cache_dict)

    The returned parsed_cache can be passed to build_nodefacts_from_folder_index()
    to avoid re-parsing files.

    Config options:
        cfg.max_file_bytes: Size limit for files
        cfg.max_workers: Parallelization (default: cpu_count)
        cfg.rustparser_cli_path: Path to rustparser_cli binary
        cfg.include_tests: include tests/ directories (default True)
        cfg.rust_diag: enable _diag_print (default False)
        cfg.rust_include_mod_decl_edges_internal: include `mod foo;` edges as internal (default True)
    """
    t_start = time.perf_counter()
    log_event("RUST_FOLDER_INDEX:build_enter", root=str(root))

    root = Path(root).resolve()

    # publish repo_root for downstream cache lookups (abs keys in build_artifacts edges path)
    try:
        setattr(cfg, "repo_root", str(root))
    except Exception:
        pass

    _diag_print(
        cfg,
        "build_enter",
        root=str(root),
        cfg_type=type(cfg).__name__,
        has_parsed_cache=bool(parsed_cache),
        parsed_cache_len=(len(parsed_cache) if isinstance(parsed_cache, dict) else None),
        include_tests=bool(getattr(cfg, "include_tests", True)),
    )

    # Determine file list based on mode
    if files is None:
        rust_files = _iter_rust_files(root, include_tests=getattr(cfg, "include_tests", True))
        log_event("RUST_FOLDER_INDEX:iter_files_end", root=str(root), count=len(rust_files), mode="full_repo")
        _diag_print(cfg, "iter_files_end", mode="full_repo", count=len(rust_files))
        if rust_files:
            _diag_print(cfg, "iter_files_sample", first=str(rust_files[0]), last=str(rust_files[-1]))
    else:
        rust_files_filtered: List[Path] = []
        skipped_outside = 0
        skipped_non_rust = 0

        for p in files:
            try:
                ap = p.resolve()
            except Exception:
                continue
            if not ap.exists() or not ap.is_file():
                continue
            if ap.suffix.lower() not in _RUST_EXTS:
                skipped_non_rust += 1
                continue
            try:
                ap.relative_to(root)
                rust_files_filtered.append(ap)
            except Exception:
                skipped_outside += 1

        rust_files = sorted(set(rust_files_filtered), key=lambda p: to_posix(str(p)))
        log_event(
            "RUST_FOLDER_INDEX:iter_files_end",
            root=str(root),
            count=len(rust_files),
            mode="bucket",
            skipped_outside=skipped_outside,
            skipped_non_rust=skipped_non_rust,
        )
        _diag_print(
            cfg,
            "iter_files_end",
            mode="bucket",
            count=len(rust_files),
            skipped_outside=skipped_outside,
            skipped_non_rust=skipped_non_rust,
        )
        if rust_files:
            _diag_print(cfg, "iter_files_sample", first=str(rust_files[0]), last=str(rust_files[-1]))

    mb = getattr(cfg, "max_file_bytes", None)
    if not isinstance(mb, int) or mb <= 0:
        mb = getattr(cfg, "max_bytes_per_file", None)
    max_bytes = mb if isinstance(mb, int) and mb > 0 else None

    cli_resolution = _resolve_rustparser_cli(cfg)
    cli_path = _worker_cli_path(cli_resolution)

    _diag_print(
        cfg,
        "config",
        max_bytes=max_bytes,
        cli_path=str(cli_path) if cli_path else None,
        cli_exists=(Path(str(cli_path)).exists() if cli_path else False),
        cli_source=cli_resolution.source,
        cli_available=cli_resolution.available,
        env_pviz_rustparser_cli=os.getenv("PVIZ_RUSTPARSER_CLI", ""),
        env_pviz_rustparser_cli_path=os.getenv("PVIZ_RUSTPARSER_CLI_PATH", ""),
        env_rustparser_cli=os.getenv("RUSTPARSER_CLI", ""),
        cfg_max_workers=getattr(cfg, "max_workers", None),
    )

    # ---------------------------------------------------------------------------
    # PARALLEL PARSING (or use provided cache)
    # ---------------------------------------------------------------------------
    parsed_by_id: Dict[str, RustParsedFile] = {}
    file_metadata: Dict[str, Tuple[int, int, int, int, Optional[float], int, str, str]] = {}

    if parsed_cache:
        log_event("RUST_FOLDER_INDEX:using_cache", files=len(parsed_cache))
        _diag_print(cfg, "using_cache", **_diag_sample_map(parsed_cache))

        for path in rust_files:
            rel_file = repo_rel(path, root)
            file_id = to_posix(rel_file)

            # accept multiple key shapes (new + legacy) without breaking determinism
            cached: Optional[RustParsedFile] = None
            try:
                if file_id in parsed_cache:
                    cached = parsed_cache[file_id]
                elif rel_file in parsed_cache:
                    cached = parsed_cache[rel_file]
                else:
                    abs_key = str(path.resolve())
                    if abs_key in parsed_cache:
                        cached = parsed_cache[abs_key]
            except Exception:
                cached = None

            if cached is not None:
                parsed_by_id[file_id] = cached
                # Still need metadata
                try:
                    data = path.read_bytes()
                    size_bytes = len(data)
                    mtime_iso = iso_utc(path.stat().st_mtime)
                    short_hash = blake2s_short(data)
                    text = data.decode("utf-8", errors="replace")
                    loc, sloc, comment_lines, blank_lines, comment_pct = _count_rust_metrics(text)
                    file_metadata[file_id] = (
                        loc,
                        sloc,
                        comment_lines,
                        blank_lines,
                        comment_pct,
                        size_bytes,
                        mtime_iso,
                        str(short_hash),
                    )
                except Exception as _exc:
                    swallowed("analyzer/rust/rust_folder_index:build_folder_index", _exc)
                    file_metadata[file_id] = (0, 0, 0, 0, None, 0, "", "")

        _diag_print(cfg, "using_cache_done", parsed=len(parsed_by_id), metadata=len(file_metadata))

    else:
        cpu_count = effective_cpu_count()  # fork patch 0017: the container's CPUs, not the host's
        cfg_mw = getattr(cfg, "max_workers", None)

        if isinstance(cfg_mw, int) and cfg_mw > 0:
            max_workers = cfg_mw
        else:
            max_workers = cpu_count

        max_workers = min(max(1, max_workers), max(1, len(rust_files)))

        _diag_print(cfg, "parse_plan", cpu_count=cpu_count, max_workers=max_workers, files=len(rust_files))

        if max_workers <= 1 or len(rust_files) < 10:
            log_event("RUST_FOLDER_INDEX:parse_serial", files=len(rust_files))
            t_parse = time.perf_counter()

            batch_results = _parse_files_batch(
                str(root),
                rust_files,
                max_bytes,
                str(cli_path) if cli_path else None,
            )
            for file_id, (
                pf,
                loc,
                sloc,
                comment_lines,
                blank_lines,
                comment_pct,
                size,
                mtime,
                hash_str,
            ) in batch_results.items():
                parsed_by_id[file_id] = pf
                file_metadata[file_id] = (
                    loc,
                    sloc,
                    comment_lines,
                    blank_lines,
                    comment_pct,
                    size,
                    mtime,
                    hash_str,
                )

            log_event(
                "RUST_FOLDER_INDEX:parse_serial_done",
                files=len(rust_files),
                ms=int((time.perf_counter() - t_parse) * 1000),
            )

            ok = sum(1 for pf in parsed_by_id.values() if getattr(pf, "ok", False))
            err = len(parsed_by_id) - ok
            _diag_print(
                cfg,
                "parse_serial_done",
                ms=int((time.perf_counter() - t_parse) * 1000),
                parsed=len(parsed_by_id),
                ok=ok,
                err=err,
            )

        else:
            log_event("RUST_FOLDER_INDEX:parse_parallel", files=len(rust_files), workers=max_workers)
            t_parse = time.perf_counter()

            chunks = _chunk_files(rust_files, max_workers)
            _diag_print(cfg, "parse_parallel_begin", chunks=len(chunks), workers=max_workers)

            with ProcessPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(
                        _parse_files_batch,
                        str(root),
                        chunk,
                        max_bytes,
                        str(cli_path) if cli_path else None,
                    ): idx
                    for idx, chunk in enumerate(chunks)
                }

                completed = 0
                for future in as_completed(futures):
                    batch_idx = futures[future]
                    try:
                        batch_results = future.result()
                        for file_id, (
                            pf,
                            loc,
                            sloc,
                            comment_lines,
                            blank_lines,
                            comment_pct,
                            size,
                            mtime,
                            hash_str,
                        ) in batch_results.items():
                            parsed_by_id[file_id] = pf
                            file_metadata[file_id] = (
                                loc,
                                sloc,
                                comment_lines,
                                blank_lines,
                                comment_pct,
                                size,
                                mtime,
                                hash_str,
                            )
                        completed += len(batch_results)

                        log_event(
                            "RUST_FOLDER_INDEX:batch_done",
                            batch=batch_idx,
                            batch_size=len(chunks[batch_idx]),
                            completed=completed,
                            total=len(rust_files),
                        )
                        _diag_print(
                            cfg,
                            "batch_done",
                            batch=batch_idx,
                            batch_size=len(chunks[batch_idx]),
                            completed=completed,
                            total=len(rust_files),
                        )
                    except Exception as e:
                        log_event(
                            "RUST_FOLDER_INDEX:batch_error",
                            batch=batch_idx,
                            error=f"{type(e).__name__}:{str(e)[:100]}",
                        )
                        _diag_print(cfg, "batch_error", batch=batch_idx, exc_type=type(e).__name__, exc=str(e)[:300])

            log_event(
                "RUST_FOLDER_INDEX:parse_parallel_done",
                files=len(rust_files),
                parsed=len(parsed_by_id),
                ms=int((time.perf_counter() - t_parse) * 1000),
            )

            ok = sum(1 for pf in parsed_by_id.values() if getattr(pf, "ok", False))
            err = len(parsed_by_id) - ok
            _diag_print(
                cfg,
                "parse_parallel_done",
                ms=int((time.perf_counter() - t_parse) * 1000),
                parsed=len(parsed_by_id),
                ok=ok,
                err=err,
                metadata=len(file_metadata),
            )

    # Engine status reports the helper the workers actually ran (the shared
    # resolution handed to them), once it produced at least one ok parse.
    if (
        not parsed_cache
        and cli_resolution.available
        and any(getattr(pf, "ok", False) for pf in parsed_by_id.values())
    ):
        record_executed(cli_resolution)

    # P86-RES-1 (PASS-86): the parallel parse fills parsed_by_id in as_completed
    # (worker timing) order, and the published rust_parse_cache keeps that order,
    # which downstream builders iterate (e.g. Rust method-ownership records).
    # Re-key it in discovery order -- the order the serial path already produces --
    # so artifact order never depends on worker scheduling.
    _discovery_rank = {to_posix(repo_rel(path, root)): i for i, path in enumerate(rust_files)}
    parsed_by_id = dict(
        sorted(parsed_by_id.items(), key=lambda kv: (_discovery_rank.get(kv[0], len(_discovery_rank)), kv[0]))
    )

    # ---------------------------------------------------------------------------
    # DISCOVER CARGO CRATE CONTEXT
    # ---------------------------------------------------------------------------
    discovered_file_ids = [
        to_posix(repo_rel(path, root))
        for path in rust_files
    ]
    cargo_crates = _cargo_crates_under(root)
    crate_name_by_file, target_root_by_file = _crate_context_by_file(
        file_ids=discovered_file_ids,
        repo_root=root,
        cargo_crates=cargo_crates,
    )

    _diag_print(
        cfg,
        "cargo_crates_discovered",
        packages=len(cargo_crates),
        targets=sum(len(c.targets) for c in cargo_crates),
        crate_names=sorted({c.crate_name for c in cargo_crates})[:10],
        target_roots_sample=[
            f"{t.crate_name}:{to_posix(str(t.root_file.relative_to(root)))}"
            for c in cargo_crates
            for t in c.targets[:2]
        ][:10],
    )

    # ---------------------------------------------------------------------------
    # BUILD CANONICAL MODULE INDEXES BEFORE FILE ENTRIES
    # ---------------------------------------------------------------------------
    # `file_to_module` is the single authoritative derived identity for both
    # persisted FileEntry metadata and source-local (`crate::...`) resolution.
    # Building it before entries avoids recomputing a second path that can drift
    # from the resolver context.
    file_ids_sorted = sorted(set(discovered_file_ids), key=lambda s: to_posix(s))
    module_to_file, crate_to_files, file_to_module = _build_module_indexes(
        file_ids=file_ids_sorted,
        repo_root=root,
        crate_name_by_file=crate_name_by_file,
        target_root_by_file=target_root_by_file,
    )

    # ---------------------------------------------------------------------------
    # BUILD FILE ENTRIES
    # ---------------------------------------------------------------------------
    files_map: Dict[str, FileEntry] = {}
    parse_issues: List[str] = []
    file_ids: List[str] = []

    if len(parsed_by_id) < len(rust_files):
        _diag_print(cfg, "parsed_mismatch", rust_files=len(rust_files), parsed=len(parsed_by_id))

    for path in rust_files:
        rel_file = repo_rel(path, root)
        file_id = to_posix(rel_file)
        file_ids.append(file_id)

        pf = parsed_by_id.get(file_id)
        if not pf:
            pf = RustParsedFile(
                file_path=path,
                ok=False,
                parse_status="missing_from_parsed_cache",
                error="missing_from_parsed_cache",
            )
            parsed_by_id[file_id] = pf

        metadata = file_metadata.get(file_id, (0, 0, 0, 0, None, 0, "", ""))
        loc, sloc, comment_lines, blank_lines, comment_pct, size_bytes, mtime_iso, hash_str = metadata

        # preserve original behavior, but ensure failures can't silently be "ok"
        parse_status = getattr(pf, "parse_status", None) or "ok"
        if (parse_status == "ok") and (not bool(getattr(pf, "ok", False))) and (getattr(pf, "error", None) or ""):
            parse_status = "error"

        err_snip = pf.error

        if not getattr(pf, "ok", False):
            parse_issues.append(f"{file_id}: {err_snip or 'parse_error'}")

        # Extract source-level use statements. Keep one record per lexical
        # module scope: identical path strings can resolve differently when they
        # originate inside different inline modules in the same file.
        use_records: List[Dict[str, object]] = []
        seen_use_records: Set[Tuple[str, Tuple[str, ...], bool]] = set()

        for use_stmt in (getattr(pf, "use_statements", None) or ()):
            raw_path = getattr(use_stmt, "path", "") or ""
            raw_path = _normalize_use_with_context(raw_path, None)

            spec = normalize_rust_use_path(
                raw_path,
                is_glob=bool(getattr(use_stmt, "is_glob", False)),
                is_pub=bool(getattr(use_stmt, "is_pub", False)),
            )
            if not spec:
                continue

            raw_scope = getattr(use_stmt, "lexical_module_path", ()) or ()
            if isinstance(raw_scope, str):
                lexical_scope = tuple(
                    part.strip()
                    for part in raw_scope.split("::")
                    if part and part.strip()
                )
            elif isinstance(raw_scope, (list, tuple)):
                lexical_scope = tuple(
                    str(part).strip()
                    for part in raw_scope
                    if str(part).strip()
                )
            else:
                lexical_scope = ()

            lexical_scope_known = bool(
                getattr(use_stmt, "lexical_scope_known", False)
            )
            dedupe_key = (spec, lexical_scope, lexical_scope_known)
            if dedupe_key in seen_use_records:
                continue
            seen_use_records.add(dedupe_key)

            use_records.append({
                "spec": spec,
                "alias": getattr(use_stmt, "alias", None),
                "is_glob": bool(getattr(use_stmt, "is_glob", False)),
                "is_pub": bool(getattr(use_stmt, "is_pub", False)),
                "lexical_module_path": list(lexical_scope),
                "lexical_scope_known": lexical_scope_known,
            })

        # Compatibility: imports_all remains a stable file-level set. The
        # use_records field below remains authoritative for context-aware
        # resolution.
        imports_all = tuple(sorted({
            str(record["spec"])
            for record in use_records
        }))

        eligible = True
        if isinstance(max_bytes, int) and max_bytes > 0 and size_bytes > max_bytes:
            eligible = False

        name = Path(file_id).name
        hash_int = _parse_hash_to_int(hash_str)
        crate_name = str(crate_name_by_file.get(file_id, "") or "").strip() or None
        # Use the same Cargo-derived map that drives resolution. Do not derive a
        # second module path here: persisted metadata and resolver context must
        # remain in the same module-id space.
        canonical_module_path = file_to_module.get(file_id)

        entry = FileEntry(
            id=file_id,
            file=file_id,  # keep posix-normalized
            name=name,
            parse_status=parse_status,
            imports_all=imports_all,
            imports_internal=tuple(),  # recomputed later
            imports_runtime=tuple(),
            imports_runtime_internal=tuple(),
            loc=loc if loc else None,
            sloc=sloc if sloc else None,
            comment_lines=comment_lines if comment_lines else None,
            blank_lines=blank_lines if blank_lines else None,
            comment_pct=comment_pct,
            size_bytes=size_bytes if size_bytes else None,
            mtime=mtime_iso if mtime_iso else None,
            hash=hash_int,
            import_style_counts={},
            symbol_internal=tuple(),
            imports_external=tuple(),  # computed after resolution below
            language_facts={
                "rust": {
                    "use_statements": list(imports_all),
                    # Per-use lexical scope is needed to distinguish same-text
                    # self:: / super:: imports emitted from different inline
                    # modules within one file.
                    "use_records": use_records,
                    "module_path": canonical_module_path,
                    "crate_name": crate_name,
                    "parser_module_path": getattr(pf, "module_path", None),
                    "mod_declarations": [
                        {
                            "name": getattr(d, "name", None),
                            "is_inline": bool(getattr(d, "is_inline", False)),
                        }
                        for d in (getattr(pf, "mod_declarations", None) or [])
                    ],
                }
            },
            error_snippet=err_snip,
            eligible=eligible,
        )
        # IMPORTANT: FolderIndex.files keys are file_id (posix repo-rel)
        files_map[file_id] = entry

    with_uses = sum(1 for fe in files_map.values() if fe.imports_all)
    lexical_scope_known_use_records = 0
    for fe in files_map.values():
        language_facts = getattr(fe, "language_facts", {}) or {}
        if not isinstance(language_facts, dict):
            continue
        rust_facts = language_facts.get("rust", {})
        if not isinstance(rust_facts, dict):
            continue
        for record in rust_facts.get("use_records", []) or []:
            if isinstance(record, dict) and bool(
                record.get("lexical_scope_known", False)
            ):
                lexical_scope_known_use_records += 1
    entries_without_module_context = [
        fid
        for fid in file_ids_sorted
        if fid not in file_to_module
    ]
    _diag_print(
        cfg,
        "file_entries_built",
        entries=len(files_map),
        with_uses=with_uses,
        parse_issues=len(parse_issues),
        module_context_missing=len(entries_without_module_context),
        module_context_missing_sample=entries_without_module_context[:5],
        lexical_scope_known_use_records=lexical_scope_known_use_records,
    )

    # ---------------------------------------------------------------------------
    # PUBLISH PREBUILT MODULE INDEXES
    # ---------------------------------------------------------------------------
    # These indexes were built before FileEntry construction so that
    # FileEntry.language_facts.rust.module_path and resolver context share the
    # exact same canonical mapping.
    #
    # Publish maps for downstream builders (edges external resolution; module-id-space helpers)
    try:
        setattr(cfg, "rust_module_to_file", dict(module_to_file))
        setattr(cfg, "rust_crate_to_files", {k: tuple(sorted(v)) for k, v in crate_to_files.items()})
    except Exception:
        pass

    _diag_print(
        cfg,
        "module_indexes_built",
        module_index=len(module_to_file),
        crate_index=len(crate_to_files),
    )
    if module_to_file:
        items = list(module_to_file.items())[:5]
        _diag_print(cfg, "module_index_sample", sample=[f"{k} -> {v}" for (k, v) in items])
    if crate_to_files:
        ck = next(iter(crate_to_files.keys()))
        _diag_print(cfg, "crate_index_sample", crate=str(ck), file_count=len(crate_to_files.get(ck) or set()))

    # Additional internal edges from `mod foo;` (configurable, default True)
    mod_decl_edges_by_file: Dict[str, Tuple[str, ...]] = {}
    if bool(getattr(cfg, "rust_include_mod_decl_edges_internal", True)):
        mod_decl_edges_by_file = _build_mod_decl_internal_edges(
            file_ids=file_ids_sorted,
            parsed_by_id=parsed_by_id,
            module_to_file=module_to_file,
            file_to_module=file_to_module,
        )
    else:
        mod_decl_edges_by_file = {fid: () for fid in file_ids_sorted}

    # ---------------------------------------------------------------------------
    # RESOLVE USE_INTERNAL
    # ---------------------------------------------------------------------------
    files2: Dict[str, FileEntry] = {}
    internal_edge_count = 0

    # Resolution diagnostics
    resolved_internal_specs_total = 0
    resolved_internal_files_total = 0
    rr_reason_counts: Dict[str, int] = {}

    for fid, fe in files_map.items():
        mapped: List[str] = []
        external_specs: List[str] = []
        resolved_uses: List[Dict[str, object]] = []

        # These values are derived from Cargo/package context and file paths, not
        # from the parser's best-effort module_path. They are authoritative for
        # resolving source-level `crate::...` imports in multi-crate workspaces.
        importer_module = file_to_module.get(fid)
        importer_crate = crate_name_by_file.get(fid)

        existing_language_facts = getattr(fe, "language_facts", {}) or {}
        existing_rust_facts = (
            existing_language_facts.get("rust", {})
            if isinstance(existing_language_facts, dict)
            else {}
        )
        raw_use_records = (
            existing_rust_facts.get("use_records", [])
            if isinstance(existing_rust_facts, dict)
            else []
        )

        # Artifacts created by older CLI binaries only carry imports_all.
        # Preserve their previous conservative behavior: no lexical scope.
        if not isinstance(raw_use_records, list) or not raw_use_records:
            raw_use_records = [
                {
                    "spec": spec,
                    "lexical_module_path": [],
                    "lexical_scope_known": False,
                }
                for spec in (fe.imports_all or ())
            ]

        for use_record in raw_use_records:
            if not isinstance(use_record, dict):
                continue

            spec_s = str(use_record.get("spec", "") or "").strip()
            if not spec_s:
                continue

            raw_scope = use_record.get("lexical_module_path", [])
            if isinstance(raw_scope, str):
                lexical_scope = tuple(
                    part.strip()
                    for part in raw_scope.split("::")
                    if part and part.strip()
                )
            elif isinstance(raw_scope, (list, tuple)):
                lexical_scope = tuple(
                    str(part).strip()
                    for part in raw_scope
                    if str(part).strip()
                )
            else:
                lexical_scope = ()

            lexical_scope_known = bool(
                use_record.get("lexical_scope_known", False)
            )

            resolved_internal_specs_total += 1
            rr_list = resolve_rust_use(
                spec_s,
                module_to_file=module_to_file,
                crate_to_files=crate_to_files,
                importer_module=importer_module,
                importer_crate=importer_crate,
                lexical_module_path=lexical_scope,
                lexical_scope_known=lexical_scope_known,
            )

            resolved_any_internal = False
            unresolved_reason: Optional[str] = None

            for rr in rr_list:
                reason = str(getattr(rr, "reason", "") or "").strip()
                rr_kind = str(getattr(rr, "kind", "") or "").strip()
                rr_resolved = getattr(rr, "resolved", None)
                lookup_spec = getattr(rr, "lookup_spec", None)

                if rr_kind == "internal" and rr_resolved:
                    target = to_posix(rr_resolved)
                    if not target:
                        continue

                    mapped.append(target)
                    resolved_any_internal = True

                    resolved_uses.append({
                        "spec": spec_s,
                        "target": target,
                        "kind": "internal",
                        "reason": reason or "rust_use_internal",
                        "confidence": 0.8,
                        "lexical_module_path": list(lexical_scope),
                        "lexical_scope_known": lexical_scope_known,
                        "lookup_spec": lookup_spec,
                    })
                    continue

                # The canonical resolver returns missing scope as a distinct
                # unresolved result. Preserve it rather than misclassifying it
                # as an external dependency.
                if reason in {
                    "missing_importer_crate",
                    "relative_scope_unavailable",
                    "relative_scope_above_crate_root",
                }:
                    unresolved_reason = reason
                    continue

                if reason:
                    rr_reason_counts[reason] = rr_reason_counts.get(reason, 0) + 1

            if resolved_any_internal:
                continue

            if unresolved_reason:
                rr_reason_counts[unresolved_reason] = (
                    rr_reason_counts.get(unresolved_reason, 0) + 1
                )
                resolved_uses.append({
                    "spec": spec_s,
                    "target": spec_s,
                    "kind": "unresolved",
                    "reason": unresolved_reason,
                    "confidence": 0.0,
                    "lexical_module_path": list(lexical_scope),
                    "lexical_scope_known": lexical_scope_known,
                    "lookup_spec": None,
                })
                continue

            external_specs.append(spec_s)
            resolved_uses.append({
                "spec": spec_s,
                "target": spec_s,
                "kind": "external",
                "reason": "rust_use_external",
                "confidence": 0.4,
                "lexical_module_path": list(lexical_scope),
                "lexical_scope_known": lexical_scope_known,
                "lookup_spec": (
                    getattr(rr_list[0], "lookup_spec", None)
                    if rr_list
                    else None
                ),
            })

        # Add module-declaration internal edges
        extra_mod_edges = mod_decl_edges_by_file.get(fid, ())
        if extra_mod_edges:
            for target in extra_mod_edges:
                target_s = to_posix(str(target or "").strip())
                if not target_s:
                    continue

                mapped.append(target_s)
                resolved_uses.append({
                    "spec": f"mod::{Path(target_s).stem}",
                    "target": target_s,
                    "kind": "internal",
                    "reason": "rust_mod_declaration",
                    "confidence": 0.7,
                })

        internal_files = tuple(sorted(set(mapped)))
        imports_external = tuple(sorted(set(external_specs)))
        resolved_internal_files_total += len(internal_files)
        internal_edge_count += len(internal_files)

        existing_resolved_uses = (
            existing_rust_facts.get("resolved_uses")
            if isinstance(existing_rust_facts, dict)
            else None
        )

        unchanged = (
            internal_files == fe.imports_internal
            and imports_external == fe.imports_external
            and existing_resolved_uses
        )

        if unchanged:
            files2[fid] = fe
        else:
            language_facts = dict(getattr(fe, "language_facts", {}) or {})
            rust_facts = dict(language_facts.get("rust", {}) or {})

            rust_facts.update({
                "imports_internal": list(internal_files),
                "imports_external": list(imports_external),
                "resolved_uses": resolved_uses,
            })

            language_facts["rust"] = rust_facts
            
            files2[fid] = FileEntry(
                id=fe.id,
                file=fe.file,
                name=fe.name,
                parse_status=fe.parse_status,
                imports_all=fe.imports_all,
                imports_internal=internal_files,
                imports_runtime=internal_files,
                imports_runtime_internal=internal_files,
                loc=fe.loc,
                sloc=fe.sloc,
                comment_lines=getattr(fe, "comment_lines", None),
                blank_lines=getattr(fe, "blank_lines", None),
                comment_pct=getattr(fe, "comment_pct", None),
                size_bytes=fe.size_bytes,
                mtime=fe.mtime,
                hash=fe.hash,
                import_style_counts=fe.import_style_counts,
                symbol_internal=fe.symbol_internal,
                imports_external=imports_external,
                language_facts=language_facts,
                error_snippet=fe.error_snippet,
                eligible=fe.eligible,
            )

    files_map = files2

    external_import_count = sum(
        len(getattr(fe, "imports_external", ()) or ())
        for fe in files_map.values()
    )

    with_internal = sum(1 for fe in files_map.values() if fe.imports_internal)
    _diag_print(
        cfg,
        "use_internal_resolved",
        internal_edge_count=int(internal_edge_count),
        files_with_internal=with_internal,
        specs_considered=resolved_internal_specs_total,
        internal_files_total=resolved_internal_files_total,
        rr_reason_counts=dict(sorted(rr_reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))) if rr_reason_counts else {},
    )

    # ---------------------------------------------------------------------------
    # BUILD FOLDER INDEX
    # ---------------------------------------------------------------------------
    eligible_count = sum(1 for v in files_map.values() if bool(getattr(v, "eligible", True)))
    parsed_count = sum(1 for fid in files_map.keys() if bool(getattr(parsed_by_id.get(fid), "ok", False)))
    total_loc = sum(int(getattr(fe, "loc", 0) or 0) for fe in files_map.values())
    total_sloc = sum(int(getattr(fe, "sloc", 0) or 0) for fe in files_map.values())
    total_comment_lines = sum(int(getattr(fe, "comment_lines", 0) or 0) for fe in files_map.values())
    total_blank_lines = sum(int(getattr(fe, "blank_lines", 0) or 0) for fe in files_map.values())
    comment_pct_total = (total_comment_lines / total_loc) if total_loc else None

    meta: Dict[str, str] = {
        "created": str(iso_utc()),
        "root": str(to_posix(root.resolve())),
        "language": "rust",
        "eligible_count": str(int(eligible_count)),
        "parsed_count": str(int(parsed_count)),
        "internal_edge_count": str(int(internal_edge_count)),
        "total_loc": str(int(total_loc)),
        "total_sloc": str(int(total_sloc)),
        "total_comment_lines": str(int(total_comment_lines)),
        "total_blank_lines": str(int(total_blank_lines)),
        "comment_pct": str(comment_pct_total if comment_pct_total is not None else ""),
        "parse_issues_count": str(len(parse_issues)),
        "module_index_count": str(len(module_to_file)),
        "external_import_count": str(int(external_import_count)),
        "crate_index_count": str(len(crate_to_files)),
    }

    # add a compact summary of resolution failure reasons (if any)
    if rr_reason_counts:
        # keep it small / stable: top 5
        top = sorted(rr_reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        meta["resolve_reason_top"] = ",".join(f"{k}:{v}" for k, v in top)

    idx = FolderIndex(schema=FOLDER_INDEX_SCHEMA, meta=meta, files=files_map)

    # Publish parse cache + maps for downstream builders
    try:
        setattr(cfg, "rust_parse_cache", dict(parsed_by_id))
    except Exception:
        pass

    total_time = time.perf_counter() - t_start
    log_event(
        "RUST_FOLDER_INDEX:build_return",
        root=str(root),
        eligible=eligible_count,
        parsed=parsed_count,
        internal_edges=internal_edge_count,
        parse_issues=len(parse_issues),
        total_loc=total_loc,
        total_sloc=total_sloc,
        total_comment_lines=total_comment_lines,
        total_blank_lines=total_blank_lines,
        comment_pct=comment_pct_total,
        module_index=len(module_to_file),
        crate_index=len(crate_to_files),
        total_ms=int(total_time * 1000),
    )

    _diag_print(
        cfg,
        "build_return",
        total_ms=int(total_time * 1000),
        eligible=int(eligible_count),
        parsed=int(parsed_count),
        parse_issues=len(parse_issues),
        total_loc=total_loc,
        total_sloc=total_sloc,
        total_comment_lines=total_comment_lines,
        total_blank_lines=total_blank_lines,
        comment_pct=comment_pct_total,
        internal_edge_count=int(internal_edge_count),
        module_index=len(module_to_file),
        crate_index=len(crate_to_files),
        parsed_cache_returned=len(parsed_by_id),
    )
    if parse_issues:
        _diag_print(cfg, "parse_issues_sample", sample=parse_issues[:3])

    # Return parsed cache keyed by file_id (posix), consistent with FolderIndex.files keys
    return idx, parsed_by_id


def save_folder_index(idx: FolderIndex, path: Path) -> None:
    """
    Serialize FolderIndex using the same on-disk convention as Java/Go/Python:
      - record uses 'folder_id' (renamed from 'id')
    """
    files_payload: Dict[str, dict] = {}
    for k, v in idx.files.items():
        rec = asdict(v)
        if "id" in rec:
            rec["folder_id"] = rec.pop("id")
        files_payload[k] = rec

    payload = {"schema": idx.schema, "meta": dict(idx.meta), "files": files_payload}
    atomic_write_json(payload, Path(path))


def load_folder_index(path: Path) -> FolderIndex:
    """
    Load FolderIndex.

    Accepts either:
      - 'folder_id' (preferred), or
      - legacy 'id' (fallback)
    """
    data = load_json_bytes(Path(path))
    if not isinstance(data, dict) or not data:
        raise ValueError(f"Invalid or empty FolderIndex JSON at {path}")

    schema = data.get("schema")
    if schema != FOLDER_INDEX_SCHEMA:
        raise ValueError(f"Unexpected schema: {schema}")

    files: Dict[str, FileEntry] = {}
    files_raw: Mapping[str, Mapping[str, object]] = data.get("files", {})  # type: ignore[assignment]

    for key, rec in files_raw.items():
        fid = rec.get("folder_id") or rec.get("id")
        if not fid:
            raise KeyError(f"Missing 'folder_id' (or legacy 'id') in record for {key}")

        file_id = to_posix(str(fid))
        file_path = rec.get("file", file_id) or file_id

        imports_all = _tuple_strs(rec.get("imports_all", ()))
        imports_internal = _tuple_strs(rec.get("imports_internal", ()))
        imports_runtime = _tuple_strs(
            rec.get("imports_runtime", imports_internal)
        )
        imports_runtime_internal = _tuple_strs(
            rec.get(
                "imports_runtime_internal",
                rec.get("imports_runtime", imports_internal),
            )
        )
        symbol_internal = _tuple_strs(rec.get("symbol_internal", ()))
        imports_external = _tuple_strs(rec.get("imports_external", ()))
        language_facts = _mapping_or_empty(rec.get("language_facts", {}))

        files[file_id] = FileEntry(
            id=file_id,
            file=to_posix(str(file_path)),
            name=str(rec.get("name", "")),
            parse_status=str(rec.get("parse_status", "ok")),
            imports_all=imports_all,
            imports_internal=imports_internal,
            imports_runtime=imports_runtime,
            imports_runtime_internal=imports_runtime_internal,
            loc=rec.get("loc"),
            sloc=rec.get("sloc"),
            comment_lines=rec.get("comment_lines"),
            blank_lines=rec.get("blank_lines"),
            comment_pct=rec.get("comment_pct"),
            size_bytes=rec.get("size_bytes"),
            mtime=rec.get("mtime"),
            hash=rec.get("hash"),
            import_style_counts=_mapping_or_empty(
                rec.get("import_style_counts", {})
            ),
            symbol_internal=symbol_internal,
            imports_external=imports_external,
            language_facts=language_facts,
            error_snippet=rec.get("error_snippet"),
            eligible=bool(rec.get("eligible", True)),
        )

    return FolderIndex(schema=data["schema"], meta=data.get("meta", {}), files=files)