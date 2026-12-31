# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set


@dataclass(frozen=True)
class ResolveResult:
    """
    Result of a best-effort Rust import resolution.

    ``kind`` is normally ``internal`` or ``external``. Callers may preserve
    unresolved contextual cases separately, but this resolver keeps the public
    result contract compatible with existing FolderIndex consumers.
    """

    kind: str
    spec: str
    resolved: Optional[str]
    reason: str = ""
    # Canonical module/spec form actually queried by the resolver. This makes
    # FolderIndex artifacts auditable without changing existing callers.
    lookup_spec: Optional[str] = None


def normalize_rust_use_path(path: str, *, is_glob: bool, is_pub: bool) -> str:
    """
    Represent glob imports as ``<path>::*`` and public imports as ``pub:<spec>``.
    """
    base = (path or "").strip()
    if not base:
        return ""
    if is_glob:
        base = base + "::*"
    if is_pub:
        base = "pub:" + base
    return base


# ---------------------------------------------------------------------------
# Rust-specific canonicalization helpers
# ---------------------------------------------------------------------------


def _normalize_crate_identifier(value: Optional[str]) -> Optional[str]:
    """Normalize a Cargo/package-style crate name to a Rust identifier."""
    if not isinstance(value, str):
        return None
    normalized = value.strip().replace("-", "_")
    return normalized or None


def _crate_from_module_path(module_path: Optional[str]) -> Optional[str]:
    """Return the crate prefix from a crate-qualified module path."""
    if not isinstance(module_path, str):
        return None
    module_path = module_path.strip()
    if not module_path:
        return None
    return _normalize_crate_identifier(module_path.split("::", 1)[0])


def _normalized_module_path(module_path: Optional[str]) -> Optional[str]:
    """Normalize only the crate component of a crate-qualified module path."""
    if not isinstance(module_path, str):
        return None
    module_path = module_path.strip()
    if not module_path:
        return None

    parts = module_path.split("::")
    crate_name = _normalize_crate_identifier(parts[0])
    if not crate_name:
        return None
    return "::".join([crate_name, *parts[1:]])


def derive_module_from_path(file_path: str, repo_root: Path) -> Optional[str]:
    """
    Derive a local Rust module path from a conventional ``src/`` path.

    This helper intentionally returns the source-level ``crate`` namespace.
    A workspace-aware caller should replace that root with the actual Cargo
    crate identifier before building a repository-wide module index.
    """
    try:
        path = Path(file_path)
        parts = list(path.parts)
        if "src" not in parts:
            return None

        src_idx = parts.index("src")
        after_src = parts[src_idx + 1 :]
        if not after_src:
            return None

        if len(after_src) == 1 and after_src[0] in ("lib.rs", "main.rs"):
            return "crate"

        module_parts: List[str] = []
        for part in after_src:
            if part == "mod.rs":
                break
            if part.endswith(".rs"):
                module_parts.append(part[:-3])
            else:
                module_parts.append(part)

        if not module_parts:
            return "crate"
        return "crate::" + "::".join(module_parts)
    except Exception:
        return None


def derive_module_name_from_path(file_path: str) -> Optional[str]:
    """Extract a simple Rust module name from a source file path."""
    try:
        path = Path(file_path)
        if path.name == "mod.rs":
            return path.parent.name
        if path.suffix == ".rs":
            return path.stem
        return None
    except Exception:
        return None


def build_module_path(crate_name: str, *components: str) -> str:
    """Build a crate-qualified module path using a Rust-normalized crate name."""
    normalized_crate = _normalize_crate_identifier(crate_name)
    if not normalized_crate:
        return ""
    return "::".join([normalized_crate, *[component for component in components if component]])


def canonicalize_rust_nodefacts(nodefacts: dict) -> dict:
    """Preserve Rust NodeFacts while reserving room for module enrichment."""
    enhanced_nodes = {}
    for file_id, node in nodefacts.get("nodes", {}).items():
        enhanced = dict(node)
        enhanced_nodes[file_id] = enhanced

    result = dict(nodefacts)
    result["nodes"] = enhanced_nodes
    return result


def build_module_to_file_mapping(nodefacts: dict) -> Dict[str, str]:
    """Build ``module_path -> file_id`` mapping from enriched NodeFacts."""
    module_to_file: Dict[str, str] = {}
    for file_id, node in nodefacts.get("nodes", {}).items():
        module_path = _normalized_module_path(node.get("module_path"))
        if module_path:
            module_to_file[module_path] = file_id
    return module_to_file


def build_crate_to_files_mapping(nodefacts: dict) -> Dict[str, Set[str]]:
    """Build ``crate_name -> {file_id, ...}`` mapping from enriched NodeFacts."""
    crate_to_files: Dict[str, Set[str]] = {}
    for file_id, node in nodefacts.get("nodes", {}).items():
        crate_name = _crate_from_module_path(node.get("module_path"))
        if crate_name:
            crate_to_files.setdefault(crate_name, set()).add(file_id)
    return crate_to_files


def canonicalize_rust_folder_index(folder_index: dict, nodefacts: dict) -> dict:
    """Add resolved module-path views while retaining file-path imports."""
    file_to_module: Dict[str, str] = {}
    for file_id, node in nodefacts.get("nodes", {}).items():
        module_path = _normalized_module_path(node.get("module_path"))
        if module_path:
            file_to_module[file_id] = module_path

    enhanced_files = {}
    for key, file_data in folder_index.get("files", {}).items():
        enhanced = dict(file_data)
        imports_internal_files = enhanced.get("imports_internal", [])
        enhanced["imports_internal_files"] = imports_internal_files
        enhanced["imports_internal_resolved"] = [
            file_to_module[internal_file]
            for internal_file in imports_internal_files
            if internal_file in file_to_module
        ]
        enhanced_files[key] = enhanced

    result = dict(folder_index)
    result["files"] = enhanced_files
    return result


# ---------------------------------------------------------------------------
# Use resolution
# ---------------------------------------------------------------------------


def _normalize_lexical_scope(
    lexical_module_path: Optional[Sequence[str]],
) -> List[str]:
    """
    Normalize parser-emitted inline-module components.

    The Rust CLI emits a sequence of identifier components. Be permissive about
    list/tuple-like inputs but reject relative keywords: they would make a
    lexical-scope record recursively ambiguous rather than more informative.
    """
    if not lexical_module_path:
        return []

    out: List[str] = []
    for raw in lexical_module_path:
        part = str(raw or "").strip()
        if not part or part in {"crate", "self", "super"}:
            continue
        out.append(part)
    return out


def _lexical_base_module(
    *,
    importer_module: Optional[str],
    lexical_module_path: Optional[Sequence[str]],
    lexical_scope_known: bool,
    resolve_relative_scope: bool,
) -> Optional[str]:
    """
    Return the exact module containing an individual `use` statement.

    New parser output sets lexical_scope_known even for file-level imports
    (where the lexical path is empty). Older parser output leaves it false.
    The legacy resolve_relative_scope flag remains supported for callers that
    explicitly provide an already-lexical importer_module.
    """
    normalized_importer = _normalized_module_path(importer_module)
    if not normalized_importer:
        return None

    if lexical_scope_known:
        parts = _normalize_lexical_scope(lexical_module_path)
        return "::".join([normalized_importer, *parts]) if parts else normalized_importer

    if resolve_relative_scope:
        return normalized_importer

    return None


def _split_super_prefix(path: str) -> tuple[int, str]:
    """Return (`super` depth, remaining suffix) for a relative Rust path."""
    parts = [part for part in path.split("::") if part]
    depth = 0
    while depth < len(parts) and parts[depth] == "super":
        depth += 1
    return depth, "::".join(parts[depth:])


def resolve_rust_use(
    spec: str,
    *,
    module_to_file: Dict[str, str],
    crate_to_files: Dict[str, Set[str]],
    importer_module: Optional[str] = None,
    importer_crate: Optional[str] = None,
    lexical_module_path: Optional[Sequence[str]] = None,
    lexical_scope_known: bool = False,
    resolve_relative_scope: bool = False,
) -> List[ResolveResult]:
    """
    Resolve one normalized Rust use specification to zero or more internal files.

    `crate::` is resolved against the importing Cargo crate. `self::` and
    `super::` are resolved only when the caller provides parser-confirmed
    lexical scope for the individual use statement. This avoids fabricating
    file dependencies for older parser output that flattened inline modules.

    The legacy `resolve_relative_scope` flag remains supported for callers that
    already supply an importer_module representing the exact lexical scope.
    """
    original_spec = (spec or "").strip()
    if not original_spec:
        return []

    lookup_spec = original_spec
    if lookup_spec.startswith("pub:"):
        lookup_spec = lookup_spec[len("pub:") :]

    normalized_importer_module = _normalized_module_path(importer_module)
    normalized_importer_crate = _normalize_crate_identifier(importer_crate)
    if not normalized_importer_crate:
        normalized_importer_crate = _crate_from_module_path(
            normalized_importer_module
        )

    lexical_base = _lexical_base_module(
        importer_module=normalized_importer_module,
        lexical_module_path=lexical_module_path,
        lexical_scope_known=lexical_scope_known,
        resolve_relative_scope=resolve_relative_scope,
    )

    # Resolve Rust-relative prefixes before direct or parent-module lookup.
    if lookup_spec == "crate" or lookup_spec.startswith("crate::"):
        if not normalized_importer_crate:
            return [
                ResolveResult(
                    kind="external",
                    spec=original_spec,
                    resolved=None,
                    reason="missing_importer_crate",
                    lookup_spec=None,
                )
            ]
        suffix = lookup_spec[len("crate") :].lstrip(":")
        lookup_spec = (
            normalized_importer_crate
            if not suffix
            else f"{normalized_importer_crate}::{suffix}"
        )

    elif lookup_spec == "self" or lookup_spec.startswith("self::"):
        if not lexical_base:
            return [
                ResolveResult(
                    kind="external",
                    spec=original_spec,
                    resolved=None,
                    reason="relative_scope_unavailable",
                    lookup_spec=None,
                )
            ]
        suffix = lookup_spec[len("self") :].lstrip(":")
        lookup_spec = (
            lexical_base
            if not suffix
            else f"{lexical_base}::{suffix}"
        )

    elif lookup_spec == "super" or lookup_spec.startswith("super::"):
        if not lexical_base:
            return [
                ResolveResult(
                    kind="external",
                    spec=original_spec,
                    resolved=None,
                    reason="relative_scope_unavailable",
                    lookup_spec=None,
                )
            ]

        depth, suffix = _split_super_prefix(lookup_spec)
        module_parts = [
            part for part in lexical_base.split("::") if part
        ]

        # Keep the crate segment. `super` above crate root is not a valid
        # module target and must not be guessed as an external dependency.
        if depth <= 0 or len(module_parts) <= depth:
            return [
                ResolveResult(
                    kind="external",
                    spec=original_spec,
                    resolved=None,
                    reason="relative_scope_above_crate_root",
                    lookup_spec=lexical_base,
                )
            ]

        parent = "::".join(module_parts[:-depth])
        lookup_spec = parent if not suffix else f"{parent}::{suffix}"

    elif lexical_base:
        # Rust 2018 uniform paths (accuracy overhaul, 2026-12-12): `use child::item;` and `pub use child::*;` name a module
        # DECLARED in the importing module (`mod child;`), so the path is relative to it. An extern crate of that name wins
        # only when no such module exists (Rust reports the clash as ambiguous), so the module is looked up first.
        first = lookup_spec.split("::", 1)[0]
        if first and f"{lexical_base}::{first}" in module_to_file and _normalize_crate_identifier(first) not in crate_to_files:
            lookup_spec = f"{lexical_base}::{lookup_spec}"

    # Resolve globs against all submodules in the canonical module index.
    if lookup_spec.endswith("::*"):
        module_prefix = lookup_spec[:-3]
        matching_files = {
            file_id
            for module_path, file_id in module_to_file.items()
            if module_path == module_prefix
            or module_path.startswith(module_prefix + "::")
        }
        if matching_files:
            return [
                ResolveResult(
                    kind="internal",
                    spec=original_spec,
                    resolved=file_id,
                    lookup_spec=lookup_spec,
                )
                for file_id in sorted(matching_files)
            ]
        return [
            ResolveResult(
                kind="external",
                spec=original_spec,
                resolved=None,
                reason="module_not_found",
                lookup_spec=lookup_spec,
            )
        ]

    # Exact module path match.
    file_id = module_to_file.get(lookup_spec)
    if file_id:
        return [
            ResolveResult(
                kind="internal",
                spec=original_spec,
                resolved=file_id,
                lookup_spec=lookup_spec,
            )
        ]

    # Symbol-qualified imports resolve to their deepest known owning module.
    # Example: rg::flags::lowargs::BinaryMode -> ...::lowargs.rs.
    if "::" in lookup_spec:
        parts = lookup_spec.split("::")
        for index in range(len(parts) - 1, 0, -1):
            potential_module = "::".join(parts[:index])
            file_id = module_to_file.get(potential_module)
            if file_id:
                return [
                    ResolveResult(
                        kind="internal",
                        spec=original_spec,
                        resolved=file_id,
                        lookup_spec=lookup_spec,
                    )
                ]

        crate_name = _normalize_crate_identifier(parts[0])
        external_crates = {
            "std",
            "core",
            "alloc",
            "tokio",
            "serde",
            "async_trait",
            "futures",
        }
        if crate_name in external_crates or crate_name not in crate_to_files:
            return [
                ResolveResult(
                    kind="external",
                    spec=original_spec,
                    resolved=None,
                    reason="external_crate",
                    lookup_spec=lookup_spec,
                )
            ]

    return [
        ResolveResult(
            kind="external",
            spec=original_spec,
            resolved=None,
            reason="module_not_found",
            lookup_spec=lookup_spec,
        )
    ]

