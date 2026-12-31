# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.code_quality
==============================

Two slices over the bundle's `code_quality` section (REMEDIATION Phase 5 item 4):

  dead-code    unused-symbol candidates, dead-module candidates and unused exports, filtered by finding
               type, confidence, path and test relationship
  duplicates   duplicate-code groups (exact and near-miss), filtered by match kind, size, similarity and path

The bundle lists only the first few findings of each kind. The COMPLETE lists are the code-quality
population sidecar (`code_quality.population` -> `<bundle stem>.code_quality.json`, beside the bundle);
when that file is present with the referenced sha256 the slices read it, otherwise they read the bundle's
bounded lists and say so (`rows_source`, `rows_complete`). `source`: auto | bundle | sidecar, as for
call-diagnostics.

Findings are the analyzer's candidates, passed through with their own confidence, reason and evidence
category. These slices filter and count; they add no judgement.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..loader import BundleGraph

DEAD_CODE_SCHEMA = "pviz.slice.dead_code.v1"
DUPLICATES_SCHEMA = "pviz.slice.duplicates.v1"
POPULATION_SCHEMA = "pviz.code_quality_population.v1"
SOURCES = ("auto", "bundle", "sidecar")
FINDING_TYPES = ("unused_function", "unused_class", "unused_method", "unused_variable", "unused_import",
                 "unused_export", "dead_module")
MATCH_KINDS = ("exact_normalized", "near_miss")
_LISTS = ("dead_code_candidates", "dead_modules", "unused_exports", "duplicate_groups")
MAX_SIDECAR_BYTES = 512 * 1024 * 1024


def load_population(graph: BundleGraph) -> Tuple[Optional[Dict[str, List[Dict[str, Any]]]], Dict[str, Any]]:
    """(the complete lists | None, state block). The sidecar counts only when it is the file the bundle
    references: same name, same sha256, the row counts the bundle states."""
    ref = (graph.code_quality or {}).get("population")
    info: Dict[str, Any] = {"state": "not_referenced"}
    if not isinstance(ref, Mapping):
        return None, info
    name = str(ref.get("sidecar") or "")
    info = {"state": "missing", "sidecar": name, "sha256": ref.get("sha256"), "rows_by_list": ref.get("rows_by_list")}
    if not name or "/" in name or "\\" in name or not graph.bundle_path:
        info["state"] = "unusable_reference"
        return None, info
    path = Path(graph.bundle_path).parent / name
    try:
        if not path.is_file():
            return None, info
        if path.stat().st_size > MAX_SIDECAR_BYTES:
            info["state"] = "too_large"
            return None, info
        data = path.read_bytes()
    except OSError:
        info["state"] = "unreadable"
        return None, info
    if hashlib.sha256(data).hexdigest() != ref.get("sha256"):
        info["state"] = "sha256_mismatch"
        return None, info
    try:
        doc = json.loads(data)
    except ValueError:
        info["state"] = "invalid_json"
        return None, info
    if not isinstance(doc, dict) or doc.get("schema") != POPULATION_SCHEMA:
        info["state"] = "unexpected_schema"
        return None, info
    lists = {k: [r for r in (doc.get(k) or []) if isinstance(r, dict)] for k in _LISTS}
    raw_stated = ref.get("rows_by_list")
    stated: Mapping[str, Any] = raw_stated if isinstance(raw_stated, Mapping) else {}
    if any(int(stated.get(k, len(v)) or 0) != len(v) for k, v in lists.items()):
        info["state"] = "row_count_mismatch"
        return None, info
    info["state"] = "verified"
    return lists, info


def _resolve_source(graph: BundleGraph, source: str) -> Tuple[Optional[Dict[str, List[Dict[str, Any]]]], Dict[str, Any], List[str]]:
    if source not in SOURCES:
        raise ValueError(f"source must be one of {SOURCES}, got {source!r}")
    warnings: List[str] = []
    if source == "bundle":
        return None, {"state": "not_used"}, warnings
    population, info = load_population(graph)
    if population is None and source == "sidecar":
        raise ValueError(
            f"source=sidecar but the complete code-quality population is unavailable (state: {info.get('state')})")
    if population is None and info.get("state") not in ("not_referenced",):
        warnings.append(
            f"The bundle references a complete code-quality population ({info.get('sidecar')}) but it is "
            f"{info.get('state')}; this slice reads the bundle's bounded lists instead.")
    return population, info, warnings


def _ranked(counts: Counter, n: int = 15) -> List[Tuple[str, int]]:
    """The n largest counts, ties by name: the same order in every process."""
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]


def _under(path: str, prefix: Optional[str]) -> bool:
    if not prefix:
        return True
    p = prefix.replace("\\", "/").strip("/")
    path = str(path or "").replace("\\", "/")
    return path == p or path.startswith(p + "/")


def build_dead_code_slice(
    graph: BundleGraph,
    *,
    finding_type: Optional[Sequence[str]] = None,
    min_confidence: float = 0.0,
    path_prefix: Optional[str] = None,
    include_tests: bool = False,
    max_rows: int = 200,
    source: str = "auto",
) -> Dict[str, Any]:
    section = (graph.code_quality or {}).get("dead_code")
    if not isinstance(section, Mapping):
        raise ValueError("this bundle has no code_quality.dead_code section")
    wanted = [t for t in (finding_type or ()) if t]
    for t in wanted:
        if t not in FINDING_TYPES:
            raise ValueError(f"finding type must be one of {FINDING_TYPES}, got {t!r}")
    population, info, warnings = _resolve_source(graph, source)

    if population is not None:
        symbols = population["dead_code_candidates"]
        exports = population["unused_exports"]
        modules = population["dead_modules"]
    else:
        symbols = [r for r in section.get("top_candidates") or [] if isinstance(r, dict)]
        exports = [r for r in section.get("unused_exports") or [] if isinstance(r, dict)]
        modules = [r for r in section.get("dead_module_candidates") or [] if isinstance(r, dict)]

    rows: List[Dict[str, Any]] = []
    for r in symbols:
        rows.append(dict(r))
    for r in exports:
        rows.append({**r, "finding_type": "unused_export"})
    for r in modules:
        rows.append({**r, "finding_type": "dead_module", "symbol": None, "kind": "module"})

    def keep(r: Mapping[str, Any]) -> bool:
        if wanted and r.get("finding_type") not in wanted:
            return False
        if float(r.get("confidence") or 0.0) < float(min_confidence):
            return False
        if not include_tests and r.get("test_relationship") == "test-file":
            return False
        return _under(str(r.get("file") or ""), path_prefix)

    matched = [r for r in rows if keep(r)]
    matched.sort(key=lambda r: (-float(r.get("confidence") or 0.0), str(r.get("file") or ""),
                                int(r.get("line") or 0), str(r.get("symbol") or ""), str(r.get("finding_type") or "")))
    limit = max(0, int(max_rows))
    shown = matched[:limit]

    def band(c: float) -> str:
        return "0.70+" if c >= 0.7 else "0.50-0.69" if c >= 0.5 else "0.30-0.49" if c >= 0.3 else "below 0.30"

    raw_counts = section.get("counts")
    counts: Mapping[str, Any] = raw_counts if isinstance(raw_counts, Mapping) else {}
    complete = population is not None or not any(
        section.get(k) for k in ("top_candidates_truncated", "dead_module_candidates_truncated", "unused_exports_truncated"))
    return {
        "schema": DEAD_CODE_SCHEMA,
        "summary": {
            "rows_matched": len(matched),
            "rows_returned": len(shown),
            "rows_truncated": len(matched) > len(shown),
            "by_finding_type": dict(sorted(Counter(str(r.get("finding_type")) for r in matched).items())),
            "by_confidence_band": dict(sorted(Counter(band(float(r.get("confidence") or 0.0)) for r in matched).items())),
            "by_evidence_category": dict(sorted(Counter(str(r.get("evidence_category") or "none") for r in matched).items())),
            "files_with_findings": len({str(r.get("file")) for r in matched}),
            "top_files": [{"file": f, "findings": n} for f, n in _ranked(Counter(
                str(r.get("file")) for r in matched))],
        },
        "coverage": {
            "rows_source": "sidecar" if population is not None else "bundle_lists",
            "rows_complete": complete,
            "population": info,
            "analyzer_counts": dict(counts),
        },
        "rows": shown,
        "caveat": section.get("caveat"),
        "warnings": warnings,
        "filters": {"finding_type": wanted or None, "min_confidence": min_confidence, "path_prefix": path_prefix,
                    "include_tests": include_tests, "max_rows": limit},
    }


def build_duplicates_slice(
    graph: BundleGraph,
    *,
    match: Optional[Sequence[str]] = None,
    min_lines: int = 0,
    min_similarity: float = 0.0,
    path_prefix: Optional[str] = None,
    cross_zone_only: bool = False,
    max_rows: int = 100,
    source: str = "auto",
) -> Dict[str, Any]:
    section = (graph.code_quality or {}).get("duplicate_code")
    if not isinstance(section, Mapping):
        raise ValueError("this bundle has no code_quality.duplicate_code section")
    wanted = [m for m in (match or ()) if m]
    for m in wanted:
        if m not in MATCH_KINDS:
            raise ValueError(f"match must be one of {MATCH_KINDS}, got {m!r}")
    population, info, warnings = _resolve_source(graph, source)
    groups = population["duplicate_groups"] if population is not None else [
        g for g in section.get("top_groups") or [] if isinstance(g, dict)]

    def keep(g: Mapping[str, Any]) -> bool:
        if wanted and g.get("match") not in wanted:
            return False
        if int(g.get("window_lines") or 0) < int(min_lines):
            return False
        similarity = g.get("similarity")
        if float(1.0 if similarity is None else similarity) < float(min_similarity):
            return False
        if cross_zone_only and not g.get("crosses_subsystem_boundary"):
            return False
        return any(_under(str(m.get("file") or ""), path_prefix) for m in g.get("members") or [] if isinstance(m, dict))

    matched = [g for g in groups if keep(g)]
    matched.sort(key=lambda g: (-int(g.get("severity") or 0), -int(g.get("window_lines") or 0), str(g.get("id") or "")))
    limit = max(0, int(max_rows))
    shown = matched[:limit]
    file_counts: Counter = Counter()
    lines = 0
    for g in matched:
        members = [m for m in g.get("members") or [] if isinstance(m, dict)]
        for f in {str(m.get("file")) for m in members}:
            file_counts[f] += 1
        lines += sum(max(0, int(m.get("end_line") or 0) - int(m.get("start_line") or 0) + 1) for m in members[1:])
    return {
        "schema": DUPLICATES_SCHEMA,
        "summary": {
            "groups_matched": len(matched),
            "groups_returned": len(shown),
            "groups_truncated": len(matched) > len(shown),
            "by_match": dict(sorted(Counter(str(g.get("match")) for g in matched).items())),
            "by_category": dict(sorted(Counter(str(g.get("category")) for g in matched).items())),
            "cross_zone_groups": sum(1 for g in matched if g.get("crosses_subsystem_boundary")),
            "files_with_clones": len(file_counts),
            "duplicated_lines_beyond_first_copy": lines,
            "top_files": [{"file": f, "groups": n} for f, n in _ranked(file_counts)],
        },
        "coverage": {
            "rows_source": "sidecar" if population is not None else "bundle_lists",
            "rows_complete": population is not None or not section.get("top_groups_truncated"),
            "population": info,
            "analyzer_counts": dict(section.get("counts") or {}) if isinstance(section.get("counts"), Mapping) else {},
        },
        "groups": shown,
        "caveat": section.get("caveat"),
        "warnings": warnings,
        "filters": {"match": wanted or None, "min_lines": min_lines, "min_similarity": min_similarity,
                    "path_prefix": path_prefix, "cross_zone_only": cross_zone_only, "max_rows": limit},
    }
