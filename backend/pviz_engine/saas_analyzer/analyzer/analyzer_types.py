# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/analyzer_types.py
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
import ast

# ----------------------------
# Type aliases (annotations only; no runtime impact)
# ----------------------------
FileId = str      # repo-relative POSIX path (e.g., "pkg/mod.py")
ModuleId = str    # dotted module name (e.g., "pkg.mod")

# ----------------------------
# Symbols shown inside a node
# ----------------------------

@dataclass
class SymbolSummary:
    name: str
    kind: str  # "class" | "function" | "global"
    extra: Optional[dict] = None

# ----------------------------
# Per-file metadata
# ----------------------------

@dataclass
class ParsedModule:
    """
    Lightweight per-file parse product used by downstream steps.
    Compatible with both the edge builder and index consumers.
    """
    # Definitions/exports
    classes: List[SymbolSummary] = field(default_factory=list)
    functions: List[SymbolSummary] = field(default_factory=list)
    globals: List[SymbolSummary] = field(default_factory=list)

    # Lexical import refs (from imports_lex.extract_lexical_imports)
    imports_ast: List[ImportRef] = field(default_factory=list)

    loc: Dict[str, int] = field(default_factory=dict)
    loc_code: Optional[int] = None

    # __all__ and parser warnings
    all_exports: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    # Crosstalk candidates (Python -> TS/JS), Level 1 facts only
    # Populated by analyzer/python/extract_crosstalk.py
    crosstalk_candidates_py_v1: List[Dict[str, Any]] = field(default_factory=list)

    # >>> Fields required by the edge builder <<<
    # Top-level ast.Import / ast.ImportFrom statements
    imports: List[ast.stmt] = field(default_factory=list)
    # Lists of import statements that were under `if TYPE_CHECKING:`
    type_checking_blocks: List[List[ast.stmt]] = field(default_factory=list)


# ----------------------------------------------------
# Dual-index additions (AST + Lexical import modeling)
# ----------------------------------------------------

@dataclass
class ImportRef:
    """
    A normalized import record captured from AST with lexical fidelity.
    """
    raw: str
    module_token: Optional[str]                 # e.g. "pkg.sub" or None for 'from . import X'
    names: List[Tuple[str, Optional[str]]]      # [(imported_name, alias)]
    is_from: bool
    level: int                                  # 0 absolute, >0 relative dots
    under_type_checking: bool
    lineno: int
    end_lineno: int
    conditional: bool = False
    scope: str = "module"
    tags: List[str] = field(default_factory=list)


# PVIZ-073 (PASS-46): AnalysisResult, SemanticEntry, NameMap, Layout, Graph,
# FileNode, ImportRowMeta, Edge, EdgeReason and EdgeEvidence were removed.
# Per-symbol AST reachability (imports bound to this module or the `analyzer`
# package re-export, attribute access, string references, intra-module
# references, transitive closure) found no live consumer for any of them
# after analyzer.analyze()/index.py were deleted (PVIZ-012). Same-named live
# classes elsewhere (contracts/types.py EdgeReason/EdgeEvidence, ...) are
# unrelated and untouched.
