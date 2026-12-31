# SPDX-License-Identifier: AGPL-3.0-only
# saas_analyzer/analyzer/java/parse_dispatch.py
from __future__ import annotations

"""
Java parse dispatcher for symbol extraction (NodeFacts-facing).

Purpose:
  - Provide a stable Java entrypoint that returns a Python-like ParsedFileView.
  - Preserve the NodeFacts compatibility surface:
      .classes/.functions/.globals/.all_exports/.loc_code
  - Preserve additive JavaParser evidence for FolderIndex, artifact construction,
    and later evidence-based edge policies.

Return contract:
  (parsed_obj, warns)
    - parsed_obj is None only when no usable parse result exists.
    - warns contains non-fatal parser warnings, including JavaParser "warn"
      status and reported parser problems.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Normalized ParsedFile view
# ---------------------------------------------------------------------------

@dataclass
class ParsedSymbol:
    """Minimal symbol carrier used by the NodeFacts builder."""

    name: str


@dataclass
class ParsedFileView:
    """
    Lightweight normalized view of one Java source file.

    Existing NodeFacts consumers may continue to use:
      - classes
      - functions
      - globals
      - all_exports
      - loc_code

    All Java-specific fields below are additive.
    """

    # ---------------------------------------------------------------------
    # NodeFacts-compatible surface
    # ---------------------------------------------------------------------

    classes: List[ParsedSymbol] = field(default_factory=list)
    functions: List[ParsedSymbol] = field(default_factory=list)
    globals: List[ParsedSymbol] = field(default_factory=list)
    all_exports: List[str] = field(default_factory=list)
    loc_code: Optional[int] = None
    crosstalk_candidates_py_v1: Tuple[dict, ...] = ()

    # Parse status and diagnostics.
    parse_status: str = "ok"  # "ok" | "warn" | "partial" | "error"
    error_snippet: Optional[str] = None
    problems: List[str] = field(default_factory=list)

    # ---------------------------------------------------------------------
    # Structured import facts
    # ---------------------------------------------------------------------

    # Normalized JavaImport objects. Keep target + static + wildcard together.
    imports: List[Any] = field(default_factory=list)

    # Compatibility and diagnostic import projections.
    imports_raw: List[str] = field(default_factory=list)
    imports_all_raw: List[str] = field(default_factory=list)
    imports_static: List[str] = field(default_factory=list)
    imports_wildcard: List[str] = field(default_factory=list)

    # FolderIndex can populate this after internal resolution.
    imports_external: List[str] = field(default_factory=list)

    # ---------------------------------------------------------------------
    # Package, declarations, and member categories
    # ---------------------------------------------------------------------

    package: Optional[str] = None
    declared_types: List[str] = field(default_factory=list)
    declared_types_fq: List[str] = field(default_factory=list)
    public_exports: List[str] = field(default_factory=list)

    methods: List[str] = field(default_factory=list)
    constructors: List[str] = field(default_factory=list)
    fields: List[str] = field(default_factory=list)
    enum_constants: List[str] = field(default_factory=list)
    record_components: List[str] = field(default_factory=list)

    primary_type: Optional[str] = None
    primary_type_fq: Optional[str] = None

    # ---------------------------------------------------------------------
    # Resolution-derived evidence
    # ---------------------------------------------------------------------

    refs_raw: List[str] = field(default_factory=list)
    refs_fq: List[str] = field(default_factory=list)

    extends: List[str] = field(default_factory=list)
    extends_fq: List[str] = field(default_factory=list)
    implements: List[str] = field(default_factory=list)
    implements_fq: List[str] = field(default_factory=list)

    annotations: List[str] = field(default_factory=list)
    annotations_fq: List[str] = field(default_factory=list)
    decl_annotations: Dict[str, List[str]] = field(default_factory=dict)

    # ---------------------------------------------------------------------
    # Java module-system metadata
    # ---------------------------------------------------------------------

    is_module_info: bool = False
    module_requires: List[str] = field(default_factory=list)
    module_exports: List[str] = field(default_factory=list)
    module_opens: List[str] = field(default_factory=list)
    module_uses: List[str] = field(default_factory=list)
    module_provides: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_java_any_file(
    path: Path,
    cfg: Any = None,
) -> Tuple[Optional[ParsedFileView], List[str]]:
    """
    Parse one Java file and return a normalized parsed view plus non-fatal warnings.

    cfg is accepted for signature parity with other language dispatchers.
    """
    p = Path(path)
    if p.suffix.lower() != ".java":
        return None, [f"java_dispatch_unsupported_suffix:{p.suffix.lower()}"]

    return _parse_java(p, java_bin=getattr(cfg, "java_bin", None))


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _as_str_list(value: Any) -> List[str]:
    """Convert a list, tuple, or scalar string into non-empty strings."""
    if not value:
        return []

    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if item is not None and str(item).strip()]

    if isinstance(value, str) and value.strip():
        return [value.strip()]

    return []


def _stable_unique(values: List[str]) -> List[str]:
    return sorted({value for value in values if value})


def _as_annotation_list(value: Any) -> List[str]:
    """
    Normalize either:
      - {"Annotation": count}
      - ["Annotation", ...]
    """
    if isinstance(value, dict):
        return _stable_unique(
            [str(key).strip() for key in value.keys() if str(key).strip()]
        )

    return _stable_unique(_as_str_list(value))


def _as_annotation_map(value: Any) -> Dict[str, List[str]]:
    """Normalize declaration -> annotation-name mappings."""
    if not isinstance(value, dict):
        return {}

    out: Dict[str, List[str]] = {}

    for raw_key, raw_values in value.items():
        key = str(raw_key).strip()
        if not key:
            continue

        values = _stable_unique(_as_str_list(raw_values))
        if values:
            out[key] = values

    return out


def _is_usable_parse_status(status: Any) -> bool:
    """
    JavaParser "warn" means a CompilationUnit was produced with diagnostics.

    Preserve it. "error" and "partial" remain unusable at this dispatcher
    boundary, matching the current engine fallback policy.
    """
    return str(status or "").strip().lower() in {"ok", "warn"}


# ---------------------------------------------------------------------------
# Parse and normalize
# ---------------------------------------------------------------------------

def _parse_java(path: Path, *, java_bin: Optional[str] = None) -> Tuple[Optional[ParsedFileView], List[str]]:
    """
    Parse Java and normalize the active JavaParsedFile model into ParsedFileView.
    """
    try:
        try:
            from analyzer.java.java_parse import parse_java_file  # type: ignore
        except Exception:
            from analyzer.java.java_parse import parse_java_file  # type: ignore
    except Exception as exc:
        return None, [
            f"java_parse_error:import:{type(exc).__name__}:{str(exc)[:200]}"
        ]

    try:
        jp = parse_java_file(path, java_bin=java_bin)

        status = str(getattr(jp, "parse_status", "error") or "error").strip().lower()
        if not _is_usable_parse_status(status):
            snippet = getattr(jp, "error_snippet", None) or "unknown"
            return None, [f"java_parse_error:{snippet}"]

        warnings: List[str] = []

        if status == "warn":
            warnings.append("java_parse_warn:javaparser_reported_parse_warnings")

        error_snippet = getattr(jp, "error_snippet", None)
        if error_snippet and status == "warn":
            warnings.append(f"java_parse_warn:{str(error_snippet)[:200]}")

        problems = _stable_unique(_as_str_list(getattr(jp, "problems", None)))
        for problem in problems:
            warnings.append(f"java_parse_problem:{problem[:200]}")

        # -----------------------------------------------------------------
        # NodeFacts-compatible fields
        # -----------------------------------------------------------------

        classes_s = _stable_unique(_as_str_list(getattr(jp, "classes", None)))
        functions_s = _stable_unique(_as_str_list(getattr(jp, "functions", None)))
        globals_s = _stable_unique(_as_str_list(getattr(jp, "globals", None)))
        exports_s = _stable_unique(_as_str_list(getattr(jp, "all_exports", None)))

        parsed = ParsedFileView(
            classes=[ParsedSymbol(name) for name in classes_s],
            functions=[ParsedSymbol(name) for name in functions_s],
            globals=[ParsedSymbol(name) for name in globals_s],
            all_exports=exports_s,
            loc_code=getattr(jp, "loc_code", None),
            crosstalk_candidates_py_v1=(),
            parse_status=status,
            error_snippet=error_snippet,
            problems=problems,
        )

        # -----------------------------------------------------------------
        # Package, types, exports
        # -----------------------------------------------------------------

        package = getattr(jp, "package", None)
        parsed.package = package.strip() if isinstance(package, str) and package.strip() else None

        parsed.declared_types = _stable_unique(
            _as_str_list(getattr(jp, "declared_types", None)) or classes_s
        )
        parsed.declared_types_fq = _stable_unique(
            _as_str_list(getattr(jp, "classes_fq", None))
        )

        explicit_public_exports = _as_str_list(getattr(jp, "public_exports", None))
        if explicit_public_exports:
            parsed.public_exports = _stable_unique(explicit_public_exports)
        elif exports_s:
            parsed.public_exports = list(exports_s)
        else:
            parsed.public_exports = (
                list(parsed.declared_types_fq)
                if parsed.declared_types_fq
                else list(parsed.declared_types)
            )

        parsed.primary_type = (
            str(getattr(jp, "primary_type", "")).strip() or None
        )
        parsed.primary_type_fq = (
            str(getattr(jp, "primary_type_fq", "")).strip() or None
        )

        # -----------------------------------------------------------------
        # Structured imports
        # -----------------------------------------------------------------

        imports = getattr(jp, "imports", None)
        parsed.imports = list(imports) if isinstance(imports, list) else []

        parsed.imports_raw = _stable_unique(
            _as_str_list(getattr(jp, "imports_raw", None))
        )
        parsed.imports_all_raw = list(parsed.imports_raw)

        parsed.imports_static = _stable_unique(
            _as_str_list(getattr(jp, "imports_static", None))
        )
        parsed.imports_wildcard = _stable_unique(
            _as_str_list(getattr(jp, "imports_wildcard", None))
        )

        # -----------------------------------------------------------------
        # Member detail
        # -----------------------------------------------------------------

        parsed.methods = _stable_unique(
            _as_str_list(getattr(jp, "methods", None))
        )
        parsed.constructors = _stable_unique(
            _as_str_list(getattr(jp, "constructors", None))
        )
        parsed.fields = _stable_unique(
            _as_str_list(getattr(jp, "fields", None))
        )
        parsed.enum_constants = _stable_unique(
            _as_str_list(getattr(jp, "enum_constants", None))
        )
        parsed.record_components = _stable_unique(
            _as_str_list(getattr(jp, "record_components", None))
        )

        # Backfill compatibility aggregates only when the upstream parser did
        # not already provide them.
        if parsed.methods and not parsed.functions:
            parsed.functions = [ParsedSymbol(name) for name in parsed.methods]

        if not parsed.globals:
            aggregate_globals = _stable_unique(
                [
                    *parsed.fields,
                    *parsed.enum_constants,
                    *parsed.record_components,
                ]
            )
            parsed.globals = [ParsedSymbol(name) for name in aggregate_globals]

        # -----------------------------------------------------------------
        # Resolution-derived evidence
        # -----------------------------------------------------------------

        parsed.refs_raw = _stable_unique(
            _as_str_list(getattr(jp, "refs_raw", None))
        )
        parsed.refs_fq = _stable_unique(
            _as_str_list(getattr(jp, "refs_fq", None))
        )

        parsed.extends = _stable_unique(
            _as_str_list(getattr(jp, "extends", None))
        )
        parsed.extends_fq = _stable_unique(
            _as_str_list(getattr(jp, "extends_fq", None))
        )
        parsed.implements = _stable_unique(
            _as_str_list(getattr(jp, "implements", None))
        )
        parsed.implements_fq = _stable_unique(
            _as_str_list(getattr(jp, "implements_fq", None))
        )

        parsed.annotations = _as_annotation_list(
            getattr(jp, "annotations", None)
        )
        parsed.annotations_fq = _stable_unique(
            _as_str_list(getattr(jp, "annotations_fq", None))
        )
        parsed.decl_annotations = _as_annotation_map(
            getattr(jp, "decl_annotations", None)
        )

        # -----------------------------------------------------------------
        # Java module-system metadata
        # -----------------------------------------------------------------

        parsed.is_module_info = bool(getattr(jp, "is_module_info", False))
        parsed.module_requires = _stable_unique(
            _as_str_list(getattr(jp, "module_requires", None))
        )
        parsed.module_exports = _stable_unique(
            _as_str_list(getattr(jp, "module_exports", None))
        )
        parsed.module_opens = _stable_unique(
            _as_str_list(getattr(jp, "module_opens", None))
        )
        parsed.module_uses = _stable_unique(
            _as_str_list(getattr(jp, "module_uses", None))
        )
        parsed.module_provides = _stable_unique(
            _as_str_list(getattr(jp, "module_provides", None))
        )

        return parsed, warnings

    except Exception as exc:
        return None, [f"java_parse_error:{type(exc).__name__}:{str(exc)[:200]}"]