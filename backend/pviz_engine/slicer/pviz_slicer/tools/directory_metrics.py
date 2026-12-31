# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.directory_metrics
===================================
Flat directory-level code mass and composition metrics.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional, Set

from ..loader import BundleGraph
from ._ranking import bounded_markers


def _dir_of(node_id: str) -> str:
    parts = node_id.replace("\\", "/").split("/")
    if len(parts) <= 1:
        return ""
    return "/".join(parts[:-1])


def _all_ancestor_dirs(directory: str) -> List[str]:
    if not directory:
        return [""]
    parts = directory.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]


def _safe_int(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except Exception:
        return 0


def _safe_ratio(num: int, den: int) -> Optional[float]:
    if den <= 0:
        return None
    return round(num / den, 6)


def _node_get(node: Any, key: str, default: Any = None) -> Any:
    if isinstance(node, dict):
        return node.get(key, default)
    return getattr(node, key, default)


def compute_directory_metrics(
    graph: BundleGraph,
    *,
    min_nodes: int = 1,
    max_depth: Optional[int] = None,
) -> Dict[str, Any]:
    subtree_files: Dict[str, int] = defaultdict(int)
    subtree_loc: Dict[str, int] = defaultdict(int)
    subtree_sloc: Dict[str, int] = defaultdict(int)
    subtree_comment_lines: Dict[str, int] = defaultdict(int)
    subtree_blank_lines: Dict[str, int] = defaultdict(int)

    direct_files: Dict[str, int] = defaultdict(int)
    all_dirs: Set[str] = set()

    for node_id, node in graph.nodes.items():
        directory = _dir_of(node_id)

        loc = _safe_int(_node_get(node, "loc", 0))
        sloc = _safe_int(_node_get(node, "sloc", 0))
        comment_lines = _safe_int(_node_get(node, "comment_lines", 0))
        blank_lines = _safe_int(_node_get(node, "blank_lines", 0))

        direct_files[directory] += 1

        for ancestor in _all_ancestor_dirs(directory):
            all_dirs.add(ancestor)
            subtree_files[ancestor] += 1
            subtree_loc[ancestor] += loc
            subtree_sloc[ancestor] += sloc
            subtree_comment_lines[ancestor] += comment_lines
            subtree_blank_lines[ancestor] += blank_lines

    total_loc = sum(_safe_int(_node_get(n, "loc", 0)) for n in graph.nodes.values())
    total_sloc = sum(_safe_int(_node_get(n, "sloc", 0)) for n in graph.nodes.values())
    total_comment_lines = sum(
        _safe_int(_node_get(n, "comment_lines", 0)) for n in graph.nodes.values()
    )
    total_blank_lines = sum(
        _safe_int(_node_get(n, "blank_lines", 0)) for n in graph.nodes.values()
    )

    rows: List[List[Any]] = []

    for directory in sorted(all_dirs):
        if not directory:
            continue

        depth = directory.count("/") + 1
        if max_depth is not None and depth > max_depth:
            continue

        files = subtree_files.get(directory, 0)
        if files < min_nodes:
            continue

        loc = subtree_loc.get(directory, 0)
        sloc = subtree_sloc.get(directory, 0)
        comments = subtree_comment_lines.get(directory, 0)
        blanks = subtree_blank_lines.get(directory, 0)

        rows.append(
            [
                directory,
                depth,
                files,
                direct_files.get(directory, 0),
                loc,
                sloc,
                comments,
                blanks,
                _safe_ratio(comments, loc),
                _safe_ratio(sloc, loc),
                _safe_ratio(sloc, total_sloc),
            ]
        )

    return {
        "format": {
            "encoding": "flat-directory-metrics",
            "row_schema": [
                "path",
                "depth",
                "files",
                "direct_files",
                "loc",
                "sloc",
                "comment_lines",
                "blank_lines",
                "comment_pct",
                "code_density",
                "pct_of_repo",
            ],
        },
        "summary": {
            "total_files": len(graph.nodes),
            "total_directories": len([d for d in all_dirs if d]),
            "total_loc": total_loc,
            "total_sloc": total_sloc,
            "total_comment_lines": total_comment_lines,
            "total_blank_lines": total_blank_lines,
            "comment_pct": _safe_ratio(total_comment_lines, total_loc),
            "code_density": _safe_ratio(total_sloc, total_loc),
            "max_observed_depth": max((d.count("/") + 1 for d in all_dirs if d), default=0),
            "max_output_depth": max_depth,
            "min_subtree_files": min_nodes,
            "listed_directories": len(rows),
            # PVIZ-232 (PASS-88): max_depth / min_subtree_files bound the rows.
            **bounded_markers("directories", len([d for d in all_dirs if d]), len(rows)),
        },
        "directories": rows,
    }