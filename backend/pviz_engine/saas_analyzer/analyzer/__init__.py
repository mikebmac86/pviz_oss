# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/__init__.py
"""
Analyzer public API router.

External code should import from here (not submodules) to avoid binding to
internal layout.

Example:
    from analyzer import (
        AnalyzerCfg, load_config, load_config_search,
        ModuleMap, module_names_for_path, expand_targets,
        extract_lexical_imports, parse_file,
        ImportRef, ParsedModule,
    )

PVIZ-012 (PASS-22): this module does NOT build the production node/edge
graph. The real analysis pipeline is
`analyzer_store.integration.build_artifacts_and_emit` (invoked from
`saas_analyzer/core/json_export.py` and `analyzer/build_classic.py`), which
does not call anything in this package's (now-removed) `index.py` bridge
functions. `build_indices`/`build_edges_inputs`/`build_import_edges`/
`analyze()` were a superseded, never-adopted alternate indexing path with
zero callers anywhere in production code or tests; removed rather than
left as a second, misleading "entry point" for a future reader to
discover and have to rule out by hand.
"""

__all__ = [
    # config
    "AnalyzerCfg", "load_config", "load_config_search",

    # fs (workspace + discovery)
    "SUPPORTED_EXTS", "EXCLUDE_DIRS", "is_excluded",
    "ensure_dir_root", "infer_project_root", "normalize", "is_supported",
    "normalize_files", "iter_source_files", "iter_project_files",
    "detect_src_roots", "contiguous_pkg_chain",
    "Workspace", "merge_includes", "normalize_workspace",
    "add_files", "add_folder", "clear_workspace", "common_root",

    # module ↔ path mapping
    "ModuleMap",

    # import resolution semantics
    "absolutize_module", "expand_targets",
    "module_names_for_path", "drop_init_suffix",
    "is_external_module", "producer_id_for_module",
    "resolve_dotted", "logical_module_for_path", "resolve_import_candidates",

    # lexical imports & parsing
    "extract_lexical_imports", "parse_file", "ParsedModule",

    # types (models)
    # PVIZ-073 (PASS-46): orphaned AnalysisResult/Layout/SemanticEntry/NameMap/
    # Graph/FileNode/ImportRowMeta/Edge/EdgeReason/EdgeEvidence removed.
    "SymbolSummary", "ImportRef",

    # parsing
    "parse_module",

    # duplicate code analyzer
    "analyze_duplicate_code",
    "DuplicateCodeReport", "CloneGroup", "CloneMember",

    # dead code analyzer
    "analyze_dead_code",
    "DeadCodeReport",
    "ModuleReport",
    "SymbolUse",
]


__version__ = "0.2.2"

# --- config ---
from .config import AnalyzerCfg, load_config, load_config_search

# --- fs (workspace & filesystem helpers) ---
from .fs import (
    SUPPORTED_EXTS, EXCLUDE_DIRS, is_excluded,
    ensure_dir_root, infer_project_root, normalize, is_supported,
    normalize_files, iter_source_files, iter_project_files,
    detect_src_roots, contiguous_pkg_chain,
    Workspace, merge_includes, normalize_workspace,
    add_files, add_folder, clear_workspace, common_root,
)

from .duplicate_code import (
    analyze_duplicate_code,
    DuplicateCodeReport,
    CloneGroup,
    CloneMember,
)

# --- module mapping ---
from .module_map import ModuleMap

# --- import resolution semantics ---
from .module_resolve import (
    absolutize_module,
    expand_targets,
    module_names_for_path,
    drop_init_suffix,
    is_external_module,
    producer_id_for_module,
    resolve_dotted,
    logical_module_for_path, resolve_import_candidates
)

# --- lexical imports & parsing ---
from .imports_lex import extract_lexical_imports
from .parse import parse_file, ParsedModule, parse_module

from .dead_code import analyze_dead_code, DeadCodeReport, ModuleReport, SymbolUse

# --- types (data models) ---
from .analyzer_types import SymbolSummary, ImportRef
